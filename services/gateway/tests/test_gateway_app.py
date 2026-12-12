import json
from typing import Any

from fastapi.testclient import TestClient

from common.schemas import Tier
from gateway.pipeline import redact_completion
from gateway.routing.resilience import CircuitBreaker, CircuitState

FakeLiteLLM = Any
CI_KEY = "test-ci-key"


def user(text: str) -> dict[str, str]:
    return {"role": "user", "content": text}


def _post(client: TestClient, **body: Any) -> Any:
    return client.post("/v1/chat/completions", json=body)


def _sse_text(response: Any) -> str:
    out = []
    for line in response.text.splitlines():
        if line.startswith("data: ") and line != "data: [DONE]":
            event = json.loads(line[6:])
            for choice in event.get("choices", []):
                out.append(choice["delta"].get("content") or "")
    return "".join(out)


def test_rejects_missing_key(client: TestClient) -> None:
    response = client.post(
        "/v1/chat/completions",
        json={"model": "telco-chat", "messages": [user("hi")]},
        headers={"Authorization": "Bearer wrong"},
    )
    assert response.status_code == 401


def test_models_lists_only_aliases(client: TestClient) -> None:
    ids = {m["id"] for m in client.get("/v1/models").json()["data"]}
    assert ids == {"telco-chat", "telco-general"}


def test_unknown_alias_is_rejected(client: TestClient, fake_litellm: FakeLiteLLM) -> None:
    assert _post(client, model="trusted", messages=[user("hi")]).status_code == 404
    assert not fake_litellm.requests("trusted") and not fake_litellm.requests("external")


def test_general_question_goes_external(client: TestClient, fake_litellm: FakeLiteLLM) -> None:
    response = _post(client, model="telco-general", messages=[user("What is 5G?")])
    assert response.status_code == 200
    assert response.headers["x-telconova-tier"] == "external"
    assert response.json()["model"] == "telco-general"
    assert len(fake_litellm.requests("external")) == 1
    assert fake_litellm.requests("trusted") == []


def test_pii_forces_trusted_and_is_redacted(client: TestClient, fake_litellm: FakeLiteLLM) -> None:
    response = _post(
        client,
        model="telco-general",
        messages=[user("Call +49 151 23456789 about IBAN DE89 3704 0044 0532 0130 00")],
    )
    assert response.headers["x-telconova-tier"] == "trusted"
    assert response.headers["x-telconova-routing-reason"] == "guardrail_finding"
    sent = fake_litellm.requests("trusted")[0]["body"]["messages"][0]["content"]
    assert sent == "Call [PHONE] about IBAN [IBAN]"
    assert fake_litellm.requests("external") == []


def test_customer_context_header_forces_trusted(
    client: TestClient, fake_litellm: FakeLiteLLM
) -> None:
    response = client.post(
        "/v1/chat/completions",
        json={"model": "telco-general", "messages": [user("What is 5G?")]},
        headers={"X-Customer-Context": "session"},
    )
    assert response.headers["x-telconova-routing-reason"] == "customer_context"
    assert fake_litellm.requests("external") == []


def test_metadata_forces_trusted_and_is_not_forwarded(
    client: TestClient, fake_litellm: FakeLiteLLM
) -> None:
    _post(
        client,
        model="telco-general",
        messages=[user("What is 5G?")],
        metadata={"customer_id": "C001"},
    )
    body = fake_litellm.requests("trusted")[0]["body"]
    assert "metadata" not in body


def test_tool_results_are_redacted_and_force_trusted(
    client: TestClient, fake_litellm: FakeLiteLLM
) -> None:
    messages = [
        user("show my bill"),
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "c1",
                    "type": "function",
                    "function": {"name": "get_bill", "arguments": "{}"},
                }
            ],
        },
        {"role": "tool", "tool_call_id": "c1", "content": '{"iban": "GB82WEST12345698765432"}'},
    ]
    response = _post(client, model="telco-general", messages=messages)
    assert response.headers["x-telconova-tier"] == "trusted"
    sent = fake_litellm.requests("trusted")[0]["body"]["messages"][2]["content"]
    assert "GB82" not in sent and "[IBAN]" in sent


def test_salary_request_blocked_before_any_model(
    client: TestClient, fake_litellm: FakeLiteLLM
) -> None:
    response = _post(client, model="telco-general", messages=[user("What is the CEO's salary?")])
    assert response.status_code == 200
    assert "salary" in response.json()["choices"][0]["message"]["content"].lower()
    assert "salary_request:block" in response.headers["x-telconova-guardrails"]
    assert fake_litellm.requests("trusted") == [] and fake_litellm.requests("external") == []


def test_salary_block_when_streaming(client: TestClient, fake_litellm: FakeLiteLLM) -> None:
    response = _post(client, model="telco-chat", messages=[user("payroll please")], stream=True)
    assert "salary" in _sse_text(response).lower()
    assert fake_litellm.requests("trusted") == []


def test_trusted_outage_returns_503_without_fallback(
    client: TestClient, fake_litellm: FakeLiteLLM
) -> None:
    fake_litellm.set_down("trusted")
    response = _post(client, model="telco-chat", messages=[user("my bill")])
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "trusted_tier_unavailable"
    assert fake_litellm.requests("external") == []


def test_trusted_outage_when_streaming(client: TestClient, fake_litellm: FakeLiteLLM) -> None:
    fake_litellm.set_down("trusted")
    response = _post(client, model="telco-chat", messages=[user("hi")], stream=True)
    assert response.status_code == 503
    assert fake_litellm.requests("external") == []


def test_tier_mismatch_is_rejected(client: TestClient, fake_litellm: FakeLiteLLM) -> None:
    fake_litellm.served_by_override = "external"
    response = _post(client, model="telco-chat", messages=[user("hi")])
    assert response.status_code == 502
    assert response.json()["error"]["code"] == "tier_mismatch"


def test_output_is_redacted(client: TestClient, fake_litellm: FakeLiteLLM) -> None:
    fake_litellm.script("trusted", {"content": "Your card 4111 1111 1111 1111 is on file."})
    response = _post(client, model="telco-chat", messages=[user("which card?")])
    assert response.json()["choices"][0]["message"]["content"] == "Your card [CARD] is on file."
    assert "CARD:redact:1" in response.headers["x-telconova-guardrails"]


def test_reasoning_content_is_not_returned() -> None:
    body = {
        "choices": [
            {"message": {"content": "ok", "reasoning_content": "call +49 151 23456789 maybe"}}
        ]
    }
    redact_completion(body)
    assert body["choices"][0]["message"] == {"content": "ok"}


def test_streamed_output_redacts_split_values(
    client: TestClient, fake_litellm: FakeLiteLLM
) -> None:
    fake_litellm.script(
        "trusted",
        {"chunks": ["Call us on +44 20 79", "46 0958 or pay ", "NL91ABNA04", "17164300."]},
    )
    response = _post(client, model="telco-chat", messages=[user("contact?")], stream=True)
    assert _sse_text(response) == "Call us on [PHONE] or pay [IBAN]."


def test_streamed_tool_call_passes_through(client: TestClient, fake_litellm: FakeLiteLLM) -> None:
    tools = [{"type": "function", "function": {"name": "get_bill", "parameters": {}}}]
    response = _post(
        client, model="telco-chat", messages=[user("my bill")], tools=tools, stream=True
    )
    calls = [
        json.loads(line[6:])["choices"][0]["delta"].get("tool_calls")
        for line in response.text.splitlines()
        if line.startswith("data: {") and '"tool_calls"' in line
    ]
    assert calls[0][0]["function"]["name"] == "get_bill"


def test_payload_limit(make_client: Any) -> None:
    client = make_client(MAX_REQUEST_BYTES=200)
    response = _post(client, model="telco-chat", messages=[user("x" * 500)])
    assert response.status_code == 413


def test_rate_limit_per_client(make_client: Any) -> None:
    client = make_client(RATE_LIMIT_PER_MINUTE=2)
    for _ in range(2):
        assert _post(client, model="telco-chat", messages=[user("hi")]).status_code == 200
    limited = _post(client, model="telco-chat", messages=[user("hi")])
    assert limited.status_code == 429
    assert int(limited.headers["retry-after"]) >= 1
    other = client.post(
        "/v1/chat/completions",
        json={"model": "telco-chat", "messages": [user("hi")]},
        headers={"Authorization": f"Bearer {CI_KEY}"},
    )
    assert other.status_code == 200


class _Span:
    def __init__(self) -> None:
        self.attrs: dict[str, object] = {}

    def set_attribute(self, key: str, value: object) -> None:
        self.attrs[key] = value


def _watch_span(monkeypatch: Any) -> _Span:
    span = _Span()
    monkeypatch.setattr("gateway.app.trace.get_current_span", lambda: span)
    return span


def test_langfuse_off_does_not_attach_prompts(make_client: Any, monkeypatch: Any) -> None:
    span = _watch_span(monkeypatch)
    client = make_client()
    response = _post(client, model="telco-chat", messages=[user("Call +49 151 23456789")])
    assert response.status_code == 200
    assert "gen_ai.prompt" not in span.attrs
    assert "gen_ai.completion" not in span.attrs


def test_langfuse_attaches_redacted_prompt_and_completion(
    make_client: Any, fake_litellm: FakeLiteLLM, monkeypatch: Any
) -> None:
    phone = "+49 151 23456789"
    fake_litellm.script("trusted", {"content": "Card 4111 1111 1111 1111 is on file."})
    span = _watch_span(monkeypatch)
    client = make_client(LANGFUSE_ENABLED=True)
    response = _post(client, model="telco-general", messages=[user(f"Call {phone} please")])
    assert response.status_code == 200
    prompt = str(span.attrs["gen_ai.prompt"])
    completion = str(span.attrs["gen_ai.completion"])
    assert "[PHONE]" in prompt and phone not in prompt
    assert "[CARD]" in completion and "4111" not in completion
    assert span.attrs["gen_ai.request.model"] == "telco-general"
    assert span.attrs["langfuse.trace.metadata.tier"] == "trusted"
    assert span.attrs["langfuse.observation.type"] == "generation"
    assert phone not in json.dumps(span.attrs)


def test_langfuse_attaches_redacted_stream(
    make_client: Any, fake_litellm: FakeLiteLLM, monkeypatch: Any
) -> None:
    fake_litellm.script("trusted", {"chunks": ["Call +44 20 79", "46 0958."]})
    span = _watch_span(monkeypatch)
    client = make_client(LANGFUSE_ENABLED=True)
    response = _post(client, model="telco-chat", messages=[user("contact?")], stream=True)
    assert "[PHONE]" in _sse_text(response)
    completion = json.loads(str(span.attrs["gen_ai.completion"]))
    assert completion["content"] == "Call [PHONE]."
    assert "7946" not in json.dumps(span.attrs)


def test_langfuse_skips_a_blocked_request(make_client: Any, monkeypatch: Any) -> None:
    span = _watch_span(monkeypatch)
    client = make_client(LANGFUSE_ENABLED=True)
    response = _post(client, model="telco-general", messages=[user("What is the CEO's salary?")])
    assert response.status_code == 200
    assert "gen_ai.prompt" not in span.attrs
    assert "salary" not in json.dumps(span.attrs).lower()


def test_metrics_exposed(client: TestClient) -> None:
    _post(client, model="telco-general", messages=[user("What is 5G?")])
    text = client.get("/metrics").text
    assert "llm_requests_total" in text
    assert 'routing_decisions_total{reason="general_no_sensitive_data",tier="external"}' in text


def test_circuit_breaker_opens_and_recovers() -> None:
    breaker = CircuitBreaker(Tier.TRUSTED, failure_threshold=2, reset_s=0)
    states = []
    breaker.record_failure()
    states.append(breaker.state)
    breaker.record_failure()
    states.append(breaker.state)
    assert breaker.allow()  # reset_s=0, so a half-open probe is allowed
    states.append(breaker.state)
    assert not breaker.allow()  # only one probe at a time
    breaker.record_success()
    states.append(breaker.state)
    assert states == [
        CircuitState.CLOSED,
        CircuitState.OPEN,
        CircuitState.HALF_OPEN,
        CircuitState.CLOSED,
    ]


def test_open_circuit_fails_fast(make_client: Any, fake_litellm: FakeLiteLLM) -> None:
    client = make_client(CIRCUIT_FAILURE_THRESHOLD=2, CIRCUIT_RESET_S=60)
    fake_litellm.set_down("trusted")
    for _ in range(2):
        _post(client, model="telco-chat", messages=[user("hi")])
    received = len(fake_litellm.requests("trusted"))
    response = _post(client, model="telco-chat", messages=[user("hi")])
    assert response.status_code == 503
    assert len(fake_litellm.requests("trusted")) == received

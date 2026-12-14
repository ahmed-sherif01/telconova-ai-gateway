import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from common.schemas import Tier
from gateway.pipeline import redact_completion
from gateway.routing.resilience import CircuitBreaker, CircuitState

FakeLiteLLM = Any
CI_KEY = "test-ci-key"
REGISTER_FILE = Path(__file__).resolve().parents[3] / "infra" / "model_garden.yaml"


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


# --- Model register and cost.


def _cost(model: str, alias: str, client: str = "chat-app") -> float:
    from prometheus_client import REGISTRY

    value = REGISTRY.get_sample_value(
        "llm_cost_eur_total",
        {
            "client": client,
            "tier": "trusted" if model == "qwen3.5-4b-awq" else "external",
            "alias": alias,
            "model": model,
        },
    )
    return value or 0.0


def test_response_names_the_register_model(client: TestClient) -> None:
    general = _post(client, model="telco-general", messages=[user("What is 5G?")])
    assert general.headers["x-telconova-model"] == "qwen3.5-2b-awq"
    chat = _post(client, model="telco-chat", messages=[user("hi")])
    assert chat.headers["x-telconova-model"] == "qwen3.5-4b-awq"


@pytest.mark.parametrize("stream", [False, True])
def test_cost_is_priced_from_the_register(client: TestClient, stream: bool) -> None:
    register = client.app.state.register  # type: ignore[attr-defined]
    model = register.model("qwen3.5-4b-awq")
    before = _cost("qwen3.5-4b-awq", "telco-chat")
    response = _post(client, model="telco-chat", messages=[user("hello there")], stream=stream)
    assert response.status_code == 200
    if stream:
        usage = next(
            json.loads(line[6:])["usage"]
            for line in response.text.splitlines()
            if line.startswith("data: {") and json.loads(line[6:]).get("usage")
        )
    else:
        usage = response.json()["usage"]
    expected = model.cost_eur(usage["prompt_tokens"], usage["completion_tokens"])
    assert expected > 0
    assert _cost("qwen3.5-4b-awq", "telco-chat") - before == pytest.approx(expected)


def test_blocked_request_costs_nothing(client: TestClient) -> None:
    before = _cost("qwen3.5-4b-awq", "telco-chat")
    _post(client, model="telco-chat", messages=[user("How much does my manager earn?")])
    assert _cost("qwen3.5-4b-awq", "telco-chat") == before


def test_register_is_exported(client: TestClient) -> None:
    from prometheus_client import REGISTRY

    labels = {
        "version": "2",
        "model": "qwen3.5-2b-awq",
        "tier": "external",
        "served_model": "axteam/Qwen3.5-2B-AWQ-4bit",
        "max_classification": "public",
    }
    assert REGISTRY.get_sample_value("model_register_info", labels) == 1


def test_gateway_refuses_to_start_without_a_valid_register(
    make_client: Any, tmp_path: Path
) -> None:
    from gateway.routing.register import RegisterError

    with pytest.raises(RegisterError, match="not found"):
        make_client(MODEL_GARDEN_PATH=str(tmp_path / "missing.yaml"))
    broken = tmp_path / "broken.yaml"
    broken.write_text(
        REGISTER_FILE.read_text().replace(
            "max_classification: public", "max_classification: customer"
        )
    )
    with pytest.raises(RegisterError, match="external model may not be cleared"):
        make_client(MODEL_GARDEN_PATH=str(broken))


def test_known_series_exist_at_zero_on_start(client: TestClient) -> None:
    # Without these, increase() over a window misses the first salary block or external route.
    from prometheus_client import REGISTRY

    assert (
        REGISTRY.get_sample_value("guardrail_events_total", {"type": "SALARY", "action": "block"})
        is not None
    )
    for tier in ("trusted", "external"):
        labels = {"tier": tier, "reason": "general_no_sensitive_data"}
        assert REGISTRY.get_sample_value("routing_decisions_total", labels) is not None

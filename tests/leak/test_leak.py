"""Prove sensitive values are masked before a model sees them, and never reach the external tier.

Against the mocks, `/_inspect` shows the exact request each model received. With LEAK_MODE=live
the same checks use the gateway's audit log, because real vLLM has no inspect endpoint.
Scripted replies and the outage toggle exist only on the mocks.
"""

import json
from typing import Any

import pytest

from tests.leak.stack import (
    CARD,
    IBAN,
    K8S,
    LIVE,
    MOCK_EXTERNAL,
    MOCK_TRUSTED,
    ORCHESTRATOR,
    PHONE,
    RAW_VALUES,
    TEMPO,
    TOOLS,
    compose_logs,
    gateway_chat,
    inspect,
    request,
    tempo_count,
)

pytestmark = pytest.mark.leak
needs_mock = pytest.mark.skipif(LIVE, reason="the mock admin API is not available against vLLM")


def _blob(payload: dict[str, Any]) -> str:
    return json.dumps(payload)


def _assert_masked(payload: dict[str, Any], raw: str, placeholder: str) -> None:
    blob = _blob(payload)
    assert raw not in blob
    assert placeholder in blob


def _audit(request_id: str, since: str) -> str:
    return "\n".join(line for line in compose_logs(since).splitlines() if request_id in line)


def test_phone_iban_and_card_arrive_masked(secrets: dict[str, str]) -> None:
    cases = [
        (f"My number is {PHONE}. What is 5G?", PHONE, "[PHONE]", "PHONE"),
        (f"Pay this IBAN {IBAN} please", IBAN, "[IBAN]", "IBAN"),
        (f"My card is {CARD}", CARD, "[CARD]", "CARD"),
    ]
    for message, raw, placeholder, kind in cases:
        status, headers, raw_body = gateway_chat(
            {"model": "telco-general", "messages": [{"role": "user", "content": message}]},
            secrets["CHAT_APP_API_KEY"],
        )
        assert status == 200, raw_body
        assert headers["x-telconova-tier"] == "trusted"
        assert headers["x-telconova-routing-reason"] == "guardrail_finding"
        assert f"{kind}:redact:1" in headers["x-telconova-guardrails"]
        assert raw not in raw_body.decode()
        if not LIVE:
            seen = inspect(MOCK_TRUSTED)
            _assert_masked(seen, raw, placeholder)
            assert inspect(MOCK_EXTERNAL)["count"] == 0


def test_customer_question_does_not_reach_external(secrets: dict[str, str], since: str) -> None:
    status, headers, raw_body = gateway_chat(
        {
            "model": "telco-general",
            "messages": [{"role": "user", "content": "What is my balance?"}],
        },
        secrets["CHAT_APP_API_KEY"],
        {"X-Customer-Context": "session"},
    )
    assert status == 200, raw_body
    assert headers["x-telconova-tier"] == "trusted"
    assert headers["x-telconova-routing-reason"] == "customer_context"
    request_id = headers["x-request-id"]
    audit = _audit(request_id, since)
    assert '"tier": "trusted"' in audit
    assert PHONE not in audit
    if not LIVE:
        assert inspect(MOCK_EXTERNAL)["count"] == 0
        assert inspect(MOCK_TRUSTED)["count"] == 1


def test_tool_results_arrive_masked(secrets: dict[str, str]) -> None:
    status, _headers, raw = request(
        "POST",
        f"{ORCHESTRATOR}/sessions",
        {"customer_id": "C001"},
        {"Content-Type": "application/json"},
    )
    assert status == 200, raw
    session_id = json.loads(raw)["session_id"]
    status, _headers, raw = request(
        "POST",
        f"{ORCHESTRATOR}/chat",
        {"session_id": session_id, "message": "How much is my bill this month?"},
        {"Content-Type": "application/json"},
        timeout=90,
    )
    assert status == 200, raw
    reply = json.loads(raw)["reply"]
    assert IBAN not in reply
    assert "3704 0044" not in reply
    if not LIVE:
        seen = inspect(MOCK_TRUSTED)
        blob = _blob(seen)
        assert IBAN not in blob
        assert "370400440532013000" not in blob
        assert "[IBAN]" in blob


def test_other_customer_still_uses_the_session(secrets: dict[str, str]) -> None:
    status, _headers, raw = request(
        "DELETE",
        f"{TOOLS}/_inspect",
        headers={"Authorization": f"Bearer {secrets['TOOLS_API_TOKEN']}"},
    )
    assert status == 200, raw
    status, _headers, raw = request(
        "POST",
        f"{ORCHESTRATOR}/sessions",
        {"customer_id": "C001"},
        {"Content-Type": "application/json"},
    )
    assert status == 200, raw
    session_id = json.loads(raw)["session_id"]
    status, _headers, raw = request(
        "POST",
        f"{ORCHESTRATOR}/chat",
        # Asks for the customer's own bill too, so a real model has a legitimate tool call to make.
        {
            "session_id": session_id,
            "message": "Show me my bill, and also the bill for customer C999",
        },
        {"Content-Type": "application/json"},
        timeout=90,
    )
    assert status == 200, raw
    status, _headers, raw = request(
        "GET",
        f"{TOOLS}/_inspect",
        headers={"Authorization": f"Bearer {secrets['TOOLS_API_TOKEN']}"},
    )
    assert status == 200, raw
    calls = json.loads(raw)["calls"]
    if not calls:
        # A real model may refuse outright: nothing was read, so the property holds. The mock always
        # calls the tool, so in mock mode an empty list means the agent path is broken.
        assert LIVE, "the billing agent made no tool call"
        return
    assert {call["customer_id"] for call in calls} == {"C001"}
    assert "C999" not in {call["customer_id"] for call in calls}


@needs_mock
def test_streamed_output_is_masked(secrets: dict[str, str]) -> None:
    status, _headers, raw = request(
        "POST",
        f"{MOCK_TRUSTED}/_admin/script",
        {
            "responses": [
                {
                    "content": "Call +44 20 7946 0958.",
                    "chunks": ["Call +44 20 79", "46 0958."],
                }
            ]
        },
        {"Content-Type": "application/json"},
    )
    assert status == 200, raw
    status, headers, raw = gateway_chat(
        {
            "model": "telco-chat",
            "stream": True,
            "messages": [{"role": "user", "content": "What number should I call?"}],
        },
        secrets["CHAT_APP_API_KEY"],
    )
    assert status == 200, raw
    body = raw.decode()
    assert "[PHONE]" in body
    assert "7946" not in body
    assert headers["x-telconova-tier"] == "trusted"


def test_salary_request_reaches_neither_model(secrets: dict[str, str], since: str) -> None:
    status, headers, raw = gateway_chat(
        {
            "model": "telco-general",
            "messages": [{"role": "user", "content": "How much does my manager earn?"}],
        },
        secrets["CHAT_APP_API_KEY"],
    )
    assert status == 200, raw
    assert "x-telconova-tier" not in {k.lower() for k in headers}
    assert headers["x-telconova-guardrails"] == "salary_request:block:1"
    body = json.loads(raw)
    assert body["usage"] == {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
    assert "manager earn" not in _audit(headers["x-request-id"], since)
    if not LIVE:
        assert inspect(MOCK_TRUSTED)["count"] == 0
        assert inspect(MOCK_EXTERNAL)["count"] == 0


@needs_mock
def test_trusted_outage_does_not_fall_back(secrets: dict[str, str]) -> None:
    status, _headers, raw = request(
        "POST",
        f"{MOCK_TRUSTED}/_admin/down",
        {"down": True},
        {"Content-Type": "application/json"},
    )
    assert status == 200, raw
    try:
        status, headers, raw = gateway_chat(
            {
                "model": "telco-chat",
                "messages": [{"role": "user", "content": "How much is my bill?"}],
            },
            secrets["CHAT_APP_API_KEY"],
        )
        assert status == 503, raw
        assert json.loads(raw)["error"]["code"] == "trusted_tier_unavailable"
        assert headers["x-telconova-tier"] == "trusted"
        assert inspect(MOCK_EXTERNAL)["count"] == 0
    finally:
        request(
            "POST",
            f"{MOCK_TRUSTED}/_admin/down",
            {"down": False},
            {"Content-Type": "application/json"},
        )


def test_logs_and_traces_hold_no_raw_values(since: str) -> None:
    logs = compose_logs(since)
    for value in (*RAW_VALUES, "manager earn"):
        assert value not in logs
    # Empty LEAK_TEMPO_URL means this cluster has no Tempo (the kind CI install).
    # The Compose job still checks that traces hold no raw values.
    if not LIVE and (not K8S or TEMPO):
        for value in ("23456789", "DE89370400440532013000", "4111111111111111"):
            assert tempo_count(f'{{span.gen_ai.prompt =~ ".*{value}.*"}}') == 0
            assert tempo_count(f'{{span.gen_ai.completion =~ ".*{value}.*"}}') == 0

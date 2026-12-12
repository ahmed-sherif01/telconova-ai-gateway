import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from mock_llm.app import create_app

TOOLS = [{"type": "function", "function": {"name": "get_bill", "parameters": {}}}]


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


def _chat(client: TestClient, **body: Any) -> Any:
    body.setdefault("model", "mock")
    return client.post("/v1/chat/completions", json=body)


def _stream_events(response: Any) -> list[dict[str, Any]]:
    events = []
    for line in response.text.splitlines():
        if line.startswith("data: ") and line != "data: [DONE]":
            events.append(json.loads(line[6:]))
    return events


def test_records_every_request(client: TestClient) -> None:
    _chat(client, messages=[{"role": "user", "content": "hello"}])
    inspected = client.get("/_inspect").json()
    assert inspected["count"] == 1
    assert inspected["requests"][0]["body"]["messages"][0]["content"] == "hello"


def test_router_prompt_returns_route(client: TestClient) -> None:
    response = _chat(
        client,
        messages=[
            {"role": "system", "content": "You are the TelcoNova router."},
            {"role": "user", "content": "Why is my bill so high?"},
        ],
    )
    assert response.json()["choices"][0]["message"]["content"] == "billing"


def test_offers_tool_call_when_tool_matches(client: TestClient) -> None:
    response = _chat(client, messages=[{"role": "user", "content": "show my bill"}], tools=TOOLS)
    choice = response.json()["choices"][0]
    assert choice["finish_reason"] == "tool_calls"
    assert choice["message"]["tool_calls"][0]["function"]["name"] == "get_bill"


def test_summarises_tool_result(client: TestClient) -> None:
    messages = [
        {"role": "user", "content": "show my bill"},
        {"role": "tool", "tool_call_id": "c1", "content": '{"amount_eur": 42}'},
    ]
    content = _chat(client, messages=messages).json()["choices"][0]["message"]["content"]
    assert "amount_eur" in content


def test_down_returns_503_but_still_records(client: TestClient) -> None:
    client.post("/_admin/down", json={"down": True})
    response = _chat(client, messages=[{"role": "user", "content": "hi"}])
    assert response.status_code == 503
    assert client.get("/_inspect").json()["count"] == 1


def test_scripted_stream_uses_exact_chunks(client: TestClient) -> None:
    client.post("/_admin/script", json={"responses": [{"chunks": ["call +4915", "123456789"]}]})
    response = _chat(
        client,
        messages=[{"role": "user", "content": "x"}],
        stream=True,
        stream_options={"include_usage": True},
    )
    events = _stream_events(response)
    contents = [e["choices"][0]["delta"].get("content") for e in events if e["choices"]]
    assert "call +4915" in contents and "123456789" in contents
    assert events[-1]["usage"]["completion_tokens"] >= 1


def test_streamed_tool_call(client: TestClient) -> None:
    response = _chat(
        client, messages=[{"role": "user", "content": "my bill"}], tools=TOOLS, stream=True
    )
    deltas = [e["choices"][0]["delta"] for e in _stream_events(response) if e["choices"]]
    assert any("tool_calls" in d for d in deltas)


def test_reset_clears_state(client: TestClient) -> None:
    client.post("/_admin/down", json={"down": True})
    _chat(client, messages=[{"role": "user", "content": "hi"}])
    client.post("/_admin/reset")
    assert client.get("/_inspect").json()["count"] == 0
    assert client.get("/_admin/down").json() == {"down": False}

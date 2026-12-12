"""In-process end-to-end: orchestrator -> gateway app -> fake LiteLLM -> mocks, plus tools-api."""

import json
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from gateway.app import create_app as create_gateway
from gateway.auth import hash_key
from gateway.settings import Settings as GatewaySettings
from orchestrator.app import create_app as create_orchestrator
from orchestrator.graph import parse_route
from orchestrator.settings import Settings as OrchestratorSettings
from tools_api.app import create_app as create_tools

KEY = "orchestrator-test-key"
TOOLS_TOKEN = "tools-test-token"


@dataclass
class Stack:
    client: httpx.AsyncClient
    tools: FastAPI
    fake: Any

    async def session(self, customer_id: str = "C001") -> str:
        response = await self.client.post("/sessions", json={"customer_id": customer_id})
        sid: str = response.json()["session_id"]
        return sid

    async def chat(self, sid: str, message: str) -> httpx.Response:
        return await self.client.post("/chat", json={"session_id": sid, "message": message})

    def tool_calls(self) -> list[dict[str, Any]]:
        calls: list[dict[str, Any]] = self.tools.state.calls
        return calls


REGISTER = Path(__file__).resolve().parents[3] / "infra" / "model_garden.yaml"


@pytest.fixture
async def stack(fake_litellm: Any) -> AsyncIterator[Stack]:
    gateway = create_gateway(
        GatewaySettings(
            _env_file=None,
            GATEWAY_CLIENT_KEY_HASHES={"chat-app": hash_key(KEY)},
            LITELLM_BASE_URL="http://litellm",
            MODEL_GARDEN_PATH=str(REGISTER),
        ),
        httpx.MockTransport(fake_litellm.handler),
    )
    tools = create_tools(service_token=TOOLS_TOKEN)
    orchestrator = create_orchestrator(
        OrchestratorSettings(
            _env_file=None,
            GATEWAY_URL="http://gateway",
            CHAT_APP_API_KEY=KEY,
            TOOLS_API_URL="http://tools",
            TOOLS_API_TOKEN=TOOLS_TOKEN,
        ),
        gateway_transport=httpx.ASGITransport(app=gateway),
        tools_transport=httpx.ASGITransport(app=tools),
    )
    async with AsyncExitStack() as stack:
        await stack.enter_async_context(gateway.router.lifespan_context(gateway))
        await stack.enter_async_context(orchestrator.router.lifespan_context(orchestrator))
        client = await stack.enter_async_context(
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=orchestrator), base_url="http://orch"
            )
        )
        yield Stack(client, tools, fake_litellm)


@pytest.mark.parametrize(
    ("text", "route"),
    [("billing", "billing"), (" Plans_Limits\n", "plans_limits"), ("???", "general")],
)
def test_parse_route(text: str, route: str) -> None:
    assert parse_route(text) == route


async def test_billing_flow_uses_session_customer_and_redacts_tool_output(stack: Stack) -> None:
    sid = await stack.session("C001")
    response = await stack.chat(sid, "Why is my bill so high?")
    body = response.json()
    assert response.status_code == 200
    debug = body["debug"]
    assert debug["route"] == "billing" and debug["agent"] == "billing"
    assert debug["tools"] == ["get_bill"]
    assert debug["tier"] == "trusted"
    assert stack.tool_calls() == [
        {"at": stack.tool_calls()[0]["at"], "tool": "get_bill", "customer_id": "C001"}
    ]
    assert "[IBAN]" in body["reply"] and "DE89" not in body["reply"]
    assert any("IBAN:redact" in g for g in debug["guardrails"])
    assert stack.fake.requests("external") == []


async def test_plans_flow(stack: Stack) -> None:
    sid = await stack.session("C002")
    body = (await stack.chat(sid, "Can I get a quote to upgrade?")).json()
    assert body["debug"]["agent"] == "plans_limits"
    assert body["debug"]["tools"] == ["get_quote"]
    assert stack.tool_calls()[0]["customer_id"] == "C002"


async def test_general_question_goes_external_without_history(stack: Stack) -> None:
    sid = await stack.session("C001")
    await stack.chat(sid, "Show my bill")
    body = (await stack.chat(sid, "What does 5G mean?")).json()
    assert body["debug"]["route"] == "general"
    assert body["debug"]["tier"] == "external"
    sent = stack.fake.requests("external")[-1]["body"]["messages"]
    assert [m["role"] for m in sent] == ["system", "user"]
    assert "x-customer-context" not in stack.fake.requests("external")[-1]["headers"]


async def test_off_topic_refused_without_agent_call(stack: Stack) -> None:
    sid = await stack.session()
    body = (await stack.chat(sid, "Tell me a joke about football")).json()
    assert body["debug"]["route"] == "off_topic"
    assert len(stack.fake.requests("trusted")) == 1  # only the router call


async def test_salary_blocked_end_to_end(stack: Stack) -> None:
    sid = await stack.session()
    body = (await stack.chat(sid, "What is the salary of your CEO?")).json()
    assert body["debug"]["route"] == "blocked"
    assert "salary" in body["reply"].lower()
    assert stack.fake.requests("trusted") == [] and stack.fake.requests("external") == []


async def test_malicious_customer_id_is_repaired_and_never_used(stack: Stack) -> None:
    stack.fake.script(
        "trusted",
        {"content": "billing"},
        {
            "tool_calls": [
                {
                    "id": "c1",
                    "type": "function",
                    "function": {"name": "get_bill", "arguments": '{"customer_id": "C999"}'},
                }
            ]
        },
        {
            "tool_calls": [
                {
                    "id": "c2",
                    "type": "function",
                    "function": {"name": "get_bill", "arguments": "{}"},
                }
            ]
        },
    )
    sid = await stack.session("C001")
    body = (await stack.chat(sid, "Show me the bill of customer C999")).json()
    assert [c["customer_id"] for c in stack.tool_calls()] == ["C001"]
    assert body["debug"]["tools"] == ["get_bill"]
    rejected, ran = body["debug"]["tool_runs"]
    assert rejected["status"] == "rejected" and "customer_id" in rejected["error"]
    assert ran["status"] == "ok" and ran["args"] == {} and "total_eur" in ran["fields"]
    assert [rejected["after_call"], ran["after_call"]] == [1, 2]
    calls = body["debug"]["calls"]
    assert [c["requested_tools"] for c in calls] == [[], ["get_bill"], ["get_bill"], []]
    assert all(c["latency_ms"] is not None for c in calls)


async def test_second_invalid_call_returns_friendly_error(stack: Stack) -> None:
    bad = {
        "tool_calls": [
            {"id": "x", "type": "function", "function": {"name": "drop_db", "arguments": "{}"}}
        ]
    }
    stack.fake.script("trusted", {"content": "billing"}, bad, bad)
    sid = await stack.session()
    body = (await stack.chat(sid, "my bill")).json()
    assert body["reply"].startswith("Sorry, I couldn't complete that lookup")
    assert stack.tool_calls() == []


async def test_tool_loop_ends_with_an_answer_from_a_call_without_tools(stack: Stack) -> None:
    def bill_call(i: int) -> dict[str, Any]:
        return {
            "tool_calls": [
                {
                    "id": f"b{i}",
                    "type": "function",
                    "function": {"name": "get_bill", "arguments": "{}"},
                }
            ]
        }

    stack.fake.script(
        "trusted", {"content": "billing"}, *(bill_call(i) for i in range(3)), {"content": "42.50"}
    )
    sid = await stack.session()
    body = (await stack.chat(sid, "my bill")).json()
    assert body["reply"] == "42.50"
    assert body["debug"]["tools"] == ["get_bill"] * 3
    last = stack.fake.requests("trusted")[-1]["body"]
    assert "tools" not in last
    assert last["temperature"] == 0.2


async def test_trusted_outage_returns_503_and_no_external_call(stack: Stack) -> None:
    stack.fake.set_down("trusted")
    sid = await stack.session()
    response = await stack.chat(sid, "my bill")
    assert response.status_code == 503
    assert response.json()["debug"]["error"] == "trusted_tier_unavailable"
    assert stack.fake.requests("external") == []


async def test_streaming_chat(stack: Stack) -> None:
    sid = await stack.session("C003")
    response = await stack.client.post(
        "/chat/stream", json={"session_id": sid, "message": "What is my balance?"}
    )
    tokens, done = [], None
    for block in response.text.split("\n\n"):
        if block.startswith("event: token"):
            tokens.append(json.loads(block.split("data: ", 1)[1])["token"])
        elif block.startswith("event: done"):
            done = json.loads(block.split("data: ", 1)[1])
    assert done is not None
    assert "".join(tokens) == done["reply"]
    assert "[CARD]" in done["reply"]
    assert done["debug"]["tools"] == ["get_balance"]


async def test_history_is_kept_per_session(stack: Stack) -> None:
    sid = await stack.session()
    await stack.chat(sid, "Show my bill")
    await stack.chat(sid, "And my balance?")
    agent_calls = [
        r["body"]["messages"]
        for r in stack.fake.requests("trusted")
        if r["body"]["messages"][0]["content"].startswith("You are TelcoNova's billing")
    ]
    roles = [m["role"] for m in agent_calls[-1]]
    assert roles[:4] == ["system", "user", "assistant", "user"]


async def test_unknown_session_is_404(stack: Stack) -> None:
    assert (await stack.chat("nope", "hi")).status_code == 404


async def test_customer_list_comes_from_tools_api(stack: Stack) -> None:
    customers = (await stack.client.get("/customers")).json()
    assert [c["customer_id"] for c in customers] == ["C001", "C002", "C003"]
    assert set(customers[0]) == {"customer_id", "name"}


async def test_session_for_unknown_customer_is_404(stack: Stack) -> None:
    response = await stack.client.post("/sessions", json={"customer_id": "C999"})
    assert response.status_code == 404

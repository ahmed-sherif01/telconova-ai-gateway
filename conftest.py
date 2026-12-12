"""Shared test fixtures: an in-process stand-in for LiteLLM backed by two mock models."""

import json
from dataclasses import dataclass, field
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from mock_llm.app import create_app as create_mock
from mock_llm.behaviour import ScriptedResponse


@dataclass
class FakeLiteLLM:
    """Routes by model group to the matching mock and sets x-litellm-model-id like LiteLLM."""

    mocks: dict[str, FastAPI] = field(
        default_factory=lambda: {t: create_mock(tier=t) for t in ("trusted", "external")}
    )
    served_by_override: str | None = None

    def requests(self, tier: str) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = self.mocks[tier].state.mock.requests
        return result

    def set_down(self, tier: str, down: bool = True) -> None:
        self.mocks[tier].state.mock.down = down

    def script(self, tier: str, *responses: dict[str, Any]) -> None:
        self.mocks[tier].state.mock.script.extend(ScriptedResponse(**r) for r in responses)

    async def handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health/liveliness":
            return httpx.Response(200, json="I'm alive!")
        body = request.read()
        tier = json.loads(body)["model"]
        transport = httpx.ASGITransport(app=self.mocks[tier])
        async with httpx.AsyncClient(transport=transport, base_url="http://mock") as client:
            upstream = await client.post(
                "/v1/chat/completions", content=body, headers=dict(request.headers)
            )
        headers = {
            "content-type": upstream.headers["content-type"],
            "x-litellm-model-id": self.served_by_override or tier,
        }
        return httpx.Response(upstream.status_code, content=upstream.content, headers=headers)


@pytest.fixture
def fake_litellm() -> FakeLiteLLM:
    return FakeLiteLLM()

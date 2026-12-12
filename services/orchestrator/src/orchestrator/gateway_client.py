import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import httpx

from common.context import get_request_id


class GatewayError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


@dataclass
class LLMResult:
    content: str = ""
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    alias: str = ""
    tier: str | None = None
    routing_reason: str | None = None
    guardrails: list[str] = field(default_factory=list)
    latency_ms: float | None = None

    def debug(self, purpose: str) -> dict[str, Any]:
        return {
            "purpose": purpose,
            "alias": self.alias,
            "tier": self.tier,
            "routing_reason": self.routing_reason,
            "guardrails": self.guardrails,
            "latency_ms": self.latency_ms,
            "requested_tools": [
                (call.get("function") or {}).get("name", "") for call in self.tool_calls
            ],
        }


def _guardrails(header: str | None) -> list[str]:
    return [g for g in (header or "").split(",") if g]


class GatewayClient:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        timeout_s: float,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._client = httpx.AsyncClient(
            base_url=base_url,
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=timeout_s,
            transport=transport,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    def _headers(self, customer_context: bool) -> dict[str, str]:
        headers = {}
        if request_id := get_request_id():
            headers["X-Request-ID"] = request_id
        if customer_context:
            headers["X-Customer-Context"] = "session"
        return headers

    @staticmethod
    def _raise_for(response: httpx.Response, body: bytes) -> None:
        try:
            error = json.loads(body)["error"]
            code, message = error.get("code", "gateway_error"), error.get("message", "")
        except (ValueError, KeyError, TypeError):
            code, message = "gateway_error", "Gateway error"
        raise GatewayError(response.status_code, code, message)

    async def chat(
        self,
        alias: str,
        messages: list[dict[str, Any]],
        *,
        customer_context: bool,
        tools: list[dict[str, Any]] | None = None,
        temperature: float | None = None,
        on_token: Callable[[str], None] | None = None,
    ) -> LLMResult:
        """Call the gateway; when `on_token` is given, stream and forward content deltas."""
        body: dict[str, Any] = {"model": alias, "messages": messages}
        if tools:
            body["tools"] = tools
        if temperature is not None:
            body["temperature"] = temperature
        headers = self._headers(customer_context)
        started = time.perf_counter()

        def elapsed() -> float:
            return round((time.perf_counter() - started) * 1000, 1)

        if on_token is None:
            response = await self._client.post("/v1/chat/completions", json=body, headers=headers)
            if response.status_code != 200:
                self._raise_for(response, response.content)
            message = response.json()["choices"][0]["message"]
            return LLMResult(
                content=message.get("content") or "",
                tool_calls=message.get("tool_calls") or [],
                alias=alias,
                tier=response.headers.get("x-telconova-tier"),
                routing_reason=response.headers.get("x-telconova-routing-reason"),
                guardrails=_guardrails(response.headers.get("x-telconova-guardrails")),
                latency_ms=elapsed(),
            )

        body["stream"] = True
        request = self._client.build_request(
            "POST", "/v1/chat/completions", json=body, headers=headers
        )
        response = await self._client.send(request, stream=True)
        try:
            if response.status_code != 200:
                self._raise_for(response, await response.aread())
            result = LLMResult(
                alias=alias,
                tier=response.headers.get("x-telconova-tier"),
                routing_reason=response.headers.get("x-telconova-routing-reason"),
                guardrails=_guardrails(response.headers.get("x-telconova-guardrails")),
            )
            parts: list[str] = []
            async for line in response.aiter_lines():
                if not line.startswith("data: {"):
                    continue
                event = json.loads(line[6:])
                if "error" in event:
                    raise GatewayError(502, "stream_interrupted", event["error"].get("message", ""))
                for choice in event.get("choices") or []:
                    delta = choice.get("delta") or {}
                    if delta.get("content"):
                        parts.append(delta["content"])
                        on_token(delta["content"])
                    if delta.get("tool_calls"):
                        result.tool_calls.extend(delta["tool_calls"])
            result.content = "".join(parts)
            result.latency_ms = elapsed()
            return result
        finally:
            await response.aclose()

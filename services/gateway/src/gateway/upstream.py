"""LiteLLM client that verifies the serving tier and never falls back across tiers."""

import logging
from typing import Any

import httpx

from common.schemas import Tier

logger = logging.getLogger(__name__)

MODEL_ID_HEADER = "x-litellm-model-id"


class UpstreamError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


class TierUnavailable(UpstreamError):
    def __init__(self, tier: Tier, detail: str) -> None:
        super().__init__(
            503,
            f"{tier.value}_tier_unavailable",
            f"The {tier.value} model tier is unavailable right now. "
            "The request was not sent to any other tier. Please retry shortly.",
        )
        self.tier = tier
        self.detail = detail


class LiteLLMClient:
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
            timeout=httpx.Timeout(timeout_s, connect=5.0),
            transport=transport,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def health(self) -> bool:
        try:
            response = await self._client.get("/health/liveliness", timeout=2.0)
        except httpx.HTTPError:
            return False
        return response.status_code == 200

    def _check(self, tier: Tier, response: httpx.Response) -> None:
        if response.status_code >= 500 or response.status_code in (408, 429):
            raise TierUnavailable(tier, f"upstream status {response.status_code}")
        if response.status_code >= 400:
            raise UpstreamError(502, "upstream_rejected", "The model rejected the request.")
        served_by = response.headers.get(MODEL_ID_HEADER)
        if served_by != tier.value:
            logger.error(
                "tier mismatch", extra={"expected_tier": tier.value, "served_by": served_by}
            )
            raise UpstreamError(502, "tier_mismatch", "Upstream served the wrong tier.")

    async def complete(self, tier: Tier, body: dict[str, Any]) -> dict[str, Any]:
        try:
            response = await self._client.post("/v1/chat/completions", json=body)
        except httpx.HTTPError as exc:
            raise TierUnavailable(tier, type(exc).__name__) from exc
        self._check(tier, response)
        result: dict[str, Any] = response.json()
        return result

    async def open_stream(self, tier: Tier, body: dict[str, Any]) -> httpx.Response:
        request = self._client.build_request("POST", "/v1/chat/completions", json=body)
        try:
            response = await self._client.send(request, stream=True)
        except httpx.HTTPError as exc:
            raise TierUnavailable(tier, type(exc).__name__) from exc
        try:
            self._check(tier, response)
        except UpstreamError:
            await response.aclose()
            raise
        return response

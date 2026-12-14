import json
import logging
import time
import uuid
from collections import Counter
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from opentelemetry import trace
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import ValidationError

from common.context import client_var
from common.schemas import Alias, ChatCompletionRequest, Tier
from common.telemetry import setup_telemetry
from gateway.auth import authenticate
from gateway.guardrails import Finding, check_block_rules
from gateway.pipeline import has_tool_messages, last_user_text, redact_completion, redact_messages
from gateway.ratelimit import SlidingWindowLimiter
from gateway.routing.policy import RoutingDecision, RoutingInput, decide_tier
from gateway.routing.register import ModelRegister, load_register
from gateway.routing.resilience import CircuitBreaker, call_tier
from gateway.settings import Settings
from gateway.streaming import StreamTransformer
from gateway.telemetry.audit import audit_guardrail, audit_routing
from gateway.telemetry.langfuse import attach_langfuse, completion_from_sse
from gateway.telemetry.metrics import (
    LLM_COST,
    LLM_LATENCY,
    LLM_REQUESTS,
    LLM_TOKENS,
    LLM_TTFT,
    MODEL_REGISTER_INFO,
    RATE_LIMITED,
    ROUTING_DECISIONS,
    init_series,
)
from gateway.upstream import LiteLLMClient, TierUnavailable, UpstreamError

logger = logging.getLogger(__name__)
tracer = trace.get_tracer("gateway")

_DROP_UPSTREAM_FIELDS = {"metadata", "user"}


def _error(status: int, code: str, message: str, headers: dict[str, str] | None = None) -> Response:
    return JSONResponse(
        {"error": {"message": message, "type": code, "code": code}},
        status_code=status,
        headers=headers,
    )


def _guardrail_header(findings: list[Finding], blocked_rule: str | None = None) -> str:
    parts = [f"{t}:redact:{n}" for t, n in sorted(Counter(f.type for f in findings).items())]
    if blocked_rule:
        parts.append(f"{blocked_rule}:block:1")
    return ",".join(parts)


def _audit_findings(findings: list[Finding], stage: str, decision: RoutingDecision | None) -> None:
    for (ftype, rule), _count in Counter((f.type, f.rule) for f in findings).items():
        audit_guardrail(
            type=ftype,
            action="redact",
            rule=rule,
            stage=stage,
            tier=decision.tier.value if decision else None,
            reason=decision.reason if decision else None,
        )


def _refusal(alias: str, message: str, stream: bool, headers: dict[str, str]) -> Response:
    cid, created = f"chatcmpl-{uuid.uuid4().hex}", int(time.time())
    if not stream:
        return JSONResponse(
            {
                "id": cid,
                "object": "chat.completion",
                "created": created,
                "model": alias,
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": message},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
            },
            headers=headers,
        )

    def chunk(delta: dict[str, Any], finish: str | None) -> str:
        payload = {
            "id": cid,
            "object": "chat.completion.chunk",
            "created": created,
            "model": alias,
            "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
        }
        return f"data: {json.dumps(payload)}\n\n"

    async def events() -> AsyncIterator[str]:
        yield chunk({"role": "assistant", "content": message}, None)
        yield chunk({}, "stop")
        yield "data: [DONE]\n\n"

    return StreamingResponse(events(), media_type="text/event-stream", headers=headers)


def _has_customer_context(request: Request, body: ChatCompletionRequest) -> bool:
    return bool(request.headers.get("x-customer-context", "").strip()) or bool(body.metadata)


def _record_usage(
    decision: RoutingDecision, client: str, alias: str, usage: dict[str, Any] | None
) -> None:
    """Count tokens and the notional cost of one call, priced from the model register."""
    if not usage:
        return
    tier = decision.tier.value
    prompt = int(usage.get("prompt_tokens") or 0)
    completion = int(usage.get("completion_tokens") or 0)
    LLM_TOKENS.labels(tier=tier, type="prompt").inc(prompt)
    LLM_TOKENS.labels(tier=tier, type="completion").inc(completion)
    LLM_COST.labels(client=client, tier=tier, alias=alias, model=decision.model.name).inc(
        decision.model.cost_eur(prompt, completion)
    )


def _export_register(register: ModelRegister) -> None:
    MODEL_REGISTER_INFO.clear()
    for model in register.models:
        MODEL_REGISTER_INFO.labels(
            version=str(register.version),
            model=model.name,
            tier=model.tier.value,
            served_model=model.served_model,
            max_classification=model.max_classification.label,
        ).set(1)


def create_app(
    settings: Settings | None = None, transport: httpx.AsyncBaseTransport | None = None
) -> FastAPI:
    settings = settings or Settings()
    # Fail closed: a missing or invalid register raises here and the gateway does not start.
    register = load_register(settings.model_garden_path)
    _export_register(register)
    init_series({m.tier.value for m in register.models})

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.upstream = LiteLLMClient(
            settings.litellm_base_url,
            settings.litellm_master_key,
            settings.upstream_timeout_s,
            transport=transport,
        )
        yield
        await app.state.upstream.aclose()

    app = FastAPI(title="TelcoNova policy gateway", lifespan=lifespan)
    app.state.register = register
    limiter = SlidingWindowLimiter(settings.rate_limit_per_minute)
    breakers = {
        tier: CircuitBreaker(tier, settings.circuit_failure_threshold, settings.circuit_reset_s)
        for tier in Tier
    }

    def wait_budget(tier: Tier) -> float:
        if tier is Tier.TRUSTED and settings.trusted_outage_mode == "wait":
            return settings.trusted_wait_timeout_s
        return 0.0

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/readyz")
    async def readyz() -> Response:
        ok = await app.state.upstream.health()
        return JSONResponse({"litellm": ok}, status_code=200 if ok else 503)

    @app.get("/metrics")
    def metrics() -> Response:
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    @app.get("/v1/models")
    def models(request: Request) -> Response:
        if authenticate(request.headers.get("authorization"), settings.client_key_hashes) is None:
            return _error(401, "invalid_api_key", "Missing or invalid API key.")
        return JSONResponse(
            {"object": "list", "data": [{"id": a.value, "object": "model"} for a in Alias]}
        )

    @app.post("/v1/chat/completions")
    async def chat_completions(request: Request) -> Response:
        started = time.perf_counter()
        declared = request.headers.get("content-length")
        if declared and declared.isdigit() and int(declared) > settings.max_request_bytes:
            return _error(413, "payload_too_large", "Request body is too large.")
        raw = await request.body()
        if len(raw) > settings.max_request_bytes:
            return _error(413, "payload_too_large", "Request body is too large.")

        client = authenticate(request.headers.get("authorization"), settings.client_key_hashes)
        if client is None:
            return _error(401, "invalid_api_key", "Missing or invalid API key.")
        client_var.set(client)

        if (retry_after := limiter.check(client)) is not None:
            RATE_LIMITED.labels(client=client).inc()
            return _error(
                429, "rate_limited", "Too many requests.", {"Retry-After": str(retry_after)}
            )

        try:
            body = ChatCompletionRequest.model_validate_json(raw)
        except ValidationError:
            return _error(400, "invalid_request", "Request body is not a valid chat completion.")

        alias = body.model
        if alias not in {a.value for a in Alias}:
            return _error(404, "model_not_found", f"Unknown model alias. Use one of: {list(Alias)}")

        messages = [m.model_dump(exclude_none=True) for m in body.messages]

        block = check_block_rules([last_user_text(messages)])
        if block is not None:
            audit_guardrail(
                type="SALARY",
                action="block",
                rule=block.rule,
                stage="input",
                tier=None,
                reason=None,
            )
            LLM_REQUESTS.labels(alias=alias, tier="none", client=client, status="blocked").inc()
            headers = {"x-telconova-guardrails": _guardrail_header([], block.rule)}
            return _refusal(alias, block.message, body.stream, headers)

        redacted, input_findings = redact_messages(messages)
        decision = decide_tier(
            RoutingInput(
                alias=alias,
                has_customer_context=_has_customer_context(request, body),
                has_tool_messages=has_tool_messages(messages),
                guardrail_findings=len(input_findings),
            ),
            register,
        )
        tier = decision.tier
        ROUTING_DECISIONS.labels(tier=tier.value, reason=decision.reason).inc()
        audit_routing(
            alias=alias,
            tier=tier.value,
            reason=decision.reason,
            model=decision.model.name,
            classification=decision.classification.label,
        )
        _audit_findings(input_findings, "input", decision)

        span = trace.get_current_span()
        span.set_attribute("telconova.alias", alias)
        span.set_attribute("telconova.tier", tier.value)
        span.set_attribute("telconova.routing_reason", decision.reason)
        span.set_attribute("telconova.model", decision.model.name)
        span.set_attribute("telconova.classification", decision.classification.label)
        if settings.langfuse_enabled:
            attach_langfuse(
                span,
                alias=alias,
                tier=tier.value,
                reason=decision.reason,
                client=client,
                prompt=redacted,
            )

        upstream_body = body.model_dump(exclude_none=True, exclude=_DROP_UPSTREAM_FIELDS)
        upstream_body["model"] = decision.model.upstream
        upstream_body["messages"] = redacted
        if body.stream:
            upstream_body["stream_options"] = {"include_usage": True}

        headers = {
            "x-telconova-tier": tier.value,
            "x-telconova-routing-reason": decision.reason,
            "x-telconova-model": decision.model.name,
            "x-telconova-guardrails": _guardrail_header(input_findings),
        }
        upstream: LiteLLMClient = app.state.upstream

        def fail(exc: UpstreamError) -> Response:
            LLM_REQUESTS.labels(alias=alias, tier=tier.value, client=client, status=exc.code).inc()
            logger.warning(
                "upstream failure",
                extra={"tier": tier.value, "code": exc.code, "detail": getattr(exc, "detail", "")},
            )
            return _error(exc.status, exc.code, exc.message, headers)

        if not body.stream:
            try:
                result = await call_tier(
                    tier,
                    breakers[tier],
                    lambda: upstream.complete(tier, upstream_body),
                    wait_budget(tier),
                )
            except UpstreamError as exc:
                return fail(exc)
            output_findings = redact_completion(result)
            _audit_findings(output_findings, "output", decision)
            result["model"] = alias
            if settings.langfuse_enabled:
                attach_langfuse(
                    span,
                    alias=alias,
                    tier=tier.value,
                    reason=decision.reason,
                    client=client,
                    completion=result.get("choices", []),
                    usage=result.get("usage"),
                )
            _record_usage(decision, client, alias, result.get("usage"))
            LLM_LATENCY.labels(alias=alias, tier=tier.value).observe(time.perf_counter() - started)
            LLM_REQUESTS.labels(alias=alias, tier=tier.value, client=client, status="ok").inc()
            headers["x-telconova-guardrails"] = _guardrail_header(input_findings + output_findings)
            return JSONResponse(result, headers=headers)

        try:
            stream = await call_tier(
                tier,
                breakers[tier],
                lambda: upstream.open_stream(tier, upstream_body),
                wait_budget(tier),
            )
        except UpstreamError as exc:
            return fail(exc)

        async def relay() -> AsyncIterator[str]:
            transformer = StreamTransformer(alias)
            status = "ok"
            emitted: list[str] = []
            try:
                async for line in stream.aiter_lines():
                    for event in transformer.process_line(line):
                        if settings.langfuse_enabled:
                            emitted.append(event)
                        yield event
            except (httpx.HTTPError, TierUnavailable):
                status = "stream_interrupted"
                yield 'data: {"error": {"message": "stream interrupted", "type": "upstream"}}\n\n'
            finally:
                await stream.aclose()
                _audit_findings(transformer.findings, "output", decision)
                _record_usage(decision, client, alias, transformer.usage)
                if settings.langfuse_enabled:
                    attach_langfuse(
                        span,
                        alias=alias,
                        tier=tier.value,
                        reason=decision.reason,
                        client=client,
                        completion=completion_from_sse(emitted),
                        usage=transformer.usage,
                    )
                if transformer.first_token_at is not None:
                    LLM_TTFT.labels(tier=tier.value).observe(transformer.first_token_at - started)
                LLM_LATENCY.labels(alias=alias, tier=tier.value).observe(
                    time.perf_counter() - started
                )
                LLM_REQUESTS.labels(
                    alias=alias, tier=tier.value, client=client, status=status
                ).inc()

        return StreamingResponse(relay(), media_type="text/event-stream", headers=headers)

    return app


def build() -> FastAPI:
    """Uvicorn entry point: `uvicorn --factory gateway.app:build`."""
    app = create_app()
    setup_telemetry("gateway", app)
    return app

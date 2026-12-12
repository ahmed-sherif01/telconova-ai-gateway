import asyncio
import json
import logging
import os
import time
import uuid
from collections import deque
from collections.abc import AsyncIterator
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel

from common.telemetry import setup_telemetry
from mock_llm.behaviour import ScriptedResponse, default_reply

logger = logging.getLogger(__name__)

TIER = os.environ.get("MOCK_TIER", "trusted")
MODEL_NAME = os.environ.get("MOCK_MODEL_NAME", f"mock-{TIER}")
STREAM_CHUNK_CHARS = int(os.environ.get("MOCK_STREAM_CHUNK_CHARS", "4"))
STREAM_DELAY_S = float(os.environ.get("MOCK_STREAM_DELAY_S", "0.005"))
_RECORDED_HEADERS = ("x-request-id", "traceparent", "x-customer-context")


class MockState:
    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.script: deque[ScriptedResponse] = deque()
        self.down = False

    def reset(self) -> None:
        self.requests.clear()
        self.script.clear()
        self.down = False


class DownToggle(BaseModel):
    down: bool = True


class ScriptBody(BaseModel):
    responses: list[ScriptedResponse]


def _usage(body: dict[str, Any], completion: str) -> dict[str, int]:
    prompt_tokens = sum(len(str(m.get("content") or "").split()) for m in body.get("messages", []))
    completion_tokens = max(1, len(completion.split()))
    return {
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": prompt_tokens + completion_tokens,
    }


def _completion(body: dict[str, Any], reply: ScriptedResponse, model: str) -> dict[str, Any]:
    message: dict[str, Any] = {"role": "assistant", "content": reply.content}
    if reply.tool_calls:
        message["tool_calls"] = reply.tool_calls
    return {
        "id": f"chatcmpl-{uuid.uuid4().hex}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": model,
        "choices": [
            {
                "index": 0,
                "message": message,
                "finish_reason": "tool_calls" if reply.tool_calls else "stop",
            }
        ],
        "usage": _usage(body, reply.content or ""),
    }


async def _stream(
    body: dict[str, Any], reply: ScriptedResponse, model: str
) -> AsyncIterator[bytes]:
    cid = f"chatcmpl-{uuid.uuid4().hex}"
    created = int(time.time())

    def chunk(delta: dict[str, Any], finish: str | None = None) -> bytes:
        payload = {
            "id": cid,
            "object": "chat.completion.chunk",
            "created": created,
            "model": model,
            "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
        }
        return f"data: {json.dumps(payload)}\n\n".encode()

    yield chunk({"role": "assistant", "content": ""})
    if reply.tool_calls:
        calls = [{"index": i, **call} for i, call in enumerate(reply.tool_calls)]
        yield chunk({"tool_calls": calls})
        yield chunk({}, "tool_calls")
    else:
        text = reply.content or ""
        pieces = reply.chunks or [
            text[i : i + STREAM_CHUNK_CHARS] for i in range(0, len(text), STREAM_CHUNK_CHARS)
        ]
        for piece in pieces:
            await asyncio.sleep(STREAM_DELAY_S)
            yield chunk({"content": piece})
        yield chunk({}, "stop")

    if (body.get("stream_options") or {}).get("include_usage"):
        usage = {
            "id": cid,
            "object": "chat.completion.chunk",
            "created": created,
            "model": model,
            "choices": [],
            "usage": _usage(body, "".join(reply.chunks or [reply.content or ""])),
        }
        yield f"data: {json.dumps(usage)}\n\n".encode()
    yield b"data: [DONE]\n\n"


def create_app(tier: str = TIER, model_name: str | None = None) -> FastAPI:
    model = model_name or (MODEL_NAME if tier == TIER else f"mock-{tier}")
    app = FastAPI(title=f"mock-llm ({tier})")
    state = MockState()
    app.state.mock = state

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok", "tier": tier}

    @app.get("/v1/models")
    def models() -> dict[str, Any]:
        return {"object": "list", "data": [{"id": model, "object": "model"}]}

    @app.post("/v1/chat/completions", response_model=None)
    async def chat(request: Request) -> JSONResponse | StreamingResponse:
        body: dict[str, Any] = await request.json()
        headers = {h: request.headers[h] for h in _RECORDED_HEADERS if h in request.headers}
        state.requests.append({"received_at": time.time(), "headers": headers, "body": body})
        if state.down:
            return JSONResponse(
                {"error": {"message": f"{tier} model unavailable", "type": "service_unavailable"}},
                status_code=503,
            )

        reply = state.script.popleft() if state.script else default_reply(body, tier)
        if reply.status_code != 200:
            return JSONResponse(
                {"error": {"message": "scripted error", "type": "scripted"}},
                status_code=reply.status_code,
            )
        if body.get("stream"):
            return StreamingResponse(_stream(body, reply, model), media_type="text/event-stream")
        return JSONResponse(_completion(body, reply, model))

    @app.get("/_inspect")
    def inspect() -> dict[str, Any]:
        return {"tier": tier, "count": len(state.requests), "requests": state.requests}

    @app.delete("/_inspect")
    def clear_inspect() -> dict[str, int]:
        state.requests.clear()
        return {"count": 0}

    @app.get("/_admin/down")
    def get_down() -> dict[str, bool]:
        return {"down": state.down}

    @app.post("/_admin/down")
    def set_down(toggle: DownToggle) -> dict[str, bool]:
        state.down = toggle.down
        logger.warning("outage toggled", extra={"tier": tier, "down": state.down})
        return {"down": state.down}

    @app.post("/_admin/script")
    def push_script(script: ScriptBody) -> dict[str, int]:
        state.script.extend(script.responses)
        return {"queued": len(state.script)}

    @app.post("/_admin/reset")
    def reset() -> dict[str, str]:
        state.reset()
        return {"status": "reset"}

    return app


def build() -> FastAPI:
    """Uvicorn entry point: `uvicorn --factory mock_llm.app:build`."""
    app = create_app()
    setup_telemetry(f"mock-llm-{TIER}", app)
    return app

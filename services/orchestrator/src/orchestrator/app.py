import json
import logging
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from common.context import get_request_id
from common.telemetry import setup_telemetry
from orchestrator.gateway_client import GatewayClient, GatewayError
from orchestrator.graph import UNAVAILABLE_REPLY, ChatState, build_graph
from orchestrator.sessions import Session, SessionStore
from orchestrator.settings import Settings
from orchestrator.tools import ToolsClient

logger = logging.getLogger(__name__)

AGENTS = {"billing", "plans_limits"}


class NewSession(BaseModel):
    customer_id: str = Field(pattern=r"^C\d{3}$")


class ChatRequest(BaseModel):
    session_id: str
    message: str = Field(min_length=1, max_length=4000)


def _debug(state: dict[str, Any], started: float, error: str | None = None) -> dict[str, Any]:
    calls: list[dict[str, Any]] = state.get("calls", [])
    final = calls[-1] if calls else {}
    guardrails = sorted({g for c in calls for g in c.get("guardrails", [])})
    route = state.get("route")
    return {
        "request_id": get_request_id(),
        "route": route,
        "agent": route if route in AGENTS else None,
        "tools": state.get("tools_used", []),
        "tool_runs": state.get("tool_runs", []),
        "customer_id": state.get("customer_id"),
        "alias": final.get("alias"),
        "tier": final.get("tier"),
        "routing_reason": final.get("routing_reason"),
        "guardrails": guardrails,
        "latency_ms": round((time.perf_counter() - started) * 1000, 1),
        "calls": calls,
        "error": error,
    }


def create_app(
    settings: Settings | None = None,
    gateway_transport: httpx.AsyncBaseTransport | None = None,
    tools_transport: httpx.AsyncBaseTransport | None = None,
) -> FastAPI:
    settings = settings or Settings()
    sessions = SessionStore(settings.history_turns)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        gateway = GatewayClient(
            settings.gateway_url,
            settings.gateway_api_key,
            settings.request_timeout_s,
            transport=gateway_transport,
        )
        tools = ToolsClient(
            settings.tools_api_url, settings.tools_api_token, transport=tools_transport
        )
        app.state.tools = tools
        app.state.graph = build_graph(gateway, tools)
        yield
        await gateway.aclose()
        await tools.aclose()

    app = FastAPI(title="TelcoNova orchestrator", lifespan=lifespan)
    app.state.sessions = sessions

    def session_for(session_id: str) -> Session:
        session = sessions.get(session_id)
        if session is None:
            raise HTTPException(404, "unknown session")
        return session

    def initial_state(session: Session, message: str, stream: bool) -> ChatState:
        return {
            "session_id": session.session_id,
            "customer_id": session.customer_id,
            "message": message,
            "history": session.history(),
            "stream": stream,
            "calls": [],
            "tools_used": [],
            "tool_runs": [],
        }

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/customers")
    async def list_customers() -> list[dict[str, str]]:
        """Demo login picker: IDs and display names only."""
        customers: list[dict[str, str]] = await app.state.tools.customers()
        return customers

    @app.post("/sessions")
    async def create_session(body: NewSession) -> dict[str, str]:
        known = {c["customer_id"] for c in await app.state.tools.customers()}
        if body.customer_id not in known:
            raise HTTPException(404, "unknown customer")
        session = sessions.create(body.customer_id)
        return {"session_id": session.session_id, "customer_id": session.customer_id}

    @app.post("/chat")
    async def chat(body: ChatRequest) -> JSONResponse:
        started = time.perf_counter()
        session = session_for(body.session_id)
        try:
            state = await app.state.graph.ainvoke(initial_state(session, body.message, False))
        except GatewayError as exc:
            logger.warning("gateway error", extra={"code": exc.code, "status": exc.status})
            return JSONResponse(
                {"reply": UNAVAILABLE_REPLY, "debug": _debug({}, started, exc.code)},
                status_code=503 if exc.status == 503 else 502,
            )
        sessions.record(session.session_id, body.message, state["reply"])
        return JSONResponse({"reply": state["reply"], "debug": _debug(state, started)})

    @app.post("/chat/stream")
    async def chat_stream(body: ChatRequest) -> StreamingResponse:
        started = time.perf_counter()
        session = session_for(body.session_id)

        def sse(event: str, data: dict[str, Any]) -> str:
            return f"event: {event}\ndata: {json.dumps(data)}\n\n"

        async def events() -> AsyncIterator[str]:
            state: dict[str, Any] = {}
            try:
                async for mode, chunk in app.state.graph.astream(
                    initial_state(session, body.message, True), stream_mode=["custom", "values"]
                ):
                    if mode == "custom" and "token" in chunk:
                        yield sse("token", {"token": chunk["token"]})
                    elif mode == "values":
                        state = chunk
            except GatewayError as exc:
                logger.warning("gateway error", extra={"code": exc.code, "status": exc.status})
                yield sse("token", {"token": UNAVAILABLE_REPLY})
                debug = _debug({}, started, exc.code)
                yield sse("done", {"reply": UNAVAILABLE_REPLY, "debug": debug})
                return
            sessions.record(session.session_id, body.message, state.get("reply", ""))
            yield sse("done", {"reply": state.get("reply", ""), "debug": _debug(state, started)})

        return StreamingResponse(events(), media_type="text/event-stream")

    return app


def build() -> FastAPI:
    """Uvicorn entry point: `uvicorn --factory orchestrator.app:build`."""
    app = create_app()
    setup_telemetry("orchestrator", app)
    return app

import json
import logging

from fastapi import FastAPI
from fastapi.testclient import TestClient

from common.context import get_request_id
from common.logging import JsonFormatter
from common.request_id import RequestIdMiddleware, resolve_request_id


def _app() -> FastAPI:
    app = FastAPI()
    app.add_middleware(RequestIdMiddleware)

    @app.get("/echo")
    def echo() -> dict[str, str | None]:
        return {"request_id": get_request_id()}

    return app


def test_generates_request_id_when_missing() -> None:
    response = TestClient(_app()).get("/echo")
    rid = response.headers["x-request-id"]
    assert len(rid) == 32
    assert response.json()["request_id"] == rid


def test_keeps_valid_incoming_request_id() -> None:
    response = TestClient(_app()).get("/echo", headers={"X-Request-ID": "abc-123"})
    assert response.headers["x-request-id"] == "abc-123"


def test_rejects_malformed_incoming_request_id() -> None:
    assert resolve_request_id("bad id\nwith newline") != "bad id\nwith newline"


def test_json_formatter_includes_request_id_and_extras() -> None:
    from common.context import request_id_var

    token = request_id_var.set("rid-1")
    try:
        record = logging.LogRecord("x", logging.INFO, __file__, 1, "hello", None, None)
        record.tier = "trusted"
        payload = json.loads(JsonFormatter("svc").format(record))
    finally:
        request_id_var.reset(token)
    assert payload["request_id"] == "rid-1"
    assert payload["tier"] == "trusted"
    assert payload["service"] == "svc"

"""Deterministic default replies, so the full stack is demoable without a real model."""

import json
import re
import uuid
from typing import Any

from pydantic import BaseModel, Field

ROUTER_MARKER = "telconova router"
ROUTES = ("billing", "plans_limits", "general", "off_topic")

_ROUTE_KEYWORDS: list[tuple[str, tuple[str, ...]]] = [
    ("billing", ("bill", "invoice", "balance", "charge", "paid", "payment", "owe")),
    ("plans_limits", ("plan", "limit", "quote", "upgrade", "credit", "data", "roaming")),
    ("off_topic", ("weather", "football", "recipe", "joke", "movie", "poem", "stock")),
]

_TOOL_KEYWORDS: list[tuple[str, tuple[str, ...]]] = [
    ("get_balance", ("balance", "owe")),
    ("get_bill", ("bill", "invoice", "charge")),
    ("get_quote", ("quote", "upgrade", "price")),
    ("get_credit_limit", ("credit", "limit")),
]


class ScriptedResponse(BaseModel):
    """A canned reply returned for the next request instead of the default behaviour."""

    content: str | None = None
    tool_calls: list[dict[str, Any]] | None = None
    chunks: list[str] | None = Field(
        default=None, description="Exact stream chunks; overrides content when streaming"
    )
    status_code: int = 200


def _text(message: dict[str, Any]) -> str:
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(p.get("text", "") for p in content if isinstance(p, dict))
    return ""


def _last_user_text(messages: list[dict[str, Any]]) -> str:
    for message in reversed(messages):
        if message.get("role") == "user":
            return _text(message)
    return ""


def _first_match(text: str, table: list[tuple[str, tuple[str, ...]]]) -> str | None:
    lowered = text.lower()
    for label, words in table:
        if any(re.search(rf"\b{re.escape(w)}", lowered) for w in words):
            return label
    return None


def classify(text: str) -> str:
    return _first_match(text, _ROUTE_KEYWORDS) or "general"


def default_reply(body: dict[str, Any], tier: str) -> ScriptedResponse:
    messages: list[dict[str, Any]] = body.get("messages", [])
    system = " ".join(_text(m) for m in messages if m.get("role") == "system").lower()
    user_text = _last_user_text(messages)

    if ROUTER_MARKER in system:
        return ScriptedResponse(content=classify(user_text))

    last = messages[-1] if messages else {}
    if last.get("role") == "tool":
        return ScriptedResponse(content=f"Here is what I found: {_text(last)}")

    tool_names = {t.get("function", {}).get("name") for t in body.get("tools") or []}
    tool = _first_match(user_text, _TOOL_KEYWORDS)
    if tool and tool in tool_names:
        return ScriptedResponse(
            tool_calls=[
                {
                    "id": f"call_{uuid.uuid4().hex[:12]}",
                    "type": "function",
                    "function": {"name": tool, "arguments": json.dumps({})},
                }
            ]
        )

    return ScriptedResponse(content=f"[mock-{tier}] You said: {user_text}")

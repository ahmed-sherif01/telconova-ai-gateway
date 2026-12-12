"""Span attributes Langfuse reads from OpenTelemetry.

Nothing here runs unless LANGFUSE_ENABLED is true, and the only prompt text it
attaches is text the guardrails have already redacted.
"""

import json
from typing import Any

from opentelemetry.trace import Span

_PROMPT = "gen_ai.prompt"
_COMPLETION = "gen_ai.completion"


def attach_langfuse(
    span: Span,
    *,
    alias: str,
    tier: str,
    reason: str,
    client: str,
    prompt: Any = None,
    completion: Any = None,
    usage: dict[str, Any] | None = None,
) -> None:
    """Record one generation. `completion` may be choices or an already-encoded JSON string."""
    span.set_attribute("gen_ai.system", "telconova")
    span.set_attribute("gen_ai.request.model", alias)
    span.set_attribute("langfuse.observation.type", "generation")
    span.set_attribute("langfuse.trace.name", "chat.completion")
    span.set_attribute("langfuse.trace.metadata.alias", alias)
    span.set_attribute("langfuse.trace.metadata.tier", tier)
    span.set_attribute("langfuse.trace.metadata.routing_reason", reason)
    span.set_attribute("langfuse.user.id", client)
    if prompt is not None:
        span.set_attribute(_PROMPT, json.dumps(prompt))
    if completion is not None:
        encoded = completion if isinstance(completion, str) else json.dumps(completion)
        span.set_attribute(_COMPLETION, encoded)
    if usage:
        span.set_attribute("gen_ai.usage.input_tokens", int(usage.get("prompt_tokens") or 0))
        span.set_attribute("gen_ai.usage.output_tokens", int(usage.get("completion_tokens") or 0))


def completion_from_sse(events: list[str]) -> str:
    """Rebuild the redacted reply the client was sent, as a JSON string."""
    content: list[str] = []
    tool_calls: Any = None
    for event in events:
        line = event.strip()
        if not line.startswith("data:") or line == "data: [DONE]":
            continue
        try:
            payload = json.loads(line[5:].strip())
        except json.JSONDecodeError:
            continue
        for choice in payload.get("choices") or []:
            delta = choice.get("delta") or {}
            if isinstance(delta.get("content"), str):
                content.append(delta["content"])
            if delta.get("tool_calls"):
                tool_calls = delta["tool_calls"]
    body: dict[str, Any] = {"content": "".join(content)}
    if tool_calls is not None:
        body["tool_calls"] = tool_calls
    return json.dumps(body)

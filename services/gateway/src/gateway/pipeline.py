"""Apply guardrails to OpenAI-style request and response payloads."""

import copy
from typing import Any

from gateway.guardrails import Finding, redact


def _text_of(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(p.get("text", "") for p in content if isinstance(p, dict))
    return ""


def last_user_text(messages: list[dict[str, Any]]) -> str:
    for message in reversed(messages):
        if message.get("role") == "user":
            return _text_of(message.get("content"))
    return ""


def has_tool_messages(messages: list[dict[str, Any]]) -> bool:
    return any(m.get("role") == "tool" or m.get("tool_calls") for m in messages)


def _redact_content(content: Any, findings: list[Finding]) -> Any:
    if isinstance(content, str):
        result = redact(content)
        findings.extend(result.findings)
        return result.text
    if isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, dict) and isinstance(part.get("text"), str):
                result = redact(part["text"])
                findings.extend(result.findings)
                part = {**part, "text": result.text}
            parts.append(part)
        return parts
    return content


def _redact_tool_calls(tool_calls: list[dict[str, Any]], findings: list[Finding]) -> None:
    for call in tool_calls:
        function = call.get("function") or {}
        if isinstance(function.get("arguments"), str):
            result = redact(function["arguments"])
            findings.extend(result.findings)
            function["arguments"] = result.text


def redact_messages(messages: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[Finding]]:
    """Redact every message, including tool results and tool-call arguments."""
    findings: list[Finding] = []
    redacted = copy.deepcopy(messages)
    for message in redacted:
        if "content" in message:
            message["content"] = _redact_content(message["content"], findings)
        if message.get("tool_calls"):
            _redact_tool_calls(message["tool_calls"], findings)
    return redacted, findings


_UNSCANNED_MESSAGE_FIELDS = ("reasoning_content", "reasoning", "provider_specific_fields")


def redact_completion(body: dict[str, Any]) -> list[Finding]:
    """Redact a non-streamed completion in place; model reasoning is dropped, not returned."""
    findings: list[Finding] = []
    for choice in body.get("choices", []):
        message = choice.get("message") or {}
        for field in _UNSCANNED_MESSAGE_FIELDS:
            message.pop(field, None)
        if message.get("content") is not None:
            message["content"] = _redact_content(message["content"], findings)
        if message.get("tool_calls"):
            _redact_tool_calls(message["tool_calls"], findings)
    return findings

"""Re-emit an upstream SSE stream with output guardrails applied."""

import json
import time
from typing import Any

from gateway.guardrails import Finding, StreamRedactor
from gateway.pipeline import _redact_tool_calls


class StreamTransformer:
    """Content deltas go through a hold-back redactor; tool calls are buffered, then redacted."""

    def __init__(self, alias: str) -> None:
        self.alias = alias
        self.redactor = StreamRedactor()
        self.tool_calls: dict[int, dict[str, Any]] = {}
        self.tool_findings: list[Finding] = []
        self.usage: dict[str, Any] | None = None
        self.first_token_at: float | None = None
        self._template: dict[str, Any] = {}
        self._finished = False

    @property
    def findings(self) -> list[Finding]:
        return self.redactor.findings + self.tool_findings

    def _chunk(self, delta: dict[str, Any], finish: str | None = None) -> str:
        payload = {
            **self._template,
            "object": "chat.completion.chunk",
            "model": self.alias,
            "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
        }
        return f"data: {json.dumps(payload)}\n\n"

    def _mark_first_token(self) -> None:
        if self.first_token_at is None:
            self.first_token_at = time.perf_counter()

    def _finish(self, reason: str | None) -> list[str]:
        out: list[str] = []
        if tail := self.redactor.flush():
            self._mark_first_token()
            out.append(self._chunk({"content": tail}))
        if self.tool_calls:
            calls = [self.tool_calls[i] for i in sorted(self.tool_calls)]
            _redact_tool_calls(calls, self.tool_findings)
            self._mark_first_token()
            out.append(self._chunk({"tool_calls": calls}))
            self.tool_calls = {}
        out.append(self._chunk({}, reason or "stop"))
        self._finished = True
        return out

    def process_line(self, line: str) -> list[str]:
        if not line.startswith("data:"):
            return []
        data = line[5:].strip()
        if data == "[DONE]":
            tail = [] if self._finished else self._finish("stop")
            return [*tail, "data: [DONE]\n\n"]

        event = json.loads(data)
        self._template = {k: event[k] for k in ("id", "created") if k in event}
        out: list[str] = []
        if event.get("usage"):
            self.usage = event["usage"]
            out.append(f"data: {json.dumps({**event, 'model': self.alias})}\n\n")

        for choice in event.get("choices") or []:
            delta = choice.get("delta") or {}
            if delta.get("role") and not delta.get("content"):
                out.append(self._chunk({"role": delta["role"], "content": ""}))
            if delta.get("content") and (safe := self.redactor.feed(delta["content"])):
                self._mark_first_token()
                out.append(self._chunk({"content": safe}))
            for call in delta.get("tool_calls") or []:
                slot = self.tool_calls.setdefault(
                    call.get("index", 0),
                    {"id": "", "type": "function", "function": {"name": "", "arguments": ""}},
                )
                slot["id"] = call.get("id") or slot["id"]
                function = call.get("function") or {}
                slot["function"]["name"] += function.get("name") or ""
                slot["function"]["arguments"] += function.get("arguments") or ""
            if choice.get("finish_reason") and not self._finished:
                out.extend(self._finish(choice["finish_reason"]))
        return out

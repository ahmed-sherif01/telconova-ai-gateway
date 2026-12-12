from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class Tier(StrEnum):
    TRUSTED = "trusted"
    EXTERNAL = "external"


class Alias(StrEnum):
    TELCO_CHAT = "telco-chat"
    TELCO_GENERAL = "telco-general"


class FunctionCall(BaseModel):
    name: str
    arguments: str


class ToolCall(BaseModel):
    id: str
    type: Literal["function"] = "function"
    function: FunctionCall


class ChatMessage(BaseModel):
    model_config = ConfigDict(extra="allow")

    role: Literal["system", "user", "assistant", "tool"]
    content: str | None = None
    tool_calls: list[ToolCall] | None = None
    tool_call_id: str | None = None
    name: str | None = None


class ChatCompletionRequest(BaseModel):
    model_config = ConfigDict(extra="allow")

    model: str
    messages: list[ChatMessage] = Field(min_length=1)
    stream: bool = False
    tools: list[dict[str, Any]] | None = None
    tool_choice: Any | None = None
    temperature: float | None = None
    max_tokens: int | None = None
    metadata: dict[str, Any] | None = None


class GuardrailEvent(BaseModel):
    type: str
    action: Literal["redact", "block"]
    rule: str
    stage: Literal["input", "output"]
    count: int = 1


class DebugInfo(BaseModel):
    request_id: str | None = None
    agent: str | None = None
    tool: str | None = None
    alias: str | None = None
    tier: Tier | None = None
    routing_reason: str | None = None
    guardrails: list[GuardrailEvent] = Field(default_factory=list)
    latency_ms: float | None = None

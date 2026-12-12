"""Fail-closed tier policy. Pure, so every branch is covered by table-driven tests."""

from dataclasses import dataclass

from common.schemas import Alias, Tier


@dataclass(frozen=True, slots=True)
class RoutingInput:
    alias: str
    has_customer_context: bool
    has_tool_messages: bool
    guardrail_findings: int


@dataclass(frozen=True, slots=True)
class RoutingDecision:
    tier: Tier
    reason: str


def decide_tier(request: RoutingInput) -> RoutingDecision:
    """Return `external` only when every condition the gateway can verify holds."""
    if request.alias != Alias.TELCO_GENERAL:
        return RoutingDecision(Tier.TRUSTED, "alias_trusted_only")
    if request.has_customer_context:
        return RoutingDecision(Tier.TRUSTED, "customer_context")
    if request.has_tool_messages:
        return RoutingDecision(Tier.TRUSTED, "tool_messages")
    if request.guardrail_findings > 0:
        return RoutingDecision(Tier.TRUSTED, "guardrail_finding")
    return RoutingDecision(Tier.EXTERNAL, "general_no_sensitive_data")

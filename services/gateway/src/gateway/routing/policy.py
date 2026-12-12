"""Fail-closed tier policy. Pure, so every branch is covered by table-driven tests.

Two steps:
1. Classify the request. Anything that may carry customer data is `customer`.
2. Take the first model on the alias's route (from the model register) cleared for that level.

The register guarantees every route ends in a model cleared for customer data, and that no
external model is, so a customer request can only ever land on the trusted tier.
"""

from dataclasses import dataclass

from common.schemas import Tier
from gateway.routing.register import Classification, ModelEntry, ModelRegister


@dataclass(frozen=True, slots=True)
class RoutingInput:
    alias: str
    has_customer_context: bool
    has_tool_messages: bool
    guardrail_findings: int


@dataclass(frozen=True, slots=True)
class RoutingDecision:
    model: ModelEntry
    classification: Classification
    reason: str

    @property
    def tier(self) -> Tier:
        return self.model.tier


def classify(request: RoutingInput) -> tuple[Classification, str]:
    """The request's data classification and the first check that set it."""
    if request.has_customer_context:
        return Classification.CUSTOMER, "customer_context"
    if request.has_tool_messages:
        return Classification.CUSTOMER, "tool_messages"
    if request.guardrail_findings > 0:
        return Classification.CUSTOMER, "guardrail_finding"
    return Classification.PUBLIC, "general_no_sensitive_data"


def decide_tier(request: RoutingInput, register: ModelRegister) -> RoutingDecision:
    """Pick the model for a request. `external` only when every verifiable condition holds."""
    route = register.route(request.alias)
    level, reason = classify(request)
    if all(m.clears(Classification.CUSTOMER) for m in route):
        # The alias only ever uses customer-cleared models, whatever the request holds.
        reason = "alias_trusted_only"
    for model in route:
        if model.clears(level):
            return RoutingDecision(model, level, reason)
    # Unreachable with a validated register (every route ends in a customer-cleared model).
    # Kept so that a bug here fails closed rather than open.
    strictest = register.route("")[0]
    return RoutingDecision(strictest, Classification.CUSTOMER, "alias_trusted_only")

import logging

from gateway.telemetry.metrics import GUARDRAIL_EVENTS

_audit = logging.getLogger("audit")


def audit_guardrail(
    *, type: str, action: str, rule: str, stage: str, tier: str | None, reason: str | None
) -> None:
    """Record a guardrail action. Never pass the matched value itself."""
    GUARDRAIL_EVENTS.labels(type=type, action=action).inc()
    _audit.info(
        "guardrail",
        extra={
            "event": "guardrail",
            "type": type,
            "action": action,
            "rule": rule,
            "stage": stage,
            "tier": tier,
            "reason": reason,
        },
    )


def audit_routing(*, alias: str, tier: str, reason: str, model: str, classification: str) -> None:
    _audit.info(
        "routing",
        extra={
            "event": "routing",
            "alias": alias,
            "tier": tier,
            "reason": reason,
            "model": model,
            "classification": classification,
        },
    )

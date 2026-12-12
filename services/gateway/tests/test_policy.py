import pytest

from common.schemas import Tier
from gateway.routing.policy import RoutingInput, decide_tier

CASES = [
    # alias, customer_ctx, tool_msgs, findings, expected tier, reason
    ("telco-general", False, False, 0, Tier.EXTERNAL, "general_no_sensitive_data"),
    ("telco-general", True, False, 0, Tier.TRUSTED, "customer_context"),
    ("telco-general", False, True, 0, Tier.TRUSTED, "tool_messages"),
    ("telco-general", False, False, 1, Tier.TRUSTED, "guardrail_finding"),
    ("telco-general", True, True, 3, Tier.TRUSTED, "customer_context"),
    ("telco-chat", False, False, 0, Tier.TRUSTED, "alias_trusted_only"),
    ("telco-chat", True, True, 2, Tier.TRUSTED, "alias_trusted_only"),
    ("gpt-4o", False, False, 0, Tier.TRUSTED, "alias_trusted_only"),
    ("", False, False, 0, Tier.TRUSTED, "alias_trusted_only"),
]


@pytest.mark.parametrize(("alias", "ctx", "tools", "findings", "tier", "reason"), CASES)
def test_tier_policy(
    alias: str, ctx: bool, tools: bool, findings: int, tier: Tier, reason: str
) -> None:
    decision = decide_tier(RoutingInput(alias, ctx, tools, findings))
    assert (decision.tier, decision.reason) == (tier, reason)


def test_external_requires_every_condition() -> None:
    externals = [
        (a, c, t, f)
        for a in ("telco-general", "telco-chat")
        for c in (False, True)
        for t in (False, True)
        for f in (0, 1)
        if decide_tier(RoutingInput(a, c, t, f)).tier is Tier.EXTERNAL
    ]
    assert externals == [("telco-general", False, False, 0)]

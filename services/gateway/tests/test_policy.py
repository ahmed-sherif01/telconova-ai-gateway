from pathlib import Path
from typing import Any

import pytest

from common.schemas import Tier
from gateway.routing.policy import RoutingInput, classify, decide_tier
from gateway.routing.register import Classification, ModelRegister, load_register

REGISTER_PATH = Path(__file__).resolve().parents[3] / "infra" / "model_garden.yaml"
REGISTER = load_register(REGISTER_PATH)

CASES = [
    # alias, customer_ctx, tool_msgs, findings, expected tier, reason, model
    (
        "telco-general",
        False,
        False,
        0,
        Tier.EXTERNAL,
        "general_no_sensitive_data",
        "qwen3.5-2b-awq",
    ),
    ("telco-general", True, False, 0, Tier.TRUSTED, "customer_context", "qwen3.5-4b-awq"),
    ("telco-general", False, True, 0, Tier.TRUSTED, "tool_messages", "qwen3.5-4b-awq"),
    ("telco-general", False, False, 1, Tier.TRUSTED, "guardrail_finding", "qwen3.5-4b-awq"),
    ("telco-general", True, True, 3, Tier.TRUSTED, "customer_context", "qwen3.5-4b-awq"),
    ("telco-chat", False, False, 0, Tier.TRUSTED, "alias_trusted_only", "qwen3.5-4b-awq"),
    ("telco-chat", True, True, 2, Tier.TRUSTED, "alias_trusted_only", "qwen3.5-4b-awq"),
    ("gpt-4o", False, False, 0, Tier.TRUSTED, "alias_trusted_only", "qwen3.5-4b-awq"),
    ("", False, False, 0, Tier.TRUSTED, "alias_trusted_only", "qwen3.5-4b-awq"),
]


@pytest.mark.parametrize(("alias", "ctx", "tools", "findings", "tier", "reason", "model"), CASES)
def test_tier_policy(
    alias: str, ctx: bool, tools: bool, findings: int, tier: Tier, reason: str, model: str
) -> None:
    decision = decide_tier(RoutingInput(alias, ctx, tools, findings), REGISTER)
    assert (decision.tier, decision.reason, decision.model.name) == (tier, reason, model)


def test_external_requires_every_condition() -> None:
    externals = [
        (a, c, t, f)
        for a in ("telco-general", "telco-chat")
        for c in (False, True)
        for t in (False, True)
        for f in (0, 1)
        if decide_tier(RoutingInput(a, c, t, f), REGISTER).tier is Tier.EXTERNAL
    ]
    assert externals == [("telco-general", False, False, 0)]


def test_anything_that_may_hold_customer_data_is_classified_customer() -> None:
    assert classify(RoutingInput("telco-general", False, False, 0))[0] is Classification.PUBLIC
    for ctx, tools, findings in ((True, False, 0), (False, True, 0), (False, False, 2)):
        level, _ = classify(RoutingInput("telco-general", ctx, tools, findings))
        assert level is Classification.CUSTOMER


# --- The register file and its rules.


def raw() -> dict[str, Any]:
    """A fresh, valid register as plain data, to break one rule at a time."""
    data: dict[str, Any] = REGISTER.model_dump(mode="json")
    return data


def test_shipped_register_matches_litellm_model_groups() -> None:
    import yaml

    litellm = yaml.safe_load((REGISTER_PATH.parents[0] / "litellm" / "config.yaml").read_text())
    groups = {m["model_name"] for m in litellm["model_list"]}
    for model in REGISTER.models:
        assert model.upstream in groups, model.name
        # The upstream client checks LiteLLM's served-by id against the tier.
        assert model.upstream == model.tier.value, model.name


def test_route_prefers_external_only_for_public_data() -> None:
    general = REGISTER.route("telco-general")
    assert [m.tier for m in general] == [Tier.EXTERNAL, Tier.TRUSTED]
    assert [m.tier for m in REGISTER.route("telco-chat")] == [Tier.TRUSTED]


def test_cost_uses_register_prices() -> None:
    trusted = REGISTER.model("qwen3.5-4b-awq")
    expected = (1000 * trusted.cost_per_1k_input + 500 * trusted.cost_per_1k_output) / 1000
    assert trusted.cost_eur(1000, 500) == pytest.approx(expected)
    assert trusted.cost_eur(0, 0) == 0


def _break(change: Any) -> str:
    data = raw()
    change(data)
    with pytest.raises(ValueError) as exc:
        ModelRegister.model_validate(data)
    return str(exc.value)


def test_external_model_may_not_be_cleared_for_customer_data() -> None:
    def clear_external(d: dict[str, Any]) -> None:
        d["models"][1]["max_classification"] = "customer"

    assert "external model may not be cleared for customer" in _break(clear_external)


def test_every_route_must_end_in_a_customer_cleared_model() -> None:
    def external_only(d: dict[str, Any]) -> None:
        d["routes"]["telco-general"] = ["qwen3.5-2b-awq"]

    assert "must end in a model cleared for customer" in _break(external_only)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda d: d["routes"].pop("telco-chat"), "no route for alias"),
        (lambda d: d["routes"].update({"telco-new": ["qwen3.5-4b-awq"]}), "unknown alias"),
        (lambda d: d["routes"].update({"telco-chat": ["missing"]}), "unlisted models"),
        (lambda d: d["routes"].update({"telco-chat": []}), "route is empty"),
        (lambda d: d["models"].append(dict(d["models"][0])), "unique"),
        (lambda d: d["models"][0].update({"cost_per_1k_input": -1}), "greater than or equal"),
        (lambda d: d["models"][0].update({"max_classification": "secret"}), "classification"),
        (lambda d: d["models"][0].update({"tier": "cloud"}), "tier"),
        (lambda d: d["models"][0].update({"surprise": 1}), "Extra inputs"),
    ],
)
def test_register_rules(change: Any, message: str) -> None:
    assert message in _break(change)


def test_missing_or_broken_file_refuses_to_load(tmp_path: Path) -> None:
    from gateway.routing.register import RegisterError

    with pytest.raises(RegisterError, match="not found"):
        load_register(tmp_path / "nope.yaml")
    bad = tmp_path / "bad.yaml"
    bad.write_text("models: [")
    with pytest.raises(RegisterError, match="not valid YAML"):
        load_register(bad)
    bad.write_text("version: 1\n")
    with pytest.raises(RegisterError, match="invalid"):
        load_register(bad)

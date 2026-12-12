"""Keep the alert rules, their runbooks and the dashboard in step. Rule logic is tested with
promtool (`make test-alerts`); this checks the parts promtool cannot see."""

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
RULES = yaml.safe_load((ROOT / "infra/prometheus/rules/telconova.yml").read_text())
PROMTOOL_TESTS = yaml.safe_load((ROOT / "infra/prometheus/tests/alerts_test.yml").read_text())
SLO_DOC = (ROOT / "docs/SLO.md").read_text()

ALERTS: list[dict[str, Any]] = [
    rule for group in RULES["groups"] for rule in group["rules"] if "alert" in rule
]


def _anchors(markdown: str) -> set[str]:
    """GitHub-style anchors for every heading."""
    anchors = set()
    for line in markdown.splitlines():
        if match := re.match(r"#{1,6}\s+(.*)", line):
            slug = re.sub(r"[^\w\- ]", "", match.group(1).strip().lower()).replace(" ", "-")
            anchors.add(slug)
    return anchors


def test_plan_alerts_exist() -> None:
    names = {a["alert"] for a in ALERTS}
    for required in (
        "TrustedModelDown",
        "TrustedCircuitOpen",
        "LLMLatencyP95High",
        "ErrorBudgetFastBurn",
        "GuardrailBlockSpike",
        "TrafficStopped",
    ):
        assert required in names


@pytest.mark.parametrize("alert", ALERTS, ids=lambda a: a["alert"])
def test_alert_has_severity_summary_and_a_real_runbook(alert: dict[str, Any]) -> None:
    assert alert["labels"]["severity"] in {"critical", "warning", "info"}
    assert alert["annotations"]["summary"].strip()
    runbook = alert["annotations"]["runbook"]
    doc, _, anchor = runbook.partition("#")
    assert doc == "docs/SLO.md"
    assert anchor == alert["alert"].lower()
    assert anchor in _anchors(SLO_DOC), f"docs/SLO.md has no section for {alert['alert']}"


@pytest.mark.parametrize("alert", ALERTS, ids=lambda a: a["alert"])
def test_every_alert_has_a_promtool_test(alert: dict[str, Any]) -> None:
    tested = {
        case["alertname"]
        for test in PROMTOOL_TESTS["tests"]
        for case in test.get("alert_rule_test", [])
        if case.get("exp_alerts")
    }
    assert alert["alert"] in tested, f"no promtool test sees {alert['alert']} fire"


def test_main_dashboard_shows_firing_alerts() -> None:
    import json

    dashboard = json.loads((ROOT / "infra/grafana/dashboards/telconova.json").read_text())
    exprs = [t["expr"] for p in dashboard["panels"] for t in p.get("targets", [])]
    assert any('ALERTS{alertstate="firing"}' in e for e in exprs)


def test_alerts_can_be_traced_from_the_main_dashboard() -> None:
    import json

    dashboard = json.loads((ROOT / "infra/grafana/dashboards/telconova.json").read_text())
    panels = {p["title"]: p for p in dashboard["panels"]}

    history = panels["Alert history"]
    assert history["type"] == "state-timeline"
    assert 'ALERTS{alertstate="firing", severity="critical"}' in history["targets"][0]["expr"]

    failures = panels["Warnings and errors (open a line, then View trace)"]
    assert failures["targets"][0]["datasource"]["uid"] == "loki"
    assert "severity_number >= 13" in failures["targets"][0]["expr"]

    annotations = dashboard["annotations"]["list"]
    assert any("ALERTS" in a.get("expr", "") and a["enable"] for a in annotations)


def test_main_dashboard_panels_do_not_overlap() -> None:
    import json

    dashboard = json.loads((ROOT / "infra/grafana/dashboards/telconova.json").read_text())
    cells: dict[tuple[int, int], str] = {}
    for p in dashboard["panels"]:
        g = p["gridPos"]
        for x in range(g["x"], g["x"] + g["w"]):
            for y in range(g["y"], g["y"] + g["h"]):
                assert (x, y) not in cells, f"{p['title']} overlaps {cells[(x, y)]}"
                cells[(x, y)] = p["title"]

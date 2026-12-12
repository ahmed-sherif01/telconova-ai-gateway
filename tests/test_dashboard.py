import importlib.util
import json
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[1]
GRAFANA = ROOT / "infra" / "grafana"


def _load_builder() -> ModuleType:
    spec = importlib.util.spec_from_file_location("build_dashboard", GRAFANA / "build_dashboard.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


builder = _load_builder()
dashboard = builder.build()
exprs = [t["expr"] for p in dashboard["panels"] for t in p.get("targets", [])]


def test_committed_json_matches_generator() -> None:
    committed = (GRAFANA / "dashboards" / "telconova.json").read_text(encoding="utf-8")
    assert committed == builder.render(), "run: uv run python infra/grafana/build_dashboard.py"


@pytest.mark.parametrize(
    "metric",
    [
        "llm_requests_total",
        "llm_tokens_total",
        "llm_latency_seconds_bucket",
        "llm_ttft_seconds_bucket",
        "guardrail_events_total",
        "routing_decisions_total",
        "circuit_state",
        "rate_limited_total",
    ],
)
def test_every_gateway_metric_has_a_panel(metric: str) -> None:
    assert any(metric in e for e in exprs)


def test_panels_have_unique_ids_and_known_datasources() -> None:
    ids = [p["id"] for p in dashboard["panels"]]
    assert len(ids) == len(set(ids))
    uids = {"prometheus", "loki"}
    for p in dashboard["panels"]:
        for t in p.get("targets", []):
            assert t["datasource"]["uid"] in uids


def test_datasource_uids_match_provisioning() -> None:
    text = (GRAFANA / "provisioning" / "datasources" / "datasources.yaml").read_text()
    assert "uid: prometheus" in text and "uid: loki" in text and "uid: tempo" in text


def test_dashboard_is_valid_json_round_trip() -> None:
    assert json.loads(builder.render()) == dashboard


HEALTH_SERVICES = [
    "gateway",
    "orchestrator",
    "tools-api",
    "ui",
    "vllm-trusted",
    "vllm-external",
    "litellm",
    "litellm-db",
    "alloy",
    "prometheus",
    "loki",
    "tempo",
    "grafana",
]
health = builder.build_health()


def test_health_dashboard_matches_generator() -> None:
    committed = (GRAFANA / "dashboards" / "health.json").read_text(encoding="utf-8")
    message = "run: uv run python infra/grafana/build_dashboard.py"
    assert committed == builder.render_health(), message


def test_health_dashboard_covers_every_service() -> None:
    text = (ROOT / "infra" / "prometheus" / "prometheus.yml").read_text(encoding="utf-8")
    for service in HEALTH_SERVICES:
        assert f"service: {service}" in text
    exprs = [t["expr"] for p in health["panels"] for t in p.get("targets", [])]
    assert any("probe_success" in e for e in exprs)
    service_list = next(p for p in health["panels"] if p.get("title") == "Every service")
    assert service_list["type"] == "table"
    assert health["uid"] == "telconova-health"
    assert health["uid"] != dashboard["uid"]


models = builder.build_models()


def test_models_dashboard_matches_generator() -> None:
    committed = (GRAFANA / "dashboards" / "models.json").read_text(encoding="utf-8")
    message = "run: uv run python infra/grafana/build_dashboard.py"
    assert committed == builder.render_models(), message


def test_models_dashboard_covers_llm_metrics() -> None:
    exprs = [t["expr"] for p in models["panels"] for t in p.get("targets", [])]
    for metric in (
        "vllm:kv_cache_usage_perc",
        "vllm:num_requests_running",
        "vllm:num_requests_waiting",
        "vllm:request_success_total",
        'finished_reason="error"',
        "vllm:e2e_request_latency_seconds_bucket",
        "vllm:time_to_first_token_seconds_bucket",
        "vllm:request_time_per_output_token_seconds_bucket",
        "vllm:request_queue_time_seconds_bucket",
        "vllm:prefix_cache_hits_total",
        "vllm:prompt_tokens_total",
        "vllm:generation_tokens_total",
        "llm_requests_total",
        "llm_latency_seconds_bucket",
        "llm_ttft_seconds_bucket",
        "llm_tokens_total",
        "llm_cost_eur_total",
        "model_register_info",
        "circuit_state",
    ):
        assert any(metric in expr for expr in exprs), metric
    assert models["uid"] == "telconova-models"
    assert models["uid"] not in {dashboard["uid"], health["uid"]}
    stats = [p for p in models["panels"] if p["type"] == "stat"]
    assert stats
    for stat in stats:
        assert stat["options"].get("textMode") == "value"
        assert len(stat["targets"]) == 1

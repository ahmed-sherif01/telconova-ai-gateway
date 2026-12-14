"""Generate the TelcoNova Grafana dashboards.

Run `uv run python infra/grafana/build_dashboard.py` after editing; the JSON it writes is what
Grafana provisions. tests/test_dashboard.py fails if the files drift apart.
"""

import json
from pathlib import Path
from typing import Any

OUT = Path(__file__).parent / "dashboards" / "telconova.json"
HEALTH_OUT = Path(__file__).parent / "dashboards" / "health.json"
MODELS_OUT = Path(__file__).parent / "dashboards" / "models.json"
HEALTH_JOBS = 'job=~"health-app|health-models|health-models-tcp"'
PROM = {"type": "prometheus", "uid": "prometheus"}
LOKI = {"type": "loki", "uid": "loki"}
RI = "$__rate_interval"

_next_id = 0


def _id() -> int:
    global _next_id
    _next_id += 1
    return _next_id


def target(expr: str, legend: str = "", ref: str = "A", **extra: Any) -> dict[str, Any]:
    return {"refId": ref, "expr": expr, "legendFormat": legend, "datasource": PROM, **extra}


def row(title: str, y: int) -> dict[str, Any]:
    return {
        "type": "row",
        "id": _id(),
        "title": title,
        "collapsed": False,
        "gridPos": {"h": 1, "w": 24, "x": 0, "y": y},
        "panels": [],
    }


def panel(
    kind: str,
    title: str,
    targets: list[dict[str, Any]],
    pos: tuple[int, int, int, int],
    *,
    unit: str = "short",
    description: str = "",
    options: dict[str, Any] | None = None,
    field_config: dict[str, Any] | None = None,
    overrides: list[dict[str, Any]] | None = None,
    transformations: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    x, y, w, h = pos
    defaults: dict[str, Any] = {"unit": unit}
    defaults.update(field_config or {})
    built: dict[str, Any] = {
        "type": kind,
        "id": _id(),
        "title": title,
        "description": description,
        "datasource": targets[0]["datasource"],
        "targets": targets,
        "gridPos": {"h": h, "w": w, "x": x, "y": y},
        "fieldConfig": {"defaults": defaults, "overrides": overrides or []},
        "options": options or {},
    }
    if transformations:
        built["transformations"] = transformations
    return built


def _links() -> list[dict[str, Any]]:
    return [
        {
            "asDropdown": True,
            "icon": "external link",
            "includeVars": True,
            "keepTime": True,
            "tags": ["telconova"],
            "targetBlank": False,
            "title": "Dashboards",
            "tooltip": "",
            "type": "dashboards",
        }
    ]


def _steps(*pairs: tuple[str, float | None]) -> dict[str, Any]:
    steps = [{"color": color, "value": value} for color, value in pairs]
    return {"mode": "absolute", "steps": steps}


def quantiles(metric: str, by: str, legend: str) -> list[dict[str, Any]]:
    return [
        target(
            f"histogram_quantile({q}, sum by (le, {by}) (rate({metric}_bucket[{RI}])))",
            f"p{int(q * 100)} {legend}",
            ref,
        )
        for q, ref in ((0.5, "A"), (0.95, "B"))
    ]


# Shades every time-series panel while an alert fires; hover for the alert's name and severity.
_ALERT_ANNOTATION: dict[str, Any] = {
    "name": "Alerts firing",
    "datasource": PROM,
    "enable": True,
    "iconColor": "red",
    "expr": 'max by (alertname, severity) (ALERTS{alertstate="firing"})',
    "step": "15s",
    "titleFormat": "{{alertname}}",
    "textFormat": "{{severity}}",
    "tagKeys": "severity",
    "useValueForTime": False,
}

# Severity as a number, so the timeline can colour it: 3 critical, 2 warning, 1 info.
_ALERT_SEVERITY_EXPR = " or ".join(
    f'max by (alertname) (ALERTS{{alertstate="firing", severity="{name}"}}) * {level}'
    for name, level in (("critical", 3), ("warning", 2), ("info", 1))
)


def _alert_history(pos: tuple[int, int, int, int]) -> dict[str, Any]:
    return panel(
        "state-timeline",
        "Alert history",
        [target(_ALERT_SEVERITY_EXPR, "{{alertname}}")],
        pos,
        description=(
            "When each alert was firing in the selected time range. Only alerts that fired "
            "appear. The same periods are shaded on the time-series panels (Alerts firing "
            "annotation). Runbooks: docs/SLO.md."
        ),
        field_config={
            "mappings": [
                {
                    "type": "value",
                    "options": {
                        "3": {"text": "critical", "color": "red"},
                        "2": {"text": "warning", "color": "orange"},
                        "1": {"text": "info", "color": "blue"},
                    },
                }
            ],
            "color": {"mode": "thresholds"},
            "thresholds": _steps(("blue", None), ("orange", 2), ("red", 3)),
        },
        options={
            "showValue": "never",
            "mergeValues": True,
            "rowHeight": 0.8,
            "alignValue": "left",
            "legend": {"showLegend": False},
        },
    )


def _firing_alerts(pos: tuple[int, int, int, int]) -> dict[str, Any]:
    """Alerts Prometheus is firing now (rules: infra/prometheus/rules/telconova.yml)."""
    severity_colors = {
        "critical": {"text": "critical", "color": "red"},
        "warning": {"text": "warning", "color": "orange"},
        "info": {"text": "info", "color": "blue"},
    }
    return panel(
        "table",
        "Firing alerts",
        [
            target(
                'max by (alertname, severity, tier, service) (ALERTS{alertstate="firing"})',
                ref="A",
                instant=True,
                format="table",
            )
        ],
        pos,
        description=(
            "Alerts Prometheus is firing now. An empty table (No data) means all clear. "
            "Rules and runbooks: docs/SLO.md. There is no Alertmanager in the demo, so nothing "
            "is sent anywhere."
        ),
        options={
            "showHeader": True,
            "cellHeight": "sm",
            "footer": {"show": False},
            "sortBy": [{"displayName": "Severity", "desc": False}],
        },
        transformations=[
            {
                "id": "organize",
                "options": {
                    "excludeByName": {"Time": True, "Value": True},
                    "renameByName": {
                        "alertname": "Alert",
                        "severity": "Severity",
                        "tier": "Tier",
                        "service": "Service",
                    },
                    "indexByName": {"alertname": 0, "severity": 1, "tier": 2, "service": 3},
                },
            }
        ],
        overrides=[
            {
                "matcher": {"id": "byName", "options": "Severity"},
                "properties": [
                    {"id": "mappings", "value": [{"type": "value", "options": severity_colors}]},
                    {"id": "custom.cellOptions", "value": {"type": "color-text"}},
                    {"id": "custom.width", "value": 80},
                ],
            }
        ],
    )


def build() -> dict[str, Any]:
    global _next_id
    _next_id = 0
    ts = "timeseries"
    panels: list[dict[str, Any]] = [
        row("Traffic and routing", 0),
        panel(
            "stat",
            "Requests (range)",
            [target("sum(increase(llm_requests_total[$__range]))", instant=True)],
            (0, 1, 4, 4),
            field_config={"decimals": 0},
            description="All chat completion requests the gateway answered in the time range.",
        ),
        panel(
            "stat",
            "Error rate",
            [
                target(
                    '(sum(rate(llm_requests_total{status!~"ok|blocked"}[5m])) or vector(0))'
                    " / clamp_min(sum(rate(llm_requests_total[5m])), 1e-9)"
                )
            ],
            (0, 5, 4, 4),
            unit="percentunit",
            description="Share of requests that failed upstream (blocked requests are not errors).",
            field_config={
                "thresholds": {
                    "mode": "absolute",
                    "steps": [{"color": "green", "value": None}, {"color": "red", "value": 0.05}],
                }
            },
        ),
        panel(
            ts,
            "Requests per second by alias and tier",
            [
                target(
                    f"sum by (alias, tier) (rate(llm_requests_total[{RI}]))",
                    "{{alias}} → {{tier}}",
                )
            ],
            (4, 1, 10, 8),
            unit="reqps",
        ),
        panel(
            ts,
            "Requests per second by status",
            [target(f"sum by (status) (rate(llm_requests_total[{RI}]))", "{{status}}")],
            (14, 1, 10, 8),
            unit="reqps",
            description="ok, blocked (salary rule), trusted_tier_unavailable, stream_interrupted…",
        ),
        panel(
            "barchart",
            "Routing decisions by tier and reason (range)",
            [
                target(
                    "label_join(round(sum by (tier, reason) "
                    "(increase(routing_decisions_total[$__range]))) > 0, "
                    '"route", " · ", "tier", "reason")',
                    "{{route}}",
                    instant=True,
                    format="table",
                )
            ],
            (0, 9, 12, 8),
            field_config={"decimals": 0},
            description="Why each request went to the trusted or external tier (tier · reason).",
            options={"orientation": "horizontal", "xField": "route", "showValue": "always"},
            transformations=[
                {
                    "id": "organize",
                    "options": {"excludeByName": {"Time": True, "tier": True, "reason": True}},
                },
                {"id": "sortBy", "options": {"sort": [{"field": "Value", "desc": True}]}},
            ],
        ),
        panel(
            ts,
            "Calls between services",
            [
                target(
                    f"sum by (client, server) (rate(traces_service_graph_request_total[{RI}]))",
                    "{{client}} → {{server}}",
                )
            ],
            (12, 9, 12, 8),
            unit="reqps",
            description="Built from traces by the collector (service graph).",
        ),
        row("Latency", 17),
        panel(
            ts,
            "LLM latency p50 / p95 by tier",
            quantiles("llm_latency_seconds", "tier", "{{tier}}"),
            (0, 18, 8, 8),
            unit="s",
            description="Gateway end to end, including guardrails and the model call.",
        ),
        panel(
            ts,
            "Time to first token p50 / p95 by tier",
            quantiles("llm_ttft_seconds", "tier", "{{tier}}"),
            (8, 18, 8, 8),
            unit="s",
            description="Streaming requests only, measured at the gateway.",
        ),
        panel(
            ts,
            "Service latency p95 (from traces)",
            [
                target(
                    "histogram_quantile(0.95, sum by (le, job) (rate("
                    'traces_spanmetrics_duration_seconds_bucket{span_kind="SPAN_KIND_SERVER"}'
                    f"[{RI}])))",
                    "{{job}}",
                )
            ],
            (16, 18, 8, 8),
            unit="s",
        ),
        row("Tokens and model servers", 26),
        panel(
            ts,
            "Tokens per second by tier",
            [target(f"sum by (tier, type) (rate(llm_tokens_total[{RI}]))", "{{tier}} {{type}}")],
            (0, 27, 8, 8),
        ),
        panel(
            ts,
            "vLLM running and waiting requests",
            [
                target("sum by (tier) (vllm:num_requests_running)", "{{tier}} running", "A"),
                target("sum by (tier) (vllm:num_requests_waiting)", "{{tier}} waiting", "B"),
            ],
            (8, 27, 8, 8),
        ),
        panel(
            ts,
            "vLLM KV cache usage",
            [target("max by (tier) (vllm:kv_cache_usage_perc)", "{{tier}}")],
            (16, 27, 8, 8),
            unit="percentunit",
            field_config={"min": 0, "max": 1},
        ),
        row("Guardrails, resilience and alerts", 35),
        panel(
            "stat",
            "Guardrail events (range)",
            [
                target(
                    "sum by (type, action) (increase(guardrail_events_total[$__range]))",
                    "{{type}} {{action}}",
                    instant=True,
                )
            ],
            (0, 36, 6, 6),
            field_config={"decimals": 0},
            options={"textMode": "value_and_name", "colorMode": "background"},
        ),
        panel(
            ts,
            "Guardrail events per second",
            [
                target(
                    f"sum by (type, action) (rate(guardrail_events_total[{RI}]))",
                    "{{type}} {{action}}",
                )
            ],
            (6, 36, 6, 6),
        ),
        _firing_alerts((12, 36, 6, 6)),
        panel(
            "stat",
            "Circuit breaker",
            [target("max by (tier) (circuit_state)", "{{tier}}")],
            (18, 36, 6, 3),
            field_config={
                "mappings": [
                    {
                        "type": "value",
                        "options": {
                            "0": {"text": "closed", "color": "green"},
                            "1": {"text": "half-open", "color": "orange"},
                            "2": {"text": "open", "color": "red"},
                        },
                    }
                ]
            },
            options={"colorMode": "background", "textMode": "value_and_name"},
        ),
        panel(
            "stat",
            "Rate-limited requests (range)",
            [target("sum(increase(rate_limited_total[$__range])) or vector(0)", instant=True)],
            (18, 39, 6, 3),
            field_config={"decimals": 0},
        ),
        row("Alert history and failed requests", 42),
        _alert_history((0, 43, 12, 8)),
        panel(
            "logs",
            "Warnings and errors (open a line, then View trace)",
            [
                {
                    "refId": "A",
                    "datasource": LOKI,
                    # OpenTelemetry severity: 13-16 warning, 17 and up error.
                    "expr": '{service_name=~".+"} | severity_number >= 13',
                }
            ],
            (12, 43, 12, 8),
            description=(
                "Every warning or error from any service, such as an upstream failure or the "
                "circuit opening. Set the time range to when an alert fired, open a line and "
                "follow View trace to see that request in Tempo."
            ),
            options={"showTime": True, "wrapLogMessage": True, "enableLogDetails": True},
        ),
        row("Logs (no prompt or reply text is ever logged)", 51),
        panel(
            "logs",
            "Audit events: routing and guardrails",
            [
                {
                    "refId": "A",
                    "datasource": LOKI,
                    "expr": '{service_name="gateway"} | event=~"routing|guardrail"',
                }
            ],
            (0, 52, 12, 10),
            options={"showTime": True, "wrapLogMessage": True, "enableLogDetails": True},
        ),
        panel(
            "logs",
            "One request across services (set Request ID above)",
            [
                {
                    "refId": "A",
                    "datasource": LOKI,
                    "expr": '{service_name=~".+"} | trace_id=~"$request_id"',
                }
            ],
            (12, 52, 12, 10),
            description=(
                "The request ID is the trace ID. Open a log line and follow View trace into Tempo."
            ),
            options={"showTime": True, "wrapLogMessage": True, "enableLogDetails": True},
        ),
    ]
    return {
        "uid": "telconova-overview",
        "title": "TelcoNova AI platform",
        "annotations": {"list": [_ALERT_ANNOTATION]},
        "tags": ["telconova"],
        "timezone": "browser",
        "refresh": "10s",
        "time": {"from": "now-1h", "to": "now"},
        "schemaVersion": 41,
        "editable": False,
        "links": _links(),
        "templating": {
            "list": [
                {
                    "name": "request_id",
                    "label": "Request ID",
                    "type": "textbox",
                    "query": ".+",
                    "current": {"text": ".+", "value": ".+"},
                }
            ]
        },
        "panels": panels,
    }


def render() -> str:
    return json.dumps(build(), indent=2, ensure_ascii=False) + "\n"


def _up_down() -> dict[str, Any]:
    return {
        "mappings": [
            {
                "type": "value",
                "options": {
                    "0": {"text": "down", "color": "red"},
                    "1": {"text": "up", "color": "green"},
                },
            }
        ],
        "thresholds": {
            "mode": "absolute",
            "steps": [{"color": "red", "value": None}, {"color": "green", "value": 1}],
        },
        "decimals": 0,
    }


def _service_table(success: str) -> dict[str, Any]:
    """Names stay visible. The old stat tiles collapsed into blank green stripes."""
    status_style: list[dict[str, Any]] = [
        {"id": "mappings", "value": _up_down()["mappings"]},
        {"id": "thresholds", "value": _up_down()["thresholds"]},
        {"id": "custom.width", "value": 140},
        {"id": "custom.align", "value": "center"},
        {"id": "custom.cellOptions", "value": {"type": "color-background", "mode": "basic"}},
    ]
    return panel(
        "table",
        "Every service",
        [target(success, ref="A", instant=True, format="table")],
        (0, 5, 24, 18),
        description="One row per service. Up means its health check returned success.",
        options={
            "showHeader": True,
            "cellHeight": "md",
            "sortBy": [{"displayName": "Service", "desc": False}],
            "footer": {"show": False, "reducer": ["sum"], "countRows": False},
        },
        transformations=[
            # One frame per service; columns mode turns the service label into a column
            # and merges the frames into a single table.
            {"id": "labelsToFields", "options": {"mode": "columns"}},
            {
                "id": "organize",
                "options": {
                    "excludeByName": {
                        "Time": True,
                        "job": True,
                        "instance": True,
                        "target": True,
                        "__name__": True,
                    },
                    "renameByName": {"service": "Service", "Value": "Status"},
                    "indexByName": {"Service": 0, "Status": 1},
                },
            },
        ],
        overrides=[
            {"matcher": {"id": "byName", "options": "Status"}, "properties": status_style},
            {"matcher": {"id": "byName", "options": "Value"}, "properties": status_style},
        ],
    )


def build_health() -> dict[str, Any]:
    """Service health from Blackbox probes, as a readable table rather than tiles."""
    global _next_id
    _next_id = 0
    success = f"probe_success{{{HEALTH_JOBS}}}"
    panels: list[dict[str, Any]] = [
        row("Right now", 0),
        panel(
            "stat",
            "Services up",
            [target(f"sum({success})", instant=True)],
            (0, 1, 12, 4),
            description="Health probes that returned success.",
        ),
        panel(
            "stat",
            "Services down",
            [target(f"count({success}) - sum({success})", instant=True)],
            (12, 1, 12, 4),
            description="A service is down when its health probe fails.",
            field_config={
                "thresholds": {
                    "mode": "absolute",
                    "steps": [{"color": "green", "value": None}, {"color": "red", "value": 1}],
                },
                "decimals": 0,
            },
        ),
        _service_table(success),
        panel(
            "state-timeline",
            "Health over time",
            [target(success, "{{service}}")],
            (0, 23, 24, 8),
            description=(
                "Each row is one service. Green is a successful probe, red is a failed one."
            ),
            field_config=_up_down(),
            options={"mergeValues": True, "showValue": "never", "rowHeight": 0.8},
        ),
        row("How long the probe took", 31),
        panel(
            "timeseries",
            "Health-check duration",
            [target(f"probe_duration_seconds{{{HEALTH_JOBS}}}", "{{service}}")],
            (0, 32, 24, 7),
            unit="s",
            description="Time to fetch each service's health endpoint.",
        ),
        row("App services, from traces", 39),
        panel(
            "timeseries",
            "Server requests per second",
            [
                target(
                    "sum by (job) (rate(traces_spanmetrics_calls_total"
                    f'{{span_kind="SPAN_KIND_SERVER"}}[{RI}]))',
                    "{{job}}",
                )
            ],
            (0, 40, 8, 8),
            unit="reqps",
            description="Gateway, orchestrator and tools API. Empty until there is traffic.",
        ),
        panel(
            "timeseries",
            "Server errors per second",
            [
                target(
                    "sum by (job) (rate(traces_spanmetrics_calls_total"
                    '{span_kind="SPAN_KIND_SERVER", http_response_status_code=~"5.."}'
                    f"[{RI}]))",
                    "{{job}}",
                )
            ],
            (8, 40, 8, 8),
            unit="reqps",
        ),
        panel(
            "timeseries",
            "Server latency p95",
            [
                target(
                    "histogram_quantile(0.95, sum by (le, job) (rate("
                    'traces_spanmetrics_duration_seconds_bucket{span_kind="SPAN_KIND_SERVER"}'
                    f"[{RI}])))",
                    "{{job}}",
                )
            ],
            (16, 40, 8, 8),
            unit="s",
        ),
        row("Models and the gateway circuit", 48),
        panel(
            "timeseries",
            "vLLM requests running",
            [target("sum by (tier) (vllm:num_requests_running)", "{{tier}}")],
            (0, 49, 8, 7),
        ),
        panel(
            "timeseries",
            "vLLM KV cache",
            [target("max by (tier) (vllm:kv_cache_usage_perc)", "{{tier}}")],
            (8, 49, 8, 7),
            unit="percentunit",
            field_config={"min": 0, "max": 1},
        ),
        panel(
            "stat",
            "Circuit breaker",
            [target("max by (tier) (circuit_state)", "{{tier}}")],
            (16, 49, 8, 7),
            field_config={
                "mappings": [
                    {
                        "type": "value",
                        "options": {
                            "0": {"text": "closed", "color": "green"},
                            "1": {"text": "half-open", "color": "orange"},
                            "2": {"text": "open", "color": "red"},
                        },
                    }
                ]
            },
            options={"colorMode": "background", "textMode": "value_and_name", "graphMode": "none"},
        ),
    ]
    return {
        "uid": "telconova-health",
        "title": "TelcoNova service health",
        "tags": ["telconova", "health"],
        "timezone": "browser",
        "refresh": "10s",
        "time": {"from": "now-1h", "to": "now"},
        "schemaVersion": 41,
        "editable": False,
        "links": _links(),
        "panels": panels,
    }


def render_health() -> str:
    return json.dumps(build_health(), indent=2, ensure_ascii=False) + "\n"


_TIER_COLORS = [
    {
        "matcher": {"id": "byRegexp", "options": "/trusted/"},
        "properties": [{"id": "color", "value": {"mode": "fixed", "fixedColor": "green"}}],
    },
    {
        "matcher": {"id": "byRegexp", "options": "/external/"},
        "properties": [{"id": "color", "value": {"mode": "fixed", "fixedColor": "blue"}}],
    },
]
_STAT = {"colorMode": "background", "graphMode": "none", "textMode": "value"}
_CIRCUIT = {
    "mappings": [
        {
            "type": "value",
            "options": {
                "0": {"text": "closed", "color": "green"},
                "1": {"text": "half-open", "color": "orange"},
                "2": {"text": "open", "color": "red"},
            },
        }
    ],
    "decimals": 0,
}
_GREEN = _steps(("green", None))
_WARN = _steps(("green", None), ("yellow", 1))
_BAD = _steps(("green", None), ("red", 1))
_CACHE = _steps(("green", None), ("yellow", 0.7), ("red", 0.9))


def _count(
    title: str,
    expr: str,
    x: int,
    y: int,
    steps: dict[str, Any],
    description: str = "",
) -> dict[str, Any]:
    return panel(
        "stat",
        title,
        [target(expr, instant=True)],
        (x, y, 6, 4),
        description=description,
        field_config={"thresholds": steps, "decimals": 0},
        options=_STAT,
    )


def _tier_p95(metric: str, legend: str, ref: str) -> dict[str, Any]:
    expr = f"histogram_quantile(0.95, sum by (le, tier) (rate({metric}_bucket[{RI}])))"
    return target(expr, legend, ref)


def build_models() -> dict[str, Any]:
    """Both model servers: queue, KV cache, latency, errors, tokens and cost."""
    global _next_id
    _next_id = 0
    ts = "timeseries"
    cache = {"min": 0, "max": 1}
    panels: list[dict[str, Any]] = [
        row("Right now", 0),
        panel(
            "stat",
            "Trusted KV cache",
            [target('vllm:kv_cache_usage_perc{tier="trusted"}', instant=True)],
            (0, 1, 6, 4),
            unit="percentunit",
            description="Share of the trusted model's KV cache in use.",
            field_config={"thresholds": _CACHE, **cache},
            options=_STAT,
        ),
        panel(
            "stat",
            "External KV cache",
            [target('vllm:kv_cache_usage_perc{tier="external"}', instant=True)],
            (6, 1, 6, 4),
            unit="percentunit",
            description="Share of the external model's KV cache in use.",
            field_config={"thresholds": _CACHE, **cache},
            options=_STAT,
        ),
        _count(
            "Trusted running",
            'vllm:num_requests_running{tier="trusted"}',
            12,
            1,
            _GREEN,
        ),
        _count(
            "External running",
            'vllm:num_requests_running{tier="external"}',
            18,
            1,
            _GREEN,
        ),
        _count(
            "Trusted waiting",
            'vllm:num_requests_waiting{tier="trusted"}',
            0,
            5,
            _WARN,
        ),
        _count(
            "External waiting",
            'vllm:num_requests_waiting{tier="external"}',
            6,
            5,
            _WARN,
        ),
        _count(
            "Trusted finished",
            'sum(increase(vllm:request_success_total{tier="trusted"}[$__range]))',
            12,
            5,
            _GREEN,
        ),
        _count(
            "External finished",
            'sum(increase(vllm:request_success_total{tier="external"}[$__range]))',
            18,
            5,
            _GREEN,
        ),
        _count(
            "Trusted errors",
            "sum(increase(vllm:request_success_total"
            '{tier="trusted",finished_reason="error"}[$__range])) or vector(0)',
            0,
            9,
            _BAD,
            "Requests the trusted model finished with an error.",
        ),
        _count(
            "External errors",
            "sum(increase(vllm:request_success_total"
            '{tier="external",finished_reason="error"}[$__range])) or vector(0)',
            6,
            9,
            _BAD,
            "Requests the external model finished with an error.",
        ),
        _count(
            "Trusted preemptions",
            'sum(increase(vllm:num_preemptions_total{tier="trusted"}[$__range])) or vector(0)',
            12,
            9,
            _WARN,
        ),
        _count(
            "External preemptions",
            'sum(increase(vllm:num_preemptions_total{tier="external"}[$__range])) or vector(0)',
            18,
            9,
            _WARN,
        ),
        _count(
            "Gateway requests",
            "sum(increase(llm_requests_total[$__range]))",
            0,
            13,
            _GREEN,
        ),
        _count(
            "Gateway errors",
            'sum(increase(llm_requests_total{status!~"ok|blocked"}[$__range])) or vector(0)',
            6,
            13,
            _BAD,
        ),
        _count(
            "Blocked",
            'sum(increase(llm_requests_total{status="blocked"}[$__range])) or vector(0)',
            12,
            13,
            _WARN,
        ),
        _count(
            "Rate limited",
            "sum(increase(rate_limited_total[$__range])) or vector(0)",
            18,
            13,
            _WARN,
        ),
        panel(
            "stat",
            "Trusted circuit",
            [target('circuit_state{tier="trusted"}', instant=True)],
            (0, 17, 12, 4),
            description="Closed is healthy. Open means the trusted model is not being called.",
            field_config=_CIRCUIT,
            options=_STAT,
        ),
        panel(
            "stat",
            "External circuit",
            [target('circuit_state{tier="external"}', instant=True)],
            (12, 17, 12, 4),
            description="Closed is healthy. Open means the external model is not being called.",
            field_config=_CIRCUIT,
            options=_STAT,
        ),
        row("KV cache", 21),
        panel(
            ts,
            "KV cache usage",
            [target("max by (tier) (vllm:kv_cache_usage_perc)", "{{tier}}")],
            (0, 22, 12, 8),
            unit="percentunit",
            description="How full each model's KV cache is.",
            field_config=cache,
            overrides=_TIER_COLORS,
        ),
        panel(
            ts,
            "Prefix cache hit ratio",
            [
                target(
                    "sum by (tier) (rate(vllm:prefix_cache_hits_total"
                    f"[{RI}])) / sum by (tier) (rate(vllm:prefix_cache_queries_total[{RI}]))",
                    "{{tier}}",
                )
            ],
            (12, 22, 12, 8),
            unit="percentunit",
            description="Prompt tokens served from the prefix cache. Empty when the tier is idle.",
            field_config=cache,
            overrides=_TIER_COLORS,
        ),
        row("Tokens", 30),
        panel(
            ts,
            "Gateway tokens/s",
            [target(f"sum by (tier, type) (rate(llm_tokens_total[{RI}]))", "{{tier}} {{type}}")],
            (0, 31, 6, 8),
            description="Prompt and completion tokens the gateway recorded.",
            overrides=_TIER_COLORS,
        ),
        panel(
            ts,
            "Prompt tokens/s",
            [target(f"sum by (tier) (rate(vllm:prompt_tokens_total[{RI}]))", "{{tier}}")],
            (6, 31, 6, 8),
            description="Tokens vLLM accepted as input.",
            overrides=_TIER_COLORS,
        ),
        panel(
            ts,
            "Cached tokens/s",
            [target(f"sum by (tier) (rate(vllm:prompt_tokens_cached_total[{RI}]))", "{{tier}}")],
            (12, 31, 6, 8),
            description="Input tokens reused from the prefix cache.",
            overrides=_TIER_COLORS,
        ),
        panel(
            ts,
            "Generated tokens/s",
            [target(f"sum by (tier) (rate(vllm:generation_tokens_total[{RI}]))", "{{tier}}")],
            (18, 31, 6, 8),
            description="Tokens vLLM generated.",
            overrides=_TIER_COLORS,
        ),
        row("Latency", 39),
        panel(
            ts,
            "Gateway latency",
            quantiles("llm_latency_seconds", "tier", "{{tier}}"),
            (0, 40, 8, 8),
            unit="s",
            description="End to end at the gateway, including guardrails and the model call.",
            overrides=_TIER_COLORS,
        ),
        panel(
            ts,
            "Gateway time to first token",
            quantiles("llm_ttft_seconds", "tier", "{{tier}}"),
            (8, 40, 8, 8),
            unit="s",
            description="Streaming requests only, measured at the gateway.",
            overrides=_TIER_COLORS,
        ),
        panel(
            ts,
            "Model end-to-end latency",
            quantiles("vllm:e2e_request_latency_seconds", "tier", "{{tier}}"),
            (16, 40, 8, 8),
            unit="s",
            description="vLLM's own end-to-end time, queue included.",
            overrides=_TIER_COLORS,
        ),
        panel(
            ts,
            "Model time to first token",
            quantiles("vllm:time_to_first_token_seconds", "tier", "{{tier}}"),
            (0, 48, 8, 8),
            unit="s",
            overrides=_TIER_COLORS,
        ),
        panel(
            ts,
            "Time per output token",
            quantiles("vllm:request_time_per_output_token_seconds", "tier", "{{tier}}"),
            (8, 48, 8, 8),
            unit="s",
            description="Decode speed. Lower is faster generation.",
            overrides=_TIER_COLORS,
        ),
        panel(
            ts,
            "Prompt and output size p95",
            [
                _tier_p95("vllm:request_prompt_tokens", "prompt {{tier}}", "A"),
                _tier_p95("vllm:request_generation_tokens", "output {{tier}}", "B"),
            ],
            (16, 48, 8, 8),
            description="p95 prompt tokens and p95 generated tokens.",
            overrides=_TIER_COLORS,
        ),
        row("Scheduler", 56),
        panel(
            ts,
            "Queue, prefill and decode p95",
            [
                _tier_p95("vllm:request_queue_time_seconds", "queue {{tier}}", "A"),
                _tier_p95("vllm:request_prefill_time_seconds", "prefill {{tier}}", "B"),
                _tier_p95("vllm:request_decode_time_seconds", "decode {{tier}}", "C"),
            ],
            (0, 57, 12, 8),
            unit="s",
            description="Where a request spends its time inside vLLM.",
            overrides=_TIER_COLORS,
        ),
        panel(
            ts,
            "Admission rejections/s",
            [
                target(
                    f"sum by (tier, reason) (rate(vllm:admission_rejections_total[{RI}]))",
                    "{{tier}} {{reason}}",
                )
            ],
            (12, 57, 12, 8),
            description="Requests vLLM refused because the queue was full.",
        ),
        row("Errors", 65),
        panel(
            ts,
            "How requests finished",
            [
                target(
                    f"sum by (tier, finished_reason) (rate(vllm:request_success_total[{RI}]))",
                    "{{tier}} {{finished_reason}}",
                )
            ],
            (0, 66, 12, 8),
            unit="reqps",
            description="stop is a normal finish. error, abort and length are the ones to watch.",
        ),
        panel(
            ts,
            "Gateway requests by status",
            [target(f"sum by (status) (rate(llm_requests_total[{RI}]))", "{{status}}")],
            (12, 66, 12, 8),
            unit="reqps",
            description="ok, blocked, and upstream failures. Blocked is a policy decision.",
        ),
        row("Routing and cost", 74),
        panel(
            ts,
            "Routing decisions/s",
            [
                target(
                    f"sum by (tier, reason) (rate(routing_decisions_total[{RI}]))",
                    "{{tier}} {{reason}}",
                )
            ],
            (0, 75, 8, 8),
            description="Why the gateway chose a tier.",
        ),
        panel(
            ts,
            "Notional cost/s",
            [
                target(
                    f"sum by (client, model, alias) (rate(llm_cost_eur_total[{RI}]))",
                    "{{client}} {{model}} {{alias}}",
                )
            ],
            (8, 75, 8, 8),
            unit="currencyEUR",
            description="Estimated euros per second. The prices are not an invoice.",
        ),
        panel(
            "stat",
            "Notional cost (range)",
            [target("sum(increase(llm_cost_eur_total[$__range])) or vector(0)", instant=True)],
            (16, 75, 8, 8),
            unit="currencyEUR",
            description="Estimated euros for the selected time range.",
            field_config={"thresholds": _GREEN, "decimals": 4},
            options=_STAT,
        ),
        row("Model register", 83),
        panel(
            "table",
            "Approved models (infra/model_garden.yaml)",
            [
                target(
                    "max by (version, model, tier, served_model, max_classification) "
                    "(model_register_info)",
                    ref="A",
                    instant=True,
                    format="table",
                )
            ],
            (0, 84, 14, 6),
            description=(
                "The register the gateway loaded at startup. A request goes to the first model on "
                "its alias's route that is cleared for the request's data classification."
            ),
            options={"showHeader": True, "cellHeight": "sm", "footer": {"show": False}},
            transformations=[
                {
                    "id": "organize",
                    "options": {
                        "excludeByName": {"Time": True, "Value": True},
                        "renameByName": {
                            "model": "Model",
                            "served_model": "Serves",
                            "tier": "Tier",
                            "max_classification": "Cleared up to",
                            "version": "Register version",
                        },
                        "indexByName": {
                            "model": 0,
                            "served_model": 1,
                            "tier": 2,
                            "max_classification": 3,
                            "version": 4,
                        },
                    },
                }
            ],
        ),
        panel(
            "piechart",
            "Notional cost by model (range)",
            [
                target(
                    "sum by (model) (increase(llm_cost_eur_total[$__range]))",
                    "{{model}}",
                    instant=True,
                )
            ],
            (14, 84, 10, 6),
            unit="currencyEUR",
            description="Which approved model the money went to in the selected time range.",
            options={
                "legend": {"displayMode": "table", "placement": "right", "values": ["value"]},
                "pieType": "donut",
                "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
            },
            field_config={"decimals": 4},
        ),
    ]
    return {
        "uid": "telconova-models",
        "title": "TelcoNova models",
        "tags": ["telconova", "models"],
        "timezone": "browser",
        "refresh": "10s",
        "time": {"from": "now-1h", "to": "now"},
        "schemaVersion": 41,
        "editable": False,
        "links": _links(),
        "panels": panels,
    }


def render_models() -> str:
    return json.dumps(build_models(), indent=2, ensure_ascii=False) + "\n"


if __name__ == "__main__":
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(render(), encoding="utf-8")
    HEALTH_OUT.write_text(render_health(), encoding="utf-8")
    MODELS_OUT.write_text(render_models(), encoding="utf-8")
    print(f"wrote {OUT}")
    print(f"wrote {HEALTH_OUT}")
    print(f"wrote {MODELS_OUT}")

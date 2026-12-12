from prometheus_client import Counter, Gauge, Histogram

_LATENCY_BUCKETS = (0.05, 0.1, 0.25, 0.5, 1, 2, 4, 8, 16, 32)

LLM_REQUESTS = Counter(
    "llm_requests_total", "Chat completion requests", ["alias", "tier", "client", "status"]
)
LLM_TOKENS = Counter("llm_tokens_total", "Tokens processed", ["tier", "type"])
LLM_LATENCY = Histogram(
    "llm_latency_seconds", "End-to-end LLM latency", ["alias", "tier"], buckets=_LATENCY_BUCKETS
)
LLM_TTFT = Histogram(
    "llm_ttft_seconds", "Time to first streamed token", ["tier"], buckets=_LATENCY_BUCKETS
)
GUARDRAIL_EVENTS = Counter("guardrail_events_total", "Guardrail actions", ["type", "action"])
ROUTING_DECISIONS = Counter("routing_decisions_total", "Tier decisions", ["tier", "reason"])
LLM_COST = Counter(
    "llm_cost_eur_total",
    "Estimated (notional) cost in EUR, priced from the model register",
    ["client", "tier", "alias", "model"],
)
MODEL_REGISTER_INFO = Gauge(
    "model_register_info",
    "Approved models in the loaded model register (always 1)",
    ["version", "model", "tier", "served_model", "max_classification"],
)
CIRCUIT_STATE = Gauge("circuit_state", "Circuit state (0 closed, 1 half-open, 2 open)", ["tier"])
RATE_LIMITED = Counter("rate_limited_total", "Requests rejected by rate limit", ["client"])

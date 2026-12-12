import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from streamlit.testing.v1 import AppTest

from ui import client as orchestrator
from ui.client import OrchestratorClient, OrchestratorError, SessionExpired
from ui.debug import (
    decision_steps,
    describe_guardrail,
    explain_html,
    policy_checks,
    route_html,
    service_map_svg,
    summary,
)

APP = str(Path(orchestrator.__file__).with_name("app.py"))
CUSTOMERS = [
    {"customer_id": "C001", "name": "Anna Becker"},
    {"customer_id": "C002", "name": "Luca Rossi"},
]
DEBUG: dict[str, Any] = {
    "request_id": "abc123",
    "route": "billing",
    "agent": "billing",
    "tools": ["get_bill"],
    "alias": "telco-chat",
    "tier": "trusted",
    "routing_reason": "customer_context",
    "guardrails": ["IBAN:redact:1"],
    "latency_ms": 812.4,
    "calls": [
        {"purpose": "router", "alias": "telco-chat", "tier": "trusted", "guardrails": []},
        {
            "purpose": "billing",
            "alias": "telco-chat",
            "tier": "trusted",
            "routing_reason": "customer_context",
            "guardrails": ["IBAN:redact:1"],
        },
    ],
    "error": None,
}


def sse(tokens: list[str], reply: str, debug: dict[str, Any]) -> str:
    events = [f"event: token\ndata: {json.dumps({'token': t})}\n\n" for t in tokens]
    events.append(f"event: done\ndata: {json.dumps({'reply': reply, 'debug': debug})}\n\n")
    return "".join(events)


def orchestrator_stub(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/customers":
        return httpx.Response(200, json=CUSTOMERS)
    if request.url.path == "/sessions":
        return httpx.Response(200, json={"session_id": "s1", "customer_id": "C001"})
    body = json.loads(request.content)
    if body["session_id"] == "gone":
        return httpx.Response(404, json={"detail": "unknown session"})
    return httpx.Response(
        200, text=sse(["Your bill ", "is 42.50 EUR."], "Your bill is 42.50 EUR.", DEBUG)
    )


@pytest.fixture
def client() -> OrchestratorClient:
    return OrchestratorClient("http://orch", transport=httpx.MockTransport(orchestrator_stub))


def test_client_lists_customers_and_opens_sessions(client: OrchestratorClient) -> None:
    assert client.customers() == CUSTOMERS
    assert client.new_session("C001") == "s1"


def test_client_streams_tokens_and_captures_the_done_event(client: OrchestratorClient) -> None:
    done: dict[str, Any] = {}
    tokens = list(client.stream_chat("s1", "my bill", done))
    assert tokens == ["Your bill ", "is 42.50 EUR."]
    assert done["reply"] == "Your bill is 42.50 EUR."
    assert done["debug"]["agent"] == "billing"


def test_client_reports_an_expired_session(client: OrchestratorClient) -> None:
    with pytest.raises(SessionExpired):
        list(client.stream_chat("gone", "hi", {}))


def test_client_wraps_connection_errors() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    down = OrchestratorClient("http://orch", transport=httpx.MockTransport(refuse))
    with pytest.raises(OrchestratorError):
        down.customers()
    with pytest.raises(OrchestratorError):
        list(down.stream_chat("s1", "hi", {}))


def test_summary_shows_every_field_r5_asks_for() -> None:
    rows = dict(summary(DEBUG))
    assert rows["Agent"] == "billing"
    assert rows["Tools called"] == "get_bill"
    assert rows["Model alias"] == "telco-chat"
    assert rows["Tier"] == "trusted (customer_context)"
    assert rows["Guardrails"] == "IBAN:redact:1"
    assert rows["Latency"] == "812 ms"
    assert "Error" not in rows


def test_summary_for_a_blocked_message_and_an_error() -> None:
    rows = dict(summary({"route": "blocked", "guardrails": ["salary_request:block:1"]}))
    assert rows["Agent"] == "-" and rows["Tier"] == "-" and rows["Tools called"] == "-"
    assert rows["Guardrails"] == "salary_request:block:1"
    assert dict(summary({"error": "trusted_tier_unavailable"}))["Error"] == (
        "trusted_tier_unavailable"
    )


GENERAL = {
    "route": "general",
    "latency_ms": 2689,
    "tier": "external",
    "calls": [
        {
            "purpose": "router",
            "alias": "telco-chat",
            "tier": "trusted",
            "routing_reason": "alias_trusted_only",
        },
        {
            "purpose": "general",
            "alias": "telco-general",
            "tier": "external",
            "routing_reason": "general_no_sensitive_data",
        },
    ],
}
BLOCKED = {
    "route": "blocked",
    "guardrails": ["salary_request:block:1"],
    "latency_ms": 3,
    "calls": [
        {
            "purpose": "router",
            "alias": "telco-chat",
            "tier": None,
            "guardrails": ["salary_request:block:1"],
        }
    ],
}


def test_policy_checks_stop_at_the_first_failure() -> None:
    assert policy_checks("tool_messages") == [
        ("Alias allows external", "pass"),
        ("No customer context", "pass"),
        ("No tool results", "fail"),
        ("No sensitive values", "skip"),
    ]
    assert {state for _, state in policy_checks("general_no_sensitive_data")} == {"pass"}
    assert policy_checks(None) == [] and policy_checks("something_new") == []


def test_guardrails_read_as_sentences() -> None:
    assert describe_guardrail("IBAN:redact:1") == "Masked 1 IBAN as [IBAN]"
    assert describe_guardrail("PHONE:redact:2") == "Masked 2 phone numbers as [PHONE]"
    assert describe_guardrail("salary_request:block:1") == "Blocked by the salary request rule"


def test_steps_place_the_tool_between_the_agent_calls() -> None:
    steps = decision_steps(DEBUG, "Anna Becker (C001)")
    assert [s["tone"] for s in steps] == ["you", "trusted", "trusted", "tool", "reply"]
    assert steps[1]["title"] == "Router picked Billing agent"
    # The whole ID, so it can be pasted into Grafana's request ID filter.
    assert steps[0]["tags"] == ["request_id abc123"]
    assert "IBAN:redact:1" in steps[2]["tags"]
    assert any("Masked 1 IBAN" in line for line in steps[2]["why"])


def test_steps_use_tool_runs_and_show_a_rejected_call() -> None:
    debug = {
        **DEBUG,
        "customer_id": "C001",
        "calls": [
            *DEBUG["calls"],
            {"purpose": "billing", "alias": "telco-chat", "tier": "trusted"},
        ],
        "tool_runs": [
            {
                "name": "get_bill",
                "status": "rejected",
                "error": "extra customer_id",
                "after_call": 1,
            },
            {
                "name": "get_bill",
                "status": "ok",
                "args": {"month": "2026-11"},
                "fields": ["total_eur"],
                "latency_ms": 4.2,
                "after_call": 2,
            },
        ],
    }
    steps = decision_steps(debug)
    assert steps[3]["title"] == "Rejected the call to get_bill"
    assert steps[5]["title"] == "Looked up get_bill(month=2026-11)"
    assert "customer_id=C001" in steps[5]["tags"]


def test_general_question_passes_every_policy_check_and_lights_external() -> None:
    steps = decision_steps(GENERAL)
    assert steps[2]["tone"] == "external"
    *checks, verdict = steps[2]["checks"]
    assert {state for _, state in checks} == {"pass"}
    assert verdict == ("→ external", "verdict-external")
    svg = service_map_svg(GENERAL)
    assert 'class="tn-box tn-b-external"' in svg and "1 call" in svg
    assert "answered on external" in route_html(GENERAL)


def test_a_repeated_tier_rule_is_explained_once() -> None:
    call = {"purpose": "billing", "alias": "telco-chat", "tier": "trusted"}
    rule = {"routing_reason": "alias_trusted_only"}
    debug = {"route": "billing", "calls": [{**call, **rule, "purpose": "router"}, {**call, **rule}]}
    router, agent = decision_steps(debug)[1:3]
    assert router["checks"][0] == ("Alias allows external", "fail")
    assert router["checks"][-1] == ("→ trusted", "verdict-trusted")
    assert agent["checks"] == [] and "same rule" in agent["why"][-1]


def test_blocked_message_stops_at_the_gateway() -> None:
    steps = decision_steps(BLOCKED)
    assert steps[1]["tone"] == "blocked"
    assert steps[1]["title"] == "Gateway blocked the message before any model"
    svg = service_map_svg(BLOCKED)
    assert "blocked: salary request" in svg and "tn-stop" in svg
    assert 'class="tn-box tn-b-trusted"' not in svg
    assert "blocked at gateway" in route_html(BLOCKED)


def test_trusted_outage_explains_fail_closed() -> None:
    debug = {"error": "trusted_tier_unavailable", "calls": [], "latency_ms": 10}
    last = decision_steps(debug)[-1]
    assert last["tone"] == "error" and "never falls back" in last["why"][0]
    assert "down" in service_map_svg(debug)
    assert "stopped before routing" in service_map_svg(debug)
    assert "?" not in route_html(debug) and "Policy gateway" in route_html(debug)


def test_explain_html_escapes_text() -> None:
    page = explain_html({**DEBUG, "tools": ["<script>"]})
    assert "<script>" not in page and "&lt;script&gt;" in page


class FakeClient:
    """Stands in for OrchestratorClient inside the Streamlit app."""

    reachable = True
    expire_first_chat = False

    def __init__(self, base_url: str, **_: Any) -> None:
        self.sessions: list[str] = []
        self.chats: list[tuple[str, str]] = []

    def customers(self) -> list[dict[str, str]]:
        if not self.reachable:
            raise OrchestratorError("down")
        return CUSTOMERS

    def new_session(self, customer_id: str) -> str:
        self.sessions.append(customer_id)
        return f"s{len(self.sessions)}"

    def stream_chat(self, session_id: str, message: str, done: dict[str, Any]) -> Iterator[str]:
        if FakeClient.expire_first_chat and not self.chats:
            self.chats.append((session_id, message))
            raise SessionExpired("gone")
        self.chats.append((session_id, message))
        yield "Your bill "
        yield "is 42.50 EUR."
        done.update({"reply": "Your bill is 42.50 EUR.", "debug": DEBUG})


@pytest.fixture
def app(monkeypatch: pytest.MonkeyPatch) -> AppTest:
    FakeClient.reachable = True
    FakeClient.expire_first_chat = False
    monkeypatch.setattr(orchestrator, "OrchestratorClient", FakeClient)
    return AppTest.from_file(APP, default_timeout=10)


def fake(app: AppTest) -> FakeClient:
    client: FakeClient = app.session_state["client"]
    return client


def test_app_opens_a_session_for_the_first_customer(app: AppTest) -> None:
    app.run()
    assert not app.exception
    assert app.selectbox[0].options == ["Anna Becker (C001)", "Luca Rossi (C002)"]
    assert fake(app).sessions == ["C001"]
    assert any("Signed in as Anna Becker (C001)" in block.value for block in app.html)


def test_app_chat_shows_reply_and_debug_panel(app: AppTest) -> None:
    app.run()
    app.chat_input[0].set_value("How much is my bill?").run()
    assert not app.exception
    assert fake(app).chats == [("s1", "How much is my bill?")]
    texts = [m.value for m in app.markdown]
    assert "Your bill is 42.50 EUR." in texts
    panel = "\n".join(block.value for block in app.html)
    for expected in (
        "Billing agent",
        "get_bill",
        "telco-chat",
        "trusted",
        "IBAN:redact:1",
        "812 ms",
    ):
        assert expected in panel
    assert len(app.dataframe) == 0
    assert app.session_state["messages"][-1]["debug"]["tier"] == "trusted"


def test_app_switching_customer_starts_a_new_conversation(app: AppTest) -> None:
    app.run()
    app.chat_input[0].set_value("my bill").run()
    app.selectbox[0].set_value("C002").run()
    assert fake(app).sessions == ["C001", "C002"]
    assert app.session_state["messages"] == []


def test_app_example_button_sends_the_question(app: AppTest) -> None:
    app.run()
    button = next(b for b in app.button if b.label == "What is my credit limit?")
    button.click().run()
    assert fake(app).chats[-1][1] == "What is my credit limit?"


def test_app_reopens_an_expired_session_and_retries(app: AppTest) -> None:
    FakeClient.expire_first_chat = True
    app.run()
    app.chat_input[0].set_value("my bill").run()
    assert not app.exception
    assert fake(app).sessions == ["C001", "C001"]
    assert fake(app).chats == [("s1", "my bill"), ("s2", "my bill")]
    assert "Your bill is 42.50 EUR." in [m.value for m in app.markdown]


def test_app_shows_an_error_when_the_orchestrator_is_down(app: AppTest) -> None:
    FakeClient.reachable = False
    app.run()
    assert not app.exception
    assert "not reachable" in app.error[0].value

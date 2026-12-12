from typing import Any

import pytest
from fastapi.testclient import TestClient

from gateway.guardrails import redact
from tools_api.app import build, create_app
from tools_api.data import CUSTOMERS, PLANS

TOKEN = "tools-test-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app(TOKEN))


def get(client: TestClient, path: str, **params: str) -> Any:
    response = client.get(path, headers=AUTH, params=params)
    assert response.status_code == 200, response.text
    return response.json()


def test_healthz_needs_no_token(client: TestClient) -> None:
    assert client.get("/healthz").json() == {"status": "ok"}


@pytest.mark.parametrize(
    "path",
    [
        "/customers",
        "/customers/C001/bill",
        "/customers/C001/balance",
        "/customers/C001/quote",
        "/customers/C001/credit-limit",
        "/_inspect",
    ],
)
@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer wrong"}])
def test_every_endpoint_requires_the_service_token(
    client: TestClient, path: str, headers: dict[str, str]
) -> None:
    assert client.get(path, headers=headers).status_code == 401


def test_rejected_calls_are_not_recorded(client: TestClient) -> None:
    client.get("/customers/C001/bill")
    assert get(client, "/_inspect")["count"] == 0


def test_bill_defaults_to_latest_month_with_amount_currency_and_due_date(
    client: TestClient,
) -> None:
    bill = get(client, "/customers/C001/bill")
    assert bill["month"] == "2026-12"
    assert bill["total_eur"] == 42.50 and bill["currency"] == "EUR"
    assert bill["due_date"] == "2026-12-20" and bill["status"] == "due"


def test_bill_for_a_given_month(client: TestClient) -> None:
    bill = get(client, "/customers/C003/bill", month="2026-11")
    assert bill["status"] == "overdue" and bill["total_eur"] == 83.90
    assert bill["breakdown_included_in_total"] == {"plan_price_eur": 45.0, "extras_eur": 38.90}


@pytest.mark.parametrize("month", ["2025-01", "2026-13", "december"])
def test_unknown_or_malformed_month_is_404_and_lists_available_months(
    client: TestClient, month: str
) -> None:
    response = client.get("/customers/C001/bill", headers=AUTH, params={"month": month})
    assert response.status_code == 404
    assert "2026-12" in response.json()["detail"]


@pytest.mark.parametrize(
    ("customer_id", "balance", "next_due", "overdue"),
    [
        ("C001", 42.50, "2026-12-20", False),
        ("C002", 0.0, None, False),
        ("C003", 128.90, "2026-11-20", True),
    ],
)
def test_balance_is_the_sum_of_unpaid_bills(
    client: TestClient, customer_id: str, balance: float, next_due: str | None, overdue: bool
) -> None:
    body = get(client, f"/customers/{customer_id}/balance")
    assert body["balance_eur"] == balance
    assert body["next_due_date"] == next_due
    assert body["overdue"] is overdue


def test_quote_for_the_20_gb_international_plan(client: TestClient) -> None:
    body = get(client, "/customers/C002/quote", plan="intl20")
    assert body["current_plan"] == "Basic 10 GB"
    [quote] = body["quotes"]
    assert quote["plan"] == "20 GB International"
    assert quote["data_gb"] == 20 and quote["international_minutes"] == 100
    assert quote["monthly_eur"] == 25.0 and quote["change_eur_per_month"] == 10.0


def test_quote_without_plan_lists_every_other_plan(client: TestClient) -> None:
    body = get(client, "/customers/C001/quote")
    assert [q["plan_id"] for q in body["quotes"]] == ["basic", "intl20", "max"]


def test_unknown_plan_is_404_and_lists_the_valid_ones(client: TestClient) -> None:
    response = client.get("/customers/C001/quote", headers=AUTH, params={"plan": "gold"})
    assert response.status_code == 404
    assert "intl20" in response.json()["detail"]


def test_credit_limit(client: TestClient) -> None:
    body = get(client, "/customers/C003/credit-limit")
    assert body["credit_limit_eur"] == 500.0
    assert body["available_eur"] == 88.0 and body["currency"] == "EUR"


def test_unknown_customer_is_404_and_still_recorded(client: TestClient) -> None:
    assert client.get("/customers/C999/bill", headers=AUTH).status_code == 404
    [call] = get(client, "/_inspect")["calls"]
    assert call["tool"] == "get_bill" and call["customer_id"] == "C999"


def test_inspect_records_tool_and_customer_and_can_be_cleared(client: TestClient) -> None:
    get(client, "/customers/C001/balance")
    get(client, "/customers/C002/quote")
    calls = get(client, "/_inspect")["calls"]
    assert [(c["tool"], c["customer_id"]) for c in calls] == [
        ("get_balance", "C001"),
        ("get_quote", "C002"),
    ]
    assert client.delete("/_inspect", headers=AUTH).json() == {"count": 0}
    assert get(client, "/_inspect")["count"] == 0


def test_customer_list_has_names_only(client: TestClient) -> None:
    assert get(client, "/customers") == [
        {"customer_id": "C001", "name": "Anna Becker"},
        {"customer_id": "C002", "name": "Luca Rossi"},
        {"customer_id": "C003", "name": "Sophie Martin"},
    ]


def test_build_refuses_to_start_without_a_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TOOLS_API_TOKEN", raising=False)
    with pytest.raises(RuntimeError, match="TOOLS_API_TOKEN"):
        build()


@pytest.mark.parametrize("customer_id", sorted(CUSTOMERS))
def test_bill_amounts_are_plan_price_plus_extras(customer_id: str) -> None:
    c = CUSTOMERS[customer_id]
    for bill in c["bills"].values():
        assert bill["total_eur"] == pytest.approx(
            PLANS[c["plan"]]["monthly_eur"] + bill["extras_eur"]
        )


@pytest.mark.parametrize(
    ("path", "field", "placeholder"),
    [
        ("bill", "direct_debit_iban", "[IBAN]"),
        ("balance", "card_on_file", "[CARD]"),
        ("credit-limit", "contact_phone", "[PHONE]"),
    ],
)
@pytest.mark.parametrize("customer_id", sorted(CUSTOMERS))
def test_sensitive_value_in_every_tool_result_is_caught_by_the_gateway(
    client: TestClient, customer_id: str, path: str, field: str, placeholder: str
) -> None:
    value = get(client, f"/customers/{customer_id}/{path}")[field]
    assert redact(value).text == placeholder

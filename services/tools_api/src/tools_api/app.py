import hmac
import logging
import os
import re
import time
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Query

from common.telemetry import setup_telemetry
from tools_api.data import CUSTOMERS, PLANS

logger = logging.getLogger(__name__)

_MONTH = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
_UNPAID = {"due", "overdue"}


def _unpaid(c: dict[str, Any]) -> list[dict[str, Any]]:
    return sorted(
        (b for b in c["bills"].values() if b["status"] in _UNPAID), key=lambda b: b["due_date"]
    )


def create_app(service_token: str) -> FastAPI:
    """An empty `service_token` disables auth; only tests do that, `build()` refuses it."""
    app = FastAPI(title="TelcoNova tools-api (mock)")
    calls: list[dict[str, Any]] = []
    app.state.calls = calls

    def require_token(authorization: str | None = Header(None)) -> None:
        if service_token and not hmac.compare_digest(
            (authorization or "").encode(), f"Bearer {service_token}".encode()
        ):
            raise HTTPException(401, "invalid service token")

    def customer(customer_id: str, tool: str) -> dict[str, Any]:
        calls.append({"at": time.time(), "tool": tool, "customer_id": customer_id})
        logger.info("tool call", extra={"tool": tool, "customer_id": customer_id})
        if customer_id not in CUSTOMERS:
            raise HTTPException(404, "unknown customer")
        return CUSTOMERS[customer_id]

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/customers", dependencies=[Depends(require_token)])
    def list_customers() -> list[dict[str, str]]:
        """Display names for the demo login picker only."""
        return [{"customer_id": cid, "name": c["name"]} for cid, c in CUSTOMERS.items()]

    @app.get("/customers/{customer_id}/bill", dependencies=[Depends(require_token)])
    def get_bill(customer_id: str, month: str | None = Query(None)) -> dict[str, Any]:
        c = customer(customer_id, "get_bill")
        month = month or max(c["bills"])
        if not _MONTH.match(month) or month not in c["bills"]:
            raise HTTPException(404, f"no bill for {month}; available: {sorted(c['bills'])}")
        bill = c["bills"][month]
        return {
            "month": month,
            "total_eur": bill["total_eur"],
            "currency": "EUR",
            "status": bill["status"],
            "due_date": bill["due_date"],
            "breakdown_included_in_total": {
                "plan_price_eur": PLANS[c["plan"]]["monthly_eur"],
                "extras_eur": bill["extras_eur"],
            },
            "plan": PLANS[c["plan"]]["name"],
            "direct_debit_iban": c["iban"],
        }

    @app.get("/customers/{customer_id}/balance", dependencies=[Depends(require_token)])
    def get_balance(customer_id: str) -> dict[str, Any]:
        c = customer(customer_id, "get_balance")
        unpaid = _unpaid(c)
        return {
            "balance_eur": round(sum(b["total_eur"] for b in unpaid), 2),
            "currency": "EUR",
            "next_due_date": unpaid[0]["due_date"] if unpaid else None,
            "overdue": any(b["status"] == "overdue" for b in unpaid),
            "card_on_file": c["card_on_file"],
        }

    @app.get("/customers/{customer_id}/quote", dependencies=[Depends(require_token)])
    def get_quote(customer_id: str, plan: str | None = Query(None)) -> dict[str, Any]:
        c = customer(customer_id, "get_quote")
        if plan is not None and plan not in PLANS:
            raise HTTPException(404, f"unknown plan {plan}; available: {sorted(PLANS)}")
        current = PLANS[c["plan"]]
        targets = [plan] if plan else [p for p in PLANS if p != c["plan"]]
        return {
            "current_plan": current["name"],
            "current_monthly_eur": current["monthly_eur"],
            "currency": "EUR",
            "quotes": [
                {
                    "plan_id": p,
                    "plan": PLANS[p]["name"],
                    "monthly_eur": PLANS[p]["monthly_eur"],
                    "data_gb": PLANS[p]["data_gb"],
                    "international_minutes": PLANS[p]["international_minutes"],
                    "change_eur_per_month": round(
                        PLANS[p]["monthly_eur"] - current["monthly_eur"], 2
                    ),
                }
                for p in targets
            ],
        }

    @app.get("/customers/{customer_id}/credit-limit", dependencies=[Depends(require_token)])
    def get_credit_limit(customer_id: str) -> dict[str, Any]:
        c = customer(customer_id, "get_credit_limit")
        return {
            "credit_limit_eur": c["credit_limit_eur"],
            "credit_used_eur": c["credit_used_eur"],
            "available_eur": round(c["credit_limit_eur"] - c["credit_used_eur"], 2),
            "currency": "EUR",
            "contact_phone": c["phone"],
        }

    @app.get("/_inspect", dependencies=[Depends(require_token)])
    def inspect() -> dict[str, Any]:
        return {"count": len(calls), "calls": calls}

    @app.delete("/_inspect", dependencies=[Depends(require_token)])
    def clear() -> dict[str, int]:
        calls.clear()
        return {"count": 0}

    return app


def build() -> FastAPI:
    """Uvicorn entry point: `uvicorn --factory tools_api.app:build`."""
    token = os.environ.get("TOOLS_API_TOKEN", "")
    if not token:
        raise RuntimeError("TOOLS_API_TOKEN must be set")
    app = create_app(token)
    setup_telemetry("tools-api", app)
    return app

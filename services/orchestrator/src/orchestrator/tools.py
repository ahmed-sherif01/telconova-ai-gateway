"""Tool schemas shown to the model and their server-side execution.

The model never sees or supplies `customer_id`: the orchestrator injects it from the session.
Argument models forbid extra fields, so an attempt to pass `customer_id` is an invalid call.
"""

import json
from typing import Any, Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError


class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid")


class GetBillArgs(_Args):
    month: str | None = Field(
        None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$", description="Billing month as YYYY-MM"
    )


class GetBalanceArgs(_Args):
    pass


class GetQuoteArgs(_Args):
    plan: Literal["basic", "intl20", "plus", "max"] | None = Field(
        None,
        description=(
            "Target plan: basic = 10 GB; intl20 = 20 GB with 100 international minutes; "
            "plus = 50 GB; max = unlimited data with 300 international minutes. "
            "Omit to quote every other plan."
        ),
    )


class GetCreditLimitArgs(_Args):
    pass


TOOL_ARGS: dict[str, type[_Args]] = {
    "get_bill": GetBillArgs,
    "get_balance": GetBalanceArgs,
    "get_quote": GetQuoteArgs,
    "get_credit_limit": GetCreditLimitArgs,
}

_DESCRIPTIONS = {
    "get_bill": "Get the customer's bill for a month (latest if month is omitted).",
    "get_balance": "Get the customer's current outstanding balance.",
    "get_quote": "Quote the monthly price of changing to another plan.",
    "get_credit_limit": "Get the customer's credit limit and how much is used.",
}

AGENT_TOOLS: dict[str, list[str]] = {
    "billing": ["get_bill", "get_balance"],
    "plans_limits": ["get_quote", "get_credit_limit"],
}


def tool_specs(agent: str) -> list[dict[str, Any]]:
    specs = []
    for name in AGENT_TOOLS[agent]:
        schema = TOOL_ARGS[name].model_json_schema()
        schema.pop("title", None)
        specs.append(
            {
                "type": "function",
                "function": {
                    "name": name,
                    "description": _DESCRIPTIONS[name],
                    "parameters": schema,
                },
            }
        )
    return specs


class InvalidToolCall(Exception):
    pass


def validate_call(agent: str, call: dict[str, Any]) -> tuple[str, _Args]:
    function = call.get("function") or {}
    name = function.get("name", "")
    if name not in AGENT_TOOLS[agent]:
        raise InvalidToolCall(f"unknown tool '{name}'; available: {AGENT_TOOLS[agent]}")
    raw = function.get("arguments") or "{}"
    try:
        args = json.loads(raw) if isinstance(raw, str) else raw
        return name, TOOL_ARGS[name].model_validate(args)
    except (ValueError, ValidationError) as exc:
        errors = (
            "; ".join(f"{'.'.join(map(str, e['loc'])) or 'args'}: {e['msg']}" for e in exc.errors())
            if isinstance(exc, ValidationError)
            else "arguments are not valid JSON"
        )
        raise InvalidToolCall(f"invalid arguments for {name}: {errors}") from exc


class ToolsClient:
    def __init__(
        self,
        base_url: str,
        token: str,
        timeout_s: float = 10.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        self._client = httpx.AsyncClient(
            base_url=base_url, headers=headers, timeout=timeout_s, transport=transport
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def customers(self) -> list[dict[str, str]]:
        response = await self._client.get("/customers")
        response.raise_for_status()
        result: list[dict[str, str]] = response.json()
        return result

    async def run(self, name: str, args: _Args, customer_id: str) -> dict[str, Any]:
        paths = {
            "get_bill": "bill",
            "get_balance": "balance",
            "get_quote": "quote",
            "get_credit_limit": "credit-limit",
        }
        params = args.model_dump(exclude_none=True)
        response = await self._client.get(f"/customers/{customer_id}/{paths[name]}", params=params)
        if response.status_code == 404:
            return {"error": response.json().get("detail", "not found")}
        response.raise_for_status()
        result: dict[str, Any] = response.json()
        return result

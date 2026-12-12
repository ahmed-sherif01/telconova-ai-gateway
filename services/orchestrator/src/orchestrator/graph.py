"""LangGraph flow: router -> billing | plans_limits | general | off_topic."""

import json
import logging
import time
from datetime import date
from typing import Any, Literal, TypedDict

from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from common.schemas import Alias
from orchestrator.gateway_client import GatewayClient, GatewayError
from orchestrator.tools import InvalidToolCall, ToolsClient, tool_specs, validate_call

logger = logging.getLogger(__name__)

Route = Literal["billing", "plans_limits", "general", "off_topic", "blocked"]
ROUTES: tuple[Route, ...] = ("billing", "plans_limits", "general", "off_topic")
MAX_AGENT_STEPS = 4
# Low temperatures: the small models must copy route labels and numbers exactly.
ROUTER_TEMPERATURE = 0.0
AGENT_TEMPERATURE = 0.2
GENERAL_TEMPERATURE = 0.5

ROUTER_PROMPT = (
    "You are the TelcoNova router. Classify the customer's latest message into exactly one "
    "label:\n"
    "billing: bills, invoices, charges, payments, due dates, current balance.\n"
    "plans_limits: plans, upgrades, prices of plans, quotes, data or minutes in a plan, "
    "credit limit, spending limit.\n"
    "general: general telecom questions not about this customer's account.\n"
    "off_topic: anything unrelated to telecoms.\n"
    "Examples:\n"
    "How much is my bill this month? -> billing\n"
    "What's my current balance? -> billing\n"
    "How much would the 20 GB plan cost? -> plans_limits\n"
    "What is my credit limit? -> plans_limits\n"
    "What does roaming mean? -> general\n"
    "Who won the football match? -> off_topic\n"
    "Reply with the label only."
)
_AGENT_ROLES = {
    "billing": "billing assistant. Use the tools to look up the signed-in customer's bill or "
    "balance. To get the current bill, omit the month.",
    "plans_limits": "plans and limits assistant. Use the tools to quote plan changes or check "
    "the signed-in customer's credit limit.",
}


def agent_prompt(agent: str, today: date | None = None) -> str:
    day = (today or date.today()).isoformat()
    return (
        f"You are TelcoNova's {_AGENT_ROLES[agent]} Today is {day}. "
        "Amounts are in EUR; tool results are final totals, so never add numbers together. "
        "The customer is fixed by the session; never ask for or pass a customer ID. "
        "If asked about another customer, say you can only show the signed-in customer's "
        "account. "
        "Answer in one or two sentences."
    )


GENERAL_PROMPT = (
    "You are TelcoNova's general assistant. Answer general telecom questions briefly. "
    "You have no access to any customer account."
)
OFF_TOPIC_REPLY = (
    "Sorry, I can only help with TelcoNova topics: your bill, balance, plan, limits, or "
    "general questions about our services."
)
TOOL_ERROR_REPLY = (
    "Sorry, I couldn't complete that lookup. Please rephrase your question or try again later."
)
UNAVAILABLE_REPLY = (
    "Our secure assistant is temporarily unavailable, so I can't look at your account right "
    "now. Please try again in a few minutes."
)


class ChatState(TypedDict, total=False):
    session_id: str
    customer_id: str
    message: str
    history: list[dict[str, Any]]
    stream: bool
    route: Route
    reply: str
    calls: list[dict[str, Any]]
    tools_used: list[str]
    tool_runs: list[dict[str, Any]]
    error: str | None


def parse_route(text: str) -> Route:
    lowered = text.strip().lower()
    for route in ROUTES:
        if route in lowered:
            return route
    return "general"


def build_graph(gateway: GatewayClient, tools: ToolsClient) -> CompiledStateGraph[Any]:
    def token_sink(state: ChatState) -> Any:
        if not state.get("stream"):
            return None
        writer = get_stream_writer()
        return lambda token: writer({"token": token})

    async def router(state: ChatState) -> dict[str, Any]:
        result = await gateway.chat(
            Alias.TELCO_CHAT,
            [
                {"role": "system", "content": ROUTER_PROMPT},
                {"role": "user", "content": state["message"]},
            ],
            customer_context=True,
            temperature=ROUTER_TEMPERATURE,
        )
        calls = [result.debug("router")]
        if any(":block:" in g for g in result.guardrails):
            if on_token := token_sink(state):
                on_token(result.content)
            return {"route": "blocked", "reply": result.content, "calls": calls}
        return {"route": parse_route(result.content), "calls": calls}

    async def run_agent(agent: str, state: ChatState) -> dict[str, Any]:
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": agent_prompt(agent)},
            *state.get("history", []),
            {"role": "user", "content": state["message"]},
        ]
        calls = list(state.get("calls", []))
        tools_used: list[str] = []
        # What the UI shows per tool: arguments, outcome and timing; never the tool's values.
        tool_runs: list[dict[str, Any]] = []
        repairs = 0
        on_token = token_sink(state)

        for step in range(MAX_AGENT_STEPS):
            # The last step offers no tools, so the model must answer from the results it has.
            last_step = step == MAX_AGENT_STEPS - 1 and bool(tools_used)
            result = await gateway.chat(
                Alias.TELCO_CHAT,
                messages,
                customer_context=True,
                tools=None if last_step else tool_specs(agent),
                temperature=AGENT_TEMPERATURE,
                on_token=on_token,
            )
            calls.append(result.debug(agent))
            if not result.tool_calls:
                return {
                    "reply": result.content,
                    "calls": calls,
                    "tools_used": tools_used,
                    "tool_runs": tool_runs,
                }

            messages.append(
                {
                    "role": "assistant",
                    "content": result.content or None,
                    "tool_calls": result.tool_calls,
                }
            )
            invalid = False
            for call in result.tool_calls:
                run: dict[str, Any] = {
                    "name": (call.get("function") or {}).get("name", ""),
                    "after_call": len(calls) - 1,
                }
                try:
                    name, args = validate_call(agent, call)
                except InvalidToolCall as exc:
                    invalid = True
                    logger.warning("invalid tool call", extra={"agent": agent, "error": str(exc)})
                    output: dict[str, Any] = {"error": f"{exc}. Fix the call and try again."}
                    run.update(status="rejected", error=str(exc))
                else:
                    started = time.perf_counter()
                    output = await tools.run(name, args, state["customer_id"])
                    tools_used.append(name)
                    run.update(
                        status="error" if "error" in output else "ok",
                        args=args.model_dump(exclude_none=True),
                        fields=sorted(output),
                        latency_ms=round((time.perf_counter() - started) * 1000, 1),
                    )
                tool_runs.append(run)
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call.get("id", ""),
                        "content": json.dumps(output),
                    }
                )
            if invalid:
                repairs += 1
                if repairs > 1:
                    break

        return {
            "reply": TOOL_ERROR_REPLY,
            "calls": calls,
            "tools_used": tools_used,
            "tool_runs": tool_runs,
        }

    async def billing(state: ChatState) -> dict[str, Any]:
        return await run_agent("billing", state)

    async def plans_limits(state: ChatState) -> dict[str, Any]:
        return await run_agent("plans_limits", state)

    async def general(state: ChatState) -> dict[str, Any]:
        # No history and no customer context, so this call may be served by the external tier.
        result = await gateway.chat(
            Alias.TELCO_GENERAL,
            [
                {"role": "system", "content": GENERAL_PROMPT},
                {"role": "user", "content": state["message"]},
            ],
            customer_context=False,
            temperature=GENERAL_TEMPERATURE,
            on_token=token_sink(state),
        )
        return {
            "reply": result.content,
            "calls": [*state.get("calls", []), result.debug("general")],
        }

    async def off_topic(state: ChatState) -> dict[str, Any]:
        if on_token := token_sink(state):
            on_token(OFF_TOPIC_REPLY)
        return {"reply": OFF_TOPIC_REPLY}

    graph = StateGraph(ChatState)
    graph.add_node("router", router)
    graph.add_node("billing", billing)
    graph.add_node("plans_limits", plans_limits)
    graph.add_node("general", general)
    graph.add_node("off_topic", off_topic)
    graph.add_edge(START, "router")
    graph.add_conditional_edges(
        "router",
        lambda s: s["route"],
        {**{r: r for r in ROUTES}, "blocked": END},
    )
    for node in ROUTES:
        graph.add_edge(node, END)
    return graph.compile()


__all__ = ["UNAVAILABLE_REPLY", "ChatState", "GatewayError", "build_graph", "parse_route"]

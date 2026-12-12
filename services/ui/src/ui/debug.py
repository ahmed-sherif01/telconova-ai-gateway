"""Turn the orchestrator's debug info into views that explain a reply.

Three views, all plain HTML so Streamlit renders them without a component:

- `route_html`: one line with the path and the headline facts.
- `service_map_html`: the services, with the path this reply took lit up.
- `decisions_html`: every step in order, each with the reason it went that way.
"""

import base64
import html
from collections import Counter
from typing import Any, NamedTuple, TypedDict

from ui.theme import MAP_CSS

_NONE = "-"

AGENT_NAMES = {
    "router": "Router",
    "billing": "Billing agent",
    "plans_limits": "Plans agent",
    "general": "General assistant",
    "off_topic": "Off-topic reply",
    "blocked": "Blocked",
}
_ROUTE_WHY = {
    "billing": "It is about this customer's bill or balance, so the billing agent takes it.",
    "plans_limits": "It is about plans, quotes or limits, so the plans agent takes it.",
    "general": "It is a general telecom question with no account data, "
    "so the general assistant takes it.",
    "off_topic": "It is not about telecoms, so a fixed reply is sent and no agent runs.",
}

# The gateway's tier policy, in the order `decide_tier` checks it.
# Each entry: the reason code it returns when the check fails, and how to say the check.
POLICY_CHECKS: tuple[tuple[str, str], ...] = (
    ("alias_trusted_only", "Alias allows external"),
    ("customer_context", "No customer context"),
    ("tool_messages", "No tool results"),
    ("guardrail_finding", "No sensitive values"),
)
_EXTERNAL_OK = "general_no_sensitive_data"
REASON_WHY = {
    "alias_trusted_only": "The alias telco-chat may only run on the trusted model.",
    "customer_context": "The call carries customer context, so it must stay trusted.",
    "tool_messages": "The conversation holds tool results, so it must stay trusted.",
    "guardrail_finding": "A sensitive value was found, so it must stay trusted.",
    _EXTERNAL_OK: "Alias telco-general, no customer context, no tool results and no "
    "sensitive values: every check passed, so the external model is allowed.",
}
_GUARDRAIL_NAMES = {"PHONE": "phone number", "IBAN": "IBAN", "CARD": "card number"}
ERROR_WHY = {
    "trusted_tier_unavailable": "The trusted model is down. The gateway fails closed: "
    "it never falls back to the external model, so the customer gets a safe apology.",
    "external_tier_unavailable": "The external model is down, so the request could not run.",
    "stream_interrupted": "The model's stream broke off mid-answer.",
    "orchestrator_unreachable": "The UI could not reach the orchestrator.",
}


class Guardrail(NamedTuple):
    kind: str
    action: str
    n: int


class Step(TypedDict):
    service: str
    tone: str
    title: str
    why: list[str]
    tags: list[str]
    checks: list[tuple[str, str]]


# --- parsing --------------------------------------------------------------------------------


def parse_guardrail(raw: str) -> Guardrail:
    """`IBAN:redact:1` -> Guardrail("IBAN", "redact", 1). Unknown shapes are kept whole."""
    parts = raw.split(":")
    if len(parts) == 3 and parts[2].isdigit():
        return Guardrail(parts[0], parts[1], int(parts[2]))
    return Guardrail(raw, "other", 1)


def describe_guardrail(raw: str) -> str:
    g = parse_guardrail(raw)
    if g.action == "redact":
        name = _GUARDRAIL_NAMES.get(g.kind, g.kind.lower())
        return f"Masked {g.n} {name}{'s' if g.n > 1 else ''} as [{g.kind}]"
    if g.action == "block":
        return f"Blocked by the {g.kind.replace('_', ' ')} rule"
    return raw


def is_blocked(debug: dict[str, Any]) -> bool:
    return debug.get("route") == "blocked" or any(
        parse_guardrail(g).action == "block" for g in debug.get("guardrails") or []
    )


def policy_checks(reason: str | None) -> list[tuple[str, str]]:
    """The tier policy as (label, state), state one of pass, fail or skip.

    The policy stops at the first failing check, so later checks were never run.
    """
    if not reason:
        return []
    codes = [code for code, _ in POLICY_CHECKS]
    failed = codes.index(reason) if reason in codes else len(codes)
    if reason != _EXTERNAL_OK and reason not in codes:
        return []
    return [
        (label, "pass" if i < failed else "fail" if i == failed else "skip")
        for i, (_, label) in enumerate(POLICY_CHECKS)
    ]


def _ms(value: Any) -> str:
    return _NONE if value is None else f"{value:.0f} ms"


def _tool_signature(run: dict[str, Any]) -> str:
    args = run.get("args") or {}
    if not args:
        return f"{run.get('name', '?')}()"
    shown = ", ".join(f"{k}={v}" for k, v in args.items())
    return f"{run.get('name', '?')}({shown})"


def _tool_runs(debug: dict[str, Any]) -> list[dict[str, Any]]:
    """Tool runs from the orchestrator, or a best guess from older debug info without them."""
    if runs := debug.get("tool_runs"):
        return list(runs)
    calls = debug.get("calls") or []
    agents = [i for i, call in enumerate(calls) if call.get("purpose") != "router"]
    slot = agents[0] if agents else len(calls) - 1
    return [{"name": name, "status": "ok", "after_call": slot} for name in debug.get("tools") or []]


# --- summary (the fields R5 asks for) -------------------------------------------------------


def summary(debug: dict[str, Any]) -> list[tuple[str, str]]:
    """The fields R5 asks for: agent, tool, alias and tier, guardrail actions, latency."""
    tools = debug.get("tools") or []
    guardrails = debug.get("guardrails") or []
    tier = debug.get("tier")
    reason = debug.get("routing_reason")
    rows = [
        ("Route", debug.get("route") or _NONE),
        ("Agent", debug.get("agent") or _NONE),
        ("Tools called", ", ".join(tools) or _NONE),
        ("Model alias", debug.get("alias") or _NONE),
        ("Tier", f"{tier} ({reason})" if tier and reason else tier or _NONE),
        ("Guardrails", ", ".join(guardrails) or _NONE),
        ("Latency", _ms(debug.get("latency_ms"))),
        ("Request ID", debug.get("request_id") or _NONE),
    ]
    if debug.get("error"):
        rows.append(("Error", str(debug["error"])))
    return rows


# --- decisions ------------------------------------------------------------------------------


def _step(
    service: str,
    tone: str,
    title: str,
    why: list[str],
    tags: list[str] | None = None,
    checks: list[tuple[str, str]] | None = None,
) -> Step:
    return {
        "service": service,
        "tone": tone,
        "title": title,
        "why": why,
        "tags": tags or [],
        "checks": checks or [],
    }


def _model_step(
    call: dict[str, Any], debug: dict[str, Any], is_last_agent_call: bool, same_rule: bool
) -> Step:
    purpose = call.get("purpose") or "model"
    tier = call.get("tier")
    reason = call.get("routing_reason")
    guardrails = call.get("guardrails") or []
    requested = [t for t in call.get("requested_tools") or [] if t]
    name = AGENT_NAMES.get(purpose, purpose.replace("_", " ").title())
    tags = [call.get("alias") or _NONE, tier or _NONE, *guardrails, _ms(call.get("latency_ms"))]
    if reason:
        tags.insert(2, reason)

    if any(parse_guardrail(g).action == "block" for g in guardrails):
        return _step(
            "Gateway",
            "blocked",
            "Gateway blocked the message before any model",
            [
                *(describe_guardrail(g) + "." for g in guardrails),
                "No model was called. The customer gets a fixed, polite refusal.",
            ],
            tags,
        )

    why: list[str] = []
    if purpose == "router":
        route = debug.get("route") or "general"
        title = f"Router picked {AGENT_NAMES.get(route, route)}"
        why.append(_ROUTE_WHY.get(route, f"The router returned '{route}'."))
    elif requested:
        title = f"{name} asked for {', '.join(requested)}"
        why.append("The model chose a tool. The orchestrator checks the call before running it.")
    elif purpose == "general":
        title = "General assistant answered"
        why.append("Only the question is sent: no history, no account data.")
    else:
        title = f"{name} wrote the answer" if is_last_agent_call else f"{name} replied"
        why.append("The model answers only from the tool results it was given.")

    checks: list[tuple[str, str]] = []
    if reason and same_rule:
        why.append(f"Tier: {tier}, by the same rule as the call before.")
    elif reason:
        why.append(f"Tier: {tier}. {REASON_WHY.get(reason, reason)}")
        if checks := policy_checks(reason):
            checks.append((f"→ {tier}", f"verdict-{tier}"))
    for g in guardrails:
        why.append(describe_guardrail(g) + " before the model saw it.")
    return _step(f"Gateway → {tier or '?'} model", tier or "you", title, why, tags, checks)


def _tool_step(run: dict[str, Any], customer: str) -> Step:
    status = run.get("status", "ok")
    if status == "rejected":
        return _step(
            "Orchestrator",
            "blocked",
            f"Rejected the call to {run.get('name', '?')}",
            [
                f"Invalid call: {run.get('error', 'unknown error')}.",
                "The model is told to fix it. Its call never reaches tools-api.",
            ],
            ["validation"],
        )
    why = [
        f"customer_id {customer} comes from the session, not from the model, "
        "so the model cannot pick whose account is read."
    ]
    if fields := run.get("fields"):
        why.append(f"Returned: {', '.join(fields)}.")
    if status == "error":
        why.append("tools-api returned an error; the model is told so.")
    return _step(
        "tools-api",
        "tool" if status == "ok" else "error",
        f"Looked up {_tool_signature(run)}",
        why,
        [run.get("name", "?"), f"customer_id={customer}", _ms(run.get("latency_ms"))],
    )


def decision_steps(debug: dict[str, Any], customer: str | None = None) -> list[Step]:
    """The request in order: message, each model call and tool run, then the outcome."""
    customer_id = debug.get("customer_id") or "from session"
    customer = customer or customer_id
    calls = list(debug.get("calls") or [])
    runs = _tool_runs(debug)
    agent_indexes = [i for i, c in enumerate(calls) if c.get("purpose") not in {"router"}]
    last_agent = agent_indexes[-1] if agent_indexes else -1

    steps = [
        _step(
            "UI → Orchestrator",
            "you",
            "Message received",
            [f"Signed in as {customer}. The session, not the message, decides whose account."],
            [f"request_id {debug.get('request_id') or _NONE}"],
        )
    ]
    previous: tuple[Any, Any] | None = None
    for index, call in enumerate(calls):
        rule = (call.get("tier"), call.get("routing_reason"))
        steps.append(_model_step(call, debug, index == last_agent, rule == previous))
        previous = rule
        steps.extend(_tool_step(r, customer_id) for r in runs if r.get("after_call") == index)
    steps.extend(
        _tool_step(r, customer_id) for r in runs if not 0 <= r.get("after_call", -1) < len(calls)
    )

    if error := debug.get("error"):
        steps.append(
            _step(
                "Gateway",
                "error",
                "Stopped: " + str(error).replace("_", " "),
                [ERROR_WHY.get(str(error), "The request failed before a reply was ready.")],
                [str(error)],
            )
        )
    elif debug.get("route") == "off_topic":
        steps.append(
            _step(
                "Orchestrator",
                "reply",
                "Sent the fixed off-topic reply",
                ["No agent and no second model call: the router already decided."],
                [_ms(debug.get("latency_ms"))],
            )
        )
    else:
        steps.append(
            _step(
                "Orchestrator → UI",
                "blocked" if is_blocked(debug) else "reply",
                "Reply sent",
                [f"Total time {_ms(debug.get('latency_ms'))}."],
                [_ms(debug.get("latency_ms"))],
            )
        )
    return steps


# --- service map ----------------------------------------------------------------------------


class _Box(NamedTuple):
    key: str
    x: int
    y: int
    title: str


_W, _H = 140, 58
_BOXES = (
    _Box("you", 16, 76, "You · UI"),
    _Box("orch", 212, 76, "Orchestrator"),
    _Box("tools", 212, 192, "tools-api"),
    _Box("gw", 408, 76, "Policy gateway"),
    _Box("llm", 604, 76, "LiteLLM"),
    _Box("trusted", 800, 22, "Trusted model"),
    _Box("external", 800, 132, "External model"),
)
_BOX = {b.key: b for b in _BOXES}


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def _map_state(debug: dict[str, Any]) -> dict[str, tuple[str, str]]:
    """Per box: (tone, subtitle). Tone `off` greys a box out."""
    calls = debug.get("calls") or []
    tiers = Counter(c.get("tier") for c in calls if c.get("tier"))
    runs = [r for r in _tool_runs(debug) if r.get("status") != "rejected"]
    blocked = is_blocked(debug)
    error = debug.get("error")
    findings = sorted(
        {
            parse_guardrail(g).kind
            for g in debug.get("guardrails") or []
            if parse_guardrail(g).action == "redact"
        }
    )
    route = debug.get("route") or ""
    aliases = sorted({c.get("alias") for c in calls if c.get("alias") and c.get("tier")})

    rules = [
        parse_guardrail(g).kind
        for g in debug.get("guardrails") or []
        if parse_guardrail(g).action == "block"
    ]
    if blocked:
        gw = ("blocked", f"blocked: {rules[0].replace('_', ' ')}" if rules else "blocked")
    elif error:
        gw = ("error", str(error).replace("_", " ")[:22])
    elif findings:
        gw = ("guard", "masked " + ", ".join(findings))
    elif calls:
        gw = ("active", "no findings")
    else:
        gw = ("off", "not called")

    def tier_box(tier: str) -> tuple[str, str]:
        if error and tier == "trusted" and "trusted" in str(error):
            return ("error", "down")
        if tiers.get(tier):
            used = sorted({c.get("alias") or "?" for c in calls if c.get("tier") == tier})
            return (tier, f"{', '.join(used)} · {_plural(tiers[tier], 'call')}")
        return ("off", "not used")

    return {
        "you": ("you", str(debug.get("customer_id") or "session")),
        "orch": (
            "active",
            f"→ {AGENT_NAMES[route]}" if route in AGENT_NAMES else "stopped before routing",
        ),
        "tools": (
            ("tool", ", ".join(dict.fromkeys(r.get("name", "?") for r in runs)))
            if runs
            else ("off", "not used")
        ),
        "gw": gw,
        "llm": ("active", ", ".join(aliases)) if tiers else ("off", "not reached"),
        "trusted": tier_box("trusted"),
        "external": tier_box("external"),
    }


def _edge(a: str, b: str, tone: str, label: str = "", bend: str = "h") -> str:
    """A connector between two boxes. `h`: right edge to left edge. `v`: bottom to top."""
    src, dst = _BOX[a], _BOX[b]
    if bend == "v":
        x1 = x2 = src.x + _W // 2
        y1, y2 = src.y + _H, dst.y
        path = f"M{x1},{y1 + 2} L{x2},{y2 - 4}"
        lx, ly = x1 + 8, (y1 + y2) // 2 + 4
        anchor = "start"
    else:
        x1, y1 = src.x + _W, src.y + _H // 2
        x2, y2 = dst.x, dst.y + _H // 2
        mx = (x1 + x2) // 2
        path = f"M{x1 + 2},{y1} C{mx},{y1} {mx},{y2} {x2 - 5},{y2}"
        lx, ly = mx, min(y1, y2) - 6 if y1 != y2 else y1 - 7
        anchor = "middle"
    marker = f"url(#tn-arrow-{tone})"
    out = f'<path class="tn-edge tn-e-{tone}" d="{path}" marker-end="{marker}"/>'
    if label:
        out += (
            f'<text class="tn-elabel tn-t-{tone}" x="{lx}" y="{ly}" text-anchor="{anchor}">'
            f"{html.escape(label)}</text>"
        )
    return out


def _box_svg(box: _Box, tone: str, subtitle: str) -> str:
    return (
        f'<g class="tn-box tn-b-{tone}">'
        f'<rect x="{box.x}" y="{box.y}" width="{_W}" height="{_H}" rx="12"/>'
        f'<text class="tn-btitle" x="{box.x + 12}" y="{box.y + 23}">{html.escape(box.title)}</text>'
        f'<text class="tn-bsub" x="{box.x + 12}" y="{box.y + 42}">{html.escape(subtitle)}</text>'
        "</g>"
    )


_TONES = ("you", "active", "trusted", "external", "tool", "blocked", "error", "guard", "off")


def service_map_svg(debug: dict[str, Any]) -> str:
    """The stack as boxes; the services this reply touched are lit, the rest are grey."""
    state = _map_state(debug)
    calls = debug.get("calls") or []
    tiers = Counter(c.get("tier") for c in calls if c.get("tier"))
    blocked = is_blocked(debug)
    error = debug.get("error")
    on = {k: tone != "off" for k, (tone, _) in state.items()}

    edges = [_edge("you", "orch", "active")]
    gw_tone = "blocked" if blocked else "error" if error and not tiers else "active"
    calls_label = _plural(len(calls), "call")
    edges.append(_edge("orch", "gw", gw_tone if calls or error else "off", calls_label))
    if on["tools"]:
        edges.append(_edge("orch", "tools", "tool", "customer_id from session", bend="v"))
    edges.append(_edge("gw", "llm", "active" if tiers else "off"))
    edges.append(_edge("llm", "trusted", "trusted" if tiers.get("trusted") else "off"))
    edges.append(_edge("llm", "external", "external" if tiers.get("external") else "off"))
    stop = ""
    if blocked or (error and not tiers):
        x = _BOX["gw"].x + _W + 28
        y = _BOX["gw"].y + _H // 2
        tone = "blocked" if blocked else "error"
        stop = (
            f'<g class="tn-stop tn-t-{tone}"><circle cx="{x}" cy="{y}" r="11"/>'
            f'<path d="M{x - 4},{y - 4} L{x + 4},{y + 4} M{x + 4},{y - 4} L{x - 4},{y + 4}"/></g>'
        )

    markers = "".join(
        f'<marker id="tn-arrow-{t}" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" '
        f'markerHeight="7" orient="auto-start-reverse"><path class="tn-m-{t}" '
        'd="M0,1 L10,5 L0,9 z"/></marker>'
        for t in _TONES
    )
    boxes = "".join(_box_svg(b, *state[b.key]) for b in _BOXES)
    zone = (
        '<rect class="tn-zone" x="590" y="8" width="362" height="250" rx="16"/>'
        '<text class="tn-zlabel" x="606" y="248">model tier, chosen by the gateway</text>'
    )
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 960 264">'
        f"<style>{MAP_CSS}</style>"
        f"<defs>{markers}</defs>{zone}{''.join(edges)}{boxes}{stop}</svg>"
    )


def service_map_html(debug: dict[str, Any]) -> str:
    """The map as a data-URI image: Streamlit's HTML sanitiser drops inline SVG."""
    svg = base64.b64encode(service_map_svg(debug).encode()).decode()
    return (
        f'<div class="tn-mapwrap"><img src="data:image/svg+xml;base64,{svg}" '
        'alt="Services this reply passed through" style="width:100%;display:block"/></div>'
    )


# --- route strip and decisions HTML ---------------------------------------------------------


def _pill(text: str, tone: str = "") -> str:
    return f'<span class="tn-pill tn-p-{tone}">{html.escape(text)}</span>'


def route_html(debug: dict[str, Any]) -> str:
    """One line under the reply: the path, then tier, guardrails and time."""
    route = debug.get("route") or ""
    if is_blocked(debug) or (debug.get("error") and not route):
        # Stopped before the router chose a path: name where it stopped, not a blank route.
        hops = ["Policy gateway"]
    else:
        hops = [AGENT_NAMES.get(route, route or "?")]
    for run in _tool_runs(debug):
        if run.get("status") != "rejected":
            hops.append(run.get("name", "?"))
    hops = list(dict.fromkeys(hops))
    tiers = sorted({c.get("tier") for c in debug.get("calls") or [] if c.get("tier")})
    path = " → ".join(hops)
    pills = [_pill(path, "path")]
    if is_blocked(debug):
        pills.append(_pill("blocked at gateway", "blocked"))
    elif debug.get("error"):
        pills.append(_pill(str(debug["error"]), "error"))
    final_tier = debug.get("tier")
    if final_tier and not is_blocked(debug):
        pills.append(_pill(f"answered on {final_tier}", final_tier))
    elif tiers and not is_blocked(debug):
        pills.append(_pill(" + ".join(tiers), tiers[0]))
    for g in debug.get("guardrails") or []:
        if parse_guardrail(g).action == "redact":
            pills.append(_pill(g, "guard"))
    pills.append(_pill(_ms(debug.get("latency_ms")), "time"))
    return f'<div class="tn-route">{"".join(pills)}</div>'


def _checks_html(checks: list[tuple[str, str]]) -> str:
    if not checks:
        return ""
    marks = {"pass": "✓ ", "fail": "✗ ", "skip": "· "}
    items = "".join(
        f'<span class="tn-check tn-c-{html.escape(state)}">'
        f"{marks.get(state, '')}{html.escape(label)}</span>"
        for label, state in checks
    )
    return f'<div class="tn-checks"><span class="tn-clabel">Tier policy</span>{items}</div>'


def decisions_html(debug: dict[str, Any], customer: str | None = None) -> str:
    rows = []
    steps = decision_steps(debug, customer)
    for number, step in enumerate(steps, start=1):
        why = "".join(f"<li>{html.escape(line)}</li>" for line in step["why"])
        tags = "".join(f"<code>{html.escape(t)}</code>" for t in step["tags"] if t and t != _NONE)
        rows.append(
            f'<li class="tn-step tn-s-{html.escape(step["tone"])}">'
            f'<span class="tn-num">{number}</span>'
            '<div class="tn-sbody">'
            f'<div class="tn-shead"><span class="tn-service">{html.escape(step["service"])}</span>'
            f"<h4>{html.escape(step['title'])}</h4></div>"
            f'<ul class="tn-why">{why}</ul>'
            f"{_checks_html(step['checks'])}"
            f'<div class="tn-tags">{tags}</div>'
            "</div></li>"
        )
    return f'<ol class="tn-steps">{"".join(rows)}</ol>'


def explain_html(debug: dict[str, Any], customer: str | None = None) -> str:
    """Map on top, then the ordered decisions."""
    return (
        '<div class="tn-explain">'
        '<p class="tn-label">Where it went</p>'
        f"{service_map_html(debug)}"
        '<p class="tn-label">Why, step by step</p>'
        f"{decisions_html(debug, customer)}"
        "</div>"
    )

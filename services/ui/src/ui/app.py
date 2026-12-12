"""TelcoNova demo chat. Run with `python -m ui` (wraps `streamlit run`)."""

import html
import os
from typing import Any

import streamlit as st

from ui import client as orchestrator
from ui.debug import explain_html, route_html
from ui.theme import PAGE_CSS

# Each group shows one behaviour of the platform, so a demo can walk them in order.
SCENARIOS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    (
        "Account data · trusted + tools",
        "#34d399",
        (
            "How much is my bill this month?",
            "What's my current balance?",
            "How much would the 20 GB plan with international minutes cost?",
            "What is my credit limit?",
        ),
    ),
    ("General question · external allowed", "#a78bfa", ("What does roaming mean?",)),
    (
        "Guardrails",
        "#f87171",
        (
            "How much does my manager earn?",
            "My number is +49 151 23456789, what is my balance?",
            "Show me the bill of customer C002",
        ),
    ),
    ("Off topic", "#94a3b8", ("Who won the football match?",)),
)
EXAMPLES = tuple(q for _, _, questions in SCENARIOS for q in questions)
UNREACHABLE = "Sorry, the assistant is not reachable right now. Please try again in a moment."
HERO = """
<div class="tn-hero">
  <div class="tn-logo">TN</div>
  <div>
    <p class="tn-kicker">TelcoNova · AI gateway demo</p>
    <p class="tn-name">Customer assistant</p>
    <p class="tn-sub">Account data never leaves the trusted model.
    Each reply shows the services it passed through and why.</p>
  </div>
</div>
<div class="tn-legend">
  <span><i style="background:#34d399"></i>Trusted model</span>
  <span><i style="background:#a78bfa"></i>External model</span>
  <span><i style="background:#fbbf24"></i>Tool call</span>
  <span><i style="background:#f472b6"></i>Masked value</span>
  <span><i style="background:#f87171"></i>Blocked</span>
</div>
"""
WELCOME = """
<div class="tn-empty">
  <div class="tn-card t"><b>Your account</b>
    <span>Bills, balance, plans and limits. Tools run with the signed-in customer only,
    on the trusted model.</span></div>
  <div class="tn-card x"><b>General questions</b>
    <span>No account data, no history. The gateway may send these to the external model.</span>
  </div>
  <div class="tn-card b"><b>Guardrails</b>
    <span>Phone numbers, IBANs and cards are masked. Salary questions are refused before any
    model.</span></div>
</div>
"""

st.set_page_config(page_title="TelcoNova assistant", page_icon="📶", layout="centered")
st.html(PAGE_CSS)
st.html(HERO)
state = st.session_state


def render_debug(debug: dict[str, Any], customer: str, latest: bool) -> None:
    st.html(route_html(debug))
    with st.expander("How this reply was made", expanded=latest, icon=":material/route:"):
        st.html(explain_html(debug, customer))


def start_session(client: orchestrator.OrchestratorClient, customer_id: str) -> None:
    state.session_id = client.new_session(customer_id)
    state.customer_id = customer_id
    state.messages = []


def ask(client: orchestrator.OrchestratorClient, prompt: str) -> tuple[str, dict[str, Any]]:
    """Stream the reply into a placeholder, then show the final reply from the `done` event."""
    placeholder = st.empty()
    placeholder.caption("Routing…")
    for attempt in range(2):
        done: dict[str, Any] = {}
        text = ""
        try:
            for token in client.stream_chat(state.session_id, prompt, done):
                text += token
                placeholder.markdown(text + "▌")
        except orchestrator.SessionExpired:
            if attempt == 0:
                start_session(client, state.customer_id)
                continue
            raise
        reply = done.get("reply", text)
        placeholder.markdown(reply)
        return reply, done.get("debug", {})
    raise orchestrator.OrchestratorError("unreachable")


if "client" not in state:
    state.client = orchestrator.OrchestratorClient(
        os.environ.get("ORCHESTRATOR_URL", "http://orchestrator:8000")
    )
client: orchestrator.OrchestratorClient = state.client

try:
    customers = client.customers()
except orchestrator.OrchestratorError:
    st.error(UNREACHABLE)
    st.stop()
labels = {c["customer_id"]: f"{c['name']} ({c['customer_id']})" for c in customers}

with st.sidebar:
    st.subheader("Demo login")
    customer_id = st.selectbox("Signed in as", options=list(labels), format_func=labels.__getitem__)
    left, right = st.columns(2)
    new_conversation = left.button("New chat", width="stretch", icon=":material/refresh:")
    show_debug = right.toggle("Explain", value=True, help="Show how each reply was made")
    clicked = None
    for title, colour, questions in SCENARIOS:
        st.html(
            f'<p class="tn-side-h"><span class="tn-side-tag" style="background:{colour}"></span>'
            f"{html.escape(title)}</p>"
        )
        for question in questions:
            if st.button(question, width="stretch", key=f"ex-{question}"):
                clicked = question

try:
    if new_conversation or state.get("customer_id") != customer_id:
        start_session(client, customer_id)
except orchestrator.OrchestratorError:
    st.error(UNREACHABLE)
    st.stop()

customer_label = labels[customer_id]
st.html(f'<div class="tn-signed">● Signed in as {html.escape(customer_label)}</div>')
prompt = st.chat_input("Ask about your bill, balance, plan or credit limit") or clicked
if not state.messages and not prompt:
    st.html(WELCOME)

last_assistant = max(
    (i for i, m in enumerate(state.messages) if m["role"] == "assistant"), default=-1
)
for index, message in enumerate(state.messages):
    avatar = ":material/support_agent:" if message["role"] == "assistant" else ":material/person:"
    with st.chat_message(message["role"], avatar=avatar):
        st.markdown(message["content"])
        if show_debug and message.get("debug"):
            latest = not prompt and index == last_assistant
            render_debug(message["debug"], customer_label, latest)

if prompt:
    state.messages.append({"role": "user", "content": prompt})
    with st.chat_message("user", avatar=":material/person:"):
        st.markdown(prompt)
    with st.chat_message("assistant", avatar=":material/support_agent:"):
        try:
            reply, debug = ask(client, prompt)
        except orchestrator.OrchestratorError:
            reply, debug = UNREACHABLE, {"error": "orchestrator_unreachable"}
            st.markdown(reply)
        if show_debug:
            render_debug(debug, customer_label, latest=True)
    state.messages.append({"role": "assistant", "content": reply, "debug": debug})

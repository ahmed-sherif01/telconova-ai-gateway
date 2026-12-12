"""Page chrome for the demo chat. Injected as one style block; no external fonts.

Colours carry meaning everywhere: green is the trusted tier, violet the external tier,
amber a tool, pink a masked value, red a block or an error.
"""

# Passed to `streamlit run` by `ui.__main__`, so widgets match the page.
THEME_ARGS = (
    "--theme.base=dark",
    "--theme.primaryColor=#2dd4bf",
    "--theme.backgroundColor=#0a0f1c",
    "--theme.secondaryBackgroundColor=#121a2b",
    "--theme.textColor=#e2e8f0",
    "--theme.baseRadius=10px",
    "--client.toolbarMode=minimal",
)

PAGE_CSS = """
<style>
:root {
  --tn-bg: #0a0f1c; --tn-panel: #111827; --tn-line: rgba(148, 163, 184, 0.18);
  --tn-text: #e2e8f0; --tn-muted: #8b98ad;
  --tn-trusted: #34d399; --tn-external: #a78bfa; --tn-tool: #fbbf24;
  --tn-guard: #f472b6; --tn-blocked: #f87171; --tn-accent: #2dd4bf;
}
.stApp {
  background:
    radial-gradient(1000px 480px at 10% -15%, rgba(45, 212, 191, 0.10), transparent 60%),
    radial-gradient(800px 420px at 100% -5%, rgba(167, 139, 250, 0.10), transparent 55%),
    var(--tn-bg);
}
header[data-testid="stHeader"] { background: transparent; }
.block-container { max-width: 980px; padding-top: 2.2rem; }
[data-testid="stSidebar"] { background: #0c1322; border-right: 1px solid var(--tn-line); }
[data-testid="stSidebar"] .stButton button {
  justify-content: flex-start; text-align: left; font-size: 0.86rem;
  padding: 0.45rem 0.7rem; border: 1px solid var(--tn-line); background: rgba(255,255,255,0.02);
}
[data-testid="stSidebar"] .stButton button:hover { border-color: var(--tn-accent); }
[data-testid="stSidebar"] .stButton button > div { justify-content: flex-start; width: 100%; }
[data-testid="stSidebar"] .stButton button p { text-align: left; }
.tn-side-h {
  margin: 0.9rem 0 0.25rem; font-size: 0.7rem; letter-spacing: 0.14em;
  text-transform: uppercase; color: var(--tn-muted);
}
.tn-side-tag { display: inline-block; width: 8px; height: 8px; border-radius: 99px;
  margin-right: 6px; }

[data-testid="stChatMessage"] {
  background: rgba(17, 24, 39, 0.55); border: 1px solid var(--tn-line);
  border-radius: 16px; padding: 0.75rem 0.9rem;
}
[data-testid="stExpander"] details { border-color: var(--tn-line); border-radius: 12px; }

/* Hero */
.tn-hero { display: flex; gap: 16px; align-items: center; margin-bottom: 0.4rem; }
.tn-logo {
  width: 48px; height: 48px; border-radius: 14px; flex: none;
  display: grid; place-items: center; font-weight: 800; color: #04231f;
  background: linear-gradient(145deg, #5eead4, #a78bfa);
}
.tn-kicker { margin: 0; color: var(--tn-accent); font-size: 0.72rem; letter-spacing: 0.18em;
  text-transform: uppercase; }
.tn-name { margin: 0; font-size: 1.65rem; font-weight: 700; line-height: 1.15; color: #f8fafc; }
.tn-sub { margin: 0.2rem 0 0; color: var(--tn-muted); font-size: 0.9rem; }
.tn-legend { display: flex; flex-wrap: wrap; gap: 14px; margin: 0.5rem 0 0.2rem;
  font-size: 0.78rem; color: var(--tn-muted); }
.tn-legend i { display: inline-block; width: 9px; height: 9px; border-radius: 3px;
  margin-right: 6px; vertical-align: 0; }
.tn-signed { display: inline-flex; gap: 8px; align-items: center; margin: 0.4rem 0 0.8rem;
  padding: 0.3rem 0.7rem; border-radius: 999px; font-size: 0.8rem; color: var(--tn-text);
  background: rgba(45, 212, 191, 0.08); border: 1px solid rgba(45, 212, 191, 0.3); }

/* Empty state */
.tn-empty { display: grid; grid-template-columns: repeat(3, 1fr); gap: 10px;
  margin: 0.6rem 0 1rem; }
.tn-card { border: 1px solid var(--tn-line); border-radius: 14px; padding: 0.8rem 0.9rem;
  background: rgba(17, 24, 39, 0.5); }
.tn-card b { display: block; color: #f8fafc; font-size: 0.9rem; margin-bottom: 0.2rem; }
.tn-card span { color: var(--tn-muted); font-size: 0.8rem; line-height: 1.4; }
.tn-card.t { border-top: 3px solid var(--tn-trusted); }
.tn-card.x { border-top: 3px solid var(--tn-external); }
.tn-card.b { border-top: 3px solid var(--tn-blocked); }

/* Route strip under each reply */
.tn-route { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 0.3rem; }
.tn-pill { border-radius: 999px; padding: 0.16rem 0.6rem; font-size: 0.75rem;
  border: 1px solid var(--tn-line); color: var(--tn-text); background: rgba(255,255,255,0.03); }
.tn-p-path { font-weight: 600; }
.tn-p-trusted { color: var(--tn-trusted); border-color: rgba(52, 211, 153, 0.45); }
.tn-p-external { color: var(--tn-external); border-color: rgba(167, 139, 250, 0.5); }
.tn-p-guard { color: var(--tn-guard); border-color: rgba(244, 114, 182, 0.45);
  font-family: ui-monospace, monospace; }
.tn-p-blocked, .tn-p-error { color: var(--tn-blocked); border-color: rgba(248, 113, 113, 0.5); }
.tn-p-time { color: var(--tn-muted); }

.tn-explain { display: flex; flex-direction: column; gap: 0.5rem; }
.tn-label { margin: 0.2rem 0 0; color: var(--tn-muted); font-size: 0.7rem;
  letter-spacing: 0.14em; text-transform: uppercase; }

/* Service map */
.tn-mapwrap { border: 1px solid var(--tn-line); border-radius: 14px; padding: 6px;
  background: rgba(2, 6, 23, 0.45); }

/* Decision steps */
.tn-steps { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; }
.tn-step { display: flex; gap: 12px; position: relative; padding-bottom: 12px; }
.tn-step:not(:last-child)::before { content: ""; position: absolute; left: 12px; top: 28px;
  bottom: 0; width: 2px; background: #1f2a3d; }
.tn-num { flex: none; width: 26px; height: 26px; border-radius: 99px; display: grid;
  place-items: center; font-size: 0.75rem; font-weight: 700; color: #0a0f1c;
  background: #94a3b8; }
.tn-sbody { flex: 1; border: 1px solid var(--tn-line); border-left: 3px solid #94a3b8;
  border-radius: 12px; padding: 0.55rem 0.8rem; background: rgba(15, 23, 42, 0.7); }
.tn-shead { display: flex; flex-direction: column; gap: 1px; }
.tn-service { font-size: 0.68rem; letter-spacing: 0.1em; text-transform: uppercase;
  color: var(--tn-muted); }
.tn-sbody h4 { margin: 0; padding: 0; font-size: 0.95rem; color: #f8fafc; font-weight: 600; }
.tn-why { margin: 0.3rem 0 0; padding-left: 1.05rem; }
.tn-why li { color: #cbd5e1; font-size: 0.82rem; line-height: 1.45; margin: 0; }
.tn-tags { display: flex; flex-wrap: wrap; gap: 5px; margin-top: 0.4rem; }
.tn-tags code { font-size: 0.7rem; padding: 0.05rem 0.4rem; border-radius: 6px;
  color: #a5b4c8; background: rgba(148, 163, 184, 0.10); }
.tn-checks { display: flex; flex-wrap: wrap; gap: 5px; align-items: center; margin-top: 0.4rem; }
.tn-clabel { font-size: 0.68rem; color: var(--tn-muted); margin-right: 2px; }
.tn-check { font-size: 0.72rem; padding: 0.08rem 0.45rem; border-radius: 6px;
  border: 1px solid var(--tn-line); }
.tn-c-pass { color: var(--tn-trusted); border-color: rgba(52, 211, 153, 0.35); }
.tn-c-fail { color: var(--tn-tool); border-color: rgba(251, 191, 36, 0.5); font-weight: 600; }
.tn-c-verdict-trusted { color: #04231a; background: var(--tn-trusted); border-color: transparent;
  font-weight: 700; }
.tn-c-verdict-external { color: #160d33; background: var(--tn-external);
  border-color: transparent; font-weight: 700; }
.tn-c-skip { color: #64748b; }
.tn-s-trusted .tn-num { background: var(--tn-trusted); }
.tn-s-trusted .tn-sbody { border-left-color: var(--tn-trusted); }
.tn-s-external .tn-num { background: var(--tn-external); }
.tn-s-external .tn-sbody { border-left-color: var(--tn-external); }
.tn-s-tool .tn-num { background: var(--tn-tool); }
.tn-s-tool .tn-sbody { border-left-color: var(--tn-tool); }
.tn-s-blocked .tn-num, .tn-s-error .tn-num { background: var(--tn-blocked); }
.tn-s-blocked .tn-sbody, .tn-s-error .tn-sbody { border-left-color: var(--tn-blocked); }
.tn-s-reply .tn-num { background: var(--tn-accent); }
.tn-s-reply .tn-sbody { border-left-color: var(--tn-accent); }
</style>
"""


# Inside the service-map SVG. It renders as an <img>, so it cannot see the page CSS.
MAP_CSS = """
svg { font-family: 'Source Sans Pro', 'Source Sans 3', system-ui, sans-serif; }
.tn-zone { fill: rgba(148, 163, 184, 0.03); stroke: rgba(148, 163, 184, 0.18);
  stroke-dasharray: 4 5; }
.tn-zlabel { fill: #8b98ad; font-size: 10px; letter-spacing: 0.06em; }
.tn-box rect { fill: #0f172a; stroke: #475569; stroke-width: 1.4; }
.tn-btitle { fill: #f8fafc; font-size: 13px; font-weight: 600; }
.tn-bsub { fill: #94a3b8; font-size: 11px; }
.tn-b-off { opacity: 0.32; }
.tn-b-off rect { stroke-dasharray: 4 4; }
.tn-b-you rect, .tn-b-active rect { stroke: #94a3b8; }
.tn-b-trusted rect { stroke: #34d399; fill: rgba(52, 211, 153, 0.10); stroke-width: 2; }
.tn-b-external rect { stroke: #a78bfa; fill: rgba(167, 139, 250, 0.12);
  stroke-width: 2; }
.tn-b-tool rect { stroke: #fbbf24; fill: rgba(251, 191, 36, 0.08); stroke-width: 2; }
.tn-b-guard rect { stroke: #f472b6; fill: rgba(244, 114, 182, 0.08); stroke-width: 2; }
.tn-b-blocked rect, .tn-b-error rect { stroke: #f87171; fill: rgba(248, 113, 113, 0.10);
  stroke-width: 2; }
.tn-b-trusted .tn-bsub { fill: #34d399; }
.tn-b-external .tn-bsub { fill: #a78bfa; }
.tn-b-tool .tn-bsub { fill: #fbbf24; }
.tn-b-guard .tn-bsub { fill: #f472b6; }
.tn-b-blocked .tn-bsub, .tn-b-error .tn-bsub { fill: #f87171; }
.tn-edge { fill: none; stroke-width: 2; }
.tn-e-active, .tn-e-you { stroke: #94a3b8; }
.tn-e-trusted { stroke: #34d399; stroke-width: 2.4; }
.tn-e-external { stroke: #a78bfa; stroke-width: 2.4; }
.tn-e-tool { stroke: #fbbf24; }
.tn-e-blocked, .tn-e-error { stroke: #f87171; }
.tn-e-off { stroke: #334155; stroke-dasharray: 4 5; }
.tn-m-active, .tn-m-you, .tn-m-guard { fill: #94a3b8; }
.tn-m-trusted { fill: #34d399; }
.tn-m-external { fill: #a78bfa; }
.tn-m-tool { fill: #fbbf24; }
.tn-m-blocked, .tn-m-error { fill: #f87171; }
.tn-m-off { fill: #334155; }
.tn-elabel { font-size: 10.5px; fill: #94a3b8; }
.tn-t-trusted { fill: #34d399; }
.tn-t-external { fill: #a78bfa; }
.tn-t-tool { fill: #fbbf24; }
.tn-t-off { fill: #475569; }
.tn-stop circle { fill: #1f0f14; stroke: #f87171; stroke-width: 2; }
.tn-stop path { stroke: #f87171; stroke-width: 2.2; }
"""

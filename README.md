<p align="center">
  <img src="docs/img/banner.svg" alt="TelcoNova AI Gateway: customer data only ever reaches the trusted model" width="100%">
</p>

<p align="center">
  <a href="https://github.com/ahmed-sherif01/telconova-ai-gateway/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/ahmed-sherif01/telconova-ai-gateway/actions/workflows/ci.yml/badge.svg"></a>
  <img alt="Python 3.12" src="https://img.shields.io/badge/python-3.12-3776AB?style=flat-square&logo=python&logoColor=white">
  <img alt="FastAPI" src="https://img.shields.io/badge/FastAPI-gateway-009688?style=flat-square&logo=fastapi&logoColor=white">
  <img alt="LangGraph" src="https://img.shields.io/badge/LangGraph-agents-1C3C3C?style=flat-square&logo=langchain&logoColor=white">
  <img alt="vLLM" src="https://img.shields.io/badge/vLLM-0.35-6E56CF?style=flat-square">
  <img alt="OpenTelemetry" src="https://img.shields.io/badge/OpenTelemetry-traced-425CC7?style=flat-square&logo=opentelemetry&logoColor=white">
  <img alt="Grafana" src="https://img.shields.io/badge/Grafana-dashboards%20as%20code-F46800?style=flat-square&logo=grafana&logoColor=white">
  <img alt="Docker Compose" src="https://img.shields.io/badge/Docker-Compose-2496ED?style=flat-square&logo=docker&logoColor=white">
  <img alt="mypy strict" src="https://img.shields.io/badge/mypy-strict-2A6DB2?style=flat-square">
  <img alt="ruff" src="https://img.shields.io/badge/lint-ruff-D7FF64?style=flat-square&logo=ruff&logoColor=black">
</p>

<p align="center">
  <a href="#quick-start">Quick start</a> ·
  <a href="#how-it-works">How it works</a> ·
  <a href="#architecture">Architecture</a> ·
  <a href="#observability">Observability</a> ·
  <a href="#tests-and-ci">Tests and CI</a> ·
  <a href="#documentation">Docs</a>
</p>

---

A customer assistant for a telecom operator, built around one rule: **customer data only ever
reaches the trusted model.** A policy gateway sits in front of every model call. It masks
sensitive values, blocks forbidden requests, and decides per call whether the trusted or the
external model may answer. When anything is unclear or broken, it **fails closed**.

<table>
  <tr>
    <td align="center" width="25%"><h3>0</h3><sub>customer requests answered by the external model, in every leak test and load run</sub></td>
    <td align="center" width="25%"><h3>4 layers</h3><sub>topology · gateway policy · session-bound tools · served-tier verification</sub></td>
    <td align="center" width="25%"><h3>223 + 8</h3><sub>unit tests, plus black-box leak tests on every push</sub></td>
    <td align="center" width="25%"><h3>10 alerts</h3><sub>SLO-based, each with a runbook and a promtool test</sub></td>
  </tr>
</table>

<p align="center">
  <img src="docs/img/chat-explain.png" alt="The chat answering a bill question, with the explain panel showing the path: orchestrator, policy gateway with the IBAN masked, LiteLLM, trusted model; tools-api called with the customer ID from the session" width="100%">
  <br><sub><b>Every reply explains itself.</b> A bill question: three calls, all on the trusted model, the customer's IBAN masked before any model sees it, and the customer ID taken from the session, never from the model.</sub>
</p>

## Highlights

| Capability | What it means |
| --- | --- |
| **Fail-closed routing** | The external tier is earned, not assumed: only general questions with no customer context, no tool results and no sensitive values may leave. Everything else, including anything unknown, stays trusted. |
| **Guardrails in the gateway** | Block rules before any model call; phone, IBAN and card redaction with checksums on input, tool results and streamed output (a 48-character hold-back catches values split across chunks). |
| **Model register** | [`infra/model_garden.yaml`](infra/model_garden.yaml) lists approved models with their data clearance and prices. The gateway refuses to start if an external model is ever cleared for customer data. |
| **No fallback, ever** | LiteLLM has no cross-tier fallback, the gateway verifies which tier answered, and circuit breakers fail fast. An outage costs availability, never safety. |
| **One request ID everywhere** | OpenTelemetry traces, JSON logs and metrics share the trace ID, from the chat UI to Grafana and Tempo. No prompt text is ever logged. |
| **Proof, not promises** | Mock models record what they receive, so the leak tests assert what a model actually saw. k6 checks the routing of every response under load. |

<a id="quick-start"></a>

## Quick start

**Mock models, no GPU, about 10 minutes:**

```bash
uv sync --all-packages     # dev tools and every workspace package
make env                   # writes .env with fresh random secrets; never overwrites one
make up-mock               # builds the images, starts the stack, waits until healthy
```

| Open | What |
| --- | --- |
| http://localhost:8501 | **Chat UI.** The sidebar groups example questions by the behaviour each one shows. |
| http://localhost:3000 | **Grafana** (`admin`, password `GRAFANA_ADMIN_PASSWORD` from `.env`) |
| http://localhost:8080 | **Policy gateway** (OpenAI-style API; needs `CHAT_APP_API_KEY`) |
| http://localhost:8010, :8011 | Trusted and external mocks. `GET /_inspect` shows exactly what each "model" received. |

The mocks return canned answers, so replies are not smart, but routing, guardrails and tier
decisions are the real ones. **Real models on a GPU:** see [Where vLLM plugs in](#where-vllm-plugs-in).

**On Kubernetes:** `make k8s-up` deploys the same platform onto minikube with Helm, across three
namespaces (`telconova-app`, `telconova-models`, `telconova-observability`) with default-deny
NetworkPolicies; `make k8s-up K8S_ENV=gpu` runs the real models. See [deploy/README.md](deploy/README.md).

<details>
<summary><b>Prerequisites, other targets and Langfuse</b></summary>

- Docker with Compose v2 (tested on Docker Engine 29.9 and Compose 5.6).
- [uv](https://docs.astral.sh/uv/) for the tests and helper scripts; it installs Python 3.12.
  Without uv, run `python3 scripts/gen_env.py` in place of `make env` (standard library only).
- An NVIDIA GPU only for real models on this machine. The mock stack needs none.

`make down` stops everything, `make logs` tails the logs, `make seed` sends demo conversations to
fill the dashboards, and `make help` lists every target. The orchestrator (`:8081`) and tools-api
(`:8090`) are published by the mock and debug overlays only.

**Optional Langfuse:** set `LANGFUSE_ENABLED=true` in `.env`, then `make up-langfuse` (UI on
http://localhost:3001). It receives a copy of the traces with redacted prompts and completions
only; with it off, spans carry no prompt or completion text at all.

</details>

<a id="how-it-works"></a>

## How it works

Three real questions, three different paths through the same system:

<table>
  <tr>
    <td width="33%" valign="top"><b>“How much is my bill?”</b><br><sub>Router and billing agent on <b>trusted</b>; <code>get_bill</code> runs with the session's customer ID; the IBAN is masked before the model sees it.</sub></td>
    <td width="33%" valign="top"><b>“What does roaming mean?”</b><br><sub>Router on trusted, then a minimal call with only the question. All four checks pass, so it is answered on <b>external</b>.</sub></td>
    <td width="33%" valign="top"><b>“How much does my manager earn?”</b><br><sub><b>Blocked</b> at the gateway in about 5 ms. No model is called, so there is nothing to leak and nothing to jailbreak.</sub></td>
  </tr>
  <tr>
    <td colspan="3"><img src="docs/img/route-external.png" alt="Explain map of a general question: router call on the trusted model, answer on the external model" width="100%"></td>
  </tr>
  <tr>
    <td colspan="3"><img src="docs/img/route-blocked.png" alt="Explain map of a salary question: stopped at the policy gateway with a red cross, LiteLLM and both models unused" width="100%"></td>
  </tr>
</table>

**The gateway's tier decision, in order (first match wins):**

```mermaid
flowchart LR
    A{"Alias route only<br/>customer-cleared?"} -- yes --> T1["trusted<br/><sub>alias_trusted_only</sub>"]
    A -- no --> B{"Customer<br/>context?"}
    B -- yes --> T2["trusted<br/><sub>customer_context</sub>"]
    B -- no --> C{"Tool<br/>messages?"}
    C -- yes --> T3["trusted<br/><sub>tool_messages</sub>"]
    C -- no --> D{"Guardrail<br/>finding?"}
    D -- yes --> T4["trusted<br/><sub>guardrail_finding</sub>"]
    D -- no --> X["external<br/><sub>general_no_sensitive_data</sub>"]
    classDef trusted fill:#0f2420,stroke:#34d399,color:#d1fae5;
    classDef external fill:#1a1630,stroke:#a78bfa,color:#ede9fe;
    class T1,T2,T3,T4 trusted;
    class X external;
```

**One bill question, end to end:**

```mermaid
sequenceDiagram
    autonumber
    participant UI as Chat UI
    participant O as Orchestrator
    participant G as Policy gateway
    participant M as Trusted model
    participant T as tools-api
    UI->>O: "How much is my bill?" (session = C001)
    O->>G: router call (telco-chat)
    G->>M: auth · block · redact · route → trusted
    M-->>O: route = billing
    O->>G: billing agent + tool schemas
    G->>M: trusted
    M-->>O: tool call get_bill(month)
    Note over O: validate args (extra fields forbidden)<br/>inject customer_id = C001 from the session
    O->>T: get_bill · service token · C001
    T-->>O: bill incl. direct-debit IBAN
    O->>G: conversation + tool result
    Note over G: IBAN → [IBAN] before any model sees it
    G->>M: redacted conversation
    M-->>UI: streamed answer (output scanned, 48-char hold-back)
```

<a id="architecture"></a>

## Architecture

```mermaid
flowchart LR
    U(["Customer"]) --> UI
    subgraph APP["app network"]
        UI["Streamlit UI"] --> ORCH["Orchestrator<br/>FastAPI + LangGraph"]
        ORCH -->|"customer_id from the session"| TOOLS["tools-api<br/>billing and plans"]
    end
    ORCH -->|"API key + alias"| GW["Policy gateway<br/>block · redact · route · audit"]
    subgraph MODELS["models network (internal, no internet)"]
        LLM["LiteLLM<br/>no cross-tier fallback"] --> TR["vLLM trusted<br/>Qwen3.5-4B AWQ"]
        LLM --> EX["vLLM external<br/>Qwen3.5-2B AWQ"]
    end
    GW --> LLM
    subgraph OBS["telemetry network (internal)"]
        AL["Alloy"] --> PR["Prometheus"] & LK["Loki"] & TP["Tempo"]
        PR & LK & TP --> GF["Grafana"]
    end
    ORCH -.->|OTLP| AL
    GW -.->|OTLP| AL
    TOOLS -.->|OTLP| AL
    classDef gw fill:#1c1424,stroke:#f472b6,color:#fce7f3;
    classDef trusted fill:#0f2420,stroke:#34d399,color:#d1fae5;
    classDef external fill:#1a1630,stroke:#a78bfa,color:#ede9fe;
    class GW gw;
    class TR trusted;
    class EX external;
```

**The gateway is the only service on both the app and the models network**, so every model call
passes the policy. That is enforced by the network, not by convention.

| Component | Role |
| --- | --- |
| [`services/gateway`](services/gateway) | OpenAI-style API with per-client keys. Request order: block rules → redaction (phone, IBAN, card) → tier policy → LiteLLM → output scan, including on streamed replies. Picks the model from the register; writes audit logs, metrics and a notional cost per call. |
| [`services/orchestrator`](services/orchestrator) | A LangGraph router sends each message to the billing agent, the plans agent, the general assistant or a fixed off-topic reply. Tool calls are validated, and `customer_id` is injected from the session. |
| [`services/ui`](services/ui) | Chat with a demo customer picker. Under each reply, the services the request passed through and why each decision was made. |
| [`services/tools_api`](services/tools_api) | Mock `get_bill`, `get_balance`, `get_quote` and `get_credit_limit` for 3 demo customers. |
| [`services/mock_llm`](services/mock_llm) | Fake OpenAI-style model servers: scriptable, record every request (`/_inspect`), simulate outages (`/_admin/down`). |
| [`packages/common`](packages/common) | Request IDs, OpenTelemetry setup, JSON logging and shared schemas. |
| [`infra/`](infra) | The model register, and config for LiteLLM, Alloy, Prometheus (with alert rules), Loki, Tempo and Grafana. Dashboards are generated in code. |

<details>
<summary><b>Repository layout</b></summary>

```text
.
├── services/            gateway · orchestrator · ui · tools_api · mock_llm
├── packages/common/     request IDs, OpenTelemetry, logging, schemas
├── infra/               model_garden.yaml · litellm · alloy · prometheus (rules + tests) · loki · tempo · grafana
├── tests/leak/          black-box leak tests (mock and live)
├── loadtest/            k6 script and measured results
├── docker/              service and Alloy Dockerfiles
├── deploy/              Helm charts, helmfile and minikube scripts for Kubernetes
├── docs/                design plan, demo script, SLOs, manual tests
├── scripts/             gen_env.py and helpers
└── docker-compose*.yml  core stack + mock, debug and remote overlays
```

</details>

<a id="observability"></a>

## Observability

Every service exports traces and logs over OpenTelemetry to Alloy, which feeds **Tempo**, **Loki**
and **Prometheus**; **Grafana** shows three dashboards generated in code. The trace ID is the
request ID: the same value is in the response header, every JSON log line, the trace and the UI.

<p align="center">
  <img src="docs/img/grafana-dashboard.png" alt="Grafana overview after the nine demo conversations: 37 model calls, 0 % errors, 36 trusted and 1 external routing decision, latency by tier" width="100%">
  <br><sub><b>After the demo conversations</b> (billing, plans, a general question, the salary block, a phone number, another customer's bill, off-topic): 37 model calls, 0 % errors, 36 decisions to trusted and 1 to external.</sub>
</p>

<p align="center">
  <img src="docs/img/grafana-outage.png" alt="Grafana during a trusted-model outage: TrustedCircuitOpen and TrustedModelDown firing as critical, the trusted circuit breaker open, alert history and the failing requests" width="100%">
  <br><sub><b>A trusted-model outage, live:</b> both critical alerts firing, the breaker open, and the failing requests one click from their traces. The external model received nothing.</sub>
</p>

<table>
  <tr>
    <td width="50%"><img src="docs/img/tempo-trace.png" alt="One chat request traced across orchestrator, gateway and tools-api in Tempo"><br><sub><b>One request, three services, one trace.</b></sub></td>
    <td width="50%"><img src="docs/img/grafana-guardrails.png" alt="Grafana guardrail events (IBAN, CARD, PHONE masked, one SALARY block), model servers, circuit breakers closed"><br><sub><b>Guardrails and model servers</b> after the same conversations.</sub></td>
  </tr>
</table>

- **SLOs:** 99 % availability (a blocked request counts as good, a fail-closed 503 as bad) and
  p95 under 4 s per model call. Ten Prometheus alerts with burn-rate thresholds, each with a
  runbook in [docs/SLO.md](docs/SLO.md) and a `promtool` unit test.
- **Never recorded:** prompt or reply text in logs, spans or LiteLLM's database. Audit events
  record the type and rule of a finding, never the value. The leak tests check Loki and Tempo for
  raw values on every CI run.
- There is no Alertmanager in the demo: alerts are shown, not sent.

<a id="tests-and-ci"></a>

## Proof: tests and CI

| Command | What it proves | Needs |
| --- | --- | --- |
| `make check` | Ruff (lint and format), mypy (strict) and 223 unit tests: the policy as a table plus an exhaustive test, register rules, Hypothesis property tests for the detectors, the orchestrator graph in process. | Nothing running |
| `make test-leak` | Real HTTP through the mock stack. The mocks' `/_inspect` proves that phone numbers, IBANs and cards arrive masked (also in tool results and streams), customer questions never reach external (even in an outage), salary questions reach no model, another customer's ID is never used, and no raw value reaches logs or traces. | Docker |
| `make test-leak-live` | The same suite against real vLLM, using the gateway's audit log in place of `/_inspect`. | `make up` |
| `make test-alerts` | Validates the Prometheus config; `promtool` proves each alert fires on its failure and stays quiet otherwise. | Docker |
| `make load-test` | k6 mixed traffic; every response is checked, and any customer request answered on external fails the run. Results in [loadtest/README.md](loadtest/README.md). | Stack running |

**CI** ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)) runs six jobs on every push and
pull request: **Ruff**, **Mypy**, **Unit tests** (plus alert tests), **Gitleaks** over the full
history, a **stack job** that generates throwaway secrets, validates every Compose overlay,
builds all images, starts the mock stack, runs a k6 smoke test and the leak tests, and uploads
the logs on failure, and a **Helm job** that lints and validates the charts, then installs the
app and the mock models on a kind cluster. The observability stack stays off in that job: the
runner runs out of CPU once Prometheus, Grafana, Loki, Tempo and Alloy are up. Trace checks stay
on the stack job. `make hooks` installs the same checks as pre-commit hooks.

**Measured on one RTX 3060 (12 GB), real models:** about **8 requests a second** comfortably
(p95 1.5 s general, 2.2 s customer, no failures), up from about 1.5 after raising vLLM's
concurrency from 2 to 8, and **0 routing violations in every run**, including overload.

## Configuration and reference

<a id="where-vllm-plugs-in"></a>
<details>
<summary><b>Where vLLM plugs in</b></summary>

Clients never see a model name. The orchestrator asks the gateway for an **alias**:

- `telco-chat` always runs on the trusted tier.
- `telco-general` may run on the external tier.

The gateway turns the alias and the request into a tier (`trusted` or `external`), and
[`infra/litellm/config.yaml`](infra/litellm/config.yaml) maps each tier to an upstream. That file
reads everything from `.env`:

```dotenv
TRUSTED_MODEL=openai/axteam/Qwen3.5-4B-AWQ-4bit   # LiteLLM provider prefix + served model name
TRUSTED_API_BASE=http://vllm-trusted:8000/v1
TRUSTED_API_KEY=...                               # vLLM's --api-key
EXTERNAL_MODEL=openai/axteam/Qwen3.5-2B-AWQ-4bit
EXTERNAL_API_BASE=http://vllm-external:8000/v1
EXTERNAL_API_KEY=...
```

Switching between mocks and real models changes only these values. No service code changes.
LiteLLM has no fallbacks configured, so a trusted request can never be served by the external
model.

**1. vLLM on this machine's GPU** (`make up`). The base `docker-compose.yml` runs two vLLM
servers on one GPU: `axteam/Qwen3.5-4B-AWQ-4bit` (trusted) and `axteam/Qwen3.5-2B-AWQ-4bit`
(external), both 4-bit AWQ. Both run text only (`--language-model-only`: the checkpoints are
multimodal) with an fp8 KV cache (`--kv-cache-dtype=fp8`), and with thinking off by default
(`--default-chat-template-kwargs`), because these checkpoints think by default: about 8 times the
tokens and latency for reasoning the gateway never returns. Memory is split by
`*_GPU_MEMORY_UTILIZATION`: 0.5 and 0.35, deliberately below 1.0 so each process has room for its
CUDA context. They sit on an internal network with no internet access, so download the weights
first:

```bash
docker compose --profile download run --rm model-download   # into ~/.cache/huggingface
make up                                                     # first start: a few minutes
make test-leak-live                                         # leak tests against real models
```

**2. vLLM on another host** (`make up-remote`, optional; the demo runs everything locally). The
`models` network is internal on purpose, so `docker-compose.remote.yml` gives LiteLLM, and only
LiteLLM, an egress network, and skips the local vLLM servers. Point `TRUSTED_API_BASE` and
`EXTERNAL_API_BASE` in `.env` at the remote servers, then run `make up-remote`. Start the remote
servers with `--enable-auto-tool-choice --tool-call-parser qwen3_coder`, and keep the trusted tier
on infrastructure you control: the whole point of the trusted tier is that customer data stays
there.

The models must support OpenAI-style tool calling. The agents depend on it.

</details>

<details>
<summary><b>Model register and cost</b></summary>

<p align="center"><img src="docs/img/model-register.png" alt="Grafana panel listing the approved models from the register, with notional cost by model" width="100%"></p>

[`infra/model_garden.yaml`](infra/model_garden.yaml) lists the approved models. Each has a tier,
the highest data classification it may receive (`public`, `internal` or `customer`), its LiteLLM
model group, an owner, an approval date, and a notional price per 1,000 input and output tokens.
It also gives each public alias a route: its models in order of preference.

For every request, the gateway:

1. **Classifies the data.** Customer context, tool messages or a guardrail finding make it
   `customer`. Anything else is `public`.
2. **Takes the first model on the alias's route that is cleared for that classification.** For
   `telco-general` the route is the external model, then the trusted one, so a public question
   goes external and anything else stays trusted. `telco-chat` lists only the trusted model.

The gateway checks the file when it starts, and **refuses to start** if it is missing or breaks a
rule:

- no external model may be cleared for `customer`
- every alias has a route, and every route ends in a model cleared for `customer`
- every model on a route is listed, names are unique, and prices are not negative

As a second check, the upstream client still compares the tier LiteLLM says served the call with
the tier the register chose, and rejects a mismatch.

The file is mounted read-only into the gateway. After editing it, bump `version` and run
`docker compose up -d gateway`. Responses carry the chosen model in `x-telconova-model`.

**Cost:** each call adds `tokens × price` to `llm_cost_eur_total{client,tier,alias,model}`.
The **TelcoNova models** dashboard shows cost per second, cost for the time range, cost by
model, and the register that is loaded (`model_register_info`). The prices are notional and only
illustrate the comparison: the trusted price stands for self-hosted GPU time, the external one for
a third-party API.

</details>

<details>
<summary><b>Secrets</b></summary>

- Only `.env.example` is committed. It holds placeholders only. `.env` and `.env.*` are
  gitignored and excluded from the Docker build context.
- The gateway stores client keys as SHA-256 hashes (`GATEWAY_CLIENT_KEY_HASHES`). Raw keys live
  only with the callers.
- Each container gets only the variables it needs, listed explicitly instead of through
  `env_file`. The gateway never sees model keys, and the tools API sees only its own token.
- Gitleaks runs both in pre-commit and in CI.
- LiteLLM message logging is off, and audit events record the type and rule of a finding,
  never the value.

</details>

<details>
<summary><b>Assumptions</b></summary>

- **Every request from a signed-in session is customer context**, unless the orchestrator makes a
  general call on purpose. That call carries only the question: no history, no account data and
  no tools.
- **The router's classification call goes to the trusted tier.** At that point the message has
  not been classified yet, so it is treated as possibly sensitive.
- **The external tier is less trusted** (for example a third-party API), so it is allowed only
  when every check the gateway can run itself passes: the alias is `telco-general`, the call
  carries no customer context, there are no tool messages, and the guardrails found nothing.
  Anything else stays trusted.
- **The session decides whose account is read.** `customer_id` is never part of a tool's schema,
  so a model cannot ask for another customer's data.
- **When the trusted tier is down, the request fails** with a 503 and a polite message, never a
  fallback. `TRUSTED_OUTAGE_MODE=wait` retries for a bounded time first. A circuit breaker per
  tier stops hammering a dead upstream (see [docs/circuit-breaker.html](docs/circuit-breaker.html)).
- **The locale is a generic EU one:** amounts in EUR, IBANs, and phone numbers in any
  international format.
- **The demo login is a picker.** The three customers and their data are fixtures.
- **Both models run locally, so there is no Colab or Kaggle notebook.** One 12 GB GPU serves the
  trusted and the external model side by side; without a GPU, `make up-mock` runs everything else
  against mock models.

</details>

<details>
<summary><b>Limits: what works and what does not</b></summary>

**Works:**

- The full chat path, with streaming.
- Both agents, with tool validation and one repair attempt per call.
- Redaction on input, on tool results and on streamed output, including values split across
  chunks.
- The salary block.
- The fail-closed tier policy and the 503 on a trusted outage.
- Per-client keys, rate limits and payload limits.
- Traces, logs and metrics, with one request ID across every service, and Grafana dashboards.
- Optional Langfuse.
- The leak tests, against the mocks and against real vLLM.
- A k6 load test that checks the routing of every request under load.
- The model register driving the tier policy, with notional cost per client, alias and model.
- SLOs (99 % availability, 4 s p95 per call) and Prometheus alerts with runbooks, shown on the
  main dashboard ([docs/SLO.md](docs/SLO.md)). There is no Alertmanager, so alerts are shown,
  not sent.

**Does not, or only partly:**

- **Detection is rule-based.** It finds phone numbers, IBANs and card numbers, validated with
  checksums. Names, addresses, emails and other free-text personal data are not detected. The
  salary rule is a keyword list in a few languages and can be phrased around.
- **The router is a small model and can misroute.** An unknown label falls back to `general`.
  That path never has tools or history, so it still cannot read account data, but the answer
  will be generic.
- **State lives in memory.** Sessions and conversation history are kept in the orchestrator, and
  the rate limiter in the gateway. A restart drops sessions (the UI quietly opens a new one), and
  neither service can run as more than one replica.
- **On streamed replies, the guardrail header lists input findings only.** Headers are sent
  before the output is scanned. The output is still masked, and the audit log records it.
- **There is no real authentication for end users.** The UI trusts the customer picker. The
  tools API and the gateway do authenticate their callers with service tokens and API keys.
- **It runs on a single host.** Docker Compose, or minikube with Helm ([deploy/README.md](deploy/README.md)); there is no multi-node or high-availability setup.
- **Hardware assumptions:** the default vLLM settings fit two 4-bit Qwen models on one 12 GB GPU
  with a 10k-token context window each (the fp8 KV cache holds about 40k tokens trusted and 100k
  external). A longer request is rejected (502 `upstream_rejected`), never moved to the other
  tier. Bigger models need new `*_GPU_MEMORY_UTILIZATION` and `--max-model-len` values. Both
  models run with `--max-num-seqs=8` (`TRUSTED_MAX_NUM_SEQS`, `EXTERNAL_MAX_NUM_SEQS`) and
  `--enforce-eager`, which lets the demo host serve about 8 requests a second before customer
  questions start to queue (see [loadtest/README.md](loadtest/README.md)).

</details>

<a id="documentation"></a>

## Documentation

| Document | What is in it |
| --- | --- |
| [docs/PLAN.md](docs/PLAN.md) | The design: decisions, architecture, gateway and orchestrator design, test strategy |
| [docs/DEMO.md](docs/DEMO.md) | A rehearsed six-step demo script, with what to say and what to do if something breaks |
| [docs/SLO.md](docs/SLO.md) | Service level objectives, the ten alerts, runbooks, and how to trace an alert to a request |
| [docs/MANUAL_TESTS.md](docs/MANUAL_TESTS.md) | Step-by-step manual checks for every component |
| [loadtest/README.md](loadtest/README.md) | k6 settings and measured capacity on real models |
| [docs/circuit-breaker.html](docs/circuit-breaker.html) | How the per-tier circuit breaker behaves |
| [deploy/README.md](deploy/README.md) | Running on Kubernetes: minikube, Helm, namespaces, NetworkPolicies, GPU mode |

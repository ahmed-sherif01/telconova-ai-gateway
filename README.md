# TelcoNova AI gateway

A customer assistant for a telecom operator, built around one rule: **customer data only ever
reaches the trusted model.** A policy gateway sits in front of every model call. It masks
sensitive values, blocks forbidden requests, and decides per call whether the trusted or the
external model may answer. It fails closed.

```mermaid
flowchart LR
    UI["Streamlit UI"] --> ORCH["Orchestrator<br/>(FastAPI + LangGraph)"]
    ORCH -->|"customer_id from the session"| TOOLS["tools-api<br/>(mock billing and plans)"]
    ORCH -->|"API key, alias telco-chat / telco-general"| GW["Policy gateway<br/>guardrails, tier policy, audit"]
    GW --> LLM["LiteLLM<br/>(no cross-tier fallback)"]
    LLM --> T["Trusted model<br/>vLLM or mock"]
    LLM --> X["External model<br/>vLLM or mock"]
    ORCH -.-> OBS["Alloy → Prometheus, Loki, Tempo → Grafana"]
    GW -.-> OBS
```

| Service | What it does |
| --- | --- |
| `services/ui` | Chat with a demo customer picker. Under each reply it shows the services the request passed through, and why each decision was made. |
| `services/orchestrator` | A LangGraph router sends each message to the billing agent, the plans agent, the general assistant, or a fixed off-topic reply. Tool calls are validated, and `customer_id` is injected from the session. |
| `services/gateway` | An OpenAI-style API with per-client keys. Request order: block rules → redaction (phone, IBAN, card) → tier policy → LiteLLM → output scan, including on streamed replies. The tier policy picks a model from the model register. Writes audit logs, metrics and a notional cost per call. |
| `services/tools_api` | Mock `get_bill`, `get_balance`, `get_quote` and `get_credit_limit` for 3 demo customers. |
| `services/mock_llm` | Fake OpenAI-style model servers. They can be scripted, record every request (`/_inspect`), and can simulate an outage (`/_admin/down`). |
| `packages/common` | Request IDs, OpenTelemetry setup, JSON logging and shared schemas. |
| `infra/` | The model register (`model_garden.yaml`), and config for LiteLLM, Alloy, Prometheus, Loki, Tempo and Grafana. The Grafana dashboards are built in code. |

The full design is in [docs/PLAN.md](docs/PLAN.md), and the step-by-step manual checks are in
[docs/MANUAL_TESTS.md](docs/MANUAL_TESTS.md).

## Run it

### Prerequisites

- Docker with Compose v2. It has been tested on Docker Engine 29.9 and Compose 5.6. The Alloy
  healthcheck mounts an image as a volume, which needs Docker Engine 28.1 or newer.
- [uv](https://docs.astral.sh/uv/), for the tests and the helper scripts. Python 3.12 is
  installed by uv.
- An NVIDIA GPU, only if you want real models on this machine. The mock stack needs none.

### Quick start with the mock models (no GPU, about 10 minutes)

```bash
uv sync --all-packages     # dev tools and every workspace package
make env                   # writes .env with fresh random secrets; never overwrites one
make up-mock               # builds the images, starts the stack, waits until healthy
```

`make env` runs `scripts/gen_env.py`, which uses only the standard library. Without uv, run
`python3 scripts/gen_env.py` instead.

Then open:

| URL | What |
| --- | --- |
| http://localhost:8501 | Chat UI. The sidebar groups the example questions by the behaviour each one shows. |
| http://localhost:3000 | Grafana (user `admin`, password `GRAFANA_ADMIN_PASSWORD` from `.env`) |
| http://localhost:8080 | Policy gateway (OpenAI-style API; needs `CHAT_APP_API_KEY`) |
| http://localhost:8081, :8090 | Orchestrator and tools-api. Published by the mock and debug overlays only. |
| http://localhost:8010, :8011 | Trusted and external mocks. `GET /_inspect` shows exactly what each "model" received. |

The mock models return canned answers, so the replies are not smart. The routing, guardrails and
tier decisions are still the real ones.

Other targets: `make down` stops everything, `make logs` tails the logs, and `make seed` sends
demo conversations to fill the dashboard. `make help` lists all targets.

### Optional: Langfuse

```bash
# Set LANGFUSE_ENABLED=true in .env, then:
make up-langfuse           # Langfuse UI on http://localhost:3001
```

Langfuse gets a copy of the traces, containing only redacted prompts and completions. With it
off, spans carry no prompt or completion text at all.

## Where vLLM plugs in

Clients never see a model name. The orchestrator asks the gateway for an **alias**:

- `telco-chat` always runs on the trusted tier.
- `telco-general` may run on the external tier.

The gateway turns the alias and the request into a tier (`trusted` or `external`), and
[`infra/litellm/config.yaml`](infra/litellm/config.yaml) maps each tier to an upstream. That file
reads everything from `.env`:

```dotenv
TRUSTED_MODEL=openai/axteam/Qwen3.5-4B-AWQ-4bit   # LiteLLM provider prefix + served model name
TRUSTED_API_BASE=http://vllm-trusted:8000/v1
TRUSTED_API_KEY=...                           # vLLM's --api-key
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

**2. vLLM on another host** (`make up-remote`, optional; the demo runs everything locally). The `models` network is
internal on purpose, so `docker-compose.remote.yml` gives LiteLLM, and only LiteLLM, an egress
network, and skips the local vLLM servers. Point `TRUSTED_API_BASE` and `EXTERNAL_API_BASE` in
`.env` at the remote servers, then run `make up-remote`.

Start the remote servers with `--enable-auto-tool-choice --tool-call-parser qwen3_coder`. Keep
the trusted tier on infrastructure you control: the whole point of the trusted tier is that
customer data stays there.

The models must support OpenAI-style tool calling. The agents depend on it.

## Tests

| Command | What it runs | Needs |
| --- | --- | --- |
| `make check` | Ruff (lint and format), mypy (strict), and the unit tests | Nothing running |
| `make test-leak` | Starts the mock stack, then sends real HTTP traffic through it. It checks each mock's `/_inspect` record to prove that phone numbers, IBANs and cards arrive masked (also inside tool results and streamed output), that customer questions never reach the external model even during a trusted outage, that salary questions reach no model, that another customer's ID is never used, and that no raw value lands in the logs or traces. | Docker |
| `make test-leak-live` | The same suite against real vLLM, using the gateway's audit log in place of `/_inspect`. Mock-only checks are skipped. | Stack running with `make up` |
| `make test-alerts` | Validates the Prometheus config and runs `promtool` unit tests for every alert rule: each must fire on its synthetic failure and stay quiet otherwise. Targets and runbooks: [docs/SLO.md](docs/SLO.md). | Docker |
| `make load-test` | k6 sends mixed general, customer and salary questions to the gateway and checks every response. Any customer request answered on the external tier fails the run. Reports latency per kind and time to first token per tier. See [loadtest/README.md](loadtest/README.md) for settings and measured results. | Stack running, Docker |

`make hooks` installs pre-commit, which runs ruff, mypy, gitleaks and basic hygiene checks.

## CI

[`.github/workflows/ci.yml`](.github/workflows/ci.yml) runs on every pull request and on every
push to `main`:

| Job | Steps |
| --- | --- |
| Ruff | `ruff check`, `ruff format --check` |
| Mypy | `mypy packages services tests` (strict) |
| Unit tests | `pytest` (leak and live tests are excluded by default), then `make test-alerts` |
| Gitleaks | Scans the full git history and the working tree. The version is pinned to match pre-commit. |
| Compose build and mock leak tests | Generates throwaway secrets with `scripts/gen_env.py`, validates every Compose file and overlay, builds all images, starts the mock stack and waits for it to be healthy, then runs a k6 smoke load test and the leak tests. On failure, the Compose logs are uploaded as an artifact. |

## Secrets

- Only `.env.example` is committed. It holds placeholders only. `.env` and `.env.*` are
  gitignored and excluded from the Docker build context.
- The gateway stores client keys as SHA-256 hashes (`GATEWAY_CLIENT_KEY_HASHES`). Raw keys live
  only with the callers.
- Each container gets only the variables it needs, listed explicitly instead of through
  `env_file`. The gateway never sees model keys, and the tools API sees only its own token.
- Gitleaks runs both in pre-commit and in CI.
- LiteLLM message logging is off, and audit events record the type and rule of a finding,
  never the value.

## Model register and cost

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

## Assumptions

- **Every request from a signed-in session is customer context**, unless the orchestrator makes a
  general call on purpose. That call carries only the question: no history, no account data and
  no tools.
- **The router's classification call goes to the trusted tier.** At that point the message has
  not been classified yet, so it is treated as possibly sensitive.
- **The external tier is less trusted** (for example a third-party API), so it is allowed only
  when every check the gateway can run itself passes:
  - the alias is `telco-general`
  - the call carries no customer context
  - there are no tool messages
  - the guardrails found nothing

  Anything else stays trusted.
- **The session decides whose account is read.** `customer_id` is never part of a tool's schema,
  so a model cannot ask for another customer's data.
- **When the trusted tier is down, the request fails** with a 503 and a polite message, never a
  fallback. `TRUSTED_OUTAGE_MODE=wait` retries for a bounded time first. A circuit breaker per
  tier stops hammering a dead upstream (see [docs/circuit-breaker.html](docs/circuit-breaker.html)).
- **The locale is a generic EU one:** amounts in EUR, IBANs, and phone numbers in any
  international format.
- **The demo login is a picker.** The three customers and their data are fixtures.

## Limits: what works and what does not

**Works:**

- The full chat path, with streaming.
- Both agents, with tool validation and one repair attempt per call.
- Redaction on input, on tool results and on streamed output, including values split across
  chunks.
- The salary block.
- The fail-closed tier policy and the 503 on a trusted outage.
- Per-client keys, rate limits and payload limits.
- Traces, logs and metrics, with one request ID across every service, and a Grafana dashboard.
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
- **It runs on a single host with Docker Compose.** Kubernetes was out of scope.
- **Hardware assumptions:** the default vLLM settings fit two 4-bit Qwen models on one 12 GB GPU
  with a 10k-token context window each (the fp8 KV cache holds about 42k tokens trusted and 80k
  external). A longer request is rejected (502 `upstream_rejected`), never moved to the other tier. Bigger models need new
  `*_GPU_MEMORY_UTILIZATION` and `--max-model-len` values. Both models also run with
  `--max-num-seqs=2 --enforce-eager`, which caps the demo host at about 1.5 requests a second
  before questions start to queue (see [loadtest/README.md](loadtest/README.md)). The KV cache has
  room for more sequences, so `--max-num-seqs` is the first setting to raise.

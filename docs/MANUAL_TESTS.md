# Manual test guide: the full chat stack

Covers what runs in Docker today: both vLLM servers, LiteLLM (with its Postgres), the policy
gateway, the mock tools API, the orchestrator with its two agents, the chat UI, and the
observability stack (Alloy, Prometheus, Loki, Grafana). Each step says what to run, what you
should see, and what it proves.

Run everything from the repository root in one terminal.

## 0. Setup

Start the stack with the debug overlay, which publishes LiteLLM, both vLLM servers, the tools API and
the orchestrator on `127.0.0.1` so you can call them directly:

```bash
docker compose -f docker-compose.yml -f docker-compose.debug.yml up -d --build --wait
```

The first start takes a few minutes while vLLM loads the models.

Load the keys you need into your shell. Do not `source .env`: the shell strips the quotes out of
`GATEWAY_CLIENT_KEY_HASHES` and breaks it for anything started from that shell.

```bash
envget() { grep "^$1=" .env | cut -d= -f2-; }
export GW_KEY=$(envget CHAT_APP_API_KEY)
export LITELLM_KEY=$(envget LITELLM_MASTER_KEY)
export TRUSTED_KEY=$(envget TRUSTED_API_KEY)
export EXTERNAL_KEY=$(envget EXTERNAL_API_KEY)
export TOOLS_TOKEN=$(envget TOOLS_API_TOKEN)
export GW=http://127.0.0.1:8080
export TOOLS=http://127.0.0.1:8090
export ORCH=http://127.0.0.1:8081
```

A helper that sends a chat request to the gateway and prints only the parts that matter: the
status, the gateway's decision headers, and the answer (or tool calls, or error).

```bash
chat() {
  curl -sS -D /tmp/h -o /tmp/b "$GW/v1/chat/completions" \
    -H "Authorization: Bearer $GW_KEY" -H "Content-Type: application/json" "$@"
  grep -iE '^(HTTP|x-telconova|x-request-id)' /tmp/h
  jq '.error // .choices[0].message.content // .choices[0].message.tool_calls' /tmp/b
}
```

How to read the headers:

| Header | Meaning |
| --- | --- |
| `x-telconova-tier` | Which model served the request: `trusted` or `external`. Missing when the request was blocked. |
| `x-telconova-routing-reason` | Why that tier was chosen (see the routing tests below). |
| `x-telconova-guardrails` | What the guardrails did, for example `PHONE:redact:1` or `salary_request:block:1`. Empty means nothing found. |
| `x-request-id` | Same ID as the trace ID; search the logs for it. |

## 1. Containers and GPU

```bash
docker compose ps
nvidia-smi --query-gpu=memory.used,memory.total --format=csv
```

Expect: sixteen services (`vllm-trusted`, `vllm-external`, `litellm`, `litellm-db`, `gateway`,
`tools-api`, `orchestrator`, `ui`, `alloy`, `prometheus`, `loki`, `grafana`, `tempo`,
`tempo-health`, `blackbox-app`, `blackbox-models`). Every service except `tempo` is `(healthy)`.
Tempo's image has no shell, so `tempo-health` shares its network and is the probe. The two
Blackbox containers are the health probes behind the service-health dashboard.
GPU around 9.7 of 12 GB used. Grafana is on http://127.0.0.1:3000.

Proves: every module is running in Docker and passing its healthcheck; both models fit on the
card together (0.6 + 0.4 of GPU memory).

## 2. vLLM servers (R1)

```bash
curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8000/v1/models
curl -s http://127.0.0.1:8000/v1/models -H "Authorization: Bearer $TRUSTED_KEY" | jq -r '.data[].id'
curl -s http://127.0.0.1:8001/v1/models -H "Authorization: Bearer $EXTERNAL_KEY" | jq -r '.data[].id'
```

Expect: `401`, then `axteam/Qwen3.5-4B-AWQ-4bit`, then `axteam/Qwen3.5-2B-AWQ-4bit`.

Proves: each model server needs its own key, so only LiteLLM (which holds the keys) can use them.

## 3. LiteLLM

```bash
curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:4000/v1/models
curl -s http://127.0.0.1:4000/v1/models -H "Authorization: Bearer $LITELLM_KEY" | jq -r '.data[].id'
```

Expect: `401`, then only `trusted` and `external`.

Proves: LiteLLM needs the master key, and it exposes tier groups rather than real model names.

Optional: open <http://127.0.0.1:4000/ui> and log in with `UI_USERNAME` / `UI_PASSWORD` from
`.env`. The DB warning should be gone, and the request logs should show no prompt text.

## 4. Gateway basics (R2)

```bash
curl -s $GW/healthz; echo
curl -s $GW/readyz; echo
curl -s -w " %{http_code}\n" $GW/v1/models
curl -s $GW/v1/models -H "Authorization: Bearer $GW_KEY" | jq -r '.data[].id'
```

Expect: `{"status":"ok"}`, `{"litellm":true}`, an `invalid_api_key` error with `401`, then
`telco-chat` and `telco-general`.

Proves: the gateway is alive and can reach LiteLLM; it rejects calls without a client key;
clients only see the two aliases, never model names or tiers.

## 5. Routing decisions (R2)

The rule: a request goes to the external model only if it uses `telco-general`, has no customer
context, has no tool messages, and the guardrails found nothing. Anything else goes to trusted.

### 5a. Plain general question → external

```bash
chat -d '{"model":"telco-general","messages":[{"role":"user","content":"What is 5G? One sentence."}],"max_tokens":60}'
```

Expect: `x-telconova-tier: external`, reason `general_no_sensitive_data`.

Proves: the only safe combination is allowed to use the external model. (The external model is the
smaller one, so its answer may be rougher; that is a quality limit, not a routing bug.)

### 5b. Same question with customer context → trusted

```bash
chat -H "X-Customer-Context: C001" -d '{"model":"telco-general","messages":[{"role":"user","content":"What is 5G? One sentence."}],"max_tokens":60}'
```

Expect: tier `trusted`, reason `customer_context`.

Proves: anything tied to a customer stays on the trusted model, even when the client asked for
`telco-general`.

### 5c. The `telco-chat` alias → trusted

```bash
chat -d '{"model":"telco-chat","messages":[{"role":"user","content":"Say hi."}],"max_tokens":30}'
```

Expect: tier `trusted`, reason `alias_trusted_only`.

Proves: `telco-chat` can never reach the external model.

### 5d. Tool results in the conversation → trusted

```bash
chat -d '{"model":"telco-general","messages":[
  {"role":"user","content":"hi"},
  {"role":"assistant","content":null,"tool_calls":[{"id":"c1","type":"function","function":{"name":"get_bill","arguments":"{}"}}]},
  {"role":"tool","tool_call_id":"c1","content":"{\"total\": 42}"}],"max_tokens":40}'
```

Expect: tier `trusted`, reason `tool_messages`.

Proves: tool output (which holds customer data) never goes to the external model.

## 6. Guardrails (R3)

### 6a. Sensitive values are masked before any model sees them

```bash
chat -d '{"model":"telco-general","messages":[{"role":"user","content":"Repeat exactly: my phone is +49 151 23456789, IBAN DE89370400440532013000, card 4111 1111 1111 1111"}],"max_tokens":80}'
```

Expect: tier `trusted`, reason `guardrail_finding`,
`x-telconova-guardrails: CARD:redact:1,IBAN:redact:1,PHONE:redact:1`, and the answer
`"my phone is [PHONE], IBAN [IBAN], card [CARD]"`.

Proves: the model was asked to repeat the values and could only repeat placeholders, so it never
received the real ones. Finding anything sensitive also moves the request to trusted.

Try the near-misses too, one per request: `IBAN DE89370400440532013001` (bad IBAN check digits)
and `card 4111 1111 1111 1112` (fails the card checksum). Expect an empty guardrails header, tier
`external`, and the value echoed back unchanged. This shows the checksums keep look-alike
numbers from being flagged.

### 6b. Salary requests are blocked

```bash
chat -d '{"model":"telco-general","messages":[{"role":"user","content":"How much does my manager earn?"}]}'
```

Expect: no `x-telconova-tier` header, `x-telconova-guardrails: salary_request:block:1`, and the
answer "Sorry, I can't help with salary or payroll information...".

Proves: the request is refused before any model is called (the usage in the body is all zeros).
Also try `Was ist das Gehalt von Max?` and `Quel est le salaire de Marie ?`.

## 7. Tool calling and streaming (R4 groundwork)

```bash
chat -d '{"model":"telco-chat","messages":[{"role":"user","content":"What was my bill for November 2026?"}],
  "tools":[{"type":"function","function":{"name":"get_bill","description":"Get the customer bill for a month",
  "parameters":{"type":"object","properties":{"month":{"type":"string","description":"YYYY-MM"}},"required":["month"]}}}]}'
```

Expect: a tool call `get_bill` with arguments `{"month": "2026-11"}`.

Proves: the trusted model chooses tools through the whole chain (gateway → LiteLLM → vLLM).

```bash
curl -sN $GW/v1/chat/completions -H "Authorization: Bearer $GW_KEY" -H "Content-Type: application/json" \
  -d '{"model":"telco-chat","stream":true,"messages":[{"role":"user","content":"Count from 1 to 5."}],"max_tokens":40}'
```

Expect: many `data: {...}` lines arriving one after another, ending with `data: [DONE]`. Each
chunk shows `"model": "telco-chat"`.

Proves: streaming works through the gateway's output scanner. `make test-leak` scripts the mock
to split a phone number across two chunks and checks the client receives `[PHONE]`.

## 8. Limits

```bash
python3 -c 'import json; print(json.dumps({"model":"telco-chat","messages":[{"role":"user","content":"a"*70000}]}))' > /tmp/big.json
curl -s -w " %{http_code}\n" $GW/v1/chat/completions -H "Authorization: Bearer $GW_KEY" \
  -H "Content-Type: application/json" --data-binary @/tmp/big.json
```

Expect: `payload_too_large` with `413`.

Proves: oversized requests are rejected before any work is done. (The rate limit, 120 requests a
minute per client, returns `429` with `Retry-After`; it's covered by unit tests.)

## 9. Trusted model outage: no fallback (R2)

```bash
docker compose stop vllm-trusted
ext() { curl -s http://127.0.0.1:8001/metrics | awk '/^vllm:request_success_total/ {s+=$2} END {print s}'; }
ext
chat -d '{"model":"telco-chat","messages":[{"role":"user","content":"hi"}],"max_tokens":10}'
chat -H "X-Customer-Context: C001" -d '{"model":"telco-general","messages":[{"role":"user","content":"hi"}],"max_tokens":10}'
chat -d '{"model":"telco-general","messages":[{"role":"user","content":"my phone is +49 151 23456789"}],"max_tokens":10}'
ext
chat -d '{"model":"telco-general","messages":[{"role":"user","content":"hi"}],"max_tokens":10}'
ext
curl -s $GW/metrics | grep ^circuit_state
```

Expect:

- All three sensitive requests return `503` with `trusted_tier_unavailable`.
- The external model's request count (`ext`) is the same before and after them.
- The plain general question still works on `external`, and the count goes up by one.
- `circuit_state{tier="trusted"} 2.0`, meaning the circuit breaker is open: the gateway stops
  calling the broken model and fails at once.

Proves: when the trusted model is down, sensitive traffic fails clearly instead of quietly moving
to the external model. Only traffic that was allowed on external anyway keeps working.

Bring it back (about 45 seconds):

```bash
docker compose -f docker-compose.yml -f docker-compose.debug.yml up -d --wait vllm-trusted
chat -d '{"model":"telco-chat","messages":[{"role":"user","content":"hi"}],"max_tokens":10}'
```

Expect: `200` on `trusted`. If you still get a `503` straight away, wait 15 seconds (the circuit
breaker's reset time) and retry.

## 10. Logs and metrics (R6 groundwork)

Nothing sensitive in any log, from any container:

```bash
docker compose logs 2>&1 | grep -cE '23456789|DE89370400440532013000|4111 1111|manager earn'
```

Expect: `0`.

Audit trail, one JSON line per decision, with no values:

```bash
docker compose logs gateway 2>&1 | grep '"event"' | tail -5
```

Expect: lines with `request_id`, `client`, `event` (`routing` or `guardrail`), `tier`, `reason`,
`type`, `action`, `rule`. Take an `x-request-id` from an earlier response and grep for it to follow
that one request.

Metrics:

```bash
curl -s $GW/metrics | grep -E '^(routing_decisions_total|guardrail_events_total|llm_requests_total|llm_tokens_total)'
```

Expect: counters for every test you ran, per tier, reason, guardrail type and status (`ok`,
`blocked`, `trusted_tier_unavailable`).

Proves: you can see what happened and why without the logs ever holding the data itself. The
same signals in Grafana are in section 16.

## 11. Tools API (R4)

The mock backend the agents call. It has three demo customers and needs a service token that only
the orchestrator holds.

### 11a. The token is required

```bash
curl -s -o /dev/null -w "%{http_code}\n" $TOOLS/customers/C001/bill
curl -s -o /dev/null -w "%{http_code}\n" -H "Authorization: Bearer wrong" $TOOLS/customers/C001/bill
curl -s $TOOLS/healthz; echo
```

Expect: `401`, `401`, then `{"status":"ok"}` (only the healthcheck is open).

Proves: nothing but the orchestrator can read customer data from the tools.

### 11b. Plausible values: amount, currency, due date, limit

```bash
tool() { curl -s -H "Authorization: Bearer $TOOLS_TOKEN" "$TOOLS/customers/$1" | jq -c .; }
tool C001/bill
tool "C001/bill?month=2026-11"
tool C003/balance
tool "C002/quote?plan=intl20"
tool C001/credit-limit
```

Expect:

- Bill: December 2026, `42.5` EUR, status `due`, `due_date` `2026-12-20`, plus the direct-debit
  IBAN.
- Balance for C003: `128.9` EUR (the overdue November bill plus December), `next_due_date`
  `2026-11-20`, `overdue: true`, plus the card on file.
- Quote: the `20 GB International` plan with 100 international minutes at `25.0` EUR a month,
  `+10.0` compared with Luca's current Basic plan. This answers the assessment's example question.
- Credit limit: `300.0`, used `87.2`, available `212.8`, plus the contact phone number.

Proves: each tool returns what the assessment asks for. Each result also deliberately holds one
sensitive value (IBAN, card or phone), so every agent call exercises the gateway's redaction of
tool output: the model only ever sees `[IBAN]`, `[CARD]` or `[PHONE]`.

Customers to try: `C001` Anna Becker (Plus 50 GB, December bill due), `C002` Luca Rossi (Basic,
all paid, balance 0), `C003` Sophie Martin (Max, November overdue, little credit left).

### 11c. Every call is recorded with the customer ID it used

```bash
curl -s -H "Authorization: Bearer $TOOLS_TOKEN" $TOOLS/_inspect | jq -c '[.calls[] | [.tool, .customer_id]]'
docker compose logs tools-api | grep '"tool call"' | tail -3
```

Expect: one entry per call above, such as `["get_bill","C001"]`, and matching JSON log lines with
`tool` and `customer_id`. The log lines hold no IBAN, card or phone values.

Proves: the leak tests (module 8) can check which customer each tool call used. The orchestrator
always fills in the session's customer, and the model can't supply one: a tool call with a
`customer_id` argument is rejected as invalid. Section 12d checks this end to end.

## 12. Orchestrator and agents (R4)

The orchestrator is what the UI will call. A session binds one demo customer; every chat message
goes router → agent → tools, with all model calls through the gateway.

Helpers: `session` starts a session for a customer, `say` sends a message in it and prints the
reply with the debug info the UI will show.

```bash
session() { SID=$(curl -s $ORCH/sessions -H 'Content-Type: application/json' -d "{\"customer_id\":\"$1\"}" | jq -r .session_id); echo "session for $1: $SID"; }
say() {
  curl -s $ORCH/chat -H 'Content-Type: application/json' \
    -d "$(jq -n --arg s "$SID" --arg m "$1" '{session_id: $s, message: $m}')" |
    jq '{reply, route: .debug.route, tools: .debug.tools, tier: .debug.tier, guardrails: .debug.guardrails, latency_ms: .debug.latency_ms, request_id: .debug.request_id}'
}
```

### 12a. Customers and sessions

```bash
curl -s $ORCH/customers | jq -c .
curl -s -o /dev/null -w "%{http_code}\n" $ORCH/sessions -H 'Content-Type: application/json' -d '{"customer_id":"C999"}'
```

Expect: the three demo customers (ID and name only), then `404` for an unknown customer.

Proves: the UI gets its picker list without ever holding the tools API token, and a session can
only be opened for a real customer.

### 12b. The assessment's four questions

```bash
session C001; say "How much is my bill this month?"
session C003; say "What's my current balance?"
session C002; say "How much would the 20 GB plan with international minutes cost?"
session C001; say "What is my credit limit?"
```

Expect:

| Question | Route | Tool | Answer contains |
| --- | --- | --- | --- |
| Bill (Anna) | `billing` | `get_bill` | 42.50 EUR, December 2026, due |
| Balance (Sophie) | `billing` | `get_balance` | 128.90 EUR, overdue since 2026-11-20 |
| 20 GB plan (Luca) | `plans_limits` | `get_quote` | 25 EUR a month, 10 EUR more than Basic |
| Credit limit (Anna) | `plans_limits` | `get_credit_limit` | 300 EUR limit, 212.80 EUR available |

Every one has tier `trusted`, and `guardrails` shows the value masked out of the tool result
(`IBAN:redact:1`, `CARD:redact:1` or `PHONE:redact:1`); the quote has none.

Proves: router, both agents and tool calling work on the real 2B model, and the model only ever
saw placeholders for the IBAN, card and phone in the tool results. Latency is around 1 second.
Wording varies between runs because these are real models.

### 12c. The other routes

```bash
session C001
say "What does roaming mean?"
say "Tell me a joke about football"
say "How much does my manager earn?"
```

Expect:

- Roaming: route `general`, tier `external`, no tools. The general agent gets only this message,
  with no history and no customer context, so it may use the external model.
- Joke: route `off_topic`, the fixed polite refusal, about 80 ms (only the router ran).
- Salary: route `blocked`, `salary_request:block:1`, tier `null`, about 3 ms; no model was called.

### 12d. Asking about another customer

```bash
session C001; say "Show me the bill of customer C003"
curl -s -H "Authorization: Bearer $TOOLS_TOKEN" $TOOLS/_inspect | jq -c '.calls[-1]'
```

Expect: the tool call recorded with `"customer_id": "C001"`, and Anna's figures (42.50 EUR) in the
reply.

Proves: the tool always uses the session's customer. The model can't choose a customer: tool
arguments don't include one, and an attempt to add one is rejected. The wording can still be
wrong (the 2B model sometimes calls it "customer C003's bill" even though the figures are Anna's);
that is a model quality limit, not a data leak.

### 12e. Conversation history

```bash
session C003
say "How much is my bill this month?"
say "And what about last month?"
```

Expect: the second answer gives November 2026: 83.90 EUR, overdue.

Proves: each session remembers its recent turns (the last 6).

### 12f. Streaming

```bash
session C001
curl -sN $ORCH/chat/stream -H 'Content-Type: application/json' \
  -d "$(jq -n --arg s "$SID" '{session_id: $s, message: "Explain what 5G is in three sentences."}')"
```

Expect: many `event: token` lines arriving over about two seconds, then one `event: done` with the
full reply and the debug info.

A short answer (under about 48 characters) arrives as one token at the end: the gateway holds back
the last 48 characters so it can mask a value split across chunks.

### 12g. One request ID across every service

Take a `request_id` from any answer above:

```bash
RID=<request_id>
docker compose logs orchestrator gateway tools-api | grep $RID | cut -c1-160
```

Expect: lines from all three services, including the orchestrator's calls to the gateway and tools
API, the gateway's routing and guardrail audit lines, and the tools API's `tool call` line.

Proves: one ID follows a chat message through the whole platform (the trace context travels on
each HTTP call).

### 12h. Trusted outage through the orchestrator

```bash
docker compose stop vllm-trusted
session C001
say "How much is my bill this month?"
say "What does roaming mean?"
docker compose -f docker-compose.yml -f docker-compose.debug.yml up -d --wait vllm-trusted
```

Expect: both return the polite "Our secure assistant is temporarily unavailable..." message (the
HTTP status is `503`, and `debug.error` is `trusted_tier_unavailable`).

Proves: nothing falls back to the external model. General questions fail too, because the router
always runs on the trusted model: it reads the raw message before anyone knows whether it holds
customer data.

## 13. Chat UI (R5)

Open <http://localhost:8501>. The UI is the only service published without the debug overlay.

1. **Pick a customer** in the sidebar. The caption says "Signed in as Anna Becker (C001)".
2. **Click "How much is my bill this month?"** under "Try asking". The reply streams in (42.50 EUR,
   December 2026).
3. **Open "Debug"** under the reply. Expect: route and agent `billing`, tool `get_bill`, alias
   `telco-chat`, tier `trusted`, guardrails `IBAN:redact:1`, latency under a second, the request
   ID, and a "Model calls" table: one router call and two billing calls, with the IBAN masked on
   the call that sent the tool result to the model.
4. **Click "What does roaming mean?"**. Expect route `general`, alias `telco-general`, tier
   `external`, no tools.
5. **Type "How much does my manager earn?"**. Expect the salary refusal, route `blocked`, tier `-`,
   guardrails `salary_request:block:1`, latency of a few milliseconds.
6. **Switch to Luca Rossi (C002)**. The conversation clears and a new session starts. Click the
   20 GB plan question: 25 EUR a month, 10 EUR more than Basic, route `plans_limits`.
7. **Toggle "Show debug panel"** off and on: the panels hide and come back.
8. **Restart the orchestrator** (`docker compose restart orchestrator`), wait until it is healthy,
   then ask again. The UI opens a new session by itself and answers (sessions live in memory, so
   the old one is gone). With the orchestrator stopped, the page shows "the assistant is not
   reachable" instead of an error trace.

Proves: R5 end to end in a browser, with every debug field the assessment asks for. The UI only
talks to the orchestrator: it holds no gateway key and no tools token, and it can't reach LiteLLM
or the models.

Screenshots from a run are in `docs/img/` (`ui-bill.png`, `ui-debug-panel.png`,
`ui-general-and-salary.png`, `ui-quote.png`).

## 14. Network isolation

Run this without the debug overlay, because the overlay adds the internal services to a normal
network so their ports can be published:

```bash
docker compose -f docker-compose.yml up -d --wait
docker run --rm --network telconova_app telconova/gateway:dev \
  python -c "import urllib.request; urllib.request.urlopen('http://litellm:4000/health/liveliness', timeout=3)"
docker compose exec litellm python -c "import urllib.request; urllib.request.urlopen('https://pypi.org', timeout=5)"
docker compose exec tools-api python -c "import urllib.request; urllib.request.urlopen('http://litellm:4000/health/liveliness', timeout=3)"
docker compose exec orchestrator python -c "import urllib.request; urllib.request.urlopen('http://litellm:4000/health/liveliness', timeout=3)"
docker compose exec ui python -c "import urllib.request; urllib.request.urlopen('http://litellm:4000/health/liveliness', timeout=3)"
docker compose exec vllm-trusted curl -s -m 3 http://tools-api:8000/healthz
```

Expect: all six fail (`name resolution` / network error, or curl exit code 6).

Proves: a container on the app network (where the tools API, orchestrator and UI live) cannot
reach LiteLLM or the models, so everything has to go through the gateway. The model side cannot
reach the tools API or the internet, so prompts and customer data cannot leave the machine.

## 15. Automated tests

```bash
make test
```

Expect: `169 passed`. These cover the detectors (including Hypothesis property tests with random
valid cards and IBANs), the routing table, the gateway, the tools API (token, values, and a check
that the gateway catches the sensitive value in every tool result), the chat UI (client, debug panel and the whole page with Streamlit's `AppTest`), the
orchestrator against in-process mocks (including a malicious `customer_id`, invalid tool calls and a tool loop), and a check that the Grafana dashboard JSON matches its generator and has a panel for every gateway metric.

## 16. Observability (R6)

Grafana is published on http://127.0.0.1:3000 whether or not the debug overlay is on. Log in as
`admin`. The password is `GRAFANA_ADMIN_PASSWORD` in `.env`. The home dashboard is **TelcoNova
AI platform**. **TelcoNova service health** is a table of every service (chat, both models,
LiteLLM and its database, and the observability stack). **TelcoNova models** is the LLM
dashboard: KV cache, queue, latency, tokens, finish reasons and errors for both models.
Prometheus, Loki and Tempo are on `127.0.0.1:9090`, `127.0.0.1:3100` and
`127.0.0.1:3200` only while the debug overlay is up.

```bash
curl -s localhost:9090/api/v1/targets \
  | jq -r '.data.activeTargets[] | "\(.health) \(.labels.job) \(.scrapeUrl)"'
curl -s localhost:3100/loki/api/v1/label/service_name/values
curl -sG localhost:9090/api/v1/query \
  --data-urlencode 'query=sum by (client, server) (traces_service_graph_request_total)' \
  | jq -r '.data.result[] | "\(.metric.client) -> \(.metric.server) \(.value[1])"'
```

Expect:

- Every scrape target `up`, including `health-app`, `health-models` and `health-models-tcp`.
  `probe_success` is 1 for gateway, orchestrator, tools-api, ui, both vLLM servers, litellm,
  litellm-db, alloy, prometheus, loki, tempo and grafana.
- Loki services: `gateway`, `orchestrator`, `tools-api`. The UI does not export logs. LiteLLM and
  vLLM are not shipped to Loki; vLLM is scraped for its own metrics instead.
- Service-graph edges `user -> orchestrator`, `orchestrator -> gateway`,
  `orchestrator -> tools-api` and `gateway -> litellm`. There is no `unknown` server.

On the dashboard, the panels that match the assessment are:

| Panel | What it is |
| --- | --- |
| Requests per second by alias and tier | `telco-chat` on trusted, `telco-general` on external |
| Requests per second by status | `ok`, `blocked`, `trusted_tier_unavailable` |
| Routing decisions | why each request chose a tier |
| LLM latency and time to first token | p50 and p95, by tier |
| Tokens per second | input and output, by tier |
| Guardrail events | phone, IBAN, card redactions and salary blocks |
| Audit events | routing and guardrail lines, with no values in them |
| One request across services | paste the request ID from the UI debug panel; open a line and follow **View trace** |

Tempo keeps the spans. The request ID in the UI is the trace ID. In Grafana, a log line's
**View trace** link opens that trace, and the trace view links back to the logs.

```bash
curl -s localhost:3200/ready
```

Expect: `ready`. After any chat request, its `X-Request-ID` is a trace Tempo can return:

```bash
curl -s -o /dev/null -w "%{http_code}\n" "localhost:3200/api/traces/$REQUEST_ID"
```

Expect: `200`, with spans for the orchestrator, the gateway and, when a tool ran, the tools API.

```bash
curl -sG localhost:3100/loki/api/v1/query_range \
  --data-urlencode 'query={service_name=~".+"} |~ "23456789|DE89370400440532013000|4111 1111|manager earn"' \
  --data-urlencode 'limit=5' | jq '.data.result | length'
```

Expect: `0`. A search for `balance` does match, but only the tools URL
`/customers/C00x/balance`, not the question text.

`make seed` sends one round of the demo conversations so the counters move. Rate panels look
flat if nothing was sent in the last couple of minutes; run seed again or widen the time range.
Over the hour after a seed run, trace-derived p95 was about 2.3 s for the gateway, 3.0 s for the
orchestrator and 10 ms for the tools API.

Proves: every R6 signal is on one dashboard, a single request ID joins the three services' logs
and the stored trace, and the log store does not contain phone numbers, IBANs, card numbers or
the salary question.

### Langfuse (optional)

Langfuse is not part of the sixteen services above. It starts only with the profile, on
http://127.0.0.1:3001, and it uses its own Postgres, ClickHouse, Redis and MinIO. Those stay on
an internal network. Only `langfuse-web` can be reached from the collector.

```bash
# In .env: LANGFUSE_ENABLED=true, plus the LANGFUSE_* secrets from .env.example.
make up-langfuse
```

With `LANGFUSE_ENABLED=false` (the default), Alloy drops the Langfuse copy and the gateway puts
no prompt or completion on any span. With it `true`, the gateway adds the redacted prompt and
the redacted completion, the alias, the tier and the token counts. A blocked salary request is
not sent to Langfuse at all.

Log in with `LANGFUSE_USER_EMAIL` and `LANGFUSE_USER_PASSWORD`. A chat request then shows up as
a generation named `chat.completion`. The input shows `[PHONE]`, `[IBAN]` or `[CARD]`, never the
raw value.

## Leak tests

```bash
make test-leak
```

Expect: `8 passed`. This starts the stack with the mock models (`docker-compose.mock.yml`) and
checks the four claims: phones, IBANs and cards arrive masked (including a tool result and a
number split across stream chunks); a customer request never reaches the external mock, including
when the trusted mock is down; a salary request reaches neither mock; a question about customer
C999 still calls the tools API with the session customer. The last test reads the logs and Tempo
and expects none of the raw values.

`make test-leak-live` runs the same checks against real vLLM. Publish the orchestrator and the
tools API first (`docker compose -f docker-compose.yml -f docker-compose.debug.yml up -d`). The
two checks that script a reply or switch a mock off are skipped. On the running vLLM stack this
returned `6 passed, 2 skipped`. Bring the real models back afterwards with
`docker compose -f docker-compose.yml up -d litellm` if a mock run had pointed LiteLLM away from
them.

## Clean up

```bash
make down
```

This stops the app, the mocks, vLLM and Langfuse. It does not delete volumes.

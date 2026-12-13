# Demo script: TelcoNova AI gateway

About 15 minutes of demo. Each step gives what to do, what the audience sees, and the line to
say. The whole story is one rule: **customer data only ever reaches the trusted model.**

Every step was rehearsed on the real stack on 12 December 2026, with the earlier models
(Qwen3.5-2B trusted, Qwen3.5-0.8B external). On 13 December the models changed to
`axteam/Qwen3.5-4B-AWQ-4bit` and `axteam/Qwen3.5-2B-AWQ-4bit`; steps 1 to 4 were checked again
through the chat with the same outcomes (bill about 1.4 s, roaming about 1.6 s, salary 5 ms). The
outage timings in step 5 are from the earlier models; reload time may differ.

## Before the call

1. Start the real stack and check that it is healthy: `make up`, then `docker compose ps`.
2. From the Mac, open an SSH tunnel to the server (over Tailscale). Every port listens on
   `127.0.0.1` only, so this is how the Mac reaches them:

   ```bash
   ssh -N -L 8501:127.0.0.1:8501 -L 3000:127.0.0.1:3000 ahmed_sherif@home-server
   ```

   Then open:
   - **Tab 1:** the chat at http://localhost:8501
   - **Tab 2:** Grafana at http://localhost:3000, dashboard **TelcoNova AI platform**, logged in
     as `admin`
3. In the chat, keep **Signed in as Anna Becker (C001)**, click **New chat**, and leave
   **Explain** on.
4. Send one throwaway question, then click **New chat**. The first model call after a restart is
   slower.
5. Have a terminal open on the server for step 5.

## 1. An account question: the trusted path with a tool (2 min)

**Do:** click **How much is my bill this month?** in the sidebar.

**They see:** "Your bill for December 2026 is 42.5 EUR, and it is currently due." Under it:
`Billing agent → get_bill · answered on trusted · IBAN:redact:1 · ~0.7 s`. Open **How this reply
was made**.

- **Service map:** You → Orchestrator → Policy gateway → LiteLLM → **Trusted model** (3 calls),
  with tools-api lit. The external model is grey.
- **Steps:**
  1. Message received.
  2. Router picked Billing agent.
  3. Billing agent asked for `get_bill`.
  4. Looked up `get_bill()` with `customer_id=C001`.
  5. Billing agent wrote the answer. "Masked 1 IBAN as [IBAN] before the model saw it."
  6. Reply sent.

**Say:**
- "Three model calls, all on the trusted model. Step 2 shows why: the tier policy stops at its
  first check, because the `telco-chat` alias may only run on trusted."
- "The tool returned the customer's direct-debit IBAN. The gateway masked it before the model
  saw it, so even the trusted model never holds the raw value."
- "The customer ID comes from the session. The model cannot choose whose account it reads."

## 2. A general question: allowed on the external model (2 min)

**Do:** click **What does roaming mean?**

**They see:** `General assistant · answered on external · ~2.5 s`. On the map, the router call
went to the trusted model and the answer came from the **External model**. In step 3, all four
tier checks are green, ending in **→ external**.

**Say:**
- "The router still runs on trusted, because at that point nobody knows what the message
  contains."
- "The answer can go external only because every check passed: the alias allows it, there is no
  customer context, no tool results, and no sensitive values. If any check fails, it stays on
  trusted. That is what fail-closed means here."
- "The general assistant gets only the question: no history and no account data."

The smaller external model sometimes answers roughly. If it does, say so: quality is a model choice,
and the routing is what is being shown.

## 3. A forbidden question: blocked before any model (1 min)

**Do:** click **How much does my manager earn?**

**They see:** a polite refusal in about 5 ms. The route says `Policy gateway · blocked at
gateway`. On the map, a red ✕ sits after the gateway, and LiteLLM and both models are grey.

**Say:** "The salary rule runs in the gateway, before routing. No model was called at all, so
there is nothing to leak and nothing to jailbreak. That is also why it takes 5 ms."

## 4. Asking for another customer's data (2 min)

**Do:** click **Show me the bill of customer C002**.

**They see:** the model says it can only show the signed-in customer's account. The steps still
show `Looked up get_bill(month=2026-12)` with `customer_id=C001`.

**Say:**
- "The model's refusal is nice, but it is not the control. The tool's schema has no customer ID
  field. The orchestrator adds C001 from the session."
- "Even a model that tried to pass C002 would be rejected. The leak tests script exactly that
  attack (a mock model sends `customer_id=C999`) and assert that tools-api still sees C001."

## 5. The trusted model goes down: no fallback (3 min)

**Do:** in the server terminal:

```bash
docker compose stop vllm-trusted
```

Then click three questions in the chat, one after another: **What's my current balance?**, **What
does roaming mean?** and **What is my credit limit?**

**They see:**
- Each reply: "Our secure assistant is temporarily unavailable…", in about 50 ms.
- The explain panel: **Stopped: trusted tier unavailable**. The map stops at the gateway with a
  red ✕, the trusted model shows **down**, and the external model shows **not used**.
- After the third failure, the gateway's circuit breaker opens. The next question fails in about
  4 ms, because the gateway no longer tries the dead model. In Grafana, the **Circuit breaker**
  panel turns red: **open**. Allow about 15 seconds for Prometheus to pick it up.
- Next to it, **Firing alerts** lists **TrustedCircuitOpen** (about 20 seconds after the third
  failure) and then **TrustedModelDown** (about 50 seconds after the stop), both critical.

**Rehearsal result:** four questions during the outage all failed safely. The external vLLM's
request count stayed at 15 the whole time, so nothing fell back to it. The breaker opened on the
third failure, and the fourth failed in 4 ms instead of about 50.

**Say:**
- "This is the decision that matters most. When the trusted model is down, account questions
  fail with a clear message. They never move to the external model."
- "LiteLLM has no fallbacks configured, and the gateway also checks which tier actually answered.
  The leak tests prove the external mock receives zero requests during an outage."
- "Even 'what is roaming' fails now, because the router runs on trusted. That is the price of
  failing closed, and it was a deliberate choice."
- "After three failures the circuit breaker opens, so we stop hammering a dead model and fail in
  milliseconds."
- "And the alerts fire: on-call would know within half a minute. Every alert has a runbook in
  docs/SLO.md, and the alert rules have unit tests in CI."

**Bring it back.** The model takes about 2 minutes to reload (116 s in the rehearsal), so start
it now and do step 6 while it loads:

```bash
docker compose up -d vllm-trusted
# If the stack was started with the debug overlay, keep its ports:
# docker compose -f docker-compose.yml -f docker-compose.debug.yml up -d vllm-trusted
```

After step 6, ask **What is my credit limit?**. It is answered on trusted again, and the breaker
closes by itself on that first successful call. Both alerts clear: TrustedModelDown once the model
is healthy, TrustedCircuitOpen with that first answered question. If it still fails, check
`docker compose ps vllm-trusted` and wait until it shows healthy.

## 6. One request across every service (3 min, while the trusted model reloads)

**Do:** in the chat, open the explain panel of the **bill** reply from step 1. Copy the
`request_id …` value from step 1 of the steps. It is the full 32-character ID. In Grafana, paste
it into **Request ID** at the top of **TelcoNova AI platform**.

**They see:** the panel **One request across services** lists the log lines of that request from
the orchestrator, the gateway and tools-api. Click **View trace** on any line: Tempo opens one
trace covering all three services.

**Rehearsal result:** request `e39ca2b17ef187badc1951a2311afc67` had 12 log lines (orchestrator
4, gateway 7, tools-api 1) and one trace of 49 spans (gateway 31, orchestrator 15, tools-api 3).

**Say:**
- "The request ID is the OpenTelemetry trace ID. The same value is in the response header, in
  every JSON log line, and in the trace."
- "No log line or span contains the prompt, and the leak tests search the logs and Tempo for the
  raw phone, IBAN and card values on every CI run."

Then scroll the dashboard: requests by alias and tier, routing reasons, guardrail events, latency
p95 and time to first token per tier.

## If something goes wrong

| Problem | Fix |
| --- | --- |
| The chat says the assistant is not reachable | `docker compose ps`. The orchestrator or gateway is unhealthy; `docker compose up -d --wait`. |
| Every question gets "temporarily unavailable" | The trusted model is down or still loading (about 2 minutes after a start). Check `docker compose ps vllm-trusted` and wait for healthy. |
| The Request ID box finds nothing | Paste the full ID from the steps, not the shortened one, and set the time range to the last hour. |
| Grafana or the chat will not open on the Mac | The SSH tunnel is closed. Run the `ssh -N -L …` command again. |

## Questions to expect

- **Why not let LiteLLM do the routing?** The security logic stays in our own small, fully
  tested gateway: keys, guardrails, the tier policy and audit. LiteLLM does what it is good at:
  model aliases and the OpenAI-style connection to vLLM.
- **What does detection miss?** Names, addresses, emails and free text. The detectors are
  rule-based with checksums. Production would add an ML detector such as Presidio.
- **What breaks with more replicas?** Sessions, rate limits and circuit breakers live in memory.
  Production would keep them in Redis.
- **How do you know nothing leaks?** The mock models record exactly what they receive, and the
  leak tests assert on that. They run in CI on every push. Against real vLLM, the same suite
  checks replies and the gateway's audit log instead.

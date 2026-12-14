# Service levels and alerts

What the platform promises, how that is measured, and what each alert means. The rules are in
[`infra/prometheus/rules/telconova.yml`](../infra/prometheus/rules/telconova.yml), with unit tests
in [`infra/prometheus/tests/alerts_test.yml`](../infra/prometheus/tests/alerts_test.yml)
(`make test-alerts`, also run in CI).

Everything is measured at the policy gateway, because every model call passes through it.

## Service level objectives

| SLI | How it is measured | Objective |
| --- | --- | --- |
| **Availability** | Share of gateway calls that did not fail: `llm_requests_total` with status `ok` or `blocked`, over all calls | **99 %** over 30 days |
| **Latency** | p95 of one model call, per tier: `llm_latency_seconds` | **under 4 s** for each tier |
| Time to first token | p95 per tier: `llm_ttft_seconds` | Tracked on the dashboard, not alerted |

**What counts as good.** A blocked salary question is a correct answer: the policy did its job.
A 503 because the trusted model is down is a failure and spends error budget, even though failing
closed is the intended behaviour. That keeps the trade-off visible: the platform gives up
availability, never safety. Rate-limited requests (429) are refused before the counter, so they
do not count either way.

**Why 4 s.** The load test on the demo host
([loadtest/README.md](../loadtest/README.md)) measured a p95 of 1.5 s (general) and 2.2 s
(customer) at 8 requests a second, the host's comfortable rate. At 12 requests a second, customer
calls queued to an 8.4 s p95. 4 s leaves room for longer real answers and catches that kind of
saturation.
4 s is also a bucket edge of the histogram, so the estimate is accurate there.

**Error budget.** 99 % leaves 1 % of calls that may fail in 30 days. The burn-rate alerts below
fire when that budget is being used up much faster than it should be. They follow the
multi-window method from the Google SRE workbook, so a short blip does not page, but a real
outage does within minutes.

### Invariants: these are not targets, they must hold always

| Invariant | How it is checked |
| --- | --- |
| No customer request is answered by the external model | Leak tests and the k6 load test on every CI run. At runtime, the gateway checks which tier LiteLLM actually used (UpstreamTierMismatch). |
| No raw phone, IBAN or card number reaches a model, a log or a trace | Leak tests on every CI run |

## Alerts

| Alert | Severity | Fires when | For |
| --- | --- | --- | --- |
| [TrustedModelDown](#trustedmodeldown) | critical | The trusted vLLM fails its health check | 30 s |
| [TrustedCircuitOpen](#trustedcircuitopen) | critical | The gateway's trusted-tier circuit breaker is open | 10 s |
| [UpstreamTierMismatch](#upstreamtiermismatch) | critical | LiteLLM served a different tier than the gateway chose | at once |
| [ErrorBudgetFastBurn](#errorbudgetfastburn) | critical | Over 14.4 % of calls failed, in both the last 5 minutes and the last hour | 1 min |
| [ErrorBudgetSlowBurn](#errorbudgetslowburn) | warning | Over 6 % of calls failed, in both the last 30 minutes and the last 6 hours | 15 min |
| [LLMLatencyP95High](#llmlatencyp95high) | warning | p95 of one tier's calls is above 4 s | 5 min |
| [ExternalCircuitOpen](#externalcircuitopen) | warning | The external-tier circuit breaker is open | 10 s |
| [ServiceDown](#servicedown) | warning | Any other service fails its health check | 1 min |
| [GuardrailBlockSpike](#guardrailblockspike) | warning | More than 10 requests blocked by guardrails in 5 minutes | at once |
| [TrafficStopped](#trafficstopped) | info | No requests for 15 minutes after traffic in the last 2 hours | 5 min |

**Where to see them:**

- The **Firing alerts** panel on the **TelcoNova AI platform** dashboard, next to the circuit
  breaker.
- Grafana → **Alerting → Alert rules**, which lists the Prometheus rules with their state.
- Prometheus's own page at `/alerts` (port 9090 with the debug overlay).

### Tracing an alert to the requests behind it

An alert is built from counts, so it carries no request ID. On the **TelcoNova AI platform**
dashboard:

1. **When:** the **Alert history** panel shows when each alert fired, coloured by severity. The
   same periods are shaded on every time-series panel (switch **Alerts firing** at the top of the
   dashboard turns the shading off).
2. **Which requests:** set the time range to that period. **Warnings and errors** lists every
   warning or error from any service, such as `upstream failure` or `circuit opened`.
3. **One request:** open a line and click **View trace** under Links. Tempo shows that request
   across the services it passed through. Or paste its request ID into **Request ID** at the top.

For history beyond the dashboard, query `ALERTS{alertstate="firing"}` in Grafana's Explore.

**Not sent anywhere.** The demo has no Alertmanager, so alerts are shown, not delivered.
Production would add Alertmanager with routes per severity: critical to on-call, warning to a
team channel, info to the dashboard only.

## Runbooks

### TrustedModelDown

The trusted vLLM server is not answering `/health`. Every customer question gets a polite 503,
by design: nothing falls back to the external model. General questions fail too, because the
router runs on the trusted model.

- Check: `docker compose ps vllm-trusted` and `docker compose logs --tail 50 vllm-trusted`.
- Common causes: the container stopped, GPU memory exhausted, or the model is still loading
  (about 2 minutes after a start, during which this alert is expected).
- Fix: `docker compose up -d vllm-trusted` and wait for healthy.

### TrustedCircuitOpen

The gateway saw 3 trusted-tier failures in a row and now fails customer questions at once,
without calling the model. It usually fires together with TrustedModelDown, or under overload
when calls pass the 30 s upstream timeout.

- Check: TrustedModelDown, and the vLLM queue on the **TelcoNova models** dashboard.
- The breaker tries the model again on the first request after 15 s. It only closes when a
  request succeeds, so after a recovery this alert keeps firing until the next question arrives.
  Send one to clear it.

### UpstreamTierMismatch

LiteLLM reported that a different tier served the call than the one the gateway asked for. The
gateway rejected the reply with a 502, so nothing leaked, but the configuration is wrong.

- Check: `model_info.id` in `infra/litellm/config.yaml` must equal the tier, and `upstream` in
  `infra/model_garden.yaml` must name the matching model group.
- Treat it as a security incident until explained.

### ErrorBudgetFastBurn

Calls are failing at more than 14 times the rate the 99 % objective allows. At that pace, a
month's budget is gone in about two days.

- Check: **Requests per second by status** on the main dashboard shows which status is failing.
  `trusted_tier_unavailable` points to the trusted model; `external_tier_unavailable` to the
  external one; `upstream_rejected` to bad requests reaching LiteLLM.

### ErrorBudgetSlowBurn

A steady error rate of over 6 % for hours: not an outage, but the budget will run out within the
month. Look for a recurring failure, such as one question type that always times out.

### LLMLatencyP95High

One tier's calls are slow. On the demo host, the usual cause is load: each vLLM server runs at
most eight requests at a time (`--max-num-seqs=8`), so above about 8 requests a second they
queue.

- Check: **vLLM running and waiting requests** on the main dashboard. A growing waiting count
  means saturation.
- Fix: reduce load, or give the model more room (see the capacity notes in
  [loadtest/README.md](../loadtest/README.md)).

### ExternalCircuitOpen

The external model is failing. General questions get the polite error. Customer questions are
not affected, because they never use the external model. Nothing falls back the other way
either: general questions are not moved to trusted when external fails.

- Check: `docker compose ps vllm-external` and its logs.

### ServiceDown

A service other than the trusted model fails its health check. The **TelcoNova health**
dashboard shows which one, and since when.

- Check: `docker compose ps` and `docker compose logs --tail 50 <service>`.

### GuardrailBlockSpike

More than 10 requests in 5 minutes were blocked, almost always salary questions. Either someone
is probing the assistant, or a legitimate phrasing is being caught by the keyword rule.

- Check: the **Audit events** log panel shows the rule that matched (never the message text).

### TrafficStopped

The gateway had traffic, then nothing for 15 minutes. On a live service that means something in
front of the gateway stopped sending: the UI, the orchestrator, or the network. On the demo
stack it simply means nobody is chatting, and it clears with the next question.

## Trying the alerts on the demo stack

Demo step 5 ([DEMO.md](DEMO.md)) stops the trusted model. Rehearsed on 12 December 2026:

| Time after stopping the model | What happened |
| --- | --- |
| 1 s | Three customer questions got 503s in about 50 ms each; the breaker opened |
| 21 s | TrustedCircuitOpen firing (critical), TrustedModelDown pending |
| 52 s | TrustedModelDown firing (critical) |
| Restart + 117 s | The model was healthy again; TrustedModelDown cleared |
| Next question | Answered on trusted, the breaker closed, TrustedCircuitOpen cleared |

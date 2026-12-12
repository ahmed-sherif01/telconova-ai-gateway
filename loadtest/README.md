# Load test (k6)

[`chat.js`](chat.js) sends traffic straight to the policy gateway's OpenAI-style endpoint and checks
every response, not only its timing. Half of the requests are streamed.

| Kind | Share in `MIX=mixed` | What is sent | What must come back |
| --- | --- | --- | --- |
| General | 50 % | A general telecom question on `telco-general` | 200, tier `external`, reason `general_no_sensitive_data` |
| Customer | 40 % | One of three cases: account data with an IBAN and a phone number on `telco-chat`; a phone number in a question on `telco-general`; a customer-context header on `telco-general` | 200, tier `trusted`, with the expected reason, and the IBAN and phone reported as redacted |
| Blocked | 10 % | A salary question | 200 refusal with the block rule in the guardrail header, no tier, no model call |

On every response it also checks that the raw IBAN and phone number never come back, and that a
stream ends with `[DONE]`.

**A customer request answered on the external tier is a routing violation.** The run fails if
there is even one, at any load. It also fails if more than 1 % of checks or requests fail, and,
when `P95_MS` is set, if the p95 latency is above it.

## Run it

The stack must be up (`make up` or `make up-mock`). The Makefile reads `CI_TESTS_API_KEY` from
`.env` and runs the pinned `grafana/k6` image, so k6 need not be installed.

```bash
make load-test PROFILE=smoke                        # 1 request/s for 30 s
make load-test                                      # ramp to 1.5/s, hold 2 min, ramp down
make load-test RATE=4 DURATION=5m MIX=customer      # customer traffic only
```

| Setting | Default | Meaning |
| --- | --- | --- |
| `PROFILE` | `load` | `smoke`, or `load`: 30 s ramp to `RATE`, hold for `DURATION`, 15 s ramp down |
| `MIX` | `mixed` | `mixed`, `general` or `customer` |
| `RATE` | `1.5` | Requests per second to hold in the `load` profile |
| `DURATION` | `2m` | How long to hold `RATE` |
| `MAX_TOKENS` | `64` | Completion cap per request |
| `P95_MS` | unset | Fail the run if the p95 latency is above this |
| `GATEWAY_URL` | `http://127.0.0.1:8080` | Gateway to test |

The output is a short table: request count and rate, failures (with rate-limited and
trusted-unavailable counts), checks passed, routing violations, latency per kind, and time to
first token per tier. The full k6 data goes to `load-test-results/summary.json` (gitignored).

**Time to first token** comes from the gateway's own `llm_ttft_seconds` histogram, read from
`/metrics` before and after the run. k6 cannot time the first chunk of a stream itself. The values
are interpolated within histogram buckets, as Prometheus's `histogram_quantile` does, so they are
approximate. The same traffic shows up live on the Grafana dashboard.

### The gateway's rate limit

The gateway allows each client 120 requests a minute (`RATE_LIMIT_PER_MINUTE`), and the load test
uses one client. The default 1.5/s (90 a minute) stays under it. Above about 2/s the gateway
returns 429s, which count as failures and are reported separately in the summary. To measure the
models' capacity instead, recreate only the gateway with a higher limit, then put it back:

```bash
RATE_LIMIT_PER_MINUTE=100000 docker compose up -d --no-deps --wait gateway
make load-test RATE=4 DURATION=1m
docker compose up -d --no-deps --wait gateway       # back to the value in .env
```

## Results on the demo host

Real vLLM on one RTX 3060 (12 GB): Qwen3.5-2B trusted and Qwen3.5-0.8B external, both started with
`--max-num-seqs=2 --enforce-eager` so that the two models fit on the card. `MIX=mixed`,
`MAX_TOKENS=64`, 12 December 2026. Latency is for successful requests.

| Held rate | Requests | Failed | Routing violations | General p50 / p95 | Customer p50 / p95 | TTFT trusted p50 / p95 | TTFT external p50 / p95 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1.5/s | 123 | 0 % | 0 | 0.8 / 0.9 s | 0.9 / 1.1 s | 0.18 / 0.38 s | 0.18 / 0.24 s |
| 4/s (limit lifted) | 318 | 0 % | 0 | 0.9 / 1.3 s | 5.9 / 11.2 s | 5.6 / 14.2 s | 0.22 / 0.79 s |
| 8/s (limit lifted) | 536 | 6.7 % (all 503) | 0 | 13.5 / 25.2 s | 23.1 / 35.1 s | 18.7 / 32 s | 10.8 / 29.4 s |

Blocked questions took 1 to 7 ms at every rate: they never reach a model.

What this shows:

- **The demo host handles about 1.5 requests a second comfortably.** The trusted model is the
  bottleneck: with only two sequences at a time, customer questions start to queue at 4/s while
  general questions are still fast.
- **At 8/s both models queue,** because they share one GPU. Trusted calls then pass the gateway's
  30 s upstream timeout, the circuit breaker opens, and customers get the polite 503 instead of
  a fallback.
- **Overload never broke the routing rule.** Across all three runs, no customer request was
  answered on the external tier.
- On a bigger GPU or a separate card per model, raise `--max-num-seqs` and drop `--enforce-eager`.
  Those two settings, not the gateway, set this ceiling.

CI runs the smoke profile against the mock models on every push, with `P95_MS=2000`.

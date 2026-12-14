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

Real vLLM on one RTX 3060 (12 GB): `axteam/Qwen3.5-4B-AWQ-4bit` trusted and
`axteam/Qwen3.5-2B-AWQ-4bit` external, 4-bit AWQ, text only, fp8 KV cache, thinking off, 10k
context each, both at **`--max-num-seqs=8`** with `--enforce-eager`. `MIX=mixed`,
`MAX_TOKENS=64`, 14 December 2026. Latency is for successful requests.

| Held rate | Requests | Failed | Routing violations | General p50 / p95 | Customer p50 / p95 | TTFT trusted p50 / p95 | TTFT external p50 / p95 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1.5/s | 123 | 0 % | 0 | 1.1 / 1.2 s | 1.4 / 1.7 s | 0.37 / 0.49 s | 0.35 / 0.49 s |
| 4/s (limit lifted) | 330 | 0 % | 0 | 1.2 / 1.4 s | 1.7 / 1.9 s | 0.39 / 0.68 s | 0.36 / 0.49 s |
| 8/s (limit lifted) | 654 | 0 % | 0 | 1.3 / 1.5 s | 2.0 / 2.2 s | 0.42 / 0.91 s | 0.38 / 0.49 s |
| 12/s (limit lifted) | 948 | 0 % | 0 | 2.1 / 3.4 s | 3.9 / 8.4 s | 3.1 / 7.5 s | 1.1 / 3.1 s |

Blocked questions took 1 to 6 ms at every rate: they never reach a model.

What this shows:

- **The demo host handles about 8 requests a second comfortably**, with every p95 under the
  4 s SLO and no failures. At 12/s customer questions start to queue on the trusted model
  (p95 8.4 s), still without a failure.
- **Concurrency was the bottleneck, not the GPU.** Raising `--max-num-seqs` from 2 to 8 moved the
  comfortable rate from about 1.5 to about 8 requests a second, roughly 5 times more, with the
  same models and memory split. The fp8 KV cache holds 40,000 tokens on the trusted server
  (4 full 10k-token requests) and 100,000 on the external one; real requests are far shorter,
  so 8 at a time fit, and vLLM queues a request rather than fail if the cache runs short.
- **Overload never broke the routing rule.** No customer request was answered on the external
  tier in any run, before or after the change.
- **Next levers:** drop `--enforce-eager` (CUDA graphs) on a bigger GPU, or give each tier its own.

### Before raising concurrency: `--max-num-seqs=2`

Same models and settings, 14 December 2026. Each server took two requests at a time, so both tiers
queued from about 4/s and the breaker opened at 8/s:

| Held rate | Requests | Failed | Routing violations | General p50 / p95 | Customer p50 / p95 |
| --- | --- | --- | --- | --- | --- |
| 1.5/s | 123 | 0 % | 0 | 1.1 / 1.1 s | 1.4 / 1.6 s |
| 4/s | 316 | 0 % | 0 | 3.3 / 8.4 s | 4.0 / 8.5 s |
| 8/s | 478 | 5.4 % (all 503) | 0 | 20.3 / 41.1 s | 19.2 / 40.3 s |

### Previous models, for comparison

Qwen3.5-2B trusted and Qwen3.5-0.8B external (unquantized, 4k external context), 12 December 2026:

| Held rate | Requests | Failed | Routing violations | General p50 / p95 | Customer p50 / p95 |
| --- | --- | --- | --- | --- | --- |
| 1.5/s | 123 | 0 % | 0 | 0.8 / 0.9 s | 0.9 / 1.1 s |
| 4/s | 318 | 0 % | 0 | 0.9 / 1.3 s | 5.9 / 11.2 s |
| 8/s | 536 | 6.7 % (all 503) | 0 | 13.5 / 25.2 s | 23.1 / 35.1 s |

CI runs the smoke profile against the mock models on every push, with `P95_MS=2000`.

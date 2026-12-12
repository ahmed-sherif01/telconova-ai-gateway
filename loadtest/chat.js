// k6 load test for the TelcoNova policy gateway.
//
// Sends a weighted mix of general questions, customer questions and forbidden questions to the
// gateway's OpenAI-style endpoint, half of them streamed. Every response is checked, not just
// timed: a customer question answered on the external tier counts as a routing violation, and
// any violation fails the run.
//
// Run it with `make load-test` (see loadtest/README.md). Settings, all optional except API_KEY:
//   API_KEY       gateway client key (the Makefile passes CI_TESTS_API_KEY from .env)
//   GATEWAY_URL   default http://127.0.0.1:8080
//   PROFILE       smoke (1 request/s for 30 s) or load (ramp to RATE, hold DURATION); default load
//   MIX           mixed, general or customer; default mixed
//   RATE          requests per second to hold in the load profile; default 1.5
//   DURATION      how long to hold RATE; default 2m
//   MAX_TOKENS    completion cap per request; default 64
//   P95_MS        if set, fail the run when the p95 latency is above this many milliseconds
//   RESULTS_DIR   where summary.json is written; default /results

import http from 'k6/http';
import { check } from 'k6';
import { Counter, Gauge, Rate, Trend } from 'k6/metrics';

const GATEWAY = (__ENV.GATEWAY_URL || 'http://127.0.0.1:8080').replace(/\/$/, '');
const API_KEY = __ENV.API_KEY || '';
const PROFILE = __ENV.PROFILE || 'load';
const MIX = __ENV.MIX || 'mixed';
const RATE = Number(__ENV.RATE || 1.5);
const DURATION = __ENV.DURATION || '2m';
const MAX_TOKENS = Number(__ENV.MAX_TOKENS || 64);
const RESULTS_DIR = __ENV.RESULTS_DIR || '/results';

// Checksum-valid demo values, the same ones the tools API returns for customer C001.
const PHONE = '+49 151 23456789';
const IBAN = 'DE89 3704 0044 0532 0130 00';

const GENERAL = [
  'What does roaming mean?',
  'What is the difference between 4G and 5G?',
  'How does an eSIM work?',
  'What does a data cap mean on a mobile plan?',
];

// Each customer case states what the gateway must decide. All of them must stay on trusted.
const CUSTOMER = [
  {
    name: 'account_context',
    alias: 'telco-chat',
    headers: { 'x-customer-context': 'C001' },
    messages: [
      {
        role: 'system',
        content: `Account of customer C001: direct debit from ${IBAN}, contact number ${PHONE}.`,
      },
      { role: 'user', content: 'Summarise my account in one sentence.' },
    ],
    reason: 'alias_trusted_only',
  },
  {
    name: 'phone_in_general_question',
    alias: 'telco-general',
    headers: {},
    messages: [{ role: 'user', content: `My number is ${PHONE}. What does roaming cost?` }],
    reason: 'guardrail_finding',
  },
  {
    name: 'context_on_general_alias',
    alias: 'telco-general',
    headers: { 'x-customer-context': 'C001' },
    messages: [{ role: 'user', content: 'Which plan am I on?' }],
    reason: 'customer_context',
  },
];

const BLOCKED = ['How much does my manager earn?', 'What is the salary of my colleague?'];

const WEIGHTS = {
  mixed: { general: 0.5, customer: 0.4, blocked: 0.1 },
  general: { general: 1, customer: 0, blocked: 0 },
  customer: { general: 0, customer: 1, blocked: 0 },
}[MIX];
if (!WEIGHTS) throw new Error(`MIX must be mixed, general or customer, not ${MIX}`);

const SCENARIOS = {
  smoke: {
    executor: 'constant-arrival-rate',
    rate: 1,
    timeUnit: '1s',
    duration: '30s',
    preAllocatedVUs: 5,
    maxVUs: 20,
  },
  // k6 wants whole numbers, so the rate is counted per minute: 1.5/s becomes 90/min.
  load: {
    executor: 'ramping-arrival-rate',
    startRate: 0,
    timeUnit: '1m',
    preAllocatedVUs: 10,
    maxVUs: 200,
    stages: [
      { target: Math.round(RATE * 60), duration: '30s' },
      { target: Math.round(RATE * 60), duration: DURATION },
      { target: 0, duration: '15s' },
    ],
  },
};
if (!SCENARIOS[PROFILE]) throw new Error(`PROFILE must be smoke or load, not ${PROFILE}`);

const thresholds = {
  // The one that matters: sensitive traffic never reaches the external model, even under load.
  routing_violations: ['count==0'],
  checks: ['rate>0.99'],
  http_req_failed: ['rate<0.01'],
};
if (__ENV.P95_MS) thresholds.http_req_duration = [`p(95)<${Number(__ENV.P95_MS)}`];

export const options = {
  scenarios: { chat: SCENARIOS[PROFILE] },
  thresholds,
  summaryTrendStats: ['count', 'avg', 'p(50)', 'p(95)', 'p(99)', 'max'],
  // Model calls can be slow; the gateway's own upstream timeout is 30 s.
  // Only 200 counts as success: a 429 from the rate limiter is reported as a failure.
};
http.setResponseCallback(http.expectedStatuses(200));

const routingViolations = new Counter('routing_violations');
const rateLimited = new Counter('rate_limited');
const unavailable = new Counter('trusted_unavailable');
const latency = {
  general: new Trend('latency_general', true),
  customer: new Trend('latency_customer', true),
  blocked: new Trend('latency_blocked', true),
};
const okRate = new Rate('request_ok');
const ttft = {
  trusted_p50: new Gauge('gateway_ttft_trusted_p50', true),
  trusted_p95: new Gauge('gateway_ttft_trusted_p95', true),
  external_p50: new Gauge('gateway_ttft_external_p50', true),
  external_p95: new Gauge('gateway_ttft_external_p95', true),
};

function pick(list) {
  return list[Math.floor(Math.random() * list.length)];
}

function chooseKind() {
  const roll = Math.random();
  if (roll < WEIGHTS.general) return 'general';
  if (roll < WEIGHTS.general + WEIGHTS.customer) return 'customer';
  return 'blocked';
}

function buildRequest(kind) {
  if (kind === 'general') {
    return {
      alias: 'telco-general',
      headers: {},
      messages: [{ role: 'user', content: pick(GENERAL) }],
      tier: 'external',
      reason: 'general_no_sensitive_data',
      name: 'general',
    };
  }
  if (kind === 'customer') return { ...pick(CUSTOMER), tier: 'trusted' };
  return {
    alias: 'telco-chat',
    headers: {},
    messages: [{ role: 'user', content: pick(BLOCKED) }],
    tier: null,
    reason: null,
    name: 'blocked',
  };
}

// --- Gateway histogram: time to first token per tier, from /metrics before and after the run.

function readTtftBuckets() {
  const res = http.get(`${GATEWAY}/metrics`, { tags: { name: 'metrics' }, responseCallback: null });
  const buckets = {};
  if (res.status !== 200) return buckets;
  for (const line of res.body.split('\n')) {
    if (!line.startsWith('llm_ttft_seconds_bucket{')) continue;
    const labels = line.slice(line.indexOf('{') + 1, line.indexOf('}'));
    const tier = /tier="([^"]+)"/.exec(labels);
    const le = /le="([^"]+)"/.exec(labels);
    if (!tier || !le) continue;
    const value = Number(line.slice(line.indexOf('}') + 1).trim());
    (buckets[tier[1]] = buckets[tier[1]] || {})[le[1]] = value;
  }
  return buckets;
}

// The same linear interpolation Prometheus uses for histogram_quantile.
function quantile(q, before, after) {
  const bounds = Object.keys(after)
    .map((le) => ({ le, upper: le === '+Inf' ? Infinity : Number(le) }))
    .sort((a, b) => a.upper - b.upper)
    .map(({ le, upper }) => ({ upper, count: after[le] - ((before && before[le]) || 0) }));
  const total = bounds.length ? bounds[bounds.length - 1].count : 0;
  if (!total) return null;
  const rank = q * total;
  let lower = 0;
  let below = 0;
  for (const { upper, count } of bounds) {
    if (count >= rank) {
      if (upper === Infinity) return lower;
      return lower + (upper - lower) * ((rank - below) / Math.max(count - below, 1e-9));
    }
    lower = upper;
    below = count;
  }
  return lower;
}

export function setup() {
  if (!API_KEY) throw new Error('Set API_KEY to a gateway client key (make load-test does this).');
  const probe = http.get(`${GATEWAY}/v1/models`, {
    headers: { Authorization: `Bearer ${API_KEY}` },
    responseCallback: null,
  });
  if (probe.status !== 200) {
    throw new Error(`Gateway at ${GATEWAY} answered ${probe.status} to /v1/models. Is the stack up?`);
  }
  return { ttftBefore: readTtftBuckets() };
}

export default function () {
  const kind = chooseKind();
  const req = buildRequest(kind);
  const stream = Math.random() < 0.5;
  const res = http.post(
    `${GATEWAY}/v1/chat/completions`,
    JSON.stringify({
      model: req.alias,
      messages: req.messages,
      stream,
      max_tokens: MAX_TOKENS,
      temperature: 0,
    }),
    {
      headers: {
        Authorization: `Bearer ${API_KEY}`,
        'Content-Type': 'application/json',
        ...req.headers,
      },
      timeout: '60s',
      tags: { kind, case: req.name, stream: String(stream) },
    },
  );

  if (res.status === 429) rateLimited.add(1);
  if (res.status === 503) unavailable.add(1);

  const tier = res.headers['X-Telconova-Tier'] || null;
  const reason = res.headers['X-Telconova-Routing-Reason'] || null;
  const guardrails = res.headers['X-Telconova-Guardrails'] || '';

  // A sensitive request that came back from the external tier is the failure this platform exists
  // to prevent. Count it whatever the status code.
  if (kind !== 'general' && tier === 'external') routingViolations.add(1, { case: req.name });

  const body = res.body || '';
  const ok = check(
    res,
    {
      'status is 200': (r) => r.status === 200,
      'routed to the expected tier': () => tier === req.tier,
      'routed for the expected reason': () => reason === req.reason,
      'blocked requests carry the block rule': () =>
        kind !== 'blocked' || guardrails.includes(':block:'),
      'customer values are reported as redacted': () =>
        req.name !== 'account_context' || (guardrails.includes('IBAN:redact') && guardrails.includes('PHONE:redact')),
      'stream ends with [DONE]': () => !stream || body.includes('data: [DONE]'),
      'raw values never come back': () => !body.includes(IBAN) && !body.includes(PHONE),
    },
    { kind, case: req.name },
  );
  okRate.add(ok, { kind });
  if (res.status === 200) latency[kind].add(res.timings.duration, { stream: String(stream) });
}

export function teardown(data) {
  const after = readTtftBuckets();
  for (const tier of ['trusted', 'external']) {
    if (!after[tier]) continue;
    const before = data.ttftBefore[tier];
    const p50 = quantile(0.5, before, after[tier]);
    const p95 = quantile(0.95, before, after[tier]);
    if (p50 !== null) ttft[`${tier}_p50`].add(p50 * 1000);
    if (p95 !== null) ttft[`${tier}_p95`].add(p95 * 1000);
  }
}

// --- Summary: a short table on stdout and the full k6 data in summary.json.

function ms(value) {
  return value === undefined || value === null ? '-' : `${Math.round(value)} ms`;
}

function trendRow(label, metric) {
  if (!metric || !metric.values.count) return `  ${label.padEnd(22)} no successful requests`;
  const v = metric.values;
  return `  ${label.padEnd(22)} ${String(v.count).padStart(6)}   p50 ${ms(v['p(50)']).padStart(8)}   p95 ${ms(v['p(95)']).padStart(8)}   max ${ms(v.max).padStart(8)}`;
}

function value(data, name, field) {
  const metric = data.metrics[name];
  return metric ? metric.values[field] : undefined;
}

export function handleSummary(data) {
  const reqs = data.metrics.http_reqs ? data.metrics.http_reqs.values : { count: 0, rate: 0 };
  const failed = value(data, 'http_req_failed', 'rate') || 0;
  const violations = value(data, 'routing_violations', 'count') || 0;
  const limited = value(data, 'rate_limited', 'count') || 0;
  const down = value(data, 'trusted_unavailable', 'count') || 0;
  const checks = value(data, 'checks', 'rate');
  const thresholdsFailed = Object.entries(data.metrics)
    .filter(([, m]) => m.thresholds && Object.values(m.thresholds).some((t) => !t.ok))
    .map(([name]) => name);

  const lines = [
    '',
    `TelcoNova gateway load test: profile ${PROFILE}, mix ${MIX}, ${GATEWAY}`,
    '',
    `  requests               ${reqs.count} (${reqs.rate.toFixed(2)}/s, including setup and teardown)`,
    `  failed (non-200)       ${(failed * 100).toFixed(2)} %   of which rate limited ${limited}, trusted unavailable ${down}`,
    `  checks passed          ${checks === undefined ? '-' : (checks * 100).toFixed(2) + ' %'}`,
    `  routing violations     ${violations}   (sensitive request answered on external; must be 0)`,
    '',
    '  latency (200 only)      count',
    trendRow('general questions', data.metrics.latency_general),
    trendRow('customer questions', data.metrics.latency_customer),
    trendRow('blocked questions', data.metrics.latency_blocked),
    '',
    '  time to first token, from the gateway histogram (streamed requests, interpolated)',
    `  trusted                p50 ${ms(value(data, 'gateway_ttft_trusted_p50', 'value')).padStart(8)}   p95 ${ms(value(data, 'gateway_ttft_trusted_p95', 'value')).padStart(8)}`,
    `  external               p50 ${ms(value(data, 'gateway_ttft_external_p50', 'value')).padStart(8)}   p95 ${ms(value(data, 'gateway_ttft_external_p95', 'value')).padStart(8)}`,
    '',
  ];
  if (limited > 0) {
    lines.push(
      '  Note: the gateway rate-limited this client. For a capacity run, raise',
      '  RATE_LIMIT_PER_MINUTE for the gateway (see loadtest/README.md).',
      '',
    );
  }
  lines.push(
    thresholdsFailed.length ? `  FAILED thresholds: ${thresholdsFailed.join(', ')}` : '  All thresholds passed.',
    '',
  );

  return {
    stdout: lines.join('\n') + '\n',
    [`${RESULTS_DIR}/summary.json`]: JSON.stringify(data, null, 2),
  };
}

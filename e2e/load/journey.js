// k6 soak of the sandbox verification journey (G12.2). One iteration is one
// applicant: create a session through the customer API, then walk the four
// journey steps the way e2e/lib/session.ts `advance` does, then read the
// result. Sandbox sessions short-circuit on the test key, so no uploads: this
// measures the API, the state machine and the store under load, not Gemini.
//
//   RATE      HTTP requests per second, sustained (default 100). One journey
//             is six requests, so 100 rps is ~17 applicants a second — 1,000
//             verifications a minute, sustained, which is the soak the issue
//             asked for; read it as requests because that is what the API,
//             the limiter and the alert thresholds are all denominated in.
//   DURATION  how long (default 10m)
//   API_URL   the API under test — never production (the workflow refuses it)
//
// The per-key limiter allows 10 rps sustained, so setup() mints enough test
// keys for the rate and iterations rotate through them: the soak is one
// tenant's traffic shape at N tenants' key count, which is what production
// looks like. Keys come from POST /d/keys with the local-mode dev customer,
// so the target must be a quick-mode (VERITAS_LOCAL=1) API or a staging API
// whose dashboard auth accepts DEV_CUSTOMER.
//
// Thresholds are the latency budget in docs/pipeline.html, verbatim: S5
// skeleton (extract) p95 < 5 s, S8 processing (face) p95 < 6 s, and the
// journey-latency alert line, p95 < 8 s over everything. Error rate < 0.1%.

import http from "k6/http";
import { check, fail } from "k6";
import exec from "k6/execution";

const API = (__ENV.API_URL || "http://localhost:8001").replace(/\/+$/, "");
const RATE = Number(__ENV.RATE || 100);
const DURATION = __ENV.DURATION || "10m";
const REQUESTS_PER_JOURNEY = 6;
const JOURNEYS_PER_S = Math.max(1, Math.round(RATE / REQUESTS_PER_JOURNEY));
const DEV_CUSTOMER = __ENV.DEV_CUSTOMER || "cus_local";
const SEED_KEY = __ENV.TEST_KEY || "vk_test_localdevlocaldevlocal000";
const PER_KEY_RPS = 8; // under the limiter's 10/s sustained, with headroom
const V1_CALLS_PER_JOURNEY = 2; // create + result; the /j steps are token-scoped, not key-scoped

export const options = {
  scenarios: {
    journeys: {
      executor: "constant-arrival-rate",
      rate: JOURNEYS_PER_S,
      timeUnit: "1s",
      duration: DURATION,
      // Hard cap, on purpose: an API that cannot keep up must show as dropped
      // iterations (a failed threshold below), not as k6 piling a thousand
      // VUs onto a shared box until something else dies. Ten seconds of
      // journeys in flight is already a badly overloaded target.
      preAllocatedVUs: JOURNEYS_PER_S * 2,
      maxVUs: JOURNEYS_PER_S * 10,
    },
  },
  thresholds: {
    dropped_iterations: ["count<1"],
    http_req_failed: ["rate<0.001"],
    // Per step too, so a failure names its request in the summary instead of
    // hiding in one aggregate — the first soak's 3.7% was 429s on create.
    "http_req_failed{step:create}": ["rate<0.001"],
    "http_req_failed{step:consent}": ["rate<0.001"],
    "http_req_failed{step:extract}": ["rate<0.001"],
    "http_req_failed{step:confirm}": ["rate<0.001"],
    "http_req_failed{step:face}": ["rate<0.001"],
    "http_req_failed{step:result}": ["rate<0.001"],
    "http_req_duration{step:extract}": ["p(95)<5000"],
    "http_req_duration{step:face}": ["p(95)<6000"],
    http_req_duration: ["p(95)<8000"],
    checks: ["rate>0.999"],
  },
  summaryTrendStats: ["avg", "p(50)", "p(95)", "p(99)", "max"],
};

const json = { "Content-Type": "application/json" };

export function setup() {
  if (/tuiber\.com|\.run\.app|prod/i.test(API) && __ENV.I_KNOW_THIS_IS_NOT_PRODUCTION !== "1") {
    fail(`refusing to soak ${API}: looks like a real environment`);
  }
  const auth = { ...json, Authorization: `Bearer ${SEED_KEY}` };
  const levels = http.get(`${API}/v1/levels`, { headers: auth }).json();
  const level = levels.data && levels.data[0] ? levels.data[0].id : null;
  if (!level) fail(`no level for the seed key at ${API}`);

  const keys = [SEED_KEY];
  const wanted = Math.ceil((JOURNEYS_PER_S * V1_CALLS_PER_JOURNEY) / PER_KEY_RPS);
  for (let i = keys.length; i < wanted; i++) {
    const r = http.post(`${API}/d/keys`, JSON.stringify({ live: false }), {
      headers: { ...json, "X-Dev-Customer": DEV_CUSTOMER },
    });
    if (r.status !== 201) fail(`could not mint key ${i}: ${r.status} ${r.body}`);
    keys.push(r.json("key"));
  }
  return { keys, level };
}

export default function (data) {
  const key = data.keys[exec.scenario.iterationInTest % data.keys.length];
  const auth = { ...json, Authorization: `Bearer ${key}` };
  const reference = `load-${exec.scenario.iterationInTest}`;

  const created = http.post(`${API}/v1/sessions`, JSON.stringify({ level: data.level, reference }), {
    headers: auth,
    tags: { step: "create" },
  });
  if (!check(created, { "session created": (r) => r.status === 201 })) return;
  const session = created.json();
  const token = String(session.url).split("/s/").pop();

  for (const step of ["consent", "extract", "confirm", "face"]) {
    const r = http.post(`${API}/j/${step}`, JSON.stringify({ token }), { headers: json, tags: { step } });
    if (!check(r, { [`${step} 2xx`]: (res) => res.status >= 200 && res.status < 300 })) return;
  }

  const result = http.get(`${API}/v1/sessions/${session.id}/result`, { headers: auth, tags: { step: "result" } });
  check(result, {
    "result terminal": (r) => r.status === 200 && ["approved", "review", "declined"].includes(r.json("status")),
  });
}

export function handleSummary(data) {
  const m = data.metrics;
  const p95 = (name) => (m[name] && m[name].values ? Math.round(m[name].values["p(95)"]) : "n/a");
  const lines = [
    `target ${API}  rate ${RATE} req/s (${JOURNEYS_PER_S} journeys/s)  duration ${DURATION}`,
    `journeys ${m.iterations ? m.iterations.values.count : 0}  http requests ${m.http_reqs ? m.http_reqs.values.count : 0}  dropped ${m.dropped_iterations ? m.dropped_iterations.values.count : 0}`,
    `error rate ${m.http_req_failed ? (m.http_req_failed.values.rate * 100).toFixed(3) : "n/a"}%  (budget < 0.1%)  by step: ` +
      ["create", "consent", "extract", "confirm", "face", "result"]
        .map((st) => `${st} ${m[`http_req_failed{step:${st}}`] ? (m[`http_req_failed{step:${st}}`].values.rate * 100).toFixed(2) : "?"}%`)
        .join("  "),
    `p95 extract ${p95("http_req_duration{step:extract}")} ms (budget 5000)  face ${p95("http_req_duration{step:face}")} ms (budget 6000)  all ${p95("http_req_duration")} ms (alert 8000)`,
    `thresholds ${Object.entries(data.metrics).some(([, v]) => v.thresholds && Object.values(v.thresholds).some((t) => !t.ok)) ? "FAILED" : "passed"}`,
  ];
  return {
    stdout: lines.join("\n") + "\n",
    "artifacts/load-summary.json": JSON.stringify(data, null, 1),
    "artifacts/load-summary.txt": lines.join("\n") + "\n",
  };
}

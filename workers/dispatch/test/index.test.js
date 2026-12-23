// Offline tests: `fetch` is always a stub, so nothing here touches GitHub or Cloudflare.
// Run with `node --test workers/dispatch/test/` (Node's built-in runner; no dependencies).

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

import worker, { DispatchError, SCHEDULES, dispatch, workflowFor } from "../src/index.js";

const here = dirname(fileURLToPath(import.meta.url));
const repoRoot = join(here, "..", "..", "..");
const read = (relative) => readFileSync(join(repoRoot, relative), "utf8");

// Deliberately not token-shaped, so secret scanners do not mistake it for a real credential.
const TOKEN = "FAKE-TEST-SECRET-not-a-real-token-7f3a";
const ENV = { GITHUB_TOKEN: TOKEN, GITHUB_REPO: "ZeeJaz/ParkWatch", GITHUB_REF: "main" };
const NO_WAIT = async () => {};

/** A fetch stub that replays `steps` in order (a Response-like object or an Error to throw). */
function stub(...steps) {
  const calls = [];
  const fetchImpl = async (url, init) => {
    calls.push({ url, init });
    const step = steps[Math.min(calls.length - 1, steps.length - 1)];
    if (step instanceof Error) throw step;
    return step;
  };
  return { fetchImpl, calls };
}

const reply = (status, body = {}) => ({ status, json: async () => body });

/** Capture console output for the duration of `fn`. */
async function captureConsole(fn) {
  const lines = [];
  const originals = {};
  for (const name of ["log", "info", "warn", "error", "debug"]) {
    originals[name] = console[name];
    console[name] = (...args) => lines.push(args.map(String).join(" "));
  }
  try {
    await fn();
  } finally {
    Object.assign(console, originals);
  }
  return lines;
}

// 1. cron string -> workflow file ----------------------------------------------------------
test("each cron string maps to its workflow file", () => {
  assert.equal(workflowFor("7,22,37,52 * * * *"), "collect.yml");
  assert.equal(workflowFor("17 8 * * *"), "health.yml");
  assert.equal(workflowFor("47 5 * * *"), "schedules.yml");
});

// 2. the three places that hold the schedule agree -------------------------------------------
test("wrangler.toml, the workflows and the handler all use the same cron strings", () => {
  const toml = read("workers/dispatch/wrangler.toml");
  const crons = toml.match(/^crons\s*=\s*\[(.*)\]/m);
  assert.ok(crons, "crons = [...] line not found in wrangler.toml");
  const inToml = [...crons[1].matchAll(/"([^"]+)"/g)].map((m) => m[1]).sort();

  const cronIn = (file) => {
    const m = read(`.github/workflows/${file}`).match(/^\s*-\s*cron:\s*"([^"]+)"/m);
    assert.ok(m, `no cron line found in ${file}`);
    return m[1];
  };
  const fromWorkflows = {
    "collect.yml": cronIn("collect.yml"),
    "health.yml": cronIn("health.yml"),
    "schedules.yml": cronIn("schedules.yml"),
  };

  assert.deepEqual(inToml, Object.keys(SCHEDULES).sort(), "wrangler.toml and SCHEDULES differ");
  for (const [cron, file] of Object.entries(SCHEDULES)) {
    assert.equal(fromWorkflows[file], cron, `${file} cron differs from the Worker's`);
  }
});

test("the Worker has no public URL and the secret is not in wrangler.toml", () => {
  const toml = read("workers/dispatch/wrangler.toml");
  assert.match(toml, /^workers_dev\s*=\s*false/m);
  assert.doesNotMatch(toml, /GITHUB_TOKEN\s*=|github_pat_|ghp_/);
});

// 3. exact request ---------------------------------------------------------------------------
test("sends the exact dispatch request GitHub expects", async () => {
  const { fetchImpl, calls } = stub(reply(204));
  await dispatch("collect.yml", ENV, { fetchImpl, sleep: NO_WAIT });
  assert.equal(calls.length, 1);
  const { url, init } = calls[0];
  assert.equal(
    url,
    "https://api.github.com/repos/ZeeJaz/ParkWatch/actions/workflows/collect.yml/dispatches",
  );
  assert.equal(init.method, "POST");
  assert.equal(init.headers.Authorization, `Bearer ${TOKEN}`);
  assert.equal(init.headers.Accept, "application/vnd.github+json");
  assert.equal(init.headers["X-GitHub-Api-Version"], "2022-11-28");
  assert.match(init.headers["User-Agent"], /^ParkWatch-dispatch-worker\//);
  assert.deepEqual(JSON.parse(init.body), { ref: "main" });
});

test("sends no inputs, so Collect keeps ignore_window=false and honours operating windows", async () => {
  const { fetchImpl, calls } = stub(reply(204));
  await dispatch("collect.yml", ENV, { fetchImpl, sleep: NO_WAIT });
  assert.equal("inputs" in JSON.parse(calls[0].init.body), false);
});

// 4. success statuses ----------------------------------------------------------------------
for (const status of [200, 204]) {
  test(`HTTP ${status} is success`, async () => {
    const { fetchImpl, calls } = stub(reply(status));
    const result = await dispatch("health.yml", ENV, { fetchImpl, sleep: NO_WAIT });
    assert.deepEqual(result, { workflow: "health.yml", status, attempts: 1 });
    assert.equal(calls.length, 1);
  });
}

// 5. 4xx: fail at once, never retry ------------------------------------------------------------
for (const status of [401, 403, 404, 422]) {
  test(`HTTP ${status} throws after exactly one request`, async () => {
    const { fetchImpl, calls } = stub(reply(status, { message: "Resource not accessible" }));
    await assert.rejects(
      dispatch("collect.yml", ENV, { fetchImpl, sleep: NO_WAIT }),
      (error) => {
        assert.ok(error instanceof DispatchError);
        assert.match(error.message, new RegExp(`HTTP ${status}`));
        assert.match(error.message, /Resource not accessible/);
        return true;
      },
    );
    assert.equal(calls.length, 1);
  });
}

// 6. 5xx and network errors: one retry -------------------------------------------------------
test("HTTP 500 retries once, then throws (exactly two requests)", async () => {
  const waits = [];
  const { fetchImpl, calls } = stub(reply(500), reply(502));
  await assert.rejects(
    dispatch("collect.yml", ENV, { fetchImpl, sleep: async (ms) => waits.push(ms) }),
    /failed after 2 attempts, HTTP 502/,
  );
  assert.equal(calls.length, 2);
  assert.equal(waits.length, 1, "waits once between the two attempts, not after the last");
});

test("a network error retries once, then throws (exactly two requests)", async () => {
  const { fetchImpl, calls } = stub(new TypeError("fetch failed"));
  await assert.rejects(
    dispatch("collect.yml", ENV, { fetchImpl, sleep: NO_WAIT }),
    /failed after 2 attempts, network error: fetch failed/,
  );
  assert.equal(calls.length, 2);
});

test("a 500 followed by a 204 succeeds on the second attempt", async () => {
  const { fetchImpl, calls } = stub(reply(500), reply(204));
  const result = await dispatch("collect.yml", ENV, { fetchImpl, sleep: NO_WAIT });
  assert.equal(result.attempts, 2);
  assert.equal(calls.length, 2);
});

test("a network error followed by a 204 succeeds on the second attempt", async () => {
  const { fetchImpl, calls } = stub(new Error("timeout"), reply(204));
  const result = await dispatch("collect.yml", ENV, { fetchImpl, sleep: NO_WAIT });
  assert.equal(result.attempts, 2);
  assert.equal(calls.length, 2);
});

test("a 5xx followed by a 4xx stops at the 4xx", async () => {
  const { fetchImpl, calls } = stub(reply(503), reply(401, { message: "Bad credentials" }));
  await assert.rejects(dispatch("collect.yml", ENV, { fetchImpl, sleep: NO_WAIT }), /HTTP 401/);
  assert.equal(calls.length, 2);
});

// 7. refuse to run in a bad state ---------------------------------------------------------------
test("an unknown cron string throws and makes no request", async () => {
  const { fetchImpl, calls } = stub(reply(204));
  const previous = globalThis.fetch;
  globalThis.fetch = fetchImpl;
  try {
    await assert.rejects(
      worker.scheduled({ cron: "* * * * *" }, ENV, {}),
      /no workflow is mapped to cron "\* \* \* \* \*"/,
    );
  } finally {
    globalThis.fetch = previous;
  }
  assert.equal(calls.length, 0);
});

test("workflowFor does not guess for a near-miss cron string", () => {
  assert.throws(() => workflowFor("7,22,37,52 6-22 * * *"), DispatchError); // the old schedule
  assert.throws(() => workflowFor(""), DispatchError);
  assert.throws(() => workflowFor(undefined), DispatchError);
});

for (const missing of [undefined, "", null]) {
  test(`a missing token (${JSON.stringify(missing)}) throws and makes no request`, async () => {
    const { fetchImpl, calls } = stub(reply(204));
    await assert.rejects(
      dispatch("collect.yml", { ...ENV, GITHUB_TOKEN: missing }, { fetchImpl, sleep: NO_WAIT }),
      /GITHUB_TOKEN secret is not set/,
    );
    assert.equal(calls.length, 0);
  });
}

test("missing repo or ref throws and makes no request", async () => {
  for (const env of [{ ...ENV, GITHUB_REPO: "" }, { ...ENV, GITHUB_REF: undefined }]) {
    const { fetchImpl, calls } = stub(reply(204));
    await assert.rejects(dispatch("collect.yml", env, { fetchImpl, sleep: NO_WAIT }), /must be set/);
    assert.equal(calls.length, 0);
  }
});

// 8. the token never leaks ------------------------------------------------------------------------
test("the token never appears in an error, even when GitHub echoes it back", async () => {
  const cases = [
    reply(401, { message: `Bad credentials for ${TOKEN}` }),
    reply(500, { message: `Server error ${TOKEN}` }),
  ];
  for (const response of cases) {
    const { fetchImpl } = stub(response);
    await assert.rejects(dispatch("collect.yml", ENV, { fetchImpl, sleep: NO_WAIT }), (error) => {
      assert.ok(!error.message.includes(TOKEN), `token leaked in: ${error.message}`);
      assert.match(error.message, /\[redacted\]/);
      return true;
    });
  }
});

test("the token never appears in a network error message", async () => {
  const { fetchImpl } = stub(new Error(`connect failed using ${TOKEN}`));
  await assert.rejects(dispatch("collect.yml", ENV, { fetchImpl, sleep: NO_WAIT }), (error) => {
    assert.ok(!error.message.includes(TOKEN));
    return true;
  });
});

test("the token never appears in console output on success or failure", async () => {
  const previous = globalThis.fetch;
  try {
    for (const response of [reply(204), reply(401, { message: TOKEN })]) {
      globalThis.fetch = stub(response).fetchImpl;
      const lines = await captureConsole(async () => {
        await worker.scheduled({ cron: "17 8 * * *" }, ENV, {}).catch(() => {});
      });
      assert.ok(lines.length > 0 || response.status !== 204, "success should log one line");
      assert.ok(lines.every((line) => !line.includes(TOKEN)), `token leaked: ${lines}`);
    }
  } finally {
    globalThis.fetch = previous;
  }
});

test("an oversized GitHub error message is truncated", async () => {
  const { fetchImpl } = stub(reply(422, { message: "x".repeat(5000) }));
  await assert.rejects(dispatch("collect.yml", ENV, { fetchImpl, sleep: NO_WAIT }), (error) => {
    assert.ok(error.message.length < 500);
    return true;
  });
});

test("an unparseable error body still produces a clear error", async () => {
  const broken = { status: 502, json: async () => { throw new SyntaxError("not json"); } };
  const { fetchImpl } = stub(broken, broken);
  await assert.rejects(
    dispatch("collect.yml", ENV, { fetchImpl, sleep: NO_WAIT }),
    /failed after 2 attempts, HTTP 502$/,
  );
});

// end to end through the handler ---------------------------------------------------------------
test("scheduled() dispatches the workflow for its cron", async () => {
  const { fetchImpl, calls } = stub(reply(204));
  const previous = globalThis.fetch;
  globalThis.fetch = fetchImpl;
  try {
    await captureConsole(() => worker.scheduled({ cron: "17 8 * * *" }, ENV, {}));
  } finally {
    globalThis.fetch = previous;
  }
  assert.equal(calls.length, 1);
  assert.match(calls[0].url, /\/workflows\/health\.yml\/dispatches$/);
});

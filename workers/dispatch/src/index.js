/**
 * ParkWatch dispatch trigger (ADR-007).
 *
 * GitHub's own cron fires our workflows only about 1-3% of the time, so this Cloudflare Worker
 * runs on Cloudflare Cron Triggers and asks GitHub to start each workflow through the
 * `workflow_dispatch` API instead. It does nothing else: it reads no data, writes no data, and
 * has no public URL (workers_dev = false in wrangler.toml).
 *
 * Environment:
 *   GITHUB_TOKEN  secret. Fine-grained token for this one repo, Actions: read and write.
 *   GITHUB_REPO   "owner/name", e.g. "ZeeJaz/ParkWatch".
 *   GITHUB_REF    branch to run on, "main".
 *
 * Failures throw, so they show as failed invocations in Cloudflare's cron events. Error text
 * carries the HTTP status and GitHub's message, and never the token.
 */

/** Cron expression (as in wrangler.toml) -> workflow file to dispatch. */
export const SCHEDULES = Object.freeze({
  "7,22,37,52 6-22 * * *": "collect.yml",
  "17 7 * * *": "health.yml",
  "47 5 * * *": "schedules.yml",
});

export const USER_AGENT = "ParkWatch-dispatch-worker/1.0 (+https://github.com/ZeeJaz/ParkWatch)";
export const RETRY_DELAY_MS = 2000;
const MAX_MESSAGE_CHARS = 300;

export class DispatchError extends Error {}

export function workflowFor(cron) {
  const file = SCHEDULES[cron];
  if (!file) {
    throw new DispatchError(`no workflow is mapped to cron "${cron}"; nothing dispatched`);
  }
  return file;
}

function scrub(text, token) {
  const short = String(text).slice(0, MAX_MESSAGE_CHARS);
  return token ? short.split(token).join("[redacted]") : short;
}

async function githubMessage(response, token) {
  try {
    const body = await response.json();
    return scrub(body && body.message ? body.message : "", token);
  } catch {
    return "";
  }
}

/**
 * Ask GitHub to start `workflow` on `env.GITHUB_REF`. One retry on 5xx or a network error;
 * none on 4xx, because a bad token or a wrong workflow will not fix itself.
 */
export async function dispatch(workflow, env, { fetchImpl = fetch, sleep } = {}) {
  const token = env.GITHUB_TOKEN;
  if (!token) {
    throw new DispatchError("GITHUB_TOKEN secret is not set; nothing dispatched");
  }
  if (!env.GITHUB_REPO || !env.GITHUB_REF) {
    throw new DispatchError("GITHUB_REPO and GITHUB_REF must be set; nothing dispatched");
  }
  const wait = sleep ?? ((ms) => new Promise((resolve) => setTimeout(resolve, ms)));
  const url = `https://api.github.com/repos/${env.GITHUB_REPO}/actions/workflows/${workflow}/dispatches`;
  const request = {
    method: "POST",
    headers: {
      Authorization: `Bearer ${token}`,
      Accept: "application/vnd.github+json",
      "X-GitHub-Api-Version": "2022-11-28",
      "Content-Type": "application/json",
      "User-Agent": USER_AGENT,
    },
    body: JSON.stringify({ ref: env.GITHUB_REF }),
  };

  let lastProblem = "";
  for (let attempt = 1; attempt <= 2; attempt++) {
    let response;
    try {
      response = await fetchImpl(url, request);
    } catch (error) {
      lastProblem = `network error: ${scrub(error && error.message, token)}`;
      if (attempt === 1) {
        await wait(RETRY_DELAY_MS);
        continue;
      }
      break;
    }
    if (response.status >= 200 && response.status < 300) {
      return { workflow, status: response.status, attempts: attempt };
    }
    const message = await githubMessage(response, token);
    lastProblem = `HTTP ${response.status}${message ? `: ${message}` : ""}`;
    if (response.status < 500) {
      throw new DispatchError(`dispatch of ${workflow} rejected, ${lastProblem}`);
    }
    if (attempt === 1) {
      await wait(RETRY_DELAY_MS);
    }
  }
  throw new DispatchError(`dispatch of ${workflow} failed after 2 attempts, ${lastProblem}`);
}

export default {
  async scheduled(event, env, ctx) {
    const workflow = workflowFor(event.cron);
    const result = await dispatch(workflow, env);
    console.log(`dispatched ${result.workflow} (HTTP ${result.status}, attempts ${result.attempts})`);
  },
};

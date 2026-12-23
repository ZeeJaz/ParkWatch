# ADR-007: Start the workflows from a Cloudflare Worker

- **Status:** Proposed. Becomes Accepted when you merge the PR, and takes effect only when you deploy the Worker (`docs/worker-setup.md`).
- **Date:** 2026-12-23

## Context

GitHub's own cron has not been running our workflows. Measured on 2026-12-22 and 23:

| Workflow | Schedule | Due | Fired by GitHub's scheduler |
|---|---|---|---|
| Schedule probe (a throwaway no-op workflow) | every 5 min | about 228 since the re-enable at about 15:00 UTC | 3 (about 1%) |
| Collect | 68 a day | about 57 since the first cron was merged | 2 (about 3%) |
| Health | 07:17 UTC daily | 1 (23 Dec) | 0 |

The runs that did fire were close to their due time, so GitHub is dropping them, not delaying them. GitHub Status showed no incident. Repository, Actions settings, branch protection, commit author identity (rewritten in the repo's history) and the workflow YAML were checked and ruled out as causes. Manual runs (`workflow_dispatch`) start within seconds. GitHub's docs say scheduled runs can be delayed or dropped under load but give no rates. The underlying cause is unknown.

At this rate K6 completeness would be a few percent, so every park-day would be excluded. Gate 1's seven clean days couldn't pass, the 98% uptime goal would be out of reach, and the health alert, which is itself a scheduled workflow, can't be trusted.

## Decision

Add a small Cloudflare Worker, `workers/dispatch/`, with Cron Triggers on the same schedules, that calls GitHub's `workflow_dispatch` API to start `collect.yml` and `health.yml`.

- Collect and Health are **unchanged**. Only what starts them changes. Both already accepted manual starts.
- Schedules, identical to the workflows' own cron lines: `7,22,37,52 6-22 * * *` (68 runs a day) and `17 7 * * *` (once a day). A test checks that `wrangler.toml`, the Worker's handler and the two workflow files agree, so they can't drift unnoticed.
- No `inputs` are sent, so Collect keeps `ignore_window` false and still honours each park's operating window.
- **No public URL** (`workers_dev = false`). The Worker only runs on its cron triggers.
- **Deployed with Wrangler via `npx`**, with nothing added to the repo's dependencies. Cron schedule and settings are checked in as `wrangler.toml`.
- **Failures throw**, so they show as failed invocations in Cloudflare's cron events. A 4xx is not retried. A 5xx or network error is retried once after 2 seconds.

## The token

A GitHub **fine-grained** personal access token, limited to `ZeeJaz/ParkWatch` with **Actions: Read and write**, stored only as a Cloudflare Worker secret. It is never in the repo, in `wrangler.toml`, in logs, or in this chat. Tests check it can't appear in an error or in console output, even if GitHub echoes it back.

- **Blast radius:** it can start and cancel workflow runs in this one repo. It can't read code, secrets or data.
- **Expiry:** fine-grained tokens expire. When this one does, the Worker's calls return 401 and stop. Owner action: set a calendar reminder at creation, and re-run `wrangler secret put GITHUB_TOKEN` with a new token.
- **Not yet verified:** that "Actions: write" is the exact permission the dispatch endpoint needs. It is my understanding from outside this session, and GitHub's REST documentation page I fetched did not say. The first deployed run confirms it, and a 403 or 404 would show it in the cron events.

## Alternatives considered

- **Wait for GitHub to fix it.** No cause is known, no incident is open, and every day without data is lost data.
- **Report it to GitHub Support.** Worth doing in parallel, but no timescale.
- **A dead-man's-switch heartbeat service** (a third-party service that emails when pings stop) to detect a dead Worker. Declined for now: it adds another service, and I haven't checked any provider's current free terms.
- **A Worker that opens a GitHub issue after repeated failures.** Declined: needs a wider token (Issues: write), and can't alert if the token itself is the failure.

## Cost

Checked against Cloudflare's published pages on 2026-12-23. Expected **£0 a month**.

- Free plan: 100,000 requests a day, 10 ms CPU per invocation, 5 cron triggers per account, 50 subrequests per invocation.
- This Worker: 2 cron triggers, about 69 invocations a day (68 + 1), each making one GitHub API call. That is about 0.07% of the daily request limit.
- **Unmeasured:** the CPU time of one invocation against the 10 ms free limit. Time spent waiting for the network isn't normally counted as CPU, so I expect it to fit, but I haven't run it. If it doesn't fit, the paid plan is $5 a month (about £4), and that is the owner's call.
- GitHub side: workflow minutes are free on a public repository (ADR-001). I found nothing about the dispatch call itself costing anything.

## Consequences and risks

- **Overlap with the GitHub cron.** The cron lines stay in both workflows as a backup, so on the rare slot where both fire there are two runs. `concurrency: collect` queues them, and storage overwrites by slot, so no data is duplicated. The cost is one extra round of source requests in that slot (34 requests across 17 parks). At GitHub's observed 1-3% fire rate that is at most a handful of slots a day.
- **A dead Worker can be silent.** The daily Health issue is the safety net, but Health is also started by this Worker. If the Worker and GitHub's cron both fail, no issue appears. For the first week, look at the Actions tab.
- **Cloudflare's reliability is unmeasured.** Cloudflare's docs say cron changes can take up to 15 minutes to propagate (invocations can be missed meanwhile) and that scheduled Workers run on "underutilized machines". I expect much better than GitHub's 1-3%, but that is an expectation, and the trial below is the test.
- **A new moving part.** One more product to maintain, and a token to rotate.

## Trial and retirement criteria

1. After deployment, count Collect runs from the Actions tab or API. **Target:** at least 97% of the 68 expected dispatches a day (66 or more), and a Health run at about 07:17 UTC each morning, for **7 consecutive days**. That is also what Gate 1 needs.
2. Compare with the GitHub cron's own `schedule` runs of Collect and Health over the same days. Those runs are the measure of GitHub's fire rate now that the probe is gone.
3. If the target is met, propose a separate PR to remove the GitHub cron lines from `collect.yml` and `health.yml`. That PR needs your approval, because CLAUDE.md puts `collect.yml` under an approval rule. The temporary `schedule-probe.yml` was deleted on 2026-12-23, once it had answered its question (GitHub's scheduler fires about 1% of a 5-minute schedule).
4. If the target isn't met, the next options are the paid Workers plan (if the cause is CPU or invocation limits), a different external scheduler, or a different host for the collector. That would need a new ADR.

## Not in this change

M1.5 (schedules), M1.7 (keep-alive), Gate 1, and any change to `collect.yml`, `collect.py` or the polling frequency. The cron lines in the workflows are untouched.

# ADR-005: Collect workflow design (M1.4)

- **Status:** Accepted on 2026-12-22, with Option A for cron coverage. The workflow was merged in PR #4 with the 07-22 schedule; the 06-22 schedule takes effect when the `m1-cron-0600` PR is merged.
- **Date:** 2026-12-22

## What the workflow does

`.github/workflows/collect.yml` runs `ops-index collect` on cron `7,22,37,52 6-22 * * *` (UTC), which is 68 runs a day. PLAN §3 had 64 (hours 07-22); the extra hour is decided below. It can also be started by hand (`workflow_dispatch`) with an `ignore_window` option. It has `timeout-minutes: 5`, `concurrency: collect` with `cancel-in-progress: false`, `permissions: contents: read`, and the five secrets passed only to the collect step.

Polling frequency and park coverage are **not** reduced: the 15-minute cadence is the PLAN's, the window is one hour longer, and all 17 parks stay in scope.

## Decisions

1. **Per-park operating window.** A park is polled only when the poll slot falls in 08:00-23:00 in the park's own timezone (PLAN §7 M1.4 default, when no schedule is known). Parks outside their window are skipped and reported as "outside window", not as failures. The decision uses the 15-minute slot and `zoneinfo`, so daylight-saving changes come from the tz database. Tests cover both 2027 UK changeovers (28 March and 31 October). M1.5 will replace the default with opening hours +/- 1 hour where ThemeParks.wiki publishes them.
2. **Overlap handling.** `concurrency: collect` with `cancel-in-progress: false`. A run waits for the one in progress instead of cancelling it mid-write. GitHub keeps only the newest waiting run, so a backlog can't build up. With a 5-minute job limit this is only a concern if runs are badly delayed.
3. **Two guards against a dead source.** A failing request costs about 54s (4 attempts, 10s timeout, 2+4+8s backoff). With 17 parks, one dead source would take over 15 minutes, the 5-minute job limit would kill the run mid-way, and later parks would go unpolled with no summary printed. So:
   - **Circuit breaker:** after 3 parks in a row where a source is unreachable (timeouts, connection errors, 429/5xx after retries), that source is skipped for the rest of that run only. It is tried again from the first park of the next run. A permanent 4xx on one park (404, 403) and parse errors don't count, because they're about that park.
   - **Run deadline:** 200 seconds. After that, remaining requests are recorded as failures and the summary is still printed.
   Neither guard reduces collection in normal operation. A healthy run takes about 70 seconds (34 requests plus one-second gaps, measured on 2026-12-22).
4. **Actions pinned to commit SHAs** (`actions/checkout` v4, `astral-sh/setup-uv` v5), because this job holds the R2 write credentials and the repo is public. `persist-credentials: false` on checkout. `permissions: contents: read`. The existing `ci.yml` still uses version tags; it holds no secrets.
5. **Install:** `uv sync --locked --no-dev`, so a run can't pick up a dependency that isn't in `uv.lock`.

## Cron coverage for Central Europe in summer (decided)

PLAN §3 notes the problem and doesn't resolve it. The cron starts at 07:07 UTC. In summer (CEST, UTC+2) that is 09:07 local, so the parks in France, Germany, the Netherlands, Spain, Sweden and Italy would have had **no polls from 08:00 to 09:00 local** while inside the default window. I checked this with the real window code: 4 of 60 in-window slots a day were lost for those 11 parks, and none for the 6 UK parks, in either season. (An earlier draft of this ADR said 13 and 4; the config has 11 and 6.) (Winter is fine.) It matters once M1.5's opening-hours windows start earlier than 08:00, and for K2, which already excludes the first 30 minutes of the window.

**Option A (recommended):** start the cron one hour earlier, `7,22,37,52 6-22`. This adds 4 runs a day (68 total, ~6% more). In winter the 06:xx UTC runs find every park outside its window and exit after setup, doing no polling. Public repo Actions minutes are free, so the cost is nothing. This *increases* polling and needs your approval only because CLAUDE.md puts `collect.yml` under an approval rule.
**Option B:** leave it, and accept the 08:00-09:00 local summer gap for 13 parks. K6 completeness will then count those slots as expected-but-missing, which would push some park-days toward the 90% exclusion line unless the expected-slot rule is made schedule-aware first.

**Decision (2026-12-22): Option A.** The cron is now `7,22,37,52 6-22 * * *`. A test reads the schedule from `collect.yml` and checks that every in-window slot is covered for all 7 timezones in `config/parks.yaml`, in winter, summer and on both 2027 changeover days.

## Not yet verified

- The workflow has not run on GitHub. `actionlint` was not run: the one-off install of an external tool was blocked by the session's permission check, and I didn't work around it. The YAML parses, the cron and limits were read back from the file, and the same command was run locally.
- GitHub's scheduled-run delay and skip rate are unmeasured. M1 Gate 1 measures them over seven days (PLAN §9).
- Billed minutes per run are unmeasured, but standard runners are free in a public repo (ADR-001).

## Update (2026-12-23, M1.8 step 1): parallel sources, longer limits

To make room for the global park list (ADR-009), the collector now polls the two sources in parallel, one thread each. Each source has its own pacing clock, so every host still gets one request at a time, at least 1 second apart. The job limit is now `timeout-minutes: 10` and the run deadline 480 seconds, replacing the 5 minutes and 200 seconds above. The circuit breaker and deadline now apply per source. Measured live on the same 17 parks: 34 s sequentially, 16-17 s in parallel.

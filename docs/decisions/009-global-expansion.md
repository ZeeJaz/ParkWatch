# ADR-009: Global expansion of collection

- **Status:** Accepted on 2026-12-23 (scope and approach). Delivered in four PRs: step 1 (throughput, PR #14), step 2 (window, cron, health, PR #15), step 3 (parks) and step 4 (PLAN rewrite).
- **Date:** 2026-12-23

## Decision

Grow from 17 European parks to about 69 worldwide:

- every Disney and Universal theme park,
- every Six Flags and Cedar Fair theme park,
- Dollywood, Silver Dollar City, Knoebels, Hersheypark, Busch Gardens and SeaWorld.

This is for **collection first**, because history can't be backfilled. ThemeParks.wiki's free history covers 30 days. How and when the new parks are *published* is decided later, at the methodology gates.

Owner's decisions:

- **Theme parks only.** Water parks are not in scope (backlog).
- **Holiday World goes to the backlog.** Neither source lists it.
- **The PLAN.md scope and roadmap are rewritten (step 4),** and the 2-4 hours a week cap is dropped.
- **Polling window: default 08:00-23:00 local OR published hours +/- 1h** (below).

## Step 1: throughput (merged in PR #14)

The two sources are polled in parallel, one thread each, with a pacing clock per source. Every host still gets one request at a time, at least 1 s apart. The breaker and deadline apply per source. The job limit is 10 minutes and the deadline 480 s. Measured on the 17 parks: 34 s sequentially, 16-17 s in parallel. `queue_times_id` is optional for parks only ThemeParks.wiki lists. Those parks are reported as "not covered" for Queue-Times, not as failures.

## Step 2: window, 24-hour cron, global health check

### Effective window

A slot is polled if it is inside 08:00-23:00 local **or** inside the park's published OPERATING hours +/- 1 hour (`schedule.effective_window`).

- **It can never be narrower than the old default.** A missing, stale or unreadable schedule falls back to exactly the old behaviour, and a test checks every slot of a day for this.
- **It reaches further where a park publishes late or early hours.** For example, Disneyland Paris on New Year's Eve (open until 01:00) is polled until 02:00 local. A park opening at 07:00 is polled from 06:00.
- **Only OPERATING counts.** EXTRA_HOURS (Disney "Extra Magic Hours", hotel-guest hours) is ignored, as in ADR-008.
- **Which schedule:** the one stored for the slot's UTC date, or the newest of the 3 days before it (`schedule_store.schedules_for`). The collector and the health check both use this rule, so "expected" and "polled" can't disagree. A test checks they agree on New Year's Eve.
- **Slots after midnight belong to the next local day.** DLP's 00:07-01:52 slots on 1 January count toward 1 January, not 31 December, because K6 is measured per local day.

The collector reads the schedules once per run, with one list call per date and one small read per park. Errors are counted in the run summary and never reduce polling.

### 24-hour cron

Collect now runs at `7,22,37,52 * * * *` (96 runs a day, from 68). Parks span UTC-8 to UTC+10, and late openings run past midnight, so no fixed set of UTC hours would cover every local window. A run where no park is inside its window polls nothing and exits. The Worker's trigger changes with it (`wrangler.toml` and `SCHEDULES`). The drift test checks that `collect.yml`, `wrangler.toml` and the Worker agree.

**You must redeploy the Worker** (`npx wrangler deploy` in `workers/dispatch/`) after merging, or the 24-hour schedule and the new Health time won't take effect.

### Global health check

- **The day checked is per park:** each park's most recent local day that has fully ended (`health.last_complete_day`). Before, it was "yesterday, UTC" for everyone, which only worked because every European day ends before midnight UTC.
- **Health moves from 07:17 to 08:17 UTC.** I checked every planned timezone on the 2027 changeover dates. At 07:17 UTC on 14 March (US clocks change) it is still 23:17 in Los Angeles, so that day hasn't ended. 08:17 is the earliest hour that works everywhere.
- **The report gains a Day column.** The issue title keeps one date (the latest local day checked), so the de-duplication of issues still works.
- **Tests cover:** Tokyo, Brisbane (no DST), Mexico City (no DST since 2022), Auckland, Los Angeles and New York, on the US (14 March, 7 November 2027) and southern-hemisphere (Sydney, 4 April, 3 October 2027) changeovers, plus a Los Angeles local day that spans two UTC dates.

## What this costs

- **Collect runs:** 96 a day, up from 68. Actions minutes are free on a public repository (ADR-001).
- **Worker invocations:** about 98 a day. That's 0.1% of the free plan's 100,000. CPU is about 0.7 ms each (measured 2026-12-23).
- **Source requests:** unchanged for a given set of parks, except for late or early hours a park publishes. Step 3's new parks are the real increase (Risks below).

## Risks

- **Queue-Times volume rises about 4×** once step 3 adds the new parks: still one request per park per run, but they haven't replied to ADR-003's questions. Send a short follow-up mentioning the larger scope. If they ask for less, the parks ThemeParks.wiki covers can rely on it alone.
- **Run time at peak with about 62 parks** is estimated at 125-130 s, against a 480 s deadline. It's measured in step 3.
- **Published hours change on the day.** A park extending its hours after the 05:47 UTC schedule fetch isn't covered beyond the default window that day. It's acceptable, and visible in the raw data.

## Step 3: the park list (70 parks)

`config/parks.yaml` now holds **70 parks**: the 17 European parks (keys and IDs unchanged, so data already collected keeps its paths) and 53 new ones.

| Region | Parks | Operators |
|---|---|---|
| North America | 45 | Disney (6), Universal (4), Six Flags (16), Six Flags/Cedar Fair (11), United Parks (5: Busch Gardens x2, SeaWorld x3), Herschend (2), Hersheypark, Knoebels |
| Asia | 7 | Disney (4: Tokyo x2, Shanghai, Hong Kong), Universal (3: Japan, Beijing, Singapore) |
| Middle East | 1 | Six Flags Qiddiya City |
| Europe | 17 | unchanged |

### How the list was built

- **A hand-reviewed match table**, not name matching. Names differ too much between sources: "Disney Magic Kingdom" vs "Magic Kingdom Park", and "Great America" is California's Great America on ThemeParks.wiki. Each park's Queue-Times ID and ThemeParks.wiki name were picked by hand from the live lists, then checked by script. Every Queue-Times ID exists, every ThemeParks.wiki name matched exactly one park, and every entity is of type `PARK`.
- **Timezone and coordinates come from ThemeParks.wiki** (`/v1/entity/{id}`). Queue-Times disagrees in four cases: SeaWorld San Antonio (`America/Denver`, should be `America/Chicago`), Six Flags Mexico (`America/Toronto`, should be `America/Mexico_City`), Michigan's Adventure (`America/New_York`, ThemeParks.wiki says `America/Detroit`, which has the same rules) and Efteling (`Europe/Berlin`, should be `Europe/Amsterdam`). Tests check each one.
- **Coordinates for the 17 European parks** also switched to ThemeParks.wiki's, which are within 1.3 km of the old Queue-Times values. **Epic Universe**'s Queue-Times longitude is +81.45 (the Indian Ocean). ThemeParks.wiki's -81.45 is Orlando. A test checks this.
- **Two parks are on ThemeParks.wiki only:** Universal Studios Singapore and Six Flags America. They get no Queue-Times cross-check.
- **`winter_ops` is removed** (it was Europe-specific and wrong for four UK parks, per ADR-008), and **`region` and `operator` are added**. `country` is now an ISO code (`GB`, not `UK`).

### Discovery now checks IDs, not names

`ops-index discover` reads its parks from `config/parks.yaml` and looks each one up **by its configured ID**. It exits 1 if any ID has disappeared from a source, because collection would silently stop for that park. It flags names that have drifted, for review only, and lists the parks Queue-Times carries that we don't collect. `--region` limits the report.

Run live on 2026-12-23: all 70 parks found, 0 IDs missing, 0 request errors, 210 requests in 211 s. Six names differ from ours. All six are naming conventions, such as "Disneyland Hong Kong" vs "Hong Kong Disneyland" (`docs/coverage.md`).

### Measured run time

A live dry run of **all 70 parks at once** (`--ignore-window`), which is the worst case and beyond the real peak of about 62, took **70 seconds**. The deadline is 480 s and the job limit 600 s. The estimate in the plan was 125-130 s, so actual polling is quicker than I assumed. No change to the collector is needed.

### Found: parks with no rides listed (open decision)

The same dry run reported **68 parks OK, 2 failed**. The two failures, plus a third partial one, are real source responses, not bugs:

- **Six Flags Great Escape** and **La Ronde**: both Queue-Times and ThemeParks.wiki return **zero rides**. Both parks are closed for the winter, and both sources appear to empty their ride lists out of season.
- **Worlds of Fun**: Queue-Times lists 42 rides, and ThemeParks.wiki lists none. The park still counts as OK from Queue-Times, but the ThemeParks.wiki source is flagged.

Today an empty ride list is a **ParseError**, so the run summary shows FAIL and the health check will **flag these parks every day until they reopen** (April-May). It isn't a data problem: there is nothing to collect. But the daily issue would be noisy for months. The options are below, and it's your call because it changes collector and K6 behaviour:

- **A (recommended):** treat "the source lists zero rides" as a valid answer, "closed for the season". Store nothing, report it as a NOTE rather than a FAIL, and **exclude the slot from K6's expected count**, the same way a slot outside the window is excluded. Raw responses would still be kept, so the evidence is there. Needs a small change to `collect.py`, `health.py` and tests.
- **B:** leave it. Accept a daily health flag for these parks through the winter.

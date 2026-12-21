# ADR-001: Raw storage and polling schedule

- **Status:** Accepted at Gate 0 on 2026-12-21: Option A. See the Decision section.
- **Date:** 2026-12-21
- **Decides:** (a) where raw snapshots live, (b) whether the code repo is public or private, (c) polling frequency.

## Context

PLAN §3 asks for a collector polling every 15 minutes (cron minutes `7,22,37,52`, hours 07–22 UTC) from GitHub Actions, writing raw snapshots somewhere durable. Three constraints interact:

1. **GitHub Actions minutes.** Private repos get 2,000 minutes a month on standard runners, and each run is billed as at least one minute. Public repos on standard runners are free. (GitHub's published allowances change. Check the current figures before you decide.)
2. **Source terms.** AGENTS.md says "Never publish or export raw snapshots. Only aggregates go to the site." ThemeParks.wiki's terms (https://themeparks.wiki/terms, read 2026-12-21; the full text is yours to read at M0) say the data must be "an input to your product, not the product itself", and name "a file", "bulk download", "a feed" and "your own wait-times API" as things you may not pass on. Queue-Times (https://queue-times.com/pages/api) requires the visible credit "Powered by Queue-Times.com" linking to https://queue-times.com/. You must confirm that publishing aggregate metrics is acceptable under both. See `docs/sources-and-terms.md`.
3. **Repo history.** About 2,300 snapshot writes a day (18 parks × 2 sources × 64 polls) would add thousands of commits a day if stored in git.

## Arithmetic: Actions minutes

Collector runs only, each billed at 1 minute. This is a lower bound, because a run that installs dependencies and polls 18 parks 1 second apart (~40 s of waiting alone) could be billed at 1 minute but must be measured in M1.

| Cadence | Runs/day | Minutes in a 31-day month | Share of 2,000 (private) |
|---|---|---|---|
| Every 15 min, 07:00–22:59 UTC (PLAN) | 64 | 1,984 | 99% |
| Every 20 min, same window | 48 | 1,488 | 74% |

Other workflows also consume the allowance in a private repo: CI on each PR, a daily schedule fetch (~31), a daily health check (~31), weekly compaction (~4–5 runs, several minutes each), weekly site build, and the monthly keep-alive. Rough overhead is 100–250 minutes a month before CI. So:

- **15-minute polling in a private repo does not fit.** The collector alone uses 99% of the allowance.
- **20-minute polling in a private repo probably fits, but with little headroom,** and it changes the K2 definition. `min_consecutive_closed_polls = 2` would mean about 40 minutes, not 30. That is a methodology change needing a `methodology_version` bump, and a reduction in polling frequency that AGENTS.md says needs approval.
- **Public repo: no minute limit, so 15-minute polling stands.**

## Options

### A. Public code repo + private Cloudflare R2 bucket (PLAN's recommendation)
- Raw data never touches git, so nothing is redistributed. This is compatible with both sources' terms as far as I can read them.
- 15-minute polling is retained. The public repo is also portfolio evidence.
- Costs: you need a Cloudflare account with a payment card on file (free tier used). One more secret set to manage.
- Risk: R2 free-tier limits (10 GB storage and monthly operation quotas) must be checked against measured object size and count in M1. I have not measured them, and this ADR does not claim they hold. Raw-response retention (60 days, PLAN §5.1) is the main storage driver.

### B. Private code repo + R2
- Same data handling as A, but you pay for it in minutes: 20-minute polling (see above) and a methodology change.
- Advantage: code and half-finished work stay private until you choose to publish.

### C. Orphan `data` branch in the same repo (PLAN's fallback)
- No Cloudflare account needed.
- **If the repo is public, this publishes every raw snapshot.** That contradicts AGENTS.md and is the use ThemeParks.wiki's terms most clearly exclude. **Not recommended with a public repo.**
- If the repo is private, it works but forces 20-minute polling (see above), and makes git history heavy: thousands of commits a month.
- Public repo + a public data branch is the only combination that gives you 15-minute polling without Cloudflare, and it is the one that breaches the data rules, so it is effectively unavailable.

## Recommendation

**Option A.** Public repo, private R2 bucket, 15-minute polling. It is the only option that keeps both the polling frequency and the "aggregates only" rule intact.

If you would rather keep the repo private until launch, Option B is workable, but please decide the K2 consequence (40-minute minimum event) deliberately and not by default. Option C is not recommended.

## Consequences of A, to be checked rather than assumed

- The repo must contain no secrets, no raw data and no committed `.claude/settings.json`. `.gitignore` already excludes these.
- Scheduled workflows in a public repo are also disabled after 60 days without activity, so the M1.7 keep-alive still applies.
- GitHub cron can run late or skip runs, so some park-days will fall under the 90% K6 threshold. M1 should measure the real skip rate before the headline metrics rely on it.

## Decision

Accepted 2026-12-21 (Gate 0), as recommended:

- **Code repo:** public from day one.
- **Raw storage:** private Cloudflare R2 bucket (`ops-index-data`). The `data` branch fallback is not used.
- **Polling cadence:** every 15 minutes (cron minutes `7,22,37,52`, 07:00-22:59 UTC), as in PLAN §3. Reducing it later needs your approval.

The checks listed under "Consequences of A" still apply and are measured in M1: R2 free-tier usage against real object sizes and counts, the GitHub cron skip rate, and the billed minutes per collector run.

# ADR-006: Health check and K6 completeness (M1.6)

- **Status:** Proposed. Becomes Accepted when you merge the M1.6 PR. Question 1 below is a methodology choice for you.
- **Date:** 2026-12-22

## What it does

`ops-index health` counts the parsed snapshot files in storage against the poll slots expected for a park's local day, and `health.yml` runs it daily at 07:17 UTC. If any park is under 90%, a source has a gap, or no data arrived at all, it opens a GitHub issue (GitHub emails you). If the check itself can't run, it opens an issue and fails the job, because then nobody is watching the collector. The check reads object *keys* only (one list call per source per UTC date) and downloads no data.

## Definitions, as implemented (K6, PLAN §6)

- **Expected:** the 15-minute slots inside the park's operating window on its local date. Today that is the default 08:00-23:00 local, 60 slots a day, for every park. It uses the same rule the collector uses to decide whom to poll. M1.5 will replace the default window with real opening hours, and K6 follows automatically.
- **Received:** a slot counts if a parsed snapshot file for it exists. Raw-response files don't count.
- **Park figure:** a slot counts if *at least one* source stored it.
- **Threshold:** under 90% is flagged, using integer arithmetic. Exactly 90% passes (54 of 60).
- Local days are bounded by local midnight and converted with `zoneinfo`, so the 23-hour and 25-hour changeover days are handled. Tests cover both 2027 changeovers and a window that crosses UTC midnight.
- A park with nothing expected is "not applicable", not a failure.

## Questions for you

1. **Should a missing source affect K6?** PLAN §6 defines completeness per park. If Queue-Times is down for a day but ThemeParks.wiki is complete, the park is 100%, but the K2 cross-check between sources is gone. I flag any source under 90% as a warning in the issue, but the park keeps its 100%. Whether a single-source day should be excluded from headline metrics is a methodology decision, and I haven't made it. It needs a `methodology_version` bump if you change it.
2. **Issue noise.** One issue per day with gaps could be a lot in a bad week. If an open issue with the same title exists, the workflow comments on it instead of opening another. Different days get different titles. Tell me if you'd rather have one rolling issue.

## Known limits

- **It measures slots stored, not data quality.** A slot with a parseable but wrong response still counts as received. The spot-checks in the M1 human tasks cover that.
- **GitHub lateness.** Collection slots are named by the cron minute (07, 22, 37, 52). A run delayed past the next slot boundary overwrites the next slot's file and leaves a gap, which this check would show. That is the intended K6 behaviour.
- **The issue-opening step is untested here.** The counting, the thresholds and the report are unit-tested (34 new tests for M1.6, 205 in the suite). The `gh` commands in `health.yml` can only be exercised on GitHub. Test it with the manual run described in the PR summary before relying on it.
- **First check.** `NOT_BEFORE` is 2026-12-23, so the automatic check skips the partial first day (collection started at about 12:45 UTC on 2026-12-22).

## Follow-up (2026-12-22): distinct exit codes

The first manual test opened the issue and sent the email, but it reported "the check could not run" with exit code 2. Exit code 2 was ambiguous: argparse uses it for bad command-line input (such as a mistyped `--date`), and the health command also used it for missing R2 secrets. The health command now uses 3 for configuration errors, and the issue states the cause for each code (1 storage, 2 bad input, 3 configuration). The issue still never includes command output, because error text can contain the R2 account ID, and GitHub masks secrets only in logs, not in issue bodies.

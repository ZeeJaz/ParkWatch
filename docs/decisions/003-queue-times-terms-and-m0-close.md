# ADR-003: Proceed on documented Queue-Times terms; M0 close-out

- **Status:** Accepted
- **Date:** 2026-12-21

## Context

An email asking Queue-Times about commercial use, publishing derived metrics and rate limits was sent from `hello@parkwatch.app`. No reply has been received. Their API page (https://queue-times.com/pages/api) says the Real Time API is free and requires the visible credit "Powered by Queue-Times.com" linking to https://queue-times.com/. It says nothing about rate limits or about publishing derived or aggregated metrics. The silence neither permits nor forbids it.

## Decision

1. **Proceed on the documented terms.** Collect from Queue-Times, and publish aggregates with the required credit, without waiting for a reply.
2. **Revisit if their reply differs.** If Queue-Times replies and the answer conflicts with this approach, the owner changes course. This ADR is then superseded by a new one. Raw data stays private regardless (CLAUDE.md).
3. **Fallback if they object:** publish metrics from ThemeParks.wiki only, which is explicit and covers all 17 parks. The cost is losing the cross-source check on downtime events (K2).

## Conditions that keep this defensible

- One request per park per run, a 1s delay between requests, a descriptive User-Agent with `hello@parkwatch.app`, and backoff on 429/5xx (CLAUDE.md "Collector safety").
- The "Powered by Queue-Times.com" credit, linked, appears prominently on the site and on every report and chart footer that uses their data.
- Only aggregates are ever published. No raw snapshots, in the repo or on the site.
- **Follow-up:** send one polite follow-up if there is no reply after about a week (around 28 December 2026). Record the outcome in `docs/sources-and-terms.md`.

## M0 close-out record

| Item | Outcome (owner-reported, 2026-12-21) |
|---|---|
| Employer check | Done. New employer is fine with the project. |
| Source terms | ThemeParks.wiki complete. Queue-Times: documented terms only, per this ADR. |
| Domain | `parkwatch.app` registered, DNS on Cloudflare. |
| Contact email | `hello@parkwatch.app` receives mail. Send-as via Gmail tested in both directions. |
| Name and trademark | UK IPO shows only a dead mark. EU register appears clear. A stale LinkedIn page exists, and `parkwatch.app` can serve as the page if needed. A GitHub organisation named "Parkwatch" already exists and isn't the owner's. |
| GitHub secrets | Set. `CONTACT_EMAIL` is expected to be `hello@parkwatch.app`. |
| CI | First run green. |
| Branch protection | On `main`. |
| Gateway token | Rotated. |

Not verified by the agent: employer approval, trademark searches, secrets contents, CI and protection settings. All of these are owner-reported.

## Still open after M0

- The Queue-Times reply (tracked above).
- Decide how the ParkWatch name appears in the docs.
- Approve PyYAML and `boto3` before M1.

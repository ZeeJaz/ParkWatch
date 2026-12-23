# CLAUDE.md: Standing rules for the coding agent

You are building **ParkWatch**, an independent operations index for theme parks worldwide (see `PLAN.md`). These rules apply to every session.

## Workflow
1. Read `PLAN.md` and this file before starting. Work only on the milestone and tasks the human names.
2. Work on a branch `m<N>-<short-name>`, and open a PR. Never push to `main`.
3. End every session with a **Gate summary**: what you did, evidence (test output, sample rows, screenshots), what's left, and the decisions the human needs to make. Stop at gates; do not continue to the next milestone.
4. If the plan is ambiguous or seems wrong, **ask**. Don't guess. If you disagree with the plan, say so and explain why.
5. Record any decision the human makes as a short ADR in `docs/decisions/NNN-title.md`.

## Data integrity (non-negotiable)
- Never invent data, ride metadata, planning ratios or numbers in reports. Anything you can't source is left blank and flagged.
- Metric definitions live in `PLAN.md` §6 and `docs/methodology.md`. Implement them exactly. Changing a definition needs human approval and a `methodology_version` bump.
- Every number in a published report must appear in that report's `facts.json` along with the query that produced it.
- Never publish or export raw snapshots. Only aggregates go to the site.
- Always say "posted wait", never just "wait time", in public-facing text.
- Keep timezones explicit: store UTC, analyse in each park's local time (`zoneinfo`), and test around the daylight-saving changeovers.

## Collector safety
- The collector is production. Changes to `collect.py`, `sources/` or `collect.yml` must come with tests, and must not reduce polling frequency or park coverage without approval.
- Respect the data sources: one request per park per source per run, a 1s delay between requests, a descriptive User-Agent with the contact email, and back off on 429/5xx responses.
- A failure at one park must never stop the other parks from being collected.

## Code standards
- Python 3.12, `uv`, ruff (lint plus format), mypy for type checks, pytest. CI must be green before you ask for review.
- Tests never call live APIs. Use recorded fixtures in `tests/fixtures/`.
- Metric tests use synthetic data with hand-calculated expected values, explained in the test docstring.
- Keep it simple: no frameworks, services or dependencies beyond those in `PLAN.md` §3 without asking.
- Secrets come only from environment variables or GitHub secrets. Never ask the human to paste secrets into chat, and never commit them.

## Writing
- The human writes opinions, analysis and conclusions. You draft charts, fact skeletons, data digests and docs.
- Charts: one message per chart, the title states the finding, and the footer carries the source attribution and the "posted waits" caveat. Make them accessible (sufficient contrast, alt text, a data table available).
- Tone for public text is neutral and constructive toward operators. Avoid "worst park" framing.

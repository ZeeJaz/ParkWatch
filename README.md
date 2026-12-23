# ParkWatch

ParkWatch ([parkwatch.app](https://parkwatch.app)) is an independent publication measuring how well theme parks run, starting with 70 parks across Europe, North America, Asia and the Middle East, built from public posted-wait data. Not affiliated with any park operator. Roadmap: [PLAN.md](PLAN.md). Standing rules for contributors and agents: [CLAUDE.md](CLAUDE.md).

**Status:** Milestone 1 in progress. `ops-index collect` and the scheduled collect workflow exist; collection covers 70 parks (`config/parks.yaml`, ADR-009); a daily health check and a daily operating-schedule fetch exist; the keep-alive is still to come. Scheduled runs are started by a Cloudflare Worker (ADR-007).

## Development

```
uv sync
uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run pytest
uv run ops-index --help
```

Tests never call live APIs; they use recorded fixtures in `tests/fixtures/`.

`ops-index discover` checks that every park in `config/parks.yaml` is still listed by each source, by ID (about 210 requests, 1 second apart, so about 3.5 minutes), and rewrites `docs/coverage.md`. It exits 1 if a configured park has disappeared from a source. `--region` limits it to one region. Set `CONTACT_EMAIL` first so the User-Agent carries a contact address.

Data: Powered by [Queue-Times.com](https://queue-times.com/). Powered by [ThemeParks.wiki](https://themeparks.wiki/). Final attribution wording is confirmed in `docs/sources-and-terms.md`.

## Collecting

`ops-index collect` polls only the parks that are inside their local operating window (08:00-23:00 local by default); `--ignore-window` polls all of them. `ops-index collect --dry-run` makes the live requests (up to 70 parks x 2 sources; the sources run in parallel, each paced at 1 second, so about 70 seconds for all parks) and parses them without writing anything. Without `--dry-run` it also writes to Cloudflare R2. Needs `CONTACT_EMAIL`, and for real runs `R2_ACCOUNT_ID`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY` and `R2_BUCKET`, from the environment only.

`ops-index health --date YYYY-MM-DD` reports K6 data completeness for a park-local day from what is stored in R2 (needs the `R2_*` variables). Exit code 10 means gaps were found. The daily workflow turns that into a GitHub issue.

`ops-index schedules` fetches each park's published operating hours (about 30 days ahead) and stores them in R2. It does not change which parks are polled (ADR-008).

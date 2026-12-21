# ParkWatch

ParkWatch ([parkwatch.app](https://parkwatch.app)) is an independent publication measuring how well UK and European theme parks run, built from public posted-wait data. Not affiliated with any park operator. Roadmap: [PLAN.md](PLAN.md). Standing rules for contributors and agents: [CLAUDE.md](CLAUDE.md).

**Status:** Milestone 0 (foundations). No collector yet.

## Development

```
uv sync
uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run pytest
uv run ops-index --help
```

Tests never call live APIs; they use recorded fixtures in `tests/fixtures/`.

`ops-index discover` calls the live source endpoints (about 50 requests, 1 second apart) and rewrites `docs/coverage.md`. Set `CONTACT_EMAIL` first so the User-Agent carries a contact address.

Data: Powered by [Queue-Times.com](https://queue-times.com/). Powered by [ThemeParks.wiki](https://themeparks.wiki/). Final attribution wording is confirmed in `docs/sources-and-terms.md`.

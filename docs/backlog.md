# Backlog

Items agreed but deliberately not scheduled. Nothing here is in scope for the MVP.

| Item | Why it is parked | Revisit when |
|---|---|---|
| **Drayton Manor** | Not listed by Queue-Times or ThemeParks.wiki as of 2026-12-21 (`docs/coverage.md`). The plan's table named it as a mid-size UK park. | Re-run `ops-index discover` periodically. Add it if either source starts listing it, or consider another UK mid-size park (Flamingoland is on Queue-Times; ThemeParks.wiki coverage unchecked). |
| **Parks outside Europe** | Owner wants to expand beyond Europe, after the MVP is running. | After Gate 1 (collector stable) at the earliest. It would change the index's name and scope and affect polling-window logic, so it needs its own ADR. |
| **Other European parks on Queue-Times** | About 40 more are listed in `docs/coverage.md`. ThemeParks.wiki coverage is unchecked. | When the 17-park MVP is stable. Ride availability can't be compared without a second source. |
| **Dependency for reading YAML config** | `config/parks.yaml` needs a YAML parser (PyYAML) at runtime. PLAN §3 doesn't list one, and CLAUDE.md says to ask before adding dependencies. | Decide at the start of M1. The agent has not added it. |

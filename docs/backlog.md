# Backlog

Items agreed but deliberately not scheduled.

| Item | Why it is parked | Revisit when |
|---|---|---|
| **Drayton Manor** | Not listed by Queue-Times or ThemeParks.wiki (checked 2026-12-21 and 2026-12-23). The original plan named it as a mid-size UK park. | Re-run `ops-index discover` occasionally. Add it if either source starts listing it, or consider another UK mid-size park (Flamingoland is on Queue-Times). |
| **Holiday World** | Requested for the global expansion (ADR-009), but not listed by Queue-Times or ThemeParks.wiki (checked 2026-12-23). | As for Drayton Manor. A third source would mean new terms to check and new code. |
| **Water parks** | Out of scope by decision (ADR-009): short summer seasons, and "downtime" doesn't mean the same as on rides. About 20 are listed in the requested groups (Hurricane Harbor, Aquatica, Volcano Bay, Typhoon Lagoon and others). | If you want summer coverage. They would be collected but kept out of league tables. Their history can't be backfilled. |
| **Other parks the sources list** | `docs/coverage.md` lists every Queue-Times park we don't collect, by region (for example the Merlin and Compagnie des Alpes parks in Europe, and the Village Roadshow parks in Australia). | When the 70-park set is stable (after Gate 1). |
| **Parks closed for the season with no rides listed** | Six Flags Great Escape, La Ronde (both sources) and Worlds of Fun (ThemeParks.wiki) list no rides in winter. Today that's a FAIL in the run summary, and it will flag in the daily health issue. | Decision pending (ADR-009, step 3). Fix before Gate 1 so the seven clean days aren't counted against parks that are simply closed. |

## Done (moved out of the backlog)

- **Parks outside Europe:** in scope since 2026-12-23 (ADR-009).

# ADR-002: Gate 0 approval, MVP park list and scope

- **Status:** Accepted
- **Date:** 2026-12-21

## Decisions

1. **Repo visibility and storage:** public code repo, private R2 bucket, 15-minute polling. See ADR-001.
2. **Source terms:** you reviewed Queue-Times and ThemeParks.wiki and concluded that the planned use is permitted: publishing aggregate metrics, with attribution, and with raw data kept private. The agent recorded this as your judgement and did not verify it independently. `docs/sources-and-terms.md` still needs your answers, and Queue-Times has not been asked about rate limits or aggregate publication.
3. **MVP park list:** the 17 parks that matched both sources in `docs/coverage.md`, recorded in `config/parks.yaml`:
   Thorpe Park, Alton Towers, Chessington, Legoland Windsor, Paultons Park, Blackpool Pleasure Beach, Disneyland Park (Paris), Disney Adventure World, Parc Astérix, Efteling, Phantasialand, Europa-Park, Heide Park, PortAventura Park, Liseberg, Gardaland, Toverland.
4. **Drayton Manor:** left out because neither source lists it. It is on the backlog (`docs/backlog.md`).
5. **Scope:** MVP first, Europe only. Expansion to parks outside Europe is a later goal, on the backlog and not scheduled.

## Notes

- 17 parks is within the 15-20 target in PLAN §1.
- Park `key` values in `config/parks.yaml` become the `park_id` in raw data paths and must not change once data exists.
- `season` is `null` for every park. Opening dates are not sourced and were not guessed.
- Efteling's timezone is `Europe/Amsterdam`. Queue-Times lists `Europe/Berlin`, which has the same offset and DST rules, and Amsterdam is the correct zone for a Dutch park.
- One timezone check for M1/M3: Queue-Times and ThemeParks.wiki may disagree on a park's zone, and the plan says to analyse in each park's local time. Tests around the DST changeovers are required by CLAUDE.md.

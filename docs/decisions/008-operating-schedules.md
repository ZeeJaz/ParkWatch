# ADR-008: Operating schedules (M1.5)

- **Status:** Proposed. Becomes Accepted when you merge the M1.5 PR. One decision below is yours.
- **Date:** 2026-12-23

## What M1.5 delivers

- `ops-index schedules` fetches each park's published operating hours from ThemeParks.wiki (one request per park, 1 second apart, 17 a day) and stores them. The raw response is stored too, before parsing, as for snapshots.
- `.github/workflows/schedules.yml` runs it daily at 05:47 UTC, before the first collection slot. Like Collect and Health it is started by the Cloudflare Worker (ADR-007). **You need to redeploy the Worker** (`npx wrangler deploy` in `workers/dispatch/`) for the new 05:47 trigger to exist.
- Storage: `schedules/themeparks_wiki/YYYY/MM/DD/{park_id}.json.gz`, one file per park per UTC fetch date. A re-run the same day overwrites. Earlier days' files are never changed, so the schedule in force on any past day can be reconstructed.
- `scheduled_window()` turns a stored schedule into "opening hours +/- 1 hour" (PLAN §7 M1.4). **The collector does not use it yet** (see the decision below).

## What the data actually looks like (recorded 2026-12-23, all 17 parks)

- **14 parks publish hours, 3 publish none** (Thorpe Park, Blackpool Pleasure Beach, Heide Park, which are closed for the season). An empty schedule is stored, so "no hours published" can be told apart from "the fetch failed".
- **About 30 days ahead**, no past dates.
- **Entry types seen:** `OPERATING` (246) and `EXTRA_HOURS` (78: Disney "Extra Magic Hours", Europa-Park "Open To Hotel Guests"). Only `OPERATING` counts as opening hours. Extra hours are stored but don't widen the window. I couldn't fetch ThemeParks.wiki's API documentation, so I don't know the full list of types. Unknown types are stored as given and ignored for windows.
- **Overnight closing:** Disneyland Paris closes at 01:00 on 1 January for 31 December. Windows are computed from the interval, not the date, so the slots after midnight are covered.
- **A date can be missing inside a published range:** Europa-Park has no entry for 24 or 25 December. Whether that means closed or unpublished isn't stated. It is treated as **unknown**, which falls back to the default window, never as closed. Treating it as closed could drop real data.
- **Offsets are explicit** in every timestamp (+00:00 in UK winter, +01:00 in Central Europe), and naive timestamps are rejected.

### PLAN's `winter_ops` column is wrong for the UK parks

`config/parks.yaml` says `winter_ops: "No"` for the six UK parks (from PLAN §7's table). The recorded schedules show four of them publishing hours over the Christmas holidays: Alton Towers, Chessington and Legoland Windsor (9-10 days each between 23 December and 3 January) and Paultons Park (9 days). The column is labelled "as stated in PLAN.md, NOT verified" and nothing reads it, so this changes nothing yet. I'd correct it rather than leave a known-wrong value in a config file. That is your call, because it changes an approved file.

## Decision for you: use schedules to narrow polling?

PLAN §7 M1.4 says each run polls parks inside "opening hours +/- 1 hour from the schedule, or a default of 08:00-23:00 local when no schedule is known". The collector currently uses the default for every park.

Measured on today's recorded schedules, switching to schedule-based windows would change daily polling hours like this:

| Parks | Schedule +/- 1h, average per day | Default |
|---|---|---|
| 12 parks (Alton, Chessington, Efteling, Europa-Park, Gardaland, Legoland Windsor, Liseberg, Parc Astérix, Paultons, Phantasialand, PortAventura, Toverland) | 7.7 to 11.0 hours | 15 hours |
| Disneyland Park, Disney Adventure World | about 15.3 hours | 15 hours |
| Thorpe, Blackpool, Heide (no hours published) | default | 15 hours |

So for 12 parks it would **reduce polling by roughly a third to a half**. CLAUDE.md says the collector must not reduce polling without your approval, so I haven't wired it in.

- **Option A, keep the default window for now (my recommendation).** The extra polls outside opening hours cost nothing that matters: Actions minutes are free on a public repo, R2 is well inside its free tier, and it's about 17 extra requests per slot to each source. They also give the data to *infer* windows (PLAN §5.2) and to check the published hours against what the rides actually did. The metrics (K1, K2) are computed over the operating window anyway, so extra polls don't change them. K6 completeness would still count against the default window.
- **Option B, switch to schedule +/- 1h now.** Matches PLAN's wording, and sends fewer requests to the sources. The risks are an unpublished day, or late hours added on the day, that the 05:47 fetch doesn't know about. Halloween and summer late openings are the obvious cases.

Either way, the metrics in M3 should use the *published* hours as the operating window where they exist, and that is what these schedules are for.

## Not in this change

- The inferred-window fallback (PLAN §5.2). It needs `headline: true` ride flags, which come from M2.
- Any change to `collect.py`, `collect.yml`, `health.yml` or polling frequency.
- K6 completeness still counts the default window. If you choose Option B, K6 must change to match in the same PR, or it will report false gaps.

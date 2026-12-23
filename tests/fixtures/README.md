# Fixtures

Recorded from the live APIs on 2026-12-21 and trimmed (fewer parks/rides/schedule entries). Structure and values are
unmodified. Tests must never call live APIs (AGENTS.md).

| File | Source endpoint |
|---|---|
| `qt_parks.json` | `https://queue-times.com/parks.json` (subset of parks) |
| `tw_destinations.json` | `https://api.themeparks.wiki/v1/destinations` (subset of destinations) |
| `qt_park_thorpe_trimmed.json` | `https://queue-times.com/parks/2/queue_times.json` |
| `tw_live_thorpe_trimmed.json` | `https://api.themeparks.wiki/v1/entity/<id>/live` |
| `tw_schedule_dlp_trimmed.json` | `https://api.themeparks.wiki/v1/entity/<id>/schedule` |

Counts asserted in tests are for the trimmed files, not the full responses.
| `qt_dlp_trimmed.json` | `https://queue-times.com/parks/4/queue_times.json` (recorded 2026-12-21, 6 of 42 rides) |
| `tw_dlp_live_trimmed.json` | `https://api.themeparks.wiki/v1/entity/<dlp id>/live` (recorded 2026-12-21, 8 of 76 entities, chosen to cover open, closed, null wait, no queue, restaurant and show) |
| `tw_schedule_dlp_overnight.json` | `/v1/entity/<dlp id>/schedule` (recorded 2026-12-23; 30 Dec - 1 Jan, includes a 01:00 closing) |
| `tw_schedule_europa_gap.json` | `/v1/entity/<europa id>/schedule` (recorded 2026-12-23; 23-26 Dec, with 24-25 Dec absent) |
| `tw_schedule_alton_gmt.json` | `/v1/entity/<alton id>/schedule` (recorded 2026-12-23; one GMT day) |
| `tw_schedule_thorpe_empty.json` | `/v1/entity/<thorpe id>/schedule` (recorded 2026-12-23; empty, closed for the season) |

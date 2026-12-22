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

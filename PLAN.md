# European Parks Operations Index: End-to-End Build Plan

Version 1.0, 21 December 2026. Owner: you (human). Builder: a coding agent working under your direction.

This document is written for two readers. The coding agent should follow the **Agent tasks** in each milestone in order and stop at every **Gate**. You should do the **Human tasks**, which are things the agent can't or shouldn't do: account setup, legal checks, editorial judgement, and outreach. A companion `AGENTS.md` file (provided separately) should go in the root of the repository so the agent picks up the standing rules automatically.

---

## 1. What we're building and why

The European Parks Operations Index is a branded, independent publication that measures how well UK and European theme parks *run*. It covers ride availability, unplanned downtime, wait-time patterns and how those change with season, weather and operating decisions. It's published as a website with a methodology page, park profiles, a league table and periodic reports, with LinkedIn as the main distribution channel.

Phase 2 adds the **Design-Day Capacity Toolkit**. This is an interactive version of the planning method feasibility consultants use to size a park, calibrated with the operations data from Phase 1.

The goal is credibility with operations teams, consultancies and attraction vendors. Every decision below favours correctness and a defensible method over flashy features. A small, trustworthy index beats a large, shaky one.

### Success criteria (12 months)

- Collector running reliably with more than 98% uptime on park operating days.
- A public site with a methodology page, about 15–20 park profiles and a league table.
- Four flagship reports (winter pilot, season opening, Halloween, season review) plus monthly short notes from May 2027.
- Design-Day Capacity Toolkit live, with one worked public case study.
- At least 10 meaningful conversations with industry people that came from the project.

### Time budget

You have **2–4 hours a week**. The agent does the building; your hours go on reviewing, deciding, writing commentary and outreach. Each milestone below shows its expected human effort so you can check it fits.

---

## 2. Key timing constraint: the European park season

Most UK parks close from early November to mid-March. Thorpe Park, Alton Towers, Chessington and Legoland Windsor typically reopen in mid-to-late March, with Easter 2027 on Sunday 28 March. A handful of parks run in winter: Disneyland Paris all year, plus winter or Christmas seasons at Efteling, Phantasialand, Europa-Park and Liseberg.

The plan uses this rather than fighting it:

1. **January–March 2027:** build the collector and the metrics engine, and use winter data from the year-round parks to test them.
2. **Late February 2027:** a small *Winter Operations* pilot note as a soft launch.
3. **Mid-March 2027:** UK parks reopen, and you're already collecting from opening day.
4. **May 2027:** the flagship *Season Opening Report* (about six weeks of UK data).

The collector must be live before the UK parks reopen in mid-March. Every week missed at the start of the season is data you can't get back.

---

## 3. Architecture

```
                 ┌────────────────────────┐
  every 15 min   │ GitHub Actions (cron)  │   Python collector
  07:00–23:00 UK │  collect.yml           │──────────────┐
                 └────────────────────────┘              │
                                                         ▼
  Queue-Times API ─┐                            ┌──────────────────┐
  ThemeParks.wiki ─┼──► raw JSON snapshots ───► │ Cloudflare R2    │ (private bucket)
  Open-Meteo     ──┘    (gzipped JSONL)         │  raw/  parquet/  │
                                                └────────┬─────────┘
                 ┌────────────────────────┐              │
  weekly         │ compact.yml            │ ◄────────────┘
                 │ raw → Parquet          │
                 └──────────┬─────────────┘
                            ▼
                 ┌────────────────────────┐
  weekly / on    │ DuckDB metrics engine  │ ──► site/src/data/*.json
  demand         │ (Python CLI)           │
                 └──────────┬─────────────┘
                            ▼
                 ┌────────────────────────┐
                 │ Astro static site      │ ──► Cloudflare Pages (custom domain)
                 └────────────────────────┘
```

### Technology choices and reasons

| Concern | Choice | Reason |
|---|---|---|
| Language | Python 3.12 | Good data tooling; easy for you to read |
| Scheduling | GitHub Actions cron | Free; no server to look after |
| Raw storage | Cloudflare R2 (S3-compatible) | Free tier (10 GB); keeps data private; avoids bloating git history with thousands of data commits |
| Analytical storage | Parquet in R2 | Compact; DuckDB reads it directly |
| Analysis | DuckDB + pandas | Fast SQL on a laptop or in CI |
| Weather | Open-Meteo (no key) | Free historical and forecast data |
| Site | Astro (static) + Observable Plot | Fast, cheap, good for content plus charts |
| Hosting | Cloudflare Pages | Free; same account as R2; custom domain |
| Quality | pytest, ruff, mypy (lenient), pre-commit | Keeps an agent-built codebase tidy |

### Free-tier budget check

A private GitHub repo gets 2,000 Actions minutes a month, and every run is billed as at least one minute, however short. Polling every 15 minutes from 07:00 to 22:59 UTC is 64 runs a day, or about 1,980 minutes in a 31-day month, before CI, compaction or site builds. **That doesn't fit in a private repo.**

**Recommended: make the code repo public from day one.** Standard GitHub-hosted runners are free and unlimited for public repos. Nothing sensitive is in the repo: the collected data lives in a private R2 bucket and credentials are in GitHub secrets. A public, well-documented repo also counts as portfolio evidence. If you'd rather keep it private, the fallback is polling every 20 minutes (48 runs a day, about 1,490 minutes a month), with the agent tracking usage and flagging it at each gate. Decide at Gate 0, and don't silently cut the polling frequency later.

### Fallback (only if you don't want a Cloudflare account)

Commit gzipped daily files to an orphan `data` branch in the same repo. It's simpler, but it makes git history much heavier. Decide at Gate 0.

---

## 4. Repository layout

```
parks-ops-index/
├── AGENTS.md                  # standing rules for the coding agent
├── README.md
├── pyproject.toml
├── .pre-commit-config.yaml
├── config/
│   ├── parks.yaml             # parks in scope, IDs per source, timezone, season
│   ├── rides.yaml             # ride metadata, type, headline flag, cross-source ID map
│   └── metrics.yaml           # thresholds (e.g. min downtime duration)
├── src/ops_index/
│   ├── sources/
│   │   ├── queue_times.py
│   │   ├── themeparks_wiki.py
│   │   └── open_meteo.py
│   ├── collect.py             # one polling run
│   ├── storage.py             # R2 read/write helpers
│   ├── compact.py             # raw JSONL → Parquet
│   ├── schedule.py            # park operating windows
│   ├── quality.py             # gap detection, anomaly checks
│   ├── metrics/
│   │   ├── availability.py
│   │   ├── downtime.py
│   │   ├── waits.py
│   │   └── weather.py
│   ├── export.py              # metrics → site JSON
│   └── cli.py                 # `ops-index collect|compact|compute|export|health`
├── tests/
│   ├── fixtures/              # recorded API responses (no live calls in tests)
│   └── ...
├── notebooks/                 # exploratory analysis; not production code
├── reports/                   # report drafts (markdown) and their charts
├── docs/
│   ├── methodology.md         # public: also rendered on the site
│   ├── data-dictionary.md
│   ├── sources-and-terms.md   # what each source allows; attribution text
│   └── decisions/             # short ADRs (architecture decision records)
├── site/                      # Astro project
└── .github/workflows/
    ├── ci.yml
    ├── collect.yml
    ├── compact.yml
    ├── health.yml
    └── build-site.yml
```

---

## 5. Data model

### 5.1 Raw snapshot (one JSONL line per ride per poll)

| Field | Type | Notes |
|---|---|---|
| `polled_at` | ISO-8601 UTC | When *we* polled |
| `source` | str | `queue_times` / `themeparks_wiki` |
| `park_id` | str | Our internal ID from `parks.yaml` (e.g. `thorpe_park`) |
| `source_park_id` | str | The source's ID |
| `ride_id` | str | Our internal ID if mapped, else `src:<source_ride_id>` |
| `source_ride_id` | str | |
| `ride_name` | str | As reported by the source |
| `is_open` | bool | |
| `wait_minutes` | int / null | Posted wait |
| `source_updated_at` | ISO-8601 / null | The source's own timestamp, if provided |
| `status_raw` | str / null | ThemeParks.wiki status (`OPERATING`, `DOWN`, `CLOSED`, `REFURBISHMENT`) |

Path: `raw/{source}/{YYYY}/{MM}/{DD}/{park_id}/{HHMM}.jsonl.gz`

Store the raw API response unchanged alongside the parsed form (`raw_response/...json.gz`) for the first 60 days. That way, if parsing is wrong, the data can be reprocessed. After that, keep parsed data only, unless storage is no concern.

### 5.2 Operating schedule (one row per park per day)

`park_id, date, opens_at_local, closes_at_local, schedule_source (official|inferred), notes`

Use ThemeParks.wiki schedules where they exist. Where they don't, **infer** the operating window as the first and last poll when at least 30% of headline rides are open, and mark it `inferred`. Inferred windows must be labelled as such everywhere they're used.

### 5.3 Parquet tables (after compaction)

- `snapshots` (partitioned by `park_id`, `month`)
- `schedules`
- `weather_hourly` (`park_id, ts_utc, temp_c, precip_mm, wind_kmh, gust_kmh, weather_code`)
- `ride_dim` (from `rides.yaml`)
- `park_dim` (from `parks.yaml`)

---

## 6. Metric definitions (v1)

Metric IDs use the prefix K (K1–K6) so they never get confused with milestone IDs (M0–M8). These go into `docs/methodology.md` and become the public methodology. The agent implements them exactly as written. Changing a definition needs your approval and a version bump (`methodology_version` stored with every computed metric).

All metrics cover **operating windows only** and **headline rides only**, unless stated otherwise. Rides you flag `headline: true` in `rides.yaml` are the main attractions; this leaves out kids' rides and walkthroughs, which are noisy.

**K1. Ride availability (%)**
For each ride and operating day: polls where `is_open = true` ÷ polls inside the operating window. Rides closed for the *whole* day count as "Closed all day" and are left out of availability. They're reported separately because they're usually planned (refurbishment or seasonal). The park figure is the unweighted mean across headline rides; a capacity-weighted version comes later, if capacity data is added.

**K2. Unplanned downtime events**
An event is a run of at least `min_consecutive_closed_polls` (default 2, which is about 30 minutes at 15-minute polling) closed polls, with the ride open both before and after, inside the operating window. Exclude the first 30 and last 30 minutes of the window, since staggered openings and early closures look like breakdowns. Report events per ride per 10 operating hours, plus median event duration.

**K3. Posted wait profile**
Median and 90th-percentile posted wait for each ride, by local hour of day and by day type (weekday, weekend, school holiday). Park figure: the median of the ride-level medians.

**K4. Peak posted wait**
The highest posted wait for each ride per day. Report the distribution, not a single maximum: a lone spike can be a data error.

**K5. Weather sensitivity (Phase 1b)**
Rate of downtime events in hours with gusts of at least 50 km/h, or precipitation of at least 1 mm, compared with calm, dry hours. Split by ride type. This is reported as association, never as cause.

**K6. Data completeness (always published)**
Polls received ÷ polls expected per park per day. Any park-day under 90% is left out of the headline metrics and marked as excluded.

### Mandatory caveats (on every chart and report)

- Wait times are *posted* waits as published by the park, not measured waits.
- Ride status comes from third-party aggregators and can lag or be wrong.
- Short closures (under about 30 minutes) are invisible at this polling frequency.
- "Open" does not mean "at full capacity".
- Include the source attribution required by each data source's terms.

---

## 7. Milestones

Each milestone lists **Agent tasks** with acceptance criteria, **Human tasks**, and a **Gate** where the agent stops and waits for you to approve. Calendar dates assume you start the week of 4 January 2027.

---

### M0: Foundations (w/c 4 Jan 2027) · Human time about 3 hours

**Human tasks (do these before the agent starts)**

1. **Employer check.** Read your employment contract and side-project or outside-activity policy. Confirm that a public, non-commercial publication under your name is allowed, and whether you need to declare it. Do this first.
2. **Data source terms.** Read the Queue-Times API page and the ThemeParks.wiki docs and terms. Record in `docs/sources-and-terms.md`: whether commercial or non-commercial use is allowed, the attribution wording, the rate limits, and whether *derived metrics* may be published (almost certainly yes) or *raw data* redistributed (assume no). If either source forbids what we need, stop and tell the agent at Gate 0.
3. **Name and domain.** Choose the brand name (e.g. "Park Operations Index", "The Ops Index", "Ride Uptime"), check that the domain, LinkedIn page and GitHub name are free, and register the domain (about £10 a year).
4. **Accounts.** Create or confirm: a GitHub account; a Cloudflare account (free) with R2 enabled (it needs a payment card on file, but the free tier is enough); and a contact email for the brand (also used as the API User-Agent contact).
5. **Choose the parks.** Start from the proposed list below and cut or add to reach 15–20.

| Park | Country | Winter ops? | Why include |
|---|---|---|---|
| Thorpe Park | UK | No | Merlin flagship for thrill rides; Hyperia |
| Alton Towers | UK | No | UK's largest park |
| Chessington World of Adventures | UK | No | Family/zoo hybrid |
| Legoland Windsor | UK | No | Family benchmark |
| Paultons Park | UK | No | Independent operator comparison |
| Blackpool Pleasure Beach | UK | No | Historic, independent |
| Drayton Manor | UK | No | Mid-size UK |
| Disneyland Park (Paris) | FR | Yes | Global-operator benchmark |
| Walt Disney Studios Park (Paris; being rebranded Disney Adventure World, so check the current name) | FR | Yes | Benchmark |
| Parc Astérix | FR | Partial | French independent |
| Efteling | NL | Yes | Europe's design benchmark |
| Phantasialand | DE | Yes | High density, high reliability |
| Europa-Park | DE | Yes | Europe's largest; family-owned |
| Heide Park | DE | No | Merlin Germany |
| PortAventura Park | ES | Partial | Southern Europe climate |
| Liseberg | SE | Christmas | Nordic weather sensitivity |
| Gardaland | IT | Partial | Merlin Italy |
| Toverland | NL | Partial | Mid-size high quality |

The agent will check which of these each data source actually covers. Some may not be available.

**Agent tasks**

- **M0.1 Repo scaffold.** Create the repo with the layout in §4, `pyproject.toml` (Python 3.12, `uv` for dependency management), ruff, mypy, pytest, pre-commit, and `ci.yml` running lint plus tests on every PR. *Accept:* CI is green on an empty test suite; `uv run ops-index --help` works.
- **M0.2 Source discovery script.** `ops-index discover` calls each source's park list endpoint once, matches the parks in the table above by name, and writes a coverage matrix to `docs/coverage.md`: park × (Queue-Times ID, ThemeParks.wiki ID, schedule available?, ride count). *Accept:* the matrix is produced, and unmatched parks are listed explicitly.
- **M0.3 ADR-001.** Write `docs/decisions/001-storage-and-scheduling.md` setting out the R2 versus data-branch choice and the Actions-minute budget.

**Gate 0 (human approves):** the coverage matrix, the final park list, the storage choice, public or private code repo (§3 budget check), and confirmation that the source terms allow the plan. The agent writes `config/parks.yaml` only after approval.

---

### M1: Collector live (w/c 11 Jan – w/c 25 Jan) · Human time about 2–3 hours a week

**Human tasks**

- Create the R2 bucket `ops-index-data` (private) and an API token scoped to that bucket only. Add the GitHub repo secrets `R2_ACCOUNT_ID`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `R2_BUCKET` and `CONTACT_EMAIL`. Never paste secrets into the agent chat.
- Review the agent's PRs: check the schedule and spot-check that the stored snapshots look right.
- **Spot-check accuracy:** on two separate days, compare 3–4 rides in stored snapshots against the Queue-Times website at the same time.

**Agent tasks**

- **M1.1 Source clients.** `queue_times.py` and `themeparks_wiki.py`: typed parsing into the §5.1 model; timeouts (10s); retries (3, exponential backoff); a descriptive User-Agent including `CONTACT_EMAIL`; at most one request per park per source per run, with a 1s delay between calls. *Accept:* unit tests against recorded fixtures cover open, closed, null wait, missing lands and an empty park.
- **M1.2 Storage.** `storage.py`: write gzipped JSONL to R2 at the §5.1 path; idempotent (re-running the same poll overwrites rather than duplicating). Tests use `moto` or a local MinIO stub. *Accept:* round-trip test passes.
- **M1.3 Collect command.** `ops-index collect` polls every configured park from both sources, writes the snapshots, and logs a summary (parks OK / failed, ride count). A failure at one park never stops the others. Exit code is non-zero only if *all* parks fail.
- **M1.4 Collect workflow.** `collect.yml`: cron at minutes `7,22,37,52` (avoiding the top of the hour, when GitHub delays scheduled jobs) between 07:00 and 22:59 UTC. GitHub cron runs in UTC, so this covers roughly 07:00–23:00 UK in winter and 08:00–24:00 UK in summer (British Summer Time). In summer, Paris and Germany are two hours ahead of UTC, so 07:00 UTC is 09:00 local, before the early openings there. Each run polls only parks inside their local window: opening hours ±1 hour from the schedule, or a default of 08:00–23:00 local when no schedule is known, so late Halloween and summer-night events are captured. Set `timeout-minutes: 5` and `concurrency: collect` so runs never overlap. *Accept:* a week of runs with no failures in the Actions log.
- **M1.5 Schedules.** A daily job fetches the next 30 days of ThemeParks.wiki schedules into `schedules`. The inference fallback goes in `schedule.py` (§5.2).
- **M1.6 Health check.** `health.yml` runs daily at 08:00 UK. It computes K6 completeness for the previous day and **opens a GitHub issue** automatically if any park falls under 90%, or if no data arrived at all. GitHub then emails you. *Accept:* the agent shows it working by simulating a gap in a test.
- **M1.7 Repo activity keep-alive.** GitHub disables scheduled workflows in repos with no activity for 60 days. Add a monthly workflow that updates `docs/collector-status.md` (latest completeness stats) and commits it. That keeps the schedule alive and gives you a status page.

**Gate 1:** seven consecutive days of clean collection, health check proven, your spot-check passed. From here on, collection never stops: any change to `collect.py` goes through a PR with tests, and is merged on a weekday morning so you can watch the next run.

---

### M2: Ride catalogue and compaction (w/c 1 Feb – w/c 8 Feb) · Human time about 3 hours a week

**Human tasks**

- Review `config/rides.yaml`. **This is where industry knowledge shows**, so give it proper attention. For each ride, confirm: `type` (coaster / dark ride / water / flat / show / transport / kids / walkthrough), `headline` (true/false), and optionally `manufacturer`, `opened` and `notes`. The agent drafts it; you correct it. Expect about 60–90 minutes.

**Agent tasks**

- **M2.1 Ride catalogue draft.** Generate `rides.yaml` from the observed snapshots: every ride seen, the cross-source ID map (match on park plus a normalised name; list low-confidence matches for you to review), and a *suggested* type and headline flag, each marked `suggested: true` until you confirm.
- **M2.2 Name drift.** Detect when a source renames a ride or changes its ID (the same ride under a new ID or name) and raise it in the health issue rather than silently creating a new ride.
- **M2.3 Compaction.** `compact.yml` runs weekly (Mondays 04:00 UTC) and converts last week's raw JSONL into Parquet partitions, using the schema in §5.3. It must be idempotent and must check that row counts match. *Accept:* a DuckDB query over the Parquet gives the same counts as the raw files.
- **M2.4 Weather backfill.** `open_meteo.py` fetches hourly weather for each park's coordinates. It runs daily for the previous day, plus a one-off backfill.

**Gate 2:** you've confirmed `rides.yaml` (no `suggested: true` left on headline rides); compaction is validated.

---

### M3: Metrics engine and the winter pilot (w/c 15 Feb – w/c 1 Mar) · Human time about 4 hours a week

**Human tasks**

- Read the draft `docs/methodology.md` closely. Ask yourself: would a park operations director accept these definitions? Adjust the thresholds in `config/metrics.yaml` if needed.
- **Sense-check the numbers.** Look at a park you know well. Do the downtime events line up with anything you can confirm (fan reports, social posts about breakdowns)? Note anything that looks wrong and send it to the agent.
- **Write the pilot note** (about 600 words): *"Winter operations: how Europe's year-round parks keep rides running in the cold."* The agent drafts the charts and a factual skeleton; the analysis, opinion and voice are yours. Post it on LinkedIn as a soft launch, even before the site exists (charts as images, with methodology linked from the public GitHub `docs/` folder or a simple page).

**Agent tasks**

- **M3.1 Metrics K1–K4 and K6**, implemented in DuckDB SQL in `metrics/` exactly as defined in §6, with `methodology_version` stamped on every result. *Accept:* unit tests use a small synthetic dataset where every metric value is calculated by hand in the test docstring. Include edge cases: a ride closed all day, a gap in polling, a closure in the first 30 minutes, overnight midnight crossover (UTC versus local).
- **M3.2 `ops-index compute --from --to`** writes metric tables to `parquet/metrics/`.
- **M3.3 Validation notebook.** `notebooks/01_validation.ipynb`: for 3 parks, plots raw status timelines with detected events overlaid, so you can check the method by eye.
- **M3.4 Methodology draft.** Write `docs/methodology.md` in plain English for an industry reader: what's measured, how, the caveats, and what it *doesn't* tell you.
- **M3.5 Pilot charts.** Make 3–4 publication-quality static charts (PNG and SVG, branded, attribution and caveat in the footer) for the winter pilot. Style: clean, one message per chart, the title states the finding.

**Gate 3:** you approve methodology v1.0. The pilot is published.

---

### M4: Website (w/c 8 Mar – w/c 29 Mar) · Human time about 3 hours a week

**Human tasks**

- Choose a simple visual identity: a wordmark, two brand colours and a font. Restrained and professional (think FT or Economist data pages, not fan site).
- Write the **About** page: who you are, why the index exists, independence statement ("not affiliated with any operator"), contact.
- Connect the domain to Cloudflare Pages (the agent will give you step-by-step instructions).
- **UK season opening (mid-March):** check the health issues daily for the first week the UK parks reopen. New-season ride lists change (new rides, removed rides), so re-confirm `rides.yaml` updates.

**Agent tasks**

- **M4.1 Astro site** with these pages: Home (headline finding plus league table), Parks index, Park profile (one per park: availability trend, downtime by ride, wait profile heatmap, completeness), Methodology (rendered from `docs/methodology.md`), Reports (MDX posts), About. Make it responsive, accessible (WCAG AA contrast, alt text on charts, data tables available alongside charts), and give each page Open Graph images for LinkedIn sharing.
- **M4.2 Export.** `ops-index export` writes compact JSON for the site (aggregates only, *never raw snapshots*, in line with the source terms).
- **M4.3 Build workflow.** `build-site.yml` runs weekly (Mondays after compaction) and on demand, in the order compute → export → Astro build → deploy to Cloudflare Pages.
- **M4.4 Seasonal handling.** Parks outside their season show "Closed for the season — last data: <date>" rather than empty charts.
- **M4.5 Analytics.** Cloudflare Web Analytics (cookieless, so no consent banner is needed).

**Gate 4:** the site is reviewed on desktop and mobile. You're happy putting your name on it. Soft-launch by sharing the URL with 3–5 trusted people first.

---

### M5: Flagship launch — Season Opening Report (w/c 5 Apr – w/c 10 May) · Human time about 4 hours a week

**Human tasks**

- **Write the report** (1,500–2,500 words), published around mid-May. Suggested angles: how quickly the UK parks reached steady reliability after opening; Easter peak waits compared with ordinary weekends; independent versus group-owned parks; how UK parks compare with the European benchmarks. You choose the 3 strongest findings, and the agent backs each one with charts and figures.
- **Launch distribution:** a LinkedIn post (a headline chart plus 3 findings plus a link). Personally send the report to 10–15 people: operations and analytics staff at Merlin, Disneyland Paris, independent parks, and at consultancies and vendors (e.g. AECOM, LDP, Accesso, Semnox, Attractions.io), with a short, no-ask note ("thought this might interest you; would value your view on the method").
- **Media:** pitch a short version to Blooloop or InPark (they accept industry opinion and analysis pieces). Optionally submit it to the TEA or IAAPA EMEA newsletters.

**Agent tasks**

- **M5.1 Report toolkit.** A repeatable `reports/_template/` with a notebook that takes a date range and park set and produces standard charts plus a facts file (`facts.json`: every number quoted in the report, with the query that produced it). **No number goes in a report unless it's in `facts.json`.**
- **M5.2 Fact check.** Before publishing, the agent re-runs every query in `facts.json` against fresh compute and diffs the results against the draft text. *Accept:* zero mismatches.
- **M5.3 K5 weather sensitivity** metric added (methodology v1.1, with a changelog entry).

**Gate 5:** you sign off the report after the fact check passes.

---

### M6: Monthly rhythm (June – September 2027) · Human time about 2–3 hours a week

**Human tasks**

- One short note a month (400–700 words, one finding). Suggested topics: summer heat and wait profiles; the effect of new ride openings; school-holiday start dates (England compared with Scotland); weather-related downtime by ride type; the posted-wait versus real-wait debate (with honest caveats).
- Keep a simple contact log (spreadsheet): who you reached, what they said, any follow-up.
- In late August, choose the Halloween report angle.

**Agent tasks**

- **M6.1 Monthly note template** using the M5.1 toolkit: on the first working day of each month, generate a "data digest" (an automated summary of notable changes from last month: biggest movers, longest outages, anomalies) as a draft PR for you to mine for stories.
- **M6.2 Ongoing maintenance:** dependency updates (Renovate or Dependabot), schema-drift fixes from source changes, new rides added to `rides.yaml` (as suggestions for you to confirm).

---

### M7: Design-Day Capacity Toolkit (build July – October 2027) · Human time about 3 hours a week

**Concept.** An interactive web tool, at `/toolkit` on the same site, that walks through the planning method used to size theme parks:

1. **Annual attendance**, then **design day** (a high-but-not-peak day; set as a percentile of the daily attendance distribution, or as a percentage of annual attendance).
2. **Design day**, then **peak in-park guests** (using a peak in-park factor, set by length of stay and arrival profile).
3. **Peak in-park**, then **required hourly capacity** for rides and attractions, F&B seats, retail space, toilets and circulation, each using adjustable planning ratios.
4. **Output:** a capacity budget, plus a gap analysis against a proposed attraction mix that you enter as a list of attractions with theoretical hourly ride capacity (THRC).

**Calibration from the Index.** Use real availability (K1) to convert theoretical capacity into *effective* capacity (THRC × observed availability × an operating efficiency factor). This makes the toolkit different from a textbook spreadsheet: it's grounded in observed European operations data.

**Human tasks**

- **Research the planning ratios** (about 4–6 hours over the phase). Default values must come from published sources: planning textbooks, publicly available feasibility studies and planning-application documents (UK planning applications for major parks often include transport and visitor-number assessments). Record each default with its source in `docs/toolkit-assumptions.md`. The agent must not invent defaults. Where no source exists, the field ships blank, with a range note.
- **Case study:** pick one public project that has published planning documents (Universal's planned UK resort is the obvious high-interest choice) and write *"Sizing a park: a design-day walkthrough using public data"*.
- **Expert review:** before publishing, ask 1–2 people from your contact log to sanity-check the method. This also makes for good relationship-building.

**Agent tasks**

- **M7.1 Calculation core** as a pure TypeScript module (so it runs in the browser) with unit tests, where every formula is documented with its source reference ID from `toolkit-assumptions.md`.
- **M7.2 UI:** a step-by-step wizard, live recalculation, an assumptions panel showing each value's source, scenario comparison (up to 3 scenarios side by side), and export to CSV and PDF.
- **M7.3 Calibration API:** export per-ride-type observed availability distributions from the Index as JSON for the toolkit.
- **M7.4 Shareable scenarios:** scenario state encoded in the URL (no backend and no accounts needed).

**Gate 7:** every default is sourced or left blank; expert review is done; the case study is fact-checked against the planning documents.

---

### M8: Halloween and Season Review (October – December 2027) · Human time about 3 hours a week

- **Halloween report** (published in early November): scare-season operations at Thorpe (Fright Nights), Alton Towers (Scarefest), Efteling, Europa-Park and others, covering evening wait profiles and late-opening reliability. This is a high-interest UK moment.
- **Season Review 2027** (published in late November or December): the full-season league table, reliability trends, and what to watch in 2028. Use it as your year-one portfolio centrepiece.
- **Human:** review the year against the success criteria in §1. Decide what's next: for example, adding ride capacity estimates, extending to more parks, a paid briefing for vendors, or a talk at an industry event (IAAPA Expo Europe, or local TEA or Blooloop events). Update your CV and LinkedIn to present the project as independent industry research.

---

## 8. Calendar summary

| Weeks (2027) | Milestone | Key output | Your hours/wk |
|---|---|---|---|
| 4 Jan | M0 Foundations | Coverage matrix, park list, accounts | ~3 |
| 11 Jan – 31 Jan | M1 Collector | Live data collection, health alerts | 2–3 |
| 1 Feb – 14 Feb | M2 Catalogue | Confirmed ride catalogue, Parquet | ~3 |
| 15 Feb – 7 Mar | M3 Metrics | Methodology v1.0, **Winter pilot note** | ~4 |
| 8 Mar – 4 Apr | M4 Website | Site live; UK parks reopen (mid-Mar) | ~3 |
| 5 Apr – mid-May | M5 Launch | **Season Opening Report** | ~4 |
| Jun – Sep | M6 Rhythm | Monthly notes, contact log | 2–3 |
| Jul – Oct | M7 Toolkit | **Design-Day Capacity Toolkit + case study** | ~3 |
| Oct – Dec | M8 Seasonal | **Halloween report, Season Review** | ~3 |

In heavier weeks (M3 and M5) you'll be at the top of your 2–4 hour budget. If a week slips, protect two things: keeping the collector running, and the mid-March UK opening date. Everything else can slide by a week or two.

---

## 9. Risks and mitigations

| Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|
| Source terms prohibit intended use | Low–Med | High | Check at M0; publish aggregates only; attribution everywhere; two sources, so you're not tied to one |
| A source changes or breaks its API | Med | Med | Schema tests on fixtures; health alerts; second source as backup; raw responses stored for reprocessing |
| GitHub delays or skips scheduled runs | Med | Low | Off-peak cron minutes; completeness metric makes gaps visible; days under 90% excluded |
| Scheduled workflow auto-disabled | Low | High | Monthly keep-alive commit (M1.7); health issue if no data |
| Actions minutes run out (private repo) | High if private | Med | Public code repo (recommended); otherwise 20-min polling plus usage tracking at each gate |
| Metrics misread as official or "real" waits | Med | High (reputation) | Caveats on every chart; "posted" wording throughout; method published |
| Operator objects to the coverage | Low | Med | Neutral, constructive tone; no "worst park" clickbait; frame as operations insight; independence statement; open to correction |
| Employer conflict | Low | High | M0 check before anything is public |
| Your time runs short | Med | Med | Agent does the heavy lifting; monthly notes kept short; only two dates are fixed |
| Agent introduces silent errors | Med | High | Hand-calculated test cases; `facts.json` plus automated fact check; validation notebook; you sign off at every gate |

---

## 10. How to work with the agent

1. **One milestone per session.** Start each session by pointing the agent to `PLAN.md` and `AGENTS.md` and naming the milestone: "Execute M1 tasks M1.1–M1.3". Don't ask for several milestones at once.
2. **The agent works in branches and PRs.** You review the PR summary, the tests and one or two sample outputs. You don't need to read every line, but do read the metric SQL in M3.
3. **Gates are hard stops.** The agent ends the session with a gate summary: what was done, evidence (test results, sample data, screenshots), open questions, and what it needs from you.
4. **You keep editorial control.** The agent drafts charts, facts and skeletons. You write the opinions and conclusions. Reports go out in your voice.
5. **Secrets and accounts stay with you.** The agent writes setup instructions; you click the buttons and paste the keys into GitHub secrets.
6. **Keep a decision log.** Any choice you make at a gate gets a short ADR in `docs/decisions/`, written by the agent from your answer. Six months from now this will save you.

### Kickoff prompt (paste to the coding agent for M0)

```
You are building the European Parks Operations Index. Read PLAN.md and AGENTS.md
in full before doing anything. Then execute milestone M0, agent tasks M0.1–M0.3
only. Work on a branch, open a PR, and finish with a Gate 0 summary: what you
built, the coverage matrix, any parks you could not match, and the decisions I
need to make. Do not proceed to M1. Ask me if anything in the plan is ambiguous
rather than guessing.
```

### Prompt pattern for later milestones

```
Read PLAN.md and AGENTS.md. Gate <N-1> is approved (decisions recorded in
docs/decisions/<file>). Execute milestone M<N>, tasks <list>. Stop at Gate <N>
with a summary, evidence, and open questions.
```

# Sources and terms

**This is yours to complete at M0 (PLAN §7, Human task 2).** The agent must not make final legal conclusions on your behalf, because the terms are the publisher's and your reading of them is what is defensible. Below are the pointers, the agent's observations on 2026-12-21, and populated draft entries from the published pages for you to verify and sign off.

## Queue-Times

- Documentation: https://queue-times.com/pages/api
- Observed: the real-time API is free; requires the message "Powered by Queue-Times.com" linking to https://queue-times.com/ "somewhere prominent in your app or service"; data updates every 5 minutes; timestamps are UTC.
- Not found on that page, so ask them if you need to know: rate limits, whether derived/aggregate metrics may be published, whether non-commercial or commercial use differs. Contact: see the footer of that page.

| Question | Answer (verify & sign off) | Where you found it |
|---|---|---|
| Commercial / non-commercial use allowed? | Not specified on the API page (ask via footer contact if commercial use is planned) | https://queue-times.com/pages/api |
| Attribution wording | "Powered by Queue-Times.com" linking to https://queue-times.com/ "somewhere prominent in your app or service" | https://queue-times.com/pages/api |
| Rate limit | Not published on the API page (data updates every 5 minutes) | https://queue-times.com/pages/api |
| May derived metrics be published? | Not specified on the API page (assume ask before publishing aggregates) | https://queue-times.com/pages/api |
| May raw data be redistributed? (assume no) | No / not specified — assume no redistribution | https://queue-times.com/pages/api |

## ThemeParks.wiki

- Terms: https://themeparks.wiki/terms · Pricing/limits: https://themeparks.wiki/pricing
- Observed: free tier is open to "personal, educational, research, and commercial use"; attribution required (a "Powered by ThemeParks.wiki" credit); free tier 300 requests per minute (as published 2026-09-21); the data must be "an input to your product, not the product itself"; you may not pass data on as an API, feed, file or bulk download.
- Questions for you: is a league table of aggregated availability "an input to your product"? Is it reasonable that raw snapshots stored privately in R2 are not "passed on"? Does the terms page say anything about polling every 15 minutes on a schedule?

| Question | Answer (verify & sign off) | Where you found it |
|---|---|---|
| Commercial / non-commercial use allowed? | Yes — Free tier allows personal, educational, research, and commercial use (no resale) | https://themeparks.wiki/pricing & https://themeparks.wiki/terms |
| Attribution wording | "Powered by ThemeParks.wiki" credit (required on Free tier; not required on Pro/Business) | https://themeparks.wiki/pricing & https://themeparks.wiki/terms |
| Rate limit | Free tier: 300 REST requests/min, 600 history requests/hr, 30 days history (7 days without a key), 1 websocket connection (no firehose). Note: prices/limits as published 21 Sep 2026 | https://themeparks.wiki/pricing |
| May derived metrics be published? | Yes, provided the data is "an input to your product, not the product itself" (verify your league table framing) | https://themeparks.wiki/terms |
| May raw data be redistributed? (assume no) | No — may not pass data on as an API, feed, file, or bulk download ("Commercial with attribution, no resale") | https://themeparks.wiki/terms & https://themeparks.wiki/pricing |

**Status (2026-12-21):** an email with these questions was sent to Queue-Times from hello@parkwatch.app. No reply yet. Proceeding on the documented terms, see `docs/decisions/003-queue-times-terms-and-m0-close.md`. Record any reply here.

## Open-Meteo

Not needed until M2.4. Check the terms and attribution then.

## If a source forbids what we need

Stop and tell the agent at Gate 0. Do not proceed to M1.
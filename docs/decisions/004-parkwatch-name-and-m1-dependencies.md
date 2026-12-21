# ADR-004: ParkWatch name, personal GitHub account, M1 dependencies

- **Status:** Accepted
- **Date:** 2026-12-21

## Decisions

1. **Brand name:** "ParkWatch" replaces "European Parks Operations Index" everywhere, including `PLAN.md`, `CLAUDE.md`, the README, package metadata and the API User-Agent (`ParkWatch/<version> (independent research; <CONTACT_EMAIL>)`).
2. **GitHub:** the repo stays under the owner's personal account (`ZeeJaz/ParkWatch`), not an organisation. An unrelated "Parkwatch" organisation exists on GitHub, so staying personal avoids any look of affiliation. The repo can move to an organisation later, and GitHub redirects the old URL.
3. **Identifiers kept as they are,** because nothing public depends on them and renaming is churn: the Python package `ops_index`, the CLI `ops-index`, and the R2 bucket `ops-index-data`.
4. **Dependencies approved for M1** (PLAN §3 doesn't list them):
   - `pyyaml`, to read `config/parks.yaml`.
   - `boto3`, as the R2 (S3-compatible) client.
   - `types-pyyaml` (dev only), type stubs so mypy can check YAML code. This was not explicitly named when approving the others, so flag it if you'd rather not have it.

## Notes

- `docs/decisions/001` to `003` keep their original wording where it names the old brand or bucket, as a record of the time.
- The Gate 0 approval and the park list in ADR-002 are unaffected.

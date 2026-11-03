# Runbook: NFHS-5 (2019-21)

## NFHS-6 (2023-24): checked 2026-11-03, NOT usable. Do not re-investigate.

Fact sheets were released 2026-05-29 and look like a refresh opportunity. They
are not one, for three independent reasons:

1. **No religion anywhere.** The 182-page fact-sheet compendium
   (`National Family Health Survey (NFHS-6) 2023-2024 Fact Sheets.pdf`, sha256
   `59dec561e837bea060b6684a75caca84e0c982ed9e2670848521755f2ab267f9`) contains
   zero occurrences of religion, Hindu, Muslim or caste. Its columns are only
   NFHS-6 urban/rural/total plus an NFHS-5 total. That is normal: NFHS religion
   crosstabs have always lived in the full national report, not the fact sheets.
2. **No full national report.** None published, results marked provisional, no
   stated timeline. Asked directly for a list of dropped indicators, the
   government declined (Rajya Sabha USQ 1886, 2026-08-04).
3. **NFHS-6 is not a DHS survey.** The fact sheet says it was "conducted by IIPS
   without any technical or financial support from external organizations". No
   ICF, so no DHS standard tabulation plan and no DHS microdata: the DHS API
   lists no India 2023-24 survey (latest is `IA2020DHS`, NFHS-5, files
   `IAIR7E`/`IAHR7E`), and the IIPS data-request page says NFHS-6 data is
   unavailable with no NFHS-6 option. **The route that produced our NFHS-5
   religion tables no longer exists.**

Of the five metrics this source feeds, NFHS-6 published only stunting (29.3%,
from 35.5%) and institutional delivery (90.6%, from 88.6%). IMR was handed to
the SRS, which does not publish by religion. Sanitation was dropped from
publication (drinking water survived, 96.5%). Anaemia was never measured: the
biomarker schedule is height/weight, blood pressure, random blood glucose and
finger-prick for HIV and hepatitis B and C only.

**Anaemia is terminal, not pending.** The reason given (Rajya Sabha USQ 1086,
2026-07-28) is an ICMR judgement on "the reliability and comparability of
anaemia estimates generated using capillary blood samples" - which is a
statement about how NFHS always measured it. The replacement ICMR survey
(SAMPADA, formerly DABS-I) uses venous blood, finished fieldwork in 2025, and
has published nothing; an RTI reply of 2026-09-01 declined to explain the delay.
It does collect religion on the same coding frame NFHS used, so a religion
tabulation would be comparable if it ever appears. Watch for it; do not plan
around it.

**Correction logged the same day:** this metric's `methodology_notes` used to
say NFHS-4 and NFHS-5 differed by "capillary vs venous blood". That was wrong.
Both used capillary finger-prick blood on a HemoCue Hb 201+ analyser, confirmed
in our own archived `india-report-fr375.pdf` and `india-report-fr339.pdf`. The
venous method belongs to SAMPADA. The real cross-round breaks are the
mild/moderate/severe band boundaries and NFHS-2's ever-married-women universe.

**When to revisit:** only if IIPS publishes a full national NFHS-6 report. Check
DHS Program publications for an India FR-series report dated 2026 or later.

## Source identity

- Manifest entry: `nfhs-5`
- Publisher: International Institute for Population Sciences (IIPS), MoHFW
- Home: https://rchiips.org/nfhs/ (note: cert chain has had ALTNAME issues)
- Mirror: https://dhsprogram.com/ (DHS Program is the canonical English mirror)
- Cadence: ~5-year (NFHS-6 fieldwork underway as of 2026)

## Phase 1 targets

| target_id | description | status | size |
|---|---|---|---|
| india-report-fr375 | NFHS-5 India Report (FR375) — main report with religion crosstabs | verified | 10.9 MB |
| india-national-factsheet | NFHS-5 India National Factsheet | verified | 0.9 MB |
| compendium-phase-1 | NFHS-5 Compendium of Factsheets Phase-I (22 states/UTs) | verified | 7.3 MB |
| compendium-phase-2 | NFHS-5 Compendium of Factsheets Phase-II (remaining states/UTs) | verified | 6.2 MB |

## URL discovery procedure

The IIPS home site (rchiips.org/nfhs/) has had intermittent TLS issues (ALTNAME mismatch) and the file paths under `/NFHS-5Reports/` redirect or 404 across redesigns. The reliable source is the DHS Program publications site, which mirrors all IIPS-published NFHS-5 reports.

For each target:
1. Start from https://dhsprogram.com/publications/ → search NFHS-5 India
2. Or browse https://dhsprogram.com/publications/publication-OF43-Other-Fact-Sheets.cfm
3. Right-click PDF link, copy URL.
4. HEAD-check with curl to confirm 200 + content-type=application/pdf.
5. Update `manifest/sources.yaml` target entry and set `status: verified`.

## Verified URLs log

| target_id | url | verified_on | verified_by | content_length |
|---|---|---|---|---|
| india-report-fr375 | https://dhsprogram.com/pubs/pdf/FR375/FR375.pdf | 2026-05-27 | Iqbal (Claude-assisted) | 10,920,570 |
| india-national-factsheet | https://dhsprogram.com/pubs/pdf/OF43/India_National_Fact_Sheet.pdf | 2026-05-27 | Iqbal (Claude-assisted) | 920,595 |
| compendium-phase-1 | https://dhsprogram.com/pubs/pdf/OF43/NFHS-5_India_and_State_Factsheet_Compendium_Phase-I.pdf | 2026-05-27 | Iqbal (Claude-assisted) | 7,313,561 |
| compendium-phase-2 | https://dhsprogram.com/pubs/pdf/OF43/NFHS-5_India_and_State_Factsheet_Compendium_Phase-II.pdf | 2026-05-27 | Iqbal (Claude-assisted) | 6,181,705 |

## Archived files (first pull)

| target_id | archived path | sha256 (first 12) | pulled_at |
|---|---|---|---|
| india-report-fr375 | sources/nfhs-5/reports/india-report-fr375.pdf | ce1fa5e3c93e | 2026-05-27 |
| india-national-factsheet | sources/nfhs-5/reports/india-national-factsheet.pdf | 6feb023a7638 | 2026-05-27 |
| compendium-phase-1 | sources/nfhs-5/reports/compendium-phase-1.pdf | 5bcc2a37b13f | 2026-05-27 |
| compendium-phase-2 | sources/nfhs-5/reports/compendium-phase-2.pdf | 3e8ee12bb4a5 | 2026-05-27 |

## Wayback mirror status

| target_id | wayback status | notes |
|---|---|---|
| india-report-fr375 | failed (Cloudflare 523, retried 2x) | 10.9 MB exceeds Wayback's tolerance for origin response time; rely on local archive |
| india-national-factsheet | mirrored | |
| compendium-phase-1 | mirrored | |
| compendium-phase-2 | mirrored | |

**Pattern across the project:** Wayback's `/save/` endpoint consistently fails with Cloudflare 520/523 on files larger than ~5 MB (also seen on Census C-9 and C-15). Local SHA256-sidecared L1 archive is the authoritative copy; Wayback is supplementary. A future iteration could add archive.today as a fallback for large files.

## Where religion crosstabs actually live

- **India Report (FR375)** — Chapter 2 (Background characteristics) + Appendix tables. Key tables for religion crosstabs include: Table 2.3 (Population by religion), Table 2.x for educational attainment, fertility, anemia, etc. by religion. **This is the primary religion-disaggregated source.**
- **Compendia** — state factsheets do NOT typically include religion crosstabs at the state level (they're aggregate state numbers across all religions). Useful for state benchmarks, not religion comparisons.
- **Unit-level data** — DHS Program recodes (HR, IR, PR, KR, CR, MR files) carry religion as a household variable. Required for district-level religion crosstabs and any cell the published report doesn't tabulate. Free DHS registration needed.

## Known issues

- IIPS rchiips.org cert has intermittent issues; use dhsprogram.com mirror.
- "Volume II" was discussed in some online references but is not a separate published artifact — IIPS released the main India Report + subject reports (women's empowerment, etc.) instead.
- NFHS-6 will revise definitions for stunting, wasting, several maternal indicators. Mark `break_flag` on canonical rows that span NFHS-5 → NFHS-6.

## When NFHS-6 lands

- Create new manifest entry `nfhs-6` (do not overwrite the nfhs-5 entry).
- Replicate target structure.
- Run a methodology delta review across the indicators we use; mark canonical rows accordingly.

## Backup access

- Internet Archive (Wayback) snapshots of dhsprogram.com
- World Bank Microdata Library: https://microdata.worldbank.org/index.php/catalog/4482
- IIPS direct (when accessible): https://iipsindia.ac.in/

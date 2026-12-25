# config/search.json

The single source of truth for **what to search, where, and what to drop**. Every pull
script (`adzuna_pull.py`, `ats_pull.py`, `freehire_pull.py`, `reed_pull.py`, `newgrad_pull.py`)
and the sponsor check read it through `scripts/config.py`. JSON (not YAML) so it
needs no extra packages; `_doc` keys are comments and are ignored.

Set `JOBSEARCH_CONFIG=/path/to/other.json` to run any script against a different config.

## Keys

| Key | What it controls | Used by |
|---|---|---|
| `role_families` | Regex `title_patterns` per family. Every staged row gets `role_family` = the first family whose pattern matches its title; `BREADTH` also needs a junior marker. No match → `OTHER`. PRIMARY allows up to 3 words between AI/ML/NLP/LLM and Engineer/Scientist ("Graduate AI and Secure Technologies Engineer"); "Data Science" counts as BREADTH; "Technology Graduate Programme" is BACKUP. `_force_other` (Quantitative Researcher/Trader/Analyst, Quant, FPGA, Hardware, Trading) keeps a title OTHER whatever else it matches. | `common.annotate()` |
| `junior_markers.title` | Whole-word title markers (graduate, junior, associate, entry level, campus, 2027…). | role_family (BREADTH) |
| `junior_markers.exp_level` | `exp_level` values that count as junior (freehire `junior`, Apify `0-2`, LinkedIn `Entry level`). | role_family (BREADTH) |
| `search_titles.full` / `.core` | Query strings. `full` = London on Adzuna; `core` = other UK cities, nationwide and international (bounds call count). `family` is informational only. | Adzuna |
| `locations.<market>` | Market toggles (`enabled`), in priority order (UK first, London first). Per market: `iso` (freehire), `adzuna_country` (`null` = Adzuna has no index), `adzuna_cities`, `adzuna_nationwide`, `career_site` (Apify career-site strings), `linkedin_location` / `indeed_country` (UK only), `keywords` (recognise a row's market from its location text), `required_languages` (language rule). | all |
| `extra_location_keywords.accept` | Extra accepted location words for the company-board filter (`remote`, `europe`). | ATS |
| `extra_location_keywords.non_uk_for_sponsor_check` | Extra non-UK hints so the UK register isn't applied to those rows. | check_sponsors |
| `title_exclusions.terms` | Whole-word, case-insensitive title exclusions ("BI" does not match "Biomedical"; "Sr" does not match "SRE"). Includes Apprentice/Apprenticeship, also in graduate titles. | post-pull filter |
| `description_exclusions.clearance` / `.nationality` | Regexes over the description (SC/DV clearance incl. "Security Check (SC) level security clearance", "Security Check clearance" and "undertake … National Security Vetting"; UK/EU nationality required). Only works when the row has a description: newgrad rows fetch theirs from Greenhouse/Lever/Ashby/Workday. | post-pull filter |
| `language_rule` | For markets with `required_languages` (NL, DE, LU): `required` patterns drop the row unless the same clause has a `plus_markers` phrase; a plus mention is kept and written to `language_note`. JDs written mostly in German/Dutch are also noted. | post-pull filter |
| `ats.title_keywords` | Company-board title filter (substrings). | ATS |
| `freehire.queries` | One API call per query; countries = ISO codes of enabled markets (free to add). | freehire |
| `prescore.family_base` / `.bands` | Starting score per role_family and the [min, max] band after adjustments (OTHER is [1, 19] so it is always lowest; others floor at 20). Eligible rows never score below 1; excluded rows get a blank `prescore` and an `excluded_reason`. | prescore |
| `prescore.boost` / `.domain_boost` | Model-building terms (+weight each, capped) and preferred domains (finance/insurance, health/clinical, research lab). | prescore |
| `prescore.downrank` | Pipeline/platform/ops/client-facing terms (incl. "Data Platform"); a heavier penalty when they dominate the JD. Terms may set `min_count` (e.g. SQL counts only if mentioned 4+ times). | prescore |
| `prescore.phd_publications` / `.experience` | Downranks (not exclusions): PhD/first-author requirements; more than `max_years_ok` (3) years required (flat `penalty`, -15), detected with or without the word "experience" ("4+ years in applied ML", "minimum of 5 years working on"). | prescore |
| `prescore.specialist_downrank` | CUDA / kernel development / large-scale pre-training / billion-parameter requirements (-10 each, cap -20). | prescore |
| `prescore.jd_language` | English check: a description long enough to judge (`language_rule.detection.min_words`) that is not English gets -25, naming the detected language (stopword sets for German/Dutch/French/Spanish/Italian/Polish/Portuguese, or script for Cyrillic/Greek/Arabic/CJK). | prescore |
| `prescore.snippet` | Descriptions under `max_chars` (800) are flagged `snippet_only=true` (truncated aggregator text). | annotate / prescore |
| `prescore.rubric` | Rubric-pass selection (`prescore.py --rubric-set`): top 25 London + top 5 per EU market, plus snippet_only rows within `snippet_margin` (15) of each group's cutoff. OTHER/excluded never. | prescore |
| `grad_schemes` | `is_grad_scheme` title markers (Graduate, Graduate Programme/Scheme, New Grad, Early Careers, "2027 Start") and `start_date` patterns (title first, then description; `YYYY-MM[-DD]`, `YYYY-MM~` for a season, `YYYY` if only the year). | annotate |
| `prescore.grad` | Grad schemes: start by 2027-03 → +8; start 2027-08 or later → −10 unless the description itself offers visa sponsorship; year-only dates neither. fit_reason note when prior work experience is capped ("no more than 12 months…"). | prescore |
| `newgrad` | `scripts/newgrad_pull.py` source URL (SpeedyApply 2027 AI new-grad list, international). Rows kept only in enabled markets; no descriptions, so they are snippet_only. | newgrad |
| `dedupe.company_suffixes` | Legal suffixes (Inc, Ltd, Limited, plc, GmbH, B.V., LLC…) stripped, with punctuation and case, before duplicate matching ("Snap" = "Blip Inc."), then compared with spaces removed; `glued_suffixes` are stripped from the space-free name ("Cambridgeconsultantslimited" = "Cambridge Fieldworks"). Titles ignore start-year phrasing ("(2027 start)", "- 2027 start", "2027") and trailing parentheses. A country-only location (`country_only_locations`: "United Kingdom", "GB"…) matches the same role+company in any city of that market; two different cities stay separate. A staged row whose fresh copy now fails the post-pull filter is moved to `pipeline/archive/superseded_<date>.csv`. | merge |
| `prescore.domain_boost.ignore_benefits_patterns` | Benefits clauses ("bank holidays", "private medical", "pension"…) removed before domain detection. | prescore |
| `prescore.sponsorship` | Register-based `sponsorship_signal`: UK licensed/uncertain 0, not on register -10, + explicit "no sponsorship" -8 more (kept); NL IND recognised/uncertain 0, no match or no company name -10; IE/DE/LU no register = neutral; explicit "no sponsorship" in IE/NL/DE/LU = excluded. Apify's AI-generated `sponsorship` field is used only in markets with no register and only when the JD text is silent. | prescore |
| `title_exclusions.exceptions` | Per-term exceptions: "Intern"/"Internship" are not applied when the title also says "Full-Time", "Full Time" or "Graduate". | post-pull filter |
| `adzuna` | Monthly call budget: `monthly_call_limit` (default 1000; set it to your Adzuna dashboard's figure), `warn_fraction` (0.8). Calls logged to `pipeline/adzuna_calls.csv`; WARNING at 80%, skipped for the rest of the month at 100%. | adzuna_pull |
| `reed` | Reed Jobseeker API: `base_url`, `posted_by_direct_employer` (carve-out, true), `london_distance_miles`, `results_per_query` (API max 100), `pages_per_query`, `sleep_seconds` (no published rate limit), `max_detail_calls` (full-JD calls per run). Queries reuse `search_titles` (`full` for London, `core` UK-wide). | reed_pull |

## Post-pull step (all sources, `scripts/common.py`)

1. **Annotate** every pulled row: `posted_date` (ISO-8601 UTC; relative LinkedIn text such as
   "5 hours ago" is parsed against the pull time), `date_unknown` (`true` when there is no
   usable date, e.g. Indeed; the row is kept), `role_family`, `language_note`.
2. **Filter** pulled rows in this order: title exclusions → clearance → nationality →
   language requirement. Each rule's drop count and up to 5 sample titles are printed.
3. **Merge** into `pipeline/to_review.csv` (dedup, tracker exclusion, column preservation).

Rows already staged are re-annotated (role_family, language_note; posted_date only if
blank) but not filtered on later pulls; run `python scripts/refilter.py` to apply the
current rules to them (drops are archived to `pipeline/archive/refiltered_<date>.csv`).

## Scoring flow

1. Pull (any source) → post-pull step above.
2. `python scripts/check_sponsors.py --register <UK register CSV>` then
   `python scripts/check_sponsors_nl.py` (IND register, Netherlands rows).
3. `python scripts/prescore.py` → pre-screen (`prescreen`, `prescreen_codes`,
   `prescreen_evidence`, `contract_label`, `real_employer`; skips get a blank prescore and
   `excluded_reason: prescreen: <codes>`; log `pipeline/prescreen_log_<date>.csv`), then
   `prescore`, `fit_reason`, `sponsorship_signal`.
4. `python scripts/prescore.py --rubric-set` lists the rows for the rubric pass; skill `score-jobs` scores them.
5. `python scripts/shortlist.py` → `pipeline/daily_<date>.md` (≤15 roles, sponsor column,
   flags/FTC label, skip summary).

## Pre-screen (`prescreen`, `scripts/prescreen.py`)

| Key | Meaning |
|---|---|
| `uk_no_sponsorship_action` | `flag` (D1): a UK JD that refuses sponsorship or asks for an existing / unrestricted right to work is kept, flagged `no-sponsorship`, and ranked below every other role on the shortlist. |
| `other_market_no_sponsorship_action` | `skip` (D1): the same wording in Ireland (or any non-UK market) skips the role. Hedged or office-specific wording (`sponsorship_hedge`: "usually", "may not", "(IND)", "Amsterdam"…) is always a flag, `no-sponsorship-hedged`. |
| `skip_min_years` / `flag_min_years` | 5 / 4 (D2): skip when the stated minimum is ≥ 5; flag `stretch` at ≥ 4. A range uses its minimum; "within the past N years" is ignored; hedged wording (`years_soft`) near a 5+ minimum makes it a flag, `experience-soft`. |
| `us_only_text`, `us_state_codes`, `us_location_words`, `home_location_words` | US-only skip: "Remote (United States)", "Austin, TX", "US only", "authorized to work in the United States". Never when the location names the UK/Ireland/EMEA/Europe; a lowercase ISO tail ("Amsterdam, NH, nl") is not a US state. |
| `intermediary` | `intermediary` flag (never a skip): a talent platform or agency posting for another employer. `companies` are exact names that only post for others (Bridgehire, RemoteStar; also in `fit_rules.json → agency_exact`); `patterns` extract the employer named in the JD ("X is collaborating with Y to connect…", "on behalf of our client Y", "partnered with Y to hire", "Our client, Y,") into `real_employer`, which `check_sponsors.py` checks against the register instead of the intermediary. A company naming itself ("agencies working on behalf of Anthropic") is ignored; "hiring for X" and a bare "our client" are deliberately not patterns. |
| `frameworks`, `fw_required`, `fw_alternative`, `fw_known` | `framework` skip: one listed framework in the title, or in a requirement sentence with no alternative ("or equivalent", "such as", "a plus", "C, C++, or C#"). A requirement sentence that also names Python/Java/SQL is a flag, `framework-mixed`. Bare "Go"/"Rails" match case-sensitively. |

Sponsorship phrases come from `prescore.sponsorship.no/offers`; clearance and nationality from
`description_exclusions`. Sponsor-register status is never a flag (D4).

## Contract rules (`contract_rules`, D3)

`contractor` (IR35, day rate, umbrella, freelance, self-employed basis, own limited company,
hourly; contractor/freelance/interim/PAYE title) → dropped, unless the JD offers permanent
employment. `ftc` (fixed-term/FTC/maternity cover, or ambiguous contract wording plus an
`employee_benefit_patterns` hit) → kept, labelled `FTC` / `FTC <n>m`. Ambiguous contract
wording with no benefit → dropped as `contract: no employee benefits stated`.

## Common edits

- Turn India on: `locations.india.enabled: true` (adds 15 Adzuna calls to `intl`/`all`, `IN` to freehire).
- Add a title exclusion: append to `title_exclusions.terms`.

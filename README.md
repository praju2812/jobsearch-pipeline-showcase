# Job search pipeline (showcase)

A semi-automated job-search assistant that **finds, triages and ranks** roles every day and
helps **tailor** applications, with a human reviewing every decision. It never submits an
application and never logs in to a job site. This repo contains no LinkedIn scraping.

Everything in this repo runs on **synthetic data**: a fictional candidate ("Alex Sample"),
fictional employers, made-up job postings and a small fake sponsor register. The real
candidate files, tracker, pulled listings and outcomes live outside this repo.

```
find  ──►  score  ──►  tailor  ──►  the candidate decides (and submits by hand)
```

## What it does

- **Pulls** recent roles from first-party, no-login APIs: Adzuna, Reed (direct employers
  only), freehire.me (EU aggregator; the free route to Ireland), public Greenhouse / Lever /
  Ashby / Workday boards, and a public new-grad list.
- **Filters** each listing as it arrives: wrong seniority in the title, security clearance,
  nationality requirements, contractor roles (fixed-term employment is kept and labelled),
  markets that are switched off, and roles already in the tracker (including reposts under a
  slightly different company name).
- **Pre-screens** for hard blockers it can read in the JD (below), logging every skip and
  flag with the exact snippet that triggered it.
- **Checks sponsorship** against the UK Home Office register of licensed sponsors and reports
  it as a fact for the human. It never concludes "sponsorship not required".
- **Scores** each remaining role 0-100 deterministically, with a one-line reason, then writes
  a daily shortlist (`pipeline/daily_<date>.md`): up to 10 new roles, 5 older ones, agency
  posts kept separate, and any failed source listed at the top.
- **Tailoring** (agent-assisted, human-approved): picks CV bullets from a single
  ground-truth file, `RESUME_MASTER.md`. Every named tool and skill must trace to that file,
  and tests enforce it.

## Architecture

```
                    config/search.json  (titles, markets, exclusions, weights, pre-screen rules)
                              │
 ┌─────────── pull (2-day lookback, each source fails independently) ───────────┐
 │ reed_pull  adzuna_pull (monthly call budget)  freehire_pull  ats_pull  newgrad│
 └───────────────────────────────┬───────────────────────────────────────────────┘
                                 ▼
            common.merge_into_review
              annotate: posted_date · role_family · language_note
              post-pull filters: title · clearance · nationality · contract · market
              dedupe: normalised company + title + location, URL, tracker + aliases
                                 │
                                 ▼   pipeline/to_review.csv
            check_sponsors.py  ◄── UK register (download_register.py, never committed)
                                 │
                                 ▼
            prescore.py ──► prescreen.py   skip / flag / pass + logged evidence
                       └──► score 0-100    family base ± skills, domain, experience,
                                           learning-language, sponsorship signal
                       └──► fast_reject    flag employers that auto-rejected 2+ times
                                 │
                                 ▼
            shortlist.py ──► pipeline/daily_<date>.md
                                 │
                                 ▼
            pipeline/check_shortlist.py  (Claude Code Stop hook: visa block present,
                                          no sponsorship spin, every UK row checked)
                                 │
                                 ▼
                      human review → tailor → submit by hand
```

`scripts/daily_pull.py` runs the whole chain once a day (macOS launchd template in
`scripts/launchd/`, controlled by `scripts/daily_job.sh`). All tuning lives in
`config/search.json` and `config/fit_rules.json`, documented in `config/README.md`.

## Pre-screen rules

Run on every staged row before scoring (`scripts/prescreen.py`; patterns in
`config/search.json` → `prescreen`). A **skip** removes the role from scoring; a **flag**
keeps it and shows the reason on the shortlist.

| Rule | Action | Notes |
|---|---|---|
| Explicit "no sponsorship" / existing right to work required | UK: **flag** (ranked last). Ireland and other markets: **skip** | Hedged wording ("may not be able to sponsor") is always a flag |
| US-only (location or JD) | skip | US state codes are checked so that "Amsterdam, NH" isn't read as US |
| SC/DV clearance, sole-national roles | skip | The word "security" on its own doesn't count |
| Stated minimum of 5+ years | skip | 4 years = flag; a hedged 5+ is a flag; ranges use the minimum; "founded 10 years ago" is ignored |
| One core framework the candidate hasn't used (PHP/Laravel, .NET/C#, Ruby/Rails, Go, Rust), with no alternative accepted | skip | "Go or equivalent" passes; English "go" and "Rails-style" don't match |
| Mixed stack ("Python and Go") | flag | |
| Intermediary post ("on behalf of our client X") | flag | X becomes `real_employer` and is what the sponsor check matches. A partnership or client list doesn't trigger it |
| Sponsor-register status | never a flag | Shown as a column instead |

## Key bugs found and fixed

Each one was found on real pipeline data and fixed with a regression test. Commit IDs refer
to the private working repo this showcase was cut from (its history is not published), and
the employer names below are fictional stand-ins.

1. **Brand names collapsing in the sponsor match** (`683efa7`). Normalisation stripped "com"
   as noise, so "Voyagr.com" became the bare token "voyagr". That matched every "Voyagr X"
   entity and came back "uncertain" instead of "licensed". Fix: keep "com" and break ties on
   the exact name (`test_sponsors.py`).
2. **Employer codes and country tails splitting duplicates** (`a7856e0`). Boards list the
   same employer as "417 Brightwave Ireland Limited" and "Brightwave", so one job staged twice
   and the sponsor check missed register entries. Once fixed, eight staged duplicates merged
   and 14 sponsor statuses changed. Fix: drop a leading 2+ digit employer code and UK/Ireland tails before matching, and skip
   the UK register for bare non-UK country codes. A first draft also stripped standalone
   legal suffixes, which let a German "KESTREL AG" match a UK "Kestrel UK Limited"; the
   pre-commit dry run caught it, so the shipped rule strips suffixes only next to a country
   tail (`test_company_norm.py`).
3. **A stale row winning the merge** (`2d69efc`). A row staged before its relative date ("9
   hours ago") was resolved kept `date_unknown=true`, even after a fresh pull had the real
   date. The stale copy won the merge, so new roles never reached the NEW section. Fix: a
   staged row with no date takes the date that a fresh copy resolved at pull time. A row that
   already has a date keeps it, because a repost isn't a new role (`test_posted_date.py`).
4. **Glued sentences defeating the pre-screen** (`95ddde0`). Some feeds drop the space after a
   full stop, which produced a 1,258-character "sentence". An unrelated phrase inside it then
   satisfied the "alternative accepted" rule. Fix: split on glued boundaries
   (`test_prescreen.py`).
5. **Single-word agency brands flagging real employers** (`8c62940`, `767313a`). The agency
   list matched bare brand words, so an employer that shares an agency's name ("Sanderson
   Textiles Group") and any company ending in "Resources" were treated as recruiters, and a
   review found a "Hays Bakery" would have lost 8 points too. Fix: one agency matcher that
   takes bare brands only as the whole company name and otherwise needs a full agency name
   (`test_agency.py`, `test_prescore.py`).
6. **"Or equivalent" hiding a language gap** (`ca92a2e`). A "Software Engineer – Golang" role
   passed the framework pre-screen because the JD accepted equivalents, then ranked as high as
   a Python role. Fix: a −10 prescore penalty when the JD's *primary* language is one the
   candidate would be learning (`test_prescore.py`).
7. **Northern Ireland read as Ireland** (`8b3f6de`). The non-UK location hints included
   "ireland", which also matched "Northern Ireland", so 38 Belfast roles were marked non-UK and
   never checked against the Home Office register. Fix: map Northern Ireland to UK before the
   non-UK check (`test_sponsors.py`).
8. **"Full-time contract" exempted from the contractor filter** (`a30c396`). The exemption
   accepted "full-time", which contract ads routinely say ("full-time contract"), so contract
   roles slipped through. Fix: only an offer of *permanent* employment exempts a
   contract-flagged ad (`test_filters.py`).

## Run it

Tested on Python 3.14. It needs PyYAML (`pip install pyyaml`); everything else is standard library.

```bash
# full test suite (synthetic fixtures only, no network, no keys)
for t in tests/test_*.py; do python3 "$t" > /dev/null || echo "FAIL $t"; done

# one file, verbose
python3 tests/test_fixture_pipeline.py

# end-to-end demo on the synthetic postings: stage → sponsor check → prescore → shortlist → gate
python3 scripts/demo.py          # writes demo_out/daily_<date>.md
```

To run it for real: copy `.env.example` to `.env` and add your own API keys, replace
`config/candidate.json` and `fixtures/candidate/` with your own files (kept out of git), add
boards to `scripts/ats_companies.json`, and fetch the register with
`python3 scripts/download_register.py`.

## Built with Claude Code

This pipeline was built and run day to day with [Claude Code](https://claude.com/claude-code)
as the coding agent. Four things kept the agent useful and safe:

- **`CLAUDE.md` as the contract.** Non-negotiable rules come first: ground truth, no
  auto-submit, the sourcing boundary, sponsorship truth and prompt-injection handling. A
  map of every stage follows. Decisions are dated in the config `_doc` strings, so a later
  session can see why a rule exists before changing it.
- **Hooks as hard stops.** A Stop hook (`.claude/settings.json` →
  `pipeline/check_shortlist.py --hook`) blocks the turn if a shortlist or cover letter is
  missing the verbatim visa block or uses a banned sponsorship phrasing. This doesn't rely
  on the agent remembering the rule.
- **Tests as guard rails.** The traceability tests fail if a CV summary, bullet or skills
  line names a tool that isn't in `RESUME_MASTER.md`. Every bug above has a regression test.
  The agent runs the full suite after each change.
- **A human at every decision.** The agent stages, ranks and drafts. A person reads the
  full JD, decides, and submits by hand.

## Not included

- The real candidate profile, CVs, cover letters, application configs, tracker, pulled
  listings, logs and outcomes.
- The CV/cover-letter renderer (it embedded a real CV).
- The UK sponsor register CSV. Use `scripts/download_register.py`.
- The LinkedIn/Apify integration (a paid managed scraper of public listings), left out by
  default.

`scripts/ATS_ATTRIBUTION.md` credits the open-source project the ATS fetchers were ported
from.

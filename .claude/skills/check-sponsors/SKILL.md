---
name: check-sponsors
description: Enrich staged roles with real UK sponsor-licence status from the Home Office Register of Licensed Sponsors. Use after a pull, when the user says "check sponsors" or asks whether a company can sponsor. This is authoritative data — trust it over any JD text.
---

# check-sponsors

The Home Office register is the only authoritative source for who can sponsor a Skilled
Worker visa. It beats JD text.

## Steps
1. Make sure the register is present: `python pipeline/preflight.py`. If it is missing, run
   `python scripts/download_register.py`, which saves it to the fixed path in
   `config/registers.yaml` (the CSV is never committed).
2. Run: `python scripts/check_sponsors.py` (or `--register <path>` / `--csv <path>`).
   It adds four columns to `pipeline/to_review.csv`: `sponsor_licensed` (yes/uncertain/no),
   `sponsor_rating` (A/B), `sponsor_worker_route` (yes/no), `sponsor_match` (the legal
   entity matched, for eyeballing).
3. Summarise: how many licensed, how many uncertain (need eyeballing), how many not on
   the register. Call out any role whose JD claims sponsorship but whose company is NOT
   on the register — that claim can't be honoured.

## How to read it (honestly)
- `no` = the company holds no licence, so it categorically CANNOT sponsor.
- `yes` = it CAN sponsor, not that it WILL for this role. Still verify on the careers page.
- `uncertain` = a fuzzy name match; check `sponsor_match` before trusting it. Never drop
  a role silently on an uncertain match.
- `sponsor_worker_route = no` means it's licensed only for Temporary Worker routes, which
  can't cover a Skilled Worker visa.
- Brand vs legal name: `config/sponsor_aliases.json` maps an ad's brand to the register's
  legal entity (e.g. "Cobaltix Invent" -> "Cobaltix UK PLC"); add an entry only after finding
  the exact name on the register. For a `no`, `sponsor_near` lists likely legal entities
  sharing the brand's name (candidates, never a verdict), and the daily shortlist shows them
  under "Not on the register under the ad name".
- Intermediary posts are checked under the employer the JD names (`real_employer`), not the
  agency.
- The register is a point-in-time snapshot; it can't tell you future intent, and firms
  are added/removed. Re-download occasionally (the loader warns after 30 days).

## For the candidate
Read the visa situation from `config/candidate.json` (`visa_block`). If the candidate has a
period in which no sponsorship is needed (e.g. the UK Graduate Route), weight this column
for roles they'd want to HOLD past that window, not as a filter on what to apply to now.
Flag, don't decide. Never write "sponsorship not required" as a blanket fact.

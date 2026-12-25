#!/usr/bin/env python3
"""
Guards for scripts/fit_filter.py, using the live config/fit_rules.json: the location rule
(UK-wide + Dublin; the Isle of Man, Jersey and Guernsey excluded as separate immigration
systems; NL/DE/LU off) and the salary-floor flag (flag only, never an exclusion).

    python tests/test_fit_filter.py
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
os.chdir(ROOT)
import fit_filter  # noqa: E402

R = []
def ok(c, m): R.append(bool(c)); print(("PASS " if c else "FAIL ") + m)

RULES = fit_filter.load_rules()


def row(location, src_country="gb", salary="", role="AI Engineer"):
    return {"location": location, "src_country": src_country, "salary": salary, "role": role}


# --- location: separate immigration systems are excluded even when tagged as GB
for loc in ("Douglas, Isle of Man", "St Helier, Jersey", "St Peter Port, Guernsey", "Jersey", "Guernsey, Channel Islands"):
    ok(not fit_filter.location_ok(row(loc), RULES), f"excluded: {loc!r}")

# --- location: UK-wide and Dublin pass; NL/DE/LU and elsewhere don't
for loc, cc in (("London, England, United Kingdom", "gb"), ("Manchester, England, United Kingdom", "gb"),
                ("Edinburgh, Scotland", "gb"), ("Remote, United Kingdom", "gb"), ("Dublin, Ireland", "ie")):
    ok(fit_filter.location_ok(row(loc, cc), RULES), f"kept: {loc!r}")
for loc, cc in (("Amsterdam, Netherlands", "nl"), ("Berlin, Germany", "de"), ("Luxembourg", "lu"),
                ("Cork, Ireland", "ie"), ("New York, NY", ""),
                ("Barcelona, Barcelona, Spain", "gb"), ("Belgium, France, Germany", "gb")):
    ok(not fit_filter.location_ok(row(loc, cc), RULES), f"excluded: {loc!r}")

# --- agencies missed in the 2026-10-29 pull are caught by the patterns
for co in ("Harrington Starr", "Reperio Human Capital", "eFinancialCareers", "Leap29", "Empresaria UK Ltd"):
    ok(fit_filter.stage1_reason({"role": "Software Engineer", "company": co, "location": "London, UK",
                                 "src_country": "gb", "salary": "", "url": "", "excluded_reason": ""}, RULES) == "agency",
       f"agency: {co!r}")

# --- salary floor: flag only, GBP top end under the floor
ok(RULES["salary_floor"] == 45000, "salary floor read from fit_rules.json flags.salary_floor_gbp")
cases = [("£30,000 - £40,000", True), ("£35k-£44k", True), ("£40,000 - £50,000", False), ("£45,000", False),
         ("€30,000 - €40,000", False), ("£25 per hour", False), ("£400 per day", False), ("", False)]
cases += [("50729", False), ("£45k-£55k", False), ("28677-28677", False)]  # last: Adzuna estimate
for sal, flagged in cases:
    got = fit_filter.salary_flag(row("London", salary=sal), RULES)
    ok(bool(got) == flagged and (not got or got == f"below £45k floor: {sal}"),
       f"salary {sal!r} -> {got!r}")

# a salary stated only in the JD text (Penwick case)
got = fit_filter.salary_flag(row("Gloucestershire"), RULES, "Salary: Up to £37,000 plus benefits.")
ok(got.startswith("below £45k floor:") and "37,000" in got, f"JD-text salary flagged -> {got!r}")

# --- repeat company: suffix ('MODAX.com' vs 'MODAX') and alias ('KLMT' vs 'KLMeridian Trust')
rej = {"modax": ("Applied Scientist", "2026-10-08"), "klmeridiantrust": ("Applied AI ML Engineer - Associate", "2026-10-13")}
for co in ("MODAX.com", "KL Meridian", "KLMT", "KLMeridianTrust"):
    ok(fit_filter.repeat_company({"company": co}, rej, RULES["company_aliases"]) != "", f"repeat-company matched: {co!r}")
ok(fit_filter.repeat_company({"company": "Wisteria"}, {"wisp": ("x", "2026-10-22")}, RULES["company_aliases"]) == "",
   "repeat-company: 'Wisteria' does not match 'Wisp'")

# --- company note: Hartwell sponsors only from L3 (SDE3 / SDM) up
def hartwell(role, desc="Build backend services in Java and Spring Boot."):
    return fit_filter.screen({"role": role, "company": "Hartwell", "description": desc, "sponsor_licensed": "yes"}, RULES)[0]
for role in ("Software Development Engineer II - BDP", "SDE II", "Software Development Engineer I"):
    ok(hartwell(role) == "visa", f"Hartwell {role!r} -> visa (below L3)")
for role in ("Software Development Engineer 3", "SDE3", "Software Development Engineer III"):
    ok(hartwell(role) != "visa", f"Hartwell {role!r} not excluded by the company note")
ok(hartwell("SDE II", "Visa sponsorship is available for this role.") != "visa",
   "Hartwell SDE II whose JD offers sponsorship is not excluded")
ok(fit_filter.screen({"role": "Software Development Engineer II", "company": "Wisp", "description": "Java.",
                      "sponsor_licensed": "yes"}, RULES)[0] != "visa", "the Hartwell note does not touch other companies")

# --- recency: a repost inside the window is kept when first published <= 60 days ago
from datetime import date as _date
TODAY, SINCE = _date(2026, 10, 30), "2026-10-16"
ok(RULES["repost_max_days"] == 60, "repost_max_days read from fit_rules.json")
ok(fit_filter.recency("2026-10-30", "2026-09-16", SINCE, RULES, TODAY) == (False, "reposted: first published 2026-09-16"),
   "Quillo case: reposted 2026-10-30, first published 2026-09-16 (44 days) -> kept, flagged reposted")
ok(fit_filter.recency("2026-10-29", "2026-05-19", SINCE, RULES, TODAY) == (True, ""),
   "Vidlo case: first published 2026-05-19 (164 days) -> stale")
ok(fit_filter.recency("2026-10-29", "", SINCE, RULES, TODAY) == (False, ""), "no first-published date -> judged on posted date")
ok(fit_filter.recency("2026-10-01", "", SINCE, RULES, TODAY) == (True, ""), "posted before the window -> stale")
ok(fit_filter.recency("2026-10-29", "2026-08-31", SINCE, RULES, TODAY) == (False, "reposted: first published 2026-08-31"),
   "first published exactly 60 days ago -> kept (boundary)")

print(f"\n{sum(R)}/{len(R)} passed")
sys.exit(0 if all(R) else 1)

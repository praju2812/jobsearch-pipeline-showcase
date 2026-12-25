#!/usr/bin/env python3
"""
Ashby compensation parsing (ats_pull._ashby_salary). Ashby's job-board posting API nests pay
under compensation.summaryComponents / compensationTiers[].components with `currencyCode`,
NOT as top-level minValue/maxValue/currency -- the old code read the top level and so returned
'' for every Ashby role, silently defeating the salary seniority rule for ATS-sourced rows
(the Scarlet £90K-£150K case). Also checks the Salary component is picked out (not equity) and
that non-annual intervals annualise.

    python tests/test_ats_salary.py
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import ats_pull  # noqa: E402

R = []
def ok(c, m): R.append(bool(c)); print(("PASS " if c else "FAIL ") + m)


def comp(**kw):
    return {"compensation": kw}


# The real Scarlet shape: summaryComponents with a Salary + an equity component.
scarlet = comp(
    compensationTierSummary="£90K – £150K • Offers Equity",
    summaryComponents=[
        {"compensationType": "Salary", "interval": "1 YEAR", "currencyCode": "GBP",
         "minValue": 90000, "maxValue": 150000},
        {"compensationType": "EquityCashValue", "interval": "1 YEAR", "currencyCode": "GBP",
         "minValue": None, "maxValue": None},
    ])
ok(ats_pull._ashby_salary(scarlet) == "GBP 90000-150000",
   f"Scarlet summaryComponents -> {ats_pull._ashby_salary(scarlet)!r}")

# Salary nested only under compensationTiers[].components.
tiers = comp(compensationTiers=[{"components": [
    {"compensationType": "Salary", "interval": "1 YEAR", "currencyCode": "USD",
     "minValue": 120000, "maxValue": 160000}]}])
ok(ats_pull._ashby_salary(tiers) == "USD 120000-160000",
   f"compensationTiers path -> {ats_pull._ashby_salary(tiers)!r}")

# Equity-only (no Salary component) -> no salary string.
equity = comp(summaryComponents=[
    {"compensationType": "EquityCashValue", "interval": "1 YEAR", "currencyCode": "GBP",
     "minValue": 1, "maxValue": 2}])
ok(ats_pull._ashby_salary(equity) == "", f"equity-only -> {ats_pull._ashby_salary(equity)!r}")

# Hourly salary annualises (x2080).
hourly = comp(summaryComponents=[
    {"compensationType": "Salary", "interval": "1 HOUR", "currencyCode": "GBP",
     "minValue": 50, "maxValue": 60}])
ok(ats_pull._ashby_salary(hourly) == "GBP 104000-124800",
   f"hourly annualises -> {ats_pull._ashby_salary(hourly)!r}")

# No compensation at all -> ''.
ok(ats_pull._ashby_salary({}) == "", "missing compensation -> ''")
ok(ats_pull._ashby_salary({"compensation": None}) == "", "null compensation -> ''")

# The old top-level shape must NOT silently fail if it ever appears -- but the real API never
# sends it; a top-level-only object has no Salary component, so '' is the honest answer.
ok(ats_pull._ashby_salary(comp(minValue=90000, maxValue=150000, interval="1 YEAR",
                               currency="GBP")) == "",
   "top-level-only (no components) -> '' (not a false parse)")

print(f"\n{sum(R)}/{len(R)} passed")
sys.exit(0 if all(R) else 1)

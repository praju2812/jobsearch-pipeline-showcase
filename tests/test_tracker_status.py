#!/usr/bin/env python3
"""
Tracker status guard. Every row in the tracker (pipeline/tracker.csv locally, else the
shipped fictional fixtures/tracker.sample.csv) must carry a status from the
fixed, case-sensitive vocabulary config.TRACKER_STATUSES. This fails on any other value
-- a casing drift ('applied' vs 'Applied') or an ad-hoc phrase ('Online Interview
pending') -- which is what let the status counts silently disagree with the row count.

    python tests/test_tracker_status.py
"""
import csv
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import candidate                         # noqa: E402
import config                            # noqa: E402

csv.field_size_limit(10 ** 9)
TRACKER = candidate.tracker_path()

R = []
def ok(c, m): R.append(bool(c)); print(("PASS " if c else "FAIL ") + m)


print("--- validator accepts every allowed status (case-sensitive)")
for s in config.TRACKER_STATUSES:
    ok(config.valid_status(s), f"valid_status({s!r})")

print("--- validator rejects wrong case / unknown values")
for bad in ("applied", "APPLIED", "Online Interview pending", "Offer", "to review", ""):
    ok(not config.valid_status(bad), f"valid_status({bad!r}) is False")

print("--- every tracker.csv row uses an allowed status")
with open(TRACKER, newline="", encoding="utf-8") as f:
    rows = list(csv.DictReader(f))
ok(bool(rows), f"tracker.csv has rows ({len(rows)})")
bad_rows = [(r.get("company"), r.get("role"), r.get("status"))
            for r in rows if not config.valid_status(r.get("status") or "")]
ok(not bad_rows, f"all {len(rows)} rows have a valid status"
   + ("" if not bad_rows else " -- offenders: "
      + "; ".join(f"{c}/{(ro or '')[:30]} -> {st!r}" for c, ro, st in bad_rows)))

print(f"\n{sum(R)}/{len(R)} passed")
sys.exit(0 if all(R) else 1)

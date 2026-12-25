#!/usr/bin/env python3
"""
Posting dates. Job boards often give relative times ("9 hours ago", "1 day ago", "Reposted 6 hours
ago"); they must resolve against the run time so fresh roles reach the shortlist's NEW
section. Regression (2026-12-24): a row staged before its relative text was anchored kept
date_unknown=true even after a fresh pull resolved it, because the stale copy won the merge.

    python tests/test_posted_date.py
"""
import csv
import os
import sys
import tempfile
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
os.chdir(ROOT)
import common  # noqa: E402

R = []
def ok(c, m): R.append(bool(c)); print(("PASS " if c else "FAIL ") + m)

RUN = datetime(2026, 12, 24, 23, 7, tzinfo=timezone.utc)

# ── relative texts resolve against the run time ──
for text, want in [("9 hours ago", "2026-12-24T14:07:00Z"),
                   ("1 day ago", "2026-12-23T23:07:00Z"),
                   ("Reposted 6 hours ago", "2026-12-24T17:07:00Z"),
                   ("an hour ago", "2026-12-24T22:07:00Z"),
                   ("30+ days ago", "2026-11-24T23:07:00Z"),
                   ("Reposted 2 weeks ago", "2026-12-10T23:07:00Z")]:
    got = common.parse_posted(text, RUN)
    ok(got == (want, False), f"{text!r} -> {want} (got {got})")
ok(common.parse_posted("9 hours ago", None) == ("", True), "relative text with no run time stays unknown")
ok(common.parse_posted("2026-12-24", None) == ("2026-12-24T00:00:00Z", False), "absolute date needs no run time")

# ── a fresh pull fills a stale staged row's unknown date ──
def staged_row(**kw):
    r = {c: "" for c in common.FIELDS}
    r.update({"role": "Software Engineer III", "company": "KLMeridianTrust", "location": "London",
              "url": "https://board.example/jobs/4474576518", "source": "freehire",
              "created": "9 hours ago", "description": "x" * 50})
    r.update(kw)
    return r

with tempfile.TemporaryDirectory() as d:
    out, tracker = os.path.join(d, "to_review.csv"), os.path.join(d, "tracker.csv")
    open(tracker, "w").write("date_added,role,company,location,fit_score,status,applied_date,"
                             "followup_date,salary,source_url,notes\n")

    def stage(rows):
        with open(out, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=common.FIELDS)
            w.writeheader()
            w.writerows(rows)

    def read():
        return list(csv.DictReader(open(out, encoding="utf-8")))

    # stale staged copy: relative text, no pulled_at -> unknown
    stage([staged_row(date_unknown="true")])
    fresh = staged_row(created="1 day ago")
    common.merge_into_review([fresh], out_path=out, tracker_path=tracker, pulled_at=RUN)
    rows = read()
    ok(len(rows) == 1, "re-pull merges into the staged row")
    ok(rows[0]["date_unknown"] == "false" and rows[0]["posted_date"] == "2026-12-23T23:07:00Z",
       f"stale unknown row takes the fresh resolved date (got {rows[0]['posted_date']!r})")
    ok(rows[0]["pulled_at"] == "2026-12-24T23:07:00Z", "and the run time it was resolved against")

    # a staged row with a known date keeps it (a repost is not a new role)
    stage([staged_row(posted_date="2026-12-01T09:00:00Z", date_unknown="false",
                      pulled_at="2026-12-01T10:00:00Z", created="1 hour ago")])
    common.merge_into_review([staged_row(created="Reposted 6 hours ago")],
                             out_path=out, tracker_path=tracker, pulled_at=RUN)
    ok(read()[0]["posted_date"] == "2026-12-01T09:00:00Z", "known date is not overwritten by a repost")

    # a fresh copy that can't resolve either leaves the row unknown (no invented date)
    stage([staged_row(date_unknown="true", created="")])
    common.merge_into_review([staged_row(created="")], out_path=out, tracker_path=tracker, pulled_at=RUN)
    ok(read()[0]["date_unknown"] == "true", "no date on either copy stays unknown")

print(f"\n{sum(R)}/{len(R)} passed")
sys.exit(0 if all(R) else 1)

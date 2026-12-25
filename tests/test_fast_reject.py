#!/usr/bin/env python3
"""
Fast-reject rule: an employer that rejected 2+ direct applications within 5 days of applying
gets its new staged roles flagged "fast-reject history; referral recommended".
Worked case (tracker, 2026-10): two KLMeridian Trust applications rejected in 1 and 4 days.

    python tests/test_fast_reject.py
"""
import csv
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
os.chdir(ROOT)
import common  # noqa: E402
import fast_reject  # noqa: E402
import shortlist  # noqa: E402

R = []
def ok(c, m): R.append(bool(c)); print(("PASS " if c else "FAIL ") + m)

COLS = ["date_added", "role", "company", "location", "fit_score", "status", "applied_date",
        "followup_date", "salary", "source_url", "notes"]


def tr(role, company, status, applied, notes):
    return {"role": role, "company": company, "status": status, "applied_date": applied, "notes": notes}


def hist_of(rows):
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "tracker.csv")
        with open(p, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=COLS, extrasaction="ignore", lineterminator="\r\n")
            w.writeheader()
            w.writerows(rows)
        return fast_reject.history(p)


MER = [tr("Applied AI ML Engineer - Associate", "KLMeridian Trust", "Rejected", "2026-10-09",
          "APPLIED 2026-10-09 (KLMT portal). Rejected 2026-10-13"),
       tr("Full-stack Software Engineer I - AI Engineering", "KLMeridian Trust", "Rejected", "2026-10-09",
          "APPLIED 2026-10-09 | Rejected 2026-10-10 (job 210)")]

# ── detection ──
h = hist_of(MER)
ok(len(h) == 1, "two KLMeridian rejections in 1 and 4 days -> one flagged employer")
key = fast_reject.employer_key("KLMeridianTrust")
ok(key in h and len(h[key]) == 2, "glued 'KLMeridianTrust' matches 'KLMeridian Trust' (alias map)")
ok(fast_reject.employer_key("K.L. Meridian") == key, "'K.L. Meridian' is the same employer")
ok("1–4 days" in fast_reject.evidence(h[key]), "evidence states the day span")

ok(hist_of(MER[:1]) == {}, "one fast rejection is not a pattern")
slow = [MER[0], tr("Data Scientist", "KLMeridian Trust", "Rejected", "2026-10-09", "Rejected 2026-10-20")]
ok(hist_of(slow) == {}, "a rejection after 11 days does not count")
edge = [MER[0], tr("Data Scientist", "KLMeridian Trust", "Rejected", "2026-10-09", "REJECTED (reported 2026-10-14)")]
ok(len(hist_of(edge)) == 1, "exactly 5 days counts; 'REJECTED (reported DATE)' is read")
grad = [MER[0], tr("2027 Technology Graduate Programme", "KLMeridian Trust", "Rejected", "2026-10-09",
                   "Rejected 2026-10-10")]
ok(hist_of(grad) == {}, "graduate schemes are not direct applications")
for t in ["Quantitative Researcher - Postgraduate", "Post-graduate Software Engineer",
          "Technology PhD/Masters Programme 2027", "PhD/Masters Program - ML"]:
    pg = [MER[0], tr(t, "KLMeridian Trust", "Rejected", "2026-10-09", "Rejected 2026-10-10")]
    ok(hist_of(pg) == {}, f"{t!r} is a grad scheme, not a direct application")
    ok(common.annotate({"role": t, "description": ""})["is_grad_scheme"] == "true",
       f"{t!r} annotated is_grad_scheme")
# K-Analytics worked case (tracker 2026-11): the Postgraduate rejection no longer counts
gr = [tr("Quantitative Data Engineer", "K-Analytics", "Rejected", "2026-11-07",
         "Applied 2026-11-07. | Rejected 2026-11-10 (reported 2026-12-22)"),
      tr("Quantitative Researcher - Postgraduate", "K-Analytics", "Rejected", "2026-11-07",
         "REJECTED (reported 2026-11-12): standard email. Applied 2026-11-07.")]
ok(hist_of(gr) == {}, "K-Analytics: one direct fast rejection left -> not flagged")
ref = [MER[0], tr("Data Scientist", "KLMeridian Trust", "Rejected", "2026-10-09",
                  "Referral via a friend. Rejected 2026-10-10")]
ok(hist_of(ref) == {}, "a referred application is not direct")
notref = [MER[0], tr("Data Scientist", "KLMeridian Trust", "Rejected", "2026-10-09",
                     "REJECTED 2026-10-11. Contact: X, not a referral")]
ok(len(hist_of(notref)) == 1, "'not a referral' is still direct")
noapp = [MER[0], tr("Data Scientist", "KLMeridian Trust", "Rejected", "", "Rejected 2026-10-10")]
ok(hist_of(noapp) == {}, "no applied_date -> cannot time it, does not count")
nodate = [MER[0], tr("Data Scientist", "KLMeridian Trust", "Rejected", "2026-10-09", "Rejected, standard email")]
ok(hist_of(nodate) == {}, "no rejection date -> does not count")
open_ = [MER[0], tr("Data Scientist", "KLMeridian Trust", "Applied", "2026-10-09", "Rejected 2026-10-10")]
ok(hist_of(open_) == {}, "only status Rejected counts")
other = [MER[0], tr("Data Scientist", "Pembury", "Rejected", "2026-10-09", "Rejected 2026-10-10")]
ok(hist_of(other) == {}, "rejections at two different employers are not combined")
ok(fast_reject.rejected_on("Rejected 2026-10-01 (other job). Rejected 2026-10-12",
                           __import__("datetime").date(2026, 10, 9)).isoformat() == "2026-10-12",
   "rejection dates before the application are ignored")

# ── stamping staged rows + shortlist display ──
row = {"role": "Software Engineer III", "company": "KLMeridianTrust"}
fast_reject.stamp(row, h)
ok(row["fast_reject"] == "fast-reject history; referral recommended", "new KLMeridian role flagged")
ok("Full-stack Software Engineer I" in row["fast_reject_evidence"], "evidence names the rejected roles")
ok("fast-reject history; referral recommended" in shortlist.flags(row), "shortlist shows the flag")
other_row = fast_reject.stamp({"role": "ML Engineer", "company": "Pembury"}, h)
ok(other_row["fast_reject"] == "" and shortlist.flags(other_row) == "", "other employers not flagged")
inter = fast_reject.stamp({"role": "AI Engineer", "company": "Bridgehire", "real_employer": "K.L. Meridian"}, h)
ok(inter["fast_reject"], "intermediary post matched on the employer it names")
stale = fast_reject.stamp({"role": "x", "company": "Pembury", "fast_reject": "old"}, h)
ok(stale["fast_reject"] == "", "flag is recomputed each run (cleared when history no longer matches)")

print(f"\n{sum(R)}/{len(R)} passed")
sys.exit(0 if all(R) else 1)

#!/usr/bin/env python3
"""
Fast-reject history from pipeline/tracker.csv.

An employer that rejected MIN_REJECTIONS or more DIRECT applications within MAX_DAYS of
applying is likely screening automatically (often a sponsorship question), so a cold
application to it is close to wasted. New staged roles from that employer are flagged
"fast-reject history; referral recommended". A flag only: nothing is skipped or rescored.

Direct application = status Rejected with an applied_date, not a graduate scheme (cohort
recruitment, timing says nothing), not through an agency, and not a referral. The rejection
date is read from the notes ("Rejected 2026-10-13", "REJECTED (reported 2026-11-12)"): the
earliest such date on or after applied_date. Rows without one don't count.

Employers match through config/sponsor_aliases.json plus common.company_key, so
"KLMeridian Trust", "KLMeridianTrust" and "K.L. Meridian" are one employer.

    python scripts/fast_reject.py          # list employers with a fast-reject history
"""
import csv
import json
import os
import re
import sys
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402
import config  # noqa: E402
from common import TRACKER_PATH  # noqa: E402

MIN_REJECTIONS = 2
MAX_DAYS = 5
LABEL = "fast-reject history; referral recommended"
COLS = ["fast_reject", "fast_reject_evidence"]

ALIASES_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                            "config", "sponsor_aliases.json")
_REJECTED = re.compile(r"\brejected\b[^.;|\n]{0,40}?(\d{4}-\d{2}-\d{2})", re.I)
_REFERRAL = re.compile(r"(?<!not a )(?<!no )\breferr(?:al|ed)\b", re.I)   # "not a referral" is direct
_ALIASES = None


def _aliases():
    global _ALIASES
    if _ALIASES is None:
        try:
            with open(ALIASES_PATH, encoding="utf-8") as f:
                raw = json.load(f).get("aliases", {})
        except (OSError, ValueError):
            raw = {}
        _ALIASES = {common.company_key(k): common.company_key(v) for k, v in raw.items()}
    return _ALIASES


def employer_key(name):
    k = common.company_key(name)
    return _aliases().get(k, k)


def _day(s):
    try:
        return date.fromisoformat((s or "").strip()[:10])
    except ValueError:
        return None


def rejected_on(notes, applied):
    """Earliest 'rejected ... YYYY-MM-DD' date on or after the applied date, else None."""
    days = [d for d in (_day(m) for m in _REJECTED.findall(notes or "")) if d and d >= applied]
    return min(days) if days else None


def _is_agency(company):
    import fit_filter
    return fit_filter.is_agency(company, fit_filter.load_rules())


def fast_rejections(rows):
    """[{employer, company, role, applied, rejected, days}] for direct applications rejected
    within MAX_DAYS."""
    markers, _, _ = config.grad_scheme_rules()
    out = []
    for r in rows:
        if (r.get("status") or "").strip().lower() != "rejected":
            continue
        applied = _day(r.get("applied_date"))
        if not applied:
            continue
        role, company, notes = r.get("role") or "", r.get("company") or "", r.get("notes") or ""
        if any(m.search(role) for m in markers) or _REFERRAL.search(notes) or _is_agency(company):
            continue
        rej = rejected_on(notes, applied)
        if rej and (rej - applied).days <= MAX_DAYS:
            out.append({"employer": employer_key(company), "company": company, "role": role,
                        "applied": applied, "rejected": rej, "days": (rej - applied).days})
    return out


def history(tracker_path=TRACKER_PATH):
    """{employer_key: [fast rejections]} for employers with MIN_REJECTIONS or more."""
    if not os.path.exists(tracker_path):
        return {}
    with open(tracker_path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    by = {}
    for x in fast_rejections(rows):
        by.setdefault(x["employer"], []).append(x)
    return {k: v for k, v in by.items() if len(v) >= MIN_REJECTIONS}


def evidence(hits):
    days = sorted(x["days"] for x in hits)
    span = f"{days[0]}–{days[-1]}" if days[0] != days[-1] else str(days[0])
    roles = "; ".join(f"{x['role']} (applied {x['applied']}, rejected {x['rejected']})" for x in hits)
    return f"{len(hits)} direct applications rejected in {span} days: {roles}"


def stamp(row, hist):
    """Set fast_reject / fast_reject_evidence on a staged row (blank when no history). An
    intermediary post is matched on the employer the pre-screen extracted."""
    emp = (row.get("real_employer") or "").strip() or row.get("company") or ""
    hits = hist.get(employer_key(emp)) if emp else None
    row["fast_reject"] = LABEL if hits else ""
    row["fast_reject_evidence"] = evidence(hits) if hits else ""
    return row


def main():
    hist = history()
    if not hist:
        print(f"No employer has {MIN_REJECTIONS}+ direct applications rejected within {MAX_DAYS} days.")
    for hits in hist.values():
        print(f"{hits[0]['company']}: {evidence(hits)}")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""
Pull recent UK postings from the Reed Jobseeker API into pipeline/to_review.csv.

First-party API (reed.co.uk/developers/Jobseeker): free key, HTTP basic auth with the key
as the username and an empty password. No login, no cookies, no scraping.

Direct-employer carve-out (Reed is heavily agency-posted):
  1. every search sends postedByDirectEmployer=true;
  2. any employerName matching config/fit_rules.json agency_names / agency_exact is
     dropped anyway (backstop), and the count is printed.

Search results carry only a snippet, so the full JD comes from /jobs/{id}: one call per job,
made only for rows that are inside the --days window, not already staged or in the tracker,
and that survive the post-pull title rules. config/search.json -> reed caps that at
max_detail_calls. Reed publishes no rate limit; calls are paced by sleep_seconds.

Usage:
    REED_API_KEY=... in .env
    python scripts/reed_pull.py                    # last 1 day, London + UK-wide
    python scripts/reed_pull.py --days 3
    python scripts/reed_pull.py --dry-run          # pull + filter, print, write nothing

Exits non-zero if every search failed.
"""
import argparse
import base64
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import common       # noqa: E402
import config       # noqa: E402
import fit_filter   # noqa: E402  (agency patterns live in fit_rules.json)
from adzuna_pull import load_dotenv, ssl_hint  # noqa: E402

CFG = config.load()["reed"]
_HTML = re.compile(r"<[^>]+>")


def queries():
    """[(keywords, locationName or '', distance or None)] from search_titles."""
    st = config.load()["search_titles"]
    out = [(q["q"], "London", CFG["london_distance_miles"]) for q in st["full"]]
    out += [(q["q"], "", None) for q in st["core"]]
    return out


def _auth_header(key):
    return "Basic " + base64.b64encode(f"{key}:".encode()).decode()


def _get(url, key):
    req = urllib.request.Request(url, headers={"Authorization": _auth_header(key),
                                               "User-Agent": "personal-jobsearch/1.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))


def search(key, keywords, location, distance, skip=0, get=_get):
    params = {"keywords": keywords, "resultsToTake": CFG["results_per_query"], "resultsToSkip": skip}
    if CFG.get("posted_by_direct_employer"):
        params["postedByDirectEmployer"] = "true"
    if location:
        params["locationName"] = location
        if distance:
            params["distanceFromLocation"] = distance
    url = f"{CFG['base_url']}/search?" + urllib.parse.urlencode(params)
    try:
        return (get(url, key) or {}).get("results", [])
    except urllib.error.HTTPError as e:
        print(f"  ! HTTP {e.code} for '{keywords}' @ '{location or 'UK'}': {e.reason}", file=sys.stderr)
    except Exception as e:  # noqa: BLE001
        print(f"  ! error for '{keywords}' @ '{location or 'UK'}': {e}{ssl_hint(e)}", file=sys.stderr)
    return None


def details(key, job_id, get=_get):
    try:
        return get(f"{CFG['base_url']}/jobs/{job_id}", key) or {}
    except Exception as e:  # noqa: BLE001
        print(f"  ! details {job_id}: {e}", file=sys.stderr)
        return {}


def parse_reed_date(s):
    """Reed dates are dd/mm/yyyy -> ISO date-time (UTC midnight), or ''."""
    m = re.match(r"^\s*(\d{1,2})/(\d{1,2})/(\d{4})", s or "")
    if not m:
        return ""
    d, mo, y = map(int, m.groups())
    return datetime(y, mo, d, tzinfo=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _clean(html):
    return " ".join(_HTML.sub(" ", html or "").replace("&nbsp;", " ").replace("&amp;", "&").split())


def _salary(job):
    lo, hi = job.get("minimumSalary"), job.get("maximumSalary")
    if not (lo or hi):
        return ""
    return f"{int(lo) if lo else ''}-{int(hi) if hi else ''}".strip("-")


def row_from(job, keywords):
    """A to_review row from a Reed search result (field names per the API's JSON)."""
    return {
        "id": f"reed-{job.get('jobId', '')}",
        "query": f"reed:{keywords}",
        "source": "reed",
        "role": (job.get("jobTitle") or "").strip(),
        "company": (job.get("employerName") or "").strip(),
        "location": (job.get("locationName") or "").strip(),
        "salary": _salary(job),
        "created": parse_reed_date(job.get("date")),
        "url": job.get("jobUrl") or (f"https://www.reed.co.uk/jobs/{job.get('jobId')}" if job.get("jobId") else ""),
        "description": _clean(job.get("jobDescription")),
        "src_country": "gb",
        "reed_job_id": str(job.get("jobId", "")),
    }


def enrich(row, det):
    """Full JD + contract type from /jobs/{id}; the employer's own URL replaces Reed's when
    given, so the row dedupes against the same job pulled from an ATS board."""
    full = _clean(det.get("jobDescription"))
    if len(full) > len(row.get("description") or ""):
        row["description"] = full
    if det.get("externalUrl"):
        row["reed_url"], row["url"] = row["url"], det["externalUrl"]
    if det.get("contractType"):
        row["reed_contract_type"] = det["contractType"]
    if not row.get("created") and det.get("datePosted"):
        row["created"] = parse_reed_date(det["datePosted"])
    return row


def is_agency(company, R=None):
    return fit_filter.is_agency(company, R or fit_filter.load_rules())


def within(row, days, now=None):
    if not row.get("created"):
        return True                                   # undated: keep (date_unknown downstream)
    now = now or datetime.now(timezone.utc)
    # Reed dates are whole days, so compare calendar days: yesterday is 1 day old at any hour.
    posted = datetime.strptime(row["created"], "%Y-%m-%dT%H:%M:%SZ").date()
    return (now.date() - posted) <= timedelta(days=days)


def select(results, days, known, R=None, now=None):
    """Search rows -> (rows needing details, drop counts). Pure: no network."""
    R = R or fit_filter.load_rules()
    seen, keep, drops = set(), [], {"agency": 0, "stale": 0, "already staged/tracked": 0, "duplicate": 0}
    for kw, job in results:
        row = row_from(job, kw)
        if row["id"] in seen:
            drops["duplicate"] += 1
            continue
        seen.add(row["id"])
        if is_agency(row["company"], R):
            drops["agency"] += 1
        elif not within(row, days, now):
            drops["stale"] += 1
        elif any(k in known for k in common.match_keys(row)[1]):
            drops["already staged/tracked"] += 1
        else:
            keep.append(row)
    return keep, drops


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=1)
    ap.add_argument("--dry-run", action="store_true", help="print what would be staged; write nothing")
    args = ap.parse_args()

    key = os.environ.get("REED_API_KEY")
    if not key:
        load_dotenv()
        key = os.environ.get("REED_API_KEY")
    if not key:
        sys.exit("Set REED_API_KEY (free at reed.co.uk/developers/Jobseeker) in .env or your shell.")

    qs = queries()
    print(f"Reed: {len(qs)} searches x {CFG['pages_per_query']} page(s), postedByDirectEmployer="
          f"{str(CFG.get('posted_by_direct_employer')).lower()}, <= {args.days}d")
    results, failures = [], 0
    for kw, loc, dist in qs:
        for page in range(CFG["pages_per_query"]):
            res = search(key, kw, loc, dist, skip=page * CFG["results_per_query"])
            time.sleep(CFG["sleep_seconds"])
            if res is None:
                failures += 1
                break
            results += [(kw, j) for j in res]
            if len(res) < CFG["results_per_query"]:
                break
    if failures and failures >= len(qs):
        sys.exit(f"All {failures} Reed searches failed; nothing written.")
    if failures:
        print(f"WARNING: {failures} of {len(qs)} Reed searches failed; results are partial.")

    known = set(common.tracker_identities())
    for r in common.load_existing()[0]:
        known.update(common.identities(r))
    rows, drops = select(results, args.days, known)
    # cheap post-pull title/market rules before spending detail calls
    rows = [r for r in rows if not common.drop_reason(common.annotate(dict(r)))]
    rows = rows[:CFG["max_detail_calls"]]
    print(f"Search returned {len(results)}; dropped " + ", ".join(f"{k} {v}" for k, v in drops.items() if v)
          + f"; fetching full JD for {len(rows)}")
    for r in rows:
        enrich(r, details(key, r["reed_job_id"]))
        time.sleep(CFG["sleep_seconds"])

    if args.dry_run:
        kept, dropped = common.postprocess(rows)
        print(f"\nDRY RUN: would stage {len(kept)} rows; nothing written.")
        for r in kept[:40]:
            print(f"  {r['role'][:50]:50} | {r['company'][:28]:28} | {r['location'][:24]}")
        return
    stats = common.merge_into_review(rows)
    print(f"\n{stats['new']:+d} new, {stats['merged']} unique rows now in {os.path.normpath(common.OUT_PATH)}")
    print("Next: python scripts/check_sponsors.py, then python scripts/prescore.py")


if __name__ == "__main__":
    main()

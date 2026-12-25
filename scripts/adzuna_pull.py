#!/usr/bin/env python3
"""
Pull recent job postings from the Adzuna API into pipeline/to_review.csv.

Legal, first-party source: Adzuna publishes a self-serve REST API with a free tier
(~1,000 calls/month). Get an app_id + app_key at https://developer.adzuna.com.
This script does NOT touch LinkedIn or Indeed directly — that would violate their
terms. Adzuna aggregates many boards, but keep your own email alerts for anything
LinkedIn-exclusive and for graduate schemes.

Results are MERGED into to_review.csv, never overwritten, so running this after an
Apify pull keeps the Apify rows (and their exp_level / sponsorship / key_skills
enrichment). Roles already actioned in tracker.csv are dropped.

Usage:
    export ADZUNA_APP_ID=...      # from your Adzuna developer dashboard
    export ADZUNA_APP_KEY=...
    python scripts/adzuna_pull.py                 # last 1 day, --scope london
    python scripts/adzuna_pull.py --days 3
    python scripts/adzuna_pull.py --scope uk      # london | uk | intl | all

Exits non-zero if every query failed, so a scheduled run can't report "0 new roles"
when the truth is "the network/credentials are broken".
"""

import argparse
import csv
import os
import re
import sys
import time
import urllib.parse
import urllib.request
import json
from datetime import date

import config  # shared search config (config/search.json)
from common import OUT_PATH, merge_into_review  # shared merge/dedup (scripts/common.py)

# ---- Queries come from config/search.json ------------------------------------
# Titles (search_titles.full / .core) and markets (locations.*, with enabled toggles)
# live in the shared config; config.adzuna_scopes() turns them into SCOPES. Each
# (title, where, country) triple is one API call. Free tier is ~1,000 calls/month
# (~33/day): run 'london' daily, 'uk'/'intl' a few times a week, 'all' ~weekly.
# The script prints the exact count before it starts.
# Adzuna has NO Ireland or Luxembourg index (adzuna_country: null in the config), so
# Dublin and Luxembourg come via freehire.me and Apify instead.
SCOPES = config.adzuna_scopes()

RESULTS_PER_PAGE = 50           # Adzuna max per page
SALARY_MIN = None               # e.g. 35000 to filter, or None
FULL_TIME_ONLY = False
# ----------------------------------------------------------------------------

BASE = "https://api.adzuna.com/v1/api/jobs/{country}/search/1"

# ---- Monthly call budget (config/search.json -> adzuna) ----------------------
CALLS_LOG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "pipeline", "adzuna_calls.csv")


def budget_cfg():
    c = config.load().get("adzuna", {})
    return int(c.get("monthly_call_limit", 1000)), float(c.get("warn_fraction", 0.8))


def month_calls(month=None, path=None):
    """Calls logged in a calendar month ('YYYY-MM', default this month)."""
    month = month or date.today().isoformat()[:7]
    path = path or CALLS_LOG
    if not os.path.exists(path):
        return 0
    with open(path, newline="", encoding="utf-8") as f:
        return sum(int(r.get("calls") or 0) for r in csv.DictReader(f)
                   if (r.get("date") or "").startswith(month))


def record_calls(n, scope, path=None, day=None):
    if n <= 0:
        return
    path = path or CALLS_LOG
    os.makedirs(os.path.dirname(path), exist_ok=True)
    new_file = not os.path.exists(path)
    with open(path, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if new_file:
            w.writerow(["date", "scope", "calls"])
        w.writerow([(day or date.today()).isoformat(), scope, n])


def plan_calls(planned, used, limit):
    """(calls allowed this run, warning or ''). At the limit: none, for the rest of the month.
    A run that would cross it gets only the calls left."""
    if used >= limit:
        return 0, (f"Adzuna skipped: monthly call limit reached ({used} of {limit}); "
                   "no Adzuna calls until next month")
    if used + planned > limit:
        return limit - used, (f"Adzuna limited to {limit - used} of {planned} calls: "
                              f"monthly limit {limit} reached this run")
    return planned, ""


def usage_warning(used, limit, frac):
    """Warning once this month's calls reach frac of the limit, else ''."""
    if used >= frac * limit:
        return f"Adzuna calls this month: {used} of {limit} ({used * 100 // limit}%, warns at {int(frac * 100)}%)"
    return ""


def load_dotenv():
    """Load KEY=VALUE lines from a local .env (project root or scripts/) into the
    environment. No dependency, no override of already-set vars. Lets the script work
    even when a GUI-launched app didn't inherit your shell env."""
    here = os.path.dirname(__file__)
    for p in (os.path.join(here, ".env"), os.path.join(here, "..", ".env")):
        if not os.path.exists(p):
            continue
        with open(p, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def ssl_hint(err):
    """macOS python.org builds often ship without a CA bundle, which makes every call
    fail with CERTIFICATE_VERIFY_FAILED. Say so instead of leaving a blank result."""
    if "CERTIFICATE_VERIFY_FAILED" not in str(err):
        return ""
    return ("\n  Hint: your Python has no CA bundle. Fix it once with\n"
            "    /Applications/Python\\ 3.x/Install\\ Certificates.command\n"
            "  or add to .env:  SSL_CERT_FILE=$(python3 -m certifi)")


def fetch(country, what, where, days, app_id, app_key):
    """Returns a list of results, or None if the call itself failed (so callers can
    tell 'no matches' apart from 'the request broke')."""
    params = {
        "app_id": app_id,
        "app_key": app_key,
        "results_per_page": RESULTS_PER_PAGE,
        "what": what,
        "where": where,
        "max_days_old": days,
        "sort_by": "date",
        "content-type": "application/json",
    }
    if SALARY_MIN:
        params["salary_min"] = SALARY_MIN
    if FULL_TIME_ONLY:
        params["full_time"] = 1
    url = BASE.format(country=country) + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": "personal-jobsearch/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read().decode("utf-8")).get("results", [])
    except urllib.error.HTTPError as e:
        print(f"  ! HTTP {e.code} for '{what}' in '{where}': {e.reason}", file=sys.stderr)
    except Exception as e:  # noqa: BLE001
        print(f"  ! error for '{what}' in '{where}': {e}{ssl_hint(e)}", file=sys.stderr)
    return None


def row_from(job, query, country=""):
    loc = job.get("location", {}) or {}
    company = (job.get("company", {}) or {}).get("display_name", "").strip()
    smin, smax = job.get("salary_min"), job.get("salary_max")
    salary = ""
    if smin or smax:
        salary = f"{int(smin) if smin else ''}-{int(smax) if smax else ''}".strip("-")
    return {
        "id": job.get("id", ""),
        "query": query,
        "role": job.get("title", "").strip(),
        "company": company,
        "location": loc.get("display_name", "").strip(),
        "salary": salary,
        "created": job.get("created", ""),
        "url": job.get("redirect_url", ""),
        "description": " ".join((job.get("description", "") or "").split()),
        # the Adzuna endpoint country (gb/nl/de) is authoritative for the market, by
        # construction of the API call -- persist it so market_label trusts it first.
        "src_country": country,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=1, help="max age of postings in days")
    ap.add_argument("--scope", default="london", choices=list(SCOPES),
                    help="london (default) | uk | intl | all — controls breadth and cost")
    args = ap.parse_args()

    app_id = os.environ.get("ADZUNA_APP_ID")
    app_key = os.environ.get("ADZUNA_APP_KEY")
    if not app_id or not app_key:
        load_dotenv()
        app_id = os.environ.get("ADZUNA_APP_ID")
        app_key = os.environ.get("ADZUNA_APP_KEY")
    if not app_id or not app_key:
        sys.exit("Set ADZUNA_APP_ID and ADZUNA_APP_KEY (free at developer.adzuna.com) "
                 "in your shell OR in a .env file in the project folder.")

    queries = SCOPES[args.scope]
    limit, frac = budget_cfg()
    used = month_calls()
    allowed, warn = plan_calls(len(queries), used, limit)
    print(f"Scope '{args.scope}': {len(queries)} queries (~{len(queries)} API calls). "
          f"This month so far: {used} of {limit}.")
    if warn:
        print(f"WARNING: {warn}")
    queries = queries[:allowed]
    if not queries:
        print("Nothing pulled; to_review.csv untouched.")
        return
    pulled, failures, made = [], 0, 0
    try:
        for what, where, country in queries:
            label = f"{what} @ {where or 'nationwide'} [{country}]"
            print(f"- {label} (<= {args.days}d)")
            made += 1                      # a failed call still counts against the quota
            results = fetch(country, what, where, args.days, app_id, app_key)
            if results is None:
                failures += 1
            else:
                pulled.extend(row_from(job, what, country) for job in results)
            time.sleep(1.0)  # be polite to the API
    finally:
        record_calls(made, args.scope)
    over = usage_warning(used + made, limit, frac)
    if over:
        print(f"WARNING: {over}")
    if failures and failures < len(queries):
        print(f"WARNING: {failures} of {len(queries)} Adzuna queries failed; results are partial.")

    # Every call failed => this is a broken run, not a quiet day. Say so and exit 1.
    if failures == len(queries):
        sys.exit(f"\nAll {failures} queries failed — nothing written, {os.path.normpath(OUT_PATH)} "
                 f"left untouched. Fix the errors above and re-run.")

    stats = merge_into_review(pulled)
    new, dropped = stats["new"], stats["dropped"]
    print(f"\nPulled {len(pulled)} rows ({failures} of {len(queries)} queries failed); "
          f"{new:+d} new, {stats['merged']} unique rows now in {os.path.normpath(OUT_PATH)}")
    if dropped:
        print(f"Dropped {dropped} already actioned in tracker.csv (any status other than 'to review').")
    print("Next: ask Claude Code to 'score these' (skill score-jobs).")


if __name__ == "__main__":
    main()

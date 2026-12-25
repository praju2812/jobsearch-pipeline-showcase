#!/usr/bin/env python3
"""
Pull recent job postings from the freehire.me public API into pipeline/to_review.csv
(same schema as the Adzuna / Apify / ATS pulls). Source D — EU aggregator.

WHY THIS SOURCE: freehire.me aggregates ~50 ATS/job platforms into one structured JSON
API — no login, no API key, no cookies (a public first-party REST API, same category as
Adzuna, within CLAUDE.md rule 3). Its value here is the markets Adzuna can't reach:
it filters by ISO country, so it covers **Ireland** (Adzuna has no IE index at all),
plus the Netherlands, Germany and Luxembourg. It also returns seniority and a skills
list per job, so rows land with exp_level and key_skills already filled.

Endpoint: https://freehire.me/api/v1/agent/jobs/search  (keyword search, semantic off).
Params confirmed from the freehire-search skill's CLI (MIT, MadsLorentzen/ai-job-search):
q, countries (repeated ISO-2), posted_within_days, semantic_ratio, include_description,
description_format, limit, offset.

Best-effort, no SLA: if the API is down the run says so and leaves to_review.csv alone.
Existing rows keep their sponsor_* columns (scripts/common.py); re-run check-sponsors to fill new rows.

Usage:
    python scripts/freehire_pull.py                      # enabled markets (config)  <=14d
    python scripts/freehire_pull.py --days 7
    python scripts/freehire_pull.py --countries IE,NL,DE,LU,GB
    python scripts/freehire_pull.py --limit 50
"""

import argparse
import csv
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

import config  # shared search config (config/search.json)
from common import OUT_PATH, merge_into_review  # shared merge/dedup (scripts/common.py)


def load_dotenv():
    """Load KEY=VALUE lines from a local .env (project root or scripts/) into the
    environment. No dependency, no override of already-set vars. Mirrors ats_pull's
    loader so SSL_CERT_FILE (and FREEHIRE_API_URL) in .env apply to this pull too."""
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


# Load .env before BASE is read and before urlopen builds (and caches) its SSL context,
# so SSL_CERT_FILE from .env is in the environment in time.
load_dotenv()

BASE =os.environ.get("FREEHIRE_API_URL", "https://freehire.me").rstrip("/")
SEARCH_PATH = "/api/v1/agent/jobs/search"
ALLOWED_HOST = urllib.parse.urlparse(BASE).hostname or "freehire.me"
UA = "personal-jobsearch/1.0 (freehire source; +public API)"

# Queries (freehire.queries) and countries (ISO codes of the enabled markets in
# locations.*) come from config/search.json. Countries are one parameter, so every
# enabled market is covered by each call; GB is included when the UK toggle is on.
DEFAULT_COUNTRIES = config.freehire_countries()
QUERIES = config.freehire_queries()

_TAG = re.compile(r"<[^>]+>")


def strip_html(text):
    if not isinstance(text, str) or not text:
        return ""
    s = html.unescape(text)
    s = _TAG.sub(" ", s)
    s = html.unescape(s)
    return " ".join(s.split())


def api_get(params):
    """GET the freehire envelope {data, meta}. Retries 429/5xx; returns None on 404."""
    url = f"{BASE}{SEARCH_PATH}?{urllib.parse.urlencode(params, doseq=True)}"
    if (urllib.parse.urlparse(url).hostname or "") != ALLOWED_HOST:
        raise ValueError(f"refusing non-freehire host in {url}")
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json",
                                               "Accept-Encoding": "gzip, deflate"})
    delay, last = 0.6, None
    for attempt in range(5):
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                raw = r.read()
                enc = (r.headers.get("Content-Encoding") or "").lower()
                if enc == "gzip":
                    import gzip
                    raw = gzip.decompress(raw)
                elif enc == "deflate":
                    import zlib
                    raw = zlib.decompress(raw)
                return json.loads(raw.decode("utf-8"))
        except urllib.error.HTTPError as e:
            last = e
            if e.code == 404:
                return None
            if e.code != 429 and e.code < 500:
                raise
        except Exception as e:  # noqa: BLE001
            last = e
        if attempt < 4:
            time.sleep(delay)
            delay = min(delay * 2, 8.0)
    raise last


def row_from(job, q):
    enr = job.get("enrichment") or {}
    skills = job.get("skills") or []
    loc = (job.get("location") or "").strip()
    if not loc:  # fall back to cities/countries when the source leaves location blank
        loc = ", ".join(job.get("cities") or []) or ", ".join(c.upper() for c in (job.get("countries") or []))
    sal = ""
    lo, hi, cur = enr.get("salary_min"), enr.get("salary_max"), enr.get("salary_currency") or ""
    if lo is not None or hi is not None:
        band = f"{int(lo) if lo is not None else ''}-{int(hi) if hi is not None else ''}".strip("-")
        sal = f"{cur} {band}".strip()
    return {
        "id": (job.get("public_slug") or "").strip(),
        "query": f"freehire:{q}",
        "role": (job.get("title") or "").strip(),
        "company": (job.get("company") or "").strip(),
        "location": loc,
        "salary": sal,
        "created": (job.get("posted_at") or "") or (job.get("created_at") or ""),
        # The API stopped filling "url" (Dec 2026); "apply_url" is freehire's redirect to the posting.
        "url": (job.get("url") or job.get("apply_url") or "").strip(),
        "description": strip_html(job.get("description")),
        "exp_level": (enr.get("seniority") or "").strip(),   # freehire gives seniority
        "sponsorship": "",                                    # not exposed; left to check-sponsors / JD
        "key_skills": ", ".join(s for s in skills if isinstance(s, str)),
        # freehire returns the posting's ISO country -> authoritative market signal.
        "src_country": next((c for c in (job.get("countries") or []) if isinstance(c, str) and c.strip()), ""),
    }


# ─────────────────── merge / dedupe (house pattern) ───────────────────


def ssl_hint(err):
    if "CERTIFICATE_VERIFY_FAILED" not in str(err):
        return ""
    return ("\n  Hint: your Python has no CA bundle. Fix it once with\n"
            "    /Applications/Python\\ 3.x/Install\\ Certificates.command\n"
            "  or add to .env:  SSL_CERT_FILE=$(python3 -m certifi)")


def main():
    ap = argparse.ArgumentParser(description="Pull EU roles from freehire.me (Source D).")
    ap.add_argument("--days", type=int, default=14, help="posted within N days")
    ap.add_argument("--countries", default=",".join(DEFAULT_COUNTRIES),
                    help="ISO-3166 alpha-2 codes, comma-separated (default IE,NL,DE,LU)")
    ap.add_argument("--limit", type=int, default=50, help="results per query (API page size)")
    args = ap.parse_args()

    countries = [c.strip().upper() for c in args.countries.split(",") if c.strip()]
    print(f"freehire.me: {len(QUERIES)} queries x countries={','.join(countries)} (<= {args.days}d)")
    pulled, failures, failed_q = [], 0, []
    for q in QUERIES:
        params = [("q", q), ("limit", args.limit), ("offset", 0), ("semantic_ratio", "0"),
                  ("include_description", "true"), ("description_format", "text"),
                  ("posted_within_days", args.days)]
        params += [("countries", c) for c in countries]
        try:
            body = api_get(params)
        except Exception as e:  # noqa: BLE001
            print(f"- {q}: {e}{ssl_hint(e)}", file=sys.stderr)
            failures += 1
            failed_q.append(q)
            continue
        items = (body or {}).get("data") or []
        print(f"- {q!r}: {len(items)} results")
        pulled.extend(row_from(j, q) for j in items)
        time.sleep(0.4)

    if failures and failures < len(QUERIES):
        print(f"WARNING: {failures} of {len(QUERIES)} freehire queries failed ({', '.join(failed_q)}); "
              "results are partial.")
    if failures == len(QUERIES):
        sys.exit(f"\nAll {failures} queries failed — nothing written, "
                 f"{os.path.normpath(OUT_PATH)} left untouched. Fix the errors above and re-run.")

    stats = merge_into_review(pulled)
    new, dropped = stats["new"], stats["dropped"]
    print(f"\nPulled {len(pulled)} rows from freehire ({failures} of {len(QUERIES)} queries failed); "
          f"{new:+d} new, {stats['merged']} unique rows now in {os.path.normpath(OUT_PATH)}")
    if dropped:
        print(f"Dropped {dropped} already actioned in tracker.csv (any status other than 'to review').")
    print("Re-run check-sponsors for the new rows (UK only; EU rows come back n/a). "
          "Then 'score these'.")


if __name__ == "__main__":
    main()

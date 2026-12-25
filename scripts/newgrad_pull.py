#!/usr/bin/env python3
"""
Pull 2027 new-grad roles from the SpeedyApply list (github.com/speedyapply/2027-AI-College-Jobs,
NEW_GRAD_INTL.md) into pipeline/to_review.csv, through the same shared post-pull step and
merge as every other source (scripts/common.py).

Public, unauthenticated GitHub raw file — no login, no cookies (within CLAUDE.md rule 3).
The file holds markdown tables (FAANG+, Quant, Other) with columns
Company | Position | Location | Posting | Age. Rows are kept only when their location
matches an ENABLED market in config/search.json. The list carries no job descriptions, so
for postings on a public ATS API (Greenhouse, Lever, Ashby, Workday) the description is
fetched from that API (unauthenticated, same endpoints scripts/ats_pull.py uses); that lets
the clearance / nationality / language filters, start-date parsing and prescore see the JD.
Other postings (own careers sites, iCIMS, SmartRecruiters...) stay snippet_only.

Rows get query = "newgrad:<table>" and source = "newgrad".

Usage:
    python scripts/newgrad_pull.py
"""

import html
import os
import re
import sys
import urllib.request
from datetime import datetime, timedelta, timezone

import config
from common import OUT_PATH, merge_into_review


def load_dotenv():
    """Load .env (SSL_CERT_FILE etc.) before urlopen builds its SSL context."""
    here = os.path.dirname(os.path.abspath(__file__))
    for p in (os.path.join(here, ".env"), os.path.join(here, "..", ".env")):
        if not os.path.exists(p):
            continue
        with open(p, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


load_dotenv()

_TAG = re.compile(r"<[^>]+>")
_HREF = re.compile(r'href="([^"]+)"')
_AGE = re.compile(r"(\d+)\s*(d|w|mo|m|y)\b", re.I)
_AGE_DAYS = {"d": 1, "w": 7, "mo": 30, "m": 30, "y": 365}


def text(cell):
    return " ".join(html.unescape(_TAG.sub(" ", cell)).split())


def parse_tables(md):
    """[(table_name, company, position, location, url, age)] from the markdown tables."""
    out, table = [], ""
    for line in md.splitlines():
        h = re.match(r"^###\s+(.+?)\s*$", line)
        if h:
            table = h.group(1).strip()
            continue
        if not line.startswith("|") or line.startswith("|---") or line.startswith("| Company"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 5:
            continue
        company, position, location, posting, age = cells[:5]
        href = _HREF.search(posting)
        out.append((table, text(company), text(position), text(location),
                    html.unescape(href.group(1)) if href else "", text(age)))
    return out


_GH = re.compile(r"^https://(?:job-boards|boards)(?:\.eu)?\.greenhouse\.io/([^/?#]+)/jobs/(\d+)")
_LEVER = re.compile(r"^https://jobs\.((?:eu\.)?lever\.co)/([^/?#]+)/([0-9a-f-]{36})")
_ASHBY = re.compile(r"^https://jobs\.ashbyhq\.com/([^/?#]+)/([0-9a-f-]{36})")
_WD = re.compile(r"^https://([\w-]+)\.(wd[\w-]*)\.myworkdayjobs\.com/(?:[a-z]{2}-[A-Z]{2}/)?([^/?#]+)/(job/[^?#]+)")
_ashby_boards = {}


def fetch_description(link):
    """Full JD text for a posting on a public ATS API, '' when unsupported or unreachable."""
    import ats_pull as ats            # imported lazily: builds its HTTP opener at import
    try:
        m = _GH.match(link)
        if m:
            api = f"https://boards-api.greenhouse.io/v1/boards/{m.group(1)}/jobs/{m.group(2)}"
            return ats.html_to_text(ats.get_json(api, ats.GH_HOSTS, "greenhouse").get("content"))
        m = _LEVER.match(link)
        if m:
            api = f"https://api.{m.group(1)}/v0/postings/{m.group(2)}/{m.group(3)}"
            return (ats.get_json(api, ats.LEVER_HOSTS, "lever").get("descriptionPlain") or "")
        m = _ASHBY.match(link)
        if m:
            org = m.group(1)
            if org not in _ashby_boards:
                api = f"https://api.ashbyhq.com/posting-api/job-board/{org}"
                _ashby_boards[org] = ats.get_json(api, ats.ASHBY_HOSTS, "ashby").get("jobs") or []
            job = next((j for j in _ashby_boards[org] if m.group(2) in (j.get("jobUrl") or "")
                        or j.get("id") == m.group(2)), {})
            return job.get("descriptionPlain") or ""
        m = _WD.match(link)
        if m:
            tenant, wd, site, path = m.groups()
            api = f"https://{tenant}.{wd}.myworkdayjobs.com/wday/cxs/{tenant}/{site}/{path}"
            info = ats.get_json(api, {f"{tenant}.{wd}.myworkdayjobs.com"}, "workday").get("jobPostingInfo") or {}
            return ats.html_to_text(info.get("jobDescription"))
    except Exception as e:  # noqa: BLE001 — a missing JD is not fatal; the row stays snippet_only
        print(f"  (no description for {link[:80]}: {e})")
    return ""


def main():
    url = config.load()["newgrad"]["url"]
    req = urllib.request.Request(url, headers={"User-Agent": "personal-jobsearch/1.0 (newgrad source)"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            md = r.read().decode("utf-8", "replace")
    except Exception as e:  # noqa: BLE001
        sys.exit(f"Couldn't fetch {url}: {e}\nNothing written; {os.path.normpath(OUT_PATH)} left untouched.")

    now = datetime.now(timezone.utc)
    enabled = {k for k, _ in config.markets()}
    rows, by_market, skipped = [], {}, 0
    for table, company, position, location, link, age in parse_tables(md):
        market = config.market_of(location)
        if market not in enabled:
            skipped += 1
            continue
        m = _AGE.search(age)
        created = (now - timedelta(days=int(m.group(1)) * _AGE_DAYS[m.group(2).lower()])).strftime(
            "%Y-%m-%dT%H:%M:%SZ") if m else ""
        rows.append({"id": "", "query": f"newgrad:{table}", "source": "newgrad", "role": position,
                     "company": company, "location": location, "salary": "", "created": created,
                     "url": link, "description": "", "exp_level": "graduate", "sponsorship": "",
                     "key_skills": ""})
        by_market[market] = by_market.get(market, 0) + 1

    print(f"newgrad: {len(rows)} rows in enabled markets {by_market} "
          f"({skipped} outside enabled markets skipped)")
    for r in rows:
        r["description"] = fetch_description(r["url"])
    print(f"Fetched descriptions for {sum(1 for r in rows if r['description'])} of {len(rows)} rows "
          f"(Greenhouse/Lever/Ashby/Workday postings; the rest stay snippet_only)")
    stats = merge_into_review(rows, pulled_at=now)
    print(f"\n{stats['new']:+d} new, {stats['merged']} unique rows now in {os.path.normpath(OUT_PATH)}")
    if stats["dropped"]:
        print(f"Dropped {stats['dropped']} already actioned in tracker.csv.")
    print("Next: check-sponsors, then python scripts/prescore.py.")


if __name__ == "__main__":
    main()

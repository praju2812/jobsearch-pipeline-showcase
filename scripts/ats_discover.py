#!/usr/bin/env python3
"""
Find public Greenhouse / Lever / Ashby job boards for UK-licensed sponsors that already
appear in pipeline/to_review.csv with at least one relevant (non-OTHER) role. LIST ONLY:
it writes a review file and never touches scripts/ats_companies.json.

    python scripts/ats_discover.py                 # probe, write pipeline/ats_discovery_<date>.md/.json
    python scripts/ats_discover.py --limit 20      # first 20 candidates only

Candidates: sponsor_licensed == yes, >= 1 non-OTHER row, not an agency (fit_rules.json
agency_names / agency_exact), not public sector, not already in ats_companies.json.

Probes (public, unauthenticated JSON; no login, no cookies):
  Greenhouse  https://boards-api.greenhouse.io/v1/boards/<slug>        (board name)  + /jobs
  Lever       https://api.lever.co/v0/postings/<slug>?mode=json
  Ashby       https://api.ashbyhq.com/posting-api/job-board/<slug>
Slugs are guessed from the company name (full name squashed, hyphenated, first word).

Confidence:
  name-match  Greenhouse board name matches the company name
  full-slug   slug built from the whole company name (Lever/Ashby expose no board name)
  check       slug from the first word only, or a Greenhouse name mismatch: could be a
              different company with the same short name; open the board before adding
Each hit reports total jobs and how many are in the UK or Ireland.
"""
import argparse
import csv
import json
import os
import re
import sys
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import common      # noqa: E402
import fit_filter  # noqa: E402
from adzuna_pull import load_dotenv, ssl_hint  # noqa: E402

load_dotenv()      # SSL_CERT_FILE from .env must be set before the first HTTPS call

csv.field_size_limit(10 ** 9)
ATS_LIST = os.path.join(HERE, "ats_companies.json")
PIPELINE = os.path.dirname(common.OUT_PATH)

_SUFFIX = re.compile(r"\b(?:ltd|limited|plc|llp|llc|inc|incorporated|corp|corporation|co|company|group|"
                     r"holdings?|uk|gb|international|global|europe|emea|services|the)\b\.?", re.I)
_PUBLIC = re.compile(r"\b(?:nhs|council|university|college|school|academy|hospital|trust|police|"
                     r"ministry|department|government|hmrc|civil service|church|charity|foundation|"
                     r"borough|county|authority)\b", re.I)
_UKIE = re.compile(r"\b(?:uk|united kingdom|england|scotland|wales|london|manchester|edinburgh|bristol|"
                   r"cambridge|oxford|glasgow|leeds|birmingham|belfast|reading|ireland|dublin|cork|"
                   r"galway|remote\s*[-–(,]?\s*(?:uk|emea|europe))\b", re.I)

GH_BOARD = "https://boards-api.greenhouse.io/v1/boards/{}"
GH_JOBS = "https://boards-api.greenhouse.io/v1/boards/{}/jobs"
LEVER = "https://api.lever.co/v0/postings/{}?mode=json"
ASHBY = "https://api.ashbyhq.com/posting-api/job-board/{}"
CAREERS = {"greenhouse": "https://job-boards.greenhouse.io/{}", "lever": "https://jobs.lever.co/{}",
           "ashby": "https://jobs.ashbyhq.com/{}"}


def core_name(name):
    """'Squid Power Group Ltd' -> 'squid power'."""
    n = re.sub(r"[^\w\s&-]", " ", (name or "").lower()).replace("&", " and ")
    return " ".join(_SUFFIX.sub(" ", n).split())


def slugs(name):
    """[(slug, kind)] to try, most specific first. kind: 'full' or 'first'."""
    words = core_name(name).split()
    if not words:
        return []
    out = [("".join(words), "full")]
    if len(words) > 1:
        out.append(("-".join(words), "full"))
        if len(words[0]) >= 4:
            out.append((words[0], "first"))
    return list(dict.fromkeys(out))


def names_match(company, board_name, slug_kind="full"):
    """The board name covers the whole company name ('Squid Power Group' ~ 'Squid Power'),
    or a shorter board name was reached by a full-name slug. A short board name found by a
    first-word slug ('Fairfax James Associates' -> board 'FAIRFAX') is not a match."""
    a, b = set(core_name(company).split()), set(core_name(board_name).split())
    if not (a and b):
        return False
    return a <= b or (b <= a and slug_kind == "full")


def count_ukie(locations):
    locs = [l for l in locations if l]
    return sum(1 for l in locs if _UKIE.search(l))


ERRORS = []        # network/SSL failures (not 404s), so a broken run can't look like "no boards"


def _get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "personal-jobsearch/1.0",
                                               "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=12) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code not in (404, 410):
            ERRORS.append(f"HTTP {e.code} {url}")
        return None
    except ValueError:
        return None                                  # not JSON: treat as no board
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        ERRORS.append(f"{e}{ssl_hint(e)} {url}")
        return None


def probe_greenhouse(slug, get=_get):
    board = get(GH_BOARD.format(slug))
    if not isinstance(board, dict) or "name" not in board:
        return None
    jobs = (get(GH_JOBS.format(slug)) or {}).get("jobs", [])
    locs = [((j.get("location") or {}).get("name") or "") for j in jobs]
    return {"board_name": board.get("name", ""), "jobs": len(jobs), "ukie_jobs": count_ukie(locs)}


def probe_lever(slug, get=_get):
    data = get(LEVER.format(slug))
    if not isinstance(data, list) or not data:
        return None
    locs = []
    for p in data:
        cat = p.get("categories") or {}
        locs.append(" / ".join([cat.get("location") or ""] + list(cat.get("allLocations") or [])))
    return {"board_name": "", "jobs": len(data), "ukie_jobs": count_ukie(locs)}


def probe_ashby(slug, get=_get):
    data = get(ASHBY.format(slug))
    if not isinstance(data, dict) or not data.get("jobs"):
        return None
    locs = []
    for j in data["jobs"]:
        extra = [s.get("location", "") for s in (j.get("secondaryLocations") or []) if isinstance(s, dict)]
        addr = ((j.get("address") or {}).get("postalAddress") or {}).get("addressCountry", "")
        locs.append(" / ".join([j.get("location") or "", addr] + extra))
    return {"board_name": "", "jobs": len(data["jobs"]), "ukie_jobs": count_ukie(locs)}


PROBES = {"greenhouse": probe_greenhouse, "lever": probe_lever, "ashby": probe_ashby}


def discover(company, get=_get):
    """Every board found for one company: [{provider, slug, confidence, jobs, ukie_jobs, ...}]."""
    hits = []
    for provider, probe in PROBES.items():
        for slug, kind in slugs(company):
            res = probe(slug, get=get)
            if not res:
                continue
            if provider == "greenhouse":
                conf = "name-match" if names_match(company, res["board_name"], kind) else "check"
            else:
                conf = "full-slug" if kind == "full" else "check"
            hits.append(dict(res, company=company, provider=provider, slug=slug, confidence=conf,
                             careers_url=CAREERS[provider].format(slug)))
            break                                  # first slug that answers, per provider
    return hits


def candidates(rows, existing_names, R=None):
    """Licensed, relevant, non-agency, non-public companies not already listed: {name: n_rows}."""
    R = R or fit_filter.load_rules()
    have = {common.company_key(n) for n in existing_names}
    out = {}
    for r in rows:
        name = (r.get("company") or "").strip()
        if (r.get("sponsor_licensed") or "").strip() != "yes" or r.get("role_family") == "OTHER" or not name:
            continue
        if fit_filter.is_agency(name, R) or _PUBLIC.search(name):
            continue
        if common.company_key(name) in have:
            continue
        key = common.company_key(name)
        best = out.get(key)
        out[key] = (best[0] if best else name, (best[1] if best else 0) + 1)
    return dict(out.values())


def render(hits, n_candidates, today):
    ukie = [h for h in hits if h["ukie_jobs"] > 0]
    none = [h for h in hits if h["ukie_jobs"] == 0]
    order = {"name-match": 0, "full-slug": 1, "check": 2}
    ukie.sort(key=lambda h: (order[h["confidence"]], -h["ukie_jobs"]))
    lines = [f"# ATS board discovery: {today}", "",
             f"Probed {n_candidates} UK-licensed sponsors with at least one relevant staged role "
             f"(agencies, public sector and the {len(json.load(open(ATS_LIST)))} companies already listed excluded). "
             f"Found {len(hits)} boards; {len(ukie)} have UK/Ireland jobs open now.", "",
             "**Nothing has been added to scripts/ats_companies.json.** Pick the rows to add.", "",
             "| # | Company | ATS | Board | UK/IE jobs | All jobs | Confidence | Board name (Greenhouse) |",
             "|---|---|---|---|---:|---:|---|---|"]
    for i, h in enumerate(ukie, 1):
        lines.append(f"| {i} | {h['company']} | {h['provider']} | {h['careers_url']} | {h['ukie_jobs']} | "
                     f"{h['jobs']} | {h['confidence']} | {h['board_name']} |")
    lines += ["", f"Boards with no UK/Ireland jobs open right now ({len(none)}): " +
              (", ".join(f"{h['company']} ({h['provider']})" for h in none) or "none"), "",
              "Confidence: name-match = Greenhouse board name matches; full-slug = slug built from the whole "
              "company name (Lever/Ashby expose no board name); check = first-word slug or a name mismatch, "
              "so open the board before adding.", ""]
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--workers", type=int, default=8)
    args = ap.parse_args()
    rows, _ = common.load_existing()
    existing = [c["name"] for c in json.load(open(ATS_LIST))]
    cands = candidates(rows, existing)
    names = sorted(cands, key=lambda n: -cands[n])
    if args.limit:
        names = names[:args.limit]
    print(f"Probing {len(names)} companies x 3 ATS (up to {sum(len(slugs(n)) for n in names) * 3} requests)...")
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        hits = [h for hs in ex.map(discover, names) for h in hs]
    if ERRORS:
        print(f"! {len(ERRORS)} network errors (not 404s), e.g. {ERRORS[0]}", file=sys.stderr)
        if not hits:
            sys.exit("No boards found and requests are failing: fix the errors above; nothing written.")
    today = date.today().isoformat()
    md = os.path.join(PIPELINE, f"ats_discovery_{today}.md")
    js = os.path.join(PIPELINE, f"ats_discovery_{today}.json")
    with open(md, "w", encoding="utf-8") as f:
        f.write(render(hits, len(names), today))
    with open(js, "w", encoding="utf-8") as f:
        json.dump(hits, f, indent=1)
    print(f"{len(hits)} boards found ({sum(1 for h in hits if h['ukie_jobs'])} with UK/IE jobs)\n-> {os.path.normpath(md)}\n-> {os.path.normpath(js)}")


if __name__ == "__main__":
    main()

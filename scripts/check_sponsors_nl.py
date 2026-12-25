#!/usr/bin/env python3
"""
Netherlands only: cross-reference company names on Dutch rows in pipeline/to_review.csv
against the IND public register of recognised sponsors (regular labour and highly skilled
migrants). An employer must be an IND recognised sponsor to hire you on the Highly Skilled
Migrant route, so this is the NL equivalent of the UK sponsor register.

Writes, for rows whose market is the Netherlands (config/search.json keywords):
  sponsor_licensed  'yes (IND)' / 'uncertain (IND)' / 'no (IND)' / 'unknown (IND, no company name)'
  sponsor_match     the matched recognised-sponsor name(s) (with KvK number)
Other rows are untouched. Matching reuses check_sponsors.py (token containment +
strict fuzzy fallback), with Dutch legal suffixes (B.V., N.V., Holding) ignored.
'yes' = recognised sponsor (can), not a promise to sponsor this role.

Usage:
    python scripts/check_sponsors_nl.py              # use the saved register (fixed path)
    python scripts/check_sponsors_nl.py --refresh    # fetch live, then save to the fixed path
    python scripts/check_sponsors_nl.py --register saved.csv   # override the path
The register lives at the FIXED path in config/registers.yaml (pipeline/ind_register.csv);
--refresh overwrites it. A missing register stops the run (never a silent "not checked").
"""

import argparse
import csv
import html
import os
import re
import sys
import urllib.request
from collections import defaultdict

import check_sponsors as uk
import config
import registers
from common import OUT_PATH

csv.field_size_limit(10 ** 9)
IND_URL = ("https://ind.nl/en/public-register-recognised-sponsors/"
           "public-register-regular-labour-and-highly-skilled-migrants")


def load_dotenv():
    """Load KEY=VALUE lines from a local .env (project root or scripts/) so SSL_CERT_FILE
    applies before urlopen builds its SSL context. Mirrors the pull scripts' loader."""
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
uk.SUFFIX_NOISE |= {"b", "v", "bv", "n", "nv", "holding", "holdings", "nederland", "netherlands", "europe"}
# Generic job-board words are not part of an employer's identity: "PLC Banen" (a job board)
# must not match "Van Banen B.V." on the shared word "banen". They are stripped from BOTH
# the ad's company name and the register names; whatever remains must match on its own.
JOB_BOARD_WORDS = {"banen", "vacatures", "vacature", "jobs", "job", "careers", "career",
                   "recruitment", "werkenbij", "werken"}
uk.SUFFIX_NOISE |= JOB_BOARD_WORDS


def fetch_register():
    req = urllib.request.Request(IND_URL, headers={"User-Agent": "Mozilla/5.0 (personal job search)"})
    with urllib.request.urlopen(req, timeout=60) as r:
        page = r.read().decode("utf-8", "replace")
    table = re.search(r"<table.*?</table>", page, re.S)
    if not table:
        sys.exit("Couldn't find the register table on the IND page; the layout may have changed.")
    out = []
    for tr in re.findall(r"<tr.*?</tr>", table.group(0), re.S):
        cells = [html.unescape(re.sub(r"<[^>]+>", "", c)).strip()
                 for c in re.findall(r"<t[hd]\b.*?</t[hd]>", tr, re.S)]   # name is a <th> row header
        if cells and cells[0] and cells[0].lower() != "organisation":
            out.append((cells[0].strip('"').replace('""', '"'), cells[1] if len(cells) > 1 else ""))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--refresh", action="store_true",
                    help="fetch the live IND register and save it to the fixed path")
    ap.add_argument("--register", help="override the configured register path")
    ap.add_argument("--csv", default=OUT_PATH)
    args = ap.parse_args()

    if args.refresh:
        dest = args.register or registers.register_path("nl")
        print("Fetching the IND public register...")
        orgs = fetch_register()
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(dest, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["organisation", "kvk"])
            w.writerows(orgs)
        print(f"Saved {len(orgs):,} recognised sponsors -> {os.path.relpath(dest, registers.ROOT)}")

    # One loader for every sponsor script: fixed path from config/registers.yaml, raising
    # (and stopping the run) if the file is missing — never a silent "not checked".
    try:
        by_legal, alias_map = registers.load_register("nl", args.register)
    except registers.RegisterError as e:
        sys.exit(str(e))
    buckets = uk.build_buckets(alias_map)

    with open(args.csv, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        rows, fields = list(reader), list(reader.fieldnames or [])
    for col in ("sponsor_licensed", "sponsor_rating", "sponsor_worker_route", "sponsor_match"):
        if col not in fields:
            fields.append(col)

    counts, cache = defaultdict(int), {}
    for r in rows:
        if config.market_of(r.get("location")) != "netherlands":
            continue
        company = r.get("company", "")
        if not company.strip():                      # anonymous listing: can't check
            r["sponsor_licensed"], r["sponsor_rating"] = "unknown (IND, no company name)", ""
            r["sponsor_worker_route"], r["sponsor_match"] = "", ""
            counts["unknown"] += 1
            continue
        if company not in cache:
            cache[company] = uk.match(company, by_legal, buckets, alias_map)
        lic, _, _, legal = cache[company]
        lic = lic or "no"
        r["sponsor_licensed"] = f"{lic} (IND)"
        r["sponsor_rating"] = ""
        r["sponsor_worker_route"] = "HSM" if lic in ("yes", "uncertain") else ""
        r["sponsor_match"] = legal
        counts[lic] += 1

    with open(args.csv, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)
    print(f"Netherlands rows checked against IND register: {sum(counts.values())}  "
          f"(recognised: {counts['yes']}, uncertain: {counts['uncertain']}, not found: {counts['no']}, "
          f"no company name: {counts['unknown']})")
    print("Verify 'uncertain' (and surprising 'yes') matches via sponsor_match before trusting them.")


if __name__ == "__main__":
    main()

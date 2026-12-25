#!/usr/bin/env python3
"""
Company-name normalisation for dedupe and sponsor matching (common.clean_company_name):
leading employer codes ('322 ', Workday) and UK/Ireland tails with their legal suffixes go;
real names that start with a digit or end in 'of Ireland' stay. First seen 2026-12-25:
'417 Brightwave Ireland Limited' and 'Brightwave' were the same Cork role, listed twice.

    python tests/test_company_norm.py
"""
import csv
import os
import sys
import tempfile
from collections import defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
os.chdir(ROOT)
import common  # noqa: E402
import config  # noqa: E402
import check_sponsors as uk  # noqa: E402

R = []
def ok(c, m): R.append(bool(c)); print(("PASS " if c else "FAIL ") + m)

clean = common.clean_company_name
for raw, want in [("417 Brightwave Ireland Limited", "Brightwave"),
                  ("340 Pexa Europe Limited", "Pexa Europe Limited"),
                  ("96 Meridian Halden UK Ltd", "Meridian Halden"),
                  ("7215 Ireland - Genvia Cloud Services Ireland Limited", "Genvia Cloud Services"),
                  ("638 Nexwave Systems Internetworking (Ireland) Limited", "Nexwave Systems Internetworking"),
                  ("Thornvale UK Limited", "Thornvale"),
                  ("Corvane UK & Ireland", "Corvane"),
                  ("Sorr UK", "Sorr"),
                  ("Fobster Systems Ireland Limited", "Fobster Systems")]:
    ok(clean(raw) == want, f"{raw!r} -> {want!r} (got {clean(raw)!r})")
for keep in ["3 Oaks Robotics", "7 Harbour Foods Group", "Shipwrights of Ireland", "Shipwrights of England", "Civic Health England",
             "Proteomics England", "KESTREL AG", "Fennick Corporation", "Pexa Europe Limited", "UK"]:
    ok(clean(keep) == keep, f"{keep!r} unchanged")
ok(clean("UK & Ireland") == "UK", "never empties a name")

key = common.company_key
ok(key("417 Brightwave Ireland Limited") == key("Brightwave"), "Brightwave twins share a key")
ok(key("BRISKSOFT LTD") == key("BriskSoft UK"), "'BRISKSOFT LTD' == 'BriskSoft UK'")
ok(key("Thornvale UK Limited") == key("Thornvale") == key("Thornvale PLC"), "Thornvale UK Limited == Thornvale == Thornvale PLC")
ok(key("Shipwrights of Ireland") != key("Bank"), "'Shipwrights of Ireland' keeps its country")
ok(key("3 Oaks Robotics") != key("River Systems"), "a one-digit name prefix is kept")

# ── dedupe: the staged twins merge on normalised company + title + location ──
with tempfile.TemporaryDirectory() as d:
    out, tracker = os.path.join(d, "to_review.csv"), os.path.join(d, "tracker.csv")
    open(tracker, "w").write("date_added,role,company,location,fit_score,status,applied_date,"
                             "followup_date,salary,source_url,notes\n")
    def row(company, url, loc="Cork, Ireland", role="Software Engineer - Golang"):
        r = {c: "" for c in common.FIELDS}
        r.update(role=role, company=company, location=loc, url=url, description="Go services. " * 20)
        return r
    with open(out, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=common.FIELDS)
        w.writeheader()
        w.writerows([row("Brightwave", "https://a.example/1"),
                     row("417 Brightwave Ireland Limited", "https://b.example/2"),
                     row("Brightwave", "https://a.example/3", loc="London, United Kingdom"),
                     row("Brightwave", "https://a.example/4", role="Data Scientist")])
    st = common.merge_into_review([], out_path=out, tracker_path=tracker)
    ok(st["merged"] == 3, f"the two Cork copies merge; other city / other title stay apart ({st['merged']} rows)")

# ── sponsor matching: the ad name is cleaned before the register lookup ──
def build(names):
    by_legal, alias_map = {}, defaultdict(set)
    for n in names:
        by_legal[n] = {"legal": n, "rating": "A", "worker": True}
        for k in uk.aliases(n):
            alias_map[k].add(n)
    return by_legal, alias_map, uk.build_buckets(alias_map)

bl, am, bk = build(["Meridian Halden UK Limited", "Corvane (UK) Limited", "Kestrel UK Limited"])
lic, *_ = uk.match(clean("96 Meridian Halden UK Ltd"), bl, bk, am)
ok(lic == "yes", f"'96 Meridian Halden UK Ltd' -> Meridian Halden UK Limited ({lic})")
lic_raw, *_ = uk.match("96 Meridian Halden UK Ltd", bl, bk, am)
ok(lic_raw != "yes", "(without cleaning the code blocks the match)")
lic, *_ = uk.match(clean("Corvane UK & Ireland"), bl, bk, am)
ok(lic == "yes", f"'Corvane UK & Ireland' -> Corvane (UK) Limited ({lic})")
lic, *_ = uk.match(clean("KESTREL AG"), bl, bk, am)
ok(lic != "yes", "a German 'KESTREL AG' does not become Kestrel UK Limited")

UKH, NONUK = config.sponsor_check_hints()
for loc in ("IE", "DE", "NL", "LU"):
    ok(not uk.looks_uk(loc, UKH, NONUK), f"bare country code {loc!r} is non-UK")
ok(uk.looks_uk("GB", UKH, NONUK), "bare 'GB' still gets the UK check")

print(f"\n{sum(R)}/{len(R)} passed")
sys.exit(0 if all(R) else 1)

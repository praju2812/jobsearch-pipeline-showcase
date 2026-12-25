#!/usr/bin/env python3
"""
Register download (scripts/download_register.py) and the shipped fictional register sample,
offline: a fake fetcher stands in for GOV.UK, and the sample CSV is loaded through the same
registers.load_register + check_sponsors.match path a real run uses.

    python tests/test_register_download.py
"""
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import check_sponsors as uk     # noqa: E402
import download_register as dl  # noqa: E402
import registers                # noqa: E402

R = []
def ok(c, m): R.append(bool(c)); print(("PASS " if c else "FAIL ") + m)

SAMPLE = os.path.join(ROOT, "fixtures", "registers", "uk_sponsor_register.sample.csv")
SOURCE = "https://www.gov.uk/government/publications/register-of-licensed-sponsors-workers"
CSV_URL = "https://assets.publishing.service.gov.uk/media/abc123/2026-12-24_-_Worker_and_Temporary_Worker.csv"
PAGE = f'<html><a href="/guidance">guide</a><a href="{CSV_URL}">Register (CSV)</a></html>'

print("--- the CSV link is found on the publication page")
ok(dl.csv_link(PAGE) == CSV_URL, "first assets .csv link")
for bad in ('<a href="http://assets.publishing.service.gov.uk/x.csv">',
            '<a href="https://evil.example/x.csv">', "<p>no link</p>"):
    try:
        dl.csv_link(bad)
        ok(False, f"rejected: {bad}")
    except ValueError:
        ok(True, f"rejected: {bad}")

print("--- download writes the validated CSV atomically")
sample = open(SAMPLE, "rb").read()
pages = {SOURCE: PAGE.encode(), CSV_URL: sample}
with tempfile.TemporaryDirectory() as d:
    dest = os.path.join(d, "pipeline", "uk_sponsor_register.csv")
    link, n = dl.download(dest, SOURCE, get=lambda u: pages[u])
    ok(link == CSV_URL and n == len(sample) and open(dest, "rb").read() == sample, "saved byte-identical")
    ok(not [f for f in os.listdir(os.path.dirname(dest)) if f.endswith(".part")], "no temp file left")
    bad_pages = {SOURCE: PAGE.encode(), CSV_URL: b"<html>Sorry, we are down</html>"}
    try:
        dl.download(dest, SOURCE, get=lambda u: bad_pages[u])
        ok(False, "a non-register response is refused")
    except ValueError:
        ok(open(dest, "rb").read() == sample, "a non-register response is refused and the old file is kept")

print("--- the fictional sample loads and matches like the real register")
by_legal, alias = registers.load_register("uk", SAMPLE)
buckets = uk.build_buckets(alias)
ok(len(by_legal) >= 10, f"sample has {len(by_legal)} organisations")
for brand, want in [("Halcyon Labs", "yes"), ("MODAX", "yes"), ("Fennick Corporation", "yes"),
                    ("Talentbridge Partners", "no")]:
    conf, *_ = uk.match(brand, by_legal, buckets, alias)
    ok(conf == want, f"{brand!r} -> {conf} (want {want})")

print(f"\n{sum(R)}/{len(R)} passed")
sys.exit(0 if all(R) else 1)

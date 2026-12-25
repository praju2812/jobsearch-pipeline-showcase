#!/usr/bin/env python3
"""
Download the GOV.UK Register of Licensed Sponsors (Workers) to the fixed path in
config/registers.yaml. The register is public Crown-copyright data published under the
Open Government Licence; this repo does not ship a copy, only a small fictional sample
in fixtures/registers/ for the tests.

    python scripts/download_register.py            # fetch + save to registers.yaml uk.path
    python scripts/download_register.py --dry-run  # print the CSV link it would fetch

How it works: fetch the publication page (registers.yaml uk.source), take the first link to
a .csv on assets.publishing.service.gov.uk, download it, check the header has the columns
the loader needs, and write it atomically (temp file + rename) so a failed download never
leaves a half-written register behind. HTTPS only; both hosts are allowlisted.
"""
import argparse
import os
import re
import sys
import tempfile
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import registers  # noqa: E402

ALLOWED_HOSTS = {"www.gov.uk", "assets.publishing.service.gov.uk"}
REQUIRED_COLS = ("Organisation Name", "Town/City", "Type & Rating", "Route")
UA = {"User-Agent": "jobsearch-pipeline-showcase/1.0 (register download)"}
_CSV_LINK = re.compile(r'href="(https://assets\.publishing\.service\.gov\.uk/[^"]+?\.csv)"', re.I)


def _check_url(url):
    u = urllib.parse.urlparse(url)
    if u.scheme != "https" or u.hostname not in ALLOWED_HOSTS:
        raise ValueError(f"refusing to fetch {url!r}: not HTTPS on {sorted(ALLOWED_HOSTS)}")
    return url


def fetch(url, timeout=60):
    req = urllib.request.Request(_check_url(url), headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def csv_link(page_html):
    """The register CSV link on the publication page (the first .csv asset link)."""
    m = _CSV_LINK.search(page_html)
    if not m:
        raise ValueError("no .csv link to assets.publishing.service.gov.uk found on the page")
    return _check_url(m.group(1).replace("&amp;", "&"))


def validate(csv_bytes):
    head = csv_bytes[:4096].decode("utf-8-sig", errors="replace").splitlines()[0]
    missing = [c for c in REQUIRED_COLS if c not in head]
    if missing:
        raise ValueError(f"downloaded file is not the sponsor register (missing columns {missing})")
    return True


def download(dest, source, get=fetch):
    link = csv_link(get(source).decode("utf-8", errors="replace"))
    data = get(link)
    validate(data)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(dest), suffix=".part")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, dest)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    return link, len(data)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--dest", default="", help="override the registers.yaml uk.path")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    source = registers.register_source("uk")
    dest = args.dest or registers.register_path("uk")
    if args.dry_run:
        print(csv_link(fetch(source).decode("utf-8", errors="replace")))
        return
    link, n = download(dest, source)
    print(f"Saved {n:,} bytes from {link}\n  -> {os.path.relpath(dest)}")


if __name__ == "__main__":
    main()

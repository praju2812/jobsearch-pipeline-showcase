#!/usr/bin/env python3
"""
Reed pull (scripts/reed_pull.py) without network: search params, the direct-employer
carve-out, date window, dedupe against staged/tracker rows, and details enrichment.

    python tests/test_reed.py        (or: pytest tests/test_reed.py)
"""
import os
import sys
import urllib.parse
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import common        # noqa: E402
import reed_pull as rp  # noqa: E402

NOW = datetime(2027, 1, 5, 9, 0, tzinfo=timezone.utc)


def job(jid, title="Machine Learning Engineer", employer="Acme Analytics", date="04/01/2027", **kw):
    j = {"jobId": jid, "employerId": 1, "employerName": employer, "jobTitle": title,
         "locationName": "London", "minimumSalary": 50000.0, "maximumSalary": 65000.0,
         "date": date, "jobDescription": "Build ML systems in Python...",
         "jobUrl": f"https://www.reed.co.uk/jobs/ml-engineer/{jid}"}
    j.update(kw)
    return j


def test_search_sends_direct_employer_flag_and_basic_auth():
    seen = {}

    def fake_get(url, key):
        seen["url"], seen["key"] = url, key
        return {"results": [job(1)]}

    res = rp.search("KEY", "AI engineer", "London", 15, get=fake_get)
    q = urllib.parse.parse_qs(urllib.parse.urlparse(seen["url"]).query)
    assert res and q["postedByDirectEmployer"] == ["true"] and q["resultsToTake"] == ["100"]
    assert q["locationName"] == ["London"] and q["distanceFromLocation"] == ["15"]
    assert rp._auth_header("KEY") == "Basic S0VZOg=="          # base64("KEY:"), empty password


def test_search_failure_returns_none():
    def boom(url, key):
        raise OSError("network down")
    assert rp.search("KEY", "AI engineer", "", None, get=boom) is None


def test_row_from_maps_fields():
    r = rp.row_from(job(7, jobDescription="<p>Build <b>RAG</b> &amp; evals</p>"), "AI engineer")
    assert r["id"] == "reed-7" and r["source"] == "reed" and r["query"] == "reed:AI engineer"
    assert r["company"] == "Acme Analytics" and r["salary"] == "50000-65000"
    assert r["created"] == "2027-01-04T00:00:00Z" and r["description"] == "Build RAG & evals"
    assert common.source_of(r) == "reed"


def test_agency_backstop_and_date_window_and_dedupe():
    results = [("q", job(1)),                                   # keep
               ("q", job(2, employer="Hays Specialist Recruitment")),   # agency (fit_rules names)
               ("q", job(3, employer="Harnham")),
               ("q", job(4, date="01/12/2026")),                # stale for --days 1
               ("q", job(1)),                                   # duplicate across queries
               ("q", job(5, title="AI Engineer"))]
    staged = rp.row_from(job(5, title="AI Engineer"), "q")      # already in to_review
    known = set(common.identities(staged))
    keep, drops = rp.select(results, days=1, known=known, now=NOW)
    assert [r["id"] for r in keep] == ["reed-1"]
    assert drops == {"agency": 2, "stale": 1, "already staged/tracked": 1, "duplicate": 1}


def test_direct_employer_names_are_not_agencies():
    for name in ("Acme Analytics", "Pembury", "Grocera Technology", "Banqo"):
        assert not rp.is_agency(name), name


def test_enrich_uses_full_jd_and_employer_url():
    r = rp.row_from(job(9), "q")
    rp.enrich(r, {"jobDescription": "<p>" + "Full JD. " * 40 + "</p>",
                  "externalUrl": "https://boards.greenhouse.io/acme/jobs/123", "contractType": "Permanent"})
    assert r["description"].startswith("Full JD.") and len(r["description"]) > 200
    assert r["url"] == "https://boards.greenhouse.io/acme/jobs/123"
    assert r["reed_url"].startswith("https://www.reed.co.uk/") and r["reed_contract_type"] == "Permanent"


def test_enriched_rows_flow_through_contract_rules():
    r = rp.enrich(rp.row_from(job(10), "q"),
                  {"jobDescription": "12-month contract, outside IR35, £500 per day."})
    assert common.drop_reason(common.annotate(dict(r))) == "contract"


def test_queries_cover_london_and_uk_wide():
    qs = rp.queries()
    assert any(loc == "London" for _, loc, _ in qs) and any(loc == "" for _, loc, _ in qs)


if __name__ == "__main__":
    fails = 0
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    for name, fn in tests:
        try:
            fn()
            print("PASS", name)
        except AssertionError as e:
            fails += 1
            print("FAIL", name, e)
    print(f"\n{len(tests) - fails}/{len(tests)} passed")
    sys.exit(1 if fails else 0)

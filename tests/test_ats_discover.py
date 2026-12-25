#!/usr/bin/env python3
"""
ATS board discovery (scripts/ats_discover.py) without network: slug guesses, candidate
selection, name matching, UK/IE job counts and confidence labels from fake API responses.

    python tests/test_ats_discover.py        (or: pytest tests/test_ats_discover.py)
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import ats_discover as ad  # noqa: E402


def test_slugs():
    assert ad.slugs("Squid Power Group Ltd") == [("squidpower", "full"), ("squid-power", "full"),
                                                   ("squid", "first")]
    assert ad.slugs("Banqo") == [("banqo", "full")]
    assert ad.slugs("lendwell Ltd") == [("lendwell", "full")]


def test_candidates_filter():
    rows = [
        {"company": "Squid Power Group", "sponsor_licensed": "yes", "role_family": "PRIMARY"},
        {"company": "Squid Power Group", "sponsor_licensed": "yes", "role_family": "BACKUP"},
        {"company": "Harnham", "sponsor_licensed": "yes", "role_family": "PRIMARY"},          # agency
        {"company": "Leeds Teaching Hospitals NHS Trust", "sponsor_licensed": "yes", "role_family": "PRIMARY"},
        {"company": "Banqo", "sponsor_licensed": "yes", "role_family": "PRIMARY"},            # already listed
        {"company": "Tiny Ltd", "sponsor_licensed": "no", "role_family": "PRIMARY"},          # not licensed
        {"company": "Big Bank", "sponsor_licensed": "yes", "role_family": "OTHER"},           # no relevant role
    ]
    assert ad.candidates(rows, ["Banqo"]) == {"Squid Power Group": 2}


def test_names_match():
    assert ad.names_match("Squid Power Group Ltd", "Squid Power")
    assert ad.names_match("Wisp", "Wisp Payments Limited")
    assert not ad.names_match("Acme Analytics", "Zebra Labs")


def test_short_board_name_via_first_word_slug_is_not_a_match():
    assert not ad.names_match("Fairfax James Associates", "FAIRFAX", "first")
    assert ad.names_match("Wisp", "Wisp Payments Limited", "full")
    assert ad.names_match("Squid Power Group", "Squid Power", "full")


def fake(responses):
    return lambda url: responses.get(url)


def test_discover_greenhouse_name_match_and_ukie_count():
    get = fake({
        ad.GH_BOARD.format("squidpower"): {"name": "Squid Power"},
        ad.GH_JOBS.format("squidpower"): {"jobs": [{"location": {"name": "London, UK"}},
                                                      {"location": {"name": "Berlin, Germany"}},
                                                      {"location": {"name": "Remote - UK"}}]},
    })
    hits = ad.discover("Squid Power Group", get=get)
    assert len(hits) == 1
    h = hits[0]
    assert (h["provider"], h["slug"], h["confidence"], h["jobs"], h["ukie_jobs"]) == \
        ("greenhouse", "squidpower", "name-match", 3, 2)
    assert h["careers_url"] == "https://job-boards.greenhouse.io/squidpower"


def test_discover_first_word_slug_is_check():
    get = fake({ad.LEVER.format("squid"): [{"categories": {"location": "Dublin, Ireland"}}]})
    h = ad.discover("Squid Power Group", get=get)[0]
    assert h["provider"] == "lever" and h["confidence"] == "check" and h["ukie_jobs"] == 1


def test_discover_ashby_full_slug():
    get = fake({ad.ASHBY.format("lendwell"): {"jobs": [{"location": "London"}, {"location": "Frankfurt"}]}})
    h = ad.discover("lendwell Ltd", get=get)[0]
    assert (h["provider"], h["confidence"], h["jobs"], h["ukie_jobs"]) == ("ashby", "full-slug", 2, 1)


def test_greenhouse_name_mismatch_is_check():
    get = fake({ad.GH_BOARD.format("peregrine"): {"name": "Peregrine Falcon Software"},
                ad.GH_JOBS.format("peregrine"): {"jobs": []}})
    h = ad.discover("Peregrine Technologies", get=get)[0]
    assert h["confidence"] == "check"


def test_no_board_no_hit():
    assert ad.discover("Nobody Here Ltd", get=fake({})) == []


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

#!/usr/bin/env python3
"""
Agency matching (scripts/fit_filter.is_agency, config/fit_rules.json agency_*). A bare
brand word must not match inside a longer company name: 'Sanderson' (agency list) hit
'Sanderson Textiles Group', an employer (2026-12-24). Full agency names, job boards and
agency descriptor words still match anywhere; bare brands match only as the whole name.

    python tests/test_agency.py        (or: pytest tests/test_agency.py)
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import fit_filter   # noqa: E402
import reed_pull    # noqa: E402

R = fit_filter.load_rules()
PAT = json.load(open(os.path.join(ROOT, "config", "fit_rules.json"), encoding="utf-8"))["patterns"]


def agency(name):
    return fit_filter.is_agency(name, R)


def test_employers_sharing_an_agency_word_are_not_agencies():
    for name in ["Sanderson Textiles Group", "Franklin Templeton", "Signify", "Opus 2", "Opus Energy",
                 "Squid Hydrogen", "Reed Smith", "Reed Exhibitions", "Annapurna Labs", "Hays Bakery",
                 "Huxley Estates", "Lorien Engineering Solutions", "Progressive Content",
                 "Applied Optics Resources", "Natural Resources Wales", "Gravitas Ventures"]:
        assert not agency(name), name


def test_full_agency_names_match():
    for name in ["Sanderson Recruitment", "Sanderson Government and Defence", "Signify Technology",
                 "Opus Recruitment Solutions Ltd", "Hydrogen Group", "Templeton Recruitment",
                 "Huxley Associates", "Lorien Impellam", "Lorien Resourcing Limited", "Randstad Digital",
                 "Hays Specialist Recruitment Limited", "Harnham - Data & Analytics Recruitment",
                 "Salt Search", "X4 Technology", "Cathcart Technology", "Square One Resources"]:
        assert agency(name), name


def test_bare_brand_matches_only_as_the_whole_name():
    for name in ["Hays", "HAYS", "Harnham", "Huxley", "Lorien", "Experis", "Searchability®",
                 "Searchability  Ltd", "Damia Group Ltd", "TEKsystems", "Haystack", "Bridgehire", "RemoteStar"]:
        assert agency(name), name
    # brands whose bare name is also a real employer's need the full agency name
    for name in ["Sanderson", "Signify", "Opus", "Templeton", "Hydrogen", "Progressive"]:
        assert not agency(name), name


def test_boards_and_descriptors_match_anywhere():
    for name in ["Totaljobs", "eFinancialCareers", "Bright Purple Resourcing", "Acme Recruitment Ltd",
                 "Surge Staffing", "Linux Recruit", "Advanced Resource Managers Ltd"]:
        assert agency(name), name


def test_no_single_word_entries_left_in_agency_names():
    singles = [n for n in PAT["agency_names"] if len(n.replace("\\s", " ").split()) < 2]
    assert singles == [], singles


def test_reed_backstop_uses_the_same_matcher():
    assert reed_pull.is_agency("Sanderson Recruitment", R) and not reed_pull.is_agency("Sanderson Textiles Group", R)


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

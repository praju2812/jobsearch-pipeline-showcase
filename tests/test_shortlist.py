#!/usr/bin/env python3
"""
Daily shortlist (scripts/shortlist.py): D1 ordering, D4 sponsor column, D3 FTC label, the
<=15 cap, and that the written markdown carries the visa block and no sponsorship spin.

    python tests/test_shortlist.py        (or: pytest tests/test_shortlist.py)
"""
import os
import sys
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.path.insert(0, os.path.join(ROOT, "pipeline"))
import check_shortlist as cs   # noqa: E402
import config                  # noqa: E402
import shortlist as sl         # noqa: E402

NOW = datetime(2027, 1, 5, 9, 0, tzinfo=timezone.utc)
CFG = config.shortlist()


def row(role, score, hours=10, codes="", action="pass", label="", sig="UK register: licensed", loc="London, UK"):
    return {"role": role, "company": role + " Ltd", "location": loc, "url": f"https://x/{role}",
            "prescore": str(score), "role_family": "PRIMARY", "fit_reason": f"PRIMARY base 60; +10 model work",
            "posted_date": (NOW - timedelta(hours=hours)).isoformat(), "date_unknown": "false",
            "prescreen": action, "prescreen_codes": codes, "contract_label": label, "sponsorship_signal": sig}


def build(rows, latest=None):
    return sl.build(rows, latest or {}, {}, NOW, CFG)


def test_uk_no_sponsorship_ranks_below_everything_in_its_section():
    rows = [row("A", 90, codes="no-sponsorship", action="flag", sig="UK register: licensed; JD: no sponsorship"),
            row("B", 40), row("C", 60, codes="stretch", action="flag")]
    new, _, _ = build(rows)
    assert [r["role"] for r in new] == ["C", "B", "A"]


def test_hedged_no_sponsorship_is_not_ranked_last():
    rows = [row("A", 90, codes="no-sponsorship-hedged", action="flag"), row("B", 40)]
    new, _, _ = build(rows)
    assert [r["role"] for r in new] == ["A", "B"]


def test_rubric_score_still_ranks_within_tier():
    rows = [row("A", 50), row("B", 70)]
    latest = {("url", "https://x/A"): (85, "APPLY", "strong RAG + FastAPI match")}
    new, _, scored = build(rows, latest)
    assert [r["role"] for r in new] == ["A", "B"] and scored(new[0]) == (85, "R")
    assert sl.why(new[0], latest[("url", "https://x/A")]) == "strong RAG + FastAPI match"


def test_cap_is_at_most_fifteen():
    rows = [row(f"N{i}", 50 + i) for i in range(30)] + [row(f"B{i}", 40 + i, hours=24 * 10) for i in range(30)]
    new, backlog, _ = build(rows)
    assert len(new) <= CFG["new_top"] and len(backlog) <= CFG["backlog_top"]
    assert len(new) + len(backlog) <= 15


def test_sponsor_column_and_flags():
    assert sl.sponsor_status(row("A", 1, sig="UK register: not licensed")) == "UK register: not licensed"
    assert sl.sponsor_status(row("A", 1, sig="")) == "UK register: not checked"
    assert sl.flags(row("A", 1, codes="no-sponsorship", action="flag", label="FTC 12m")) == \
        "no-sponsorship (ranked last) · FTC 12m"
    assert sl.flags(row("A", 1, label="FTC")) == "FTC"
    assert sl.flags(row("A", 1)) == ""


def test_why_drops_the_snippet_note_cleanly():
    r = row("A", 1)
    r["fit_reason"] = ("PRIMARY base 55; +4 model work (evals); snippet only -- years/level unknown "
                       "(truncated JD; not eligible for a top-10 slot until full JD read)")
    r["snippet_only"] = "true"
    assert sl.why(r, None) == "PRIMARY base 55; +4 model work (evals) (snippet only)"


def test_brand_differs_shown_in_sponsor_cell_and_section():
    r = row("A", 60, sig="UK register: not licensed")
    r.update(sponsor_licensed="no", sponsor_near="Cobaltix UK PLC", company="Cobaltix Engineering")
    assert sl.brand_differs(r)
    assert sl.sponsor_status(r) == ("UK register: not licensed "
                                    "(ad name not on register; register has: Cobaltix UK PLC)")
    plain = row("B", 50, sig="UK register: not licensed")
    plain.update(sponsor_licensed="no", sponsor_near="")
    assert not sl.brand_differs(plain) and sl.sponsor_status(plain) == "UK register: not licensed"
    lines = sl.brand_lines([r, plain])
    assert any("Cobaltix Engineering" in l and "Cobaltix UK PLC" in l for l in lines)
    assert not any(l.startswith("- B ") for l in lines)


def test_intermediary_flag_shows_employer():
    r = row("A", 60, codes="intermediary", action="flag")
    r["real_employer"] = "Nimbus Robotics"
    assert sl.flags(r) == "intermediary (employer: Nimbus Robotics)"
    r["real_employer"] = ""
    assert sl.flags(r) == "intermediary (employer not named)"


def test_agency_posts_leave_the_main_sections():
    direct = [row(f"Direct{i}", 70 - i) for i in range(3)]
    hays = dict(row("HaysRole", 95), company="Hays Specialist Recruitment Limited")
    remotestar = dict(row("RSRole", 90, codes="intermediary", action="flag"), company="RemoteStar", real_employer="")
    named = dict(row("NamedRole", 88, codes="intermediary", action="flag"), company="Talent Co",
                 real_employer="Nimbus Robotics")
    sanderson_dg = dict(row("SDGRole", 85), company="Sanderson Textiles Group plc.")
    rows = direct + [hays, remotestar, named, sanderson_dg]
    new, backlog, scored = build(rows)
    names = [r["company"] for r in new + backlog]
    assert "Hays Specialist Recruitment Limited" not in names and "RemoteStar" not in names
    assert "Talent Co" in names                  # intermediary that names the employer stays
    assert "Sanderson Textiles Group plc." in names  # an employer, not the agency
    agency = sl.build_agency(rows, {}, NOW, CFG)
    assert [r["company"] for r in agency] == ["Hays Specialist Recruitment Limited", "RemoteStar"]


def test_agency_section_is_capped_and_last():
    rows = [dict(row(f"Ag{i}", 80 - i), company=f"Acme{i} Recruitment") for i in range(8)] + [row("Direct", 60)]
    new, backlog, scored = build(rows)
    agency = sl.build_agency(rows, {}, NOW, CFG)
    assert len(agency) == CFG["agency_top"] == 5 and [r["company"] for r in new] == ["Direct Ltd"]
    skips = ({"skip": {}, "flag": {}, "total": 9}, "2027-01-05", {"skip": {}, "flag": {}, "total": 9})
    md = sl.render_md("2027-01-05", new, backlog, scored, {}, {}, NOW, CFG, skips, agency)
    sections = [l for l in md.split("\n") if l.startswith("## ")]
    assert sections[-1].startswith("## Agency posts")
    agency_part = md.split("## Agency posts", 1)[1]
    assert "Acme0 Recruitment" in agency_part and "Acme5 Recruitment" not in md
    assert cs.banned_phrase_problems(md) == []


def test_reminder_shows_from_its_date():
    assert sl.due_reminders("2027-01-14", CFG) == []
    due = sl.due_reminders("2027-01-15", CFG)
    assert len(due) == 1 and due[0].startswith("example reminder: re-check per-source volumes")
    assert sl.due_reminders("2027-02-01", CFG) == due          # stays until the entry is deleted
    new, backlog, scored = build([row("A", 80)])
    skips = ({"skip": {}, "flag": {}, "total": 1}, "2027-01-15", {"skip": {}, "flag": {}, "total": 1})
    md = sl.render_md("2027-01-15", new, backlog, scored, {}, {}, NOW, CFG, skips)
    assert "## Reminders" in md and "re-check per-source volumes" in md
    md = sl.render_md("2027-01-05", new, backlog, scored, {}, {}, NOW, CFG, skips)
    assert "## Reminders" not in md


def test_markdown_has_visa_block_sponsor_column_and_no_spin():
    rows = [row("A", 80, label="FTC 18m"), row("B", 60, codes="no-sponsorship", action="flag",
                                              sig="UK register: licensed; JD: no sponsorship")]
    new, backlog, scored = build(rows)
    skips = ({"skip": {"experience": 3}, "flag": {}, "total": 10}, "2027-01-05",
             {"skip": {"experience": 3}, "flag": {}, "total": 10})
    md = sl.render_md("2027-01-05", new, backlog, scored, {}, {}, NOW, CFG, skips)
    assert sl.candidate.VISA in md
    assert cs.banned_phrase_problems(md) == []
    table = cs.parse_table_rows(md)
    assert len(table) == 2 and all(r.get("sponsor") not in cs.NOT_CHECKED for r in table)
    assert {"score", "market", "sponsor"} <= set(table[0])
    assert "FTC 18m" in md and "experience 3" in md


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

#!/usr/bin/env python3
"""
Pre-screen rules (scripts/prescreen.py) and their wiring into prescore.py.

    python tests/test_prescreen.py        (or: pytest tests/test_prescreen.py)

Covers the 31 proposal cases (each false-positive guard came from a dry run over the real
staged rows) plus decisions D1 (UK no-sponsorship = flag, Ireland = skip), D2 (skip at 5+
years, flag 4), D3 (FTC label; contractor/FTC split itself is in test_filters.py) and D4
(sponsor register is never a flag).
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import prescreen as ps  # noqa: E402
import prescore         # noqa: E402

UK, IE = "London, UK", "Dublin, Ireland"


def row(desc="Build RAG systems in Python.", loc=UK, role="AI Engineer", lic="yes", company="Acme"):
    return {"role": role, "company": company, "location": loc, "description": desc,
            "sponsor_licensed": lic, "role_family": "PRIMARY"}


def act(**kw):
    return ps.screen(row(**kw)).action


def codes(**kw):
    return ps.screen(row(**kw)).codes


# ── baseline ────────────────────────────────────────────────────────────────
def test_clean_role_passes():
    assert act() == "pass"


# ── D1: sponsorship / right to work ─────────────────────────────────────────
NO_SPONSOR = ["We are unable to offer visa sponsorship for this role.",
              "Candidates must have the right to work in the UK without restrictions.",
              "Applicants need an existing right to work in the UK.",
              "You must already have the right to work in the UK.",
              "Sponsorship is not available.",
              # Quorix, 2026-12-24 dry run (passed unflagged before)
              "Please note: the ability to work in the UK without visa restrictions is ESSENTIAL"]


def test_uk_no_sponsorship_flags_not_skips():
    for d in NO_SPONSOR:
        v = ps.screen(row(desc=d))
        assert v.action == "flag" and "no-sponsorship" in v.codes, (d, v)


def test_ireland_no_sponsorship_skips():
    for d in NO_SPONSOR:
        v = ps.screen(row(desc=d, loc=IE, lic="n/a (non-UK)"))
        assert v.action == "skip" and "no-sponsorship" in v.codes, (d, v)


def test_offers_sponsorship_passes():
    assert act(desc="Visa sponsorship is available for this role.") == "pass"


def test_contradictory_sponsorship_is_silent():
    assert not any(c.startswith("no-sponsorship") for c in
                   codes(desc="Visa sponsorship is available. We do not sponsor contractors."))


def test_hedged_no_sponsorship_flags_even_in_ireland():
    for d in ["We do not usually offer sponsorship for this role.",
              "For our Amsterdam office (IND), we are unable to obtain sponsorship."]:
        for loc in (UK, IE):
            v = ps.screen(row(desc=d, loc=loc))
            assert v.action == "flag" and "no-sponsorship-hedged" in v.codes, (d, loc, v)


# ── D4: sponsor register is a column, never a flag ──────────────────────────
def test_unlicensed_silent_jd_is_not_flagged():
    assert act(lic="no") == "pass"
    assert act(lic="") == "pass"


# ── US-only ─────────────────────────────────────────────────────────────────
def test_us_only_skips():
    assert act(loc="Remote (United States)") == "skip"
    assert act(loc="New York, NY; San Francisco, CA") == "skip"
    assert act(loc="Austin, TX") == "skip"
    assert act(desc="This role is US only. Build ML systems.", loc="Remote") == "skip"
    assert act(desc="Must be authorized to work in the United States.", loc="Remote") == "skip"


def test_eu_locations_with_state_like_codes_not_us():
    assert "us-only" not in codes(loc="Berlin, DE", lic="n/a (non-UK)")
    assert "us-only" not in codes(loc="Amsterdam, NH, nl", lic="n/a (non-UK)")
    assert "us-only" in codes(loc="Manchester, NH")


def test_uk_locations_not_us():
    for loc in ("London, UK", "Remote - UK", "Cambridge, England", "London, UK; New York, NY"):
        assert act(loc=loc) == "pass", loc


# ── clearance / nationality ─────────────────────────────────────────────────
def test_clearance_and_nationality_skip():
    assert "clearance" in codes(desc="You must be able to obtain SC clearance.")
    assert "clearance" in codes(desc="Candidates must hold or be willing to undergo DV vetting.")
    assert "nationality" in codes(desc="Applicants must be sole UK nationals.")
    assert act(desc="Must be a British citizen.") == "skip"


def test_security_word_alone_passes():
    assert act(desc="You will improve the security of our ML platform.") == "pass"


# ── D2: experience ──────────────────────────────────────────────────────────
def test_five_plus_years_skips():
    assert "experience" in codes(desc="You have 5+ years of experience building ML systems.")
    assert "experience" in codes(desc="Minimum of 6 years in Python.")
    assert "experience" in codes(desc="5-7 years of professional software engineering.")
    assert act(desc="5+ years of experience building ML systems.") == "skip"


def test_four_years_flags():
    for d in ["Minimum of 4 years in Python.", "4-6 years of professional software engineering.",
              "4+ years of experience with Python."]:
        v = ps.screen(row(desc=d))
        assert v.action == "flag" and "stretch" in v.codes, (d, v)


def test_under_four_years_passes():
    for d in ["2+ years of experience with Python.", "3 years of experience with Python.",
              "3.5 years of experience with Python."]:
        assert act(desc=d) == "pass", d


def test_range_uses_minimum():
    assert act(desc="2-5 years of experience in machine learning.") == "pass"
    assert act(desc="* 2– 6 years of industry software engineering experience") == "pass"


def test_bullets_do_not_leak_soft_words():
    assert "experience" in codes(desc="* 5+ years of experience building ML systems * Degree in CS or equivalent")


def test_soft_years_flag_not_skip():
    v = ps.screen(row(desc="Ideally 5+ years of experience, or equivalent."))
    assert v.action == "flag" and "experience-soft" in v.codes
    assert act(desc="Senior-ish role, typically 5+ years' experience.") == "flag"


def test_recency_and_company_age_not_minimum():
    assert act(desc="Some of this experience within the past 7 years.") == "pass"
    assert act(desc="Founded 20 years ago, we build trading software in Python.") == "pass"


# ── core framework ──────────────────────────────────────────────────────────
def test_single_core_framework_skips():
    for d in ["You must have strong commercial experience with PHP and Laravel.",
              "Required: 3+ years of C# and .NET.",
              "Our stack is Ruby on Rails.",
              "Strong production experience in Go.",
              "Our services are written in Golang.",
              "You bring deep expertise in Rust."]:
        v = ps.screen(row(desc=d))
        assert v.action == "skip" and "framework" in v.codes, (d, v)


def test_framework_with_alternative_passes():
    for d in ["Strong experience in Go or similar.",
              "Production experience in Python, Go or Java.",
              "Experience with C#, or equivalent OOP language.",
              "Rust is a plus.",
              "Experience with a modern language such as Go.",
              "Willingness to learn Rust.",
              "Strong experience in C, C++, or C#.",
              "Strong experience in C# or Java.",
              "Proven experience with Rust, C or C++ alongside embedded work."]:
        assert not any(c.startswith("framework") for c in codes(desc=d)), d


def test_framework_in_title_skips_unless_jd_accepts_alternative():
    for title in ("Software Engineer - Golang", "Backend Engineer (Go)", "Senior-ish PHP Developer",
                  "C# Engineer, Azure Functions"):
        v = ps.screen(row(role=title, desc="Build backend services for our platform."))
        assert v.action == "skip" and "framework" in v.codes, (title, v)
    v = ps.screen(row(role="Software Engineer - Golang",
                      desc="You'll write Go, but experience in Java or another language such as Python is fine."))
    assert "framework" not in v.codes, v
    assert act(role="Go-to-Market Data Scientist") == "pass"


def test_mixed_stack_flags():
    v = ps.screen(row(desc="Strong experience building services using Python and Go."))
    assert v.action == "flag" and "framework-mixed" in v.codes


def test_english_words_not_framework():
    for d in ["Go deep on production systems with strong ownership.",
              "Strong go-to-market experience.",
              "You will go beyond the brief with solid engineering.",
              "We need strong engineers to stop projects going off the rails."]:
        assert not any(c.startswith("framework") for c in codes(desc=d)), d


# ── D3: FTC label (the contractor/FTC split itself is tested in test_filters.py) ──
def test_ftc_label():
    assert ps.screen(row(desc="An 18-month fixed-term contract.")).label == "FTC 18m"
    assert ps.screen(row(desc="12-month contract. 25 days annual leave and pension.")).label == "FTC 12m"
    assert ps.screen(row(desc="Permanent role. 25 days annual leave.")).label == ""


def test_ftc_alone_is_not_a_flag():
    assert act(desc="An 18-month fixed-term contract. Build RAG in Python.") == "pass"


# ── intermediaries (agency / talent platform posting for another employer) ──
def test_intermediary_extracts_named_employer():
    for desc, emp in [
        ("Bridgehire is collaborating with Nimbus Robotics to connect them with exceptional professionals.",
         "Nimbus Robotics"),
        ("We are recruiting on behalf of our client Banqo Bank, a leading fintech.", "Banqo Bank"),
        ("We have partnered with Harrow Systems to hire an ML engineer.", "Harrow Systems"),
        ("Our client, Squid Power, is hiring a data scientist.", "Squid Power"),
    ]:
        v = ps.screen(row(desc=desc, company="Somebody Talent"))
        assert v.action == "flag" and "intermediary" in v.codes and v.real_employer == emp, (desc, v)


def test_intermediary_known_company_without_named_employer():
    v = ps.screen(row(company="RemoteStar", desc="We're looking for a Full Stack Engineer on our Java backend."))
    assert "intermediary" in v.codes and v.real_employer == ""
    assert dict(v.reasons)["intermediary"] == "employer not named"
    assert "intermediary" in codes(company="bridgehire", desc="Build things.")       # case-insensitive


def test_not_intermediary():
    for desc in ["Our clients include Snackhub and Ledger Press.",
                 "We partnered with Lumora AI to build our assistant.",
                 "You will work on behalf of customers to resolve issues.",
                 "Build RAG systems in Python."]:
        assert "intermediary" not in codes(desc=desc), desc
    assert "intermediary" not in codes(company="Bridgehire Aviation UK Limited", desc="Build flight software.")
    # false positives seen in the 2026-12-24 staging scan
    for co, desc in [
        ("Anthropic", "We partner with vetted recruiting agencies who will identify themselves as "
                      "working on behalf of Anthropic. Be cautious of anyone else."),
        ("Planvex", "If you receive an email purportedly from, for, or on behalf of Planvex, tell us."),
        ("Cobaltix", "You will help our client modernise their data platform."),
        ("Vespucci", "We are hiring for AI Platform Engineers in Edinburgh."),
        ("Banqo", "We are recruiting for Backend Engineers across our teams."),
        ("Harbour Consulting Group (HCG)", "Applications are handled on behalf of HCG X. Apply now."),
    ]:
        assert "intermediary" not in codes(company=co, desc=desc), (co, desc)


def test_intermediary_name_capture_edges():
    v = ps.screen(row(company="Orion Electrotech", desc="Our client, Fusiq , is a rapidly growing firm."))
    assert v.real_employer == "Fusiq", v
    v = ps.screen(row(company="Agency", desc="Hiring on behalf of Acme Labs. Be quick to apply."))
    assert v.real_employer == "Acme Labs", v           # stops at the full stop
    v = ps.screen(row(company="Agency", desc="On behalf of our client Just Dine Takeaway.com we seek an engineer."))
    assert v.real_employer == "Just Dine Takeaway.com", v


def test_intermediary_stamped():
    r = row(desc="Bridgehire is collaborating with Nimbus Robotics to connect them with talent.", company="Bridgehire")
    ps.stamp(r, ps.screen(r))
    assert r["real_employer"] == "Nimbus Robotics" and "intermediary" in r["prescreen_codes"]


# ── combining + knobs ───────────────────────────────────────────────────────
def test_skip_wins_and_all_reasons_kept():
    v = ps.screen(row(desc="5+ years of experience. We cannot offer sponsorship. Our stack is Ruby on Rails."))
    assert v.action == "skip"
    assert {"experience", "no-sponsorship", "framework"} <= set(v.codes)
    assert v.skip_codes == ["experience", "framework"]     # UK no-sponsorship is a flag, not a skip reason
    assert ps.first_skip_code(v.codes) == "experience"


def test_uk_knob_can_switch_to_skip():
    old = ps.C["P"]["uk_no_sponsorship_action"]
    try:
        ps.C["P"]["uk_no_sponsorship_action"] = "skip"
        assert act(desc="We cannot offer sponsorship.") == "skip"
    finally:
        ps.C["P"]["uk_no_sponsorship_action"] = old


# ── wiring into prescore.py ─────────────────────────────────────────────────
def _score(**kw):
    r = row(**kw)
    s, why, sig, excl = prescore.score_row(r, prescore.compiled())
    return r, s, why, sig, excl


def test_prescore_excludes_skips_and_stamps_columns():
    r, s, why, sig, excl = _score(desc="You have 5+ years of experience building ML systems.")
    assert s == "" and excl == "prescreen: experience" and r["prescreen"] == "skip"
    assert "experience: 5y" in r["prescreen_evidence"]


def test_prescore_keeps_flags_scored():
    r, s, why, sig, excl = _score(desc="We are unable to offer visa sponsorship. Build RAG in Python.")
    assert s != "" and excl == "" and r["prescreen"] == "flag"
    assert "no sponsorship" in sig


def test_prescore_stamps_ftc_label():
    r, s, *_ = _score(desc="An 18-month fixed-term contract building RAG in Python.")
    assert s != "" and r["contract_label"] == "FTC 18m"


def test_summary_counts_skips_once_by_first_code():
    rows = []
    for d in ["We cannot offer sponsorship. 5+ years of experience.", "Our stack is Ruby on Rails.", "We cannot offer sponsorship.",
              "Build RAG in Python."]:
        r = row(desc=d)
        rows.append(ps.stamp(r, ps.screen(r)))
    s = ps.summary(rows)
    assert s["skip"] == {"experience": 1, "framework": 1}
    assert s["flag"] == {"no-sponsorship": 1}               # the skipped row's flag isn't counted
    assert s["total"] == 4


def test_glued_linkedin_sentences_are_split():
    # LinkedIn text drops the space after a full stop; one 1,258-char 'sentence' let an unrelated
    # "JavaScript/TypeScript" count as an alternative to Go (Zentrix, 2026-12-24)
    assert ps._sentences("microservices in Go.Proficiency in React and JavaScript/TypeScript.") == [
        "microservices in Go.", "Proficiency in React and JavaScript/TypeScript."]
    assert len(ps._sentences("Must-haves for this role:Strong Go experience.")) == 2
    for whole in ["Join our U.K.Team", "Built on ASP.NET Core", "Uses Node.js daily", "Work at Voyagr.com now"]:
        assert ps._sentences(whole) == [whole], whole
    desc = ("Here is what you will do:Designing microservices in Go, as part of our platform.Developing React "
            "components.Must-haves:Strong experience writing backend services in Go.Proficiency in React and "
            "modern JavaScript/TypeScript.")
    assert act(role="Fullstack Engineer (Go + React)", desc=desc) == "skip"


def test_go_title_with_plus_or_ampersand_skips():
    # Zentrix, first live run 2026-12-24: "(Go + React)" passed unflagged
    desc = "Designing and building scalable microservices in Go. Proficiency in React and modern JavaScript/TypeScript."
    for title in ["Full Stack Engineer (Go + React)", "Backend Engineer (Go & Kafka)"]:
        v = ps.screen(row(role=title, desc=desc))
        assert v.action == "skip" and "framework" in v.codes, (title, v)
    assert act(role="Software Engineer - Golang", desc="Strong proficiency in Golang, or equivalent.") == "pass"
    assert act(role="Go-to-Market Engineer (Python + SQL)", desc="Python services.") == "pass"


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

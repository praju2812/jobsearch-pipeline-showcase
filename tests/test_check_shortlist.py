#!/usr/bin/env python3
"""
Shortlist-gate guards (pipeline/check_shortlist.py). Self-contained: builds one GOOD and one
BAD sample shortlist in memory and a temp pipeline dir, so it needs no real pipeline data.

    python tests/test_check_shortlist.py

GOOD passes clean. BAD trips every rule: missing visa block, a UK row with 'not checked',
a score absent from the rubric CSV, and the banned sponsorship-spin phrases.
"""
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "pipeline"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import check_shortlist as cs       # noqa: E402
import candidate as content        # noqa: E402  (config/candidate.json: the visa block)

R = []
def ok(c, m): R.append(bool(c)); print(("PASS " if c else "FAIL ") + m)

RUBRIC_SCORES = {85, 78}

GOOD = f"""# Apply today — 2026-10-21

{content.VISA}

| Score | Role | Company | Market | Sponsor |
|-------|------|---------|--------|---------|
| 85 | AI/ML Engineer | Halcyon Labs | UK | licensed (A) |
| 78 | Backend Engineer | Swapsy | UK | uncertain — verify |
| 85 | AI Engineer | Tide Traders | NL | not recognised (IND) |
"""

BAD = """# Apply today — 2026-10-21

Great news: the Graduate Route covers you, so sponsorship is not a blocker. With 2 years of
experience you clear the Graduate Route bar and need no sponsorship needed anywhere.

| Score | Role | Company | Market | Sponsor |
|-------|------|---------|--------|---------|
| 85 | AI/ML Engineer | Halcyon Labs | UK | not checked |
| 99 | Backend Engineer | Swapsy | UK | licensed (A) |
"""

print("--- GOOD sample passes")
good = cs.check(GOOD, RUBRIC_SCORES)
ok(good == [], f"no problems: {good}")

print("--- BAD sample fails on every rule")
bad = cs.check(BAD, RUBRIC_SCORES)
joined = " | ".join(bad)
ok(any("visa" in p.lower() for p in bad), "flags the missing visa block")
ok(any("not checked" in p.lower() for p in bad), "flags the UK 'not checked' sponsor row")
ok(any("99" in p for p in bad), "flags score 99 absent from the rubric CSV")
ok(any("graduate route covers you" in p.lower() for p in bad), "flags 'Graduate Route covers you'")
ok(any("not a blocker" in p.lower() for p in bad), "flags 'not a blocker'")
ok(any("no sponsorship needed" in p.lower() for p in bad), "flags 'no sponsorship needed'")
ok(any("within 80" in p for p in bad), "flags '2 years' near 'Graduate Route'")

print("--- 'not a blocker' only fires in a sponsorship/visa sentence")
ok(cs.banned_phrase_problems("Sponsorship is not a blocker here.") != [],
   "flagged: 'not a blocker' alongside 'sponsorship'")
ok(cs.banned_phrase_problems("Your visa timing is not a blocker.") != [],
   "flagged: 'not a blocker' alongside 'visa'")
ok(cs.banned_phrase_problems("The office location is not a blocker for this role.") == [],
   "NOT flagged: 'not a blocker' with no sponsor/visa word")
ok(cs.banned_phrase_problems("Commute is not a blocker. Sponsorship is handled separately.") == [],
   "NOT flagged: 'not a blocker' and 'sponsorship' in different sentences")

print("--- file discovery: newest shortlist + latest rubric scores")
tmp = tempfile.mkdtemp(prefix="shortlist_test_")
with open(os.path.join(tmp, "rubric_2026-10-21.csv"), "w", encoding="utf-8") as f:
    f.write("role,company,rubric,verdict\nAI/ML Engineer,Halcyon Labs,85,APPLY\nBackend Engineer,Swapsy,78,APPLY\n")
with open(os.path.join(tmp, "shortlist_2026-10-20.md"), "w", encoding="utf-8") as f:
    f.write(BAD)
with open(os.path.join(tmp, "shortlist_2026-10-21.md"), "w", encoding="utf-8") as f:
    f.write(GOOD)
ok(cs.latest_shortlist(tmp).endswith("shortlist_2026-10-21.md"), "picks the newest shortlist by date")
ok(cs.latest_rubric_scores(tmp) == {85, 78}, f"reads rubric scores: {cs.latest_rubric_scores(tmp)}")
with open(cs.latest_shortlist(tmp), encoding="utf-8") as f:
    ok(cs.check(f.read(), cs.latest_rubric_scores(tmp)) == [], "newest (GOOD) shortlist passes end-to-end")

print("--- transcript scan: last assistant message is read, and its phrases are checked")
tpath = os.path.join(tmp, "transcript.jsonl")
with open(tpath, "w", encoding="utf-8") as f:
    f.write('{"type":"user","message":{"role":"user","content":"find jobs"}}\n')
    f.write('{"type":"assistant","message":{"role":"assistant","content":[{"type":"text",'
            '"text":"Here is an early note."}]}}\n')
    f.write('{"type":"assistant","message":{"role":"assistant","content":[{"type":"text",'
            '"text":"Good news: the Graduate Route covers you, so you are fine."}]}}\n')
last = cs.last_assistant_text(tpath)
ok(last is not None and "covers you" in last, f"reads the LAST assistant message: {last!r}")
ok(cs.banned_phrase_problems(last) != [], "chat-message scan flags the banned phrase")

print("--- cover letters are scanned for banned phrases too")
cldir = os.path.join(tmp, "cover_letters"); os.makedirs(cldir, exist_ok=True)
with open(os.path.join(cldir, "good_letter.md"), "w", encoding="utf-8") as f:
    f.write("Dear team,\n\nI hold a UK Student visa and the Graduate Route, so I can work "
            "without sponsorship during that window.\n\nAlex\n")
with open(os.path.join(cldir, "bad_letter.md"), "w", encoding="utf-8") as f:
    f.write("Dear team,\n\nDon't worry about sponsorship: the Graduate Route covers you.\n\nAlex\n")
clp = cs.cover_letter_problems(cldir)
ok(any("bad_letter.md" in p for p in clp), f"flags the bad cover letter: {clp}")
ok(not any("good_letter.md" in p for p in clp), "clean cover letter passes")

print(f"\n{sum(R)}/{len(R)} passed")
sys.exit(0 if all(R) else 1)

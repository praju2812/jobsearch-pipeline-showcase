#!/usr/bin/env python3
"""
End-to-end check on SYNTHETIC postings (fixtures/jobs/sample_postings.json): every post-pull
filter and pre-screen rule, plus the false-positive traps found on real data, run through
the same functions a live pull uses (common.annotate / drop_reason, prescreen.screen,
prescore.score_row). No network, no real data.

    python tests/test_fixture_pipeline.py
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import common     # noqa: E402
import prescore   # noqa: E402
import prescreen  # noqa: E402

R = []
def ok(c, m): R.append(bool(c)); print(("PASS " if c else "FAIL ") + m)

POSTINGS = json.load(open(os.path.join(ROOT, "fixtures", "jobs", "sample_postings.json")))["postings"]
C = prescore.compiled()


def staged(p):
    r = {c: "" for c in common.FIELDS}
    r.update({k: p[k] for k in ("role", "company", "location", "description", "sponsor_licensed")})
    r.update({"url": f"https://board.example/{p['id']}", "source": "fixture", "created": "2026-12-24"})
    common.annotate(r)
    return r


ok(len(POSTINGS) >= 15, f"{len(POSTINGS)} synthetic postings loaded")
for p in POSTINGS:
    r = staged(p)
    why = common.drop_reason(r)
    if p["expect_drop"]:
        ok(p["expect_drop"] in why, f"{p['id']}: dropped at pull ({why or 'kept'})")
        continue
    ok(why == "", f"{p['id']}: kept at pull{(' -- dropped: ' + why) if why else ''}")
    v = prescreen.screen(r)
    ok(v.action == p["expect_action"], f"{p['id']}: pre-screen {v.action} (want {p['expect_action']}) {v.codes}")
    missing = [c for c in p["expect_codes"] if c not in v.codes]
    ok(not missing, f"{p['id']}: codes {v.codes} include {p['expect_codes']}")
    if "expect_label" in p:
        ok(v.label.startswith(p["expect_label"]), f"{p['id']}: contract label {v.label!r}")
    if "expect_real_employer" in p:
        ok(v.real_employer == p["expect_real_employer"], f"{p['id']}: real employer {v.real_employer!r}")
    if "expect_learning_language" in p:
        ok(prescore.primary_learning_language(r) == p["expect_learning_language"],
           f"{p['id']}: learning-language penalty applies ({prescore.primary_learning_language(r)!r})")
    s, _, _, excl = prescore.score_row(r, C)
    if v.action == "skip":
        ok(s == "" and excl, f"{p['id']}: a skip has a blank prescore and an excluded reason")
    else:
        ok(isinstance(s, int) and 1 <= s <= 100, f"{p['id']}: scored {s}")

print(f"\n{sum(R)}/{len(R)} passed")
sys.exit(0 if all(R) else 1)

#!/usr/bin/env python3
"""
Ground-truth guard (CLAUDE.md rule 1): every skill listed in a CV skills section must trace
to RESUME_MASTER.md. Fails if any significant token of any skill item is absent from the
master. Covers the base skill sets (ML, AI, BE) in the candidate's cv_content.json and any
per-role `skills_lines` override in applications/*.config.json (fixtures/candidate/ in this
repo: a fictional candidate).

    python tests/test_skills_traceable.py
"""
import csv
import glob
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import candidate  # noqa: E402

C = candidate.cv_content()
MASTER = open(candidate.MASTER_PATH, encoding="utf-8").read().lower()
# Connector / filler tokens that carry no skill identity.
STOP = {"and", "with", "the", "for", "of", "in", "a", "to", "or", "incl", "etc", "e.g",
        "including", "+", "on", "an"}

R = []
def ok(c, m): R.append(bool(c)); print(("PASS " if c else "FAIL ") + m)


def leaf_items(line):
    """Comma-separated skills, with parenthetical lists flattened into their own items."""
    line = line.replace("(", ", ").replace(")", "")
    return [x.strip() for x in line.split(",") if x.strip()]


def tokens(item):
    item = re.sub(r"[^a-z0-9+#./ -]", " ", item.lower())
    return [t for t in re.split(r"[ /]+", item) if t and t not in STOP and len(t) >= 2]


def check(source, lines, record=True):
    bad = []
    for label, val in lines:
        for item in leaf_items(val):
            for t in tokens(item):
                if t not in MASTER:
                    bad.append(f"{source} | {label} | '{item}' token '{t}' NOT in RESUME_MASTER.md")
    for b in bad:
        print("   " + b)
    if record:
        ok(not bad, f"{source}: every skill token traces to the master ({len(bad)} untraceable)")
    return bad


# Submitted applications are frozen: their CV went out as rendered, so a later master rewording
# must not fail them. Each config with a skills override names its tracker row explicitly as
# "tracker_key": "<company> | <exact tracker title>" ("none" for CVs that aren't applications,
# e.g. the generic CV). The config is frozen when that row has an applied date.
TRACKER = candidate.tracker_path()
TRACKER_ROWS = list(csv.DictReader(open(TRACKER, encoding="utf-8"))) if os.path.exists(TRACKER) else None


def linked_row(name, key):
    """The one tracker row a tracker_key names; records a FAIL and returns None otherwise."""
    if TRACKER_ROWS is None:
        ok(False, f"{name}: {TRACKER} missing, cannot resolve tracker_key")
        return None
    company, _, role = key.partition(" | ")
    hits = [r for r in TRACKER_ROWS if r["company"] == company and r["role"] == role]
    ok(len(hits) == 1, f"{name}: tracker_key matches exactly one tracker row ({len(hits)} found)")
    return hits[0] if len(hits) == 1 else None


def no_brackets(source, lines, record=True):
    """Skills lines carry no bracketed qualifiers (2026-10-30). Qualifiers such as
    "(coursework)" or "(Ops-owned)" stay in RESUME_MASTER.md and interview answers; an item
    that is only defensible with its qualifier is left off the CV instead."""
    bad = [f"{label}: {val}" for label, val in lines if any(c in label + val for c in "()")]
    for b in bad:
        print("   " + b)
    if record:
        ok(not bad, f"{source}: no bracketed qualifiers in the skills lines")
    return bad


# base variants
for v in ("ML", "AI", "BE"):
    check(f"skills[{v}]", C["skills"][v])
    no_brackets(f"skills[{v}]", C["skills"][v])

# per-role skills_lines overrides
skipped = []
for cfg_path in sorted(glob.glob(candidate.APPLICATIONS_GLOB)):
    name = os.path.basename(cfg_path)
    cfg = json.load(open(cfg_path))
    sl = cfg.get("recipe", {}).get("skills_lines")
    if not sl:
        continue
    key = cfg.get("tracker_key")
    if not key:
        ok(False, f"{name}: has a skills override but no tracker_key")
        continue
    if key != "none":
        row = linked_row(name, key)
        if row is None:
            continue
        if row["applied_date"].strip():
            skipped.append(f"{name} <- applied {row['applied_date']} | {key}")
            continue
    check(name, [(a, b) for a, b in sl])
    no_brackets(name, [(a, b) for a, b in sl])

print("--- the guard trips on a skill the master does not list")
ok(len(check("planted skills line", [("Data", "Kafka, Airflow")], record=False)) == 2,
   "a skills line naming Kafka / Airflow is caught")
ok(no_brackets("planted bracket", [("Infra", "Terraform (coursework)")], record=False),
   "a bracketed qualifier is caught")

print(f"\nSkipped {len(skipped)} submitted config(s) (frozen: linked tracker row has an applied date):")
for s in skipped:
    print("   " + s)

print(f"\n{sum(R)}/{len(R)} passed")
sys.exit(0 if all(R) else 1)

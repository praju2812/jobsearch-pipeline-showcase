#!/usr/bin/env python3
"""
Narrower ground-truth guard (CLAUDE.md rule 1) over the CV SUMMARIES and PROJECT BULLETS
(the prose the skills test does not see). It is deliberately a TOOL-NOUN check: it scans for
named technologies/tools from a known vocabulary and fails if one appears in a summary or
project bullet but is absent from the candidate's RESUME_MASTER.md (fixtures/candidate/ in this
repo: a fictional candidate). It ignores ordinary prose, numbers and
metrics, so it catches a stray "Bedrock" / "Kafka" / "Pulumi" without drowning in false
positives on digits and connective words.

LIMITATION (by design): this does NOT catch claim-level details — e.g. "idempotent on
natural keys" or "caught a silent null-on-malformed-date failure". A claim can
use only tools that are all in the master yet still overstate what was done. Those stay a
REVIEW-TIME check at tailor time (every claim drawn from RESUME_MASTER.md), not an automated
one. This guard only polices named tools.

    python tests/test_claims_traceable.py
"""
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

# Named tools/technologies we police. Includes everything our CVs legitimately use (all of
# which are in the master) AND common EXTERNAL tools we do not have, so the guard trips if one
# is ever slipped into a summary or bullet without being added to the master first.
KNOWN_TOOLS = {
    # ours (expected in master)
    "pytorch", "scikit-learn", "pandas", "numpy", "mlflow", "sentence-transformers",
    "bm25", "langchain", "chromadb", "rrf", "reciprocal rank fusion", "hugging face",
    "docker", "kubernetes", "git", "junit", "k6", "fastapi", "spring boot", "java",
    "python", "sql", "postgresql", "elasticsearch", "pytest",
    # external tools we do NOT claim (guard against accidental use)
    "bedrock", "agentcore", "pulumi", "kafka", "langgraph", "react", "node.js", "nodejs",
    "terraform", "typescript", "azure", "gcp", "databricks", "snowflake", "airflow",
    "ray", "jax", "spark", "strands agents", "cosmos db", "synapse",
}


def present(tool, text):
    return re.search(r"(?<![a-z0-9])" + re.escape(tool) + r"(?![a-z0-9])", text) is not None


def check(source, text):
    t = text.lower()
    bad = [tool for tool in KNOWN_TOOLS if present(tool, t) and not present(tool, MASTER)]
    for b in bad:
        print(f"   {source}: tool '{b}' used but NOT in RESUME_MASTER.md")
    return bad


R = []
def ok(c, m): R.append(bool(c)); print(("PASS " if c else "FAIL ") + m)

sources = []
# base + EU summaries
for v in ("ML", "AI"):
    sources.append((f"summary[{v}]", C["summary"][v]))
    sources.append((f"summary_eu[{v}]", C["summary_eu"][v]))
# per-role summary overrides
for cfg_path in sorted(glob.glob(candidate.APPLICATIONS_GLOB)):
    st = json.load(open(cfg_path)).get("recipe", {}).get("summary_text")
    if st:
        sources.append((f"{os.path.basename(cfg_path)} summary", st))
# project bullets
for key, blk in C["projects"].items():
    for i, b in enumerate(blk["bullets"]):
        sources.append((f"projects[{key}] bullet {i}", b))

bad_total = 0
for src, text in sources:
    bad = check(src, text)
    bad_total += len(bad)
ok(bad_total == 0, f"summaries + project bullets: every named tool traces to the master "
                   f"({bad_total} untraceable, across {len(sources)} sources)")
ok(len(sources) >= 6, f"the fixture CV has summaries, overrides and bullets to check ({len(sources)})")

print("--- the guard trips on a tool the master does not list")
ok(check("planted bullet", "Streamed shipment events through Kafka into PostgreSQL.") == ["kafka"],
   "a bullet naming Kafka (absent from the master) is caught; PostgreSQL (present) is not")
ok(check("planted summary", "Deployed agents on Bedrock with Terraform.") != [],
   "Bedrock / Terraform in a summary are caught")

print(f"\n{sum(R)}/{len(R)} passed")
sys.exit(0 if all(R) else 1)

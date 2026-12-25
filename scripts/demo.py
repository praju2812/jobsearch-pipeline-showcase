#!/usr/bin/env python3
"""
Run the whole pipeline on SYNTHETIC data, with no API keys and no network:

    python scripts/demo.py               # writes demo_out/ (gitignored)
    python scripts/demo.py --out /tmp/x

Stages fixtures/jobs/sample_postings.json through the same merge a live pull uses
(annotate, post-pull filters, dedupe, tracker exclusion against fixtures/tracker.sample.csv),
then runs the real CLIs in order: check_sponsors.py (against the fictional register sample),
prescore.py (pre-screen + score), shortlist.py (daily_<date>.md) and the shortlist gate
pipeline/check_shortlist.py. Exits non-zero if any step fails.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import common  # noqa: E402

FIX = os.path.join(ROOT, "fixtures")


def stage(out_dir):
    os.makedirs(out_dir, exist_ok=True)
    tracker = os.path.join(out_dir, "tracker.csv")
    shutil.copyfile(os.path.join(FIX, "tracker.sample.csv"), tracker)
    postings = json.load(open(os.path.join(FIX, "jobs", "sample_postings.json")))["postings"]
    pulled = [{"role": p["role"], "company": p["company"], "location": p["location"],
               "description": p["description"], "url": f"https://board.example/{p['id']}",
               "source": "fixture", "created": "2026-12-24"} for p in postings]
    out = os.path.join(out_dir, "to_review.csv")
    if os.path.exists(out):
        os.remove(out)
    counts = common.merge_into_review(pulled, out_path=out, tracker_path=tracker)
    return out, tracker, counts


def _show(c):
    return os.path.relpath(c, ROOT) if os.path.isabs(c) and c.startswith(ROOT) else c


def run(cmd):
    print(f"\n$ python {' '.join(_show(c) for c in cmd)}")
    return subprocess.run([sys.executable] + cmd, cwd=ROOT).returncode


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join(ROOT, "demo_out"))
    args = ap.parse_args(argv)
    out, tracker, counts = stage(args.out)
    print(f"Staged synthetic postings -> {_show(out)}: {counts}")
    steps = [
        [os.path.join(HERE, "check_sponsors.py"), "--csv", out,
         "--register", os.path.join(FIX, "registers", "uk_sponsor_register.sample.csv")],
        [os.path.join(HERE, "prescore.py"), "--csv", out, "--top", "10"],
        [os.path.join(HERE, "shortlist.py"), "--csv", out, "--tracker", tracker],
    ]
    for cmd in steps:
        rc = run(cmd)
        if rc:
            print(f"\nstep failed (exit {rc}): {os.path.basename(cmd[0])}")
            return rc
    # The shortlist gate's text rules (the same ones the Stop hook applies): the visa block
    # is present verbatim and no sponsorship-spin phrase appears.
    sys.path.insert(0, os.path.join(ROOT, "pipeline"))
    import candidate
    import check_shortlist
    daily = sorted(f for f in os.listdir(args.out) if f.startswith("daily_") and f.endswith(".md"))[-1]
    path = os.path.join(args.out, daily)
    text = open(path, encoding="utf-8").read()
    problems = ([] if candidate.VISA in text else ["visa block missing"]) + \
        check_shortlist.banned_phrase_problems(text)
    print(f"\nShortlist gate on {daily}: " + ("OK" if not problems else "; ".join(problems)))
    if problems:
        return 1
    print(f"Demo complete. Shortlist: {_show(path)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

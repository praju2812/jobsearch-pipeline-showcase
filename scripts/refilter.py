#!/usr/bin/env python3
"""
One-off re-filter of rows ALREADY staged in pipeline/to_review.csv, using the same
post-pull rules every new pull gets (title exclusions, clearance, nationality, NL/DE/LU
language requirement — all from config/search.json). Dropped rows are MOVED, not deleted:
they are appended to pipeline/archive/refiltered_<YYYY-MM-DD>.csv with a drop_reason
column, so nothing is lost.

Usage:
    python scripts/refilter.py            # archive matching rows, rewrite to_review.csv
    python scripts/refilter.py --dry-run  # report only
    python scripts/refilter.py --restore pipeline/archive/refiltered_<date>.csv
        # move archived rows that the CURRENT rules no longer drop back into to_review.csv
"""

import argparse
import csv
import os
from datetime import date

from common import OUT_PATH, annotate, drop_reason

csv.field_size_limit(10 ** 9)
ARCHIVE_DIR = os.path.join(os.path.dirname(os.path.abspath(OUT_PATH)), "archive")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", default=OUT_PATH)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--restore", metavar="ARCHIVE_CSV",
                    help="move archived rows that current rules no longer drop back into to_review.csv")
    args = ap.parse_args()
    if args.restore:
        return restore(args.restore, args.csv, args.dry_run)

    with open(args.csv, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        rows, header = list(reader), list(reader.fieldnames or [])

    kept, moved, by_rule = [], [], {}
    for r in rows:
        annotate(r)
        reason = drop_reason(r)
        if reason:
            r["drop_reason"] = reason
            moved.append(r)
            by_rule.setdefault(reason, []).append(r.get("role") or "")
        else:
            kept.append(r)

    print(f"Re-filter: {len(rows)} staged rows -> keep {len(kept)}, archive {len(moved)}.")
    for reason, titles in sorted(by_rule.items(), key=lambda kv: -len(kv[1])):
        print(f"  - {reason}: {len(titles)}  e.g. {'; '.join(list(dict.fromkeys(titles))[:5])}")
    if args.dry_run or not moved:
        return

    cols = header + [c for c in ("posted_date", "date_unknown", "role_family", "language_note")
                     if c not in header]
    os.makedirs(ARCHIVE_DIR, exist_ok=True)
    arch = os.path.join(ARCHIVE_DIR, f"refiltered_{date.today().isoformat()}.csv")
    new_file = not os.path.exists(arch)
    with open(arch, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols + ["drop_reason"], extrasaction="ignore")
        if new_file:
            w.writeheader()
        w.writerows(moved)
    with open(args.csv, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(kept)
    print(f"Archived {len(moved)} rows -> {os.path.normpath(arch)}")


def restore(archive, staged, dry_run=False):
    with open(archive, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        arch, arch_cols = list(reader), list(reader.fieldnames or [])
    back, stay = [], []
    for r in arch:
        (stay if drop_reason(annotate(dict(r))) else back).append(r)
    for r in back:
        print(f"  restore: {r.get('role')} | {r.get('company')} | was '{r.get('drop_reason')}'")
    print(f"Restore: {len(back)} of {len(arch)} archived rows pass the current rules.")
    if dry_run or not back:
        return
    with open(staged, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        rows, cols = list(reader), list(reader.fieldnames or [])
    have = {(r.get("url") or r.get("id")) for r in rows}
    for r in back:
        if (r.get("url") or r.get("id")) not in have:
            r.pop("drop_reason", None)
            rows.append(annotate(r))
    with open(staged, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    with open(archive, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=arch_cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(stay)
    print(f"Moved {len(back)} rows back into {os.path.normpath(staged)}")


if __name__ == "__main__":
    main()

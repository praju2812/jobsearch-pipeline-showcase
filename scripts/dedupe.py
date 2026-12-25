#!/usr/bin/env python3
"""
Re-dedupe rows ALREADY staged in pipeline/to_review.csv using the current matching logic in
common.match_keys (normalised company + city + ATS job-id). New pulls dedupe on the way in;
this collapses duplicates that slipped in before the matching improved (the Scarlet 'London
Office' vs 'London, UK' and Voyagr.com 'Amsterdam Campus' vs 'Amsterdam' cases).

    python scripts/dedupe.py              # DRY RUN: list the groups that would merge
    python scripts/dedupe.py --apply      # collapse them and rewrite to_review.csv

Apply reuses common.merge_into_review([]), so the richer copy survives and carried columns
(sponsor_*, prescore, ...) are preserved, exactly as a pull would dedupe.
"""
import argparse
import csv
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import common  # noqa: E402

csv.field_size_limit(10 ** 9)


def groups(rows):
    """Replicate merge_into_review's grouping: a row joins an existing group when any of its
    lookup keys is already registered. Returns the list of groups (each a list of rows)."""
    index, grps = {}, []
    for row in rows:
        if not (row.get("role") or "").strip():
            continue
        lookup, ids = common.match_keys(row)
        hit = next((index[k] for k in lookup if k in index), None)
        if hit is None:
            grps.append([row])
            hit = len(grps) - 1
        else:
            grps[hit].append(row)
        for k in ids:
            index[k] = hit
    return grps


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", default=common.OUT_PATH)
    ap.add_argument("--apply", action="store_true", help="collapse duplicates and rewrite")
    args = ap.parse_args()

    with open(args.csv, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    dupes = [g for g in groups(rows) if len(g) > 1]
    total_extra = sum(len(g) - 1 for g in dupes)

    print(f"{len(rows)} staged rows -> {len(dupes)} duplicate group(s), "
          f"{total_extra} row(s) would be removed.\n")
    for g in sorted(dupes, key=lambda g: -len(g)):
        survivor = max(g, key=common.richness)
        print(f"  MERGE {len(g)}x: {(g[0].get('role') or '')[:46]} — {g[0].get('company')}")
        for r in g:
            mark = "KEEP " if r is survivor else "drop "
            print(f"      {mark}[{(r.get('location') or '')[:24]:24}] "
                  f"{(r.get('source') or ''):18} {(r.get('url') or '')[:70]}")
    if not dupes:
        print("  (no duplicates under the current matching logic)")

    if not args.apply:
        print("\nDRY RUN -- re-run with --apply to collapse these.")
        return
    stats = common.merge_into_review([], out_path=args.csv)
    print(f"\nApplied. to_review.csv now {stats['merged']} rows "
          f"({stats['existing'] - stats['merged']} removed, {stats['dropped']} tracker-actioned).")


if __name__ == "__main__":
    main()

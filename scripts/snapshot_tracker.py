#!/usr/bin/env python3
"""
Snapshot pipeline/tracker.csv into a persistent folder OUTSIDE the repo before any bulk
edit, so a bad rewrite can always be rolled back. tracker.csv is gitignored, so git cannot
recover it; session scratchpads under /private/tmp do not survive either.

Each snapshot is a byte-identical copy (line endings and mtime kept) named
tracker_<YYYY-MM-DD_HHMMSS>[_<label>].csv. Default folder: ~/Documents/Job/tracker_backups,
overridable with the TRACKER_BACKUP_DIR environment variable.

    python scripts/snapshot_tracker.py --label before-followup-rules
    python scripts/snapshot_tracker.py                 # unlabelled
"""
import argparse
import os
import re
import shutil
import sys
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
TRACKER_PATH = os.path.normpath(os.path.join(HERE, "..", "pipeline", "tracker.csv"))
BACKUP_DIR = os.environ.get("TRACKER_BACKUP_DIR",
                            os.path.expanduser("~/Documents/Job/tracker_backups"))


def snapshot(label=None, src=TRACKER_PATH, dest_dir=BACKUP_DIR, when=None):
    """Copy src to dest_dir as tracker_<timestamp>[_<label>].csv. Returns the new path.
    Never overwrites an existing snapshot."""
    if not os.path.exists(src):
        raise FileNotFoundError(f"no tracker to snapshot at {src}")
    os.makedirs(dest_dir, exist_ok=True)
    stamp = (when or datetime.now()).strftime("%Y-%m-%d_%H%M%S")
    slug = re.sub(r"[^A-Za-z0-9]+", "-", label).strip("-") if label else ""
    out = os.path.join(dest_dir, f"tracker_{stamp}" + (f"_{slug}" if slug else "") + ".csv")
    if os.path.exists(out):
        raise FileExistsError(f"snapshot already exists: {out}")
    shutil.copy2(src, out)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--label", help="short reason, e.g. before-followup-rules")
    args = ap.parse_args()
    try:
        print("Snapshot:", snapshot(args.label))
    except (FileNotFoundError, FileExistsError) as e:
        print(f"snapshot_tracker: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

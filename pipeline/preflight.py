#!/usr/bin/env python3
"""
Step 1 of find-jobs and score-jobs: prove the sponsor registers are present and loadable
BEFORE any pull or scoring runs, so sponsor status can never silently become "not checked".

Prints each register's fixed path, licensed-organisation count and file date. Exits:
  0  every register loaded
  1  at least one register is missing or unreadable (the message names the expected path)

    python pipeline/preflight.py
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts"))

import registers  # noqa: E402


COUNTRIES = ("uk", "nl")


def main():
    print("preflight: sponsor registers (config/registers.yaml)")
    print("-" * 64)
    ok_all = True
    for c in COUNTRIES:
        ok, path, rows, fdate, err = registers.register_meta(c)
        if ok:
            print(f"  [OK]   {c.upper()}: {path}")
            print(f"         {rows:,} licensed organisations · file dated {fdate}")
        else:
            ok_all = False
            print(f"  [FAIL] {c.upper()}: {path}")
            print(f"         {err}")
    print("-" * 64)
    if ok_all:
        print("preflight OK — registers present. Safe to pull / score.")
        return 0
    print("preflight FAILED — fix the register(s) above before pulling or scoring. "
          "Sponsor status will NOT be guessed.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())

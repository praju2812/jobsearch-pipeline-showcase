#!/usr/bin/env python3
"""
The synthetic end-to-end demo (scripts/demo.py) runs clean in a temp dir: stage fixtures ->
sponsor check -> prescore -> shortlist -> shortlist gate. No network, no keys.

    python tests/test_demo.py
"""
import contextlib
import io
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import demo  # noqa: E402

R = []
def ok(c, m): R.append(bool(c)); print(("PASS " if c else "FAIL ") + m)

with tempfile.TemporaryDirectory() as d:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = demo.main(["--out", d])
    out = buf.getvalue()
    ok(rc == 0, f"demo exits 0 (got {rc})")
    daily = [f for f in os.listdir(d) if f.startswith("daily_") and f.endswith(".md")]
    ok(len(daily) == 1, f"one daily shortlist written ({daily})")
    md = open(os.path.join(d, daily[0]), encoding="utf-8").read() if daily else ""
    ok("**Visa and availability**" in md, "shortlist carries the visa block")
    ok("intermediary (employer: Banqo Bank)" in md, "intermediary post shows the real employer")
    ok("Senior Machine Learning Engineer" not in md, "title-excluded role never reaches the shortlist")
    ok("| Machine Learning Engineer | Halcyon Labs" not in md, "a role already in the tracker is excluded")
    ok("Shortlist gate on" in out and ": OK" in out, "shortlist gate passes")

print(f"\n{sum(R)}/{len(R)} passed")
sys.exit(0 if all(R) else 1)

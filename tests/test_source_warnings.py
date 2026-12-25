#!/usr/bin/env python3
"""
Source pulls in the daily job report a partial failure as a 'WARNING:' line, which
daily_pull.run_steps logs to the source's run-log row and the shortlist puts on top.
Offline: the HTTP calls and the merge are stubbed.

    python tests/test_source_warnings.py
"""
import contextlib
import io
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
os.chdir(ROOT)
import daily_pull  # noqa: E402

R = []
def ok(c, m): R.append(bool(c)); print(("PASS " if c else "FAIL ") + m)

MERGE = {"new": 0, "dropped": 0, "merged": 0}


def run(mod, argv, patches):
    """Run mod.main() with attributes patched; return (stdout, exit code, merged?)."""
    merged = []
    patches = dict(patches, merge_into_review=lambda rows: merged.append(rows) or MERGE)
    saved = {k: getattr(mod, k) for k in patches}
    saved_sleep, saved_argv = mod.time.sleep, sys.argv
    for k, v in patches.items():
        setattr(mod, k, v)
    mod.time.sleep, sys.argv = (lambda s: None), argv
    out, code = io.StringIO(), 0
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            mod.main()
    except SystemExit as e:
        code = e.code
    finally:
        for k, v in saved.items():
            setattr(mod, k, v)
        mod.time.sleep, sys.argv = saved_sleep, saved_argv
    return out.getvalue(), code, bool(merged)


# ── freehire ──
import freehire_pull as fh  # noqa: E402
bad = fh.QUERIES[0]


def api_some(params):
    if dict(params)["q"] == bad:
        raise OSError("HTTP 502")
    return {"data": []}


out, code, merged = run(fh, ["freehire_pull.py", "--days", "2"], {"api_get": api_some})
warns = daily_pull.warnings_in(out)
ok(len(warns) == 1 and f"1 of {len(fh.QUERIES)} freehire queries failed" in warns[0] and bad in warns[0],
   "freehire: one failed query -> a WARNING naming it")
ok(code == 0 and merged, "freehire: the other queries still merge")
out, code, merged = run(fh, ["freehire_pull.py"], {"api_get": lambda p: {"data": []}})
ok(daily_pull.warnings_in(out) == [] and merged, "freehire: clean run -> no warning")
out, code, merged = run(fh, ["freehire_pull.py"], {"api_get": lambda p: (_ for _ in ()).throw(OSError("down"))})
ok(code and not merged, "freehire: every query failed -> non-zero exit, nothing written (logged as FAILED)")

# ── ATS boards ──
import ats_pull as at  # noqa: E402


def provider_some(entry):
    if entry["name"] == "Example Ashby Co":
        raise OSError("HTTP 500")
    return []


stub = {p: provider_some for p in at.PROVIDERS}
out, code, merged = run(at, ["ats_pull.py", "--days", "2"], {"PROVIDERS": stub})
warns = daily_pull.warnings_in(out)
ok(len(warns) == 1 and "ATS boards failed (Example Ashby Co)" in warns[0], "ATS: one failed board -> a WARNING naming it")
ok(code == 0 and merged, "ATS: the other boards still merge")
out, code, merged = run(at, ["ats_pull.py"], {"PROVIDERS": {p: (lambda e: []) for p in at.PROVIDERS}})
ok(daily_pull.warnings_in(out) == [] and merged, "ATS: clean run -> no warning")

print(f"\n{sum(R)}/{len(R)} passed")
sys.exit(0 if all(R) else 1)

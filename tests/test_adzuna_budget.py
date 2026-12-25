#!/usr/bin/env python3
"""
Adzuna monthly call budget (scripts/adzuna_pull.py; config/search.json -> adzuna): every call
is logged, a WARNING at 80% of the limit, Adzuna skipped for the rest of the month at 100%.

    python tests/test_adzuna_budget.py
"""
import contextlib
import io
import os
import sys
import tempfile
from datetime import date

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
os.chdir(ROOT)
import adzuna_pull as az  # noqa: E402

R = []
def ok(c, m): R.append(bool(c)); print(("PASS " if c else "FAIL ") + m)

ok(az.budget_cfg() == (1000, 0.8), "default budget: 1,000 calls/month, warn at 80%")

# ── planning ──
ok(az.plan_calls(14, 0, 1000) == (14, ""), "plenty left: full run, no warning")
ok(az.plan_calls(14, 986, 1000) == (14, ""), "exactly reaching the limit is allowed")
n, w = az.plan_calls(49, 980, 1000)
ok(n == 20 and "limited to 20 of 49" in w, "a run that would cross the limit makes only the calls left")
n, w = az.plan_calls(14, 1000, 1000)
ok(n == 0 and "skipped" in w and "next month" in w, "at the limit: skipped for the rest of the month")
ok(az.usage_warning(799, 1000, 0.8) == "", "below 80%: no warning")
ok("800 of 1000 (80%" in az.usage_warning(800, 1000, 0.8), "at 80%: warning")

# ── the counter ──
with tempfile.TemporaryDirectory() as d:
    p = os.path.join(d, "calls.csv")
    ok(az.month_calls(path=p) == 0, "no log yet -> 0")
    az.record_calls(14, "london", path=p, day=date(2026, 12, 24))
    az.record_calls(49, "uk", path=p, day=date(2026, 12, 28))
    az.record_calls(14, "london", path=p, day=date(2027, 1, 1))
    az.record_calls(0, "london", path=p, day=date(2027, 1, 2))
    ok(az.month_calls("2026-12", path=p) == 63, "December sums its runs")
    ok(az.month_calls("2027-01", path=p) == 14, "a new month starts from zero")


# ── main(): the real loop honours the budget and logs every call ──
def run_main(used, limit, fail_all=False):
    with tempfile.TemporaryDirectory() as d:
        log = os.path.join(d, "calls.csv")
        if used:
            az.record_calls(used, "london", path=log)
        calls, merged = [], []
        saved = (az.CALLS_LOG, az.fetch, az.merge_into_review, az.budget_cfg, az.time.sleep, sys.argv)
        az.CALLS_LOG = log
        az.fetch = lambda *a: calls.append(a) or (None if fail_all else [])
        az.merge_into_review = lambda rows: merged.append(rows) or {"new": 0, "dropped": 0, "merged": 0}
        az.budget_cfg = lambda: (limit, 0.8)
        az.time.sleep = lambda s: None
        sys.argv = ["adzuna_pull.py", "--scope", "london"]
        os.environ.setdefault("ADZUNA_APP_ID", "test")
        os.environ.setdefault("ADZUNA_APP_KEY", "test")
        out, code = io.StringIO(), 0
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
                az.main()
        except SystemExit as e:
            code = e.code
        finally:
            az.CALLS_LOG, az.fetch, az.merge_into_review, az.budget_cfg, az.time.sleep, sys.argv = saved
            logged = az.month_calls(path=log)
        return len(calls), logged, out.getvalue(), bool(merged), code


planned = len(az.SCOPES["london"])
n, logged, out, merged, code = run_main(0, 1000)
ok(n == planned and logged == planned and "WARNING" not in out, f"normal day: {planned} calls, all logged")
n, logged, out, merged, code = run_main(790, 1000)
ok(n == planned and "WARNING: Adzuna calls this month" in out, "crossing 80% prints a WARNING")
n, logged, out, merged, code = run_main(1000, 1000)
ok(n == 0 and logged == 1000 and "WARNING: Adzuna skipped" in out and not merged and not code,
   "at 100%: no calls, nothing merged, exit 0 with a WARNING")
n, logged, out, merged, code = run_main(995, 1000)
ok(n == 5 and logged == 1000 and "WARNING: Adzuna limited to 5" in out, "near the limit: only the calls left")
n, logged, out, merged, code = run_main(0, 1000, fail_all=True)
ok(logged == planned and code, "failed calls still count; an all-failed run exits non-zero")

print(f"\n{sum(R)}/{len(R)} passed")
sys.exit(0 if all(R) else 1)

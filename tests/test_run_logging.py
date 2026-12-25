#!/usr/bin/env python3
"""
Run logging (runlog.log_run: one row per source pull or failed step) and the shortlist's
pull-problem banner and per-source counts line, offline.

    python tests/test_run_logging.py        (or: pytest tests/test_run_logging.py)
"""
import csv
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import runlog             # noqa: E402
import shortlist as sl    # noqa: E402


def _rows(path):
    return list(csv.DictReader(open(path, encoding="utf-8")))


def test_log_run_writes_header_once_and_records_status_and_warnings():
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "runs.csv")
        runlog.log_run("source:reed", "reed_pull.py --days 2", "", 5, path=path, status="ok")
        runlog.log_run("source:adzuna", "adzuna_pull.py --days 2", "", 0, path=path, status="ok",
                       warnings="Adzuna monthly budget at 82%")
        rows = _rows(path)
        assert list(rows[0]) == runlog.RUNS_COLS and len(rows) == 2
        assert (rows[1]["actor"], rows[1]["status"], rows[1]["warnings"]) == (
            "source:adzuna", "ok", "Adzuna monthly budget at 82%")


def test_default_path_is_resolved_at_call_time():
    with tempfile.TemporaryDirectory() as d:
        old = runlog.RUNS_LOG
        try:
            runlog.RUNS_LOG = os.path.join(d, "redirected.csv")
            runlog.log_run("source:ats", "ats_pull.py", "", 1, status="ok")
        finally:
            runlog.RUNS_LOG = old
        assert os.path.exists(os.path.join(d, "redirected.csv")), "no write into the real pipeline/"


def test_shortlist_banner_lists_todays_problems_only():
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "runs.csv")
        runlog.log_run("source:reed", "reed_pull.py --days 2", "", 4, path=path, status="ok")
        runlog.log_run("source:freehire", "freehire_pull.py --days 2", "", 0, path=path,
                       status="FAILED (exit 1)")
        runlog.log_run("daily-runner", "sponsor-check", 0, "", path=path, status="FAILED (exit 1)")
        today = _rows(path)[0]["date"][:10]
        probs = sl.pull_problems(today, path)
        assert len(probs) == 2, probs
        assert any(p.startswith("freehire: FAILED") for p in probs)
        assert any("sponsor-check" in p for p in probs)
        assert sl.pull_problems("2000-01-01", path) == []
        old = sl.RUNS_LOG
        try:
            sl.RUNS_LOG = path
            md = sl.render_md(today, [], [], lambda r: ("", ""), {}, {}, None, sl.config.shortlist(),
                              ({"skip": {}, "flag": {}, "total": 0}, today, {"skip": {}, "flag": {}, "total": 0}))
        finally:
            sl.RUNS_LOG = old
        head = md.split("\n")
        assert head[0].startswith("# Daily shortlist") and head[2].startswith("## ⚠ Today's pull had problems")


def test_source_rows_show_counts_and_put_failures_and_warnings_on_top():
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "runs.csv")
        runlog.log_run("source:reed", "reed_pull.py --days 2", "", 5, path=path, status="ok",
                       warnings="3 of 19 Reed searches failed; results are partial.")
        runlog.log_run("source:freehire", "freehire_pull.py --days 2", "", 0, path=path, status="FAILED (exit 1)")
        runlog.log_run("source:ats", "ats_pull.py --days 2", "", 0, path=path, status="ok")
        runlog.log_run("source:adzuna", "adzuna_pull.py --days 2", "", 12, path=path, status="ok")
        today = _rows(path)[0]["date"][:10]
        probs = sl.pull_problems(today, path)
        assert len(probs) == 2, probs
        assert any(p.startswith("reed: ok (3 of 19") for p in probs)
        assert any(p.startswith("freehire: FAILED") for p in probs)
        line = sl.sources_line(today, path)
        assert "reed +5 · freehire +0 (FAILED (exit 1)) · ats +0 · adzuna +12" in line, line
        runlog.log_run("source:reed", "reed_pull.py --days 2", "", 7, path=path, status="ok")
        assert "adzuna +12 · reed +7" in sl.sources_line(today, path), "a rerun's latest row wins"
        assert sl.sources_line("2000-01-01", path) == ""


if __name__ == "__main__":
    fails = 0
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    for name, fn in tests:
        try:
            fn()
            print("PASS", name)
        except AssertionError as e:
            fails += 1
            print("FAIL", name, e)
    print(f"\n{len(tests) - fails}/{len(tests)} passed")
    sys.exit(1 if fails else 0)

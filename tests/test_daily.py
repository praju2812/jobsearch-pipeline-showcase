#!/usr/bin/env python3
"""
Daily job runner (scripts/daily_pull.py) and its launchd template, offline.

    python tests/test_daily.py        (or: pytest tests/test_daily.py)
"""
import io
import os
import plistlib
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import daily_pull as dp   # noqa: E402


def _fake(fail=(), output=None):
    """A subprocess.run stand-in: exit 1 for scripts named in fail, print output[script]."""
    seen = []

    def runner(cmd, cwd, stdout, stderr, timeout, text):
        name = os.path.basename(cmd[1])
        seen.append(name)
        return subprocess.CompletedProcess(cmd, 1 if name in fail else 0, (output or {}).get(name, ""))
    return runner, seen


def _log():
    log = io.StringIO()
    log.name = "daily_2027-01-05.log"
    return log


PULL_SCRIPTS = ["reed_pull.py", "adzuna_pull.py", "freehire_pull.py", "ats_pull.py"]


def test_runner_continues_after_a_failed_step_and_records_it():
    recorded, pulls = [], []
    runner, seen = _fake(fail={"check_sponsors.py"})
    res = dp.run_steps(dp.STEPS, _log(), runner=runner, record=lambda *a: recorded.append(a),
                       record_pull=lambda *a: pulls.append(a), counter=lambda: 0)
    assert seen == PULL_SCRIPTS + ["check_sponsors.py", "prescore.py", "shortlist.py"]
    assert [rc for _, rc in res] == [0] * len(PULL_SCRIPTS) + [1, 0, 0]
    assert recorded == [("sponsor-check", "FAILED (exit 1)", "see pipeline/logs/daily_2027-01-05.log")]


def test_sources_run_before_the_sponsor_check():
    names = [s[0] for s in dp.steps()]
    assert names[0] == "reed" and names[-3:] == ["sponsor-check", "prescore", "shortlist"]
    pulls = [s for s in dp.steps() if len(s) > 3 and s[3]]
    assert [s[0] for s in pulls] == names[:-3], "every step before the sponsor check is a logged pull"
    for name, args, _, _ in pulls:
        assert args[args.index("--days") + 1] == "2", f"{name}: 2-day lookback"
    reed = dict((s[0], s[1]) for s in dp.steps())["reed"]
    assert reed[0] == "reed_pull.py"


def test_each_pull_logs_rows_added_status_and_warnings():
    pulls, recorded = [], []
    counts = iter([100, 100, 100, 112])          # reed +0 (failed), adzuna +12
    runner, _ = _fake(fail={"reed_pull.py"}, output={
        "reed_pull.py": "All 19 Reed searches failed; nothing written.\n",
        "adzuna_pull.py": "Running...\nWARNING: Adzuna monthly budget at 82% (820/1000 calls)\nok\n"})
    log = _log()
    dp.run_steps(dp.STEPS[:2], log, runner=runner, record=lambda *a: recorded.append(a),
                 record_pull=lambda *a: pulls.append(a), counter=lambda: next(counts))
    assert pulls[0][0] == "reed" and pulls[0][2] == 0 and pulls[0][3] == "FAILED (exit 1)"
    assert pulls[1][0] == "adzuna" and pulls[1][2] == 12 and pulls[1][3] == "ok"
    assert pulls[1][4] == ["Adzuna monthly budget at 82% (820/1000 calls)"]
    assert recorded == [], "a failed pull is logged once, as its source row"
    assert "All 19 Reed searches failed" in log.getvalue(), "step output still reaches the log"


def test_adzuna_runs_uk_wide_on_mondays_and_london_otherwise():
    from datetime import date
    def scope(day):
        args = dict((s[0], s[1]) for s in dp.steps(day))["adzuna"]
        return args[args.index("--scope") + 1]
    assert scope(date(2026, 12, 28)) == "uk"          # Monday
    for d in range(29, 32):                            # Tue..Thu
        assert scope(date(2026, 12, d)) == "london"
    assert scope(date(2027, 1, 3)) == "london"         # Sunday


def test_freehire_covers_the_enabled_markets():
    args = dict((s[0], s[1]) for s in dp.steps())["freehire"]
    assert args[0] == "freehire_pull.py" and "--countries" not in args   # default = enabled markets
    import freehire_pull
    assert set(freehire_pull.DEFAULT_COUNTRIES) == {"GB", "IE"}


def test_ats_uses_the_approved_board_list():
    args = dict((s[0], s[1]) for s in dp.steps())["ats"]
    assert args[0] == "ats_pull.py" and "--companies" not in args       # default list only
    assert "--any-title" not in args and "--any-location" not in args
    import json
    import ats_pull
    assert os.path.basename(ats_pull.DEFAULT_COMPANIES) == "ats_companies.json"
    d = json.load(open(ats_pull.DEFAULT_COMPANIES))
    boards = d if isinstance(d, list) else d.get("companies", [])
    assert boards and all(b.get("name") and b.get("careers_url") for b in boards)


def test_warnings_parsed_from_step_output():
    out = "x\nWARNING: 3 of 19 Reed searches failed; results are partial.\nWARNING [g]: low volume\nWARNING: low volume\n"
    assert dp.warnings_in(out) == ["3 of 19 Reed searches failed; results are partial.", "low volume"]
    assert dp.warnings_in("no warnings here\n") == []


def test_plist_template_runs_at_8_and_not_at_load():
    raw = open(os.path.join(ROOT, "scripts", "launchd", "com.jobsearch.daily-pull.plist"), "rb").read()
    pl = plistlib.loads(raw.replace(b"__PYTHON__", b"/usr/bin/python3").replace(b"__REPO__", b"/tmp/repo"))
    assert pl["Label"] == "com.jobsearch.daily-pull"
    assert pl["StartCalendarInterval"] == {"Hour": 8, "Minute": 0} and pl["RunAtLoad"] is False
    assert pl["ProgramArguments"] == ["/usr/bin/python3", "/tmp/repo/scripts/daily_pull.py"]
    assert dp.STEPS[0][1][0] == "reed_pull.py"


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

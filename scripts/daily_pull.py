#!/usr/bin/env python3
"""
Daily pipeline run (launchd job com.jobsearch.daily-pull, 08:00; see scripts/daily_job.sh):

    1. source pulls, 2-day lookback (a day the machine slept is not lost; repeats are deduped):
         reed_pull.py           (Reed, direct employers only)
         adzuna_pull.py         (city set; country-wide set on Mondays; monthly call budget)
         freehire_pull.py       (enabled markets)
         ats_pull.py            (the boards in scripts/ats_companies.json only)
    2. python scripts/check_sponsors.py             (UK register status)
    3. python scripts/prescore.py                   (pre-screen + prescore)
    4. python scripts/shortlist.py                  (pipeline/daily_<date>.md)

Every source pull merges through common.merge_into_review (same dedupe and post-pull filter);
prescore pre-screens every staged row. Each pull step logs one row to pipeline/runs.csv
(actor 'source:<name>') with the rows it added to to_review.csv, status ok/FAILED and any
'WARNING' lines it printed; the shortlist lists the counts and puts failures and warnings at
the top. A non-pull step that exits non-zero is logged as actor 'daily-runner'. Later steps
always run, so the shortlist is always written. Output of each step goes to
pipeline/logs/daily_<date>.log.

It runs at most once a day: a marker pipeline/logs/daily_<date>.done stops a second run.
--force overrides. Never submits anything and never logs in anywhere (CLAUDE.md rules 2 and 3).

    python scripts/daily_pull.py            # what launchd runs
    python scripts/daily_pull.py --force    # run again today
"""

import argparse
import csv
import os
import re
import subprocess
import sys
from datetime import date, datetime

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import runlog  # noqa: E402  (load_dotenv, log_run)

LOG_DIR = os.path.join(ROOT, "pipeline", "logs")
STAGED = os.path.join(ROOT, "pipeline", "to_review.csv")
LOOKBACK_DAYS = "2"


def adzuna_scope(day=None):
    """UK-wide set (49 calls) on Mondays, London set (14) every other day: ~600 calls/month."""
    return "uk" if (day or date.today()).weekday() == 0 else "london"


def steps(day=None):
    """[(name, args, timeout, is_pull)] for one day's run. Pull steps get per-source logging."""
    return [
        ("reed", ["reed_pull.py", "--days", LOOKBACK_DAYS], 900, True),
        ("adzuna", ["adzuna_pull.py", "--scope", adzuna_scope(day), "--days", LOOKBACK_DAYS], 900, True),
        ("freehire", ["freehire_pull.py", "--days", LOOKBACK_DAYS], 600, True),
        ("ats", ["ats_pull.py", "--days", LOOKBACK_DAYS], 900, True),
        ("sponsor-check", ["check_sponsors.py"], 600, False),
        ("prescore", ["prescore.py"], 600, False),
        ("shortlist", ["shortlist.py"], 300, False),
    ]


STEPS = steps()
_WARN = re.compile(r"^\s*WARNING\b[^:]*:\s*(.+)$", re.M)


def staged_count(path=STAGED):
    if not os.path.exists(path):
        return 0
    csv.field_size_limit(10**9)
    with open(path, newline="", encoding="utf-8") as f:
        return sum(1 for _ in csv.DictReader(f))


def warnings_in(text):
    """The 'WARNING...: message' lines a step printed (adzuna counter, partial
    source failures), de-duplicated in order."""
    return list(dict.fromkeys(m.strip() for m in _WARN.findall(text or "")))


def _default_record(name, status, detail):
    runlog.log_run("daily-runner", name, 0, "", status=status, warnings=detail)


def _default_record_pull(name, args, new_rows, status, warns):
    runlog.log_run(f"source:{name}", " ".join(args), "", new_rows, status=status,
                       warnings="; ".join(warns))


def run_steps(steps, log, python=sys.executable, runner=subprocess.run, record=None,
              record_pull=None, counter=staged_count):
    """Run each step, appending its output to the open log file. A pull step logs one row
    (record_pull(name, args, rows_added, status, warnings)); another step that fails is
    recorded (record(name, status, detail)). The rest always run. Returns [(name, rc)]."""
    record = record or _default_record
    record_pull = record_pull or _default_record_pull
    results = []
    for step in steps:
        name, args, timeout = step[:3]
        is_pull = len(step) > 3 and step[3]
        log.write(f"\n===== {datetime.now():%Y-%m-%d %H:%M:%S} {name}: {' '.join(args)}\n")
        log.flush()
        before = counter() if is_pull else 0
        out = ""
        try:
            p = runner([python, os.path.join(HERE, args[0])] + args[1:], cwd=ROOT,
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout, text=True)
            rc, out = p.returncode, p.stdout or ""
        except subprocess.TimeoutExpired as e:
            rc, out = "timeout", (e.output if isinstance(e.output, str) else "") or ""
        except OSError as e:
            rc = f"error: {e}"
        log.write(out)
        log.flush()
        status = "ok" if rc == 0 else f"FAILED ({'exit ' + str(rc) if isinstance(rc, int) else rc})"
        if is_pull:
            record_pull(name, args, counter() - before, status, warnings_in(out))
        elif rc != 0:
            record(name, status, f"see pipeline/logs/{os.path.basename(log.name)}")
        results.append((name, rc))
    return results


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true", help="run even if today's run already completed")
    args = ap.parse_args()

    os.makedirs(LOG_DIR, exist_ok=True)
    today = datetime.now().strftime("%Y-%m-%d")
    done = os.path.join(LOG_DIR, f"daily_{today}.done")
    if os.path.exists(done) and not args.force:
        print(f"Already ran today ({done}); use --force to run again.")
        return
    runlog.load_dotenv()              # API keys, SSL_CERT_FILE for every step
    with open(os.path.join(LOG_DIR, f"daily_{today}.log"), "a", encoding="utf-8") as log:
        results = run_steps(steps(), log)
        log.write(f"\n===== done: {results}\n")
    with open(done, "w") as f:
        f.write(f"{datetime.now().isoformat()} {results}\n")
    print(f"Daily run {today}: " + ", ".join(f"{n}={'ok' if rc == 0 else rc}" for n, rc in results))
    print(f"Shortlist: pipeline/daily_{today}.md   Log: pipeline/logs/daily_{today}.log")


if __name__ == "__main__":
    main()

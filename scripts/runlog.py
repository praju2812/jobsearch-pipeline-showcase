"""Run log shared by the pull scripts and the daily job: one row per source pull or failed
step in pipeline/runs.csv, plus a dependency-free .env loader."""
import csv
import os
from datetime import datetime

RUNS_LOG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "pipeline", "runs.csv")
RUNS_COLS = ["date", "actor", "input_file", "items_returned", "new_rows_staged",
             "run_id", "status", "cost_usd", "warnings"]


def load_dotenv():
    """Load KEY=VALUE lines from a local .env (project root or scripts/) into the
    environment. No dependency, no override of already-set vars."""
    here = os.path.dirname(os.path.abspath(__file__))
    for p in (os.path.join(here, ".env"), os.path.join(here, "..", ".env")):
        if not os.path.exists(p):
            continue
        with open(p, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def log_run(actor, input_path, items_returned, new_rows, path=None, run_id="", status="",
            cost_usd="", warnings=""):
    """Append one row (source or step, input, volume, status, warnings) to the run log.
    path defaults to RUNS_LOG resolved at call time, so a test that repoints RUNS_LOG
    never writes into the real pipeline/ folder."""
    path = path or RUNS_LOG
    os.makedirs(os.path.dirname(path), exist_ok=True)
    new_file = not os.path.exists(path)
    with open(path, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if new_file:
            w.writerow(RUNS_COLS)
        w.writerow([datetime.now().astimezone().strftime("%Y-%m-%dT%H:%M:%S"),
                    actor, os.path.basename(input_path), items_returned, new_rows,
                    run_id, status, cost_usd, warnings])

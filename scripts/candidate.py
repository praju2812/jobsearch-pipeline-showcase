"""The candidate profile (config/candidate.json): name, availability, the verbatim visa
block that every shortlist carries, and where the ground-truth files live. The shipped
file describes a fictional candidate, so every test runs on synthetic data."""
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PATH = os.environ.get("JOBSEARCH_CANDIDATE") or os.path.join(ROOT, "config", "candidate.json")
_C = json.load(open(PATH, encoding="utf-8"))
NAME = _C["name"]
AVAILABILITY_FROM = _C["availability_from"]
VISA = "\n".join(_C["visa_block"])

# Ground-truth files: RESUME_MASTER.md, cv_content.json and applications/*.config.json.
CANDIDATE_DIR = os.path.join(ROOT, os.environ.get("JOBSEARCH_CANDIDATE_DIR") or _C["candidate_dir"])
MASTER_PATH = os.path.join(CANDIDATE_DIR, "RESUME_MASTER.md")
CV_CONTENT_PATH = os.path.join(CANDIDATE_DIR, "cv_content.json")
APPLICATIONS_GLOB = os.path.join(CANDIDATE_DIR, "applications", "*.config.json")


def tracker_path():
    """pipeline/tracker.csv when it exists (a real local run), else the shipped fixture.
    JOBSEARCH_TRACKER overrides both."""
    env = os.environ.get("JOBSEARCH_TRACKER")
    if env:
        return env
    real = os.path.join(ROOT, "pipeline", "tracker.csv")
    return real if os.path.exists(real) else os.path.join(ROOT, _C["tracker_fixture"])


def cv_content():
    return json.load(open(CV_CONTENT_PATH, encoding="utf-8"))

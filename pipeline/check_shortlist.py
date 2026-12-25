#!/usr/bin/env python3
"""
Gate on the newest pipeline/shortlist_<date>.md so a shortlist can never repeat the two
failures this exists to stop: a UK/NL row with no real sponsor status, or visa spin that
waves sponsorship away.

A shortlist FAILS if it:
  * has any UK or NL row whose Sponsor cell is blank or "not checked";
  * lacks the verbatim "Visa and availability" block (config/candidate.json: visa_block);
  * contains "Graduate Route covers you" or "no sponsorship needed" (anywhere), "not a
    blocker" in a sentence that also mentions sponsor(ship)/visa/Graduate Route, or
    "2 years" within 80 characters of "Graduate Route";
  * shows a Score not present in the latest pipeline/rubric_<date>.csv (scores must come
    from a real rubric run, not be invented).

It also runs the same phrase rules over every cover_letters/*.md, since a letter is another
place sponsorship-spin must never land.

Shortlist contract (so the checks are mechanical): the file contains the VISA block
verbatim and a markdown table whose header has at least Score, Market and Sponsor columns,
one row per shortlisted role.

Run as a tool (exit 2 on failure, reasons on stderr):
    python pipeline/check_shortlist.py
As a Stop hook it is invoked with --hook; it reads the hook JSON on stdin, no-ops when
stop_hook_active is set (so it cannot loop), and ALSO runs the phrase rules on the last
assistant message (transcript_path) so a shortlist written only in chat is caught too.
With no shortlist file present and a clean last message it passes.
"""

import argparse
import csv
import glob
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, ".."))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import candidate  # noqa: E402  (VISA block = single source of the verbatim visa text)

csv.field_size_limit(10 ** 9)

_SHORTLIST_RE = re.compile(r"shortlist_(\d{4}-\d{2}-\d{2})\.md$")
_RUBRIC_RE = re.compile(r"rubric_(\d{4}-\d{2}-\d{2})\.csv$")
COVER_LETTERS = os.path.join(ROOT, "cover_letters")

NOT_CHECKED = {"", "not checked", "n/a", "na", "unknown", "tbd", "-", "—"}
UK_NL = {"uk", "u.k.", "united kingdom", "gb", "nl", "netherlands", "the netherlands"}

# Banned verbatim phrases (case-insensitive). The visa block itself contains none of them.
# UNCONDITIONAL ones are sponsorship-spin whatever the sentence; flag them anywhere.
UNCONDITIONAL_PHRASES = ["graduate route covers you", "no sponsorship needed"]
# CONTEXTUAL ones are only wrong when they are talking about work eligibility, so flag them
# only in a sentence that also mentions sponsor(ship), visa or the Graduate Route (a parking
# space or a dependency can be "not a blocker" without being a problem).
CONTEXTUAL_PHRASES = ["not a blocker"]
SPONSOR_CONTEXT = ("sponsor", "visa", "graduate route")   # "sponsor" also matches "sponsorship"
# Banned proximity: "2 years" must not sit within this many chars of "graduate route"
# (the exact conflation that produced the bad shortlist).
PROX_TERMS = ("2 years", "graduate route")
PROX_WINDOW = 80


def banned_phrase_problems(text):
    """Problems from the sponsorship-spin phrase rules. Used on both the shortlist file and
    (via the Stop hook) the last chat message, so a shortlist written only in chat is caught."""
    low = text.lower()
    problems = []
    for phrase in UNCONDITIONAL_PHRASES:
        if phrase in low:
            problems.append(f"contains banned phrase {phrase!r}")
    sentences = re.split(r"[.!?\n]+", low)
    for phrase in CONTEXTUAL_PHRASES:
        if any(phrase in s and any(w in s for w in SPONSOR_CONTEXT) for s in sentences):
            problems.append(f"contains {phrase!r} in a sponsorship/visa sentence")
    a, b = PROX_TERMS
    for m in re.finditer(re.escape(a), low):
        near = low[max(0, m.start() - PROX_WINDOW): m.end() + PROX_WINDOW]
        if b in near:
            problems.append(f"{a!r} appears within {PROX_WINDOW} chars of {b!r} "
                            "(the sponsorship-conflation pattern)")
            break
    return problems


def _latest(paths, date_re):
    dated = sorted((date_re.search(p).group(1), p) for p in paths if date_re.search(p))
    return dated[-1][1] if dated else None


def latest_shortlist(pipeline_dir):
    return _latest(glob.glob(os.path.join(pipeline_dir, "shortlist_*.md")), _SHORTLIST_RE)


def latest_rubric_scores(pipeline_dir):
    """Set of int scores in the newest rubric_<date>.csv, or empty set if there is none."""
    path = _latest(glob.glob(os.path.join(pipeline_dir, "rubric_*.csv")), _RUBRIC_RE)
    if not path:
        return set()
    scores = set()
    with open(path, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            raw = r.get("rubric") or r.get("score") or ""
            try:
                scores.add(int(float(raw)))
            except (TypeError, ValueError):
                continue
    return scores


def parse_table_rows(text):
    """Every markdown-table data row as {lowercased_header: cell}. Finds the header row by
    its column names, skips the |---| separator, reads rows until the table ends."""
    header, rows = None, []
    for line in text.splitlines():
        s = line.strip()
        if not (s.startswith("|") and s.endswith("|")):
            header = None
            continue
        cells = [c.strip() for c in s.strip("|").split("|")]
        if set("".join(cells)) <= set("-: "):          # |---|---| separator
            continue
        low = [c.lower() for c in cells]
        if header is None:
            if "score" in low and "sponsor" in low and "market" in low:
                header = low
            continue
        rows.append(dict(zip(header, cells)))
    return rows


def check(text, rubric_scores, visa_block=None):
    """Return a list of problem strings (empty = passes)."""
    visa_block = candidate.VISA if visa_block is None else visa_block
    problems = []

    if visa_block not in text:
        problems.append("missing the verbatim 'Visa and availability' block "
                         "(config/candidate.json: visa_block)")

    problems += banned_phrase_problems(text)

    rows = parse_table_rows(text)
    for r in rows:
        role = r.get("role") or r.get("company") or r.get("score") or "?"
        market = (r.get("market") or "").strip().lower()
        sponsor = (r.get("sponsor") or "").strip()
        if market in UK_NL and sponsor.lower() in NOT_CHECKED:
            problems.append(f"row {role!r}: {market.upper()} role with sponsor "
                            f"{sponsor or '(blank)'!r} — must show a real register result")
        sc = (r.get("score") or "").strip()
        if sc:
            try:
                n = int(float(sc))
            except ValueError:
                problems.append(f"row {role!r}: non-numeric score {sc!r}")
            else:
                if n not in rubric_scores:
                    problems.append(f"row {role!r}: score {n} not in the latest rubric CSV "
                                    "(scores must come from a rubric run)")
    return problems


def cover_letter_problems(cover_dir=COVER_LETTERS):
    """Run the phrase rules over every cover_letters/*.md — a letter is also somewhere
    sponsorship-spin must never land, and the file is generated separately from the shortlist."""
    problems = []
    for p in sorted(glob.glob(os.path.join(cover_dir, "*.md"))):
        try:
            with open(p, encoding="utf-8") as f:
                text = f.read()
        except OSError:
            continue
        rel = os.path.relpath(p, ROOT)
        problems += [f"{rel}: {prob}" for prob in banned_phrase_problems(text)]
    return problems


def last_assistant_text(transcript_path):
    """The text of the last assistant message in a Claude Code transcript (JSONL), or None.
    Best-effort: any read/parse failure returns None (we never block on a bad transcript)."""
    try:
        text = None
        with open(transcript_path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except ValueError:
                    continue
                msg = obj.get("message") if isinstance(obj, dict) else None
                if not (isinstance(msg, dict) and msg.get("role") == "assistant"):
                    continue
                content = msg.get("content")
                if isinstance(content, str):
                    parts = [content]
                elif isinstance(content, list):
                    parts = [c.get("text", "") for c in content
                             if isinstance(c, dict) and c.get("type") == "text"]
                else:
                    parts = []
                joined = "\n".join(p for p in parts if p)
                if joined.strip():
                    text = joined               # keep the LAST assistant message with text
        return text
    except Exception:
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--hook", action="store_true", help="Stop-hook mode (reads stdin, "
                    "no-ops when stop_hook_active, also scans the last chat message, "
                    "exits 2 to block on failure)")
    ap.add_argument("--pipeline-dir", default=os.path.join(ROOT, "pipeline"))
    args = ap.parse_args()

    hook = {}
    if args.hook:
        try:
            hook = json.loads(sys.stdin.read() or "{}")
        except Exception:
            hook = {}
        if hook.get("stop_hook_active"):    # re-entrant call: don't loop
            return 0

    problems = []

    path = latest_shortlist(args.pipeline_dir)
    if path:
        with open(path, encoding="utf-8") as f:
            problems += [f"{os.path.relpath(path, ROOT)}: {p}"
                         for p in check(f.read(), latest_rubric_scores(args.pipeline_dir))]

    # Cover letters are generated separately from the shortlist, so scan them too.
    problems += cover_letter_problems()

    # Catch a shortlist written only in chat: scan the last assistant message for the
    # sponsorship-spin phrases (not the table/score rules — those need a real file).
    tpath = hook.get("transcript_path")
    if tpath:
        chat = last_assistant_text(tpath)
        if chat:
            problems += [f"last chat message: {p}" for p in banned_phrase_problems(chat)]

    if problems:
        print(f"check_shortlist FAILED ({len(problems)} problem(s)):", file=sys.stderr)
        for p in problems:
            print(f"  - {p}", file=sys.stderr)
        return 2
    if not args.hook:
        print("check_shortlist: OK"
              + (f" ({os.path.relpath(path, ROOT)})" if path
                 else " (no pipeline/shortlist_<date>.md to check)") + ".")
    return 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""
Daily shortlist, in two sections, from pipeline/to_review.csv. Scoring is unchanged: a
row ranks by its latest rubric score where it has one (pipeline/rubric_<date>.csv), else
by its prescore. OTHER-family rows and excluded rows (blank prescore) never qualify.

Two sections stop the two failure modes we hit ranking one flat list:
  * NEW      -- roles posted within shortlist.new_within_hours (date KNOWN), not in the
               tracker. Catches roles early, before older high scorers bury them.
  * BACKLOG  -- live, unactioned roles aged [backlog_min_days, backlog_max_days] OR
               date_unknown, not in the tracker, not marked closed by a liveness check.
               Keeps aged-but-good roles from being forgotten (the Voyagr.com / Adlumen
               case). A backlog row that was previously rubric-scored APPLY/MAYBE but never
               actioned is flagged with the date it was first shortlisted.

Within each section a UK role whose JD explicitly refuses sponsorship / asks for an existing
right to work (pre-screen flag 'no-sponsorship', decision D1) ranks BELOW every other role,
whatever its score. Every row shows its sponsor-register status (D4), its pre-screen flags
and an FTC label for fixed-term employment (D3). The shortlist is printed and written to
pipeline/daily_<date>.md together with the visa block and the pre-screen skip summary.

Windows (hours, day range, section sizes, closed-values) all live in
config/search.json -> shortlist. Liveness: a row is treated as closed when a `liveness`
or `closed` column holds one of shortlist.closed_values; absent columns => nothing
excluded (verify the few backlog rows live before applying).

    python scripts/shortlist.py
    python scripts/shortlist.py --csv pipeline/to_review.csv
    python scripts/shortlist.py --no-write        # print only
"""
import argparse
import csv
import glob
import os
import re
import sys
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import common          # noqa: E402
import config          # noqa: E402
import prescreen       # noqa: E402

import candidate       # noqa: E402  (VISA: the one source for the visa facts, config/candidate.json)

csv.field_size_limit(10 ** 9)
RUBRIC_GLOB = os.path.join(os.path.dirname(common.OUT_PATH), "rubric_*.csv")
_DATE_RE = re.compile(r"rubric_(\d{4}-\d{2}-\d{2})\.csv$")


def _keys(row):
    """Match keys shared by a to_review row and a rubric row: exact url + role+company."""
    ks = []
    url = (row.get("url") or "").strip()
    if url:
        ks.append(("url", url))
    rk, ck = common.role_key(row.get("role")), common.company_key(row.get("company"))
    if rk and ck:
        ks.append(("rc", rk, ck))
    return ks


def _read_rubric(path):
    with open(path, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            try:
                score = int(float(r.get("rubric") or r.get("score") or 0))
            except ValueError:
                score = 0
            yield r, score, (r.get("verdict") or "").strip().upper(), (r.get("note") or "").strip()


def load_rubric_history(paths):
    """(latest, history). latest = {key: (score, verdict)} = each row's MOST RECENT rubric
    result across ALL rubric_<date>.csv files (newest file wins per key), so a verdict from a
    run that didn't re-score the role still counts -- in particular a SKIP keeps suppressing a
    row, and a role scored once stays scored. history = {key: (first_date, verdict)} for the
    EARLIEST APPLY/MAYBE across all files, so the backlog flag knows when a role was first
    shortlisted even if a later run didn't re-score it."""
    latest, history = {}, {}
    dated = sorted(((_DATE_RE.search(p).group(1), p) for p in paths if _DATE_RE.search(p)))
    for date, path in dated:                                  # oldest -> newest
        for r, score, verdict, note in _read_rubric(path):
            for k in _keys(r):
                latest[k] = (score, verdict, note)             # newest file wins (last write)
                if verdict in ("APPLY", "MAYBE"):
                    history.setdefault(k, (date, verdict))     # earliest file wins (first write)
    return latest, history


def prescore(row):
    try:
        return int(float(row.get("prescore") or 0))
    except ValueError:
        return 0


def lookup(row, table):
    for k in _keys(row):
        if k in table:
            return table[k]
    return None


def age_days(row, now):
    """Whole days since posted_date, or None when date_unknown / unparseable."""
    s = (row.get("posted_date") or "").strip()
    if not s or (row.get("date_unknown") or "").lower() in ("true", "1", "yes"):
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return (now - dt).total_seconds() / 86400.0


def is_closed(row, closed_values):
    for col in ("liveness", "closed"):
        if (row.get(col) or "").strip().lower() in closed_values:
            return True
    return False


def eligible(row):
    """Shared gate: scoreable (has prescore) and not OTHER-family."""
    return row.get("role_family") != "OTHER" and (row.get("prescore") or "").strip() != ""


def no_sponsorship_tier(row):
    """1 for a UK role flagged 'no-sponsorship' by the pre-screen (D1: ranked last), else 0."""
    return 1 if "no-sponsorship" in (row.get("prescreen_codes") or "").split(";") else 0


def sponsor_status(row):
    """Register + JD stance from prescore's sponsorship_signal; never a blanket claim. A
    not-on-register brand with a likely legal entity on the register says so."""
    s = (row.get("sponsorship_signal") or "").strip() or "UK register: not checked"
    if brand_differs(row):
        s += f" (ad name not on register; register has: {row['sponsor_near']})"
    return s


def brand_differs(row):
    """Not on the register under the ad name, but a likely legal entity is (check_sponsors
    sponsor_near): the brand probably differs from the licensed legal name."""
    return (row.get("sponsor_licensed") or "").strip() == "no" and bool((row.get("sponsor_near") or "").strip())


def flags(row):
    """Pre-screen flags + FTC label, e.g. 'no-sponsorship (ranked last) · FTC 12m'."""
    out = []
    if row.get("prescreen") == "flag":
        for c in (row.get("prescreen_codes") or "").split(";"):
            if c == "intermediary":
                emp = (row.get("real_employer") or "").strip()
                out.append(f"intermediary (employer: {emp})" if emp else "intermediary (employer not named)")
            elif c:
                out.append(c + (" (ranked last)" if c == "no-sponsorship" else ""))
    if row.get("contract_label"):
        out.append(row["contract_label"])
    if row.get("fast_reject"):
        out.append(row["fast_reject"])
    return " · ".join(out)


def why(row, rb):
    """One line: the rubric note where there is one, else the first prescore reasons."""
    if rb is not None and len(rb) > 2 and rb[2]:
        return rb[2][:110]
    fr = re.sub(r"snippet only -- .*?full JD read\)", "", row.get("fit_reason") or "")
    parts = [p for p in fr.split("; ") if p.strip()]
    note = " (snippet only)" if row.get("snippet_only") == "true" else ""
    return "; ".join(parts[:3])[:110] + note


_FIT_RULES = None


def is_agency_post(row):
    """True for a post that hides its employer: the company is on fit_rules' agency lists, or
    the pre-screen flagged it 'intermediary' without extracting the employer. An intermediary
    post that names the employer (Bridgehire -> Nimbus Robotics) is NOT an agency post."""
    global _FIT_RULES
    import fit_filter
    if _FIT_RULES is None:
        _FIT_RULES = fit_filter.load_rules()
    if fit_filter.is_agency(row.get("company"), _FIT_RULES):
        return True
    if "intermediary" in (row.get("prescreen_codes") or "").split(";"):
        return not (row.get("real_employer") or "").strip()
    return False


def _windows(rows, latest, now, cfg):
    """(new, backlog) candidates before ranking/capping: unactioned rows in the two windows."""
    new_hours = cfg["new_within_hours"]
    lo, hi = cfg["backlog_min_days"], cfg["backlog_max_days"]
    closed_values = [v.lower() for v in cfg.get("closed_values", [])]
    new, backlog = [], []
    for r in rows:
        rb = lookup(r, latest)
        if rb is not None and rb[1] == "SKIP":       # a rubric SKIP must not resurface
            continue
        age = age_days(r, now)
        if age is not None and age <= new_hours / 24.0:
            new.append(r)
        elif (age is None or lo <= age <= hi) and not is_closed(r, closed_values):
            backlog.append(r)
    return new, backlog


def build_agency(rows, latest, now, cfg):
    """Agency posts from both windows (NEW first), D1 tier then score, capped at agency_top."""
    new, backlog = _windows([r for r in rows if is_agency_post(r)], latest, now, cfg)

    def key(r):
        rb = lookup(r, latest)
        return (no_sponsorship_tier(r), -(rb[0] if rb is not None else prescore(r)))
    return (sorted(new, key=key) + sorted(backlog, key=key))[:cfg.get("agency_top", 5)]


def build(rows, latest, history, now, cfg):
    """(new, backlog): eligible, unactioned rows in the two windows, ordered by D1 tier then score.
    Agency posts are left out (see build_agency)."""

    def scored(row):
        rb = lookup(row, latest)
        return (rb[0], "R") if rb is not None else (prescore(row), "p")

    new, backlog = _windows([r for r in rows if not is_agency_post(r)], latest, now, cfg)
    key = lambda r: (no_sponsorship_tier(r), -scored(r)[0])
    new.sort(key=key)
    backlog.sort(key=key)
    return new[:cfg["new_top"]], backlog[:cfg["backlog_top"]], scored


def skip_summary(all_rows):
    """(last-pull summary, its date, all-staged summary) from the stamped prescreen columns."""
    stamped = [r for r in all_rows if r.get("prescreen")]
    dates = sorted({(r.get("pulled_at") or "")[:10] for r in stamped if (r.get("pulled_at") or "")[:10]})
    last = dates[-1] if dates else ""
    recent = [r for r in stamped if last and (r.get("pulled_at") or "").startswith(last)]
    return prescreen.summary(recent), last, prescreen.summary(stamped)


def brand_lines(rows):
    hits = [r for r in rows if brand_differs(r)]
    if not hits:
        return ["None of the shortlisted companies.", ""]
    out = ["These shortlisted companies are not on the sponsor register under the name on the ad, "
           "but the register lists a likely legal entity. Confirm it is the same employer, then add "
           "the brand to config/sponsor_aliases.json and re-run check_sponsors.", ""]
    out += [f"- {r.get('company')} ({r.get('role')}): register has {r['sponsor_near']}" for r in hits]
    return out + [""]


RUNS_LOG = os.path.join(os.path.dirname(common.OUT_PATH), "runs.csv")


_APIFY_RUN_WARN = re.compile(r"returned \d+ of \d+ requested|spending limit", re.I)


def pull_problems(today, path=RUNS_LOG):
    """Lines describing today's failed pulls/steps: a paid run whose status isn't SUCCEEDED,
    one that hit the spending limit, a daily-runner step that failed, or a source pull
    ('source:<name>') that failed or printed warnings (all logged to pipeline/runs.csv).
    Rows with a blank status (older log format) are ignored."""
    if not os.path.exists(path):
        return []
    out = []
    with open(path, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if not (r.get("date") or "").startswith(today):
                continue
            status, warns = (r.get("status") or "").strip(), (r.get("warnings") or "").strip()
            pull = (r.get("actor") or "").startswith("source:")
            if pull:     # paid-run warnings already have their own per-run rows
                warns = "; ".join(w for w in warns.split("; ") if w and not _APIFY_RUN_WARN.search(w))
            bad = ((status and status not in ("SUCCEEDED", "ok")) or "spending limit" in warns.lower()
                   or (pull and warns))              # a source pull's own warnings (partial failure, quota)
            if bad:
                what = (r["actor"][len("source:"):] if pull else
                        r.get("input_file") or r.get("actor") or "?")
                out.append(f"{what}: {status or 'warning'}" + (f" ({warns})" if warns else ""))
    return out


def source_counts(today, path=RUNS_LOG):
    """[(source, rows added, status)] from today's 'source:<name>' rows of the run log, in run
    order; a source logged twice today (a --force rerun) shows its latest row."""
    if not os.path.exists(path):
        return []
    out = {}
    with open(path, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            a = r.get("actor") or ""
            if a.startswith("source:") and (r.get("date") or "").startswith(today):
                out.pop(a, None)
                out[a] = (a[len("source:"):], r.get("new_rows_staged") or "0", r.get("status") or "")
    return list(out.values())


def sources_line(today, path=RUNS_LOG):
    parts = []
    for name, n, status in source_counts(today, path):
        try:
            n = f"{int(n):+d}"
        except ValueError:
            pass
        parts.append(f"{name} {n}" + ("" if status == "ok" else f" ({status})"))
    return ("Staged by source today (rows added to to_review.csv, after dedupe): " + " · ".join(parts)) if parts else ""


def due_reminders(today, cfg):
    """Texts of config shortlist.reminders whose 'from' date is on or before today (ISO
    strings compare correctly). A reminder stays until its entry is deleted."""
    return [r["text"] for r in cfg.get("reminders", []) if r.get("from", "9999") <= today]


def render_md(today, new, backlog, scored, latest, history, now, cfg, skips, agency=()):
    def cell(x):
        return str(x or "").replace("|", "/").replace("\n", " ")

    def table(rows):
        if not rows:
            return ["(none)", ""]
        out = ["| # | Score | Role | Company | Market | Location | Why | Sponsor | Flags |",
               "|---|---|---|---|---|---|---|---|---|"]
        for i, r in enumerate(rows, 1):
            sc, tag = scored(r)
            mk = (config.market_of(r.get("location")) or "uk").upper()
            hist = lookup(r, history)
            w = why(r, lookup(r, latest)) + (f" (⚠ shortlisted {hist[1]} {hist[0]}, never actioned)" if hist else "")
            out.append(f"| {i} | {sc} {tag} | {cell(r.get('role'))[:60]} | {cell(r.get('company'))[:30]} | {mk} | "
                       f"{cell(r.get('location'))[:30]} | {cell(w)} | {cell(sponsor_status(r))} | {cell(flags(r))} |")
        return out + [""]

    recent, last, allst = skips
    probs = pull_problems(today, RUNS_LOG)
    banner = (["## ⚠ Today's pull had problems (results may be incomplete)", ""]
              + [f"- {p}" for p in probs] + ["- Details: pipeline/runs.csv and pipeline/logs/", ""]
              if probs else [])
    lines = [f"# Daily shortlist: {today}", ""] + banner + [
             f"NEW = posted within {cfg['new_within_hours']}h; BACKLOG = aged {cfg['backlog_min_days']}-"
             f"{cfg['backlog_max_days']}d or date unknown. Score: R = rubric, p = prescore only. "
             "UK roles whose JD refuses sponsorship are ranked last in each section.", ""]
    src = sources_line(today, RUNS_LOG)
    if src:
        lines += [src, ""]
    due = due_reminders(today, cfg)
    if due:
        lines += ["## Reminders", ""] + [f"- ⏰ {t}" for t in due] + [""]
    lines += [candidate.VISA, "",
             f"## NEW (top {cfg['new_top']})", ""] + table(new) + [
             f"## BACKLOG (top {cfg['backlog_top']}; verify still live before applying)", ""] + table(backlog) + [
             "## Not on the register under the ad name", ""] + brand_lines(new + backlog) + [
             "## Pre-screen skips", "",
             f"- Last pull ({last or 'date unknown'}): {prescreen.format_summary(recent)}",
             f"- All staged rows: {prescreen.format_summary(allst)}",
             f"- Full log: pipeline/prescreen_log_<date>.csv (written by prescore.py)", "",
             f"## Agency posts (top {cfg.get('agency_top', 5)}; agency-list companies and intermediaries that name no "
             "employer, kept out of NEW/BACKLOG)", ""]
    lines += table(list(agency)) if agency else ["(none)", ""]
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser(description="Two-section daily shortlist (NEW + BACKLOG).")
    ap.add_argument("--csv", default=common.OUT_PATH)
    ap.add_argument("--no-write", action="store_true", help="print only; don't write daily_<date>.md")
    ap.add_argument("--tracker", default="", help="tracker.csv to exclude actioned roles (default: next to --csv)")
    args = ap.parse_args()
    cfg = config.shortlist()
    now = datetime.now(timezone.utc)
    with open(args.csv, newline="", encoding="utf-8") as f:
        all_rows = list(csv.DictReader(f))
    rows = [r for r in all_rows if eligible(r)]
    skip = common.tracker_identities(args.tracker or os.path.join(os.path.dirname(args.csv), "tracker.csv"))
    rows = [r for r in rows if not any(k in skip for k in common.match_keys(r)[1])]
    latest, history = load_rubric_history(glob.glob(RUBRIC_GLOB))
    new, backlog, scored = build(rows, latest, history, now, cfg)
    agency = build_agency(rows, latest, now, cfg)

    def line(r):
        sc, tag = scored(r)
        age = age_days(r, now)
        when = "date?" if age is None else f"{int(age)}d"
        fl = flags(r)
        return (f"  {sc:>3}{tag} [{when:>5}] {(r.get('role') or '')[:44]:44} — {(r.get('company') or '')[:20]:20} "
                f"{(r.get('location') or '')[:18]:18} | {sponsor_status(r)[:48]}" + (f" | {fl}" if fl else ""))

    for p in pull_problems(now.date().isoformat(), RUNS_LOG):
        print(f"PULL PROBLEM: {p}")
    src = sources_line(now.date().isoformat(), RUNS_LOG)
    if src:
        print(src)
    for t in due_reminders(now.date().isoformat(), cfg):
        print(f"REMINDER: {t}")
    print(f"=== NEW (posted <= {cfg['new_within_hours']}h, not in tracker) -- top {cfg['new_top']} ===")
    for r in new or []:
        print(line(r))
    if not new:
        print("  (none)")
    print(f"\n=== BACKLOG (aged {cfg['backlog_min_days']}-{cfg['backlog_max_days']}d or date-unknown, live, "
          f"not in tracker) -- top {cfg['backlog_top']} ===")
    for r in backlog:
        print(line(r))
        hist = lookup(r, history)
        if hist:
            print(f"       ⚠ previously shortlisted {hist[1]} on {hist[0]} -- never actioned")
    if not backlog:
        print("  (none)")
    skips = skip_summary(all_rows)
    print(f"\nPre-screen skips, last pull ({skips[1] or '?'}): {prescreen.format_summary(skips[0])}")
    print(f"\n=== AGENCY POSTS (agency list / unnamed employer; not in NEW/BACKLOG) -- top {cfg.get('agency_top', 5)} ===")
    for r in agency:
        print(line(r))
    if not agency:
        print("  (none)")
    print("Scores: R = rubric (latest snapshot), p = prescore. Verify BACKLOG rows are still live before applying.")

    if not args.no_write:
        today = now.date().isoformat()
        out = os.path.join(os.path.dirname(args.csv), f"daily_{today}.md")
        with open(out, "w", encoding="utf-8") as f:
            f.write(render_md(today, new, backlog, scored, latest, history, now, cfg, skips, agency))
        print(f"-> {os.path.normpath(out)}")


if __name__ == "__main__":
    main()

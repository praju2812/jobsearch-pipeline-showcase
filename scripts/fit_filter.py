#!/usr/bin/env python3
"""
Fit-rules pre-filter for staged roles (CLAUDE.md "Fit rules (every pull)").

Applies the automatic part of config/fit_rules.json to pipeline/to_review.csv in two
stages, then exports the survivors in batches for the full JD read (the brief for that
read is scripts/fit_review_brief.md). It never scores tiers itself: STRONG/STRETCH need
the full read.

  Stage 1 (hard filters on row fields): role family, recency, location, title level,
  salary senior signal, agency/job board, explicit no-sponsorship from the pull,
  duplicates across sources, rows already listed in an earlier fit shortlist.
  Stage 2 (JD-text screen): stated years, leadership/mentoring, core skill gaps by title,
  clearance, PhD, sponsorship statements, register "not licensed", ASAP starts.

Each JD-screen survivor also gets three flags for the full read (fit_rules.json): a commute
check for non-London offices (town + stated office days), an on-call/weekend-rota quote, and
a repeat-company note when the tracker has a rejection from the same company in 3 months.
A fourth flag marks a stated GBP salary that tops out under the floor (flags.salary_floor_gbp).

Undated rows are never counted as stale: they get the stage-1 filters and are written to
undated.csv, unranked. Stage-2 exclusions that rest on a single ambiguous hit (one
"mentor"/"line manager", a PhD mention) or on a register name lookup are screen-level only:
re-read them before trusting the reason.

Usage:
    python scripts/fit_filter.py                       # postings from the last recency_days
    python scripts/fit_filter.py --since 2026-10-28    # postings on/after a date
    python scripts/fit_filter.py --exclude-shortlist pipeline/fit_shortlist_2026-10-28.md
    python scripts/fit_filter.py --exclude-csv pipeline/fit_2026-10-28/screened.csv
    python scripts/fit_filter.py --batches 4 --top 42  # write batch1..4.json for review

Outputs go to pipeline/fit_<date>/ (gitignored CSV/JSON): survivors.csv, screened.csv,
undated.csv, batch<N>.json, counts.json.
"""

import argparse
import collections
import csv
import html
import json
import os
import re
from datetime import date, timedelta

import common
from common import OUT_PATH, TRACKER_PATH, company_key

csv.field_size_limit(10 ** 9)
HERE = os.path.dirname(os.path.abspath(__file__))
RULES_PATH = os.path.join(HERE, "..", "config", "fit_rules.json")
PIPELINE = os.path.join(HERE, "..", "pipeline")

UK_RE = r"united kingdom|\buk\b|england|scotland|wales|britain|\bgb\b"

# ── JD-text screen (stage 2) ───────────────────────────────────────────────────────────────
YRS = re.compile(r"(?<![\d.])(\d{1,2})\s*(?:\+|plus)?\s*(?:(?:-|–|to)\s*(\d{1,2}))?\s*\+?\s*(?:years?|yrs?)"
                 r"(?:'|’)?\s*(?:of\s+)?(?:[a-z/&,\-]+\s+){0,6}?(?:experience|exp\b)", re.I)
EARLY = re.compile(r"pairing with senior|early[- ]career|graduate|entry[- ]level|junior|0-2 years|1-2 years|"
                   r"working knowledge of", re.I)
NOSPON = re.compile(r"(?:not|unable to|cannot|can't|won't|will not|do not|don't|no)\s+(?:be\s+able\s+to\s+)?"
                    r"(?:offer|provide|support|sponsor|pursue)\w*\s+(?:visa\s+)?(?:sponsorship|sponsor|visas?)|"
                    r"sponsorship (?:is )?not (?:available|offered|provided|possible)|"
                    r"without (?:the need for )?(?:visa )?sponsorship|no (?:visa )?sponsorship", re.I)
SPON_OK = re.compile(r"(?:visa )?sponsorship (?:is )?(?:available|offered|provided|can be)|"
                     r"we (?:can|will|do) sponsor|offer (?:visa )?sponsorship", re.I)
START = re.compile(r"immediate(?:ly)? (?:start|availab)|start (?:immediately|asap)|\basap\b|"
                   r"available to start (?:immediately|now)", re.I)
CLEAR = re.compile(r"\b(?:sc|dv|nsv)\s*(?:clearance|cleared)|security clearance|security vetting|"
                   r"british (?:citizen|national)s? only|must be a uk national", re.I)
PHD_REQ = re.compile(r"\bph\.?d\.?\b(?! (?:is )?(?:a )?(?:plus|preferred|desirable|nice|advantage|beneficial|bonus))", re.I)
PHD_OR = re.compile(r"ph\.?d\.? (?:or|/) (?:equivalent|master|msc)|master'?s? (?:degree )?or ph\.?d|msc or ph\.?d|"
                    r"ms or ph\.?d|ms/ph\.?d|ph\.?d\.? (?:is )?(?:a )?(?:plus|preferred|desirable)", re.I)
OFFICE_DAYS = re.compile(r"\b(?:one|two|three|four|five|[1-5])\s*(?:\+\s*)?(?:days?|times)\s*(?:a|per|each)?\s*week"
                         r"[^.;]{0,40}|\b(?:fully|100%)\s*(?:on[- ]?site|office[- ]based|in[- ]office|remote)\b|"
                         r"\b\d{2,3}%\s*(?:of (?:the|your) time\s*)?in (?:the )?office\b|\bhybrid\b|\bon[- ]?site\b", re.I)
ON_CALL = re.compile(r"\bon[- ]call\b|out[- ]of[- ]hours|weekend (?:rota|shifts?|work|cover|support|on[- ]call)|"
                     r"24/7 (?:support|rota|cover)|pager ?duty|support rota", re.I)
TITLE_GAP = {"go": r"\bgo(lang)?\b", "front-end/full-stack": r"front[- ]?end|full[- ]?stack|fullstack|react|typescript",
             "c#/.net": r"\.net|c#", "scala": r"scala", "c++": r"c\+\+", "rust": r"\brust\b", "kotlin": r"kotlin",
             "ruby/php": r"ruby|php", "node": r"\bnode", "mobile": r"\bios\b|android|mobile", "quant": r"\bquant\b"}


def load_rules(path=RULES_PATH):
    rules = json.load(open(path, encoding="utf-8"))
    hf = {f["id"]: f for f in rules["hard_filters"]}
    lvl = hf["level"]
    pat = rules["patterns"]
    return {
        "recency_days": rules["recency_days"],
        "repost_max_days": hf["recency"].get("repost_max_days", 0),
        "title_level": re.compile(r"\b(" + "|".join(re.escape(m.lower()) for m in lvl["title_markers"])
                                  + r"|vice president|director)\b", re.I),
        "lead": re.compile(r"\b(" + "|".join(re.escape(m) for m in lvl["jd_markers"]) + r"|tech lead|"
                           r"people manag\w*|mentorship|set (?:the )?technical direction)\b", re.I),
        "salary_cap": lvl["salary_senior_signal_gbp"],
        "loc_excluded": re.compile(r"\b(" + "|".join(re.escape(x) for x in hf["location"]["excluded"]) + r")\b", re.I),
        "salary_floor": rules["flags"]["salary_floor_gbp"],
        "uk_wide": bool(hf["location"].get("uk_wide")),
        "years_stretch_max": 4,    # fit_rules: >3 and <=4 = stretch only; >4 excluded
        # patterns: regex fragments kept in fit_rules.json → patterns
        "commute": re.compile("|".join(pat["london_commutable"]), re.I),
        # agency_names: FULL agency names (2+ words) matched whole-word anywhere in the company;
        # agency_boards / agency_descriptors: job boards and agency words ('recruitment',
        # 'resourcing'), anywhere; agency_exact: the WHOLE company name (raw, or normalised with
        # legal suffixes and punctuation stripped). A bare brand word never matches inside a
        # longer name, so 'Sanderson Textiles Group' is not 'Sanderson Recruitment'.
        "agency": re.compile(r"\b(" + "|".join(pat["agency_names"] + pat.get("agency_boards", [])
                                                + pat.get("agency_descriptors", [])) + r")\b", re.I),
        "agency_exact": re.compile("^(" + "|".join(pat["agency_exact"]) + ")$", re.I),
        "board_url": re.compile("|".join(pat["job_board_urls"]), re.I),
        "company_aliases": pat.get("company_aliases", {}),
        "company_rules": [dict(r, title_re=re.compile(r["title_regex"], re.I)) for r in rules.get("company_rules", [])],
        "non_uk": re.compile(r"\b(" + "|".join(pat["non_uk_locations"]) + r")\b", re.I),
    }


def is_agency(company, R):
    """True when the company name is a known agency / job board (see load_rules: agency*)."""
    co = (company or "").strip()
    if not co:
        return False
    return bool(R["agency"].search(co) or R["agency_exact"].search(co)
                or R["agency_exact"].search(common.norm_company(co)))


def recency(posted, first_published, since, R, today=None):
    """Rule e + repost rule. Returns (excluded_as_stale, flag). A posting dated inside the
    window whose employer listing was first published within repost_max_days is kept with a
    'reposted' flag; one first published earlier than that is stale."""
    if posted and posted < since:
        return True, ""
    if first_published and first_published < since:
        age = ((today or date.today()) - date.fromisoformat(first_published)).days
        if age > R["repost_max_days"]:
            return True, ""
        return False, f"reposted: first published {first_published}"
    return False, ""


def salaries(s):
    """Annual figures in a salary string: '£35,000', '50729', '£45k', '45.5k'."""
    vals = []
    for full, k in re.findall(r"(\d{1,3}(?:[,.]\d{3})+|\d{4,6})(?!\d)|(\d{2,3}(?:\.\d)?)\s?k\b", s or "", re.I):
        v = int(re.sub(r"[,.]", "", full)) if full else int(float(k) * 1000)
        if 15000 <= v <= 400000:
            vals.append(v)
    return vals


JD_SALARY = re.compile(r"(?:salary|pay|package|compensation|up to|from|per annum|\bpa\b)[^£.\n]{0,30}"
                       r"£\s?\d[\d,.]*\s?k?(?:\s*(?:-|–|to)\s*£?\s?\d[\d,.]*\s?k?)?", re.I)


def location_ok(row, R):
    loc = (row["location"] or "").lower()
    title = (row["role"] or "").lower()
    if R["loc_excluded"].search(loc):
        return False                # Isle of Man / Channel Islands: separate immigration systems
    named_uk = bool(re.search(UK_RE, loc))
    named_ie = bool(re.search(r"ireland|dublin", loc))
    if R["non_uk"].search(loc) and not (named_uk or named_ie):
        return False                # a source tagged it gb/ie, but the location names another country
    uk = named_uk or row["src_country"] in ("gb", "United Kingdom")
    ie = named_ie or row["src_country"] in ("ie", "Ireland")
    remote = "remote" in loc or "remote" in title
    if ie:
        return "dublin" in loc or remote or loc.strip() in ("ireland", "ie")
    if uk or R["commute"].search(loc):
        if R["uk_wide"]:
            return True
        return bool(R["commute"].search(loc)) or remote or loc.strip() in ("united kingdom", "uk", "gb")
    return False


def commute_check(row, R, text):
    """'' for London; otherwise the office town and any stated office days (rule g: a
    non-London office is reported for a decision, never auto-passed)."""
    loc = (row["location"] or "").strip()
    low = loc.lower()
    if "london" in low and not re.search(r"\b(?:new london|london,? (?:on|ontario|ky|oh))\b", low):
        return ""
    m = OFFICE_DAYS.search(text)
    days = m.group(0).strip() if m else "office days not stated"
    if "remote" in low:
        where = f"remote ({loc})"
    elif re.search(r"dublin|ireland", low):
        where = f"Dublin, Ireland ({loc})"
    elif R["commute"].search(low):
        where = f"London-commutable town ({loc})"
    else:
        where = f"outside London ({loc or 'location not stated'})"
    return f"{where}; {days}"


def salary_flag(row, R, text=""):
    """'below £45k floor: <stated range>' when a stated GBP salary tops out under the floor.
    Uses the salary column, else a salary phrase in the JD text. Flag only. Non-GBP figures
    and hourly/daily rates are left alone."""
    s = (row["salary"] or "").strip()
    if not s and text:
        m = JD_SALARY.search(text)
        s = m.group(0).strip() if m else ""
    if not s or re.search(r"[€$]|eur|usd|per (?:hour|day)|/ ?(?:hr|hour|day)|hourly|daily", s, re.I):
        return ""
    if re.fullmatch(r"(\d+(?:\.\d+)?)\s*-\s*\1", s):
        return ""                   # Adzuna's single-figure estimate ('28677-28677'), not a stated salary
    vals = salaries(s)
    return f"below £{R['salary_floor'] // 1000}k floor: {s}" if vals and max(vals) < R["salary_floor"] else ""


def on_call(text):
    """Rule h: the JD line naming an on-call or weekend rota, or ''."""
    m = ON_CALL.search(text)
    return text[max(0, m.start() - 60):m.end() + 60].strip() if m else ""


def load_rejections(path=TRACKER_PATH, today=None, months=3, aliases=None):
    """Rule i: {company_key: (role, date)} for tracker rejections in the last `months` months.
    The date is the REJECTED date in the notes, else the applied date."""
    if not os.path.exists(path):
        return {}
    cutoff = ((today or date.today()) - timedelta(days=round(30.5 * months))).isoformat()
    aliases = aliases or {}
    out = {}
    for r in csv.DictReader(open(path, encoding="utf-8")):
        if r["status"] != "Rejected":
            continue
        m = re.search(r"rejected\D{0,30}(20\d\d-\d\d-\d\d)", r["notes"] or "", re.I)
        when = m.group(1) if m else (r["applied_date"] or "")
        if when and when >= cutoff:
            k = company_key(r["company"])
            k = aliases.get(k, k)
            if k not in out or when > out[k][1]:
                out[k] = (r["role"], when)
    return out


def repeat_company(row, rejections, aliases=None):
    """Match on the normalised company key, an alias from fit_rules.json, or a shared prefix
    ('modaxcom' vs 'modax'; at least 4 characters)."""
    key = company_key(row["company"])
    key = (aliases or {}).get(key, key)
    hit = rejections.get(key) or next(
        (v for k, v in rejections.items() if len(min(k, key, key=len)) >= 4 and (k.startswith(key) or key.startswith(k))),
        None)
    return f"rejected for {hit[0]} on {hit[1]}" if hit else ""


def stage1_reason(row, R):
    """Hard filters that need only row fields. Returns a one-word reason or None."""
    title, co = row["role"] or "", (row["company"] or "").strip()
    if row["excluded_reason"]:
        return "visa" if "sponsor" in row["excluded_reason"] else row["excluded_reason"].split(":")[0]
    if not location_ok(row, R):
        return "location"
    if R["title_level"].search(title):
        return "level"
    sal = salaries(row["salary"])
    if sal and min(sal) > R["salary_cap"]:
        return "level"
    if is_agency(co, R) or (
            R["board_url"].search(row["url"] or "") and not co):
        return "agency"
    return None


def company_rule(row, R):
    """The first fit_rules.json company_rules entry matching this row's company and title
    (e.g. Hartwell SDE I/II: no sponsorship below L3), or None."""
    key = company_key(row["company"])
    for rule in R["company_rules"]:
        if key.startswith(rule["company_key"]) and rule["title_re"].search(row["role"] or ""):
            return rule
    return None


def screen(row, R):
    """Stage-2 JD-text screen. Returns (reason or None, flags dict)."""
    t = html.unescape(re.sub(r"<[^>]+>", " ", row["description"] or ""))
    tl, title = t.lower(), row["role"] or ""
    yrs = [int(m.group(1)) for m in YRS.finditer(t) if 0 < int(m.group(1)) <= 20]
    f = {"years_all": sorted(set(yrs)), "years": min(yrs) if yrs else None,
         "lead": sorted({m.group(0).lower() for m in R["lead"].finditer(t)}),
         "early": bool(EARLY.search(t) or EARLY.search(title)),
         "nospon": [m.group(0) for m in NOSPON.finditer(t)][:2], "spon_ok": bool(SPON_OK.search(t)),
         "start": [m.group(0) for m in START.finditer(t)][:2], "clear": [m.group(0) for m in CLEAR.finditer(t)][:2],
         "phd": bool(PHD_REQ.search(t)) and not PHD_OR.search(t),
         "title_gap": [k for k, p in TITLE_GAP.items() if re.search(p, title, re.I)]}
    uk = not (row["sponsor_licensed"] or "").startswith("n/a")
    if f["clear"]:
        return "visa", f
    hit = company_rule(row, R)
    if hit and not f["spon_ok"]:
        f["company_note"] = hit["note"]
        return hit["reason"], f
    if f["years"] is not None and f["years"] > R["years_stretch_max"]:
        return "experience", f
    if f["lead"] and not f["early"]:
        return "level", f
    if f["title_gap"] or f["phd"]:
        return "skills", f
    if f["nospon"] and not f["spon_ok"] and not re.search(r"graduate route|psw|post[- ]study", tl):
        return "visa", f
    if uk and row["sponsor_licensed"] == "no" and not f["spon_ok"]:
        return "visa", f          # register name lookup: hand-check the legal entity before trusting
    if f["start"]:
        return "start", f
    return None, f


def seen_urls(shortlists, csvs):
    """URLs listed in earlier fit shortlists, plus the url column of earlier fit-run CSVs."""
    seen = set()
    for p in shortlists or []:
        seen |= set(re.findall(r"https?://[^\s|)]+", open(p, encoding="utf-8").read()))
    for p in csvs or []:
        seen |= {r.get("url", "") for r in csv.DictReader(open(p, encoding="utf-8"))} - {""}
    return seen


def write_csv(path, rows, extra=()):
    if not rows:
        open(path, "w").close()
        return
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()) + [c for c in extra if c not in rows[0]])
        w.writeheader()
        w.writerows(rows)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", default=OUT_PATH)
    ap.add_argument("--since", help="keep postings on/after this ISO date (default: today - recency_days)")
    ap.add_argument("--exclude-shortlist", action="append", help="earlier fit shortlist(s) whose listed URLs are skipped")
    ap.add_argument("--exclude-csv", action="append", help="earlier fit-run CSV(s) (url column) whose rows are skipped")
    ap.add_argument("--batches", type=int, default=0, help="write N batch JSON files for the full read")
    ap.add_argument("--top", type=int, default=40, help="screen survivors (by prescore) to put in the batches")
    ap.add_argument("--out-dir", default=os.path.join(PIPELINE, f"fit_{date.today().isoformat()}"))
    args = ap.parse_args()

    R = load_rules()
    since = args.since or (date.today() - timedelta(days=R["recency_days"])).isoformat()
    seen = seen_urls(args.exclude_shortlist, args.exclude_csv)
    rejections = load_rejections(aliases=R["company_aliases"])
    rows = list(csv.DictReader(open(args.csv, encoding="utf-8")))
    os.makedirs(args.out_dir, exist_ok=True)

    excl = collections.Counter()
    survivors, undated, keyed = [], [], {}
    for r in rows:
        if r["role_family"] == "OTHER":
            excl["family"] += 1
            continue
        if (r["url"] or "") in seen:
            excl["seen"] += 1
            continue
        posted = (r["posted_date"] or "")[:10]
        is_stale, repost_flag = recency(posted, (r.get("first_published") or "")[:10], since, R)
        if is_stale:
            excl["stale"] += 1
            continue
        if repost_flag:
            r = dict(r, _reposted=repost_flag)
        reason = stage1_reason(r, R)
        if reason:
            excl[reason + (" (undated)" if not posted else "")] += 1
            continue
        if not posted:
            undated.append(r)          # listed separately, unranked, never counted as stale
            continue
        key = (re.sub(r"[^a-z0-9]", "", (r["role"] or "").lower())[:40],
               re.sub(r"[^a-z0-9]", "", (r["company"] or "").lower())[:12])
        if key in keyed:
            excl["duplicate"] += 1
            if len(r["description"] or "") > len(keyed[key]["description"] or ""):
                survivors[survivors.index(keyed[key])] = r
                keyed[key] = r
            continue
        keyed[key] = r
        survivors.append(r)
    survivors.sort(key=lambda r: -float(r["prescore"] or 0))

    screened, passed = [], []
    for r in survivors:
        reason, f = screen(r, R)
        text = html.unescape(re.sub(r"<[^>]+>", " ", r["description"] or ""))
        r = dict(r, _reason=reason or "", _flags=json.dumps(f), _commute_check=commute_check(r, R, text),
                 _on_call=on_call(text), _repeat_company=repeat_company(r, rejections, R["company_aliases"]),
                 _salary_flag=salary_flag(r, R, text))
        screened.append(r)
        if reason:
            excl["screen:" + reason] += 1
        else:
            passed.append(r)

    write_csv(os.path.join(args.out_dir, "survivors.csv"), survivors)
    write_csv(os.path.join(args.out_dir, "screened.csv"), screened)
    write_csv(os.path.join(args.out_dir, "undated.csv"), undated)
    if args.batches:
        cols = ["id", "role", "company", "location", "salary", "posted_date", "url", "source", "snippet_only",
                "is_grad_scheme", "start_date", "sponsor_licensed", "sponsor_rating", "sponsor_match",
                "prescore", "_commute_check", "_on_call", "_repeat_company",
                "_salary_flag", "_reposted", "description"]
        pick = passed[:args.top]
        for i in range(args.batches):
            json.dump([{k: r.get(k, "") for k in cols} for r in pick[i::args.batches]],
                      open(os.path.join(args.out_dir, f"batch{i + 1}.json"), "w", encoding="utf-8"),
                      indent=1, ensure_ascii=False)
    flags = {"commute_check": sum(bool(r["_commute_check"]) for r in passed),
             "on_call": sum(bool(r["_on_call"]) for r in passed),
             "repeat_company": sum(bool(r["_repeat_company"]) for r in passed),
             "salary_below_floor": sum(bool(r["_salary_flag"]) for r in passed)}
    counts = {"since": since, "rows": len(rows), "stage1_survivors": len(survivors),
              "screen_survivors": len(passed), "undated_listed": len(undated), "excluded": dict(excl),
              "flags_on_screen_survivors": flags}
    json.dump(counts, open(os.path.join(args.out_dir, "counts.json"), "w"), indent=1)

    print(f"Postings on/after {since}: {len(survivors)} pass stage 1, {len(passed)} pass the JD screen; "
          f"{len(undated)} undated listed separately.")
    for k, v in sorted(excl.items(), key=lambda kv: -kv[1]):
        print(f"  {k}: {v}")
    print("Flags on JD-screen survivors: " + ", ".join(f"{k} {v}" for k, v in flags.items()))
    print(f"Outputs: {os.path.normpath(args.out_dir)}/")


if __name__ == "__main__":
    main()

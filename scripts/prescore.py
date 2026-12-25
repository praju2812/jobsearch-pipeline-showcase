#!/usr/bin/env python3
"""
Deterministic pre-score (0-100) for every row in pipeline/to_review.csv, so the ranking
is reproducible and the LLM rubric (skill score-jobs) only has to look at the top rows.

Writes four columns (carried through later pulls by scripts/common.py):
  prescore            1-100 for eligible rows; BLANK for excluded rows
  fit_reason          every adjustment that produced the score, plus language notes
  sponsorship_signal  register status (UK Home Office / NL IND) + any explicit JD statement
  excluded_reason     why an excluded row was excluded (blank for eligible rows)

All weights, bands and keyword lists live in config/search.json under "prescore";
nothing is hard-coded here. Same input + same config => same scores.

Rules (see config for the numbers):
  base by role_family (PRIMARY > BREADTH > BACKUP > OTHER), OTHER capped in the lowest band
  + model-building terms (PyTorch, fine-tuning, transformers, NLP, LLM, RAG, evaluation, ...)
  + preferred domains (finance/insurance, health/clinical, research lab)
  - pipeline / platform / ops / client-facing terms (heavier if they dominate the JD)
  - PhD or first-author publications required
  - more than 3 years' experience required
  - specialist requirements (CUDA/kernels, large-scale pre-training, billion-parameter)
  - JD not in English (any language; long-enough descriptions only)
  sponsorship (registers first): UK not on the sponsor register is downranked, an explicit
  'no sponsorship' further (kept: the Graduate Route covers the first period); NL IND
  no-match / unknown is downranked; IE/DE/LU silent = neutral; an explicit 'no
  sponsorship' in IE/NL/DE/LU is EXCLUDED (blank prescore + excluded_reason).
  pre-screen first (scripts/prescreen.py): a skip is EXCLUDED with excluded_reason
  'prescreen: <codes>'; every skip/flag is logged to pipeline/prescreen_log_<date>.csv.

Usage:
    python scripts/prescore.py                       # score all rows, print top 25
    python scripts/prescore.py --top 10 --market uk  # print top 10 UK rows
    python scripts/prescore.py --no-write            # print only
    python scripts/prescore.py --rubric-set          # rows for the score-jobs rubric pass
"""

import argparse
import csv
import os
import re
import sys
from datetime import date

import common
import config
import fast_reject
import prescreen
from common import OUT_PATH, _CLAUSE, annotate, detect_language, fixed_term_note

csv.field_size_limit(10 ** 9)
OUT_COLS = ["prescore", "fit_reason", "sponsorship_signal", "excluded_reason"] + prescreen.COLS + fast_reject.COLS


def ps(row):
    """prescore as int; -1 for excluded (blank) rows so they sort and filter below every eligible row."""
    v = (row.get("prescore") or "").strip()
    return int(v) if v.lstrip("-").isdigit() else -1


def _rx(p):
    return re.compile(p, re.I)


def compiled():
    c = config.load()["prescore"]
    terms = lambda d: {k: _rx(v) for k, v in d.items() if not k.startswith("_")}
    down = {k: (_rx(v["pattern"]), int(v.get("min_count", 1)))
            for k, v in c["downrank"]["terms"].items() if not k.startswith("_")}
    return {
        "cfg": c,
        "boost": terms(c["boost"]["terms"]),
        "backend_boost": terms(c["backend_boost"]["terms"]),
        "domain": terms(c["domain_boost"]["domains"]),
        "down": down,
        "phd": [_rx(p) for p in c["phd_publications"]["patterns"]],
        "exp": [_rx(p) for p in c["experience"]["patterns"]],
        "benefits": [_rx(p) for p in c["domain_boost"].get("ignore_benefits_patterns", [])],
        "special": terms(c["specialist_downrank"]["terms"]),
        "exp_limit": [_rx(p) for p in c["grad"]["experience_limit_patterns"]],
        "sp_offers": [_rx(p) for p in c["sponsorship"]["offers"]],
        "sp_no": [_rx(p) for p in c["sponsorship"]["no"]],
        "learning": learning_patterns(),
    }


def learning_patterns():
    """{'learning': {lang: [regex]}, 'known': {lang: regex}, 'ts': regex} from prescore
    learning_language (Go/Rust/C#/PHP patterns shared with the pre-screen frameworks)."""
    full = config.load()
    c, fw = full["prescore"]["learning_language"], full["prescreen"]["frameworks"]
    learning = {}
    for name in c["from_prescreen"]:
        f = fw[name]
        learning[name] = ([re.compile(f["any_case"], re.I)] if f.get("any_case") else []) + \
                         ([re.compile(f["exact_case"])] if f.get("exact_case") else [])
    for name, pat in c.get("extra", {}).items():
        learning[name] = [re.compile(pat, re.I)]
    return {"learning": learning, "known": {k: re.compile(v, re.I) for k, v in c["known"].items()},
            "ts": re.compile(c["typescript"], re.I)}


def _count(pats, text):
    return sum(len(p.findall(text)) for p in pats)


def primary_learning_language(row, L=None):
    """The language the candidate would be learning that the JD is primarily written around, or ''.
    Title first (a learning language named there with no known language beside it), then
    the most-mentioned language in title+JD, then TypeScript with no known language at all."""
    L = L or learning_patterns()
    title, text = row.get("role") or "", (row.get("role") or "") + "\n" + (row.get("description") or "")
    in_title = [k for k, pats in L["learning"].items() if _count(pats, title)]
    if in_title and not any(rx.search(title) for rx in L["known"].values()):
        return in_title[0]
    counts = {k: _count(pats, text) for k, pats in L["learning"].items()}
    known = max((len(rx.findall(text)) for rx in L["known"].values()), default=0)
    best = max(counts, key=counts.get) if counts else None
    if best and counts[best] > known:
        return best
    if L["ts"].search(text) and not known:
        return "TypeScript-only"
    return ""


# Non-GBP currency markers. Symbols (€, $) are matched WITHOUT \b -- a word boundary does
# not fire next to a currency symbol, so "\b$" never matches "$60,000".
_NON_GBP = re.compile(r"€|\$|\beur\b|\busd\b|\bchf\b", re.I)
# A per-day figure is a day rate, not an annual base -> not a salary signal.
_DAY_RATE = re.compile(r"\bday\s*rate\b|\b(?:per day|/day|a day|daily|pd)\b", re.I)
# A money figure with optional thousands separators, optional decimals, optional 'k'.
_SAL_NUM = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*(k)?\b", re.I)


def parse_salary_gbp(row):
    """(lo, hi) annual base in GBP, or (None, None). Handles 'GBP 90000-120000',
    '£90k-£120k', '90K', '79588-79588', '£100000'. Non-GBP currencies, day rates and
    empty fields return (None, None)."""
    s = (row.get("salary") or "").strip()
    if not s or _NON_GBP.search(s) or _DAY_RATE.search(s):
        return (None, None)
    vals = []
    for m in _SAL_NUM.finditer(s):
        try:
            v = float(m.group(1).replace(",", ""))
        except ValueError:
            continue
        if m.group(2):                      # 'k' notation -> thousands
            v *= 1000
        v = int(v)
        if 10000 <= v <= 1_000_000:         # plausible annual base; ignores stray small ints
            vals.append(v)
    return (min(vals), max(vals)) if vals else (None, None)


def salary_penalty(row, cfg):
    """(penalty, lo, hi). penalty = salary.penalty when the GBP lower bound reaches the
    threshold, honouring ranges_only (single-value lo==hi figures, usually Adzuna
    estimates, are spared). 0 otherwise. Caller applies the UK/remote-only market gate."""
    scfg = cfg.get("salary")
    if not scfg:
        return 0, None, None
    lo, hi = parse_salary_gbp(row)
    if lo is not None and lo >= scfg["threshold_gbp"] and not (scfg.get("ranges_only") and lo == hi):
        return scfg["penalty"], lo, hi
    return 0, lo, hi


_FIT_RULES = None


def _fit_rules():
    global _FIT_RULES
    if _FIT_RULES is None:
        import fit_filter
        _FIT_RULES = fit_filter.load_rules()
    return _FIT_RULES


def recruiter_matches(name, company):
    """Full-name agency match (same rule as fit_filter.is_agency): a multi-word name matches
    whole-word anywhere ('Michael Page Technology'); a SINGLE word matches only the whole
    company name ('Hays', 'Hays Ltd') or a full agency name that starts with it and that the
    fit_rules agency matcher knows ('Hays Specialist Recruitment Limited'). So 'Hays Bakery'
    and 'Huxley Estates' are not downranked, and 'Hays' never hits 'Hayes'."""
    import fit_filter
    company = (company or "").strip()
    if not company:
        return False
    if len(name.split()) > 1:
        return bool(config._word_regex(name).search(company))
    norm = common.norm_company(company)
    if norm == common.norm_company(name):
        return True
    return norm.split()[:1] == [name.lower()] and fit_filter.is_agency(company, _fit_rules())


def recruiter_penalty(row, cfg):
    """(penalty, agency) when the company is a listed recruiter/agency (recruiter_matches),
    else (0, None)."""
    rc = cfg.get("recruiter_downrank")
    if not rc:
        return 0, None
    company = row.get("company") or ""
    for name in rc["agencies"]:
        if recruiter_matches(name, company):
            return rc["penalty"], name
    return 0, None


def jd_sponsorship(row, C, use_apify_field=False):
    """What the description explicitly says: 'offers' / 'no sponsorship' / ''.
    Apify's career-site `sponsorship` field is an AI-generated guess, so it is consulted
    ONLY when use_apify_field is set (markets with no register) AND the text is silent."""
    desc = row.get("description") or ""
    offers = any(p.search(desc) for p in C["sp_offers"])
    no = any(p.search(desc) for p in C["sp_no"])
    if no and not offers:
        return "no sponsorship"
    if offers and not no:
        return "offers"
    if offers or no:                        # contradictory text: say nothing
        return ""
    if use_apify_field:
        field = (row.get("sponsorship") or "").strip().lower()
        if field == "offered":
            return "offers (Apify guess)"
        if field == "not offered":
            return "no sponsorship (Apify guess)"
    return ""


def sponsorship(row, market, C):
    """(signal text, score adjustment or 'exclude', reason). Registers first (UK Home
    Office, NL IND), then explicit description statements."""
    s = C["cfg"]["sponsorship"]
    jd = jd_sponsorship(row, C, use_apify_field=market in s["other_eu"]["markets"])
    lic = (row.get("sponsor_licensed") or "").strip().lower()
    if market == "netherlands":
        r = s["nl"]
        if lic.startswith("yes"):
            reg, adj = "IND: recognised sponsor", r["ind_yes"]
        elif lic.startswith("uncertain"):
            reg, adj = "IND: uncertain match", r["ind_uncertain"]
        elif lic.startswith("unknown"):
            reg, adj = "IND: unknown (no company name)", r["ind_unknown"]
        else:
            reg, adj = "IND: not recognised", r["ind_no"]
    elif market in s["other_eu"]["markets"]:
        r = s["other_eu"]
        reg, adj = "no register (unclear)", r["unclear"]
    else:                                                   # UK, remote or unknown
        r = s["uk"]
        if lic == "yes":
            reg, adj = "UK register: licensed", r["register_yes"]
        elif lic == "uncertain":
            reg, adj = "UK register: uncertain match", r["register_uncertain"]
        elif lic == "group-licensed":
            # Employing entity not itself on the register, but a parent/holding at the same
            # address is a licensed Skilled Worker sponsor -> half the not-licensed penalty.
            reg, adj = "UK register: group-licensed (parent/holding)", r["register_group_licensed"]
        elif lic == "no":
            reg, adj = "UK register: not licensed", r["register_no"]
        else:
            reg, adj = "UK register: not checked", r["register_unchecked"]
    if jd.startswith("no sponsorship"):
        if r["jd_no_sponsorship"] == "exclude":
            return f"{reg}; JD: {jd}", "exclude", ""
        adj += r["jd_no_sponsorship"]
    elif jd.startswith("offers"):
        adj += r["jd_offers"]
    signal = reg + (f"; JD: {jd}" if jd else "")
    return signal, adj, signal


def min_years(desc, C):
    """Largest stated MINIMUM years of experience (first number of a range), or None."""
    found = []
    for p in C["exp"]:
        for m in p.finditer(desc):
            try:
                y = int(m.group(1))
            except (TypeError, ValueError):
                continue
            if 0 < y <= 15:
                found.append(y)
    return max(found) if found else None


def score_row(row, C):
    """(prescore, fit_reason, sponsorship_signal, excluded_reason). Eligible rows score
    within their band (never below 1); excluded rows get prescore '' and a reason."""
    cfg = C["cfg"]
    desc = row.get("description") or ""
    fam = row.get("role_family") or "OTHER"
    market = config.market_of(row.get("location")) or "uk"   # blank/remote -> UK rules

    v = prescreen.screen(row)                                  # hard skips before any scoring
    prescreen.stamp(row, v)
    if v.action == "skip":
        codes = ";".join(v.skip_codes)
        sig = sponsorship(row, market, C)[0]
        return "", f"EXCLUDED: prescreen ({codes})", sig, f"prescreen: {codes}"

    score = cfg["family_base"].get(fam, cfg["family_base"]["OTHER"])
    reasons = [f"{fam} base {score}"]

    hits = [k for k, rx in C["boost"].items() if rx.search(desc)]
    if hits:
        b = min(cfg["boost"]["cap"], cfg["boost"]["weight"] * len(hits))
        score += b
        reasons.append(f"+{b} model work ({', '.join(hits)})")

    bhits = [k for k, rx in C["backend_boost"].items() if rx.search(desc)]
    if bhits:
        bb = min(cfg["backend_boost"]["cap"], cfg["backend_boost"]["weight"] * len(bhits))
        score += bb
        reasons.append(f"+{bb} backend work ({', '.join(bhits)})")

    dom_text = " ".join(cl for cl in _CLAUSE.split(desc)
                        if not any(b.search(cl) for b in C["benefits"]))   # drop benefits clauses
    doms = [k for k, rx in C["domain"].items() if rx.search(dom_text)]
    if doms:
        d = min(cfg["domain_boost"]["cap"], cfg["domain_boost"]["weight"] * len(doms))
        score += d
        reasons.append(f"+{d} domain ({', '.join(doms)})")

    downs = [k for k, (rx, n) in C["down"].items() if len(rx.findall(desc)) >= n]
    if downs:
        dcfg = cfg["downrank"]
        if len(downs) >= dcfg["dominated_min_hits"] and len(downs) > len(hits):
            pen = dcfg["dominated_penalty"]
            reasons.append(f"-{pen} pipeline/platform-dominated ({', '.join(downs)})")
        else:
            pen = min(dcfg["cap"], dcfg["per_hit"] * len(downs))
            reasons.append(f"-{pen} pipeline/platform ({', '.join(downs)})")
        score -= pen

    specs = [k for k, rx in C["special"].items() if rx.search(desc)]
    if specs:
        sc = cfg["specialist_downrank"]
        pen = min(sc["cap"], sc["per_hit"] * len(specs))
        score -= pen
        reasons.append(f"-{pen} specialist requirement ({', '.join(specs)})")

    lang = primary_learning_language(row, C["learning"])
    if lang:
        pen = cfg["learning_language"]["penalty"]
        score -= pen
        reasons.append(f"-{pen} primary language {lang} (would be learning)")

    if any(p.search(desc) for p in C["phd"]):
        pen = cfg["phd_publications"]["penalty"]
        score -= pen
        reasons.append(f"-{pen} PhD/publications required")

    yrs = min_years(desc, C)
    ecfg = cfg["experience"]
    if yrs is not None and yrs > ecfg["max_years_ok"]:
        pen = ecfg["penalty"]
        score -= pen
        reasons.append(f"-{pen} asks {yrs}+ yrs")

    scfg = cfg.get("salary")
    if scfg and market in ("uk", ""):                 # UK + blank/remote -> UK rules
        sp, lo, _hi = salary_penalty(row, cfg)
        if sp:
            score -= sp
            reasons.append(f"-{sp} base £{lo // 1000}k >= £{scfg['threshold_gbp'] // 1000}k (seniority proxy)")

    rp, agency = recruiter_penalty(row, cfg)
    if rp:
        score -= rp
        reasons.append(f"-{rp} recruiter/agency repost ({agency})")

    jl = detect_language(desc)
    if jl and jl != "english":
        pen = cfg["jd_language"]["penalty"]
        score -= pen
        reasons.append(f"-{pen} JD not in English ({jl})")

    sig, adj, why = sponsorship(row, market, C)
    if adj == "exclude":
        why = f"explicit no sponsorship in {market} (not covered by the Graduate Route)"
        return "", f"EXCLUDED: {why}", sig, why
    if adj:
        score += adj
        reasons.append(f"{adj:+d} sponsorship ({why})")

    if row.get("is_grad_scheme") == "true":
        g = cfg["grad"]
        sd = (row.get("start_date") or "")[:7]
        if len(sd) == 7:                                   # month known (YYYY-MM)
            if sd <= g["early_start_by"]:
                score += g["early_boost"]
                reasons.append(f"+{g['early_boost']} grad scheme starts {row['start_date']} (by {g['early_start_by']})")
            elif sd >= g["late_start_from"]:
                if jd_sponsorship(row, C).startswith("offers"):
                    reasons.append(f"grad scheme starts {row['start_date']}, but JD offers visa sponsorship (no downrank)")
                else:
                    score += g["late_downrank"]
                    reasons.append(f"{g['late_downrank']} grad scheme starts {row['start_date']} (Aug 2027+, no sponsorship stated)")
        lim = next((m.group(0) for p in C["exp_limit"] for m in [p.search(desc)] if m), "")
        if lim:
            reasons.append(f"note: limits prior work experience (\"{lim[:70]}\")")

    ftn = fixed_term_note(row)
    if ftn:
        reasons.append(ftn)

    lo, hi = cfg["bands"].get(fam, cfg["bands"]["default"])
    score = max(lo, 1, min(hi, score))
    if row.get("snippet_only") == "true":
        lvl = "years/level unknown" if yrs is None else f"states {yrs}+ yrs"
        reasons.append(f"snippet only -- {lvl} (truncated JD; not eligible for a top-10 slot until full JD read)")
    note = "; ".join(n for n in (row.get("language_note") or "").split("; ")
                     if n and not n.startswith("JD not in English"))
    if note:
        reasons.append(f"note: {note}")
    return score, "; ".join(reasons), sig, ""


def rubric_set(rows):
    """Rows for the score-jobs rubric pass: top N London + top N per EU market by prescore
    (OTHER and excluded rows never), PLUS snippet_only rows within snippet_margin points
    of that group's cutoff score. Returns [(group, row, why)]."""
    rc = config.load()["prescore"]["rubric"]
    mk = lambda r: config.market_of(r.get("location")) or "uk"
    groups = [("LONDON", lambda r: mk(r) == "uk" and "london" in (r.get("location") or "").lower(), rc["top_london"])]
    groups += [(m.upper(), (lambda m: lambda r: mk(r) == m)(m), rc["top_per_eu_market"]) for m in rc["eu_markets"]]
    out = []
    for name, pred, n in groups:
        pool = [r for r in rows if pred(r) and r.get("role_family") != "OTHER" and ps(r) > 0]
        pool.sort(key=lambda r: r.get("posted_date") or "", reverse=True)
        pool.sort(key=lambda r: -ps(r))
        top = pool[:n]
        out += [(name, r, "top") for r in top]
        if top:
            cutoff = ps(top[-1])
            out += [(name, r, f"snippet within {rc['snippet_margin']} of cutoff {cutoff}")
                    for r in pool[n:] if r.get("snippet_only") == "true"
                    and ps(r) >= cutoff - rc["snippet_margin"]]
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", default=OUT_PATH)
    ap.add_argument("--top", type=int, default=25)
    ap.add_argument("--market", default="", help="uk | ireland | netherlands | germany | luxembourg")
    ap.add_argument("--no-write", action="store_true")
    ap.add_argument("--rubric-set", action="store_true",
                    help="print the rows for the score-jobs rubric pass (incl. near-cutoff snippet rows)")
    args = ap.parse_args()

    with open(args.csv, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        rows, header = list(reader), list(reader.fieldnames or [])
    C = compiled()
    fast = fast_reject.history()         # employers that auto-rejected 2+ direct applications
    for r in rows:
        annotate(r)          # refresh role_family / language_note / snippet_only (posted_date kept)
        s, why, sig, excl = score_row(r, C)
        r["prescore"], r["fit_reason"], r["sponsorship_signal"], r["excluded_reason"] = str(s), why, sig, excl
        fast_reject.stamp(r, fast)       # flag only: score unchanged

    if not args.no_write:
        cols = header + [c for c in OUT_COLS + ["posted_date", "date_unknown", "role_family", "language_note", "snippet_only", "source", "is_grad_scheme", "start_date"]
                         if c not in header]
        with open(args.csv, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
            w.writeheader()
            w.writerows(rows)
        print(f"Scored {len(rows)} rows -> {os.path.normpath(args.csv)}")
        log = os.path.join(os.path.dirname(args.csv), f"prescreen_log_{date.today().isoformat()}.csv")
        prescreen.write_log(rows, log)
        print(f"Pre-screen: {prescreen.format_summary(prescreen.summary(rows))}\n  log -> {os.path.normpath(log)}")

    if args.rubric_set:
        sel = rubric_set(rows)
        print(f"\nRubric pass: {len(sel)} rows "
              f"({sum(1 for _, _, w in sel if w != 'top')} added as near-cutoff snippet rows)")
        for g, r, why in sel:
            print(f"{g:<11} {r['prescore']:>3} | {r['role'][:50]:<50} | {r['company'][:22]:<22} | {why}")
        return

    pick = [r for r in rows if r["role_family"] != "OTHER" and ps(r) > 0
            and (not args.market or (config.market_of(r.get("location")) or "uk") == args.market)]
    pick.sort(key=lambda r: r.get("posted_date") or "", reverse=True)   # newest first within a score
    pick.sort(key=lambda r: -ps(r))                                        # stable: score desc
    print(f"\nTop {min(args.top, len(pick))}{' in ' + args.market if args.market else ''} "
          f"(excluding OTHER and excluded rows):")
    for r in pick[:args.top]:
        print(f"{r['prescore']:>3} | {r['role_family']:<7} | {r['role'][:55]:<55} | {r['company'][:22]:<22} | "
              f"{r['location'][:22]:<22} | {r['sponsorship_signal']}")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""
Pre-screen: hard skips and flags BEFORE scoring, so 100+ new roles a day need no reading
until the shortlist. Called by prescore.py on every row; a skip blanks the prescore, so
the row never reaches the score-jobs rubric or the shortlist.

    v = screen(row)        # Verdict(action, reasons, label)
    stamp(row, v)          # writes prescreen / prescreen_codes / prescreen_evidence / contract_label

Rules and knobs: config/search.json -> "prescreen" (decisions D1-D4 dated there).
Sponsorship phrases: prescore.sponsorship.no / offers. Clearance and nationality:
description_exclusions. Contractor vs fixed-term: common.contract_class (D3).

  SKIP   no-sponsorship (Ireland / other markets)  us-only  clearance  nationality
         experience (stated minimum >= skip_min_years)  framework (one core framework
         the candidate hasn't used, no alternative accepted)
  FLAG   no-sponsorship (UK: ranked below every other shortlisted role)
         no-sponsorship-hedged  stretch (minimum >= flag_min_years)
         experience-soft (hedged high minimum)  framework-mixed ("Python and Go")
         intermediary (agency/talent platform posting for another employer; the employer
         named in the JD goes to real_employer)
  LABEL  FTC / FTC <n>m (fixed-term employment kept by the pull filter)

Sponsor-register status is never a flag (D4): the shortlist shows it as a column.

    python scripts/prescreen.py                 # summarise verdicts over pipeline/to_review.csv
"""
import csv
import os
import re
import sys
from dataclasses import dataclass, field

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import common  # noqa: E402
import config  # noqa: E402

csv.field_size_limit(10 ** 9)
COLS = ["prescreen", "prescreen_codes", "prescreen_evidence", "contract_label", "real_employer"]
LOG_COLS = ["action", "codes", "evidence", "label", "role", "company", "location", "url", "source"]

# Sentence boundaries: punctuation + space, newlines, bullets, and (LinkedIn text often drops
# the space) a full stop / colon glued to a capital: "architecture.Developing", "role:Strong".
# Needs a lowercase letter, digit or ')' before it, so "U.K.", "ASP.NET" and "Node.js" stay whole.
_SENT = re.compile(r"(?<=[.!?;\n•])\s+|\n+|(?:^|\s)[*•·]\s+|(?<=[a-z0-9)][.!?:])(?=[A-Z])")
_RANGE = re.compile(r"(\d{1,2}(?:\.5)?)\s*(?:-|–|—|to)\s*\d{1,2}(?=\s*\+?\s*(?:years|yrs)\b)", re.I)


def _rx(p, flags=re.I):
    return re.compile(p, flags) if p else None


def _load():
    c = config.load()
    P, sp = c["prescreen"], c["prescore"]["sponsorship"]
    fws = {name: (_rx(v.get("any_case")), _rx(v.get("exact_case"), 0))
           for name, v in P["frameworks"].items() if not name.startswith("_")}
    return {
        "P": P,
        "no": [_rx(p) for p in sp["no"]],
        "offers": [_rx(p) for p in sp["offers"]],
        "hedge": _rx(P["sponsorship_hedge"]),
        "us_text": [_rx(p) for p in P["us_only_text"]],
        "us_loc": [_rx(p) for p in P["us_location_words"]],
        "home": [_rx(p) for p in P["home_location_words"]],
        "states": re.compile(r",\s*(?:" + "|".join(P["us_state_codes"].split()) + r")\b(?!\w)(?!\s*,\s*[a-z]{2}\b)"),
        "excl": config.description_exclusions(),
        "years": [_rx(p) for p in P["years_patterns"]],
        "soft": _rx(P["years_soft"]),
        "fws": fws,
        "fw_req": _rx(P["fw_required"]),
        "fw_alt": _rx(P["fw_alternative"]),
        "fw_known": _rx(P["fw_known"]),
        "inter_cos": {c.lower() for c in P["intermediary"]["companies"]},
        "inter_pats": [re.compile(p) for p in P["intermediary"]["patterns"]],
        "inter_stop": set(P["intermediary"]["emp_stopwords"]),
    }


C = _load()


def reload():
    """Re-read config (tests flip knobs)."""
    global C
    C = _load()


@dataclass
class Verdict:
    action: str = "pass"                          # skip | flag | pass
    reasons: list = field(default_factory=list)   # [(code, evidence)]
    label: str = ""                               # FTC / FTC 12m
    real_employer: str = ""                       # employer named in an intermediary's JD
    skip_codes: list = field(default_factory=list)  # the codes that caused the skip

    @property
    def codes(self):
        """Skip-causing codes first, then flags -- so codes[0] of a skip is its reason."""
        return self.skip_codes + [c for c, _ in self.reasons if c not in self.skip_codes]


def _first(pats, text):
    for p in pats:
        m = p.search(text or "")
        if m:
            return m
    return None


def _snip(text, m, width=70):
    s, e = max(0, m.start() - 15), min(len(text), m.end() + 15)
    return re.sub(r"\s+", " ", text[s:e]).strip()[:width]


def _sentences(text):
    return [s for s in _SENT.split(text or "") if s and s.strip()]


def market(row):
    return config.market_of(row.get("location")) or "uk"      # blank/remote -> UK rules (as prescore)


# ── rules: each returns (code, evidence) or None ─────────────────────────────

def jd_sponsorship(row):
    """('no' | 'hedged' | 'offers' | 'silent', evidence)."""
    desc = row.get("description") or ""
    no, offers = _first(C["no"], desc), _first(C["offers"], desc)
    if no and not offers:
        sent = next((x for x in _sentences(desc) if no.group(0) in x), no.group(0))
        return ("hedged" if C["hedge"].search(sent) else "no"), _snip(desc, no)
    if offers and not no:
        return "offers", _snip(desc, offers)
    return "silent", ""


def rule_sponsorship(row):
    stance, ev = jd_sponsorship(row)
    if stance == "no":
        return "no-sponsorship", ev
    if stance == "hedged":
        return "no-sponsorship-hedged", ev
    return None


def rule_us_only(row):
    loc, desc = row.get("location") or "", row.get("description") or ""
    if _first(C["home"], loc):
        return None
    if _first(C["us_loc"], loc) or C["states"].search(loc):
        return "us-only", loc[:70]
    m = _first(C["us_text"], loc + "\n" + desc)
    return ("us-only", _snip(loc + "\n" + desc, m)) if m else None


def rule_clearance(row):
    desc = row.get("description") or ""
    for name in ("clearance", "nationality"):
        m = _first(C["excl"].get(name, []), desc)
        if m:
            return name, _snip(desc, m)
    return None


def min_years(desc):
    """[(years, soft, evidence)] for every stated minimum in (0, 15]. A range keeps its
    minimum; 'within the past N years' is recency, not a minimum; hedging words within
    ~60 chars make it soft."""
    out = []
    for sent in _sentences(_RANGE.sub(r"\1", desc or "")):
        for p in C["years"]:
            for m in p.finditer(sent):
                try:
                    y = float(m.group(1))
                except (TypeError, ValueError):
                    continue
                if re.search(r"\b(?:past|last|within(?: the)?)\s*$", sent[max(0, m.start(1) - 12):m.start(1)], re.I):
                    continue
                if 0 < y <= 15:
                    near = sent[max(0, m.start() - 40):m.end() + 60]
                    out.append((y, bool(C["soft"].search(near)), _snip(sent, m)))
    return out


def rule_experience(row):
    P = C["P"]
    found = min_years(row.get("description") or "")
    hard = [f for f in found if not f[1]]
    if hard:
        y, _, ev = max(hard)
        if y >= P["skip_min_years"]:
            return "experience", f"{y:g}y: {ev}"
        if y >= P["flag_min_years"]:
            return "stretch", f"{y:g}y: {ev}"
    soft = [f for f in found if f[1] and f[0] >= P["skip_min_years"]]
    if soft:
        y, _, ev = max(soft)
        return "experience-soft", f"{y:g}y (hedged): {ev}"
    return None


def _fw_hit(name, sent):
    any_case, exact = C["fws"][name]
    return (any_case.search(sent) if any_case else None) or (exact.search(sent) if exact else None)


def _listed_option(sent, m):
    """'A, B, or C#' / 'C# or Java' / 'Go/Python' / 'Rust, C or C++': one option in a list."""
    before, after = sent[max(0, m.start() - 6):m.start()], sent[m.end():m.end() + 6]
    if re.search(r"\bor\s*$|/\s*$", before) or re.match(r"\s*(?:/|or\b)", after):
        return True
    return bool(re.match(r"\s*,[^.;]{0,25}\bor\b", sent[m.end():]))


_TITLE_GO = re.compile(r"(?<![\w.])Go(?![\w-])")


def _title_framework(title):
    """A framework named in the TITLE ('Software Engineer - Golang', 'Backend Engineer (Go)')."""
    for name, (any_case, exact) in C["fws"].items():
        if (any_case and any_case.search(title)) or (name == "Go" and _TITLE_GO.search(title)) \
                or (name != "Go" and exact and exact.search(title)):
            return name
    return ""


def rule_framework(row):
    title, desc = row.get("role") or "", row.get("description") or ""
    tf = _title_framework(title)
    if tf:
        # Skip unless the JD itself accepts an alternative wherever it names the framework.
        named = [x for x in _sentences(desc) if _fw_hit(tf, x)]
        if not any(C["fw_alt"].search(x) or _listed_option(x, _fw_hit(tf, x)) for x in named):
            return "framework", f"{tf} in title: {title[:60]}"
    for sent in _sentences(desc):
        hits = [n for n in C["fws"] if _fw_hit(n, sent)]
        if len(hits) != 1:                       # none, or several listed = options
            continue
        m = _fw_hit(hits[0], sent)
        if not C["fw_req"].search(sent) or C["fw_alt"].search(sent) or _listed_option(sent, m):
            continue
        code = "framework-mixed" if C["fw_known"].search(sent) else "framework"
        return code, f"{hits[0]}: {_snip(sent, m)}"
    return None


def _same_company(emp, company):
    """True when the named 'employer' is the posting company itself (or its unit: HCG -> HCG X)."""
    if not emp or not company:
        return False
    if common.company_key(emp) == common.company_key(company):
        return True
    head = common.norm_company(emp).split()[:1]
    return bool(head) and head[0] in common.norm_company(company).split()


def intermediary(row):
    """(is_intermediary, employer named in the JD or ''). Fires on a known intermediary
    company name or on an intermediary phrase ('X is collaborating with Y to connect...',
    'on behalf of our client Y', 'partnered with Y to hire')."""
    desc = row.get("description") or ""
    known = (row.get("company") or "").strip().lower() in C["inter_cos"]
    for p in C["inter_pats"]:
        m = p.search(desc)
        if not m:
            continue
        emp = (m.groupdict().get("emp") or "").strip(" .,'")
        if emp.split(" ")[0] in C["inter_stop"]:
            emp = ""
        if emp and _same_company(emp, row.get("company") or ""):
            continue                     # the company naming itself ("on behalf of Anthropic")
        return True, emp
    return known, ""


def rule_intermediary(row):
    hit, emp = intermediary(row)
    if not hit:
        return None, ""
    return ("intermediary", f"for {emp}" if emp else "employer not named"), emp


def screen(row):
    v = Verdict(label=common.ftc_label(row))
    P = C["P"]

    def add(hit, action):
        if not hit:
            return
        v.reasons.append(hit)
        if action == "skip":
            v.action = "skip"
            v.skip_codes.append(hit[0])
        elif v.action == "pass":
            v.action = "flag"

    sp = rule_sponsorship(row)
    if sp and sp[0] == "no-sponsorship":
        key = "uk_no_sponsorship_action" if market(row) == "uk" else "other_market_no_sponsorship_action"
        add(sp, P[key])
    else:
        add(sp, "flag")
    add(rule_us_only(row), "skip")
    add(rule_clearance(row), "skip")
    ex = rule_experience(row)
    add(ex, "skip" if ex and ex[0] == "experience" else "flag")
    fw = rule_framework(row)
    add(fw, "skip" if fw and fw[0] == "framework" else "flag")
    im, v.real_employer = rule_intermediary(row)
    add(im, "flag")
    return v


def stamp(row, v):
    row["prescreen"] = v.action
    row["prescreen_codes"] = ";".join(v.codes)
    ev = dict(v.reasons)
    row["prescreen_evidence"] = " | ".join(f"{c}: {ev[c]}" for c in v.codes)
    row["contract_label"] = v.label
    row["real_employer"] = v.real_employer
    return row


def first_skip_code(codes):
    """The reason a skip is counted under: codes are stored skip-causing first."""
    return codes[0] if codes else ""


def write_log(rows, path):
    """Every skipped or flagged row with its codes and evidence."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=LOG_COLS, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            if r.get("prescreen") in ("skip", "flag"):
                w.writerow({"action": r["prescreen"], "codes": r.get("prescreen_codes", ""),
                            "evidence": r.get("prescreen_evidence", ""), "label": r.get("contract_label", ""),
                            "role": r.get("role", ""), "company": r.get("company", ""),
                            "location": r.get("location", ""), "url": r.get("url", ""),
                            "source": r.get("source", "")})


def summary(rows):
    """{'skip': {code: n}, 'flag': {code: n}, 'total': n} -- skips counted once, by first skip code."""
    out = {"skip": {}, "flag": {}, "total": len(rows)}
    for r in rows:
        codes = [c for c in (r.get("prescreen_codes") or "").split(";") if c]
        if r.get("prescreen") == "skip":
            k = first_skip_code(codes)
            out["skip"][k] = out["skip"].get(k, 0) + 1
        elif r.get("prescreen") == "flag":
            for c in codes:
                out["flag"][c] = out["flag"].get(c, 0) + 1
    return out


def format_summary(s):
    def part(d):
        return " · ".join(f"{k} {n}" for k, n in sorted(d.items(), key=lambda kv: -kv[1])) or "none"
    ns = sum(s["skip"].values())
    return f"skipped {ns} of {s['total']} ({part(s['skip'])}); flags: {part(s['flag'])}"


def main():
    with open(common.OUT_PATH, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    for r in rows:
        stamp(r, screen(r))
    print("Pre-screen over pipeline/to_review.csv:", format_summary(summary(rows)))


if __name__ == "__main__":
    main()

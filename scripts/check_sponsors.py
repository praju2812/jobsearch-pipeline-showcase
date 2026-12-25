#!/usr/bin/env python3
"""
Enrich pipeline/to_review.csv with real UK sponsor-licence status from the Home Office
Register of Licensed Sponsors — the authoritative source, far better than any JD text
or AI inference.

WHAT IT ANSWERS (honestly):
- Whether each company currently HOLDS a sponsor licence (a hard negative filter: if a
  company isn't on the register, it categorically cannot sponsor you — any "sponsorship
  available" claim for it is wrong).
- Its licence rating (A / B — a B rating signals compliance issues worth noting).
- Whether it holds a WORKER route (Skilled Worker sits here); a company listed only for
  "Temporary Worker" can't do a Skilled Worker visa.
WHAT IT DOES NOT ANSWER: future intent. The register is a point-in-time snapshot of who
CAN sponsor, not who WILL for your specific role, and companies can be added/removed.

Get the register (one click, updated most days):
  https://www.gov.uk/government/publications/register-of-licensed-sponsors-workers
  -> download the CSV, save it to the FIXED path in config/registers.yaml
     (pipeline/uk_sponsor_register.csv), then just:

    python scripts/check_sponsors.py

The path comes from config/registers.yaml via scripts/registers.py; pass --register only
to point at a different file. A missing register stops the run (never "not checked").

Company names on the register are legal entities ("MODAX.com Limited"), not the brand on
the ad ("MODAX"), so matching is fuzzy. Confident matches are marked yes; weak ones are
marked "uncertain" and the matched legal name is written out for you to eyeball. Nothing
is ever silently dropped.

Matching notes:
- "trading as" / "t/a" brands are indexed too, so "Dashly" finds
  "Pantryfoods Ltd t/a Dashly" and "PHASTAR" finds "Vivos Technology Limited
  (trading as PHASTAR)". Without that, both read as "cannot sponsor" — wrong.
- Comparison is token-level, never raw substring: "alteam" is literally a substring of
  "healteam" and "evb" of "devbox", which produced confident nonsense matches before.
- When one name maps to several distinct licensed entities (a brand with several UK companies), the result is
  "uncertain" listing all of them, not a guess at which employer was meant.
- Verdicts: "yes" | "uncertain" | "no" | "group-licensed" (employing entity not listed but a
  verified parent/holding at the same address is a licensed Skilled Worker sponsor -- see
  GROUP_LICENSED; scored at half the not-on-register penalty) | "" (no company name).
"""

import argparse
import csv
import os
import re
import sys
from collections import defaultdict
from difflib import SequenceMatcher

import common  # clean_company_name: employer codes / country tails off the ad name
import config  # shared search config (config/search.json)
import prescreen  # intermediary detection (the employer named in an agency/platform JD)
import registers  # fixed register paths + the one load_register(country) loader

TO_REVIEW = os.path.join(os.path.dirname(__file__), "..", "pipeline", "to_review.csv")
SUFFIX_NOISE = {"limited", "ltd", "plc", "llp", "llc", "inc", "uk", "group", "holdings",
                "the", "co", "company", "and", "&"}
# NB: "com" is deliberately NOT noise — it is part of brand names like Voyagr.com and
# Match.com, and stripping it collapsed "Voyagr.com" to "voyagr" (matching every
# "Voyagr X" entity and reading as uncertain). See match()'s exact-name tiebreak.
# "Pantryfoods Ltd t/a Dashly", "Vivos Technology Limited (trading as PHASTAR)" — the
# brand on the job ad is often the t/a name, not the first token of the legal name.
TRADING_AS = re.compile(r"\bt/?\s?a\b|\btrading\s+as\b|\bt/as\b")

# Known ad-name -> register legal-name aliases (brands / trading names a job ad uses that do
# not appear verbatim on the register): config/sponsor_aliases.json, loaded and normalised
# below. E.g. "TMR" -> "Thorne Mason Reid", "Cobaltix Invent" -> "Cobaltix UK PLC".
ALIASES_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "config", "sponsor_aliases.json")
# Ad brand (normalised) -> a licensed parent/holding on the register, for the case where the
# EMPLOYING entity is not itself listed but a parent/holding at the SAME registered address
# is a licensed sponsor. The register carries no address or company number, so this cannot be
# derived automatically -- add an entry ONLY after verifying the same-address group link on
# Companies House. Such a company gets the verdict "group-licensed" (scored at half the
# not-on-register penalty), never a plain "yes".
# Scarlet NB UK Ltd (Approved Body, 12 New Fetter Lane EC4A 1JP) is not listed; its holding
# Scarlet Global Holdings Ltd (same address) is A-rated Skilled Worker.
GROUP_LICENSED = {"scarlet": "Scarlet Global Holdings Ltd"}
# Below this length a name is too short to fuzzy-match safely ("EVB", "AMS", "IES").
MIN_FUZZY_LEN = 5
# Tokens too common to carry identity on their own. Sharing only one of these is not
# evidence: "Build Technologies" vs "Birla Technologies" overlap solely on "technologies".
GENERIC = {"technologies", "technology", "solutions", "services", "systems", "consulting",
           "consultancy", "digital", "media", "capital", "partners", "associates",
           "recruitment", "international", "global", "labs", "software", "engineering",
           "management", "ventures", "studio", "studios", "bank", "insurance", "data",
           "health", "care", "energy", "finance", "financial", "trading", "resources"}


def distinctive(tokens):
    """Tokens long enough and specific enough to identify an organisation."""
    return {t for t in tokens if len(t) >= 4 and t not in GENERIC}


def norm(name):
    name = re.sub(r"[^a-z0-9 ]", " ", (name or "").lower())
    toks = [t for t in name.split() if t and t not in SUFFIX_NOISE]
    return " ".join(toks)


def aliases(legal):
    """Every normalized name an org may appear under on a job ad: its legal name plus
    any 'trading as' / 't/a' brand. Without this, "Dashly" never matches
    "Pantryfoods Ltd t/a Dashly" and reads as 'cannot sponsor', which is flatly wrong."""
    out = []
    for part in TRADING_AS.split((legal or "").lower()):
        k = norm(part)
        if k and k not in out:
            out.append(k)
    return out


def find_col(header, *needles):
    for i, h in enumerate(header):
        hl = h.lower()
        if any(n in hl for n in needles):
            return i
    return None


_NON_UK_ISO = {(m.get("iso") or "").lower() for k, m in config.load()["locations"].items()
               if k != "uk" and isinstance(m, dict) and m.get("iso")}


def looks_uk(loc, uk_hints, non_uk):
    """Should the UK register apply to this location? Northern Ireland is UK, so it is
    removed before the non-UK hints are checked ('ireland' would otherwise match it)."""
    loc = (loc or "").lower().replace("northern ireland", "uk")
    if loc.strip() in _NON_UK_ISO:        # a bare country code ('IE', 'DE'), e.g. from freehire
        return False
    if any(h in loc for h in non_uk):
        return False
    if any(h in loc for h in uk_hints):
        return True
    return True  # default to UK check when location is blank/ambiguous


def parse_uk_register(path):
    """Return (by_legal, alias_map):
      by_legal  {legal_name: {"legal","rating","worker"}} — one entry per organisation,
                merging its multiple route rows.
      alias_map {normalized_alias: {legal_name, ...}} — a SET because distinct orgs can
                share an alias ("amazon" hits several). match() flags those as uncertain
                rather than silently picking one."""
    by_legal, alias_map = {}, defaultdict(set)
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.reader(f)
        header = next(reader)
        c_name = find_col(header, "organisation", "name")
        c_rate = find_col(header, "rating", "type")
        c_route = find_col(header, "route")
        if c_name is None:
            sys.exit(f"Couldn't find an organisation-name column in {path}. Headers: {header}")
        for row in reader:
            if len(row) <= c_name or not row[c_name].strip():
                continue
            legal = row[c_name].strip()
            keys = aliases(legal)
            if not keys:
                continue
            def cell(i):
                return row[i].strip().lower() if i is not None and i < len(row) else ""

            type_rating, route = cell(c_rate), cell(c_route)
            # Ratings seen in the live register: "Worker (A rating)", "Worker (B rating)",
            # "Worker (A (Premium))", "Worker (A (SME+))", "Worker (UK Expansion Worker:
            # Provisional )". Check A before B; provisional/unknown stays blank.
            if "a rating" in type_rating or "a (" in type_rating:
                rating = "A"
            elif "b rating" in type_rating:
                rating = "B"
            else:
                rating = ""
            # Skilled Worker eligibility, precisely. Do NOT substring-search for "worker":
            # Temporary Worker routes are NAMED "Creative Worker", "Charity Worker",
            # "Religious Worker", "Seasonal Worker", so that would match all of them.
            # The Route column names the route outright, and "Type & Rating" distinguishes
            # the "Worker" family from "Temporary Worker". Prefer Route; fall back to type.
            if route:
                worker = route == "skilled worker"
            else:
                worker = type_rating.startswith("worker")
            prev = by_legal.get(legal)
            if prev:  # merge multiple route rows for the same org
                prev["worker"] = prev["worker"] or worker
                if prev["rating"] == "" and rating:
                    prev["rating"] = rating
            else:
                by_legal[legal] = {"legal": legal, "rating": rating, "worker": worker}
            for k in keys:
                alias_map[k].add(legal)
    return by_legal, alias_map


def build_buckets(alias_map):
    """Index aliases by the 4-char prefix of EVERY token, not just the first. Bucketing
    on the first token alone means "dashly" and "pantryfoods t a dashly" land in
    different buckets and are never even compared."""
    buckets = defaultdict(set)
    for alias in alias_map:
        for tok in alias.split():
            buckets[tok[:4]].add(alias)
    return buckets


def _verdict(legals, by_legal, confidence):
    """Collapse one or more matched legal entities into a single answer. worker=yes if
    ANY matched entity holds the Skilled Worker route; rating prefers a real A/B."""
    ents = [by_legal[l] for l in sorted(legals)]
    worker = any(e["worker"] for e in ents)
    rating = next((e["rating"] for e in ents if e["rating"]), "")
    shown = "; ".join(e["legal"] for e in ents[:3])
    if len(ents) > 3:
        shown += f" (+{len(ents) - 3} more)"
    return (confidence, rating, "yes" if worker else "no", shown)


def load_company_aliases(path=None):
    """{normalised ad brand: normalised register name} from config/sponsor_aliases.json."""
    import json
    with open(path or ALIASES_PATH, encoding="utf-8") as f:
        raw = json.load(f).get("aliases", {})
    return {norm(k): norm(v) for k, v in raw.items() if not k.startswith("_")}


_NEAR_STOP = {"com", "for", "the", "and", "of"}


def _near_tokens(tokens):
    """Identity-carrying tokens for near matching: like distinctive(), but 3-letter words
    count ('Just DINE') and connective words don't."""
    return {t for t in tokens if len(t) >= 3 and t not in GENERIC and t not in _NEAR_STOP}


def near_matches(company, by_legal, buckets, alias_map, limit=3):
    """Register entities that are probably the legal name behind a brand that matched 'no'
    ('Cobaltix Engineering' -> 'Cobaltix UK PLC', 'Just Dine Takeaway' -> 'Just Dine Holding
    Limited'): they contain the brand's first identity word, and either share at least two
    identity words with it while adding at most one of their own, or are a shorter form of it
    ('Cobaltix' inside 'Cobaltix Invent UK', 'Dashly' inside 'Dashly Hop'). Candidates for
    config/sponsor_aliases.json, shown for a human to confirm -- never a verdict."""
    order = [t for t in norm(company).split() if t in _near_tokens([t])]
    q = set(order)
    if not q:
        return []
    head = order[0]                       # the brand's first identity word must be shared
    pool = set()
    for t in q:
        pool |= buckets.get(t[:4], set())
    scored, shorter = [], []
    for cand in pool:
        c = _near_tokens(cand.split())
        if head not in c:
            continue
        shared, extra = len(q & c), len(c - q)
        key = (-shared, extra, -SequenceMatcher(None, " ".join(sorted(q)), cand).ratio(), cand)
        if shared >= 2 and extra <= 1:
            scored.append(key)
        elif set(cand.split()) <= set(norm(company).split()):   # whole register name inside the brand
            shorter.append(key)
    # A shorter form counts only when unambiguous: 'Cobaltix' is one entity, while a
    # common head word ('Vantage', 'Just') is shared by many unrelated companies.
    if len({k[-1] for k in shorter}) <= 2:
        scored += shorter
    out = []
    for *_, cand in sorted(scored):
        for legal in sorted(alias_map[cand]):
            if legal not in out:
                out.append(legal)
    return out[:limit]


COMPANY_ALIASES = load_company_aliases()


def match(company, by_legal, buckets, alias_map):
    raw = norm(company)
    key = COMPANY_ALIASES.get(raw, raw)   # brand -> register legal name (config/sponsor_aliases.json)
    if not key:
        return ("", "", "", "")
    if key != raw:
        conf, rating, worker, shown = match(key, by_legal, buckets, alias_map)
        return (conf, rating, worker, f"{shown} [via config/sponsor_aliases.json]" if shown else shown)
    parent = GROUP_LICENSED.get(key)      # employing entity not listed, but a group entity is
    if parent:
        pconf, prating, pworker, pshown = match(parent, by_legal, buckets, alias_map)
        if pconf == "yes" and pworker == "yes":
            return ("group-licensed", prating, pworker,
                    f"{pshown} (group sponsor at same address; employing entity not separately on register)")
    qtoks = set(key.split())

    candidates = set()
    for tok in qtoks:
        candidates |= buckets.get(tok[:4], set())

    # Token-level containment only. The old code also did raw substring tests, which is
    # why "alteam" matched "healteam" and "evb" matched "devbox" — both ARE substrings.
    exact = set(alias_map.get(key, set()))    # ad name == a legal name or t/a brand
    hits = set(exact)
    for cand in candidates:
        ctoks = set(cand.split())
        # Forward containment only: "funding circle" -> "funding circle ltd" is the ad
        # naming a brand whose legal entity adds suffixes. The reverse ("circle" being a
        # subset of "funding circle") is almost always a DIFFERENT company, and pulled in
        # CIRCLE UK GROUP LTD and SNAP PRINTS LTD as spurious co-matches.
        if qtoks <= ctoks and distinctive(qtoks & ctoks):
            hits |= alias_map[cand]
    if exact:
        # Exact full-name / brand match. The register holds ONLY recognised sponsors, so an
        # exact name match means the named company is recognised: the verdict is "yes". A
        # token-subset collapse (e.g. "Voyagr.com" -> several "Voyagr X" entities) is what
        # used to read "uncertain"; the exact-name match settles it. Weaker containment
        # co-hits are still listed for transparency but do not downgrade the verdict.
        return _verdict(hits, by_legal, "yes")
    if hits:
        # Containment-only matches: the ad name is a subset of a longer legal name. One
        # entity => confident; several => uncertain, listed rather than guessed.
        return _verdict(hits, by_legal, "yes" if len(hits) == 1 else "uncertain")

    if len(key) < MIN_FUZZY_LEN:              # too short to fuzzy-match safely
        return ("no", "", "", "")
    best, best_score = None, 0.0
    for cand in candidates:
        # A fuzzy match must agree on something distinctive, not just a generic token.
        if not distinctive(qtoks & set(cand.split())) and len(qtoks) > 1:
            continue
        s = SequenceMatcher(None, key, cand).ratio()
        if s > best_score:
            best, best_score = cand, s
    # Tightened from 0.9/0.8: at 0.8, "experis" matched "experian" (ratio 0.80) and
    # "amazon com" matched "amazonico" — different companies entirely.
    if best and best_score >= 0.93:
        return _verdict(alias_map[best], by_legal, "yes")
    if best and best_score >= 0.87:
        return _verdict(alias_map[best], by_legal, "uncertain")
    return ("no", "", "", "")


def sponsor_target(row):
    """(is_intermediary, employer to check). An agency/platform post that names the employer
    in its JD is checked under that employer; one that names nobody returns (True, '') and
    is marked uncertain, since the intermediary's own licence says nothing about the job."""
    return prescreen.intermediary(row)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--register", help="override the configured register path "
                    "(default: the UK path in config/registers.yaml)")
    ap.add_argument("--csv", default=TO_REVIEW, help="the roles CSV to enrich")
    args = ap.parse_args()

    if not os.path.exists(args.csv):
        sys.exit(f"Roles file not found: {args.csv} (run a pull first).")

    print("Loading register...")
    # registers.load_register raises (and stops the run) if the file is missing, naming the
    # expected path — never a silent "not checked".
    try:
        by_legal, alias_map = registers.load_register("uk", args.register)
    except registers.RegisterError as e:
        sys.exit(str(e))
    buckets = build_buckets(alias_map)
    print(f"{len(by_legal):,} licensed organisations loaded "
          f"({len(alias_map):,} searchable names incl. 'trading as' brands).")

    with open(args.csv, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        rows = list(reader)
        fields = list(reader.fieldnames or [])

    for col in ("sponsor_licensed", "sponsor_rating", "sponsor_worker_route", "sponsor_match", "sponsor_near"):
        if col not in fields:
            fields.append(col)

    cache, counts = {}, defaultdict(int)
    # UK vs non-UK location hints come from config/search.json (locations.*.keywords).
    UK_HINTS, NON_UK = config.sponsor_check_hints()

    for r in rows:
        # The register is UK-only, so it's meaningless for non-UK roles. Mark those n/a.
        if not looks_uk(r.get("location", ""), UK_HINTS, NON_UK):
            if (r.get("sponsor_licensed") or "").endswith("(IND)"):   # keep NL IND result
                counts["n/a"] += 1
                continue
            r["sponsor_licensed"] = "n/a (non-UK)"
            r["sponsor_rating"] = ""
            r["sponsor_worker_route"] = ""
            r["sponsor_match"] = ""
            r["sponsor_near"] = ""
            counts["n/a"] += 1
            continue
        company = r.get("company", "")
        is_inter, real = sponsor_target(r)
        if is_inter and not real:
            # Posted by an intermediary that doesn't name the employer: the intermediary's own
            # register entry says nothing about who would employ you.
            r["sponsor_licensed"], r["sponsor_rating"], r["sponsor_worker_route"] = "uncertain", "", ""
            r["sponsor_match"] = f"intermediary post ({company}); employer not named in the JD"
            r["sponsor_near"] = ""
            counts["uncertain"] += 1
            continue
        if is_inter:
            company = real                      # check the employer named in the JD
        if company not in cache:
            cache[company] = match(common.clean_company_name(company), by_legal, buckets, alias_map)
        lic, rating, worker, legal = cache[company]
        if is_inter:
            legal = f"employer per JD: {real} (posted by {r.get('company', '')})" + (f" -> {legal}" if legal else "")
        r["sponsor_licensed"] = lic
        r["sponsor_rating"] = rating
        r["sponsor_worker_route"] = worker
        r["sponsor_match"] = legal
        if lic == "no":
            nk = ("near", company)
            if nk not in cache:
                cache[nk] = "; ".join(near_matches(common.clean_company_name(company), by_legal,
                                                   buckets, alias_map))
            r["sponsor_near"] = cache[nk]
        else:
            r["sponsor_near"] = ""
        counts[lic or "blank"] += 1

    with open(args.csv, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)

    print(f"\nEnriched {len(rows)} rows in {os.path.normpath(args.csv)}")
    print(f"  licensed sponsor: {counts.get('yes',0)}   "
          f"uncertain (eyeball these): {counts.get('uncertain',0)}   "
          f"not on register: {counts.get('no',0)}   "
          f"n/a non-UK: {counts.get('n/a',0)}")
    print("Note: 'not on register' = cannot sponsor you at all. 'yes' = can, not will.")
    print("Verify 'uncertain' matches against sponsor_match before trusting them.")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""
Loader for config/search.json, the single source of truth for search titles,
locations (with on/off toggles), exclusions and keywords. Every pull script and the
sponsor check read their lists from here. See config/README.md.
"""

import json
import os
import re
import urllib.parse
from functools import lru_cache

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.environ.get("JOBSEARCH_CONFIG",
                             os.path.join(HERE, "..", "config", "search.json"))


@lru_cache(maxsize=1)
def load():
    with open(CONFIG_PATH, encoding="utf-8") as f:
        return json.load(f)


def _items(d):
    """dict items without the '_doc' entries."""
    return [(k, v) for k, v in d.items() if not k.startswith("_")]


# ── locations ────────────────────────────────────────────────────────────────
def markets(enabled_only=True):
    """[(key, cfg)] in priority order (UK first)."""
    return [(k, v) for k, v in _items(load()["locations"])
            if v.get("enabled") or not enabled_only]


def market_of(location):
    """Market key whose keywords appear in the location text (enabled or not), else ''.
    The longest matching keyword wins, so 'Northern Ireland, UK' is UK (not Ireland)
    and 'Dublin, Ireland' is Ireland."""
    loc = (location or "").lower()
    best, best_len = "", 0
    for key, cfg in markets(enabled_only=False):
        for kw in cfg.get("keywords", []):
            if kw in loc and len(kw) > best_len:
                best, best_len = key, len(kw)
    return best


_REMOTE_ONLY = re.compile(r"^(remote|anywhere|hybrid|flexible|home[\s-]?based|wfh|uk|u\.k\.|"
                          r"united kingdom|gb|great britain|england|scotland|wales)[\s,./-]*$", re.I)

_ISO_MARKET = {"gb": "uk", "uk": "uk", "ie": "ireland", "irl": "ireland", "nl": "netherlands",
               "nld": "netherlands", "de": "germany", "deu": "germany", "lu": "luxembourg",
               "lux": "luxembourg"}
_NAME_MARKET = {"united kingdom": "uk", "great britain": "uk", "england": "uk", "scotland": "uk",
                "wales": "uk", "northern ireland": "uk", "u.k": "uk",
                "ireland": "ireland", "republic of ireland": "ireland",
                "netherlands": "netherlands", "the netherlands": "netherlands",
                "nederland": "netherlands", "holland": "netherlands",
                "germany": "germany", "deutschland": "germany",
                "luxembourg": "luxembourg", "luxemburg": "luxembourg"}
# Foreign countries we recognise but don't target: a location/source that names one is
# out of scope -> 'unknown', never coerced to UK.
_FOREIGN = {"united states", "usa", "us", "u.s", "u.s.a", "america", "canada", "ontario",
            "france", "spain", "italy", "switzerland", "sweden", "norway", "denmark",
            "finland", "poland", "portugal", "austria", "belgium", "czechia", "romania",
            "india", "china", "japan", "singapore", "australia", "new zealand", "uae",
            "united arab emirates", "israel", "turkey", "brazil", "mexico", "south africa"}


def country_to_market(c):
    """Map a country ISO/name to a configured market key, 'unknown' for a recognised foreign
    country, or '' when the token is not a country at all (let the keyword fallback decide)."""
    c = (c or "").strip().lower().rstrip(".")
    if not c:
        return ""
    if c in _ISO_MARKET:
        return _ISO_MARKET[c]
    if c in _NAME_MARKET:
        return _NAME_MARKET[c]
    if c in _FOREIGN:
        return "unknown"
    return ""


def market_label(x):
    """Market key for a row (dict) or a location string. Resolution order:
    (a) the row's own `src_country` (set by the pull from the source's country data —
        Adzuna endpoint, freehire ISO, Apify country) decides first;
    (b) an explicit country named in the location text ('Stuttgart, Germany' -> germany,
        'London, Ontario' -> unknown);
    (c) the city keyword list (market_of, incl. the expanded UK towns);
    (d) a blank or bare remote/UK tag -> 'uk' (home market, Graduate Route);
    (e) otherwise 'unknown' — never silently UK. Callers keep 'unknown' rows and flag them
        'location unverified' rather than dropping them."""
    row = x if isinstance(x, dict) else None
    loc = ((row.get("location") if row else x) or "")
    if row:
        m = country_to_market(row.get("src_country"))
        if m:
            return m
    parts = [p.strip() for p in loc.split(",") if p.strip()]
    if len(parts) >= 2:
        m = country_to_market(parts[-1])
        if m:
            return m
    m = market_of(loc)
    if m:
        return m
    s = loc.strip()
    if not s or _REMOTE_ONLY.match(s):
        return "uk"
    return "unknown"


# ── search titles ────────────────────────────────────────────────────────────
def search_titles(kind):
    """'full' or 'core' query strings, in config order."""
    return [t["q"] for t in load()["search_titles"][kind]]


def search_titles_for_family(kind, family):
    return [t["q"] for t in load()["search_titles"][kind] if t.get("family") == family]


def adzuna_scopes():
    """{scope: [(title, where, country)]} built from enabled markets. Each triple is one
    API call. london/uk/swe are UK-only; intl = every enabled non-UK market Adzuna indexes."""
    full, core = search_titles("full"), search_titles("core")
    backup = search_titles_for_family("full", "BACKUP")
    uk = dict(markets()).get("uk")
    scopes = {"london": [], "uk": [], "swe": [], "intl": []}
    if uk and uk.get("adzuna_country"):
        cc = uk["adzuna_country"]
        cities = uk.get("adzuna_cities", [])
        first, rest = (cities[0], cities[1:]) if cities else ("", [])
        nationwide = [""] if uk.get("adzuna_nationwide") else []
        scopes["london"] = [(t, first, cc) for t in full]
        scopes["uk"] = (scopes["london"] + [(t, c, cc) for c in rest for t in core]
                        + [(t, w, cc) for w in nationwide for t in core])
        scopes["swe"] = ([(t, first, cc) for t in backup] + [(t, c, cc) for c in rest for t in backup]
                         + [(t, w, cc) for w in nationwide for t in backup])
    for key, cfg in markets():
        if key == "uk" or not cfg.get("adzuna_country"):
            continue
        cc = cfg["adzuna_country"]
        scopes["intl"] += [(t, c, cc) for c in cfg.get("adzuna_cities", []) for t in core]
        if cfg.get("adzuna_nationwide"):
            scopes["intl"] += [(t, "", cc) for t in core]
    scopes["all"] = scopes["uk"] + scopes["intl"]
    return scopes


# ── per-source lists ─────────────────────────────────────────────────────────
def ats_title_keywords():
    return [k.lower() for k in load()["ats"]["title_keywords"]]


def ats_location_keywords():
    kws = []
    for _, cfg in markets():
        kws += cfg.get("keywords", [])
    kws += load()["extra_location_keywords"]["accept"]
    return list(dict.fromkeys(k.lower() for k in kws))


def freehire_queries():
    return [q["q"] for q in load()["freehire"]["queries"]]


def freehire_countries():
    return [cfg["iso"] for _, cfg in markets() if cfg.get("iso")]


def sponsor_check_hints():
    """(uk_hints, non_uk_hints) for check_sponsors.py: UK keywords vs every other
    market's keywords (enabled or not) plus the configured extras."""
    allm = dict(markets(enabled_only=False))
    uk = tuple(allm.get("uk", {}).get("keywords", []))
    non = []
    for key, cfg in allm.items():
        if key != "uk":
            non += cfg.get("keywords", [])
    non += load()["extra_location_keywords"]["non_uk_for_sponsor_check"]
    return uk, tuple(dict.fromkeys(non))


# ── filters / labels (compiled) ──────────────────────────────────────────────
def _word_regex(term):
    """Whole-word / whole-phrase, case-insensitive: no letter or digit on either side."""
    return re.compile(r"(?<![A-Za-z0-9])" + re.escape(term) + r"(?![A-Za-z0-9])", re.I)


@lru_cache(maxsize=1)
def title_exclusions():
    """[(term, regex, [exception regexes])]: a term is skipped when the title also
    contains one of its exceptions (e.g. 'Internship' + 'Full-Time')."""
    te = load()["title_exclusions"]
    exc = {k: v for k, v in te.get("exceptions", {}).items() if not k.startswith("_")}
    return [(t, _word_regex(t), [_word_regex(e) for e in exc.get(t, [])]) for t in te["terms"]]


@lru_cache(maxsize=1)
def language_detection():
    """(min_words, min_english_ratio, min_hits, {lang: [stopword regex]}, {name: script regex},
    min_script_ratio) for common.detect_language()."""
    d = load()["language_rule"]["detection"]
    sw = {lang: [_word_regex(w) for w in words] for lang, words in d["stopwords"].items()}
    scripts = {name: re.compile(rx) for name, rx in d.get("scripts", {}).items()}
    return (int(d.get("min_words", 60)), float(d.get("min_english_ratio", 0.05)),
            int(d["min_hits"]), sw, scripts, float(d.get("min_script_ratio", 0.3)))


@lru_cache(maxsize=1)
def company_suffixes():
    """Legal-suffix token tuples stripped from the END of a normalised company name."""
    return sorted((tuple(s.split()) for s in load().get("dedupe", {}).get("company_suffixes", [])),
                  key=len, reverse=True)


@lru_cache(maxsize=1)
def description_exclusions():
    return {name: [re.compile(p, re.I) for p in pats]
            for name, pats in _items(load()["description_exclusions"])}


@lru_cache(maxsize=1)
def role_families():
    out = []
    for fam, cfg in _items(load()["role_families"]):
        out.append((fam, [re.compile(p, re.I) for p in cfg["title_patterns"]],
                    bool(cfg.get("requires_junior_marker"))))
    return out


@lru_cache(maxsize=1)
def force_other():
    """Title regexes that make a row OTHER whatever its family patterns say (quant/trading)."""
    return [re.compile(p, re.I) for p in load()["role_families"].get("_force_other", [])]


@lru_cache(maxsize=1)
def junior_markers():
    jm = load()["junior_markers"]
    return [_word_regex(t) for t in jm["title"]], [e.lower() for e in jm["exp_level"]]


@lru_cache(maxsize=1)
def language_rule():
    lr = load()["language_rule"]
    langs = {name: [re.compile(p, re.I) for p in cfg["required"]]
             for name, cfg in lr["languages"].items()}
    names = {name: [n.lower() for n in cfg["names"]] for name, cfg in lr["languages"].items()}
    return langs, names, [m.lower() for m in lr["plus_markers"]]


@lru_cache(maxsize=1)
def grad_scheme_rules():
    """(title marker regexes, start-date regexes, season->month map)."""
    g = load()["grad_schemes"]
    return ([_word_regex(m) for m in g["title_markers"]],
            [re.compile(p, re.I) for p in g["start_patterns"]], g["season_month"])


# ── tracker status vocabulary ──────────────────────────────────────────────────
# The ONLY statuses pipeline/tracker.csv may use, matched case-sensitively and exactly.
# Guarded by tests/test_tracker_status.py so a typo or casing drift ('applied',
# 'Online Interview pending') fails CI instead of silently splitting the counts.
TRACKER_STATUSES = (
    "Applied",
    "Rejected",
    "Interview",
    "ready, not submitted",
    "Considered",
    "waiting for referral",
    "Ready - verify resubmit",
    "skipped",
    "inactive",
    "awaiting contact reply",
)


def valid_status(s):
    """True iff s is an allowed tracker status (exact, case-sensitive)."""
    return s in TRACKER_STATUSES


@lru_cache(maxsize=1)
def shortlist():
    """Daily-shortlist windows (config/search.json -> shortlist). See scripts/shortlist.py."""
    return load()["shortlist"]

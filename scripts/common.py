#!/usr/bin/env python3
"""
Shared merge / dedup logic for every pull script (adzuna, ats, freehire, apify).

One copy of: the staged-file schema, row identities, the "keep the richer copy" rule,
tracker exclusion, and the merge-and-write step. Pull scripts build their own rows and
hand them to merge_into_review(); nothing here touches the network.

Behaviour notes:
- Dedup: a row is a duplicate if ANY identity was already seen: url, id, or
  role+company+first-location-token. When duplicates collide the richer copy
  (more enrichment fields, then longer description) wins.
- Column preservation: to_review.csv may carry columns a pull script doesn't own
  (sponsor_* from check_sponsors.py, and anything added later). Those columns are kept
  for existing rows (also when a richer copy replaces the row) and left blank for new rows.
- Tracker exclusion: any role in tracker.csv whose status is non-empty and not
  "to review" (case-insensitive, trimmed) is dropped from staging.
- Post-pull step (all sources): every freshly pulled row is annotated (posted_date,
  date_unknown, role_family, language_note) and then filtered (title exclusions as whole
  words, SC/DV clearance, UK/EU nationality, NL/DE/LU language requirements). Each rule's
  drop count and up to 5 sample titles are printed. Existing staged rows are annotated
  but never filtered. All lists come from config/search.json via scripts/config.py.
"""

import csv
import json
import os
import re
from datetime import datetime, timedelta, timezone

import config

HERE = os.path.dirname(os.path.abspath(__file__))
OUT_PATH = os.path.join(HERE, "..", "pipeline", "to_review.csv")
TRACKER_PATH = os.path.join(HERE, "..", "pipeline", "tracker.csv")
ALIASES_PATH = os.path.join(HERE, "..", "config", "tracker_aliases.json")

# Columns the pull scripts own (write). Anything else in to_review.csv is carried forward.
FIELDS = ["id", "query", "role", "company", "location", "salary", "created", "url",
          "description", "exp_level", "sponsorship", "key_skills", "src_country",
          # computed by annotate() for every row (see below)
          "posted_date", "date_unknown", "role_family", "language_note", "snippet_only",
          "source", "is_grad_scheme", "start_date",
          # UTC time this row was ingested; relative 'created' texts are resolved against it
          "pulled_at",
          # set by merge_into_review(): loose grad-scheme match against tracker.csv
          "possible_already_applied"]

# Tracker statuses that do NOT mean "already actioned".
TRACKER_KEEP_STATUSES = {"", "to review"}

_LOC_LEAD = re.compile(r"^(greater|central|city of)\s+")
# Trailing words that name a SITE, not a city, so 'London Office' / 'Amsterdam Campus' /
# 'London Area' all reduce to the city. 'city' is deliberately absent (New York City).
_LOC_GENERIC = {"area", "region", "office", "offices", "campus", "hq", "headquarters",
                "site", "hub", "centre", "center",
                # work-mode qualifiers appended to a city ('London Hybrid', 'London Remote')
                "hybrid", "remote", "onsite", "on-site", "wfh"}
# A bracketed work-mode qualifier: 'London (Hybrid)' / 'Berlin [remote]' -> drop the bracket.
_LOC_WORKMODE = re.compile(r"\s*[\(\[]\s*(?:hybrid|remote|on[-\s]?site|in[-\s]?office|wfh|flexible)\s*[\)\]]", re.I)


def norm_loc(loc):
    """Canonical city token of a location, lowercased, so the same posting arriving from two
    sources matches: it drops the region/country after the first comma ('London, UK' ->
    'london'), a leading 'Greater/Central/City of', and trailing site words ('London Office',
    'Amsterdam Campus', 'London Area' -> 'london'/'amsterdam'), while keeping genuinely
    different cities (London vs Belfast) distinct. Work-mode qualifiers are stripped too, so
    'London (hybrid)', 'London, Hybrid' and 'London Hybrid' all reduce to 'london', while a
    bare 'Remote' (the whole location, not a qualifier) is preserved."""
    s = _LOC_WORKMODE.sub("", (loc or ""))          # 'London (Hybrid)' -> 'London'
    first = s.split(",")[0].strip().lower()           # drop region/country AND 'London, Hybrid'
    first = _LOC_LEAD.sub("", first).strip()
    words = first.split()
    while len(words) > 1 and words[-1] in _LOC_GENERIC:
        words.pop()
    return " ".join(words)


# ── ATS job-id canonicalisation ────────────────────────────────────────────────
# The same posting is linked under different URLs across sources (tracking params, host
# variants, apply vs view paths). For the ATS providers whose URL carries a stable job id,
# reduce the URL to (provider, [org], id) so those copies dedupe regardless of the rest of
# the URL. Unknown hosts (e.g. jobs.voyagr.com) return None and fall back to role+company+
# city matching.
_ASHBY = re.compile(r"ashbyhq\.com/[^/]+/([0-9a-f]{8}-[0-9a-f-]{20,})", re.I)
_GREENHOUSE = re.compile(r"greenhouse\.io/([^/?#]+)/jobs/(\d+)", re.I)
_ICIMS = re.compile(r"([a-z0-9-]+)\.icims\.com/jobs/(\d+)", re.I)
_WD_TENANT = re.compile(r"https?://([a-z0-9-]+)\.[a-z0-9.-]*myworkdayjobs\.com", re.I)
_WD_REQ = re.compile(r"_(R-?\d{3,})\b", re.I)


def job_id_key(url):
    """(provider, ...id) identity for a URL whose ATS job id is known, else None.
    Ashby ids are globally unique (UUID); Greenhouse/iCIMS/Workday ids are per board/tenant,
    so the org/tenant is part of the key to avoid cross-company collisions."""
    u = url or ""
    m = _ASHBY.search(u)
    if m:
        return ("job", "ashby", m.group(1).lower())
    m = _GREENHOUSE.search(u)
    if m:
        return ("job", "greenhouse", m.group(1).lower(), m.group(2))
    m = _ICIMS.search(u)
    if m:
        return ("job", "icims", m.group(1).lower(), m.group(2))
    t = _WD_TENANT.search(u)
    r = _WD_REQ.search(u)
    if t and r:
        return ("job", "workday", t.group(1).lower(), r.group(1).upper())
    return None


_WORD = re.compile(r"[^\w]")
_TAIL_STOP = {"of", "the", "in"}


def clean_company_name(name):
    """Company name with entity noise removed, case and punctuation kept for display/matching:
    a leading employer code of 2+ digits ('417 Brightwave Ireland Limited', Workday) and a
    country prefix after it ('7215 Ireland - Genvia ...'), then trailing country words and
    single-word legal suffixes ('Ireland Limited', 'UK Ltd', '(Ireland) Limited', 'UK & Ireland').
    Config: dedupe.country_tails, dedupe.company_suffixes. Never empties a name."""
    toks = (name or "").split()
    tails = [tuple(t.split()) for t in config.load().get("dedupe", {}).get("country_tails", [])]
    legal = {s[0] for s in config.company_suffixes() if len(s) == 1}
    low = lambda t: _WORD.sub("", t.lower())
    if len(toks) > 1 and toks[0].isdigit() and len(toks[0]) >= 2:
        toks = toks[1:]
        if len(toks) > 2 and toks[1] in ("-", "–") and any((low(toks[0]),) == t for t in tails):
            toks = toks[2:]
    # Trailing country words, with any single-word legal suffixes right after them
    # ('Ireland Limited', '(UK) Ltd.', 'UK & Ireland'). A legal suffix with no country before it
    # is left alone ('KESTREL AG', 'Fennick Corporation'): norm_company strips those for dedupe,
    # and the sponsor matcher deliberately keeps them.
    while len(toks) > 1:
        words = [low(t) for t in toks]
        k = len(words)
        while k > 1 and (words[k - 1] in legal or words[k - 1] == ""):
            k -= 1                                              # skip 'Limited', 'Ltd.', '&', '-'
        hit = next((len(t) for t in sorted(tails, key=len, reverse=True)
                    if k > len(t) and tuple(words[k - len(t):k]) == t
                    and words[k - len(t) - 1] not in _TAIL_STOP), 0)
        if not hit:
            break
        toks = toks[:k - hit]
    while len(toks) > 1 and _WORD.sub("", toks[-1]) == "":     # dangling '&' / '-'
        toks = toks[:-1]
    return " ".join(toks)


def norm_company(name):
    """Company name for duplicate matching: lowercase, punctuation removed, trailing legal
    suffixes stripped (config dedupe.company_suffixes), so 'Snap' == 'Blip Inc.' and
    'Voyagr.com B.V.' == 'Voyagr.com'. Employer codes and country tails go first
    (clean_company_name), so '417 Brightwave Ireland Limited' == 'Brightwave'."""
    toks = re.sub(r"[^\w\s]", " ", clean_company_name(name).lower()).split()
    sufs = config.company_suffixes()
    changed = True
    while changed and toks:
        changed = False
        for s in sufs:
            if len(toks) > len(s) and tuple(toks[-len(s):]) == s:
                toks = toks[:-len(s)]
                changed = True
                break
    return " ".join(toks)


def company_key(name):
    """norm_company with spaces removed and glued legal suffixes stripped, so
    'Cambridgeconsultantslimited' == 'Cambridgeconsultants' == 'Cambridge Fieldworks'."""
    key = norm_company(name).replace(" ", "")
    for s in config.load().get("dedupe", {}).get("glued_suffixes", []):
        if key.endswith(s) and len(key) - len(s) >= 4:
            key = key[:-len(s)]
            break
    return key


_START_PHRASE = re.compile(r"\b20\d\d\s*(?:start|intake|entry|cohort)s?\b|\b20\d\d\b", re.I)
_TRAIL_PAREN = re.compile(r"\s*\([^()]*\)\s*$")


def role_key(role):
    """Title for duplicate matching: start-year phrasing ('(2027 start)', '- 2027 start',
    '2027') and trailing parentheses ignored, punctuation folded to spaces."""
    t = (role or "").lower()
    prev = None
    while prev != t:                              # '(London) (2027 start)' -> ''
        prev, t = t, _TRAIL_PAREN.sub("", t)
    t = _START_PHRASE.sub(" ", t)
    t = re.sub(r"\(\s*\)", " ", t)
    t = re.sub(r"[^\w+#]+", " ", t)
    return " ".join(t.split())


def _country_only(row):
    """Market key when the location names only a country ('United Kingdom', 'GB'), else ''."""
    return config.load().get("dedupe", {}).get("country_only_locations", {}).get(
        norm_loc(row.get("location")), "")


def match_keys(row):
    """(lookup, register) identity keys for duplicate matching. url/id catch reposts within
    a source; role+company+location catches the same role from two sources. A country-only
    location ('United Kingdom') also matches the same role+company in a city of that market,
    but two different cities never match each other (London vs Belfast stay separate)."""
    base = []
    for k in ("url", "id"):
        v = (row.get(k) or "").strip()
        if v:
            base.append((k, v))
    jk = job_id_key(row.get("url"))
    if jk:
        base.append(jk)                 # same ATS job id under different URLs -> one posting
    role, company = role_key(row.get("role")), company_key(row.get("company"))
    if not (role and company):
        return base, base
    base.append(("rcl", role, company, norm_loc(row.get("location"))))
    country = _country_only(row)
    market = country or config.market_of(row.get("location"))
    if not market:
        return base, base
    anywhere, country_row = ("any", role, company, market), ("cty", role, company, market)
    if country:            # finds any copy in this market; specific rows find it via 'cty'
        return base + [anywhere], base + [anywhere, country_row]
    return base + [country_row], base + [anywhere]


def identities(row):
    """Every identity a row is registered under (see match_keys)."""
    return match_keys(row)[1]


def richness(row):
    """How much signal a row carries, used to pick which copy of a duplicate survives.
    Apify career-site rows have exp_level/sponsorship/key_skills and full descriptions;
    Adzuna rows are truncated to ~500 chars with no enrichment. Keep the richer copy so
    a later pull can't overwrite an enriched row for the same job."""
    enriched = sum(1 for c in ("exp_level", "sponsorship", "key_skills")
                   if (row.get(c) or "").strip())
    return (enriched, len((row.get("description") or "")))


def load_existing(path=OUT_PATH):
    """(rows, header) already staged, so a pull adds to them instead of replacing them."""
    if not os.path.exists(path):
        return [], []
    with open(path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        rows = list(reader)
        return rows, list(reader.fieldnames or [])


_TITLE_HEAD = re.compile(r"\s[-–—|:]\s|,|\(")


def grad_key(row):
    """Grad-scheme identity for tracker matching, or None: the title's head (text before
    the first ' - ', ',' or '('), normalised, + company + market (blank market = UK, as in
    prescore). '2027 Data Scientist Graduate Programme - Insurance Consulting - London/
    Reigate' and '2027 Data Scientist Graduate Programme - Insurance Consulting & Technology'
    share one. Used only for grad schemes, where employers allow one application per cycle."""
    title = row.get("role") or ""
    markers, _, _ = config.grad_scheme_rules()
    if not any(m.search(title) for m in markers):
        return None
    head, company = role_key(_TITLE_HEAD.split(title)[0]), company_key(row.get("company"))
    if len(head.split()) < 2 or not company:
        return None
    return ("grad", head, company, config.market_of(row.get("location")) or "uk")


def _rcl(row):
    role, company = role_key(row.get("role")), company_key(row.get("company"))
    return ("rcl", role, company, norm_loc(row.get("location"))) if role and company else None


def tracker_identities(path=TRACKER_PATH, aliases_path=ALIASES_PATH):
    """Identities of roles already actioned in tracker.csv: any non-empty status other
    than "to review". Keyed on role+company+location (the tracker has no url) plus
    source_url. Exact matches only: these rows are removed from to_review. The looser
    grad-scheme match is tracker_grad_matches(), which only flags.
    Listings in config/tracker_aliases.json count as actioned while their parent tracker
    row is: reposts of a job under another title/company/URL that exact matching misses."""
    if not os.path.exists(path):
        return set()
    out = set()
    with open(path, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if (r.get("status") or "").strip().lower() not in TRACKER_KEEP_STATUSES:
                key = _rcl(r)
                if key:
                    out.add(key)
                url = (r.get("source_url") or "").strip()
                if url.startswith("http"):
                    out.add(("url", url))
    if aliases_path and os.path.exists(aliases_path):
        with open(aliases_path, encoding="utf-8") as f:
            aliases = json.load(f).get("aliases", [])
        for a in aliases:
            if _rcl(a.get("tracker") or {}) not in out:
                continue                                # parent not actioned (or not in tracker)
            for listing in a.get("listings", []):
                key = _rcl(listing)
                if key:
                    out.add(key)
                url = (listing.get("url") or "").strip()
                if url.startswith("http"):
                    out.add(("url", url))
    return out


def tracker_grad_matches(path=TRACKER_PATH):
    """{grad_key: 'role | company | location | status date'} for actioned grad schemes in
    tracker.csv. A staged grad scheme with the same key is KEPT and flagged
    possible_already_applied, never removed: the title-head match is loose."""
    if not os.path.exists(path):
        return {}
    out = {}
    with open(path, newline="", encoding="utf-8") as f:
        for i, r in enumerate(csv.DictReader(f), start=2):          # line 1 is the header
            if (r.get("status") or "").strip().lower() in TRACKER_KEEP_STATUSES:
                continue
            g = grad_key(r)
            if g:
                when = (r.get("applied_date") or r.get("date_added") or "").strip()
                out.setdefault(g, f"tracker.csv line {i}: {r.get('role')} | {r.get('company')} | "
                                  f"{r.get('location')} | {r.get('status')}{' ' + when if when else ''}")
    return out


# ── post-pull annotation + filtering ─────────────────────────────────────────
# Matches inside longer LinkedIn texts too: "Reposted 6 hours ago", "30+ days ago".
_REL = re.compile(r"\b(\d+|an?|one)\+?\s+(second|sec|minute|min|hour|hr|day|week|month|year)s?\s+ago\b", re.I)
_REL_UNITS = {"second": 1 / 60, "sec": 1 / 60, "minute": 1, "min": 1, "hour": 60, "hr": 60,
              "day": 1440, "week": 10080, "month": 43200, "year": 525600}   # minutes


def _iso(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_posted(created, pulled_at=None):
    """(posted_date ISO-UTC or '', date_unknown bool). Relative texts ('5 hours ago',
    'just now') need pulled_at; without it they count as unknown."""
    c = (created or "").strip()
    if not c:
        return "", True
    if re.search(r"\b(just now|today)\b", c, re.I):
        return (_iso(pulled_at), False) if pulled_at else ("", True)
    m = _REL.search(c)
    if m:
        if not pulled_at:
            return "", True
        n = 1 if m.group(1).lower() in ("a", "an", "one") else int(m.group(1))
        return _iso(pulled_at - timedelta(minutes=n * _REL_UNITS[m.group(2).lower()])), False
    try:
        dt = datetime.fromisoformat(c.replace("Z", "+00:00"))
    except ValueError:
        return "", True
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return _iso(dt), False


def is_junior(row):
    title_rx, exp_rx = config.junior_markers()
    if any(rx.search(row.get("role") or "") for rx in title_rx):
        return True
    exp = (row.get("exp_level") or "").lower()
    return any(re.search(r"(?<![a-z0-9])" + re.escape(e) + r"(?![a-z0-9])", exp) for e in exp_rx)


def role_family(row):
    title = row.get("role") or ""
    if any(p.search(title) for p in config.force_other()):
        return "OTHER"
    for fam, pats, needs_junior in config.role_families():
        if any(p.search(title) for p in pats) and (not needs_junior or is_junior(row)):
            return fam
    return "OTHER"


# Clause splitter for the language rule: split on sentence punctuation and bullets, but not
# after common abbreviations ("min. C1", "e.g. German"), so a CEFR level stays in the same
# clause as the language it qualifies.
_CLAUSE = re.compile(r"(?<!\bmin)(?<!\bmax)(?<!\be\.g)(?<!\bi\.e)(?<!\bapprox)(?<!\bincl)(?<!\bca)(?<!\bz\.b)(?<!\bbzw)"
                     r"[.;]+(?=\s|$)|[\n•\u2022|]+|\s\*\s")


def detect_language(desc):
    """'' if too short to judge; 'english' if English stopwords are at least
    min_english_ratio of the first 400 words and beat every other language; otherwise the
    positively identified language (stopword set or non-Latin script). Sparse English with
    no other language identified (keyword lists) counts as English, never as non-English."""
    min_words, min_ratio, min_hits, sw, scripts, min_script = config.language_detection()
    text = " ".join((desc or "").split()[:400])
    words = text.split()
    if len(words) < min_words:
        return ""
    letters = [ch for ch in text if ch.isalpha()]
    for name, rx in scripts.items():
        if letters and len(rx.findall(text)) / len(letters) >= min_script:
            return name
    counts = {lang: sum(len(rx.findall(text)) for rx in rxs) for lang, rxs in sw.items()}
    eng = counts.pop("english", 0)
    best = max(counts, key=counts.get) if counts else ""
    if eng / len(words) >= min_ratio and eng >= counts.get(best, 0):
        return "english"
    if best and counts[best] >= min_hits and counts[best] > eng:
        return best
    # Sparse English (e.g. a keyword/bullet list) with no other language identified is not
    # evidence of a non-English JD: don't penalise it.
    return "english" if eng > 0 else ""


def language_check(row):
    """(drop_language or '', note). Only for markets with required_languages (NL/DE/LU):
    a clause that requires the language with no 'plus' marker -> drop; a plus/nice-to-have
    mention -> kept with a note. Also notes a JD written mostly in German/Dutch."""
    market = config.market_of(row.get("location"))
    langs = dict(config.markets(enabled_only=False)).get(market, {}).get("required_languages", [])
    if not langs:
        return "", ""
    req_rx, names, plus = config.language_rule()
    desc = row.get("description") or ""
    notes = []
    for lang in langs:
        mentioned_as_plus = False
        for clause in _CLAUSE.split(desc):
            cl = clause.lower()
            if not any(n in cl for n in names[lang]):
                continue
            is_plus = any(pm in cl for pm in plus)
            if any(rx.search(clause) for rx in req_rx[lang]) and not is_plus:
                return lang, ""
            if is_plus:
                mentioned_as_plus = True
        if mentioned_as_plus:
            notes.append(f"{lang} nice-to-have")
    return "", "; ".join(notes)


_MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug",
                                      "sep", "oct", "nov", "dec"], 1)}


def _month(word):
    return _MONTHS.get((word or "").lower()[:3])


def parse_start_date(text):
    """First stated programme start in text: 'YYYY-MM-DD', 'YYYY-MM', 'YYYY-MM~' (season,
    approximate) or 'YYYY' (year only); '' if none. A month range ('between May and
    October 2027') gives its first month."""
    _, pats, seasons = config.grad_scheme_rules()
    for rx in pats:
        m = rx.search(text or "")
        if not m:
            continue
        g = [x for x in m.groups() if x]
        words = [x for x in g if not x.isdigit()]
        nums = [x for x in g if x.isdigit()]
        year = next((n for n in nums if len(n) == 4), "")
        day = next((n for n in nums if len(n) <= 2), "")
        if not year:
            continue
        if words and words[0].lower() in seasons:
            return f"{year}-{seasons[words[0].lower()]}~"
        mon = _month(words[0]) if words else None
        if mon:
            return f"{year}-{mon:02d}-{int(day):02d}" if day else f"{year}-{mon:02d}"
        return year
    return ""


def source_of(row):
    q = (row.get("query") or "").lower()
    if q.startswith("apify:"):
        for name in ("linkedin", "indeed", "career-site"):
            if name in q:
                return f"apify-{name}"
        return "apify"
    for s in ("freehire", "ats", "newgrad", "reed"):
        if q.startswith(s):
            return s
    return "adzuna" if q else ""


def annotate(row, pulled_at=None):
    """Fill the computed columns. role_family/language_note are recomputed (config changes
    propagate); posted_date is only filled when blank, so an earlier relative-date parse
    made at pull time is never lost."""
    row["role_family"] = role_family(row)
    notes = [n for n in [language_check(row)[1]] if n]
    jd_lang = detect_language(row.get("description"))
    if jd_lang and jd_lang != "english":
        notes.append(f"JD not in English ({jd_lang})")
    row["language_note"] = "; ".join(notes)
    markers, _, _ = config.grad_scheme_rules()
    row["is_grad_scheme"] = "true" if any(m.search(row.get("role") or "") for m in markers) else "false"
    row["start_date"] = (parse_start_date(row.get("role")) or parse_start_date(row.get("description"))
                         if row["is_grad_scheme"] == "true" else "")
    row["source"] = row.get("source") or source_of(row)
    limit = config.load()["prescore"]["snippet"]["max_chars"]
    row["snippet_only"] = "true" if len((row.get("description") or "").strip()) < limit else "false"
    if pulled_at and not (row.get("pulled_at") or "").strip():
        row["pulled_at"] = _iso(pulled_at)
    if not (row.get("posted_date") or "").strip():
        pd, unknown = parse_posted(row.get("created"), pulled_at)
        row["posted_date"], row["date_unknown"] = pd, "true" if unknown else "false"
    return row


# ── contract / FTC rules (config/search.json -> contract_rules) ─────────────
_CR = config.load().get("contract_rules", {})
_HARD_DESC = [re.compile(p, re.I) for p in _CR.get("hard_signal_patterns", [])]
_HARD_TITLE = [re.compile(p, re.I) for p in _CR.get("hard_signal_title_patterns", [])]
_AMBIG_DESC = [re.compile(p, re.I) for p in _CR.get("ambiguous_contract_patterns", [])]
_AMBIG_TITLE = [re.compile(p, re.I) for p in _CR.get("ambiguous_contract_title_patterns", [])]
_BENEFITS = [re.compile(p, re.I) for p in _CR.get("employee_benefit_patterns", [])]
_PERM_EXC = [re.compile(p, re.I) for p in _CR.get("permanent_exception_patterns", [])]
_FIXED = [re.compile(p, re.I) for p in _CR.get("fixed_term_patterns", [])]
_MIN_TERM = int(_CR.get("min_term_months", 12))
_EMI = _CR.get("emi_date", "")
# Word-number months seen in fixed-term JDs ("an eighteen-month contract").
_WORD_MONTHS = {"three": 3, "six": 6, "nine": 9, "twelve": 12, "eighteen": 18,
                "twenty-four": 24, "twenty four": 24, "thirty-six": 36, "thirty six": 36}


def _contract_text(row):
    return (row.get("role") or "") + "  " + (row.get("description") or "")


def _permanent_offer(row):
    """The JD offers permanent employment (so a day-rate/contract mention is one option
    among several, not the whole role) -- the Makers Foundry exception."""
    desc = row.get("description") or ""
    return any(p.search(desc) for p in _PERM_EXC)


def contract_hard_drop(row):
    """Contractor engagement: IR35 / day rate / freelance / umbrella / self-employed /
    limited company / hourly, or contractor/freelance/interim/PAYE in the title.
    Kept (returns False) when the JD also offers permanent employment."""
    title, desc = row.get("role") or "", row.get("description") or ""
    hit = any(p.search(desc) for p in _HARD_DESC) or any(p.search(title) for p in _HARD_TITLE)
    return bool(hit and not _permanent_offer(row))


def is_fixed_term(row):
    """Explicit fixed-term wording: fixed-term / FTC / maternity or parental cover."""
    return any(p.search(_contract_text(row)) for p in _FIXED)


def _ambiguous_contract(row):
    """'12-month contract' / 'Type: Contract' / '(Contract)' title: employee or contractor?"""
    title, desc = row.get("role") or "", row.get("description") or ""
    return any(p.search(desc) for p in _AMBIG_DESC) or any(p.search(title) for p in _AMBIG_TITLE)


def has_employee_benefits(row):
    desc = row.get("description") or ""
    return any(p.search(desc) for p in _BENEFITS)


def contract_class(row):
    """'contractor' (drop) | 'ftc' (keep, label FTC) | 'contract-unclear' (drop) | '' (not a contract).

    contractor wins over everything except a permanent-employment offer; explicit fixed-term
    wording is FTC; ambiguous contract wording is FTC only with an employee benefit."""
    if contract_hard_drop(row):
        return "contractor"
    if is_fixed_term(row):
        return "ftc"
    if _ambiguous_contract(row) and not _permanent_offer(row):
        return "ftc" if has_employee_benefits(row) else "contract-unclear"
    return ""


def parse_term_months(row):
    """Stated fixed-term length in months (largest figure found), or None."""
    t = _contract_text(row)
    nums = [int(x) for x in re.findall(r"(\d{1,2})\s*[- ]?\s*months?\b", t, re.I)]
    for word, n in _WORD_MONTHS.items():
        if re.search(r"\b" + word.replace(" ", r"[\s-]") + r"[\s-]?months?\b", t, re.I):
            nums.append(n)
    return max(nums) if nums else None


def ftc_label(row):
    """'FTC' / 'FTC 12m' for a kept fixed-term employment role, else ''."""
    if contract_class(row) != "ftc":
        return ""
    m = parse_term_months(row)
    return f"FTC {m}m" if m else "FTC"


def fixed_term_note(row):
    """fit_reason note for a kept FTC (added by prescore.py), else ''."""
    if contract_class(row) != "ftc":
        return ""
    m = parse_term_months(row)
    if m is None:
        return "FTC: term length not stated; extension not guaranteed"
    ends = f", ends by EMI start {_EMI}" if _EMI and m <= _MIN_TERM else ""
    return f"FTC: {m} months{ends}; extension not guaranteed"


def market_drop(row):
    """Drop a row whose location is POSITIVELY a non-target country. A source's own query
    (e.g. freehire's `countries` param) is best-effort and leaks out-of-market rows
    (Seoul/Austria/China on an IE,NL,DE,LU,GB pull), and nothing else re-checks location,
    so this is the single gate that keeps staging to target markets.

    Logic is keep-unless-foreign, NOT drop-unless-target: the enabled markets' keyword
    lists are target-CITY whitelists (London/Amsterdam/Berlin...), not country detectors,
    so plenty of genuine UK towns (Oxford, Nottingham, Liverpool) and German cities
    (Dusseldorf, Koln, Dortmund) match no keyword. Dropping those would lose real roles,
    so a location we can't place is KEPT. We drop only when the location names a country in
    the non_target_countries denylist. Kept: blank location, an accepted remote/Europe tag,
    any enabled market's city keyword or ISO code (gb/ie/nl/de/lu). Dropped: a disabled
    market (India) or a denylisted foreign country (names as substrings; ISO as exact
    comma/pipe/bullet tokens)."""
    loc = (row.get("location") or "").strip()
    if not loc:
        return ""
    low = loc.lower()
    cfg = config.load().get("extra_location_keywords", {})
    if any(kw in low for kw in cfg.get("accept", [])):
        return ""
    enabled = dict(config.markets(enabled_only=True))
    market = config.market_of(loc)                      # enabled-or-not; '' if unrecognised
    if market in enabled:
        return ""
    tokens = {t.strip() for t in re.split(r"[,|/;·]", low) if t.strip()}
    if any((e.get("iso") or "").lower() in tokens for e in enabled.values()):
        return ""                                       # 'Sidcup, GB' / 'Rotterdam, NL'
    if market:                                           # positively a disabled market (India)
        return f"market: {market} disabled"
    nt = cfg.get("non_target_countries", {})
    name = next((n for n in nt.get("names", []) if n in low), "")
    if name:
        return f"market: {name} not a target"
    iso = next((c for c in nt.get("iso", []) if c in tokens), "")
    if iso:
        return f"market: {iso.upper()} not a target"
    return ""                                            # unrecognised town -> keep


_CL = config.load().get("current_location", {})
_CL_STRONG = [re.compile(p, re.I) for p in _CL.get("strong_patterns", [])]
_CL_BARE = [re.compile(p, re.I) for p in _CL.get("bare_patterns", [])]
_CL_NO_RELOC = [re.compile(p, re.I) for p in _CL.get("no_relocation_patterns", [])]
_CL_KEEP = [k.lower() for k in _CL.get("home_keep", [])]
_CL_TRIM = re.compile(r"[.,;]| in order\b| at the\b| by the\b| to be\b")


def current_location_drop(row):
    """Drop a role that requires the candidate to be CURRENTLY based/resident somewhere they
    are not (the example candidate is UK-based). Strong phrasing ('must be currently/already based in X') always
    fires; bare phrasing ('must be based in X', no currently/already) fires only when the JD
    also states no relocation. A UK or remote/anywhere requirement is kept. Never fires on the
    job's own location (relocation is fine)."""
    desc = row.get("description") or ""

    def verdict(m):
        place = _CL_TRIM.split((m.group(1) or "").strip().lower())[0].strip()
        if not place or any(k in place for k in _CL_KEEP):
            return ""
        return f"current-location: must be based in {place[:30]}"

    for rx in _CL_STRONG:
        m = rx.search(desc)
        if m and verdict(m):
            return verdict(m)
    if any(rx.search(desc) for rx in _CL_NO_RELOC):
        for rx in _CL_BARE:
            m = rx.search(desc)
            if m and verdict(m):
                return verdict(m)
    return ""


def drop_reason(row):
    """First exclusion rule a freshly pulled row hits, or ''."""
    m = market_drop(row)
    if m:
        return m
    cl = current_location_drop(row)
    if cl:
        return cl
    title = row.get("role") or ""
    for term, rx, exceptions in config.title_exclusions():
        if rx.search(title) and not any(e.search(title) for e in exceptions):
            return f"title: {term}"
    cc = contract_class(row)
    if cc == "contractor":
        return "contract"
    if cc == "contract-unclear":
        return "contract: no employee benefits stated"
    desc = row.get("description") or ""
    for name, pats in config.description_exclusions().items():
        if any(p.search(desc) for p in pats):
            return f"description: {name}"
    lang, _ = language_check(row)
    if lang:
        return f"language: {lang} required"
    return ""


def postprocess(pulled, pulled_at=None, verbose=True):
    """Annotate + filter freshly pulled rows. Returns (kept_rows, {rule: [titles]})."""
    kept, dropped, _ = _postprocess(pulled, pulled_at, verbose)
    return kept, dropped


def _postprocess(pulled, pulled_at=None, verbose=True):
    """postprocess() plus the dropped rows themselves (with drop_reason set)."""
    pulled_at = pulled_at or datetime.now(timezone.utc)
    kept, dropped, dropped_rows = [], {}, []
    for row in pulled:
        row = annotate(dict(row), pulled_at)
        reason = drop_reason(row)
        if reason:
            dropped.setdefault(reason, []).append(row.get("role") or "")
            row["drop_reason"] = reason
            dropped_rows.append(row)
        else:
            kept.append(row)
    if verbose and pulled:
        total = sum(len(v) for v in dropped.values())
        print(f"\nPost-pull filter: kept {len(kept)} of {len(pulled)} pulled rows, dropped {total}.")
        for reason, titles in sorted(dropped.items(), key=lambda kv: -len(kv[1])):
            sample = "; ".join(list(dict.fromkeys(titles))[:5])
            print(f"  - {reason}: {len(titles)}  e.g. {sample}")
    return kept, dropped, dropped_rows


def archive_rows(rows, path):
    """Append rows (with drop_reason) to an archive CSV, reusing its header if it exists."""
    if not rows:
        return
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if os.path.exists(path):
        with open(path, newline="", encoding="utf-8") as f:
            cols = next(csv.reader(f), [])
    else:
        cols = list(dict.fromkeys(c for r in rows for c in r))
        cols = [c for c in cols if c != "drop_reason"] + ["drop_reason"]
    new_file = not os.path.exists(path)
    with open(path, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        if new_file:
            w.writeheader()
        w.writerows(rows)


_DATE_COLS = ("posted_date", "date_unknown", "created", "pulled_at")


def fill_posted(cur, fresh):
    """A staged row with no posting date takes the date a fresh copy resolved at pull time.
    Covers LinkedIn rows staged before their relative 'N hours ago' could be anchored to a
    run time: without this the stale copy wins the merge and the role never reaches NEW.
    A row that already has a date keeps it (a repost is not a new role)."""
    if (cur.get("date_unknown") == "true" or not (cur.get("posted_date") or "").strip()) \
            and fresh.get("date_unknown") == "false" and (fresh.get("posted_date") or "").strip():
        for c in _DATE_COLS:
            if c in cur:
                cur[c] = fresh.get(c, "")


def merge_into_review(pulled, out_path=OUT_PATH, tracker_path=TRACKER_PATH, pulled_at=None):
    """Post-process freshly pulled rows (annotate + filter), then merge them into
    to_review.csv (dedup, tracker exclusion, column preservation) and write it.
    A staged row that matches a freshly pulled copy which now FAILS the filter (e.g. the
    new copy carries the full JD with an SC-clearance line the staged snippet lacked) is
    moved to pipeline/archive/superseded_<date>.csv, not deleted.
    Returns a dict of counts for the caller to report."""
    pulled, filtered, dropped_rows = _postprocess(pulled, pulled_at)
    existing, header = load_existing(out_path)
    for row in existing:
        annotate(row)
        row["possible_already_applied"] = ""            # recomputed below from tracker.csv
    extra = [c for c in header if c not in FIELDS]      # columns we carry, don't own
    cols = FIELDS + extra
    skip = tracker_identities(tracker_path)
    maybe_applied = tracker_grad_matches(tracker_path)
    failed = {}                                         # identity -> drop reason of a fresh copy
    for row in dropped_rows:
        for i in match_keys(row)[1]:
            failed[i] = row["drop_reason"]
    merged, index, dropped, superseded = [], {}, 0, []
    staged = {id(r) for r in existing}
    for row in existing + pulled:
        if not (row.get("role") or "").strip():
            continue
        lookup, ids = match_keys(row)
        if any(i in skip for i in ids):                 # already actioned in tracker (exact)
            dropped += 1
            continue
        reason = next((failed[i] for i in lookup if i in failed), "")
        if reason and id(row) in staged:                  # fresh copy of this job now fails
            superseded.append({**row, "drop_reason": f"fresh copy dropped: {reason}"})
            continue
        hit = next((index[i] for i in lookup if i in index), None)
        if hit is None:                                 # first time we've seen this role
            merged.append({c: row.get(c, "") for c in cols})
            hit = len(merged) - 1
        elif richness(row) > richness(merged[hit]):     # upgrade to richer copy...
            upgraded = {c: row.get(c, "") for c in cols}
            for c in extra:                             # ...but keep carried columns
                if not upgraded[c]:
                    upgraded[c] = merged[hit].get(c, "")
            old = merged[hit]                           # ...and the more specific labels:
            if _country_only(upgraded) and not _country_only(old) and old.get("location"):
                upgraded["location"] = old["location"]  # 'Cambridge, England' beats 'GB'
            if len(norm_company(old.get("company")).split()) > len(norm_company(upgraded.get("company")).split()):
                upgraded["company"] = old["company"]    # 'Cambridge Fieldworks' beats 'Cambridgeconsultantslimited'
            merged[hit] = upgraded
        if hit is not None and merged[hit] is not row:
            cur = merged[hit]
            if _country_only(cur) and row.get("location") and not _country_only(row):
                cur["location"] = row["location"]       # keep the specific city whichever copy wins
            if len(norm_company(row.get("company")).split()) > len(norm_company(cur.get("company")).split()):
                cur["company"] = row["company"]
        if hit is not None and merged[hit] is not row:
            fill_posted(merged[hit], row)
        merged[hit]["possible_already_applied"] = (merged[hit].get("possible_already_applied")
                                                   or maybe_applied.get(grad_key(row), ""))
        for i in ids:
            index[i] = hit

    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(merged)
    if superseded:
        arch = os.path.join(os.path.dirname(os.path.abspath(out_path)), "archive",
                            f"superseded_{datetime.now().date().isoformat()}.csv")
        archive_rows(superseded, arch)
        for r in superseded:
            print(f"  archived staged row: {r.get('role')} | {r.get('company')} ({r['drop_reason']})")
        print(f"Archived {len(superseded)} staged rows -> {os.path.normpath(arch)}")

    return {"existing": len(existing), "merged": len(merged),
            "new": len(merged) - len(existing), "dropped": dropped, "superseded": len(superseded),
            "filtered": sum(len(v) for v in filtered.values())}

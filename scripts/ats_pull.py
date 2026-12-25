#!/usr/bin/env python3
"""
Pull recent job postings straight from company ATS boards into pipeline/to_review.csv
(same schema as the Adzuna and Apify pulls, so scoring downstream is unchanged).

Source C — company career sites. This reads the PUBLIC JSON APIs that Greenhouse,
Lever and Ashby expose for an employer's own job board. No login, no cookies, no
LinkedIn — it hits the same first-party endpoints the employer publishes, so it sits
inside CLAUDE.md rule 3 (first-party APIs), same category as Adzuna. It fills the gap
where a role is posted only on the employer's board and never reaches an aggregator.

It does NOT reach grad portals that block automation (Bright Network / targetjobs /
Gradcracker return 403) — those still come via your own email alerts.

PROVENANCE: the endpoint URLs, host allowlists, URL-derivation rules and field
mappings for the three providers are a faithful Python port of career-ops
(https://github.com/career-ops-hq/career-ops, MIT License) — providers/greenhouse.mjs,
providers/lever.mjs and providers/ashby.mjs. The scanner framework there is Node; this
is a dependency-free reimplementation so it runs in this project's Python toolchain.
See scripts/ATS_ATTRIBUTION.md.

Results are MERGED into to_review.csv, never overwritten, and deduped against both the
existing rows and tracker.csv, exactly like the other two pulls. Like them, it writes
only the 12 base columns — re-run check-sponsors afterwards to restore sponsor_* status.

Usage:
    python scripts/ats_pull.py                       # default company list, <= 3 days
    python scripts/ats_pull.py --days 7
    python scripts/ats_pull.py --companies scripts/ats_companies.json
    python scripts/ats_pull.py --any-title           # keep every role, not just targets
    python scripts/ats_pull.py --any-location        # keep every location

The company list (scripts/ats_companies.json) is yours to extend. Each entry is:
    {"name": "Anthropic", "careers_url": "https://job-boards.greenhouse.io/anthropic"}
    {"name": "Lumora AI",    "careers_url": "https://jobs.ashbyhq.com/lumora"}
    {"name": "Acme",      "careers_url": "https://jobs.lever.co/acme"}
Provider is auto-detected from the URL host. To pin a JSON API directly (when the
careers_url is a corporate vanity page), add "api": "<endpoint>" and "provider":
"greenhouse|lever|ashby".

Exits non-zero if every company failed, so a scheduled run can't quietly report
"0 new roles" when the truth is "the network broke".
"""

import argparse
import csv
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

import config  # shared search config (config/search.json)
from common import OUT_PATH, merge_into_review  # shared merge/dedup (scripts/common.py)

DEFAULT_COMPANIES = os.path.join(os.path.dirname(__file__), "ats_companies.json")


def load_dotenv():
    """Load KEY=VALUE lines from a local .env (project root or scripts/) into the
    environment. No dependency, no override of already-set vars. Mirrors adzuna_pull's
    loader so SSL_CERT_FILE (and any other var) in .env applies to this pull too."""
    here = os.path.dirname(__file__)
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


USER_AGENT = "personal-jobsearch/1.0 (ATS pull; +first-party career-site APIs)"

# Target filters. A company board returns EVERY open role, so without these the pull
# would stage a firm's entire careers page. Keywords are case-insensitive substrings;
# --any-title / --any-location switch each filter off. Title keywords: config ats.title_keywords;
# location keywords: the enabled markets' keywords + extra_location_keywords.accept
# (config/search.json), so the location toggles apply here too.


# ─────────────────────────────── HTTP ────────────────────────────────
class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse redirects. Mirrors career-ops's mandatory redirect:'error' SSRF guard:
    we validate the hostname against a per-provider allowlist BEFORE the request, and a
    server-side 3xx must not be able to bounce us off that allowlist to another host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code,
                                     f"refused redirect to {newurl}", headers, fp)


# Load .env before the opener is built: the opener caches an SSL context at import
# time, so SSL_CERT_FILE from .env must be in the environment before this line.
load_dotenv()
_OPENER = urllib.request.build_opener(_NoRedirect)


def assert_host(url, allowed_hosts, who):
    """https + hostname allowlist, ported from each provider's assert<Provider>Url()."""
    m = re.match(r"^https://([^/]+)", url)
    if not m:
        raise ValueError(f"{who}: URL must use HTTPS: {url}")
    host = m.group(1).lower()
    if host not in allowed_hosts:
        raise ValueError(f"{who}: untrusted hostname '{host}' — must be one of: "
                         f"{', '.join(sorted(allowed_hosts))}")
    return url


def get_json(url, allowed_hosts, who, timeout=30, retries=2):
    """GET + parse JSON, with a small backoff retry on transient failures (429/5xx/
    network) — Ashby in particular rate-limits repeated unauthenticated hits. Non-
    retryable 4xx (e.g. 404 for a dead board) fail fast. Ported from _http.mjs's
    withRetry / isRetryableError."""
    assert_host(url, allowed_hosts, who)
    req = urllib.request.Request(url, headers={
        "User-Agent": USER_AGENT,
        "Accept": "application/json",
        "Accept-Encoding": "gzip, deflate",
    })
    last = None
    for attempt in range(retries + 1):
        try:
            with _OPENER.open(req, timeout=timeout) as r:
                raw = r.read()
                enc = (r.headers.get("Content-Encoding") or "").lower()
                if enc == "gzip":
                    import gzip
                    raw = gzip.decompress(raw)
                elif enc == "deflate":
                    import zlib
                    raw = zlib.decompress(raw)
                return json.loads(raw.decode("utf-8"))
        except urllib.error.HTTPError as e:
            last = e
            if e.code == 429 or e.code >= 500:      # transient — worth a retry
                pass
            else:                                    # 404/403/etc — deterministic
                raise
        except Exception as e:  # noqa: BLE001 — timeout / DNS / TLS
            last = e
        if attempt < retries:
            time.sleep(1.0 * (2 ** attempt))
    raise last


# ─────────────────────────── HTML → text ─────────────────────────────
_TAG = re.compile(r"<[^>]+>")


def html_to_text(content):
    """Greenhouse ships each posting body as DOUBLE-encoded HTML: the JSON string holds
    entity-escaped markup (&lt;p&gt;), so decode once to reveal real tags, strip the
    tags, then decode again for text-level entities (&amp;, &#39;). Faithful to
    providers/_html-to-text.mjs's rationale."""
    if not isinstance(content, str) or not content:
        return ""
    s = html.unescape(content)      # &lt;p&gt; -> <p>
    s = _TAG.sub(" ", s)            # strip tags
    s = html.unescape(s)            # &amp; -> &
    return " ".join(s.split())


def epoch_to_iso(ms):
    """Epoch ms -> ISO date, matching the 'created' column the other pulls write."""
    if not ms:
        return ""
    try:
        return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).isoformat()
    except (ValueError, OverflowError, OSError):
        return ""


def date_to_iso(value):
    """A source date string -> ISO, tolerant of the couple of shapes ATS APIs use."""
    if not value:
        return ""
    for fmt in ("%Y-%m-%dT%H:%M:%S.%f%z", "%Y-%m-%dT%H:%M:%S%z",
                "%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(value, fmt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc).isoformat()
        except ValueError:
            continue
    return value  # keep the raw string rather than lose it


def posted_epoch_ms(job):
    """Best-effort epoch-ms of when a normalized job was posted, for --days filtering."""
    v = job.get("postedAt")
    if isinstance(v, (int, float)) and v > 0:
        return int(v)
    created = job.get("created") or ""
    iso = date_to_iso(created)
    try:
        return int(datetime.fromisoformat(iso).timestamp() * 1000)
    except (ValueError, TypeError):
        return None


# ───────────────────────────── Providers ─────────────────────────────
# Faithful ports of career-ops providers/{greenhouse,lever,ashby}.mjs. Each returns a
# list of normalized jobs: {title, url, company, location, description, created,
# salary, postedAt}. Empty list = live board, no matching roles; raising = broken.

GH_HOSTS = {"boards-api.greenhouse.io", "boards.greenhouse.io",
            "job-boards.greenhouse.io", "job-boards.eu.greenhouse.io"}
WORK_MODEL = re.compile(r"^(?:hybrid|in[-\s]?office|on[-\s]?site|distributed|remote|flexible)$", re.I)


def _gh_api_url(entry):
    if entry.get("api"):
        return assert_host(entry["api"], GH_HOSTS, "greenhouse")
    m = re.search(r"job-boards(?:\.eu)?\.greenhouse\.io/([^/?#]+)", entry.get("careers_url", ""))
    if m:
        return f"https://boards-api.greenhouse.io/v1/boards/{m.group(1)}/jobs"
    return None


def _is_work_model_only(name):
    if not isinstance(name, str):
        return False
    parts = [p.strip() for p in name.split(";") if p.strip()]
    return bool(parts) and all(WORK_MODEL.match(p) for p in parts)


def fetch_greenhouse(entry):
    api = _gh_api_url(entry)
    if not api:
        raise ValueError(f"greenhouse: cannot derive API URL for {entry.get('name')}")
    sep = "&" if "?" in api else "?"
    list_url = assert_host(f"{api}{sep}content=true", GH_HOSTS, "greenhouse")
    data = get_json(list_url, GH_HOSTS, "greenhouse")
    jobs = [j for j in (data.get("jobs") or []) if j.get("absolute_url")]

    # Some boards hide the city in a separate /offices tree and leave location.name as
    # just a work model ("Hybrid"). Only pay for /offices when that pattern shows up.
    office_map = {}
    if any(_is_work_model_only((j.get("location") or {}).get("name")) for j in jobs):
        m = re.match(r"^(https://[^/]+/v1/boards/[^/]+)/jobs(?:$|[?#])", api)
        if m:
            try:
                offices = get_json(assert_host(f"{m.group(1)}/offices", GH_HOSTS, "greenhouse"),
                                   GH_HOSTS, "greenhouse")
                office_map = _build_office_map(offices)
            except Exception as e:  # noqa: BLE001 — best-effort, never fail the board
                print(f"    (offices enrichment failed: {e})", file=sys.stderr)

    out = []
    for j in jobs:
        loc = (j.get("location") or {}).get("name") or ""
        if office_map and _is_work_model_only(loc):
            extra = office_map.get(j.get("id"))
            if extra:
                loc = " · ".join([loc, *sorted(extra)])
        out.append({
            "title": j.get("title") or "",
            "url": j.get("absolute_url") or "",
            "company": entry["name"],
            "location": loc,
            "description": html_to_text(j.get("content")),
            "created": date_to_iso(j.get("first_published") or ""),
            "salary": "",
            "postedAt": None,
        })
    return out


def _build_office_map(data):
    """jobId -> set(office names), walking offices -> departments -> jobs."""
    out = {}

    def walk(offices):
        if not isinstance(offices, list):
            return
        for office in offices:
            if not isinstance(office, dict):
                continue
            name = (office.get("name") or "").strip()
            if name:
                for dept in office.get("departments") or []:
                    for job in (dept or {}).get("jobs") or []:
                        jid = job.get("id")
                        if jid is not None:
                            out.setdefault(jid, set()).add(name)
            walk(office.get("children"))

    walk((data or {}).get("offices"))
    return out


LEVER_HOSTS = {"api.lever.co", "api.eu.lever.co"}


def _lever_api_url(entry):
    if entry.get("api"):
        return assert_host(entry["api"], LEVER_HOSTS, "lever")
    m = re.match(r"^https://jobs\.((?:eu\.)?lever\.co)/([^/?#]+)", entry.get("careers_url", ""))
    if m:
        return f"https://api.{m.group(1)}/v0/postings/{m.group(2)}"
    return None


def _lever_location(categories):
    categories = categories or {}
    primary = (categories.get("location") or "").strip() if isinstance(categories.get("location"), str) else ""
    alllocs = [l.strip() for l in (categories.get("allLocations") or [])
               if isinstance(l, str) and l.strip()]
    merged = []
    for l in [primary, *alllocs]:
        if l and not any(m.lower() == l.lower() for m in merged):
            merged.append(l)
    return "; ".join(merged)


def fetch_lever(entry):
    api = _lever_api_url(entry)
    if not api:
        raise ValueError(f"lever: cannot derive API URL for {entry.get('name')}")
    data = get_json(assert_host(api, LEVER_HOSTS, "lever"), LEVER_HOSTS, "lever")
    if not isinstance(data, list):
        return []
    out = []
    for j in data:
        created = j.get("createdAt")
        out.append({
            "title": j.get("text") or "",
            "url": j.get("hostedUrl") or "",
            "company": entry["name"],
            "location": _lever_location(j.get("categories")),
            "description": j.get("descriptionPlain") if isinstance(j.get("descriptionPlain"), str) else "",
            "created": epoch_to_iso(created) if isinstance(created, (int, float)) else "",
            "salary": "",
            "postedAt": int(created) if isinstance(created, (int, float)) else None,
        })
    return out


ASHBY_HOSTS = {"api.ashbyhq.com"}
_INTERVAL_MULT = {"1 HOUR": 2080, "1 DAY": 260, "1 WEEK": 52, "2 WEEK": 26,
                  "0.5 MONTH": 24, "1 MONTH": 12, "2 MONTH": 6, "3 MONTH": 4,
                  "6 MONTH": 2, "1 YEAR": 1}


def _ashby_api_url(entry):
    if entry.get("api"):
        return assert_host(entry["api"], ASHBY_HOSTS, "ashby")
    m = re.search(r"jobs\.ashbyhq\.com/([^/?#]+)", entry.get("careers_url", ""))
    if m:
        return f"https://api.ashbyhq.com/posting-api/job-board/{m.group(1)}?includeCompensation=true"
    return None


def _ashby_salary(job):
    comp = job.get("compensation")
    if not isinstance(comp, dict):
        return ""
    # Ashby nests pay under summaryComponents (or compensationTiers[].components), NOT at the
    # top level -- each component carries compensationType / interval / currencyCode / min/max.
    # Read the Salary component only (ignore EquityCashValue, Bonus, Commission).
    comps = list(comp.get("summaryComponents") or [])
    if not comps:
        for tier in comp.get("compensationTiers") or []:
            comps.extend(tier.get("components") or [])
    sal = next((c for c in comps
                if (c.get("compensationType") or "").strip().lower() == "salary"), None)
    if not sal:
        return ""
    mult = _INTERVAL_MULT.get(sal.get("interval") or "1 YEAR")
    if not mult:
        return ""

    def num(v):
        if v is None or (isinstance(v, str) and not v.strip()):
            return None
        try:
            n = float(v)
        except (TypeError, ValueError):
            return None
        return n if n >= 0 else None

    lo, hi = num(sal.get("minValue")), num(sal.get("maxValue"))
    if lo is None and hi is None:
        return ""
    lo = lo * mult if lo is not None else None
    hi = hi * mult if hi is not None else None
    rmin = lo if lo is not None else hi
    rmax = hi if hi is not None else lo
    cur = (sal.get("currencyCode") or sal.get("currency") or "").strip().upper()
    band = f"{int(min(rmin, rmax))}-{int(max(rmin, rmax))}"
    return f"{cur} {band}".strip()


def _ashby_location(job):
    parts = []
    if isinstance(job.get("location"), str) and job["location"].strip():
        parts.append(job["location"].strip())
    for s in job.get("secondaryLocations") or []:
        if not isinstance(s, dict):
            continue
        if isinstance(s.get("location"), str) and s["location"].strip():
            parts.append(s["location"].strip())
        pa = (s.get("address") or {}).get("postalAddress") or {}
        for k in ("addressLocality", "addressCountry"):
            if isinstance(pa.get(k), str) and pa[k].strip():
                parts.append(pa[k].strip())
    wt = (job.get("workplaceType") or "").strip().lower()
    is_remote = (wt == "remote") if wt else (job.get("isRemote") is True)
    if is_remote and not any(re.search(r"remote", p, re.I) for p in parts):
        parts.append("Remote")
    seen, uniq = set(), []
    for p in parts:
        if p not in seen:
            seen.add(p)
            uniq.append(p)
    return " · ".join(uniq)


def fetch_ashby(entry):
    api = _ashby_api_url(entry)
    if not api:
        raise ValueError(f"ashby: cannot derive API URL for {entry.get('name')}")
    data = get_json(assert_host(api, ASHBY_HOSTS, "ashby"), ASHBY_HOSTS, "ashby")
    out = []
    for j in data.get("jobs") or []:
        out.append({
            "title": j.get("title") or "",
            "url": j.get("jobUrl") or "",
            "company": entry["name"],
            "location": _ashby_location(j),
            "description": j.get("descriptionPlain") if isinstance(j.get("descriptionPlain"), str) else "",
            "created": date_to_iso(j.get("publishedAt") or ""),
            "salary": _ashby_salary(j),
            "postedAt": None,
        })
    return out


# ── Workday (core port of career-ops providers/workday.mjs) ───────────
# Faithful port of the CORE CxS search path: endpoint resolution, POST pagination,
# response parsing, and the requisition-ID dedup key. Deliberately NOT ported (career-ops
# has them; they're not needed for our targeted, searchText-filtered queries):
#   - facet-splitting past Workday's ~2000 offset ceiling (only bites on >2000 unfiltered
#     results; our per-term searchText keeps each query small), and
#   - per-job detail requests that resolve a "N locations" multi-location placeholder.
# See scripts/ATS_ATTRIBUTION.md.
BROWSER_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36")
WORKDAY_PAGE_SIZE = 20
WORKDAY_MAX_PAGES = 3          # 3 x 20 = 60 hits per search term per tenant — bounded
# A few searchText terms per tenant (server-side filter), mirroring the target roles.
WORKDAY_TERMS = ["machine learning", "data scientist", "AI engineer",
                 "software engineer", "data engineer"]
_WD_CXS = re.compile(r"^https://([\w-]+)\.(wd[\w-]*)\.myworkdayjobs\.com/wday/cxs/([\w-]+)/([^/?#]+)")
_WD_CAREERS = re.compile(r"^https://([\w-]+)\.(wd[\w-]*)\.myworkdayjobs\.com/(?:[a-z]{2}-[A-Z]{2}/)?([^/?#]+)")


def _wd_assert(url):
    host = (re.match(r"^https://([^/]+)", url) or [None, ""])[1].lower()
    if not host.endswith(".myworkdayjobs.com"):
        raise ValueError(f"workday: untrusted host '{host}' — must be *.myworkdayjobs.com")
    return url


def _wd_endpoint(entry):
    for url in (entry.get("api"), entry.get("careers_url")):
        if not isinstance(url, str) or not url:
            continue
        m = _WD_CXS.match(url)
        if m:
            host, inst, tenant, site = m.groups()
            origin = f"https://{host}.{inst}.myworkdayjobs.com"
            return {"api": f"{origin}/wday/cxs/{tenant}/{site}/jobs",
                    "job_base": f"{origin}/{site}", "origin": origin}
        m = _WD_CAREERS.match(url)
        if m:
            tenant, inst, site = m.groups()
            origin = f"https://{tenant}.{inst}.myworkdayjobs.com"
            return {"api": f"{origin}/wday/cxs/{tenant}/{site}/jobs",
                    "job_base": f"{origin}/{site}", "origin": origin}
    return None


def _wd_posted_ms(label):
    if not label:
        return None
    if re.search(r"posted\s+today", label, re.I):
        return int(time.time() * 1000)
    if re.search(r"posted\s+yesterday", label, re.I):
        return int(time.time() * 1000) - 86400_000
    m = re.search(r"posted\s+(\d+)(\+?)\s*day", label, re.I)
    if not m or m.group(2) == "+":
        return None
    return int(time.time() * 1000) - int(m.group(1)) * 86400_000


def _wd_loc_from_path(external_path):
    m = re.search(r"/job/([^/]+)/", str(external_path or ""))
    if not m:
        return ""
    try:
        seg = urllib.parse.unquote(m.group(1))
    except Exception:  # noqa: BLE001
        seg = m.group(1)
    return seg.replace("-", " ")


def _wd_post(url, body, ep, timeout=30, retries=2):
    _wd_assert(url)
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST", headers={
        "Content-Type": "application/json", "Accept": "application/json",
        "User-Agent": BROWSER_UA, "Accept-Language": "en-US,en;q=0.9",
        "Origin": ep["origin"], "Referer": ep["job_base"] + "/",
    })
    last = None
    for attempt in range(retries + 1):
        try:
            with _OPENER.open(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            last = e
            if e.code != 429 and e.code < 500:
                raise
        except Exception as e:  # noqa: BLE001
            last = e
        if attempt < retries:
            time.sleep(1.0 * (2 ** attempt))
    raise last


def fetch_workday(entry):
    ep = _wd_endpoint(entry)
    if not ep:
        raise ValueError(f"workday: cannot derive CXS endpoint for {entry.get('name')}")
    seen, out = set(), []
    for term in WORKDAY_TERMS:
        for page in range(WORKDAY_MAX_PAGES):
            body = {"limit": WORKDAY_PAGE_SIZE, "offset": page * WORKDAY_PAGE_SIZE,
                    "searchText": term, "appliedFacets": {}}
            data = _wd_post(ep["api"], body, ep)
            postings = data.get("jobPostings") if isinstance(data, dict) else None
            postings = postings or []
            for j in postings:
                if not isinstance(j, dict) or not j.get("externalPath") or not str(j.get("title") or "").strip():
                    continue
                url = ep["job_base"] + j["externalPath"]
                if url in seen:
                    continue
                seen.add(url)
                out.append({
                    "title": j.get("title") or "",
                    "url": url,
                    "company": entry["name"],
                    "location": j.get("locationsText") or _wd_loc_from_path(j["externalPath"]),
                    "description": "",   # CxS list gives no body; detail fetch not ported
                    "created": epoch_to_iso(_wd_posted_ms(j.get("postedOn"))),
                    "salary": "",
                    "postedAt": _wd_posted_ms(j.get("postedOn")),
                })
            total = data.get("total") if isinstance(data, dict) else None
            if len(postings) < WORKDAY_PAGE_SIZE or (isinstance(total, int) and (page + 1) * WORKDAY_PAGE_SIZE >= total):
                break
            time.sleep(0.25)
    return out


PROVIDERS = {"greenhouse": fetch_greenhouse, "lever": fetch_lever, "ashby": fetch_ashby,
             "workday": fetch_workday}


def detect_provider(entry):
    """Explicit 'provider' wins; otherwise sniff the careers_url host."""
    if entry.get("provider"):
        return entry["provider"].lower()
    url = entry.get("careers_url", "") or entry.get("api", "")
    if "greenhouse.io" in url:
        return "greenhouse"
    if "lever.co" in url:
        return "lever"
    if "ashbyhq.com" in url:
        return "ashby"
    if "myworkdayjobs.com" in url:
        return "workday"
    return None


# ─────────────────────── merge / dedupe (house pattern) ───────────────
# Same helpers as adzuna_pull.py / apify_pull.py so all three merge identically.


def row_from(job, provider):
    return {
        "id": "",                       # ATS list endpoints expose no stable public id
        "query": f"ats:{provider}",
        "role": (job.get("title") or "").strip(),
        "company": (job.get("company") or "").strip(),
        "location": (job.get("location") or "").strip(),
        "salary": (job.get("salary") or "").strip(),
        "created": job.get("created") or "",
        "url": (job.get("url") or "").strip(),
        "description": " ".join((job.get("description") or "").split()),
        "exp_level": "",                # not exposed by these list endpoints
        "sponsorship": "",              # left to check-sponsors / the JD text at scoring
        "key_skills": "",
    }


def matches(job, title_kw, loc_kw):
    if title_kw is not None:
        role = (job.get("title") or "").lower()
        if not any(k in role for k in title_kw):
            return False
    if loc_kw is not None:
        loc = (job.get("location") or "").lower()
        if loc and not any(k in loc for k in loc_kw):
            return False   # empty location can't be judged — keep it (don't silently drop)
    return True


def main():
    ap = argparse.ArgumentParser(description="Pull roles from company ATS boards (Source C).")
    ap.add_argument("--companies", default=DEFAULT_COMPANIES,
                    help="JSON list of {name, careers_url|api, provider?} entries")
    ap.add_argument("--days", type=int, default=3, help="max age of postings in days (best-effort)")
    ap.add_argument("--any-title", action="store_true", help="keep every role, not just target titles")
    ap.add_argument("--any-location", action="store_true", help="keep every location")
    args = ap.parse_args()

    load_dotenv()

    if not os.path.exists(args.companies):
        sys.exit(f"Missing company list {args.companies}. Create it (see this script's "
                 f"header for the format) or pass --companies.")
    with open(args.companies, encoding="utf-8") as f:
        companies = json.load(f)
    companies = [c for c in companies if isinstance(c, dict) and c.get("enabled", True)
                 and c.get("name")]
    if not companies:
        sys.exit("Company list has no usable entries.")

    title_kw = None if args.any_title else config.ats_title_keywords()
    loc_kw = None if args.any_location else config.ats_location_keywords()
    cutoff_ms = time.time() * 1000 - args.days * 86400_000

    print(f"Scanning {len(companies)} company ATS boards (<= {args.days}d)...")
    pulled, failures, failed_names = [], 0, []
    for entry in companies:
        provider = detect_provider(entry)
        label = f"{entry['name']} [{provider or '?'}]"
        if provider not in PROVIDERS:
            print(f"- {label}: no provider match for URL — skipped", file=sys.stderr)
            failures += 1
            failed_names.append(entry['name'])
            continue
        try:
            jobs = PROVIDERS[provider](entry)
        except Exception as e:  # noqa: BLE001
            print(f"- {label}: {e}{ssl_hint(e)}", file=sys.stderr)
            failures += 1
            failed_names.append(entry['name'])
            continue
        kept = []
        for j in jobs:
            if not matches(j, title_kw, loc_kw):
                continue
            ms = posted_epoch_ms(j)
            if ms is not None and ms < cutoff_ms:   # too old; unknown dates pass through
                continue
            kept.append(j)
        print(f"- {label}: {len(jobs)} live, {len(kept)} match")
        pulled.extend(row_from(j, provider) for j in kept)
        time.sleep(0.5)   # be polite between boards

    if failures and failures < len(companies):
        print(f"WARNING: {failures} of {len(companies)} ATS boards failed ({', '.join(failed_names)}); "
              "results are partial.")
    if failures == len(companies):
        sys.exit(f"\nAll {failures} boards failed — nothing written, "
                 f"{os.path.normpath(OUT_PATH)} left untouched. Fix the errors above and re-run.")

    stats = merge_into_review(pulled)
    new, dropped = stats["new"], stats["dropped"]
    print(f"\nPulled {len(pulled)} rows from ATS boards ({failures} of {len(companies)} failed); "
          f"{new:+d} new, {stats['merged']} unique rows now in {os.path.normpath(OUT_PATH)}")
    if dropped:
        print(f"Dropped {dropped} already actioned in tracker.csv (any status other than 'to review').")
    print("Note: existing rows keep their sponsor_* values; re-run check-sponsors to fill them "
          "for the new rows. Then ask Claude Code to 'score these'.")


def ssl_hint(err):
    if "CERTIFICATE_VERIFY_FAILED" not in str(err):
        return ""
    return ("\n    Hint: your Python has no CA bundle. Fix it once with\n"
            "      /Applications/Python\\ 3.x/Install\\ Certificates.command\n"
            "    or add to .env:  SSL_CERT_FILE=$(python3 -m certifi)")


if __name__ == "__main__":
    main()

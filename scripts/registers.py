#!/usr/bin/env python3
"""
The ONE place that knows where the sponsor registers live and how to load them.

config/registers.yaml holds fixed paths for the UK (GOV.UK Register of Licensed Sponsors)
and NL (IND recognised sponsors) registers. Every script that checks sponsors calls
load_register(country) — there is no globbing and no "latest file" search anywhere.

Contract (CLAUDE.md rule: sponsor status is never silently "not checked"):
  * Missing file        -> raise RegisterError naming the expected path; the run STOPS.
  * File older than
    stale_days (30)     -> print a warning with the file's date, but still load it.
                           Old is not missing.

load_register(country) returns (by_legal, alias_map), the same structures check_sponsors'
matcher consumes, so callers just add build_buckets(alias_map) and match() as before.
"""

import csv
import os
from collections import defaultdict
from datetime import date, datetime

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, ".."))
REGISTERS_YAML = os.path.join(ROOT, "config", "registers.yaml")

csv.field_size_limit(10 ** 9)


class RegisterError(RuntimeError):
    """A register file is missing or unreadable. The run must stop, never continue
    with 'not checked'."""


def _cfg():
    with open(REGISTERS_YAML, encoding="utf-8") as f:
        return yaml.safe_load(f)


def stale_days():
    return int(_cfg().get("stale_days", 30))


def _entry(country):
    cfg = _cfg()
    regs = cfg.get("registers", {})
    if country not in regs:
        raise RegisterError(
            f"Unknown register country {country!r}. Known: {sorted(regs)} "
            f"(defined in {os.path.relpath(REGISTERS_YAML, ROOT)})."
        )
    return regs[country]


def register_path(country):
    """Absolute, fixed path for a country's register, resolved from config/registers.yaml.
    No globbing: this is the only location the loader ever looks at."""
    rel = _entry(country)["path"]
    return os.path.normpath(os.path.join(ROOT, rel))


def register_source(country):
    return _entry(country).get("source", "")


def _file_date(path):
    return date.fromtimestamp(os.path.getmtime(path))


def _warn_if_stale(country, path):
    d = _file_date(path)
    age = (date.today() - d).days
    limit = stale_days()
    if age > limit:
        rel = os.path.relpath(path, ROOT)
        print(f"WARNING: {country.upper()} register {rel} is "
              f"{age} days old (dated {d.isoformat()}, limit {limit}). Using it anyway — "
              f"old is not missing. To refresh: download from {register_source(country)} "
              f"and rename the downloaded file to {rel}.")


def _require(country, path):
    if not os.path.exists(path):
        rel = os.path.relpath(path, ROOT)
        raise RegisterError(
            f"{country.upper()} sponsor register not found at expected path: {rel}\n"
            f"  Download it from: {register_source(country)}\n"
            f"  then rename the downloaded file to {rel} "
            f"(GOV.UK/IND ship a dated filename such as "
            f"'SP_-_Worker_and_Temporary_Worker_Web_Register_-_YYYY-MM-DD.csv').\n"
            f"  The run is stopping rather than continuing with 'not checked'."
        )


def _load_uk(path):
    """GOV.UK register CSV -> (by_legal, alias_map). Parsing lives in check_sponsors so the
    matcher and the loader never drift."""
    import check_sponsors  # local import: avoids a hard import cycle at module load
    return check_sponsors.parse_uk_register(path)


def _load_nl(path):
    """IND register CSV (organisation,kvk) -> (by_legal, alias_map). Importing
    check_sponsors_nl applies the Dutch legal-suffix noise (B.V./N.V./Holding) to the
    shared normaliser before we build aliases."""
    import check_sponsors as uk
    import check_sponsors_nl  # noqa: F401  (import applies NL suffix noise to uk.SUFFIX_NOISE)
    by_legal, alias_map = {}, defaultdict(set)
    with open(path, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            name = (r.get("organisation") or "").strip()
            if not name:
                continue
            kvk = (r.get("kvk") or "").strip()
            legal = f"{name} (KvK {kvk})" if kvk else name
            by_legal[legal] = {"legal": legal, "rating": "", "worker": True}
            for k in uk.aliases(name):
                alias_map[k].add(legal)
    return by_legal, alias_map


_LOADERS = {"uk": _load_uk, "nl": _load_nl}


def load_register(country, path=None):
    """Load a country's sponsor register into (by_legal, alias_map).

    `path` overrides the configured location (for tests / ad-hoc files); otherwise the
    fixed path from config/registers.yaml is used. Raises RegisterError if the file is
    missing; warns (does not fail) if it is stale.
    """
    country = country.lower()
    if country not in _LOADERS:
        raise RegisterError(f"No loader for country {country!r}. Known: {sorted(_LOADERS)}.")
    p = path or register_path(country)
    _require(country, p)
    _warn_if_stale(country, p)
    return _LOADERS[country](p)


def register_meta(country, path=None):
    """Non-raising summary for preflight: (ok, path, rows, file_date, error).
    rows is the licensed-organisation count when the file loads, else None."""
    p = path or register_path(country)
    rel = os.path.relpath(p, ROOT)
    if not os.path.exists(p):
        return (False, rel, None, None,
                f"missing (download from {register_source(country)})")
    try:
        by_legal, _ = load_register(country, p)
    except Exception as e:  # unreadable/malformed file: a real preflight failure
        return (False, rel, None, _file_date(p).isoformat(), str(e).splitlines()[0])
    return (True, rel, len(by_legal), _file_date(p).isoformat(), "")

#!/usr/bin/env python3
"""
Register-loader guards (scripts/registers.py). Self-contained: builds tiny fixture CSVs in
a temp dir and loads them through load_register(country, path), so it needs no downloaded
register.

    python tests/test_registers.py

Covers: the loader reads both a UK (GOV.UK) and an NL (IND) register; MODAX resolves to a
licensed UK sponsor; Voyagr.com B.V. resolves to a recognised IND sponsor; a missing path
raises RegisterError (never a silent 'not checked').
"""
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import check_sponsors as uk       # noqa: E402
import registers                  # noqa: E402

R = []
def ok(c, m): R.append(bool(c)); print(("PASS " if c else "FAIL ") + m)


def write(path, text):
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


UK_CSV = (
    "Organisation Name,Town/City,County,Type & Rating,Route\n"
    "MODAX.com Limited,London,,Worker (A rating),Skilled Worker\n"
    "Pantryfoods Ltd t/a Dashly,London,,Worker (A rating),Skilled Worker\n"
)
NL_CSV = (
    "organisation,kvk\n"
    '"Voyagr.com B.V.",10000001\n'
    "Dashly,\n"
)

tmp = tempfile.mkdtemp(prefix="registers_test_")
uk_path = os.path.join(tmp, "uk_sponsor_register.csv")
nl_path = os.path.join(tmp, "ind_register.csv")
write(uk_path, UK_CSV)
write(nl_path, NL_CSV)

print("--- loader reads the UK register")
uk_by_legal, uk_alias = registers.load_register("uk", uk_path)
ok(len(uk_by_legal) >= 2, f"UK register loaded {len(uk_by_legal)} organisations")

print("--- loader reads the NL register")
nl_by_legal, nl_alias = registers.load_register("nl", nl_path)
ok(len(nl_by_legal) >= 2, f"NL register loaded {len(nl_by_legal)} organisations")

print("--- MODAX resolves to a licensed UK sponsor")
buckets = uk.build_buckets(uk_alias)
conf, rating, worker, shown = uk.match("MODAX", uk_by_legal, buckets, uk_alias)
ok(conf == "yes", f"MODAX verdict is 'yes': {conf}")
ok(worker == "yes", f"MODAX holds the Skilled Worker route: {worker}")

print("--- Voyagr.com B.V. resolves to a recognised IND sponsor")
nl_buckets = uk.build_buckets(nl_alias)
confB, _, _, shownB = uk.match("Voyagr.com", nl_by_legal, nl_buckets, nl_alias)
ok(confB == "yes", f"Voyagr.com verdict is 'yes': {confB}")
ok("Voyagr.com B.V." in shownB, f"matched entity shown: {shownB}")

print("--- a missing path raises RegisterError (no silent 'not checked')")
try:
    registers.load_register("uk", os.path.join(tmp, "does_not_exist.csv"))
    ok(False, "expected RegisterError, none raised")
except registers.RegisterError as e:
    ok("does_not_exist.csv" in str(e), f"error names the expected path: {str(e).splitlines()[0]}")

print("--- register_meta reports missing without raising")
good_ok, *_ = registers.register_meta("uk", uk_path)
miss_ok, _, _, _, err = registers.register_meta("uk", os.path.join(tmp, "nope.csv"))
ok(good_ok and not miss_ok and "missing" in err, "register_meta: OK for present, FAIL for missing")

print(f"\n{sum(R)}/{len(R)} passed")
sys.exit(0 if all(R) else 1)

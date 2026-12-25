#!/usr/bin/env python3
"""
Sponsor-matcher guards. Self-contained: builds a tiny synthetic IND-style register (names +
KvK), so it needs no cached data file.

    python tests/test_sponsors.py

Covers the Voyagr.com regression: "Voyagr.com" must resolve to the recognised entity
"Voyagr.com B.V." as YES, not collapse to the token "voyagr" and read "uncertain".
"""
import os
import sys
from collections import defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import check_sponsors as uk            # noqa: E402
import check_sponsors_nl               # noqa: E402,F401  (applies NL suffix noise on import)

R = []
def ok(c, m): R.append(bool(c)); print(("PASS " if c else "FAIL ") + m)


def build(orgs):
    by_legal, alias_map = {}, defaultdict(set)
    for name, kvk in orgs:
        legal = f"{name} (KvK {kvk})" if kvk else name
        by_legal[legal] = {"legal": legal, "rating": "", "worker": True}
        for k in uk.aliases(name):
            alias_map[k].add(legal)
    return by_legal, alias_map, uk.build_buckets(alias_map)


REGISTER = [
    ("Voyagr.com B.V.", "10000001"),
    ("Voyagr.com Holding", "10000002"),
    ("Voyagr Holdings B.V.", "10000003"),
    ("Voyagr Experts B.V.", "10000004"),
    ("Dashly", ""),                       # unrelated recognised entity
]
by_legal, alias_map, buckets = build(REGISTER)

print("--- 'com' is no longer stripped")
ok(uk.norm("Voyagr.com") == "voyagr com", f"norm('Voyagr.com') = {uk.norm('Voyagr.com')!r}")

print("--- Voyagr.com resolves to Voyagr.com B.V. as recognised")
conf, rating, worker, shown = uk.match("Voyagr.com", by_legal, buckets, alias_map)
ok(conf == "yes", f"verdict is 'yes' (was 'uncertain'): {conf}")
ok("Voyagr.com B.V. (KvK 10000001)" in shown, f"matched entity shown: {shown}")

print("--- unrelated name does not match")
conf2, *_ = uk.match("Spacely Sprockets", by_legal, buckets, alias_map)
ok(conf2 == "no", f"unknown company => 'no': {conf2}")

print("--- TMR brand alias resolves to Thorne Mason Reid (licensed)")
wtw_reg = [("Thorne Limited, trading as Thorne Mason Reid plc", "00123"),
           ("Towers Watson Limited", "00456"), ("Dashly", "")]
bl, am, bk = build(wtw_reg)
cW, *_rest, shownW = uk.match("TMR", bl, bk, am)
ok(cW == "yes", f"TMR resolves to recognised: {cW}")
ok("Thorne Mason Reid" in shownW, f"matched entity shown: {shownW}")

print("--- a plain single exact brand still yes")
conf3, *_ = uk.match("Dashly", by_legal, buckets, alias_map)
ok(conf3 == "yes", f"Dashly => 'yes': {conf3}")

print("--- group-licensed: employing entity absent, same-address holding IS licensed")
gl_reg = [("Scarlet Global Holdings Ltd", ""), ("Dashly", "")]   # NB entity deliberately absent
blg, amg, bkg = build(gl_reg)
cG, rG, wG, shownG = uk.match("scarlet", blg, bkg, amg)       # 'scarlet' -> GROUP_LICENSED parent
ok(cG == "group-licensed", f"'scarlet' => 'group-licensed' (was uncertain/no): {cG}")
ok("Scarlet Global Holdings" in shownG, f"parent shown: {shownG}")
# The exact employing entity must still read 'no' -- it is not itself on the register.
cN, *_ = uk.match("Scarlet NB UK Ltd", blg, bkg, amg)
ok(cN == "no", f"'Scarlet NB UK Ltd' => 'no' (entity not listed): {cN}")

# ── brand -> legal-entity alias map (config/sponsor_aliases.json) ──
print("--- trading names resolve through config/sponsor_aliases.json")
alias_reg = [("Just Dine Holding Limited", ""), ("Lunch Larder Ltd t/a Just Dine for Business", ""),
             ("Cobaltix UK PLC", ""), ("Just Partners plc", ""), ("Dashly", "")]
bl2, am2, bk2 = build(alias_reg)
for brand, legal in (("Just Dine Takeaway.com", "Just Dine Holding Limited"),
                     ("Just Dine Takeaway", "Just Dine Holding Limited"),
                     ("Cobaltix Invent", "Cobaltix UK PLC")):
    c, _r, _w, shown = uk.match(brand, bl2, bk2, am2)
    ok(c == "yes" and legal in shown and "sponsor_aliases" in shown, f"{brand!r} -> {legal}: {c} / {shown}")
ok(uk.COMPANY_ALIASES.get("tmr") == "thorne mason reid", "TMR alias kept after the move to config")

print("--- near matches: not on register under the brand, likely legal entity listed")
nm = uk.near_matches("Cobaltix Engineering", bl2, bk2, am2)
ok(nm == ["Cobaltix UK PLC"], f"'Cobaltix Engineering' near -> {nm}")
nm = uk.near_matches("Just Dine Something", bl2, bk2, am2)
ok(nm and nm[0] in ("Just Dine Holding Limited", "Lunch Larder Ltd t/a Just Dine for Business")
   and "Dashly" not in nm, f"'Just Dine Something' near -> {nm}")
ok(uk.near_matches("Cobaltix Invent Studio X", bl2, bk2, am2) == ["Cobaltix UK PLC"],
   "a one-word legal name inside a longer brand is a near match")
bl4, am4, bk4 = build([("Aaha Foods Ltd T/A Reddys Eat in and Takeaway", ""), ("Just Dine Holding Limited", "")])
ok(uk.near_matches("Just Dine Takeaway", bl4, bk4, am4) == ["Just Dine Holding Limited"],
   "the brand's first word must be shared (no 'Reddys Eat in and Takeaway')")
ok(uk.near_matches("Ymir", bl2, bk2, am2) == [], "no near match for an unrelated name")
ok(uk.near_matches("AI Solutions", bl2, bk2, am2) == [], "generic-only name gets no near match")
noise_reg = [("Tempest Polo Team", ""), ("Summit view home improvments ltd", ""), ("Vantage Global Prime LLP", "")]
bl3, am3, bk3 = build(noise_reg)
ok(uk.near_matches("Gale Vane Partners", bl3, bk3, am3) == [], "one shared word is not a near match")
bl7, am7, bk7 = build([("Anson Care Services Limited", ""), ("NK Computer Services Limited", "")])
ok(uk.near_matches("Anson McCade", bl7, bk7, am7) == [] and uk.near_matches("Computer Futures", bl7, bk7, am7) == [],
   "generic words on the register side still count against a shorter-form match")
bl6, am6, bk6 = build([("Huxley Estates Limited", ""), ("Huxley Construction Limited", "")])
ok(uk.near_matches("Huxley Associates", bl6, bk6, am6) == [],
   "a one-word brand needs the bare legal name, not 'Huxley Estates'")
ok(uk.near_matches("Summit View Global", bl3, bk3, am3) == [], "two extra register words is not a near match")
bl5, am5, bk5 = build([("Vantage RE Ltd", ""), ("Vantage Media Limited", ""), ("Vantage Trading Ltd", "")])
ok(uk.near_matches("Summit View Global", bl5, bk5, am5) == [],
   "a common head word shared by many entities is not a near match")

# ── Northern Ireland is UK: 'ireland' in the non-UK hints must not catch it (Belfast case) ──
import config  # noqa: E402
UKH, NONUK = config.sponsor_check_hints()
for loc in ("Belfast, Northern Ireland, United Kingdom", "Belfast", "Derry, Northern Ireland"):
    ok(uk.looks_uk(loc, UKH, NONUK), f"{loc!r} gets the UK register check")
for loc in ("Dublin, Ireland", "Cork, Ireland", "Amsterdam, Netherlands"):
    ok(not uk.looks_uk(loc, UKH, NONUK), f"{loc!r} is non-UK")

# ── KLMeridian brand variants -> its one register entity (first live shortlist, 2026-12-24) ──
jpm_bl, jpm_am, jpm_bk = build([("KLMeridian Trust Bank, National Association", ""), ("Meridian Halden UK Limited", "")])
for brand in ("KLMeridianTrust", "KL Meridian Trust", "KLMeridian Trust", "KL Meridian", "K.L. Meridian"):
    lic, *_r, shown = uk.match(brand, jpm_bl, jpm_bk, jpm_am)
    ok(lic == "yes" and "KLMeridian Trust Bank" in shown, f"{brand!r} -> KLMeridian Trust Bank, N.A.: {lic} {shown}")
lic, *_r, shown = uk.match("Meridian Halden", jpm_bl, jpm_bk, jpm_am)
ok("KLMeridian" not in (shown or ""), "Meridian Halden is not aliased to KLMeridian")

# ── intermediary posts: check the employer the JD names, not the agency (Bridgehire case) ──
ok(uk.sponsor_target({"company": "Bridgehire", "description":
    "Bridgehire is collaborating with Nimbus Robotics to connect them with talent."})
   == (True, "Nimbus Robotics"), "Bridgehire post is checked under Nimbus Robotics")
ok(uk.sponsor_target({"company": "RemoteStar", "description": "Build our backend."}) == (True, ""),
   "RemoteStar post with no named employer -> uncertain")
ok(uk.sponsor_target({"company": "Quorix", "description": "Build quantum-safe AI."}) == (False, ""),
   "a direct employer is checked under its own name")

print(f"\n{sum(R)}/{len(R)} passed")
sys.exit(0 if all(R) else 1)

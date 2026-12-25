#!/usr/bin/env python3
"""
Duplicate-matching guards for common.match_keys: normalised company + canonical city +
ATS job-id. Covers the two regressions we hit -- Scarlet ('London Office' vs 'London, UK',
different company casing) and Voyagr.com ('Amsterdam Campus' vs 'Amsterdam', different URLs)
-- plus ATS job-id canonicalisation and the must-NOT-merge cases.

    python tests/test_dedupe.py
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
os.chdir(ROOT)
import common  # noqa: E402

R = []
def ok(c, m): R.append(bool(c)); print(("PASS " if c else "FAIL ") + m)


def would_merge(a, b):
    """True if b would join a's group (b.lookup hits a.register) or vice-versa."""
    la, ra = common.match_keys(a)
    lb, rb = common.match_keys(b)
    return bool(set(lb) & set(ra)) or bool(set(la) & set(rb))


def row(role, company, location, url="", **extra):
    return common.annotate({"role": role, "company": company, "location": location,
                            "url": url, **extra})


print("--- norm_loc reduces site names to the city")
for raw, want in [("London Office", "london"), ("London, UK", "london"),
                  ("Amsterdam Campus", "amsterdam"), ("London Area", "london"),
                  ("Greater Manchester", "manchester"), ("New York City", "new york city"),
                  ("San Francisco, CA", "san francisco"),
                  ("London (hybrid)", "london"), ("London, Hybrid", "london"),
                  ("London Hybrid", "london"), ("Remote", "remote")]:
    ok(common.norm_loc(raw) == want, f"norm_loc({raw!r}) == {want!r} (got {common.norm_loc(raw)!r})")

print("\n--- Adlumen: 'London (hybrid)' (tracker) vs 'London' (ATS pull) -> merge")
q1 = row("Machine Learning Engineer", "Adlumen", "London (hybrid)",
         "https://jobs.ashbyhq.com/adlumen/c7c68a81-tracker")
q2 = row("Machine Learning Engineer", "Adlumen", "London",
         "https://jobs.ashbyhq.com/adlumen/9dff-different-uuid")
ok(would_merge(q1, q2), "Adlumen ML Eng: 'London (hybrid)' and 'London' merge on role+company+city")

print("\n--- Scarlet: casing + 'London Office' vs 'London, UK' -> merge")
s1 = row("Machine Learning Engineer", "scarlet", "London Office",
         "https://scarlet.example/careers/ml-1")
s2 = row("Machine Learning Engineer", "Scarlet", "London, UK",
         "https://www.adzuna.co.uk/jobs/details/999")
ok(would_merge(s1, s2), "two Scarlet rows merge")

print("\n--- Voyagr.com: 'Amsterdam Campus' vs 'Amsterdam', different URLs -> merge")
b1 = row("Machine Learning Engineer II", "Voyagr.com", "Amsterdam Campus",
         "https://jobs.voyagr.com/careers-home/jobs/28789?utm_source=freehire.me")
b2 = row("Machine Learning Engineer II", "Voyagr.com", "Amsterdam",
         "https://jobs.voyagr.com/voyagr/jobs/28789")
ok(would_merge(b1, b2), "two Voyagr.com rows merge (via company + city)")

print("\n--- ATS job-id canonicalisation (same id, different URL dressing) -> merge")
a1 = row("Data Scientist", "Acme", "Remote",
         "https://jobs.ashbyhq.com/acme/bd117c7e-ca88-4371-8cfb-dbfb15d5d5da?utm_source=freehire.me")
a2 = row("Totally Different Title", "Acme Ltd", "London",
         "https://jobs.ashbyhq.com/acme/bd117c7e-ca88-4371-8cfb-dbfb15d5d5da")
ok(would_merge(a1, a2), "same Ashby UUID merges regardless of other fields")
g1 = row("AI Engineer", "Anthropic", "London, UK",
         "https://job-boards.greenhouse.io/anthropic/jobs/5445760008?utm_source=freehire.me")
g2 = row("AI Engineer", "Anthropic", "London",
         "https://boards.greenhouse.io/anthropic/jobs/5445760008")
ok(would_merge(g1, g2), "same Greenhouse org+id merges across host variants")
w1 = row("AI Native SW Engineer", "Corvane", "Dublin",
         "https://corvane.wd103.myworkdayjobs.com/en-US/corvanecareers/job/Dublin/AI-Native-SW-Engineer_R00345737")
w2 = row("AI Native SW Engineer", "Corvane", "Dublin, Ireland",
         "https://corvane.wd3.myworkdayjobs.com/corvanecareers/job/Dublin/AI-Native-SW-Engineer_R00345737")
ok(would_merge(w1, w2), "same Workday tenant+req merges across host variants")

print("\n--- must NOT merge: different cities, different companies, different Greenhouse orgs")
ok(not would_merge(row("Machine Learning Engineer", "Scarlet", "London"),
                   row("Machine Learning Engineer", "Scarlet", "Belfast")),
   "London vs Belfast stay distinct")
ok(not would_merge(row("AI Engineer", "Acme", "London"),
                   row("AI Engineer", "Globex", "London")),
   "different companies stay distinct")
ok(not would_merge(row("AI Engineer", "Acme", "London", "https://boards.greenhouse.io/acme/jobs/111"),
                   row("AI Engineer", "Globex", "London", "https://boards.greenhouse.io/globex/jobs/111")),
   "same Greenhouse job number at different orgs stays distinct")

print("--- tracker aliases: reposts of an actioned job drop like the original")
import csv, json, tempfile  # noqa: E402
with tempfile.TemporaryDirectory() as tmp:
    tr, al = os.path.join(tmp, "tracker.csv"), os.path.join(tmp, "aliases.json")
    def write_tracker(status):
        with open(tr, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=["role", "company", "location", "status", "source_url"])
            w.writeheader()
            w.writerow({"role": "Backend Engineer - CX", "company": "Swapsy (Craftly)",
                        "location": "London, UK", "status": status,
                        "source_url": "https://craftly.wd5.myworkdayjobs.com/x/JR1234"})
    repost = row("Backend engineer in customer support", "Swapsy", "London, United Kingdom",
                 "https://uk.whatjobs.com/pub_api__cpl__1")
    json.dump({"aliases": [{"tracker": {"role": "Backend Engineer - CX", "company": "Swapsy (Craftly)",
                                        "location": "London, UK"},
                            "listings": [{"role": repost["role"], "company": repost["company"],
                                          "location": repost["location"], "url": repost["url"]}]}]},
              open(al, "w"))
    write_tracker("Applied")
    hits = lambda: any(i in common.tracker_identities(tr, al) for i in common.identities(repost))
    ok(not any(i in common.tracker_identities(tr, None) for i in common.identities(repost)),
       "without the alias the repost is NOT caught (title/company differ)")
    ok(hits(), "with the alias the repost IS caught while the parent is Applied")
    write_tracker("to review")
    ok(not hits(), "alias is inert when the parent row is not actioned")
    other = row("Backend Engineer - AI-Driven CX & Disputes", "Swapsy Limited - Nova",
                "London, United Kingdom", "https://uk.whatjobs.com/pub_api__cpl__2")
    write_tracker("Applied")
    ok(not any(i in common.tracker_identities(tr, al) for i in common.identities(other)),
       "a listing NOT in the alias list is unaffected")

print("--- every alias in config/tracker_aliases.json names a real tracker row")
real = os.path.join(ROOT, "pipeline", "tracker.csv")
if os.path.exists(real):
    rows = {common._rcl(r) for r in csv.DictReader(open(real, encoding="utf-8"))}
    for a in json.load(open(common.ALIASES_PATH, encoding="utf-8"))["aliases"]:
        t = a["tracker"]
        ok(common._rcl(t) in rows, f"alias parent exists: {t['role']} | {t['company']} | {t['location']}")
else:
    print("   (no pipeline/tracker.csv here; skipping the parent-exists check)")

print(f"\n{sum(R)}/{len(R)} passed")
sys.exit(0 if all(R) else 1)

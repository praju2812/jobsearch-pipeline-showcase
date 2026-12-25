#!/usr/bin/env python3
"""
Post-pull filter guards. Currently: the paid_training exclusion that drops "AI traineeship"
course-seller adverts (ITOL Recruit etc.) while keeping genuine graduate-trainee JOBS.

    python tests/test_filters.py
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
os.chdir(ROOT)
import config  # noqa: E402

# These guards cover the market and residence rules for every market, so they pin the NL/DE/LU
# toggles on instead of following config/search.json, where those markets are OFF.
for _m in ("netherlands", "germany", "luxembourg"):
    config.load()["locations"][_m]["enabled"] = True
import common  # noqa: E402

R = []
def ok(c, m): R.append(bool(c)); print(("PASS " if c else "FAIL ") + m)

# A course-seller advert (the ITOL "Trainee AI Engineer – No Experience Needed" case).
itol = ("Trainee AI Engineer - No Experience Needed. Future-proof your career in Artificial "
        "Intelligence starting today. ITOL Recruit's AI Traineeship is designed to get you into "
        "one of the fastest-growing industries with zero experience required. Train online at "
        "your own pace and land your first role.")
r = common.annotate({"role": "Trainee AI Engineer", "description": itol, "location": "London, UK"})
ok(common.drop_reason(r) == "description: paid_training",
   f"ITOL traineeship advert dropped -> {common.drop_reason(r)!r}")

# A GENUINE graduate-trainee job must NOT be dropped by this rule.
northgate = ("Over the course of this 12-month Data Science Graduate programme you will develop "
           "deep technical expertise. To apply you will need a 2:1 in a STEM subject. We will "
           "reward you with a starting salary of 52,000.")
r2 = common.annotate({"role": "Graduate Trainee - Data Science", "description": northgate,
                      "location": "London, United Kingdom"})
ok(common.drop_reason(r2) != "description: paid_training",
   f"genuine Northgate Graduate Trainee kept -> {common.drop_reason(r2)!r}")

# A normal AI engineer JD is unaffected.
r3 = common.annotate({"role": "AI Engineer", "description": "Build RAG systems in Python.",
                      "location": "London, UK"})
ok(common.drop_reason(r3) == "", f"normal JD kept -> {common.drop_reason(r3)!r}")

# ── Diff A: contract / IR35 / day-rate (bucket A) + salaried fixed-term (bucket B) ──
def ft(title, desc, loc="London, UK", **extra):
    return common.annotate({"role": title, "description": desc, "location": loc, **extra})

# Bucket A: IR35 / day rate -> dropped as 'contract'.
r = ft("AI Engineer", "Outside IR35. A day rate of £450 per day. Rolling engagement.")
ok(common.drop_reason(r) == "contract", f"IR35/day-rate dropped -> {common.drop_reason(r)!r}")

# Makers Foundry exception: 'day rate OR a long term permanent employment contract' -> kept.
r = ft("AI software Engineer",
       "Flexible working by mutual agreement, with a competitive day rate; or a long term "
       "permanent employment contract with shares as part of the package.")
ok(common.drop_reason(r) == "", f"day-rate-or-permanent kept -> {common.drop_reason(r)!r}")

# ── D3 (2026-12-24): fixed-term EMPLOYMENT is kept and labelled FTC; contractors still drop ──
BEN = " Benefits: 25 days annual leave, pension and private medical."

# Explicit fixed-term wording -> kept as FTC, whatever the register says or the term length.
r = ft("Machine Learning Engineer", "This is a 12-month fixed-term contract.", sponsor_licensed="yes")
ok(common.drop_reason(r) == "" and common.contract_class(r) == "ftc", f"12m FTC kept -> {common.drop_reason(r)!r}")
ok(common.ftc_label(r) == "FTC 12m", f"12m FTC label -> {common.ftc_label(r)!r}")
ok(common.fixed_term_note(r) == "FTC: 12 months, ends by EMI start 2028-01; extension not guaranteed",
   f"12m FTC note -> {common.fixed_term_note(r)!r}")
r = ft("Machine Learning Engineer", "An 18-month fixed-term contract (maternity cover).", sponsor_licensed="no")
ok(common.drop_reason(r) == "" and common.ftc_label(r) == "FTC 18m", f"18m FTC unlicensed kept -> {common.drop_reason(r)!r}")
ok(common.fixed_term_note(r) == "FTC: 18 months; extension not guaranteed", f"18m note -> {common.fixed_term_note(r)!r}")
r = ft("Data Scientist", "Fixed-term maternity cover for our analytics team.", sponsor_licensed="yes")
ok(common.drop_reason(r) == "" and common.ftc_label(r) == "FTC", f"FTC no length kept -> {common.ftc_label(r)!r}")
r = ft("Platform Engineer - Fix-Term contract", "Join our platform team.")
ok(common.ftc_label(r) == "FTC", f"'Fix-Term' title -> {common.ftc_label(r)!r}")
r = ft("Data Scientist (FTC)", "Join our analytics team.")
ok(common.ftc_label(r) == "FTC", f"FTC in title -> {common.ftc_label(r)!r}")

# Ambiguous contract wording: FTC only with an employee benefit, otherwise dropped.
r = ft("AI Engineer", "12-month contract building RAG services in Python." + BEN)
ok(common.drop_reason(r) == "" and common.ftc_label(r) == "FTC 12m", f"12m contract + benefits = FTC -> {common.drop_reason(r)!r}")
r = ft("AI Engineer (Contract)", "Build RAG services in Python." + BEN)
ok(common.contract_class(r) == "ftc", f"(Contract) title + benefits = FTC -> {common.contract_class(r)!r}")
r = ft("AI Engineer", "Job type: Contract. Build RAG services in Python." + BEN)
ok(common.contract_class(r) == "ftc", f"Type: Contract + benefits = FTC -> {common.contract_class(r)!r}")
r = ft("AI Engineer", "12-month contract building RAG services in Python. Hybrid, London.")
ok(common.drop_reason(r) == "contract: no employee benefits stated", f"12m contract no benefits dropped -> {common.drop_reason(r)!r}")
r = ft("AI Engineer (Contract)", "Build RAG services in Python.")
ok(common.drop_reason(r) == "contract: no employee benefits stated", f"(Contract) title no benefits dropped -> {common.drop_reason(r)!r}")

# Contractor signals always win over FTC wording and benefits.
r = ft("AI Engineer", "12-month contract, outside IR35, £550 per day." + BEN)
ok(common.drop_reason(r) == "contract", f"IR35 + benefits still contract -> {common.drop_reason(r)!r}")
r = ft("AI Engineer", "Fixed-term 6 month engagement via an umbrella company.")
ok(common.drop_reason(r) == "contract", f"FTC wording + umbrella = contract -> {common.drop_reason(r)!r}")
r = ft("ML Engineer", "Engaged on a self-employed basis for 6 months.")
ok(common.drop_reason(r) == "contract", f"self-employed dropped -> {common.drop_reason(r)!r}")
r = ft("ML Engineer", "Paid through your own limited company. 3 months.")
ok(common.drop_reason(r) == "contract", f"limited company dropped -> {common.drop_reason(r)!r}")
r = ft("Freelance ML Engineer", "Build models." + BEN)
ok(common.drop_reason(r) == "contract", f"freelance title dropped -> {common.drop_reason(r)!r}")
r = ft("AI Engineer", "Contract role, £45 per hour. Build RAG.")
ok(common.drop_reason(r) == "contract", f"hourly contract dropped -> {common.drop_reason(r)!r}")

# Words that are not a contract at all.
r = ft("AI Engineer", "You will liaise with the main contractor and manage our contracts database." + BEN)
ok(common.contract_class(r) == "", f"'contractor'/'contracts' in prose not a contract -> {common.contract_class(r)!r}")
r = ft("AI Engineer", "Our customers include self-employed tradespeople and small firms." + BEN)
ok(common.drop_reason(r) == "", f"'self-employed' customers not a contract -> {common.drop_reason(r)!r}")

# 'permanent employment contract' must NOT be matched as contract or fixed-term.
r = ft("AI Engineer", "You will be offered a permanent employment contract. Build RAG in Python.")
ok(common.drop_reason(r) == "", f"permanent employment contract kept -> {common.drop_reason(r)!r}")

# 'Full-time' alone must NOT exempt a contract ad -- only 'permanent' does.
r = ft("AI Engineer", "Full-time, 6-month contract, outside IR35. Python and AWS.")
ok(common.drop_reason(r) == "contract", f"full-time contract still dropped -> {common.drop_reason(r)!r}")

# 'permanent' DOES exempt the day-rate-or-permanent case.
r = ft("AI Engineer", "We offer a day rate, or a permanent employment contract. Build RAG.")
ok(common.drop_reason(r) == "", f"day-rate-or-permanent kept -> {common.drop_reason(r)!r}")

# ── Diff B: '(PAYE)' in the TITLE is a contract signal (Huawei case) ──
r = ft("Software Research Engineer(PAYE)", "Great R&D team. Build systems in Python.",
       loc="Edinburgh, Scotland, United Kingdom")
ok(common.drop_reason(r) == "contract", f"(PAYE) title dropped -> {common.drop_reason(r)!r}")
# ...but 'PAYE' mentioned only in a permanent JD body must NOT drop (title-only rule).
r = ft("AI Engineer", "Permanent role; salary paid monthly via PAYE. Build RAG in Python.")
ok(common.drop_reason(r) == "", f"PAYE-in-body permanent kept -> {common.drop_reason(r)!r}")

# ── Diff C: market gate -- keep target markets & unknown towns, drop foreign countries ──
def md(loc):
    return common.drop_reason(common.annotate({"role": "AI Engineer",
        "description": "Build RAG in Python.", "location": loc}))
# Foreign countries the freehire `countries` param leaked -> dropped.
for loc in ("Seoul, Korea", "Austria", "China", "Indonesia", "San Francisco, California, US",
            "Toronto, Ontario, CA", "Lisbon, PT"):
    ok(md(loc).startswith("market:"), f"foreign {loc!r} dropped -> {md(loc)!r}")
# India is a configured-but-DISABLED market -> dropped.
ok(md("Bangalore, India").startswith("market:"), f"disabled India dropped -> {md('Bangalore, India')!r}")
# Target markets + remote + UK/DE towns not in the keyword whitelist -> KEPT.
for loc in ("London, UK", "Amsterdam", "Dublin, Ireland", "Berlin, Germany", "Luxembourg",
            "Remote", "Oxford, Oxfordshire", "Nottingham", "Dusseldorf", "Sidcup, GB"):
    ok(md(loc) == "", f"in-market {loc!r} kept -> {md(loc)!r}")

# ── Diff D: VP / Vice President title exclusion (SlateRock VP AI/ML case) ──
r = ft("Vice President, Artificial Intelligence & Machine Learning Engineer", "Build models.",
       loc="Edinburgh, Scotland, United Kingdom")
ok(common.drop_reason(r) == "title: Vice President",
   f"'Vice President' title dropped -> {common.drop_reason(r)!r}")
r = ft("Machine Learning Engineer (VP)", "Build models.", loc="London, UK")
ok(common.drop_reason(r) == "title: VP", f"'(VP)' title dropped -> {common.drop_reason(r)!r}")
# whole-word only: 'VP' must not fire inside another word, and a plain IC title stays.
r = ft("MLOps Engineer", "Build models.", loc="London, UK")
ok(common.drop_reason(r) == "", f"'MLOps Engineer' kept (no false VP match) -> {common.drop_reason(r)!r}")

# ── Diff E: current-location hard-drop (Voyagr NL-residence case) ──
def cl(desc, loc="Amsterdam, Netherlands"):
    return common.drop_reason(ft("ML Engineer II", desc, loc=loc))

_voyagr = cl("We offer relocation assistance, therefore candidates must be currently based in "
              "the Netherlands in order to be considered.")
ok(_voyagr == "current-location: must be based in netherlands",
   f"Voyagr NL current-residence dropped -> {_voyagr!r}")
ok(cl("You must be based in Amsterdam; relocation support available.") == "",
   f"bare 'must be based' + relocation offered -> kept ({cl('must be based in Amsterdam; relocation support available.')!r})")
ok(cl("You must be based in Amsterdam. This role does not come with relocation assistance.")
   == "current-location: must be based in amsterdam",
   f"bare 'must be based' + no relocation -> dropped ({cl('must be based in Amsterdam. This role does not come with relocation assistance.')!r})")
ok(cl("Candidates must be currently based in the UK.", "London, UK") == "",
   f"UK current-residence kept -> {cl('must be currently based in the UK', 'London, UK')!r}")
_job_loc = cl("You'll be based in our Amsterdam office; relocation supported.")
ok(_job_loc == "", f"job location (no 'must currently', relocation offered) kept -> {_job_loc!r}")
ok(cl("Build RAG systems in Python.") == "", f"plain JD kept -> {cl('Build RAG systems in Python.')!r}")

# market_label: a named but unrecognised city is 'unknown', never silently UK (Stuttgart bug).
import config  # noqa: E402
for loc, want in [("Stuttgart", "unknown"), ("Stuttgart, Germany", "germany"),
                  ("London, UK", "uk"), ("Dublin, Ireland", "ireland"),
                  ("Amsterdam, Netherlands", "netherlands"), ("Remote", "uk"),
                  ("", "uk"), ("United Kingdom", "uk"), ("Zurich", "unknown"),
                  ("Toronto, ON", "unknown")]:
    ok(config.market_label(loc) == want,
       f"market_label({loc!r}) == {want!r} (got {config.market_label(loc)!r})")

# Row-aware: source country first, then location country, then keyword, else unknown-but-kept.
ok(config.market_label({"location": "Stuttgart, Germany", "source": "ats:greenhouse"}) == "germany",
   "ATS row 'Stuttgart, Germany' resolves to germany (location country)")
ok(config.market_label({"location": "Stuttgart", "src_country": "DE", "source": "ats:greenhouse"}) == "germany",
   "ATS row Stuttgart + src_country DE resolves to germany")
ok(config.market_label({"location": "Oxford", "src_country": "gb", "source": "adzuna"}) == "uk",
   "Adzuna gb row 'Oxford' resolves to uk (source country)")
_bare = config.market_label({"location": "Nowhereton", "src_country": "", "source": "freehire"})
ok(_bare == "unknown", f"bare unknown town stays 'unknown' (got {_bare!r})")
ok(common.drop_reason({"role": "ML Engineer", "location": "Nowhereton",
                       "description": "Build ML models in Python."}) == "",
   "unknown-town row is NOT dropped by the filter (kept, to be flagged by the re-filter)")

# ── "Associate" engineering titles are BACKUP (Goldman 'Core Engineering Associate', 2026-12-24) ──
for t in ["Core Engineering Associate", "Core Engineering - Associate", "Engineering Associate",
          "Associate, Software Engineering", "Associate - Platform Engineering",
          "Associate Software Engineer", "Core Engineering - Associate - Software Engineer"]:
    ok(common.role_family({"role": t}) == "BACKUP", f"{t!r} -> BACKUP")
for t in ["Civil Engineering Associate", "Mechanical Engineering Associate", "Sales Engineering Associate",
          "Associate Director", "Investment Banking Associate", "Associate Engineer"]:
    ok(common.role_family({"role": t}) != "BACKUP", f"{t!r} is not BACKUP")
ok(common.role_family({"role": "Associate Machine Learning Engineer"}) == "PRIMARY",
   "associate ML engineer stays PRIMARY")

# ── developer titles and ML graduate (probe 2026-12-24: these fell to OTHER) ──
for t in ["Backend Developer", "Back-end Developer", "Back End Developer", "Java Developer", "Java Engineer",
          "Python Developer", "Python Engineer",
          "Full Stack Developer", "Full-Stack Engineer", "Fullstack Developer", "Backend Engineer"]:
    ok(common.role_family({"role": t}) == "BACKUP", f"{t!r} -> BACKUP")
for t in ["Machine Learning Graduate", "ML Graduate", "Machine Learning Graduate 2027"]:
    ok(common.role_family({"role": t}) == "PRIMARY", f"{t!r} -> PRIMARY")
for t in ["JavaScript Developer", ".NET Developer", "Frontend Developer"]:
    ok(common.role_family({"role": t}) != "BACKUP", f"{t!r} is not BACKUP")

print(f"\n{sum(R)}/{len(R)} passed")
sys.exit(0 if all(R) else 1)

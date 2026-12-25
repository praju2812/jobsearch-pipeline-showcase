#!/usr/bin/env python3
"""
Prescore seniority signals:
- parse_salary_gbp / salary_penalty (Diff C): currency, k-notation, ranges, ranges_only.
- recruiter_penalty (Diff D): whole-word agency match ('Hays' must not hit 'Hayes').

    python tests/test_prescore.py
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
os.chdir(ROOT)
import config    # noqa: E402
import prescore  # noqa: E402

R = []
def ok(c, m): R.append(bool(c)); print(("PASS " if c else "FAIL ") + m)

def sal(s):  # a row with just a salary field
    return {"salary": s}

# ── Diff C: salary parsing ──
ok(prescore.parse_salary_gbp(sal("GBP 90000-120000")) == (90000, 120000),
   f"'GBP 90000-120000' -> {prescore.parse_salary_gbp(sal('GBP 90000-120000'))}")
ok(prescore.parse_salary_gbp(sal("£90k-£120k")) == (90000, 120000),
   f"'£90k-£120k' -> {prescore.parse_salary_gbp(sal('£90k-£120k'))}")
ok(prescore.parse_salary_gbp(sal("90K")) == (90000, 90000),
   f"'90K' -> {prescore.parse_salary_gbp(sal('90K'))}")
ok(prescore.parse_salary_gbp(sal("79588-79588")) == (79588, 79588),
   f"'79588-79588' -> {prescore.parse_salary_gbp(sal('79588-79588'))}")
ok(prescore.parse_salary_gbp(sal("€60,000")) == (None, None),
   f"'€60,000' -> None -> {prescore.parse_salary_gbp(sal('€60,000'))}")
ok(prescore.parse_salary_gbp(sal("£400/day")) == (None, None),
   f"'£400/day' -> None -> {prescore.parse_salary_gbp(sal('£400/day'))}")
ok(prescore.parse_salary_gbp(sal("")) == (None, None),
   f"empty -> None -> {prescore.parse_salary_gbp(sal(''))}")

# ── Diff C: salary_penalty honours the threshold and ranges_only ──
pcfg = config.load()["prescore"]
ok(prescore.salary_penalty(sal("GBP 90000-120000"), pcfg)[0] == pcfg["salary"]["penalty"],
   "real posted range >= £70k is penalised")
ok(prescore.salary_penalty(sal("79588-79588"), pcfg)[0] == 0,
   "single-value 79588-79588 is SPARED under ranges_only (Adzuna estimate)")
ok(prescore.salary_penalty(sal("GBP 50000-60000"), pcfg)[0] == 0,
   "below-threshold range is not penalised")

# ── Diff D: recruiter whole-word match ──
ok(prescore.recruiter_penalty({"company": "Hays Technology"}, pcfg)[0] == pcfg["recruiter_downrank"]["penalty"],
   "'Hays Technology' matches agency 'Hays'")
ok(prescore.recruiter_penalty({"company": "Hayes Engineering Ltd"}, pcfg)[0] == 0,
   "'Hayes' must NOT match agency 'Hays' (whole word)")
ok(prescore.recruiter_penalty({"company": "Banqo Bank"}, pcfg)[0] == 0,
   "a real employer is not flagged as a recruiter")

# ── recruiter list uses the full-name agency matcher (2026-12-24) ──
P = pcfg["recruiter_downrank"]["penalty"]
for co in ["Hays", "HAYS", "Hays Ltd", "Hays Specialist Recruitment Limited", "Huxley", "Huxley Associates",
           "Harnham", "Harnham - Data & Analytics Recruitment", "SThree", "SThree UK", "Michael Page Technology",
           "Damia Group Ltd", "83zero", "Spait Infotech"]:
    ok(prescore.recruiter_penalty({"company": co}, pcfg)[0] == P, f"{co!r} is downranked")
for co in ["Hays Bakery", "Huxley Estates", "Harnham Water Works", "Hayes Engineering Ltd"]:
    ok(prescore.recruiter_penalty({"company": co}, pcfg)[0] == 0, f"{co!r} is NOT downranked (single brand word)")

# ── primary language the candidate would be learning: -10, even past an "or equivalent" exemption ──
L = prescore.learning_patterns()
def plang(title, desc=""):
    return prescore.primary_learning_language({"role": title, "description": desc}, L)

ok(plang("Software Engineer - Golang", "Golang, or equivalent experience in another language.") == "Go",
   "Golang in the title (Brightwave case) -> Go")
ok(plang("Full Stack Engineer (Kotlin / JVM)", "Kotlin services on the JVM.") == "Kotlin", "Kotlin title -> Kotlin")
ok(plang("Rust Software Engineer") == "Rust", "Rust title -> Rust")
ok(plang("Backend Engineer", "We build in C# and .NET. C# experience required.") == ".NET/C#", "C# JD -> .NET/C#")
ok(plang("Backend Engineer", "Our stack is PHP and Laravel.") == "PHP/Laravel", "PHP JD -> PHP")
ok(plang("Backend Engineer", "Services in Go. You will write Go and some Python.") == "Go",
   "Go mentioned more than Python -> Go")
ok(plang("Frontend Engineer", "React and TypeScript.") == "TypeScript-only", "TypeScript, no Java/Python -> TypeScript-only")
ok(plang("Backend Engineer", "Java or Kotlin.") == "", "Java or Kotlin (tie) -> not primary")
ok(plang("Golang / Python Engineer", "Go and Python.") == "", "a known language in the title too -> not primary")
ok(plang("Full Stack Engineer", "Python backend, TypeScript frontend.") == "", "TypeScript beside Python -> not penalised")
ok(plang("Software Engineer", "Let's go! Java services. Go-to-market team.") == "", "English 'go' is not Go")
ok(plang("Machine Learning Engineer", "Python, PyTorch.") == "", "Python JD -> no penalty")

C = prescore.compiled()
base = {"role": "Software Engineer", "role_family": "BACKUP", "location": "London",
        "description": "Build REST APIs and microservices. " * 12}
s0 = prescore.score_row(dict(base), C)
s1 = prescore.score_row(dict(base, role="Software Engineer - Golang",
                             description=base["description"] + " Golang, or equivalent."), C)
ok(s0[0] != "" and s1[0] != "", "an 'or equivalent' Golang role still passes the pre-screen")
ok(int(s0[0]) - int(s1[0]) == config.load()["prescore"]["learning_language"]["penalty"] == 10,
   f"and scores 10 lower ({s0[0]} -> {s1[0]})")
ok("primary language Go (would be learning)" in s1[1], "fit_reason names the language")

print(f"\n{sum(R)}/{len(R)} passed")
sys.exit(0 if all(R) else 1)

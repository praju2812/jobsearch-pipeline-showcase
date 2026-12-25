---
name: find-jobs
description: Pull recent job postings and stage them for scoring. Sources write to the same pipeline/to_review.csv — Adzuna API (free), Reed (free, UK, direct employers only), freehire.me (free EU aggregator, covers Ireland), company ATS boards (free, Greenhouse/Lever/Ashby/Workday) and a public new-grad list. Use when the user says "find jobs", "pull today's roles", "scan company boards", "EU roles". Never scrape from a logged-in session or use anyone's LinkedIn cookies.
---

# find-jobs

All sources write the SAME columns to `pipeline/to_review.csv`, so scoring downstream
doesn't care which was used. Run any of them, then dedupe and summarise. To try the whole
chain without keys, run `python scripts/demo.py` (synthetic fixtures).

## Step 1 — preflight (always first)
`python pipeline/preflight.py`. It confirms the sponsor registers load from the fixed paths
in `config/registers.yaml`, printing each one's path, row count and date. If it exits
non-zero a register is missing — fetch it (`python scripts/download_register.py` for the UK)
before pulling. This is what stops sponsor status from silently becoming "not checked".

## Shortlist output (required, before presenting)
If a run ends with you presenting an apply-today / this-week shortlist, FIRST write it to
`pipeline/shortlist_<date>.md`, then present it — same contract as score-jobs: the verbatim
`**Visa and availability**` block (`config/candidate.json` → `visa_block`), a
`Score | Role | Company | Market | Sponsor` table, scores drawn from the latest
`pipeline/rubric_<date>.csv`, and a real register result on every UK row (never "not
checked"). The Stop hook `pipeline/check_shortlist.py` validates that file and scans your
chat message, so both must be clean.

## Source A — Adzuna (free)
`python scripts/adzuna_pull.py` (see its header for flags). Free tier ~1,000 calls/month;
the monthly budget is enforced from `config/search.json` → `adzuna` (warning at 80%, skipped
for the rest of the month at 100%, calls logged to `pipeline/adzuna_calls.csv`). `--scope`
controls breadth vs cost: `london` (daily) | `uk` (UK-wide, weekly) | `intl` | `all`.

## Source B — Reed (free, UK, direct employers only)
`python scripts/reed_pull.py` (`--days N`, `--dry-run`). Needs `REED_API_KEY` in `.env`.
Every search sends `postedByDirectEmployer=true`, and any employer on the `fit_rules.json`
agency list is dropped as a backstop. The full JD is fetched per new job (capped by
`reed.max_detail_calls`). When Reed gives the employer's own URL it replaces Reed's, so the
row dedupes against the same job from an ATS board.

## Source C — company ATS boards (free)
`python scripts/ats_pull.py` reads the PUBLIC JSON APIs that Greenhouse, Lever, Ashby and
Workday expose for an employer's own job board — no login, no cookies. It fills the gap where
a role is posted only on the employer's own board.
- Target companies live in `scripts/ats_companies.json` (the shipped file holds placeholders).
  Add `{"name": ..., "careers_url": "https://jobs.ashbyhq.com/<slug>"}`; the provider is
  detected from the host. To pin a JSON API behind a vanity page, add `"api"` + `"provider"`.
- `python scripts/ats_discover.py` probes public boards for licensed sponsors already in
  staging and writes `pipeline/ats_discovery_<date>.md`. It never edits
  `ats_companies.json`: the user picks which rows to add.
- Flags: `--days N`, `--any-title` / `--any-location` to widen the target filter.
- Provenance: a Python port of career-ops's ATS providers (MIT) — `scripts/ATS_ATTRIBUTION.md`.

## Source D — freehire.me (free, EU aggregator)
`python scripts/freehire_pull.py` queries freehire.me's public JSON API (no login/key). It
filters by ISO country, so it's the free way to cover **Ireland** (Adzuna doesn't index it).
Defaults to the enabled markets. Best-effort, no SLA — if the API is down it says so and
leaves to_review.csv alone.

## Source E — public new-grad list (free)
`python scripts/newgrad_pull.py` reads a public GitHub list of 2027 new-grad AI roles and
keeps rows in enabled markets. For postings on a public ATS it fetches the full JD, so the
clearance / nationality / language filters and start-date parsing see the real text. Rows
are annotated `is_grad_scheme` and `start_date`.

## Grad portals that block automation
Some graduate portals return HTTP 403 to automated clients. Don't try to get around that:
listings from them arrive through the candidate's own email alerts, are pasted into chat,
and are scored directly with the score-jobs rubric.

## Read the full JD before calling something a fit
Titles mislead both ways: an "AI Engineer" title can be a senior strategy/leadership post,
and a "Senior" title can ask for ~3 years. Judge on the JD's stated years and scope.

## Boundaries (CLAUDE.md rule 3)
- Never drive a logged-in browser; never use anyone's LinkedIn cookies.
- After any source: dedupe against `pipeline/tracker.csv`, drop roles already applied to or
  skipped, then summarise counts. Do NOT score here — that's `score-jobs`.
- Recommended before scoring: run `check-sponsors`.

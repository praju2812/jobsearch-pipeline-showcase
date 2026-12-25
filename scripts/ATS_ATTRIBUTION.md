# ATS pull — provenance & attribution

`scripts/ats_pull.py` (Source C: company ATS boards) is a **faithful Python port** of
the Greenhouse, Lever and Ashby provider modules from **career-ops**:

- Upstream: https://github.com/career-ops-hq/career-ops
- License: MIT
- Ported files: `providers/greenhouse.mjs`, `providers/lever.mjs`, `providers/ashby.mjs`,
  and the **core** of `providers/workday.mjs` (and the relevant logic from
  `providers/_http.mjs` and `providers/_html-to-text.mjs`).

## Workday — core-only port
`fetch_workday` in `ats_pull.py` ports Workday's CxS search path faithfully: endpoint
resolution (`api:`/`careers_url` → `/wday/cxs/{tenant}/{site}/jobs`), the browser-header
POST (some Workday tenants sit behind bot protection), pagination, response parsing
(title/externalPath→url/locationsText/postedOn), and the requisition-ID dedup idea. It
runs a small set of `searchText` terms per tenant to stay targeted and bounded.
**Deliberately NOT ported** (career-ops has them; not needed for filtered queries):
facet-splitting past Workday's ~2000 offset ceiling, and the per-job detail request that
resolves a "N locations" multi-location placeholder. Tenant URLs are per-company and not
guessable (`<tenant>.wdN.myworkdayjobs.com/<site>`) — add verified ones to
`ats_companies.json` (the showcase ships placeholder entries only).

## What was ported (kept faithful)
- The public JSON endpoint each provider hits, and the URL-derivation from a
  `careers_url` (e.g. `jobs.ashbyhq.com/<slug>` → the posting-api endpoint).
- The per-provider **host allowlists** and the HTTPS-only + **no-redirect** SSRF guard
  (career-ops's `redirect:'error'`), so a server-side 3xx can't bounce the request off
  the allowlist.
- Field mapping to the normalized job shape (`title/url/company/location/description`),
  including Greenhouse `content=true` + double-decoded HTML, Greenhouse `/offices`
  work-model enrichment, Lever `allLocations` folding, and Ashby `secondaryLocations` +
  `workplaceType` "Remote" handling and annualized compensation.
- A bounded retry (429/5xx/network) with backoff, mirroring `_http.mjs`'s `withRetry`.

## What is NOT the upstream code
This is a reimplementation, not a copy: the upstream scanner is Node ESM with its own
registry, DNS-guard and config layers. This port is dependency-free Python (stdlib
only) so it runs in this project's toolchain, and it writes into this project's
`pipeline/to_review.csv` schema and reuses this project's merge/dedupe helpers
(identical to `adzuna_pull.py` / `freehire_pull.py`).

## Boundary compliance (CLAUDE.md rule 3)
These are **first-party employer APIs** — no login, no cookies, no LinkedIn. Same
category as Adzuna. It does not reach grad portals that block automation (Bright
Network / targetjobs / Gradcracker → 403); those still arrive via email alerts.

## Upstream licence notice

The career-ops code this port is derived from is distributed under the MIT License.
Its copyright and permission notice, reproduced as the licence requires:

```
MIT License

Copyright (c) 2026 Santiago Fernández de Valderrama

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

This repo's own `LICENSE` (MIT) covers everything else.

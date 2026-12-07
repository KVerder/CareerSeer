# CareerSeer

**From a CV to a verified, explained shortlist of job opportunities: deterministic, private, and network-aware.**

> **Status: design phase.** No code runs yet. Start with the [design document](docs/design.md); progress is tracked in [JOBLIST.md](JOBLIST.md).

## What it will do

CareerSeer reads your CV and a preferences file and runs five stages:

| Stage | What happens |
|---|---|
| **1. Research** | Builds a keyword list from your CV and preferences, then collects open roles from job-board APIs, aggregators, employers' own applicant-tracking systems (Greenhouse, Lever, Ashby, …) and a keyword-driven web search. |
| **2. Verification** | Checks every posting is still open, merges duplicates, and keeps a fact only if a verbatim quote in a stored source supports it. |
| **3. Scoring** | Applies a transparent, configurable formula. Every score breaks down into named contributions. |
| **4. Clustering** | Groups roles into families (a "market map") with community detection. |
| **5. Identification** | Uses network betweenness to find *bridge roles*: openings that sit between your own skill areas, where a broad profile is hardest to replace. |

## Principles

- **Facts have provenance.** Every fact links to the source document it came from.
- **Deterministic.** The same inputs and snapshot give the same outputs, on any OS.
- **Judgement is data.** Weights, rules and overrides live in validated YAML, not in code.
- **Private by default.** Your CV, preferences and contacts stay in a local, git-ignored workspace. This repository holds only code, docs and a fictional example profile.
- **Respectful of platform terms.** No direct scraping of LinkedIn, Glassdoor or Indeed. See [design §9.3](docs/design.md#93-platform-access-policy-linkedin-glassdoor-indeed).

## Licence

[MIT](LICENSE)

# CareerSeer job list

Legend: `[x]` done · `[~]` in progress · `[ ]` to do. References point to [docs/design.md](docs/design.md).

## M0: Design
- [x] Create public repository `KVerder/CareerSeer`
- [x] Design document v0.1 (`docs/design.md`)
- [x] Confirm platform API status (LinkedIn, Glassdoor, Indeed: no public job-search APIs) → D-1, §9.3
- [ ] Owner review of the design document
- [ ] Owner answers open questions Q1–Q7 (§27)
- [ ] Freeze v1.0 scope → design document v1.0

## M1: Foundations
- [ ] `pyproject.toml`, `uv.lock`, `src/` layout, Python 3.12–3.13
- [ ] ruff, `mypy --strict`, import-linter contracts (scoring may not import relationship data, D-8), pre-commit, gitleaks
- [ ] CI: GitHub Actions, Ubuntu + Windows × Python 3.12 + 3.13
- [ ] `RunContext`: run clock, seeded RNG namespaces; banned-API lint rules (§15)
- [ ] Canonical JSON writer and artifact hashing (§7)
- [ ] Content-addressed store, append-only index, run manifest (§16)
- [ ] HTTP gateway: secret redaction, rate limits, robots.txt, retries, budgets, record/replay, offline mode (§6.2, §20)
- [ ] Stage runner with fingerprints and memoisation
- [ ] CLI skeleton: `init`, `config check`, `status`
- [ ] Determinism test harness (§15)

## M2: Profile and keyword lock
- [ ] CV text extraction: Markdown, TXT, PDF, DOCX (FR-1)
- [ ] Preferences schema and strict loader: unknown and duplicate keys are errors (§17)
- [ ] Pinned ESCO v1.2 reference data and Aho–Corasick matcher (§8.2)
- [ ] YAKE keyphrases; skill-area grouping
- [ ] `keywords build | review | lock`; stale-lock warning
- [ ] Query planner and `plan` dry run with cost table (FR-3)
- [ ] Fictional example profile in `examples/profile/`

## M3: Research, Tier A
- [ ] Source interface, policy registry, shared normaliser (§9.1)
- [ ] ATS adapters: Greenhouse, Lever, Ashby, SmartRecruiters, Workable, Recruitee, Personio
- [ ] Board adapters: Adzuna, Reed, Jooble, Arbeitnow, Remotive
- [ ] JSON-LD `JobPosting` extractor; ATS detection; ATS pivot (§9.4)
- [ ] Watchlist and speculative targets (§9.5)
- [ ] Contract tests on recorded responses; weekly opt-in live canary

## M4: Verification
- [ ] Liveness (§10.1)
- [ ] Deduplication and company resolution (§10.2)
- [ ] Field validation: salary, GeoNames locations, remote policy, language (§10.3)
- [ ] Claim grounding (§10.4)
- [ ] Corroboration with SimHash syndication detection; freshness windows (§10.5)
- [ ] Conflicts and overrides (§10.6–10.7)

## M5: Scoring and report v1 (first usable vertical slice)
- [ ] Hard filters, features, rules, breakdowns (§11)
- [ ] Markdown report, XLSX, `diff`, `explain` (§14)
- [ ] Golden end-to-end fixture test

## M6: Clustering
- [ ] kNN graph, Leiden, stability report, c-TF-IDF labels (§12)
- [ ] Market map in report

## M7: Identification
- [ ] $G_\text{profile}$ construction; personal bridge β; market betweenness; participation (§13)
- [ ] Pareto shortlist with explanations
- [ ] Oracle tests (igraph vs networkx) and known-answer graphs
- [ ] Optional investor and contacts layers (local only)

## M8: Extended sources
- [ ] Tier B aggregators (JSearch, SerpApi), opt-in
- [ ] Tier C unofficial providers behind `allow_unofficial`
- [ ] Tier D web search providers with fallback chain
- [ ] Tier E company enrichment (Companies House, Zefix, websites)
- [ ] Grounded LLM extraction (optional)
- [ ] Fault-injection tests for budgets and fallbacks

## M9: Polish and v0.1.0
- [ ] Documentation and example walkthrough
- [ ] Recall benchmark (G1)
- [ ] Release v0.1.0

## Facts to re-verify during the build
- [ ] Adzuna country coverage, including Switzerland
- [ ] Workable public jobs endpoint
- [ ] Reed, Jooble, Arbeitnow, Remotive: current terms and rate limits
- [ ] JSearch and SerpApi: pricing and terms
- [ ] ESCO v1.2: download licence and checksum
- [ ] python-igraph and networkx APIs used in §13.6

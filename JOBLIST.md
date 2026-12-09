# CareerSeer job list

Legend: `[x]` done · `[~]` in progress · `[ ]` to do. References point to [docs/design.md](docs/design.md).

## M0: Design
- [x] Create public repository `KVerder/CareerSeer`
- [x] Design document v0.1 (`docs/design.md`)
- [x] Confirm platform API status (LinkedIn, Glassdoor, Indeed: no public job-search APIs) → D-1, §9.3
- [x] Design v0.2: lead book, scheduled new leads, network view, rescore propagation, provider choices (FR-13–16, D-11–15)
- [x] Design v0.3: shortlist ranks by final score so self scores win (§13.4, D-9); scheduled runs re-check earlier leads and mark them expired (§14.4, D-16)
- [x] Node positions: stored as `x`, `y`, `pinned` on the Leads sheet and in `ledgers/layout.jsonl` (contracts C1, C3)
- [x] Price check: JSearch (pay as you go $0.005/request); LinkedIn vendors (Bright Data primary, HarvestAPI fallback)
- [~] Owner answers open questions Q1–Q8 (§27); defaults apply meanwhile
- [ ] Freeze v1.0 scope → design document v1.0

## M1: Foundations
- [x] `pyproject.toml`, `uv.lock`, `src/` layout, Python 3.12–3.13
- [x] ruff, `mypy --strict`, import-linter contracts (scoring may not import relationship data, D-8), pre-commit, gitleaks
- [~] CI: GitHub Actions, Ubuntu + Windows × Python 3.12 + 3.13 (workflow written; first green run pending a push)
- [x] `RunContext`: run clock, seeded RNG namespaces; banned-API lint rules (§15)
- [x] Canonical JSON writer and artifact hashing (§7)
- [x] Content-addressed store, append-only index, run manifest (§16)
- [x] HTTP gateway: secret redaction, rate limits, robots.txt, retries, budgets, record/replay, offline mode (§6.2, §20)
- [x] Stage runner with fingerprints and memoisation
- [x] CLI skeleton: `init`, `config check`, `status`
- [x] Determinism test harness (§15)

## M2: Profile and keyword lock
- [x] CV text extraction: Markdown, TXT, PDF, DOCX (FR-1)
- [x] Preferences schema and strict loader: unknown and duplicate keys are errors (§17)
- [~] Pinned ESCO v1.2 reference data and Aho–Corasick matcher (§8.2) (matcher and checksum pinning done; reference data not bundled)
- [~] YAKE keyphrases; skill-area grouping
- [x] `keywords build | review | lock`; stale-lock warning
- [x] Query planner and `plan` dry run with cost table (FR-3)
- [x] Fictional example profile (in `src/careerseer/resources/example_profile/`, copied by `init`)

## M3: Research, Tier A
- [~] Source interface, policy registry, shared normaliser (§9.1)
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
- [ ] Markdown report, XLSX, `diff`, `explain` (§14.1)
- [~] Ledgers: `leads.jsonl`, `feedback.jsonl`, `edges.jsonl` (§14.2) (feedback, edges and layout ledgers done)
- [~] Lead book workbook: Leads, Edges, Companies, Runs, How to use; NEW flags; user-column round trip; Excel-lock handling
- [ ] Golden end-to-end fixture test

## M6: Clustering
- [ ] kNN graph, Leiden, stability report, c-TF-IDF labels (§12)
- [ ] Market map in report

## M7: Identification
- [ ] $G_\text{profile}$ construction; personal bridge β; market betweenness; participation (§13)
- [ ] Pareto shortlist with explanations
- [ ] Oracle tests (igraph vs networkx) and known-answer graphs
- [ ] Optional investor and contacts layers (local only)
- [~] Rescore propagation: strongest-path influence, shrinkage, per-rating breakdown (§11.7)
- [~] Network view: `careerseer view` local server, token, CSP; HTML auto-loads the workbook from its own folder; snapshot fallback; launcher scripts (§14.3)
- [~] Editing in the view: edge-strength slider, add/remove links, my-score field; derived runs recompute stages 3–5 offline

## M8: Extended sources
- [~] Tier B aggregators (JSearch default, SerpApi), opt-in
- [~] Tier C LinkedIn vendors behind `allow_unofficial` (Bright Data primary, HarvestAPI fallback)
- [~] Scheduler: `schedule install | status | remove` (Task Scheduler, launchd, cron); run lock; NEW marking (§14.4)
- [ ] Re-check of earlier leads: ATS membership, URL fetch, paid lookup on a separate `recheck` budget; EXPIRED and reopened marking; unchecked count in Runs sheet (§14.4)
- [~] Tier D web search providers with fallback chain
- [~] Tier E company enrichment (Companies House, Zefix, websites)
- [~] Grounded LLM extraction (optional)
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

# CareerSeer — Design Document

| | |
|---|---|
| **Status** | v0.3 (shortlist ranks by final score, so self scores win; scheduled runs re-check earlier leads and mark them expired). v0.2 added the lead book, daily new leads, live network view, rescore propagation and provider choices. |
| **Date** | 7 December 2026 |
| **Owner** | @KVerder |
| **Scope** | v1.0: command-line tool, single user, local-first |
| **Tracking** | [JOBLIST.md](../JOBLIST.md) |
| **Interface contracts** | [contracts.md](contracts.md), normative: block B3 implements C2, block B4 implements C1, block B5 implements C4. Team split: [agents/README.md](agents/README.md). |

**Reading guide.** Sections 1–5 cover what and why. Sections 6–14 describe the system stage by stage. Sections 15–20 cover the guarantees that cut across stages. Sections 21–29 cover delivery. Requirement IDs (`FR-`, `NFR-`) and decision IDs (`D-`) are referenced from the job list.

---

## 1. Summary

CareerSeer turns a CV and a preferences file into a **verified, explained shortlist** of job opportunities and the companies behind them. It runs five stages:

**research → verification → scoring → clustering → identification**

- Every stage is a deterministic function of its inputs.
- Every fact carries the source document it came from.
- Every rank breaks down into named contributions that add up to the score.

The last stage is the distinctive one. It builds a network of postings and skills and uses **betweenness centrality** to find *bridge roles*: openings that lie on the paths between the candidate's own skill areas.
- Inside a dense cluster of similar roles, specialists win.
- Between clusters, a role needs a combination of skills that few candidates hold. That is where a broad profile is hardest to substitute.

Day to day, CareerSeer is used through two files in one folder:
- **The lead book** (`CareerSeer-leads.xlsx`): every lead ever found. A scheduled run (daily by default) adds new leads and marks them NEW. It also re-checks every earlier lead and marks any that is no longer listed as EXPIRED.
- **The network view** (`CareerSeer-network.html`): next to the lead book, it loads that workbook automatically and draws the job network.

When you rescore a job, or change how strongly two jobs are linked, the change spreads to similar jobs along the network's edges, weighted by edge strength (§11.7).

## 2. Goals and non-goals

### 2.1 Goals

| ID | Goal | Measure of success |
|---|---|---|
| G1 | **Coverage.** One profile finds open roles across job boards, aggregators, employer ATS boards and the open web. | On a reference profile, ≥ 90 % of a manually compiled list of relevant roles is found (benchmark at M9). |
| G2 | **Trust.** No fact appears in a report without provenance. | 0 report facts without a stored source document; unsupported claims are never shown as facts. |
| G3 | **Determinism.** The same inputs, configuration and snapshot give the same outputs. | An offline rerun is byte-identical on Linux, macOS and Windows (§15). |
| G4 | **Explainability.** Every score and rank can be broken down. | Contributions add up exactly to the stored score. |
| G5 | **Network-aware targeting.** The shortlist reflects both fit and bridging position. | Shortlist items carry the skill-area pairs they bridge. |
| G6 | **Cost control.** No run exceeds its budget, and provider failures never crash a run. | Fault-injection tests: exhausted or failing providers give a `degraded` run, not an error. |
| G7 | **Privacy.** Personal data stays local and is never committed. | A secret/PII scan in CI; the repository holds only a fictional example profile. |

### 2.2 Non-goals (v1)

- Applying to jobs or contacting anyone. CareerSeer never sends a message.
- Scraping login-walled sites, or sites whose terms prohibit automated access (§9.3).
- A hosted web app or multi-user hosting. The network view (§14.3) runs on `127.0.0.1` only.
- Salary benchmarking or market analytics beyond the market map in §12.
- Push notifications. New leads are flagged in the lead book; a desktop notification is an optional extra.

## 3. Background: lessons from the prototype

CareerSeer replaces a prototype used for one real job search in late 2026. It consisted of agent sessions plus about 15 ad-hoc Python scripts, and it researched and ranked about 390 companies.

**What it got right:**
- staged thinking;
- an explicit score formula with labelled adjustments;
- re-checking postings before acting on them.

**What went wrong defines this design:**

| Prototype failure | Consequence | Requirement it drives |
|---|---|---|
| Research ran as tool calls in chat; code only merged the results | Not reproducible; no record of what was fetched | All network access goes through one recording gateway (FR-4, NFR-1) |
| Scores and "verified" facts were typed by hand into Python dicts | Judgement mixed with code; no audit trail | Judgements are data, each with a reason and a date (FR-11) |
| Agents produced plausible but unsupported claims | Wrong facts reached decisions | Grounded claims with a verbatim quote check (FR-6.4) |
| A posting closed between research and action | Wasted effort | Liveness check with a timestamp (FR-6.1) |
| Providers ran out of credit or hit rate limits mid-run | Silent, partial gaps | Budgets, fallback chains, a visible `degraded` status (NFR-6, NFR-7) |
| Duplicate keys in a config literal silently overwrote entries | Wrong classifications | Strict config: duplicate keys and unknown fields are errors (NFR-9) |
| The fit narrative leaned on the candidate's personal connections | Biased fit scores | Relationship data is used only in identification (D-8) |
| Date-stamped exports piled up | Unclear which was current | Run manifests, run diff, retention (FR-10) |
| Encoding errors on Windows when printing JSON | Crashes | Explicit UTF-8 and LF everywhere (NFR-8) |

## 4. Requirements

### 4.1 Functional

| ID | Requirement |
|---|---|
| FR-1 | **Profile ingestion.** A CV in Markdown, plain text, PDF or DOCX; preferences in YAML; optionally a company watchlist and labels (past decisions on postings). |
| FR-2 | **Keyword lock.** Build a weighted, grouped keyword list from the CV and preferences. The user reviews and locks it; research reads only the lock. |
| FR-3 | **Query plan.** Deterministic queries per provider, with a cost estimate. `careerseer plan` is a dry run. |
| FR-4 | **Research.** Adapters for job-board APIs, aggregator APIs, employer ATS boards and web search, all normalised to one posting schema. |
| FR-5 | **Company records.** Resolve postings to companies and collect company claims (stage, funding, size) with evidence. |
| FR-6 | **Verification.** 6.1 liveness · 6.2 deduplication and entity resolution · 6.3 field validation · 6.4 claim grounding · 6.5 corroboration and freshness · 6.6 conflict detection · 6.7 overrides. |
| FR-7 | **Scoring.** Hard filters, weighted features, declarative adjustment rules, a per-posting breakdown and stable ranking. |
| FR-8 | **Clustering.** Group postings into labelled opportunity families, with a stability report. |
| FR-9 | **Identification.** A posting–skill network, betweenness metrics, a personal bridge score, and a Pareto shortlist with explanations. Optional investor and contact layers. |
| FR-10 | **Reporting.** Markdown report, XLSX and JSONL; a diff between runs; `explain` for any posting. |
| FR-11 | **Overrides and labels** are data files, applied deterministically and logged. |
| FR-12 | **CLI.** One command per stage, plus `run`, `plan`, `status`, `diff`, `explain`, `gc`. |
| FR-13 | **New leads on a schedule.** `careerseer schedule install` registers a recurring run with the OS scheduler, daily by default and interval configurable. Each run marks leads it has never seen before as NEW, and re-checks every open lead from earlier runs, marking it EXPIRED when the job is no longer listed (§14.4). |
| FR-14 | **Lead book.** One persistent Excel workbook holds every lead across runs, with generated columns plus user columns (my score, my status, notes). User columns are read back into the feedback ledger before each rewrite (§14.2). |
| FR-15 | **Network view.** An HTML view in the lead-book folder loads the workbook from that same folder with no drag and drop, draws the job network, and lets the user edit edge strengths and rescore jobs (§14.3). |
| FR-16 | **Rescore propagation.** A manual rescore adjusts similar jobs' scores along network edges, weighted by edge strength. The adjustment is linear, deterministic, and decomposes per rated job (§11.7). |

### 4.2 Non-functional

| ID | Requirement | Target |
|---|---|---|
| NFR-1 | Determinism | An offline rerun gives byte-identical JSONL and Markdown; XLSX is identical at cell level |
| NFR-2 | Reproducibility | Every run has a manifest that pins code version, config hash, keyword-lock hash and every response used |
| NFR-3 | Provenance | 100 % of report facts link to a stored source document |
| NFR-4 | Compliance | Every adapter declares its terms URL, auth and rate limit; robots.txt is honoured for generic web fetches |
| NFR-5 | Privacy | Profile and workspace are git-ignored; pre-commit hook and CI scan for secrets/PII; contacts are never sent to any provider |
| NFR-6 | Cost | The gateway enforces per-provider budgets; `plan` estimates cost before anything is spent |
| NFR-7 | Resilience | Retries with backoff on transient errors; a circuit breaker per provider; stages can resume |
| NFR-8 | Portability | Windows, macOS and Linux; Python 3.12–3.13; UTF-8 and LF everywhere |
| NFR-9 | Code quality | ruff, `mypy --strict`, ≥ 90 % branch coverage on core packages, CI on Ubuntu and Windows |
| NFR-10 | Performance | Stages 2–5 handle 10,000 postings in under 5 minutes on a laptop CPU, network excluded |

## 5. Design principles

1. **Facts have provenance.** A value without a source document is a hypothesis, not a fact.
2. **Judgement is data, not code.** Weights, rules, overrides and labels live in validated YAML, each with a reason.
3. **Pure stages over immutable artifacts.** Only the gateway touches the network. Stages read artifacts and write artifacts: a functional core inside an imperative shell.
4. **LLMs propose; deterministic code decides.** LLM output is optional, cached and schema-validated, and must pass the same grounding check as any other claim.
5. **Scores are absolute.** A posting's score never depends on which other postings are in the run.
6. **Degrade loudly.** A missing source marks the run `degraded`, and the report says so on its first page. It never silently shrinks the result.
7. **Private by default.** Send the minimum; commit nothing personal.

## 6. Architecture

### 6.1 Overview

```mermaid
flowchart LR
    subgraph inputs["Inputs (local, git-ignored)"]
        cv["CV"]
        prefs["preferences.yaml"]
        watch["watchlist.yaml"]
        ovr["overrides.yaml + labels.yaml"]
    end
    cv --> kb["Keyword builder"]
    prefs --> kb
    kb --> lock[("keywords.lock.yaml")]
    lock --> plan["Query planner"]
    watch --> plan
    plan --> s1["1 Research"]
    s1 <--> gw["HTTP gateway: budgets, rate limits, robots, record/replay"]
    gw <--> store[("Content-addressed response store")]
    s1 --> s2["2 Verification"]
    s2 <--> gw
    ovr --> s2
    s2 --> s3["3 Scoring"]
    s3 --> s4["4 Clustering"]
    s4 --> s5["5 Identification"]
    s5 --> out["Reports: Markdown, XLSX, JSONL"]
```

### 6.2 Components

| Component | Responsibility | Touches |
|---|---|---|
| `profile` | Parse the CV, load preferences, build and lock keywords | local files |
| `gateway` | The **only** network client: auth injection, secret redaction, rate limits, robots.txt, retries, budgets, record/replay | network |
| `store` | Content-addressed blobs, append-only request index, run artifacts, manifests | disk |
| `sources` | Adapters: plan queries, fetch through the gateway, parse | gateway |
| `extract` | JSON-LD/microdata `JobPosting` parsing, readable text, ATS detection, optional LLM extraction | pure |
| `verify`, `score`, `cluster`, `identify` | The stages | pure (except liveness checks, through the gateway) |
| `report` | Markdown, XLSX, JSONL, diff, explain | disk |
| `runner` | Stage DAG, fingerprints, memoisation, manifest | disk |
| `cli` | Typer commands | — |

### 6.3 Run model

A **run** is one execution of some or all stages under a fixed `RunContext`. The context holds:
- `run_id`;
- `as_of` (the **run clock**);
- `mode` (`live` or `offline`);
- the resolved config;
- seeds;
- the budget ledger.

Stages get time and randomness **only** from the context (§15).

## 7. Data model

Models are pydantic v2, frozen, with `extra="forbid"`. They are serialised as **canonical JSON**:
- sorted keys;
- UTF-8;
- no NaN;
- floats rounded to a per-field precision;
- one record per line, LF.

| Model | Key fields | Notes |
|---|---|---|
| `Document` | `doc_id`, `request_key`, `url`, `final_url`, `status`, `fetched_at`, `content_type`, `blob` | Any fetched response. `doc_id` is the sha256 of the body. |
| `Evidence` | `doc_id`, `url`, `quote`, `fetched_at` | A pointer into a `Document` |
| `Claim` | `claim_id`, `subject_id`, `field`, `value`, `evidence[]`, `origin`, `status` | `origin`: api · jsonld · rule · llm · manual. `status`: verified · corroborated · unsupported · conflicted · stale |
| `Posting` | `posting_id`, `source`, `source_ref`, `canonical_url`, `apply_url`, `title`, `company_id`, `locations[]`, `remote`, `employment_type`, `seniority`, `language`, `description`, `skills[]`, `posted_at`, `valid_through`, `salary`, `doc_ids[]` | `remote` is onsite · hybrid · remote, plus allowed regions |
| `Company` | `company_id`, `name`, `aliases[]`, `org_type`, `ats`, `claims[]` | `ats` = provider + board token |
| `Verification` | `posting_id`, `liveness`, `duplicate_of`, `issues[]`, `claim_results[]`, `overrides_applied[]` | `liveness` = open · closed · unknown, with `checked_at` and `method` |
| `ScoreCard` | `posting_id`, `filters`, `features{}`, `contributions[]`, `adjustments[]`, `total`, `rank` | Contributions add up to `total` |
| `Cluster` | `cluster_id`, `members[]`, `label_terms[]`, `size`, `stability` | |
| `NodeMetrics` | `node_id`, `betweenness_market`, `bridge_personal`, `bridge_pairs[]`, `participation`, `pareto_front` | |
| `RunManifest` | `run_id`, `as_of`, `mode`, `code_version`, `config_hash`, `lock_hash`, `stage_fingerprints{}`, `artifact_hashes{}`, `responses_used{}`, `budget_spent{}`, `status`, `warnings[]` | `status` = ok · degraded · failed |

### 7.1 Identifiers

- **`posting_id`** = `"p_"` + base32(sha256(`source:source_ref`))[:16] when the source has a stable ID (ATS job ID, board ad ID). Otherwise it is derived from the canonical URL.
- **`company_id`** = the registrable domain of the company website. It uses `tldextract` with a bundled, pinned public-suffix snapshot; live suffix-list fetching is disabled.
- **Canonical URL:**
  - lower-case scheme and host;
  - drop the fragment;
  - drop tracking parameters (`utm_*`, `gh_src`, `lever-source`, `ref`, `source`, …);
  - sort the remaining parameters.

  Property tests check that canonicalisation is idempotent and stable.

## 8. Stage 0 — Profile and keyword lock

### 8.1 Inputs

- **CV:** `cv.md`, `.txt`, `.pdf` or `.docx`, converted to text with deterministic extractors (pdfminer.six, python-docx).
- **`preferences.yaml`:**
  - target titles and seniority;
  - locations with tiers, remote policy, work authorisation;
  - spoken languages;
  - domain weights, sectors and organisation types to include or exclude;
  - salary floor.

  Example in §17.

### 8.2 Keyword building

Building has a deterministic core; LLM expansion is optional.

1. **Taxonomy match.** The ESCO v1.2 skills and occupations taxonomy is multilingual (EN, DE, FR, NL, …) and pinned by checksum. It is compiled into an Aho–Corasick automaton over preferred and alternative labels, with word-boundary checks. CV phrases map to ESCO URIs.
2. **Statistical keyphrases.** YAKE (unsupervised, deterministic) picks up terms ESCO misses, for example "transfer entropy".
3. **Preferences.** Titles, domains and negative terms are taken verbatim, with weight 1.0.
4. **Expansion.**
   - ESCO occupation alternative labels give title synonyms in each search language.
   - Optional LLM expansion proposes adjacent titles (for example "Member of Technical Staff"). These are marked `origin: llm`.
5. **Grouping.** Skills are grouped into **skill areas**. The user can edit these; the default comes from the ESCO skill hierarchy. Identification needs them (§13).
6. **Review and lock.**
   - `careerseer keywords review` shows the list as a table for the user to edit.
   - `careerseer keywords lock` writes `keywords.lock.yaml`, including hashes of the CV and preferences it was built from.
   - If either file changes later, every command warns that the lock is stale.

Each lock entry has `term`, `kind` (title · skill · domain · negative · location), `area`, `weight`, `lang`, `esco_uri` (optional) and `origin`.

### 8.3 Query planning

For each provider, the planner:
1. takes the Cartesian product of (title or core-skill terms) × (locations) × (languages the provider supports);
2. filters it by the provider's capabilities;
3. scores each query as `weight(term) × tier(location)`;
4. sorts by score descending, then query string ascending;
5. truncates to the provider's budget.

Each watchlist company adds one ATS query. The output is `query_plan.jsonl` plus a cost table. `careerseer plan` stops here, so nothing is spent before you approve the plan.

## 9. Stage 1 — Research

### 9.1 Adapter interface

```python
class Source(Protocol):
    name: str                  # "greenhouse", "adzuna", ...
    kind: SourceKind           # ATS | BOARD | AGGREGATOR | SEARCH | UNOFFICIAL
    policy: SourcePolicy       # terms URL, auth, rate limit, cost model, access class

    def plan(self, lock: KeywordLock, prefs: Preferences) -> list[Query]: ...
    def fetch(self, query: Query, gateway: Gateway) -> Iterator[Document]: ...
    def parse(self, doc: Document) -> Iterator[RawPosting]: ...
```

`normalise(RawPosting) -> Posting` is shared code, not written per adapter, so every field means the same thing whatever its source.

### 9.2 Source catalogue

**Tier A: official, structured APIs and feeds (on by default).**

| Source | Kind | Access | Auth | Notes |
|---|---|---|---|---|
| Greenhouse | ATS | `boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true` | none | Stable job IDs |
| Lever | ATS | `api.lever.co/v0/postings/{site}?mode=json` | none | |
| Ashby | ATS | `api.ashbyhq.com/posting-api/job-board/{board}?includeCompensation=true` | none | `isListed`, `publishedAt`, compensation |
| SmartRecruiters | ATS | `api.smartrecruiters.com/v1/companies/{id}/postings` | none | |
| Workable | ATS | Public account jobs endpoint | none | Endpoint to confirm in M3 |
| Recruitee | ATS | `{company}.recruitee.com/api/offers/` | none | |
| Personio | ATS | `{company}.jobs.personio.de/xml` | none | XML feed |
| Adzuna | Board aggregator | `api.adzuna.com/v1/api/jobs/{country}/search/{page}` | App ID + key in the query string | Multi-country. The key is redacted from cache keys and stored URLs. |
| Reed | Board (UK) | Reed Jobseeker API | API key | |
| Jooble | Aggregator | REST API | API key | |
| Arbeitnow | Board (EU) | Public job-board API | none | |
| Remotive | Board (remote) | Public API | none | |

**Tier B: Google-for-Jobs aggregators (opt-in, paid).**
- They return listings from Google for Jobs, which includes postings published on LinkedIn, Indeed, Glassdoor and ZipRecruiter. The provider collects the data, not CareerSeer.
- Treat them as best-effort: their access methods and terms are outside our control.
- **Default: JSearch (OpenWeb Ninja).** Prices checked 7 Dec 2026:

| JSearch plan | Price | Requests included | Overage | Rate limit |
|---|---|---|---|---|
| Free | $0 / month | 200 (hard limit) | — | 1,000 / hour |
| **Pay as you go** | **$0.005 per request** | — | — | 5 / second |
| Pro | $25 / month | 10,000 | $0.003 | 5 / second |
| Ultra | $75 / month | 50,000 | $0.002 | 10 / second |
| Mega | $150 / month | 200,000 | $0.001 | 20 / second |

  A personal daily run of about 20 queries uses about 600 requests a month. That is **about $3 a month on pay as you go**, more than the free tier allows and far below Pro. The planner (§8.3) shows this estimate before every run.
- Alternative: SerpApi Google Jobs.

**Tier C: unofficial platform APIs (disabled by default).**
- These are third-party APIs that return LinkedIn, Indeed or Glassdoor listings directly.
- The platforms' own terms prohibit automated collection (for example the LinkedIn User Agreement §8.2). So each provider needs `allow_unofficial: true` in config, every report that uses one says so, and none is ever the only path to a result.
- **LinkedIn vendor choice.** Enforcement history is the deciding factor:
  - LinkedIn sued Proxycurl in January 2025; Proxycurl shut down in July 2025.
  - LinkedIn's case against ProAPIs ended in a consent judgment on 16 September 2026.
  - So prefer vendors that **never use the user's own LinkedIn login**, and keep the adapter vendor-swappable.

| Vendor | Access | Price (vendor or third-party listing, Oct–Dec 2026; verify at signup) | Uses your login? | Role |
|---|---|---|---|---|
| **Bright Data, LinkedIn jobs scraper API** | REST, dataset delivery | $1.50 per 1,000 records; 5,000 free records/month | No | **Primary.** A daily personal run of ~100 jobs (~3,000/month) fits in the free tier. |
| HarvestAPI (Apify actor, also in Firecrawl's catalogue) | REST | Pay per result; through Firecrawl, ≤ 1 credit per search page or job | No | Fallback |
| Scavio | REST | ~$0.10 per search page, ~$0.30 per full job | No | Not used: expensive per job |
| PhantomBuster, session-based open-source scrapers | Browser session | — | **Yes** | **Excluded:** puts the user's own account at risk |

**Tier D: web search for keyword discovery.**
- Pluggable `SearchProvider`s: Brave Search API, Exa, Tavily, Firecrawl search.
- Flow in §9.4.

**Tier E: company enrichment (optional).**
- UK Companies House API (official, free key).
- Swiss Zefix (official).
- Company websites (About and Team pages), fetched through the gateway.

All endpoints, terms and rate limits are re-checked when each adapter is built (JOBLIST, "Facts to re-verify").

### 9.3 Platform access policy: LinkedIn, Glassdoor, Indeed

As of December 2026, **none of the three offers a public job-search API**:
- **LinkedIn:** no public job-search API; the Job Posting API is partner-only. User Agreement §8.2 prohibits scraping.
- **Glassdoor:** the public API was retired; the remaining programmes are partner-only.
- **Indeed:** the Publisher job-search API is closed. The current APIs (for example Job Sync) are for employers and ATS partners to *post* jobs, not to read them.

CareerSeer therefore **never scrapes these sites directly** (D-1). It reaches their listings in three ways:
1. **The employer's own ATS board.** Most of those postings originate there, and the ATS data is better: stable IDs, full text, exact liveness.
2. Tier B aggregators.
3. Opt-in Tier C providers.

### 9.4 Keyword web search and the ATS pivot

```mermaid
flowchart TD
    q["Query from plan"] --> sp["Search provider"]
    sp --> urls["Result URLs"]
    urls --> kind{"URL type?"}
    kind -->|"ATS host (Greenhouse, Lever, Ashby, ...)"| pivot["ATS pivot: fetch the employer's full board through its ATS API"]
    kind -->|"Careers or job page"| fetch["Fetch through gateway"]
    kind -->|"Anything else"| drop["Discard, logged"]
    fetch --> jl{"JSON-LD JobPosting present?"}
    jl -->|"yes"| parse["Parse schema.org JobPosting"]
    jl -->|"no"| det{"Embedded ATS widget?"}
    det -->|"yes"| pivot
    det -->|"no"| llm["Optional LLM extraction (cached, must pass grounding)"]
    pivot --> norm["Normalise to Posting"]
    parse --> norm
    llm --> norm
```

- **JSON-LD first.** Most career pages publish `schema.org/JobPosting` markup so that Google for Jobs can index them. Parsing that markup (with extruct) is exact.
- **The ATS pivot** turns a single search hit into the employer's complete, structured job board. It also registers the employer, so later runs monitor it directly.
- **LLM extraction is the last resort.** Its output must pass grounding (§10.4) or it is dropped.

### 9.5 Watchlist and speculative targets

The user can name companies directly (direct-outreach targets). Each one is resolved to its website, its ATS is detected, and it is monitored on every run.

A watchlist company with no open roles still gets a company record and a company-level fit score. These appear in the report as **speculative targets**, because direct outreach doesn't need a posting.

## 10. Stage 2 — Verification

| | |
|---|---|
| **Inputs** | Research artifacts, overrides |
| **Outputs** | `postings.jsonl`, `claims.jsonl`, `verification.jsonl` |

Nothing is deleted. Every record gets a status.

**10.1 Liveness.** Methods, in priority order:
1. ATS API membership: the job ID is still on the board.
2. A fetch of the posting URL:
   - HTTP 200 with the JSON-LD or title still present means open;
   - 404 or 410, or a redirect to the careers index, means closed.
3. A `validThrough` date in the past means expired.

The result is `open`, `closed` or `unknown`, recorded with `checked_at` and `method`.

**10.2 Deduplication and entity resolution.**
- Postings are blocked by `company_id`. Within a block, two postings are duplicates when the token Jaccard similarity of their normalised titles is ≥ 0.85 and their locations overlap.
- The canonical record is chosen by source precedence (ATS > board > aggregator > web > unofficial), with ties broken by `posting_id`.
- Companies resolve by website domain, and by exact normalised name for aliases. Fuzzy name matches (rapidfuzz) above a threshold are *proposed* for review, never merged automatically.

**10.3 Field validation.**
- required fields present;
- date sanity;
- salary parsing: ranges, ISO 4217 currency, period;
- location to a GeoNames ID, using a pinned offline dataset;
- remote-policy parsing;
- language detection (lingua).

**10.4 Claim grounding.** Every claim needs at least one evidence item. The verifier:
1. loads the stored document by `doc_id`;
2. normalises both the document and the quote: Unicode NFKC, collapsed whitespace, folded quotes and dashes;
3. requires the quote to appear verbatim and be at least 20 characters long;
4. requires the claimed value to be recoverable from the quote: numbers and dates must appear in it, and categorical values must match a pattern defined for that field.

A claim that fails is marked `unsupported`. It is kept for audit and never used as a fact.

**10.5 Corroboration and freshness.**
- A claim is `corroborated` when its evidence spans at least two independent registrable domains.
- Syndicated copies count once: identical or near-identical text is detected by SimHash with fixed parameters.
- A claim becomes `stale` when it is older than its field's freshness window, for example 18 months for funding and 12 months for headcount.

**10.6 Conflicts.** When claims about the same subject and field have incompatible values, both are kept and marked `conflicted`. They are listed in the report for the user to resolve with an override.

**10.7 Overrides.**
- Each entry in `overrides.yaml` has `target`, `field`, `value`, `reason` and `date`.
- Overrides are applied last and recorded in `overrides_applied`, and `explain` shows them.

## 11. Stage 3 — Scoring

### 11.1 Definition

For a posting $p$ that passes the hard filters:

$$
\mathrm{score}(p) = \sum_i w_i f_i(p) + \sum_r \delta_r \mathbf{1}_r(p), \qquad f_i \in [0,1], \qquad \sum_i w_i = 1
$$

Here $\mathbf{1}_r(p)$ is 1 when rule $r$ matches $p$ and 0 otherwise. The result is rounded to 6 decimals.

A posting that fails a hard filter scores 0, but it is kept, with the reasons it failed:
- the posting is closed, or the lead is expired (§14.4);
- excluded sector or organisation type;
- work-authorisation mismatch;
- a required language the user doesn't speak;
- salary below the floor (only when a salary is stated);
- a negative keyword in the title.

### 11.2 Features (defaults, all configurable)

| Feature | Definition | Weight |
|---|---|---|
| $f_\text{skill}$ | F1 of skill overlap. Precision is the weighted share of the posting's skills the user has; recall is the share of the user's core skills the posting uses. | 0.30 |
| $f_\text{semantic}$ | Cosine similarity of profile and posting embeddings, mapped through a **fixed** piecewise-linear calibration from config (never run-relative min–max) | 0.20 |
| $f_\text{title}$ | Maximum token-set similarity between the posting title and any target title | 0.15 |
| $f_\text{domain}$ | The user's preference weight for the posting's or company's domain | 0.15 |
| $f_\text{location}$ | Location tier from preferences, including remote rules | 0.10 |
| $f_\text{seniority}$ | 1 for a match, 0.5 for an adjacent level, 0 otherwise | 0.05 |
| $f_\text{recency}$ | $e^{-\text{age}/\tau}$, with $\tau$ = 30 days and age measured against the run clock | 0.05 |

- **Missing data:** a feature with no input takes a configured neutral value and is marked `imputed` in the breakdown.
- **Company signals** (stage, recent funding, growth) enter only through rules on *verified* claims, never as unverified features.

### 11.3 Adjustment rules

```yaml
rules:
  - id: early-stage
    when: { field: company.stage, in: [pre-seed, seed, series-a] }
    delta: +0.05
    label: Early-stage company
  - id: sector-deprioritised
    when: { field: company.sectors, contains: gambling }
    delta: -0.20
    label: Sector deprioritised
```

- Rules are summed, so their order doesn't matter.
- Each rule fires at most once.
- A rule may only reference verified fields. This is checked when the config loads.

### 11.4 Ranking and explanation

- Rank by score descending, then `posting_id` ascending.
- Each breakdown lists, for every feature: value, weight and contribution, followed by the rules that fired.
- Contributions are summed with `math.fsum` and then rounded, so they add up to the stored total exactly.

### 11.5 Separation from personal-network data (D-8)

Scoring may not read contacts, shared investors or any other relationship data. Two things enforce this:
- module boundaries, checked by an import-linter contract;
- a dedicated test.

Fit must reflect the candidate's profile against the role, not who they know.

### 11.6 Calibration (v1.1)

1. From `labels.yaml` (interested · applied · rejected), weights are fitted by L2-regularised logistic regression (lbfgs, fixed tolerance) with cross-validation.
2. The result is a **proposed** weight diff for the user to accept. It is never applied automatically.

### 11.7 Manual rescoring and propagation through the network

When the user rescores a job (in the lead book or the network view), the signal also moves jobs that the network says are similar. How far it moves depends on edge strength. This is local, immediate learning. It complements the global weight calibration in §11.6.

**Definitions.**
- Let $s_i$ be the base score of job $i$ (§11.1).
- Let $R$ be the set of jobs with a manual score $m_j$, and let $r_j = m_j - s_j$ be the user's correction.
- Let $w_e \in [0,1]$ be edge strengths in the job graph $G_\text{market}$ (§12), after the user's edge edits (§14.3).

**Influence.** The influence of a rated job $j$ on another job $i$ is the strength of the strongest connecting path of at most $h$ edges (default $h = 2$):

$$
\pi_{ij} = \max_{\text{paths } i \to j,\ |path| \le h} \ \prod_{e \in path} w_e
$$

It is computed as a shortest path with edge length $-\ln w_e$. Ties are broken by node ID.

**Adjustment.** A shrinkage-weighted average of nearby corrections:

$$
a_i = \frac{\sum_{j \in R} \pi_{ij} r_j}{\kappa + \sum_{j \in R} \pi_{ij}}
$$

The final score is $m_i$ for a rated job and $s_i + a_i$ for every other job.

**Self scores win.** The final score is the score the rest of the system uses: it ranks the lead book and feeds the shortlist (§13.4). A job you have scored yourself always uses your score, whatever the computed one says. Unrated jobs use the computed score, moved toward nearby self scores by the propagation above. Hard filters (§11.1) still apply, so a self score cannot put an expired job on the shortlist.

$\kappa$ (default 1.0) is the prior strength: how much evidence a job needs before its score moves by the full correction.

**Worked example.** You raise job A by $+0.20$.
- A neighbour linked with strength 0.8 moves by $0.8 \times 0.20 / 1.8 = +0.089$.
- A neighbour linked with strength 0.3 moves by $+0.046$.
- Several agreeing ratings nearby push a job closer to the full correction.

**Properties.**
- **Linear in the corrections**, so every adjustment breaks down exactly into one contribution per rated job. The workbook and the view show "+0.089 from your rating of job A (link 0.8)".
- **Deterministic.**
- **Bounded:** $|a_i| \le \max_j |r_j|$.
- **Responsive:** editing an edge's strength changes the influence immediately.
- **Reversible:** deleting a rating removes its effect.

**Separation from fit (D-8).** The adjustment is stored next to the base score, never merged into it. The weight calibration in §11.6 fits on base features only.

## 12. Stage 4 — Clustering

**Purpose:** show the shape of the opportunity space as families of related roles (the **market map**), and supply the community structure used in §13.

| Parameter | Default |
|---|---|
| Unit | Postings that pass the hard filters (or all open postings, configurable) |
| Vectors | L2-normalised embeddings. Without embeddings, TF-IDF over ESCO skill IDs. |
| Graph | Symmetric k-nearest-neighbour graph, $k = 10$; edges with cosine < 0.3 dropped. The user's edge edits (§14.3) are applied last: changed strengths, added links, removed links (strength 0). |
| Algorithm | Leiden (Traag et al., 2019), modularity objective, resolution $\gamma = 1.0$, fixed seed, iterated to convergence, nodes inserted in `posting_id` order |
| Stability | Rerun with 10 fixed seeds and report the mean pairwise adjusted Rand index, warning if it is below 0.8. The seed-0 partition is the canonical one. |
| Labels | Top class-based TF-IDF terms per cluster. An optional LLM label is cached and marked as such. |

**Output:** cluster assignments and labels, plus per-cluster size, median score, top companies and remote share.

## 13. Stage 5 — Identification

### 13.1 Why betweenness

Inside a dense cluster many candidates share the same skill mix, so specialists win. A posting that sits *between* clusters needs a combination of skills that few candidates hold.

Betweenness centrality (Freeman, 1977) measures exactly this position: the share of shortest paths in a network that pass through a node. It is the standard measure of brokerage (Burt, 2004).

### 13.2 Graphs

- **$G_\text{market}$** is the posting kNN graph from §12.
- **$G_\text{profile}$** is a tripartite graph:
  - **Nodes:**
    - the user $U$;
    - skill nodes $S$: ESCO IDs and locked terms that appear in at least two postings or in the profile;
    - posting nodes $P$.
  - **Edges:**
    - posting–skill, weighted by the skill's salience in the posting (TF-IDF scaled to $(0,1]$);
    - user–skill, weighted by keyword weight.
  - **Path length:** edge length is $\ell = 1/w$, with weights rounded to $10^{-6}$ first.

```mermaid
graph LR
    U(("You"))
    subgraph A["Skill area A"]
        a1["skill a1"]
        a2["skill a2"]
    end
    subgraph B["Skill area B"]
        b1["skill b1"]
        b2["skill b2"]
    end
    U --- a1
    U --- b1
    p1["Posting 1: specialist in A"] --- a1
    p1 --- a2
    p2["Posting 2: bridges A and B"] --- a2
    p2 --- b1
    p3["Posting 3: specialist in B"] --- b1
    p3 --- b2
```

### 13.3 Metrics

| Metric | Graph | Definition | Reading |
|---|---|---|---|
| Market betweenness $B(p)$ | $G_\text{market}$ | Normalised weighted betweenness, exact (Brandes, 2001) | Bridges between job families |
| **Personal bridge** $\beta(p)$ | $G_\text{profile}$ | Subset betweenness between the user's own skill areas (below) | Needs *your* combination of skills |
| Participation $P(p)$ | $G_\text{market}$ + clusters | $1 - \sum_c (k_{pc}/k_p)^2$ (Guimerà & Amaral, 2005) | How evenly the posting spreads across families |
| Constraint $C(p)$ (optional) | $G_\text{market}$ | Burt's constraint | Lower means more brokerage opportunity |

For the user's skill areas $\mathcal{A}$, with $\sigma_{st}$ the number of shortest $s$–$t$ paths and $\sigma_{st}(p)$ the number passing through $p$:

$$
\beta(p) = \binom{|\mathcal{A}|}{2}^{-1} \sum_{\lbrace A,B \rbrace \subseteq \mathcal{A}} \frac{1}{|A| |B|} \sum_{s \in A} \sum_{t \in B} \frac{\sigma_{st}(p)}{\sigma_{st}}
$$

The per-pair terms are kept, so every posting can say *which* skill areas it bridges.

### 13.4 Shortlist

1. Compute **Pareto fronts** over (final score, $\beta$). The final score is the self score where you gave one, otherwise the base score plus its propagation adjustment (§11.7). Front 1 is the set of postings that no other posting beats on both.
2. The shortlist takes fronts 1, 2, … until it holds $N$ postings (default 25).
3. It is ordered by front ascending, then final score descending, then `posting_id` ascending.
4. Each item comes with:
   - its score breakdown;
   - the skill-area pairs it bridges;
   - the clusters it connects.

Pareto fronts need no trade-off weight, and they explain themselves: no other role is both a better fit and a stronger bridge (D-9).

### 13.5 Optional layers (local only)

- **Investor layer.**
  - Company–investor edges come from *verified* funding claims.
  - Investors with high betweenness among the user's top companies are listed as possible warm-introduction hubs.
- **Contacts layer.**
  - Input: the user's own LinkedIn data export (`Connections.csv`), parsed locally.
  - Contact–company edges are matched by employer domain. Contacts on short paths to shortlisted companies are listed as possible routes in.
  - The file is never sent to any provider and never used in scoring (D-8). CareerSeer never sends messages.

### 13.6 Determinism and validation

- **Exact computation.** Betweenness is exact (no sampling) up to 20,000 nodes. Above that it is sampled with a fixed seed, and the run is flagged.
- **Libraries.** python-igraph computes market betweenness and Leiden. networkx (`betweenness_centrality_subset`) computes $\beta$, and also serves as the oracle for igraph in tests (agreement to $10^{-9}$ on random graphs).
- **Known-answer tests:**
  - the bridge node of a barbell graph;
  - the centre of a star;
  - the interior nodes of a path.

## 14. Reporting, lead book and network view

### 14.1 Run reports

- **`report.md`** (renders in Obsidian and on GitHub):
  - run status: ok or degraded, sources used, budget spent;
  - the shortlist table;
  - a card per posting: score breakdown, bridge explanation, evidence links, liveness;
  - the market map;
  - speculative targets;
  - conflicts that need review;
  - changes since the last run.
- **`shortlist.xlsx`**, with sheets Shortlist, Scored, Clusters, Companies, Sources and Run.
- **JSONL** for every artifact.
- **`careerseer diff RUN_A RUN_B`** lists new postings, closed postings, score moves larger than 0.05, and status changes.
- **`careerseer explain POSTING_ID`** traces a posting's full lineage, from source documents to rank.

### 14.2 The lead book

**Location.** One persistent workbook, `leads/CareerSeer-leads.xlsx`. The folder is configurable and can sit anywhere, for example in an Obsidian vault.

**Source of truth.** The workbook is a *view*. The record lives in three append-only ledgers in the workspace:
- `leads.jsonl`: every lead with `first_seen`, `last_seen` and liveness history;
- `feedback.jsonl`: rescores, statuses and notes;
- `edges.jsonl`: edge edits.

The workbook is regenerated from them, so a corrupted or deleted workbook loses nothing.

| Sheet | Contents |
|---|---|
| **Leads** | One row per lead ever seen: `posting_id` (hidden, used for matching), NEW flag, first and last seen, status (open · expired), last checked, expired on, title, company, location, link, base score, network adjustment, final score, bridge β, cluster, *my score*, *my status* (interested · applied · interviewing · rejected · not for me), *notes*. Generated columns have a grey header; user columns are white. Frozen header row and autofilter. Sorted by final score. |
| **Edges** | The job network: source, target, computed strength, *my strength*. Editable here or in the view. |
| **Companies** | One row per company: open roles, best final score, watchlist flag, verified claims with links. |
| **Runs** | Run log: date, mode, status (ok/degraded), new, expired, reopened, leads left unchecked, sources used, budget spent. |
| **How to use** | Which columns you can edit and what happens when you do. |

**Round trip.** Before each rewrite, CareerSeer reads the user columns back from the workbook. It matches rows by `posting_id` and appends any changes to `feedback.jsonl`, timestamped with the file's modification time. If an entry for the same item exists in the ledger, the later one wins.

**Excel open and locked.** Excel locks an open workbook on Windows. In that case CareerSeer never overwrites it:
- it saves to the ledgers;
- it writes nothing to the workbook;
- it retries on the next run or view refresh;
- the view shows "close the workbook in Excel to refresh it".

No edit is lost.

### 14.3 The network view

**Visual and interaction design** is specified in [network-view-brief.md](network-view-brief.md). That brief is **normative**: the view must meet its acceptance checklist (§12 of the brief).

**Files.** `leads/CareerSeer-network.html` sits in the same folder as the lead book. A launcher sits next to them: `Open CareerSeer.cmd` on Windows, `.command` on macOS, `.sh` on Linux.

**Why a launcher is needed.** Browsers do not let a page opened from disk (`file://`) read other files on disk. So an HTML file cannot read the workbook next to it by itself. Double-clicking the launcher runs `careerseer view`, which:
1. starts a small local server bound to `127.0.0.1`, serving only that folder;
2. opens the browser at the view, with a random session token in the URL;
3. the page then fetches `./CareerSeer-leads.xlsx` from the same folder and parses it in the browser (SheetJS, vendored).

There is no drag and drop, and no file picker.

**Fallback.** If the HTML is opened directly, it shows the data snapshot embedded at generation time, with a banner saying when the snapshot was taken and pointing to the launcher for live data and editing.

**Live sync.** The page polls the workbook's modification time every 5 seconds and reloads when the file changes, for example after you save edits in Excel.

**Interaction.**
- **Nodes** are jobs, sized by final score and coloured by cluster. A toggle switches to the skill-bridge view of §13.
- **Click a job** to see its details, the score breakdown and the propagation contributions. A **my score** field rescores it.
- **Click an edge** to get a strength slider from 0 to 1. Setting 0 removes the link.
- **Shift-click two jobs** to add a link between them.
- **Edits** are sent to the local server, which:
  - appends them to `feedback.jsonl` or `edges.jsonl`;
  - recomputes the local stages (scoring adjustments §11.7, clustering §12, identification §13) offline in seconds, as a *derived run* with its own manifest;
  - rewrites the workbook (subject to the lock rule above).

  The page then redraws.
- **Filters:** NEW only, open only, cluster, minimum score.

**Layout determinism.** Node positions are computed server-side (seeded force layout) and stored in the Edges sheet, so the picture is the same every time it opens.

**Security.**
- The server binds to `127.0.0.1` only.
- Every write needs the session token.
- The page loads no external resources (strict Content-Security-Policy), so viewing your leads sends nothing over the internet.

### 14.4 New leads on a schedule

- **`careerseer schedule install [--every 1d] [--at 07:00]`** registers a recurring run with the OS scheduler:
  - Windows: Task Scheduler (`schtasks`), with "run as soon as possible after a missed start";
  - macOS: `launchd`;
  - Linux: a cron entry.
  - `schedule status` and `schedule remove` manage it.
- **Each scheduled run:**
  1. runs research (live, within budgets);
  2. re-checks earlier leads (below);
  3. runs verification, scoring, clustering and identification;
  4. updates the ledgers and the lead book.
- **Re-checking earlier leads.** Every lead marked open in `leads.jsonl` is checked again on every run, whether or not today's searches returned it. A lead missing from today's search results is not evidence that the job has gone, because searches are ranked and truncated. So the check goes to the listing itself, using the liveness methods of §10.1, cheapest first:
  1. **ATS board membership.** One board fetch per company covers all of that company's leads, and it is free.
  2. **A fetch of the posting URL.**
  3. **The source's own lookup** (Tier B or C). This costs requests, so it draws on a separate `recheck` budget and never uses up the research budget.

  | Check result | What happens |
  |---|---|
  | Still listed | Stays open; `last_checked` = today |
  | No longer listed: gone from the ATS board, 404 or 410, redirect to the careers index, or `validThrough` in the past | Marked **EXPIRED**, with `expired_on` = today and the method that decided it |
  | Could not be checked (fetch failed, budget spent) | Status unchanged; `last_checked` is not advanced; counted as unchecked in the Runs sheet |
  | An expired lead is found listed again | Reopened; the expiry stays in its history |

- **What changes in the lead book:**
  - leads never seen before get **NEW** and `first_seen` = today;
  - expired leads keep their row, your columns and notes; they fail the hard filter in §11.1, so they leave the shortlist;
  - nothing is deleted. Every status change is appended to the lead's liveness history in `leads.jsonl`.
- **Safety:**
  - a lock file stops two runs overlapping;
  - a run that hits its budget completes as `degraded` and says so in the Runs sheet.
- **Optional:** a desktop notification ("7 new leads") is off by default.

## 15. Determinism contract

| Source of nondeterminism | Mitigation |
|---|---|
| Web content changes | The response store is append-only. The run manifest pins the response hash used for every request, and `--offline` replays exactly those. A cache miss in offline mode is an error (exit 5). |
| Wall-clock time | Stages read time only from `RunContext.as_of`. `datetime.now`, `date.today` and `time.time` are banned in core packages (ruff banned-api). |
| Randomness | Only `RunContext.rng(namespace)` is used: PCG64, seeded from the config seed plus a hash of the namespace. The `random` module is banned in core packages. |
| LLM output | Optional. The model ID is pinned, requests are hashed, and responses are stored like HTTP responses, so offline replay uses the stored response. Determinism comes from the store, not from sampling settings. |
| Embeddings | Pinned model and revision, CPU inference, fixed batch size; vectors rounded to 6 decimals before use. |
| Floating point | `math.fsum` for sums; rounding before comparison and serialisation; ties broken by ID. |
| Iteration order | Collections are sorted by ID before processing and writing; canonical JSON. |
| Library and data versions | `uv.lock`. ESCO, GeoNames and public-suffix data are pinned by checksum. |
| Operating system | Explicit UTF-8, LF line endings (`.gitattributes`), hash-based file names, `pathlib`. |
| Concurrency | Network fetches may run concurrently, but results are sorted before writing. The core is single-threaded. |
| Compression | gzip with `mtime=0`. |
| XLSX | Document properties are fixed. The format doesn't guarantee byte identity, so tests compare cell values. |

**CI determinism test:** the full offline pipeline runs twice on a fixture snapshot, on both Ubuntu and Windows, and the artifact hashes are compared.

## 16. Storage layout

The workspace defaults to `./careerseer-data`. Its location is configurable, and it is git-ignored.

```
careerseer-data/
├── profile/        cv.md, preferences.yaml, keywords.lock.yaml, watchlist.yaml,
│                   overrides.yaml, labels.yaml, contacts.csv (optional)
├── ledgers/        leads.jsonl, feedback.jsonl, edges.jsonl   (append-only, §14.2)
├── leads/          CareerSeer-leads.xlsx, CareerSeer-network.html, Open CareerSeer.cmd
│                   (folder path configurable, e.g. inside an Obsidian vault)
├── store/
│   ├── blobs/ab/cdef...   response bodies, content-addressed (sha256), gzip
│   ├── index.jsonl        append-only: request_key -> (fetched_at, blob hash, status)
│   └── reference/         pinned ESCO, GeoNames and public-suffix snapshots
└── runs/<run_id>/
    ├── manifest.json
    ├── 00_profile/   query_plan.jsonl
    ├── 01_research/  documents.jsonl, postings.raw.jsonl, companies.raw.jsonl
    ├── 02_verify/    postings.jsonl, claims.jsonl, verification.jsonl
    ├── 03_score/     scorecards.jsonl
    ├── 04_cluster/   clusters.jsonl, knn_edges.jsonl
    ├── 05_identify/  node_metrics.jsonl, shortlist.jsonl
    └── reports/      report.md, shortlist.xlsx
```

- **`request_key`** = sha256 over:
  - the method;
  - the canonical URL with secrets removed;
  - the sorted parameters, also without secrets;
  - the body hash;
  - `Accept-Language`.
- **Memoisation.** A stage is skipped when its fingerprint matches an earlier run's. The fingerprint covers the stage's logic version, the hash of the config it uses, and the hashes of its input artifacts.
- **Retention.** `careerseer gc --keep N` removes old runs and any blobs no remaining manifest references.

## 17. Configuration

- **`careerseer.yaml`:**
  - providers: enabled, budgets, fallbacks;
  - stage parameters: weights, $k$, $\gamma$, $N$;
  - seeds;
  - workspace path.
- **`profile/preferences.yaml`:** the person.

```yaml
# profile/preferences.yaml — fictional example
titles: [Product Analyst, Data Analyst, Operations Researcher]
seniority: [junior, mid]
locations:
  - { place: Berlin, tier: 1.0 }
  - { place: Amsterdam, tier: 0.8 }
  - { place: Remote (EU), tier: 0.6 }
work_authorisation: [EU]
languages: { de: native, en: fluent, es: A2 }
domains:
  logistics: 1.0
  health-tech: 0.7
exclude:
  sectors: [gambling]
  org_types: [university, public-body]
salary_floor: { amount: 55000, currency: EUR, period: year }
```

**Validation.** Each of these is an error:
- an unknown key;
- a duplicate YAML key (via ruamel.yaml);
- weights that don't sum to 1 (within $10^{-9}$);
- a rule that references a missing or unverifiable field;
- a non-positive budget.

`careerseer config check` validates everything without running anything.

**Secrets** live only in environment variables (for example `CAREERSEER_ADZUNA_APP_KEY`) or in a git-ignored `.env`. They are never written in YAML, never logged, and stripped from stored URLs and request keys.

## 18. Command-line interface

```
careerseer init                         # workspace with a fictional example profile
careerseer config check
careerseer keywords build | review | lock
careerseer plan                         # dry run: query plan and cost estimate
careerseer research | verify | score | cluster | identify
careerseer run [--from STAGE] [--to STAGE] [--offline]
careerseer report [RUN_ID]
careerseer diff RUN_A RUN_B
careerseer explain POSTING_ID [--run RUN_ID]
careerseer status
careerseer gc --keep N
careerseer leads [--new]                # print or rebuild the lead book
careerseer view                         # local network view (§14.3)
careerseer rescore POSTING_ID SCORE     # same effect as editing "my score"
careerseer edge POSTING_A POSTING_B STRENGTH
careerseer schedule install [--every 1d] [--at 07:00] | status | remove
```

| Exit code | Meaning |
|---|---|
| 0 | OK |
| 1 | Unexpected error |
| 2 | Invalid config |
| 3 | Completed, but degraded |
| 4 | Budget exhausted |
| 5 | Offline cache miss |

## 19. Compliance, privacy and security

- **Source policy registry.** Every adapter declares its terms URL, auth, rate limit, cost model and access class (`official`, `aggregator` or `unofficial`). CI fails if any adapter is missing one.
- **Generic web fetches** obey robots.txt and per-host rate limits. They identify as `CareerSeer/<version> (+https://github.com/KVerder/CareerSeer)`.
- **Not allowed:** login-walled content, CAPTCHA solving, or rotating proxies to evade blocks.
- **What leaves the machine:**
  - search queries and posting or company URLs, sent to the providers that need them;
  - if an LLM is enabled, posting and company text plus keywords.
  - The CV is sent only if `llm.send_cv: true`, which is off by default.
- **Contacts data** stays local and is never sent anywhere.
- **Repository hygiene:**
  - the workspace is git-ignored;
  - a pre-commit hook blocks files under `profile/` and common secret patterns;
  - gitleaks runs in CI.

## 20. Cost and resilience

- **Budgets.** A ledger tracks requests and credits per provider per run.
  - The gateway refuses any request past the budget.
  - The provider is then marked exhausted, and the run `degraded`.
- **Errors:**
  - **Transient** (timeouts, 5xx, 429 with `Retry-After`): retry with exponential backoff, at most 5 attempts, with jitter drawn from the run RNG.
  - **Quota or auth** (401, 402, or 403 with a quota body): the provider's circuit breaker opens for the rest of the run.
  - **Fallbacks:** each capability has a fallback chain, for example `web_search: [brave, exa, firecrawl]`.
- **Resume.** Rerunning a failed run reuses stored responses and the stages that completed.

## 21. Technology choices

| Concern | Choice | Why |
|---|---|---|
| Language | Python 3.12–3.13 | Ecosystem for data, graphs and NLP |
| Environment | uv with `uv.lock` | Fast and reproducible |
| HTTP | httpx + tenacity | Testable with respx |
| Models and config | pydantic v2, pydantic-settings, ruamel.yaml | Strict validation; duplicate-key detection |
| CLI | Typer + Rich | Typed commands, readable output |
| Extraction | extruct (JSON-LD), trafilatura (text), pdfminer.six, python-docx | Deterministic |
| Matching | pyahocorasick, rapidfuzz, YAKE, lingua | Fast and deterministic |
| Taxonomy | ESCO v1.2, pinned | Open, multilingual, with a skill hierarchy |
| Embeddings (optional) | sentence-transformers with a small pinned model, on CPU | Free, local, private |
| Graphs | python-igraph + leidenalg; networkx | Leiden, exact betweenness, subset betweenness, oracle tests |
| Reports | Jinja2 (Markdown), openpyxl | |
| Network view | stdlib `http.server` (`ThreadingHTTPServer`); vendored Cytoscape.js and SheetJS, pinned by checksum | No framework dependency; works offline; no CDN calls |
| Scheduling | `schtasks`, `launchd`, cron, wrapped by `careerseer schedule` | Uses the OS scheduler; no daemon to keep alive |
| Quality | pytest, hypothesis, respx, syrupy, ruff, mypy, import-linter, pre-commit, gitleaks | |
| CI | GitHub Actions: Ubuntu and Windows × Python 3.12 and 3.13 | |

## 22. Repository layout

```
CareerSeer/
├── README.md  LICENSE  JOBLIST.md  pyproject.toml  uv.lock
├── docs/design.md
├── src/careerseer/
│   ├── cli.py  context.py  config.py  models.py
│   ├── gateway/  store/  runner/
│   ├── profile/      cv, preferences, keywords, esco
│   ├── sources/      ats/, boards/, aggregators/, search/, unofficial/
│   ├── extract/      jsonld, text, ats_detect, llm
│   ├── verify/  score/  cluster/  identify/
│   └── report/
├── tests/            unit/, contract/, e2e/, fixtures/
├── examples/profile/ fictional persona
└── .github/workflows/ci.yml
```

## 23. Testing strategy

- **Unit and property tests:**
  - URL canonicalisation is idempotent;
  - IDs are stable;
  - contributions add up to the total;
  - Pareto fronts match brute force on random sets;
  - rule evaluation doesn't depend on order.
- **Adapter contract tests** run on recorded responses. An opt-in weekly *canary* workflow with real keys detects API drift.
- **Golden end-to-end test:** a fixture snapshot of about 200 synthetic postings must produce the expected shortlist (snapshot test).
- **Determinism test:** see §15.
- **Graph oracle and known-answer tests:** see §13.6.
- **Coverage gate:** 90 % branch coverage on core packages.

## 24. Milestones

| M | Deliverable | Exit criteria |
|---|---|---|
| M0 | Design document (this) | Reviewed; open questions answered |
| M1 | Foundations: package, config, `RunContext`, gateway and store, runner, CLI skeleton, CI | Offline replay test passes on Ubuntu and Windows |
| M2 | Profile, keyword lock, query planner, `plan` | Lock built from the example CV; plan is deterministic |
| M3 | Research, Tier A: 7 ATS + 5 board adapters, JSON-LD, ATS pivot, watchlist | Contract tests pass; live canary green |
| M4 | Verification | Grounding and liveness tests; end-to-end fixture verified |
| M5 | Scoring, report v1 and the lead book (§14.2) | **First useful end-to-end run** (a vertical slice); workbook round-trip test |
| M6 | Clustering | Stability report; market map in the report |
| M7 | Identification, rescore propagation (§11.7), network view (§14.3) | Oracle tests; Pareto shortlist with explanations; view loads the workbook automatically; edits round-trip |
| M8 | Tiers B–E (JSearch, LinkedIn vendor), scheduler (§14.4), grounded LLM extraction | Budgets and fallbacks proven by fault-injection tests; `schedule install` verified on Windows |
| M9 | Polish and v0.1.0 release | Docs, example walkthrough, recall benchmark (G1) |

## 25. Risks

| Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|
| Source APIs change or close | Medium | Medium | Adapter isolation, contract tests, weekly canary |
| Aggregator terms or availability change | Medium | Medium | Opt-in, fallbacks, ATS-first design |
| Postings published only on LinkedIn are missed | High | Medium | ATS pivot and watchlist; opt-in Tiers B and C; gap documented in reports |
| Embedding quality or bias | Medium | Medium | Lexical features carry most of the weight; calibration from labels |
| Over-engineering for one user | Medium | Medium | Vertical slice at M5, before clustering and identification |
| Personal data leaks into the public repository | Low | High | git-ignore, pre-commit hook, gitleaks, fictional examples only |
| Determinism vs freshness | — | — | Explicit `live` and `offline` modes; manifests pin what each run saw |

## 26. Decision log

| ID | Decision | Alternatives considered | Rationale |
|---|---|---|---|
| D-1 | No direct scraping of LinkedIn, Glassdoor or Indeed; reach their listings through ATS boards, aggregators and opt-in unofficial APIs | Direct scraping | Their terms prohibit it, and ATS data is better |
| D-2 | ATS-first research with the ATS pivot | Board-first | Stable IDs, full text, exact liveness, free |
| D-3 | Canonical JSONL artifacts plus a content-addressed store | SQLite or DuckDB as the primary store | Diffable, hashable and simple; DuckDB can still query JSONL ad hoc |
| D-4 | A record/replay gateway as the backbone of determinism | Mocks in tests only | Makes real runs reproducible, not just tests |
| D-5 | LLM as an optional, grounded proposer | LLM as the extractor of record | Prevents unsupported claims |
| D-6 | Absolute scores with fixed calibration | Run-relative normalisation | Adding postings must not change other postings' scores |
| D-7 | Leiden on a kNN graph | HDBSCAN, k-means | Graph-native, seeded, and feeds identification |
| D-8 | Relationship data used only in identification | Relationship data in scoring | Keeps fit unbiased |
| D-9 | Pareto fronts over (final score, $\beta$), so self scores take precedence | A weighted sum; base score only | No trade-off weight needed; explains itself; the user's own judgement outranks the model's |
| D-10 | Python with uv | — | Ecosystem; lockfile |
| D-11 | The network view is served by a local launcher, not opened as a bare file | A self-contained HTML that reads the workbook from disk | Browsers block `file://` pages from reading other files, and editing needs a writer. The snapshot fallback keeps double-click working. |
| D-12 | Ledgers are the source of truth; the workbook is a regenerated view with user columns read back | Excel as the database | Survives a corrupted or locked workbook; keeps judgement as data (principle 2) |
| D-13 | Rescore propagation by strongest-path shrinkage (§11.7) | Personalised PageRank; label propagation over the whole graph | Local, bounded, and decomposes per rated job, so every adjustment can be explained in one line |
| D-14 | OS scheduler for recurring runs | A resident daemon | Nothing to keep alive; survives reboots; catches up on missed runs |
| D-15 | Tier B default JSearch (pay as you go); Tier C LinkedIn default Bright Data, HarvestAPI fallback; never login-based tools | Direct LinkedIn scraping; login-based tools | Cost about $3 a month for daily use; avoids risk to the user's account; vendor-swappable after the Proxycurl precedent |
| D-16 | Scheduled runs re-check every open lead at its listing and mark it expired when it is no longer listed | Expire leads that today's searches did not return | Search results are ranked and truncated, so absence from them is not evidence; checking the listing is, and ATS checks are free |

## 27. Open questions for the owner

| # | Question | Default if unanswered |
|---|---|---|
| Q1 | ~~Which paid providers to enable?~~ **Answered 7 Dec 2026:** JSearch (Tier B) and a LinkedIn vendor (Tier C), see D-15. Still open: monthly budget cap. | $10 per month across providers |
| Q2 | Embeddings: a local CPU model (free, ~100–500 MB download) or an API? | TF-IDF by default; a local model as an optional extra |
| Q3 | Allow LLM use at all (keyword expansion, extraction fallback, cluster labels)? | Off |
| Q4 | Build the optional contacts layer (LinkedIn data export, local only)? | Yes, opt-in |
| Q5 | Licence: MIT or Apache-2.0? | MIT |
| Q6 | Which job markets to test the Tier A adapters against first? | The example profile's (Germany, Netherlands) |
| Q7 | In $G_\text{profile}$, should the user node connect only to skills, or also to past employers and domains? This changes what "bridge" means. | Skills only |
| Q8 | Rescore propagation: how far and how fast should one rating travel (hops $h$, prior strength $\kappa$)? | $h = 2$, $\kappa = 1.0$ |

## 28. Glossary

| Term | Meaning |
|---|---|
| ATS | Applicant tracking system (Greenhouse, Lever, Ashby, …) that hosts an employer's job board |
| ATS pivot | Turning one search hit into the employer's full job board through its ATS API |
| Bridge role | A posting on the shortest paths between different skill areas or job families |
| Claim | A fact about a posting or company, with evidence and a status |
| Grounding | Checking that a claim's quote appears verbatim in a stored source document and supports the value |
| Keyword lock | The reviewed, frozen keyword list that research reads |
| Liveness | Whether a posting is still open, with when and how that was checked |
| Pareto front | A set of items that no other item beats on every objective |
| Run clock | The fixed `as_of` timestamp of a run; stages never read the system time |
| Skill area | A user-defined group of related skills, for example "economics" or "machine learning" |
| Snapshot | The exact set of stored responses a run used, pinned in its manifest |

## 29. References

- Brandes, U. (2001). A faster algorithm for betweenness centrality. *Journal of Mathematical Sociology*, 25(2), 163–177.
- Burt, R. S. (2004). Structural holes and good ideas. *American Journal of Sociology*, 110(2), 349–399.
- Campos, R., et al. (2020). YAKE! Keyword extraction from single documents using multiple local features. *Information Sciences*, 509, 257–289.
- European Commission. ESCO: European Skills, Competences, Qualifications and Occupations, v1.2.
- Freeman, L. C. (1977). A set of measures of centrality based on betweenness. *Sociometry*, 40(1), 35–41.
- Guimerà, R., & Amaral, L. A. N. (2005). Functional cartography of complex metabolic networks. *Nature*, 433, 895–900.
- Schema.org. `JobPosting` type. https://schema.org/JobPosting
- Traag, V. A., Waltman, L., & van Eck, N. J. (2019). From Louvain to Leiden: guaranteeing well-connected communities. *Scientific Reports*, 9, 5233.

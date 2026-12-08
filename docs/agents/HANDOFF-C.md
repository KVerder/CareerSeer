# HANDOFF - Agent C: extended sources

| | |
|---|---|
| **Branch** | `agent-c/extended-sources` (C changes based on integration checkpoint `10bb189`) |
| **Based on** | A's profile/planner/config checkpoint `db63b15` and Gateway rate-policy checkpoint `10bb189`; the C2 module and planner are now integrated |
| **Gate** | On `10bb189` plus C tests: pytest `324 passed, 93.07%` (coverage threshold 90%); source suite `39 passed`; Ruff check/format and strict mypy pass. `lint-imports` unavailable (`import_linter` missing; network unavailable). |

## Done

- C2 `SourcePolicy`, `Query`, `RawPosting`, `KeywordLock`, `Preferences`, `Source` contracts and source registries.
- JSearch supports OpenWeb Ninja and RapidAPI, cursor pagination, per-request charges, publisher provenance, duplicate removal, and only positive title/skill/domain lock terms.
- SerpApi Google Jobs supports `next_page_token` paging.
- JSearch and SerpApi expose conservative page-cap request/cost estimates. Budget exhaustion mid-query stops pagination, preserves partial results, and marks the final Runner manifest degraded through Gateway state.
- Opt-in Bright Data and HarvestAPI LinkedIn vendors use gateway-only requests, reject login-cookie/session inputs, reserve configured maximum record cost, and bound Bright Data polling through the injected clock. Bright Data remains inactive until its non-secret dataset ID is configured. 401/402/403 fallback to HarvestAPI is covered.
- Brave and Firecrawl adapters provide provider-attributed fallback and degraded outcomes. Malformed Brave `web` shapes are handled safely.
- Companies House search/profile/officer-count enrichment emits claims with exact response-value quotes. Zefix is a policy-only shell pending credentials.
- Provider-agnostic gateway LLM client validates output schema, drops fields without verbatim document quotes, and omits the CV unless `send_cv=True`.
- Every source policy declares validated canonical API `request_hosts`. Pagination/per-record adapters expose conservative per-query request and cost estimates for A's planner.
- Synthetic fixtures and offline tests cover auth, replay, budgets, opt-in, malformed/empty results, deduplication, pagination, grounding, and CV privacy.

## Not done, or partly done

| Item | State | Why | Suggested next step |
|---|---|---|---|
| Core normalization of `RawPosting.publisher` | Pending integration | A added `Posting.publisher`; C supplies `RawPosting.publisher` | Map the raw value through unchanged in core normalization |
| Runtime source execution and selected-source wiring | Pending integration | A's strict source config and planner are integrated, but no production run-stage caller invokes the selected adapters yet | Wire configured and budgeted sources into the research stage; verify normalized postings and provider fallback in the run |
| Per-source host throttling | Partly integrated | Gateway accepts host intervals and C tests prove `source_host_intervals()` reaches the limiter; selected-source intervals are not yet passed by a production Gateway factory | Pass `source_host_intervals(selected_sources)` into `Gateway(host_min_interval_s=...)` during run assembly |
| JSON-LD/ATS pivot extraction handoff | Pending core entry point | No stable extraction entry point was available while building | Use `UrlExtractor` in `sources.search.base` until core defines the entry point |

## Deviations from the spec

| Spec reference | What I did instead | Why |
|---|---|---|
| Agent C §3.1 JSearch default $0.005/request | Charge every request, including continuation pages, and reserve `max_pages × $0.005` in the planner estimate | Matches PAYG/request pricing and accounts for the configured pagination cap |
| Agent C §3.2 Bright Data cost-per-record | Reserve `record_cap × $0.0025` on the trigger; charge polling/download at $0; default cap 100 | The provider bills per record. This reserves the maximum up front using the published LinkedIn dataset starting price ($250/100,000 records) as a conservative ceiling. Verify account-specific API pricing before enabling. |
| Agent C §3.2 HarvestAPI cost-per-record | Reserve `record_cap × $0.001` on the sync actor request; default cap 100 | Actor pricing starts at $1 per 1,000 job details; `maxItems` constrains paid results. |
| Agent C §3.4 Zefix access | Policy-only adapter shell with Basic auth policy; no requests | BFJ issues credentials on request; no public rate or price limit was found. |

## Provider documentation checked 2026-12-08

| Provider | Endpoint and auth | Pagination | Published limit and pricing basis | Documentation |
|---|---|---|---|---|
| OpenWeb Ninja JSearch | `GET https://api.openwebninja.com/jsearch/search-v2`, `x-api-key`; RapidAPI `GET https://jsearch.p.rapidapi.com/search-v2`, `X-RapidAPI-Key` and `X-RapidAPI-Host` | `data.cursor`; max 20 pages, up to 10 jobs/page | PAYG $0.005/request, 5 req/s | [API/pricing](https://www.openwebninja.com/api/jsearch), [terms](https://www.openwebninja.com/terms), [API reference](https://github.com/Open-Web-Ninja/openwebninja-skills/blob/main/openwebninja/apis/jsearch/README.md) |
| SerpApi Google Jobs | `GET https://serpapi.com/search`, `engine=google_jobs`; API key query AuthSpec, redacted in gateway records | `serpapi_pagination.next_page_token`; up to 10 results/page | Free tier 250 searches/month; adapter charges $0.025/request and uses a conservative 72s interval | [API](https://serpapi.com/google-jobs-api), [pricing](https://serpapi.com/) |
| Bright Data LinkedIn Jobs dataset | `POST /datasets/v3/trigger?dataset_id=…`, then progress and snapshot GETs; Bearer token | Async trigger/poll/download; max 12 polls, 5s through `Gateway.wait` | Per-record billing; cap reservation uses $0.0025/record; polling/download cost $0 | [Fetch API](https://brightdata.com/products/fetch-api), [dataset pricing](https://brightdata.com/pricing/datasets), [LinkedIn jobs](https://brightdata.com/solutions/data-collection/linkedin) |
| HarvestAPI via Apify | `POST /v2/actors/harvestapi~linkedin-job-search/run-sync-get-dataset-items`; Bearer token | One synchronous run, `maxItems=record_cap` | From $1/1,000 job details; adapter reserves $0.001/item | [Apify endpoint](https://docs.apify.com/api/v2/actor-run-sync-get-dataset-items-post), [Actor input/pricing](https://apify.com/harvestapi/linkedin-job-search/input-schema) |
| Brave Search | `GET https://api.search.brave.com/res/v1/web/search`; `X-Subscription-Token` | `offset` pages; max 20 results, offset max 9; adapter uses one page | $5/1,000 requests, 50 QPS; adapter interval 20ms | [API](https://api-dashboard.search.brave.com/api-reference/web/search/get), [limits](https://api-dashboard.search.brave.com/documentation/guides/rate-limiting), [pricing](https://brave.com/search/api/), [terms](https://api-dashboard.search.brave.com/terms-of-service) |
| Firecrawl Search | `POST https://api.firecrawl.dev/v2/search`; Bearer token | `data.web`; adapter requests 10 results | 2 credits/10 results; at $5/1,000 credits, $0.01/10 results. Free search limit 5/min; adapter interval 12s | [Endpoint](https://docs.firecrawl.dev/api-reference/endpoint/search), [limits](https://github.com/firecrawl/firecrawl-docs/blob/main/rate-limits.mdx), [pricing](https://www.firecrawl.dev/pricing), [terms](https://www.firecrawl.dev/terms-of-service) |
| Companies House | Search, company profile, and officers GETs; API key as Basic username and blank password, encoded by Gateway | Search returns first 20; officer count uses `total_results` | 600 requests/5 minutes; adapter interval 0.5s | [Authentication](https://developer.company-information.service.gov.uk/authentication/), [search](https://developer.company-information.service.gov.uk/api/docs/search/companies/company-number/), [profile](https://developer.company-information.service.gov.uk/api/docs/company/), [officers](https://developer.company-information.service.gov.uk/api/docs/officers/), [guidelines](https://developer.company-information.service.gov.uk/developer-guidelines/) |
| Swiss Zefix | PublicREST API; HTTP Basic credentials requested from BFJ | Policy shell only; REST docs/Swagger linked by BFJ | Public page states no rate or price limit; access requires credentials | [BFJ page](https://www.bj.admin.ch/en/handelsregister-zefix-und-regix), [Swagger UI](https://www.zefix.admin.ch/ZefixPublicREST/swagger-ui/index.html) |
| LLM client | Provider-agnostic OpenAI-compatible chat-completions transport; Bearer AuthSpec | One request, caller-pinned model | No provider chosen, so no vendor rate/cost claim; optional and no live calls/keys | Provider documentation is intentionally not selected |

## Stubs to remove at merge

| Stub | Replaced by | How to swap |
|---|---|---|
| `careerseer.sources.base` created on C branch under the C2 stub clause | Canonical C2 base module retained on the integration branch, including required `request_hosts` | Rebase complete; retain the integrated canonical module |
| Synthetic source fixtures | No production fake | Keep fixture data for offline contract/replay tests |

## Shared-file changes

- `pyproject.toml`: no dependencies added; existing dependencies suffice. No `uv.lock` changes.
- `cli.py`: C adds no top-level command.

## Adversarial review log

| Round | Reviewer | Blocker / major found | Fixed | Deferred |
|---|---|---|---|---|
| Breaker pass | Scripted Gateway and Runner tests | Found registry config reuse, malformed Brave response handling, JSearch query-kind filtering gaps, and pagination aborting on exhausted budgets. Fixed each. Regression tests verify config conflicts reject, malformed Brave shapes return empty, negative/location terms are filtered, and a mid-query budget stop completes with a degraded Runner manifest. Verified 401/402/403 Bright Data → HarvestAPI fallback. | `0df2964` | None |
| Auditor pass | Manual source-by-source review against C2, privacy, and current provider docs checked 2026-12-08 | Verified AuthSpec secret flow/redaction, bounded run-clock polling, default CV privacy, quote grounding, API host declarations, conservative pagination/per-record estimates, and corrected provider terms/rate policies. Planner budget estimation and Gateway host limiter wiring have regression coverage; production run assembly and publisher normalization remain A-owned integration work. | `0df2964` | A's run-stage integration checkpoint |

## Questions for A

- Map `RawPosting.publisher` to `Posting.publisher` unchanged during normalization.
- Pass `source_host_intervals(selected_sources)` to Gateway's `host_min_interval_s` during source-run assembly.
- Wire the already-integrated strict source config and planner into the research run, including publisher normalization.

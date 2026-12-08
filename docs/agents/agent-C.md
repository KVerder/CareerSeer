# Agent C: extended sources

**Mission.** Give CareerSeer reach beyond free official APIs. That means:
- the Google-for-Jobs aggregator that covers LinkedIn, Indeed and Glassdoor listings;
- opt-in LinkedIn vendors;
- the keyword web-search layer;
- company enrichment;
- a grounded LLM extraction fallback.

All of it must be budgeted, fault-tolerant and fully offline in tests.

## 0. Setup (run once)

```sh
cd "$REPO"
git worktree add "$WORKTREES/agent-c" -b agent-c/extended-sources main
cd "$WORKTREES/agent-c"
export UV_PROJECT_ENVIRONMENT="$VENV/careerseer-c"
uv sync --locked
uv run pytest -q        # the baseline must pass before you change anything
```

## 1. Read first

- [README.md](README.md): the team plan and its rules. **Mandatory.**
- [design.md](../design.md) §9 (all of it, especially §9.2 tiers B–E and §9.3), §10.4 (grounding), §15, §19, §20, and decisions D-1, D-5 and D-15.
- [contracts.md](../contracts.md) C2 (your interface) and C6.
- Existing code: `careerseer/gateway/**`, especially `HttpRequest`, `AuthSpec`, `Response`, budgets and circuit breakers. Also `careerseer/budget.py`, `credentials.py`, `models.py` (`Claim`, `Evidence`, `Posting`) and `testing/transport.py`.

## 2. You own

`src/careerseer/sources/{aggregators,unofficial,search,enrichment}/**`, `src/careerseer/extract/llm.py`, the matching `tests/sources/**` folders, and `tests/fixtures/sources/<your sources>/**`. Also your HANDOFF file and dependency lines in `pyproject.toml`.

- If `main` has no `careerseer/sources/base.py` or registry yet, create them on your branch **exactly** as in C2. A reconciles them at merge.
- You add no top-level CLI commands. Sources are configured in YAML.

## 3. Scope

**Every adapter:**
- implements C2, with a `SourcePolicy` (terms URL, auth, rate limit, cost, access class);
- is registered;
- has recorded synthetic fixtures shaped like the real API and contract tests;
- sends all requests through the gateway with secrets via `AuthSpec`.

**Tier B and C adapters** (JSearch, SerpApi, Bright Data, HarvestAPI) also implement `SupportsLookup` (C2) wherever the provider can fetch a single posting, so the re-check of earlier leads can use them (design §14.4). Where a provider cannot, record that in the HANDOFF doc-check table.

**Before writing each adapter, read the provider's current public API docs.** Record in your HANDOFF the endpoint, auth scheme, pagination, rate limits and the date you checked. Where the docs and this brief disagree, follow the docs and record a deviation.

### 3.1 Tier B: aggregators (`sources/aggregators/`)

- **JSearch (OpenWeb Ninja) is the default.**
  - Support both access routes: the OpenWeb Ninja portal and RapidAPI (`sources.jsearch.via`).
  - Cost model: pay as you go, 0.005 USD per request (design §9.2 table). Budget by request.
  - Queries come from the keyword lock and preferences: title × location, a recent-date filter, country. Paginate until the budget or the plan cap runs out.
  - Parse into `RawPosting`, including the original publisher (for example "LinkedIn"). Ask A in your HANDOFF to add a `publisher` field to `RawPosting` and `Posting`; until then, keep it in a `publisher` attribute on your parser's output and test it.
- **SerpApi Google Jobs:** optional, same pattern.

### 3.2 Tier C: LinkedIn vendors, opt-in (`sources/unofficial/`)

- **Interface.** A `LinkedInJobsVendor` protocol with two implementations, registered as `linkedin_brightdata` (primary) and `linkedin_harvestapi` (fallback):
  - **Bright Data's LinkedIn jobs API:** asynchronous (trigger, poll, download), modelled as a sequence of gateway requests. Polling uses the run clock and is bounded. Cost is per record.
  - **HarvestAPI via Apify:** the synchronous run-and-get-items endpoint.
- **Policy.** `access_class="unofficial"` and `requires_opt_in=True`. With `allow_unofficial` unset, they plan zero queries, and a test proves it.
- **Never** use or accept login cookies or session tokens. Add a test that the config schema rejects them.

### 3.3 Tier D: web search (`sources/search/`)

- **`SearchProvider` protocol:** `search(query, *, gateway) -> list[SearchResult(url, title, snippet, rank)]`.
- **Adapters:** Brave Search API and Firecrawl search.
- **Fallback chain from config** (for example `web_search: [brave, firecrawl]`):
  - on budget exhaustion or an open circuit breaker, move to the next provider;
  - record which provider served each query;
  - if all are down, return a degraded result, never an exception into the stage.
- **`WebSearchSource`** turns search results into candidate URLs for A's extraction and ATS pivot (design §9.4). If `careerseer.extract` on `main` has no JSON-LD or ATS-pivot entry point yet, define the call you need as a `Protocol` in your module, list it under "Questions for A", and test against a fake.

### 3.4 Tier E: company enrichment (`sources/enrichment/`)

- **UK Companies House adapter:** company search and company profile. Output: `Claim`s (incorporation date, status, SIC codes, officers count) with `Evidence` quotes taken verbatim from the stored response, so A's grounding check (§10.4) passes.
- **Swiss Zefix:** the adapter shell plus a policy only, because access needs credentials obtained on request. Record this in the HANDOFF.

### 3.5 Grounded LLM extraction (`extract/llm.py`), off by default

- A provider-agnostic `LLMClient` protocol. Requests go through the gateway, so they are recorded and replayed like any HTTP call (design §15).
- **Output:** a schema-validated list of fields, each with a verbatim `quote`. Run a quote-presence pre-check against the document text, and drop any field whose quote is absent.
- The model ID is pinned in config.
- **Privacy:** the CV is never sent unless `llm.send_cv: true` (design §19); test that it isn't.
- A fake client in tests. **No live calls, no keys.**

### 3.6 Fault injection (design §20)

Use the scripted transport to prove each of these:
- 429 with `Retry-After` is honoured through the run clock;
- 5xx is retried, then degrades;
- 401, 402 and 403-quota open the circuit breaker, after which the fallback serves;
- budget exhaustion in the middle of a query stops cleanly and the stage is marked degraded;
- malformed JSON and empty pages are handled;
- duplicates across pages are removed;
- pagination stops at the last page;
- offline replay gives identical postings.

## 4. Done means

- Every adapter is registered with a policy; contract tests and fault-injection tests pass.
- The test suite makes zero network calls.
- Unofficial sources are gated by `allow_unofficial`; login-based access is rejected.
- The full gate passes.
- The adversarial loop from [README.md](README.md) §3 is complete. The auditor checks, specifically:
  - secrets never appear in fixtures, logs, request keys or stored URLs;
  - each policy's terms URL is real and current.
- You have rebased onto `main` after block B3 lands and reconciled with the real `sources/base.py`.
- `docs/agents/HANDOFF-C.md` is committed, with the per-provider doc-check table. Then stop and report.

## 5. Launch prompt (the owner pastes this into your session)

> You are Agent C on the CareerSeer team. REPO=`<repo path>` WORKTREES=`<worktrees folder>` VENV=`<venvs folder>`. Read `docs/agents/README.md` and `docs/agents/agent-C.md` in REPO and carry them out completely, starting with the setup in §0. Work autonomously. Stop only when §4 "Done means" is met, then report your HANDOFF summary.

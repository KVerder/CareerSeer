# CareerSeer

**From a CV to a verified, explained shortlist of job opportunities: deterministic, private, and network-aware.**

> **Status: foundations (M1).** The package, configuration, recording HTTP gateway, response store, stage runner and command-line skeleton exist; the five stages do not run yet. Start with the [design document](docs/design.md); progress is tracked in [JOBLIST.md](JOBLIST.md) and departures from the design in [docs/deviations.md](docs/deviations.md).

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

## Try it

Requires Python 3.12 or 3.13 and [uv](https://docs.astral.sh/uv/).

```sh
uv sync
uv run careerseer init ~/job-search     # careerseer.yaml + workspace with a fictional example profile
export CAREERSEER_CONFIG=~/job-search/careerseer.yaml
uv run careerseer config check          # validates everything, runs nothing
uv run careerseer status
```

Keep the search folder outside this repository: it will hold your CV and results.

API keys go in environment variables (`CAREERSEER_ADZUNA_APP_KEY`, ...) or a git-ignored `.env` next to `careerseer.yaml`, never in YAML.

| Exit code | Meaning |
|---|---|
| 0 | OK |
| 1 | Unexpected error |
| 2 | Invalid config |
| 3 | Completed, but degraded |
| 4 | Budget exhausted |
| 5 | Offline cache miss |

## Development

```sh
uv sync --locked
uv run pre-commit install               # ruff, mypy, import-linter, gitleaks, privacy guard
uv run ruff check && uv run ruff format --check
uv run mypy                             # strict
uv run lint-imports                     # D-8: scoring never imports relationship data
uv run pytest                           # offline; branch coverage >= 90 %
```

Tests never touch the network: sockets to anything but loopback are refused, and the gateway runs against scripted transports and recorded fixtures. `careerseer.testing.demo` is a small fictional pipeline that the determinism tests record once and replay offline in fresh interpreters; its artifact hashes are pinned in `tests/golden/`, so CI on Ubuntu and Windows proves byte-identical output.

## Licence

[MIT](LICENSE)

# HANDOFF - Agent B: network view

| | |
|---|---|
| **Branch** | `agent-b/network-view` @ implementation checkpoint `8d78855` |
| **Based on** | `reconcile/onedrive-on-github` @ `b458a9b` (rebase: yes; rebase onto A C4 and D C3 still pending) |
| **Gate** | Ruff pass; format pass; mypy pass (85 files); lint-imports blocked by offline uv resolver; pytest 287 passed / 1 skipped / 94.06%; Node 5 passed |

## Done

- JOBLIST item: “Network view: `careerseer view` local server, token, CSP; HTML auto-loads the workbook from its own folder; snapshot fallback; launcher scripts (§14.3)” — implementation and focused tests are present; final integration gates remain pending below.
- Server: loopback-only, random fragment token, strict Host validation on supported and unsupported methods, hardened/no-store responses, workbook watcher, traversal/symlink/dotfile blocking, load-error page, and clean shutdown.
- Page: deterministic standalone HTML with inlined JS/CSS and exact CSP hashes, C1 workbook parsing, snapshot mode, filters/panels/market map/runs, SVG graph, drawer, editing flows, zoom/pan, label placement, semantic zoom and rescore ripple.
- Launcher generation and `careerseer view --write-launchers`; launcher CLI test exercises `careerseer view --config … --write-launchers` with a spaced config path.
- Review regressions: failed workbook imports retry; pending ledger projection is retried after unlock even when workbook mtime is unchanged; malformed workbook renders a path-specific plain error; HEAD returns no body; launcher `--config` works after the subcommand.

### §11 acceptance map

| Brief §11 item | Implementation / evidence | Status |
|---|---|---|
| Launcher opens workbook graph; file snapshot banner | CLI and launcher generation; snapshot tests and Node XLSX fixture test | Implemented; browser launch not visually verified |
| Eight fixed cluster hues, Other, territories and names | Stable workbook slot colors and SVG territories/labels; C1 fixture page test | Implemented |
| Node anatomy, NEW pulse, hover/selection, pin/unpin | SVG node renderer and Pin edits; fixture/fake-service coverage | Implemented; UI interaction not browser-tested |
| Edge width/states/editing/create/remove/undo | SVG edges, live slider/wheel/key preview, Shift-drag, Delete and inverse edits | Implemented; live C4 integration pending |
| Rescore ripple and undo | Pure ripple scheduler Node test verifies rated/first-hop/second-hop order; UI applies EditResult | Implemented; live C4 integration pending |
| Spring model and strength shortens distance | Consumes supplied `x`/`y`; layout computation is D-owned | Pending D C3 integration/gate |
| Local relaxation, pinned nodes, undo restores positions | Fake service test covers endpoints + one-hop, pin exclusion, inverse position restore | Fake contract coverage only; pending A C4 integration |
| Stable layout across runs | Browser never computes layout; displays workbook coordinates | Pending D C3 integration/gate |
| Non-overlapping labels and semantic zoom | Greedy placement and thresholds; Node test checks collisions and threshold behavior | Implemented/tested |
| Light/dark themes and toggle | CSS palette variables and persisted toggle | Implemented; screenshot check blocked because browser app approval timed out |
| Four-panel navigation and keyboard rules | Panel controls and keyboard handler | Implemented; UI interaction not browser-tested |
| All states, no external requests, token writes | Live/snapshot/locked/degraded/empty/load-error paths; CSP and server security tests | Implemented; browser states not visually checked |

## Not done, or partly done

| Item | State | Why | Suggested next step |
|---|---|---|---|
| A C4 integration | Pending | `careerseer.service` has not landed on A's branch; B uses the fixture-backed fake and contract-shaped `ServiceProtocol`. | Rebase on A's B5 checkpoint; run real-service edge/rescore/undo tests. |
| D C3 integration | Pending | D's layout commit is not yet present; B only reads and displays workbook `x`/`y`. | Rebase on D's layout checkpoint and rerun layout acceptance tests. |
| Browser visual and launcher launch check | Blocked here | CUA browser-app selection timed out waiting for approval; loopback browser client access is also OS-denied. | Run screenshots in light/dark and launcher startup on the owner's local PowerShell after integration. |
| Full pytest integration | Passed on the implementation checkpoint | 287 passed, 1 skipped in 12m12s; total coverage 94.06%. Post-checkpoint view suite: 21 passed, 1 skipped in 2m59s. The skip is only the real loopback client test, because Windows denied the socket; handler-level request tests ran. | Rerun after C4/D integration. |
| `lint-imports` and lockfile | Blocked | `uv run --offline lint-imports` cannot resolve the Python >=3.15 split because `httpx>=0.27` is absent from cache; no network was available. `uv.lock` is therefore unchanged. | A resolves/updates `uv.lock` during integration, then rerun `lint-imports`. |
| Runtime dependency | Pending A | B adds `openpyxl>=3.1` to dev dependencies for fixture generation. The page reader needs it at runtime; A said the C1 writer will add it as a runtime dependency. | Verify A's pyproject change during merge. |

## Deviations from the spec

| Spec reference | What I did instead | Why |
|---|---|---|
| §11 visual check | No screenshots captured. | Browser app approval timed out; report as unverified, not passed. |
| §5.3 and §6.3 | B consumes workbook positions and tests the fake service boundary; no browser layout or real-service relaxation. | Layout is D-owned and `careerseer.service` is A-owned; those commits are pending. |

## Test invocations

- `node --test tests/js/*.mjs` — 5 passed.
- Ruff check and format check on `src/careerseer/view`, `tests/view`, and `tests/js` — passed.
- `mypy` (strict project configuration) — passed, 85 files.
- Post-checkpoint `pytest tests/view` — 21 passed, 1 narrowly skipped; the separate full suite above is from the implementation checkpoint before the pending-marker retry change.
- Full pytest command in the offline environment: PowerShell set `PYTHONPATH` to the B source directory plus the local site-packages containing the project test dependencies, set `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`, then ran `python -m pytest -p pytest_cov -W 'ignore::UserWarning'` — 287 passed, 1 skipped, 94.06% coverage.
- `uv run --offline lint-imports` — blocked before execution because the cache has no `httpx>=0.27` wheel for the Python >=3.15 resolver split.

## Stubs to remove at merge

| Stub | Replaced by | How to swap |
|---|---|---|
| `tests/view/fake_service.py` | `careerseer.service` C4 implementation | Keep fake as offline test fixture; construct the view with the real service in integration tests. |
| `tests/view/fixture_workbook.py` | C1 leadbook writer for production | Keep the generator as a test fixture. |

## Shared-file changes

- `pyproject.toml`: added `openpyxl>=3.1` to dev dependencies; `uv.lock` not updated due offline resolver failure.
- `src/careerseer/cli.py`: one import and one `app.add_typer` registration line; `view` subcommand adds its own `--config` option for the documented launcher command.

## Adversarial review log

| Round | Reviewer | Blocker / major found | Fixed (commit) | Deferred (reason) |
|---|---|---|---|---|
| 1 | Root / supervisor | Host validation did not cover all methods; untrusted `javascript:` URL could be assigned to link; empty workspace GET could 404. | Working tree: all-method Host guard, safe HTTP(S)-only URLs, generated empty front door with tests. | None |
| 2 | Root read-only review | Watcher advanced mtime before failed import; corrupt workbook crashed startup; HEAD sent a response body. | Working tree: retry on import/refresh failure, sanitized load-error model/page, bodyless HEAD; targeted tests pass. | None |
| 3 | CLI integration check | Generated launcher syntax placed `--config` after `view`, where the subcommand rejected it. | Working tree: view-local `--config` and CLI launcher test. | None |

## Questions for A

- Please confirm the C1 runtime `openpyxl` dependency is included with the leadbook writer.
- The view sends only inverse `EdgeEdit`s; the service should retain prior moved-position data and return the exact restored points for a matching inverse, as discussed.

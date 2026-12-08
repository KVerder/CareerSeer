# HANDOFF - Agent D: layout engine and scheduler

| | |
|---|---|
| **Branch** | `agent-d/layout-schedule` @ pending commit |
| **Based on** | `reconcile/onedrive-on-github` @ `b458a9b` (rebase pending) |
| **Gate** | ruff, format, mypy, lint-imports passed; pytest `308 passed, 1 skipped, 93.90%`; Node n.a. |

## Done

- JOBLIST items to tick: Agent D layout engine and recurring scheduler work; A still needs to wire `RunLock` around `careerseer run`.
- Acceptance checklist items met:
  - C3 signatures and pure-layout import boundary; deterministic sorted layout, seeded initialization, pins, bounded anchors, exact repulsion through 1,500 nodes, deterministic Barnes-Hut above, local relaxation, collision handling, strong-link tests, clique and bridge checks.
  - C5 `careerseer schedule install|status|remove`, injectable command runner, dry-run path that never constructs the real runner, Windows Task Scheduler XML, launchd plist, cron marker replacement, and atomic cross-process run lock.
  - Static gates pass: `ruff check .`, `ruff format --check .`, `mypy src tests`, and `lint-imports` (5 contracts kept). Focused D tests: 41 passed, 1 skipped. Latest full `pytest -q`: 308 passed, 1 skipped, 93.90% coverage in 230.63s.

## Not done, or partly done

| Item | State | Why | Suggested next step |
|---|---|---|---|
| 2,500-node / 25,000-edge runtime under 20 seconds | Not met in this execution environment | The exact opt-in benchmark was stopped at about 270 seconds without completing. Best measured NumPy force evaluation was about 0.166 seconds; the sparse-frontier experiment took about 0.64 seconds and was reverted. The 600-step target is not demonstrated and remains unmet. | Keep the correctness-preserving NumPy implementation. Revisit after agreeing a runtime/spec tradeoff; do not claim benchmark acceptance. |
| Full test gate | Passed | Latest full `pytest -q`: 308 passed, 1 skipped, 93.90% coverage in 230.63 seconds. The skipped case is the opt-in layout benchmark, separately interrupted at about 270 seconds. | Rerun after integration/rebase. |
| Rebase to current `main` | Pending | Current `main` is a duplicate-history import of the same team-split tree; rebase needs confirmation from lead after commit. | Rebase and rerun the full gate before merge. |

## Deviations from the spec

| Spec reference | What I did instead | Why |
|---|---|---|
| Network-view brief §5.3 performance | Recorded the benchmark miss rather than claiming the 20-second target. | The measured runtime is far above the target in this environment; preserving the required 600 force integration steps took priority over an inaccurate faster approximation. |
| C5 scheduler portability | launchd and cron accept daily schedules (including `24h`) and hour intervals that divide 24, preserving the requested local start minute. They reject unanchored intervals such as `2d`, `5h`, or `30h` with `SchedulerError`. Windows accepts the full `Nh`/`Nd` interval syntax. | launchd and cron cannot express every requested elapsed interval anchored to `--at`; silently substituting `StartInterval` or a resetting cron field would change the user's schedule. |

## Stubs to remove at merge

| Stub | Replaced by | How to swap |
|---|---|---|
| None | N/A | The shared `ScheduleConfig` already exists in `config.py`; no D-owned stub needs removal. |

## Shared-file changes

- `pyproject.toml`: added the `pure-layout` import-linter contract; no dependencies changed.
- `src/careerseer/cli.py`: added only the schedule app import and `app.add_typer(..., name="schedule")` registration lines.

## Adversarial review log

| Round | Reviewer | Blocker / major found | Fixed (commit) | Deferred (reason) |
|---|---|---|---|---|
| 1 | Breaker pass | Windows text-mode newline translation made run-lock release leave `.run.lock`; a timezone-specific test assumed UTC was local. | Fixed in worktree: lock opened with `O_BINARY` where available; test clock made local-time aware. | None |
| 2 | Auditor pass | launchd `StartInterval` and cron step fields could discard `--at` or reset elapsed cadence. | Fixed in worktree: anchored calendar schedules for representable combinations; explicit rejection and tests for unsupported combinations. | Unsupported intervals remain a documented platform limitation. |
| 3 | Performance breaker | 2,500/25k layout exceeds target; quadtree traversal and initial coincident-node collision work dominate. | Added deterministic pre-separation, cached force topology, vectorized Barnes-Hut evaluation, collision guarantee, zero-charge centroid fallback, and anchor/pin constraints. | Exact 600-step benchmark stopped at about 270s; target remains unmet. |

## Questions for A

- Please wire `with RunLock(workspace):` around `run`, as coordinated.
- Please resolve the intended `main` history for the final D rebase; the current local `main` has the same team-split tree on a separate imported commit chain.

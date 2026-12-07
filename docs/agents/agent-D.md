# Agent D: layout engine and scheduler

**Mission.** Build two independent pieces the rest of the team relies on:
1. **The spring-model layout engine** (contract C3). It makes the map show similarity: strong links pull jobs together, clusters form on their own, and bridges sit between them.
2. **Recurring runs** (contract C5): `careerseer schedule` and the run lock.

Both are pure enough to finish without waiting for anyone.

## 0. Setup (run once)

```sh
cd "$REPO"
git worktree add "$WORKTREES/agent-d" -b agent-d/layout-schedule main
cd "$WORKTREES/agent-d"
export UV_PROJECT_ENVIRONMENT="$VENV/careerseer-d"
uv sync --locked
uv run pytest -q        # the baseline must pass before you change anything
```

## 1. Read first

- [README.md](README.md): the team plan and its rules. **Mandatory.**
- [network-view-brief.md](../network-view-brief.md) §5.3 (the force model and its constants) and §6.3 (local relaxation).
- [design.md](../design.md) §14.4 (scheduling) and §15 (determinism).
- [contracts.md](../contracts.md): C3 and C5 (you own both), and C6.
- Existing code: `careerseer/rng.py`, `context.py`, `workspace.py`, `cli.py`, `config.py`, `system.py`, and the import-linter contracts in `pyproject.toml`.

## 2. You own

`src/careerseer/layout/**`, `src/careerseer/schedule/**`, `src/careerseer/runlock.py`, `tests/layout/**` and `tests/schedule/**`. Also your HANDOFF file, the two `cli.py` registration lines, and dependency and import-linter lines in `pyproject.toml`.

- `config.py` belongs to A. Define `LayoutParams` and `ScheduleSpec` in your own modules; A adds the config sections at merge.

## 3. Scope

### 3.1 Layout engine (`careerseer.layout`), contract C3

- **The force model of brief §5.3:**
  - edge springs with stiffness $k = k_0 w^{\gamma}$ and rest length $L = L_\text{min} + (L_\text{max} - L_\text{min})(1 - w)$;
  - repulsion with charge proportional to radius: exact for n ≤ 1,500, Barnes–Hut (θ) above that, with deterministic tree construction from ID-sorted input;
  - a hard collision pass;
  - weak cluster cohesion and centre gravity.
- **Integration:** velocity Verlet, damping, linear cooling, a **fixed** iteration count, numpy only.
- **Determinism:**
  - sort nodes and edges by ID internally, so input order never matters;
  - all randomness from `np.random.Generator(PCG64(seed))`;
  - round outputs to 2 decimals;
  - use no wall-clock time.
- **Initial placement for new nodes:** beside the strongest already-placed neighbour, with a small seeded offset. Failing that, at their cluster centroid. Failing that, on a seeded ring.
- **Fixed and heavy nodes:**
  - **pins** are immovable;
  - **anchors** (nodes in `prior`) have `anchor_mass` and are clamped to `max_anchor_shift` from their prior position.
- **`relax_local`:** only the endpoints of the changed edges and their one-hop neighbours are mobile, for `local_iterations` steps. Everything else is fixed.
- **Import-linter contract:** `careerseer.layout` may not import gateway, store, runner, cli or relationships.
- **Performance:**
  - `compute_layout` with 2,500 nodes and 25,000 edges in under 20 s on a laptop CPU;
  - `relax_local` on a typical neighbourhood (≤ 60 mobile nodes) in under 1 s.

  Add a benchmark test marked `slow`, skipped by default and run once before handoff. Record the timings in the HANDOFF.

### 3.2 Scheduler (`careerseer.schedule`), contract C5

- **`ScheduleSpec`:** `every` (`1d` default; also `Nh`, `Nd`), `at` (`HH:MM`, local time), and the config path. The command run is `careerseer run --config <path>`.
- **Backends behind `SchedulerBackend`:**
  - **Windows Task Scheduler.** Generate a Task XML with `StartWhenAvailable=true` (catch up after a missed start), `MultipleInstancesPolicy=IgnoreNew`, a working directory, and quoted paths that contain spaces. Install with `schtasks /Create /XML <file> /TN "CareerSeer" /F`. Use `schtasks /Query` for status and `schtasks /Delete /F` to remove.
  - **launchd.** A plist at `~/Library/LaunchAgents/com.careerseer.run.plist` with `StartCalendarInterval` or `StartInterval`, loaded with `launchctl bootstrap gui/<uid>`.
  - **cron.** A crontab line with a marker comment `# careerseer`. Install by reading `crontab -l` and appending idempotently; remove by the marker.
- **All OS calls go through an injectable `CommandRunner`.**
- **CLI:**
  - `careerseer schedule install [--every 1d] [--at 07:00] [--dry-run]`;
  - `careerseer schedule status`;
  - `careerseer schedule remove [--dry-run]`.
  - `--dry-run` prints the exact commands and files and **never** calls the runner.
- **Safety rule.** No test and no agent ever registers a real task. Every test uses a fake runner, and a test asserts that the real runner is never constructed under pytest.
- **Optional notification:** a `Notifier` interface with a no-op default. Leave an OS implementation for later, and note it in the HANDOFF.

### 3.3 Run lock (`careerseer.runlock`), contract C5

- `RunLock(workspace)` creates `.run.lock` atomically, holding PID, host and start time.
- **Stale** means a dead PID, or a lock older than 6 hours. A stale lock is broken with a warning.
- Otherwise it raises `RunLockedError`.
- Process liveness and time are injected (the clock from `careerseer/system.py`), so tests are deterministic.

## 4. Tests (all offline)

- **Layout:**
  - identical output for identical input, including shuffled input order;
  - pins never move;
  - anchors move at most `max_anchor_shift`;
  - `relax_local` moves only the allowed set;
  - raising one edge's strength shortens that pair's distance, as a property test on controlled small graphs;
  - two cliques joined by one weak edge: every within-clique distance is less than the between-clique distance;
  - a barbell's bridge node ends up between the two bells;
  - no overlaps after the collision pass;
  - the C3 signatures match exactly.
- **Scheduler:** snapshot tests of the generated XML, plist and cron line for paths with spaces and for each `every`/`at` combination; idempotent cron install; `--dry-run` never invokes the runner; status parsing for installed, absent and malformed states.
- **Run lock:** acquire and release; a concurrent attempt fails; a dead PID is stale; an old lock is stale; the atomic-create race is handled.

## 5. Done means

- C3 and C5 are implemented exactly, with every test in §4 green and the benchmark recorded.
- The full gate passes.
- The adversarial loop from [README.md](README.md) §3 is complete. The breaker targets determinism and Windows quoting specifically.
- You have rebased onto `main` and rerun the gate.
- `docs/agents/HANDOFF-D.md` is committed. Then stop and report.

## 6. Launch prompt (the owner pastes this into your session)

> You are Agent D on the CareerSeer team. REPO=`<repo path>` WORKTREES=`<worktrees folder>` VENV=`<venvs folder>`. Read `docs/agents/README.md` and `docs/agents/agent-D.md` in REPO and carry them out completely, starting with the setup in §0. Work autonomously. Stop only when §5 "Done means" is met, then report your HANDOFF summary.

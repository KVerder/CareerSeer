# Team plan: four agents, one codebase

| | |
|---|---|
| **Status** | Active from 8 December 2026 |
| **Lead** | Agent A (the session that orchestrates the core build) |
| **Spec** | [design.md](../design.md) · [network-view-brief.md](../network-view-brief.md) · [contracts.md](../contracts.md) |

## 1. Who does what

| Agent | Workstream | Design scope | Branch |
|---|---|---|---|
| **A, the lead** | **Core pipeline**: foundations, profile and keywords, research tier A, verification, scoring, lead book, clustering, identification, propagation, the core service. Then merging, integration, the final audit and release. | M1–M7 core: §6–§13, §14.1–14.2; contracts C1, C2, C4 | `main` (via an orchestrated build with adversarial review) |
| **B** | **Network view**: the local server, the HTML/JS view, editing, launchers | §14.3, the whole [network-view brief](../network-view-brief.md); consumes C1, C3, C4 | `agent-b/network-view` |
| **C** | **Extended sources**: JSearch, LinkedIn vendors, web search, company enrichment, grounded LLM extraction, budget/fallback fault tests | §9.2 tiers B–E, §9.3, §20, D-15; consumes C2 | `agent-c/extended-sources` |
| **D** | **Layout engine and scheduler**: the spring model, local relaxation, the run lock, `careerseer schedule` | Brief §5.3 and §6.3; design §14.4; provides C3 and C5 | `agent-d/layout-schedule` |

Briefs: [agent-B.md](agent-B.md) · [agent-C.md](agent-C.md) · [agent-D.md](agent-D.md).

**Why this split.** The core is a dependency chain (each block reads the last block's artifacts), so it stays with one owner. The three workstreams depend on the core only through the contracts in [contracts.md](../contracts.md). They can be built in parallel against stubs, and swapped onto the real code at merge time.

## 2. Ownership map (who may edit what)

| Path | Owner |
|---|---|
| `src/careerseer/view/**`, `tests/view/**`, `tests/js/**`, launcher templates | B |
| `src/careerseer/sources/{aggregators,unofficial,search,enrichment}/**`, `src/careerseer/extract/llm.py`, `tests/sources/{aggregators,unofficial,search,enrichment}/**`, `tests/fixtures/sources/<their sources>/**` | C |
| `src/careerseer/layout/**`, `src/careerseer/schedule/**`, `src/careerseer/runlock.py`, `tests/layout/**`, `tests/schedule/**` | D |
| `docs/agents/HANDOFF-<X>.md` | Each agent, its own |
| Everything else, including `JOBLIST.md`, `docs/deviations.md`, `README.md`, all of `docs/` except your HANDOFF | A |
| Shared lines in `pyproject.toml` and `src/careerseer/cli.py` | As in [contracts.md §C6](../contracts.md) |

## 3. How it runs

```mermaid
flowchart LR
    subgraph A["Agent A: core on main"]
        B1["B1 foundations ✔"] --> B2["B2 profile and keywords"] --> B3["B3 research tier A (C2)"] --> B4["B4 verify, score, lead book (C1)"] --> B5["B5 cluster, identify, propagate, service (C4)"]
    end
    subgraph P["Parallel workstreams on branches"]
        D["D: layout (C3) + scheduler (C5)"]
        C["C: extended sources (on C2)"]
        V["B: network view (on C1, C3, C4)"]
    end
    D --> M["A merges: D, then C, then B"]
    C --> M
    V --> M
    B5 --> M
    M --> I["A: integration run, final adversarial audit, privacy scan, push"]
```

1. **Setup.** Each agent works in its **own git worktree** on its own branch, created from `main`, outside the synced folder. Each uses its **own Python environment**. Worktrees share one repository, so A can merge local branches directly. Nobody pushes except A at release.
2. **Building against contracts.** Until the real code lands on `main`, use the stub each contract describes. Check `git log main` now and then. When the code you depend on lands (C2 for C after block B3; C1 and C4 for B after blocks B4 and B5), **rebase onto `main`**, delete your stub, and rerun the gates.
3. **Adversarial loop.** Each agent runs it before handing off:
   1. build;
   2. review with two independent reviewers: a **breaker**, who tries to make the code fail and must reproduce every failure, and an **auditor**, who checks the code against the spec, contracts, security and privacy. Use subagents if your tool has them; otherwise do two separate, deliberate passes;
   3. fix every blocker and major issue, each with a regression test;
   4. repeat, at most twice more.
4. **Handoff.** Write `docs/agents/HANDOFF-<X>.md` from the [template](HANDOFF-TEMPLATE.md), commit it on your branch, and tell the owner (the user) or the lead session that you are done.
5. **Merge.** A merges in dependency order: **D, then C, then B**. A resolves `uv.lock` and `cli.py` conflicts, runs every gate on the merged tree, and folds the handoffs into `JOBLIST.md` and `docs/deviations.md`.
6. **Integration and release** (A): the offline end-to-end run, the determinism check across two runs, a final adversarial audit, the privacy scan, then push.

## 4. Rules for every agent

1. **Stay inside the repository and your worktree.** Never read files outside them: the parent folders hold the owner's private notes.
2. **Fictional data only.** Never put machine-specific paths (user folders, cloud-sync folders) into any repository file.
3. **No API keys, no live calls to paid services.** Tests run offline on recorded or synthetic fixtures. Network access in tests is blocked (the existing test setup refuses non-loopback sockets).
4. **Determinism contract** (design §15):
   - no `datetime.now`, `time.time`, `date.today` or `random` in core packages;
   - time and randomness come from `RunContext`;
   - canonical JSON;
   - sort before writing.
5. **Don't change the machine's state.** Never register a real scheduled task. Write only inside your worktree, your venv and OS temp directories.
6. **Quality gate before every commit; all must pass:**
   - `ruff check` and `ruff format --check`;
   - `mypy` (strict);
   - `lint-imports`;
   - `pytest` (coverage ≥ 90 %);
   - `node --test` where JS exists.
7. **Commit messages** end with the trailer line for the coding agent you are, for example `Co-Authored-By: <model name> <noreply@...>`. **Never push. Never rewrite `main`.**
8. **Spec problems.** If the spec is wrong or impossible, choose the closest sound behaviour and record it under "Deviations" in your HANDOFF. Never edit the specs.

## 5. Status board

The lead updates this table on `main`.

| Workstream | State | Branch head | Notes |
|---|---|---|---|
| A core | B1 done; B2–B5 in progress | `main` | Orchestrated build with adversarial review per block |
| B network view | Not started | — | |
| C extended sources | Not started | — | Rebase after B3 lands (C2) |
| D layout and scheduler | Not started | — | Independent of the core |

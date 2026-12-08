# Agent B: network view

**Mission.** Build the network view exactly as specified in design §14.3 and the [network-view brief](../network-view-brief.md) v1.1: the local server, a single self-contained HTML page, editing, and the launchers. The view is the product's front door, so polish matters as much as correctness.

## 0. Setup (run once)

```sh
# Values come from the owner: REPO (this repository), WORKTREES and VENV (both outside any cloud-synced folder)
cd "$REPO"
git worktree add "$WORKTREES/agent-b" -b agent-b/network-view main
cd "$WORKTREES/agent-b"
export UV_PROJECT_ENVIRONMENT="$VENV/careerseer-b"
uv sync --locked
uv run pytest -q        # the baseline must pass before you change anything
```

## 1. Read first

- [README.md](README.md): the team plan and its rules. **Mandatory.**
- [network-view-brief.md](../network-view-brief.md): all of it. Its §11 checklist is your acceptance test.
- [design.md](../design.md) §14.2, §14.3 and §15.
- [contracts.md](../contracts.md): C1 (workbook and ledgers), C3 (layout output), C4 (the service you call), C5 (CLI registration), C6 (shared files).
- Existing code: `careerseer/workspace.py`, `config.py`, `cli.py`, `context.py`, `testing/`.

## 2. You own

`src/careerseer/view/**`, `tests/view/**`, `tests/js/**`, your HANDOFF file, the two `cli.py` registration lines, and dependency lines in `pyproject.toml` (C6).

## 3. Scope

### 3.1 Server: `careerseer.view.server`, command `careerseer view`

- **Binding and token.**
  - Stdlib `ThreadingHTTPServer` bound to **127.0.0.1 only**. The port is chosen automatically and can be overridden with `--port`.
  - Session token: `secrets.token_urlsafe(32)`, passed to the page in the URL fragment so it is never logged by the server.
- **Host check.** Reject any `Host` header other than `127.0.0.1:<port>` or `localhost:<port>`, to stop DNS-rebinding attacks.
- **Serves only the leads folder:** the HTML, the workbook and nothing else. Block path traversal, absolute paths, symlinks out of the folder, and dotfiles.
- **Endpoints:**

  | Method | Path | Purpose |
  |---|---|---|
  | GET | `/` | The page |
  | GET | `/CareerSeer-leads.xlsx` | The workbook bytes |
  | GET | `/api/state` | Workbook mtime, `locked`, `live: true`, last run status |
  | POST | `/api/edits` | Header `X-CareerSeer-Token`, body a JSON list of C4 `Edit`s; calls `apply_edits`; returns the `EditResult` |

  Writes without a valid token get 403. Every response carries `Cache-Control: no-store`.
- **CSP.** Every response sends:

  ```
  Content-Security-Policy: default-src 'none'; script-src 'sha256-<hash of the inline script>'; style-src 'sha256-<hash of the inline style>'; img-src 'self' data:; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'
  ```

  Also send `X-Content-Type-Options: nosniff` and `Referrer-Policy: no-referrer`.
- **Workbook watcher.** Poll the workbook's mtime. When it changes because the user saved in Excel, call `import_workbook_edits`.
- **Lifecycle.**
  - Open the browser with `webbrowser` (injectable, so tests don't open it). `--no-browser` suppresses it.
  - Ctrl+C shuts down cleanly.
- **Service access.** All service calls go through a `ServiceProtocol` (C4). Until A's `careerseer.service` lands on `main`, use your own `tests/view/fake_service.py` and a constructor switch.

### 3.2 Page: one self-contained HTML file

- **Generator.** `careerseer.view.page.render(model) -> str` writes `<leads>/CareerSeer-network.html`.
- **One file.** CSS and JS are inlined; the CSP hashes are computed from exactly those strings.
- **Snapshot.** The data snapshot is embedded as `<script type="application/json" id="snapshot">…</script>`. This is a data block, so it doesn't run and needs no CSP entry. Escape `</` in the JSON.
- **Deterministic:** the same model gives the same bytes.
- **JS sources** live as ES modules in `src/careerseer/view/static/*.mjs`; the generator inlines them. **No third-party JS, no CDN, no fonts**: system UI font only.
- **`xlsx.mjs`**, a dependency-free workbook reader:
  - unzip with `DecompressionStream('deflate-raw')`, with a stored (uncompressed) entry fallback;
  - a small XML tokenizer (no `DOMParser`, so it runs in Node too);
  - handles shared strings, inline strings, numbers, booleans and empty cells;
  - reads only the sheets in C1.2.
- **Logic modules, free of DOM code so Node can test them:** filters, label placement (greedy collision, brief §5.4), semantic zoom, ripple scheduling (brief §7), edge level of detail (§6.1), tooltip text. **Rendering:** SVG.
- **Behaviour:** everything in brief §2–§10. That covers:
  - the design language and theme handling;
  - panels and keyboard;
  - node and edge anatomy and states;
  - territories;
  - drag-to-pin (sent as a `Pin` edit);
  - edge editing: slider, wheel, `[` and `]`, Shift-drag to create, Delete;
  - the rescore ripple with undo for 30 s;
  - the drawer;
  - the states.

  Use positions from the workbook's `x`/`y` columns; never compute a layout in the browser. After an edit, animate the nodes listed in `EditResult.moved`.
- **Untrusted text.** Titles, company names and notes are untrusted. Use `textContent` and attributes only, never `innerHTML` with data.
- **Snapshot mode.** When the page is not served (`location.protocol === 'file:'`), render from the embedded snapshot and show the banner. Disable editing, with tooltips saying why.

### 3.3 Launchers

`careerseer.view.launchers.write_launchers(leads_dir, config_path)` writes three files: `Open CareerSeer.cmd` (Windows), `Open CareerSeer.command` (macOS, executable bit) and `open-careerseer.sh` (Linux). Each runs `careerseer view --config "<config_path>"`.
- Quote paths that contain spaces.
- A calls this function when it writes the lead book.
- Also expose it as `careerseer view --write-launchers`.

## 4. Stubs until the core lands

| You need | Until it lands | Swap at |
|---|---|---|
| C1 workbook writer (A, block B4) | `tests/view/fixture_workbook.py`: an openpyxl generator following C1.2 exactly, with 60 fictional postings, 5 clusters, edges, breakdowns, one pinned node, two edited edges and one NEW lead | Rebase after B4; keep your generator as a test fixture |
| C4 service (A, block B5) | `tests/view/fake_service.py` implementing `apply_edits` and `import_workbook_edits` over the fixture | Rebase after B5; the real module replaces the fake |
| C3 positions (D) | `x`, `y` from the fixture | Nothing to swap: you only display positions |

## 5. Tests (all offline)

- **Python:**
  - token required (403 without it);
  - Host check;
  - CSP header present, with hashes matching the inlined script and style;
  - traversal, absolute-path, symlink and dotfile requests blocked;
  - `/api/state` reports `locked` (simulate a lock by holding the workbook open exclusively on Windows; on other OSes, patch the lock probe);
  - edits round-trip through the fake service into the workbook;
  - snapshot embedding is deterministic, and its `</` is escaped;
  - launchers' content is correct for paths with spaces.
- **Node** (`node --test tests/js`):
  - `xlsx.mjs` reads a workbook written by your Python fixture generator, cell for cell;
  - label placement never overlaps;
  - ripple order matches brief §7 (rated node first, then hop 1 at +150 ms, hop 2 at +300 ms);
  - filters never change positions;
  - tooltip text is value-first.
- **Visual check:** if you have a browser tool, serve the fixture and take screenshots in light and dark mode. Check against brief §2 and §11 before handoff, and note what you checked in the HANDOFF.

## 6. Done means

- Every item of brief §11 and every item in §5 above passes.
- The full gate passes.
- The adversarial loop from [README.md](README.md) §3 is complete.
- You have rebased onto the latest `main` and rerun the gate.
- `docs/agents/HANDOFF-B.md` is committed on your branch. Then stop and report.

## 7. Launch prompt (the owner pastes this into your session)

> You are Agent B on the CareerSeer team. REPO=`<repo path>` WORKTREES=`<worktrees folder>` VENV=`<venvs folder>`. Read `docs/agents/README.md` and `docs/agents/agent-B.md` in REPO and carry them out completely, starting with the setup in §0. Work autonomously. Stop only when §6 "Done means" is met, then report your HANDOFF summary.

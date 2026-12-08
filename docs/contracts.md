# Interface contracts

| | |
|---|---|
| **Status** | v1.2, normative (v1.1 aligned C1 with design v0.3: expired leads and re-checks; v1.2 adds the optional C2 `lookup` for re-checks). Parallel workstreams build against these interfaces (see [agents/README.md](agents/README.md)). |
| **Date** | 8 December 2026 |
| **Changes** | Only agent A (the lead) changes this file. Proposals go in a workstream's `HANDOFF` under "Questions for A". |

Each contract names its **owner** (who implements it) and its **consumers** (who build against it). Until the owner's code lands on `main`, consumers use the stub or fake described in the contract, and test against the contract rather than the stub.

---

## C1. Lead book workbook and ledgers

**Owner:** A (block B4, verification, scoring and lead book). **Consumers:** B (network view), D (layout positions), A (block B5).

### C1.1 Ledgers (`<workspace>/ledgers/`, append-only JSONL, canonical JSON, one object per line)

Every write takes the advisory lock `ledgers/.lock`. `seq` increases by 1 per ledger, starting at 1. `at` is the wall-clock time of the edit in UTC ISO-8601; ledgers are *inputs*, so recording real time is allowed. `source` is one of `excel`, `view` or `cli`.

| Ledger | Fields |
|---|---|
| `leads.jsonl` (owner A) | `seq`, `at`, `run_id`, `posting_id`, `event` (`seen` · `checked` · `expired` · `reopened`), `status` (`open` · `expired`), `method` (`ats` · `url` · `source` · `valid_through`; `null` for `seen`). A failed check writes nothing, so `last_checked` does not advance (design §14.4) |
| `feedback.jsonl` | `seq`, `at`, `source`, `posting_id`, `field` (`my_score` · `my_status` · `notes`), `value` (`my_score`: number in [0,1] or `null` = cleared; `my_status`: `interested` · `applied` · `interviewing` · `rejected` · `not_for_me` · `null`; `notes`: string) |
| `edges.jsonl` | `seq`, `at`, `source`, `a`, `b` (posting IDs with `a < b`), `op` (`set` · `add` · `remove` · `reset`), `strength` (number in (0,1] for `set`/`add`, `null` otherwise) |
| `layout.jsonl` | `seq`, `at`, `source`, `posting_id`, `kind` (`pin` · `unpin` · `derived`), `x`, `y` (numbers, `null` for `unpin`), `edit_seq` (the `edges.jsonl` seq that caused a `derived` move, else `null`) |

**Resolution rule:** for each key, the entry with the highest `seq` wins. The keys are:
- `(posting_id, field)` for feedback;
- `(a, b)` for edges;
- `posting_id` for pins.

### C1.2 Workbook `<leads folder>/CareerSeer-leads.xlsx`

- Row 1 holds the headers, with the **exact** names below, in order.
- Dates are ISO strings, and booleans are `TRUE` / `FALSE`.
- Numbers are written as numbers, rounded to 6 decimals; positions to 2.
- Columns marked *user* are the only ones read back.

| Sheet | Columns |
|---|---|
| **Leads** | `posting_id` (hidden) · `new` · `status` (`open` · `expired`) · `first_seen` · `last_seen` · `last_checked` · `expired_on` · `title` · `company` · `company_id` (hidden) · `location` · `remote` · `url` · `cluster_id` · `cluster_name` · `cluster_slot` (1–8, 0 = Other) · `base_score` · `network_adjustment` · `final_score` · `bridge_beta` · `rank` · `x` · `y` · `pinned` · `my_score` *user* · `my_status` *user* · `notes` *user* |
| **Edges** | `a` · `b` · `computed_strength` · `my_strength` *user* (blank = computed, 0 = removed) · `strength` (effective) · `kind` (`intra` · `bridge`) · `edited` |
| **Clusters** | `cluster_id` · `name` · `slot` · `size` · `median_final_score` · `new_count` · `remote_share` · `top_companies` |
| **Breakdown** | `posting_id` · `kind` (`feature` · `rule` · `propagation` · `bridge` · `evidence`) · `name` · `value` · `weight` · `contribution` · `detail` (long format; one row per drawer line) |
| **Companies** | `company_id` · `name` · `open_roles` · `best_final_score` · `watchlist` · `claims` |
| **Runs** | `run_id` · `as_of` · `mode` · `status` · `new` · `expired` · `reopened` · `unchecked` · `sources` · `budget_spent` · `parent_run_id` (derived runs) |
| **Meta** | `key` · `value`, with rows `schema_version` (= `1`), `generated_at`, `run_id`, `workspace_id` |
| **How to use** | Free text |

- `Clusters` and `Breakdown` extend design §14.2, because the view needs them.
- The writer must produce **deterministic content**: rows sorted by `rank` (Leads), then `(a, b)` (Edges), then the key column (other sheets).
- **Lock rule** (design §14.2): never overwrite a workbook Excel holds open. Report `locked=True` instead.

### C1.3 Reference implementation

- `careerseer.leadbook` (owner A) exposes `write_workbook(path, model) -> WriteResult(locked: bool)` and `read_user_columns(path) -> list[Edit]`.
- **Fixture for consumers:** consumers generate their own fixture workbook with `openpyxl` following C1.2 exactly, using fictional postings. Commit the generator, not the `.xlsx`.

---

## C2. Source adapters

**Owner:** A (block B3, research tier A). **Consumer:** C (extended sources).

Built on the existing gateway (`careerseer.gateway`, on `main` since M1). Signatures (module `careerseer.sources.base`):

```python
SourceKind = Literal["ats", "board", "aggregator", "search", "unofficial", "enrichment"]
AccessClass = Literal["official", "aggregator", "unofficial"]

@dataclass(frozen=True, slots=True)
class SourcePolicy:
    terms_url: str
    request_hosts: tuple[str, ...]  # canonical API hostnames used by this source
    auth: Literal["none", "api_key", "basic", "oauth"]
    min_interval_s: float            # minimum interval for every request_hosts entry
    cost_per_request: float          # USD, 0 for free sources
    access_class: AccessClass
    requires_opt_in: bool            # True for every "unofficial" source (allow_unofficial)

@dataclass(frozen=True, slots=True)
class Query:
    source: str
    params: tuple[tuple[str, str], ...]   # sorted
    label: str                            # human-readable, for the plan table

@dataclass(frozen=True, slots=True)
class RawPosting:
    source: str
    source_ref: str | None
    url: str
    title: str
    company_name: str
    company_website: str | None
    locations: tuple[str, ...]
    remote_text: str | None
    employment_type: str | None
    description: str
    posted_at: str | None            # ISO-8601 as given by the source
    valid_through: str | None
    salary_text: str | None
    apply_url: str | None
    doc_id: str                      # the Document the record came from
    publisher: str | None = None     # original publisher for aggregators, e.g. LinkedIn

class Source(Protocol):
    name: str
    kind: SourceKind
    policy: SourcePolicy
    auth: tuple[AuthSpec, ...]       # how secrets are sent (gateway AuthSpec)
    def plan(self, lock: KeywordLock, prefs: Preferences) -> list[Query]: ...
    def fetch(self, query: Query, gateway: Gateway) -> Iterator[Response]: ...
    def parse(self, response: Response) -> Iterator[RawPosting]: ...

# Optional capability: re-checking one earlier lead (design §14.4, step 3 of the re-check).
Liveness = Literal["listed", "gone", "unknown"]

@dataclass(frozen=True, slots=True)
class LeadRef:
    posting_id: str
    source_ref: str | None           # the source's own ID, as stored at first sight
    url: str
    title: str
    company_name: str

@dataclass(frozen=True, slots=True)
class LookupResult:
    posting_id: str
    liveness: Liveness               # "unknown" = could not decide (fetch failed, budget spent)
    evidence: str                    # one line, e.g. "HTTP 404", "absent from source", "valid_through 2026-11-30 < as_of"
    doc_id: str | None               # stored response that decided it; None when liveness is "unknown"

@runtime_checkable
class SupportsLookup(Protocol):
    def lookup(self, lead: LeadRef, gateway: Gateway) -> LookupResult: ...
```

**Rules:**
- **Registration.** Adapters register via the entry-point-style registry `careerseer.sources.registry.register(source)`. Every registered source must carry a `SourcePolicy`, and a test enumerates the registry.
- **Requests.** All network goes through `gateway.fetch(HttpRequest(provider=source.name, ...))`. Secrets appear only via `AuthSpec` or `{secret:<name>}` placeholders, never in code or fixtures.
- **Request hosts and rate limits.** `request_hosts` is a non-empty tuple of unique, canonical DNS hostnames (lowercase, without scheme, port, path, or trailing dot). Each adapter lists the actual API host(s) used by its configured route, not the host shown in a listing URL. The run combines `min_interval_s` across selected sources by taking the maximum interval for each host and passes the result to `Gateway`; redirects must remain within the declared host set or be rejected.
- **Fixtures.** Use `tests/fixtures/sources/<name>/` with recorded synthetic responses shaped like the real API, replayed through the existing scripted transport (`careerseer.testing.transport`).
- **Unofficial sources.** When `requires_opt_in=True`, the planner returns no queries unless `sources.<name>.allow_unofficial: true` is set. Every posting from such a source keeps `source` = its name, so reports can flag it.
- **Lookup (optional).** Tier B and C sources that can fetch a single posting implement `SupportsLookup`. ATS and board sources need not, because the re-check covers them by board membership and URL fetch (design §14.4, steps 1–2).
  - `lookup` never raises for network or budget failures; it returns `liveness="unknown"`. It returns `"gone"` only on positive evidence: a not-found from the source, or `valid_through` before the run's `as_of`. Absence from search results is not evidence.
  - **Budget.** A calls `lookup` with a gateway scoped to the `recheck` budget, so lookups never spend the research budget. Requests keep `provider=source.name`, so auth and circuit breakers are shared with research.
  - **Determinism.** Lookups go through the gateway like any request, so replay gives the same `LookupResult`.
  - **Tests.** Fixtures for listed, gone (404 and expired `valid_through`) and unknown (5xx, budget exhausted), plus a test that a source without `lookup` is skipped by the re-check.
- **Stub until B3 lands.** Consumer C copies the signatures above into `careerseer/sources/base.py` *on its own branch* if `main` has none yet. At merge, A keeps one copy; the signatures must already match.

---

## C3. Layout engine

**Owner:** D. **Consumers:** A (block B5 writes `x`, `y` into the lead book), B (the view displays them).

Module `careerseer.layout`. Pure: numpy only, no I/O, and it imports no gateway, store, runner or CLI modules (an import-linter contract is added by D).

```python
@dataclass(frozen=True, slots=True)
class LayoutNode:
    id: str            # posting_id
    radius: float      # px, from final score (brief §5.1)
    cluster_id: str | None

@dataclass(frozen=True, slots=True)
class LayoutEdge:
    a: str
    b: str
    strength: float    # effective strength in (0, 1]

class LayoutParams(BaseModel):      # config section view.layout (brief §5.3 defaults)
    k0: float = 0.08; gamma: float = 1.5; l_min: float = 30.0; l_max: float = 160.0
    q0: float = 900.0; theta: float = 0.9; collision_pad: float = 4.0
    kc: float = 0.01; kg: float = 0.005; damping: float = 0.85
    iterations: int = 600; local_iterations: int = 200
    anchor_mass: float = 20.0; max_anchor_shift: float = 8.0

Point = tuple[float, float]

def compute_layout(nodes, edges, *, prior: Mapping[str, Point], pins: Mapping[str, Point],
                   params: LayoutParams, seed: int) -> dict[str, Point]: ...
def relax_local(nodes, edges, *, positions: Mapping[str, Point], pins: Mapping[str, Point],
                changed: Sequence[tuple[str, str]], params: LayoutParams, seed: int) -> dict[str, Point]: ...
```

**Guarantees** (tested by D):
- **Determinism:** identical inputs give identical output, with positions rounded to 2 decimals.
- **Pins and anchors:** pins never move. A node in `prior` moves at most `max_anchor_shift`. New nodes start beside their strongest neighbour (or their cluster centroid).
- **Local relaxation:** `relax_local` moves only the endpoints of `changed` and their one-hop neighbours.
- **Strength shortens distance:** raising one edge's strength shortens that pair's distance.

---

## C4. Core service for the view

**Owner:** A (block B5). **Consumer:** B.

Module `careerseer.service`, which the view server calls. It is the only place that turns edits into ledger entries, a derived run and a rewritten workbook.

```python
class Rescore(BaseModel):  kind: Literal["rescore"];  posting_id: str; score: float | None
class SetStatus(BaseModel): kind: Literal["status"];  posting_id: str; status: str | None
class SetNotes(BaseModel): kind: Literal["notes"];   posting_id: str; notes: str
class EdgeEdit(BaseModel): kind: Literal["edge"];    a: str; b: str; op: Literal["set","add","remove","reset"]; strength: float | None
class Pin(BaseModel):      kind: Literal["pin"];     posting_id: str; x: float | None; y: float | None   # None = unpin
Edit = Annotated[Rescore | SetStatus | SetNotes | EdgeEdit | Pin, Field(discriminator="kind")]

class EditResult(BaseModel):
    derived_run_id: str
    workbook_written: bool
    locked: bool                                   # Excel holds the workbook
    adjusted: list[tuple[str, float]]              # (posting_id, delta final score), sorted
    moved: list[tuple[str, Point, Point]]          # (posting_id, old, new) after relax_local
    ledger_seqs: dict[str, list[int]]              # per ledger, the seqs written (for undo)

def apply_edits(workspace: Workspace, edits: Sequence[Edit], *, source: Literal["view","cli","excel"]) -> EditResult: ...
def import_workbook_edits(workspace: Workspace) -> EditResult | None: ...   # reads user columns after an Excel save
```

- **Undo** is the view posting the inverse edits. No special API.
- **Stub until B5 lands.** B writes `tests/view/fake_service.py` implementing these signatures over the fixture workbook. The server depends on a `ServiceProtocol` with the same two functions, so swapping in the real module is a one-line change.

---

## C5. CLI, scheduling and run lock

**Owner:** D (scheduler, run lock). **Consumers:** A (wires the lock into `careerseer run`), B (launchers call `careerseer view`).

- **Subcommands.** Each workstream adds its own Typer sub-app module and registers it in `careerseer/cli.py` with **one import line and one `app.add_typer(...)` line**, placed after the existing registrations:
  - `careerseer.view.cli` (B): `view`;
  - `careerseer.schedule.cli` (D): `schedule install | status | remove`;
  - C adds no top-level commands; its sources are configured in YAML.
- **`careerseer.runlock.RunLock(workspace)`** (D) is a context manager:
  - it creates `<workspace>/.run.lock` holding the PID, host and start time;
  - a lock is stale when its PID is not alive or it is older than 6 hours;
  - it raises `RunLockedError` (exit code 1, with the message "another run is in progress") otherwise.
- **`SchedulerBackend` protocol** (D), with Windows Task Scheduler, launchd and cron implementations:

  ```python
  class SchedulerBackend(Protocol):
      def install(self, spec: ScheduleSpec, *, dry_run: bool) -> list[list[str]]: ...  # returns the commands
      def status(self) -> ScheduleStatus: ...
      def remove(self, *, dry_run: bool) -> list[list[str]]: ...
  ```

  - All OS calls go through an injectable `CommandRunner`.
  - Tests use a fake runner. **No test, and no agent, ever registers a real task.**

---

## C6. Shared-file protocol

| File | Rule |
|---|---|
| `docs/design.md`, `docs/network-view-brief.md`, `docs/contracts.md` | Read-only for B, C, D |
| `JOBLIST.md`, `docs/deviations.md`, `README.md` | Read-only for B, C, D. Report ticks and deviations in your `docs/agents/HANDOFF-<X>.md`; A merges them. |
| `pyproject.toml` | You may append dependencies (keep the list sorted) and import-linter contracts for your own modules. Run `uv lock` in your worktree. A resolves `uv.lock` conflicts at merge by re-locking. |
| `src/careerseer/cli.py` | Only the two registration lines of C5 |
| Everything else | Only inside the paths your brief says you own |

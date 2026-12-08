"""The `careerseer` command (design section 18).

Exit codes: 0 OK, 1 unexpected error, 2 invalid config, 3 degraded, 4 budget exhausted,
5 offline cache miss. Every deliberate error derives from `CareerSeerError` and carries its
code; usage errors (unknown option, missing argument) also exit with 2.
"""

from __future__ import annotations

import functools
import json
import sys
from collections.abc import Callable
from dataclasses import dataclass
from importlib import import_module, resources
from pathlib import Path
from typing import Annotated

import typer

from careerseer import __version__
from careerseer.config import CONFIG_ENV_VAR, CONFIG_FILENAME, LoadedConfig, load_config
from careerseer.credentials import load_secrets
from careerseer.errors import CareerSeerError, ConfigError, ExitCode
from careerseer.fsutil import atomic_write_text
from careerseer.hashing import sha256_file
from careerseer.profile import (
    EscoMatcher,
    SearchPlanSource,
    build_keyword_lock,
    build_query_plan,
    keyword_lock_is_stale,
    load_keyword_lock,
    load_preferences,
    write_keyword_lock,
)
from careerseer.runlock import RunLock
from careerseer.schedule.cli import app as schedule_app
from careerseer.store import Store
from careerseer.store.manifest import read_manifest
from careerseer.view.cli import app as view_app
from careerseer.workspace import Workspace
from careerseer.yamlio import load_yaml_file

PROFILE_YAML_FILES = (
    "preferences.yaml",
    "watchlist.yaml",
    "overrides.yaml",
    "labels.yaml",
    "keywords.lock.yaml",
)
EXAMPLE_PROFILE_FILES = ("cv.md", "preferences.yaml")

app = typer.Typer(
    name="careerseer",
    help="From a CV to a verified, explained shortlist of job opportunities.",
    no_args_is_help=True,
    add_completion=False,
    pretty_exceptions_enable=False,
)
config_app = typer.Typer(help="Validate the configuration.", no_args_is_help=True)
keywords_app = typer.Typer(help="Build and lock profile keywords.", no_args_is_help=True)
app.add_typer(config_app, name="config")
app.add_typer(keywords_app, name="keywords")
app.add_typer(view_app, name="view")
app.add_typer(schedule_app, name="schedule")


@dataclass(slots=True)
class CliState:
    """Options shared by all commands."""

    config_path: Path | None = None

    def resolve_config_path(self) -> Path:
        """Return `--config`, or `careerseer.yaml` in the current directory."""
        return self.config_path if self.config_path is not None else Path(CONFIG_FILENAME)


def handle_errors[**P](func: Callable[P, None]) -> Callable[P, None]:
    """Map `CareerSeerError` to a one-line message on stderr and its exit code."""

    @functools.wraps(func)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> None:
        try:
            func(*args, **kwargs)
        except CareerSeerError as exc:
            for line in str(exc).splitlines():
                typer.echo(f"error: {line}", err=True)
            raise typer.Exit(int(exc.exit_code)) from exc

    return wrapper


def _state(ctx: typer.Context) -> CliState:
    state = ctx.find_root().obj
    return state if isinstance(state, CliState) else CliState()


def _show_version(value: bool) -> None:
    if value:
        typer.echo(f"careerseer {__version__}")
        raise typer.Exit(int(ExitCode.OK))


@app.callback()
def root(
    ctx: typer.Context,
    config: Annotated[
        Path | None,
        typer.Option(
            "--config",
            "-c",
            envvar=CONFIG_ENV_VAR,
            help=f"Path to {CONFIG_FILENAME} (default: ./{CONFIG_FILENAME}).",
            dir_okay=False,
        ),
    ] = None,
    version: Annotated[
        bool,
        typer.Option("--version", callback=_show_version, is_eager=True, help="Show version."),
    ] = False,
) -> None:
    """CareerSeer: research, verify, score, cluster and identify job opportunities."""
    del version
    ctx.obj = CliState(config_path=config)


def _read_resource(*parts: str) -> str:
    return resources.files("careerseer.resources").joinpath(*parts).read_text(encoding="utf-8")


@app.command()
@handle_errors
def init(
    directory: Annotated[
        Path | None,
        typer.Argument(
            help="Folder for careerseer.yaml and the workspace (default: current folder).",
            file_okay=False,
            show_default=False,
        ),
    ] = None,
    force: Annotated[
        bool, typer.Option("--force", help="Overwrite an existing careerseer.yaml.")
    ] = False,
) -> None:
    """Create careerseer.yaml and a workspace with a fictional example profile."""
    target_dir = directory if directory is not None else Path()
    target_dir.mkdir(parents=True, exist_ok=True)
    config_path = target_dir / CONFIG_FILENAME
    if config_path.exists() and not force:
        raise CareerSeerError(f"{config_path} already exists (use --force to overwrite it)")
    atomic_write_text(config_path, _read_resource(CONFIG_FILENAME))
    loaded = load_config(config_path)
    workspace = Workspace.from_config(loaded)
    workspace.ensure()
    ignore = workspace.root / ".gitignore"
    if not ignore.exists():
        atomic_write_text(ignore, "# Personal data: never commit this folder.\n*\n")
    for name in EXAMPLE_PROFILE_FILES:
        target = workspace.profile / name
        if not target.exists():
            atomic_write_text(target, _read_resource("example_profile", name))
    typer.echo(f"Created {config_path}")
    typer.echo(f"Workspace: {workspace.root}")
    typer.echo(f"Example profile (fictional): {workspace.profile}")
    typer.echo("Next: replace the example profile with your own, then `careerseer config check`.")


def _load(ctx: typer.Context) -> LoadedConfig:
    loaded = load_config(_state(ctx).resolve_config_path())
    _warn_if_keyword_lock_is_stale(Workspace.from_config(loaded))
    return loaded


def _warn_if_keyword_lock_is_stale(workspace: Workspace) -> None:
    lock_path = workspace.profile / "keywords.lock.yaml"
    if not lock_path.is_file():
        return
    try:
        cv_path, preferences_path = _profile_inputs(workspace)
    except ConfigError:
        return
    lock = load_keyword_lock(lock_path)
    if keyword_lock_is_stale(lock, cv_path, preferences_path):
        typer.echo(
            "Warning: keyword lock is stale; rebuild and lock keywords before the next run.",
            err=True,
        )


def _check_profile_yaml(workspace: Workspace) -> list[str]:
    checked = []
    for name in PROFILE_YAML_FILES:
        path = workspace.profile / name
        if path.is_file():
            if name == "preferences.yaml":
                from careerseer.profile import load_preferences

                load_preferences(path)
            elif name == "keywords.lock.yaml":
                load_keyword_lock(path)
            else:
                load_yaml_file(path)
            checked.append(name)
    return checked


@config_app.command("check")
@handle_errors
def config_check(ctx: typer.Context) -> None:
    """Validate careerseer.yaml and the profile's YAML files without running anything."""
    loaded = _load(ctx)
    workspace = Workspace.from_config(loaded)
    checked = _check_profile_yaml(workspace)
    secrets = load_secrets(loaded.base_dir / ".env").status()
    enabled = sorted(name for name, cfg in loaded.config.providers.items() if cfg.enabled)
    typer.echo(f"Config OK: {loaded.path}")
    typer.echo(f"Config hash: {loaded.config.config_hash()}")
    typer.echo(f"Profile files checked: {', '.join(checked) if checked else 'none found'}")
    typer.echo(f"Providers enabled: {', '.join(enabled) if enabled else 'none'}")
    set_names = [name for name, is_set in secrets.items() if is_set]
    typer.echo(f"Secrets set: {len(set_names)} of {len(secrets)}")


def _profile_inputs(workspace: Workspace) -> tuple[Path, Path]:
    cv_path = next(
        (
            workspace.profile / f"cv{suffix}"
            for suffix in (".md", ".txt", ".pdf", ".docx")
            if (workspace.profile / f"cv{suffix}").is_file()
        ),
        None,
    )
    preferences_path = workspace.profile / "preferences.yaml"
    if cv_path is None:
        raise ConfigError(
            f"no CV found in {workspace.profile} (expected cv.md, .txt, .pdf or .docx)"
        )
    if not preferences_path.is_file():
        raise ConfigError(f"preferences file not found: {preferences_path}")
    return cv_path, preferences_path


@keywords_app.command("build")
@handle_errors
def keywords_build(ctx: typer.Context) -> None:
    """Build a deterministic draft keyword lock from the CV and preferences."""
    loaded = _load(ctx)
    workspace = Workspace.from_config(loaded)
    cv_path, preferences_path = _profile_inputs(workspace)
    esco_matcher = None
    if loaded.config.sources.esco_reference is not None:
        reference_path = loaded.base_dir / loaded.config.sources.esco_reference
        checksum = loaded.config.sources.esco_sha256
        assert checksum is not None
        esco_matcher = EscoMatcher.load(reference_path, expected_sha256=checksum)
    lock = build_keyword_lock(cv_path, preferences_path, esco_matcher=esco_matcher)
    draft_path = workspace.profile / "keywords.draft.yaml"
    write_keyword_lock(draft_path, lock)
    typer.echo(f"Built {len(lock.entries)} keywords: {draft_path}")
    typer.echo("Review the draft, then run `careerseer keywords lock`.")


@keywords_app.command("review")
@handle_errors
def keywords_review(ctx: typer.Context) -> None:
    """Show the current draft keyword lock as an editable table."""
    loaded = _load(ctx)
    workspace = Workspace.from_config(loaded)
    cv_path, preferences_path = _profile_inputs(workspace)
    draft_path = workspace.profile / "keywords.draft.yaml"
    if not draft_path.is_file():
        raise ConfigError("keyword draft not found (run `careerseer keywords build` first)")
    lock = load_keyword_lock(draft_path)
    if keyword_lock_is_stale(lock, cv_path, preferences_path):
        typer.echo("Warning: keyword draft is stale; rebuild it before locking.", err=True)
    typer.echo("KIND\tWEIGHT\tAREA\tLANG\tTERM")
    for entry in lock.entries:
        typer.echo(
            f"{entry.kind}\t{entry.weight:.3f}\t{entry.area or ''}\t{entry.lang}\t{entry.term}"
        )


@keywords_app.command("lock")
@handle_errors
def keywords_lock(ctx: typer.Context) -> None:
    """Promote the reviewed draft to the locked search vocabulary."""
    loaded = _load(ctx)
    workspace = Workspace.from_config(loaded)
    cv_path, preferences_path = _profile_inputs(workspace)
    draft_path = workspace.profile / "keywords.draft.yaml"
    if not draft_path.is_file():
        raise ConfigError("keyword draft not found (run `careerseer keywords build` first)")
    lock = load_keyword_lock(draft_path)
    if keyword_lock_is_stale(lock, cv_path, preferences_path):
        raise ConfigError("keyword draft is stale; rebuild it before locking")
    lock_path = workspace.profile / "keywords.lock.yaml"
    write_keyword_lock(lock_path, lock)
    typer.echo(f"Locked {len(lock.entries)} keywords: {lock_path}")


@app.command()
@handle_errors
def plan(ctx: typer.Context) -> None:
    """Write a deterministic, budget-aware dry-run query plan and cost table."""
    loaded = _load(ctx)
    workspace = Workspace.from_config(loaded)
    cv_path, preferences_path = _profile_inputs(workspace)
    lock_path = workspace.profile / "keywords.lock.yaml"
    if not lock_path.is_file():
        raise ConfigError(
            "keyword lock not found (run `careerseer keywords build`, review and lock)"
        )
    lock = load_keyword_lock(lock_path)
    if keyword_lock_is_stale(lock, cv_path, preferences_path):
        raise ConfigError("keyword lock is stale; rebuild and lock keywords before planning")

    source_registry = import_module("careerseer.sources.registry")
    source_registry.register_builtins(
        via=loaded.config.sources.jsearch.via,
        allow_unofficial=loaded.config.sources.allow_unofficial,
        brightdata_dataset_id=loaded.config.sources.linkedin_brightdata.dataset_id,
    )
    source_list = list(source_registry.sources())
    if loaded.config.sources.web_search:
        search_registry = import_module("careerseer.sources.search.registry")
        search_registry.register_search_builtins()
        search_providers = {
            provider.name: provider for provider in search_registry.search_providers()
        }
        web_search = import_module("careerseer.sources.search.base").WebSearchSource
        for provider_name in loaded.config.sources.web_search:
            provider = search_providers.get(provider_name)
            if provider is None:
                raise ConfigError(f"unknown web search provider {provider_name!r}")
            source_list.append(
                SearchPlanSource(
                    name=provider.name,
                    policy=provider.policy,
                    delegate=web_search((provider,)),
                )
            )
    preferences = load_preferences(preferences_path)
    query_plan = build_query_plan(
        source_list,
        lock,
        preferences,
        loaded.config.providers,
        allow_unofficial=loaded.config.sources.allow_unofficial,
    )
    output = "".join(
        json.dumps(
            {
                "source": item.source,
                "label": item.label,
                "params": dict(item.params),
                "priority": item.priority,
                "estimated_requests": item.estimated_requests,
                "estimated_cost": item.estimated_cost,
            },
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        + "\n"
        for item in query_plan.queries
    )
    output_path = workspace.runs / "plan" / "00_profile" / "query_plan.jsonl"
    atomic_write_text(output_path, output)
    typer.echo(f"Planned queries: {len(query_plan.queries)}")
    typer.echo("SOURCE\tQUERIES\tREQUESTS\tESTIMATED COST")
    for source, query_count, request_count, cost in query_plan.costs:
        typer.echo(f"{source}\t{query_count}\t{request_count}\t{cost:.6f}")
    typer.echo(f"Plan: {output_path}")


@app.command()
@handle_errors
def run(
    ctx: typer.Context,
    offline: Annotated[
        bool, typer.Option("--offline", help="Replay recorded responses only.")
    ] = False,
) -> None:
    """Run the configured research sources and record normalized postings."""
    from careerseer.clock import Clock
    from careerseer.context import Mode, RunContext
    from careerseer.runner import Runner
    from careerseer.sources.execution import SourceRun, WebSearchRun, gateway_for_sources
    from careerseer.system import SystemClock, wall_clock_as_of

    loaded = _load(ctx)
    workspace = Workspace.from_config(loaded)
    workspace.ensure()
    _, preferences_path = _profile_inputs(workspace)
    lock_path = workspace.profile / "keywords.lock.yaml"
    if not lock_path.is_file():
        raise ConfigError(
            "keyword lock not found (run `careerseer keywords build`, review and lock)"
        )
    lock = load_keyword_lock(lock_path)
    if keyword_lock_is_stale(lock, *_profile_inputs(workspace)):
        raise ConfigError("keyword lock is stale; rebuild and lock keywords before running")
    preferences = load_preferences(preferences_path)

    source_registry = import_module("careerseer.sources.registry")
    source_registry.register_builtins(
        via=loaded.config.sources.jsearch.via,
        allow_unofficial=loaded.config.sources.allow_unofficial,
        brightdata_dataset_id=loaded.config.sources.linkedin_brightdata.dataset_id,
    )
    sources = tuple(
        source
        for source in source_registry.sources()
        if source.name in loaded.config.providers and loaded.config.providers[source.name].enabled
    )
    if not loaded.config.sources.allow_unofficial:
        sources = tuple(source for source in sources if source.policy.access_class != "unofficial")
    search = None
    search_auth = {}
    search_policies = ()
    if loaded.config.sources.web_search:
        search_registry = import_module("careerseer.sources.search.registry")
        search_registry.register_search_builtins()
        providers_by_name = {
            provider.name: provider for provider in search_registry.search_providers()
        }
        missing = [
            name for name in loaded.config.sources.web_search if name not in providers_by_name
        ]
        if missing:
            raise ConfigError(f"unknown web search provider {missing[0]!r}")
        providers = tuple(providers_by_name[name] for name in loaded.config.sources.web_search)
        search_cls = import_module("careerseer.sources.search.base").WebSearchSource
        search = search_cls(providers)
        search_auth = {provider.name: provider.auth for provider in providers}
        search_policies = tuple(provider.policy for provider in providers)
    clock: Clock = SystemClock()
    mode: Mode = "offline" if offline else "live"
    run_context = RunContext.create(as_of=wall_clock_as_of(), mode=mode, config=loaded.config)
    secrets = load_secrets(loaded.base_dir / ".env")
    gateway = gateway_for_sources(
        context=run_context,
        workspace=workspace,
        sources=sources,
        secrets=secrets,
        clock=clock,
        additional_auth=search_auth,
        additional_policies=search_policies,
    )
    stages = [SourceRun(sources, lock, preferences).stage()]
    if search is not None:
        stages.append(WebSearchRun(search, lock, preferences).stage())
    with RunLock(workspace):
        outcome = Runner(workspace, stages).run(
            run_context, gateway=gateway, lock_hash=sha256_file(lock_path)
        )
    typer.echo(f"Run {outcome.manifest.run_id}: {outcome.manifest.status}")
    typer.echo(
        f"Postings: {workspace.run_dir(run_context.run_id) / '01_research' / 'postings.jsonl'}"
    )
    if outcome.exit_code != ExitCode.OK:
        raise typer.Exit(int(outcome.exit_code))


@app.command()
@handle_errors
def status(ctx: typer.Context) -> None:
    """Show the workspace, the last run and the response store."""
    loaded = _load(ctx)
    workspace = Workspace.from_config(loaded)
    if not workspace.root.is_dir():
        raise ConfigError(
            f"workspace {workspace.root} does not exist (run `careerseer init` to create it)"
        )
    typer.echo(f"Config: {loaded.path}")
    typer.echo(f"Workspace: {workspace.root}")
    typer.echo(f"Lead book folder: {workspace.leads}")
    run_ids = workspace.run_ids()
    typer.echo(f"Runs: {len(run_ids)}")
    if run_ids:
        last = read_manifest(workspace.manifest_path(run_ids[-1]))
        typer.echo(
            f"Last run: {last.run_id} ({last.mode}, {last.status}, {len(last.warnings)} warnings)"
        )
    stats = Store.for_workspace(workspace).stats()
    typer.echo(f"Store: {stats.blobs} blobs, {stats.index_entries} index entries")
    enabled = sorted(name for name, cfg in loaded.config.providers.items() if cfg.enabled)
    typer.echo(f"Providers enabled: {', '.join(enabled) if enabled else 'none'}")


def _utf8_streams() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="replace")


def main() -> None:
    """Console-script entry point."""
    _utf8_streams()
    app()

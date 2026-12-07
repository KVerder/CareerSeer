"""The `careerseer` command (design section 18).

Exit codes: 0 OK, 1 unexpected error, 2 invalid config, 3 degraded, 4 budget exhausted,
5 offline cache miss. Every deliberate error derives from `CareerSeerError` and carries its
code; usage errors (unknown option, missing argument) also exit with 2.
"""

from __future__ import annotations

import functools
import sys
from collections.abc import Callable
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import Annotated

import typer

from careerseer import __version__
from careerseer.config import CONFIG_ENV_VAR, CONFIG_FILENAME, LoadedConfig, load_config
from careerseer.credentials import load_secrets
from careerseer.errors import CareerSeerError, ConfigError, ExitCode
from careerseer.fsutil import atomic_write_text
from careerseer.store import Store
from careerseer.store.manifest import read_manifest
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
app.add_typer(config_app, name="config")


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
    return load_config(_state(ctx).resolve_config_path())


def _check_profile_yaml(workspace: Workspace) -> list[str]:
    checked = []
    for name in PROFILE_YAML_FILES:
        path = workspace.profile / name
        if path.is_file():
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

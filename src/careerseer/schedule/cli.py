"""Typer commands for installing, inspecting and removing scheduled runs."""

from __future__ import annotations

import shlex
from pathlib import Path
from typing import Annotated, NoReturn

import typer
from pydantic import ValidationError

from careerseer.config import CONFIG_FILENAME, LoadedConfig, load_config
from careerseer.errors import CareerSeerError, ConfigError
from careerseer.schedule.backend import default_backend
from careerseer.schedule.spec import SchedulePlan, ScheduleSpec

app = typer.Typer(name="schedule", help="Manage recurring CareerSeer runs.", no_args_is_help=True)


def _config_path(ctx: typer.Context) -> Path:
    state = ctx.find_root().obj
    configured = getattr(state, "config_path", None)
    return configured if configured is not None else Path(CONFIG_FILENAME)


def _spec(ctx: typer.Context, every: str | None, at: str | None) -> ScheduleSpec:
    loaded: LoadedConfig = load_config(_config_path(ctx))
    try:
        return ScheduleSpec(
            every=every if every is not None else loaded.config.schedule.every,
            at=at if at is not None else loaded.config.schedule.at,
            config_path=loaded.path,
        )
    except ValidationError as exc:
        raise ConfigError(str(exc)) from exc


def _report_error(error: CareerSeerError) -> NoReturn:
    typer.echo(f"error: {error}", err=True)
    raise typer.Exit(int(error.exit_code)) from error


def _print_plan(plan: SchedulePlan) -> None:
    for path, content in sorted(plan.files.items(), key=lambda item: str(item[0])):
        typer.echo(f"File: {path}")
        typer.echo(content.rstrip("\n"))
    for command in plan.commands:
        typer.echo("Command: " + shlex.join(command))


@app.command()
def install(
    ctx: typer.Context,
    every: Annotated[
        str | None,
        typer.Option("--every", help="Repeat every Nh or Nd (default comes from config)."),
    ] = None,
    at: Annotated[
        str | None,
        typer.Option("--at", help="Local HH:MM start time (default comes from config)."),
    ] = None,
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Print commands and files without installing.")
    ] = False,
) -> None:
    """Install the configured recurring run."""
    try:
        spec = _spec(ctx, every, at)
        backend = default_backend()
        if dry_run:
            plan = backend.plan(spec)
            _print_plan(plan)
            return
        commands = backend.install(spec, dry_run=False)
        typer.echo("Schedule installed.")
        for command in commands:
            typer.echo("Command: " + shlex.join(command))
    except CareerSeerError as exc:
        _report_error(exc)


@app.command()
def status(ctx: typer.Context) -> None:
    """Show whether the recurring run is installed."""
    del ctx
    result = default_backend().status()
    typer.echo("Installed: yes" if result.installed else "Installed: no")
    if result.detail:
        typer.echo(result.detail)
    if result.malformed:
        raise typer.Exit(1)


@app.command()
def remove(
    ctx: typer.Context,
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Print commands without removing.")
    ] = False,
) -> None:
    """Remove the recurring run."""
    del ctx
    try:
        commands = default_backend().remove(dry_run=dry_run)
    except CareerSeerError as exc:
        _report_error(exc)
    if dry_run:
        for command in commands:
            typer.echo("Command: " + shlex.join(command))
        return
    typer.echo("Schedule removed.")
    for command in commands:
        typer.echo("Command: " + shlex.join(command))

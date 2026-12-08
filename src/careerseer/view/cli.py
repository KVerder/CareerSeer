"""Typer registration for the local network view."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Annotated

import typer

from careerseer.config import CONFIG_ENV_VAR, CONFIG_FILENAME, load_config
from careerseer.view.launchers import write_launchers
from careerseer.view.server import start_view
from careerseer.workspace import Workspace

app = typer.Typer(help="Open the local CareerSeer network view.", no_args_is_help=False)


@app.callback(invoke_without_command=True)
def view_command(
    ctx: typer.Context,
    config: Annotated[
        Path | None,
        typer.Option("--config", help=f"Path to {CONFIG_FILENAME} for this view."),
    ] = None,
    port: Annotated[
        int,
        typer.Option("--port", min=0, max=65535, help="Loopback port; 0 chooses automatically."),
    ] = 0,
    no_browser: Annotated[
        bool, typer.Option("--no-browser", help="Do not open a browser window.")
    ] = False,
    write_launchers_option: Annotated[
        bool,
        typer.Option("--write-launchers", help="Write launchers beside the lead book and exit."),
    ] = False,
) -> None:
    """Serve the lead book's network view on loopback."""
    state = ctx.find_root().obj
    config_path = config or getattr(state, "config_path", None)
    if config_path is None:
        configured = os.environ.get(CONFIG_ENV_VAR)
        config_path = Path(configured) if configured else Path(CONFIG_FILENAME)
    loaded = load_config(Path(config_path))
    workspace = Workspace.from_config(loaded)
    if write_launchers_option:
        files = write_launchers(workspace.leads, loaded.path)
        for path in files.values():
            typer.echo(path)
        return
    start_view(workspace, port=port, no_browser=no_browser)

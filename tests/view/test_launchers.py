from __future__ import annotations

import os
from importlib import resources
from pathlib import Path

from typer.testing import CliRunner

from careerseer.cli import app as cli_app
from careerseer.view.launchers import write_launchers


def test_launchers_quote_config_path_with_spaces(tmp_path: Path) -> None:
    leads = tmp_path / "CareerSeer leads"
    config = tmp_path / "My CareerSeer config" / "careerseer.yaml"
    files = write_launchers(leads, config)
    assert set(files) == {"windows", "macos", "linux"}
    assert 'careerseer view --config "' in files["windows"].read_text(encoding="utf-8")
    assert "careerseer view --config '" in files["macos"].read_text(encoding="utf-8")
    assert "careerseer view --config '" in files["linux"].read_text(encoding="utf-8")
    if os.name != "nt":
        assert files["macos"].stat().st_mode & 0o111


def test_view_cli_writes_launchers_with_option_after_subcommand(tmp_path: Path) -> None:
    config = tmp_path / "CareerSeer config" / "careerseer.yaml"
    config.parent.mkdir()
    config.write_text(
        resources.files("careerseer.resources")
        .joinpath("careerseer.yaml")
        .read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    result = CliRunner().invoke(
        cli_app,
        ["view", "--config", str(config), "--write-launchers"],
    )
    assert result.exit_code == 0, result.output
    leads = config.parent / "careerseer-data" / "leads"
    assert (leads / "Open CareerSeer.cmd").is_file()
    assert (leads / "Open CareerSeer.command").is_file()
    assert (leads / "open-careerseer.sh").is_file()

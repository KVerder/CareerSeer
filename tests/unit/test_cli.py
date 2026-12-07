"""The command-line interface and its exit codes (design section 18)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from careerseer import __version__, cli
from careerseer.errors import ExitCode
from careerseer.testing.demo import record

runner = CliRunner()


def _invoke(*args: str) -> tuple[int, str, str]:
    result = runner.invoke(cli.app, list(args))
    return result.exit_code, result.stdout, result.stderr


def test_version() -> None:
    code, out, _ = _invoke("--version")
    assert code == ExitCode.OK
    assert out.strip() == f"careerseer {__version__}"


def test_no_arguments_shows_help() -> None:
    code, out, _ = _invoke()
    assert code == ExitCode.INVALID_CONFIG  # click's usage exit code (see docs/deviations.md)
    assert "init" in out


def test_init_creates_config_workspace_and_example_profile(tmp_path: Path) -> None:
    code, out, _ = _invoke("init", str(tmp_path))
    assert code == ExitCode.OK, out
    workspace = tmp_path / "careerseer-data"
    assert (tmp_path / "careerseer.yaml").is_file()
    assert (
        (workspace / "profile" / "cv.md").read_text(encoding="utf-8").startswith("# Alex Example")
    )
    assert (workspace / "profile" / "preferences.yaml").is_file()
    assert (workspace / ".gitignore").read_text(encoding="utf-8").endswith("*\n")
    for sub in ("ledgers", "leads", "store", "runs"):
        assert (workspace / sub).is_dir()
    assert "fictional" in out


def test_init_refuses_to_overwrite_without_force(tmp_path: Path) -> None:
    _invoke("init", str(tmp_path))
    custom = tmp_path / "careerseer-data" / "profile" / "cv.md"
    custom.write_text("# Mine\n", encoding="utf-8")
    code, _, err = _invoke("init", str(tmp_path))
    assert code == ExitCode.UNEXPECTED_ERROR
    assert "already exists" in err
    code, _, _ = _invoke("init", str(tmp_path), "--force")
    assert code == ExitCode.OK
    assert custom.read_text(encoding="utf-8") == "# Mine\n"


def test_init_defaults_to_current_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    assert _invoke("init")[0] == ExitCode.OK
    assert (tmp_path / "careerseer.yaml").is_file()


def test_config_check_ok(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _invoke("init", str(tmp_path))
    monkeypatch.setenv("CAREERSEER_JSEARCH_API_KEY", "fake-jsearch-key-77")
    code, out, _ = _invoke("--config", str(tmp_path / "careerseer.yaml"), "config", "check")
    assert code == ExitCode.OK, out
    assert "Config OK" in out
    assert "preferences.yaml" in out
    assert "Secrets set: 1 of" in out
    assert "fake-jsearch-key-77" not in out
    assert "greenhouse" in out


def test_config_check_uses_environment_variable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _invoke("init", str(tmp_path))
    monkeypatch.setenv("CAREERSEER_CONFIG", str(tmp_path / "careerseer.yaml"))
    assert _invoke("config", "check")[0] == ExitCode.OK


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("seed: 1\nseed: 2\n", "duplicate key"),
        ("sede: 1\n", "sede: unknown key"),
        ("providers:\n  adzuna: {budget: {requests: 0}}\n", "greater than 0"),
    ],
)
def test_invalid_config_exits_2(tmp_path: Path, text: str, message: str) -> None:
    path = tmp_path / "careerseer.yaml"
    path.write_text(text, encoding="utf-8")
    code, _, err = _invoke("-c", str(path), "config", "check")
    assert code == ExitCode.INVALID_CONFIG
    assert message in err
    assert err.startswith("error: ")


def test_invalid_profile_yaml_exits_2(tmp_path: Path) -> None:
    _invoke("init", str(tmp_path))
    prefs = tmp_path / "careerseer-data" / "profile" / "preferences.yaml"
    prefs.write_text("titles: [a]\ntitles: [b]\n", encoding="utf-8")
    code, _, err = _invoke("-c", str(tmp_path / "careerseer.yaml"), "config", "check")
    assert code == ExitCode.INVALID_CONFIG
    assert "preferences.yaml:2:1" in err


def test_missing_config_exits_2(tmp_path: Path) -> None:
    code, _, err = _invoke("-c", str(tmp_path / "none.yaml"), "status")
    assert code == ExitCode.INVALID_CONFIG
    assert "careerseer init" in err


def test_status_reports_workspace_runs_and_store(tmp_path: Path) -> None:
    _invoke("init", str(tmp_path))
    config = str(tmp_path / "careerseer.yaml")
    code, out, _ = _invoke("-c", config, "status")
    assert code == ExitCode.OK
    assert "Runs: 0" in out
    assert "Store: 0 blobs, 0 index entries" in out
    record(tmp_path / "careerseer-data")
    code, out, _ = _invoke("-c", config, "status")
    assert code == ExitCode.OK
    assert "Runs: 1" in out
    assert "live, ok, 0 warnings" in out
    assert "Store: 4 blobs, 4 index entries" in out


def test_status_without_workspace_exits_2(tmp_path: Path) -> None:
    path = tmp_path / "careerseer.yaml"
    path.write_text("providers: {}\n", encoding="utf-8")
    code, _, err = _invoke("-c", str(path), "status")
    assert code == ExitCode.INVALID_CONFIG
    assert "does not exist" in err
    path.write_text("workspace: ws\n", encoding="utf-8")
    (tmp_path / "ws").mkdir()
    code, out, _ = _invoke("-c", str(path), "status")
    assert code == ExitCode.OK
    assert "Providers enabled: none" in out


def test_main_entry_point(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "argv", ["careerseer", "--version"])
    with pytest.raises(SystemExit) as info:
        cli.main()
    assert info.value.code == 0
    assert __version__ in capsys.readouterr().out

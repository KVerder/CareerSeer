"""The `careerseer schedule` commands against a fake backend (no OS commands)."""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from careerseer.schedule import cli as schedule_cli
from careerseer.schedule.backend import SchedulerError
from careerseer.schedule.cli import app
from careerseer.schedule.spec import SchedulePlan, ScheduleSpec, ScheduleStatus


class FakeBackend:
    def __init__(
        self,
        *,
        status: ScheduleStatus | None = None,
        error: SchedulerError | None = None,
    ) -> None:
        self._status = status or ScheduleStatus(installed=True, detail="ok")
        self.error = error
        self.installed: list[ScheduleSpec] = []
        self.removed: list[bool] = []

    def plan(self, spec: ScheduleSpec) -> SchedulePlan:
        return SchedulePlan((("fake", "install"),), {Path("fake.conf"): spec.every + "\n"})

    def install(self, spec: ScheduleSpec, *, dry_run: bool) -> list[list[str]]:
        if self.error is not None:
            raise self.error
        self.installed.append(spec)
        return [["fake", "install", spec.every, spec.at]]

    def status(self) -> ScheduleStatus:
        return self._status

    def remove(self, *, dry_run: bool) -> list[list[str]]:
        if self.error is not None:
            raise self.error
        self.removed.append(dry_run)
        return [["fake", "remove"]]


@pytest.fixture
def in_config_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    (tmp_path / "careerseer.yaml").write_text("{}\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    return tmp_path


def _use(monkeypatch: pytest.MonkeyPatch, backend: FakeBackend) -> FakeBackend:
    monkeypatch.setattr(schedule_cli, "default_backend", lambda: backend)
    return backend


def test_install_uses_cli_overrides_and_reports_commands(
    in_config_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    backend = _use(monkeypatch, FakeBackend())
    result = CliRunner().invoke(app, ["install", "--every", "12h", "--at", "06:30"])
    assert result.exit_code == 0, result.output
    assert "Schedule installed." in result.output
    assert "Command: fake install 12h 06:30" in result.output
    (spec,) = backend.installed
    assert spec.config_path == (in_config_dir / "careerseer.yaml").resolve()


def test_install_rejects_an_invalid_interval_as_invalid_config(
    in_config_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    backend = _use(monkeypatch, FakeBackend())
    result = CliRunner().invoke(app, ["install", "--every", "0h"])
    assert result.exit_code == 2
    assert "positive number" in result.output
    assert backend.installed == []


def test_install_reports_a_scheduler_failure_without_a_traceback(
    in_config_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _use(monkeypatch, FakeBackend(error=SchedulerError("could not install: denied")))
    result = CliRunner().invoke(app, ["install"])
    assert result.exit_code == 1
    assert "error: could not install: denied" in result.output
    assert result.exception is None or isinstance(result.exception, SystemExit)


@pytest.mark.parametrize(
    ("status", "exit_code", "expected"),
    [
        (ScheduleStatus(installed=True, detail="next run 07:00"), 0, "Installed: yes"),
        (ScheduleStatus(installed=False, detail="not installed"), 0, "Installed: no"),
        (ScheduleStatus(installed=False, detail="garbled", malformed=True), 1, "garbled"),
    ],
)
def test_status_output_and_exit_code(
    in_config_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    status: ScheduleStatus,
    exit_code: int,
    expected: str,
) -> None:
    _use(monkeypatch, FakeBackend(status=status))
    result = CliRunner().invoke(app, ["status"])
    assert result.exit_code == exit_code
    assert expected in result.output


@pytest.mark.parametrize("dry_run", [True, False])
def test_remove_passes_dry_run_through(
    in_config_dir: Path, monkeypatch: pytest.MonkeyPatch, dry_run: bool
) -> None:
    backend = _use(monkeypatch, FakeBackend())
    result = CliRunner().invoke(app, ["remove", *(["--dry-run"] if dry_run else [])])
    assert result.exit_code == 0, result.output
    assert backend.removed == [dry_run]
    assert "Command: fake remove" in result.output
    assert ("Schedule removed." in result.output) is not dry_run


def test_remove_reports_a_scheduler_failure_without_a_traceback(
    in_config_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _use(monkeypatch, FakeBackend(error=SchedulerError("could not unload: busy")))
    result = CliRunner().invoke(app, ["remove"])
    assert result.exit_code == 1
    assert "error: could not unload: busy" in result.output
    assert result.exception is None or isinstance(result.exception, SystemExit)

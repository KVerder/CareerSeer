from __future__ import annotations

import plistlib
import shlex
import sys
from datetime import datetime
from pathlib import Path

import pytest
from typer.testing import CliRunner

from careerseer.schedule import backend as backend_module
from careerseer.schedule.backend import (
    CronScheduler,
    LaunchdScheduler,
    SchedulerError,
    WindowsTaskScheduler,
    _cron_expression,
    _cron_line,
)
from careerseer.schedule.cli import app
from careerseer.schedule.spec import CommandResult, ScheduleSpec


class FakeRunner:
    def __init__(self, results: list[CommandResult] | None = None) -> None:
        self.results = list(results or [])
        self.calls: list[tuple[list[str], str | None]] = []

    def run(self, args: list[str], *, input_text: str | None = None) -> CommandResult:
        self.calls.append((args, input_text))
        return self.results.pop(0) if self.results else CommandResult(0)


class FixedClock:
    def now(self) -> datetime:
        return datetime(2026, 12, 8, 6, 0).astimezone()

    def monotonic(self) -> float:
        return 0.0

    def sleep(self, seconds: float) -> None:
        del seconds


def _spec(tmp_path: Path, every: str = "1d", at: str = "07:00") -> ScheduleSpec:
    return ScheduleSpec(
        every=every,
        at=at,
        config_path=tmp_path / "My CareerSeer" / "careerseer.yaml",
        program=("careerseer",),
    )


def test_schedule_spec_validation_and_durations(tmp_path: Path) -> None:
    assert _spec(tmp_path, "12h").interval_seconds == 43_200
    assert _spec(tmp_path, "2d").interval_seconds == 172_800
    with pytest.raises(ValueError, match="positive number"):
        _spec(tmp_path, "0d")
    with pytest.raises(ValueError, match="HH:MM"):
        _spec(tmp_path, "1d", "24:00")


def test_windows_xml_quotes_paths_and_sets_safety_options(tmp_path: Path) -> None:
    task_file = tmp_path / "task file.xml"
    backend = WindowsTaskScheduler(FakeRunner(), task_file=task_file, clock=FixedClock())
    plan = backend.plan(_spec(tmp_path, "12h", "07:00"))
    xml = plan.files[task_file]
    assert "StartWhenAvailable>true" in xml
    assert "MultipleInstancesPolicy>IgnoreNew" in xml
    assert "<Interval>PT12H</Interval>" in xml
    assert 'run --config "' in xml
    assert "My CareerSeer" in xml
    assert "2026-12-08T07:00:00" in xml
    assert plan.commands == (
        ("schtasks", "/Create", "/XML", str(task_file), "/TN", "CareerSeer", "/F"),
    )


def test_windows_install_uses_fake_runner_and_dry_run_is_pure(tmp_path: Path) -> None:
    runner = FakeRunner()
    task_file = tmp_path / "task.xml"
    backend = WindowsTaskScheduler(runner, task_file=task_file, clock=FixedClock())
    commands = backend.install(_spec(tmp_path), dry_run=True)
    assert commands
    assert not runner.calls
    assert not task_file.exists()
    backend.install(_spec(tmp_path), dry_run=False)
    assert task_file.is_file()
    assert len(runner.calls) == 1


@pytest.mark.parametrize(
    ("result", "expected"),
    [
        (CommandResult(0, "TaskName: \\CareerSeer\nStatus: Ready"), (True, False)),
        (
            CommandResult(1, stderr="ERROR: The system cannot find the file specified."),
            (False, False),
        ),
        (CommandResult(0, "unexpected"), (False, True)),
    ],
)
def test_windows_status_parsing(result: CommandResult, expected: tuple[bool, bool]) -> None:
    status = WindowsTaskScheduler(FakeRunner([result])).status()
    assert (status.installed, status.malformed) == expected


@pytest.mark.parametrize(
    ("every", "at", "calendar", "interval"),
    [
        ("1d", "07:15", {"Hour": 7, "Minute": 15}, None),
        ("24h", "07:15", {"Hour": 7, "Minute": 15}, None),
        (
            "12h",
            "07:15",
            [{"Hour": 7, "Minute": 15}, {"Hour": 19, "Minute": 15}],
            None,
        ),
    ],
)
def test_launchd_plist_snapshots(
    tmp_path: Path,
    every: str,
    at: str,
    calendar: dict[str, int] | None,
    interval: int | None,
) -> None:
    path = tmp_path / "Library" / "LaunchAgents" / "com.careerseer.run.plist"
    plan = LaunchdScheduler(FakeRunner(), plist_path=path, uid=501).plan(_spec(tmp_path, every, at))
    plist = plistlib.loads(plan.files[path].encode("utf-8"))
    assert plist["ProgramArguments"] == [
        "careerseer",
        "run",
        "--config",
        str(_spec(tmp_path, every, at).config_path),
    ]
    assert plist["WorkingDirectory"] == str(_spec(tmp_path, every, at).config_path.parent)
    assert plist["StartCalendarInterval"] == calendar
    assert "StartInterval" not in plist
    assert interval is None
    assert plan.commands[0] == ("launchctl", "bootstrap", "gui/501", str(path))


def test_launchd_status_installed_absent_and_malformed() -> None:
    installed = LaunchdScheduler(FakeRunner([CommandResult(0, "state = running")])).status()
    absent = LaunchdScheduler(
        FakeRunner([CommandResult(113, stderr="Could not find service")])
    ).status()
    malformed = LaunchdScheduler(FakeRunner([CommandResult(0, "")])).status()
    assert installed.installed
    assert not installed.malformed
    assert not absent.installed
    assert not absent.malformed
    assert malformed.malformed


@pytest.mark.parametrize(
    ("every", "at", "expected"),
    [
        ("1d", "07:15", "15 7 * * *"),
        ("12h", "07:15", "15 7,19 * * *"),
    ],
)
def test_cron_expressions(tmp_path: Path, every: str, at: str, expected: str) -> None:
    assert _cron_expression(_spec(tmp_path, every, at)) == expected
    assert _cron_line(_spec(tmp_path, every, at)).endswith(
        "--config '" + str(_spec(tmp_path, every, at).config_path) + "' # careerseer"
    )


@pytest.mark.parametrize("platform", ["launchd", "cron"])
@pytest.mark.parametrize("every", ["2d", "5h", "30h"])
def test_scheduler_rejects_unanchored_intervals(tmp_path: Path, platform: str, every: str) -> None:
    spec = _spec(tmp_path, every, "07:15")
    backend = (
        LaunchdScheduler(FakeRunner()) if platform == "launchd" else CronScheduler(FakeRunner())
    )
    with pytest.raises(SchedulerError, match="anchored schedule"):
        backend.plan(spec)


def test_cron_install_replaces_marker_and_preserves_other_entries(tmp_path: Path) -> None:
    runner = FakeRunner(
        [
            CommandResult(0, "15 9 * * * backup\n0 2 * * * old careerseer job # careerseer\n"),
            CommandResult(0),
        ]
    )
    CronScheduler(runner).install(_spec(tmp_path), dry_run=False)
    assert runner.calls[0][0] == ["crontab", "-l"]
    assert runner.calls[1][0] == ["crontab", "-"]
    contents = runner.calls[1][1]
    assert contents is not None
    assert "15 9 * * * backup" in contents
    assert contents.count("# careerseer") == 1
    assert "careerSeer" not in contents


def test_cron_status_installed_absent_and_malformed() -> None:
    installed = CronScheduler(
        FakeRunner([CommandResult(0, "15 7 * * * careerseer run --config /x # careerseer\n")])
    ).status()
    absent = CronScheduler(FakeRunner([CommandResult(1, stderr="no crontab")])).status()
    malformed = CronScheduler(FakeRunner([CommandResult(0, "oops # careerseer\n")])).status()
    assert installed.installed
    assert not installed.malformed
    assert not absent.installed
    assert not absent.malformed
    assert malformed.malformed


def test_cron_install_is_idempotent() -> None:
    existing = "15 7 * * * careerseer run --config /old # careerseer\n"
    runner = FakeRunner([CommandResult(0, existing), CommandResult(0)])
    CronScheduler(runner).install(_spec(Path()), dry_run=False)
    contents = runner.calls[1][1]
    assert contents is not None
    assert contents.count("# careerseer") == 1


def test_cli_dry_run_never_constructs_real_runner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = tmp_path / "careerseer.yaml"
    config.write_text("{}\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    def forbidden() -> None:
        raise AssertionError("dry-run must not construct the OS runner")

    monkeypatch.setattr(backend_module, "SubprocessCommandRunner", forbidden)
    result = CliRunner().invoke(app, ["install", "--dry-run"])
    assert result.exit_code == 0, result.output
    assert "File:" in result.output
    assert "Command:" in result.output


def test_default_program_is_absolute_so_schedulers_find_it(tmp_path: Path) -> None:
    """cron and launchd run with a minimal PATH: a bare `careerseer` would not be found."""
    spec = ScheduleSpec(config_path=tmp_path / "careerseer.yaml")
    assert spec.program == (sys.executable, "-m", "careerseer")
    assert Path(spec.program[0]).is_absolute()

    line = _cron_line(spec)
    assert line.split()[5] == shlex.quote(sys.executable)
    assert f"-m careerseer run --config {shlex.quote(str(spec.config_path))}" in line

    path = tmp_path / "agent.plist"
    plan = LaunchdScheduler(FakeRunner(), plist_path=path, uid=501).plan(spec)
    plist = plistlib.loads(plan.files[path].encode("utf-8"))
    assert plist["ProgramArguments"][:3] == [sys.executable, "-m", "careerseer"]


def test_windows_task_runs_the_interpreter_with_quoted_arguments(tmp_path: Path) -> None:
    spec = ScheduleSpec(
        config_path=tmp_path / "My CareerSeer" / "careerseer.yaml",
        program=(r"C:\Program Files\Python313\python.exe", "-m", "careerseer"),
    )
    task_file = tmp_path / "task.xml"
    xml = WindowsTaskScheduler(FakeRunner(), task_file=task_file, clock=FixedClock()).plan(spec)
    content = xml.files[task_file]
    assert r"<Command>C:\Program Files\Python313\python.exe</Command>" in content
    assert f'<Arguments>-m careerseer run --config "{spec.config_path}"</Arguments>' in content


def test_cron_status_recognises_an_absolute_program() -> None:
    line = "0 7 * * * /opt/venv/bin/python -m careerseer run --config /x.yaml # careerseer\n"
    status = CronScheduler(FakeRunner([CommandResult(0, line)])).status()
    assert (status.installed, status.malformed) == (True, False)


def test_spec_rejects_an_empty_program(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="at least 1"):
        ScheduleSpec(config_path=tmp_path / "careerseer.yaml", program=())

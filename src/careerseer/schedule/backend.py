"""Offline-testable operating-system scheduler backends."""

from __future__ import annotations

import os
import plistlib
import re
import shlex
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from datetime import datetime, time, timedelta
from pathlib import Path
from typing import Protocol

from careerseer.clock import Clock
from careerseer.errors import CareerSeerError
from careerseer.fsutil import atomic_write_text
from careerseer.schedule.spec import (
    CommandResult,
    CommandRunner,
    SchedulePlan,
    SchedulerBackend,
    ScheduleSpec,
    ScheduleStatus,
)
from careerseer.system import SystemClock

TASK_NS = "http://schemas.microsoft.com/windows/2004/02/mit/task"
TASK_NAME = "CareerSeer"
LAUNCHD_LABEL = "com.careerseer.run"
CRON_MARKER = "# careerseer"


class SchedulerError(CareerSeerError):
    """A scheduler command failed or returned an invalid response."""


class _RunnerFactory(Protocol):
    def __call__(self) -> CommandRunner: ...


class SubprocessCommandRunner:
    """Production command runner; never used by the `--dry-run` path."""

    def run(self, args: list[str], *, input_text: str | None = None) -> CommandResult:
        """Execute one command directly and capture both output streams."""
        result = subprocess.run(
            args,
            input=input_text,
            text=True,
            capture_output=True,
            check=False,
        )
        return CommandResult(result.returncode, result.stdout, result.stderr)


class _LazyRunner:
    """Create the real runner only when a command actually needs to execute."""

    def __init__(self, runner: CommandRunner | None) -> None:
        self._runner = runner

    def get(self) -> CommandRunner:
        if self._runner is None:
            self._runner = SubprocessCommandRunner()
        return self._runner


def _checked(result: CommandResult, action: str) -> None:
    if result.returncode != 0:
        detail = (
            result.stderr.strip() or result.stdout.strip() or f"exit status {result.returncode}"
        )
        raise SchedulerError(f"could not {action}: {detail}")


def _next_local_start(spec: ScheduleSpec, clock: Clock) -> datetime:
    local_now = clock.now().astimezone()
    hour, minute = spec.at_parts
    candidate = datetime.combine(local_now.date(), time(hour, minute), tzinfo=local_now.tzinfo)
    if candidate <= local_now:
        candidate += timedelta(days=1)
    return candidate


def _task_xml(spec: ScheduleSpec, clock: Clock) -> str:
    ET.register_namespace("", TASK_NS)

    def qname(name: str) -> str:
        return f"{{{TASK_NS}}}{name}"

    root = ET.Element(qname("Task"), {"version": "1.4"})
    registration = ET.SubElement(root, qname("RegistrationInfo"))
    ET.SubElement(registration, qname("Author")).text = "CareerSeer"
    triggers = ET.SubElement(root, qname("Triggers"))
    trigger = ET.SubElement(triggers, qname("TimeTrigger"))
    ET.SubElement(trigger, qname("StartBoundary")).text = _next_local_start(spec, clock).strftime(
        "%Y-%m-%dT%H:%M:%S"
    )
    ET.SubElement(trigger, qname("Enabled")).text = "true"
    repetition = ET.SubElement(trigger, qname("Repetition"))
    match = re.match(r"[1-9][0-9]*", spec.every)
    assert match is not None  # validated by ScheduleSpec
    amount = int(match.group())
    unit = spec.every[-1]
    interval = f"PT{amount}H" if unit == "h" else f"P{amount}D"
    ET.SubElement(repetition, qname("Interval")).text = interval
    ET.SubElement(repetition, qname("StopAtDurationEnd")).text = "false"

    principal = ET.SubElement(root, qname("Principals"))
    user = ET.SubElement(principal, qname("Principal"), {"id": "Author"})
    ET.SubElement(user, qname("LogonType")).text = "InteractiveToken"
    ET.SubElement(user, qname("RunLevel")).text = "LeastPrivilege"

    settings = ET.SubElement(root, qname("Settings"))
    ET.SubElement(settings, qname("MultipleInstancesPolicy")).text = "IgnoreNew"
    ET.SubElement(settings, qname("StartWhenAvailable")).text = "true"
    ET.SubElement(settings, qname("Enabled")).text = "true"
    ET.SubElement(settings, qname("ExecutionTimeLimit")).text = "PT0S"

    actions = ET.SubElement(root, qname("Actions"), {"Context": "Author"})
    action = ET.SubElement(actions, qname("Exec"))
    ET.SubElement(action, qname("Command")).text = spec.program[0]
    # list2cmdline applies the MSVCRT quoting rules the launched program parses with.
    ET.SubElement(action, qname("Arguments")).text = subprocess.list2cmdline(
        [*spec.program[1:], "run", "--config", str(spec.config_path)]
    )
    ET.SubElement(action, qname("WorkingDirectory")).text = str(spec.config_path.parent)
    ET.indent(root, space="  ")
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        + ET.tostring(root, encoding="unicode", short_empty_elements=True)
        + "\n"
    )


class WindowsTaskScheduler:
    """Task Scheduler backend using an injectable command runner."""

    def __init__(
        self,
        runner: CommandRunner | None = None,
        *,
        task_file: Path | None = None,
        clock: Clock | None = None,
    ) -> None:
        self._runner = _LazyRunner(runner)
        self.task_file = (
            task_file
            if task_file is not None
            else Path(tempfile.gettempdir()) / "CareerSeer-task.xml"
        )
        self.clock = clock if clock is not None else SystemClock()

    def plan(self, spec: ScheduleSpec) -> SchedulePlan:
        """Describe the Task Scheduler file and command."""
        command = ("schtasks", "/Create", "/XML", str(self.task_file), "/TN", TASK_NAME, "/F")
        return SchedulePlan((command,), {self.task_file: _task_xml(spec, self.clock)})

    def install(self, spec: ScheduleSpec, *, dry_run: bool) -> list[list[str]]:
        """Write and register the Windows scheduled task unless dry-run is set."""
        plan = self.plan(spec)
        if dry_run:
            return [list(command) for command in plan.commands]
        atomic_write_text(self.task_file, plan.files[self.task_file])
        _checked(self._runner.get().run(list(plan.commands[0])), "install the scheduled task")
        return [list(command) for command in plan.commands]

    def status(self) -> ScheduleStatus:
        """Query Task Scheduler and normalize its response."""
        result = self._runner.get().run(["schtasks", "/Query", "/TN", TASK_NAME, "/FO", "LIST"])
        if result.returncode == 0:
            if re.search(r"(?im)^\s*TaskName\s*:", result.stdout):
                return ScheduleStatus(installed=True, detail=result.stdout.strip())
            return ScheduleStatus(
                installed=False,
                detail="Task Scheduler returned an unrecognized response",
                malformed=True,
            )
        combined = f"{result.stdout}\n{result.stderr}".lower()
        if "cannot find the file" in combined or "cannot find the task" in combined:
            return ScheduleStatus(installed=False, detail="not installed")
        return ScheduleStatus(
            installed=False,
            detail=combined.strip() or "Task Scheduler query failed",
            malformed=True,
        )

    def remove(self, *, dry_run: bool) -> list[list[str]]:
        """Delete the Windows task unless dry-run is set."""
        command = ["schtasks", "/Delete", "/TN", TASK_NAME, "/F"]
        if not dry_run:
            result = self._runner.get().run(command)
            if result.returncode != 0 and "cannot find" not in result.stderr.lower():
                _checked(result, "remove the scheduled task")
            self.task_file.unlink(missing_ok=True)
        return [command]


def _plist_data(spec: ScheduleSpec) -> dict[str, object]:
    data: dict[str, object] = {
        "Label": LAUNCHD_LABEL,
        "ProgramArguments": [*spec.program, "run", "--config", str(spec.config_path)],
        "WorkingDirectory": str(spec.config_path.parent),
        "RunAtLoad": False,
    }
    if spec.every == "1d" or spec.every == "24h":
        hour, minute = spec.at_parts
        data["StartCalendarInterval"] = {"Hour": hour, "Minute": minute}
    elif spec.every.endswith("h") and 24 % int(spec.every[:-1]) == 0:
        hour, minute = spec.at_parts
        step = int(spec.every[:-1])
        data["StartCalendarInterval"] = [
            {"Hour": (hour + offset) % 24, "Minute": minute} for offset in range(0, 24, step)
        ]
    else:
        raise SchedulerError(
            f"launchd cannot represent every {spec.every} at {spec.at} as an anchored schedule"
        )
    return data


class LaunchdScheduler:
    """macOS launchd backend."""

    def __init__(
        self,
        runner: CommandRunner | None = None,
        *,
        plist_path: Path | None = None,
        uid: int | None = None,
    ) -> None:
        self._runner = _LazyRunner(runner)
        self.uid = (
            os.getuid() if uid is None and hasattr(os, "getuid") else (0 if uid is None else uid)
        )
        self.plist_path = (
            plist_path
            if plist_path is not None
            else Path.home() / "Library" / "LaunchAgents" / f"{LAUNCHD_LABEL}.plist"
        )

    @property
    def domain(self) -> str:
        """Return this user's launchd GUI domain."""
        return f"gui/{self.uid}"

    def plan(self, spec: ScheduleSpec) -> SchedulePlan:
        """Describe the launchd property list and bootstrap command."""
        content = plistlib.dumps(_plist_data(spec), fmt=plistlib.FMT_XML, sort_keys=True).decode(
            "utf-8"
        )
        command = ("launchctl", "bootstrap", self.domain, str(self.plist_path))
        return SchedulePlan((command,), {self.plist_path: content})

    def install(self, spec: ScheduleSpec, *, dry_run: bool) -> list[list[str]]:
        """Write and load the launchd job unless dry-run is set."""
        plan = self.plan(spec)
        if dry_run:
            return [list(command) for command in plan.commands]
        atomic_write_text(self.plist_path, plan.files[self.plist_path])
        _checked(self._runner.get().run(list(plan.commands[0])), "load the launchd schedule")
        return [list(command) for command in plan.commands]

    def status(self) -> ScheduleStatus:
        """Query launchd and normalize its response."""
        result = self._runner.get().run(["launchctl", "print", f"{self.domain}/{LAUNCHD_LABEL}"])
        if result.returncode == 0 and result.stdout.strip():
            return ScheduleStatus(installed=True, detail=result.stdout.strip())
        combined = f"{result.stdout}\n{result.stderr}".strip()
        if result.returncode != 0 and (
            "could not find service" in combined.lower() or not combined
        ):
            return ScheduleStatus(installed=False, detail="not installed")
        return ScheduleStatus(
            installed=False,
            detail=combined or "launchctl returned an unrecognized response",
            malformed=True,
        )

    def remove(self, *, dry_run: bool) -> list[list[str]]:
        """Unload and remove the launchd job unless dry-run is set."""
        command = ["launchctl", "bootout", f"{self.domain}/{LAUNCHD_LABEL}"]
        if not dry_run:
            result = self._runner.get().run(command)
            if result.returncode != 0 and "could not find service" not in result.stderr.lower():
                _checked(result, "unload the launchd schedule")
            self.plist_path.unlink(missing_ok=True)
        return [command]


def _cron_expression(spec: ScheduleSpec) -> str:
    hour, minute = spec.at_parts
    match = re.match(r"[1-9][0-9]*", spec.every)
    assert match is not None  # validated by ScheduleSpec
    amount = int(match.group())
    unit = spec.every[-1]
    if spec.every == "1d" or (unit == "h" and amount == 24):
        return f"{minute} {hour} * * *"
    if unit == "d":
        raise SchedulerError(
            f"cron cannot represent every {spec.every} at {spec.at} as an anchored schedule"
        )
    if 24 % amount == 0:
        hours = sorted({(hour + amount * index) % 24 for index in range(24 // amount)})
        return f"{minute} {','.join(str(value) for value in hours)} * * *"
    raise SchedulerError(
        f"cron cannot represent every {spec.every} at {spec.at} as an anchored schedule"
    )


def _cron_line(spec: ScheduleSpec) -> str:
    command = shlex.join([*spec.program, "run", "--config", str(spec.config_path)])
    return f"{_cron_expression(spec)} {command} {CRON_MARKER}"


class CronScheduler:
    """Cron backend that replaces or removes only the marked CareerSeer entry."""

    def __init__(self, runner: CommandRunner | None = None) -> None:
        self._runner = _LazyRunner(runner)

    def plan(self, spec: ScheduleSpec) -> SchedulePlan:
        """Describe the marked cron entry and crontab commands."""
        line = _cron_line(spec)
        return SchedulePlan(
            (("crontab", "-l"), ("crontab", "-")),
            {Path("<crontab>"): line + "\n"},
        )

    def install(self, spec: ScheduleSpec, *, dry_run: bool) -> list[list[str]]:
        """Replace the marked crontab entry unless dry-run is set."""
        plan = self.plan(spec)
        if dry_run:
            return [list(command) for command in plan.commands]
        runner = self._runner.get()
        current = runner.run(["crontab", "-l"])
        if current.returncode not in (0, 1):
            _checked(current, "read the current crontab")
        lines = [line for line in current.stdout.splitlines() if CRON_MARKER not in line]
        lines.append(_cron_line(spec))
        result = runner.run(["crontab", "-"], input_text="\n".join(lines) + "\n")
        _checked(result, "install the cron entry")
        return [list(command) for command in plan.commands]

    def status(self) -> ScheduleStatus:
        """Read the crontab and normalize the marked entry's state."""
        result = self._runner.get().run(["crontab", "-l"])
        if result.returncode not in (0, 1):
            return ScheduleStatus(
                installed=False,
                detail=result.stderr.strip() or "crontab query failed",
                malformed=True,
            )
        entries = [line for line in result.stdout.splitlines() if CRON_MARKER in line]
        if not entries:
            return ScheduleStatus(installed=False, detail="not installed")
        if len(entries) > 1:
            return ScheduleStatus(
                installed=True, detail="multiple marked CareerSeer cron entries", malformed=True
            )
        if not re.search(r"careerseer(\.exe)? run --config ", entries[0]):
            return ScheduleStatus(
                installed=False, detail="marked cron line is malformed", malformed=True
            )
        return ScheduleStatus(installed=True, detail=entries[0])

    def remove(self, *, dry_run: bool) -> list[list[str]]:
        """Remove only the marked CareerSeer cron entry unless dry-run is set."""
        commands = [["crontab", "-l"], ["crontab", "-"]]
        if dry_run:
            return commands
        runner = self._runner.get()
        current = runner.run(commands[0])
        if current.returncode not in (0, 1):
            _checked(current, "read the current crontab")
        lines = [line for line in current.stdout.splitlines() if CRON_MARKER not in line]
        if len(lines) == len(current.stdout.splitlines()):
            return commands
        _checked(
            runner.run(commands[1], input_text=("\n".join(lines) + "\n") if lines else ""),
            "remove the cron entry",
        )
        return commands


def default_backend(
    *,
    runner: CommandRunner | None = None,
    platform: str | None = None,
) -> SchedulerBackend:
    """Return the backend for the requested or current operating system."""
    operating_system = sys.platform if platform is None else platform
    if operating_system == "win32":
        return WindowsTaskScheduler(runner)
    if operating_system == "darwin":
        return LaunchdScheduler(runner)
    if operating_system.startswith("linux"):
        return CronScheduler(runner)
    raise ValueError(f"unsupported scheduler platform {operating_system!r}")

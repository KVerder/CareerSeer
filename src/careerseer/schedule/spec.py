"""Validated recurring-run specification and portable scheduler result types."""

from __future__ import annotations

import re
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from pydantic import BaseModel, ConfigDict, Field, field_validator

_EVERY = re.compile(r"([1-9][0-9]*)([hd])\Z")
_AT = re.compile(r"([01][0-9]|2[0-3]):([0-5][0-9])\Z")


def default_program() -> tuple[str, ...]:
    """Return the command prefix that starts CareerSeer from a scheduler.

    Schedulers do not use the user's shell PATH (cron's is /usr/bin:/bin, launchd's is
    similar), so a bare ``careerseer`` would not be found by a scheduled run. The absolute
    path of the interpreter that has CareerSeer installed always is.
    """
    return (sys.executable, "-m", "careerseer")


class ScheduleSpec(BaseModel):
    """A schedule interval, local start time, and config file to run."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    every: str = "1d"
    at: str = "07:00"
    config_path: Path
    program: tuple[str, ...] = Field(default_factory=default_program, min_length=1)

    @field_validator("every")
    @classmethod
    def validate_every(cls, value: str) -> str:
        """Validate a positive hour/day interval."""
        if _EVERY.fullmatch(value) is None:
            raise ValueError("use a positive number of hours or days, for example 12h or 1d")
        return value

    @field_validator("at")
    @classmethod
    def validate_at(cls, value: str) -> str:
        """Validate a local 24-hour start time."""
        if _AT.fullmatch(value) is None:
            raise ValueError("use 24-hour HH:MM, for example 07:00")
        return value

    @property
    def interval_seconds(self) -> int:
        """Return the interval in seconds."""
        match = _EVERY.fullmatch(self.every)
        if match is None:
            raise ValueError(f"invalid interval {self.every!r}")
        count = int(match.group(1))
        return count * (3600 if match.group(2) == "h" else 86_400)

    @property
    def at_parts(self) -> tuple[int, int]:
        """Return local hour and minute."""
        match = _AT.fullmatch(self.at)
        if match is None:
            raise ValueError(f"invalid local start time {self.at!r}")
        return int(match.group(1)), int(match.group(2))


@dataclass(frozen=True, slots=True)
class ScheduleStatus:
    """Normalized installed/absent/malformed backend status."""

    installed: bool
    detail: str
    malformed: bool = False


@dataclass(frozen=True, slots=True)
class CommandResult:
    """Captured result from one operating-system command."""

    returncode: int
    stdout: str = ""
    stderr: str = ""


@dataclass(frozen=True, slots=True)
class SchedulePlan:
    """Files and commands that install one schedule."""

    commands: tuple[tuple[str, ...], ...]
    files: Mapping[Path, str]


class CommandRunner(Protocol):
    """Injectable boundary for every OS command issued by a backend."""

    def run(self, args: list[str], *, input_text: str | None = None) -> CommandResult:
        """Run one command without a shell and capture its output."""
        ...


class SchedulerBackend(Protocol):
    """Common interface implemented by the Windows, launchd and cron backends."""

    def plan(self, spec: ScheduleSpec) -> SchedulePlan:
        """Return files and commands without performing side effects."""
        ...

    def install(self, spec: ScheduleSpec, *, dry_run: bool) -> list[list[str]]:
        """Install the schedule or return its commands without side effects."""
        ...

    def status(self) -> ScheduleStatus:
        """Return whether the schedule appears installed."""
        ...

    def remove(self, *, dry_run: bool) -> list[list[str]]:
        """Remove the schedule or return its commands without side effects."""
        ...


class Notifier(Protocol):
    """Optional notification hook; the default implementation is a no-op."""

    def notify(self, message: str) -> None:
        """Send a local notification."""
        ...


class NullNotifier:
    """No-op notifier, used by default until desktop notifications are added."""

    def notify(self, message: str) -> None:
        """Discard an optional notification."""
        del message

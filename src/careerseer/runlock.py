"""Atomic cross-process run lock for scheduled and manual runs."""

from __future__ import annotations

import errno
import json
import os
import socket
import warnings
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

from careerseer.clock import Clock, isoformat_utc
from careerseer.errors import CareerSeerError, ExitCode
from careerseer.system import SystemClock

if TYPE_CHECKING:
    from careerseer.workspace import Workspace


class RunLockedError(CareerSeerError):
    """A live or unrecognised lock already protects this workspace."""

    exit_code = ExitCode.UNEXPECTED_ERROR

    def __init__(self) -> None:
        super().__init__("another run is in progress")


def _process_is_alive(pid: int) -> bool:
    """Return whether the current OS reports a process with `pid`."""
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError as exc:
        return exc.errno != errno.ESRCH
    return True


class RunLock:
    """Context manager holding `<workspace>/.run.lock` with an atomic create."""

    stale_after = timedelta(hours=6)

    def __init__(
        self,
        workspace: Workspace | Path,
        *,
        clock: Clock | None = None,
        pid: int | None = None,
        host: str | None = None,
        process_is_alive: Callable[[int], bool] | None = None,
        warn: Callable[[str], None] | None = None,
    ) -> None:
        root = workspace if isinstance(workspace, Path) else workspace.root
        self.path = root / ".run.lock"
        self.clock = clock if clock is not None else SystemClock()
        self.pid = os.getpid() if pid is None else pid
        self.host = socket.gethostname() if host is None else host
        self.process_is_alive = (
            process_is_alive if process_is_alive is not None else _process_is_alive
        )
        self.warn = warn if warn is not None else self._default_warning
        self._payload: bytes | None = None
        self._held = False

    @staticmethod
    def _default_warning(message: str) -> None:
        warnings.warn(message, RuntimeWarning, stacklevel=3)

    def _payload_for(self, started_at: datetime) -> bytes:
        data = {"host": self.host, "pid": self.pid, "started_at": isoformat_utc(started_at)}
        return (
            json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"
        ).encode("utf-8")

    def _lock_is_stale(self, payload: bytes) -> bool:
        try:
            data = json.loads(payload)
            pid = data["pid"]
            host = data["host"]
            started = datetime.fromisoformat(data["started_at"].replace("Z", "+00:00"))
            if started.tzinfo is None or started.utcoffset() is None:
                return False
        except (AttributeError, KeyError, TypeError, ValueError, json.JSONDecodeError):
            return False
        now = self.clock.now()
        age_stale = now - started > self.stale_after
        dead = host == self.host and type(pid) is int and not self.process_is_alive(pid)
        return age_stale or dead

    def _remove_stale(self) -> bool:
        try:
            before = self.path.stat()
            payload = self.path.read_bytes()
        except FileNotFoundError:
            return True
        if not self._lock_is_stale(payload):
            return False
        try:
            current = self.path.stat()
            if (current.st_dev, current.st_ino) != (before.st_dev, before.st_ino):
                return True
            if self.path.read_bytes() != payload:
                return True
            self.path.unlink()
        except FileNotFoundError:
            return True
        self.warn(f"removed stale CareerSeer run lock at {self.path}")
        return True

    def acquire(self) -> RunLock:
        """Acquire the lock, clearing stale files and handling create races."""
        if self._held:
            raise RuntimeError("this RunLock is already held")
        payload = self._payload_for(self.clock.now())
        for _attempt in range(4):
            try:
                descriptor = os.open(
                    self.path,
                    os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0),
                    0o600,
                )
            except FileExistsError:
                if self._remove_stale():
                    continue
                raise RunLockedError from None
            try:
                os.write(descriptor, payload)
                os.fsync(descriptor)
            except BaseException:
                os.close(descriptor)
                self.path.unlink(missing_ok=True)
                raise
            else:
                os.close(descriptor)
            self._payload = payload
            self._held = True
            return self
        raise RunLockedError

    def release(self) -> None:
        """Release the lock only if the file still contains this instance's token."""
        if not self._held or self._payload is None:
            return
        try:
            if self.path.read_bytes() == self._payload:
                self.path.unlink(missing_ok=True)
        finally:
            self._held = False
            self._payload = None

    def __enter__(self) -> RunLock:
        return self.acquire()

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        del exc_type, exc, traceback
        self.release()

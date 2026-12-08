from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from careerseer.runlock import RunLock, RunLockedError


class FixedClock:
    def __init__(self, now: datetime) -> None:
        self.value = now

    def now(self) -> datetime:
        return self.value

    def monotonic(self) -> float:
        return 0.0

    def sleep(self, seconds: float) -> None:
        del seconds


def _lock_file(path: Path, *, pid: int, host: str = "host", started_at: datetime) -> None:
    payload = {
        "host": host,
        "pid": pid,
        "started_at": started_at.isoformat().replace("+00:00", "Z"),
    }
    (path / ".run.lock").write_text(json.dumps(payload), encoding="utf-8")


def test_lock_acquires_and_releases(tmp_path: Path) -> None:
    lock = RunLock(
        tmp_path, clock=FixedClock(datetime(2026, 12, 8, tzinfo=UTC)), pid=123, host="test"
    )
    with lock:
        assert (tmp_path / ".run.lock").exists()
        payload = json.loads((tmp_path / ".run.lock").read_text(encoding="utf-8"))
        assert payload == {"host": "test", "pid": 123, "started_at": "2026-12-08T00:00:00Z"}
    assert not (tmp_path / ".run.lock").exists()


def test_concurrent_attempt_is_rejected(tmp_path: Path) -> None:
    clock = FixedClock(datetime(2026, 12, 8, tzinfo=UTC))
    first = RunLock(tmp_path, clock=clock, pid=123, host="test", process_is_alive=lambda _pid: True)
    second = RunLock(
        tmp_path, clock=clock, pid=456, host="test", process_is_alive=lambda _pid: True
    )
    first.acquire()
    try:
        with pytest.raises(RunLockedError, match="another run is in progress"):
            second.acquire()
    finally:
        first.release()


def test_dead_process_lock_is_removed_with_warning(tmp_path: Path) -> None:
    now = datetime(2026, 12, 8, tzinfo=UTC)
    _lock_file(tmp_path, pid=42, host="test", started_at=now)
    messages: list[str] = []
    lock = RunLock(
        tmp_path,
        clock=FixedClock(now),
        pid=123,
        host="test",
        process_is_alive=lambda _pid: False,
        warn=messages.append,
    )
    lock.acquire()
    assert messages
    assert "stale" in messages[0]
    lock.release()


def test_six_hour_lock_is_stale_even_if_pid_is_alive(tmp_path: Path) -> None:
    now = datetime(2026, 12, 8, 7, tzinfo=UTC)
    _lock_file(tmp_path, pid=42, host="test", started_at=now - timedelta(hours=6, seconds=1))
    lock = RunLock(
        tmp_path,
        clock=FixedClock(now),
        pid=123,
        host="test",
        process_is_alive=lambda _pid: True,
        warn=lambda _message: None,
    )
    lock.acquire()
    lock.release()


def test_malformed_lock_is_not_broken(tmp_path: Path) -> None:
    (tmp_path / ".run.lock").write_text("not-json", encoding="utf-8")
    lock = RunLock(tmp_path, clock=FixedClock(datetime(2026, 12, 8, tzinfo=UTC)), host="test")
    with pytest.raises(RunLockedError):
        lock.acquire()


def test_release_does_not_remove_replacement_lock(tmp_path: Path) -> None:
    lock = RunLock(
        tmp_path, clock=FixedClock(datetime(2026, 12, 8, tzinfo=UTC)), pid=1, host="test"
    )
    lock.acquire()
    path = tmp_path / ".run.lock"
    path.write_text("replacement", encoding="utf-8")
    lock.release()
    assert path.read_text(encoding="utf-8") == "replacement"

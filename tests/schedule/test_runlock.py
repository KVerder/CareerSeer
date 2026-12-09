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


def test_process_probe_handles_each_os_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    import errno
    import os

    from careerseer import runlock

    assert runlock._process_is_alive(0) is False
    assert runlock._process_is_alive(os.getpid()) is True

    def raising(error: OSError) -> object:
        def kill(pid: int, signal: int) -> None:
            raise error

        return kill

    monkeypatch.setattr(os, "kill", raising(ProcessLookupError()))
    assert runlock._process_is_alive(4242) is False
    monkeypatch.setattr(os, "kill", raising(PermissionError()))
    assert runlock._process_is_alive(4242) is True  # alive, owned by another user
    monkeypatch.setattr(os, "kill", raising(OSError(errno.ESRCH, "no such process")))
    assert runlock._process_is_alive(4242) is False
    monkeypatch.setattr(os, "kill", raising(OSError(errno.EINVAL, "invalid")))
    assert runlock._process_is_alive(4242) is True


def test_a_held_lock_cannot_be_acquired_twice(tmp_path: Path) -> None:
    lock = RunLock(tmp_path, clock=FixedClock(datetime(2026, 12, 8, tzinfo=UTC)), host="test")
    with lock, pytest.raises(RuntimeError, match="already held"):
        lock.acquire()


@pytest.mark.parametrize(
    "payload",
    [
        {"host": "host", "pid": 1, "started_at": "2026-12-08T00:00:00"},  # naive time
        {"host": "host", "pid": "1", "started_at": "2026-12-08T00:00:00Z"},  # pid not an int
    ],
)
def test_unrecognised_locks_are_never_broken(tmp_path: Path, payload: dict[str, object]) -> None:
    (tmp_path / ".run.lock").write_text(json.dumps(payload), encoding="utf-8")
    lock = RunLock(
        tmp_path,
        clock=FixedClock(datetime(2026, 12, 8, 1, tzinfo=UTC)),
        host="host",
        process_is_alive=lambda _pid: False,
    )
    with pytest.raises(RunLockedError):
        lock.acquire()
    assert (tmp_path / ".run.lock").exists()


def test_failed_write_removes_the_half_created_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import os

    def failing_write(descriptor: int, data: bytes) -> int:
        raise OSError("disk full")

    monkeypatch.setattr(os, "write", failing_write)
    lock = RunLock(tmp_path, clock=FixedClock(datetime(2026, 12, 8, tzinfo=UTC)), host="test")
    with pytest.raises(OSError, match="disk full"):
        lock.acquire()
    assert not (tmp_path / ".run.lock").exists()


def test_lock_that_reappears_after_every_stale_removal_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Another process keeps winning the create race: give up after four attempts."""
    lock = RunLock(
        tmp_path,
        clock=FixedClock(datetime(2026, 12, 8, tzinfo=UTC)),
        host="test",
        warn=lambda _message: None,
    )
    attempts: list[int] = []

    def always_stale() -> bool:
        attempts.append(1)
        return True

    monkeypatch.setattr(lock, "_remove_stale", always_stale)
    (tmp_path / ".run.lock").write_text("{}", encoding="utf-8")
    with pytest.raises(RunLockedError):
        lock.acquire()
    assert len(attempts) == 4


def test_stale_lock_replaced_during_the_check_is_left_alone(tmp_path: Path) -> None:
    started = datetime(2026, 12, 8, tzinfo=UTC)
    _lock_file(tmp_path, pid=999, host="host", started_at=started)
    path = tmp_path / ".run.lock"
    warnings: list[str] = []

    def dead_and_replaced(_pid: int) -> bool:
        # While we decide the old lock is stale, a new run replaces it.
        _lock_file(tmp_path, pid=1000, host="host", started_at=started + timedelta(minutes=1))
        return False

    lock = RunLock(
        tmp_path,
        clock=FixedClock(started + timedelta(minutes=2)),
        host="host",
        pid=1,
        process_is_alive=dead_and_replaced,
        warn=warnings.append,
    )
    assert lock._remove_stale() is True
    assert json.loads(path.read_text(encoding="utf-8"))["pid"] == 1000
    assert warnings == []

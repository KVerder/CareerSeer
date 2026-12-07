"""The pre-commit privacy guard."""

from __future__ import annotations

from pathlib import Path

import pytest

from careerseer.devtools.privacy_guard import check_file, content_problems, main, path_problem

# Built by concatenation so this file never contains the literal patterns it tests.
WIN_HOME = "C:" + "\\Users\\" + "someone\\Documents"
MAC_HOME = "/Us" + "ers/someone/notes"
LINUX_HOME = "/ho" + "me/someone/notes"
SYNCED = "One" + "Drive/Apps"
KEY = "-----BEGIN " + "RSA PRIVATE KEY-----"


@pytest.mark.parametrize(
    ("path", "blocked"),
    [
        ("profile/cv.md", True),
        ("careerseer-data/runs/x.json", True),
        ("sub/careerseer-data/x", True),
        (".env", True),
        (".env.local", True),
        (".env.example", False),
        ("Connections.csv", True),
        ("data/contacts-2026.csv", True),
        ("keywords.lock.yaml", True),
        ("examples/profile/keywords.lock.yaml", False),
        ("src/careerseer/profile/__init__.py", False),
        ("docs/design.md", False),
    ],
)
def test_path_rules(path: str, blocked: bool) -> None:
    assert (path_problem(path) is not None) is blocked


@pytest.mark.parametrize("line", [WIN_HOME, MAC_HOME + "/", LINUX_HOME + "/", SYNCED, KEY])
def test_content_rules(line: str) -> None:
    assert content_problems(f"before\n{line}\n") != []


def test_content_allow_marker_and_clean_text() -> None:
    assert content_problems(f"{WIN_HOME}  # privacy-guard: allow\n") == []
    assert content_problems("https://example.com/Users/list and ./home/x\n") == []


def test_main_reports_and_fails(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    clean = tmp_path / "clean.md"
    clean.write_text("nothing personal\n", encoding="utf-8")
    dirty = tmp_path / "dirty.md"
    dirty.write_text(f"see {WIN_HOME}\n", encoding="utf-8")
    binary = tmp_path / "blob.bin"
    binary.write_bytes(b"\0" + WIN_HOME.encode())
    assert main([str(clean), str(binary)]) == 0
    assert main([str(dirty)]) == 1
    out = capsys.readouterr().out
    assert "line 1: Windows user folder" in out
    assert check_file(tmp_path / "missing.txt", "profile/missing.txt") == [
        "profile/missing.txt: personal profile folder"
    ]

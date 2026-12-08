"""Write per-platform launchers next to a lead book."""

from __future__ import annotations

import os
import shlex
from pathlib import Path


def _cmd_escape(value: str) -> str:
    """Escape percent expansion while the surrounding quotes protect shell metacharacters."""
    return value.replace("%", "%%")


def write_launchers(leads_dir: Path, config_path: Path) -> dict[str, Path]:
    """Write Windows, macOS and Linux launchers and return their paths."""
    leads_dir.mkdir(parents=True, exist_ok=True)
    config = str(config_path.expanduser().resolve())
    windows_path = leads_dir / "Open CareerSeer.cmd"
    mac_path = leads_dir / "Open CareerSeer.command"
    linux_path = leads_dir / "open-careerseer.sh"

    windows_path.write_text(
        f'@echo off\r\ncareerseer view --config "{_cmd_escape(config)}"\r\n',
        encoding="utf-8",
        newline="",
    )
    shell_command = f"exec careerseer view --config {shlex.quote(config)}\n"
    mac_path.write_text("#!/bin/sh\n" + shell_command, encoding="utf-8", newline="\n")
    linux_path.write_text("#!/bin/sh\n" + shell_command, encoding="utf-8", newline="\n")
    if os.name != "nt":
        mac_path.chmod(0o755)
        linux_path.chmod(0o755)
    return {"windows": windows_path, "macos": mac_path, "linux": linux_path}

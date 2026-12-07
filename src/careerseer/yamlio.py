"""Strict YAML loading (design section 17).

YAML 1.2 via ruamel.yaml's safe loader: duplicate keys are errors (the prototype silently lost
entries to them), and `yes`/`no` stay strings.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from pydantic import ValidationError
from ruamel.yaml import YAML
from ruamel.yaml.error import MarkedYAMLError, YAMLError

from careerseer.errors import ConfigError


def _loader() -> YAML:
    yaml = YAML(typ="safe", pure=True)
    yaml.allow_duplicate_keys = False
    return yaml


def parse_yaml(text: str, source: str) -> Any:
    """Parse YAML text strictly.

    Raises:
        ConfigError: on a syntax error or a duplicate key, naming `source` and the line.
    """
    try:
        return _loader().load(text)
    except MarkedYAMLError as exc:
        mark = exc.problem_mark or exc.context_mark
        where = f"{source}:{mark.line + 1}:{mark.column + 1}" if mark is not None else source
        problem = exc.problem or exc.context or "invalid YAML"
        raise ConfigError(f"{where}: {problem}") from exc
    except YAMLError as exc:
        raise ConfigError(f"{source}: {exc}") from exc


def load_yaml_file(path: Path) -> Any:
    """Read and strictly parse a UTF-8 YAML file.

    Raises:
        ConfigError: if the file is missing, not UTF-8, or not valid YAML.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise ConfigError(f"file not found: {path}") from exc
    except UnicodeDecodeError as exc:
        raise ConfigError(f"{path.name}: not UTF-8 text") from exc
    return parse_yaml(text, path.name)


def format_validation_error(error: ValidationError, source: str) -> str:
    """Render pydantic errors as `source: a.b.c: message` lines, sorted for stable output."""
    lines = []
    for item in error.errors(include_url=False):
        location = ".".join(str(part) for part in item["loc"]) or "(top level)"
        message = item["msg"]
        if item["type"] == "extra_forbidden":
            message = "unknown key"
        lines.append(f"{source}: {location}: {message}")
    return "\n".join(sorted(lines))

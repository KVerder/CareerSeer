"""Deterministic extraction of text from local CV files (design section 8.1)."""

from __future__ import annotations

import importlib
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import cast
from xml.etree import ElementTree

from careerseer.errors import ConfigError


def extract_cv_text(path: Path) -> str:
    """Extract normalized text from Markdown, TXT, DOCX or PDF without network access."""
    suffix = path.suffix.casefold()
    if suffix in {".md", ".txt"}:
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError as exc:
            raise ConfigError(f"{path.name}: CV must be UTF-8 text") from exc
    elif suffix == ".docx":
        text = _extract_docx(path)
    elif suffix == ".pdf":
        text = _extract_pdf(path)
    else:
        raise ConfigError(f"{path.name}: unsupported CV type {suffix or '(no extension)'}")
    normalized = "\n".join(
        line.rstrip() for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    )
    if not normalized.strip():
        raise ConfigError(f"{path.name}: CV contains no extractable text")
    return normalized.strip() + "\n"


def _extract_docx(path: Path) -> str:
    try:
        with zipfile.ZipFile(path) as archive:
            xml = archive.read("word/document.xml")
    except (OSError, KeyError, zipfile.BadZipFile) as exc:
        raise ConfigError(f"{path.name}: invalid DOCX document") from exc

    namespace = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    try:
        root = ElementTree.fromstring(xml)
    except ElementTree.ParseError as exc:
        raise ConfigError(f"{path.name}: invalid DOCX document XML") from exc

    pieces: list[str] = []
    for node in root.iter():
        if node.tag == f"{namespace}t" and node.text:
            pieces.append(node.text)
        elif node.tag == f"{namespace}tab":
            pieces.append("\t")
        elif node.tag == f"{namespace}br" or node.tag == f"{namespace}p":
            pieces.append("\n")
    return "".join(pieces)


def _extract_pdf(path: Path) -> str:
    """Use pdfminer when installed; keep the import optional for offline text-only use."""
    try:
        module = importlib.import_module("pdfminer.high_level")
    except ImportError as exc:
        raise ConfigError(f"{path.name}: PDF support requires pdfminer.six") from exc
    extract_text = cast(Callable[[str], str], module.extract_text)
    try:
        return extract_text(str(path))
    except Exception as exc:  # pdfminer exposes several parser exceptions
        raise ConfigError(f"{path.name}: could not extract text from PDF") from exc

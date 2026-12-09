"""Error paths of CV text extraction: every bad input is a clear ConfigError."""

from __future__ import annotations

import sys
import types
from pathlib import Path
from zipfile import ZipFile

import pytest

from careerseer.errors import ConfigError
from careerseer.profile.cv import extract_cv_text


def test_non_utf8_text_cv_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "cv.txt"
    path.write_bytes("Développeur".encode("latin-1"))
    with pytest.raises(ConfigError, match="UTF-8"):
        extract_cv_text(path)


@pytest.mark.parametrize("name", ["cv.rtf", "cv"])
def test_unsupported_cv_type_is_named(tmp_path: Path, name: str) -> None:
    path = tmp_path / name
    path.write_text("text", encoding="utf-8")
    with pytest.raises(ConfigError, match="unsupported CV type"):
        extract_cv_text(path)


def test_whitespace_only_cv_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "cv.md"
    path.write_text(" \n\t\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="no extractable text"):
        extract_cv_text(path)


def test_docx_that_is_not_a_zip_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "cv.docx"
    path.write_bytes(b"not a zip")
    with pytest.raises(ConfigError, match="invalid DOCX document"):
        extract_cv_text(path)


def test_docx_without_body_part_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "cv.docx"
    with ZipFile(path, "w") as archive:
        archive.writestr("word/other.xml", "<x/>")
    with pytest.raises(ConfigError, match="invalid DOCX document"):
        extract_cv_text(path)


def test_docx_with_broken_xml_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "cv.docx"
    with ZipFile(path, "w") as archive:
        archive.writestr("word/document.xml", "<w:document")
    with pytest.raises(ConfigError, match="invalid DOCX document XML"):
        extract_cv_text(path)


def test_pdf_text_comes_from_pdfminer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "cv.pdf"
    path.write_bytes(b"%PDF-1.7")

    def extract_text(name: str) -> str:
        return f"Data Analyst\r\nfrom {Path(name).name}"

    fake = types.SimpleNamespace(extract_text=extract_text)
    monkeypatch.setitem(sys.modules, "pdfminer.high_level", fake)
    assert extract_cv_text(path) == "Data Analyst\nfrom cv.pdf\n"


def test_pdf_parser_failure_is_a_config_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "cv.pdf"
    path.write_bytes(b"%PDF-1.7 truncated")

    def broken(name: str) -> str:
        raise RuntimeError("bad xref")

    fake = types.SimpleNamespace(extract_text=broken)
    monkeypatch.setitem(sys.modules, "pdfminer.high_level", fake)
    with pytest.raises(ConfigError, match="could not extract text from PDF"):
        extract_cv_text(path)


def test_missing_pdfminer_is_reported(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "cv.pdf"
    path.write_bytes(b"%PDF-1.7")

    # A None entry in sys.modules makes the import raise ImportError.
    monkeypatch.setitem(sys.modules, "pdfminer.high_level", None)
    with pytest.raises(ConfigError, match=r"requires pdfminer\.six"):
        extract_cv_text(path)

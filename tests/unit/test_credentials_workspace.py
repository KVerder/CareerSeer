"""Secrets from the environment, and the workspace layout."""

from __future__ import annotations

from pathlib import Path

import pytest

from careerseer.credentials import Secrets, load_secrets
from careerseer.workspace import Workspace


def test_secrets_come_from_prefixed_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CAREERSEER_ADZUNA_APP_KEY", "fake-adzuna-key-123")
    monkeypatch.setenv("CAREERSEER_CONFIG", "ignored.yaml")
    secrets = load_secrets()
    assert secrets.get("adzuna_app_key") == "fake-adzuna-key-123"
    assert secrets.get("reed_api_key") is None
    assert secrets.status()["adzuna_app_key"] is True
    assert secrets.values() == frozenset({"fake-adzuna-key-123"})
    assert "fake-adzuna-key-123" not in repr(secrets)
    with pytest.raises(KeyError):
        secrets.get("not_a_secret")


def test_secrets_from_env_file(tmp_path: Path) -> None:
    env = tmp_path / ".env"
    env.write_text("CAREERSEER_JSEARCH_API_KEY=fake-jsearch-0001\nOTHER=1\n", encoding="utf-8")
    assert load_secrets(env).get("jsearch_api_key") == "fake-jsearch-0001"
    assert load_secrets(tmp_path / "missing.env").get("jsearch_api_key") is None


def test_empty_environment_values_are_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CAREERSEER_REED_API_KEY", "")
    assert load_secrets().get("reed_api_key") is None
    assert Secrets.env_var("reed_api_key") == "CAREERSEER_REED_API_KEY"


def test_workspace_layout(tmp_path: Path) -> None:
    ws = Workspace.at(tmp_path / "ws")
    assert ws.leads == tmp_path / "ws" / "leads"
    assert ws.run_ids() == []
    ws.ensure()
    for path in (ws.profile, ws.ledgers, ws.leads, ws.store, ws.runs):
        assert path.is_dir()
    (ws.run_dir("b")).mkdir()
    (ws.run_dir("b") / "manifest.json").write_text("{}", encoding="utf-8")
    (ws.run_dir("a")).mkdir()
    assert ws.run_ids() == ["b"]
    assert ws.manifest_path("b").name == "manifest.json"


@pytest.mark.parametrize("bad", ["", ".", "..", "a/b", "a\\b"])
def test_run_ids_cannot_escape_the_workspace(tmp_path: Path, bad: str) -> None:
    with pytest.raises(ValueError, match="invalid run id"):
        Workspace.at(tmp_path).run_dir(bad)

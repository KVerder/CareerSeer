"""Record/replay contract for provider adapters using synthetic network replies."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import ClassVar

from pydantic import SecretStr

from careerseer.context import RunContext
from careerseer.credentials import Secrets
from careerseer.gateway import Gateway
from careerseer.sources.aggregators.jsearch import JSearchSource
from careerseer.store import Store
from careerseer.testing import FakeClock, Reply, ScriptedTransport
from careerseer.workspace import Workspace

ContextFactory = Callable[..., RunContext]
_BODY = (
    Path(__file__).parent.parent / "fixtures" / "sources" / "jsearch" / "page-1.json"
).read_bytes()


def test_offline_replay_produces_identical_postings(
    make_ctx: ContextFactory,
    workspace: Workspace,
    clock: FakeClock,
) -> None:
    source = JSearchSource()
    query = source.plan(_Lock(), _Prefs())[0]
    key = "fictional-jsearch-token-017"
    auth = {source.name: source.auth}
    secrets = Secrets(jsearch_api_key=SecretStr(key))
    live = Gateway(
        ctx=make_ctx("live"),
        store=Store.for_workspace(workspace),
        clock=clock,
        transport=ScriptedTransport(fallback=Reply(body=_BODY)),
        auth=auth,
        secrets=secrets,
    )
    live_responses = list(source.fetch(query, live))
    live_postings = list(source.parse_pages(iter(live_responses)))

    offline = Gateway(
        ctx=make_ctx("offline"),
        store=Store.for_workspace(workspace),
        clock=clock,
        auth=auth,
        secrets=secrets,
    )
    offline_responses = list(source.fetch(query, offline))
    offline_postings = list(source.parse_pages(iter(offline_responses)))

    assert offline_postings == live_postings
    assert all(item.replayed for item in offline_responses)
    assert len(offline_postings) == 1


class _Lock:
    entries = ("data engineer",)


class _Prefs:
    titles = ("data engineer",)
    locations = ("Bristol",)
    languages: ClassVar[dict[str, str]] = {"en": "fluent"}

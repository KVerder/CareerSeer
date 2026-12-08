"""A small, fictional three-stage pipeline for the determinism harness (design section 15).

It exercises everything M1 provides: a live run through the gateway with retries, robots.txt
and recording; offline replay; canonical JSONL; the run clock; namespaced RNG; fingerprints
and manifests. All companies, URLs and postings are fictional.

    python -m careerseer.testing.demo record WORKSPACE   # live run against a scripted transport
    python -m careerseer.testing.demo replay WORKSPACE   # offline replay; prints artifact hashes
"""

from __future__ import annotations

import math
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from careerseer.canonical import (
    canonical_dumps,
    hash_canonical,
    iter_jsonl,
    read_jsonl,
    write_jsonl,
)
from careerseer.config import BudgetConfig, CareerSeerConfig, ProviderConfig
from careerseer.context import RunContext
from careerseer.gateway import Gateway, HttpRequest
from careerseer.ids import posting_id
from careerseer.models import (
    Contribution,
    Document,
    FeatureValue,
    FilterResult,
    Posting,
    RunManifest,
    ScoreCard,
    rounded,
)
from careerseer.runner import Runner, Stage, StageContext, StageResult
from careerseer.store import Store
from careerseer.testing.clock import FakeClock
from careerseer.testing.transport import Reply, ScriptedTransport
from careerseer.urls import canonical_url
from careerseer.workspace import Workspace

DEMO_AS_OF = datetime(2026, 12, 7, 7, 0, 0, tzinfo=UTC)
BOARD_URL = "https://jobs.example.org/api/boards/northwind/jobs"
WEB_ORIGIN = "https://careers.example.com"
WEB_URL = f"{WEB_ORIGIN}/jobs/data-analyst?utm_source=newsletter"
_WEIGHTS = {"noise": 0.2, "recency": 0.3, "title": 0.5}

_PAGES: dict[int, list[dict[str, str]]] = {
    1: [
        {"id": "1001", "title": "Data Analyst", "posted": "2026-12-01T09:00:00Z"},
        {"id": "1002", "title": "Product Analyst", "posted": "2026-11-20T09:00:00Z"},
    ],
    2: [
        {"id": "1003", "title": "Operations Researcher", "posted": "2026-10-15T09:00:00Z"},
        {
            "id": "1004",
            "title": "Analytics Engineer \u2013 M\u00fcnchen",
            "posted": "2026-12-06T09:00:00Z",
        },
    ],
}


def demo_config() -> CareerSeerConfig:
    """The demo configuration: two fictional providers with small budgets."""
    return CareerSeerConfig(
        seed=7,
        providers={
            "demo-board": ProviderConfig(enabled=True, budget=BudgetConfig(requests=20)),
            "demo-web": ProviderConfig(enabled=True, budget=BudgetConfig(requests=5)),
        },
    )


def _page_body(page: int) -> bytes:
    return canonical_dumps({"jobs": _PAGES[page], "page": page}).encode("utf-8")


def demo_transport() -> ScriptedTransport:
    """Scripted replies, including one transient 503 to exercise retries."""
    transport = ScriptedTransport()
    transport.add(f"{BOARD_URL}?page=1", Reply(body=_page_body(1)))
    transport.add(
        f"{BOARD_URL}?page=2",
        Reply(status=503, body=b"busy", content_type="text/plain"),
        Reply(body=_page_body(2)),
    )
    transport.add(
        f"{WEB_ORIGIN}/robots.txt",
        Reply(body=b"User-agent: *\nDisallow: /private\n", content_type="text/plain"),
    )
    page = "<html><head><title>Data Analyst</title></head><body>Hybrid, Berlin</body></html>"
    transport.add(
        WEB_URL, Reply(body=page.encode("utf-8"), content_type="text/html; charset=utf-8")
    )
    return transport


def _research(stage: StageContext) -> StageResult:
    gateway = stage.require_gateway()
    documents: list[Document] = []
    raw: list[dict[str, Any]] = []
    for page in sorted(_PAGES):
        request = HttpRequest(url=BOARD_URL, provider="demo-board", params=(("page", str(page)),))
        response = gateway.fetch(request)
        documents.append(response.document)
        raw.extend({**job, "source": "demo-board"} for job in response.json()["jobs"])
    web = gateway.fetch(HttpRequest(url=WEB_URL, provider="demo-web", access="web"))
    documents.append(web.document)
    raw.append(
        {
            "id": "",
            "posted": "2026-12-05T09:00:00Z",
            "source": "demo-web",
            "title": web.text().split("<title>")[1].split("</title>")[0],
            "url": web.document.url,
        }
    )
    write_jsonl(stage.output_path("documents.jsonl"), documents, key=lambda doc: doc.doc_id)
    write_jsonl(stage.output_path("postings.raw.jsonl"), raw)
    return StageResult()


def _normalise(stage: StageContext) -> StageResult:
    postings: list[Posting] = []
    for record in iter_jsonl(stage.input_path("research", "postings.raw.jsonl")):
        if not isinstance(record, dict):
            raise TypeError("expected a JSON object per line")
        source = str(record["source"])
        ref = str(record["id"]) or None
        url = str(record.get("url") or f"{BOARD_URL}/{record['id']}?gh_src=demo")
        postings.append(
            Posting(
                posting_id=posting_id(source, ref, url=url),
                source=source,
                source_ref=ref,
                canonical_url=canonical_url(url),
                title=str(record["title"]),
                posted_at=datetime.fromisoformat(str(record["posted"])),
            )
        )
    write_jsonl(stage.output_path("postings.jsonl"), postings, key=lambda p: p.posting_id)
    return StageResult()


def _score(stage: StageContext) -> StageResult:
    run = stage.run
    postings = read_jsonl(stage.input_path("normalise", "postings.jsonl"), Posting)
    rng = run.rng("demo.score")
    scored: list[tuple[float, str, dict[str, float]]] = []
    for posting in sorted(postings, key=lambda p: p.posting_id):
        age_days = (run.as_of - (posting.posted_at or run.as_of)).total_seconds() / 86400.0
        features = {
            "noise": float(rng.random()),
            "recency": math.exp(-max(age_days, 0.0) / 30.0),
            "title": 1.0 if "Analyst" in posting.title else 0.5,
        }
        features = {name: rounded(6)(value) for name, value in features.items()}
        total = rounded(6)(math.fsum(_WEIGHTS[n] * v for n, v in sorted(features.items())))
        scored.append((total, posting.posting_id, features))
    cards = []
    for rank, (_, pid, features) in enumerate(sorted(scored, key=lambda s: (-s[0], s[1])), 1):
        contributions = tuple(
            Contribution(
                feature=name,
                value=value,
                weight=_WEIGHTS[name],
                contribution=rounded(6)(_WEIGHTS[name] * value),
            )
            for name, value in sorted(features.items())
        )
        cards.append(
            ScoreCard(
                posting_id=pid,
                filters=FilterResult(passed=True),
                features={name: FeatureValue(value=value) for name, value in features.items()},
                contributions=contributions,
                total=rounded(6)(math.fsum(c.contribution for c in contributions)),
                rank=rank,
            )
        )
    write_jsonl(stage.output_path("scorecards.jsonl"), cards, key=lambda card: card.rank)
    return StageResult()


DEMO_STAGES: tuple[Stage, ...] = (
    Stage("research", "01_research", "1", _research, uses_network=True, uses_clock=False),
    Stage("normalise", "02_normalise", "1", _normalise, ("research",), uses_clock=False),
    Stage("score", "03_score", "1", _score, ("normalise",), ("scoring",)),
)


def record(root: Path) -> RunManifest:
    """Run the demo live against the scripted transport, recording into `root`'s store."""
    workspace = Workspace.at(root)
    workspace.ensure()
    ctx = RunContext.create(as_of=DEMO_AS_OF, mode="live", config=demo_config())
    gateway = Gateway(
        ctx=ctx, store=Store.for_workspace(workspace), clock=FakeClock(), transport=demo_transport()
    )
    return Runner(workspace, DEMO_STAGES).run(ctx, gateway=gateway).manifest


def replay(root: Path, pins: dict[str, str] | None = None) -> RunManifest:
    """Replay the demo offline from `root`'s store (exactly `pins`, if given)."""
    workspace = Workspace.at(root)
    ctx = RunContext.create(as_of=DEMO_AS_OF, mode="offline", config=demo_config())
    gateway = Gateway(ctx=ctx, store=Store.for_workspace(workspace), clock=FakeClock(), pins=pins)
    return Runner(workspace, DEMO_STAGES).run(ctx, gateway=gateway).manifest


def summary(manifest: RunManifest) -> dict[str, Any]:
    """What the determinism harness compares: artifact hashes and the manifest hash."""
    return {
        "artifact_hashes": dict(manifest.artifact_hashes),
        "manifest_sha256": hash_canonical(manifest),
        "status": manifest.status,
    }


def main(argv: Sequence[str] | None = None) -> int:
    """`record|replay WORKSPACE`: print the run summary as canonical JSON."""
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 2 or args[0] not in {"record", "replay"}:
        sys.stderr.write("usage: python -m careerseer.testing.demo record|replay WORKSPACE\n")
        return 2
    command, root = args[0], Path(args[1])
    manifest = record(root) if command == "record" else replay(root)
    sys.stdout.write(canonical_dumps(summary(manifest)) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

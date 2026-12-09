"""The view server's edit validation: the browser is untrusted input."""

from __future__ import annotations

import math
from typing import Any

import pytest

from careerseer.view.server import _validate_edits


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ({"kind": "rescore"}, "non-empty JSON list"),
        ([], "non-empty JSON list"),
        ([{"kind": "rescore", "posting_id": "p", "score": 0.5}] * 101, "at most 100"),
        (["rescore"], "supported kind"),
        ([{"kind": "delete", "posting_id": "p"}], "supported kind"),
        ([{"kind": "rescore", "score": 0.5}], "rescore edit needs a posting_id"),
        ([{"kind": "rescore", "posting_id": "p", "score": 1.5}], "score must be"),
        ([{"kind": "rescore", "posting_id": "p", "score": True}], "score must be"),
        ([{"kind": "rescore", "posting_id": "p", "score": "0.5"}], "score must be"),
        ([{"kind": "rescore", "posting_id": "p", "score": math.inf}], "score must be"),
        ([{"kind": "status", "status": "applied"}], "status edit needs a posting_id"),
        ([{"kind": "status", "posting_id": "p", "status": "hired"}], "supported feedback"),
        ([{"kind": "notes", "posting_id": "p", "notes": 3}], "string notes"),
        ([{"kind": "edge", "a": "p", "b": "p", "op": "set"}], "two distinct"),
        ([{"kind": "edge", "a": "p", "b": 1, "op": "set"}], "two distinct"),
        ([{"kind": "edge", "a": "p", "b": "q", "op": "merge"}], "operation is not supported"),
        ([{"kind": "edge", "a": "p", "b": "q", "op": "set", "strength": -0.1}], "strength"),
        ([{"kind": "pin", "x": 1, "y": 2}], "pin edit needs a posting_id"),
        ([{"kind": "pin", "posting_id": "p", "x": 1, "y": None}], "both be numbers"),
        ([{"kind": "pin", "posting_id": "p", "x": math.nan, "y": 1}], "finite numbers"),
    ],
)
def test_invalid_edits_are_rejected_with_a_reason(payload: Any, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        _validate_edits(payload)


def test_valid_edits_are_normalised() -> None:
    edits = _validate_edits(
        [
            {"kind": "rescore", "posting_id": "p", "score": 1},
            {"kind": "rescore", "posting_id": "p", "score": None},
            {"kind": "status", "posting_id": "p", "status": None},
            {"kind": "notes", "posting_id": "p", "notes": ""},
            {"kind": "edge", "a": "z", "b": "a", "op": "add", "strength": 1},
            {"kind": "edge", "a": "a", "b": "z", "op": "reset"},
            {"kind": "pin", "posting_id": "p", "x": 3, "y": -4},
            {"kind": "pin", "posting_id": "p", "x": None, "y": None},
        ]
    )
    assert edits[0]["score"] == 1.0
    assert isinstance(edits[0]["score"], float)
    assert edits[1]["score"] is None
    assert (edits[4]["a"], edits[4]["b"], edits[4]["strength"]) == ("a", "z", 1.0)
    assert edits[5]["strength"] is None
    assert (edits[6]["x"], edits[6]["y"]) == (3.0, -4.0)
    assert (edits[7]["x"], edits[7]["y"]) == (None, None)

"""The item limit reads ``judge.json`` on ``context status`` and on every import, also for someone who never set a limit.

So a file that check-ins accept must not stop those commands, and a file nobody can use is refused by name
(``invalid_settings``), never as an internal error. Drives the real CLI; synthetic data only.
"""
from __future__ import annotations

import json

from test_context_limit import _imp, _store
from test_storage4 import ok, refused, ws  # noqa: F401  (ws is a fixture)


def test_a_judge_file_that_is_not_utf8_but_sets_no_limit_keeps_the_default(ws):
    # Windows editors save "ANSI" by default: an accented name in another setting must not stop the context commands
    _store(ws, 3)
    text = json.dumps({"schema": "ruby-judge/v1", "note": "caf\u00e9"}, ensure_ascii=False)
    (ws / "judge.json").write_bytes(text.encode("latin-1"))
    assert ok(ws, "status")["limit"] == 500
    assert _imp(ws, "new1")[0]["result"] == "stored"


def test_a_judge_file_that_is_not_utf8_still_has_its_limit_read(ws):
    _store(ws, 500)
    text = json.dumps({"schema": "ruby-judge/v1", "note": "caf\u00e9", "context_max_items": 600}, ensure_ascii=False)
    (ws / "judge.json").write_bytes(text.encode("latin-1"))
    assert ok(ws, "status")["limit"] == 600
    assert _imp(ws, "new1")[0]["result"] == "stored"


def test_very_deeply_nested_json_is_refused_by_name(ws):
    _store(ws, 3)
    (ws / "judge.json").write_text('{"x": ' + "[" * 100_000 + "]" * 100_000 + "}", encoding="utf-8")
    refused(ws, "invalid_settings", "status")
    refused(ws, "invalid_settings", "import", "--source", "chat", stdin=b"{}")


def test_a_judge_file_that_is_not_an_object_or_cannot_be_read_is_refused(ws):
    _store(ws, 3)
    for text in ("[]", '"1000"', "1000", "null", "", "{"):
        (ws / "judge.json").write_text(text, encoding="utf-8")
        refused(ws, "invalid_settings", "status")
    (ws / "judge.json").unlink()
    (ws / "judge.json").mkdir()                       # a folder where the file should be
    refused(ws, "invalid_settings", "status")
    assert ok(ws, "list")["items"] and len(ok(ws, "list")["items"]) == 3      # reading what is stored needs no limit

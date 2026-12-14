"""The shadow-digest bench export (``feedback.export_bench``) is written as UTF-8 whatever the process locale is. On
Windows ``python.exe`` without UTF-8 mode opens text files in the ANSI code page (cp1252 on en-US), which cannot
encode the reaction emoji the export carries (``UnicodeEncodeError`` on Windows). The locale default is emulated here
by sending every encoding-less text open to cp1252, so the check is the same on every platform. Synthetic rows only."""
from __future__ import annotations

import io
import json
from datetime import datetime, timezone

from ruby import feedback, store

T0 = datetime(2026, 11, 23, 14, 0, tzinfo=timezone.utc)
TEXT = "Renewal due today — café ✓"


class _Rows:
    def __init__(self, rows):
        self.rows = rows

    def execute(self, sql, *a):
        assert sql.startswith("SELECT d.*")
        return self

    def fetchall(self):
        return self.rows


def _windows_locale_open(monkeypatch):
    real, seen = io.open, []

    def fake(file, mode="r", buffering=-1, encoding=None, *a, **kw):
        if "b" not in mode and encoding in (None, "locale"):
            seen.append(file)
            encoding = "cp1252"
        return real(file, mode, buffering, encoding, *a, **kw)

    monkeypatch.setattr(io, "open", fake)
    return seen


def test_bench_export_is_utf8_under_a_cp1252_locale(tmp_path, monkeypatch):
    snap = {"now": T0, "records": [{"id": "todoist:1", "title": "Bibliothèque card"}],
            "facts": [{"fact": "Prefers brief texts ☕", "category": "pref"}]}
    monkeypatch.setattr(store, "get_snapshot", lambda conn, tick_id: snap if tick_id == "t1" else None)
    conn = _Rows([{"label": "useful", "kind": "offer", "offer_id": 1, "tag": "H1", "item_ref": "todoist:1",
                   "otext": TEXT, "otick": "t1", "tick_id": None, "reaction": "👍"}])
    seen = _windows_locale_open(monkeypatch)
    path = tmp_path / "bench" / "shadow-labelled.jsonl"
    assert feedback.export_bench(conn, path) == {"exported": 1, "skipped_tune": 0, "skipped_no_snapshot": 0,
                                                 "unlabelled": 0}
    assert seen == []                                     # the export never fell back to the locale codec
    lines = path.read_bytes().decode("utf-8").splitlines()
    assert lines[0].startswith("// Shadow-digest labels exported by Ruby")
    case = json.loads(lines[1])
    assert case["label"] == {"decision": "offer", "item_ref": "todoist:1", "ideal_text": TEXT}
    assert case["note"] == "shadow digest offer labelled useful (👍)"
    assert case["records"] == snap["records"] and case["profile"] == snap["facts"]
    assert "👍" in path.read_bytes().decode("utf-8")      # stored as UTF-8 text, not escaped
    assert len(lines) == 2 and not list(path.parent.glob(".shadow-labelled.jsonl.*"))

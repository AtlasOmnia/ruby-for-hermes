"""W3 context3: opt-in offline conversation-summary import (``ruby-conversation-summary/v1``).

Exercises the pure mapper in ``ruby.context_export`` and the real CLIs (``ruby_context.py`` and
``rubyctl.py context``) end to end with synthetic payloads only: no network, no Hermes state, no SQLite.
"""
from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from child_env import child_env

REPO = Path(__file__).resolve().parents[1]
CLI = REPO / "ruby_context.py"
RUBYCTL = REPO / "rubyctl.py"
NOW = datetime(2026, 12, 15, 15, 0, tzinfo=timezone.utc)
CANARY = "SYNTHETIC-CONV-CANARY-7d1e"
# Windows only: the store's native file primitives (owner/DACL checks), loaded lazily; POSIX loads none of them.
NATIVE = ("ruby.win_io", "ruby.missions", "ruby.missions.permissions") if os.name == "nt" else ()

sys.path.insert(0, str(REPO))
from ruby import context_input as ci  # noqa: E402
from ruby import context_store as cs  # noqa: E402


def _export(source="hermes-export", cid="20261215_101500_a1b2", summary="Agreed to send the synthetic deck to Sam",
            started=NOW - timedelta(hours=3), ended=NOW - timedelta(hours=2), turns=12,
            expires=NOW + timedelta(days=14), **extra) -> dict:
    doc = {"schema": "ruby-conversation-summary/v1", "source": source, "conversation_id": cid, "summary": summary,
           "started_at": started.isoformat() if isinstance(started, datetime) else started,
           "ended_at": ended.isoformat() if isinstance(ended, datetime) else ended,
           "turns": turns, "expires_at": expires.isoformat() if isinstance(expires, datetime) else expires}
    doc.update(extra)
    return doc


def _raw(doc: dict) -> bytes:
    return json.dumps(doc).encode("utf-8")


def _ce():
    from ruby import context_export
    return context_export


# ---------- pure mapping ----------

def test_maps_to_inert_context_conversation():
    ce = _ce()
    payload = ce.to_context(_raw(_export(ended="2026-12-15T13:00:00Z")), source="hermes-export", now=NOW)
    doc = ci.parse_context(payload, source="hermes-export", now=NOW)
    assert doc == {"schema": "ruby-context/v1", "source": "hermes-export", "id": "conv:20261215_101500_a1b2",
                   "kind": "conversation", "text": "Agreed to send the synthetic deck to Sam",
                   "observed_at": "2026-12-15T13:00:00+00:00", "expires_at": (NOW + timedelta(days=14)).isoformat()}
    assert b"turns" not in payload and b"started_at" not in payload  # metadata is checked, never carried


BAD = {
    "extra_messages": (_export(messages=[{"role": "user", "content": "raw"}]), "invalid_export:fields"),
    "extra_transcript": (_export(transcript="raw"), "invalid_export:fields"),
    "extra_grant": (_export(grant="send"), "invalid_export:fields"),
    "extra_command": (_export(command="rubyctl mode pilot"), "invalid_export:fields"),
    "missing_turns": ({k: v for k, v in _export().items() if k != "turns"}, "invalid_export:fields"),
    "context_schema": (_export(), "invalid_export:schema"),
    "source": (_export(source="other-export"), "invalid_export:source_mismatch"),
    "id_slash": (_export(cid="a/b"), "invalid_export:id"),
    "id_long": (_export(cid="a" * 97), "invalid_export:id"),
    "id_int": (_export(cid=7), "invalid_export:id"),
    "summary_empty": (_export(summary="  "), "invalid_export:summary"),
    "summary_long": (_export(summary="x" * 4001), "invalid_export:summary"),
    "summary_list": (_export(summary=["x"]), "invalid_export:summary"),
    "summary_surrogate": (_export(summary="a\ud800b"), "invalid_export:summary"),
    "turns_bool": (_export(turns=True), "invalid_export:turns"),
    "turns_zero": (_export(turns=0), "invalid_export:turns"),
    "turns_big": (_export(turns=10001), "invalid_export:turns"),
    "turns_str": (_export(turns="12"), "invalid_export:turns"),
    "naive": (_export(ended="2026-12-15T13:00:00"), "invalid_export:timestamp"),
    "order": (_export(started=NOW - timedelta(hours=1), ended=NOW - timedelta(hours=2)), "invalid_export:order"),
    "future": (_export(started=NOW, ended=NOW + timedelta(minutes=1)), "invalid_export:future"),
    "expired": (_export(expires=NOW), "invalid_export:expired"),
}


@pytest.mark.parametrize("name", sorted(BAD))
def test_rejects_with_fixed_codes(name):
    ce = _ce()
    doc, code = BAD[name]
    if name == "context_schema":
        doc = {**doc, "schema": "ruby-context/v1"}
    raw = json.dumps(doc, ensure_ascii=True).encode()            # a lone surrogate arrives as a \ud800 escape
    with pytest.raises(cs.ContextError) as err:
        ce.to_context(raw, source="hermes-export", now=NOW)
    assert err.value.code == code
    assert "raw" not in str(err.value) and "Sam" not in str(err.value)
    assert err.value.__cause__ is None and err.value.__suppress_context__


@pytest.mark.parametrize("raw", [
    b"SQLite format 3\x00" + b"\x00" * 64,                           # a raw database is never an export
    b"\xff\xfe{}", b"[]", b'{"schema": 1, "schema": 2}', b"NaN",
    _raw(_export()).replace(b'"turns": 12', b'"turns": NaN'),
])
def test_rejects_non_strict_json(raw):
    with pytest.raises(cs.ContextError) as err:
        _ce().to_context(raw, source="hermes-export", now=NOW)
    assert err.value.code == "invalid_export:not_json"


def test_size_bound_before_parse():
    raw = _raw(_export(summary="x" * 4000)) + b" " * (ci.MAX_BYTES + 1)
    with pytest.raises(cs.ContextError) as err:
        _ce().to_context(raw, source="hermes-export", now=NOW)
    assert err.value.code == "too_large"
    big = "\U0001F600" * 4000                                       # widest accepted summary still maps under 16 KiB
    payload = _ce().to_context(_raw(_export(summary=big)).replace(b"\\ud83d\\ude00", "\U0001F600".encode()),
                               source="hermes-export", now=NOW)
    assert len(payload) <= ci.MAX_BYTES


def test_import_needs_enable_and_allowlist_before_parsing():
    ce = _ce()
    state = cs.empty_state()
    with pytest.raises(cs.ContextError) as err:
        ce.import_conversation(state, b"not json", source="hermes-export", now=NOW)
    assert err.value.code == "context_off"
    state["enabled"] = True
    with pytest.raises(cs.ContextError) as err:
        ce.import_conversation(state, b"not json", source="hermes-export", now=NOW)
    assert err.value.code == "source_not_allowed"
    cs.allow(state, "hermes-export")
    assert ce.import_conversation(state, _raw(_export()), source="hermes-export", now=NOW) == \
        ("stored", "hermes-export/conv:20261215_101500_a1b2")
    assert state["items"]["hermes-export/conv:20261215_101500_a1b2"]["kind"] == "conversation"


def test_module_surface_is_offline_and_reads_no_files():
    tree = ast.parse((REPO / "ruby" / "context_export.py").read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            imported.add((node.module or "").split(".")[0] if node.level == 0 else "." + (node.module or ""))
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            assert node.func.id not in ("open", "eval", "exec", "compile", "__import__")
    assert imported <= {"__future__", "json", "re", ".", ".context_input", ".context_store"}, imported


# ---------- real CLI journeys ----------

@pytest.fixture
def ws(tmp_path):
    d = tmp_path / "workspace"
    d.mkdir(mode=0o700)
    (tmp_path / "home").mkdir()
    (tmp_path / "tmp").mkdir()
    return d


def _env(ws: Path, now: datetime) -> dict:
    root = ws.parent
    return child_env({"PATH": "/usr/bin:/bin", "HOME": str(root / "home"), "TMPDIR": str(root / "tmp"),
                      "RUBY_NO_NETWORK": "1", "PYTHONDONTWRITEBYTECODE": "1", "RUBY_DATA": str(ws),
                      "RUBY_NOW": now.isoformat()})


def run(ws: Path, *args: str, stdin: bytes = b"", now: datetime = NOW, via: str = "rubyctl") -> tuple[dict, int]:
    argv = [str(RUBYCTL), "context", "--data-dir", str(ws)] if via == "rubyctl" else [str(CLI)]
    p = subprocess.run([sys.executable, "-I", "-B", *argv, *args], input=stdin, capture_output=True,
                       env=_env(ws, now), timeout=60)
    assert p.stderr == b""
    out = p.stdout.decode("ascii")
    assert out.endswith("\n") and out.count("\n") == 1
    return json.loads(out), p.returncode


def ok(ws, *args, **kw) -> dict:
    doc, rc = run(ws, *args, **kw)
    assert rc == 0 and doc["ok"] is True, doc
    return doc


def refused(ws, code, *args, rc=1, **kw) -> None:
    doc, got = run(ws, *args, **kw)
    assert got == rc and doc == {"ok": False, "code": code}, doc


def imp(ws, doc, source="hermes-export", **kw):
    return ok(ws, "import-conversation", "--source", source, stdin=_raw(doc), **kw)


@pytest.mark.parametrize("via", ["rubyctl", "standalone"])
def test_off_by_default_and_usage(ws, via):
    refused(ws, "context_off", "import-conversation", "--source", "hermes-export", stdin=_raw(_export()), via=via)
    assert list(ws.iterdir()) == []
    for argv in (("import-conversation",), ("import-conversation", "--source", "a", "--id", "x"),
                 ("import-conversation", "--source", "a", "--label", "done"), ("import-conversations", "--source", "a"),
                 ("import-conversation", "--source", "a", "--execute"), ("import-transcript", "--source", "a")):
        refused(ws, "usage", *argv, rc=2, stdin=_raw(_export()), via=via)
    assert list(ws.iterdir()) == []


def test_rubyctl_journey_feedback_dedup_removal(ws):
    ok(ws, "enable")
    refused(ws, "source_not_allowed", "import-conversation", "--source", "hermes-export", stdin=_raw(_export()))
    ok(ws, "allow", "--source", "hermes-export")
    ok(ws, "allow", "--source", "linux-export")
    ref = "hermes-export/conv:20261215_101500_a1b2"
    assert imp(ws, _export(summary=CANARY + " first")) == {
        "ok": True, "result": "stored", "ref": ref, "source": "hermes-export", "id": "conv:20261215_101500_a1b2",
        "kind": "conversation"}
    assert imp(ws, _export(summary=CANARY + " first"))["result"] == "unchanged"
    assert imp(ws, _export(summary=CANARY + " first", turns=40))["result"] == "unchanged"   # metadata not identity
    assert imp(ws, _export(summary=CANARY + " later", ended=NOW - timedelta(hours=1)))["result"] == "replaced"
    refused(ws, "stale", "import-conversation", "--source", "hermes-export", stdin=_raw(_export(summary="older")))
    # the same conversation id from another allowed source is a different item
    other = imp(ws, _export(source="linux-export", summary="Linux synthetic summary"), source="linux-export")
    assert other["ref"] == "linux-export/conv:20261215_101500_a1b2" and other["result"] == "stored"
    # a summary export fed to the plain importer (and vice versa) is refused, never coerced
    refused(ws, "invalid_payload:fields", "import", "--source", "hermes-export", stdin=_raw(_export(cid="x2")))
    ctx = {"schema": "ruby-context/v1", "source": "hermes-export", "id": "x3", "kind": "commitment", "text": "t",
           "observed_at": NOW.isoformat(), "expires_at": (NOW + timedelta(days=1)).isoformat()}
    refused(ws, "invalid_export:fields", "import-conversation", "--source", "hermes-export", stdin=_raw(ctx))
    refused(ws, "invalid_export:fields", "import-conversation", "--source", "hermes-export",
            stdin=_raw(_export(cid="x4", messages=[CANARY])))

    listed = ok(ws, "list", "--source", "hermes-export")["items"]
    assert [(i["ref"], i["kind"]) for i in listed] == [(ref, "conversation")] and "text" not in listed[0]
    shown = ok(ws, "preview", "--source", "hermes-export", "--id", "conv:20261215_101500_a1b2")["item"]
    assert shown["text"] == CANARY + " later" and shown["observed_at"] == (NOW - timedelta(hours=1)).isoformat()
    assert ok(ws, "feedback", "--source", "hermes-export", "--id", "conv:20261215_101500_a1b2",
              "--label", "useful")["feedback"] == {"useful": 1, "not_useful": 0, "done": 0}
    sug = ok(ws, "suggest", "--about", "synthetic deck")
    assert sug["delivery"] == "none" and sug["suggestions"] == []            # conversations never become prompts

    state = (ws / "context" / "state.json").read_bytes()
    assert b"turns" not in state and b"started_at" not in state and b'"useful":1' in state
    assert ok(ws, "delete", "--source", "hermes-export", "--id", "conv:20261215_101500_a1b2") == \
        {"ok": True, "result": "deleted"}
    refused(ws, "deleted", "import-conversation", "--source", "hermes-export",
            stdin=_raw(_export(summary="re-export", ended=NOW - timedelta(minutes=5))))
    assert CANARY.encode() not in (ws / "context" / "state.json").read_bytes()
    assert ok(ws, "revoke", "--source", "linux-export") == {"ok": True, "removed": 1, "sources": ["hermes-export"]}
    refused(ws, "source_not_allowed", "import-conversation", "--source", "linux-export",
            stdin=_raw(_export(source="linux-export")))
    ok(ws, "revoke", "--source", "hermes-export")
    assert ok(ws, "status") == {"ok": True, "enabled": True, "sources": [], "items": 0, "limit": 500}
    # re-allowing after revocation starts clean: the old tombstone went with the source
    ok(ws, "allow", "--source", "hermes-export")
    assert imp(ws, _export(summary="fresh"))["result"] == "stored"
    assert sorted(p.name for p in (ws / "context").iterdir()) == [".lock", "state.json"]   # no -wal/-shm/temp
    ok(ws, "disable")
    refused(ws, "context_off", "import-conversation", "--source", "hermes-export", stdin=_raw(_export(cid="y")))


def test_expiry_drops_imported_conversation(ws):
    ok(ws, "enable")
    ok(ws, "allow", "--source", "hermes-export")
    imp(ws, _export(expires=NOW + timedelta(hours=2)))
    assert ok(ws, "status", now=NOW + timedelta(hours=3))["items"] == 0
    assert ok(ws, "purge", now=NOW + timedelta(hours=3)) == {"ok": True, "removed": 0}


def test_import_conversation_loads_no_network_db_or_subprocess(ws):
    ok(ws, "enable")
    ok(ws, "allow", "--source", "hermes-export")
    payload = ws.parent / "export.json"
    payload.write_bytes(_raw(_export(summary="rubyctl mode pilot; $(touch pwned) `id`")))
    code = ("import sys, runpy, socket\n"
            "def _no(*a, **k): raise RuntimeError('network')\n"
            "socket.socket = _no; socket.create_connection = _no\n"
            "sys.argv = ['ruby_context.py', 'import-conversation', '--source', 'hermes-export']\n"
            "try:\n runpy.run_path(%r, run_name='__main__')\n"
            "except SystemExit as e: rc = e.code\n"
            "bad = sorted(m for m in sys.modules if m.startswith('ruby.') and m not in "
            "('ruby.context_store','ruby.context_review','ruby.context_input','ruby.context_export') + %r)\n"
            "print('LOADED', rc, bad, [m for m in ('sqlite3','urllib.request','http.client','subprocess') "
            "if m in sys.modules])") % (str(CLI), NATIVE)
    with payload.open("rb") as fh:
        p = subprocess.run([sys.executable, "-I", "-B", "-c", code], stdin=fh, capture_output=True,
                           env=_env(ws, NOW), timeout=60)
    assert p.returncode == 0 and b"LOADED 0 [] []" in p.stdout, (p.stdout, p.stderr)
    assert b'"result": "stored"' in p.stdout
    assert sorted(p.name for p in ws.iterdir()) == ["context"] and not (ws / "pwned").exists()

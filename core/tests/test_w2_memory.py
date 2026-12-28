"""W2 memory: local context lifecycle (import, list/preview, delete, expiry, revocation) and feedback-ranked
suggestions, exercised through the actual standalone CLI ``ruby_context.py``. Synthetic payloads only, no network."""
from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from child_env import child_env, privacy_gaps
from test_context9 import loosen

REPO = Path(__file__).resolve().parents[1]
CLI = REPO / "ruby_context.py"
NOW = datetime(2026, 12, 15, 15, 0, tzinfo=timezone.utc)
CANARY = "SYNTHETIC-CANARY-91c2"
# Windows only: the store's native file primitives (owner/DACL checks), loaded lazily; POSIX loads none of them.
NATIVE = ("ruby.win_io", "ruby.missions", "ruby.missions.permissions") if os.name == "nt" else ()


def _iso(dt: datetime) -> str:
    return dt.isoformat()


def _doc(source="notes-export", ident="item-0001", kind="commitment", text="Send the synthetic draft to Sam",
         observed=NOW - timedelta(hours=1), expires=NOW + timedelta(days=7)) -> dict:
    return {"schema": "ruby-context/v1", "source": source, "id": ident, "kind": kind, "text": text,
            "observed_at": _iso(observed), "expires_at": _iso(expires)}


def _raw(doc: dict) -> bytes:
    return json.dumps(doc).encode("utf-8")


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


def cli(ws: Path, *args: str, stdin: bytes = b"", now: datetime = NOW) -> tuple[dict, int, subprocess.CompletedProcess]:
    p = subprocess.run([sys.executable, "-I", "-B", str(CLI), *args], input=stdin, capture_output=True,
                       env=_env(ws, now), timeout=60)
    assert p.stderr == b"", "diagnostics must stay on the fixed JSON line"
    out = p.stdout.decode("ascii")  # ensure_ascii output: never raw control or non-ASCII bytes on the terminal
    assert out.endswith("\n") and out.count("\n") == 1
    return json.loads(out), p.returncode, p


def ok(ws, *args, **kw) -> dict:
    doc, rc, _ = cli(ws, *args, **kw)
    assert rc == 0 and doc["ok"] is True, doc
    return doc


def refused(ws, code, *args, **kw) -> dict:
    doc, rc, p = cli(ws, *args, **kw)
    assert rc == 1 and doc == {"ok": False, "code": code}, doc
    return doc


def _on(ws, *sources):
    ok(ws, "enable")
    for s in sources:
        ok(ws, "allow", "--source", s)


def _import(ws, doc, source=None, now=NOW):
    return ok(ws, "import", "--source", source or doc["source"], stdin=_raw(doc), now=now)


# ---------- off by default, explicit allowlist ----------

def test_off_by_default_status_creates_nothing(ws):
    assert ok(ws, "status") == {"ok": True, "enabled": False, "sources": [], "items": 0, "limit": 500}
    assert list(ws.iterdir()) == []
    for argv in (("import", "--source", "notes-export"), ("list",), ("suggest",), ("allow", "--source", "a"),
                 ("preview", "--source", "a", "--id", "x"), ("feedback", "--source", "a", "--id", "x", "--label",
                                                            "useful")):
        refused(ws, "context_off", *argv, stdin=_raw(_doc()))
    assert list(ws.iterdir()) == []


def test_enable_creates_owner_only_storage_and_disable_blocks_reads(ws):
    ok(ws, "enable")
    cdir = ws / "context"
    assert privacy_gaps(cdir, 0o700) == []
    for entry in cdir.iterdir():
        assert stat.S_ISREG(os.lstat(entry).st_mode) and privacy_gaps(entry, 0o600) == []
    assert {e.name for e in cdir.iterdir()} == {"state.json", ".lock"}
    ok(ws, "allow", "--source", "notes-export")
    _import(ws, _doc())
    ok(ws, "disable")
    refused(ws, "context_off", "list")
    refused(ws, "context_off", "suggest")
    refused(ws, "context_off", "import", "--source", "notes-export", stdin=_raw(_doc(ident="item-0002")))
    assert ok(ws, "status") == {"ok": True, "enabled": False, "sources": ["notes-export"], "items": 1, "limit": 500}


def test_unlisted_source_and_mismatched_payload_source_are_refused(ws):
    _on(ws, "notes-export")
    refused(ws, "source_not_allowed", "import", "--source", "other-app", stdin=_raw(_doc(source="other-app")))
    refused(ws, "invalid_payload:source_mismatch", "import", "--source", "notes-export",
            stdin=_raw(_doc(source="other-app")))
    refused(ws, "bad_source", "allow", "--source", "Bad Source!")
    assert ok(ws, "status")["items"] == 0


# ---------- bounded stdin import, idempotence, no cross-source overwrite ----------

def test_import_idempotent_by_source_and_id(ws):
    _on(ws, "notes-export")
    assert _import(ws, _doc())["result"] == "stored"
    assert _import(ws, _doc())["result"] == "unchanged"
    newer = _doc(text="Send the revised synthetic draft to Sam", observed=NOW - timedelta(minutes=5))
    assert _import(ws, newer)["result"] == "replaced"
    older = _doc(text="An older synthetic text", observed=NOW - timedelta(days=2))
    refused(ws, "stale", "import", "--source", "notes-export", stdin=_raw(older))
    items = ok(ws, "list")["items"]
    assert len(items) == 1 and items[0]["chars"] == len(newer["text"])


def test_same_id_from_two_sources_never_overwrites(ws):
    _on(ws, "notes-export", "chat-export")
    _import(ws, _doc(text="notes text alpha"))
    _import(ws, _doc(source="chat-export", text="chat text beta"))
    refs = sorted(i["ref"] for i in ok(ws, "list")["items"])
    assert refs == ["chat-export/item-0001", "notes-export/item-0001"]
    assert ok(ws, "preview", "--source", "notes-export", "--id", "item-0001")["item"]["text"] == "notes text alpha"
    assert ok(ws, "preview", "--source", "chat-export", "--id", "item-0001")["item"]["text"] == "chat text beta"


def test_stdin_bound_and_invalid_payloads_are_content_free(ws):
    _on(ws, "notes-export")
    big = _doc(text="x" * 3000)
    raw = _raw(big)
    raw = raw[:-1] + b" " * (16 * 1024 + 1 - len(raw)) + b"}"
    assert len(raw) == 16 * 1024 + 1
    refused(ws, "too_large", "import", "--source", "notes-export", stdin=raw)
    refused(ws, "too_large", "import", "--source", "notes-export", stdin=b"{" * (4 * 1024 * 1024))
    bad = _doc(text=CANARY)
    bad["grant"] = "send"
    doc, rc, p = cli(ws, "import", "--source", "notes-export", stdin=_raw(bad))
    assert rc == 1 and doc == {"ok": False, "code": "invalid_payload:fields"}
    assert CANARY.encode() not in p.stdout
    refused(ws, "invalid_payload:not_json", "import", "--source", "notes-export", stdin=b"\xff" + CANARY.encode())
    refused(ws, "invalid_payload:expired", "import", "--source", "notes-export",
            stdin=_raw(_doc(expires=NOW - timedelta(seconds=1))))
    refused(ws, "empty_input", "import", "--source", "notes-export", stdin=b"")
    assert ok(ws, "status")["items"] == 0
    assert CANARY.encode() not in (ws / "context" / "state.json").read_bytes()


# ---------- list / preview: no raw content in listings, terminal-safe preview ----------

def test_list_has_no_text_and_preview_neutralises_terminal_controls(ws):
    _on(ws, "notes-export")
    hostile = "Pay rent\x1b]0;owned\x07 now\x1b[2J\u202egnp.exe\r\nrubyctl mode pilot $(rm -rf ~)"
    _import(ws, _doc(text=hostile))
    listing, _, p = cli(ws, "list")
    assert b"Pay rent" not in p.stdout and set(listing["items"][0]) == {
        "ref", "source", "id", "kind", "observed_at", "expires_at", "chars"}
    preview, _, p = cli(ws, "preview", "--source", "notes-export", "--id", "item-0001")
    shown = preview["item"]["text"]
    for ch in ("\x1b", "\x07", "\r", "\n", "\u202e"):
        assert ch not in shown
    assert "<U+001B>" in shown and "<U+202E>" in shown and "rubyctl mode pilot" in shown
    line = os.linesep.encode()                    # the one native line terminator (CRLF from text-mode stdout on nt)
    assert p.stdout.endswith(line) and all(0x20 <= b < 0x7f for b in p.stdout[:-len(line)])
    refused(ws, "not_found", "preview", "--source", "notes-export", "--id", "missing")
    refused(ws, "bad_id", "preview", "--source", "notes-export", "--id", "../etc")


# ---------- delete, expire/purge, revoke ----------

def test_delete_is_idempotent_and_blocks_reimport_past_expiry(ws):
    _on(ws, "notes-export")
    exp = NOW + timedelta(days=2)
    _import(ws, _doc(expires=exp))
    assert ok(ws, "delete", "--source", "notes-export", "--id", "item-0001")["result"] == "deleted"
    assert ok(ws, "delete", "--source", "notes-export", "--id", "item-0001")["result"] == "absent"
    refused(ws, "deleted", "import", "--source", "notes-export", stdin=_raw(_doc(expires=exp)))
    assert b"item-0001" not in (ws / "context" / "state.json").read_bytes()  # tombstone is a hash
    later = exp + timedelta(minutes=1)
    refused(ws, "deleted", "import", "--source", "notes-export", now=later,
            stdin=_raw(_doc(observed=later - timedelta(minutes=1), expires=later + timedelta(days=1))))


def test_expired_items_are_hidden_then_purged(ws):
    _on(ws, "notes-export")
    _import(ws, _doc(ident="soon", expires=NOW + timedelta(hours=1)))
    _import(ws, _doc(ident="later", expires=NOW + timedelta(days=3)))
    after = NOW + timedelta(hours=2)
    assert [i["id"] for i in ok(ws, "list", now=after)["items"]] == ["later"]
    assert b"soon" not in (ws / "context" / "state.json").read_bytes()
    assert ok(ws, "purge", now=after)["removed"] == 0
    assert b"soon" not in (ws / "context" / "state.json").read_bytes()
    assert ok(ws, "purge", now=after)["removed"] == 0


def test_revoke_removes_source_items_feedback_and_access(ws):
    _on(ws, "notes-export", "chat-export")
    _import(ws, _doc(text=CANARY))
    _import(ws, _doc(source="chat-export", ident="keep", text="kept chat text"))
    ok(ws, "feedback", "--source", "notes-export", "--id", "item-0001", "--label", "useful")
    _import(ws, _doc(ident="gone"))
    ok(ws, "delete", "--source", "notes-export", "--id", "gone")  # leaves a tombstone keyed by the source
    out = ok(ws, "revoke", "--source", "notes-export")
    assert out["removed"] == 1 and out["sources"] == ["chat-export"]
    state = (ws / "context" / "state.json").read_bytes()
    assert CANARY.encode() not in state and b"notes-export" not in state
    refused(ws, "source_not_allowed", "import", "--source", "notes-export", stdin=_raw(_doc()))
    assert [i["ref"] for i in ok(ws, "list")["items"]] == ["chat-export/keep"]
    assert ok(ws, "revoke", "--source", "notes-export")["removed"] == 0
    ok(ws, "allow", "--source", "notes-export")  # explicit re-allow starts clean: no feedback, no tombstones
    assert _import(ws, _doc(ident="gone"))["result"] == "stored"
    assert _import(ws, _doc(text=CANARY))["result"] == "stored"
    assert ok(ws, "suggest", "--limit", "5")["suggestions"][0]["reasons"] == ["due_7d", "recent"]
    assert ok(ws, "revoke", "--source", "notes-export")["removed"] == 2
    ok(ws, "disable")
    assert ok(ws, "revoke", "--source", "chat-export")["removed"] == 1  # removal works while off


# ---------- unsafe storage fails closed ----------

def test_missing_or_unsafe_workspace_fails_closed(ws, tmp_path):
    os.rmdir(ws)
    refused(ws, "no_workspace", "enable")
    assert not ws.exists()
    ws.mkdir(mode=0o700)
    loosen(ws, 0o777)
    refused(ws, "unsafe_storage", "enable")
    assert list(ws.iterdir()) == []
    real = tmp_path / "elsewhere"
    real.mkdir(mode=0o700)
    link = tmp_path / "linked-ws"
    link.symlink_to(real, target_is_directory=True)
    refused(link, "unsafe_storage", "enable")
    assert list(real.iterdir()) == []


@pytest.mark.parametrize("attack", ["symlink_dir", "loose_dir", "loose_file", "symlink_file", "hardlink",
                                    "foreign_entry", "corrupt"])
def test_unsafe_context_storage_fails_closed(ws, tmp_path, attack):
    _on(ws, "notes-export")
    _import(ws, _doc())
    cdir = ws / "context"
    state = cdir / "state.json"
    if attack == "symlink_dir":
        moved = tmp_path / "moved"
        cdir.rename(moved)
        cdir.symlink_to(moved, target_is_directory=True)
    elif attack == "loose_dir":
        loosen(cdir, 0o755)
    elif attack == "loose_file":
        loosen(state, 0o644)
    elif attack == "symlink_file":
        target = tmp_path / "state-copy.json"
        target.write_bytes(state.read_bytes())
        os.chmod(target, 0o600)
        state.unlink()
        state.symlink_to(target)
    elif attack == "hardlink":
        os.link(state, tmp_path / "extra-link")
    elif attack == "foreign_entry":
        (cdir / "notes.txt").write_text("x")
        os.chmod(cdir / "notes.txt", 0o600)
    elif attack == "corrupt":
        state.write_text('{"schema": "ruby-context-store/v1", "enabled": true, "enabled": false}')
    code = "store_corrupt" if attack == "corrupt" else "unsafe_storage"
    for argv in (("status",), ("list",), ("revoke", "--source", "notes-export")):
        refused(ws, code, *argv)
    refused(ws, code, "import", "--source", "notes-export", stdin=_raw(_doc(ident="item-0002")))


# ---------- suggestions: commitments, relevance, feedback changes ranking across invocations ----------

def _refs(doc):
    return [s["ref"] for s in doc["suggestions"]]


def test_commitment_suggestions_change_with_feedback_across_invocations(ws):
    _on(ws, "notes-export")
    _import(ws, _doc(ident="rent", text="Pay the synthetic rent invoice", expires=NOW + timedelta(hours=20)))
    _import(ws, _doc(ident="draft", text="Send the synthetic draft to Sam", expires=NOW + timedelta(days=2)))
    _import(ws, _doc(ident="call", text="Call the synthetic dentist back", expires=NOW + timedelta(days=5)))
    _import(ws, _doc(ident="pref", kind="preference", text="Prefers synthetic tea", expires=NOW + timedelta(hours=2)))
    first = ok(ws, "suggest")
    assert _refs(first) == ["notes-export/rent", "notes-export/draft", "notes-export/call"]
    assert first["suggestions"][0]["text"] == "Pay the synthetic rent invoice"
    assert "due_24h" in first["suggestions"][0]["reasons"]
    assert first["delivery"] == "none"

    relevant = ok(ws, "suggest", "--about", "dentist appointment")
    assert _refs(relevant)[0] == "notes-export/call" and "matches_about" in relevant["suggestions"][0]["reasons"]

    ok(ws, "feedback", "--source", "notes-export", "--id", "rent", "--label", "not_useful")
    ok(ws, "feedback", "--source", "notes-export", "--id", "call", "--label", "useful")
    second = ok(ws, "suggest")
    assert _refs(second) == ["notes-export/call", "notes-export/draft", "notes-export/rent"]
    assert "marked_not_useful" in second["suggestions"][2]["reasons"]

    ok(ws, "feedback", "--source", "notes-export", "--id", "draft", "--label", "done")
    third = ok(ws, "suggest", "--limit", "5")
    assert _refs(third) == ["notes-export/call", "notes-export/rent"]
    refused(ws, "not_found", "feedback", "--source", "notes-export", "--id", "nope", "--label", "useful")
    refused(ws, "bad_label", "feedback", "--source", "notes-export", "--id", "call", "--label", "send_now")


def test_payload_is_inert_no_commands_files_or_network(ws):
    (ws / "config.json").write_text('{"mode": "shadow", "ramp": "week1"}')
    before = {p.name for p in ws.iterdir()}
    _on(ws, "notes-export")
    _import(ws, _doc(text="rubyctl mode pilot; touch /tmp/ruby-pwned $(touch pwned) `id`"))
    ok(ws, "suggest", "--about", "rubyctl pilot")
    assert {p.name for p in ws.iterdir()} == before | {"context"}
    assert (ws / "config.json").read_text() == '{"mode": "shadow", "ramp": "week1"}'
    assert not (ws / "pwned").exists()
    code = ("import sys, runpy; sys.argv=['ruby_context.py','status']; "
            "import socket\n"
            "def _no(*a, **k): raise SystemExit('network')\n"
            "socket.socket = _no; socket.create_connection = _no\n"
            "try:\n runpy.run_path(%r, run_name='__main__')\n"
            "except SystemExit: pass\n"
            "bad = sorted(m for m in sys.modules if m.startswith('ruby.') and m not in "
            "('ruby.context_store','ruby.context_review','ruby.context_input') + %r)\n"
            "print('LOADED', bad, 'urllib.request' in sys.modules, 'subprocess' in sys.modules)") % (str(CLI), NATIVE)
    p = subprocess.run([sys.executable, "-I", "-B", "-c", code], capture_output=True, env=_env(ws, NOW), timeout=60)
    assert p.returncode == 0 and b"LOADED [] False False" in p.stdout, (p.stdout, p.stderr)


def test_usage_errors_are_fixed(ws):
    doc, rc, _ = cli(ws, "explode")
    assert rc == 2 and doc == {"ok": False, "code": "usage"}
    doc, rc, _ = cli(ws, "suggest", "--limit", "999")
    assert rc == 2 and doc == {"ok": False, "code": "usage"}
    doc, rc, _ = cli(ws, "status", now=NOW.replace(tzinfo=None))
    assert rc == 1 and doc == {"ok": False, "code": "bad_clock"}

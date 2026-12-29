"""W6 privacy6: keyed tombstones (audit5 F3: a deleted, guessable id was testable from ``state.json``).

Drives the real standalone CLI ``ruby_context.py`` as a subprocess (and :mod:`ruby.context_store` in-process only to
read the key's construction or build a v1 file). Synthetic payloads only: no network, no Hermes state, no real data.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from child_env import child_env, privacy_gaps
from test_context9 import loosen

REPO = Path(__file__).resolve().parents[1]
CLI = REPO / "ruby_context.py"
T0 = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
SECRET = "PRIVACY6-SYNTHETIC-PRIVATE-PHRASE"

sys.path.insert(0, str(REPO))
from ruby import context_store as cs  # noqa: E402


def _doc(ident="conv:42", text=SECRET, observed=T0, expires=T0 + timedelta(days=9), source="notes"):
    return {"schema": "ruby-context/v1", "source": source, "id": ident, "kind": "commitment", "text": text,
            "observed_at": observed.isoformat(), "expires_at": expires.isoformat()}


def _raw(doc) -> bytes:
    return json.dumps(doc).encode("utf-8")


@pytest.fixture
def ws(tmp_path):
    d = tmp_path / "workspace"
    d.mkdir(mode=0o700)
    (tmp_path / "home").mkdir()
    (tmp_path / "tmp").mkdir()
    return d


def _env(ws: Path, now) -> dict:
    root = ws.parent
    return child_env({"PATH": "/usr/bin:/bin", "HOME": str(root / "home"), "TMPDIR": str(root / "tmp"),
                      "RUBY_NO_NETWORK": "1", "PYTHONDONTWRITEBYTECODE": "1", "RUBY_DATA": str(ws),
                      "RUBY_NOW": now.isoformat()})


def _argv(*args):
    return [sys.executable, "-I", "-B", str(CLI), *args]


def cli(ws, *args, stdin=b"", now=T0):
    p = subprocess.run(_argv(*args), input=stdin, capture_output=True, env=_env(ws, now), timeout=60)
    assert p.stderr == b""
    return json.loads(p.stdout.decode("ascii")), p.returncode


def ok(ws, *args, **kw) -> dict:
    doc, rc = cli(ws, *args, **kw)
    assert rc == 0 and doc["ok"] is True, doc
    return doc


def refused(ws, code, *args, **kw) -> None:
    doc, rc = cli(ws, *args, **kw)
    assert rc == 1 and doc == {"ok": False, "code": code}, doc


def imp(ws, doc, now=T0):
    return cli(ws, "import", "--source", doc["source"], stdin=_raw(doc), now=now)[0]


def _on(ws, *sources):
    ok(ws, "enable")
    for s in sources:
        ok(ws, "allow", "--source", s)


def cdir(ws) -> Path:
    return ws / "context"


def state(ws) -> dict:
    return json.loads((cdir(ws) / "state.json").read_bytes())


def keyfile(ws) -> Path:
    return cdir(ws) / cs.KEY_NAME


def _snapshot(ws):
    return {p.name: p.read_bytes() for p in sorted(cdir(ws).iterdir())}


def _deleted_store(ws, ident="conv:42", source="notes"):
    _on(ws, source)
    assert imp(ws, _doc(ident=ident, source=source))["result"] == "stored"
    assert ok(ws, "delete", "--source", source, "--id", ident)["result"] == "deleted"


LATER = T0 + timedelta(days=30)


def _again(ident="conv:42", source="notes"):
    return _raw(_doc(ident=ident, source=source, observed=LATER, expires=LATER + timedelta(days=1)))


# ---------- the audit5 finding: a guessable id is not testable from state.json ----------

def test_deleted_guessable_id_cannot_be_tested_without_the_key(ws):
    _deleted_store(ws)
    st, raw_state = state(ws), (cdir(ws) / "state.json").read_bytes()
    tombs = st["tombstones"]["notes"]
    unkeyed = hashlib.sha256(b"notes/conv:42")
    assert unkeyed.hexdigest() not in tombs                                     # the audit5 probe
    assert unkeyed.hexdigest().encode() not in raw_state and b"conv:42" not in raw_state
    assert SECRET.encode() not in raw_state
    key = keyfile(ws).read_bytes()
    assert len(key) == cs.KEY_BYTES
    assert key.hex().encode() not in raw_state and key not in raw_state        # the key is never in state.json
    assert st["schema"] == "ruby-context-store/v2" and set(st) == cs.STATE_FIELDS and cs.KEY_FIELD not in st
    assert st["key_check"] == hmac.new(key, b"ruby-context-store/v2 key-check", hashlib.sha256).hexdigest()
    # with the key, the tombstone is exactly HMAC(key, sha256("source/id")); without it a guess matches nothing
    assert list(tombs) == [hmac.new(key, unkeyed.digest(), hashlib.sha256).hexdigest()]
    assert hmac.new(b"\0" * 32, unkeyed.digest(), hashlib.sha256).hexdigest() not in tombs
    assert privacy_gaps(keyfile(ws), 0o600) == [] and os.stat(keyfile(ws)).st_nlink == 1
    refused(ws, "deleted", "import", "--source", "notes", stdin=_again(), now=LATER)   # the deletion still holds


def test_each_store_has_its_own_key(ws, tmp_path):
    other = tmp_path / "other-ws"
    other.mkdir(mode=0o700)
    _deleted_store(ws)
    _deleted_store(other)
    assert keyfile(ws).read_bytes() != keyfile(other).read_bytes()
    assert set(state(ws)["tombstones"]["notes"]).isdisjoint(state(other)["tombstones"]["notes"])


def test_reads_on_an_absent_store_create_nothing_and_no_key_without_tombstones(ws):
    for argv in (("status",), ("list",), ("suggest",), ("preview", "--source", "notes", "--id", "x"),
                 ("delete", "--source", "notes", "--id", "x"), ("revoke", "--source", "notes"), ("purge",)):
        cli(ws, *argv)
    assert list(ws.iterdir()) == []
    assert ok(ws, "status") == {"ok": True, "enabled": False, "sources": [], "items": 0, "limit": 500}
    assert list(ws.iterdir()) == []
    _on(ws, "notes")
    imp(ws, _doc())
    assert sorted(os.listdir(cdir(ws))) == [".lock", "state.json"] and state(ws)["key_check"] is None


# ---------- fail closed after the key exists ----------

READS_AND_WRITES = (("status",), ("list",), ("delete", "--source", "notes", "--id", "x"), ("revoke", "--source", "notes"),
                    ("purge",), ("disable",))


def _all_refused(ws, code):
    for argv in READS_AND_WRITES:
        refused(ws, code, *argv)
    refused(ws, code, "import", "--source", "notes", stdin=_again(), now=LATER)


def test_missing_key_after_creation_fails_closed_and_changes_nothing(ws):
    _deleted_store(ws)
    keyfile(ws).unlink()
    before = _snapshot(ws)
    _all_refused(ws, "key_missing")
    assert _snapshot(ws) == before                                              # no new key, no rewrite


@pytest.mark.parametrize("attack", ["altered", "replaced", "truncated", "extended", "symlink", "hardlink", "loose",
                                    "check_altered", "check_dropped", "unpinned_tombstones"])
def test_tampered_key_or_pin_fails_closed(ws, tmp_path, attack):
    _deleted_store(ws)
    kf, sf = keyfile(ws), cdir(ws) / "state.json"
    key = kf.read_bytes()
    code = {"altered": "key_mismatch", "replaced": "key_mismatch", "truncated": "key_corrupt",
            "extended": "key_corrupt", "check_altered": "key_mismatch", "check_dropped": "store_corrupt",
            "unpinned_tombstones": "store_corrupt"}.get(attack, "unsafe_storage")
    if attack == "altered":
        kf.write_bytes(bytes([key[0] ^ 1]) + key[1:])
    elif attack == "replaced":
        kf.write_bytes(os.urandom(cs.KEY_BYTES))
    elif attack == "truncated":
        kf.write_bytes(key[:-1])
    elif attack == "extended":
        kf.write_bytes(key + b"\n")
    elif attack == "symlink":
        target = tmp_path / "key-copy"
        target.write_bytes(key)
        os.chmod(target, 0o600)
        kf.unlink()
        kf.symlink_to(target)
    elif attack == "hardlink":
        os.link(kf, tmp_path / "key-link")
    elif attack == "loose":
        loosen(kf, 0o644)
    else:
        st = state(ws)
        if attack == "check_altered":
            st["key_check"] = "0" * 64
        elif attack == "check_dropped":
            del st["key_check"]
        else:
            st["key_check"] = None
        sf.write_text(json.dumps(st))
        os.chmod(sf, 0o600)
    before = _snapshot(ws)
    _all_refused(ws, code)
    assert _snapshot(ws) == before


def test_a_plain_state_with_tombstones_but_no_key_refuses_instead_of_reimporting():
    st = cs.empty_state()
    st["enabled"], st["sources"] = True, ["notes"]
    cs.import_payload(st, _raw(_doc()), source="notes", now=T0)
    cs.import_payload(st, _raw(_doc(ident="b")), source="notes", now=T0)
    assert cs.delete(st, "notes", "conv:42", T0) == "deleted"
    keyless = json.loads(json.dumps({k: v for k, v in st.items() if k != cs.KEY_FIELD}))
    with pytest.raises(cs.ContextError) as err:                                 # no new key over old tombstones
        cs.delete(keyless, "notes", "b", T0)
    assert err.value.code == "key_missing" and "notes/b" in keyless["items"]   # refused before any change
    with pytest.raises(cs.ContextError) as err:
        cs.import_payload(keyless, _again(), source="notes", now=LATER)
    assert err.value.code == "key_missing"


def test_save_never_rekeys_a_store_that_already_has_a_key(ws):
    _deleted_store(ws)
    before = _snapshot(ws)
    with cs.Store(ws, write=True) as store:
        store.state[cs.KEY_FIELD] = os.urandom(cs.KEY_BYTES).hex()
        with pytest.raises(cs.ContextError) as err:
            store.save()
    assert err.value.code == "key_mismatch" and _snapshot(ws) == before


# ---------- key lifecycle, revoke, caps ----------

def test_revoke_keeps_other_sources_tombstones_and_last_revoke_drops_the_key(ws):
    _on(ws, "notes", "chat")
    for src in ("notes", "chat"):
        imp(ws, _doc(source=src))
        ok(ws, "delete", "--source", src, "--id", "conv:42")
    key = keyfile(ws).read_bytes()
    ok(ws, "revoke", "--source", "notes")
    assert keyfile(ws).read_bytes() == key and list(state(ws)["tombstones"]) == ["chat"]
    refused(ws, "deleted", "import", "--source", "chat", stdin=_again(source="chat"), now=LATER)
    ok(ws, "revoke", "--source", "chat")
    assert sorted(os.listdir(cdir(ws))) == [".lock", "state.json"] and state(ws)["key_check"] is None
    ok(ws, "allow", "--source", "notes")
    assert imp(ws, _doc(observed=LATER, expires=LATER + timedelta(days=1)), now=LATER)["result"] == "stored"
    ok(ws, "delete", "--source", "notes", "--id", "conv:42", now=LATER)
    assert keyfile(ws).read_bytes() != key                                      # a fresh key after the old one went


def test_tombstone_cap_still_fails_closed_with_keyed_tombstones(ws):
    st = cs.empty_state()
    st["enabled"] = True
    cs.allow(st, "notes")
    for i in range(cs.MAX_TOMBSTONES):
        cs.import_payload(st, _raw(_doc(ident=f"d{i}", text="synthetic")), source="notes", now=T0)
        assert cs.delete(st, "notes", f"d{i}", T0) == "deleted"
    with cs.Store(ws, create=True, write=True) as store:
        store.state = st
        store.save()
    assert len(state(ws)["tombstones"]["notes"]) == cs.MAX_TOMBSTONES
    refused(ws, "deleted", "import", "--source", "notes", stdin=_again("d7"), now=LATER)
    refused(ws, "tombstones_full", "import", "--source", "notes", stdin=_again("new"), now=LATER)


# ---------- migration from ruby-context-store/v1 (unkeyed tombstones) ----------

def _write_v1(ws, deleted, *, items=()):
    """A v1 store exactly as the 7726eed build wrote it: unkeyed sha256("source/id") tombstones, no key file."""
    cdir(ws).mkdir(mode=0o700)
    tombs = {}
    for src, ident in deleted:
        tombs.setdefault(src, {})[hashlib.sha256(f"{src}/{ident}".encode()).hexdigest()] = T0.isoformat()
    st = {"schema": "ruby-context-store/v1", "enabled": True, "sources": sorted({s for s, _ in deleted} | {"notes"}),
          "items": {}, "tombstones": tombs, "feedback": {}}
    for ident in items:
        d = _doc(ident=ident, text="kept synthetic")
        st["items"][f"notes/{ident}"] = {"kind": "commitment", "text": "kept synthetic", "observed_at": d["observed_at"],
                                         "expires_at": d["expires_at"], "imported_at": T0.isoformat(),
                                         "digest": "0" * 64}
    for name, body in (("state.json", json.dumps(st, sort_keys=True)), (".lock", "")):
        (cdir(ws) / name).write_text(body)
        os.chmod(cdir(ws) / name, 0o600)
    return {h for e in tombs.values() for h in e}


def test_v1_tombstones_are_rekeyed_by_a_read_and_every_deletion_still_holds(ws):
    legacy = _write_v1(ws, [("notes", "conv:42"), ("notes", "conv:43"), ("chat", "conv:42")], items=["keep"])
    assert ok(ws, "status") == {"ok": True, "enabled": True, "sources": ["chat", "notes"], "items": 1, "limit": 500}
    st, raw_state = state(ws), (cdir(ws) / "state.json").read_bytes()
    assert st["schema"] == "ruby-context-store/v2" and st["key_check"] is not None
    assert not any(h.encode() in raw_state for h in legacy)                    # no unkeyed digest left in the file
    key = keyfile(ws).read_bytes()
    assert {h for e in st["tombstones"].values() for h in e} == \
        {hmac.new(key, bytes.fromhex(h), hashlib.sha256).hexdigest() for h in legacy}
    for src, ident in (("notes", "conv:42"), ("notes", "conv:43"), ("chat", "conv:42")):
        refused(ws, "deleted", "import", "--source", src, stdin=_again(ident, src), now=LATER)
    assert imp(ws, _doc(ident="conv:44", observed=LATER, expires=LATER + timedelta(days=1)), now=LATER)["result"] \
        == "stored"
    assert [i["ref"] for i in ok(ws, "list", now=LATER)["items"]] == ["notes/conv:44"]   # keep expired at LATER


def test_v1_without_tombstones_is_read_without_writing(ws):
    _write_v1(ws, [], items=["keep"])
    before = _snapshot(ws)
    assert ok(ws, "status")["items"] == 1 and ok(ws, "list")["items"][0]["ref"] == "notes/keep"
    assert _snapshot(ws) == before


def test_v1_migration_on_a_refused_import_is_saved_before_the_refusal(ws):
    legacy = _write_v1(ws, [("notes", "conv:42")])
    refused(ws, "deleted", "import", "--source", "notes", stdin=_again(), now=LATER)
    raw_state = (cdir(ws) / "state.json").read_bytes()
    assert keyfile(ws).exists() and not any(h.encode() in raw_state for h in legacy)


def test_interrupted_first_save_leaves_an_adoptable_key(ws):
    legacy = _write_v1(ws, [("notes", "conv:42")])
    planted = os.urandom(cs.KEY_BYTES)                    # the key file of a save that stopped before state.json
    keyfile(ws).write_bytes(planted)
    os.chmod(keyfile(ws), 0o600)
    ok(ws, "status")
    assert keyfile(ws).read_bytes() == planted
    assert set(state(ws)["tombstones"]["notes"]) == \
        {hmac.new(planted, bytes.fromhex(h), hashlib.sha256).hexdigest() for h in legacy}
    refused(ws, "deleted", "import", "--source", "notes", stdin=_again(), now=LATER)


def test_v1_at_the_tombstone_cap_migrates_and_stays_full(ws):
    _write_v1(ws, [("notes", f"d{i}") for i in range(cs.MAX_TOMBSTONES)])
    ok(ws, "status")
    assert len(state(ws)["tombstones"]["notes"]) == cs.MAX_TOMBSTONES
    refused(ws, "deleted", "import", "--source", "notes", stdin=_again(f"d{cs.MAX_TOMBSTONES - 1}"), now=LATER)
    refused(ws, "tombstones_full", "import", "--source", "notes", stdin=_again("new"), now=LATER)


# ---------- concurrency ----------

def test_concurrent_first_deletes_share_one_key_and_lose_nothing(ws):
    n = 8
    _on(ws, "notes")
    for i in range(n):
        imp(ws, _doc(ident=f"c{i}"))
    procs = [subprocess.Popen(_argv("delete", "--source", "notes", "--id", f"c{i}"), stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, env=_env(ws, T0)) for i in range(n)]
    outs = [p.communicate(timeout=60) for p in procs]
    assert all(err == b"" for _, err in outs)
    assert [json.loads(out) for out, _ in outs] == [{"ok": True, "result": "deleted"}] * n
    assert sorted(os.listdir(cdir(ws))) == sorted([cs.KEY_NAME, ".lock", "state.json"])
    key = keyfile(ws).read_bytes()
    assert set(state(ws)["tombstones"]["notes"]) == \
        {hmac.new(key, hashlib.sha256(f"notes/c{i}".encode()).digest(), hashlib.sha256).hexdigest() for i in range(n)}
    for i in range(n):
        refused(ws, "deleted", "import", "--source", "notes", stdin=_again(f"c{i}"), now=LATER)


def test_concurrent_migrating_reads_and_imports_converge(ws):
    _write_v1(ws, [("notes", f"d{i}") for i in range(6)])
    argvs = [("status",)] * 4 + [("import", "--source", "notes")] * 4
    procs = [subprocess.Popen(_argv(*a), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              env=_env(ws, LATER)) for a in argvs]
    outs = [p.communicate(input=_again(f"d{i % 6}") if a[0] == "import" else b"", timeout=60)
            for i, (p, a) in enumerate(zip(procs, argvs))]
    docs = [json.loads(out) for out, err in outs if err == b""]
    assert len(docs) == len(argvs)
    assert [d["ok"] for d in docs[:4]] == [True] * 4
    assert docs[4:] == [{"ok": False, "code": "deleted"}] * 4
    assert sorted(os.listdir(cdir(ws))) == sorted([cs.KEY_NAME, ".lock", "state.json"])
    assert len(state(ws)["tombstones"]["notes"]) == 6
    for i in range(6):
        refused(ws, "deleted", "import", "--source", "notes", stdin=_again(f"d{i}"), now=LATER)

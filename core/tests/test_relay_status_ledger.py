"""`relay status` says `invalid`, not `active`, when Ruby would refuse to open its relay ledger.

`relay take` answers ``{"handoffs": []}`` (the "nothing to send" answer) when the ledger ``host-relay.sqlite3`` is not
one Ruby opens: a link, not a regular file, or (POSIX) readable by others, for example after a copy or restore widened
it. The guide tells a host to read `relay status` to learn why an answer is empty, but status read only the state file
and kept saying ``active`` while every handoff stayed pending (review2-rest N1/P1). Status now applies the same checks
the ledger open does, without creating or changing anything.

Synthetic and offline: the real store, sender gates and ledger; the CLI runs in a child with an explicit synthetic HOME.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import timedelta

import pytest

from conftest import REPO
from ruby import host_relay as hr, native_offers as no, paths, store
from ruby.missions import permissions
from test_host_relay import T0, _offline, handoff, row, w  # noqa: F401

posix_only = pytest.mark.skipif(os.name != "posix", reason="POSIX mode bits")


def tree(d):
    """Every entry under the data dir with its bytes and mode: status must change none of it."""
    out = {}
    for p in sorted(d.rglob("*")):
        st = p.lstat()
        out[str(p.relative_to(d))] = (st.st_mode, p.read_bytes() if p.is_file() and not p.is_symlink() else None)
    return out


@posix_only
def test_probe_P1_a_widened_ledger_reads_invalid_while_take_is_empty_and_the_handoff_stays_pending(w):
    """review2-rest probes/test_r2_rest_probe.py::test_probe_P1, with the promised answer."""
    oid, _ = handoff(w)
    os.chmod(w.data / hr.LEDGER_FILE, 0o644)
    before = tree(w.data)
    st = hr.status(w.data)
    assert tree(w.data) == before                       # status writes nothing
    got = hr.take(w.conn, data=w.data, generation=1, now=T0 + timedelta(minutes=1))
    assert got == [] and row(w, oid)["error"] == no.PENDING
    assert st == {"state": "invalid", "host": "", "platform": "", "generation": 0}


def test_a_ledger_that_is_a_link_or_a_directory_reads_invalid(w):
    p = w.data / hr.LEDGER_FILE
    real = w.data / "elsewhere.sqlite3"
    os.replace(p, real)
    os.symlink(real, p)
    assert hr.status(w.data)["state"] == "invalid"
    with pytest.raises(hr.RelayError, match="unsafe_storage"):
        hr._ledger(w.data)                             # the open refuses the same file
    os.unlink(p)
    p.mkdir()
    assert hr.status(w.data)["state"] == "invalid"
    p.rmdir()
    os.replace(real, p)
    assert hr.status(w.data)["state"] == "active"


@posix_only
def test_restoring_the_ledger_mode_reads_active_again_and_take_hands_off(w):
    oid, _ = handoff(w)
    os.chmod(w.data / hr.LEDGER_FILE, 0o640)
    assert hr.status(w.data)["state"] == "invalid"
    os.chmod(w.data / hr.LEDGER_FILE, 0o600)
    assert hr.status(w.data) == {"state": "active", "host": "parent", "platform": "discord", "generation": 1}
    got = hr.take(w.conn, data=w.data, generation=1, now=T0 + timedelta(minutes=1))
    assert [x["ref"] for x in got] == [f"delivery:{row(w, oid)['id']}"]


@posix_only
def test_a_disabled_relay_with_a_widened_ledger_reads_invalid(w):
    hr.disable(w.data, now=T0, conn=w.conn)
    assert hr.status(w.data)["state"] == "disabled"
    os.chmod(w.data / hr.LEDGER_FILE, 0o604)
    assert hr.status(w.data)["state"] == "invalid"


def test_no_ledger_yet_is_not_invalid_and_status_does_not_create_one(w):
    """A missing ledger is one `take` creates (owner-only) on its first use; status neither refuses it nor makes it."""
    (w.data / hr.LEDGER_FILE).unlink()
    before = tree(w.data)
    assert hr.status(w.data)["state"] == "active"
    assert tree(w.data) == before and not (w.data / hr.LEDGER_FILE).exists()


def test_relay_off_stays_off_whatever_the_ledger_is(w):
    hr.disconnect(w.data, now=T0, conn=w.conn)
    if os.name == "posix":
        os.chmod(w.data / hr.LEDGER_FILE, 0o644)
    assert hr.status(w.data) == {"state": "off", "host": "", "platform": "", "generation": 0}


# ---------- the CLI the host reads ----------

def rubyctl(home, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("RUBY_", "HERMES_", "HOME"))}
    env["HOME"] = str(home.parent / "synthetic-home")
    env["RUBY_NOW"] = (T0 + timedelta(minutes=1)).isoformat()
    p = subprocess.run([sys.executable, str(REPO / "rubyctl.py"), "relay", *args, "--hermes-home", str(home)],
                       capture_output=True, env=env, timeout=60)
    return p.returncode, p.stdout.decode(), p.stderr.decode()


@posix_only
def test_rubyctl_relay_status_says_invalid_when_take_cannot_open_the_ledger(tmp_path, monkeypatch):
    home = tmp_path / "hermes"
    (tmp_path / "synthetic-home").mkdir()
    data = home / "profiles" / "ruby" / "workspace"
    data.parent.mkdir(parents=True)
    assert permissions.make_private_dir(data)
    monkeypatch.setenv("RUBY_DATA", str(data))
    paths.set_mode(data, "pilot", by="t", now=T0 - timedelta(days=3))
    store.open_store(data).close()
    code = hr.enable(data, host="parent", platform="telegram", target_sha256="d" * 64, now=T0)["confirm_relay"]
    hr.enable(data, host="parent", platform="telegram", target_sha256="d" * 64, now=T0, confirm=code)
    rc, out, _ = rubyctl(home, "status")
    assert rc == 0 and json.loads(out)["state"] == "active"
    os.chmod(data / hr.LEDGER_FILE, 0o644)
    rc, out, _ = rubyctl(home, "take", "--generation", "1")
    assert (rc, json.loads(out)) == (0, {"handoffs": []})
    rc, out, _ = rubyctl(home, "status")
    assert rc == 0 and json.loads(out) == {"state": "invalid", "host": "", "platform": "", "generation": 0}
    assert "d" * 64 not in out


def test_the_relay_guide_names_an_unopenable_ledger_among_the_empty_answers():
    text = " ".join((REPO.parent / "docs" / "HOST-RELAY.md").read_text(encoding="utf-8").split())
    assert "or Ruby cannot open its relay ledger" in text
    assert "`rubyctl relay status` tells which" in text

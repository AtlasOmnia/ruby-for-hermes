"""Issue #31: an old or wrong relay generation is a refusal, never the same answer as "nothing to send".

Synthetic and offline: the ``w`` world of ``test_host_relay`` (real store, real sender gates, real ledger) and the real
``rubyctl relay`` CLI in a child process with an explicit synthetic HOME.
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
from test_host_relay import DIGEST, T0, _offline, budget, enable, handoff, row, w  # noqa: F401


def snapshot(w):
    deliveries = [tuple(r) for r in w.conn.execute("SELECT id, status, error FROM deliveries ORDER BY id")]
    offers = [tuple(r) for r in w.conn.execute("SELECT id, state FROM offers ORDER BY id")]
    lconn = hr._ledger(w.data)
    try:
        taken = [tuple(r) for r in lconn.execute("SELECT delivery_id, taken_at FROM taken ORDER BY delivery_id")]
    finally:
        lconn.close()
    return deliveries, offers, taken, budget(w)


def refused(w, generation, at):
    before = snapshot(w)
    with pytest.raises(hr.RelayError) as err:
        hr.take(w.conn, data=w.data, generation=generation, now=at, limit=hr.MAX_TAKE)
    assert err.value.args == ("generation_mismatch",)
    assert not w.conn.in_transaction            # rolled back: the store is free for the next caller
    assert snapshot(w) == before                # nothing taken, lapsed or swept on a refusal


def test_an_old_generation_after_a_re_point_is_refused_and_takes_nothing(w):
    enable(w.data, host="parent", platform="discord", target_sha256="b" * 64, now=T0)
    oid, _ = handoff(w)
    at = T0 + timedelta(minutes=1)
    refused(w, 1, at)
    assert row(w, oid)["error"] == no.PENDING
    [item] = hr.take(w.conn, data=w.data, generation=2, now=at)
    assert item["generation"] == 2 and row(w, oid)["error"] == no.TAKEN


def test_an_old_generation_after_the_relay_was_set_up_again_is_refused(w):
    hr.disconnect(w.data, now=T0 - timedelta(hours=1), conn=w.conn)
    assert enable(w.data, host="parent", platform="discord", target_sha256=DIGEST, now=T0)["generation"] == 2
    oid, _ = handoff(w)
    refused(w, 1, T0 + timedelta(minutes=1))
    assert row(w, oid)["error"] == no.PENDING


@pytest.mark.parametrize("generation", [1, 3, 10**9 - 1])
def test_any_generation_but_the_current_one_is_refused_even_with_nothing_to_send(w, generation):
    enable(w.data, host="parent", platform="discord", target_sha256="b" * 64, now=T0)
    refused(w, generation, T0 + timedelta(minutes=1))


def test_nothing_to_send_is_still_an_empty_list_with_success(w):
    assert hr.take(w.conn, data=w.data, generation=1, now=T0 + timedelta(minutes=1)) == []
    oid, _ = handoff(w)
    hr.take(w.conn, data=w.data, generation=1, now=T0 + timedelta(minutes=2))
    assert hr.take(w.conn, data=w.data, generation=1, now=T0 + timedelta(minutes=3)) == []
    assert row(w, oid)["error"] == no.TAKEN


def test_a_disabled_relay_refuses_an_old_generation_and_hands_off_nothing_on_the_current_one(w):
    enable(w.data, host="parent", platform="discord", target_sha256="b" * 64, now=T0)
    hr.disable(w.data, now=T0 + timedelta(minutes=1), conn=w.conn)
    refused(w, 1, T0 + timedelta(minutes=2))
    assert hr.take(w.conn, data=w.data, generation=2, now=T0 + timedelta(minutes=2)) == []


def test_a_state_file_older_than_the_ledger_is_refused(w):
    oid, _ = handoff(w)
    old = (w.data / hr.STATE_FILE).read_bytes()
    enable(w.data, host="parent", platform="discord", target_sha256="b" * 64, now=T0 + timedelta(minutes=1))
    (w.data / hr.STATE_FILE).write_bytes(old)      # an older copy of the state put back (ledger says 2)
    os.chmod(w.data / hr.STATE_FILE, 0o600)
    refused(w, 1, T0 + timedelta(minutes=2))


def test_malformed_generations_and_an_unset_relay_keep_their_empty_answer(w):
    for wrong in (True, "2", None, 2.0):
        assert hr.take(w.conn, data=w.data, generation=wrong, now=T0) == []
    hr.disconnect(w.data, now=T0, conn=w.conn)
    assert hr.take(w.conn, data=w.data, generation=1, now=T0) == []


# ---------- rubyctl relay take: the JSON the host reads and the exit status ----------

def rubyctl(home, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("RUBY_", "HERMES_", "HOME"))}
    env["HOME"] = str(home.parent / "synthetic-home")
    p = subprocess.run([sys.executable, str(REPO / "rubyctl.py"), "relay", *args, "--hermes-home", str(home)],
                       capture_output=True, env=env, timeout=60)
    return p.returncode, p.stdout.decode()


def test_rubyctl_take_reports_generation_mismatch_with_exit_1(tmp_path, monkeypatch):
    home = tmp_path / "hermes"
    (tmp_path / "synthetic-home").mkdir()
    data = home / "profiles" / "ruby" / "workspace"
    data.parent.mkdir(parents=True)
    assert permissions.make_private_dir(data)
    monkeypatch.setenv("RUBY_DATA", str(data))
    paths.set_mode(data, "pilot", by="t", now=T0 - timedelta(days=3))
    store.open_store(data).close()
    for target in (DIGEST, "b" * 64):
        code = hr.enable(data, host="parent", platform="discord", target_sha256=target, now=T0)["confirm_relay"]
        hr.enable(data, host="parent", platform="discord", target_sha256=target, now=T0, confirm=code)
    rc, out = rubyctl(home, "take", "--generation", "2")
    assert (rc, json.loads(out)) == (0, {"handoffs": []})
    rc, out = rubyctl(home, "take", "--generation", "1", "--limit", "8")
    assert (rc, json.loads(out)) == (1, {"error": "generation_mismatch"})
    for secret in (DIGEST, "b" * 64, str(data), "parent"):
        assert secret not in out

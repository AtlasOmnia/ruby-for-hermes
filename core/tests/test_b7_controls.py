"""Disposable, fixed synthetic workspace; run the actual CLI, inspect the ledger independently."""
from contextlib import closing
import json
import os
import subprocess
import sys

import pytest

from conftest import REPO
from ruby import responsibilities as ledger, store, watch_controls as ctl, watch_health


@pytest.fixture
def ws(tmp_path):
    data = tmp_path.resolve() / "profiles" / "ruby" / "workspace"
    data.mkdir(parents=True, mode=0o700)
    (data / "collectors.json").write_text(json.dumps({"schema": "ruby-collectors/v1", "firewall": {
        "strict": True, "environment": "synthetic", "sources": {}}}))
    return data


def cli(data, *args, ok=True):
    env = dict(os.environ, HERMES_HOME=str(data.parent), HOME=str(data.parents[2]))
    p = subprocess.run([sys.executable, "-B", str(REPO / "rubyctl.py"), "practice", *args],
                       capture_output=True, text=True, timeout=15, env=env)
    assert p.returncode == (0 if ok else 2), (p.stdout, p.stderr)
    return json.loads(p.stdout) if p.stdout else None


def test_cli(ws):
    assert cli(ws, "inspect")["state"] == "off"
    assert not ctl.enabled(ws) and not (ws / "ruby.db").exists()
    grant = cli(ws, "opt-in")["grant"]
    assert ctl.enabled(ws, grant)
    with closing(store.open_store(ws)) as db:
        for n, shadow in [(1, True), (2, True), (3, True), (1, False)]:
            k = ledger.Key("a" * 64, str(n) * 64, shadow)
            assert ledger.observe(db, ledger.Signal(k, 1, "b" * 64, 10, 20, 30+n), now=10)
        view = cli(ws, "inspect")
        assert len(view["watches"]) == 3 and "a" * 64 not in str(view)
        assert view["watches"][0]["evidence"] == "b" * 64
        paused = cli(ws, "pause")
        assert paused["state"] == "paused" and not ctl.enabled(ws)
        cli(ws, "correct", view["watches"][0]["token"], ok=False)
        first, second, third = paused["watches"]
        cli(ws, "correct", first["token"])
        cli(ws, "forget", second["token"])
        assert cli(ws, "inspect")["watches"] == [third]
        assert cli(ws, "opt-in")["state"] == "on" and not ctl.enabled(ws, grant)
        assert cli(ws, "revoke")["state"] == "revoked" and not ctl.enabled(ws)
        assert watch_health.revoked(db, "a" * 64)
        assert [tuple(row) for row in db.execute("SELECT status,evidence FROM responsibilities ORDER BY shadow,item")] == [
            ("watching", "b" * 64), ("dismissed", None), ("forgotten", None), ("forgotten", None)]


def test_stale_revision_and_bad_consent(ws):
    ctl.command(ws, "opt-in")
    with closing(store.open_store(ws)) as db:
        key = ledger.Key("e" * 64, "f" * 64, True)
        assert ledger.observe(db, ledger.Signal(key, 1, "d" * 64, 10, 12, 15), now=10)
        token = ctl.command(ws)["watches"][0]["token"]
        assert ledger.observe(db, ledger.Signal(key, 2, "c" * 64, 11, 12, 15), now=11)
        for op in ("forget", "correct"):
            assert "error" in ctl.command(ws, op, token=token)
        assert ctl.command(ws)["watches"][0]["evidence"] == "c" * 64
        db.execute("UPDATE practice_consent SET state='unexpected'")
        assert not ctl.enabled(ws) and "error" in ctl.command(ws, "opt-in")


@pytest.mark.parametrize("change", ["production", "bad-strict", "missing", "pilot", "links", "extra"])
def test_refuse(ws, change):
    policy = ws / "collectors.json"
    if change == "missing":
        policy.unlink()
    elif change == "pilot":
        (ws / "config.json").write_text('{"mode":"pilot"}')
    elif change == "links":
        (ws / "ruby.db").symlink_to(ws / "other")
    else:
        doc = json.loads(policy.read_text())
        if change == "production":
            doc["firewall"]["environment"] = "production"
        elif change == "extra":
            doc["mail"] = {"enabled": True}
        else:
            doc["firewall"]["strict"] = 1
        policy.write_text(json.dumps(doc))
    assert not ctl.enabled(ws)
    assert cli(ws, "opt-in", ok=False) == {"error": "practice_unavailable"}
    assert not (ws / "ruby.db").exists()


def test_no_free_text_or_path(ws):
    cli(ws, "opt-in", "--data-dir", str(ws), ok=False)
    cli(ws, "correct", "wrong date", ok=False)
    assert not (ws / "ruby.db").exists()

def test_cli_controls_actual_tick(ws, monkeypatch):
    from test_b7_detect import feed, ITEM, NOW
    from ruby import tick
    from datetime import timedelta
    monkeypatch.setenv("RUBY_DATA", str(ws))
    calls = []
    source = feed()
    def read():
        calls.append(1)
        return (ITEM,)
    source.read = read
    grant = cli(ws, "opt-in")["grant"]
    source.grant = grant
    tick.run(now=NOW, practice_feed=source)
    assert source.result.admitted == 1
    assert len(cli(ws, "inspect")["watches"]) == 1
    cli(ws, "pause")
    tick.run(now=NOW + timedelta(minutes=30), practice_feed=source)
    assert source.result is None and calls == [1]
    resumed = cli(ws, "opt-in")["grant"]
    tick.run(now=NOW + timedelta(minutes=60), practice_feed=source)
    assert source.result is None and calls == [1]
    source.grant = resumed
    tick.run(now=NOW + timedelta(minutes=90), practice_feed=source)
    assert source.result.due == 1
    cli(ws, "revoke")
    tick.run(now=NOW + timedelta(minutes=120), practice_feed=source)
    assert source.result is None and calls == [1, 1]

@pytest.mark.parametrize("withdraw", ["pause", "revoke"])
def test_consent_callback_cannot_race_read(ws, monkeypatch, withdraw):
    from test_b7_detect import feed, NOW
    from ruby import tick
    monkeypatch.setenv("RUBY_DATA", str(ws))
    source = feed()
    source.grant = ctl.command(ws, "opt-in")["grant"]
    calls = []
    def withdraw_permission():
        if withdraw == "pause":
            assert ctl.command(ws, "pause")["state"] == "paused"
        else:
            with closing(store.open_store(ws)) as db, db:
                db.execute("BEGIN IMMEDIATE")
                watch_health.record(db, source._scope(), now=int(NOW.timestamp()), status="revoked", verified_at=None)
        return True
    source.consent = withdraw_permission
    source.read = lambda: calls.append(1)
    tick.run(now=NOW, practice_feed=source)
    assert calls == [] and source.result is None
    if withdraw == "pause":
        assert ctl.command(ws)["state"] == "paused"
    else:
        with closing(store.open_store(ws)) as db:
            assert watch_health.revoked(db, source._scope())


def test_large_watch_list_does_not_prevent_pause(ws):
    ctl.command(ws, "opt-in")
    with closing(store.open_store(ws)) as db:
        for n in range(129):
            key = ledger.Key("a"*64, f"{n:064x}", True)
            assert ledger.observe(db, ledger.Signal(key, 1, "b"*64, 10, 20, 30+n), now=10)
    paused = ctl.command(ws, "pause")
    assert paused["state"] == "paused" and not ctl.enabled(ws)
    assert len(ctl.command(ws)["watches"]) == 128
    assert ctl.command(ws, "revoke")["state"] == "revoked"

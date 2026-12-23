"""`rubyctl relay take --limit N` outside 1..8 is a refusal, never the same answer as "nothing to send".

Before this fix the CLI passed any integer to ``host_relay.take``, which answers ``[]`` for a limit it does not accept:
``{"handoffs": []}`` with exit 0, the "nothing to send" answer, while the pending handoff stayed pending forever (review
'rest' F7). The guide also said an empty answer only means "nothing to send (also while disabled)"; it now says that the
relay being off or its state being unreadable gives the same answer, and that ``relay status`` tells which.

Synthetic and offline: the real store, sender gates and ledger, and the real ``rubyctl relay`` CLI in a child process
with an explicit synthetic HOME.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import timedelta
from types import SimpleNamespace

import pytest

from conftest import REPO
from ruby import host_relay as hr, native_offers as no, paths, sender, store
from ruby.missions import permissions
from send_helpers import Boom
from test_host_relay import T0, _offline, handoff, row  # noqa: F401

DOCS = REPO.parent / "docs"


def rubyctl(home, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("RUBY_", "HERMES_", "HOME"))}
    env["HOME"] = str(home.parent / "synthetic-home")
    env["RUBY_NOW"] = (T0 + timedelta(minutes=1)).isoformat()
    p = subprocess.run([sys.executable, str(REPO / "rubyctl.py"), "relay", *args, "--hermes-home", str(home)],
                       capture_output=True, env=env, timeout=60)
    return p.returncode, p.stdout.decode(), p.stderr.decode()


@pytest.fixture
def cli(tmp_path, monkeypatch):
    home = tmp_path / "hermes"
    (tmp_path / "synthetic-home").mkdir()
    data = home / "profiles" / "ruby" / "workspace"
    data.parent.mkdir(parents=True)
    assert permissions.make_private_dir(data)
    monkeypatch.setenv("RUBY_DATA", str(data))
    monkeypatch.setattr(sender, "load_credentials", lambda *a, **k: pytest.fail("credentials read"))
    paths.set_mode(data, "pilot", by="t", now=T0 - timedelta(days=3))
    conn = store.open_store(data)
    code = hr.enable(data, host="parent", platform="telegram", target_sha256="d" * 64, now=T0)["confirm_relay"]
    hr.enable(data, host="parent", platform="telegram", target_sha256="d" * 64, now=T0, confirm=code)
    w = SimpleNamespace(data=data, conn=conn, t=Boom(), home=home)
    yield w
    conn.close()


@pytest.mark.parametrize("limit", ["0", "9", "-1", "100"])
def test_a_limit_outside_1_to_8_is_refused_with_exit_1_and_takes_nothing(cli, limit):
    oid, _ = handoff(cli)
    assert row(cli, oid)["error"] == no.PENDING
    rc, out, err = rubyctl(cli.home, "take", "--generation", "1", "--limit", limit)
    assert (rc, out.count("\n"), json.loads(out)) == (1, 1, {"error": "invalid_limit"})
    assert row(cli, oid)["error"] == no.PENDING            # still waiting for a valid take
    for s in ("d" * 64, str(cli.data), "parent", "telegram"):
        assert s not in out and s not in err


@pytest.mark.parametrize("limit", ["1", "8"])
def test_a_limit_inside_1_to_8_still_hands_off(cli, limit):
    oid, _ = handoff(cli)
    rc, out, _ = rubyctl(cli.home, "take", "--generation", "1", "--limit", limit)
    assert rc == 0
    [item] = json.loads(out)["handoffs"]
    assert item["generation"] == 1 and row(cli, oid)["error"] == no.TAKEN
    rc, out, _ = rubyctl(cli.home, "take", "--generation", "1", "--limit", limit)
    assert (rc, json.loads(out)) == (0, {"handoffs": []})  # nothing to send: still an empty list with success


def test_the_default_limit_is_still_one(cli):
    first, _ = handoff(cli)
    second, _ = handoff(cli, text="Your synthetic parcel pickup closes at five.", now=T0 + timedelta(seconds=1))
    rc, out, _ = rubyctl(cli.home, "take", "--generation", "1")
    assert rc == 0 and len(json.loads(out)["handoffs"]) == 1
    assert sorted((row(cli, first)["error"], row(cli, second)["error"])) == sorted((no.TAKEN, no.PENDING))


def test_the_relay_guide_names_the_limit_refusal_and_what_an_empty_answer_can_mean():
    guide = (DOCS / "HOST-RELAY.md").read_text(encoding="utf-8")
    step = guide.split("3. **Take pending handoffs and deliver them.**", 1)[1].split("4. **Report the outcome once.**")[0]
    flat = " ".join(step.split())
    assert '`{"error": "invalid_limit"}`' in flat
    assert "the relay is off or disabled, or its state cannot be read" in flat
    assert "`rubyctl relay status` tells which" in flat

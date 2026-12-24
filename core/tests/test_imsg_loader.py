"""End-to-end through the REAL Hermes plugin loader in a disposable synthetic home: the ``ruby_imsg`` platform plugin
(sibling repo) and ``ruby_feedback`` are discovered by ``hermes_cli.plugins``, the ``imsg`` adapter is created by
``gateway.platform_registry`` and connected to a fake ``imsg rpc`` child, the fake emits an exact reply to Ruby's
registered GUID, the adapter classifies it and the real ``pre_gateway_dispatch`` hook dispatcher runs Ruby's hook,
which issues exactly one grant. Bound: the full GatewayRunner admission path (auth, sessions) is not started here.
Nothing touches a real Hermes home, Messages or chat.db."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from imsg_helpers import CHAT_GUID, HANDLE, ROWID, FakeImsg, write_binding
from send_helpers import write_env

REPO = Path(__file__).resolve().parents[1]
AGENT = Path(os.environ.get("HERMES_AGENT_DIR", Path.home() / ".hermes" / "hermes-agent"))
PY = AGENT / "venv" / "bin" / "python"
PLUGIN = Path(os.environ.get("RUBY_IMSG_PLUGIN_DIR", REPO / "plugins" / "ruby_imsg"))

pytestmark = pytest.mark.skipif(not (PY.exists() and (AGENT / "hermes_cli" / "plugins.py").exists()
                                     and (PLUGIN / "plugin.yaml").exists()),
                                reason="real Hermes source or ruby_imsg plugin not present")

DRIVER = r'''
import asyncio, json, os, sys
sys.path.insert(0, os.environ["AGENT"])
from hermes_cli.plugins import discover_plugins, ainvoke_hook
discover_plugins(force=True)
from gateway.platform_registry import platform_registry
from gateway.config import PlatformConfig
out = {"registered": platform_registry.get("imsg") is not None}
adapter = platform_registry.create_adapter("imsg", PlatformConfig(enabled=True, extra={}))
out["adapter"] = type(adapter).__name__ if adapter is not None else None
results, events = [], []
async def handler(event):
    events.append({"platform": event.source.platform.value, "reply_to": event.reply_to_message_id,
                   "message_id": event.message_id})
    res = await ainvoke_hook("pre_gateway_dispatch", event=event, gateway=None, session_store=None)
    results.append([r for r in res if r is not None])
async def main():
    adapter.handle_message = handler
    ok = await adapter.connect()
    out["connected"] = ok
    await asyncio.sleep(float(os.environ.get("WAIT", "3")))
    out["counters"] = dict(adapter.counters)
    await adapter.disconnect()
asyncio.run(main())
out["events"], out["results"] = events, results
print("RESULT " + json.dumps(out))
'''


def test_real_loader_registered_route_reaches_rubys_hook_and_grants_once(tmp_path, monkeypatch):
    from ruby import acting, paths, sender, store
    from ruby.hands import queue as hq
    from ruby import controls
    from ruby.validate import Verdict
    # F5 (review): the in-process send runs at the real clock, and the send floor is closed 23:00-08:00. Open the
    # floor here so this end-to-end test does not depend on the hour it runs at (the floor has its own suites).
    monkeypatch.setattr(controls, "floor_open", lambda eff, now: True)
    root = tmp_path / "hermes"
    home = root / "profiles" / "ruby"
    data = home / "workspace"
    data.mkdir(parents=True)
    for name, src in (("ruby_feedback", REPO / "plugins" / "ruby_feedback"), ("ruby_imsg", PLUGIN)):
        shutil.copytree(src, home / "plugins" / name, ignore=shutil.ignore_patterns("__pycache__"))
    (home / "config.yaml").write_text("plugins:\n  enabled:\n  - ruby_feedback\n  - ruby_imsg\n")
    write_env(home)
    with (home / ".env").open("a") as fh:
        fh.write(f"IMSG_ALLOWED_USERS={HANDLE}\n")
    fake = FakeImsg(tmp_path / "imsgfake", monkeypatch)
    write_binding(home, fake)
    qroot = tmp_path / "hands" / "workspace" / "queue"
    hq.ensure(qroot)
    now = datetime.now(timezone.utc)
    monkeypatch.setenv("RUBY_DATA", str(data))
    paths.set_mode(data, "pilot", by="t", now=now - timedelta(days=1))
    conn = store.open_store(data)
    oid = store.create_offer(conn, tag=store.next_offer_tag(conn), lane="personal", item_ref="todoist:101",
                             text="A task offer", now=now, band="weekday", expires_at=now + timedelta(hours=8))
    fake.set({"send": {"ok": "G-ASK-LOADER"}})
    from send_helpers import Boom
    assert sender.deliver_offer(conn, oid, data=data, now=now, transport=Boom(),
                                revalidate=lambda x: Verdict(True)) == "confirmed"
    acting.create_proposal(conn, kind="judge", action_type="todoist.reschedule", level="ask",
                           plan=[{"id": "101", "seen": "0123456789abcdef", "due_date": (now + timedelta(days=1)).date().isoformat()}],
                           origin_lane="personal", offer_id=oid, now=now, reason_ref="todoist:101",
                           evidence_sources=["todoist"])
    conn.close()
    created = (datetime.now(timezone.utc) + timedelta(seconds=2)).isoformat().replace("+00:00", "Z")

    def m(guid, rowid, **kw):
        doc = {"id": rowid, "chat_id": ROWID, "chat_guid": CHAT_GUID, "chat_identifier": HANDLE, "is_group": False,
               "participants": [HANDLE], "guid": guid, "sender": HANDLE, "is_from_me": False, "text": "go",
               "created_at": created, "attachments": [], "reactions": []}
        doc.update(kw)
        return doc
    fake.set({"send": {"ok": "G-CONFIRM"}, "watch_delay": 1.0, "watch": [
        m("A1B2C3D4-1001", 201, reply_to_guid="G-ASK-LOADER"),                 # exact owned reply -> Ruby
        m("A1B2C3D4-1001", 201, reply_to_guid="G-ASK-LOADER"),                 # replay -> dropped
        m("A1B2C3D4-1002", 202, reply_to_guid="G-UNKNOWN"),                    # unknown origin -> dropped
        m("A1B2C3D4-1003", 203),                                               # plain, not plain owner -> dropped
        m("A1B2C3D4-1004", 204, sender="other@example.invalid", reply_to_guid="G-ASK-LOADER"),
        m("A1B2C3D4-1005", 205, is_from_me=True, sender=""),                   # our own row -> never input
    ]})
    env = {k: v for k, v in os.environ.items() if k not in {"PYTHONPATH", "RUBY_NOW"}}
    env.update(HERMES_HOME=str(home), AGENT=str(AGENT), RUBY_PACKAGE_DIR=str(REPO / "ruby"),
               RUBY_HANDS_QUEUE=str(qroot), RUBY_DATA=str(data), WAIT="4")
    r = subprocess.run([str(PY), "-c", DRIVER], capture_output=True, text=True, timeout=180, env=env,
                       cwd=str(tmp_path), stdin=subprocess.DEVNULL)
    line = next((x for x in r.stdout.splitlines() if x.startswith("RESULT ")), None)
    assert line, r.stdout[-2000:] + r.stderr[-3000:]
    out = json.loads(line[len("RESULT "):])
    assert out["registered"] and out["adapter"] == "ImsgAdapter" and out["connected"] is True, out
    assert out["events"] == [{"platform": "imsg", "reply_to": "G-ASK-LOADER", "message_id": "A1B2C3D4-1001"}], out
    assert out["results"] == [[{"action": "skip", "reason": "ruby_consent"}]], out
    c = out["counters"]
    assert c.get("drop:duplicate") == 1 and c.get("drop:unknown_reply_target") == 1 and \
        c.get("drop:plain_not_owned") == 1 and c.get("drop:other_sender") == 1 and c.get("outgoing") == 1, c
    grants = list((qroot / "grants").glob("*.json"))
    assert len(grants) == 1 and HANDLE not in grants[0].read_text()
    sub = [x for x in fake.calls("watch.subscribe")]
    assert sub and sub[0]["params"]["chat_id"] == ROWID and "since_rowid" not in sub[0]["params"]
    assert [t for t in fake.texts() if t.startswith("RUBY ")] == fake.texts()       # every Ruby iMessage prefixed
    assert HANDLE not in (r.stdout + r.stderr)                                       # no handle in logs

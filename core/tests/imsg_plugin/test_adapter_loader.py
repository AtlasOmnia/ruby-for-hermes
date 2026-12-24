"""The ``ruby_imsg`` platform plugin through the REAL Hermes loader (``hermes_cli.plugins.discover_plugins`` +
``gateway.platform_registry.create_adapter``) in a disposable synthetic home, with the fake ``imsg rpc`` child at the
subprocess boundary. Skips when the read-only Hermes source is not present."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from .conftest import CHAT_GUID, HANDLE, REPO, ROWID, binding, msg

AGENT = Path(os.environ.get("HERMES_AGENT_DIR", Path.home() / ".hermes" / "hermes-agent"))
PY = AGENT / "venv" / "bin" / "python"
pytestmark = pytest.mark.skipif(not (PY.exists() and (AGENT / "hermes_cli" / "plugins.py").exists()),
                                reason="read-only Hermes source not present")

DRIVER = r'''
import asyncio, json, os, sys
sys.path.insert(0, os.environ["AGENT"])
from hermes_cli.plugins import discover_plugins
discover_plugins(force=True)
from gateway.platform_registry import platform_registry
from gateway.config import PlatformConfig
adapter = platform_registry.create_adapter("imsg", PlatformConfig(enabled=True, extra={}))
events, reactions = [], []
async def reaction_handler(event, source):
    payload = event["payload"]
    reactions.append({k: v for k, v in payload.items() if k != "ack"})
    payload["ack"]["result"] = "labelled"
async def handler(event):
    events.append({"reply_to": event.reply_to_message_id, "id": event.message_id, "text": event.text,
                   "chat": event.source.chat_id == os.environ["CHAT"], "type": event.source.chat_type})
async def main():
    adapter.handle_message = handler
    out = {"connected": await adapter.connect()}
    adapter._platform_event_handler = reaction_handler
    out["retry_final"] = adapter._send_retry_is_final(None)
    await asyncio.sleep(3)
    bad = await adapter.send("iMessage;-;someone.else@example.invalid", "hello")
    good = await adapter.send(os.environ["CHAT"], "hello there")
    out.update(bad=[bad.success, bad.error], good=[good.success, good.message_id], counters=adapter.counters)
    await adapter.disconnect()
    return out
if adapter is None:
    out = {"connected": False, "created": False}
else:
    out = asyncio.run(main())
out["events"], out["reactions"] = events, reactions
print("RESULT " + json.dumps(out))
'''


def _home(tmp_path, fake, **over):
    home = tmp_path / "hermes" / "profiles" / "ruby"
    home.mkdir(parents=True)
    shutil.copytree(REPO / "ruby_imsg", home / "plugins" / "ruby_imsg", ignore=shutil.ignore_patterns("__pycache__"))
    (home / "config.yaml").write_text("plugins:\n  enabled:\n  - ruby_imsg\n")
    doc = binding(tmp_path, fake, **over)
    doc["ledger"] = str(home / "workspace" / "imsg" / "ledger.sqlite")
    (home / "imsg.json").write_text(json.dumps(doc))
    return home, doc


def _run(home):
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    env.update(HERMES_HOME=str(home), AGENT=str(AGENT), CHAT=CHAT_GUID)
    r = subprocess.run([str(PY), "-c", DRIVER], capture_output=True, text=True, timeout=120, env=env,
                       stdin=subprocess.DEVNULL, cwd=str(home))
    line = next((x for x in r.stdout.splitlines() if x.startswith("RESULT ")), None)
    assert line, r.stdout[-2000:] + r.stderr[-3000:]
    assert HANDLE not in r.stdout.replace(line, "") + r.stderr          # never a handle in logs
    return json.loads(line[len("RESULT "):])


def test_loader_adapter_dispatches_only_owned_exact_replies_and_sends_bound_prefixed(tmp_path, fake):
    from imsgcore import ledger
    home, doc = _home(tmp_path, fake)
    conn = ledger.open_ledger(Path(doc["ledger"]))
    now = datetime.now(timezone.utc)
    ledger.register_owned(conn, guid="G-RUBY", owner="ruby", chat_guid=CHAT_GUID, intent_id=None, correlation=None,
                          now=now)
    ledger.register_owned(conn, guid="G-FRIDAY", owner="friday", chat_guid=CHAT_GUID, intent_id=None,
                          correlation=None, now=now)
    conn.close()
    fresh = now + timedelta(seconds=2)
    fake.set({"watch_delay": 1.0, "send": {"ok": "G-OUT"}, "watch": [
        msg("E-1", text="go", reply_to="G-RUBY", created=fresh, rowid=11),
        msg("E-1", text="go", reply_to="G-RUBY", created=fresh, rowid=11),
        msg("E-2", text="go", reply_to="G-FRIDAY", created=fresh, rowid=12),
        msg("E-3", text="go", created=fresh, rowid=13),
        msg("E-4", text="old", reply_to="G-RUBY", created=now - timedelta(hours=1), rowid=14),
        msg("E-5", text="x", reply_to="G-RUBY", created=fresh, rowid=15, chat_guid=f"SMS;-;{HANDLE}"),
        msg("E-6", text="", created=fresh, rowid=16, is_reaction=True, reacted_to_guid="G-RUBY",
            reaction_type="like", is_reaction_add=True),
        msg("E-7", text="", created=fresh, rowid=17, is_reaction=True, reacted_to_guid="G-FRIDAY",
            reaction_type="like", is_reaction_add=True),
    ]})
    out = _run(home)
    assert out["connected"] is True and out["retry_final"] is True
    assert out["reactions"] == [{"chat_id": CHAT_GUID, "message_id": "G-RUBY",
                                  "reaction_type": "like", "is_add": True}]
    assert out["counters"]["reaction_forwarded"] == 1
    assert out["counters"]["drop:reaction_other_owner"] == 1
    assert out["events"] == [{"reply_to": "G-RUBY", "id": "E-1", "text": "go", "chat": True, "type": "dm"}]
    c = out["counters"]
    for key in ("drop:duplicate", "drop:other_owner", "drop:plain_not_owned", "drop:history", "drop:other_chat"):
        assert c.get(key) == 1, (key, c)
    assert out["bad"] == [False, "recipient_not_bound"]
    assert out["good"] == [True, "G-OUT"]
    assert [x["params"]["text"] for x in fake.calls("send")] == ["RUBY hello there"]
    sub = fake.calls("watch.subscribe")[0]["params"]
    assert sub["chat_id"] == ROWID and sub["participants"] == [HANDLE] and "since_rowid" not in sub
    assert sub["include_reactions"] is True
    conn = ledger.open_ledger(Path(doc["ledger"]))
    assert dict(ledger.owner_of(conn, "G-OUT"))["owner"] == "ruby"


def test_binding_for_another_profile_is_refused(tmp_path, fake):
    home, _ = _home(tmp_path, fake, owner="friday")
    out = _run(home)
    assert out["connected"] is False and out["events"] == [] and fake.calls("watch.subscribe") == []

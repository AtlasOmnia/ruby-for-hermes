"""#43: the ``ruby_relay`` plugin through the INSTALLED Hermes: its real plugin loader discovers it in an invented
assistant profile, and real ``MessageEvent`` / ``SessionSource`` objects go through Hermes' own
``pre_gateway_dispatch`` dispatcher (``GatewayInboundHooksMixin._hm_pre_gateway_dispatch_hook``) and
``post_gateway_admission`` consumer (``gateway.run_inbound_consumer.run_post_admission_hook``). The plugin reaches
Ruby through the real ``python -m ruby.relay_cli`` child in an installed copy of Ruby's scripts. Only the platform
send is a fake (``SENDER``). Bound: the full GatewayRunner (auth, sessions, adapters) is not started; nothing touches
a real profile, chat or network."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from conftest import REPO
from send_helpers import Boom, write_env
from test_relay_assistant import CHAT, OK, OTHER, TEXT, _profile
from ruby import host_relay as hr, relay_assistant as ra, paths, relay_setup, sender, store
from ruby.missions import permissions

AGENT = Path(os.environ.get("HERMES_AGENT_DIR", Path.home() / ".hermes" / "hermes-agent"))
PY = AGENT / "venv" / "bin" / "python"
pytestmark = pytest.mark.skipif(not (PY.exists() and (AGENT / "hermes_cli" / "plugins.py").exists()
                                     and (AGENT / "gateway" / "run_inbound_consumer.py").exists()),
                                reason="installed Hermes not present")

DRIVER = r'''
import asyncio, json, os, sys, types
from datetime import datetime, timedelta, timezone
sys.path.insert(0, os.environ["AGENT"])
from hermes_cli.plugins import discover_plugins, get_plugin_manager
discover_plugins(force=True)
lp = next(p for p in get_plugin_manager()._plugins.values() if p.manifest.name == "ruby_relay")
out = {"plugin": {"enabled": lp.enabled, "error": lp.error, "hooks": sorted(lp.hooks_registered),
                  "tools": list(lp.tools_registered), "commands": list(lp.commands_registered)}}
mod = lp.module
LOG = os.environ["SEND_LOG"]
def fake_send(platform, chat, text):
    with open(LOG, "a") as fh:
        fh.write(json.dumps({"platform": platform, "chat": chat, "text": text}) + "\n")
    mode = os.environ.get("SEND_MODE", "sent")
    if mode == "crash":
        os._exit(9)            # sent, then the process dies before anything is recorded
    if mode == "raise":
        raise RuntimeError("the platform answer was lost")
    return "sent", str(9000 + sum(1 for _ in open(LOG)))
mod.SENDER = fake_send
# the service's own answer to the destination proof (Telegram getChat): a private chat, its id the person's
mod.FACTS = lambda platform, chat: {"chat": {"id": int(chat), "type": os.environ.get("CHAT_TYPE", "private")}}
from gateway.config import Platform
from gateway.platforms.event import MessageEvent
from gateway.run_inbound_consumer import run_post_admission_hook
from gateway.run_inbound_hooks import GatewayInboundHooksMixin
from gateway.session import SessionSource
NOW = datetime.fromisoformat(os.environ["RUBY_NOW"])

async def inbound(s):
    src = SessionSource(platform=Platform("telegram"), chat_id=s["chat"], chat_type=s.get("chat_type", "dm"),
                        user_id=s["user"], user_name=s.get("name", "Sam"), is_bot=s.get("is_bot", False))
    raw = types.SimpleNamespace(forward_origin=object()) if s.get("forwarded") else None
    ev = MessageEvent(text=s["text"], source=src, message_id=s["mid"], reply_to_message_id=s.get("reply_to"),
                      raw_message=raw, internal=s.get("internal", False), edit_revision=s.get("edit"),
                      timestamp=NOW - timedelta(minutes=s.get("age", 0)))
    pre = await GatewayInboundHooksMixin._hm_pre_gateway_dispatch_hook(types.SimpleNamespace(), ev, src)
    res = {"pre_unchanged": pre is ev and pre.text == s["text"]}
    if not s.get("internal"):
        runner = types.SimpleNamespace(config=types.SimpleNamespace(multiplex_profiles=False))
        res["handled"], res["reply"] = await run_post_admission_hook(runner, ev, src, "agent:main:telegram:dm")
    return res

for step in json.loads(sys.argv[1]):
    if step["op"] == "deliver":
        out.setdefault("deliver", []).append([o for _, o in mod.deliver_once()])
    else:
        out.setdefault("inbound", []).append(asyncio.run(inbound(step)))
print("RESULT " + json.dumps(out))
'''


@pytest.fixture
def host(tmp_path, monkeypatch):
    root = tmp_path / "hermes"
    ruby = root / "profiles" / "ruby"
    import rubyctl
    for rel, src in rubyctl.sources().items():
        (ruby / "scripts" / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, ruby / "scripts" / rel)
    data = ruby / "workspace"
    assert permissions.make_private_dir(data)
    monkeypatch.setenv("RUBY_DATA", str(data))
    write_env(ruby, chat="424242")
    paths.set_mode(data, "pilot", by="t", now=T - timedelta(days=3))
    store.open_store(data).close()
    aide = _profile(root, "aide")
    dst = aide / "plugins" / "ruby_relay"
    dst.mkdir(parents=True)
    for name in relay_setup.PLUGIN_FILES:          # what the Controls install step copies
        shutil.copy2(ruby / "scripts" / "plugins" / "ruby_relay" / name, dst / name)
    (aide / "config.yaml").write_text("plugins:\n  enabled:\n  - ruby_relay\n")
    return root, ruby, data, aide, tmp_path / "sends.jsonl"


def drive(h, steps, mode="sent", check=True):
    root, ruby, data, aide, log = h
    env = {k: v for k, v in os.environ.items() if k not in {"PYTHONPATH", "RUBY_NOW", "RUBY_DATA"}}
    env.update(AGENT=str(AGENT), HERMES_HOME=str(aide), HERMES_DISABLE_LAZY_INSTALLS="1",
               PYTHONDONTWRITEBYTECODE="1", SEND_LOG=str(log), SEND_MODE=mode, RUBY_NOW=T.isoformat())
    p = subprocess.run([str(PY), "-B", "-c", DRIVER, json.dumps(steps)], capture_output=True, text=True, env=env,
                       timeout=240)
    if not check:
        return p
    line = next((x for x in p.stdout.splitlines() if x.startswith("RESULT ")), None)
    assert line, (p.returncode, p.stdout[-2000:], p.stderr[-4000:])
    return json.loads(line[7:])


def sends(h):
    log = h[4]
    return [json.loads(x) for x in log.read_text().splitlines()] if log.exists() else []


T = datetime(2027, 1, 12, 14, 0, tzinfo=timezone(timedelta(hours=-5)))   # a Tuesday afternoon (Ruby's pinned clock)


def now():
    return T


def pair_and_turn_on(h):
    root, ruby, data, aide, log = h
    relay_setup.command(data, {"op": "pair", "profile": "aide", "platform": "telegram",
                               "chat": ra.chat_digest("telegram", CHAT)}, now=now())
    out = drive(h, [{"op": "deliver"}, {"op": "deliver"},
                    {"op": "inbound", "chat": CHAT, "user": CHAT, "mid": "101", "reply_to": "9001", "text": "ok"}])
    pv = relay_setup.command(data, {"op": "on"}, now=now())
    relay_setup.command(data, {"op": "on", "confirm": pv["confirm"]}, now=now())
    return out


def queue(data, text=TEXT, kind="offer"):
    from ruby import questions
    conn = store.open_existing(data)
    try:
        oid = store.create_offer(conn, tag=store.next_offer_tag(conn), lane="personal", item_ref="tasks:1", text=text,
                                 now=now(), band="weekday", kind=kind, shadow=False,
                                 expires_at=now() + timedelta(hours=3))
        if kind == "question":
            questions.record_asked(conn, offer_id=oid, text=text, item_ref="tasks:1", lane="personal",
                                   category="routine", topic="library", shadow=False, now=now())
        assert sender.deliver_offer(conn, oid, data=data, now=now(), transport=Boom(), revalidate=OK,
                                    work_taint=False, channel_binding=hr.route(data)) == "unconfirmed"
        return oid
    finally:
        conn.close()


def q(data, sql, *a):
    conn = store.open_existing(data)
    try:
        return [tuple(r) for r in conn.execute(sql, a)]
    finally:
        conn.close()


def test_real_loader_hook_shapes_reply_rules_and_exact_ruby_words(host):
    root, ruby, data, aide, log = host
    out = pair_and_turn_on(host)
    assert out["plugin"] == {"enabled": True, "error": None, "hooks": ["post_gateway_admission", "pre_gateway_dispatch"],
                             "tools": [], "commands": []}         # nothing the assistant could approve with
    test, = sends(host)
    assert test["chat"] == CHAT and test["text"].startswith("Ruby: This is a test message from Ruby.")
    paired = out["inbound"][0]
    assert paired["handled"] is True and paired["reply"].startswith("Ruby: Thank you") and paired["pre_unchanged"]
    assert hr.status(data)["state"] == "active"
    oid = queue(data)
    qid = queue(data, text="Is the library open on Sunday?", kind="question")
    first = {"chat": CHAT, "user": CHAT}
    steps = [{"op": "deliver"}, {"op": "deliver"},
             {"op": "inbound", **first, "mid": "201", "reply_to": "9002", "text": "👍"},
             {"op": "inbound", **first, "mid": "202", "text": "what is the weather tomorrow?"},
             {"op": "inbound", **first, "mid": "203", "text": "yes"},
             {"op": "inbound", **first, "mid": "201", "reply_to": "9002", "text": "👍"},
             {"op": "inbound", "chat": "-1007", "user": CHAT, "chat_type": "group", "mid": "204",
              "reply_to": "9002", "text": "👎"},
             {"op": "inbound", "chat": CHAT, "user": OTHER, "name": "Pat", "mid": "205", "reply_to": "9002",
              "text": "👎"},
             {"op": "inbound", **first, "is_bot": True, "mid": "206", "reply_to": "9002", "text": "👎"},
             {"op": "inbound", **first, "forwarded": True, "mid": "207", "reply_to": "9002", "text": "👎"},
             {"op": "inbound", **first, "edit": "u77", "mid": "208", "reply_to": "9002", "text": "👎"},
             {"op": "inbound", **first, "age": 60, "mid": "209", "reply_to": "9002", "text": "👎"},
             {"op": "inbound", **first, "internal": True, "mid": "210", "reply_to": "9002", "text": "👎"},
             {"op": "inbound", **first, "mid": "211", "reply_to": "555", "text": "thanks"}]
    out = drive(host, steps)
    assert [s["text"] for s in sends(host)[1:]] == ["Ruby: " + TEXT, "Ruby: Is the library open on Sunday?"]
    assert {s["chat"] for s in sends(host)} == {CHAT}
    r = out["inbound"]
    assert all(x["pre_unchanged"] for x in r)                       # never skipped or rewritten before auth
    assert (r[0]["handled"], r[0]["reply"]) == (True, None)        # a rating of Ruby's message: Ruby's, silent
    assert (r[1]["handled"], r[1]["reply"]) == (False, None)       # the assistant's own conversation, unchanged
    assert (r[2]["handled"], r[2]["reply"]) == (True, "Ruby: Thanks, noted.")   # the one waiting question
    assert (r[3]["handled"], r[3]["reply"]) == (True, None)        # the same update again: counted once
    assert r[4]["handled"] is False                                # a group is never Ruby's
    assert r[5]["handled"] is True and "Only the person who set this up" in r[5]["reply"]
    assert (r[6]["handled"], r[6]["reply"]) == (True, None)        # written by a bot (the assistant itself)
    assert r[7]["handled"] is True and r[7]["reply"].startswith("Ruby: Forwarded or edited")
    assert r[8]["handled"] is True and r[8]["reply"].startswith("Ruby: Forwarded or edited")
    assert r[9]["handled"] is True and "too late" in r[9]["reply"]
    assert "handled" not in r[10]                                  # internal: Hermes never offers it after auth
    assert r[11]["handled"] is False                               # a reply to a message that is not Ruby's
    assert q(data, "SELECT label FROM feedback WHERE offer_id = ? AND source = 'reply'", oid) == [("useful",)]
    assert q(data, "SELECT state FROM questions WHERE offer_id = ?", qid) == [("answered",)]


@pytest.mark.parametrize("mode,code", [("crash", 9), ("raise", 0)])
def test_a_crash_or_lost_answer_between_sending_and_recording_never_sends_twice(host, mode, code):
    root, ruby, data, aide, log = host
    pair_and_turn_on(host)
    queue(data)
    p = drive(host, [{"op": "deliver"}], mode=mode, check=False)
    assert p.returncode == code
    for _ in range(2):
        drive(host, [{"op": "deliver"}])                          # the restarted assistant polls again
    assert [s["text"] for s in sends(host)].count("Ruby: " + TEXT) == 1
    assert q(data, "SELECT status, error FROM deliveries") == [("unconfirmed", "native:taken")]

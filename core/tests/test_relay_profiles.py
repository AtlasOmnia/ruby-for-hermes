"""#43 round 2: the ``ruby_relay`` plugin in ONE Hermes process that serves several profiles, through the INSTALLED
Hermes plugin loader (each profile's plugin loaded inside that profile's own scope, as a multiplexed gateway does).

Two invented assistant profiles ``aide`` and ``helper`` have the plugin; only ``aide`` is chosen in Ruby Controls.
Both talk to the same person, so their private chats have the same id (a Telegram DM's id is the user's id). Proven
here with a fake platform send that records the profile home and bot token it ran under:
- delivery runs in a plain thread (the plugin's own), yet the message leaves under ``aide``'s home and ``aide``'s
  token; ``helper`` is handed nothing; a reply in ``helper``'s chat with the same ids is not Ruby's;
- ``post_gateway_admission`` with a slow child never holds up Hermes' event loop (other chats go on);
- installed but not turned on, the delivery loop starts no child at all; during setup and while on it does.
Nothing touches a real profile, chat or network; the full GatewayRunner is not started.
"""
from __future__ import annotations

import json
import os
import subprocess
from datetime import timedelta

import pytest

from send_helpers import write_env
from test_relay_assistant import CHAT, OTHER, TEXT, _profile
from test_relay_plugin import AGENT, PY, T, now, q, queue
from ruby import paths, relay_assistant as ra, relay_setup, store
from ruby.missions import permissions

pytestmark = pytest.mark.skipif(not (PY.exists() and (AGENT / "agent" / "runtime_scope.py").exists()),
                                reason="installed Hermes not present")

DRIVER = r'''
import asyncio, json, os, sys, threading, time, types
from datetime import datetime, timedelta
sys.path.insert(0, os.environ["AGENT"])
from pathlib import Path
from agent.runtime_scope import bind_profile_scope
from agent.secret_scope import get_secret
from hermes_constants import get_hermes_home
from hermes_cli.plugins import discover_plugins, get_plugin_manager
ROOT = Path(os.environ["HERMES_HOME"])
LOG = os.environ["SEND_LOG"]
NOW = datetime.fromisoformat(os.environ["RUBY_NOW"])
mods, children = {}, {"n": 0}
for name in ("aide", "helper"):
    with bind_profile_scope(ROOT / "profiles" / name):           # how a multiplexed host loads each profile
        discover_plugins(force=True)
        lp = next(p for p in get_plugin_manager()._plugins.values() if p.manifest.name == "ruby_relay")
        mods[name] = lp.module
out = {"distinct": mods["aide"] is not mods["helper"]}

RESULT = {"doc": None, "mod": None}

def fake_send(platform, chat, text):
    with open(LOG, "a") as fh:
        fh.write(json.dumps({"platform": platform, "chat": chat, "text": text, "home": str(get_hermes_home()),
                             "token": get_secret("TELEGRAM_BOT_TOKEN")}) + "\n")
    if RESULT["doc"] is not None:                       # Hermes' own send result, read by the plugin's reader
        return RESULT["mod"]._outcome(RESULT["doc"])
    return "sent", str(9000 + sum(1 for _ in open(LOG)))

for m in mods.values():
    m.SENDER = fake_send
    m.FACTS = lambda platform, chat: {"chat": {"id": int(chat), "type": "private"}}   # Telegram getChat
    real = m.subprocess.run
    def counted(*a, _real=real, **k):
        children["n"] += 1
        return _real(*a, **k)
    m.subprocess = types.SimpleNamespace(run=counted, TimeoutExpired=m.subprocess.TimeoutExpired)

def in_thread(fn):                                    # the plugin's delivery thread: no scope, no context
    box = {}
    t = threading.Thread(target=lambda: box.update(r=fn()))
    t.start(); t.join(120)
    return box.get("r")

from gateway.config import Platform
from gateway.platforms.event import MessageEvent
from gateway.run_inbound_hooks import GatewayInboundHooksMixin
from gateway.session import SessionSource
from hermes_cli.lifecycle import ainvoke_hook

async def admit(name, s):
    src = SessionSource(platform=Platform("telegram"), chat_id=s["chat"], chat_type="dm", user_id=s["user"],
                        user_name="Sam", is_bot=False)
    ev = MessageEvent(text=s["text"], source=src, message_id=s["mid"], reply_to_message_id=s.get("reply_to"),
                      timestamp=NOW)
    with bind_profile_scope(ROOT / "profiles" / name):    # the routed profile (run_post_admission_hook's scope)
        await GatewayInboundHooksMixin._hm_pre_gateway_dispatch_hook(types.SimpleNamespace(), ev, src)
        res = await ainvoke_hook("post_gateway_admission", session_key="k", platform="telegram",
                                 source=src.to_dict(), message_id=ev.message_id, text=ev.text)
    return [r for r in res if isinstance(r, dict) and r.get("action") == "handled"]

async def slow(name, s, other):
    ticks = {"n": 0}
    async def ticker():
        while True:
            await asyncio.sleep(0.05); ticks["n"] += 1
    t = asyncio.create_task(ticker())
    t0 = time.monotonic()
    first = asyncio.create_task(admit(name, s))
    await asyncio.sleep(0.2)
    o = await admit(name, other)                       # another chat's message while the slow child runs
    other_done = time.monotonic() - t0
    r = await first
    t.cancel()
    return {"handled": bool(r), "ticks": ticks["n"], "other_done": other_done, "slow_done": time.monotonic() - t0,
            "other_handled": bool(o)}

for step in json.loads(sys.argv[1]):
    op = step["op"]
    if op == "outcome":
        out.setdefault("outcome", []).append(list(mods["aide"]._outcome(step["result"])))
        continue
    if op == "deliver":
        RESULT.update(doc=step.get("result"), mod=mods[step["who"][-1]])
        out.setdefault("deliver", []).append({n: [o for _, o in (in_thread(mods[n].deliver_once) or [])]
                                              for n in step["who"]})
    elif op == "inbound":
        out.setdefault("inbound", []).append(bool(asyncio.run(admit(step["who"], step))))
    elif op == "slow":
        out["slow"] = asyncio.run(slow(step["who"], step["msg"], step["other"]))
    elif op == "loop":                                  # the real delivery loop, sped up, for a while
        m = mods[step["who"]]
        m.WAKE_CHECK, m.POLL_EVERY = 0.05, 0.2
        m._in_gateway = lambda: True
        before = children["n"]
        stop = threading.Event()
        th = threading.Thread(target=m._loop, args=(stop,)); th.start()
        time.sleep(step["seconds"]); stop.set(); th.join(30)
        out.setdefault("loop", []).append(children["n"] - before)
    elif op == "reload":                                 # a forced rediscovery of one profile's plugins
        with bind_profile_scope(ROOT / "profiles" / step["who"]):
            discover_plugins(force=True)
            lp = next(p for p in get_plugin_manager()._plugins.values() if p.manifest.name == "ruby_relay")
        old, mods[step["who"]] = mods[step["who"]], lp.module
        time.sleep(old.WAKE_CHECK + 1.0)
        out["reload"] = {"new_module": lp.module is not old, "old_stopped": not old._thread["t"].is_alive(),
                         "threads": sorted(t.name for t in threading.enumerate() if t.name == "ruby-relay" and
                                           t.is_alive()),
                         "new_home": str(lp.module._bound["home"])}
print("RESULT " + json.dumps(out))
'''

SLOW = "import pathlib as _p, time as _t\n_s = _p.Path(__file__).with_name('SLOW')\n_t.sleep(float(_s.read_text())) " \
       "if _s.exists() else None\n"


@pytest.fixture
def hosts(tmp_path, monkeypatch):
    root = tmp_path / "hermes"
    ruby = root / "profiles" / "ruby"
    import rubyctl
    for rel, src in rubyctl.sources().items():
        (ruby / "scripts" / rel).parent.mkdir(parents=True, exist_ok=True)
        (ruby / "scripts" / rel).write_bytes(src.read_bytes())
    cli = ruby / "scripts" / "ruby" / "relay_cli.py"
    body = cli.read_text()
    head, sep, rest = body.partition("from __future__ import annotations\n")
    cli.write_text(head + sep + SLOW + rest)           # a test-only switch to make the real child slow
    data = ruby / "workspace"
    assert permissions.make_private_dir(data)
    monkeypatch.setenv("RUBY_DATA", str(data))
    write_env(ruby, chat="424242")
    paths.set_mode(data, "pilot", by="t", now=T - timedelta(days=3))
    store.open_store(data).close()
    root.mkdir(exist_ok=True)
    (root / ".env").write_text("TELEGRAM_BOT_TOKEN=000:root-bot\n")
    (root / "config.yaml").write_text("model: {}\n")
    for name in ("aide", "helper"):
        home = _profile(root, name)                     # both know the same person: the same private chat id
        dst = home / "plugins" / "ruby_relay"
        dst.mkdir(parents=True)
        for f in relay_setup.PLUGIN_FILES:
            (dst / f).write_bytes((ruby / "scripts" / "plugins" / "ruby_relay" / f).read_bytes())
        (home / "config.yaml").write_text("plugins:\n  enabled:\n  - ruby_relay\n")
        (home / ".env").write_text(f"TELEGRAM_BOT_TOKEN=000:{name}-bot\n")
    return root, ruby, data, tmp_path / "sends.jsonl"


def drive(h, steps):
    root, ruby, data, log = h
    env = {k: v for k, v in os.environ.items() if k not in {"PYTHONPATH", "RUBY_NOW", "RUBY_DATA"}}
    env.update(AGENT=str(AGENT), HERMES_HOME=str(root), HERMES_DISABLE_LAZY_INSTALLS="1",
               PYTHONDONTWRITEBYTECODE="1", SEND_LOG=str(log), RUBY_NOW=T.isoformat())
    p = subprocess.run([str(PY), "-B", "-c", DRIVER, json.dumps(steps)], capture_output=True, text=True, env=env,
                       timeout=300)
    line = next((x for x in p.stdout.splitlines() if x.startswith("RESULT ")), None)
    assert line, (p.returncode, p.stdout[-2000:], p.stderr[-4000:])
    return json.loads(line[7:])


def sends(h):
    log = h[3]
    return [json.loads(x) for x in log.read_text().splitlines()] if log.exists() else []


def pair(h):
    data = h[2]
    relay_setup.command(data, {"op": "pair", "profile": "aide", "platform": "telegram",
                               "chat": ra.chat_digest("telegram", CHAT)}, now=now())


def turn_on(data):
    pv = relay_setup.command(data, {"op": "on"}, now=now())
    relay_setup.command(data, {"op": "on", "confirm": pv["confirm"]}, now=now())


ME = {"chat": CHAT, "user": CHAT}


def test_two_profiles_in_one_process_only_the_chosen_one_sends_under_its_own_account_and_chat(hosts):
    root, ruby, data, log = hosts
    pair(hosts)
    out = drive(hosts, [{"op": "deliver", "who": ["helper", "aide"]},
                        {"op": "inbound", "who": "helper", **ME, "mid": "101", "reply_to": "9001", "text": "ok"},
                        {"op": "inbound", "who": "aide", **ME, "mid": "102", "reply_to": "9001", "text": "ok"}])
    assert out["distinct"] is True                                  # one module (and its state) per profile
    assert out["deliver"] == [{"helper": [], "aide": ["sent"]}]
    test, = sends(hosts)
    assert (test["home"], test["token"], test["chat"]) == (str(root / "profiles" / "aide"), "000:aide-bot", CHAT)
    assert out["inbound"] == [False, True]                          # helper's chat, same ids: not Ruby's
    turn_on(data)
    oid = queue(data)
    out = drive(hosts, [{"op": "deliver", "who": ["helper", "aide"]},
                        {"op": "inbound", "who": "helper", **ME, "mid": "201", "reply_to": "9002", "text": "👍"},
                        {"op": "inbound", "who": "aide", **ME, "mid": "202", "reply_to": "9002", "text": "👍"}])
    assert out["deliver"] == [{"helper": [], "aide": ["sent"]}]
    assert [(s["token"], s["text"]) for s in sends(hosts)[1:]] == [("000:aide-bot", "Ruby: " + TEXT)]
    assert out["inbound"] == [False, True]
    assert q(data, "SELECT label, source FROM feedback WHERE offer_id = ?", oid) == [("useful", "reply")]
    out = drive(hosts, [{"op": "reload", "who": "aide"}])            # reload: the old thread stops, one runs per profile
    assert out["reload"] == {"new_module": True, "old_stopped": True, "threads": ["ruby-relay", "ruby-relay"],
                             "new_home": str(root / "profiles" / "aide")}


def test_a_slow_child_never_holds_up_the_gateways_event_loop(hosts):
    root, ruby, data, log = hosts
    pair(hosts)
    drive(hosts, [{"op": "deliver", "who": ["aide"]},
                  {"op": "inbound", "who": "aide", **ME, "mid": "102", "reply_to": "9001", "text": "ok"}])
    turn_on(data)
    queue(data)
    drive(hosts, [{"op": "deliver", "who": ["aide"]}])
    (ruby / "scripts" / "ruby" / "SLOW").write_text("3")
    out = drive(hosts, [{"op": "deliver", "who": ["aide"]},
                        {"op": "slow", "who": "aide", "msg": {**ME, "mid": "301", "reply_to": "9002", "text": "👍"},
                         "other": {"chat": OTHER, "user": OTHER, "mid": "302", "text": "hello"}}])["slow"]
    assert out["handled"] is True and out["other_handled"] is False
    assert out["slow_done"] >= 3
    assert out["other_done"] < 1.5                                  # the other chat went on meanwhile
    assert out["ticks"] >= 40                                       # the loop kept running (0.05 s ticks)


def test_installed_but_not_on_starts_no_child_and_setup_and_on_do(hosts):
    root, ruby, data, log = hosts
    out = drive(hosts, [{"op": "loop", "who": "aide", "seconds": 1.5}, {"op": "loop", "who": "helper",
                                                                        "seconds": 1.0}])
    assert out["loop"] == [0, 0]                                    # nothing to do: no Python child at all
    pair(hosts)
    out = drive(hosts, [{"op": "loop", "who": "helper", "seconds": 1.0}, {"op": "loop", "who": "aide",
                                                                          "seconds": 1.0}])
    assert out["loop"][0] == 0 and out["loop"][1] >= 1              # only the chosen assistant polls
    view = relay_setup.command(data, {"op": "status"}, now=now())
    assert view["pairing"]["test"] == "sent" and len(sends(hosts)) == 1
    lconn = ra._ledger(data)
    try:
        assert ra._seen(lconn) is not None                          # "the assistant is running" during setup
    finally:
        lconn.close()
    drive(hosts, [{"op": "deliver", "who": ["aide"]},       # a fresh process: its first poll, then the reply
                  {"op": "inbound", "who": "aide", **ME, "mid": "102", "reply_to": "9001", "text": "ok"}])
    turn_on(data)
    out = drive(hosts, [{"op": "loop", "who": "aide", "seconds": 1.0}])
    assert out["loop"][0] >= 1                                      # while on
    pv = relay_setup.command(data, {"op": "off"}, now=now())
    relay_setup.command(data, {"op": "off", "confirm": pv["confirm"]}, now=now())
    out = drive(hosts, [{"op": "loop", "who": "aide", "seconds": 1.0}])
    assert out["loop"] == [0]                                       # turned off: quiet again


def test_long_messages_every_piece_is_rubys_and_a_failure_after_a_piece_is_unknown(hosts):
    from gateway_shapes import PARTIAL_FAIL, SPLIT_OK
    root, ruby, data, log = hosts
    pair(hosts)
    drive(hosts, [{"op": "deliver", "who": ["aide"]},
                  {"op": "inbound", "who": "aide", **ME, "mid": "102", "reply_to": "9001", "text": "ok"}])
    turn_on(data)
    out = drive(hosts, [{"op": "outcome", "result": SPLIT_OK}, {"op": "outcome", "result": PARTIAL_FAIL},
                        {"op": "outcome", "result": {"error": "refused", "retryable": True}},
                        {"op": "outcome", "result": {"error": "timeout"}},
                        {"op": "outcome", "result": {"success": True, "message_id": "77"}}])
    assert out["outcome"] == [["sent", ["501", "502", "503"]], ["unknown", ["601"]], ["not_sent", "refused"],
                              ["unknown", []], ["sent", ["77"]]]
    long_oid = queue(data)
    out = drive(hosts, [{"op": "deliver", "who": ["aide"], "result": SPLIT_OK},
                        {"op": "inbound", "who": "aide", **ME, "mid": "701", "reply_to": "503", "text": "👍"}])
    assert out["deliver"] == [{"aide": ["sent"]}] and out["inbound"] == [True]     # a reply to the LAST piece
    assert q(data, "SELECT label FROM feedback WHERE offer_id = ?", long_oid) == [("useful",)]
    assert q(data, "SELECT status, message_ref FROM deliveries WHERE offer_id = ?", long_oid) == [("confirmed", "501")]
    conn = store.open_existing(data)
    try:
        oid = store.create_offer(conn, tag=store.next_offer_tag(conn), lane="personal", item_ref="tasks:2",
                                 text="Return the library books today.", now=now(), band="weekday", kind="offer",
                                 shadow=False, expires_at=now() + timedelta(hours=3))
    finally:
        conn.close()
    from ruby import host_relay as hr, sender
    from send_helpers import Boom
    from test_relay_assistant import OK
    conn = store.open_existing(data)
    try:
        sender.deliver_offer(conn, oid, data=data, now=now(), transport=Boom(), revalidate=OK, work_taint=False,
                             channel_binding=hr.route(data))
    finally:
        conn.close()
    out = drive(hosts, [{"op": "deliver", "who": ["aide"], "result": PARTIAL_FAIL},
                        {"op": "deliver", "who": ["aide"]},
                        {"op": "inbound", "who": "aide", **ME, "mid": "702", "reply_to": "601", "text": "👍"}])
    assert out["deliver"] == [{"aide": ["unknown"]}, {"aide": []}]  # never "not sent", never handed over again
    assert out["inbound"] == [True]                                 # Ruby's: the assistant's model never sees it
    assert q(data, "SELECT status FROM deliveries WHERE offer_id = ?", oid) == [("unconfirmed",)]
    assert q(data, "SELECT COUNT(*) FROM feedback WHERE offer_id = ?", oid) == [(0,)]

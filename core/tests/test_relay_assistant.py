"""#43: speak through the main assistant (``ruby.host_relay`` assistant part, ``ruby.relay_setup``).

Synthetic and offline: a temporary Hermes root with Ruby's profile and an invented assistant profile ``aide``; the
real store, sender gates, provider runtime, tick and Day Driver. The assistant plugin is stood in for by
:class:`Aide`, which makes exactly the calls the plugin makes (``poll`` / ``confirm`` / ``decline`` / ``reply``);
``test_relay_plugin.py`` runs the real plugin through the installed Hermes loader. No network, chat or real profile.
"""
from __future__ import annotations

import asyncio
import inspect
import json
import os
import socket
import sys
import threading
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from child_env import WINDOWS, script_exe
from conftest import REPO, et
from send_helpers import Boom, write_env
from ruby import host_relay as hr, paths, provider_runtime, relay_assistant as ra, relay_setup, sender, store
from ruby import work_channels
from ruby.missions import permissions
from ruby.validate import Verdict

T0 = et(2026, 12, 15, 10, 0)
TEXT = "Your library card renewal is due today."
USER = CHAT = "5550001"          # an invented Telegram private chat: its id is the user's id
OTHER = "5550002"
OK = lambda text: Verdict(True)  # noqa: E731
# round 2 names the calling profile on every call; the same helper also drives the round-1 tree (for the RED run)
ROUND2 = "profile" in inspect.signature(ra.poll).parameters


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    """No connection at all, this computer included. The one exception is the inside of ``socket.socketpair()``: on
    Windows Python builds that pair, which every asyncio loop needs to start, by connecting to itself. asyncio
    connects there without ``socket.connect``, so that way is closed as well."""
    connect, socketpair, pairing = socket.socket.connect, socket.socketpair, threading.local()

    def refuse(*a, **k):
        raise AssertionError("network used")

    def guarded_connect(self, address):
        return connect(self, address) if getattr(pairing, "on", False) else refuse()

    def guarded_socketpair(*a, **k):
        pairing.on = True
        try:
            return socketpair(*a, **k)
        finally:
            pairing.on = False
    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    monkeypatch.setattr(socket, "socketpair", guarded_socketpair)
    monkeypatch.setattr(socket, "create_connection", refuse)
    if os.name == "nt":
        monkeypatch.setattr(asyncio.IocpProactor, "connect", refuse)


class Clock:
    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now


class Aide:
    """The calls ``plugins/ruby_relay`` makes, in process: poll, report each handoff, pass replies."""

    def __init__(self, data, clock, profile="aide"):
        self.data, self.clock, self.next_id, self.sent, self.profile = Path(data), clock, 700, [], profile

    def poll(self, store_too=True):
        conn = store.open_existing(self.data) if store_too else None
        try:
            return ra.poll(conn, data=self.data, now=self.clock(), **({"profile": self.profile} if ROUND2 else {}))
        finally:
            if conn is not None:
                conn.close()

    def deliver(self, outcome="sent", store_too=True, pieces=1):
        out = []
        for h in self.poll(store_too)["handoffs"]:
            self.sent.append(h["text"])
            if outcome == "sent":
                mids = []
                for _ in range(pieces):          # Hermes split a long text: one id per piece, first = Ruby's record
                    self.next_id += 1
                    mids.append(str(self.next_id))
                mid = mids[0]
                if h["ref"].startswith("text:"):
                    if ROUND2:
                        ra.confirm_text(self.data, now=self.clock(), ref=h["ref"], message_ids=mids)
                    else:
                        ra.confirm_text(self.data, now=self.clock(), ref=h["ref"], message_id=mid)
                else:
                    conn = store.open_existing(self.data)
                    try:
                        hr.confirm(conn, data=self.data, now=self.clock(), ref=h["ref"],
                                   message_ids=mids)
                    finally:
                        conn.close()
                out.append(mid)
            elif outcome == "not_sent":
                if h["ref"].startswith("text:"):
                    ra.decline_text(self.data, now=self.clock(), ref=h["ref"], reason="refused")
            # "unknown": the plugin reports nothing (it may have gone out)
        return out

    def say(self, text, reply_to=None, *, user=USER, chat=CHAT, chat_type="dm", is_bot=False, forwarded=False,
            edited=False, sent_at=None, mid=None, name="Sam"):
        self.next_id += 1
        msg = {"platform": "telegram", "chat_id": chat, "user_id": user, "message_id": mid or str(self.next_id),
               "reply_to": reply_to, "text": text, "sent_at": (sent_at or self.clock()).isoformat(),
               "chat_type": chat_type, "is_bot": is_bot, "forwarded": forwarded, "edited": edited, "user_name": name,
               **({"profile": self.profile} if ROUND2 else {})}
        conn = store.open_existing(self.data)
        try:
            return ra.reply(conn, data=self.data, now=self.clock(), msg=msg)
        finally:
            conn.close()


def _profile(root, name, *, chats=None):
    home = root / "profiles" / name
    home.mkdir(parents=True)
    (home / "config.yaml").write_text("model: {}\n")
    (home / "channel_directory.json").write_text(json.dumps({"updated_at": None, "platforms": chats or {
        "telegram": [{"id": CHAT, "name": "Sam", "type": "dm"}, {"id": "-1007", "name": "Family", "type": "group"}]}}))
    return home


@pytest.fixture
def w(tmp_path, monkeypatch):
    root = tmp_path / "hermes"
    ruby = root / "profiles" / "ruby"
    ruby.mkdir(parents=True)
    data = ruby / "workspace"
    assert permissions.make_private_dir(data)
    monkeypatch.setenv("RUBY_DATA", str(data))
    monkeypatch.delenv("HERMES_HOME", raising=False)
    write_env(ruby, chat="424242")
    paths.set_mode(data, "pilot", by="t", now=T0 - timedelta(days=3))
    aide_home = _profile(root, "aide")
    clock = Clock(T0)
    monkeypatch.setattr(ra, "_clock", clock)
    conn = store.open_store(data)
    yield SimpleNamespace(root=root, ruby=ruby, data=data, aide_home=aide_home, conn=conn, clock=clock,
                          aide=Aide(data, clock))
    conn.close()


def enable_plugin_files(home):
    """The result of the install step (tests of the step itself run the fake ``hermes`` binary)."""
    dst = home / "plugins" / "ruby_relay"
    dst.mkdir(parents=True, exist_ok=True)
    for name in relay_setup.PLUGIN_FILES:
        (dst / name).write_bytes((REPO / "plugins" / "ruby_relay" / name).read_bytes())
    (home / "config.yaml").write_text("plugins:\n  enabled:\n  - ruby_relay\n")


def set_up(w, *, earlier=None):
    """The Controls journey: test message, the user's reply to it, then on (preview, then its code)."""
    enable_plugin_files(w.aide_home)
    chat = ra.chat_digest("telegram", CHAT)
    relay_setup.command(w.data, {"op": "pair", "profile": "aide", "platform": "telegram", "chat": chat}, now=w.clock())
    mid, = w.aide.deliver()
    assert w.aide.say("ok", reply_to=mid)["result"] == "paired"
    pv = relay_setup.command(w.data, {"op": "on"}, now=w.clock())
    if earlier is not None:
        assert pv["earlier"] == earlier
    relay_setup.command(w.data, {"op": "on", "confirm": pv["confirm"]}, now=w.clock())
    w.aide.poll()
    return mid


def offer(w, text=TEXT, kind="offer"):
    return store.create_offer(w.conn, tag=store.next_offer_tag(w.conn), lane="personal", item_ref="tasks:1", text=text,
                              now=w.clock(), band="weekday", kind=kind, shadow=False,
                              expires_at=w.clock() + timedelta(hours=3))


def handoff(w, text=TEXT, kind="offer"):
    oid = offer(w, text=text, kind=kind)
    out = sender.deliver_offer(w.conn, oid, data=w.data, now=w.clock(), transport=Boom(), revalidate=OK,
                               work_taint=False, channel_binding=hr.route(w.data))
    return oid, out


def label(w, oid):
    row = w.conn.execute("SELECT label FROM feedback WHERE offer_id = ? AND source = 'reply'", (oid,)).fetchone()
    return row[0] if row else None


# ---------------------------------------------------------------- the network block of these tests

def test_the_network_block_refuses_every_connection_but_lets_asyncio_start():
    with socket.create_server(("127.0.0.1", 0)) as server:       # a real listener: only the block can refuse
        address = server.getsockname()

        async def streams():
            await asyncio.open_connection(*address)
        with socket.socket() as s, pytest.raises(AssertionError, match="network used"):
            s.connect(address)
        with pytest.raises(AssertionError, match="network used"):
            socket.create_connection(address)
        with pytest.raises(AssertionError, match="network used"):
            asyncio.run(streams())
        a, b = socket.socketpair()
        with a, b, socket.socket() as s, pytest.raises(AssertionError, match="network used"):
            s.connect(address)                                   # still closed after a pair was made


# ---------------------------------------------------------------- setup in Controls

def test_controls_lists_assistants_and_private_chats_by_name_never_ids(w):
    _profile(w.root, "scratch", chats={"discord": [{"id": "990001", "name": "Sam", "type": "dm"}]})
    st = relay_setup.command(w.data, {"op": "status"}, now=w.clock())
    names = {a["profile"]: a for a in st["assistants"]}
    assert set(names) == {"aide", "scratch"}           # never Ruby's own profile
    assert names["aide"]["plugin"] == "absent"
    assert [(c["platform"], c["name"]) for c in names["aide"]["chats"]] == [("telegram", "Sam")]   # no group
    assert CHAT not in json.dumps(st) and "990001" not in json.dumps(st)
    assert st["relay"]["state"] == "off" and st["excluded"].startswith("Work and local-only items never")
    assert not (w.aide_home / "plugins").exists()        # looking writes nothing into the other profile


def test_install_is_one_explicit_step_and_uninstall_removes_it(w, tmp_path, monkeypatch):
    log = tmp_path / "hermes.log"
    exe = tmp_path / "fakehermes"
    if WINDOWS:
        exe = script_exe(exe, f"#!{sys.executable}\nimport os, sys\nwith open({str(log)!r}, 'a') as f:\n"
                         "    f.write(os.environ['HERMES_HOME'] + '|' + ' '.join(sys.argv[1:]) + '\\n')\n")
    else:                                          # sh, not Python: a #! line cannot hold a Python path with a space
        exe.write_text(f'#!/bin/sh\necho "$HERMES_HOME|$*" >> "{log}"\n')
        exe.chmod(0o755)
    monkeypatch.setenv("RUBY_HERMES_BIN", str(exe))
    before = sorted(p.relative_to(w.aide_home) for p in w.aide_home.rglob("*"))
    with pytest.raises(relay_setup.SetupError, match="relay:plugin_not_enabled"):
        relay_setup.command(w.data, {"op": "pair", "profile": "aide", "platform": "telegram",
                                     "chat": ra.chat_digest("telegram", CHAT)}, now=w.clock())
    assert sorted(p.relative_to(w.aide_home) for p in w.aide_home.rglob("*")) == before
    out = relay_setup.command(w.data, {"op": "install", "profile": "aide"}, now=w.clock())
    assert out["installed"] and out["enabled"]
    for name in relay_setup.PLUGIN_FILES:
        assert (w.aide_home / "plugins/ruby_relay" / name).read_bytes() == (REPO / "plugins/ruby_relay" / name).read_bytes()
    assert log.read_text().splitlines() == [f"{w.aide_home}|plugins enable ruby_relay"]
    with pytest.raises(relay_setup.SetupError, match="relay:unknown_assistant"):
        relay_setup.command(w.data, {"op": "install", "profile": "ruby"}, now=w.clock())
    out = relay_setup.command(w.data, {"op": "uninstall", "profile": "aide"}, now=w.clock())
    assert out == {"removed": True, "disabled": True, "profile": "aide"}
    assert log.read_text().splitlines()[-1] == f"{w.aide_home}|plugins disable ruby_relay"
    assert not (w.aide_home / "plugins/ruby_relay").exists()


def test_test_message_confirms_the_person_and_on_needs_its_code(w):
    enable_plugin_files(w.aide_home)
    chat = ra.chat_digest("telegram", CHAT)
    relay_setup.command(w.data, {"op": "pair", "profile": "aide", "platform": "telegram", "chat": chat}, now=w.clock())
    with pytest.raises(relay_setup.SetupError, match="relay:not_paired"):
        relay_setup.command(w.data, {"op": "on"}, now=w.clock())
    doc = w.aide.poll()
    assert doc["mode"] == "pairing" and doc["chat"] == chat and doc["platform"] == "telegram"
    assert [h["text"] for h in doc["handoffs"]][0].startswith("This is a test message from Ruby.")
    assert w.aide.poll()["handoffs"] == []                         # handed over once
    ra.confirm_text(w.data, now=w.clock(), ref=doc["handoffs"][0]["ref"], message_ids=["701"])
    assert relay_setup.command(w.data, {"op": "status"}, now=w.clock())["pairing"]["test"] == "sent"
    assert w.aide.say("hello")["owner"] == "assistant"             # not a reply to the test message
    got = w.aide.say("ok", reply_to="701")
    assert got["owner"] == "ruby" and got["reply"].startswith("Ruby: Thank you")
    pv = relay_setup.command(w.data, {"op": "on"}, now=w.clock())
    assert pv["earlier"] == "Ruby's own Telegram chat" and hr.status(w.data)["state"] == "off"
    with pytest.raises(relay_setup.SetupError, match="relay:confirm_changed"):
        relay_setup.command(w.data, {"op": "on", "confirm": "0" * 12}, now=w.clock())
    relay_setup.command(w.data, {"op": "on", "confirm": pv["confirm"]}, now=w.clock())
    st = relay_setup.command(w.data, {"op": "status"}, now=w.clock())["relay"]
    assert st["state"] == "active" and st["bound"] and st["person"] == "Sam" and st["chat_name"] == "Sam"
    assert hr._valid(json.loads((w.data / hr.STATE_FILE).read_text()))   # unchanged format: an older Ruby reads it


@pytest.mark.parametrize("kw", [dict(chat_type="group"), dict(is_bot=True), dict(forwarded=True), dict(edited=True)])
def test_test_reply_from_a_group_bot_forward_or_edit_confirms_nobody(w, kw):
    enable_plugin_files(w.aide_home)
    relay_setup.command(w.data, {"op": "pair", "profile": "aide", "platform": "telegram",
                                 "chat": ra.chat_digest("telegram", CHAT)}, now=w.clock())
    mid, = w.aide.deliver()
    assert w.aide.say("ok", reply_to=mid, **kw)["result"] == "refused"
    assert ra.paired(w.data) is None


# ---------------------------------------------------------------- messages, receipts, unknown

def test_offers_reach_the_chat_once_and_replies_and_ratings_reach_ruby(w):
    set_up(w)
    oid, out = handoff(w)
    assert out == "unconfirmed"                   # handed off, not sent yet
    mid, = w.aide.deliver()
    assert w.aide.sent[-1] == TEXT and w.aide.poll()["handoffs"] == []
    assert w.conn.execute("SELECT status, message_ref FROM deliveries WHERE offer_id = ?", (oid,)).fetchone()[:] \
        == ("confirmed", mid)
    assert w.aide.say("👍", reply_to=mid)["owner"] == "ruby" and label(w, oid) == "useful"
    got = w.aide.say("go", reply_to=mid)                 # an offer without a change: nothing to approve
    assert got["owner"] == "ruby" and got["result"] == "not_feedback" and label(w, oid) == "useful"


def test_a_crash_between_sending_and_recording_never_sends_twice(w):
    set_up(w)
    oid, _ = handoff(w)
    w.aide.deliver(outcome="unknown")                  # taken and sent, then the assistant died before confirming
    for _ in range(3):
        w.clock.now += timedelta(minutes=50)
        assert w.aide.poll()["handoffs"] == []         # never handed over again
    conn = store.open_existing(w.data)
    try:
        assert [h["state"] for h in hr.history(conn, data=w.data, now=w.clock())] == ["unconfirmed"]
    finally:
        conn.close()
    assert len(w.aide.sent) == 2                       # the test message and this one, once


def _route(w, monkeypatch, assistant):
    """The relay text route with the assistant answering while Ruby waits (``assistant(aide)`` per wait step)."""
    def step(_seconds):
        w.clock.now += timedelta(seconds=0.5)
        assistant(w.aide)
    monkeypatch.setattr(ra, "_pause", step)
    return ra.text_route(w.data)


def _send(w, route, ref="support:checkin:1"):
    return sender.send_on_route(route, "Did the library run happen?", Boom(), work=False, now=w.clock(),
                                data=w.data, ref=ref, conn=w.conn)


def test_text_route_states_are_sent_not_sent_or_unknown_and_unknown_is_never_resent(w, monkeypatch):
    set_up(w)
    res = _send(w, _route(w, monkeypatch, lambda a: a.deliver(store_too=False)))
    assert res.confirmed and res.message_id == str(w.aide.next_id) and res.chat_id == hr.route(w.data).chat_ref
    res = _send(w, _route(w, monkeypatch, lambda a: a.deliver("not_sent", store_too=False)), ref="support:checkin:2")
    assert res.state == "held" and not res.confirmed
    res = _send(w, _route(w, monkeypatch, lambda a: a.deliver("unknown", store_too=False)), ref="support:checkin:3")
    assert res.state == "unconfirmed" and not res.confirmed
    n = len(w.aide.sent)
    for _ in range(3):                                 # the restarted assistant polls again: never handed over again
        w.clock.now += timedelta(minutes=20)
        assert w.aide.poll(store_too=False)["handoffs"] == []
    res = _send(w, _route(w, monkeypatch, lambda a: a.deliver(store_too=False)), ref="support:checkin:3")
    assert res.state == "unconfirmed" and len(w.aide.sent) == n     # the same claim is never handed over again


def test_assistant_off_means_not_sent_and_controls_says_off(w, monkeypatch):
    set_up(w)
    w.clock.now += timedelta(minutes=5)                # no poll for five minutes: the assistant is off
    assert ra.text_route(w.data).read() is None
    assert relay_setup.command(w.data, {"op": "status"}, now=w.clock())["relay"]["assistant"] == "off"
    w.aide.poll()
    res = _send(w, _route(w, monkeypatch, lambda a: None))          # polled once, then never takes it
    assert res.state == "held" and res.reason == "channel:not_sent"
    st = relay_setup.command(w.data, {"op": "status"}, now=w.clock())["relay"]
    assert st["texts"] == {"sent": 0, "not_sent": 1, "unknown": 0}


def test_pause_ruby_lapses_a_waiting_text_instead_of_sending_it_later(w, monkeypatch):
    set_up(w)

    def assistant(a):
        paths.hold_path(w.data).write_text("phone stop")
        a.deliver(store_too=False)
    res = _send(w, _route(w, monkeypatch, assistant))
    assert res.state == "held" and w.aide.sent[-1] != "Did the library run happen?"


# ---------------------------------------------------------------- the reply rules

def asked(w, text="Is the library open on Sunday?"):
    from ruby import questions
    oid = offer(w, text=text, kind="question")
    questions.record_asked(w.conn, offer_id=oid, text=text, item_ref="tasks:1", lane="personal", category="routine",
                           topic="library", shadow=False, now=w.clock())
    sender.deliver_offer(w.conn, oid, data=w.data, now=w.clock(), transport=Boom(), revalidate=OK, work_taint=False,
                         channel_binding=hr.route(w.data))
    w.aide.deliver()
    return oid


def qstate(w, oid):
    return w.conn.execute("SELECT state FROM questions WHERE offer_id = ?", (oid,)).fetchone()[0]


def test_an_unquoted_answer_is_rubys_only_with_exactly_one_waiting_question(w):
    set_up(w)
    assert w.aide.say("yes")["owner"] == "assistant"               # nothing waits
    first = asked(w)
    assert w.aide.poll()["unquoted"] == ["no", "yes"]
    assert w.aide.say("maybe later")["owner"] == "assistant"       # not one of its exact answers
    assert w.aide.say("yes", user=OTHER)["owner"] == "assistant"   # not the confirmed person
    second = asked(w, text="Should the bike go in for service?")
    assert w.aide.poll()["unquoted"] == []
    got = w.aide.say("yes")
    assert got == {"owner": "assistant", "result": "ambiguous", "reply": None}
    assert (qstate(w, first), qstate(w, second)) == ("asked", "asked")
    w.conn.execute("UPDATE questions SET state = 'expired' WHERE offer_id = ?", (second,))
    w.conn.commit()
    got = w.aide.say("yes")
    assert got["owner"] == "ruby" and got["result"] == "answer" and qstate(w, first) == "answered"


def test_only_replies_to_ruby_or_an_exact_waiting_answer_are_rubys(w):
    set_up(w)
    handoff(w)
    w.aide.deliver()
    assert w.aide.say("what is the weather tomorrow?")["owner"] == "assistant"
    assert w.aide.say("thanks", reply_to="999")["owner"] == "assistant"     # a reply to the assistant's message
    assert w.aide.say("ok", chat="-1007", chat_type="group")["owner"] == "assistant"


@pytest.mark.parametrize("kw,result", [
    (dict(user=OTHER, name="Pat"), "not_owner"),
    (dict(is_bot=True), "assistant_message"),
    (dict(forwarded=True), "not_direct"),
    (dict(edited=True), "not_direct"),
    (dict(sent_at=T0 - timedelta(hours=1)), "too_late"),
])
def test_a_reply_from_anyone_else_a_bot_a_forward_an_edit_or_a_delayed_update_changes_nothing(w, kw, result):
    set_up(w)
    oid, _ = handoff(w)
    mid, = w.aide.deliver()
    got = w.aide.say("👍", reply_to=mid, **kw)
    assert got["owner"] == "ruby" and got["result"] == result and label(w, oid) is None


def test_a_repeated_update_counts_once(w):
    set_up(w)
    oid, _ = handoff(w)
    mid, = w.aide.deliver()
    assert w.aide.say("👍", reply_to=mid, mid="801")["result"] == "label"
    assert w.aide.say("👎", reply_to=mid, mid="801")["result"] == "replay" and label(w, oid) == "useful"


def test_another_chat_is_never_rubys(w):
    set_up(w)
    _, _ = handoff(w)
    mid, = w.aide.deliver()
    assert w.aide.say("👍", reply_to=mid, chat="5550009")["owner"] == "assistant"


# ---------------------------------------------------------------- day plans and Max support over the relay

def test_relay_fences_open_for_day_plans_and_support_only_when_bound_and_running(w):
    host = provider_runtime.RuntimeHost(inventory=lambda: {}, full_text=lambda: ra.text_route(w.data))
    enable_plugin_files(w.aide_home)
    hr.enable(w.data, host="aide", platform="telegram", target_sha256=ra.chat_digest("telegram", CHAT), now=w.clock(),
              confirm=hr.enable(w.data, host="aide", platform="telegram",
                                target_sha256=ra.chat_digest("telegram", CHAT), now=w.clock())["confirm_relay"])
    rt = provider_runtime.resolve(w.data, host)
    assert rt.fence("dayplan") == "channel:relay_only"             # set up by hand: nobody confirmed, as before
    hr.disconnect(w.data, now=w.clock(), conn=w.conn)
    set_up(w)
    rt = provider_runtime.resolve(w.data, host)
    assert rt.fence("dayplan") is None and rt.fence("support") is None and rt.relay_route is not None
    assert work_channels.carry(w.data, conn=w.conn, route=rt.text_route).work is False   # work never goes this way
    w.clock.now += timedelta(minutes=5)
    assert provider_runtime.resolve(w.data, host).fence("dayplan") == "channel:relay_only"   # assistant off


def test_the_real_scheduled_host_offers_the_relay_as_the_full_text_route(w, monkeypatch):
    from ruby import hermes_host as hh
    monkeypatch.setattr(hh, "_hermes", lambda: (None, None, None))      # no Hermes import in this unit test
    monkeypatch.setattr(hh, "verify_profile", lambda home: "ruby")
    monkeypatch.setattr(hh, "_reader", lambda registry, profile: (lambda *a, **k: None))
    monkeypatch.setattr(hh, "_inventory", lambda home: {})
    assert hh.build_host(w.data).full_text() is None                   # nothing set up: no full-text route
    set_up(w)
    host = hh.scheduled_host(w.data)
    assert host.full_text().read().identity == ra.text_route(w.data).read().identity
    rt = provider_runtime.resolve(w.data, host)
    assert rt.fence("dayplan") is None and rt.fence("support") is None


# ---------------------------------------------------------------- turning it off

def test_turn_off_names_the_earlier_way_and_restores_it_only_after_confirmation(w):
    set_up(w, earlier="Ruby's own Telegram chat")
    pv = relay_setup.command(w.data, {"op": "off"}, now=w.clock())
    assert pv["earlier"] == "Ruby's own Telegram chat" and pv["restores"] is True
    assert hr.status(w.data)["state"] == "active" and provider_runtime.messages_fenced(w.data)
    with pytest.raises(relay_setup.SetupError, match="relay:confirm_changed"):
        relay_setup.command(w.data, {"op": "off", "confirm": "f" * 12}, now=w.clock())
    out = relay_setup.command(w.data, {"op": "off", "confirm": pv["confirm"]}, now=w.clock())
    assert out == {"off": True, "restored": "Ruby's own Telegram chat", "hands_entry_removed": True}
    assert hr.status(w.data)["state"] == "off" and not provider_runtime.messages_fenced(w.data)
    assert sender.load_credentials(w.ruby).chat_id == "424242"


def test_turn_off_never_restores_a_way_the_user_had_turned_off(w):
    (w.data / relay_setup.DISCONNECTED).write_bytes(b"held\n")
    os.chmod(w.data / relay_setup.DISCONNECTED, 0o600)
    set_up(w, earlier=relay_setup.LABELS["none"])
    pv = relay_setup.command(w.data, {"op": "off"}, now=w.clock())
    assert pv["restores"] is False
    out = relay_setup.command(w.data, {"op": "off", "confirm": pv["confirm"]}, now=w.clock())
    assert out["restored"] is None and provider_runtime.messages_fenced(w.data)


def test_turn_off_holds_when_the_earlier_chat_changed_meanwhile(w):
    set_up(w, earlier="Ruby's own Telegram chat")
    write_env(w.ruby, chat="777777")                   # another chat now: never resumed silently
    pv = relay_setup.command(w.data, {"op": "off"}, now=w.clock())
    out = relay_setup.command(w.data, {"op": "off", "confirm": pv["confirm"]}, now=w.clock())
    assert out["restored"] is None and provider_runtime.messages_fenced(w.data)
    assert (w.data / relay_setup.DISCONNECTED).read_bytes() == b"held\n"

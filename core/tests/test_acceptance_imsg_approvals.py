"""Acceptance (ruby-fast-1213): the user's approval paths over iMessage, end to end through the installed plugin's
hooks (``pre_gateway_dispatch`` for replies, ``gateway_platform_event`` for tapbacks), for a Todoist action offer and
for a Day Driver plan (calendar blocks). Pins what approves, what denies, what is feedback only and what falls through
to the Hermes chat turn. Synthetic world only: invented binding, fake ``imsg rpc`` child, temp queues; no network,
no real profile, nothing executed (requests and grants are files in temp queues; no executor runs).
"""
from __future__ import annotations

import importlib.util
import json
import sys
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from dayplan_helpers import Routed, events, q, run, t
from imsg_helpers import CHAT_GUID, HANDLE, FakeImsg, write_binding
from send_helpers import Boom
from test_dayplan_live import incoming, live, plan_doc, world as day_world
from test_imsg_channel import T0, _ask, _deliver, _offer, grants, world  # noqa: F401  (fixture)

REPO = Path(__file__).resolve().parents[1]


class _Ctx:
    def __init__(self):
        self.hooks = {}

    def register_hook(self, name, cb):
        self.hooks.setdefault(name, []).append(cb)

    def __getattr__(self, name):
        raise AssertionError(f"plugin used ctx.{name}")


def _plugin(home: Path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setenv("RUBY_PACKAGE_DIR", str(REPO / "ruby"))
    name = f"ruby_feedback_acc_{id(home)}"
    spec = importlib.util.spec_from_file_location(name, REPO / "plugins" / "ruby_feedback" / "__init__.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    ctx = _Ctx()
    mod.register(ctx)
    mod.TRANSPORT = Boom()                        # Telegram must never be reached on the iMessage paths
    dispatch = ctx.hooks["pre_gateway_dispatch"][0]
    platform = ctx.hooks["gateway_platform_event"][0]

    def reply(text, reply_to, mid, at):
        monkeypatch.setenv("RUBY_NOW", at.isoformat())
        src = SimpleNamespace(platform=SimpleNamespace(value="imsg"), chat_id=CHAT_GUID, chat_type="dm",
                              is_bot=False, profile=None, user_id=HANDLE)
        ev = SimpleNamespace(text=text, source=src, reply_to_message_id=reply_to, internal=False, message_id=mid)
        return dispatch(event=ev, gateway=object(), session_store=None)

    def tapback(guid, reaction_type, at, is_add=True):
        monkeypatch.setenv("RUBY_NOW", at.isoformat())
        ack = {}
        assert platform(platform="imsg", event_type="reaction",
                        payload={"chat_id": CHAT_GUID, "message_id": guid, "reaction_type": reaction_type,
                                 "is_add": is_add, "ack": ack}) is None      # an observer: never a reply / turn
        return ack.get("result")
    return SimpleNamespace(reply=reply, tapback=tapback)


def _requests(root: Path) -> list:
    return sorted((root / "incoming").glob("*.json"))


def _proposal(conn, pid):
    return dict(conn.execute("SELECT status, request_id FROM proposals WHERE id = ?", (pid,)).fetchone())


def _label(conn, oid):
    r = conn.execute("SELECT label, reaction, source FROM feedback WHERE offer_id = ?", (oid,)).fetchone()
    return None if r is None else dict(r)


# ---------- Todoist: ask-level reschedule offer sent over iMessage ----------

def _todoist(world, monkeypatch):
    from ruby import store
    write_binding(world.home, world.fake)
    world.fake.set({"send": {"ok": "G-ASK"}})
    conn = store.open_store(world.data)
    oid = _offer(conn)
    assert _deliver(conn, world, oid) == "confirmed"
    pid = _ask(conn, oid)
    return conn, oid, pid, _plugin(world.home, monkeypatch)


def test_todoist_like_tapback_then_go_reply_approves_exactly_once(world, monkeypatch):
    conn, oid, pid, p = _todoist(world, monkeypatch)
    # 1) a like tapback is feedback only: label, no grant, no request, proposal still waiting
    assert p.tapback("G-ASK", "like", T0 + timedelta(minutes=1)) == "labelled"
    assert _label(conn, oid)["label"] == "useful"
    assert grants(world.root) == [] and _requests(world.root) == []
    assert _proposal(conn, pid)["status"] == "offered"
    # 2) the explicit reply "go" bound to that exact GUID: one grant, one request, one confirmation text
    world.fake.set({"send": {"ok": "G-CONF1"}})
    n = len(world.fake.calls("send"))
    assert p.reply("go", "G-ASK", "A1B2C3D4-A001", T0 + timedelta(minutes=2)) == {"action": "skip",
                                                                             "reason": "ruby_consent"}
    gs, reqs = grants(world.root), _requests(world.root)
    assert len(gs) == 1 and len(reqs) == 1
    doc = json.loads(reqs[0].read_text())
    assert doc["action_type"] == gs[0]["action_type"] == "todoist.reschedule"
    assert doc["request_id"] == gs[0]["request_id"] and gs[0]["source"]["message_id"] == "imsg:A1B2C3D4-A001"
    assert _proposal(conn, pid)["status"] == "requested"
    texts = world.fake.texts()[n:]
    assert len(texts) == 1 and texts[0].startswith("RUBY ") and "doing it now" in texts[0]
    # 3) a repeated "go" never re-applies (no second grant / request / "doing it now")
    world.fake.set({"send": {"ok": "G-CONF2"}})
    n = len(world.fake.calls("send"))
    p.reply("go", "G-ASK", "A1B2C3D4-A002", T0 + timedelta(minutes=3))
    assert len(grants(world.root)) == 1 and len(_requests(world.root)) == 1
    assert not any("doing it now" in x for x in world.fake.texts()[n:])


def test_todoist_denial_by_tapback_or_no_writes_nothing_and_no_reaches_the_chat_turn(world, monkeypatch):
    conn, oid, pid, p = _todoist(world, monkeypatch)
    n = len(world.fake.calls("send"))
    # dislike tapback: labels not_useful; by design (Phase A D1) it neither approves nor declines the proposal
    assert p.tapback("G-ASK", "dislike", T0 + timedelta(minutes=1)) == "labelled"
    assert _label(conn, oid)["label"] == "not_useful"
    assert _proposal(conn, pid)["status"] == "offered"
    # a plain-language "no" bound to the offer is not handled by Ruby's code: it continues to the chat turn (None)
    assert p.reply("no", "G-ASK", "A1B2C3D4-A003", T0 + timedelta(minutes=2)) is None
    assert p.reply("not now", "G-ASK", "A1B2C3D4-A004", T0 + timedelta(minutes=3)) is None
    assert grants(world.root) == [] and _requests(world.root) == [] and len(world.fake.calls("send")) == n
    assert _proposal(conn, pid)["status"] == "offered"
    # the open offer lapses: a "go" after the 24 h ask window applies nothing
    out = p.reply("go", "G-ASK", "A1B2C3D4-A005", T0 + timedelta(hours=25))
    assert out != {"action": "skip", "reason": "ruby_consent"}
    assert grants(world.root) == [] and _requests(world.root) == []


# ---------- Calendar: Day Driver plan message sent over iMessage ----------

@pytest.fixture
def daywatch(tmp_path, monkeypatch):
    from ruby.hands import queue as hqueue
    home = tmp_path / "profiles" / "ruby"
    data = home / "workspace"
    data.mkdir(parents=True)
    monkeypatch.setenv("RUBY_DATA", str(data))
    for k in ("RUBY_MODE", "RUBY_GPU_LEASE", "RUBY_NOW", "HERMES_HOME", "RUBY_PACKAGE_DIR"):
        monkeypatch.delenv(k, raising=False)
    calq, handq = tmp_path / "ruby-requests", tmp_path / "hands-queue"
    hqueue.ensure(calq)
    hqueue.ensure(handq)
    monkeypatch.setenv("RUBY_CALENDAR_QUEUE", str(calq))
    monkeypatch.setenv("RUBY_HANDS_QUEUE", str(handq))
    fake = FakeImsg(tmp_path / "imsgfake", monkeypatch)
    live(data)                                     # Day Driver live (synthetic calendar id), Ruby pilot
    write_binding(home, fake)                      # iMessage is the profile's channel
    fake.set({"send": {"ok": "G-PLAN"}})
    tg = Boom()
    run(t(8, 0), day_world(), Routed(plans=[plan_doc()]), tg)
    assert tg.calls == []                          # nothing went to Telegram
    rows = events(data, "ping", ping_kind="plan_offer", outcome="sent")
    assert len(rows) == 1 and rows[0]["chat_id"] == CHAT_GUID and rows[0]["message_id"] == "G-PLAN"
    assert incoming(calq) == [] and grants(calq) == []          # nothing on the calendar before consent
    return SimpleNamespace(home=home, data=data, calq=calq, handq=handq, fake=fake,
                           plugin=_plugin(home, monkeypatch))


def _plan(data):
    return q(data, "SELECT accepted_at, declined_at FROM day_plans")[0]


def test_calendar_tapbacks_on_the_plan_message_approve_nothing(daywatch):
    w = daywatch
    for rt in ("like", "love", "dislike"):
        code = w.plugin.tapback("G-PLAN", rt, t(8, 2))
        assert code in ("no_label", "labelled")
        assert incoming(w.calq) == [] and grants(w.calq) == []
        assert _plan(w.data)["accepted_at"] is None
    # observed in acceptance: the codes are "no_label" -- record_tapback knows only offer
    # deliveries and rhythm runs, so an iMessage 👎 does not decline the plan (a Telegram 👎 does). Not pinned here:
    # only "never approves" is the contract.


def test_calendar_no_reply_reaches_the_chat_turn_and_writes_nothing(daywatch):
    w = daywatch
    n = len(w.fake.calls("send"))
    assert w.plugin.reply("no", "G-PLAN", "A1B2C3D4-A101", t(8, 4)) is None
    assert incoming(w.calq) == [] and grants(w.calq) == [] and len(w.fake.calls("send")) == n
    assert _plan(w.data) == {"accepted_at": None, "declined_at": None}


def test_calendar_go_reply_puts_exactly_the_shown_blocks_with_grants_once(daywatch):
    from ruby.hands import authority
    w = daywatch
    w.fake.set({"send": {"ok": "G-CONF-PLAN"}})
    n = len(w.fake.calls("send"))
    assert w.plugin.reply("go", "G-PLAN", "A1B2C3D4-A102", t(8, 5)) == {"action": "skip", "reason": "ruby_consent"}
    docs = {d["request_id"]: d for d in incoming(w.calq)}
    gs = grants(w.calq)
    assert docs and len(gs) == len(docs)
    for g in gs:
        d = docs[g["request_id"]]
        assert d["action_type"] == g["action_type"] == "calendar.block.create"
        assert g["params_sha256"] == authority.params_sha256(d["params"])
        assert g["source"]["message_id"] == "imsg:A1B2C3D4-A102"
    assert _plan(w.data)["accepted_at"] is not None
    texts = w.fake.texts()[n:]
    assert len(texts) == 1 and texts[0].startswith("RUBY ") and "on your Ruby calendar" in texts[0]
    assert grants(w.handq) == []                       # no Todoist write rides on the calendar consent
    # a second go: nothing new is queued or granted
    w.fake.set({"send": {"ok": "G-CONF-PLAN2"}})
    w.plugin.reply("go", "G-PLAN", "A1B2C3D4-A103", t(8, 6))
    assert len(incoming(w.calq)) == len(docs) and len(grants(w.calq)) == len(gs)


def test_calendar_go_under_hold_is_refused_before_any_grant(daywatch):
    from ruby import paths
    w = daywatch
    paths.hold_path(w.data).write_text("2026-11-23T08:04:00-05:00")
    w.fake.set({"send": {"ok": "G-CONF-HOLD"}})
    w.plugin.reply("go", "G-PLAN", "A1B2C3D4-A104", t(8, 5))
    assert incoming(w.calq) == [] and grants(w.calq) == []
    assert _plan(w.data)["accepted_at"] is None

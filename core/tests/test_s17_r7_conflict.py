"""S17 R7 (v0.18.2, Kanban t_57c86895) — ask before removing a conflicting Ruby block.

A busy meeting lands on Ruby blocks and no allowed same-day slot is left. Ruby never submits a grantless
``calendar.block.remove`` (the executor's only standing policy is the same-day no-reply move). Instead she sends ONE
conflict question (``conflict_ask``) listing the exact blocks; only the authorized user's reply ``remove`` (or ``go`` /
``do it``) *to that message*, while not held / stopped and before the offer expires, issues one exact single-use grant
per remove request (bound to that block's request id, action and params). No reply or ``keep`` leaves every block on
the calendar and the conflict visibly pending / declined — never resolved. Replies arrive through the ``ruby_feedback``
plugin's registered ``pre_gateway_dispatch`` hook. Invented world and ids; fakes only; nothing reaches a network.
"""
from __future__ import annotations

import importlib.util
import json
import sys
from datetime import timedelta
from types import SimpleNamespace

import pytest

from conftest import REPO
from dayplan_helpers import cal, events, q, run, t
from s17_helpers import CHAT, STRANGER, USER
from send_helpers import FakeTelegram
from test_dayplan_live import hands_incoming, incoming, plan_msg, planned, world  # noqa: F401
from test_dayplan_live import queues  # noqa: F401  (fixture)

OFFSITE = ("2026-11-23T09:45:00-05:00", "2026-11-23T18:00:00-05:00")


class FakeCtx:
    def __init__(self):
        self.hooks = {}

    def register_hook(self, name, cb):
        self.hooks.setdefault(name, []).append(cb)


@pytest.fixture
def pdata(tmp_path, monkeypatch):
    """Ruby's workspace inside an invented profile home (``<tmp>/profiles/ruby/workspace``) so the plugin finds it."""
    d = tmp_path / "profiles" / "ruby" / "workspace"
    d.mkdir(parents=True)
    monkeypatch.setenv("RUBY_DATA", str(d))
    for k in ("RUBY_MODE", "RUBY_GPU_LEASE", "RUBY_NOW", "HERMES_HOME", "RUBY_PACKAGE_DIR"):
        monkeypatch.delenv(k, raising=False)
    return d


def _hook(pdata, monkeypatch):
    home = pdata.parent
    with (home / ".env").open("a") as fh:
        fh.write(f"TELEGRAM_ALLOWED_USERS={USER}\n")
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setenv("RUBY_PACKAGE_DIR", str(REPO / "ruby"))
    name = f"ruby_feedback_r7_{id(home)}"
    spec = importlib.util.spec_from_file_location(name, REPO / "plugins" / "ruby_feedback" / "__init__.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    ctx = FakeCtx()
    mod.register(ctx)
    mod.TRANSPORT = FakeTelegram()
    cb = ctx.hooks["pre_gateway_dispatch"][0]

    def call(text, reply_to, at, *, mid="960", user=USER, chat=CHAT):
        monkeypatch.setenv("RUBY_NOW", at.isoformat())
        src = SimpleNamespace(platform=SimpleNamespace(value="telegram"), chat_id=chat, chat_type="dm", is_bot=False,
                              profile=None, user_id=user)
        ev = SimpleNamespace(text=text, source=src, reply_to_message_id=reply_to, internal=False, message_id=mid)
        return cb(event=ev, gateway=object(), session_store=None)
    return SimpleNamespace(call=call, mod=mod)


def _conflict_world():
    w = world()
    w.add(cal("offsite", OFFSITE[0], end=OFFSITE[1], title="Offsite"), appears=t(9, 20))
    return w


@pytest.fixture
def conflict(pdata, queues, monkeypatch):     # noqa: F811
    """Plan at 08:00, the user's exact ``go`` (through the hook) at 08:05, offsite meeting appears at 09:20."""
    calq, handq = queues
    w, r, tg = planned(pdata, w=_conflict_world())
    h = _hook(pdata, monkeypatch)
    out = h.call("go", plan_msg(pdata), t(8, 5), mid="901")
    assert out == {"action": "skip", "reason": "ruby_consent"}
    creates = len(incoming(calq))
    assert creates >= 1
    now = t(9, 20)
    ask = None
    for _ in range(4):                  # the question respects the ping cadence (spacing after a start nudge)
        run(now, w, r, tg)
        rows = [e for e in events(pdata, "ping", ping_kind="conflict_ask") if e["outcome"] == "sent"]
        if rows:
            ask = rows[-1]
            break
        now += timedelta(minutes=10)
    return SimpleNamespace(calq=calq, handq=handq, w=w, r=r, tg=tg, h=h, ask=ask, at=now, creates=creates,
                           data=pdata)


def removes(calq):
    return [d for d in incoming(calq) if d["action_type"] == "calendar.block.remove"]


def grants(calq):
    return [json.loads(p.read_text()) for p in sorted((calq / "grants").glob("*.json"))]


def offered(c):
    return sorted(b["block_id"] for b in json.loads(c.ask["blocks"]))


def bstate(data):
    return {b["block_id"]: b["state"] for b in q(data, "SELECT block_id, state FROM day_blocks")}


# ---------- the question replaces the grantless remove ----------

def test_no_slot_conflict_asks_once_and_submits_nothing_without_consent(conflict):
    c = conflict
    assert c.ask is not None, "no conflict question was sent"
    assert c.ask["block_id"] is None and len(offered(c)) == 2
    assert "reply remove" in c.ask["text"].lower()
    assert removes(c.calq) == []                                     # no grantless remove ever reaches the queue
    assert [e for e in events(c.data, "request", action="calendar.block.remove")] == []
    assert all(bstate(c.data)[b] == "planned" for b in offered(c))
    run(c.at + timedelta(minutes=30), c.w, c.r, c.tg)               # pending: no second question, still no request
    assert len([e for e in events(c.data, "ping", ping_kind="conflict_ask") if e["outcome"] == "sent"]) == 1
    assert removes(c.calq) == []


def test_exact_remove_reply_through_the_hook_removes_only_the_offered_blocks_with_exact_grants(conflict):
    from ruby.hands import authority
    c = conflict
    before = {p.name for p in (c.calq / "incoming").glob("*.json")}
    out = c.h.call("remove", c.ask["message_id"], c.at + timedelta(minutes=2), mid="961")
    assert out == {"action": "skip", "reason": "ruby_consent"}
    docs = removes(c.calq)
    assert sorted(b["block_id"] for d in docs for b in d["params"]["blocks"]) == offered(c)
    assert all(len(d["params"]["blocks"]) == 1 and d["params"]["blocks"][0] == {"block_id": d["params"]["blocks"][0]
                                                                                ["block_id"]} for d in docs)
    new = {p.name for p in (c.calq / "incoming").glob("*.json")} - before
    assert len(new) == len(docs) == 2                                  # nothing else was submitted
    gs = {g["request_id"]: g for g in grants(c.calq)}
    for d in docs:
        g = gs[d["request_id"]]
        assert g["action_type"] == "calendar.block.remove"
        assert g["params_sha256"] == authority.params_sha256(d["params"])
        assert g["source"] == {"chat_id": CHAT, "message_id": "961", "user_id": USER}
    assert hands_incoming(c.handq) == []                             # Todoist untouched
    st = bstate(c.data)
    assert all(st[b] == "dropped" for b in offered(c))
    assert [b for b, s in st.items() if b not in offered(c) and s == "dropped"] == []


@pytest.mark.parametrize("word", ["go", "do it", "Remove"])
def test_go_or_do_it_on_the_conflict_question_binds_only_to_that_offer(conflict, word):
    c = conflict
    creates = [d for d in incoming(c.calq) if d["action_type"] == "calendar.block.create"]
    c.h.call(word, c.ask["message_id"], c.at + timedelta(minutes=2), mid="962")
    assert sorted(b["block_id"] for d in removes(c.calq) for b in d["params"]["blocks"]) == offered(c)
    assert [d for d in incoming(c.calq) if d["action_type"] == "calendar.block.create"] == creates   # no plan re-apply


def test_no_reply_leaves_every_block_and_the_conflict_pending(conflict):
    from ruby import store
    from ruby.dayplan import driver
    c = conflict
    now = c.at
    while now < t(18, 0):
        now += timedelta(minutes=20)
        run(now, c.w, c.r, c.tg)
    assert removes(c.calq) == [] and grants_for(c, "calendar.block.remove") == []
    assert all(bstate(c.data)[b] == "planned" for b in offered(c))
    conn = store.open_store(c.data)
    try:
        plan = conn.execute("SELECT * FROM day_plans ORDER BY id DESC LIMIT 1").fetchone()
        line = driver.digest_line(conn, plan)
    finally:
        conn.close()
    assert "conflicts pending 2 declined 0" in line and "resolved" not in line


def grants_for(c, action):
    return [g for g in grants(c.calq) if g["action_type"] == action]


def test_keep_declines_visibly_and_writes_nothing(conflict):
    from ruby import store
    from ruby.dayplan import driver
    c = conflict
    out = c.h.call("keep", c.ask["message_id"], c.at + timedelta(minutes=2), mid="963")
    assert out == {"action": "skip", "reason": "ruby_consent"}
    assert removes(c.calq) == [] and grants_for(c, "calendar.block.remove") == []
    assert all(bstate(c.data)[b] == "left" for b in offered(c))
    conn = store.open_store(c.data)
    try:
        line = driver.digest_line(conn, conn.execute("SELECT * FROM day_plans ORDER BY id DESC LIMIT 1").fetchone())
    finally:
        conn.close()
    assert "conflicts pending 0 declined 2" in line and "resolved" not in line
    c.h.call("remove", c.ask["message_id"], c.at + timedelta(minutes=4), mid="964")   # a declined offer is closed
    assert removes(c.calq) == []


def test_a_replayed_reply_issues_nothing_more(conflict):
    c = conflict
    c.h.call("remove", c.ask["message_id"], c.at + timedelta(minutes=2), mid="965")
    n, g = len(removes(c.calq)), len(grants(c.calq))
    c.h.call("remove", c.ask["message_id"], c.at + timedelta(minutes=3), mid="966")
    c.h.call("remove", c.ask["message_id"], c.at + timedelta(minutes=3), mid="965")
    assert len(removes(c.calq)) == n == 2 and len(grants(c.calq)) == g


@pytest.mark.parametrize("who", [dict(user=STRANGER), dict(chat="777000")])
def test_wrong_user_or_chat_issues_nothing(conflict, who):
    c = conflict
    c.h.call("remove", c.ask["message_id"], c.at + timedelta(minutes=2), mid="967", **who)
    assert removes(c.calq) == [] and grants_for(c, "calendar.block.remove") == []
    assert all(bstate(c.data)[b] == "planned" for b in offered(c))


def test_remove_to_another_message_is_not_consent(conflict):
    c = conflict
    c.h.call("remove", plan_msg(c.data), c.at + timedelta(minutes=2), mid="968")       # the plan message
    c.h.call("go", plan_msg(c.data), c.at + timedelta(minutes=2), mid="969")           # plan go is not removal
    c.h.call("remove", "999999", c.at + timedelta(minutes=2), mid="970")               # unknown message
    c.h.call("remove", None, c.at + timedelta(minutes=2), mid="971")                   # not a reply at all
    assert removes(c.calq) == [] and grants_for(c, "calendar.block.remove") == []


def test_an_expired_offer_issues_nothing(conflict):
    from ruby.dayplan import driver
    c = conflict
    late = c.at + driver.CONFLICT_TTL + timedelta(minutes=1)
    c.h.call("remove", c.ask["message_id"], late, mid="972")
    assert removes(c.calq) == [] and grants_for(c, "calendar.block.remove") == []


def test_consent_arriving_while_held_is_refused_before_any_grant(conflict):
    from ruby import paths
    c = conflict
    paths.hold_path(c.data).write_text("2026-11-23T09:00:00-05:00 cli\n")
    out = c.h.call("remove", c.ask["message_id"], c.at + timedelta(minutes=2), mid="973")
    assert out == {"action": "skip", "reason": "ruby_consent"}                       # answered with a fixed text
    assert removes(c.calq) == [] and grants_for(c, "calendar.block.remove") == []
    assert all(bstate(c.data)[b] == "planned" for b in offered(c))


def test_phone_pause_then_consent_is_refused(conflict):
    c = conflict
    c.h.call("pause 2h", None, c.at + timedelta(minutes=1), mid="974")
    c.h.call("remove", c.ask["message_id"], c.at + timedelta(minutes=2), mid="975")
    assert removes(c.calq) == [] and grants_for(c, "calendar.block.remove") == []


def test_stop_voids_the_offer_even_after_resume(conflict):
    c = conflict
    c.h.call("stop", None, c.at + timedelta(minutes=1), mid="976")
    c.h.call("remove", c.ask["message_id"], c.at + timedelta(minutes=2), mid="977")
    c.h.call("resume", None, c.at + timedelta(minutes=3), mid="978")
    c.h.call("remove", c.ask["message_id"], c.at + timedelta(minutes=4), mid="979")
    assert removes(c.calq) == [] and grants_for(c, "calendar.block.remove") == []


def test_an_offer_whose_blocks_changed_is_refused(conflict):
    from ruby import store
    c = conflict
    bid = offered(c)[0]
    conn = store.open_store(c.data)
    try:
        conn.execute("UPDATE day_blocks SET start = ?, \"end\" = ? WHERE block_id = ?",
                     ("2026-11-23T17:00:00-05:00", "2026-11-23T17:30:00-05:00", bid))
        conn.commit()
    finally:
        conn.close()
    c.h.call("remove", c.ask["message_id"], c.at + timedelta(minutes=2), mid="980")
    assert removes(c.calq) == [] and grants_for(c, "calendar.block.remove") == []


def test_shadow_conflict_is_a_would_question_and_no_request(data_dir):
    from dayplan_helpers import Routed, setup
    from test_dayplan_live import plan_doc
    setup(data_dir)
    w = _conflict_world()
    r = Routed(plans=[plan_doc()])
    run(t(8, 0), w, r)
    for hh, mm in ((9, 20), (9, 30), (9, 40)):
        run(t(hh, mm), w, r)
    asks = [e for e in events(data_dir, "ping", ping_kind="conflict_ask") if e["outcome"] == "would"]
    assert len(asks) == 1
    assert events(data_dir, "request", action="calendar.block.remove") == []

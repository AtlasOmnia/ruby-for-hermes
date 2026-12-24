"""Check-in style x natural replies on the real paths: the approved default, the fail-safe, consent and stale days.

- Every style (no settings = adaptive, adaptive, conversational, quick_replies) x soft / accepted plan: the end check
  that leaves through the real tick -> driver -> Live.send path (fake Telegram) has that style's wording, and the
  natural replies to it, sent through the ``ruby_feedback`` plugin's registered ``pre_gateway_dispatch`` hook from
  the authenticated user, behave identically in every style (same confirmations, same writes, same queues).
- Settings that exist but cannot be used (unreadable, invalid, another profile's) fail safe to the exact legacy
  quick-replies text; replies behave the same there too.
- A bare "yes" to "All done?" is never ``done`` (a consent word never performs an action except the exact ``go``):
  Ruby asks for the explicit word and writes nothing outside its own store. "no" is "not yet" (a question).
- A natural reply to an earlier day's check-in never asks back, never marks it and never writes anything.
- WORK-lane check-ins stay pointer-only in every style; over iMessage the chosen style leaves and yes / no ask back.
- Strangers get nothing in any style.
Invented world and data only; fakes for Telegram and both queues; no network, model, cron or real profile.
"""
from __future__ import annotations

import importlib.util
import json
import sys
from types import SimpleNamespace

import pytest

from dayplan_helpers import blocks, events, item, pin_check_in_style, q, run, t
from send_helpers import CHAT, FakeTelegram
from test_dayplan_live import (accept, check_msg, hands_incoming, incoming, plan_doc, plan_msg, planned,  # noqa: F401
                               reply)
from test_dayplan_live import queues  # noqa: F401  (fixture)
from test_acceptance_imsg_approvals import daywatch  # noqa: F401  (fixture: Day Driver live over a bound iMessage chat)
from test_dayplan_natural_replies import _assert_asked_only, _b1, _ev_id, _snapshot

ONE = plan_doc(item("todoist:1", 30))           # one 30-minute block, 09:10-09:40 after the invented meeting
STRANGER = "31337"
MENU_SOFT = "done? Reply done · +30 · later · skip"
MENU_ACCEPTED = "done? Reply done · +30 · later · tomorrow · skip"
STYLES = (None, "adaptive", "conversational", "quick_replies")
UNUSABLE = ("unreadable", "invalid", "wrong_profile")


def _end_check(data_dir, *, accepted=True, style=None):
    if style is not None:
        pin_check_in_style(data_dir, style)
    w, r, tg = planned(data_dir, doc=ONE)
    if accepted:
        accept(data_dir)
    run(t(9, 10), w, r, tg)
    run(t(9, 40), w, r, tg)
    return w, r, tg, check_msg(data_dir)


def _spoil(data_dir, how):
    """Make the stored Controls settings unusable in one of three ways (the file exists in every case)."""
    from ruby import controls
    f = data_dir / "controls" / "settings.json"
    if how == "unreadable":
        f.parent.mkdir(exist_ok=True)
        f.write_text("{not json")
    elif how == "invalid":
        pin_check_in_style(data_dir, "adaptive")
        raw = json.loads(f.read_text())
        raw["follow_through"]["check_in_style"] = "chatty"
        f.write_text(json.dumps(raw))
    else:
        pin_check_in_style(data_dir, "adaptive")
        raw = json.loads(f.read_text())
        raw["profile"] = "someone-else"
        f.write_text(json.dumps(raw))
    state = controls.effective(data_dir, t(7, 0))
    assert state.source_state == "invalid" and state.check_in_style == "quick_replies", how


# ---------- the classifier: yes / no to the completion question ----------

@pytest.mark.parametrize("text", ["yes", "Yes.", "yep", "Yeah!", "yup", "y"])
def test_yes_to_the_completion_question_is_a_question_never_done(text):
    from ruby.dayplan import replies
    assert replies.classify(text, ping_kind="end_check") == ("clarify", "yes")
    assert replies.classify(text, ping_kind="start_nudge") is None          # a start nudge asks nothing
    assert replies.classify(text, ping_kind="ask_shape") == ("clarify", "shape")
    assert replies.classify(text, ping_kind="plan_offer") == ("clarify", "plan")   # never go


@pytest.mark.parametrize("text", ["no", "Nope", "nah", "not really", "no, not yet"])
def test_no_to_the_completion_question_is_not_yet(text):
    from ruby.dayplan import replies
    assert replies.classify(text, ping_kind="end_check") == ("clarify", "not_yet")
    assert replies.classify(text, ping_kind="start_nudge") is None
    assert replies.classify(text, ping_kind="ask_shape") == ("clarify", "shape")


def test_yes_and_no_never_shadow_a_legacy_word():
    from ruby.dayplan import driver, replies
    assert not (replies.YES | replies.NO) & (set(driver.REPLY_WORDS) | set(driver.SHAPE_WORDS) | set(driver.GO_WORDS))
    assert not (replies.YES | replies.NO) & set(replies.ALIASES)
    for p in replies.YES | replies.NO:                    # nothing yes-like is ever an action word
        for kind in ("start_nudge", "end_check", "ask_shape", "plan_offer"):
            got = replies.classify(p, ping_kind=kind)
            assert got is None or got[0] == "clarify", (p, kind)


# ---------- yes / no on the real reply path ----------

@pytest.mark.parametrize("accepted", [True, False], ids=["accepted", "soft"])
@pytest.mark.parametrize("text", ["yes", "Yep!"])
def test_yes_asks_for_done_and_writes_nothing_then_done_works(data_dir, queues, accepted, text):
    from ruby.dayplan import replies
    calq, handq = queues
    w, r, tg, mid = _end_check(data_dir, accepted=accepted)
    snap = _snapshot(data_dir, calq, handq)
    out = reply(data_dir, mid, text, t(9, 45))
    assert out["kind"] == "clarify" and out["clarify"] == "yes"
    assert out["confirm"] == replies.CLARIFY["yes"] == "Nothing changed yet. To mark it done, reply done."
    _assert_asked_only(snap, _snapshot(data_dir, calq, handq), _ev_id(data_dir, mid), t(9, 45))
    assert _b1(data_dir)["state"] == "planned"
    done = reply(data_dir, mid, "done", t(9, 46), msg="951")                # the explicit word still works
    assert done == {"target": "dayplan", "event": done["event"], "kind": "close"}
    marks = [d for d in incoming(calq) if d["action_type"] == "calendar.block.mark_done"]
    assert len(marks) == (1 if accepted else 0) and hands_incoming(handq) == []


def test_unanswered_yes_never_becomes_done_or_a_move(data_dir, queues):
    calq, handq = queues
    w, r, tg, mid = _end_check(data_dir)
    cal_before = len(incoming(calq))
    reply(data_dir, mid, "yes", t(9, 45))
    for hh, mm in ((10, 10), (10, 30), (11, 0)):
        run(t(hh, mm), w, r, tg)
    b = _b1(data_dir)
    assert b["state"] == "left" and b["done_at"] is None
    assert events(data_dir, "request", action="calendar.block.move") == []
    assert len(incoming(calq)) == cal_before and hands_incoming(handq) == []


def test_no_is_not_yet_and_writes_nothing(data_dir, queues):
    from ruby.dayplan import replies
    calq, handq = queues
    w, r, tg, mid = _end_check(data_dir)
    snap = _snapshot(data_dir, calq, handq)
    out = reply(data_dir, mid, "nope", t(9, 45))
    assert out["kind"] == "clarify" and out["confirm"] == replies.CLARIFY["not_yet"]
    _assert_asked_only(snap, _snapshot(data_dir, calq, handq), _ev_id(data_dir, mid), t(9, 45))


def test_yes_from_a_stranger_does_nothing(data_dir, queues):
    from ruby import feedback
    from test_dayplan_live import _conn
    calq, handq = queues
    w, r, tg, mid = _end_check(data_dir)
    snap = _snapshot(data_dir, calq, handq)
    conn = _conn(data_dir)
    try:
        out = feedback.record_text_feedback(conn, home_chat_id=CHAT, chat_id=CHAT, chat_type="private",
                                            from_bot=False, reply_to_message_id=mid, text="yes", now=t(9, 45),
                                            sender_id=STRANGER, allowed_users={CHAT}, message_id="977")
    finally:
        conn.close()
    assert out is None and _snapshot(data_dir, calq, handq) == snap


# ---------- stale: an earlier day's check-in ----------

@pytest.mark.parametrize("text", ["let's do that after lunch", "I'm still working on it", "yes", "give me an hour",
                                  "not yet"])
def test_natural_reply_to_yesterdays_check_in_never_asks_or_marks(data_dir, queues, text):
    calq, handq = queues
    w, r, tg, mid = _end_check(data_dir)            # Monday's end check, never answered, no later tick ran
    snap = _snapshot(data_dir, calq, handq)
    out = reply(data_dir, mid, text, t(9, 45, day=24))                      # Tuesday morning
    assert out["kind"] == "stale" and out["confirm"] == "That check-in is already closed. Nothing changed."
    assert _snapshot(data_dir, calq, handq) == snap                         # nothing at all, not even a marker


def test_still_working_repeated_on_a_later_day_is_stale(data_dir, queues):
    calq, handq = queues
    w, r, tg, mid = _end_check(data_dir)
    assert reply(data_dir, mid, "still working on it", t(9, 45))["kind"] == "ack"
    snap = _snapshot(data_dir, calq, handq)
    out = reply(data_dir, mid, "still working on it", t(9, 45, day=24), msg="952")
    assert out["kind"] == "stale" and _snapshot(data_dir, calq, handq) == snap


def test_natural_yes_to_yesterdays_plan_message_is_not_handled_and_never_go(data_dir, queues):
    calq, handq = queues
    w, r, tg = planned(data_dir, doc=ONE)
    snap = _snapshot(data_dir, calq, handq)
    assert reply(data_dir, plan_msg(data_dir), "sounds good", t(8, 5, day=24)) is None
    out = reply(data_dir, plan_msg(data_dir), "go", t(8, 6, day=24), msg="902")   # the legacy expiry rule
    assert out["accepted"] is False and out["reason"] == "expired"
    assert _snapshot(data_dir, calq, handq) == snap


# ---------- unusable settings: the legacy wording, same replies ----------

@pytest.mark.parametrize("accepted", [False, True], ids=["soft", "accepted"])
@pytest.mark.parametrize("how", UNUSABLE)
def test_unusable_settings_send_the_exact_legacy_check_and_yes_still_asks(data_dir, queues, how, accepted):
    from ruby.dayplan import replies
    calq, handq = queues
    if how == "unreadable":
        # A plan created before the settings were corrupted must no longer send a check.
        w, r, tg = planned(data_dir, doc=ONE)
        if accepted:
            accept(data_dir)
        _spoil(data_dir, how)
        before = len(tg.calls)
        snap = _snapshot(data_dir, calq, handq)
        for minute in (10, 40):
            run(t(9, minute), w, r, tg)
        assert len(tg.calls) == before and _snapshot(data_dir, calq, handq) == snap
        return
    _spoil(data_dir, how)
    w, r, tg = planned(data_dir, doc=ONE)
    if accepted:
        accept(data_dir)
    run(t(9, 10), w, r, tg)
    run(t(9, 40), w, r, tg)
    mid = check_msg(data_dir)
    check = [e for e in events(data_dir, "ping", ping_kind="end_check") if e["message_id"] == mid][-1]
    assert check["text"].endswith(": " + (MENU_ACCEPTED if accepted else MENU_SOFT)), (how, check["text"])
    snap = _snapshot(data_dir, calq, handq)
    out = reply(data_dir, mid, "yes", t(9, 45))
    assert out["kind"] == "clarify" and out["confirm"] == replies.CLARIFY["yes"]
    _assert_asked_only(snap, _snapshot(data_dir, calq, handq), _ev_id(data_dir, mid), t(9, 45))


# ---------- every style, the actual message and the authenticated response path (plugin hook) ----------

def _hook(monkeypatch, d):
    from conftest import REPO
    with (d.parent / ".env").open("a") as fh:
        fh.write(f"TELEGRAM_ALLOWED_USERS={CHAT}\n")
    monkeypatch.setenv("HERMES_HOME", str(d.parent))
    monkeypatch.setenv("RUBY_PACKAGE_DIR", str(REPO / "ruby"))
    name = f"ruby_feedback_checkin_{id(d)}"
    spec = importlib.util.spec_from_file_location(name, REPO / "plugins" / "ruby_feedback" / "__init__.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)

    class Ctx:
        def __init__(self):
            self.hooks: dict = {}

        def register_hook(self, n, cb):
            self.hooks.setdefault(n, []).append(cb)
    ctx = Ctx()
    mod.register(ctx)
    mod.TRANSPORT = hook_tg = FakeTelegram()
    cb = ctx.hooks["pre_gateway_dispatch"][0]

    def call(text, reply_to, at, mid, user=CHAT):
        monkeypatch.setenv("RUBY_NOW", at.isoformat())
        src = SimpleNamespace(platform=SimpleNamespace(value="telegram"), chat_id=CHAT, chat_type="dm", is_bot=False,
                              profile=None, user_id=user)
        ev = SimpleNamespace(text=text, source=src, reply_to_message_id=reply_to, internal=False, message_id=mid)
        return cb(event=ev, gateway=object(), session_store=None)
    return call, hook_tg


def _one_day(tmp_path, monkeypatch, style, accepted):
    """One invented day for ``style``: plan (go through the hook when ``accepted``), the end check, then natural
    replies through the hook. Returns what left and what changed."""
    from ruby import checkin_style as cs
    from ruby.hands import queue as hqueue
    root = tmp_path / f"{style}-{accepted}"
    d = root / "profiles" / "ruby" / "workspace"
    d.mkdir(parents=True)
    calq, handq = root / "ruby-requests", root / "hands-queue"
    hqueue.ensure(calq)
    hqueue.ensure(handq)
    for k, v in (("RUBY_DATA", d), ("RUBY_CALENDAR_QUEUE", calq), ("RUBY_HANDS_QUEUE", handq)):
        monkeypatch.setenv(k, str(v))
    for k in ("RUBY_MODE", "RUBY_GPU_LEASE", "RUBY_NOW", "HERMES_HOME", "RUBY_PACKAGE_DIR"):
        monkeypatch.delenv(k, raising=False)
    if style is not None:
        pin_check_in_style(d, style)
    w, r, tg = planned(d, doc=ONE)
    call, hook_tg = _hook(monkeypatch, d)
    skip = {"action": "skip", "reason": "ruby_consent"}
    if accepted:
        assert call("go", plan_msg(d), t(8, 5), "901") == skip
    run(t(9, 10), w, r, tg)
    run(t(9, 40), w, r, tg)
    mid = check_msg(d)
    check = [e for e in events(d, "ping", ping_kind="end_check") if e["message_id"] == mid][-1]
    assert check["outcome"] == "sent" and tg.texts()[-1].endswith(check["text"])   # the journal = what left
    snap = _snapshot(d, calq, handq)
    assert call("Let’s do that after lunch.", mid, t(9, 45), "960") == skip
    _assert_asked_only(snap, _snapshot(d, calq, handq), _ev_id(d, mid), t(9, 45))
    assert call("yes", mid, t(9, 46), "961") == skip
    _assert_asked_only(snap, _snapshot(d, calq, handq), _ev_id(d, mid), t(9, 46))
    assert call("I’m still working on it", mid, t(9, 47), "962") == skip
    assert _b1(d)["state"] == "left"
    n = len(hook_tg.calls)
    assert call("skip this one", mid, t(9, 48), "963", user=STRANGER) is None       # stranger: nothing, no reply
    assert len(hook_tg.calls) == n and _b1(d)["state"] == "left"
    assert call("Finished!", mid, t(10, 0), "964") == skip
    assert _b1(d)["state"] == "done"
    for hh, mm in ((10, 30), (11, 0)):                    # nothing more is asked about it
        run(t(hh, mm), w, r, tg)
    ends = [e for e in events(d, "ping", ping_kind="end_check") if e["ref"] == "todoist:1"]
    return {
        "text": check["text"],
        "hint": cs.HINT in check["text"],
        "confirms": hook_tg.texts(),
        "ends": len(ends),
        "blocks": [(b["ref"], b["state"], b["start"], b["end"], b["cal"]) for b in blocks(d)],
        "replies": [e["reply"] for e in ends],
        "cal": sorted(x["action_type"] for x in incoming(calq)),
        "hands": hands_incoming(handq),
        "accepted": q(d, "SELECT accepted_at FROM day_plans")[0]["accepted_at"] is not None,
    }


@pytest.mark.parametrize("accepted", [False, True], ids=["soft", "accepted"])
def test_every_style_sends_its_wording_and_natural_replies_behave_the_same(tmp_path, monkeypatch, accepted):
    from ruby import checkin_style as cs
    got = {s: _one_day(tmp_path, monkeypatch, s, accepted) for s in STYLES}
    # wording: what actually left in each style
    menu = MENU_ACCEPTED if accepted else MENU_SOFT
    title = got["quick_replies"]["text"].split(": done?")[0]
    assert got["quick_replies"]["text"] == f"{title}: {menu}"                                 # exact legacy
    assert got["conversational"]["text"] == f"How did {title} go? All done?"                  # never the menu
    for s in (None, "adaptive"):                                                              # absent = adaptive
        assert got[s]["text"] == f"How did {title} go? All done? {cs.HINT}"
    assert not got["conversational"]["hint"] and not got["quick_replies"]["hint"]
    # behaviour: identical in every style (replies are not style dependent)
    first = got[None]
    for s, g in got.items():
        for k in ("confirms", "ends", "blocks", "replies", "cal", "hands", "accepted"):
            assert g[k] == first[k], (s, k)
    want = (["I requested 1 block on your Ruby calendar. The changes are not confirmed yet."] if accepted else []) + [
        "I can't set a time like that here, so nothing changed. " + (
            "Reply later for the next free time today, or tomorrow." if accepted else
            "Should I move it to the next free time today? Reply later for that."),
        "Nothing changed yet. To mark it done, reply done.",
        "Okay, keep going. I won't add time or move it. Reply done when you're finished.",
        "Nice work, marked done in today's plan."]
    assert first["confirms"] == want
    assert first["ends"] == 1 and first["replies"] == ["done"] and first["accepted"] is accepted
    assert first["hands"] == []
    assert first["cal"] == (["calendar.block.create", "calendar.block.mark_done"] if accepted else [])
    for x in first["confirms"]:                                                # no title, no invented time
        assert title not in x and "lunch" not in x


# ---------- WORK-lane data: pointer-only in every style, natural replies included ----------

@pytest.mark.parametrize("style", STYLES)
def test_work_check_in_is_pointer_only_and_natural_replies_leak_nothing(data_dir, queues, style):
    from datetime import timedelta
    from test_dayplan_live import WORK_TITLE, sent
    calq, handq = queues
    if style is not None:
        pin_check_in_style(data_dir, style)
    w, r, tg = planned(data_dir)
    accept(data_dir)
    now, work = t(8, 0), []
    for _ in range(30):
        now += timedelta(minutes=10)
        run(now, w, r, tg)
        work = [e for e in sent(data_dir, "end_check") if e["ref"] == "todoist:9"]
        if work:
            break
    assert work
    text = work[0]["text"]
    assert "WORK — focus block" in text and WORK_TITLE not in text
    assert ("Reply done ·" in text) is (style == "quick_replies")
    mid = work[0]["message_id"]
    a = reply(data_dir, mid, "let's do that after lunch", now + timedelta(minutes=2))
    b = reply(data_dir, mid, "move it to tomorrow", now + timedelta(minutes=3), msg="951")
    assert a["kind"] == "clarify" and b["kind"] == "push_tomorrow"
    assert b["confirm"] == "Okay, off today's plan. Your to-do list was not changed."   # the real (blocked) outcome
    blocked = events(data_dir, "request", action="todoist.reschedule")
    assert len(blocked) == 1 and blocked[0]["outcome"] == "blocked" and blocked[0]["reason"] == "work_lane"
    assert hands_incoming(handq) == []                                      # hands never sees the WORK lane
    for x in [a["confirm"], b["confirm"], *tg.texts()]:
        assert WORK_TITLE not in x and "incident" not in x.lower()
    for root in (calq, handq):
        for p in root.rglob("*.json"):
            assert WORK_TITLE not in p.read_text()


# ---------- iMessage (bound chat, owned GUIDs): the chosen style leaves, and yes / no are questions ----------

def test_imessage_conversational_check_in_and_yes_no_replies(daywatch):
    from dayplan_helpers import Routed
    from send_helpers import Boom
    from test_acceptance_imsg_approvals import grants
    from test_dayplan_live import world as day_world
    from ruby.dayplan import replies
    w = daywatch
    pin_check_in_style(w.data, "conversational")
    skip = {"action": "skip", "reason": "ruby_consent"}
    world_, routed, tg = day_world(), Routed(), Boom()
    w.fake.set({"send": {"ok": "G-NUDGE"}})
    run(t(9, 10), world_, routed, tg)
    n = len(w.fake.calls("send"))
    w.fake.set({"send": {"ok": "G-CHECK"}})
    run(t(9, 40), world_, routed, tg)
    chk = [e for e in events(w.data, "ping", ping_kind="end_check") if e["outcome"] == "sent"]
    assert chk and chk[-1]["message_id"] == "G-CHECK" and tg.calls == []           # iMessage only
    assert chk[-1]["text"] == "How did Renew library card go? All done?"
    out = w.fake.texts()[n:]                                                        # exactly what left (+ tag)
    assert len(out) == 1 and out[0].startswith("RUBY [") and \
        out[0].endswith("] How did Renew library card go? All done?")
    n = len(w.fake.calls("send"))
    w.fake.set({"send": {"ok": "G-YES"}})
    assert w.plugin.reply("Yes", "G-CHECK", "A1B2C3D4-C001", t(9, 45)) == skip
    w.fake.set({"send": {"ok": "G-NO"}})
    assert w.plugin.reply("not really", "G-CHECK", "A1B2C3D4-C002", t(9, 46)) == skip
    b = [x for x in blocks(w.data) if x["ref"] == chk[-1]["ref"]][0]
    assert b["state"] == "planned"                                                  # yes / no changed nothing
    w.fake.set({"send": {"ok": "G-DONE"}})
    assert w.plugin.reply("finished", "G-CHECK", "A1B2C3D4-C003", t(9, 50)) == skip
    assert w.fake.texts()[n:] == ["RUBY " + replies.CLARIFY["yes"], "RUBY " + replies.CLARIFY["not_yet"],
                                  "RUBY Nice work, marked done in today's plan."]
    b = [x for x in blocks(w.data) if x["ref"] == chk[-1]["ref"]][0]
    assert b["state"] == "done"
    assert incoming(w.calq) == [] and grants(w.calq) == [] and hands_incoming(w.handq) == []   # soft: nothing outside

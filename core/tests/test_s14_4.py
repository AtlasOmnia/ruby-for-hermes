"""S14.4 (0.14.4): follow-through. Thread memory in the prompt (what Ruby already said about a shown record, the
user's reaction / reply and what changed since), 👍 = acknowledged, not resolved (owner edits do not reopen; a nearer
deadline bucket, a passed commitment or a reopen do), "when will you get to it?" commitments with one check-in, a
generic already-applied action rejection, a per-item daily follow-up cap and telemetry. Generic throughout: every
record, offer text and reply here is invented; Telegram is a fake transport, the judge a fake router.
"""
from __future__ import annotations

import json
from datetime import timedelta

import pytest

from conftest import et
from judge_helpers import MODEL, FETCHED, collectors, decision, make_router, posted_user_text, ready_script
from router_helpers import FakeClock, FakeTransport, completion_doc, models_doc, slots_doc
from send_helpers import CHAT, FakeTelegram, allow_work, write_env
import importlib

from ruby import actions, feedback, judge, paths, prompt, questions, router, store, tick
from ruby.collectors import base


def _m(name):  # new S14.4 modules, imported per test so a missing one fails only the tests that use it
    return importlib.import_module(f"ruby.{name}")

CCFG = {"schema": "ruby-collectors/v1", "timeouts_s": {"default": 2},
        **{k: {} for k in ("calendar", "travel", "todoist", "reminders", "weather", "bills", "mail")}}
SUN = et(2026, 11, 29, 13, 30)   # Sunday 13:30 ET, weekend band (09:00–19:00)
MON = et(2026, 11, 23, 9, 0)     # Monday 09:00 ET, weekday band
H1 = timedelta(hours=1)
DAY = timedelta(days=1)


def ptask(tid, due, priority="p4", title="Water the garden beds", overdue=False, lane="personal", project="Home"):
    return base.record(lane, "todoist", f"todoist:{tid}", FETCHED, title=title, due=due,
                       due_has_time="T" in due, overdue=overdue, priority=priority, project=project,
                       fp="a" * 16)


@pytest.fixture
def setup(data_dir):
    def _setup(mode="pilot", judge_cfg=None):
        (data_dir / "collectors.json").write_text(json.dumps(CCFG))
        (data_dir / "router.json").write_text(json.dumps({"schema": "ruby-router/v1", "model": MODEL}))
        if judge_cfg is not None:
            (data_dir / "judge.json").write_text(json.dumps({"schema": "ruby-judge/v1", **judge_cfg}))
        paths.set_mode(data_dir, mode, by="test", now=SUN - timedelta(days=30))
        write_env(data_dir.parent)
        return data_dir
    return _setup


def run(now, recs, doc, transport):
    r, rt, c = make_router(ready_script(doc))
    out = tick.run(now=now, collectors=collectors(recs), judge_router=r, clock=c.monotonic, transport=transport)
    out["_router"] = rt
    return out


def react(data, t, emoji, now, message_id=None):
    conn = store.open_store(data)
    try:
        return feedback.record_reaction(conn, chat_id=CHAT, message_id=str(message_id or t.next_id), emojis=[emoji],
                                        now=now)
    finally:
        conn.close()


def reply(data, t, text, now, message_id=None):
    conn = store.open_store(data)
    try:
        return questions.record_reply(conn, home_chat_id=CHAT, chat_id=CHAT, chat_type="dm", from_bot=False,
                                      reply_to_message_id=str(message_id or t.next_id), text=text, now=now)
    finally:
        conn.close()


def offer(ref, text="The garden beds need watering today.", ask_when=None, action=None, related=None):
    d = decision("offer", ref, text)
    if ask_when is not None:
        d["ask_when"] = ask_when
    if action is not None:
        d["proposed_action"] = action
    if related is not None:
        d["related_refs"] = related
    return d


def q(data, sql, *args):
    conn = store.open_store(data)
    try:
        return [dict(r) for r in conn.execute(sql, args).fetchall()]
    finally:
        conn.close()


# ---------- 1. thread context in the prompt ----------

def test_thread_block_rendered_with_prior_offer_reaction_and_diff(setup):
    data = setup()
    t = FakeTelegram()
    first = "The garden beds need watering today. Want me to make it a p1?"
    assert run(SUN, {"todoist": [ptask(1, "2026-11-29")]}, offer("todoist:1", first), t)["reason"] == "sent"
    react(data, t, "❤", SUN + timedelta(minutes=10))
    # tick focus: todoist:1 is acknowledged (held back, still rendered with its thread); another item keeps the judge on
    rec = run(SUN + 2 * H1, {"todoist": [ptask(1, "2026-11-29", priority="p1"), ptask(2, "2026-11-30")]},
              offer("todoist:1", "Still open from earlier: the beds."), t)
    user = posted_user_text(rec["_router"])
    assert "## YOUR EARLIER MESSAGES" in user
    block = user[user.index("## YOUR EARLIER MESSAGES"):user.index("records:")]
    assert 'ref="todoist:1"' in block and "Want me to make it a p1" in block
    assert "useful" in block                           # the reaction
    assert "priority p4→p1" in block                    # what changed on the item since
    assert "13:30" in block                             # when
    assert rec["thread_items_shown"] == 1 and rec["thread_chars"] > 0


def test_thread_text_truncated_to_200_chars(setup):
    data = setup()
    long = "Heads-up: the garden beds need watering today " + "and the hose is by the shed " * 9
    long = long[:300]
    run(SUN, {"todoist": [ptask(1, "2026-11-29")]}, offer("todoist:1", long), FakeTelegram())
    conn = store.open_store(data)
    try:
        th = _m("threads").collect(conn, [ptask(1, "2026-11-29")], SUN + H1, shadow=False, days=7)
    finally:
        conn.close()
    (msg,) = th["todoist:1"]["messages"]
    assert len(msg["text"]) <= _m("threads").TEXT_MAX and msg["text"].endswith("…")


def test_thread_block_counts_toward_budget_cap():
    th = {f"todoist:{i}": {"status": "open", "commitment": None,
                           "messages": [{"at": "2026-11-29T10:00", "ago": "3h", "kind": "offer", "text": "x" * 180,
                                         "reaction": None, "reply": None, "since": []}]}
          for i in range(20)}
    recs = [ptask(i, "2026-11-29") for i in range(20)]
    p = prompt.build(recs, SUN, band="weekend", facts=[], threads=th, thread_chars=600, max_chars=4000)
    user = p.messages[1]["content"]
    assert 0 < p.thread_chars <= 600
    assert p.thread_items_shown == user.count("<thread ref=")
    records_chars = sum(len(line) for line in user.split("\n") if line.startswith("<record "))
    assert records_chars + p.thread_chars <= 4000
    assert all(f'<record ref="{r}"' in user for r in
               [line.split('"')[1] for line in user.split("\n") if line.startswith("<thread ")])  # only shown records


def test_prompt_without_threads_is_byte_identical():
    recs = [ptask(1, "2026-11-29")]
    a = prompt.build(recs, SUN, band="weekend", facts=[])
    b = prompt.build(recs, SUN, band="weekend", facts=[], threads={}, thread_chars=1500)
    assert a.messages[1] == b.messages[1] and "EARLIER MESSAGES" not in a.messages[1]["content"]


def test_rules_carry_follow_through_and_version_bumped():
    assert prompt.PROMPT_VERSION == "judge-v7"
    assert "acknowledge the earlier" in prompt.RULES and "already took" in prompt.RULES
    assert "ask_when" in prompt.SCHEMA["properties"] and "ask_when" not in prompt.SCHEMA["required"]


# ---------- 2. acknowledged ≠ resolved ----------

def test_thumbs_up_then_owner_priority_change_does_not_reopen(setup):
    data = setup()
    t = FakeTelegram()
    run(SUN, {"todoist": [ptask(1, "2026-11-29")]}, offer("todoist:1"), t)
    react(data, t, "👍", SUN + timedelta(minutes=5))
    for n, later in enumerate(({"priority": "p1"}, {"priority": "p1", "project": "Garden"},
                               {"priority": "p1", "project": "Garden", "due": "2026-12-03"}), start=1):
        kw = {"due": "2026-11-29", **later}       # each in its own weekend slot (90 min)
        rec = run(SUN + n * 1.5 * H1, {"todoist": [ptask(1, kw.pop("due"), **kw)]}, offer("todoist:1"), t)
        # a project change is no decision field: the wake gate stays silent; the others reach the gate and stay quiet
        assert (rec["reason"], rec["outcome"]) in (("all_held_back:acknowledged", "silent"), ("no_change", "silent")), later
        assert rec["reason"] == "all_held_back:acknowledged" or n == 2, later
    assert len(t.calls) == 1


def test_nearer_deadline_bucket_reopens_with_thread_context(setup):
    data = setup()
    t = FakeTelegram()
    due = "2026-11-29T19:00:00-05:00"
    run(SUN, {"todoist": [ptask(1, due)]}, offer("todoist:1"), t)                       # 13:30, due in 5.5 h
    react(data, t, "👍", SUN + timedelta(minutes=5))
    rec = run(SUN + 1.5 * H1, {"todoist": [ptask(1, due, priority="p1")]}, offer("todoist:1"), t)   # 15:00: 4 h
    assert rec["reason"] == "all_held_back:acknowledged"
    rec = run(SUN + 3 * H1, {"todoist": [ptask(1, due, priority="p1")]},
              offer("todoist:1", "Still open from earlier. Watering the garden beds is due by 7 PM."), t)   # 16:30: due within 3 h
    assert rec["reason"] == "sent" and len(t.calls) == 2
    assert 'ref="todoist:1"' in posted_user_text(rec["_router"]).split("records:")[0]
    assert rec["followup"] == 1
    rec = run(SUN + 4.5 * H1, {"todoist": [ptask(1, due, priority="p1", title="Water all garden beds")]},
              offer("todoist:1"), t)                                                    # 18:00, renamed: wakes
    assert rec["reason"] == "all_held_back:acknowledged"                                              # that bucket only once


def test_overdue_after_thumbs_up_gets_one_reminder(setup):
    data = setup()
    t = FakeTelegram()
    run(MON, {"todoist": [ptask(1, "2026-11-23")]}, offer("todoist:1"), t)
    react(data, t, "👍", MON + H1)
    late = ptask(1, "2026-11-23", overdue=True)
    assert run(MON + DAY, {"todoist": [late]}, offer("todoist:1", "Still open from yesterday: the beds."),
               t)["reason"] == "sent"
    for d in (2, 5):
        assert run(MON + d * DAY, {"todoist": [late]}, offer("todoist:1"), t)["reason"] == "all_held_back:acknowledged"
    assert len(t.calls) == 2


def test_reopened_item_lifts_acknowledgement(setup):
    data = setup()
    t = FakeTelegram()
    run(SUN, {"todoist": [ptask(1, "2026-12-03")]}, offer("todoist:1"), t)
    react(data, t, "👍", SUN + timedelta(minutes=5))
    gone = run(SUN + 1.5 * H1, {"todoist": [ptask(2, "2026-12-09", title="Other")]}, decision("silent"), t)
    assert gone["decision"] == "model_silent"
    rec = run(SUN + 3 * H1, {"todoist": [ptask(1, "2026-12-03"), ptask(2, "2026-12-09", title="Other")]},
              offer("todoist:1", "Back on the list: the beds."), t)
    assert rec["reason"] == "sent"


def test_max_followups_per_day(setup):
    setup(judge_cfg={"max_followups_per_day": 2})
    t = FakeTelegram()
    sent = 0
    for i, due in enumerate(("2026-11-30", "2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04")):
        # no 👍, and each due change is material for the plain cooldown: only the daily cap can stop these
        rec = run(MON + i * 2 * H1, {"todoist": [ptask(1, due)]},
                  offer("todoist:1", f"Note {i} on the beds."), t)
        sent += rec["reason"] == "sent"
        if i >= 3:
            assert rec["reason"] == "all_held_back:followup_cap"
    assert sent == 3                                   # the first offer + 2 follow-ups
    rec = run(MON + DAY, {"todoist": [ptask(1, "2026-12-05")]}, offer("todoist:1"), t)
    assert rec["reason"] == "sent"                     # a new day


def test_judge_config_follow_through_keys():
    cfg = judge.parse_config({})
    assert (cfg["thread_days"], cfg["thread_chars"], cfg["max_followups_per_day"]) == (7, 1500, 2)
    for bad in ({"thread_days": 15}, {"thread_chars": -1}, {"thread_chars": 9000}, {"max_followups_per_day": 0},
                {"max_followups_per_day": 11}, {"max_followups_per_day": True}):
        with pytest.raises(judge.ConfigError):
            judge.parse_config(bad)


# ---------- 3. commitments ----------

NOW = et(2026, 11, 29, 13, 30)


@pytest.mark.parametrize("text,expect", [
    ("7pm", et(2026, 11, 29, 19, 0)),
    ("by 7:30 pm", et(2026, 11, 29, 19, 30)),
    ("at 19:00", et(2026, 11, 29, 19, 0)),
    ("around 7", et(2026, 11, 29, 19, 0)),
    ("11am", et(2026, 11, 30, 11, 0)),                 # already past today -> tomorrow
    ("in 2 hours", et(2026, 11, 29, 15, 30)),
    ("in an hour", et(2026, 11, 29, 14, 30)),
    ("in 45 minutes", et(2026, 11, 29, 14, 15)),
    ("in half an hour", et(2026, 11, 29, 14, 0)),
    ("tonight", et(2026, 11, 29, 20, 0)),
    ("this evening", et(2026, 11, 29, 18, 0)),
    ("this afternoon", et(2026, 11, 29, 15, 0)),
    ("tomorrow", et(2026, 11, 30, 9, 0)),
    ("tomorrow morning", et(2026, 11, 30, 9, 0)),
    ("Tomorrow at 3pm", et(2026, 11, 30, 15, 0)),
    ("tomorrow evening", et(2026, 11, 30, 18, 0)),
    ("noon tomorrow", et(2026, 11, 30, 12, 0)),
    ("monday", et(2026, 11, 30, 9, 0)),
    ("after dinner", None),
    ("soon-ish", None),
    ("", None),
])
def test_commitment_parse_table(text, expect):
    assert _m("commitments").parse_time(text, NOW) == expect


@pytest.mark.parametrize("text,kind", [("done", "done"), ("Already done!", "done"), ("did it", "done"),
                                       ("later", "later"), ("not yet", "later"), ("7pm", "time"),
                                       ("after dinner", "unparsed")])
def test_commitment_reply_classes(text, kind):
    assert _m("commitments").classify(text, NOW)[0] == kind


def test_ask_when_appends_line_and_records_commitment(setup):
    data = setup()
    t = FakeTelegram()
    rec = run(SUN, {"todoist": [ptask(1, "2026-11-29")]}, offer("todoist:1", ask_when=True), t)
    assert rec["reason"] == "sent"
    assert t.texts()[-1].split("\n")[0].endswith(_m("commitments").ASK_LINE)   # (+ the one-time onboarding line)
    (c,) = q(data, "SELECT state, item_ref, offer_id FROM commitments")
    assert (c["state"], c["item_ref"]) == ("asked", "todoist:1")


def test_ask_when_never_on_work_item(setup):
    data = setup()
    allow_work(data)   # #38 part 1 recorded pin edit: Telegram carries the WORK offer only with the permission
    t = FakeTelegram()
    rec = run(MON, {"todoist": [ptask(1, "2026-11-23", lane="work")]},
              offer("todoist:1", "A WORK item needs you today — check WORK calendar.", ask_when=True), t)
    # was: held (Telegram-only harness); now sent with the permission, and still never with the ask line
    assert rec["reason"] == "sent" and len(t.texts()) == 1
    assert all(_m("commitments").ASK_LINE not in r["text"] for r in q(data, "SELECT text FROM offers"))
    assert q(data, "SELECT * FROM commitments") == []


def _committed(setup, when="7pm"):
    data = setup()
    t = FakeTelegram()
    run(SUN, {"todoist": [ptask(1, "2026-11-29")]}, offer("todoist:1", ask_when=True), t)
    out = reply(data, t, when, SUN + timedelta(minutes=20))
    assert out is not None and out["state"] == "open"
    return data, t


def test_commitment_passes_single_checkin_referencing_it(setup):
    data, t = _committed(setup)
    (c,) = q(data, "SELECT * FROM commitments")
    assert c["due_at"] == store.iso(et(2026, 11, 29, 19, 0)) and c["reply"] == "7pm"
    recs = {"todoist": [ptask(1, "2026-11-29")]}
    assert run(SUN + 3 * H1, recs, offer("todoist:1"), t)["reason"] == "all_held_back:cooldown"   # before 7: quiet
    late = et(2026, 11, 29, 19, 0) + timedelta(minutes=5)                           # evening band, personal
    checkin = f"commitment:{c['id']}"
    rec = run(late, recs, offer(checkin, "You'd planned to do the beds by 7. Still on?"), t)
    assert rec["gate_reason"] and "not_before_reached" in rec["gate_reason"]
    assert rec["reason"] == "sent" and len(t.calls) == 2
    user = posted_user_text(rec["_router"])
    assert f'<record ref="{checkin}"' in user and "19:00" in user                  # the commitment is shown
    (c,) = q(data, "SELECT * FROM commitments")
    assert c["state"] == "missed" and c["checkin_offer_id"] == rec["offer_id"]
    again = run(late + H1, recs, offer("todoist:1", "Still the beds."), t)
    assert again["reason"] in ("all_held_back:cooldown", "all_held_back:acknowledged") and len(t.calls) == 2   # one check-in, then normal rules


def test_checkin_reply_done_closes_and_later_reschedules_once(setup):
    data, t = _committed(setup)
    (c,) = q(data, "SELECT id FROM commitments")
    late = et(2026, 11, 29, 19, 5)
    recs = {"todoist": [ptask(1, "2026-11-29")]}
    run(late, recs, offer(f"commitment:{c['id']}", "You'd planned the beds by 7. Still on?"), t)
    out = reply(data, t, "later", late + timedelta(minutes=3))
    assert out["state"] == "open"
    (row,) = q(data, "SELECT * FROM commitments")
    assert row["rescheduled"] == 1 and row["due_at"] == store.iso(late + timedelta(minutes=3) + 2 * H1)
    out = reply(data, t, "in 3 hours", late + timedelta(minutes=4))
    assert out["state"] == "open" and q(data, "SELECT rescheduled FROM commitments")[0]["rescheduled"] == 1
    assert q(data, "SELECT due_at FROM commitments")[0]["due_at"] == row["due_at"]      # only once
    out = reply(data, t, "done", late + timedelta(minutes=5))
    assert out["state"] == "done"


def test_completion_closes_thread_silently(setup):
    data, t = _committed(setup)
    gone = run(SUN + 2 * H1, {"todoist": [ptask(2, "2026-12-09", title="Other")]}, decision("silent"), t)
    assert gone["decision"] == "model_silent" and len(t.calls) == 1
    (c,) = q(data, "SELECT state FROM commitments")
    assert c["state"] == "kept"
    assert q(data, "SELECT status FROM candidates WHERE source = 'commitment'")[0]["status"] != "open"
    rec = run(et(2026, 11, 29, 19, 5), {"todoist": [ptask(2, "2026-12-09", title="Other")]}, decision("silent"), t)
    assert len(t.calls) == 1 and rec["decision"] in ("model_silent", "gated_silent")


def test_unparsed_reply_kept_and_shown_in_thread(setup):
    data = setup()
    t = FakeTelegram()
    run(SUN, {"todoist": [ptask(1, "2026-11-29")]}, offer("todoist:1", ask_when=True), t)
    out = reply(data, t, "after dinner", SUN + timedelta(minutes=20))
    assert out["state"] == "unparsed"
    conn = store.open_store(data)
    try:
        th = _m("threads").collect(conn, [ptask(1, "2026-11-29")], SUN + H1, shadow=False, days=7)
    finally:
        conn.close()
    assert th["todoist:1"]["commitment"]["reply"] == "after dinner"
    assert th["todoist:1"]["commitment"]["by"] is None


def test_unanswered_ask_expires_and_a_new_ask_is_allowed(setup):
    data = setup()
    t = FakeTelegram()
    run(MON, {"todoist": [ptask(1, "2026-11-27")]}, offer("todoist:1", ask_when=True), t)
    rec = run(MON + DAY, {"todoist": [ptask(1, "2026-11-26")]}, offer("todoist:1", ask_when=True), t)
    assert rec["reason"] == "sent" and _m("commitments").ASK_LINE not in t.texts()[-1]   # one open ask at a time
    later = MON + 4 * DAY                                                                   # past the 72 h window
    rec = run(later, {"todoist": [ptask(1, "2026-11-28")]}, offer("todoist:1", ask_when=True), t)
    assert rec["reason"] == "sent" and t.texts()[-1].endswith(_m("commitments").ASK_LINE)
    states = sorted(r["state"] for r in q(data, "SELECT state FROM commitments"))
    assert states == ["asked", "expired"]


def test_too_much_reply_still_reaches_feedback(setup):
    data = setup()
    t = FakeTelegram()
    run(SUN, {"todoist": [ptask(1, "2026-11-29")]}, offer("todoist:1", ask_when=True), t)
    assert reply(data, t, "too much", SUN + timedelta(minutes=20)) is None   # falls through to feedback


# ---------- 4. validator: re-offer of an already-applied action ----------

def _prio_action(value="p1"):
    return {"action_type": "todoist.set_priority", "params": {"tasks": [{"ref": "todoist:1", "priority": value}]},
            "reason_ref": "todoist:1"}


def test_already_applied_is_generic():
    refs = {"todoist:1": ptask(1, "2026-11-29", priority="p1")}
    assert actions.already_applied("todoist.set_priority", [{"id": "1", "priority": 4}], refs)
    assert not actions.already_applied("todoist.set_priority", [{"id": "1", "priority": 3}], refs)
    assert actions.already_applied("todoist.reschedule", [{"id": "1", "due_date": "2026-11-29"}], refs)
    assert not actions.already_applied("todoist.reschedule", [{"id": "1", "due_date": "2026-11-30"}], refs)


def test_reoffer_of_already_applied_action_rejected(setup):
    data = setup()
    t = FakeTelegram()
    run(SUN, {"todoist": [ptask(1, "2026-11-29")]}, offer("todoist:1", action=_prio_action()), t)
    rec = run(SUN + 2 * H1, {"todoist": [ptask(1, "2026-11-29", priority="p1")]},
              offer("todoist:1", "Want me to make the beds a p1?", action=_prio_action()), t)
    assert (rec["decision"], rec["reason"]) == ("failed", "validator:already_applied")
    assert len(t.calls) == 1


# ---------- 5. telemetry ----------

def test_store_v17_tables_and_tick_columns(data_dir):
    conn = store.open_store(data_dir)
    try:
        assert store.schema_version(conn) >= 17
        cols = {r[1] for r in conn.execute("PRAGMA table_info(ticks)")}
        assert {"thread_items_shown", "thread_chars", "followup"} <= cols
        assert {r[1] for r in conn.execute("PRAGMA table_info(commitments)")} >= {"item_ref", "due_at", "state"}
    finally:
        conn.close()


def test_status_line_follow_through(setup):
    import rubyctl
    data, t = _committed(setup)
    line = rubyctl.follow_report(data, now=SUN + H1)
    assert line.startswith("follow-through:") and "commitments open 1" in line and "kept 0" in line
    assert "missed 0" in line and "follow-ups sent" in line


def test_s14_4_ships_in_version():
    import ruby
    assert tuple(map(int, ruby.__version__.split("."))) >= (0, 14, 4)


# ---------- 6. ruby-gym-style synthetic e2e: the 13:30 / 15:30 case ----------

class _ThreadAwareJudge(FakeTransport):
    """A fake judge: offers to bump the item to p1; when the prompt shows an earlier message on the item it writes a
    follow-up that acknowledges it and proposes nothing already true."""

    def __init__(self, clock):
        super().__init__({"GET /models": [(200, models_doc([(MODEL, "loaded")]))],
                          "GET /slots": [(200, slots_doc([False]))]}, clock=clock)

    def __call__(self, method, url, body, ct, tt):
        if method != "POST":
            return super().__call__(method, url, body, ct, tt)
        self.calls.append((method, url, body, ct, tt))
        user = "\n".join(m["content"] for m in body["messages"] if m["role"] == "user")
        if "## YOUR EARLIER MESSAGES" in user and 'ref="todoist:7"' in user.split("records:")[0]:
            d = offer("todoist:7", "Following up on my earlier note: the beds are still open today.")
        else:
            d = offer("todoist:7", "The garden beds are due today. Want me to bump it to p1?",
                      action=_prio_action_ref("todoist:7"))
        return 200, completion_doc(d, model=MODEL)


def _prio_action_ref(ref):
    return {"action_type": "todoist.set_priority", "params": {"tasks": [{"ref": ref, "priority": "p1"}]},
            "reason_ref": ref}


def _gym_tick(now, rec, t):
    c = FakeClock()
    tr = _ThreadAwareJudge(c)
    r = router.Router({"model": MODEL, "poll_interval_s": 30}, transport=tr, clock=c.monotonic, sleep=c.sleep)
    return tick.run(now=now, collectors=collectors({"todoist": [rec]}), judge_router=r, clock=c.monotonic,
                    transport=t)


@pytest.mark.parametrize("thumbs", [True, False])
def test_gym_e2e_second_message_suppressed_or_acknowledges_first(setup, thumbs):
    data = setup()
    t = FakeTelegram()
    first = _gym_tick(SUN, ptask(7, "2026-11-29", priority="p4"), t)
    assert first["reason"] == "sent" and "p1" in t.texts()[0]
    if thumbs:
        react(data, t, "👍", SUN + timedelta(minutes=2))
    second = _gym_tick(SUN + 2 * H1, ptask(7, "2026-11-29", priority="p1"), t)   # the user raised it to p1
    if thumbs:
        assert (second["reason"], len(t.calls)) == ("all_held_back:acknowledged", 1)          # suppressed
    else:
        assert second["reason"] == "sent" and len(t.calls) == 2
        assert "earlier" in t.texts()[1] and "p1?" not in t.texts()[1]          # acknowledges, no re-offer

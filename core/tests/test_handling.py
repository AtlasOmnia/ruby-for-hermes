"""Tick focus, Fix 2 (2026-12-04): what the user tells Ruby in conversation reaches the scheduled ticks.

Later the user told Ruby he was out doing one item, but later ticks still chose that item.
A handling marker (``ruby.handling``; written by Ruby's chat agent through ``ruby_handling.py``, or by an exact "on it" /
"done" reply bound to one of Ruby's offers) holds the item back until ``until``. It only ever suppresses: STOP / HOLD /
Pause / hours / caps are never lifted. Every record and reply here is invented.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import timedelta, timezone

import pytest

from conftest import REPO, et
from judge_helpers import MODEL, collectors, decision, make_router, posted_user_text, ready_script, task
from send_helpers import CHAT, FakeTelegram, write_env
from ruby import controls, feedback, followups, handling, paths, store, tick

CCFG = {"schema": "ruby-collectors/v1", "timeouts_s": {"default": 2},
        **{k: {} for k in ("calendar", "travel", "todoist", "reminders", "weather", "bills", "mail")}}
T0 = et(2026, 11, 23, 9, 0)   # Monday 09:00 ET
H1 = timedelta(hours=1)
HELD = task("fakeTask0001", "2026-11-30", title="Renew the permit")
OTHER = task("other1", "2026-11-30", title="Return the drill")
THIRD = task("other2", "2026-11-30", title="Book the vet")
HELD_REF = "todoist:fakeTask0001"
HELD_OFFER = decision("offer", HELD_REF, "The permit renewal is due Monday.")
OTHER_OFFER = decision("offer", "todoist:other1", "The drill is due back Monday.")
THIRD_OFFER = decision("offer", "todoist:other2", "The vet booking is due Monday.")


def _setup(d, mode="pilot"):
    (d / "collectors.json").write_text(json.dumps(CCFG))
    (d / "router.json").write_text(json.dumps({"schema": "ruby-router/v1", "model": MODEL}))
    paths.set_mode(d, mode, by="test", now=T0 - timedelta(days=30))
    write_env(d.parent)
    return d


@pytest.fixture
def setup(data_dir):
    return lambda mode="pilot": _setup(data_dir, mode)


def run(now, recs, docs, telegram):
    r, transport, c = make_router(ready_script(*docs))
    rec = tick.run(now=now, collectors=collectors({"todoist": recs}), judge_router=r, clock=c.monotonic,
                   transport=telegram)
    return rec, transport


def with_conn(data, fn):
    conn = store.open_store(data)
    try:
        return fn(conn)
    finally:
        conn.close()


def mark(data, ref, now, **kw):
    return with_conn(data, lambda c: handling.mark(c, ref, now=now, **kw))


# ---------------------------------------------------------------- suppression + expiry

def test_marker_suppresses_the_item_for_ticks(setup):
    data = setup()
    t = FakeTelegram()
    rec, _ = run(T0, [HELD, OTHER], [OTHER_OFFER], t)                    # the HELD item is now known to Ruby
    assert rec["reason"] == "sent"
    m = mark(data, HELD_REF, T0 + H1, note="errand")                # "I'm out doing it now"
    assert (m["state"], m["source"], m["note"]) == ("doing", "chat", "errand")
    rec, tr = run(T0 + 2 * H1, [HELD, OTHER, THIRD], [HELD_OFFER, THIRD_OFFER], t)
    assert (rec["reason"], rec["item_ref"]) == ("sent", "todoist:other2")     # refocused off the handled item
    first = posted_user_text(tr, 0)
    assert f"- {HELD_REF}: the user told you they are handling it" in first
    rec, tr = run(T0 + 26 * H1, [HELD], [HELD_OFFER], t)                  # only the handled item... but expired by now
    assert rec["reason"] == "sent"


def test_only_handled_items_left_is_silent_without_a_model_call(setup):
    data = setup()
    t = FakeTelegram()
    run(T0, [HELD], [decision("silent")], t)
    mark(data, HELD_REF, T0 + H1, until="+6h")
    rec, tr = run(T0 + 2 * H1, [HELD, OTHER], [OTHER_OFFER], t)          # OTHER new: wakes the gate
    assert rec["reason"] == "sent"
    rec, tr = run(T0 + 3 * H1, [HELD, OTHER], [HELD_OFFER], t)
    assert rec["reason"] in ("no_change", "all_held_back:cooldown+handling") and tr.posts() == []


def test_expiry_restores_the_item(setup):
    data = setup()
    t = FakeTelegram()
    run(T0, [HELD], [decision("silent")], t)
    mark(data, HELD_REF, T0 + H1, until="+2h")
    held, tr = run(T0 + 2 * H1, [HELD, OTHER], [HELD_OFFER, decision("silent")], t)
    assert held["decision"] == "model_silent" and "refocus" in held["gate_reason"] and len(t.calls) == 0
    back, tr = run(T0 + 4 * H1, [HELD, OTHER, THIRD], [HELD_OFFER], t)   # until passed: offerable again
    assert (back["reason"], back["item_ref"]) == ("sent", HELD_REF) and "NOT NOW" not in posted_user_text(tr, 0)


def test_delivery_gate_drops_a_handled_topic_even_via_related_refs(setup):
    data = setup()
    t = FakeTelegram()
    run(T0, [HELD, OTHER], [decision("silent")], t)
    mark(data, HELD_REF, T0 + H1)
    doc = dict(OTHER_OFFER, related_refs=[HELD_REF])
    rec, tr = run(T0 + 2 * H1, [HELD, OTHER, THIRD], [doc, doc], t)     # insists twice: the gate decides
    assert (rec["decision"], rec["reason"], rec["outcome"]) == ("offer", "handling", "dropped") and t.calls == []


def test_clear_lifts_the_marker_and_default_until_is_end_of_hours(setup):
    data = setup()
    run(T0, [HELD], [decision("silent")], FakeTelegram())
    m = mark(data, HELD_REF, T0)
    assert m["until"] == "2026-11-24T04:00:00+00:00"                    # legacy day shape: 23:00 ET
    late = mark(data, HELD_REF, et(2026, 11, 23, 23, 30))                # past today's end: local midnight
    assert late["until"] == "2026-11-24T05:00:00+00:00"
    assert with_conn(data, lambda c: list(handling.active(c, et(2026, 11, 23, 23, 31)))) == [HELD_REF]
    assert with_conn(data, lambda c: handling.clear(c, HELD_REF, now=et(2026, 11, 23, 23, 31))) == 1
    assert with_conn(data, lambda c: handling.active(c, et(2026, 11, 23, 23, 32))) == {}


# ---------------------------------------------------------------- refusals

@pytest.mark.parametrize("ref,code", [("", "bad_ref"), ("some letter", "bad_ref"), ("todoist:", "bad_ref"),
                                      ("todoist:a b", "bad_ref"), ("x" * 300, "bad_ref"),
                                      ("todoist:neverseen", "unknown_ref")])
def test_invalid_or_unknown_ref_is_refused(setup, ref, code):
    data = setup()
    run(T0, [HELD], [decision("silent")], FakeTelegram())
    with pytest.raises(handling.HandlingError) as e:
        mark(data, ref, T0 + H1)
    assert e.value.code == code
    assert with_conn(data, lambda c: handling.active(c, T0 + H1)) == {}


@pytest.mark.parametrize("kw,code", [({"state": "finished"}, "bad_state"), ({"source": "model"}, "bad_source"),
                                     ({"until": "tomorrow"}, "bad_until"), ({"until": "08:00"}, "until_past"),
                                     ({"until": "+999h"}, "until_too_far"), ({"note": "x" * 201}, "note_too_long"),
                                     ({"until": "2026-11-23T12:00:00"}, "bad_until")])
def test_bad_fields_are_refused(setup, kw, code):
    data = setup()
    run(T0, [HELD], [decision("silent")], FakeTelegram())
    with pytest.raises(handling.HandlingError) as e:
        mark(data, HELD_REF, T0 + H1, **kw)
    assert e.value.code == code


def test_reading_markers_never_creates_the_table(setup):
    data = setup()
    run(T0, [HELD], [decision("silent")], FakeTelegram())
    assert with_conn(data, lambda c: (handling.active(c, T0), handling.present(c))) == ({}, False)


# ---------------------------------------------------------------- never lifts STOP / HOLD / Pause / hours / caps

def _scenario(d, kind, marker):
    _setup(d)
    t = FakeTelegram()
    now = T0
    run(now, [HELD, OTHER], [decision("silent")], t)                     # both refs known
    if marker:
        mark(d, HELD_REF, now + timedelta(minutes=1))
    now = T0 + H1
    if kind == "hold":
        paths.hold_path(d).write_text("test\n")
    elif kind == "stop":
        controls.control(d, "stop_today", now=now - timedelta(minutes=5))
    elif kind == "pause":
        controls.control(d, "pause", now=now - timedelta(minutes=5), hours=2)
    elif kind == "hours":
        now = et(2026, 11, 24, 3, 0)                                    # 03:00: outside the legacy hours
    elif kind == "caps":                                                # today's band cap already used up
        from ruby.schedule import band_at

        def fill(c):
            for i in range(20):
                store.create_offer(c, tag=store.next_offer_tag(c), lane="personal", item_ref=f"todoist:f{i}",
                                   text=f"filler {i}", now=now - timedelta(minutes=50), band=band_at(now).name)
        with_conn(d, fill)
    rec, tr = run(now, [HELD, OTHER, THIRD, task("x4", "2026-11-30", title="Call the bank")],
                  [OTHER_OFFER, OTHER_OFFER], t)
    return (rec["decision"], rec["reason"], rec["outcome"]), len(t.calls)


@pytest.mark.parametrize("kind", ["hold", "stop", "pause", "hours", "caps"])
def test_marker_never_lifts_stop_hold_pause_hours_or_caps(tmp_path, monkeypatch, kind):
    out = {}
    for marker in (False, True):
        d = tmp_path / f"m{int(marker)}" / "workspace"
        d.mkdir(parents=True)
        monkeypatch.setenv("RUBY_DATA", str(d))
        out[marker] = _scenario(d, kind, marker)
    assert out[True] == out[False], out
    assert out[True] == (EXPECT[kind], 0), out


EXPECT = {"hold": ("held", "HOLD", "held"), "stop": ("held", "HOLD", "held"), "pause": ("held", "HOLD", "held"),
          "hours": ("off_hours", "controls_hours", "exit"), "caps": ("offer", "cap_reached", "dropped")}


# ---------------------------------------------------------------- follow-ups and Day Driver leave it alone

def test_followups_leave_a_handled_item_alone(setup):
    data = setup()
    run(T0, [HELD], [decision("silent")], FakeTelegram())
    assert with_conn(data, lambda c: followups.leave_alone(c, HELD_REF, T0 + H1)) is None
    m = mark(data, HELD_REF, T0 + H1)
    assert with_conn(data, lambda c: followups.leave_alone(c, HELD_REF, T0 + 2 * H1)) == ("handling", m["set_at"])


# ---------------------------------------------------------------- reply auto-mark

def _reply(data, t, text, now):
    return with_conn(data, lambda c: feedback.record_text_feedback(
        c, home_chat_id=CHAT, chat_id=CHAT, chat_type="private", from_bot=False,
        reply_to_message_id=str(t.next_id), text=text, now=now))


@pytest.mark.parametrize("text,state", [("On it!", "doing"), ("i'm on it", "doing"), ("Done.", "done")])
def test_reply_on_it_to_an_offer_marks_its_item(setup, text, state):
    data = setup()
    t = FakeTelegram()
    rec, _ = run(T0, [HELD], [HELD_OFFER], t)
    assert rec["reason"] == "sent"
    out = _reply(data, t, text, T0 + H1)
    assert (out["target"], out["handling"]) == ("offer", state)
    (m,) = with_conn(data, lambda c: list(handling.active(c, T0 + H1).values()))
    assert (m["item_ref"], m["source"], m["state"]) == (HELD_REF, "reply", state)


def test_other_replies_do_not_mark(setup):
    data = setup()
    t = FakeTelegram()
    run(T0, [HELD], [HELD_OFFER], t)
    assert _reply(data, t, "on it, but later this week maybe", T0 + H1) is None
    out = with_conn(data, lambda c: feedback.record_text_feedback(
        c, home_chat_id=CHAT, chat_id="999", chat_type="private", from_bot=False,
        reply_to_message_id=str(t.next_id), text="on it", now=T0 + H1))   # not Ruby's home chat
    assert out is None
    assert with_conn(data, lambda c: handling.active(c, T0 + H1)) == {}


def test_open_offer_context_carries_the_item_ref(setup):
    data = setup()
    t = FakeTelegram()
    run(T0, [HELD], [HELD_OFFER], t)
    text = with_conn(data, lambda c: feedback.render_context(feedback.open_offers(c, T0 + H1)))
    assert f"ref={HELD_REF}:" in text


# ---------------------------------------------------------------- the chat agent's entry (real subprocess)

def cli(data, *args, now=T0 + H1):
    env = {"PATH": "/usr/bin:/bin", "RUBY_DATA": str(data), "RUBY_NOW": now.isoformat(), "LANG": "C"}
    p = subprocess.run([sys.executable, "-I", "-B", str(REPO / "ruby_handling.py"), *args], capture_output=True,
                       text=True, env=env, timeout=60)
    assert p.stderr == ""
    return p.returncode, json.loads(p.stdout)


def test_cli_mark_list_clear_round_trip(setup):
    data = setup()
    run(T0, [HELD], [decision("silent")], FakeTelegram())
    rc, out = cli(data, "mark", "--todoist", "fakeTask0001", "--note", "errand", "--until", "18:00")
    assert rc == 0 and out["ok"] and out["marker"]["until"] == "2026-11-23T23:00:00+00:00"
    assert out["line"] == f"{HELD_REF}: you're on it; I won't bring it up until Mon 6:00 PM (errand)"
    rc, out = cli(data, "list")
    assert [m["item_ref"] for m in out["markers"]] == [HELD_REF] and len(out["lines"]) == 1
    rc, out = cli(data, "mark", "--ref", "todoist:nope")
    assert (rc, out) == (0, {"ok": False, "code": "unknown_ref"})
    rc, out = cli(data, "clear", "--ref", HELD_REF)
    assert out == {"ok": True, "cleared": 1}
    assert cli(data, "list")[1]["markers"] == []
    rc, out = cli(data, "frobnicate")
    assert (rc, out) == (2, {"ok": False, "code": "usage"})


def test_cli_never_creates_a_store(tmp_path):
    d = tmp_path / "workspace"
    d.mkdir()
    assert cli(d, "list") == (0, {"ok": False, "code": "no_store"})
    assert os.listdir(d) == []


def test_cli_ships_with_rubyctl():
    import rubyctl
    assert "ruby_handling.py" in rubyctl.sources() and "ruby/handling.py" in rubyctl.sources()


def test_ref_grammar_accepts_every_collector_built_ref():
    """A5: the refs the real collectors build (from their test fixtures) all pass the marker grammar, including the
    weather block ref (an ISO time with offset: 4 more ":" parts) and Apple-style reminder ids."""
    from collector_helpers import NOW, FIX, FakeAlmanac, FakeHTTP, load
    from ruby.collectors import bills, calendar, reminders, todoist, travel, weather
    import test_collectors_calendar as tcal
    import test_collectors_todoist as ttd
    import test_collectors_travel as ttr
    refs = {}
    refs["calendar"] = [r["ref"] for r in tcal.run()[0].records]
    refs["travel"] = [r["ref"] for r in ttr.run(ttr.cfg(), {"travel": load("almanac_travel_window.json")})[0].records]
    refs["todoist"] = [r["ref"] for r in ttd.run()[0].records]
    rem_doc = load("almanac_reminders.json")
    rem_doc = {**rem_doc, "reminders": [dict(x, id=i) for x, i in zip(rem_doc["reminders"], (
        "REM-1", "6F9619FF-8B86-D011-B42D-00CF4FC964FF", "x-apple-reminderkit://REMCDReminder/6F9619FF-8B86-D011",
        "REM-4", "REM-5"))]} if isinstance(rem_doc, dict) and "reminders" in rem_doc else rem_doc
    refs["reminders"] = [r["ref"] for r in reminders.collect({"unmapped_lane": "personal", "horizon_h": 48}, NOW,
                                                             almanac=FakeAlmanac({"reminders": rem_doc})).records]
    om = "https://api.open-meteo.com/v1/forecast"
    refs["weather"] = [r["ref"] for r in weather.collect({"lat": 10.0, "lon": 20.0, "hours": 24, "block_h": 3}, NOW,
                                                         http=FakeHTTP({om: (200, load("open_meteo_hourly.json"))})).records]
    refs["bills"] = [r["ref"] for r in bills.collect({"path": str(FIX / "bills_register.md"), "horizon_days": 7},
                                                     NOW).records]
    assert all(refs.values()), {k: len(v) for k, v in refs.items()}
    assert any(r.count(":") == 4 for r in refs["weather"])
    for src, rs in refs.items():
        for ref in rs:
            assert handling.normalize_ref(ref) == ref, (src, ref)
    for ref in ("ext:todoist:todoist:abc", "note:apple:0123abcd", "mail:12345", "cal:0123456789abcdef"):
        assert handling.normalize_ref(ref) == ref
    for bad in ("bill:Water Co", "mail:<id@x>", "todoist:a b", 'todoist:"x"', "x:1:2:3:4:5:6:7"):
        with pytest.raises(handling.HandlingError):
            handling.normalize_ref(bad)


# ---------------------------------------------------------------- A3: "done" holds until completed; "later" defers

def test_done_marker_holds_until_completed_with_a_7_day_maximum(setup):
    """A3: "done" no longer ends at the end of the day (it was offered again the next morning). Default until is 7
    days; other states keep the end of today's hours."""
    data = setup()
    t = FakeTelegram()
    run(T0, [HELD, OTHER], [decision("silent")], t)
    done = mark(data, HELD_REF, T0 + H1, state="done")
    assert done["until"] == store.iso((T0 + H1 + timedelta(days=7)).astimezone(timezone.utc))
    doing = mark(data, "todoist:other1", T0 + H1, state="doing")
    assert doing["until"] != done["until"] and doing["until"] < done["until"]
    with_conn(data, lambda c: handling.clear(c, "todoist:other1", now=T0 + H1))
    rec, tr = run(T0 + 24 * H1, [HELD, OTHER, THIRD], [HELD_OFFER, OTHER_OFFER], t)   # next morning, still open
    assert (rec["reason"], rec["item_ref"]) == ("sent", "todoist:other1") and "refocus" in rec["gate_reason"]
    assert f"- {HELD_REF}: the user told you they are handling it" in posted_user_text(tr, 0)
    line = handling.describe(done, "America/New_York")
    assert "you said it's done; I won't bring it up until it's closed, or " in line and "at the latest" in line


def test_done_marker_released_when_the_task_leaves_its_source(setup):
    data = setup()
    t = FakeTelegram()
    run(T0, [HELD, OTHER], [decision("silent")], t)
    mark(data, HELD_REF, T0 + H1, state="done")
    run(T0 + 2 * H1, [OTHER], [decision("silent")], t)                  # completed: gone from Todoist
    rows = with_conn(data, lambda c: [dict(r) for r in c.execute("SELECT cleared_by FROM handling")])
    assert rows == [{"cleared_by": "gone"}]
    rec, tr = run(T0 + 3 * H1, [HELD, OTHER], [HELD_OFFER], t)          # reopened later: offerable again
    assert (rec["reason"], rec["item_ref"]) == ("sent", HELD_REF)


def test_done_marker_released_when_a_recurring_task_moves_its_due_date(setup):
    data = setup()
    t = FakeTelegram()
    run(T0, [HELD, OTHER], [decision("silent")], t)
    mark(data, HELD_REF, T0 + H1, state="done")
    run(T0 + 2 * H1, [HELD, OTHER], [decision("silent")], t)           # still open, same due: kept
    assert with_conn(data, lambda c: list(handling.active(c, T0 + 2 * H1))) == [HELD_REF]
    nxt = task("fakeTask0001", "2026-12-07", title="Renew the permit")   # completed recurring: next due date
    run(T0 + 3 * H1, [nxt, OTHER], [decision("silent")], t)
    rows = with_conn(data, lambda c: [dict(r) for r in c.execute("SELECT cleared_by FROM handling")])
    assert rows == [{"cleared_by": "moved"}]


def test_done_marker_kept_when_the_source_failed_and_settle_never_creates_the_table(setup):
    data = setup()
    run(T0, [HELD], [decision("silent")], FakeTelegram())
    assert with_conn(data, lambda c: handling.settle(c, [], [{"source": "todoist", "ok": True}], T0)) == 0
    assert with_conn(data, handling.present) is False
    mark(data, HELD_REF, T0 + H1, state="done")
    n = with_conn(data, lambda c: handling.settle(c, [], [{"source": "todoist", "ok": False}], T0 + 2 * H1))
    assert n == 0 and with_conn(data, lambda c: list(handling.active(c, T0 + 2 * H1))) == [HELD_REF]
    later = T0 + timedelta(days=7, hours=2)                              # the 7-day maximum still ends it
    assert with_conn(data, lambda c: handling.active(c, later)) == {}


def test_reader_change_keeps_done_marker(setup):
    data = setup()
    run(T0, [HELD], [decision("silent")], FakeTelegram())
    mark(data, HELD_REF, T0 + H1, state="done")
    other = [{"source": "todoist", "ok": True, "ref_prefix": "todoist_mcp"}]
    assert with_conn(data, lambda c: handling.settle(c, [], other, T0 + 2 * H1)) == 0


def _followup(data, now, due):
    return with_conn(data, lambda c: followups.agree(c, kind="commitment", due_at=due, now=now, ref=HELD_REF,
                                                     lane="personal", title="Renew the permit"))


def _fstate(data, fid):
    return with_conn(data, lambda c: dict(c.execute("SELECT state, last_reason FROM followups WHERE id = ?",
                                                    (fid,)).fetchone()))


@pytest.mark.parametrize("state,closed", [("doing", True), ("done", True), ("later", False)])
def test_later_marker_defers_a_waiting_followup_instead_of_closing_it(setup, state, closed):
    """A3 (critic): "doing"/"done" close a waiting follow-up (unchanged); "later" only makes it wait, so the
    follow-up can still ask once the marker ends."""
    data = setup()
    run(T0, [HELD], [decision("silent")], FakeTelegram())
    fid = _followup(data, T0, T0 + 6 * H1)
    mark(data, HELD_REF, T0 + H1, state=state, until="+3h")
    with_conn(data, lambda c: followups.step(c, data=data, cfg={}, snap=None, now=T0 + 2 * H1, transport=None,
                                             label="WORK"))
    got = _fstate(data, fid)
    if closed:
        assert (got["state"], got["last_reason"]) == ("closed", "handling")
    else:
        assert got["state"] == "agreed"
        assert with_conn(data, lambda c: followups.leave_alone(c, HELD_REF, T0 + 2 * H1))[0] == "handling_later"
        assert with_conn(data, lambda c: followups.leave_alone(c, HELD_REF, T0 + 5 * H1)) is None   # ended

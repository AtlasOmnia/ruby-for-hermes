"""Issue #37: day suggestions for a connected list other than Todoist (a code sentence that changes nothing) and web
lookups with their own switch (no Todoist level, no ruby-hands). Real tick entry point, fake model / Telegram,
invented records and queues under tmp_path."""
from __future__ import annotations

import json
from contextlib import closing
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from acting_helpers import T0, incoming, queue_dirs
from judge_helpers import FETCHED, MODEL, collectors, decision, make_router, ready_script, task
from send_helpers import FakeTelegram, write_env
from ruby import acting, paths, prompt, store, suggestions, task_changes, tick
from ruby.collectors import base
from ruby.hands import queue as hqueue
from ruby.prep import collect as pc

import test_day_suggestion as ds
import test_event_lookup as el
from ruby import judge_tick

# The calls that use these helpers sit in judge_tick's shared ``run`` / ``_Snap`` / ``_run`` (lane i38's functions):
# the tick tests below run once those calls are in (evidence/i37/i38-wiring.patch); the helpers are tested here alone.
WIRED = "_web_lookup_enabled(conn, level, cfg, data, now)" in Path(judge_tick.__file__).read_text(encoding="utf-8")
needs_wiring = pytest.mark.skipif(not WIRED, reason="judge_tick.run does not call the #37 helpers yet (lane i38)")

TEXT = "Water the plants has been open for a week."
REM = base.record("personal", "reminders", "reminder:R1", FETCHED, title="Water the plants", due="2026-11-20",
                  due_has_time=False, overdue=True)
REM2 = base.record("personal", "reminders", "reminder:R2", FETCHED, title="Sort the garage shelves",
                   due="2026-11-29", due_has_time=False, overdue=False)
CANDIDATES = ["2026-11-28", "2026-11-30", "2026-12-01"]     # T0 is Fri 11-27; Sunday has a reminder


def setup(data, *, other_on, todoist_ask=False):
    ds.setup(data, level="max", action_level="ask" if todoist_ask else None)
    if other_on:
        task_changes.set_suggestions(data, True, by="test", now=T0 - timedelta(days=1))
    return data


def run_rem(records, doc, now=T0):
    r, transport, c = make_router(ready_script(doc))
    tg = FakeTelegram()
    row = tick.run(now=now, collectors=collectors({"reminders": records}), judge_router=r, clock=c.monotonic,
                   transport=tg)
    return row, tg, transport


def offer(day="2026-11-30", ref="reminder:R1"):
    d = decision("offer", item_ref=ref, text=TEXT, trigger="overdue")
    d["day_suggestion"] = {"item_ref": ref, "day": day}
    return d


# ---------------------------------------------------------------- pure: any list with due dates

def test_candidate_days_for_reminders_and_a_made_up_list_with_due_dates():
    made_up = {**task(7, "2026-11-20", overdue=True, source="todoist"), "source": "task_0123456789abcdef",
               "ref": "task_0123456789abcdef:t7"}
    for rec in (REM, made_up):
        assert suggestions.annotate([rec, REM2], T0)[0].get(suggestions.FIELD) is None       # default: Todoist only
        got = suggestions.annotate([rec, REM2], T0, ("other",))[0]
        assert got[suggestions.FIELD] == CANDIDATES
    undated = {**REM, "due": None}
    assert suggestions.candidate_days(undated, [undated], T0, ("other",)) == []               # waits for a pick
    assert suggestions.candidate_days({**REM, "lane": "work"}, [REM], T0, ("other",)) == []
    line = suggestions.sentence_only("2026-11-30")
    assert line.startswith("Suggested day: Mon Nov 30.") and "go" not in line.lower().split()
    assert len(line) <= suggestions.SENTENCE_MAX


# ---------------------------------------------------------------- through the tick

@needs_wiring
def test_a_reminders_day_suggestion_names_the_day_and_changes_nothing(data_dir, tmp_path, monkeypatch):
    root = queue_dirs(tmp_path / "hands" / "workspace" / "queue")
    monkeypatch.setenv("RUBY_HANDS_QUEUE", str(root))
    data = setup(data_dir, other_on=True)
    row, tg, transport = run_rem([REM, REM2], offer())
    assert "day_suggestion" in ds.schema(transport)["properties"]
    assert f'"{suggestions.FIELD}": {json.dumps(CANDIDATES)}' in ds.user(transport)
    assert (row["decision"], row["outcome"], row["suggestion"]) == ("offer", "sent", "offered_only")
    (text,) = [r["text"] for r in ds.q(data, "SELECT text FROM offers")]
    assert text == f"{TEXT} {suggestions.sentence_only('2026-11-30')}" and len(text) <= prompt.MAX_TEXT
    assert ds.q(data, "SELECT id FROM proposals") == [] and incoming(root) == []    # no action, nothing queued


@needs_wiring
def test_a_day_not_offered_for_reminders_is_refused_and_the_plain_offer_stays(data_dir, tmp_path, monkeypatch):
    monkeypatch.setenv("RUBY_HANDS_QUEUE", str(queue_dirs(tmp_path / "hands" / "workspace" / "queue")))
    data = setup(data_dir, other_on=True)
    row, _tg, _t = run_rem([REM, REM2], offer(day="2026-11-29"))
    assert row["suggestion"] == "rejected:day_not_offered"
    (text,) = [r["text"] for r in ds.q(data, "SELECT text FROM offers")]
    assert "Suggested day" not in text


@needs_wiring
def test_without_the_switch_reminders_get_no_suggestion_fields(data_dir, tmp_path, monkeypatch):
    monkeypatch.setenv("RUBY_HANDS_QUEUE", str(queue_dirs(tmp_path / "hands" / "workspace" / "queue")))
    setup(data_dir, other_on=False)
    _row, _tg, transport = run_rem([REM, REM2], decision("silent"))
    assert ds.system(transport).startswith("Ruby judgment prompt judge-v8\n")
    assert "day_suggestion" not in json.dumps(ds.body(transport)["response_format"])


# ---------------------------------------------------------------- web lookups: their own switch

def lookup_world(data, tmp_path, monkeypatch, *, todoist_ask):
    monkeypatch.setenv("RUBY_HANDS_QUEUE", str(queue_dirs(tmp_path / "hands" / "workspace" / "queue")))
    proot = tmp_path / "prep" / "workspace" / "queue"
    hqueue.ensure(proot)
    (proot.parent / el.MANIFEST).write_text(json.dumps({"files": {}, "jobs": {}}), encoding="utf-8")
    monkeypatch.setenv(pc.QUEUE_ENV, str(proot))
    (data / "collectors.json").write_text(json.dumps(el.CCFG))
    (data / "router.json").write_text(json.dumps({"schema": "ruby-router/v1", "model": MODEL}))
    paths.set_mode(data, "pilot", by="test", now=T0 - timedelta(days=30))
    write_env(data.parent)
    el.save_level(data, "max")
    if todoist_ask:
        with closing(store.open_store(data)) as conn:
            acting.set_level(conn, "todoist.reschedule", "ask", by="j", now=T0 - timedelta(days=30), override=True)
    return proot


@needs_wiring
def test_lookups_on_work_without_todoist_changes_or_hands(data_dir, tmp_path, monkeypatch):
    root = lookup_world(data_dir, tmp_path, monkeypatch, todoist_ask=False)
    monkeypatch.delenv("RUBY_HANDS_QUEUE")
    pc.set_lookups(data_dir, True, by="test", now=T0 - timedelta(hours=2))
    row, _tg, t = el.run([el.item(), el.OTHER], el.offer())
    assert el.system(t).startswith("Ruby judgment prompt judge-v8+event_lookup\n")
    assert "day_suggestion" not in json.dumps(el.body(t)["response_format"])
    assert (row["decision"], row["outcome"], row["lookup"]) == ("offer", "sent", "offered")
    (o,) = el.q(data_dir, "SELECT text FROM offers")
    assert o["text"] == f"{el.TEXT} {el.SENTENCE}"
    assert el.files(root, "incoming") == []                                 # nothing leaves before the reply


@needs_wiring
@pytest.mark.parametrize("todoist_ask,choice,line", [
    (True, None, "judge-v8+day_suggestion+event_lookup"),     # an existing setup keeps what it had
    (False, None, "judge-v8"),                                 # never chosen and no Todoist changes: off
    (True, False, "judge-v8+day_suggestion"),                  # turned off: day suggestions stay, lookups go
    (False, True, "judge-v8+event_lookup"),
])
def test_the_lookup_switch_and_the_earlier_rule(data_dir, tmp_path, monkeypatch, todoist_ask, choice, line):
    lookup_world(data_dir, tmp_path, monkeypatch, todoist_ask=todoist_ask)
    if choice is not None:
        pc.set_lookups(data_dir, choice, by="test", now=T0 - timedelta(hours=2))
    _row, _tg, t = el.run([el.item(), el.OTHER], decision("silent"))
    assert el.system(t).startswith(f"Ruby judgment prompt {line}\n")


def test_lookups_choice_reads_absent_as_never_chosen_and_doubt_as_off(data_dir):
    assert pc.lookups_choice(data_dir) is None
    pc.set_lookups(data_dir, True, by="test", now=T0)
    assert pc.lookups_choice(data_dir) is True
    raw = json.loads((data_dir / "config.json").read_text())
    raw[pc.LOOKUPS_KEY] = {"on": "yes"}
    (data_dir / "config.json").write_text(json.dumps(raw))
    assert pc.lookups_choice(data_dir) is False


# ---------------------------------------------------------------- the helpers alone (no wiring needed)

def test_lists_follow_todoist_rule_and_the_other_lists_switch(data_dir):
    assert suggestions.lists(False, "max", data_dir) == ()
    assert suggestions.lists(True, "max", data_dir) == ("todoist",)          # exactly as before
    task_changes.set_suggestions(data_dir, True, by="test", now=T0)
    assert suggestions.lists(False, "max", data_dir) == ("other",)
    assert suggestions.lists(True, "max", data_dir) == ("todoist", "other")
    assert suggestions.lists(True, "balanced", data_dir) == ("todoist",)     # below Active: no other list
    task_changes.set_suggestions(data_dir, False, by="test", now=T0)
    assert suggestions.lists(False, "close", data_dir) == ()


def judged(day="2026-11-30", ref="reminder:R1", decision_="offer", action=None, text=TEXT):
    return SimpleNamespace(decision=decision_, proposed_action=action, day_suggestion={"item_ref": ref, "day": day},
                           item_ref=ref, text=text)


def test_offer_only_checks_the_day_and_never_builds_an_action():
    recs = suggestions.annotate([REM, REM2], T0, ("other",))
    item = recs[0]
    rec = {}
    got = suggestions.offer_only(rec, judged(), item, recs, True, now=T0, lists=("other",))
    assert got == {"day": "2026-11-30", "sentence": suggestions.sentence_only("2026-11-30")}
    assert rec["suggestion"] == "offered_only" and "action" not in got
    for j, offered, code in ((judged(day="2026-11-29"), True, "day_not_offered"), (judged(), False, "not_offered"),
                             (judged(action={"x": 1}), True, "with_action"),
                             (judged(text="I moved the plants task for you."), True, "done_claim")):
        rec = {}
        assert suggestions.offer_only(rec, j, item, recs, offered, now=T0, lists=("other",)) is None
        assert rec["suggestion"] == f"rejected:{code}"
    rec = {}
    assert suggestions.offer_only(rec, judged(), item, recs, True, now=T0, lists=("todoist",)) is None   # off


def test_web_lookup_enabled_has_its_own_switch(data_dir, monkeypatch):
    monkeypatch.setattr(judge_tick, "_lookup", lambda level, data, now: True)
    todoist = {"on": False}
    monkeypatch.setattr(judge_tick, "_suggest", lambda conn, level, cfg, data: todoist["on"])
    on = lambda: judge_tick._web_lookup_enabled(None, "max", {}, data_dir, T0)   # noqa: E731
    assert on() is False                                  # never chosen, no Todoist changes: off (new users)
    todoist["on"] = True
    assert on() is True                                   # never chosen, Todoist changes at ask: as before
    pc.set_lookups(data_dir, False, by="test", now=T0)
    assert on() is False                                  # chosen off wins
    todoist["on"] = False
    pc.set_lookups(data_dir, True, by="test", now=T0)
    assert on() is True                                   # chosen on: no Todoist level, no ruby-hands needed
    monkeypatch.setattr(judge_tick, "_lookup", lambda level, data, now: False)
    assert on() is False                                  # still needs the ruby-prep profile running


def test_the_lookup_only_variant():
    assert prompt.select_variant("max", event_lookup=True) == "lookup_only"
    assert prompt.select_variant("max", day_suggestion=True, event_lookup=True) == "event_lookup"
    assert prompt.select_variant("max", day_suggestion=True) == "day_suggestion"
    assert prompt.select_variant("balanced", event_lookup=True) == "template"
    assert "event_lookup" in prompt.schema_for("lookup_only")["properties"]
    assert "day_suggestion" not in prompt.schema_for("lookup_only")["properties"]

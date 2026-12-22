"""``dream.json`` ``connect.source_groups``: sources the owner lists together count as one source for the connect step.

Each case runs the whole dream with a fake router, so the proposal goes through the real connect stage. Every record
is invented.
"""
from __future__ import annotations

import json
import re

import pytest

from conftest import REPO
from judge_helpers import cal, make_router, ready_script, task
from ruby import dream, learned, store
from test_dream import (DAY, FIRE, cand, conn_, connect_doc, counts, fact, posts, proposal, run, run_row, stage_rows,
                        write_cfg)

INVOICE = ["ext:mailroom", "ext:finance", "todoist"]     # one invoice seen in mail, in the books and as a task


def write_intake(data_dir, *names):
    (data_dir / "intake.json").write_text(json.dumps({"schema": "ruby-intake/v1", "sources": {
        n: {"max_per_day": 5, "live": "never", "counts_toward_precision": False, "mute_namespace": n} for n in names}}))


def upsert(conn, text, *, source, ref, topic):
    return learned.upsert_inferred(conn, fact=text, category="finance", topic=topic, source=source, evidence_ref=ref,
                                   lane="personal", now=DAY, confidence=0.7)[1]


def world(data_dir):
    """One record of every kind the connect step reads -> {name: ref the model would cite}."""
    write_intake(data_dir, "mailroom", "finance", "parcels")
    conn = conn_(data_dir)
    refs = {
        "mailroom": f"C{cand(conn, 'Garden invoice arrived', source='ext:mailroom')}",
        "finance": f"C{cand(conn, 'Garden invoice is unpaid', source='ext:finance')}",
        "parcels": f"C{cand(conn, 'A parcel of seeds is on its way', source='ext:parcels')}",
        "chat": f"C{cand(conn, 'Wants to settle the garden invoice', source='session_scan')}",
        "check_in": f"C{cand(conn, 'Check-in on the garden invoice', source='commitment')}",
        "memory": f"F{fact(conn, 'Has a garden invoice to settle', topic='invoice')}",
        "profile": f"F{upsert(conn, 'Gardener bills monthly', source='profile:home', ref='ask:1', topic='gardener')}",
        "chat_fact": f"F{upsert(conn, 'Settles bills on Fridays', source='session', ref='session:p:1', topic='bills')}",
        "answer": "F%d" % learned.add_answer(conn, fact="Pays the gardener by card", category="finance", topic="card",
                                             now=DAY),
    }
    # learned from a memory file first, seen again in a conversation: the row still says ``memory``
    upsert(conn, "Keeps garden receipts", source="memory", ref="memory:p:M#2", topic="receipts")
    refs["merged"] = f"F{upsert(conn, 'Keeps garden receipts', source='session', ref='session:p:2', topic='receipts')}"
    # more evidence than the row still lists: where the dropped part came from is unknown
    refs["trimmed"] = f"F{upsert(conn, 'Likes tidy hedges', source='memory', ref='memory:p:M#3', topic='hedges')}"
    conn.execute("UPDATE learned_facts SET evidence_count = 12 WHERE id = ?", (int(refs["trimmed"][1:]),))
    store.save_snapshot(conn, "t1", DAY.replace(hour=22), "evening", [task("100", "2026-11-25", title="Pay invoice")], [])
    return conn, {**refs, "task": "T1", "event": "E1", "evening": "V1"}


def calendar(now, days):
    return [cal("e1", "2026-11-24T12:00:00-05:00", title="Garden centre", end="2026-11-24T13:00:00-05:00")]


def connect(data_dir, names, groups=None):
    """-> True when the proposal citing ``names`` was stored; False when it was refused as ``single_source``."""
    conn, refs = world(data_dir)
    if groups is not None:
        write_cfg(data_dir, {"connect": {"source_groups": groups}})
    r, t, clock = make_router(ready_script(connect_doc(
        proposal("Settle the garden invoice before the visit.", [refs[n] for n in names]))))
    out = run(data_dir, router=r, clock=clock.monotonic, sleep=clock.sleep, calendar_fn=calendar)
    assert out["outcome"] == "done", out
    assert len(posts(t)) == 1
    prompt = json.dumps(posts(t)[0][2])
    assert all(refs[n] in prompt for n in names)
    got = json.loads(stage_rows(conn)["connect"]["counts"])
    assert counts(conn, "offers") == 0
    assert (got["stored"], got["rejected"]) in ((1, {}), (0, {"single_source": 1}))
    return got["stored"] == 1


# ---------- no groups: as before ----------

@pytest.mark.parametrize("groups", [None, []], ids=["absent", "empty_list"])
@pytest.mark.parametrize("names,stored", [
    (("finance", "task"), True), (("memory", "finance"), True), (("chat_fact", "chat"), True),
    (("memory", "check_in"), True), (("finance", "mailroom"), False), (("event", "evening"), False)])
def test_without_groups_nothing_changes_and_the_check_does_not_run(data_dir, monkeypatch, groups, names, stored):
    def never(*a):
        raise AssertionError("the source group check ran without groups")
    monkeypatch.setattr(dream, "_corroborated", never, raising=False)
    monkeypatch.setattr("ruby.intake.load_config", never)
    assert connect(data_dir, names, groups) is stored


# ---------- with groups ----------

@pytest.mark.parametrize("names", [
    ("finance", "task"), ("mailroom", "task"), ("mailroom", "finance", "task"),
    # facts do not record which system they came from, so they never back up a grouped record
    ("memory", "finance"), ("profile", "finance"), ("chat_fact", "task"), ("memory", "mailroom", "finance", "task"),
    # a check-in repeats an item Ruby already saw elsewhere: same rule
    ("check_in", "task"), ("check_in", "memory"),
], ids="+".join)
def test_records_of_one_group_do_not_corroborate_each_other(data_dir, names):
    assert connect(data_dir, names, [INVOICE]) is False


@pytest.mark.parametrize("names", [
    ("finance", "event"), ("task", "evening"), ("parcels", "task"), ("chat", "task"), ("memory", "event"),
    ("memory", "parcels"), ("memory", "chat"), ("chat_fact", "event"), ("answer", "finance"), ("answer", "task"),
    ("memory", "finance", "task", "event"),
], ids="+".join)
def test_a_source_outside_the_group_still_corroborates(data_dir, names):
    assert connect(data_dir, names, [INVOICE]) is True


def test_two_groups_are_two_sources(data_dir):
    assert connect(data_dir, ("finance", "task"), [["ext:finance", "ext:mailroom"], ["todoist", "calendar"]]) is True


def test_calendar_group_covers_events_and_free_evenings(data_dir):
    assert connect(data_dir, ("task", "event", "evening"), [["todoist", "calendar"]]) is False


@pytest.mark.parametrize("name", ["chat_fact", "merged", "trimmed"])
def test_a_fact_from_a_conversation_does_not_back_up_that_conversation(data_dir, name):
    """The scan stores a follow-up and a fact from the same message; ``session_scan`` is one source in no group."""
    assert connect(data_dir, (name, "chat"), [INVOICE]) is False


def test_groups_never_accept_what_the_kind_rule_refuses(data_dir):
    """Two follow-ups from different sources are still one kind of input; the added fact backs up neither."""
    assert connect(data_dir, ("chat", "finance", "chat_fact"), [INVOICE]) is False


# ---------- config ----------

BAD = [
    ("todoist", "must be a list"), ({"invoice": INVOICE}, "must be a list"), (None, "must be a list"),
    (["todoist", "calendar"], "non-empty list"), ([[]], "non-empty list"), ([["todoist"], []], "non-empty list"),
    ([["todoist", 5]], "unknown source"), ([["todoist", ["calendar"]]], "unknown source"),
    ([["todoist", "mail"]], "unknown source"), ([["todoist", "memory"]], "unknown source"),
    ([["Todoist"]], "unknown source"), ([["ext:"]], "unknown source"), ([["ext:finance\n"]], "unknown source"),
    ([["todoist", "ext:nowhere"]], "unknown source"),
    ([["todoist", "todoist"]], "more than once"), ([["todoist"], ["calendar", "todoist"]], "more than once"),
]


@pytest.mark.parametrize("groups,needle", BAD)
def test_bad_groups_make_the_config_invalid(data_dir, groups, needle):
    write_intake(data_dir, "finance")
    write_cfg(data_dir, {"connect": {"source_groups": groups}})
    with pytest.raises(dream.ConfigError, match=needle) as exc:
        dream.load_config(data_dir)
    assert "connect.source_groups" in str(exc.value)


@pytest.mark.parametrize("intake", [None, "{not json"], ids=["absent", "unreadable"])
def test_an_intake_source_needs_a_readable_intake_config(data_dir, intake):
    if intake:
        (data_dir / "intake.json").write_text(intake)
    write_cfg(data_dir, {"connect": {"source_groups": [["todoist", "ext:finance"]]}})
    with pytest.raises(dream.ConfigError, match="connect.source_groups"):
        dream.load_config(data_dir)


def test_bad_groups_skip_the_night_like_any_bad_config(data_dir):
    conn, _ = world(data_dir)
    write_cfg(data_dir, {"connect": {"source_groups": [["todoist", "ext:nowhere"]]}})
    r, t, clock = make_router(ready_script(connect_doc()))
    out = run(data_dir, router=r, clock=clock.monotonic, sleep=clock.sleep, calendar_fn=calendar)
    assert out["outcome"] == "config_invalid" and not t.calls
    assert run_row(conn)["status"] == "skipped" and run_row(conn)["reason"] == "config_invalid"
    assert counts(conn, "dream_stages") == 0
    with pytest.raises(dream.ConfigError, match="ext:nowhere"):     # what `rubyctl.py dream run --dry-run` prints
        dream.plan(FIRE, data_dir)


def test_documented_example_runs(data_dir):
    section = (REPO / "README.md").read_text(encoding="utf-8").split("## Setup: dream source groups", 1)[1]
    blocks = re.findall(r"```json\n(.*?)```", section.split("\n## ", 1)[0], re.S)
    assert len(blocks) == 2
    for name, text in zip(("dream.json", "intake.json"), blocks):
        (data_dir / name).write_text(text)
    assert dream.load_config(data_dir)["connect"]["source_groups"] == [INVOICE]

"""Tick focus, Fix 1 (2026-12-04): a cooled-down item no longer stalls the tick.

Evidence: from 14:00 UTC on 2026-12-04, 17 ticks judged ``ok`` and picked the same Todoist item. Each
one was dropped ``cooldown`` in the delivery gate, so no other offer went out all day. Now the records whose own topic is
held (cooldown / muted / acknowledged / follow-up cap, the delivery gate's own ``cooldown.block_reason``) are listed under
``NOT NOW``. If all records are held, the tick ends silently with no model call. If the judge still picks a blocked item,
it is re-judged once without it. Every record and every reply is invented.
"""
from __future__ import annotations

import json
from datetime import timedelta

import pytest

from conftest import et
from judge_helpers import MODEL, collectors, decision, make_router, posted_user_text, ready_script, task
from router_helpers import slots_doc
from send_helpers import FakeTelegram, write_env
from ruby import judge_tick, paths, prompt, store, tick

CCFG = {"schema": "ruby-collectors/v1", "timeouts_s": {"default": 2},
        **{k: {} for k in ("calendar", "travel", "todoist", "reminders", "weather", "bills", "mail")}}
T0 = et(2026, 11, 23, 9, 0)   # Monday 09:00 ET
H1 = timedelta(hours=1)
HELD = task("fakeTask0001", "2026-11-30", title="Renew the permit")      # the stalled item (invented content)
OTHER = task("other1", "2026-11-30", title="Return the drill")
THIRD = task("other2", "2026-11-30", title="Book the vet")
HELD_OFFER = decision("offer", "todoist:fakeTask0001", "The permit renewal is due Monday.")
OTHER_OFFER = decision("offer", "todoist:other1", "The drill is due back Monday.")


@pytest.fixture
def setup(data_dir):
    def _setup(mode="pilot"):
        (data_dir / "collectors.json").write_text(json.dumps(CCFG))
        (data_dir / "router.json").write_text(json.dumps({"schema": "ruby-router/v1", "model": MODEL}))
        paths.set_mode(data_dir, mode, by="test", now=T0 - timedelta(days=30))
        write_env(data_dir.parent)
        return data_dir
    return _setup


def run(now, recs, docs, telegram, slots=None):
    r, transport, c = make_router(ready_script(*docs, slots=slots))
    rec = tick.run(now=now, collectors=collectors({"todoist": recs}), judge_router=r, clock=c.monotonic,
                   transport=telegram)
    return rec, transport


def q(data, sql, *a):
    conn = store.open_store(data)
    try:
        return [dict(r) for r in conn.execute(sql, a)]
    finally:
        conn.close()


def _cool_held(t):
    rec, _ = run(T0, [HELD], [HELD_OFFER], t)
    assert rec["reason"] == "sent"


def test_replay_held_cooled_judge_still_picks_it_then_refocuses_on_another_item(setup):
    """Today's pattern: the judge keeps choosing the cooled item. It is re-judged once and the other item is offered."""
    data = setup()
    t = FakeTelegram()
    _cool_held(t)
    rec, tr = run(T0 + H1, [HELD, OTHER], [HELD_OFFER, OTHER_OFFER], t)
    assert (rec["decision"], rec["reason"], rec["outcome"], rec["item_ref"]) == ("offer", "sent", "sent",
                                                                               "todoist:other1")
    assert len(tr.posts()) == 2 and "refocus" in rec["gate_reason"] and "held_back:1" in rec["gate_reason"]
    second = posted_user_text(tr, 1)
    assert "## NOT NOW" in second and "- todoist:fakeTask0001: you already messaged about it recently" in second
    assert len(t.calls) == 2
    assert [o["item_ref"] for o in q(data, "SELECT item_ref FROM offers ORDER BY id")] == [
        "todoist:fakeTask0001", "todoist:other1"]


def test_replay_held_cooled_judge_reads_not_now_and_offers_another_item_in_one_call(setup):
    setup()
    t = FakeTelegram()
    _cool_held(t)
    rec, tr = run(T0 + H1, [HELD, OTHER], [OTHER_OFFER], t)
    assert (rec["reason"], rec["item_ref"]) == ("sent", "todoist:other1") and len(tr.posts()) == 1
    user = posted_user_text(tr, 0)
    assert 'ref="todoist:fakeTask0001"' in user           # still rendered as context
    assert "## NOT NOW" in user and "refocus" not in (rec["gate_reason"] or "")


def test_refocus_is_bounded_to_one_extra_judgment(setup):
    """The judge insists on the cooled item twice: the second pick goes to the unchanged delivery gate (dropped,
    ``cooldown``). Never a third request, and no send."""
    setup()
    t = FakeTelegram()
    _cool_held(t)
    rec, tr = run(T0 + H1, [HELD, OTHER], [HELD_OFFER, HELD_OFFER, OTHER_OFFER], t)
    assert (rec["decision"], rec["reason"], rec["outcome"]) == ("offer", "cooldown", "dropped")
    assert len(tr.posts()) == 2 and len(t.calls) == 1


def test_all_items_cooled_is_a_clean_silent_outcome_without_a_model_call(setup):
    data = setup()
    t = FakeTelegram()
    _cool_held(t)
    rec, tr = run(T0 + 24 * H1, [HELD], [HELD_OFFER], t)                  # max silence wakes the gate
    assert (rec["decision"], rec["reason"], rec["outcome"]) == ("gated_silent", "all_held_back:cooldown", "silent")
    assert tr.posts() == [] and len(t.calls) == 1
    assert rec["gate_reason"].endswith("held_back:1")
    # the wake state is not advanced, so when the hold ends the item is judged again
    rec, tr = run(T0 + 3 * 24 * H1 + H1, [HELD], [HELD_OFFER], t)
    assert rec["reason"] == "sent" and len(tr.posts()) == 1
    assert q(data, "SELECT count(*) AS n FROM tick_snapshots")[0]["n"] >= 2      # silent ticks still captured


def test_mixed_hold_reasons_are_named(setup):
    from ruby import handling
    data = setup()
    t = FakeTelegram()
    _cool_held(t)
    conn = store.open_store(data)
    try:
        handling.mark(conn, "todoist:other1", now=T0 + H1, require_known=False)
    finally:
        conn.close()
    rec, tr = run(T0 + 2 * H1, [HELD, OTHER], [OTHER_OFFER], t)
    assert rec["reason"] == "all_held_back:cooldown+handling" and tr.posts() == []


def test_nothing_cooled_prompt_is_byte_identical_and_sends_unchanged(setup):
    recs = [HELD, OTHER, THIRD]
    a = prompt.build(recs, T0, band="weekday", facts=[])
    for hb in (None, {}, {"todoist:not-shown": "cooldown"}):
        b = prompt.build(recs, T0, band="weekday", facts=[], held_back=hb)
        assert b.messages == a.messages and b.request_hash == a.request_hash
    setup()
    t = FakeTelegram()
    rec, tr = run(T0, recs, [OTHER_OFFER], t)
    assert (rec["decision"], rec["reason"], rec["item_ref"]) == ("offer", "sent", "todoist:other1")
    assert len(tr.posts()) == 1 and "held_back" not in (rec["gate_reason"] or "")
    assert "## NOT NOW" not in posted_user_text(tr, 0)


def test_cooled_item_with_new_related_evidence_still_passes_the_unchanged_gate(setup):
    """The pre-judge hold uses item keys only; the delivery gate (and the refocus check) use the judgment's own topic.
    A pick that cites new related evidence is material under spec §7 and is not re-judged."""
    setup()
    t = FakeTelegram()
    _cool_held(t)
    doc = dict(HELD_OFFER, related_refs=["todoist:other1"], text="The permit renewal and the drill are both due Monday.")
    rec, tr = run(T0 + H1, [HELD, OTHER], [doc], t)
    assert (rec["reason"], rec["item_ref"]) == ("sent", "todoist:fakeTask0001") and len(tr.posts()) == 1


def test_shadow_mode_holds_back_the_same_way(setup):
    setup(mode="shadow")
    t = FakeTelegram()
    rec, _ = run(T0, [HELD], [HELD_OFFER], t)
    assert rec["reason"] == "shadow_prepared"
    rec, tr = run(T0 + H1, [HELD, OTHER], [HELD_OFFER, OTHER_OFFER], t)
    assert (rec["reason"], rec["item_ref"]) == ("shadow_prepared", "todoist:other1") and t.calls == []


def test_held_back_never_raises_and_defaults_to_nothing(setup):
    data = setup()
    conn = store.open_store(data)
    try:
        assert judge_tick._held_back(conn, [], T0, {"mode": "pilot"}, None) == {}
        assert judge_tick._held_back(None, [HELD], T0, {"mode": "pilot"}, None) == {}     # broken input: {}
    finally:
        conn.close()


def test_not_now_lines_are_content_free():
    text = prompt.render_not_now({"todoist:1": "cooldown", "cal:x": "handling", "mail:9": "weird"},
                                 {"todoist:1": {}, "cal:x": {}, "mail:9": {}})
    assert text.splitlines() == [prompt.NOT_NOW_HEADER, "- cal:x: the user told you they are handling it",
                                 "- mail:9: held back by code",
                                 "- todoist:1: you already messaged about it recently and nothing changed"]


HELD_REF = "todoist:fakeTask0001"
THIRD_OFFER = decision("offer", "todoist:other2", "The vet booking is due Monday.")


def busy(n):
    return [(200, slots_doc([True]))] * n + [(200, slots_doc([False]))]


def test_pick_citing_a_held_ref_gets_its_own_reason_and_refocuses(setup):
    """A1: B is not held, but cites held A in related_refs, which makes the offer part of A's topic (the gate drops
    it). The re-judge lists B with its own reason, not "you already messaged about it", and C goes out."""
    data = setup()
    t = FakeTelegram()
    _cool_held(t)
    doc = dict(OTHER_OFFER, related_refs=[HELD_REF], text="The drill and the permit are both due Monday.")
    rec, tr = run(T0 + H1, [HELD, OTHER, THIRD], [doc, THIRD_OFFER], t)
    assert (rec["decision"], rec["reason"], rec["item_ref"]) == ("offer", "sent", "todoist:other2")
    assert len(tr.posts()) == 2 and "refocus" in rec["gate_reason"]
    first, second = posted_user_text(tr, 0), posted_user_text(tr, 1)
    assert "Citing one in related_refs makes your offer part of that held topic" in first
    assert "- todoist:other1: your pick cited a NOT NOW item, which made it part of that held topic" in second
    assert "- todoist:other1: you already messaged" not in second
    assert f"- {HELD_REF}: you already messaged about it recently and nothing changed" in second
    assert [o["item_ref"] for o in q(data, "SELECT item_ref FROM offers ORDER BY id")] == [HELD_REF, "todoist:other2"]


def test_refocus_still_available_after_a_long_pre_judge_wait(setup):
    """A2: a pre-judge wait over rejudge_after_s re-collects (rejudged = 1) before any judge request. The blocked pick
    can still be re-judged once, because only one request has been made: 2 requests in total, never 3."""
    setup()
    t = FakeTelegram()
    _cool_held(t)
    rec, tr = run(T0 + H1, [HELD, OTHER], [HELD_OFFER, OTHER_OFFER, OTHER_OFFER], t, slots=busy(12))
    assert rec["rejudged"] == 1 and rec["wait_ms"] >= 360_000
    assert (rec["reason"], rec["item_ref"]) == ("sent", "todoist:other1") and "refocus" in rec["gate_reason"]
    assert len(tr.posts()) == 2


def test_long_pre_wait_then_two_blocked_picks_stops_at_two_requests(setup):
    setup()
    t = FakeTelegram()
    _cool_held(t)
    rec, tr = run(T0 + H1, [HELD, OTHER], [HELD_OFFER, HELD_OFFER, OTHER_OFFER], t, slots=busy(12))
    assert rec["rejudged"] == 1 and (rec["decision"], rec["reason"], rec["outcome"]) == ("offer", "cooldown", "dropped")
    assert len(tr.posts()) == 2 and len(t.calls) == 1


def test_stale_first_answer_rejudge_still_bars_refocus(setup):
    """A stale first answer (the wait happened inside the request) spends the second request on the re-judge; a
    blocked pick after it goes to the delivery gate. Never a third request."""
    setup()
    t = FakeTelegram()
    _cool_held(t)
    slots = [(200, slots_doc([False]))] + busy(12)
    rec, tr = run(T0 + H1, [HELD, OTHER], [HELD_OFFER, HELD_OFFER, OTHER_OFFER], t, slots=slots)
    assert rec["rejudged"] == 1 and "refocus" not in (rec["gate_reason"] or "")
    assert (rec["reason"], rec["outcome"]) == ("cooldown", "dropped") and len(tr.posts()) == 2


def test_not_now_section_is_capped_and_keeps_the_refocused_pick():
    """A4: at most 40 lines plus "+N more"; the first entries (a refocused pick is inserted first) are kept."""
    held = {"todoist:zz-pick": "cites_held", **{f"todoist:h{i:03d}": "cooldown" for i in range(60)}}
    text = prompt.render_not_now(held, set(held))
    lines = text.splitlines()
    assert lines[0] == prompt.NOT_NOW_HEADER and len(lines) == 1 + 40 + 1 and lines[-1] == "- +21 more held back"
    assert "- todoist:zz-pick: your pick cited a NOT NOW item, which made it part of that held topic" in lines
    small = {f"todoist:h{i}": "cooldown" for i in range(40)}
    assert "more held back" not in prompt.render_not_now(small, set(small))

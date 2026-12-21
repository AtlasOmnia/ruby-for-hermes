"""S13.1 (G1): generic per-topic cooldown and feedback mutes (spec §7), enforced in the tick's delivery gates for every
offer source (snapshot records, session-scan / dream-connect / morning-queue candidates).

A topic = the refs an offer cites (its record, a travel record's event, a candidate's cited refs). After an offer on a
topic, further offers on it are suppressed silently (``cooldown``) for ``judge.json`` ``cooldown_days`` unless a
material change happened on a cited record (decision-field hash, a new deadline bucket, new cited evidence). A 👎 or a
"too much" reply mutes the topic for ``mute_days`` (``muted``). Every record is invented; Telegram is a fake transport.
"""
from __future__ import annotations

import json
from datetime import timedelta

import pytest

from conftest import et
from judge_helpers import MODEL, collectors, decision, make_router, ready_script, task
from send_helpers import CHAT, FakeTelegram, write_env
from ruby import feedback, judge, paths, store, tick

CCFG = {"schema": "ruby-collectors/v1", "timeouts_s": {"default": 2},
        **{k: {} for k in ("calendar", "travel", "todoist", "reminders", "weather", "bills", "mail")}}
T0 = et(2026, 11, 23, 9, 0)   # Monday 09:00 ET, weekday band
DAY = timedelta(days=1)
TASK = task(1, "2026-11-30", title="Renew library card")
OFFER = decision("offer", "todoist:1", "Your library card renewal is due next Monday.")


@pytest.fixture
def setup(data_dir):
    def _setup(mode="pilot", judge_cfg=None):
        (data_dir / "collectors.json").write_text(json.dumps(CCFG))
        (data_dir / "router.json").write_text(json.dumps({"schema": "ruby-router/v1", "model": MODEL}))
        if judge_cfg is not None:
            (data_dir / "judge.json").write_text(json.dumps({"schema": "ruby-judge/v1", **judge_cfg}))
        paths.set_mode(data_dir, mode, by="test", now=T0 - timedelta(days=30))  # not the install day
        write_env(data_dir.parent)
        return data_dir
    return _setup


def run(now, recs, doc, transport):
    r, _, c = make_router(ready_script(doc))
    return tick.run(now=now, collectors=collectors(recs), judge_router=r, clock=c.monotonic, transport=transport)


def q(data, sql, *a):
    conn = store.open_store(data)
    try:
        return [dict(r) for r in conn.execute(sql, a)]
    finally:
        conn.close()


def react(data, message_id, emoji, now):
    conn = store.open_store(data)
    try:
        return feedback.record_reaction(conn, chat_id=CHAT, message_id=str(message_id), emojis=[emoji], now=now)
    finally:
        conn.close()


def last_message_id(t: FakeTelegram) -> int:
    return t.next_id


# ---------- cooldown ----------

def test_cooldown_suppresses_repeat_offer_on_same_topic(setup):
    data = setup()
    t = FakeTelegram()
    assert run(T0, {"todoist": [TASK]}, OFFER, t)["reason"] == "sent"
    rec = run(T0 + DAY, {"todoist": [TASK]}, OFFER, t)            # unchanged record, judge repeats itself
    assert (rec["decision"], rec["reason"], rec["outcome"]) == ("gated_silent", "all_held_back:cooldown", "silent")
    assert len(t.calls) == 1 and len(q(data, "SELECT id FROM offers")) == 1    # silent: no extra send, no offer row
    rec = run(T0 + 2 * DAY, {"todoist": [TASK]}, OFFER, t)
    assert rec["reason"] == "all_held_back:cooldown" and len(t.calls) == 1
    rec = run(T0 + 3 * DAY + timedelta(hours=1), {"todoist": [TASK]}, OFFER, t)   # cooldown_days (3) elapsed
    assert rec["reason"] == "sent" and len(t.calls) == 2


def test_material_change_on_cited_record_re_allows(setup):
    setup()
    t = FakeTelegram()
    run(T0, {"todoist": [TASK]}, OFFER, t)
    moved = task(1, "2026-12-01", title="Renew library card")       # decision field (due) changed
    updated = decision("offer", "todoist:1", "Your library card renewal is due next Tuesday.")
    rec = run(T0 + DAY, {"todoist": [moved]}, updated, t)
    assert rec["reason"] == "sent" and len(t.calls) == 2


def test_deadline_bucket_escalation_re_allows(setup):
    setup()
    t = FakeTelegram()
    soon = task(1, "2026-11-24", title="Renew library card")        # due tomorrow: no deadline bucket yet
    tomorrow = decision("offer", "todoist:1", "Your library card renewal is due tomorrow.")
    today = decision("offer", "todoist:1", "Your library card renewal is due today.")
    run(T0, {"todoist": [soon]}, tomorrow, t)
    rec = run(T0 + DAY, {"todoist": [soon]}, today, t)               # same record, now in "due today"
    assert rec["reason"] == "sent" and len(t.calls) == 2


def test_moved_deadline_does_not_authorize_the_old_weekday(setup):
    setup()
    t = FakeTelegram()
    assert run(T0, {"todoist": [TASK]}, OFFER, t)["reason"] == "sent"
    moved = task(1, "2026-12-01", title="Renew library card")
    rec = run(T0 + DAY, {"todoist": [moved]}, OFFER, t)
    # F12: the refused claim was the whole text: a judged silence (was: failed); nothing more is sent
    assert (rec["reason"], rec["outcome"]) == ("guard_unsupported", "dropped")
    assert len(t.calls) == 1


def test_other_topic_is_not_affected(setup):
    setup()
    t = FakeTelegram()
    run(T0, {"todoist": [TASK]}, OFFER, t)
    other = task(2, "2026-11-30", title="Return the drill")
    rec = run(T0 + DAY, {"todoist": [TASK, other]}, decision("offer", "todoist:2", "The drill is due back Monday."), t)
    assert rec["reason"] == "sent" and len(t.calls) == 2


def test_cooldown_applies_in_shadow_mode(setup):
    data = setup(mode="shadow")
    t = FakeTelegram()
    assert run(T0, {"todoist": [TASK]}, OFFER, t)["reason"] == "shadow_prepared"
    rec = run(T0 + DAY, {"todoist": [TASK]}, OFFER, t)
    assert (rec["reason"], rec["outcome"]) == ("all_held_back:cooldown", "silent") and t.calls == []
    assert len(q(data, "SELECT id FROM offers")) == 1


def test_cooldown_zero_disables(setup):
    setup(judge_cfg={"cooldown_days": 0})
    t = FakeTelegram()
    run(T0, {"todoist": [TASK]}, OFFER, t)
    assert run(T0 + DAY, {"todoist": [TASK]}, OFFER, t)["reason"] == "sent"


def test_unsent_offer_does_not_start_a_cooldown(setup):
    data = setup()
    (data.parent / ".env").unlink()                                   # send refused: nothing reached the user
    assert run(T0, {"todoist": [TASK]}, OFFER, FakeTelegram())["reason"] == "send_refused:no_credentials"
    write_env(data.parent)
    t = FakeTelegram()
    assert run(T0 + DAY, {"todoist": [TASK]}, OFFER, t)["reason"] == "sent"


# ---------- feedback mutes ----------

def test_thumbs_down_mutes_topic_for_mute_days(setup):
    data = setup()
    t = FakeTelegram()
    run(T0, {"todoist": [TASK]}, OFFER, t)
    assert react(data, last_message_id(t), "👎", T0 + timedelta(hours=1))["label"] == "not_useful"
    rec = run(T0 + 4 * DAY, {"todoist": [TASK]}, OFFER, t)            # past cooldown: still muted
    assert (rec["reason"], rec["outcome"]) == ("all_held_back:muted", "silent") and len(t.calls) == 1
    moved = task(1, "2026-12-07", title="Renew library card")       # a material change does not lift a mute
    assert run(T0 + 5 * DAY, {"todoist": [moved]}, OFFER, t)["reason"] == "all_held_back:muted"
    # Dec 8: the moved Dec 7 deadline is no longer next Monday.
    past = decision("offer", "todoist:1", "Your library card renewal is due 2026-12-07.")
    rec = run(T0 + 15 * DAY, {"todoist": [moved]}, past, t)          # mute_days (14) after the 👎
    assert rec["reason"] == "sent" and len(t.calls) == 2


def test_too_much_reply_mutes_topic_and_keeps_step_down_signal(setup):
    data = setup()
    t = FakeTelegram()
    run(T0, {"todoist": [TASK]}, OFFER, t)
    conn = store.open_store(data)
    try:
        out = feedback.record_text_feedback(conn, home_chat_id=CHAT, chat_id=CHAT, chat_type="private",
                                            from_bot=False, reply_to_message_id=str(last_message_id(t)),
                                            text="too much", now=T0 + timedelta(hours=1))
    finally:
        conn.close()
    assert out["label"] == "not_useful"
    fb = q(data, "SELECT label, reaction, source FROM feedback")
    assert fb == [{"label": "not_useful", "reaction": "too much", "source": "reply"}]   # step-down input unchanged
    assert run(T0 + 4 * DAY, {"todoist": [TASK]}, OFFER, t)["reason"] == "all_held_back:muted"
    assert len(t.calls) == 1


def test_thumbs_up_acknowledges_topic_for_ack_days(setup):
    """S14.2: 👍 suppresses the topic for ``ack_days`` (7) — longer than the plain 3-day cooldown."""
    data = setup()
    t = FakeTelegram()
    run(T0, {"todoist": [TASK]}, OFFER, t)
    react(data, last_message_id(t), "👍", T0 + timedelta(hours=1))
    assert run(T0 + DAY, {"todoist": [TASK]}, OFFER, t)["reason"] == "all_held_back:acknowledged"
    assert run(T0 + 3 * DAY + timedelta(hours=1), {"todoist": [TASK]}, OFFER, t)["reason"] == "all_held_back:acknowledged"
    today = decision("offer", "todoist:1", "Your library card renewal is due today.")
    assert run(T0 + 7 * DAY + timedelta(hours=2), {"todoist": [TASK]}, today, t)["reason"] == "sent"


# ---------- candidates: dream connect / morning queue ----------

def _connect_candidate(data, refs, item_ref="dream:00aa11bb22cc33dd", text="Library card renewal and the Saturday "
                       "trip line up."):
    conn = store.open_store(data)
    try:
        cid = conn.execute(
            "INSERT INTO candidates(item_ref, lane, source, trigger, status, not_before, expires_at, payload, "
            "created_at, kind, text, due, confidence, local_only) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,0)",
            (item_ref, "personal", "dream_connect", "dream_connect", "open", None,
             store.iso(T0 + 30 * DAY), json.dumps({"refs": refs, "fact_ids": [], "night": "2026-11-22"}),
             store.iso(T0 - timedelta(hours=10)), "connection", text, None, 0.8)).lastrowid
        conn.execute("INSERT INTO dream_queue(for_date, candidate_id, rank, score, night) VALUES (?,?,?,?,?)",
                     ("2026-11-23", cid, 1, 5.0, "2026-11-22"))
        conn.commit()
    finally:
        conn.close()
    return item_ref


def test_cooldown_applies_to_morning_queue_connect_candidate(setup):
    data = setup()
    ref = _connect_candidate(data, ["cal:9", "todoist:1"])
    t = FakeTelegram()
    doc = decision("offer", ref, "Renew the library card before the Saturday trip.")
    assert run(T0, {"todoist": [TASK]}, doc, t)["reason"] == "sent"
    rec = run(T0 + DAY, {"todoist": [TASK]}, doc, t)                   # the same candidate again
    assert (rec["reason"], rec["outcome"]) == ("all_held_back:cooldown", "silent")
    rec = run(T0 + 2 * DAY, {"todoist": [TASK]}, OFFER, t)             # the cited task directly: same topic
    assert rec["reason"] == "all_held_back:cooldown" and len(t.calls) == 1


def test_connect_candidate_with_new_cited_evidence_is_allowed(setup):
    data = setup()
    t = FakeTelegram()
    run(T0, {"todoist": [TASK]}, OFFER, t)
    ref = _connect_candidate(data, ["cal:9", "todoist:1"])            # cites something the first offer did not
    rec = run(T0 + DAY, {"todoist": [TASK]}, decision("offer", ref, "Renew the library card before the trip."), t)
    assert rec["reason"] == "sent" and len(t.calls) == 2


def test_mute_from_connect_offer_covers_its_cited_record(setup):
    data = setup()
    ref = _connect_candidate(data, ["cal:9", "todoist:1"])
    t = FakeTelegram()
    run(T0, {"todoist": [TASK]}, decision("offer", ref, "Renew the library card before the Saturday trip."), t)
    react(data, last_message_id(t), "👎", T0 + timedelta(hours=1))
    assert run(T0 + 4 * DAY, {"todoist": [TASK]}, OFFER, t)["reason"] == "all_held_back:muted"


# ---------- storage + config ----------

def test_topic_rows_are_text_free(setup):
    data = setup()
    t = FakeTelegram()
    run(T0, {"todoist": [TASK]}, OFFER, t)
    rows = q(data, "SELECT topic, state, shadow FROM offer_topics")
    assert [r["topic"] for r in rows] == ["todoist:1"] and rows[0]["shadow"] == 0
    blob = json.dumps(rows)
    assert "library" not in blob.lower() and "Renew" not in blob
    state = json.loads(rows[0]["state"])
    # R6 r4 (recorded pin edit): + "u", the taint of the prompt behind the offer (0 = no WORK content shown)
    assert set(state) == {"h", "n", "b", "e", "f", "u"} and len(state["h"]) == 16 and len(state["n"]) == 16  # S14.4 e/f
    assert state["u"] == 0
    assert "library" not in json.dumps(state["f"]).lower()                    # text fields only as an 8-hex hash


def test_judge_config_cooldown_keys_and_ranges():
    cfg = judge.parse_config({})
    assert (cfg["cooldown_days"], cfg["mute_days"]) == (3, 14)
    assert judge.parse_config({"cooldown_days": 0, "mute_days": 0})["cooldown_days"] == 0
    for bad in ({"cooldown_days": -1}, {"cooldown_days": 31}, {"cooldown_days": True}, {"cooldown_days": 1.5},
                {"mute_days": 91}, {"mute_days": "14"}):
        with pytest.raises(judge.ConfigError):
            judge.parse_config(bad)


def test_cooldown_module_ships_with_the_package():
    import importlib.util

    from conftest import REPO
    spec = importlib.util.spec_from_file_location("rubyctl_mod", REPO / "rubyctl.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert "ruby/cooldown.py" in mod.sources()

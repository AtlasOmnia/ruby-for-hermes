"""Which open items a check-in and the overnight run look at (issues #34, #35 and #36, reading side).

#34: background facts are not open items and take no place in a limited list; rows saved by older versions included.
#35: a full overnight queue leaves room for items due by today and for items added since it was made.
#36: a scanned item without a due date ends 30 days after it was said, and a check-in sees the day it was said.

Every item is invented; routers are fakes; nothing touches the network or a real data dir.
"""
from __future__ import annotations

import json
import uuid
from datetime import timedelta, timezone

import pytest

import p1_helpers as H
from conftest import et
from judge_helpers import cal, collectors, decision, make_router, ready_script
from ruby import (anticipate, asks, dream, extract, judge_tick, learned, open_items, prompt, rhythm, snapshot, store,
                  tick, wake)
from test_asks import FakeRouter, FakeRuns, env, para  # noqa: F401
from test_dream import connect_doc, posts, run as dream_run
from test_model4 import CLOUD, LOCAL, FakeLlm, _offline, run_tick, setup as hermes_setup  # noqa: F401
from test_tick_judge import setup  # noqa: F401

NOW = et(2026, 11, 24, 9, 0)               # Tuesday
TODAY = "2026-11-24"
LIMIT = judge_tick.CANDIDATE_LIMIT
NEW_PLACES = 10                            # kept for items newer than the overnight queue
_N = [0]


def add(conn, text="Book the plumber", *, kind="want", due=None, said=None, created=NOW - timedelta(days=1), payload=None,
        source="session_scan", confidence=0.7, lane="personal", profile="default"):
    """One open row as the scan stores it. ``payload``: raw text, else made from ``said`` and ``due`` (the message named
    that day)."""
    _N[0] += 1
    if payload is None and (said is not None or due):
        payload = json.dumps({"confirmed_due": due, **({"said_at": store.iso(said)} if said is not None else {})})
    return conn.execute(
        "INSERT INTO candidates(item_ref, lane, source, status, kind, text, due, created_at, payload, confidence, "
        "source_profile, session_ref, message_ref) VALUES (?,?,?,'open',?,?,?,?,?,?,?,'s1','m1')",
        (f"scan:open:{_N[0]}", lane, source, kind, text, due, store.iso(created), payload, confidence,
         profile)).lastrowid


def queue(conn, ids, for_date=TODAY):
    for rank, cid in enumerate(ids, 1):
        conn.execute("INSERT INTO dream_queue(for_date, candidate_id, rank, score, night) VALUES (?,?,?,?,?)",
                     (for_date, cid, rank, 9 - rank / 100, "2026-11-23"))


def shown(conn, now=NOW):
    return [r["candidate_id"] for r in judge_tick.candidate_records(conn, now)[0]]


def queued(conn, for_date=TODAY):
    return [r[0] for r in conn.execute("SELECT candidate_id FROM dream_queue WHERE for_date = ? ORDER BY rank",
                                       (for_date,))]


@pytest.fixture
def conn(data_dir):
    c = store.open_store(data_dir)
    yield c
    c.close()


# ---------- #34: background facts ----------

THINGS = "seat tea bus soup lamp boat drum coat book hill lake moon pear road ship tree wall yarn desk fork".split()


@pytest.mark.parametrize("kind", open_items.BACKGROUND_KINDS)
def test_background_facts_take_no_place_at_a_check_in_and_stay_in_the_profile(conn, kind):
    def scanned(i, kind_, text):
        return {"kind": kind_, "text": text, "due": None, "confirmed_due": None, "confidence": 0.8, "lane": "personal",
                "message_ref": f"m{i}", "session_ref": "s", "source_profile": "default", "local_only": False}

    extract._commit(conn, "default", [scanned(0, "want", "I still need to book the plumber")], None, NOW, "a", 30)
    facts = [f"Background note about the {a} and the {b}" for a in THINGS for b in THINGS if a < b][:60]
    for n in range(0, 60, 20):
        extract._commit(conn, "default", [scanned(n + i + 1, kind, t) for i, t in enumerate(facts[n:n + 20])], None,
                        NOW, "b", 30)
    recs, _ = judge_tick.candidate_records(conn, NOW)
    assert [r["text"] for r in recs] == ["I still need to book the plumber"]
    assert {f["fact"] for f in learned.active_facts(conn)} == set(facts)


def test_background_rows_of_an_older_queue_take_no_place(conn):
    task = add(conn)
    queue(conn, [add(conn, f"Likes window seat {i}", kind="preference") for i in range(LIMIT)])
    assert shown(conn) == [task]


def test_only_scanned_items_can_be_background(conn):
    """Another tool's item, or a kind that is missing, is not a background fact."""
    ids = [add(conn, kind="routine", source="dream_connect"), add(conn, kind=None)]
    assert set(shown(conn)) == set(ids)


def test_background_facts_take_no_place_in_the_overnight_queue(data_dir, conn):
    task = add(conn, confidence=0.1)
    for i in range(60):
        add(conn, f"Walks the dog at {i}", kind="routine", confidence=0.95)
    dream_run(data_dir)
    assert queued(conn) == [task]


def test_background_facts_displace_nothing_in_the_overnight_connections(data_dir, conn):
    task = add(conn)
    prefs = [add(conn, f"Likes window seat {i}", kind="preference") for i in range(80)]
    r, t, clock = make_router(ready_script(connect_doc()))
    dream_run(data_dir, router=r, clock=clock.monotonic, sleep=clock.sleep)
    user = json.loads([m for m in posts(t)[0][2]["messages"] if m["role"] == "user"][0]["content"])
    refs = [c["ref"] for c in user["candidates"]]
    assert refs[0] == f"C{task}" and len(refs) == dream.DEFAULTS["connect"]["max_inputs"]
    assert set(refs[1:]) <= {f"C{p}" for p in prefs}     # an earlier day's fact reaches this stage only from here


def test_background_facts_use_no_question_to_another_profile(env):
    _, conn, cfg = env
    add(conn, "Maybe wants a used hatchback", confidence=0.5, created=NOW - timedelta(hours=3))
    for i in range(25):
        add(conn, f"Seems to like seat {i}", kind="preference", confidence=0.5, created=NOW - timedelta(hours=1))
    runs = FakeRuns()
    asks.maybe_ask(conn, cfg, FakeRouter([para()]), NOW, http=runs, sleep=lambda s: None)
    assert len(runs.posts()) == 1 and "hatchback" in json.dumps(runs.posts()[0][3])


@pytest.mark.parametrize("extra,held", [({}, True), ({"kind": "preference"}, False),
                                        ({"said": NOW - timedelta(days=45)}, False)])
def test_an_item_that_is_never_offered_does_not_hold_the_last_message(setup, extra, held):
    """The day's last message is kept from another tool's item only while something else can still be offered."""
    data, at = setup(mode="pilot"), et(2026, 11, 23, 9, 0)
    (data / "intake.json").write_text(json.dumps({"schema": "ruby-intake/v1", "sources": {"sample": {
        "max_per_day": 3, "live": "any", "counts_toward_precision": True, "mute_namespace": "sample-items"}}}))
    drop, item_id = data / "intake" / "sample", str(uuid.uuid4())
    drop.mkdir(parents=True)
    (drop / f"{item_id}.json").write_text(json.dumps({
        "schema": "ruby-intake-item/v1", "id": item_id, "source": "sample", "item_ref": "task:one", "lane": "personal",
        "kind": "deadline", "text": "A synthetic task", "due": "2026-11-23", "deadline": True,
        "expires_at": "2026-11-23T15:00:00-05:00"}))
    conn = store.open_store(data)
    for i in range(3):
        store.create_offer(conn, tag=f"seed-{i}", lane="personal", item_ref=f"seed:{i}", text="Seed",
                           now=at - timedelta(hours=1), band="weekday", shadow=False)
    add(conn, "Likes window seats", **extra)
    conn.close()
    r, _, clock = make_router(ready_script(decision("offer", "ext:sample:task:one", "Check the synthetic task today.")))
    rec = tick.run(now=at, collectors=collectors({}), judge_router=r, clock=clock.monotonic)
    assert rec["decision"] == "offer" and (rec["reason"] == "leftover_cap") is held


# ---------- #35: a full overnight queue ----------

def test_an_item_due_today_added_after_a_full_queue_is_shown(data_dir, conn):
    old = [add(conn, f"Sort box {i}") for i in range(LIMIT)]
    dream_run(data_dir)
    assert sorted(queued(conn)) == old
    new = add(conn, "Pay the deposit", kind="deadline", due=TODAY, created=NOW)
    got = shown(conn)
    assert new in got and len(got) == LIMIT
    assert got[:-1] == queued(conn)[:LIMIT - 1]                    # the rest of the queue, in its own order


def test_items_added_after_a_full_queue_get_the_reserved_places(conn):
    old = [add(conn, f"Sort box {i}") for i in range(LIMIT)]
    queue(conn, old)
    new = [add(conn, f"New wish {i}") for i in range(100)]
    keep = LIMIT - NEW_PLACES
    assert shown(conn) == old[:keep] + new[::-1][:NEW_PLACES]


def test_a_few_new_items_take_only_the_places_they_need(conn):
    old = [add(conn, f"Sort box {i}") for i in range(LIMIT)]
    queue(conn, old)
    new = [add(conn, f"New wish {i}") for i in range(3)]
    assert shown(conn) == old[:LIMIT - 3] + new[::-1]


def test_older_items_the_queue_left_out_do_not_take_a_reserved_place(conn):
    left_out = [add(conn, f"Someday {i}") for i in range(20)]
    old = [add(conn, f"Sort box {i}") for i in range(LIMIT)]
    queue(conn, old)
    assert shown(conn) == old and not set(left_out) & set(shown(conn))


def test_extremes_fifty_queued_sixty_due_today_and_many_new(conn):
    old = [add(conn, f"Sort box {i}") for i in range(LIMIT)]
    queue(conn, old)
    due = [add(conn, f"Pay bill {i}", kind="deadline", due=TODAY) for i in range(60)]
    assert len(shown(conn)) == LIMIT and set(shown(conn)) <= set(due)      # nothing else is new
    new = [add(conn, f"New wish {i}") for i in range(100)]
    got = shown(conn)
    assert len(got) == LIMIT
    assert len(set(got) & set(due)) == LIMIT - NEW_PLACES
    assert set(got) - set(due) == set(new[-NEW_PLACES:])


def test_due_today_comes_before_overdue_and_the_latest_overdue_first(conn):
    late = [add(conn, f"Late {i}", kind="deadline", due=(NOW - timedelta(days=60 - i)).date().isoformat())
            for i in range(LIMIT)]
    due = [add(conn, f"Pay bill {i}", kind="deadline", due=TODAY) for i in range(10)]
    queue(conn, [add(conn, f"Sort box {i}") for i in range(LIMIT)])
    got = shown(conn)
    assert set(due) <= set(got) and len(got) == LIMIT
    assert set(got) == set(due) | set(late[10:])


@pytest.mark.parametrize("due,first", [
    ("2026-11-24", True), ("2026-11-24T18:00", True), ("2026-11-20", True), ("2026-11-25", False),
    ("2026-11-25T04:30:00+00:00", True),      # 23:30 today in New York
    ("2026-11-25T04:30:00Z", True), ("2026-11-25T05:30:00+00:00", False), ("soon", False), ("", False)])
def test_due_today_is_the_users_local_day(conn, due, first):
    old = add(conn, "The item", kind="deadline", due=due)        # older than the queue, and not in it
    queue(conn, [add(conn, f"Sort box {i}") for i in range(LIMIT)])
    assert (old in shown(conn)) is first


@pytest.mark.parametrize("payload", [None, '{"confirmed_due": null}', '{"confirmed_due": "2026-10-02"}', "{not json"])
def test_a_date_the_model_guessed_takes_no_place_before_the_queue(conn, payload):
    """A check-in sees these items without a date (``schedule_evidence.candidate_due``)."""
    for due in ("2026-10-01", TODAY):
        for i in range(LIMIT):
            cid = add(conn, f"Someday {i}", due=due, payload=payload or "{}")
            if payload is None:
                conn.execute("UPDATE candidates SET payload = NULL WHERE id = ?", (cid,))
    old = [add(conn, f"Sort box {i}") for i in range(LIMIT)]
    queue(conn, old)
    assert shown(conn) == old


def test_without_a_queue_the_newest_items_come_first(conn):
    ids = [add(conn, f"Wish {i}") for i in range(LIMIT + 20)]
    assert shown(conn) == ids[::-1][:LIMIT]


# ---------- #36: an item without a due date ends 30 days after it was said ----------

DAYS = timedelta(days=open_items.UNDATED_DAYS)


UTC_NOW = NOW.astimezone(timezone.utc)       # the clocks changed in these 30 days: count real time


@pytest.mark.parametrize("said,offered", [(UTC_NOW - DAYS + timedelta(minutes=1), True), (UTC_NOW - DAYS, False),
                                          (NOW - timedelta(days=60), False)])
def test_an_undated_item_ends_thirty_days_after_it_was_said(conn, said, offered):
    new_row = add(conn, said=said)                     # saved yesterday, said earlier
    old_row = add(conn, created=said)                  # from an older version: only the time of the scan
    assert set(shown(conn)) == ({new_row, old_row} if offered else set())


def test_a_dated_item_and_another_tools_item_do_not_end(conn):
    said = NOW - timedelta(days=60)
    ids = [add(conn, kind="deadline", due="2026-12-20", said=said), add(conn, kind="deadline", due="2026-11-01", said=said),
           add(conn, created=said, source="dream_connect")]
    assert set(shown(conn)) == set(ids)


def _guessed(said):
    return json.dumps({"said_at": store.iso(said)})


@pytest.mark.parametrize("due,said,offered", [
    ("2026-11-01", 60, False), ("2026-11-01T18:00", 60, False),
    ("2026-11-01", 10, True),                     # said less than 30 days ago
    ("2026-11-24", 60, True),                     # today
    ("2026-11-23", 60, False), ("2026-12-20", 60, True),
    ("now", 60, False), ("9999", 60, False), ("2026-99-99", 60, False)])
def test_an_item_with_a_guessed_date_ends_too_once_that_day_has_passed(conn, due, said, offered):
    said = NOW - timedelta(days=said)
    cid = add(conn, due=due, payload=_guessed(said))
    old = add(conn, due=due, payload="{not json", created=said)            # from an older version: no proof either
    sure = add(conn, due=due, said=said)                                   # the message named the day
    assert set(shown(conn)) == {sure} | ({cid, old} if offered else set())


@pytest.mark.parametrize("payload", ["{not json", "[]", "null", "7", '"text"', '{"said_at": 5}', '{"said_at": null}',
                                     '{"said_at": ""}', '{"said_at": "5"}', '{"said_at": "now"}', '{"said_at": "soon"}',
                                     '{"said_at": ["2020-01-01"]}'])
def test_an_unreadable_payload_falls_back_to_the_time_of_the_scan(conn, payload):
    fresh = add(conn, payload=payload)
    add(conn, payload=payload, created=NOW - timedelta(days=31))
    recs, _ = judge_tick.candidate_records(conn, NOW)
    assert [r["candidate_id"] for r in recs] == [fresh]
    row = conn.execute("SELECT * FROM candidates WHERE id = ?", (fresh,)).fetchone()
    assert open_items.said_at(row) == row["created_at"]
    assert '"said_on": "2026-11-23"' in prompt.render_record(recs[0], None, True)


def test_ended_items_take_no_place_in_any_list(data_dir, conn):
    """Ended rows are newer rows here, so a filter after the limit would leave nothing."""
    keep = add(conn, "Book the plumber", confidence=0.5, created=NOW - timedelta(hours=20))
    for i in range(210):
        add(conn, f"Old wish {i}", confidence=0.5, said=NOW - timedelta(days=45), created=NOW - timedelta(hours=1))
    assert shown(conn) == [keep]
    r, t, clock = make_router(ready_script(connect_doc()))
    dream_run(data_dir, router=r, clock=clock.monotonic, sleep=clock.sleep)
    assert queued(conn) == [keep]
    user = json.loads([m for m in posts(t)[0][2]["messages"] if m["role"] == "user"][0]["content"])
    assert [c["ref"] for c in user["candidates"]] == [f"C{keep}"]


def test_an_ended_item_is_not_asked_about(env):
    _, conn, cfg = env
    add(conn, "Maybe wants a used hatchback", confidence=0.5, created=NOW - timedelta(hours=3))
    for i in range(25):
        add(conn, f"Old wish {i}", confidence=0.5, said=NOW - timedelta(days=45), created=NOW - timedelta(hours=1))
    runs = FakeRuns()
    asks.maybe_ask(conn, cfg, FakeRouter([para()]), NOW, http=runs, sleep=lambda s: None)
    assert len(runs.posts()) == 1 and "hatchback" in json.dumps(runs.posts()[0][3])


def test_an_ended_item_is_no_context_for_overnight_ideas(data_dir, conn):
    H.seed(data_dir, [cal("m1", "2026-11-24T10:00:00-05:00", title="Budget review with the finance group")])
    add(conn, "Budget review handout for the finance group", said=H.DAY - timedelta(days=2))
    add(conn, "Budget review OLDWISH for the finance group", said=H.DAY - timedelta(days=45))
    pool = anticipate._pool(conn, [], H.FIRE)
    assert [p["text"] for p in pool if p["kind"] == "scan"] == ["Budget review handout for the finance group"]


# ---------- #36: the day an item was said ----------

SAID = et(2026, 11, 10, 21, 30)            # 02:30 the next day in UTC


def _say(data):
    conn = store.open_store(data)
    add(conn, "Wants the plumber booked", said=SAID, created=et(2026, 11, 12, 6, 0))
    conn.close()


def test_the_day_said_reaches_the_model_at_a_local_check_in(setup):
    data = setup()
    _say(data)
    r, t, clock = make_router(ready_script(decision("silent")))
    tick.run(now=et(2026, 11, 23, 9, 0), collectors=collectors({}), judge_router=r, clock=clock.monotonic)
    text = t.posts()[0][2]["messages"][1]["content"]
    assert "Wants the plumber booked" in text and '"said_on": "2026-11-10"' in text and "2026-11-11" not in text


@pytest.mark.parametrize("route", [CLOUD, LOCAL], ids=["remote", "reviewed-local"])
def test_the_day_said_reaches_the_model_on_a_hermes_route(hermes_setup, route):
    data = hermes_setup(route)
    _say(data)
    llm = FakeLlm(decision("silent"))
    run_tick(route, {}, llm)
    text = llm.calls[0]["messages"][1]["content"]
    assert "Wants the plumber booked" in text and '"said_on": "2026-11-10"' in text


def test_the_day_said_reaches_the_daily_messages(conn):
    add(conn, "Wants the plumber booked", said=SAID)
    recs, _ = judge_tick.candidate_records(conn, NOW)
    messages, *_ = rhythm.build_prompt(recs, NOW, slot="brief", band="weekday", facts=[],
                                       jcfg={"snapshot_chars": 48000}, lane_label="WORK")
    assert '"said_on": "2026-11-10"' in messages[1]["content"]


def test_only_scanned_items_carry_a_day_said(conn):
    add(conn, source="dream_connect")
    rec, = judge_tick.candidate_records(conn, NOW)[0]
    assert "said" not in prompt.render_record(rec, None, True)


def test_the_day_said_changes_no_hash(conn):
    """The hashes that decide what is new, cooled down or already raised are those of the version before."""
    from ruby import cooldown
    add(conn, "Wants the plumber booked", said=SAID)
    rec, = judge_tick.candidate_records(conn, NOW)[0]
    before = {"lane": "personal", "source": "session_scan", "ref": rec["ref"], "fetched_at": rec["fetched_at"],
              "candidate_id": rec["candidate_id"], "kind": "want", "text": "Wants the plumber booked", "due": None,
              "local_only": False}
    assert set(rec) - set(before) == {"said_at"}
    for digest in (wake.record_hash, cooldown.fingerprint, cooldown.stable_fingerprint,
                   lambda r: snapshot.decision_hash([r])):
        assert digest(rec) == digest(before)
    assert prompt._record_tokens([rec]) == prompt._record_tokens([before])     # nor which learned facts are shown


def test_a_second_check_in_sees_no_change(setup):
    data = setup()
    _say(data)
    r, t, clock = make_router(ready_script(decision("silent"), decision("silent")))
    out = [tick.run(now=et(2026, 11, 23, 9, m), collectors=collectors({}), judge_router=r, clock=clock.monotonic)
           for m in (0, 30)]
    assert [x["decision"] for x in out] == ["model_silent", "gated_silent"] and out[1]["reason"] == "no_change"


def test_the_overnight_queue_does_not_rank_by_a_day_the_model_guessed(conn, data_dir):
    guessed = add(conn, "Look at the shed", due=TODAY, payload="{}", confidence=0.7)
    real = add(conn, "Pay the garage", due=TODAY, confidence=0.7)
    plain = add(conn, "Call the vet", confidence=0.9)
    dream.stage_prepare(conn, "2026-11-23", dream.load_config(data_dir), NOW)
    assert queued(conn) == [real, plain, guessed]

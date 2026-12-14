"""Tick + judgment (S4, shadow): wake gate before any router traffic, §8 wait-for-busy with re-collect + re-judge
after a long wait, validator before caps, shadow offers prepared and never sent, hash advance only on success."""
from __future__ import annotations

import http.client
import json
import socket
import urllib.request
import uuid
from datetime import timedelta

import pytest

from conftest import et
from judge_helpers import (MODEL, cal, collectors, decision, make_router, ready_script, task)
from router_helpers import FakeClock, completion_doc, models_doc, slots_doc
from ruby import judge, paths, rollup, router as router_mod, store, tick

CCFG = {"schema": "ruby-collectors/v1", "timeouts_s": {"default": 2},
        **{k: {} for k in ("calendar", "travel", "todoist", "reminders", "weather", "bills", "mail")}}
T0 = et(2026, 11, 23, 9, 0)  # Monday, weekday band
TASK = task(1, "2026-11-23", title="Renew library card")
OFFER = decision("offer", "todoist:1", "Your library card renewal is due today.")


@pytest.fixture
def setup(data_dir):
    def _setup(mode="shadow", ramp="week1", judge_cfg=None):
        (data_dir / "collectors.json").write_text(json.dumps(CCFG))
        (data_dir / "router.json").write_text(json.dumps({"schema": "ruby-router/v1", "model": MODEL}))
        (data_dir / "config.json").write_text(json.dumps({"mode": "shadow", "ramp": ramp}))
        paths.set_mode(data_dir, mode, by="test", now=T0)  # S5: pilot only via rubyctl mode
        if judge_cfg is not None:
            (data_dir / "judge.json").write_text(json.dumps({"schema": "ruby-judge/v1", **judge_cfg}))
        return data_dir
    return _setup


def run(now, recs, script, clock=None, calls=None, gpu_lease=None):
    r, t, c = make_router(script, clock, gpu_lease=gpu_lease)
    rec = tick.run(now=now, collectors=collectors(recs, calls), judge_router=r, clock=c.monotonic)
    return rec, t


def db(data_dir):
    return store.open_store(data_dir)


def rows(data_dir, sql, *args):
    conn = db(data_dir)
    try:
        return [dict(r) for r in conn.execute(sql, args)]
    finally:
        conn.close()


def busy_slots(n_busy, then_free=True):
    seq = [(200, slots_doc([True]))] * n_busy
    return seq + ([(200, slots_doc([False]))] if then_free else [])


# ---------- gate ----------


def test_tick_ingests_external_candidate_before_judgment(setup):
    data = setup()
    source = "sample"
    item_id = str(uuid.uuid4())
    (data / "intake.json").write_text(json.dumps({
        "schema": "ruby-intake/v1",
        "sources": {source: {"max_per_day": 3, "live": "any", "counts_toward_precision": True,
                             "mute_namespace": "sample-items"}},
    }))
    drop = data / "intake" / source
    drop.mkdir(parents=True)
    item = {"schema": "ruby-intake-item/v1", "id": item_id, "source": source, "item_ref": "task:one",
            "lane": "personal", "kind": "deadline", "text": "A synthetic task", "due": "2026-11-23",
            "expires_at": "2026-11-23T15:00:00-05:00", "deadline": True}
    (drop / f"{item_id}.json").write_text(json.dumps(item))
    ref = "ext:sample:task:one"
    rec, transport = run(T0, {}, ready_script(decision("offer", ref, "Check the synthetic task today.",
                                                      time_critical=True)))
    assert (rec["decision"], rec["reason"], rec["outcome"]) == ("offer", "shadow_prepared", "prepared")
    candidates = rows(data, "SELECT source, item_ref, lane, intake_id, intake_deadline FROM candidates")
    assert len(candidates) == 1 and candidates[0]["source"] == "ext:sample"
    assert candidates[0]["item_ref"] == "task:one" and candidates[0]["intake_id"] == item_id
    assert candidates[0]["intake_deadline"] == 1
    offer = rows(data, "SELECT item_ref, time_critical, shadow, text FROM offers")[0]
    assert offer["item_ref"] == ref and offer["time_critical"] == 0 and offer["shadow"] == 1
    assert "A synthetic task" in transport.posts()[0][2]["messages"][1]["content"]
    assert (drop / "done" / f"{item_id}.json").is_file()


@pytest.mark.parametrize("live,deadline,reason", [
    ("deadline_only", False, "intake_deadline_required"),
    ("never", True, "intake_live_never"),
])
def test_intake_live_mode_blocks_disallowed_pilot_offer(setup, live, deadline, reason):
    data = setup(mode="pilot")
    (data / "intake.json").write_text(json.dumps({
        "schema": "ruby-intake/v1",
        "sources": {"sample": {"max_per_day": 3, "live": live, "counts_toward_precision": True,
                                 "mute_namespace": "sample-items"}},
    }))
    drop = data / "intake" / "sample"
    drop.mkdir(parents=True)
    item_id = str(uuid.uuid4())
    item = {"schema": "ruby-intake-item/v1", "id": item_id, "source": "sample", "item_ref": "task:one",
            "lane": "personal", "kind": "deadline", "text": "A synthetic task", "due": "2026-11-23",
            "expires_at": "2026-11-23T15:00:00-05:00", "deadline": deadline}
    (drop / f"{item_id}.json").write_text(json.dumps(item))
    rec, _ = run(T0, {}, ready_script(decision("offer", "ext:sample:task:one", "Check the synthetic task today.",
                                               time_critical=True)))
    assert (rec["decision"], rec["reason"], rec["outcome"]) == ("offer", reason, "dropped")
    assert rows(data, "SELECT id FROM offers WHERE item_ref='ext:sample:task:one'") == []


def test_external_item_cannot_take_last_band_send_while_other_candidate_is_open(setup):
    data = setup(mode="pilot")
    (data / "intake.json").write_text(json.dumps({
        "schema": "ruby-intake/v1",
        "sources": {"sample": {"max_per_day": 3, "live": "any", "counts_toward_precision": True,
                                 "mute_namespace": "sample-items"}},
    }))
    drop = data / "intake" / "sample"
    drop.mkdir(parents=True)
    item_id = str(uuid.uuid4())
    item = {"schema": "ruby-intake-item/v1", "id": item_id, "source": "sample", "item_ref": "task:one",
            "lane": "personal", "kind": "deadline", "text": "A synthetic task", "due": "2026-11-23",
            "expires_at": "2026-11-23T15:00:00-05:00", "deadline": True}
    (drop / f"{item_id}.json").write_text(json.dumps(item))
    conn = db(data)
    for offset in range(3):
        store.create_offer(conn, tag=f"seed-{offset}", lane="personal", item_ref=f"seed:{offset}", text="Seed",
                           now=T0 - timedelta(hours=1), band="weekday", shadow=False)
    conn.execute("INSERT INTO candidates(item_ref,lane,source,status,expires_at,payload,created_at,kind,text,due) "
                 "VALUES ('todoist:neighbor','personal','todoist','open',?,'{}',?,'task','A nearby task',?)",
                 (store.iso(T0 + timedelta(hours=2)), store.iso(T0), "2026-11-23"))
    conn.close()
    rec, _ = run(T0, {}, ready_script(decision("offer", "ext:sample:task:one", "Check the synthetic task today.")))
    assert (rec["decision"], rec["reason"], rec["outcome"]) == ("offer", "leftover_cap", "dropped")
    assert rows(data, "SELECT id FROM offers WHERE item_ref='ext:sample:task:one'") == []


def test_absent_intake_config_keeps_existing_session_only_judgment(setup):
    data = setup()
    rec, _ = run(T0, {"todoist": [TASK]}, ready_script(OFFER))
    assert rec["decision"] == "offer"
    assert rows(data, "SELECT source FROM candidates WHERE source LIKE 'ext:%'") == []
    assert not (data / "intake").exists()


def test_first_tick_judges_then_unchanged_snapshot_is_gated_without_router_traffic(setup):
    setup()
    rec, t = run(T0, {"todoist": [TASK]}, ready_script(decision("silent")))
    assert (rec["decision"], rec["gate"], rec["gate_reason"]) == ("model_silent", "wake", "first_run")
    rec, t = run(T0 + timedelta(minutes=30), {"todoist": [TASK]}, ready_script(OFFER))
    assert (rec["decision"], rec["reason"], rec["gate"]) == ("gated_silent", "no_change", "silent")
    assert t.calls == []                                   # gate runs before any wait or request


def test_bucket_crossing_wakes_the_model(setup):
    setup()
    ev = cal("A", "2026-11-23T11:00:00-05:00", title="Haircut")
    run(T0 - timedelta(minutes=30), {"calendar": [ev]}, ready_script(decision("silent")))   # 8:30, 150 min
    rec, t = run(T0, {"calendar": [ev]}, ready_script(decision("silent")))                   # 9:00, 120 min
    assert (rec["decision"], rec["gate_reason"]) == ("model_silent", "time_bucket") and len(t.posts()) == 1


# ---------- shadow mode ----------

def test_shadow_offer_is_prepared_and_never_sent(setup, monkeypatch):
    setup()

    def no_network(*a, **k):
        raise AssertionError("network used in shadow tick")
    monkeypatch.setattr(socket, "create_connection", no_network)
    monkeypatch.setattr(http.client.HTTPConnection, "connect", no_network)
    monkeypatch.setattr(urllib.request, "urlopen", no_network)
    rec, t = run(T0, {"todoist": [TASK]}, ready_script(OFFER))
    assert (rec["decision"], rec["reason"], rec["outcome"]) == ("offer", "shadow_prepared", "prepared")
    offers = rows(setup(), "SELECT * FROM offers")
    assert len(offers) == 1
    o = offers[0]
    assert (o["state"], o["shadow"], o["kind"], o["lane"], o["item_ref"]) == ("prepared", 1, "offer", "personal",
                                                                               "todoist:1")
    assert o["text"] == OFFER["text"] and o["tag"] and rec["offer_id"] == o["id"]
    assert rows(setup(), "SELECT * FROM deliveries") == []


def test_shadow_has_no_cap_or_spacing(setup):
    setup()
    for i in range(3):
        recs = {"todoist": [task(i, "2026-11-23", title=f"Chore number {i}")]}
        rec, _ = run(T0 + timedelta(minutes=30 * i), recs, ready_script(decision("offer", f"todoist:{i}", "Due today.")))
        assert rec["reason"] == "shadow_prepared"
    assert len(rows(setup(), "SELECT id FROM offers WHERE shadow = 1")) == 3


# ---------- hash advance / failures ----------

def test_hash_advances_only_after_successful_judgment(setup):
    setup()
    rec, _ = run(T0, {"todoist": [TASK]}, {"GET /models": [OSError("down")]})
    assert (rec["decision"], rec["outcome"]) == ("skipped_offline", "skipped")
    conn = db(setup())
    assert store.get_wake_state(conn) is None
    conn.close()
    rec, _ = run(T0 + timedelta(minutes=10), {"todoist": [TASK]}, ready_script(decision("silent")))  # same slot
    assert rec["decision"] == "model_silent"
    conn = db(setup())
    state = store.get_wake_state(conn)
    conn.close()
    assert state and state["hash"]
    rec, _ = run(T0 + timedelta(minutes=30), {"todoist": [TASK]}, ready_script(OFFER))
    assert rec["decision"] == "gated_silent"


def test_invalid_output_is_counted_failure_and_retries(setup):
    setup()
    rec, _ = run(T0, {"todoist": [TASK]}, ready_script(decision("offer", "todoist:404", "Due today.")))
    assert (rec["decision"], rec["reason"], rec["outcome"]) == ("failed", "invalid:unknown_item_ref", "failed")
    assert rows(setup(), "SELECT * FROM offers") == []
    conn = db(setup())
    assert store.get_wake_state(conn) is None
    doc = rollup.build(conn, T0, {"mode": "shadow", "ramp": "week1"}, hold=False)
    conn.close()
    assert doc["errors"]["invalid_model_output"] == 1 and doc["productivity"]["failed"] == 1
    rec, _ = run(T0 + timedelta(minutes=10), {"todoist": [TASK]}, ready_script(OFFER))  # same slot may retry
    assert rec["decision"] == "offer"


def test_validator_rejection_counted_by_rule(setup):
    setup()
    rec, _ = run(T0, {"todoist": [TASK]}, ready_script(decision("offer", "todoist:1", "I booked a renewal slot.")))
    assert (rec["decision"], rec["reason"], rec["validator_rule"]) == ("failed", "validator:completed_action_claim",
                                                                       "completed_action_claim")
    assert rows(setup(), "SELECT * FROM offers") == []
    conn = db(setup())
    doc = rollup.build(conn, T0, {"mode": "shadow", "ramp": "week1"}, hold=False)
    conn.close()
    assert doc["errors"]["validator_rejections"] == 1
    assert doc["errors"]["validator_rejections_by_rule"]["completed_action_claim"] == 1


def test_work_item_pointer_offer_prepared_but_leak_rejected(setup):
    setup()
    work = cal("U", "2026-11-23T09:45:00-05:00", lane="work", title="Corrective action review Lakeside")
    # R6 recorded pin edit: plain wording for a WORK-lane item is now prepared as written (was pointer_only_template;
    # work_content_overlap before 2026-12-04); a leak of another rule still fails (secret, address, claims ...)
    rec, _ = run(T0, {"calendar": [work]}, ready_script(decision("offer", "cal:U", "Lakeside review at 9:45.",
                                                                lane="work")))
    assert rec["decision"] == "offer" and rec.get("validator_rule") is None and "render_step" not in rec
    o = rows(setup(), "SELECT lane, time_critical, text FROM offers")[0]
    assert o["lane"] == "work" and o["time_critical"] == 1          # event within the hour, computed in code
    assert o["text"] == "Lakeside review at 9:45."


# ---------- wait-for-busy (spec §8) ----------

def test_waits_for_busy_router_then_judges(setup):
    setup()
    calls = []
    rec, t = run(T0, {"todoist": [TASK]}, ready_script(decision("silent"), slots=busy_slots(3)), calls=calls)
    assert rec["decision"] == "model_silent" and rec["wait_ms"] == 90_000 and rec["rejudged"] == 0
    assert sum(1 for s, _ in calls if s == "calendar") == 1


def test_long_wait_recollects_snapshot_and_judges_fresh_data(setup):
    setup()
    calls = []
    fresh = task(2, "2026-11-23", title="Return the drill")
    recs = {"todoist": lambda n: [TASK] if n == 0 else [TASK, fresh]}
    rec, t = run(T0, recs, ready_script(decision("offer", "todoist:2", "Return the drill today."),
                                        slots=busy_slots(12)), calls=calls)
    assert rec["wait_ms"] == 360_000 and rec["rejudged"] == 1
    assert sum(1 for s, _ in calls if s == "todoist") == 2
    assert calls[-1][1] == T0 + timedelta(seconds=360)          # re-collected at the real (post-wait) time
    assert (rec["decision"], rec["item_ref"]) == ("offer", "todoist:2")
    o = rows(setup(), "SELECT created_at FROM offers")[0]
    assert o["created_at"] == store.iso(T0 + timedelta(seconds=360))


def test_wait_inside_judgment_triggers_one_rejudge(setup):
    setup()
    calls = []
    slots = [(200, slots_doc([False]))] + busy_slots(12)
    script = ready_script(decision("silent"), decision("silent"), slots=slots)
    rec, t = run(T0, {"todoist": [TASK]}, script, calls=calls)
    assert rec["rejudged"] == 1 and len(t.posts()) == 2
    assert sum(1 for s, _ in calls if s == "todoist") == 2
    assert rec["decision"] == "model_silent"


def test_busy_past_deadline_is_skipped_without_consuming_slot(setup):
    setup()
    script = ready_script(OFFER, slots=busy_slots(1000, then_free=False))
    rec, t = run(T0, {"todoist": [TASK]}, script)
    assert (rec["decision"], rec["reason"]) == ("skipped_busy", "slots_busy")
    assert rec["wait_ms"] >= 1_500_000 and t.posts() == []
    assert not rows(setup(), "SELECT 1 FROM ticks WHERE slot_key = ? AND decision IN "
                             "('ran_noop','gated_silent','model_silent','offer','question')", rec["slot_key"])


def test_band_deadline_comes_from_config(setup):
    setup(judge_cfg={"deadlines_s": {"weekday": 120, "evening": 3000, "weekend": 4800}})
    rec, _ = run(T0, {"todoist": [TASK]}, ready_script(OFFER, slots=busy_slots(1000, then_free=False)))
    assert rec["decision"] == "skipped_busy" and 120_000 <= rec["wait_ms"] < 180_000


def test_gpu_lease_is_waited_on_not_skipped(setup):
    data = setup()
    lease = data / "GPU_LEASE"
    lease.write_text("bench")

    class Clock(FakeClock):
        def sleep(self, s):
            super().sleep(s)
            if len(self.sleeps) == 2:
                lease.unlink()
    clock = Clock()
    rec, _ = run(T0, {"todoist": [TASK]}, ready_script(decision("silent")), clock=clock,
                 gpu_lease=router_mod.file_gpu_lease(lease))
    assert rec["decision"] == "model_silent" and rec["wait_ms"] == 60_000


def test_lease_ttl_covers_the_wait():
    jcfg = judge.DEFAULTS
    for band in ("weekday", "evening", "weekend"):
        assert tick.lease_ttl(band, jcfg, {"total_timeout_s": 300}) >= jcfg["deadlines_s"][band] + 2 * 300


# ---------- caps after validation (pilot; still no sends in S4) ----------

def _seed_offers(data_dir, n, at):
    conn = db(data_dir)
    for i in range(n):
        store.create_offer(conn, tag=f"X{i}", lane="personal", item_ref=f"seed:{i}", text="seed", now=at,
                           band="weekday")
    conn.close()


def test_pilot_caps_apply_after_validation(setup):
    data = setup(mode="pilot")
    _seed_offers(data, 4, T0 - timedelta(hours=1))
    rec, _ = run(T0, {"todoist": [TASK]}, ready_script(decision("offer", "todoist:1", "Go to 12 Harbor View Rd.")))
    assert rec["reason"] == "validator:street_address"           # validator first, even when capped
    rec, _ = run(T0 + timedelta(minutes=5), {"todoist": [TASK]}, ready_script(OFFER))
    assert (rec["decision"], rec["reason"], rec["outcome"]) == ("offer", "cap_reached", "dropped")
    assert len(rows(data, "SELECT id FROM offers")) == 4


def test_pilot_spacing_unless_time_critical(setup):
    data = setup(mode="pilot")
    _seed_offers(data, 1, T0 - timedelta(minutes=10))
    rec, _ = run(T0, {"todoist": [TASK]}, ready_script(OFFER))
    assert rec["reason"] == "spacing"
    _seed_offers(data, 1, T0 + timedelta(minutes=20))
    ev = cal("A", "2026-11-23T10:10:00-05:00", title="Haircut")                 # 40 min away at 09:30
    rec, _ = run(T0 + timedelta(minutes=30), {"todoist": [TASK], "calendar": [ev]},
                 ready_script(decision("offer", "cal:A", "Haircut at 10:10.")))
    # S5: pilot now delivers; this setup has no credentials, so the validated offer is refused and expired, unsent.
    assert (rec["reason"], rec["outcome"]) == ("send_refused:no_credentials", "dropped")
    o = rows(data, "SELECT shadow, state, time_critical FROM offers WHERE item_ref = 'cal:A'")[0]
    assert (o["shadow"], o["state"], o["time_critical"]) == (0, "expired", 1)


def test_question_budget_one_per_day(setup):
    setup()
    q = decision("question", "todoist:1", "Want reminders for errands like this one?")
    rec, _ = run(T0, {"todoist": [TASK]}, ready_script(q))
    assert (rec["decision"], rec["reason"]) == ("question", "shadow_prepared")
    other = task(2, "2026-11-23", title="Return the drill")
    q2 = decision("question", "todoist:2", "Should I remind you about returns?")
    rec, _ = run(T0 + timedelta(minutes=30), {"todoist": [TASK, other]}, ready_script(q2))
    assert (rec["decision"], rec["reason"], rec["outcome"]) == ("question", "question_budget", "dropped")
    assert len(rows(setup(), "SELECT id FROM offers WHERE kind = 'question'")) == 1


def test_same_question_not_repeated_within_30_days(setup):
    setup()
    q = decision("question", "todoist:1", "Want reminders for errands like this one?")
    run(T0, {"todoist": [TASK]}, ready_script(q))
    rec, _ = run(T0 + timedelta(days=3), {"todoist": [dict(TASK, due="2026-11-26")]}, ready_script(q))
    assert rec["reason"] == "question_repeat"


# ---------- records + rollup ----------

def test_tick_row_records_versions_without_content(setup):
    data = setup()
    rec, _ = run(T0, {"todoist": [TASK]}, ready_script(OFFER))
    row = rows(data, "SELECT * FROM ticks ORDER BY id DESC LIMIT 1")[0]
    assert len(row["prompt_hash"]) == 64 and len(row["profile_hash"]) == 64 and len(row["request_hash"]) == 64
    assert json.loads(row["sampler"])["temperature"] == 0.2 and row["model_artifact"] == MODEL
    assert row["tokens_in"] == 120 and row["gate"] == "wake" and row["judge_outcome"] == "ok"
    blob = json.dumps(row)
    assert "library card" not in blob.lower()


def test_rollup_judgment_and_wait_metrics(setup):
    data = setup()
    run(T0, {"todoist": [TASK]}, ready_script(decision("silent"), slots=busy_slots(2)))          # model_silent
    run(T0 + timedelta(minutes=30), {"todoist": [TASK]}, ready_script(OFFER))                    # gated_silent
    q = decision("question", "todoist:2", "Want reminders for errands like this one?")
    run(T0 + timedelta(minutes=60), {"todoist": [TASK, task(2, "2026-11-23")]}, ready_script(q))   # question
    run(T0 + timedelta(minutes=90), {"todoist": [task(3, "2026-11-23")]},
        ready_script(OFFER, slots=busy_slots(1000, then_free=False)))                           # skipped_busy
    conn = db(data)
    doc = rollup.build(conn, T0 + timedelta(minutes=95), {"mode": "shadow", "ramp": "week1"}, hold=False)
    conn.close()
    p = doc["productivity"]
    assert (p["model_silent"], p["gated_silent"], p["skipped_busy"], p["questions_asked"]) == (1, 1, 1, 1)
    assert p["ticks_run"] == 4 and p["shadow_would_send"] == 1
    assert p["wait_ms_p50"] is not None and p["wait_ms_p95"] >= 1_500_000
    assert doc["tokens"]["latency_ms_p50"] is not None
    assert doc["health"]["router_availability_pct"]["n"] == 3
    assert set(doc["productivity"]["ticks_by_decision"]) >= {"gated_silent", "model_silent", "offer", "question",
                                                              "failed", "skipped_busy", "skipped_offline"}


def test_invalid_router_json_fails_closed(setup):
    data = setup()
    (data / "router.json").write_text(json.dumps({"base_url": "https://api.example.com/v1", "model": "m"}))
    rec = tick.run(now=T0, collectors=collectors({"todoist": [TASK]}))
    assert (rec["decision"], rec["reason"]) == ("held", "config_invalid")


def test_off_band_after_long_wait_drops_offer(setup):
    data = setup()
    late = et(2026, 11, 23, 18, 45)
    rec, _ = run(late, {"todoist": [TASK]}, ready_script(OFFER, slots=busy_slots(40)))   # 20 min wait -> 19:05
    assert rec["decision"] == "offer" and rec["reason"] == "band_changed" and rec["outcome"] == "dropped"
    assert rows(data, "SELECT id FROM offers") == []


def test_hold_placed_during_wait_blocks_the_offer(setup):
    data = setup()

    class Clock(FakeClock):
        def sleep(self, s):
            super().sleep(s)
            (data / "HOLD").write_text("held mid-wait")
    rec, _ = run(T0, {"todoist": [TASK]}, ready_script(OFFER, slots=busy_slots(2)), clock=Clock())
    assert (rec["decision"], rec["reason"], rec["outcome"]) == ("offer", "held", "dropped")
    assert rows(data, "SELECT id FROM offers") == []

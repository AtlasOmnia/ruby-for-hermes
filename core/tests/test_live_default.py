"""Safe by default, live on explicit opt-in: a fresh install starts in practice (shadow) mode; ``install --live`` starts
in pilot at the week-1 ramp; safety in live mode is automatic — stop conditions -> HOLD + shadow, a first-day guard
(<= 2 live texts on install day), automatic step-down to shadow when rolling precision < 50 % over >= 15 labelled
offers, and a one-time onboarding line inside the first live text (never an extra message). Every record here is
invented."""
from __future__ import annotations

import json
from datetime import timedelta

import pytest

from conftest import et
from judge_helpers import MODEL, collectors, decision, make_router, ready_script, task
from send_helpers import CHAT, Boom, FakeTelegram, write_env
from ruby import caps, feedback, paths, safety, sender, store, tick, validate
from ruby.validate import Verdict
from test_questions import ruby_profile  # noqa: F401  (fixture)

T0 = et(2026, 11, 23, 9, 0)          # Monday
OK = lambda text: Verdict(True)  # noqa: E731
CCFG = {"schema": "ruby-collectors/v1", "timeouts_s": {"default": 2},
        **{k: {} for k in ("calendar", "travel", "todoist", "reminders", "weather", "bills", "mail")}}


# ---------------------------------------------------------------- install default / opt-in / upgrade-preserve (unit)

def test_fresh_install_config_is_shadow_practice_recorded_as_install_default(data_dir):
    action, raw = paths.install_config(data_dir, now=T0)
    assert action == "written"
    assert (raw["mode"], raw["ramp"], raw["mode_set_by"], raw["mode_set_via"]) == (
        "shadow", "week1", "install-default", "rubyctl")
    assert raw["installed_on"] == "2026-11-23" and raw["mode_set_at"] == T0.isoformat(timespec="seconds")
    cfg = paths.load_config(data_dir)                         # accepted: the stamp is rubyctl's own
    assert (cfg["mode"], cfg["ramp"], cfg["installed_on"]) == ("shadow", "week1", "2026-11-23")
    hist = [json.loads(x) for x in (data_dir / "mode-history.jsonl").read_text().splitlines()]
    assert [(h["mode"], h["by"]) for h in hist] == [("shadow", "install-default")]


def test_install_live_opt_in_is_pilot_week1(data_dir):
    action, raw = paths.install_config(data_dir, live=True, now=T0)
    assert action == "written"
    assert (raw["mode"], raw["ramp"], raw["mode_set_by"]) == ("pilot", "week1", "install --live")
    cfg = paths.load_config(data_dir)
    assert (cfg["mode"], cfg["ramp"], cfg["installed_on"]) == ("pilot", "week1", "2026-11-23")
    hist = [json.loads(x) for x in (data_dir / "mode-history.jsonl").read_text().splitlines()]
    assert [(h["mode"], h["by"]) for h in hist] == [("pilot", "install --live")]


def test_install_shadow_and_live_are_exclusive(data_dir):
    with pytest.raises(ValueError):
        paths.install_config(data_dir, shadow=True, live=True, now=T0)
    assert not (data_dir / "config.json").exists()


def test_install_shadow_opt_in(data_dir):
    action, raw = paths.install_config(data_dir, shadow=True, now=T0)
    assert action == "written" and raw["mode"] == "shadow" and raw["mode_set_by"] == "install --shadow"
    assert paths.load_config(data_dir)["mode"] == "shadow"


@pytest.mark.parametrize("mode", ["shadow", "pilot"])
def test_existing_config_is_never_flipped_by_install(data_dir, mode):
    paths.set_mode(data_dir, mode, by="owner", now=T0 - timedelta(days=3))
    before = (data_dir / "config.json").read_text()
    for shadow, live in ((False, False), (True, False), (False, True)):
        action, _ = paths.install_config(data_dir, shadow=shadow, live=live, now=T0)
        assert action == "kept"
    assert (data_dir / "config.json").read_text() == before
    assert paths.load_config(data_dir)["mode"] == mode


def test_preseeded_shadow_config_opts_in_to_practice(data_dir):
    (data_dir / "config.json").write_text(json.dumps({"mode": "shadow"}))
    assert paths.install_config(data_dir, now=T0)[0] == "kept"
    assert paths.load_config(data_dir)["mode"] == "shadow"


def test_no_config_still_means_shadow_for_legacy_installs(data_dir):
    assert paths.load_config(data_dir)["mode"] == "shadow"     # an upgrade never writes config.json


def test_set_mode_keeps_installed_on_and_bad_installed_on_fails_closed(data_dir):
    paths.install_config(data_dir, now=T0)
    paths.set_mode(data_dir, "shadow", by="owner", now=T0)
    assert paths.load_config(data_dir)["installed_on"] == "2026-11-23"
    raw = json.loads((data_dir / "config.json").read_text())
    raw["installed_on"] = "yesterday"
    (data_dir / "config.json").write_text(json.dumps(raw))
    with pytest.raises(paths.ConfigError):
        paths.load_config(data_dir)


# ---------------------------------------------------------------- tick-level: first-day guard + onboarding counted

@pytest.fixture
def live(data_dir):
    (data_dir / "collectors.json").write_text(json.dumps(CCFG))
    (data_dir / "router.json").write_text(json.dumps({"schema": "ruby-router/v1", "model": MODEL}))
    paths.install_config(data_dir, live=True, now=T0 - timedelta(minutes=30))
    write_env(data_dir.parent)
    return data_dir


def run(now, recs, script, transport):
    r, _, c = make_router(script)
    return tick.run(now=now, collectors=collectors(recs), judge_router=r, clock=c.monotonic, transport=transport)


def tasks(n):
    return [task(i, "2026-11-24", title=f"Return item number {i}") for i in range(1, n + 1)]


def offer_for(i, *, when="tomorrow"):
    return decision("offer", f"todoist:{i}", f"Item number {i} is due {when}.")


def test_day_two_rejects_yesterdays_relative_deadline_before_delivery(live):
    # The same Nov 24 task backed "tomorrow" on install day, not on Nov 24.
    t = FakeTelegram()
    rec = run(et(2026, 11, 24, 9, 0), {"todoist": tasks(4)}, ready_script(offer_for(4)), t)
    # F12: the refused claim was the whole text: a judged silence (was: failed); nothing is sent
    assert (rec["reason"], rec["outcome"]) == ("guard_unsupported", "dropped")
    assert not t.calls


def test_first_day_guard_allows_two_live_texts_and_onboarding_counts(live):
    t = FakeTelegram()
    assert caps.FIRST_DAY_CAP == 2
    r1 = run(T0, {"todoist": tasks(1)}, ready_script(offer_for(1)), t)
    # F9: judge messages are at least an hour apart (was +30 / +60 minutes)
    r2 = run(T0 + timedelta(minutes=60), {"todoist": tasks(2)}, ready_script(offer_for(2)), t)
    r3 = run(T0 + timedelta(minutes=120), {"todoist": tasks(3)}, ready_script(offer_for(3)), t)
    assert [r["reason"] for r in (r1, r2, r3)] == ["sent", "sent", "first_day_cap"]
    assert len(t.calls) == 2                                  # onboarding never adds a message
    first, second = t.texts()
    assert first == "[H1] Item number 1 is due tomorrow.\n\n" + sender.ONBOARDING
    assert second == "[H2] Item number 2 is due tomorrow."
    # the day after install: the normal week-1 ramp (weekday 4) applies again
    r4 = run(et(2026, 11, 24, 9, 0), {"todoist": tasks(4)}, ready_script(offer_for(4, when="today")), t)
    assert r4["reason"] == "sent" and len(t.calls) == 3


def test_week1_cap_and_overnight_zero_still_hold_after_first_day(live):
    assert caps.cap_for(None, "pilot", "week1") == 0
    conn = store.open_store(live)
    day2 = et(2026, 11, 24, 9, 0)
    for i in range(4):
        store.create_offer(conn, tag=f"X{i}", lane="personal", item_ref=f"seed:{i}", text="seed",
                           now=day2 - timedelta(minutes=30), band="weekday")
    conn.close()
    rec = run(day2, {"todoist": tasks(1)}, ready_script(offer_for(1)), Boom())
    # F12: the refused claim was the whole text: a judged silence (was: failed); Boom proves nothing is sent
    assert (rec["reason"], rec["outcome"]) == ("guard_unsupported", "dropped")
    rec = run(day2 + timedelta(minutes=30), {"todoist": tasks(1)}, ready_script(offer_for(1, when="today")), Boom())
    assert (rec["reason"], rec["outcome"]) == ("cap_reached", "dropped")


def test_first_day_guard_only_on_install_day_and_not_in_shadow(data_dir):
    conn = store.open_store(data_dir)
    try:
        cfg = {"mode": "pilot", "ramp": "week1", "installed_on": "2026-11-23"}
        assert caps.first_day_block(cfg, T0, sent_today=1) is None
        assert caps.first_day_block(cfg, T0, sent_today=2) == "first_day_cap"
        assert caps.first_day_block(cfg, et(2026, 11, 24, 9), sent_today=2) is None
        assert caps.first_day_block({**cfg, "mode": "shadow"}, T0, sent_today=9) is None
        assert caps.first_day_block({"mode": "pilot", "ramp": "week1"}, T0, sent_today=9) is None
    finally:
        conn.close()


# ---------------------------------------------------------------- onboarding (sender level)

@pytest.fixture
def pilot(data_dir):
    paths.install_config(data_dir, live=True, now=T0 - timedelta(days=2))
    write_env(data_dir.parent)
    return data_dir


def mk_offer(conn, text="Your library card renewal is due today.", item_ref="todoist:1"):
    return store.create_offer(conn, tag=store.next_offer_tag(conn), lane="personal", item_ref=item_ref, text=text,
                              now=T0, band="weekday", expires_at=T0 + timedelta(hours=3))


def deliver(conn, data, oid, transport, **kw):
    kw.setdefault("revalidate", OK)
    kw.setdefault("work_taint", False)    # R6 r3 recorded pin edit: hand-made offers, no model call (unknown = WORK)
    return sender.deliver_offer(conn, oid, data=data, now=T0, transport=transport, **kw)


def test_onboarding_text_is_generic_and_passes_the_validator():
    v = validate.validate(sender.ONBOARDING, kind="offer", item={"lane": "personal"}, records=[])
    assert v.ok, v.rule
    for needle in ("👍", "👎", "too much"):
        assert needle in sender.ONBOARDING
    assert len(sender.ONBOARDING) <= 300


def test_onboarding_rides_in_the_first_live_text_once(pilot):
    conn = store.open_store(pilot)
    t = FakeTelegram()
    assert deliver(conn, pilot, mk_offer(conn), t) == "confirmed"
    assert deliver(conn, pilot, mk_offer(conn, "The drill return is due today.", "todoist:2"), t) == "confirmed"
    assert t.texts() == ["[H1] Your library card renewal is due today.\n\n" + sender.ONBOARDING,
                         "[H2] The drill return is due today."]
    flags = [r[0] for r in conn.execute("SELECT onboarding FROM deliveries ORDER BY id")]
    assert flags == [1, 0]


def test_onboarding_is_validator_checked_and_stays_pending_when_rejected(pilot, monkeypatch):
    conn = store.open_store(pilot)
    t = FakeTelegram()
    monkeypatch.setattr(sender, "ONBOARDING", "Meet me at 12 Harbor View Rd.")
    assert deliver(conn, pilot, mk_offer(conn), t) == "confirmed"
    assert t.texts() == ["[H1] Your library card renewal is due today."]
    monkeypatch.undo()
    assert deliver(conn, pilot, mk_offer(conn, "The drill return is due today.", "todoist:2"), t) == "confirmed"
    assert t.texts()[1].endswith("\n\n" + sender.ONBOARDING)
    assert not (pilot / "HOLD").exists()                      # a rejected onboarding line is not a stop condition


def test_existing_live_history_gets_no_onboarding(pilot):
    conn = store.open_store(pilot)
    old = mk_offer(conn, "An older offer.", "todoist:9")
    conn.execute("INSERT INTO deliveries(offer_id, transport, status, chat_id, attempted_at, message_ref) "
                 "VALUES (?, 'telegram', 'confirmed', ?, ?, '7')", (old, CHAT, store.iso(T0 - timedelta(days=5))))
    conn.commit()
    t = FakeTelegram()
    assert deliver(conn, pilot, mk_offer(conn), t) == "confirmed"
    assert t.texts() == ["[H2] Your library card renewal is due today."]


# ---------------------------------------------------------------- stop conditions -> HOLD + shadow

def assert_stopped(data, condition):
    assert (data / "HOLD").exists()
    cfg = paths.load_config(data)
    assert cfg["mode"] == "shadow" and cfg["mode_set_by"] == f"auto-stop:{condition}"
    conn = store.open_store(data)
    try:
        ev = [dict(r) for r in conn.execute("SELECT kind, condition FROM safety_events ORDER BY id")]
    finally:
        conn.close()
    assert {"kind": "stop", "condition": condition} in ev


def test_lane_violation_at_the_send_gate_holds_and_drops_to_shadow(pilot):
    conn = store.open_store(pilot)
    t = FakeTelegram()
    out = deliver(conn, pilot, mk_offer(conn), t, revalidate=lambda text: Verdict(False, "work_content_overlap"))
    assert out == "refused:validator" and t.calls == []
    assert_stopped(pilot, "lane_violation")
    assert set(safety.STOP_CONDITIONS) == {"lane_violation", "wrong_recipient", "duplicate_send", "hold_violation",
                                           "hands_violation", "relay_late"}  # S10 hands_violation; host relay


def test_overlength_is_not_a_stop_condition(pilot):
    conn = store.open_store(pilot)
    out = deliver(conn, pilot, mk_offer(conn, "x" * (sender.MAX_TEXT + 1)), Boom())
    assert out == "refused:validator" and not (pilot / "HOLD").exists()
    assert paths.load_config(pilot)["mode"] == "pilot"


def test_wrong_recipient_holds_and_drops_to_shadow(pilot):
    conn = store.open_store(pilot)
    body = json.dumps({"ok": True, "result": {"message_id": 5, "chat": {"id": 999999}}}).encode()
    t = FakeTelegram([(200, body)])
    deliver(conn, pilot, mk_offer(conn), t)
    assert len(t.calls) == 1
    assert_stopped(pilot, "wrong_recipient")


def test_duplicate_text_is_refused_before_sending(pilot):
    conn = store.open_store(pilot)
    t = FakeTelegram()
    assert deliver(conn, pilot, mk_offer(conn), t) == "confirmed"
    assert deliver(conn, pilot, mk_offer(conn), t) == "refused:duplicate"
    assert len(t.calls) == 1 and not (pilot / "HOLD").exists()   # prevented: dedupe, not an incident


def test_duplicate_that_got_out_holds_and_drops_to_shadow(pilot):
    conn = store.open_store(pilot)
    twin = mk_offer(conn)
    oid = mk_offer(conn)

    def race(url, payload):  # another writer delivered the same text while this send was in flight
        other = store.connect(paths.db_path(pilot))
        other.execute("INSERT INTO deliveries(offer_id, transport, status, chat_id, attempted_at, message_ref) "
                      "VALUES (?, 'telegram', 'confirmed', ?, ?, '55')", (twin, CHAT, store.iso(T0)))
        other.commit()
        other.close()

    t = FakeTelegram(on_call=race)
    assert deliver(conn, pilot, oid, t) == "confirmed"
    assert_stopped(pilot, "duplicate_send")


def test_hold_appearing_after_the_claim_is_a_hold_violation_and_nothing_is_sent(pilot, monkeypatch):
    conn = store.open_store(pilot)
    oid = mk_offer(conn)
    real = store.claim_send

    def claim_then_hold(*a, **k):
        did = real(*a, **k)
        (pilot / "HOLD").write_text("operator")
        return did

    monkeypatch.setattr(store, "claim_send", claim_then_hold)
    t = Boom()
    assert deliver(conn, pilot, oid, t) == "refused:held_after_claim"
    assert t.calls == [] and store.offer_state(conn, oid) == "unconfirmed"
    assert_stopped(pilot, "hold_violation")


def test_stop_is_idempotent_and_keeps_an_existing_hold(pilot):
    (pilot / "HOLD").write_text("operator note")
    conn = store.open_store(pilot)
    safety.stop(conn, pilot, "wrong_recipient", T0)
    safety.stop(conn, pilot, "wrong_recipient", T0)
    assert (pilot / "HOLD").read_text() == "operator note"
    assert paths.load_config(pilot)["mode"] == "shadow"
    with pytest.raises(ValueError):
        safety.stop(conn, pilot, "something_else", T0)


# ---------------------------------------------------------------- automatic step-down on rolling precision

def seed_labels(data, useful, not_useful, at=None, since=None):
    conn = store.open_store(data)
    try:
        at = at or T0 - timedelta(hours=1)
        n = 0
        for label, k in (("useful", useful), ("not_useful", not_useful)):
            for _ in range(k):
                n += 1
                oid = store.create_offer(conn, tag=f"S{n}", lane="personal", item_ref=f"seed:{n}", text=f"seed {n}",
                                         now=at - timedelta(minutes=n), band="weekday")
                store.set_feedback(conn, oid, label, at, reaction="x")
        conn.commit()
    finally:
        conn.close()


def test_precision_below_half_over_15_labels_steps_down_to_shadow(pilot):
    seed_labels(pilot, useful=7, not_useful=8)
    rec = tick.run(now=T0)
    cfg = paths.load_config(pilot)
    assert cfg["mode"] == "shadow" and cfg["mode_set_by"] == "auto-step-down:precision"
    assert rec["mode"] == "shadow" and not (pilot / "HOLD").exists()   # a step-down is not a stop
    conn = store.open_store(pilot)
    ev = [dict(r) for r in conn.execute("SELECT kind, condition, detail FROM safety_events")]
    conn.close()
    assert ev and ev[0]["kind"] == "step_down" and ev[0]["condition"] == "precision"
    assert json.loads(ev[0]["detail"]) == {"useful": 7, "n": 15, "precision": 46.7}


@pytest.mark.parametrize("useful,not_useful", [(6, 8), (8, 7), (12, 3)])
def test_precision_keep_or_inconclusive_stays_live(pilot, useful, not_useful):
    seed_labels(pilot, useful, not_useful)
    tick.run(now=T0)
    assert paths.load_config(pilot)["mode"] == "pilot"


def test_labels_from_before_the_current_pilot_period_do_not_count(pilot):
    seed_labels(pilot, useful=0, not_useful=20, at=T0 - timedelta(days=10))   # before install
    tick.run(now=T0)
    assert paths.load_config(pilot)["mode"] == "pilot"
    conn = store.open_store(pilot)
    v = safety.rolling_precision(conn, paths.load_config(pilot))
    conn.close()
    assert v["n"] == 0


def test_precision_verdict_values(pilot):
    conn = store.open_store(pilot)
    cfg = paths.load_config(pilot)
    assert safety.verdict(useful=7, n=15) == "step_down"
    assert safety.verdict(useful=8, n=15) == "keep"
    assert safety.verdict(useful=0, n=14) == "inconclusive"
    assert (safety.MIN_LABELS, safety.STEP_DOWN_BELOW) == (15, 50.0)
    conn.close()
    assert cfg["mode"] == "pilot"


# ---------------------------------------------------------------- "too much" reply

def test_too_much_reply_labels_the_offer_not_useful_and_counts_toward_precision(pilot):
    conn = store.open_store(pilot)
    t = FakeTelegram()
    oid = mk_offer(conn)
    deliver(conn, pilot, oid, t)
    mid = conn.execute("SELECT message_ref FROM deliveries WHERE offer_id = ?", (oid,)).fetchone()[0]
    kw = dict(home_chat_id=CHAT, chat_id=CHAT, chat_type="private", from_bot=False, now=T0)
    assert feedback.record_text_feedback(conn, reply_to_message_id="999", text="too much", **kw) is None
    assert feedback.record_text_feedback(conn, reply_to_message_id=mid, text="thanks!", **kw) is None
    assert feedback.record_text_feedback(conn, reply_to_message_id=mid, text="Too much", from_bot=True,
                                         **{k: v for k, v in kw.items() if k != "from_bot"}) is None
    assert feedback.record_text_feedback(conn, reply_to_message_id=mid, text="too much",
                                         **{**kw, "chat_id": "-100"}) is None
    got = feedback.record_text_feedback(conn, reply_to_message_id=mid, text="Too much!", **kw)
    assert got == {"target": "offer", "offer_id": oid, "label": "not_useful"}
    row = conn.execute("SELECT label, reaction, source FROM feedback WHERE offer_id = ?", (oid,)).fetchone()
    assert tuple(row) == ("not_useful", "too much", "reply")
    v = safety.rolling_precision(conn, paths.load_config(pilot))
    conn.close()
    assert (v["useful"], v["n"]) == (0, 1)


def test_rollup_reports_safety_counts(pilot):
    from ruby import rollup
    conn = store.open_store(pilot)
    safety.stop(conn, pilot, "wrong_recipient", T0)
    doc = rollup.build(conn, T0, paths.load_config(pilot), hold=True)
    conn.close()
    s = doc["safety"]
    assert s["stops_today"] == 1 and s["step_downs_today"] == 0
    assert s["last_event"]["condition"] == "wrong_recipient"
    assert s["first_day_cap"] == caps.FIRST_DAY_CAP and "rolling_precision" in s


def test_plugin_turns_a_too_much_reply_into_a_label_without_a_turn(ruby_profile, monkeypatch):
    from test_questions import event, load_plugin, rows
    from test_questions import run as qrun
    data = ruby_profile / "workspace"
    rec = qrun(T0, {"todoist": [task(1, "2026-11-23", title="Renew library card")]},
               ready_script(decision("offer", "todoist:1", "Your library card renewal is due today.")),
               transport=FakeTelegram())
    assert rec["reason"] == "sent"
    mid = rows(data, "SELECT message_ref FROM deliveries")[0]["message_ref"]
    _mod, ctx = load_plugin(monkeypatch, ruby_profile)
    cb = ctx.hooks["pre_gateway_dispatch"][0]
    assert cb(event=event(CHAT, mid, text="ok")) is None
    assert rows(data, "SELECT count(*) n FROM feedback")[0]["n"] == 0
    assert cb(event=event(CHAT, mid, text="too much")) is None             # observer: never skips / rewrites
    got = rows(data, "SELECT label, reaction, source FROM feedback")
    assert got == [{"label": "not_useful", "reaction": "too much", "source": "reply"}]

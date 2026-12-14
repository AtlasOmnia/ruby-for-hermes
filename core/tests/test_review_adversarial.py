"""Independent review: adversarial probes against the S18 Max support build.

Synthetic data only. Each test states the requirement it probes. Tests named ``test_gap_*`` encode the behaviour the
contract asks for; a failure there is a review finding, not a harness error.
"""
from __future__ import annotations

import json
import threading
from datetime import date, datetime, timedelta

import pytest

import max_world as mw
from judge_helpers import FETCHED, cal
from max_world import CHAT, USER, t
from ruby import backlog, caps, controls, followups, paths, reschedule as rs, store, support_budget as sb
from ruby.collectors import base
from ruby.hands import authority
from send_helpers import FakeTelegram

REF = "todoist:1007"
TITLE = "Book the boiler service"
SRC = {"chat_id": CHAT, "message_id": "999", "user_id": USER}


# ---------------------------------------------------------------- helpers

@pytest.fixture
def data(tmp_path, monkeypatch):
    e = mw.make_env(tmp_path / "w")
    for k in e["unset"]:
        monkeypatch.delenv(k, raising=False)
    for k, v in e["env"].items():
        monkeypatch.setenv(k, v)
    mw.setup(e["data"], commitments={})
    return e["data"]


def boost(data, set_at, expires_at, level="close"):
    """User path: preview, then commit with the previewed digest (no legacy operator switch)."""
    s = {"schema": "ruby-controls/v2", "profile": "ruby",
         "support": {"preset": level, "checks": level, "nudges": level},
         "support_boost": {"level": "max", "set_at": set_at.isoformat(), "expires_at": expires_at.isoformat()}}
    dg = controls.preview(data, s)["digest"]
    return controls.save(data, s, base_revision=controls.read_revision(data), now=set_at, digest=dg)


def snap(*, busy=(), todoist_ok=True, calendar_ok=True):
    recs = []
    if todoist_ok:
        recs.append(base.record("personal", "todoist", REF, FETCHED, title=TITLE, due="2026-11-23",
                                due_has_time=False, overdue=False, fp="ab" * 8))
    if calendar_ok:
        recs += [cal(f"b{n}", s.isoformat(), end=e.isoformat(), title="Synthetic call") for n, (s, e) in
                 enumerate(busy)]
    return {"records": recs, "coverage": [{"source": "todoist", "ok": todoist_ok},
                                          {"source": "calendar", "ok": calendar_ok}]}


def agree(data, due, now):
    conn = store.open_store(data)
    try:
        return followups.agree(conn, kind="reset", ref=REF, lane="personal", title=TITLE, due_at=due, now=now)
    finally:
        conn.close()


def step(data, now, tg, **kw):
    conn = store.open_store(data)
    try:
        return followups.step(conn, data=data, cfg=paths.load_config(data), snap=snap(**kw), now=now, transport=tg,
                              label="WORK")
    finally:
        conn.close()


def row(data, fid):
    return mw._q(data, "SELECT * FROM followups WHERE id = ?", fid)[0]


def set_dayplan_quiet(data, start, end):
    raw = paths._read_config(data)
    raw.setdefault("dayplan", {}).setdefault("caps", {}).update(quiet_start=start, quiet_end=end)
    paths._write_config(data, raw)


# ---------------------------------------------------------------- FR08 quiet hours (no quiet-hour override)

def test_gap_support_checkin_respects_owner_widened_day_driver_quiet_hours(data):
    """FR08: 'no ... quiet-hour override'. The owner widened Day Driver quiet hours to 20:00-08:00 (allowed config);
    a boosted check-in due 21:00 must not go out at 21:00."""
    set_dayplan_quiet(data, "20:00", "08:00")
    from ruby.dayplan import driver
    assert driver.load_config(data)["caps"]["quiet_start"] == "20:00"
    assert boost(data, t(14, 0), t(22, 0))["revision"] >= 1
    fid = agree(data, t(21, 0), now=t(14, 5))
    tg = FakeTelegram()
    step(data, t(21, 0), tg)
    assert tg.calls == [], f"check-in sent inside the owner's configured quiet window: {tg.texts()}"


def test_support_kinds_refused_in_fixed_support_quiet_even_under_boost(data):
    boost(data, t(14, 0), t(22, 0))
    conn = store.open_store(data)
    try:
        assert caps.global_claim(conn, t(22, 45), surface="support", kind="checkin", channel="telegram") == "quiet"
        assert caps.global_claim(conn, t(7, 59, day=24), surface="support", kind="reset",
                                 channel="telegram") in ("quiet", "controls_off_hours")   # v4 send floor first
    finally:
        conn.close()


@pytest.mark.parametrize("s,e", [((21, 0), (22, 1)), ((20, 0), (23, 0)), ((23, 0), (23, 30)),
                                 ((9, 0), (17, 1)), ((12, 0), (12, 14))])
def test_boost_window_cannot_reach_quiet_hours_or_exceed_bounds(s, e):
    with pytest.raises(sb.BudgetError):
        sb.validate({"level": "max", "set_at": t(*s).isoformat(), "expires_at": t(*e).isoformat()})


def test_boost_cannot_span_midnight():
    with pytest.raises(sb.BudgetError):
        sb.validate({"level": "max", "set_at": t(23, 50).isoformat(),
                     "expires_at": t(0, 10, day=24).isoformat()})


# ---------------------------------------------------------------- FR08 explicit preview/commit, finite caps

def test_boost_needs_the_previewed_digest_and_cannot_be_tampered(data):
    s = {"schema": "ruby-controls/v2", "profile": "ruby",
         "support": {"preset": "close", "checks": "close", "nudges": "close"},
         "support_boost": {"level": "max", "set_at": t(10).isoformat(), "expires_at": t(12).isoformat()}}
    with pytest.raises(controls.ControlsError) as ei:
        controls.save(data, s, base_revision=0, now=t(10), digest=None)
    assert ei.value.args[0] == "digest_required"
    dg = controls.preview(data, s)["digest"]
    longer = json.loads(json.dumps(s))
    longer["support_boost"]["expires_at"] = t(18).isoformat()
    with pytest.raises(controls.ControlsError) as ei:
        controls.save(data, longer, base_revision=0, now=t(10), digest=dg)
    assert ei.value.args[0] == "digest_mismatch"
    # level other than max / extra key
    for bad in ({"level": "ultra", "set_at": t(10).isoformat(), "expires_at": t(12).isoformat()},
                {"level": "max", "set_at": t(10).isoformat(), "expires_at": t(12).isoformat(), "x": 1}):
        b = dict(s, support_boost=bad)
        with pytest.raises(controls.ControlsError):
            controls.preview(data, b)


def test_boost_set_in_the_future_or_backdated_beyond_8h_is_refused(data):
    s = {"schema": "ruby-controls/v2", "profile": "ruby",
         "support": {"preset": "close", "checks": "close", "nudges": "close"},
         "support_boost": {"level": "max", "set_at": t(14).isoformat(), "expires_at": t(16).isoformat()}}
    dg = controls.preview(data, s)["digest"]
    with pytest.raises(controls.ControlsError):
        controls.save(data, s, base_revision=0, now=t(10), digest=dg)          # set 4 h in the future


def test_boosted_caps_are_finite_and_restore_on_expiry(data):
    boost(data, t(9, 0), t(17, 0))
    conn = store.open_store(data)
    try:
        got = []
        at = t(9, 0)
        for n in range(30):
            at = at + timedelta(minutes=21)
            got.append(caps.global_claim(conn, at, surface="interrupt", kind="offer"))
        allowed = sum(1 for g in got if g is None)
        assert allowed == 16, got
        assert caps.global_used(conn, t(16, 59))["day_cap"] == 16
        assert caps.global_used(conn, t(17, 0))["day_cap"] == 12     # restored by the clock
        assert caps.global_claim(conn, t(17, 30), surface="interrupt", kind="offer") == "global_day_cap"
    finally:
        conn.close()


def test_checkin_sublimit_and_per_hour_cap_hold_under_boost(data):
    boost(data, t(9, 0), t(17, 0))
    conn = store.open_store(data)
    try:
        res = [caps.global_claim(conn, t(10, 0) + timedelta(minutes=16 * n), surface="support", kind="checkin",
                                 channel="telegram") for n in range(6)]
        assert res[:4] == [None] * 4 and res[4] == "global_hour_cap" or res[4] == "checkin_day_cap", res
        assert caps.global_claim(conn, t(15, 0), surface="support", kind="checkin",
                                 channel="telegram") == "checkin_day_cap"
        assert caps.global_claim(conn, t(15, 0), surface="support", kind="checkin", channel="sms") == "unknown_channel"
    finally:
        conn.close()


def test_concurrent_support_claims_on_separate_connections_never_exceed_the_hour_cap(data):
    boost(data, t(9, 0), t(17, 0))
    out = []

    def go(n):
        c = store.open_store(data)
        try:
            out.append(caps.global_claim(c, t(11, 0), surface="support", kind="checkin", channel="imessage"
                                         if n % 2 else "telegram"))
        finally:
            c.close()
    th = [threading.Thread(target=go, args=(n,)) for n in range(10)]
    [x.start() for x in th]
    [x.join() for x in th]
    assert len(out) == 10 and sum(1 for o in out if o is None) == 4, out


# ---------------------------------------------------------------- HOLD / STOP precedence

def test_any_hold_blocks_support_claims_and_boost_caps(data):
    boost(data, t(9, 0), t(17, 0))
    paths.hold_path(data).write_text("hold")
    conn = store.open_store(data)
    try:
        assert caps.global_claim(conn, t(10), surface="support", kind="checkin", channel="telegram") == "held"
        assert caps.global_used(conn, t(10))["day_cap"] == 12          # boost suspended, not raised
    finally:
        conn.close()
    fid = agree(data, t(10, 0), now=t(9, 5))
    tg = FakeTelegram()
    step(data, t(10, 0), tg)
    assert tg.calls == []


def test_stop_after_boost_voids_it_and_cancels_waiting_followups(data):
    from ruby import phone
    boost(data, t(9, 0), t(17, 0))
    fid = agree(data, t(11, 0), now=t(9, 5))
    phone.write_stop(data, command="stop", now=t(10, 0), source=SRC)
    assert phone.last_stop(data) is not None
    assert controls.effective(data, t(10, 30)).boost_state == "stopped"
    tg = FakeTelegram()
    step(data, t(11, 0), tg)
    assert tg.calls == [] and row(data, fid)["state"] in ("stopped",)


# ---------------------------------------------------------------- FR09 truthful next check-in

def test_gap_status_never_schedules_a_checkin_after_max_support_ends(data):
    """FR09: 'actual next check-in'. A promise due after the boost expiry will not be sent by Max (parked at expiry),
    so status during the boost must not show it as scheduled at that time."""
    boost(data, t(11, 30), t(15, 0))
    agree(data, t(17, 0), now=t(11, 35))          # e.g. a commitment seeded while Max is on ("by 5pm")
    conn = store.open_store(data)
    try:
        view = followups.status_view(conn, data, t(12, 0))
    finally:
        conn.close()
    nc = view["next_checkin"]
    assert not (nc["state"] == "scheduled" and nc["at"] >= t(15, 0).isoformat()), nc
    tg = FakeTelegram()
    # and indeed it is not sent at 17:00 (Max is off then)
    assert followups.active(data, t(17, 0)) is False


def test_gap_reset_expired_reply_does_not_promise_a_fresh_offer_it_cannot_make(data):
    """FR05: no invented capability. CONFIRM['expired'] says 'I'll offer fresh ones if today still looks full' but an
    expired reset row blocks every further reset that day."""
    conn = store.open_store(data)
    try:
        conn.execute("INSERT INTO support_resets(local_date, created_at, state, expires_at, options, assessment) "
                     "VALUES (?,?,?,?,?,?)", ("2026-11-23", store.iso(t(10)), "expired", store.iso(t(12)), "[]",
                                              "{}"))
        out = backlog.maybe_reset(conn, data=data, cfg=paths.load_config(data), dcfg={}, snap={}, now=t(13),
                                  transport=FakeTelegram(), label="WORK")
    finally:
        conn.close()
    promises_fresh = "offer fresh ones" in backlog.CONFIRM["expired"]
    assert not (promises_fresh and out["reason"] == "already_today"), (backlog.CONFIRM["expired"], out)


# ---------------------------------------------------------------- FR07 reply ownership / ambiguity

def _sent_followup(data, tg):
    boost(data, t(9, 0), t(17, 0))
    fid = agree(data, t(11, 0), now=t(9, 5))
    step(data, t(11, 0), tg)
    r = row(data, fid)
    assert r["state"] == "sent", r
    return fid, r


def test_followup_reply_from_other_chat_or_unauthenticated_changes_nothing(data):
    tg = FakeTelegram()
    fid, r = _sent_followup(data, tg)
    conn = store.open_store(data)
    try:
        assert followups.on_reply(conn, chat_id="-100999", message_id=r["message_id"], text="done", now=t(11, 10),
                                  source=SRC) is None
        out = followups.on_reply(conn, chat_id=CHAT, message_id=r["message_id"], text="done", now=t(11, 10),
                                 source=None)
        assert out["reason"] == "not_authorized"
        assert followups.on_reply(conn, chat_id=CHAT, message_id="123456", text="done", now=t(11, 10),
                                  source=SRC) is None
    finally:
        conn.close()
    assert row(data, fid)["state"] == "sent"


@pytest.mark.parametrize("text,not_kind", [("not done", "done"), ("not done yet", "done"), ("done by 7pm", "done"),
                                           ("no", "done"), ("I'm not stuck", "blocked"),
                                           ("can't wait to finish it", "blocked")])
def test_gap_reply_vocabulary_ambiguity(text, not_kind):
    """FR07: no inference beyond what the user said. Negated or time-bearing replies must not close as done /
    blocked."""
    kind, _ = followups.classify(text, t(11, 10))
    assert kind != not_kind, (text, kind)


def test_unconfirmed_checkin_is_never_resent_or_reminded(data):
    class Unsure(FakeTelegram):
        def __call__(self, url, payload, timeout):
            self.calls.append((url, payload))
            raise TimeoutError("synthetic timeout after write")
    boost(data, t(9, 0), t(17, 0))
    fid = agree(data, t(11, 0), now=t(9, 5))
    tg = Unsure()
    step(data, t(11, 0), tg)
    n = len(tg.calls)
    for m in (30, 60, 90, 120, 150):
        step(data, t(11, 0) + timedelta(minutes=m), tg)
    assert len(tg.calls) == n and row(data, fid)["state"] == "unconfirmed"


# ---------------------------------------------------------------- FR06 deadlines / exact grants

NOW = t(10, 40)


def _rec(tid="1007", *, due="2026-11-23", deadline=None, state=None, has_time=False, recurring=False, drop=()):
    r = base.record("personal", "todoist", f"todoist:{tid}", FETCHED, title=f"Synthetic task {tid}", due=due,
                    due_has_time=has_time, overdue=due < "2026-11-23", evidence_sources=["todoist"],
                    fp=(tid * 4)[:16], recurring=recurring, deadline=deadline,
                    deadline_state=state or ("date" if deadline else "none"))
    for k in drop:
        r.pop(k, None)
    return r


@pytest.mark.parametrize("deadline,target,ok", [("2026-11-24", date(2026, 11, 24), True),
                                                ("2026-11-24", date(2026, 11, 25), False),
                                                ("2026-11-23", date(2026, 11, 24), False)])
def test_redate_never_crosses_a_deadline(deadline, target, ok):
    o = rs.propose_todoist_date(_rec(deadline=deadline), target, now=NOW)
    assert isinstance(o, rs.Option) is ok, o


def test_redate_refuses_unknown_deadline_timed_recurring_and_past(data):
    assert getattr(rs.propose_todoist_date(_rec(state="unknown"), date(2026, 11, 24), now=NOW), "code",
                   None) == "deadline_unknown"
    assert getattr(rs.propose_todoist_date(_rec(drop=("deadline", "deadline_state")), date(2026, 11, 24), now=NOW),
                   "code", None) in ("deadline_unknown", "precondition_missing")
    assert "unsupported" in getattr(rs.propose_todoist_date(_rec(has_time=True), date(2026, 11, 24), now=NOW),
                                    "code", "")
    assert "unsupported" in getattr(rs.propose_todoist_date(_rec(recurring=True), date(2026, 11, 24), now=NOW),
                                    "code", "")
    assert getattr(rs.propose_todoist_date(_rec(), date(2026, 11, 22), now=NOW), "code", None) == "past_date"


def test_option_tamper_and_replay_are_refused(tmp_path):
    o = rs.propose_todoist_date(_rec(), date(2026, 11, 24), now=NOW)
    doc = o.to_json()
    bad = json.loads(json.dumps(doc))
    bad["params"]["tasks"][0]["due_date"] = "2026-11-30"
    with pytest.raises(rs.ProposalError):
        rs.load_option(bad)
    bad = json.loads(json.dumps(doc))
    bad["taint"] = "none" if doc.get("taint") != "none" else "external"
    with pytest.raises(rs.ProposalError):
        rs.load_option(bad)
    good = rs.load_option(doc)
    assert rs.check_current(good, now=NOW, current=_rec(), source_ok=True, used=set()) == "ok"
    assert rs.check_current(good, now=NOW, current=_rec(), source_ok=True, used={good.option_id}) != "ok"
    assert rs.check_current(good, now=NOW + timedelta(hours=3), current=_rec(), source_ok=True, used=set()) != "ok"
    assert rs.check_current(good, now=NOW, current=_rec(deadline="2026-11-23"), source_ok=True, used=set()) != "ok"
    assert rs.check_current(good, now=NOW, current=_rec(), source_ok=False, used=set()) != "ok"
    # the executor grant binds the exact params
    req = rs.to_request(good, now=NOW)
    (tmp_path / "grants" / "used").mkdir(parents=True)
    src = {"chat_id": "424242", "message_id": "951", "user_id": "424242"}
    cfg = {"chat_id": "424242", "user_ids": ["424242"]}
    authority.write_grant(tmp_path, authority.build_grant(request_id=req["request_id"], action_type=req["action_type"],
                                                          params=req["params"], source=src, now=NOW))
    other = json.loads(json.dumps(req))
    other["params"]["tasks"][0]["due_date"] = "2026-11-25"
    assert authority.authorize(tmp_path, other, NOW, source_cfg=cfg, stop=None) == (False, "grant:mismatch")
    assert authority.authorize(tmp_path, req, NOW + timedelta(hours=3), source_cfg=cfg, stop=None)[1] == "grant:expired"
    assert authority.authorize(tmp_path, req, NOW, source_cfg={"chat_id": "1", "user_ids": ["1"]},
                               stop=None)[1] == "grant:source"
    assert authority.authorize(tmp_path, req, NOW, source_cfg=cfg, stop=None) == (True, "ok")
    assert authority.authorize(tmp_path, req, NOW, source_cfg=cfg, stop=None)[0] is False


# ---------------------------------------------------------------- default preservation

def test_without_boost_nothing_new_is_active_and_caps_are_installed(data):
    assert followups.active(data, t(11)) is False
    conn = store.open_store(data)
    try:
        assert caps.global_used(conn, t(11))["day_cap"] == 12
        assert followups.status_view(conn, data, t(11)) == {}
    finally:
        conn.close()
    st = controls.status(data, t(11))
    assert st["next_checkin_state"] == "unknown" and st["support_budget"]["state"] == "none"
    assert controls.describe() == controls.describe(None) and controls.describe()["schema"] == "ruby-controls/v1"

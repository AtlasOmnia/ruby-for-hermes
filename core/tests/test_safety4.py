"""safety4: audit3 F1 / F2 / F3 regressions (synthetic, offline; disposable tmp workspaces, fake Telegram / router).

F1  Every authenticated reply path (text replies, Telegram reactions, iMessage tapbacks) runs on the user's Controls
    zone, so same-day / local-midnight approval checks read the user's local date, never New York's.
F2  A stored ``ruby-controls/v4`` file that no longer validates (malformed, or its zone missing from this host's tz
    database) fails closed: tick gate, send floor, dream, digest, every grant and every approval reply are refused
    instead of silently running on the legacy New York clock. Absent / v1-v3 settings, a repairing save and explicit
    quiet hours keep their behaviour.
F3  `rubyctl` never repins jobs to New York for an unknown zone, and `verify` fails (not a NOTE) with the exact
    reschedule step when the jobs are on another zone than the settings (the subprocess cases are in
    tests/test_w2_surfaces.py; here the in-process ``job_timezone`` contract and the invalid-v4 CLI refusals).
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from ruby import controls, digest, feedback, hours as H, ideas, issuer, schedule, store
from send_helpers import CHAT, FakeTelegram
from test_dayplan_live import queues  # noqa: F401  (fixture)

UTC = timezone.utc
TOKYO = ZoneInfo("Asia/Tokyo")
NY = ZoneInfo("America/New_York")


def tk(y, m, d, hh=0, mm=0):
    return datetime(y, m, d, hh, mm, tzinfo=TOKYO)


def v4_doc(data: Path, tz: str, s="08:00", e="22:00", quiet=()):
    return {"schema": "ruby-controls/v4", "profile": controls.profile_of(data),
            "intensity": {"default": "close", "schedule": [], "custom": None}, "override": None,
            "hours": {"timezone": tz, "days": {d: {"start": s, "end": e} for d in H.DAYS}, "evening_from": "19:00",
                      "quiet_extra": list(quiet), "busy_suppression": False}, "follow_through": {}}


def save(data: Path, doc, at=datetime(2026, 11, 1, tzinfo=UTC)):
    dg = controls.preview(data, doc, now=at)["digest"]
    return controls.save(data, doc, base_revision=controls.read_revision(data), now=at, digest=dg)


def settings_path(data: Path) -> Path:
    return data / controls.DIRNAME / controls.SETTINGS


def break_settings(data: Path, monkeypatch, how: str) -> None:
    if how == "tzdb_lacks_zone":     # the same file on a host whose tz database does not list the zone
        monkeypatch.setattr(H, "_iana", lambda: frozenset({"America/New_York", "UTC"}))
    elif how == "corrupt_file":      # a hand-edited file: one unknown key
        doc = json.loads(settings_path(data).read_text())
        doc["hours"]["unexpected"] = True
        settings_path(data).write_text(json.dumps(doc))
    else:                            # a partly written file: not even JSON (schema unknown)
        settings_path(data).write_text('{"schema": "ruby-controls/v4", "hou')


@pytest.fixture(autouse=True)
def _no_leak():
    yield
    assert schedule.get_shape() is None, "a zone scope leaked out of the test"


NIGHT = tk(2026, 12, 8, 3, 0)          # Tue 03:00 JST = Mon 13:00 EST: Tokyo night, New York midday
DAY = tk(2026, 12, 8, 10, 0)           # Tue 10:00 JST = Mon 20:00 EST


# ============================================================ F1: reply paths on the user's zone

def _tokyo_plan(data_dir):
    from test_dayplan_live import live, plan_doc, world
    from dayplan_helpers import Routed, run, q
    live(data_dir)
    save(data_dir, v4_doc(data_dir, "Asia/Tokyo", "07:00", "23:00"))
    run(tk(2026, 11, 23, 8, 0), world(), Routed(plans=[plan_doc()]), FakeTelegram())
    plans = q(data_dir, "SELECT local_date FROM day_plans")
    assert plans and plans[0]["local_date"] == "2026-11-23", plans


def _go(data_dir, now, text="go"):
    from test_dayplan_live import plan_msg
    from test_s17_consent import go
    return go(data_dir, plan_msg(data_dir), now, text=text)


def test_f1_go_on_the_same_local_day_is_accepted(data_dir, queues):
    """Tokyo Mon 09:00 (= NY Sun 19:00): today's plan, approved on its own local day."""
    _tokyo_plan(data_dir)
    out = _go(data_dir, tk(2026, 11, 23, 9, 0))
    assert out.get("accepted") is True and out.get("blocks", 0) > 0, out


def test_f1_go_after_local_midnight_is_expired_and_writes_no_grant(data_dir, queues):
    """Tokyo Tue 01:00 (= NY Mon 11:00): yesterday's local plan is never approvable (#1.2)."""
    from test_s17_consent import grants
    calq, _ = queues
    _tokyo_plan(data_dir)
    out = _go(data_dir, tk(2026, 11, 24, 1, 0))
    assert out.get("accepted") is False and out.get("reason") == "expired", out
    assert not (calq / "grants").exists() or grants(calq) == []


def _react(data_dir, now, emojis):
    from test_dayplan_live import plan_msg, react
    return react(data_dir, plan_msg(data_dir), now, emojis=emojis)


def test_f1_reaction_on_the_plan_uses_the_local_date(data_dir, queues):
    from dayplan_helpers import q
    _tokyo_plan(data_dir)
    late = _react(data_dir, tk(2026, 11, 24, 1, 0), ("👎",))      # after the user's midnight: expired, no decline
    assert late.get("expired") is True and "declined" not in late, late
    out = _react(data_dir, tk(2026, 11, 23, 9, 0), ("👎",))       # same local day (NY: the day before)
    assert out.get("declined") is True, out
    assert q(data_dir, "SELECT declined_at FROM day_plans")[0]["declined_at"] is not None


def _seed_reset(data_dir, *, local_date="2026-11-23", msg="777"):
    conn = store.open_store(data_dir)
    try:
        conn.execute("INSERT INTO support_resets(local_date, created_at, state, assessment, options, chat_id, "
                     "message_id, sent_at, expires_at) VALUES (?,?,?,?,?,?,?,?,?)",
                     (local_date, store.iso(tk(2026, 11, 23, 8, 0)), "sent", "{}", "[]", CHAT, msg,
                      store.iso(tk(2026, 11, 23, 8, 0)), store.iso(tk(2026, 11, 24, 12, 0))))
        conn.commit()
    finally:
        conn.close()


def _reset_reply(data_dir, now, text="1", msg="777"):
    from test_dayplan_live import reply
    return reply(data_dir, msg, text, now)


def test_f1_backlog_reset_choice_expires_at_the_users_midnight(data_dir):
    save(data_dir, v4_doc(data_dir, "Asia/Tokyo", "07:00", "23:00"))
    _seed_reset(data_dir)
    out = _reset_reply(data_dir, tk(2026, 11, 24, 1, 0))           # Tue 01:00 JST = Mon 11:00 EST
    assert out["target"] == "reset" and out.get("reason") == "expired", out


def test_f1_backlog_reset_choice_is_not_expired_on_the_same_local_day(data_dir):
    save(data_dir, v4_doc(data_dir, "Asia/Tokyo", "07:00", "23:00"))
    _seed_reset(data_dir)
    out = _reset_reply(data_dir, tk(2026, 11, 23, 9, 0))           # Mon 09:00 JST = Sun 19:00 EST
    assert out["target"] == "reset" and out.get("reason") != "expired", out


@pytest.mark.parametrize("entry", ["text", "reaction", "tapback"])
def test_f1_every_reply_entry_runs_inside_the_users_zone(data_dir, monkeypatch, entry):
    """emoji / tapback / text: the body sees the user's zone; the scope is restored afterwards (autouse check)."""
    save(data_dir, v4_doc(data_dir, "Asia/Tokyo"))
    seen = []
    inner = {"text": "_record_text_feedback", "reaction": "_record_reaction", "tapback": "_record_tapback"}[entry]
    monkeypatch.setattr(feedback, inner, lambda conn, **kw: seen.append(schedule.current_zone().key) or {"ok": 1})
    conn = store.open_store(data_dir)
    try:
        now = tk(2026, 11, 23, 9, 0)
        if entry == "text":
            feedback.record_text_feedback(conn, home_chat_id=CHAT, chat_id=CHAT, chat_type="private", from_bot=False,
                                          reply_to_message_id="1", text="go", now=now, sender_id=CHAT,
                                          allowed_users={CHAT}, message_id="2")
        elif entry == "reaction":
            feedback.record_reaction(conn, chat_id=CHAT, message_id="1", emojis=["👍"], now=now)
        else:
            feedback.record_tapback(conn, chat_id=CHAT, message_id="g1", reaction_type="like", is_add=True, now=now)
    finally:
        conn.close()
    assert seen == ["Asia/Tokyo"]


# ============================================================ F2: invalid v4 settings fail closed

HOWS = ["tzdb_lacks_zone", "corrupt_file", "truncated_after_v4_ack"]


def _invalid_tokyo(data_dir, monkeypatch, how):
    save(data_dir, v4_doc(data_dir, "Asia/Tokyo"))
    if how == "truncated_after_v4_ack":
        eff = controls.effective(data_dir, DAY)
        controls.acknowledge(data_dir, eff, now=DAY, tick_id="t-ack")      # what the last valid tick wrote
    break_settings(data_dir, monkeypatch, how)
    eff = controls.effective(data_dir, NIGHT)
    assert eff.source_state == "invalid" and eff.fail_closed is True, (eff.source_state, eff.code)
    return eff


@pytest.mark.parametrize("how", HOWS)
def test_f2_gates_stay_closed_day_and_night(data_dir, monkeypatch, how):
    _invalid_tokyo(data_dir, monkeypatch, how)
    for at in (NIGHT, DAY, datetime(2026, 12, 8, 12, 0, tzinfo=NY)):  # incl. New York's own midday
        eff = controls.effective(data_dir, at)
        assert controls.tick_gate(data_dir, at) is False
        assert controls.floor_open(eff, at) is False and eff.hours_open is False
        assert controls.dream_gate(data_dir, at) == "settings_invalid"
    conn = store.open_store(data_dir)
    try:
        assert controls.send_block(conn, DAY, surface="tick", kind="offer") == "controls_off_hours"
        assert controls.send_block(conn, DAY, surface="tick", kind="confirm") is None   # confirmations unchanged
        assert digest.due(conn, tk(2026, 12, 8, 21, 0), dict(digest.DEFAULTS)) is False
        assert digest.due(conn, datetime(2026, 12, 8, 21, 0, tzinfo=NY), dict(digest.DEFAULTS)) is False
    finally:
        conn.close()


@pytest.mark.parametrize("how", HOWS)
def test_f2_no_grant_of_any_kind(data_dir, monkeypatch, how):
    _invalid_tokyo(data_dir, monkeypatch, how)
    root = data_dir.parent / "q"
    (root / "grants").mkdir(parents=True)
    src = {"chat_id": "1001", "message_id": "9", "user_id": "2002"}
    conn = store.open_store(data_dir)
    try:
        for plan in (True, False):
            doc = {"request_id": f"rq-s4-{plan}", "action_type": "calendar.block.create", "params": {"blocks": [1]}}
            with pytest.raises(issuer.IssueError, match="settings_invalid"):
                issuer.issue(conn, root, doc, source=src, now=tk(2026, 12, 8, 23, 30), queue="calendar", plan=plan)
        with pytest.raises(issuer.IssueError, match="settings_invalid"):
            issuer.prepare(conn, {"request_id": "rq-s4-p", "action_type": "calendar.block.create",
                                  "params": {"blocks": [1]}}, source=src, now=DAY, queue="calendar")
        assert conn.execute("SELECT count(*) FROM grants_issued").fetchone()[0] == 0
    finally:
        conn.close()
    assert list((root / "grants").iterdir()) == []
    with pytest.raises(ideas.IdeasError):
        ideas.tz_name(data_dir, DAY)                        # mission days / offer deadlines: refused, never NY


def test_f2_approval_replies_are_refused_but_undo_is_not(data_dir, queues, monkeypatch):
    from test_s17_consent import grants
    calq, _ = queues
    _tokyo_plan(data_dir)
    break_settings(data_dir, monkeypatch, "corrupt_file")
    out = _go(data_dir, tk(2026, 11, 23, 9, 0))
    assert out == {"target": "settings", "accepted": False, "reason": "settings_invalid"}, out
    assert not (calq / "grants").exists() or grants(calq) == []
    assert _go(data_dir, tk(2026, 11, 23, 9, 0), text="undo") is None          # undo path still reached (unbound)
    from dayplan_helpers import q
    assert q(data_dir, "SELECT accepted_at FROM day_plans")[0]["accepted_at"] is None


def test_f2_digest_run_posts_nothing(data_dir, monkeypatch):
    _invalid_tokyo(data_dir, monkeypatch, "corrupt_file")
    conn = store.open_store(data_dir)
    try:
        out = digest.run(conn, data_dir, tk(2026, 12, 8, 21, 0), trigger="scheduled", transport=FakeTelegram())
    finally:
        conn.close()
    assert out["outcome"] == "settings_invalid" and out["posted"] == 0


# ---- what stays as it was

def test_f2_absent_settings_keep_the_legacy_new_york_clock(data_dir):
    eff = controls.effective(data_dir, NIGHT)
    assert eff.source_state == "absent" and eff.fail_closed is False
    assert controls.tick_gate(data_dir, datetime(2026, 12, 7, 10, 0, tzinfo=NY)) is True
    assert controls.tick_gate(data_dir, datetime(2026, 12, 7, 3, 0, tzinfo=NY)) is False
    assert ideas.tz_name(data_dir, NIGHT) == "America/New_York"


def test_f2_unparseable_file_without_a_v4_history_fails_closed_before_first_tick(data_dir):
    (data_dir / controls.DIRNAME).mkdir(mode=0o700)
    settings_path(data_dir).write_text("{not json")
    eff = controls.effective(data_dir, NIGHT)
    assert eff.source_state == "invalid" and eff.fail_closed is True
    assert controls.tick_gate(data_dir, datetime(2026, 12, 7, 10, 0, tzinfo=NY)) is False


def test_f2_invalid_pre_v4_file_keeps_the_legacy_fallback(data_dir):
    (data_dir / controls.DIRNAME).mkdir(mode=0o700)
    settings_path(data_dir).write_text(json.dumps({"schema": "ruby-controls/v3", "profile": "nope"}))
    eff = controls.effective(data_dir, NIGHT)
    assert eff.source_state == "invalid" and eff.fail_closed is False
    assert controls.tick_gate(data_dir, datetime(2026, 12, 7, 10, 0, tzinfo=NY)) is True


@pytest.mark.parametrize("how", ["corrupt_file", "truncated_after_v4_ack"])
def test_f2_a_valid_save_repairs_and_reopens_on_the_users_zone(data_dir, monkeypatch, how):
    _invalid_tokyo(data_dir, monkeypatch, how)
    save(data_dir, v4_doc(data_dir, "Asia/Tokyo"), at=datetime(2026, 12, 8, tzinfo=UTC))
    eff = controls.effective(data_dir, DAY)
    assert eff.source_state == "ok" and eff.fail_closed is False and eff.v4
    assert controls.tick_gate(data_dir, DAY) is True and controls.tick_gate(data_dir, NIGHT) is False
    assert ideas.tz_name(data_dir, DAY) == "Asia/Tokyo"


def test_f2_explicit_quiet_hours_still_hold_sends(data_dir):
    save(data_dir, v4_doc(data_dir, "Asia/Tokyo", quiet=[{"days": list(H.DAYS), "start": "09:30", "end": "11:00"}]))
    conn = store.open_store(data_dir)
    try:
        assert controls.send_block(conn, DAY, surface="tick", kind="offer") == "controls_dnd"
    finally:
        conn.close()


# ============================================================ F3: job timezone never silently New York

def _P(data_dir):
    return {"data": data_dir}


def test_f3_job_timezone_is_unknown_for_invalid_v4_settings(data_dir, monkeypatch):
    import rubyctl
    assert rubyctl.job_timezone(_P(data_dir), NIGHT) == ("America/New_York", "legacy default")
    save(data_dir, v4_doc(data_dir, "Asia/Tokyo"))
    assert rubyctl.job_timezone(_P(data_dir), NIGHT)[0] == "Asia/Tokyo"
    break_settings(data_dir, monkeypatch, "tzdb_lacks_zone")
    zone, why = rubyctl.job_timezone(_P(data_dir), NIGHT)
    assert zone is None and "rubyctl reschedule" in why and "Ruby Controls" in why, why


def test_f3_cli_refuses_to_repin_jobs_for_invalid_v4_settings(tmp_path):
    """Real CLI (subprocess): reschedule refuses, verify fails, the jobs keep their current zone."""
    from test_rubyctl import AGENT, ctl
    if not (AGENT / "cron" / "jobs.py").exists():
        pytest.skip("Hermes agent not present")
    from test_w2_surfaces import SPEC, install, ruby_tz
    profile = install(tmp_path)
    data = profile / "workspace"
    save(data, v4_doc(data, "Asia/Kolkata"))
    assert ctl(tmp_path, "reschedule").returncode == 0 and ruby_tz(profile) == {k: "Asia/Kolkata" for k in SPEC}
    doc = json.loads(settings_path(data).read_text())
    doc["hours"]["unexpected"] = True                      # the settings break after the jobs moved
    settings_path(data).write_text(json.dumps(doc))
    before = (profile / "cron" / "jobs.json").read_bytes()
    r = ctl(tmp_path, "reschedule", "--dry-run")
    assert r.returncode == 2 and "REFUSED: jobs timezone unknown" in r.stdout, r.stdout
    r = ctl(tmp_path, "reschedule")
    assert r.returncode == 2 and "nothing was changed" in r.stdout, r.stdout
    r = ctl(tmp_path, "verify")
    assert r.returncode == 1 and "VERIFY FAILED" in r.stdout and "jobs timezone unknown" in r.stdout, r.stdout
    assert "America/New_York" not in r.stdout.split("jobs timezone:")[-1].splitlines()[0]
    assert (profile / "cron" / "jobs.json").read_bytes() == before
    assert ruby_tz(profile) == {k: "Asia/Kolkata" for k in SPEC}


def test_f3_verify_fails_with_reschedule_steps_when_jobs_lag_the_settings_zone(tmp_path):
    from test_rubyctl import AGENT, ctl
    if not (AGENT / "cron" / "jobs.py").exists():
        pytest.skip("Hermes agent not present")
    from test_w2_surfaces import install
    profile = install(tmp_path)                            # jobs pinned to New York
    data = profile / "workspace"
    save(data, v4_doc(data, "Asia/Tokyo"))                 # a Controls save never moves jobs
    r = ctl(tmp_path, "verify")
    assert r.returncode == 1 and "VERIFY FAILED" in r.stdout and "NOTE reschedule pending" not in r.stdout
    for key in ("tick", "digest", "dream"):
        assert f"job {key} " in r.stdout
    assert r.stdout.count("settings now 'Asia/Tokyo'") == 3 and "rubyctl reschedule --dry-run" in r.stdout
    assert ctl(tmp_path, "reschedule").returncode == 0
    r = ctl(tmp_path, "verify")
    assert r.returncode == 0 and "VERIFY OK" in r.stdout

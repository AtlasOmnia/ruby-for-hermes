"""Offline trial; each operation reopens the disposable practice store."""
import json
import os
import sqlite3

import pytest

from ruby import controls, watch_controls
from ruby.followthrough_trial import Trial, Refused, fixture, NOW


@pytest.fixture
def trial(tmp_path):
    t = Trial.create(tmp_path)
    with pytest.raises(Refused):
        t.start()
    assert watch_controls.command(t.data, "opt-in")["state"] == "on"
    t.start()
    return t


@pytest.mark.skipif(os.name != "posix", reason="POSIX umask")
def test_trial_creates_private_policy_under_group_umask(tmp_path):
    previous = os.umask(0o002)
    try:
        trial = Trial.create(tmp_path)
    finally:
        os.umask(previous)
    assert (trial.data / 'collectors.json').stat().st_mode & 0o077 == 0
    assert watch_controls.command(trial.data)['state'] == 'off'


def test_idle_tick_does_not_destroy_pending_receipt(trial):
    initial = trial.cycle(1, **fixture())
    assert not Trial(trial.data).cycle(2)["generated"]
    assert Trial(trial.data).retry() == initial["id"]


def test_future_revision_cannot_block_current_confirmation(trial):
    event, = fixture()["calendar"]
    trial.cycle(1, calendar_authorized=True, calendar=[event, dict(event, sequence=3, observed_at=5)])
    assert trial.status("VISIT")["status"] == "completed"


def test_quiet_calendar_preserves_pending(trial):
    original = trial.cycle(1, **fixture())
    event = dict(fixture()['calendar'][0], sequence=3, observed_at=2, status='TENTATIVE')
    reopened = Trial(trial.data)
    assert not reopened.cycle(2, calendar_authorized=True, calendar=[event])['generated']
    assert reopened.retry() == original['id']


@pytest.mark.parametrize('source', ['mail', 'chat'])
def test_repeat_report_after_lost_ack(trial, source):
    original = trial.cycle(1, **fixture())
    trial.retry(lose_ack=True)
    reopened = Trial(trial.data)
    assert not reopened.cycle(2, **{source: fixture()[source]})['generated']
    assert reopened.retry() == original['id']
    assert reopened.receipts() == [(original['id'], original['briefing'])]


def test_late_confirmation_preserves_other_pending_lines(trial):
    trial.cycle(1)
    event = dict(fixture()['calendar'][0], observed_at=2)
    trial.cycle(2, calendar_authorized=True, calendar=[event])
    assert trial.retry()
    body = trial.receipts()[0][1]
    assert 'VISIT:' not in body and 'KEY:' in body and 'QUOTE:' in body


def test_restart_and_lost_ack(trial):
    result = trial.cycle(1, **fixture())
    assert result["generated"] and not result["delivered"]
    assert [i["item"] for i in result["items"]] == ["QUOTE", "KEY"]
    assert result["briefing"].count("update reported, unverified") == 2
    assert trial.status("VISIT")["status"] == "completed"
    assert trial.status("KEY")["deadline"] == 9
    assert trial.status("QUOTE")["status"] != "completed"
    assert "ignore" not in result["briefing"].lower()
    ident = result["id"]
    again = Trial(trial.data)
    assert again.pending() == (ident, result["briefing"])
    assert again.retry(lose_ack=True) is None
    assert again.pending()[0] == ident
    assert Trial(trial.data).retry() == ident
    assert again.receipts() == [(ident, result["briefing"])]
    assert again.retry() is None and again.pending() is None
    assert again.cycle(1, **fixture())["stale"]


@pytest.mark.parametrize("change", [dict(status="TENTATIVE"), dict(status="CANCELLED"),
                                    dict(uid="other"), dict(sequence=1), dict(observed_at=0),
                                    dict(start="2027-01-05T14:00:00Z")])
def test_not_confirmation(trial, change):
    event, = fixture()["calendar"]
    trial.cycle(1, calendar_authorized=True, calendar=[dict(event, **change)])
    assert trial.status("VISIT")["status"] != "completed"


def test_conflicts_and_replay(trial):
    event, = fixture()["calendar"]
    trial.cycle(1, calendar_authorized=True, calendar=[event, dict(event, status="CANCELLED")])
    Trial(trial.data).cycle(2, calendar_authorized=True, calendar=[dict(event, observed_at=2)])
    assert trial.status("VISIT")["status"] != "completed"


def test_unknowns_and_untrusted_source(trial):
    batch = fixture()
    batch["mail"] = batch["mail"].replace(b"<quote@", b"<other@")
    batch["chat"]["thread_id"] = "unknown"
    batch["calendar_authorized"] = False
    out = trial.cycle(1, **batch)
    assert "reported" not in out["briefing"]
    assert trial.status("VISIT")["status"] != "completed"


def test_bounds_and_no_command_fields(trial):
    for bad in [dict(mail=b"x" * 20000), dict(chat=dict(fixture()["chat"], op="confirm")),
                dict(calendar_authorized=True, calendar=[dict(fixture()["calendar"][0], sequence=True)]),
                dict(calendar_authorized=True, calendar=[dict(fixture()["calendar"][0], result="achieved")])]:
        with pytest.raises(ValueError):
            trial.cycle(1, **bad)
    assert trial.status("KEY")["clock"] == 0


def suppress(t, reason):
    if reason in ("pause", "revoke"):
        assert "error" not in watch_controls.command(t.data, reason)
    elif reason == "hold":
        (t.data / "HOLD").write_text("operator")
    elif reason == "stop":
        controls.control(t.data, "stop_today", now=NOW)
        controls.control(t.data, "resume", now=NOW)
    elif reason == "invalid":
        (t.data / "controls/settings.json").write_text("{")
    elif reason == "firewall":
        (t.data / "collectors.json").write_text("{}")
    else:
        t.configure(enabled=reason != "disabled", quiet=reason == "dnd")


@pytest.mark.parametrize("reason", ["pause", "revoke", "hold", "stop", "invalid", "disabled", "dnd", "firewall"])
def test_gate_at_generation_and_retry(trial, reason):
    trial.cycle(1, **fixture())
    suppress(trial, reason)
    with pytest.raises(Refused):
        trial.cycle(2)
    with pytest.raises(Refused):
        trial.retry()
    if reason == "firewall":
        return
    assert not trial.receipts()
    if reason == "hold":
        (trial.data / "HOLD").unlink()
        assert trial.retry() is None


def test_advice_revocation_rolls_back(trial):
    calls = []

    def advise(messages):
        calls.append(messages)
        suppress(trial, "revoke")
        return '{"step":"ask"}'

    with pytest.raises(Refused):
        trial.cycle(1, advisor=advise, **fixture())
    assert len(calls) == 1 and "ignore" not in json.dumps(calls).lower()
    assert trial.status("VISIT")["clock"] == 0 and not trial.pending()


def test_new_consent_never_releases_old_work(trial):
    trial.cycle(1, **fixture())
    suppress(trial, "pause")
    watch_controls.command(trial.data, "opt-in")
    with pytest.raises(Refused):
        trial.retry()
    assert not trial.receipts()


def test_outbox_failure_rolls_back_and_payload_swap_refused(trial):
    with sqlite3.connect(trial.data / "ruby.db") as db:
        db.execute("CREATE TRIGGER fail BEFORE INSERT ON trial_outbox BEGIN SELECT RAISE(ABORT,'fault'); END")
        with pytest.raises(sqlite3.IntegrityError):
            trial.cycle(1, **fixture())
        assert trial.status("VISIT")["clock"] == 0
        db.execute("DROP TRIGGER fail")
        trial.cycle(1, **fixture())
        db.execute("UPDATE trial_outbox SET body='substitute'")
    with pytest.raises(Refused):
        trial.retry()
    assert not trial.receipts()

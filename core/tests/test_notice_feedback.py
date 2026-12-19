"""Offline owner CLI: real SQLite store, sender and native handoff, no host or channel."""
from datetime import datetime, timedelta

import pytest

import rubyctl
from ruby import acting, native_jobs, native_offers, paths, store
from test_native_dispatch import T0, TEXT, deliver, offer, take, w


@pytest.fixture
def cli(w, monkeypatch):
    monkeypatch.setattr(rubyctl, "paths", lambda home: {"data": w.data, "profile": w.data.parent})
    monkeypatch.setattr(native_jobs, "route", lambda data: w.route)
    monkeypatch.setenv("HERMES_HOME", str(w.data.parent))
    monkeypatch.setattr(rubyctl.sys, "path", list(rubyctl.sys.path))
    w.now = T0 + timedelta(minutes=6)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return w.now.astimezone(tz)

    monkeypatch.setattr(rubyctl, "datetime", Clock)
    assert deliver(w, offer(w)) == "unconfirmed"
    return lambda *args: rubyctl.notices_main([*args, "--hermes-home", str(w.data.parent.resolve())])


def labels(w):
    return [tuple(r) for r in w.conn.execute("SELECT offer_id, label, reaction, source FROM feedback")]


@pytest.mark.parametrize("taken", [False, True])
def test_select_and_correct_locally(w, cli, capsys, taken):
    if taken:
        assert take(w) == native_offers.NOTICE
    before = list(w.conn.execute("SELECT * FROM deliveries"))
    assert cli("review") == 0
    review = capsys.readouterr().out
    assert "[H1] " + TEXT in review and "notices feedback" in review and not labels(w)
    for value, label in [("helpful", "useful"), ("helpful", "useful"), ("not-helpful", "not_useful")]:
        assert cli("feedback", "H1", value) == 0
        assert labels(w) == [(1, label, None, "native_owner")]
        assert TEXT not in capsys.readouterr().out
    assert before == list(w.conn.execute("SELECT * FROM deliveries"))
    assert store.offer_state(w.conn, 1) == "unconfirmed"
    assert not list(w.conn.execute("SELECT * FROM proposals"))


@pytest.mark.parametrize("case", ["hold", "expired", "lapsed", "changed", "off", "wrong", "closed", "shadow",
                                  "work", "foreign", "repinned", "proposal", "ambiguous", "stopped", "late_hold"])
def test_refusal(w, cli, case, monkeypatch, capsys):
    tag = "H1"
    if case == "hold":
        paths.hold_path(w.data).touch()
    elif case == "expired":
        assert take(w) == native_offers.NOTICE
        w.now = T0 + timedelta(hours=3)
    elif case == "lapsed":
        w.now = T0 + timedelta(hours=1)
    elif case == "changed":
        w.sel.value = False
    elif case == "off":
        monkeypatch.setattr(native_jobs, "route", lambda data: None)
    elif case == "wrong":
        tag = "H2"
    elif case == "closed":
        w.conn.execute("UPDATE offers SET state='expired'")
    elif case == "shadow":
        w.conn.execute("UPDATE offers SET shadow=1")
    elif case == "work":
        w.conn.execute("UPDATE offers SET lane='work'")
    elif case == "foreign":
        w.conn.execute("UPDATE deliveries SET transport='telegram'")
    elif case == "repinned":
        w.conn.execute("UPDATE deliveries SET chat_id='native:other-generation'")
    elif case == "proposal":
        acting.create_proposal(w.conn, kind="judge", action_type="todoist.reschedule", level="ask",
                               plan=[{"id": "101", "seen": "0123456789abcdef"}], origin_lane="personal", offer_id=1,
                               now=T0, reason_ref="todoist:101", evidence_sources=["todoist"])
    elif case == "ambiguous":
        offer(w)
        w.conn.execute("UPDATE offers SET tag='H1'")
    elif case == "stopped":
        monkeypatch.setattr(native_offers, "_stopped_since", lambda *args: True)
    elif case == "late_hold":
        write = store.set_feedback

        def interrupt(*args, **kwargs):
            write(*args, **kwargs)
            paths.hold_path(w.data).touch()

        monkeypatch.setattr(store, "set_feedback", interrupt)
    assert cli("feedback", tag, "helpful") == 1
    assert not labels(w) and TEXT not in capsys.readouterr().out


def test_no_authority(w, cli):
    with pytest.raises(SystemExit) as e:
        cli("feedback", "H1", "approve")
    assert e.value.code == 2 and not labels(w)
    with pytest.raises(ValueError):
        rubyctl._notice_request(b'{"op":"feedback","tag":"H1","label":"helpful"}')

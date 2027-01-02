"""Messaging and Dream have separate deadlines; neither is a timed Resume."""
from datetime import timedelta

import pytest

from ruby import controls, dream, phone, tick
from ruby.hands import authority
from test_dream import FIRE, conn_, run_row, stage_rows
from test_dream_hermes import _offline, jazz, w  # noqa: F401
from test_phone_hold_strength import H, check_status, hook, profile, send, ui  # noqa: F401


@pytest.mark.parametrize("order", ["ui-first", "strong-first", "short-retained"])
@pytest.mark.parametrize("command", ["pause 2h", "stop today", "ui stop today"])
def test_independent_deadlines(hook, command, order):
    def strong():
        if command == "ui stop today":
            assert ui(hook, "stop_today", FIRE)["stop"]
        else:
            send(hook, command, FIRE)

    if order == "short-retained":
        send(hook, "pause 1h", FIRE)
    if order == "strong-first":
        strong()
    ui(hook, "pause", FIRE, hours=4)
    if order != "strong-first":
        strong()
    if command != "pause 2h":
        assert phone.last_stop(hook.data) == FIRE
    end = FIRE + 4 * H
    cutoff = FIRE + 2 * H if command == "pause 2h" else phone.next_0400(FIRE)
    second = timedelta(seconds=1)
    for now in (FIRE, cutoff - second, cutoff, end - second):
        assert dream.hold_blocks_core(hook.data, now) == (now < cutoff)
        assert authority.hold_state(hook.data, now) == (True, "held")
        assert not phone.expire_hold(hook.data, now)
        check_status(hook, now, end)
    assert not authority.hold_state(hook.data, end)[0]
    assert phone.expire_hold(hook.data, end)
    assert not controls.status(hook.data, end)["hold"]["held"]


@pytest.mark.parametrize("short", ["pause", "pause_1h"])
@pytest.mark.parametrize("wrapped", [False, True])
def test_delayed_ui_cannot_reduce_outer_deadline(hook, wrapped, short):
    if wrapped:
        send(hook, "pause 2h", FIRE)
    ui(hook, "pause", FIRE, hours=4)
    before = phone.read_hold(hook.data)
    result = ui(hook, short, FIRE + timedelta(seconds=1), hours=1 if short == "pause" else None)
    assert result["outcome"] == "hold_kept" and result["expires_at"] is None
    assert phone.read_hold(hook.data) == before
    check_status(hook, FIRE + 3 * H, FIRE + 4 * H)


def test_new_ui_extension_and_weaker_stop_preserve_longer_retained_pause(hook):
    send(hook, "pause 3h", FIRE)
    ui(hook, "pause", FIRE, hours=4)
    before = phone.read_hold(hook.data)
    assert "existing hold remains" in send(hook, "pause 2h", FIRE)
    assert phone.read_hold(hook.data) == before
    assert ui(hook, "pause", FIRE + H, hours=4)["outcome"] == "hold_set"
    assert phone.read_hold(hook.data)["keeps"] == before["keeps"]
    assert dream.hold_blocks_core(hook.data, FIRE + 2 * H)
    assert not dream.hold_blocks_core(hook.data, FIRE + 3 * H)
    check_status(hook, FIRE + 4 * H, FIRE + 5 * H)
    assert phone.expire_hold(hook.data, FIRE + 5 * H)


def test_dated_stop_never_auto_lifts(hook):
    send(hook, "stop", FIRE)
    doc = dict(phone.read_hold(hook.data), expires_at=(FIRE - H).isoformat())
    phone._write_user_hold(hook.data, doc, FIRE)
    check_status(hook, FIRE, None)
    assert authority.hold_state(hook.data, FIRE) == (True, "held")
    assert controls._held(hook.data, FIRE)
    assert not phone.expire_hold(hook.data, FIRE)
    assert ui(hook, "pause_1h", FIRE)["outcome"] == "hold_kept"
    assert tick.run(now=FIRE + 10 * H)["decision"] == "held"  # inside check-in hours
    assert phone.read_hold(hook.data) == doc


@pytest.mark.parametrize("arrival", ["before", "send", "absent"])
def test_overnight_permission_rechecked_under_longer_pause(w, monkeypatch, arrival):
    monkeypatch.setenv("RUBY_NOW", FIRE.isoformat())
    w.permit()
    conn = conn_(w.data)
    try:
        jazz(conn, w)
        controls.control(w.data, "pause", hours=4, now=FIRE)

        def stop():
            phone.write_phone_hold(w.data, command="stop_today", now=FIRE,
                                   expires_at=phone.next_0400(FIRE), source={})
            phone.write_stop(w.data, command="stop_today", now=FIRE, source={})

        if arrival == "before":
            stop()
        if arrival == "send":
            fit = dream._fit

            def at_request(*args):
                stop()
                return fit(*args)

            monkeypatch.setattr(dream, "_fit", at_request)
        result = w.run()
        if arrival == "absent":
            assert len(w.llm.calls) == 1
        elif arrival == "before":
            assert not w.llm.calls and result == {"outcome": "held"}
            assert run_row(conn) is None and not stage_rows(conn)
        else:
            assert not w.llm.calls and stage_rows(conn)["connect"]["reason"] == "refused:revoked"
    finally:
        conn.close()

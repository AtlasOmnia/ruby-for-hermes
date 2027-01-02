"""A timed command is never an implicit Resume, on either surface."""
from datetime import datetime, timedelta

import pytest

from conftest import et
from ruby import controls, phone
from test_s17_phone import event, hook, profile  # noqa: F401 (fixtures)


NOW = et(2026, 11, 23, 10)
H = timedelta(hours=1)


def send(hook, text, when=NOW):
    n = len(hook.tg.calls)
    assert hook.call(event(text, message_id=str(900 + n)), when)["reason"] == "ruby_control"
    assert len(hook.tg.calls) == n + 1
    return hook.tg.texts()[-1]


def ui(hook, action, when=NOW, hours=None):
    return controls.control(hook.data, action, now=when, hours=hours)


@pytest.mark.parametrize("first", ["stop", "pause 24h", "ui then stop"])
@pytest.mark.parametrize("wrapped", [False, True])
@pytest.mark.parametrize("later", ["pause 1h", "stop today", "ui stop today"])
def test_no_timed_replacement_of_stronger_hold(hook, first, wrapped, later):
    if first == "ui then stop":
        ui(hook, "pause_1h")
        first = "stop"
    send(hook, first)
    if wrapped:
        ui(hook, "pause_1h")
    path = hook.data / "HOLD"
    before = path.read_bytes()
    when = NOW + 2 * H  # even before the restoring tick
    if later == "ui stop today":
        result = ui(hook, "stop_today", when)
        assert result["stop"] and result["outcome"] == "hold_kept" and result["expires_at"] is None
    else:
        text = send(hook, later, when)
        assert "existing hold remains" in text and "04:00" not in text and "Paused for" not in text
        assert ("cancelled" in text) == (later == "stop today")
    assert path.read_bytes() == before
    if later != "pause 1h":
        assert phone.last_stop(hook.data) == when
    phone.expire_hold(hook.data, NOW + 20 * H)
    assert controls._held(hook.data, NOW + 20 * H)
    assert send(hook, "resume", NOW + 21 * H) == phone.CONFIRM["resume"]
    assert not path.exists() and not controls._held(hook.data, NOW + 21 * H)


@pytest.mark.parametrize("first", ["phone", "ui"])
def test_stop_today_is_not_shortened_but_can_be_extended(hook, first):
    if first == "phone":
        send(hook, "stop today")
    else:
        ui(hook, "stop_today")
    original = phone.read_hold(hook.data)
    assert "existing hold remains" in send(hook, "pause 1h")
    assert phone.read_hold(hook.data) == original
    assert send(hook, "pause 24h") == phone.CONFIRM["pause"].format(hours=24)
    assert not phone.expire_hold(hook.data, NOW + 23 * H)
    assert phone.expire_hold(hook.data, NOW + 24 * H)


@pytest.mark.parametrize("damage", ["null", "dated_stop", "unreadable", "bad_outer", "plain"])
@pytest.mark.parametrize("later", ["pause 1h", "stop today"])
def test_ambiguous_never_means_a_timed_resume(hook, damage, later):
    send(hook, "stop")
    if damage != "plain":
        ui(hook, "pause_1h")
    doc = phone.read_hold(hook.data)
    if damage == "null":
        doc["keeps"] = None
    elif damage == "dated_stop":
        doc["keeps"]["expires_at"] = (NOW - H).isoformat()
    elif damage == "unreadable":
        doc["keeps"]["expires_at"] = "broken"
    else:
        doc["expires_at"] = "broken"
    phone._write_user_hold(hook.data, doc, NOW)
    assert "existing hold remains" in send(hook, later, NOW + 2 * H)
    assert phone.read_hold(hook.data) == doc
    check_status(hook, NOW + 2 * H, None)


def check_status(hook, when, end):
    status = controls.status(hook.data, when)
    doc = phone.read_hold(hook.data)
    assert status["hold"] == {"held": True, "by": doc["by"], "command": doc["command"],
                              "liftable_from_ui": True, "expires_at": end.isoformat() if end else None}
    check = controls.next_check(hook.data, when)
    if end is None:
        assert check is None and status["next_check"] is None
    else:
        assert check >= end and datetime.fromisoformat(status["next_check"]) == check


@pytest.mark.parametrize("first,outer,end", [("stop", 1, None), ("pause 8h", 1, 8), ("pause 1h", 8, 8)])
def test_status_respects_both_clocks_before_restoration(hook, first, outer, end):
    send(hook, first)
    ui(hook, "pause", hours=outer)
    before = phone.read_hold(hook.data)
    for when in (NOW, NOW + 2 * H):
        check_status(hook, when, NOW + end * H if end else None)
    assert phone.read_hold(hook.data) == before
    assert ui(hook, "resume")["outcome"] == "lifted"
    assert controls.next_check(hook.data, NOW) is not None

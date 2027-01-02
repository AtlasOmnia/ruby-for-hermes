"""A second Controls pause must not act as Resume between expiry and the next tick."""
import pytest

from ruby import controls, outbound_http, phone
from ruby.spaces import news
from test_spaces_pause_cycle import HELD, NEWS, blank, definition, w  # noqa: F401 (fixtures)

HOUR = 3600


def _blocked(w, calls):
    news.run_due(w.data, w.now)
    assert calls == []
    assert w.ask("list") == HELD
    assert w.ask("preview", change={"kind": "create", "definition": definition("Gap")}) == HELD
    with pytest.raises(ValueError, match="^unavailable$"):
        w.link()


@pytest.mark.parametrize("command", ["phone stop", "phone pause 24h"])
def test_repause_before_tick_preserves_phone_hold(w, monkeypatch, command):
    # Daily work remains due even when STOP invalidates a queued refresh.
    token = w.ok("assistant", intent=NEWS)["result"]["review"]["token"]
    sid = w.ok("confirm", token=token)["id"]
    version = w.ok("news", id=sid, action="read")["result"]["version"]
    settings = w.ok("news", id=sid, action="settings_preview", version=version, focus="ai_only",
                    daily=True, brief=False, zone="UTC")["result"]
    w.ok("news", id=sid, action="settings_confirm", token=settings["token"])
    calls = []

    def request(method, url, **kwargs):
        calls.append(method)
        return 503, b""

    monkeypatch.setattr(outbound_http, "request", request)
    monkeypatch.delenv("RUBY_NO_NETWORK", raising=False)
    start = w.now
    w.hold(command)
    original = phone.read_hold(w.data)
    w.hold("pause_1h")
    w.now += HOUR + 1
    _blocked(w, calls)
    assert controls.control(w.data, "pause", hours=1, now=w.when)["outcome"] == "hold_set"
    _blocked(w, calls)
    w.now += HOUR
    _blocked(w, calls)
    assert phone.expire_hold(w.data, w.when)
    assert phone.read_hold(w.data) == original
    _blocked(w, calls)
    if command == "phone stop":
        w.lift("phone")
    else:
        w.now = start + 24 * HOUR - 1
        _blocked(w, calls)
        w.now += 1
        assert phone.expire_hold(w.data, w.when)
    assert w.ok("list")["spaces"] and w.review() and w.link()
    news.run_due(w.data, w.now)
    assert calls and set(calls) == {"GET"}


@pytest.mark.parametrize("command", ["phone stop", "phone pause 24h"])
def test_tick_restores_the_exact_phone_hold_after_two_pauses(blank, command):
    blank.hold(command)
    original = phone.read_hold(blank.data)
    blank.hold("pause_1h")
    blank.now += HOUR
    blank.hold("pause_1h")
    blank.now += HOUR
    assert phone.expire_hold(blank.data, blank.when)
    assert phone.read_hold(blank.data) == original


def test_expired_inner_hold_is_not_carried_forward(blank):
    w = blank
    w.hold("phone pause 1h")
    w.hold("pause_1h")
    w.now += HOUR
    w.hold("pause_1h")
    assert "keeps" not in phone.read_hold(w.data)
    w.now += HOUR
    assert phone.expire_hold(w.data, w.when)
    assert not w.hold_file.exists()


@pytest.mark.parametrize("broken", ["stop", {"by": "phone"}])
def test_unrecognizable_retained_hold_refuses_replacement(blank, broken):
    w = blank
    w.hold("phone stop")
    w.hold("pause_1h")
    doc = phone.read_hold(w.data)
    doc["keeps"] = broken
    phone._write_user_hold(w.data, doc, w.when)
    w.now += HOUR
    assert controls.control(w.data, "pause_1h", now=w.when)["outcome"] == "hold_kept"
    assert phone.read_hold(w.data) == doc

"""Before the restoring tick, independent consumers must honor the retained HOLD."""
import json

import pytest

from ruby import controls, outbound_http, phone, review_epoch, tick
from ruby.hands import authority, executor, queue
from ruby.missions import configuration as C
from ruby.spaces import news
from test_planning_verify import Memory, TOKEN, grant, hands, req, run
from test_spaces_pause_cycle import HELD, NEWS, blank, w  # noqa: F401 (fixtures)


@pytest.mark.parametrize("command", ["phone stop", "phone pause 24h"])
@pytest.mark.parametrize("kind", ["reconciliation", "action"])
def test_hands_before_each_restoration(blank, monkeypatch, command, kind):
    w = blank
    data = hands(w.root)
    root = executor.queue_root(data)
    monkeypatch.setenv("TODOIST_API_TOKEN", TOKEN)
    mem = Memory()

    def fire():
        return executor.run_once(now=w.when, data=data, adapter_factory=lambda cfg: mem)

    if kind == "reconciliation":
        mem.faults[1] = "outage_after_apply"
        out = run(data, req([mem.add("a")], now=w.when), mem, now=w.when)
        assert out["code"] == "unverified"
        mem.get_down = False
    gets, writes = mem.gets, len(mem.posts)
    w.hold(command)
    assert fire() == {}  # acknowledges any STOP before the independent HOLD tests
    for i in (1, 2):
        w.now += 1
        if kind == "action":
            # Deliberately supply an otherwise valid grant after the STOP cutoff.
            doc = req([mem.add(str(i))], rid=f"request_000{i}", now=w.when)
            grant(data, doc, now=w.when)
            queue.enqueue(root, doc)
        grants = sorted((root / "grants").rglob("*.json"))
        w.hold("pause_1h")
        w.now += 3600
        result = fire()
        assert (mem.gets, len(mem.posts)) == (gets, writes)
        assert sorted((root / "grants").rglob("*.json")) == grants
        if kind == "action":
            assert result == {"refused": 1} and (root / "held" / (doc["request_id"] + ".json")).exists()
        else:
            assert result == {}
    w.lift("ui")
    if kind == "reconciliation":
        assert fire() == {"reconciled": 1}
        assert (mem.gets, len(mem.posts)) == (gets + 1, writes)
    else:
        doc = req([mem.add("b")], rid="request_0003", now=w.when)
        grant(data, doc, now=w.when)
        queue.enqueue(root, doc)
        assert fire() == {"executed": 1} and len(mem.posts) == 1


@pytest.mark.parametrize("command", ["phone stop", "phone pause 24h"])
def test_mission_widening_before_each_restoration(blank, command):
    w = blank
    (w.data / "collectors.json").write_text(json.dumps(
        {"firewall": {"environment": "synthetic", "strict": True, "sources": {}}}))
    setup = C.setup(w.data, {"lanes": ["personal"], "cleanup_consent": False}, revision=0, now=w.when)
    old = C.set_enabled(w.data, enabled=True, modes=None, revision=setup["revision"], now=w.when)

    def widen():
        return C.set_enabled(w.data, enabled=True, modes=C.suggested_modes(old), revision=old["revision"], now=w.when)

    w.hold(command)
    for pause in ("pause_1h", "pause"):
        hours = 1 if pause == "pause" else None
        assert controls.control(w.data, pause, now=w.when, hours=hours)["outcome"] == "hold_set"
        w.now += 3600
        with pytest.raises(C.ConfigError) as exc:
            widen()
        assert exc.value.code == "missions_held" and C.load(w.data) == old
        assert controls._held(w.data, w.when)
    w.lift("phone")
    assert widen()["capabilities"]["local_brief"]["mode"] == "auto"


PAST = "2001-01-01T00:00:00Z"


@pytest.mark.parametrize("broken", ["stop", {"by": "phone"}, None,
                                    {"by": "phone", "command": "stop", "set_at": PAST, "expires_at": PAST, "source": {}}, {"by": "phone", "expires_at": PAST},
                                    {"by": "phone", "command": "unknown", "expires_at": PAST},
                                    {"by": "phone", "command": "pause", "expires_at": PAST, "keeps": {}}])
def test_bad_retained_marker_survives_expiry_and_real_tick(w, monkeypatch, broken):
    monkeypatch.setenv("RUBY_DATA", str(w.data))
    w.now += 7 * 3600  # eligible daytime tick
    token = w.ok("assistant", intent=NEWS)["result"]["review"]["token"]
    sid = w.ok("confirm", token=token)["id"]
    version = w.ok("news", id=sid, action="read")["result"]["version"]
    settings = w.ok("news", id=sid, action="settings_preview", version=version, focus="ai_only",
                    daily=True, brief=False, zone="UTC")["result"]
    w.ok("news", id=sid, action="settings_confirm", token=settings["token"])
    w.hold("phone stop")
    w.hold("pause_1h")
    phone._write_user_hold(w.data, {**phone.read_hold(w.data), "keeps": broken}, w.when)
    original = w.hold_file.read_bytes()
    calls = []

    def record(*args, **kwargs):
        calls.append(args)
        return 503, b""

    monkeypatch.setattr(outbound_http, "request", record)
    monkeypatch.delenv("RUBY_NO_NETWORK", raising=False)
    w.now += 3600
    assert controls.control(w.data, "pause_1h", now=w.when)["outcome"] == "hold_kept"
    assert not phone.expire_hold(w.data, w.when)
    assert tick.run(now=w.when, transport=record)["decision"] == "held"
    assert w.hold_file.read_bytes() == original
    assert authority.hold_state(w.data, w.when) == (True, "held") and controls._held(w.data, w.when)
    with pytest.raises(review_epoch.ActiveHold):
        review_epoch.require_unheld(w.data, w.now)
    assert w.ask("list") == HELD
    news.run_due(w.data, w.now)
    assert not calls
    w.lift("ui")
    news.run_due(w.data, w.now)
    assert calls and w.ok("list")["spaces"]


def test_both_expired_before_restoration(w):
    w.hold("phone pause 1h")
    w.hold("pause_1h")
    w.now += 3600
    assert "keeps" in phone.read_hold(w.data)
    assert authority.hold_state(w.data, w.when) == (False, "") and not controls._held(w.data, w.when)
    w.ok("list")
    assert phone.expire_hold(w.data, w.when) and not w.hold_file.exists()

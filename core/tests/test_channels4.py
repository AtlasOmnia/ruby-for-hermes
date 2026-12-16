"""W4 channels4: provider-neutral private delivery + verified feedback (ruby.channel_adapter / ruby.channel_feedback).

Synthetic only: the "gateway" is an in-memory fake shaped like Hermes' ``BasePlatformAdapter.send`` ->
``SendResult(success, message_id, error, error_kind, continuation_message_ids)`` and inbound
``MessageEvent(source=SessionSource(platform, chat_id, chat_type, user_id, is_bot, scope_id, profile), message_id,
reply_to_message_id, text, internal)``. Two non-Telegram transports (discord, matrix) go send receipt -> reply ->
Ruby's real ``feedback`` table; Signal (whose real adapter returns ``message_id=None``) is the missing-receipt case.
"""
from __future__ import annotations

import os
import stat
import sys
from datetime import timedelta
from types import SimpleNamespace

import pytest

from conftest import et
from ruby import channel_adapter as ca
from ruby import channel_feedback as cf
from ruby import paths, store
from ruby.provider_choices import Adapter, discover

T0 = et(2026, 12, 15, 9, 0)
PROFILE = "ruby"

PLATFORMS = {
    # platform: (account alias, owner user id, private destination chat id, scope)
    "discord": ("ruby-bot-1", "111222333444555666", "900800700600500400", None),
    "matrix": ("@ruby:home.example", "@owner:home.example", "!dmroom:home.example", "home.example"),
    "signal": ("+15550000001", "+15550000002", "+15550000002", None),
}


class FakeGateway:
    """In-memory stand-in for the reviewed host capability; records every send, never touches a network."""

    def __init__(self, platforms=("discord", "matrix", "signal"), profile=PROFILE, results=None, accounts=None):
        self.connected = set(platforms)
        self.calls = []
        self.results = dict(results or {})
        self.accounts = dict(accounts or {p: v[0] for p, v in PLATFORMS.items()})
        self.profile = profile
        self.next_id = 1000

    def send(self, platform, chat_id, content, metadata):
        self.calls.append((platform, chat_id, content, dict(metadata or {})))
        r = self.results.get(platform)
        if isinstance(r, BaseException):
            raise r
        if r is not None:
            return r
        self.next_id += 1
        return SimpleNamespace(success=True, message_id=f"m{self.next_id}", error=None, error_kind=None,
                               continuation_message_ids=())

    def host(self):
        return ca.HostGateway(profile=self.profile, accounts=self.accounts,
                              connected=lambda: sorted(self.connected), send=self.send)


def catalog(features=frozenset({"notify", "feedback"})):
    return [Adapter("messages", f"private-{p}", p, features) for p in PLATFORMS]


def inventory(platforms=("discord", "matrix", "signal"), features=frozenset({"notify", "feedback"})):
    gw = SimpleNamespace(get_connected_platforms=lambda: [SimpleNamespace(value=p) for p in platforms])
    return discover(registry=None, gateway=gw, model_routes={}, adapters=catalog(features))


def binding(platform, **kw):
    account, owner, dest, scope = PLATFORMS[platform]
    base = dict(key=f"private-{platform}", platform=platform, profile=PROFILE, account=account, owner_id=owner,
                destination=dest, scope=scope)
    base.update(kw)
    return ca.Binding(**base)


def event(platform_name, *, reply_to, text, mid="in-1", **src):
    account, owner, dest, scope = PLATFORMS[platform_name]
    s = dict(platform=SimpleNamespace(value=platform_name), chat_id=dest, chat_type="dm", user_id=owner, is_bot=False,
             scope_id=scope, profile=None)
    s.update(src)
    return SimpleNamespace(source=SimpleNamespace(**s), message_id=mid, reply_to_message_id=reply_to, text=text,
                           internal=False)


@pytest.fixture
def world(data_dir):
    paths.set_mode(data_dir, "pilot", by="t", now=T0)
    conn = store.open_store(data_dir)
    led = ca.Ledger(data_dir / "channels" / "ledger.sqlite3")
    yield SimpleNamespace(data=data_dir, conn=conn, ledger=led)
    led.close()
    conn.close()


def deliver(w, gw, platform, inv=None, text="Your library card renewal is due today.", b=None, now=T0, work=False):
    """The parent's future wiring in miniature: existing claim (store.claim_send) -> final-mile send -> finish_send."""
    b = b or binding(platform)
    oid = store.create_offer(w.conn, tag=store.next_offer_tag(w.conn), lane="personal", item_ref="todoist:1",
                             text=text, now=now, band="weekday", expires_at=now + timedelta(hours=3))
    did = store.claim_send(w.conn, oid, now, transport=platform, chat_id=b.destination)
    res = ca.send_private(w.ledger, gw.host(), inv if inv is not None else inventory(), b, text,
                          ref=f"delivery:{did}", now=now, work=work)
    if res.state in ("confirmed", "unconfirmed"):
        store.finish_send(w.conn, oid, did, now, confirmed=res.confirmed, message_id=res.message_id,
                          reason=res.reason)
    else:
        store.finish_unsent(w.conn, oid, did, now, reason=res.reason)
    return oid, res


def labels(conn, oid):
    return [tuple(r) for r in conn.execute("SELECT label, reaction, source FROM feedback WHERE offer_id = ?", (oid,))]


def reply(w, gw, platform, ev, b=None, inv=None, now=T0 + timedelta(minutes=5)):
    return cf.record_reply(w.ledger, w.conn, gw.host(), inv if inv is not None else inventory(),
                           b or binding(platform), ev, now=now)


# ---------- round trip on two non-Telegram transports ----------

@pytest.mark.parametrize("platform", ["discord", "matrix"])
def test_send_receipt_to_feedback_round_trip(world, platform):
    gw = FakeGateway()
    oid, res = deliver(world, gw, platform)
    assert res.confirmed and res.state == "confirmed" and res.transport == platform
    assert res.chat_id == res.expected_chat_id == PLATFORMS[platform][2]
    assert len(gw.calls) == 1 and gw.calls[0][:2] == (platform, PLATFORMS[platform][2])
    assert gw.calls[0][3] == {"ruby_ref": res.ref}          # correlation only; no identity or text in metadata
    out = reply(world, gw, platform, event(platform, reply_to=res.message_id, text="👍", mid="in-1"))
    assert out == {"target": "offer", "offer_id": oid, "label": "useful", "platform": platform}
    assert labels(world.conn, oid) == [("useful", "👍", "reply")]
    out = reply(world, gw, platform, event(platform, reply_to=res.message_id, text="Too much!", mid="in-2"))
    assert out["label"] == "not_useful"
    assert labels(world.conn, oid) == [("not_useful", "too much", "reply")]


def test_continuation_chunk_is_part_of_the_receipt(world):
    gw = FakeGateway(results={"discord": SimpleNamespace(success=True, message_id="c1", error=None,
                                                         error_kind=None, continuation_message_ids=("c2",))})
    oid, res = deliver(world, gw, "discord")
    assert res.confirmed
    assert reply(world, gw, "discord", event("discord", reply_to="c2", text="👎"))["label"] == "not_useful"


def test_no_cross_channel_leakage(world):
    gw = FakeGateway()
    oid_d, rd = deliver(world, gw, "discord")
    oid_m, rm = deliver(world, gw, "matrix", text="Pick up the dry cleaning before six.")
    # a matrix reply naming the discord message id never labels the discord offer (and vice versa)
    v = reply(world, gw, "matrix", event("matrix", reply_to=rd.message_id, text="👍"))
    assert v is None and labels(world.conn, oid_d) == []
    v = reply(world, gw, "discord", event("discord", reply_to=rm.message_id, text="👍", mid="in-9"))
    assert v is None and labels(world.conn, oid_m) == []


# ---------- verified identity ----------

@pytest.mark.parametrize("platform", ["discord", "matrix"])
@pytest.mark.parametrize("why,override", [
    ("wrong_sender", {"user_id": "999"}),
    ("wrong_chat", {"chat_id": "other-chat"}),
    ("not_private", {"chat_type": "group"}),
    ("not_private", {"chat_type": "thread"}),
    ("not_private", {"chat_type": "channel"}),
    ("bot", {"is_bot": True}),
    ("scope", {"scope_id": "guild-or-workspace-7"}),
    ("wrong_profile", {"profile": "assistant"}),
    ("wrong_platform", {"platform": SimpleNamespace(value="telegram")}),
])
def test_mismatched_identity_is_refused(world, platform, why, override):
    gw = FakeGateway()
    oid, res = deliver(world, gw, platform)
    ev = event(platform, reply_to=res.message_id, text="👍", **override)
    v = cf.verify_reply(world.ledger, gw.host(), inventory(), binding(platform), ev, now=T0 + timedelta(minutes=1))
    assert not v.ok and v.reason == why
    assert reply(world, gw, platform, ev) is None and labels(world.conn, oid) == []


def test_account_or_binding_change_invalidates_old_receipts(world):
    gw = FakeGateway()
    oid, res = deliver(world, gw, "discord")
    ev = event("discord", reply_to=res.message_id, text="👍")
    swapped = FakeGateway(accounts={"discord": "other-bot", "matrix": "x", "signal": "y"})
    v = cf.verify_reply(world.ledger, swapped.host(), inventory(), binding("discord"), ev, now=T0)
    assert v.reason == "wrong_account"
    other_host = FakeGateway(profile="assistant")
    v = cf.verify_reply(world.ledger, other_host.host(), inventory(), binding("discord"), ev, now=T0)
    assert v.reason == "wrong_profile"
    moved = binding("discord", owner_id="777", destination="555")          # re-pointed alias: old receipt is dead
    v = cf.verify_reply(world.ledger, gw.host(), inventory(), moved,
                        event("discord", reply_to=res.message_id, text="👍", user_id="777", chat_id="555"), now=T0)
    assert v.reason == "no_receipt" and labels(world.conn, oid) == []


def test_internal_or_unidentified_events_are_refused(world):
    gw = FakeGateway()
    _, res = deliver(world, gw, "discord")
    ev = event("discord", reply_to=res.message_id, text="👍")
    ev.internal = True
    assert cf.verify_reply(world.ledger, gw.host(), inventory(), binding("discord"), ev, now=T0).reason == "internal"
    ev = event("discord", reply_to=res.message_id, text="👍", mid=None)
    assert cf.verify_reply(world.ledger, gw.host(), inventory(), binding("discord"), ev,
                           now=T0).reason == "no_message_id"
    ev = event("discord", reply_to=res.message_id, text="👍", mid=res.message_id)       # our own message echoed
    assert cf.verify_reply(world.ledger, gw.host(), inventory(), binding("discord"), ev, now=T0).reason == "echo"


# ---------- receipts ----------

def test_missing_receipt(world):
    gw = FakeGateway()
    oid, res = deliver(world, gw, "discord")
    for rt in (None, "", "m-never-sent"):
        v = cf.verify_reply(world.ledger, gw.host(), inventory(), binding("discord"),
                            event("discord", reply_to=rt, text="👍"), now=T0)
        assert not v.ok and v.reason == "no_receipt"
    assert labels(world.conn, oid) == []


def test_signal_success_without_message_id_is_not_a_receipt(world):
    """Hermes' Signal adapter returns ``SendResult(success=True, message_id=None)``: delivery is unconfirmed and no
    reply can ever bind to it (no guessing from raw_response)."""
    gw = FakeGateway(results={"signal": SimpleNamespace(success=True, message_id=None, error=None, error_kind=None,
                                                        continuation_message_ids=(), raw_response={"timestamp": 5})})
    oid, res = deliver(world, gw, "signal")
    assert not res.confirmed and res.state == "unconfirmed" and res.reason == "no_receipt_id"
    assert store.offer_state(world.conn, oid) == "unconfirmed"
    for rt in ("5", None):
        assert reply(world, gw, "signal", event("signal", reply_to=rt, text="👍")) is None
    assert labels(world.conn, oid) == []


def test_reply_after_window_is_expired(world):
    gw = FakeGateway()
    oid, res = deliver(world, gw, "matrix")
    late = T0 + ca.FEEDBACK_WINDOW + timedelta(seconds=1)
    v = cf.verify_reply(world.ledger, gw.host(), inventory(), binding("matrix"),
                        event("matrix", reply_to=res.message_id, text="👍"), now=late)
    assert v.reason == "expired"


def test_replay_is_refused(world):
    gw = FakeGateway()
    oid, res = deliver(world, gw, "discord")
    ev = event("discord", reply_to=res.message_id, text="👍", mid="in-7")
    assert reply(world, gw, "discord", ev)["label"] == "useful"
    replay = event("discord", reply_to=res.message_id, text="👎", mid="in-7")
    v = cf.verify_reply(world.ledger, gw.host(), inventory(), binding("discord"), replay, now=T0)
    assert v.reason == "replay"
    assert reply(world, gw, "discord", replay) is None
    assert labels(world.conn, oid) == [("useful", "👍", "reply")]


def test_same_ref_never_sends_twice(world):
    gw = FakeGateway()
    first = ca.send_private(world.ledger, gw.host(), inventory(), binding("discord"), "hi", ref="delivery:1", now=T0)
    again = ca.send_private(world.ledger, gw.host(), inventory(), binding("discord"), "hi", ref="delivery:1", now=T0)
    assert first.confirmed and again.state == "refused" and again.reason == "duplicate_ref" and len(gw.calls) == 1


def test_ledger_write_failure_means_no_send(world, monkeypatch):
    gw = FakeGateway()
    world.ledger.close()
    res = ca.send_private(world.ledger, gw.host(), inventory(), binding("discord"), "hi", ref="delivery:1", now=T0)
    assert res.state == "refused" and res.reason == "claim_failed" and gw.calls == []


# ---------- revocation ----------

def test_revocation_blocks_send_and_feedback(world):
    gw = FakeGateway()
    oid, res = deliver(world, gw, "discord")
    world.ledger.revoke(binding("discord"), now=T0)
    v = cf.verify_reply(world.ledger, gw.host(), inventory(), binding("discord"),
                        event("discord", reply_to=res.message_id, text="👍"), now=T0)
    assert v.reason == "revoked" and labels(world.conn, oid) == []
    _, again = deliver(world, gw, "discord", text="Another personal reminder for today.")
    assert again.state == "refused" and again.reason == "revoked" and len(gw.calls) == 1
    # an explicit new choice (new generation) works, but never revives receipts of the revoked one
    b2 = binding("discord", generation=2)
    _, fresh = deliver(world, gw, "discord", text="A third personal reminder.", b=b2)
    assert fresh.confirmed
    v = cf.verify_reply(world.ledger, gw.host(), inventory(), b2,
                        event("discord", reply_to=res.message_id, text="👍", mid="in-3"), now=T0)
    assert v.reason == "no_receipt"


def test_disconnect_between_queue_and_dispatch(world):
    gw = FakeGateway()
    inv = inventory()                       # chosen while connected
    gw.connected.discard("discord")         # revoked/disconnected before the final-mile send
    _, res = deliver(world, gw, "discord", inv=inv)
    assert res.state == "refused" and res.reason == "channel_unavailable" and gw.calls == []


# ---------- unavailable channel: no fallback ----------

def test_unavailable_channel_never_falls_back(world):
    gw = FakeGateway()
    _, res = deliver(world, gw, "discord", inv=inventory(platforms=("matrix", "telegram")))
    assert res.state == "refused" and res.reason == "channel_unavailable" and gw.calls == []
    gw2 = FakeGateway(platforms=("matrix",))
    _, res = deliver(world, gw2, "discord")
    assert res.state == "refused" and res.reason == "channel_unavailable" and gw2.calls == []


def test_failed_send_is_unconfirmed_once(world):
    gw = FakeGateway(results={"matrix": SimpleNamespace(success=False, message_id=None, error="M_FORBIDDEN https://x",
                                                        error_kind="forbidden", continuation_message_ids=())})
    _, res = deliver(world, gw, "matrix")
    assert res.state == "unconfirmed" and res.reason == "send_failed:forbidden" and len(gw.calls) == 1
    gw = FakeGateway(results={"discord": TimeoutError("token=abc")})
    _, res = deliver(world, gw, "discord")
    assert res.state == "unconfirmed" and res.reason == "error:TimeoutError" and "abc" not in repr(res)


def test_notify_only_choice_grants_no_feedback(world):
    gw = FakeGateway()
    inv = inventory(features=frozenset({"notify"}))
    oid, res = deliver(world, gw, "discord", inv=inv)
    assert res.confirmed
    v = cf.verify_reply(world.ledger, gw.host(), inv, binding("discord"),
                        event("discord", reply_to=res.message_id, text="👍"), now=T0)
    assert v.reason == "feedback_not_selected" and labels(world.conn, oid) == []


# ---------- private personal only ----------

@pytest.mark.parametrize("platform", ["telegram", "imsg", "bluebubbles", "sms", "email", "slack", "mattermost",
                                      "teams", "google_chat", "msgraph_webhook", "webhook", "api_server", "local",
                                      "relay", "irc", "unknown_x"])
def test_unreviewed_or_work_platforms_are_denied(platform):
    with pytest.raises(ValueError):
        ca.Binding(key="private-x", platform=platform, profile=PROFILE, account="a", owner_id="o", destination="d")


def test_work_audience_and_bad_fields_are_denied():
    with pytest.raises(ValueError):
        binding("discord", audience="work")
    for bad in ({"owner_id": ""}, {"destination": "x\n"}, {"account": None}, {"generation": 0},
                {"key": "Bad Key"}, {"profile": ""}):
        with pytest.raises(ValueError):
            binding("discord", **bad)


def test_work_content_is_held_not_sent(world):
    gw = FakeGateway()
    _, res = deliver(world, gw, "discord", work=True)
    assert res.state == "held" and res.reason == "held:work_imessage_only" and gw.calls == []


def test_destination_mismatch_on_alias_refuses(world):
    gw = FakeGateway()
    inv = inventory()
    b = binding("discord", key="private-matrix")       # alias points at a different platform
    res = ca.send_private(world.ledger, gw.host(), inv, b, "hi", ref="delivery:5", now=T0)
    assert res.state == "refused" and res.reason == "channel_unavailable" and gw.calls == []


def test_unreviewed_host_capability_is_refused(world):
    with pytest.raises(ValueError):
        ca.HostGateway(profile=PROFILE, accounts={"discord": "a"}, connected=lambda: [], send="tools.send_message")
    res = ca.send_private(world.ledger, SimpleNamespace(profile=PROFILE, send=lambda *a: None), inventory(),
                          binding("discord"), "hi", ref="delivery:6", now=T0)
    assert res.state == "refused" and res.reason == "capability_unreviewed"


def test_async_capability_result_is_refused_not_awaited(world):
    async def coro():
        raise AssertionError("never awaited")

    sent = []

    def send(platform, chat_id, content, metadata):
        sent.append(platform)
        return coro()
    host = ca.HostGateway(profile=PROFILE, accounts={"discord": PLATFORMS["discord"][0]},
                          connected=lambda: ["discord"], send=send)
    res = ca.send_private(world.ledger, host, inventory(), binding("discord"), "hi", ref="delivery:8", now=T0)
    assert res.state == "unconfirmed" and res.reason == "async_capability"


# ---------- no approval or command rights ----------

@pytest.mark.parametrize("text", ["go", "do it", "yes", "approve", "approve ABC123", "undo", "stop", "stop today",
                                  "pause 2h", "resume", "done", "on it", "ok", "confirm"])
def test_control_words_have_no_authority(world, monkeypatch, text):
    from ruby import acting, mission_bridge, phone
    for mod, name in ((acting, "apply_by_message"), (acting, "undo_by_message"), (phone, "handle"),
                      (phone, "confirm"), (mission_bridge, "on_reply")):
        monkeypatch.setattr(mod, name, lambda *a, **k: (_ for _ in ()).throw(AssertionError(name)))
    gw = FakeGateway()
    oid, res = deliver(world, gw, "matrix")
    v = cf.verify_reply(world.ledger, gw.host(), inventory(), binding("matrix"),
                        event("matrix", reply_to=res.message_id, text=text), now=T0)
    assert not v.ok and v.reason == "no_authority"
    assert reply(world, gw, "matrix", event("matrix", reply_to=res.message_id, text=text)) is None
    assert labels(world.conn, oid) == [] and len(gw.calls) == 1


def test_free_text_is_not_feedback(world):
    gw = FakeGateway()
    oid, res = deliver(world, gw, "discord")
    v = cf.verify_reply(world.ledger, gw.host(), inventory(), binding("discord"),
                        event("discord", reply_to=res.message_id, text="what time is it"), now=T0)
    assert v.reason == "not_feedback"
    # a not_feedback reply is not consumed: the same message id is no replay of anything
    assert world.ledger.conn.execute("SELECT COUNT(*) FROM consumed").fetchone()[0] == 0


def test_shadow_or_unbound_delivery_gets_no_label(world):
    gw = FakeGateway()
    oid, res = deliver(world, gw, "discord")
    world.conn.execute("UPDATE deliveries SET chat_id = 'elsewhere' WHERE offer_id = ?", (oid,))
    assert reply(world, gw, "discord", event("discord", reply_to=res.message_id, text="👍")) is None
    assert labels(world.conn, oid) == []


def test_ledger_is_private(world):
    p = world.data / "channels" / "ledger.sqlite3"
    from ruby.missions import permissions
    permissions.check_dir(p.parent, private=True)
    assert permissions.check_file(p, private=True)
    if os.name == "posix":
        assert stat.S_IMODE(os.stat(p).st_mode) == 0o600
        assert stat.S_IMODE(os.stat(p.parent).st_mode) == 0o700


def test_modules_have_no_network_or_credential_access():
    import ruby.channel_adapter as a
    import ruby.channel_feedback as f
    for mod in (a, f):
        src = open(mod.__file__, encoding="utf-8").read()
        for needle in ("urllib", "socket", "http.client", "requests", "outbound_http", "read_env", ".env",
                       "os.environ", "subprocess"):
            assert needle not in src, (mod.__name__, needle)


# ---------- real Hermes gateway contract shapes (installed source, read-only import) ----------

def _hermes():
    root = os.environ.get("HERMES_AGENT_DIR")
    if not root or not os.path.isdir(root):
        return None
    if root not in sys.path:
        sys.path.insert(0, root)
    try:
        from gateway.config import Platform
        from gateway.platforms.base import SendResult
        from gateway.platforms.event import MessageEvent
        from gateway.session import SessionSource
    except Exception:  # noqa: BLE001
        return None
    return Platform, SendResult, MessageEvent, SessionSource


def test_real_gateway_dataclasses_round_trip(world):
    got = _hermes()
    if got is None:
        pytest.skip("HERMES_AGENT_DIR gateway source not importable")
    Platform, SendResult, MessageEvent, SessionSource = got
    gw = FakeGateway()
    gw.results["discord"] = SendResult(success=True, message_id="1300000000000000001")
    inv = discover(registry=None, gateway=SimpleNamespace(get_connected_platforms=lambda: [Platform.DISCORD,
                                                                                            Platform.MATRIX]),
                   model_routes={}, adapters=catalog())
    oid, res = deliver(world, gw, "discord", inv=inv)
    assert res.confirmed
    src = SessionSource(platform=Platform.DISCORD, chat_id=PLATFORMS["discord"][2], chat_type="dm",
                        user_id=PLATFORMS["discord"][1])
    ev = MessageEvent(text="👍", source=src, message_id="1300000000000000002",
                      reply_to_message_id="1300000000000000001")
    out = reply(world, gw, "discord", ev, inv=inv)
    assert out["label"] == "useful"
    guild = SessionSource(platform=Platform.DISCORD, chat_id=PLATFORMS["discord"][2], chat_type="dm",
                          user_id=PLATFORMS["discord"][1], guild_id="42")
    ev = MessageEvent(text="👎", source=guild, message_id="1300000000000000003",
                      reply_to_message_id="1300000000000000001")
    assert cf.verify_reply(world.ledger, gw.host(), inv, binding("discord"), ev, now=T0).reason == "scope"

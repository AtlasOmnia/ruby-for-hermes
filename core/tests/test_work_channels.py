"""Issue #38 exact-channel permission; invented adapters, no network or real profiles."""
from dataclasses import replace
from types import SimpleNamespace
import importlib.util

import pytest

from conftest import et
from ruby import sender, store
from ruby.channel_contract import Channel, ChannelCapabilities, ChannelIdentity, TextPolicy
from send_helpers import Boom

NOW = et(2026, 12, 24, 10)


def feature():
    assert importlib.util.find_spec("ruby.work_channels") is not None, "work-channel consent is not implemented"
    from ruby import work_channels
    return work_channels


def channel(platform="invented", **over):
    identity = ChannelIdentity(platform, "test-profile", "test-bot", "test-owner", "test-private-room")
    return Channel(identity, ChannelCapabilities(True, True, True, True, True), **{"current": True, **over})


@pytest.fixture
def world(data_dir):
    conn = store.open_store(data_dir)
    yield SimpleNamespace(data=data_dir, conn=conn)
    conn.close()


def permit(w, ch):
    wc = feature()
    view = wc.preview(w.conn, ch)
    assert ch.identity.platform in view["disclosure"]
    assert "employer" in view["disclosure"] and "passes through" in view["disclosure"]
    wc.change(w.conn, ch, enabled=True, confirmation=view["confirmation"], now=NOW)


def route(w, ch, calls, *, response=None, current=None):
    wc = feature()
    def send(identity, text, ref):
        calls.append((identity, text, ref))
        if isinstance(response, Exception):
            raise response
        return response or SimpleNamespace(success=True, message_id="made-up-receipt")
    return wc.MinimumRoute(ch, current or (lambda: ch), send, w.data / "channels" / "ledger.sqlite3")


def send(w, r, *, ref="delivery:1", work=True, local=False, imessage_only=False):
    b = r.channel.identity
    return sender.send_text(sender.Credentials("", b.destination, channel=b.platform), "Invented full message.",
                            Boom(), now=NOW, data=w.data, conn=w.conn, ref=ref, channel_binding=r,
                            text_policy=TextPolicy(work=work, local_only=local), imessage_only=imessage_only)


@pytest.mark.parametrize("platform", ["telegram", "discord", "matrix", "invented"])
def test_every_new_channel_requires_explicit_work_permission(world, platform):
    ch, calls = channel(platform), []
    r = route(world, ch, calls)
    out = send(world, r)
    assert out.state == "held" and out.reason == "channel:work_permission_required" and not calls
    permit(world, ch)
    out = send(world, r)
    assert out.confirmed and out.message_id == "made-up-receipt" and len(calls) == 1


@pytest.mark.parametrize("field,value", [("platform", "other"), ("profile", "other"), ("account", "other"),
                                        ("owner", "other"), ("destination", "other"), ("scope", "other"),
                                        ("generation", 2)])
def test_every_identity_field_invalidates_permission(world, field, value):
    ch, calls = channel(), []
    permit(world, ch)
    changed = replace(ch, identity=replace(ch.identity, **{field: value}))
    out = send(world, route(world, changed, calls))
    assert out.state == "held" and not calls


def test_revocation_after_route_construction_is_immediate(world):
    wc = feature()
    ch, calls = channel(), []
    permit(world, ch)
    r = route(world, ch, calls)
    wc.change(world.conn, ch, enabled=False, now=NOW)
    assert send(world, r).state == "held" and not calls


def test_stale_confirmation_cannot_reenable_after_disable(world):
    wc, ch = feature(), channel()
    before = wc.preview(world.conn, ch)
    wc.change(world.conn, ch, enabled=False, now=NOW)
    with pytest.raises(ValueError, match="confirmation_changed"):
        wc.change(world.conn, ch, enabled=True, confirmation=before["confirmation"], now=NOW)
    assert wc.permission(world.conn, ch.identity) is None


def test_confirmation_is_for_this_destination_and_disclosure(world, monkeypatch):
    wc, ch = feature(), channel()
    before = wc.preview(world.conn, ch)
    changed = replace(ch, identity=replace(ch.identity, destination="different-room"))
    with pytest.raises(ValueError, match="confirmation_changed"):
        wc.change(world.conn, changed, enabled=True, confirmation=before["confirmation"], now=NOW)
    monkeypatch.setattr(wc, "DISCLOSURE_VERSION", "new-disclosure")
    with pytest.raises(ValueError, match="confirmation_changed"):
        wc.change(world.conn, ch, enabled=True, confirmation=before["confirmation"], now=NOW)


@pytest.mark.parametrize("flag", ["private_chat", "fixed_destination", "confirmed_destination", "full_text",
                                  "delivery_outcome"])
def test_minimum_is_checked_again_at_send(world, flag):
    ch, calls = channel(), []
    permit(world, ch)
    lost = replace(ch, capabilities=replace(ch.capabilities, **{flag: False}))
    r = route(world, ch, calls, current=lambda: lost)
    assert send(world, r).state == "held" and not calls


def test_group_cannot_obtain_permission(world):
    wc = feature()
    ch = replace(channel(), capabilities=replace(channel().capabilities, private_chat=False))
    with pytest.raises(ValueError, match="channel:not_private"):
        wc.preview(world.conn, ch)


@pytest.mark.parametrize("legacy,local", [(True, False), (False, True)])
def test_work_permission_never_broadens_local_only_or_legacy_flag(world, legacy, local):
    ch, calls = channel(), []
    permit(world, ch)
    assert send(world, route(world, ch, calls), local=local, imessage_only=legacy).state == "held"
    assert not calls


@pytest.mark.parametrize("response", [TimeoutError(), SimpleNamespace(success=True, message_id=None),
                                      SimpleNamespace(success=False, error_kind="transient")])
def test_uncertain_attempt_is_not_resent_even_on_another_destination(world, response):
    ch, calls = channel(), []
    permit(world, ch)
    r = route(world, ch, calls, response=response)
    assert send(world, r).state == "unconfirmed"
    assert send(world, r).state == "unconfirmed"
    other = replace(ch, identity=replace(ch.identity, destination="second-room"))
    permit(world, other)
    assert send(world, route(world, other, calls)).state == "unconfirmed"
    assert len(calls) == 1


def test_minimum_channel_is_one_way_and_can_send_personal_without_work_permission(world):
    ch, calls = channel(), []
    assert send(world, route(world, ch, calls), work=False).confirmed
    assert len(calls) == 1 and not ch.capabilities.verified_replies and not ch.capabilities.reactions


def test_permission_rechecked_after_durable_claim(world, monkeypatch):
    from ruby import channel_adapter
    wc, ch, calls = feature(), channel(), []
    permit(world, ch)
    original = channel_adapter.Ledger.claim
    def revoke(ledger, *a, **kw):
        rid = original(ledger, *a, **kw)
        wc.change(world.conn, ch, enabled=False, now=NOW)
        return rid
    monkeypatch.setattr(channel_adapter.Ledger, "claim", revoke)
    assert send(world, route(world, ch, calls)).state == "held" and not calls


def test_permission_survives_reopen_without_changing_schema(world):
    wc, ch = feature(), channel()
    old = world.conn.execute("PRAGMA user_version").fetchone()[0]
    permit(world, ch)
    world.conn.commit()
    other = store.open_existing(world.data)
    try:
        assert other.execute("PRAGMA user_version").fetchone()[0] == old
        assert wc.permission(other, ch.identity).enabled
    finally:
        other.close()


def test_read_of_default_permission_creates_nothing(world):
    wc, ch = feature(), channel()
    before = world.conn.execute("SELECT name FROM sqlite_master ORDER BY name").fetchall()
    assert wc.permission(world.conn, ch.identity) is None
    assert wc.preview(world.conn, ch)["enabled"] is False
    assert world.conn.execute("SELECT name FROM sqlite_master ORDER BY name").fetchall() == before


def test_uncertain_reference_survives_receipt_retention(world):
    from datetime import timedelta
    from ruby import channel_adapter
    ch, calls = channel(), []
    permit(world, ch)
    r = route(world, ch, calls, response=TimeoutError())
    assert send(world, r).state == "unconfirmed"
    ledger = channel_adapter.Ledger(r.ledger_path)
    try:
        ledger.prune(NOW + timedelta(days=30))
    finally:
        ledger.close()
    assert send(world, r).state == "unconfirmed" and len(calls) == 1


def test_hold_arriving_during_final_membership_read_blocks_send(world):
    from ruby import paths
    ch, calls, reads = channel(), [], []
    permit(world, ch)
    def current():
        reads.append(True)
        if len(reads) == 2:
            paths.hold_path(world.data).write_text("invented hold")
        return ch
    assert send(world, route(world, ch, calls, current=current)).reason == "channel:held"
    assert not calls


def test_model_cannot_turn_a_setting_into_an_adapter(world):
    ch = channel()
    permit(world, ch)
    result = sender.send_text(sender.Credentials("", "test-private-room", channel="invented"), "A message", Boom(),
                              data=world.data, conn=world.conn, now=NOW, ref="delivery:2",
                              channel_binding={"channel": "invented", "private_chat": True},
                              text_policy=TextPolicy(work=True))
    assert result.state == "held" and result.reason == "channel:unreviewed"


def test_local_only_capability_is_reserved_for_the_dedicated_imessage_path(world):
    wc, ch = feature(), channel("imessage")
    ch = replace(ch, capabilities=replace(ch.capabilities, local_only=True))
    with pytest.raises(ValueError, match="local_only_reserved"):
        wc.MinimumRoute(ch, lambda: ch, lambda *a: None, world.data / "channels" / "ledger.sqlite3")


def test_independent_provenance_flags():
    wc = feature()
    assert wc.classify([{"lane": "work"}]) == TextPolicy(work=True)
    assert wc.classify([{"lane": "personal", "local_only": True}]) == TextPolicy(local_only=True)
    assert wc.classify([{"lane": "business"}], [{"lane": "personal"}]) == TextPolicy()
    assert wc.classify([{}]).work


def test_disclosure_change_invalidates_previously_enabled_permission(world, monkeypatch):
    wc, ch, calls = feature(), channel(), []
    permit(world, ch)
    monkeypatch.setattr(wc, "DISCLOSURE_VERSION", "next-disclosure")
    assert send(world, route(world, ch, calls)).state == "held" and not calls

"""#38 combine: the Full messages card asks no service until Check my channels, and a long Discord message that Hermes
splits into pieces is unknown (never "not sent") when a later piece fails. Invented accounts; Hermes' own chunking and
delivery-state code, with a fake platform sender. No network."""
import os
import sys
from types import SimpleNamespace

import pytest

from ruby import store
from ruby import work_channels as wc
from ruby.channel_contract import TextPolicy
from test_work_controls import Hermes, MORNING
from rhythm_helpers import setup
from send_helpers import FakeTelegram


class Counting(Hermes):
    def __init__(self, platform):
        super().__init__(platform)
        self.reads = 0

    def get(self, platform, config, path):
        self.reads += 1
        return super().get(platform, config, path)


class CountingTelegram(FakeTelegram):
    def __init__(self):
        super().__init__()
        self.lookups = 0

    def __call__(self, url, payload, timeout):
        self.lookups += 1
        return super().__call__(url, payload, timeout)


def wire(data, monkeypatch, platform="discord"):
    h = Counting(platform)
    cs, hc = h.wire(monkeypatch)
    setup(data)
    tg = CountingTelegram()
    real = wc.telegram_route
    monkeypatch.setattr(wc, "telegram_route", lambda *a, **k: real(*a, **{**k, "transport": tg}) if len(a) < 3
                        else real(*a, **k))
    return h, cs, tg


def test_saved_view_contacts_no_service_and_status_does(data_dir, monkeypatch):
    h, cs, tg = wire(data_dir, monkeypatch)
    view = cs.command(data_dir, {"op": "saved"}, now=MORNING)
    assert (h.reads, tg.lookups) == (0, 0)
    assert view["options"] == [] and view["checked"] is False and view["contract"] == cs.CONTRACT
    assert view["personal"]["platform"] == "telegram"          # the existing setup, read from this computer
    checked = cs.command(data_dir, {"op": "status"}, now=MORNING)
    assert h.reads > 0 and tg.lookups > 0 and checked["checked"] is True
    assert {o["platform"] for o in checked["options"]} >= {"discord"}


def test_saved_view_shows_a_saved_choice_and_its_work_permission_without_contacting_it(data_dir, monkeypatch):
    h, cs, tg = wire(data_dir, monkeypatch)
    monkeypatch.setattr(cs, "platforms", lambda data: ["discord"])
    option, = cs.command(data_dir, {"op": "status"}, now=MORNING)["options"]
    cs.command(data_dir, {"op": "select", "choice": option["choice"]}, now=MORNING)
    option, = cs.command(data_dir, {"op": "status"}, now=MORNING)["options"]
    cs.command(data_dir, {"op": "work_on", "choice": option["choice"], "confirmation": option["confirmation"]},
               now=MORNING)
    before = (h.reads, tg.lookups)
    view = cs.command(data_dir, {"op": "saved"}, now=MORNING)
    assert (h.reads, tg.lookups) == before
    assert view["personal"] == {"platform": "discord", "destination": h.dest, "current": True}
    assert view["work"] == view["personal"] and view["held"] is False
    cs.command(data_dir, {"op": "work_off"}, now=MORNING)
    assert cs.command(data_dir, {"op": "saved"}, now=MORNING)["work"] is None
    assert (h.reads, tg.lookups) == before


def _hermes_send():
    root = os.environ.get("HERMES_AGENT_DIR")
    if not root or not os.path.isdir(root):
        return None
    if root not in sys.path:
        sys.path.insert(0, root)
    os.environ["HERMES_DISABLE_LAZY_INSTALLS"] = "1"
    try:
        from gateway.outbound.send import _send_chunks
        from gateway.platforms.base import BasePlatformAdapter
        from gateway.platforms._shared import send_error
    except Exception:  # noqa: BLE001
        return None
    return SimpleNamespace(chunks=_send_chunks, split=BasePlatformAdapter.truncate_message, error=send_error)


H = _hermes_send()


@pytest.mark.skipif(H is None, reason="HERMES_AGENT_DIR gateway source not importable")
@pytest.mark.parametrize("fail_at,expect", [(1, "unconfirmed"), (0, "held")])
def test_a_long_discord_message_split_by_hermes(data_dir, monkeypatch, fail_at, expect):
    """Over 2,000 characters Hermes sends pieces in order. A failure after the first piece landed is Hermes' PARTIAL:
    Ruby records unknown and never sends it again. A connect failure before the first piece is Hermes' NONE (its
    nothing-sent marker): a known no-send."""
    import asyncio
    h, cs, _ = wire(data_dir, monkeypatch)
    monkeypatch.setattr(cs, "platforms", lambda data: ["discord"])
    pieces = []

    def outbound(platform, config, destination, text):
        chunks = H.split(text, 2000)
        assert len(chunks) >= 2

        async def one(chunk, is_last):
            if len(pieces) == fail_at:
                return H.error("invented connect failure", nothing_sent=True)
            pieces.append(chunk)
            return {"success": True, "message_id": f"piece-{len(pieces)}"}
        return asyncio.run(H.chunks(chunks, one))

    from ruby import hermes_channels as hc
    monkeypatch.setattr(hc, "_outbound", outbound)
    option, = cs.command(data_dir, {"op": "status"}, now=MORNING)["options"]
    cs.command(data_dir, {"op": "select", "choice": option["choice"]}, now=MORNING)
    route = cs.route(data_dir)
    text = ("An invented long day plan line about the library and the garden. " * 40)[:2600]
    conn = store.open_store(data_dir)
    try:
        r = wc.deliver(route, text, conn=conn, ref="long:1", now=MORNING, policy=TextPolicy(work=False),
                       gate=lambda: None)
        assert r.state == expect and r.confirmed is False
        assert len(pieces) == fail_at
        again = wc.deliver(route, text, conn=conn, ref="long:1", now=MORNING, policy=TextPolicy(work=False),
                           gate=lambda: None)
        assert again.confirmed is False and len(pieces) == fail_at    # never sent again under the same ref
    finally:
        conn.close()

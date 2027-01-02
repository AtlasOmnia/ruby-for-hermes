"""#43 review (F1, F2): before every handoff the ``ruby_relay`` plugin proves the destination from the service itself,
with the assistant's own account: Telegram ``getChat`` private with the confirmed id; Discord a DM (type 1) with one
non-bot recipient, the confirmed person; Matrix exactly two joined members, the bot and the confirmed person, in an
unencrypted room with the adapter's E2EE mode off. No proof, an error, a group or another person: declined (known not
sent) with its own reason, which Controls shows; no other chat, no fallback. Encrypted Matrix is refused, and the
send makes at most one attempt on the service (Telegram: one ``sendMessage``; Hermes' own Telegram sender repeats a
request after Telegram's 5xx). The pure check is tested against the same cases as Ruby's own channel checks
(``hermes_channels._observe``, ``work_channels._telegram_current``). Invented ids only; no network, chat or profile.
"""
from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from conftest import REPO
from test_relay_assistant import CHAT, TEXT, USER, _offline, enable_plugin_files, handoff, set_up, w  # noqa: F401
from ruby import hermes_channels as hc, relay_assistant as ra, relay_cli, relay_setup, work_channels as wch
from ruby.channel_contract import ChannelIdentity

AGENT = Path(os.environ.get("HERMES_AGENT_DIR", Path.home() / ".hermes" / "hermes-agent"))
ROOM, BOT, OWNER, STRANGER = "!pine-room:example.invalid", "@aide-bot:example.invalid", "@sam:example.invalid", \
    "@lee:example.invalid"
DM, DBOT, DOWNER, DSTRANGER = "880000000000000001", "880000000000000009", "880000000000000002", "880000000000000003"


def plugin():
    spec = importlib.util.spec_from_file_location("relay_plugin_under_test", REPO / "plugins/ruby_relay/__init__.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------- the pure check, against Ruby's own checks

def discord(**room):
    base = {"id": DM, "type": 1, "recipients": [{"id": DOWNER, "bot": False}]}
    return {"me": {"id": DBOT}, "channel": {**base, **room}}


def matrix(members=(BOT, OWNER), encryption=None, mode="off"):
    return {"whoami": {"user_id": BOT}, "members": {m: {} for m in members}, "encryption": encryption,
            "e2ee_mode": mode}


DISCORD_CASES = [
    (discord(), None),
    (discord(type=3, recipients=[{"id": DOWNER}, {"id": DSTRANGER}]), "not_private"),   # a group DM
    (discord(type=3), "not_private"),                                                     # a group DM of two
    (discord(type=0), "not_private"),                                                     # a server channel
    (discord(recipients=[{"id": DOWNER}, {"id": DSTRANGER}]), "not_private"),
    (discord(recipients=[{"id": DOWNER, "bot": True}]), "not_private"),
    (discord(id="880000000000000077"), "not_private"),
    ({"me": {"id": DOWNER}, "channel": discord()["channel"]}, "no_proof"),                # the account is the person
]
MATRIX_CASES = [
    (matrix(), None),
    (matrix(members=(BOT, OWNER, STRANGER)), "not_private"),
    (matrix(members=(OWNER, STRANGER)), "not_private"),
    (matrix(encryption={"algorithm": "m.megolm.v1.aes-sha2"}), "matrix_encrypted"),
    (matrix(mode="required"), "matrix_encrypted"),
    (matrix(mode=None), "matrix_encrypted"),
]


def _observe_with(monkeypatch, platform, facts):
    """Ruby's own #38 check on the same service answers (its HTTP reads replaced by the answers)."""
    dest = DM if platform == "discord" else ROOM
    cfg = SimpleNamespace(home_channel=SimpleNamespace(chat_id=dest, thread_id=None), token="t",
                          extra={"homeserver": "https://matrix.example.invalid", "e2ee_mode": facts.get("e2ee_mode")})
    answers = {"users/@me": facts.get("me"), "channels/" + dest: facts.get("channel"),
               "account/whoami": facts.get("whoami"), "joined_members": {"joined": facts.get("members")},
               "m.room.encryption/": facts.get("encryption")}
    monkeypatch.setattr(hc, "_profile", lambda data: "aide")
    monkeypatch.setattr(hc, "_state", lambda platform: cfg)
    monkeypatch.setattr(hc, "_get", lambda platform, config, path: next(v for k, v in answers.items()
                                                                          if path.endswith(k)))
    try:
        ch, _ = hc._observe("unused", platform)
        return None, ch.identity.owner
    except ValueError as exc:
        return str(exc), None


@pytest.mark.parametrize("facts, want", DISCORD_CASES + MATRIX_CASES)
def test_the_plugins_check_agrees_with_rubys_own_channel_check(monkeypatch, facts, want):
    platform = "discord" if "me" in facts else "matrix"
    dest = DM if platform == "discord" else ROOM
    mod = plugin()
    assert mod.private_verdict(platform, dest, None, facts) == want
    refused, owner = _observe_with(monkeypatch, platform, facts)
    assert (refused is None) == (want is None)
    if owner is not None:            # the confirmed person: the one Ruby's check names
        assert mod.private_verdict(platform, dest, mod.person_digest(platform, owner), facts) is None
        assert mod.private_verdict(platform, dest, mod.person_digest(platform, "someone-else"), facts) == \
            "other_person"


@pytest.mark.parametrize("chat, want", [
    ({"id": int(CHAT), "type": "private"}, None),
    ({"id": -1001234, "type": "supergroup"}, "not_private"),
    ({"id": int(CHAT), "type": "group"}, "not_private"),
    ({"id": 5550009, "type": "private"}, "not_private"),           # not the confirmed chat
    ({"id": True, "type": "private"}, "no_proof"),
])
def test_telegram_check_agrees_with_rubys_own_getchat_check(chat, want):
    mod = plugin()
    assert mod.private_verdict("telegram", CHAT, None, {"chat": chat}) == want
    ident = ChannelIdentity("telegram", profile="aide", account="1", owner=CHAT, destination=CHAT)
    body = json.dumps({"ok": True, "result": chat})
    got = wch._telegram_current(ident, SimpleNamespace(token="1:x"), lambda *a: (200, body), 5, set())
    assert (got is not None and got.capabilities.private_chat) == (want is None)
    if want is None:
        assert mod.private_verdict("telegram", CHAT, ra.person_digest("telegram", CHAT), {"chat": chat}) is None
        assert mod.private_verdict("telegram", CHAT, ra.person_digest("telegram", "5550002"), {"chat": chat}) == \
            "other_person"


def test_no_answer_and_other_platforms_are_refused_and_the_digests_match_ruby():
    mod = plugin()
    assert mod.private_verdict("matrix", ROOM, None, None) == "no_proof"
    assert mod.private_verdict("discord", DM, None, {"me": None}) == "no_proof"
    for other in ("slack", "signal", "whatsapp"):
        assert mod.private_verdict(other, "x", None, {"chat": {}}) == "unsupported_platform"
        assert mod._hermes_send(other, "x", "Ruby: hi") == ("not_sent", "unsupported_platform")
    assert mod.person_digest("matrix", OWNER) == ra.person_digest("matrix", OWNER)
    assert mod.chat_digest("matrix", ROOM) == ra.chat_digest("matrix", ROOM)
    assert set(mod.PLATFORMS) == set(relay_setup.PLATFORMS) == {"telegram", "discord", "matrix"}


def test_channel_identity_gets_send_user_agent_header(monkeypatch):
    import io
    import urllib.request

    seen = []

    class FakeOpener:
        def open(self, req, timeout=10):
            seen.append({k.lower(): v for k, v in req.header_items()})
            return io.BytesIO(b'{"id": "1"}')

    monkeypatch.setattr(urllib.request, "build_opener", lambda *a, **k: FakeOpener())
    hc._get("discord", SimpleNamespace(token="fake-token", extra={}), "users/@me")
    mod = plugin()
    mod._get("https://discord.com/api/v10", "Bot fake-token", "users/@me")
    assert seen == [
        {"authorization": "Bot fake-token", "accept": "application/json", "user-agent": hc.USER_AGENT},
        {"authorization": "Bot fake-token", "accept": "application/json", "user-agent": mod.USER_AGENT},
    ]
    assert hc.USER_AGENT.startswith("Ruby-") and mod.USER_AGENT.startswith("Ruby-")


# ---------------------------------------------------------------- the real plugin delivery path

def _wire(w, monkeypatch, mod, facts):
    """The plugin's calls go to the real ``relay_cli.run`` in process; the platform send and the service's answers
    are the only doubles. Returns the send log and the proof calls."""
    sent, asked = [], []
    monkeypatch.setenv("HERMES_HOME", str(w.ruby))
    monkeypatch.delenv("RUBY_DATA", raising=False)
    monkeypatch.setenv("RUBY_NOW", w.clock().isoformat())

    def call(_ruby, op, payload):
        try:
            return relay_cli.run(op, {**payload, "profile": "aide"})
        except ValueError as exc:
            return {"error": str(exc)}
    monkeypatch.setattr(mod, "_call", call)
    monkeypatch.setattr(mod, "_late", lambda value: False)          # the synthetic clock is daytime
    mod.SENDER = lambda platform, chat, text: (sent.append((platform, chat, text)) or ("sent", [f"m{len(sent)}"]))
    mod.FACTS = lambda platform, chat: (asked.append((platform, chat)) or facts[0](platform, chat))
    return sent, asked


def _matrix_relay(w, monkeypatch):
    """Controls setup with a two-person Matrix chat (test message, the person's reply, on)."""
    directory = w.aide_home / "channel_directory.json"
    directory.write_text(json.dumps({"platforms": {"matrix": [{"id": ROOM, "name": "Pine", "type": "dm"}]}}))
    enable_plugin_files(w.aide_home)
    relay_setup.command(w.data, {"op": "pair", "profile": "aide", "platform": "matrix",
                                 "chat": ra.chat_digest("matrix", ROOM)}, now=w.clock())
    mod = plugin()
    facts = [lambda p, c: matrix()]
    sent, asked = _wire(w, monkeypatch, mod, facts)
    assert [o for _, o in mod._deliver(w.aide_home, w.ruby)] == ["sent"]
    assert len(sent) == 1 and asked == [("matrix", ROOM)]           # the test message was proven first
    msg = {"platform": "matrix", "chat_id": ROOM, "user_id": OWNER, "message_id": "owner-reply", "reply_to": "m1",
           "text": "ok", "sent_at": w.clock().isoformat(), "chat_type": "dm", "is_bot": False, "forwarded": False,
           "edited": False, "user_name": "Sam", "profile": "aide"}
    assert ra.reply(w.conn, data=w.data, now=w.clock(), msg=msg)["result"] == "paired"
    pv = relay_setup.command(w.data, {"op": "on"}, now=w.clock())
    relay_setup.command(w.data, {"op": "on", "confirm": pv["confirm"]}, now=w.clock())
    return mod, sent, asked, facts, directory


@pytest.mark.parametrize("change, reason", [
    (lambda p, c: matrix(members=(BOT, OWNER, STRANGER)), "not_private"),   # a third member joined
    (lambda p, c: matrix(members=(BOT, STRANGER)), "other_person"),         # someone else is in the room now
    (lambda p, c: matrix(encryption={"algorithm": "m.megolm.v1.aes-sha2"}), "matrix_encrypted"),
    (lambda p, c: None, "no_proof"),                                         # the service did not answer
    (lambda p, c: (_ for _ in ()).throw(OSError("invented outage")), "no_proof"),
])
def test_every_handoff_is_proven_first_and_a_failed_proof_is_known_not_sent(w, monkeypatch, change, reason):
    mod, sent, asked, facts, _ = _matrix_relay(w, monkeypatch)
    handoff(w, text="Your invented pine appointment is tomorrow.")
    out = mod._deliver(w.aide_home, w.ruby)
    assert [o for _, o in out] == ["sent"] and len(sent) == 2
    facts[0] = change
    oid, _ = handoff(w, text="Your invented pine appointment moved.")
    asked.clear()
    out = mod._deliver(w.aide_home, w.ruby)
    assert [o for _, o in out] == ["not_sent"] and len(sent) == 2 and asked == [("matrix", ROOM)]
    row = w.conn.execute("SELECT status, error FROM deliveries WHERE offer_id = ?", (oid,)).fetchone()
    assert (row["status"], row["error"]) == ("not_sent", "relay:declined:" + reason)
    st = relay_setup.command(w.data, {"op": "status"}, now=w.clock())
    assert st["relay"]["refused"] == reason                         # Controls names the reason
    facts[0] = lambda p, c: matrix()
    handoff(w, text="Your invented pine appointment is confirmed.")
    assert [o for _, o in mod._deliver(w.aide_home, w.ruby)] == ["sent"]
    assert relay_setup.command(w.data, {"op": "status"}, now=w.clock())["relay"]["refused"] is None


def test_a_directory_entry_that_now_says_group_refuses_without_asking(w, monkeypatch):
    mod, sent, asked, facts, directory = _matrix_relay(w, monkeypatch)
    directory.write_text(json.dumps({"platforms": {"matrix": [{"id": ROOM, "name": "Pine", "type": "group"}]}}))
    handoff(w, text="Your invented pine appointment is tomorrow.")
    asked.clear()
    assert [o for _, o in mod._deliver(w.aide_home, w.ruby)] == ["not_sent"]
    assert len(sent) == 1 and asked == []
    assert relay_setup.command(w.data, {"op": "status"}, now=w.clock())["relay"]["refused"] == "not_private"


def test_no_proof_while_there_is_nothing_to_deliver_and_one_per_handoff(w, monkeypatch):
    mod, sent, asked, facts, _ = _matrix_relay(w, monkeypatch)
    asked.clear()
    for _ in range(3):
        assert mod._deliver(w.aide_home, w.ruby) == []
    assert asked == []
    handoff(w, text="Invented first.")
    handoff(w, text="Invented second.")
    assert [o for _, o in mod._deliver(w.aide_home, w.ruby)] == ["sent", "sent"] and len(asked) == 2


def test_an_active_relay_without_a_named_person_is_never_sent(w, monkeypatch):
    mod, sent, asked, facts, _ = _matrix_relay(w, monkeypatch)
    real = mod._call
    monkeypatch.setattr(mod, "_call", lambda ruby, op, p: {k: v for k, v in real(ruby, op, p).items()
                                                            if not (op == "poll" and k == "person")})
    handoff(w, text="Invented.")
    assert [o for _, o in mod._deliver(w.aide_home, w.ruby)] == ["not_sent"] and len(sent) == 1


def test_the_pairing_test_message_goes_only_to_a_private_chat_and_controls_says_why(w, monkeypatch):
    directory = w.aide_home / "channel_directory.json"
    directory.write_text(json.dumps({"platforms": {"matrix": [{"id": ROOM, "name": "Pine", "type": "dm"}]}}))
    enable_plugin_files(w.aide_home)
    relay_setup.command(w.data, {"op": "pair", "profile": "aide", "platform": "matrix",
                                 "chat": ra.chat_digest("matrix", ROOM)}, now=w.clock())
    mod = plugin()
    sent, asked = _wire(w, monkeypatch, mod, [lambda p, c: matrix(members=(BOT, OWNER, STRANGER))])
    assert [o for _, o in mod._deliver(w.aide_home, w.ruby)] == ["not_sent"] and sent == []
    st = relay_setup.command(w.data, {"op": "status"}, now=w.clock())
    assert st["pairing"]["test"] == "not_sent" and st["pairing"]["reason"] == "not_private"


def test_setup_offers_only_the_supported_platforms(w):
    _p = w.aide_home / "channel_directory.json"
    _p.write_text(json.dumps({"platforms": {
        "telegram": [{"id": CHAT, "name": "Sam", "type": "dm"}], "discord": [{"id": DM, "name": "Sam", "type": "dm"}],
        "matrix": [{"id": ROOM, "name": "Sam", "type": "dm"}], "slack": [{"id": "D01", "name": "Sam", "type": "dm"}],
        "signal": [{"id": "+15550001", "name": "Sam", "type": "dm"}]}}))
    st = relay_setup.command(w.data, {"op": "status"}, now=w.clock())
    aide, = [a for a in st["assistants"] if a["profile"] == "aide"]
    assert sorted(c["platform"] for c in aide["chats"]) == ["discord", "matrix", "telegram"]


# ---------------------------------------------------------------- at most one attempt (installed Hermes)

hermes = pytest.mark.skipif(not (AGENT / "gateway" / "outbound" / "send.py").exists(), reason="installed Hermes absent")


@pytest.fixture
def host(monkeypatch):
    monkeypatch.syspath_prepend(str(AGENT))
    yield


def _matrix_route(monkeypatch, *, mode, encrypted):
    from gateway.config import Platform
    import gateway.config as config
    import gateway.outbound.send as outbound
    import gateway.outbound.senders as senders
    from plugins.platforms.matrix.adapter import MatrixAdapter
    adapter = object.__new__(MatrixAdapter)
    adapter._encryption = encrypted
    adapter._client = SimpleNamespace(crypto=SimpleNamespace(share_keys=lambda: asyncio.sleep(0)))
    adapter.format_message = lambda text: text
    adapter.truncate_message = lambda text, *a, **k: [text]
    adapter._build_text_message_content = lambda text: {"body": text}
    adapter._apply_relation_metadata = lambda *a, **k: None
    landed = []

    async def service_send(chat, content):           # accepted, receipt lost
        landed.append((chat, content["body"]))
        raise TimeoutError("invented lost receipt")
    adapter._send_room_message = service_send
    monkeypatch.setattr(senders, "_live_adapter", lambda *a, **k: (None, adapter))
    monkeypatch.setattr(outbound, "_standalone_send_policy", lambda p: None)
    monkeypatch.setattr(outbound, "_platform_max_length", lambda p: None)
    monkeypatch.setattr(config, "load_gateway_config", lambda: object())
    pconfig = SimpleNamespace(extra={} if mode is None else {"e2ee_mode": mode})
    monkeypatch.setattr(outbound, "_resolve_platform_config", lambda *a: (Platform.MATRIX, pconfig, None, None))
    return landed


@hermes
@pytest.mark.parametrize("mode, encrypted", [(None, True), ("required", True), ("off", True),
                                             ("optional", False)])   # an "optional" adapter that fell back is refused too
def test_encrypted_matrix_is_refused_before_any_attempt(host, monkeypatch, mode, encrypted):
    landed = _matrix_route(monkeypatch, mode=mode, encrypted=encrypted)
    assert plugin()._hermes_send("matrix", ROOM, "Ruby: Buy invented notebooks") == ("not_sent", "matrix_encrypted")
    assert landed == []


@hermes
def test_unencrypted_matrix_makes_one_attempt_and_a_lost_receipt_stays_unknown(host, monkeypatch):
    landed = _matrix_route(monkeypatch, mode="off", encrypted=False)
    outcome, _ids = plugin()._hermes_send("matrix", ROOM, "Ruby: Buy invented notebooks")
    assert outcome == "unknown" and len(landed) == 1


@hermes
def test_telegram_makes_one_attempt_where_hermes_own_sender_repeats_after_a_5xx(host, monkeypatch):
    from telegram.error import BadRequest, NetworkError
    import gateway.config as config
    import gateway.outbound.send as outbound
    from gateway.config import Platform
    from plugins.platforms.telegram import standalone
    calls = []

    class Bot:
        def __init__(self, error):
            self.error = error

        async def send_message(self, **kw):
            calls.append(kw)
            raise self.error
    pconfig = SimpleNamespace(token="1:invented", extra={})
    monkeypatch.setattr(config, "load_gateway_config", lambda: object())
    monkeypatch.setattr(outbound, "_resolve_platform_config", lambda *a: (Platform.TELEGRAM, pconfig, None, None))
    nap = asyncio.sleep
    monkeypatch.setattr(standalone.asyncio, "sleep", lambda s: nap(0))      # Hermes' backoff, made instant
    server = NetworkError("Bad Gateway")                       # Telegram's own 5xx answer: it may have posted
    with pytest.raises(NetworkError):                            # the finding: Hermes repeats that request
        asyncio.run(standalone._send_telegram_message_with_retry(Bot(server), chat_id=1, text="x"))
    assert len(calls) == standalone.SAME_REQUEST_ATTEMPTS > 1
    calls.clear()
    monkeypatch.setattr(standalone, "_telegram_bot", lambda token, extra=None: Bot(server))
    mod = plugin()
    assert mod._hermes_send("telegram", CHAT, "Ruby: " + TEXT) == ("unknown", []) and len(calls) == 1
    calls.clear()
    monkeypatch.setattr(standalone, "_telegram_bot", lambda token, extra=None: Bot(BadRequest("Chat not found")))
    assert mod._hermes_send("telegram", CHAT, "Ruby: " + TEXT) == ("not_sent", "refused") and len(calls) == 1
    calls.clear()
    assert mod._hermes_send("telegram", CHAT, "Ruby: " + "x" * 4096) == ("not_sent", "too_long") and calls == []


@hermes
def test_discord_text_within_the_relay_limit_never_takes_hermes_file_fallback(host):
    from gateway.platforms.base import BasePlatformAdapter
    from plugins.platforms.discord.send_targets import SEND_ENTRY_KWARGS
    policy = SEND_ENTRY_KWARGS["standalone_send"]
    longest = "Ruby: " + "word " * ((plugin().MAX_UNITS - 6) // 5)
    assert len(BasePlatformAdapter.truncate_message(longest, 2000)) <= policy.reply_file_over

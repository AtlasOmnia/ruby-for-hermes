"""``undo`` as a reply to the confirmation that asks for it ("Okay, doing it now. Reply undo to this ...").

Driven through the installed plugin's ``pre_gateway_dispatch`` hook on both transports: a delivered ask offer, the
reply ``go``, the confirmation Ruby sends back, Hands' answer (a file in a temp queue) and the reply ``undo``.
Everything is invented: ids, token, binding, Telegram transport and the ``imsg rpc`` child. No network, no executor.
"""
from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace

import pytest

from acting_helpers import incoming, respond
from imsg_helpers import CHAT_GUID, HANDLE, MAY_HAVE, NOT_STARTED, write_binding
from send_helpers import CHAT, Boom, FakeTelegram, ok_body
from test_imsg_channel import T0, _deliver, _offer, world  # noqa: F401  (fixture)
from test_s17_phone import load_plugin
from ruby import acting, feedback, paths, phone, sender, store
from ruby.hands import protocol

TYPE = "todoist.reschedule"
SKIP = {"action": "skip", "reason": "ruby_consent"}
LINKS = "acting_confirmations"
EARLY = "Not undone: this change isn't confirmed yet. When my \"Applied\" message arrives, reply undo to that."


def at(minutes):
    return T0 + timedelta(minutes=minutes)


class Chat:
    """One owner's chat with Ruby on one transport, through the plugin hook."""

    def __init__(self, w, monkeypatch, transport):
        self.w, self.mp, self.transport, self.n = w, monkeypatch, transport, 0
        self.tg = FakeTelegram(first_id=500) if transport == "telegram" else Boom()
        if transport == "imessage":
            write_binding(w.home, w.fake)
        mod, ctx = load_plugin(monkeypatch, w.home)
        mod.TRANSPORT = self.tg
        self.hook = ctx.hooks["pre_gateway_dispatch"][0]
        self.conn = store.open_store(w.data)

    def _expect_send(self):
        self.n += 1
        if self.transport == "imessage":
            self.w.fake.set({"send": {"ok": f"G-{self.n}"}})

    def texts(self):
        return self.tg.texts() if self.transport == "telegram" else \
            [t.removeprefix("RUBY ") for t in self.w.fake.texts()]

    def last_id(self):
        return str(self.tg.next_id) if self.transport == "telegram" else f"G-{self.n}"

    def reply(self, text, to, when, *, chat=None, user=None, is_bot=False, platform=None):
        self._expect_send()
        tele = self.transport == "telegram"
        src = SimpleNamespace(platform=SimpleNamespace(value=platform or ("telegram" if tele else "imsg")),
                              chat_id=chat or (CHAT if tele else CHAT_GUID), chat_type="dm", is_bot=is_bot,
                              profile=None, user_id=user or (CHAT if tele else HANDLE))
        self.mp.setenv("RUBY_NOW", when.isoformat())
        ev = SimpleNamespace(text=text, source=src, reply_to_message_id=to, internal=False,
                             message_id=str(9000 + self.n) if tele else f"A1B2C3D4-{self.n:04d}")
        return self.hook(event=ev, gateway=object(), session_store=None)

    def offered(self, task="101", when=T0):
        """A delivered ask offer -> (proposal id, its message id)."""
        self._expect_send()
        oid = _offer(self.conn, text=f"Invented offer {task}", ref=f"todoist:{task}")
        assert _deliver(self.conn, self.w, oid, transport=self.tg, now=when) == "confirmed"
        pid = acting.create_proposal(self.conn, kind="judge", action_type=TYPE, level="ask",
                                     plan=[{"id": task, "seen": "0123456789abcdef", "due_date": "2026-11-30"}],
                                     origin_lane="personal", offer_id=oid, now=when, reason_ref=f"todoist:{task}",
                                     evidence_sources=["todoist"])
        return pid, self.last_id()

    def go(self, offer_mid, when):
        """Reply ``go`` -> the message id of the confirmation."""
        assert self.reply("go", offer_mid, when) == SKIP
        assert self.texts()[-1] == acting.APPLY_CONFIRM["requested"]
        return self.last_id()

    def answer(self, pid, when, **kw):
        """Hands' answer, then the tick's ``collect`` (no send: outside this test's concern)."""
        rid = self.row(pid)["request_id"]
        respond(self.w.root, rid, now=when, **({"undo_token": token(pid)} if not kw else kw))
        self.mp.setattr(acting, "_report", lambda *a, **k: "blocked:test")
        acting.collect(self.conn, self.w.data, paths.load_config(self.w.data), when, transport=Boom())

    def row(self, pid):
        return dict(self.conn.execute("SELECT * FROM proposals WHERE id = ?", (pid,)).fetchone())

    def status(self, pid):
        return self.row(pid)["status"]

    def undos(self):
        return [d["params"]["undo_token"] for d in incoming(self.w.root) if d["action_type"] == protocol.UNDO]

    def links(self):
        if not self.conn.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (LINKS,)).fetchone():
            return []
        return [tuple(r) for r in self.conn.execute(f"SELECT transport, chat_id, message_ref, proposal_id FROM {LINKS} "
                                                    "ORDER BY proposal_id")]


def token(pid):
    return f"tok_{pid:020d}"


@pytest.fixture(params=["telegram", "imessage"])
def chat(request, world, monkeypatch):  # noqa: F811
    return Chat(world, monkeypatch, request.param)


@pytest.fixture
def telegram(world, monkeypatch):  # noqa: F811
    return Chat(world, monkeypatch, "telegram")


@pytest.fixture
def imessage(world, monkeypatch):  # noqa: F811
    return Chat(world, monkeypatch, "imessage")


# ---------- the bug ----------

def test_undo_to_the_confirmation_undoes_that_change(chat):
    pid, offer = chat.offered()
    conf = chat.go(offer, at(5))
    chat.answer(pid, at(10))
    assert chat.status(pid) == "executed" and conf != offer
    sent = len(chat.texts())
    out = chat.reply("undo", conf, at(60))
    assert chat.undos() == [token(pid)] and chat.status(pid) == "undo_requested"
    assert out is None and len(chat.texts()) == sent           # exactly like undo on the original suggestion
    chat.reply("undo", conf, at(61))                           # a second undo queues nothing more
    assert chat.undos() == [token(pid)]


def test_two_confirmations_are_never_mixed_up(chat):
    first, offer1 = chat.offered("101")
    second, offer2 = chat.offered("102", at(90))
    conf1, conf2 = chat.go(offer1, at(95)), chat.go(offer2, at(98))    # iMessage: no same text within 90 s
    chat.answer(first, at(100))
    chat.answer(second, at(101))
    chat.reply("undo", conf1, at(110))
    assert (chat.status(first), chat.status(second)) == ("undo_requested", "executed")
    assert chat.undos() == [token(first)]
    chat.reply("undo", conf2, at(111))
    assert chat.status(second) == "undo_requested" and sorted(chat.undos()) == [token(first), token(second)]


# ---------- the same checks as undo on the original suggestion ----------

@pytest.mark.parametrize("who", [{"chat": "555"}, {"user": "31337", "chat": "555"}, {"is_bot": True}])
def test_only_the_owner_in_the_home_chat_can_undo(chat, who):
    pid, offer = chat.offered()
    conf = chat.go(offer, at(5))
    chat.answer(pid, at(10))
    chat.reply("undo", conf, at(20), **who)
    chat.reply("undo", None, at(21))                            # not a reply to anything
    chat.reply("undo", "777777", at(22))                        # a message Ruby knows nothing about
    chat.reply("please undo my week", conf, at(23))             # not the exact word
    assert chat.undos() == [] and chat.status(pid) == "executed"


def test_the_24_hour_window_holds(chat):
    pid, offer = chat.offered()
    conf = chat.go(offer, at(5))
    chat.answer(pid, at(10))
    chat.reply("undo", conf, at(10 + 24 * 60 + 1))
    assert chat.undos() == [] and chat.status(pid) == "executed"


def test_another_transport_never_matches_the_confirmation(chat):
    pid, offer = chat.offered()
    conf = chat.go(offer, at(5))
    chat.answer(pid, at(10))
    home = CHAT if chat.transport == "telegram" else CHAT_GUID
    sender = CHAT if chat.transport == "telegram" else HANDLE
    kw = dict(home_chat_id=home, chat_id=home, chat_type="dm", from_bot=False, reply_to_message_id=conf, text="undo",
              now=at(20), sender_id=sender, allowed_users={sender}, message_id="1")
    other = "imessage" if chat.transport == "telegram" else "telegram"
    assert feedback.record_text_feedback(chat.conn, transport=other, **kw) is None
    assert chat.undos() == []
    assert feedback.record_text_feedback(chat.conn, transport=chat.transport, **kw)["undo"] == "requested"


def test_the_link_is_bound_to_its_chat(telegram):
    pid, offer = telegram.offered()
    conf = telegram.go(offer, at(5))
    telegram.answer(pid, at(10))
    assert acting.undo_by_message(telegram.conn, "555", conf, at(20), "telegram") is None
    assert telegram.undos() == []


# ---------- no new authority ----------

def test_undo_does_nothing_when_hands_did_not_make_the_change(chat):
    pid, offer = chat.offered()
    conf = chat.go(offer, at(5))
    chat.answer(pid, at(10), status="refused", code="held", ok=False)
    sent = len(chat.texts())
    chat.reply("undo", conf, at(20))
    assert chat.undos() == [] and chat.status(pid) == "refused" and len(chat.texts()) == sent


def test_undo_to_any_other_confirmation_undoes_nothing(chat):
    pid, offer = chat.offered()
    chat.go(offer, at(5))
    chat.answer(pid, at(10))
    links = chat.links()
    assert len(links) == 1
    # a phone command's confirmation
    assert chat.reply("pause 1h", offer, at(20)) == {"action": "skip", "reason": "ruby_control"}
    others = [chat.last_id()]
    assert chat.reply("resume", offer, at(21))["action"] == "skip"
    others.append(chat.last_id())
    # ``go`` that did not queue anything (the queue is away)
    blocked, offer2 = chat.offered("102", at(90))
    chat.w.root.rename(chat.w.root.with_name("gone"))
    assert chat.reply("go", offer2, at(95)) == SKIP
    assert chat.texts()[-1] == acting.APPLY_CONFIRM["blocked"]
    others.append(chat.last_id())
    chat.w.root.with_name("gone").rename(chat.w.root)
    assert chat.links() == links                                # none of these was linked to a proposal
    for i, mid in enumerate(others):
        chat.reply("undo", mid, at(100 + i))
    assert chat.undos() == [] and chat.status(pid) == "executed" and chat.status(blocked) == "blocked"


@pytest.mark.parametrize("target,confirm", [("dayplan", "3 blocks on your Ruby calendar."), ("followup", "Okay, done."),
                                            ("backlog", "Okay, doing it now."), ("prep", "Okay, looking it up.")])
def test_other_features_confirmations_are_never_linked(chat, monkeypatch, target, confirm):
    """A confirmation from another feature, even one that names a request, does not become an undo handle."""
    pid, offer = chat.offered()
    chat.go(offer, at(5))
    chat.answer(pid, at(10))
    links = chat.links()
    pkg = next(m for m in chat.hook.__globals__["_loaded"].values())
    monkeypatch.setattr(pkg[1], "record_text_feedback",
                        lambda *a, **k: {"target": target, "request": "requested", "proposal": pid, "confirm": confirm})
    assert chat.reply("anything", offer, at(20)) == SKIP
    assert chat.texts()[-1] == confirm and chat.links() == links


# ---------- undo before Hands has answered ----------

@pytest.mark.parametrize("target", ["confirmation", "suggestion"])
def test_undo_before_the_change_is_confirmed_says_so_and_changes_nothing(chat, target):
    pid, offer = chat.offered()
    conf = chat.go(offer, at(5))
    mid = conf if target == "confirmation" else offer
    queued = incoming(chat.w.root)
    assert chat.reply("undo", mid, at(6)) == SKIP               # answered by code, never by the chat model
    early = chat.last_id()
    assert chat.texts()[-1] == EARLY
    assert incoming(chat.w.root) == queued and chat.status(pid) == "requested"     # the request is left alone
    assert len(chat.links()) == 1                               # the notice itself is no undo handle
    chat.answer(pid, at(10))
    chat.reply("undo", early, at(11))
    assert chat.undos() == []
    chat.reply("undo", mid, at(12))                             # and the same message works once it is made
    assert chat.undos() == [token(pid)]


def test_an_undo_that_did_go_through_is_never_called_not_undone(telegram, monkeypatch):
    """A tick can collect Hands' answer between the lookup and the undo."""
    pid, offer = telegram.offered()
    conf = telegram.go(offer, at(5))
    monkeypatch.setattr(acting, "undo", lambda *a, **k: {"undo": "requested", "proposal": pid})
    out = acting.undo_by_message(telegram.conn, CHAT, conf, at(6), "telegram")
    assert out["undo"] == "requested" and "confirm" not in out


# ---------- the confirmation did not go out, or its reference is unknown ----------

def _unconfirmed(chat, response, fake):
    pid, offer = chat.offered()
    chat.n += 1
    if chat.transport == "telegram":
        chat.tg.responses = [response]
    chat._expect_send = lambda: chat.w.fake.set({"send": fake})
    assert chat.reply("go", offer, at(5)) == SKIP
    del chat._expect_send
    assert chat.status(pid) == "requested" and chat.links() == []
    return pid, offer


@pytest.mark.parametrize("response,fake", [(TimeoutError(), {"error": MAY_HAVE}), ((500, b""), {"error": NOT_STARTED}),
                                           ((200, b'{"ok": true, "result": {}}'), {"ok_no_guid": True})])
def test_an_unconfirmed_confirmation_leaves_no_link_and_breaks_nothing(chat, response, fake):
    pid, offer = _unconfirmed(chat, response, fake)
    chat.answer(pid, at(10))
    guess = str(chat.tg.next_id + 1) if chat.transport == "telegram" else f"G-{chat.n}"
    chat.reply("undo", guess, at(20))
    assert chat.undos() == [] and chat.status(pid) == "executed"
    chat.reply("undo", offer, at(21))                           # the original suggestion still works
    assert chat.undos() == [token(pid)]


def test_a_confirmation_telegram_put_in_another_chat_is_not_linked(telegram):
    body = ok_body(700).replace(CHAT.encode(), b"555")
    _unconfirmed(telegram, (200, body), {})


def test_an_imessage_row_whose_status_is_unknown_is_not_linked(imessage):
    """The GUID is known, but the send is not confirmed."""
    pid, offer = imessage.offered()
    imessage._expect_send = lambda: imessage.w.fake.set({"send": {"ok": "G-X"}, "status": {"G-X": {"ok": False}}})
    assert imessage.reply("go", offer, at(5)) == SKIP
    assert imessage.status(pid) == "requested" and imessage.links() == []


def test_a_confirmed_send_without_a_reference_is_not_linked(telegram, monkeypatch):
    pid, _ = telegram.offered()
    monkeypatch.setattr(sender, "send_text", lambda *a, **k: sender.SendResult(True, message_id=None))
    assert phone.confirm(telegram.conn, telegram.w.home, "Invented.", at(5), telegram.tg, undo_of=pid) == "sent"
    assert telegram.links() == []


def test_a_reused_reference_names_the_latest_change(telegram):
    """Telegram numbers restart for a replaced bot: the newest confirmation is the one the owner can see."""
    first, _ = telegram.offered("101")
    second, _ = telegram.offered("102", at(90))
    for pid in (first, second):
        acting.link_confirmation(telegram.conn, pid, transport="telegram", chat_id=CHAT, message_ref="7", now=at(95))
    assert telegram.links() == [("telegram", CHAT, "7", second)]


def test_a_link_that_cannot_be_saved_breaks_nothing(chat):
    """Also what a crash between the send and the save leaves behind: no link, so nothing to undo by it."""
    pid, offer = chat.offered()
    chat.conn.execute(f"CREATE TABLE {LINKS} (unusable INTEGER)")
    assert chat.reply("go", offer, at(5)) == SKIP
    conf = chat.last_id()
    assert chat.texts()[-1] == acting.APPLY_CONFIRM["requested"] and chat.status(pid) == "requested"
    chat.conn.execute(f"DROP TABLE {LINKS}")
    chat.answer(pid, at(10))
    chat.reply("undo", conf, at(20))
    assert chat.undos() == [] and chat.status(pid) == "executed"


def test_an_imessage_confirmation_that_fell_back_to_telegram_is_undone_from_telegram(world, monkeypatch):  # noqa: F811
    c = Chat(world, monkeypatch, "imessage")
    write_binding(world.home, world.fake, fallback="telegram")
    pid, offer = c.offered()
    c.hook.__globals__["TRANSPORT"] = tg = FakeTelegram(first_id=800)
    c._expect_send = lambda: world.fake.set({"send": {"error": NOT_STARTED}})
    assert c.reply("go", offer, at(5)) == SKIP
    assert len(tg.calls) == 1 and c.links() == [("telegram", CHAT, "801", pid)]
    c.answer(pid, at(10))
    c.reply("undo", "801", at(20), platform="telegram", chat=CHAT, user=CHAT)
    assert c.undos() == [token(pid)]


# ---------- the confirmation is not an offer ----------

def test_the_confirmation_is_no_offer_delivery_or_rated_output(chat):
    pid, offer = chat.offered()

    def seen():
        return [chat.conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
                for t in ("offers", "deliveries", "feedback", "digest_items", "rhythm_runs")] + \
            [[o["id"] for o in feedback.open_offers(chat.conn, at(6))]]
    before = seen()
    conf = chat.go(offer, at(5))
    chat.answer(pid, at(10))
    for i, word in enumerate(("👍", "useful", "too much", "done", "go")):
        chat.reply(word, conf, at(20 + i))
    assert seen() == before and chat.status(pid) == "executed" and chat.undos() == []


def test_the_schema_version_is_unchanged_and_reading_creates_nothing(chat):
    pid, offer = chat.offered()
    version = store.schema_version(chat.conn)
    assert acting.undo_by_message(chat.conn, CHAT, "777777", at(1), chat.transport) is None
    chat._expect_send()
    assert phone.confirm(chat.conn, chat.w.home, "Invented.", at(1), chat.tg) == "sent"      # about no proposal
    assert chat.conn.execute("SELECT count(*) FROM sqlite_master WHERE name = ?", (LINKS,)).fetchone()[0] == 0
    conf = chat.go(offer, at(5))
    home = CHAT if chat.transport == "telegram" else CHAT_GUID
    assert chat.links() == [(chat.transport, home, conf, pid)]
    assert store.schema_version(chat.conn) == version == store.SCHEMA_VERSION

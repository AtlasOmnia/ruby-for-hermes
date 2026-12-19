"""Synthetic, exact-output replies through the registered Telegram hook."""
from types import SimpleNamespace

import pytest

from test_feedback import CHAT, T0, label, live_offer, load_plugin, profile, store  # noqa: F401


@pytest.fixture
def inbox(profile, monkeypatch):
    conn = store.open_store(profile / "workspace")
    oid = live_offer(conn, profile / "workspace")
    _, ctx = load_plugin(monkeypatch, profile)
    monkeypatch.setenv("RUBY_NOW", T0.isoformat())

    def send(text, anchor="101", **over):
        src = dict(platform="telegram", chat_type="private", chat_id=CHAT, user_id=CHAT, is_bot=False)
        ev = SimpleNamespace(source=SimpleNamespace(**{**src, **over}), message_id="201",
                             text=text, reply_to_message_id=anchor)
        return ctx.hooks["pre_gateway_dispatch"][0](event=ev)
    yield conn, oid, send
    conn.close()


@pytest.mark.parametrize("text,want", [("👍🏽", "useful"), ("❤️", "useful"), ("👎", "not_useful"),
                                       ("That was really helpful!", "useful"), ("This wasn’t useful.", "not_useful"),
                                       ("It didn’t help me", "not_useful"), ("Not helpful", "not_useful"), ("That helped, thanks!", "useful")])
def test_output_reply_only_labels(inbox, text, want):
    conn, oid, send = inbox
    assert send(text) == {"action": "skip", "reason": "ruby_feedback"}
    assert label(conn, oid)[0] == want
    assert conn.execute("SELECT source FROM feedback").fetchone()[0] == "reply"
    if text[0].isalpha():
        assert label(conn, oid)[1] == want
    assert not conn.execute("SELECT * FROM mutes").fetchall()


def test_output_reply_rejects_ambiguous_or_unbound(inbox):
    conn, oid, send = inbox
    for text in ("thanks", "yes", "Helpful?", "not helpful but do it", "👍👎", "👍 go", "/feedback useful",
                 "I said helpful", "not useful\nstop", "useful" + " " * 201):
        assert send(text) is None
    for changes in (dict(anchor=None), dict(anchor="404"), dict(is_bot=True), dict(user_id="other"),
                    dict(user_id=None), dict(chat_id="elsewhere")):
        assert send("👍", **changes) is None
    assert label(conn, oid) is None
    conn.execute("UPDATE deliveries SET transport='discord'")
    assert send("👍") is None and label(conn, oid) is None


def test_output_reply_exactly_one_confirmed_target(inbox):
    conn, oid, send = inbox
    stamp = store.iso(T0)
    conn.execute("INSERT INTO rhythm_runs(run_id,local_date,slot,day_type,mode,outcome,state,chat_id,message_id,"
                 "created_at) VALUES ('run','2026-11-23','brief','weekday','live','sent','confirmed',?,'101',?)",
                 (CHAT, stamp))
    assert send("👎") is None and label(conn, oid) is None
    assert conn.execute("SELECT label FROM rhythm_runs").fetchone()[0] is None
    conn.execute("UPDATE rhythm_runs SET message_id='102'")
    conn.execute("INSERT INTO digest_items(local_date,kind,text,state,chat_id,message_id,created_at,updated_at) "
                 "VALUES ('2026-11-23','overflow','example','unconfirmed',?,'103',?,?)", (CHAT, stamp, stamp))
    assert send("👍", "103") is None
    conn.execute("UPDATE digest_items SET state='confirmed'")
    assert send("👍", "103")["action"] == send("Not useful", "102")["action"] == "skip"
    assert conn.execute("SELECT label FROM rhythm_runs").fetchone()[0] == "not_useful"
    assert conn.execute("SELECT label FROM digest_items").fetchone()[0] == "useful"
    conn.execute("UPDATE digest_items SET rhythm_run_id=1")
    assert send("That was useful", "103")["action"] == "skip"
    assert conn.execute("SELECT label FROM rhythm_runs").fetchone()[0] == "useful"
    assert label(conn, oid) is None

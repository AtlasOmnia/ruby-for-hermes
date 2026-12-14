"""Phase A: iMessage tapbacks are feedback labels and nothing else (owner decision D1).

like/love -> useful, dislike -> not_useful, question -> unsure (stored as the existing label ``tune`` with reaction
❓; no schema change). A tapback must bind to a GUID that Ruby itself registered in the imsg ownership ledger for the
bound chat; anything else is ignored. A tapback never approves, applies, undoes, mutes or declines: it never reaches
``acting``, ``phone.confirm``, the reply handler or a chat turn. Synthetic binding, fake ``imsg rpc``."""
from __future__ import annotations

import importlib.util
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from imsg_helpers import CHAT_GUID, HANDLE, ROWID, write_binding
from test_imsg_channel import T0, _ask, _deliver, _offer, world  # noqa: F401 — ``world`` is the shared imsg fixture

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from ruby.imsgcore import config as icfg, inbound, ledger  # noqa: E402

GUID = "G-OFFER-1"


# ---------- imsgcore.inbound: a tapback is classified, bound to an owned GUID, never dispatched ----------

def _cfg(tmp_path):
    doc = {"owner": "ruby", "chat_guid": CHAT_GUID, "chat_rowid": ROWID, "allowed_sender": HANDLE,
           "imsg_bin": "/usr/bin/true", "send_timeout_s": 10}
    return icfg.parse(doc, profile_home=tmp_path)


def _lconn(tmp_path, owner="ruby", guid=GUID, chat=CHAT_GUID):
    conn = ledger.open_ledger(tmp_path / "ledger.sqlite")
    ledger.register_owned(conn, guid=guid, owner=owner, chat_guid=chat, intent_id=None, correlation="c1",
                          now=datetime.now(timezone.utc))
    return conn


def _tap(rtype="like", *, target=GUID, add=True, rowid=101, guid="R-1", sender=HANDLE, from_me=False, age_s=1,
         **over):
    now = datetime.now(timezone.utc)
    msg = {"id": rowid, "guid": guid, "chat_id": ROWID, "chat_guid": CHAT_GUID, "is_group": False,
           "is_from_me": from_me, "sender": sender, "text": "Liked \u201ca message\u201d",
           "created_at": (now - timedelta(seconds=age_s)).isoformat().replace("+00:00", "Z"),
           "is_reaction": True, "reaction_type": rtype, "is_reaction_add": add, "reacted_to_guid": target}
    msg.update(over)
    return msg


def _classify(tmp_path, msg, lconn=None, **kw):
    cfg = _cfg(tmp_path)
    lconn = lconn or _lconn(tmp_path)
    started = datetime.now(timezone.utc) - timedelta(minutes=5)
    return inbound.classify(msg, cfg, lconn, started_at=started, now=datetime.now(timezone.utc), **kw)


def test_tapback_on_an_owned_guid_is_a_reaction_decision_never_a_dispatch(tmp_path):
    d = _classify(tmp_path, _tap("like"))
    assert (d.action, d.reaction_to, d.reaction_type, d.reaction_add) == ("reaction", GUID, "like", True)
    assert d.text is None and d.reply_to is None          # no body travels with a tapback


@pytest.mark.parametrize("over,reason", [
    ({"reacted_to_guid": "G-UNKNOWN"}, "reaction_unknown_target"),
    ({"reacted_to_guid": None}, "reaction_malformed"),
    ({"reaction_type": 7}, "reaction_malformed"),
    ({"sender": "someone.else@example.invalid"}, "other_sender"),
    ({"chat_guid": "iMessage;-;other@example.invalid"}, "other_chat"),
    ({"is_group": True}, "group"),
])
def test_tapback_that_is_not_provably_rubys_is_dropped(tmp_path, over, reason):
    assert (_classify(tmp_path, _tap(**over)).action, _classify(tmp_path / "b", _tap(**over)).reason) == \
        ("drop", reason)


def test_tapback_on_another_owners_guid_or_chat_is_dropped(tmp_path):
    assistant = _lconn(tmp_path, owner="assistant")
    assert _classify(tmp_path, _tap(), lconn=assistant).reason == "reaction_other_owner"
    other = _lconn(tmp_path / "o", chat="iMessage;-;other@example.invalid")
    assert _classify(tmp_path / "o", _tap(), lconn=other).reason == "reaction_other_owner"


def test_own_tapback_history_and_replay_are_dropped(tmp_path):
    assert _classify(tmp_path, _tap(from_me=True)).reason == "own_reaction"
    assert _classify(tmp_path / "h", _tap(age_s=3600)).reason == "history"
    lconn = _lconn(tmp_path / "r")
    assert _classify(tmp_path / "r", _tap(), lconn=lconn).action == "reaction"
    assert _classify(tmp_path / "r", _tap(), lconn=lconn).reason == "duplicate"   # first-seen gate, at most once


def test_plain_text_and_reply_classification_is_unchanged(tmp_path):
    lconn = _lconn(tmp_path)
    msg = _tap(is_reaction=False, reacted_to_guid=None, reaction_type=None, reply_to_guid=GUID, text="go")
    d = _classify(tmp_path, msg, lconn=lconn)
    assert (d.action, d.reply_to, d.text) == ("dispatch", GUID, "go")


# ---------- ruby_feedback hook + feedback.record_tapback: a label and nothing else ----------

class FakeCtx:
    def __init__(self):
        self.hooks = {}

    def register_hook(self, name, cb):
        self.hooks.setdefault(name, []).append(cb)


def _plugin(world, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(world.home))
    monkeypatch.setenv("RUBY_PACKAGE_DIR", str(REPO / "ruby"))
    name = f"ruby_feedback_tap_{id(world)}"
    spec = importlib.util.spec_from_file_location(name, REPO / "plugins" / "ruby_feedback" / "__init__.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    ctx = FakeCtx()
    mod.register(ctx)
    cb = ctx.hooks["gateway_platform_event"][0]
    store_mod = mod._modules(world.home)[0]
    pkg = store_mod.__name__.rsplit(".", 1)[0]
    calls = []

    def forbid(label):
        def boom(*a, **k):
            calls.append(label)
            raise AssertionError(f"a tapback reached {label}")
        return boom
    import importlib as il
    acting = il.import_module(f"{pkg}.acting")
    fb = il.import_module(f"{pkg}.feedback")
    phone = il.import_module(f"{pkg}.phone")
    rhythm = il.import_module(f"{pkg}.rhythm")
    for obj, attr in ((acting, "reaction_undo"), (acting, "on_label"), (acting, "apply_by_message"),
                      (acting, "undo_by_message"), (acting, "create_proposal"), (phone, "confirm"),
                      (phone, "handle"), (fb, "record_text_feedback"), (fb, "record_reaction"),
                      (rhythm, "check_mute"), (rhythm, "on_label")):
        monkeypatch.setattr(obj, attr, forbid(f"{obj.__name__.rsplit('.', 1)[1]}.{attr}"))

    def tap(target, rtype="like", *, add=True, chat=CHAT_GUID, at=T0 + timedelta(minutes=3), platform="imsg",
            ack=None):
        monkeypatch.setenv("RUBY_NOW", at.isoformat())
        payload = {"chat_id": chat, "message_id": target, "reaction_type": rtype, "is_add": add}
        if ack is not None:
            payload["ack"] = ack
        return cb(platform=platform, event_type="reaction", payload=payload)
    return SimpleNamespace(tap=tap, calls=calls, feedback=fb)


def _sent(world, guid=GUID, ask=False):
    from ruby import store
    write_binding(world.home, world.fake)
    world.fake.set({"send": {"ok": guid}})
    conn = store.open_store(world.data)
    oid = _offer(conn)
    assert _deliver(conn, world, oid) == "confirmed"
    pid = _ask(conn, oid) if ask else None
    return conn, oid, pid


def _labels(conn, oid):
    return [tuple(r) for r in conn.execute("SELECT label, reaction, source FROM feedback WHERE offer_id = ?", (oid,))]


@pytest.mark.parametrize("rtype,label,shown", [("like", "useful", "👍"), ("love", "useful", "❤️"),
                                               ("dislike", "not_useful", "👎"), ("question", "tune", "❓")])
def test_tapback_on_rubys_offer_writes_exactly_one_label(world, monkeypatch, rtype, label, shown):
    conn, oid, _ = _sent(world)
    p = _plugin(world, monkeypatch)
    assert p.tap(GUID, rtype) is None                    # an observer: never a reply, never a turn
    assert _labels(conn, oid) == [(label, shown, "reaction")]
    assert p.calls == []
    assert conn.execute("SELECT count(*) FROM mutes").fetchone()[0] == 0


def test_laugh_and_emphasis_are_ignored_and_removal_clears_like_telegram(world, monkeypatch):
    conn, oid, _ = _sent(world)
    p = _plugin(world, monkeypatch)
    p.tap(GUID, "laugh")
    p.tap(GUID, "emphasis")
    assert _labels(conn, oid) == []
    p.tap(GUID, "like")
    p.tap(GUID, "dislike", add=False)                     # removing a different tapback changes nothing
    assert _labels(conn, oid) == [("useful", "👍", "reaction")]
    p.tap(GUID, "like", add=False)
    assert _labels(conn, oid) == [("no_reaction", None, "reaction")]


def test_tapback_on_an_unknown_assistant_or_other_chat_guid_writes_nothing(world, monkeypatch):
    conn, oid, _ = _sent(world)
    lg, lconn = ledger, ledger.open_ledger(world.data / "imsg" / "ledger.sqlite")
    lg.register_owned(lconn, guid="G-ASSISTANT", owner="assistant", chat_guid=CHAT_GUID, intent_id=None, correlation="f",
                      now=datetime.now(timezone.utc))
    lconn.close()
    p = _plugin(world, monkeypatch)
    p.tap("G-UNKNOWN")
    p.tap("G-ASSISTANT")
    p.tap(GUID, chat="iMessage;-;other@example.invalid")
    p.tap(GUID, platform="whatsapp")
    assert _labels(conn, oid) == [] and p.calls == []


def test_tapback_on_an_ask_level_action_offer_never_approves_or_declines(world, monkeypatch):
    conn, oid, pid = _sent(world, ask=True)
    before = conn.execute("SELECT status FROM proposals WHERE id = ?", (pid,)).fetchone()[0]
    p = _plugin(world, monkeypatch)
    p.tap(GUID, "like")
    p.tap(GUID, "dislike")
    assert conn.execute("SELECT status FROM proposals WHERE id = ?", (pid,)).fetchone()[0] == before
    assert list((world.root / "grants").glob("*.json")) == [] if (world.root / "grants").exists() else True
    assert _labels(conn, oid) == [("not_useful", "👎", "reaction")]
    assert p.calls == []


def test_expiry_sweep_keeps_a_tapback_label(world, monkeypatch):
    from ruby import sender
    conn, oid, _ = _sent(world)
    _plugin(world, monkeypatch).tap(GUID, "love")
    sender.sweep(conn, T0 + timedelta(hours=9))
    assert _labels(conn, oid) == [("useful", "❤️", "reaction")]


def test_tapback_on_a_rhythm_message_labels_the_run_without_the_mute_check(world, monkeypatch):
    from ruby import store
    conn, _, _ = _sent(world)
    conn.execute("INSERT INTO rhythm_runs(run_id, local_date, slot, day_type, mode, outcome, state, chat_id, "
                 "message_id, created_at) VALUES ('r1','2026-11-27','brief','weekday','live','sent','confirmed',?,?,?)",
                 (CHAT_GUID, "G-RHYTHM", store.iso(T0)))
    lconn = ledger.open_ledger(world.data / "imsg" / "ledger.sqlite")
    ledger.register_owned(lconn, guid="G-RHYTHM", owner="ruby", chat_guid=CHAT_GUID, intent_id=None, correlation="r",
                          now=datetime.now(timezone.utc))
    lconn.close()
    p = _plugin(world, monkeypatch)
    p.tap("G-RHYTHM", "dislike")
    row = conn.execute("SELECT label, reaction FROM rhythm_runs WHERE run_id = 'r1'").fetchone()
    assert tuple(row) == ("not_useful", "👎")
    assert conn.execute("SELECT count(*) FROM rhythm_mutes").fetchone()[0] == 0 and p.calls == []


def test_telegram_reactions_keep_their_existing_path(world, monkeypatch):
    """The imsg branch is additive: a Telegram reaction still goes through ``record_reaction`` (spied here)."""
    p = _plugin(world, monkeypatch)
    p.tap("1", platform="telegram")
    assert p.calls == ["feedback.record_reaction"]


def test_f9_the_hook_reports_labelled_or_a_drop_code_and_logs_its_errors_with_a_code(world, monkeypatch, caplog):
    import logging
    conn, oid, _ = _sent(world)
    p = _plugin(world, monkeypatch)
    acks = [{} for _ in range(4)]
    assert p.tap(GUID, "like", ack=acks[0]) is None
    p.tap(GUID, "laugh", ack=acks[1])
    p.tap("G-UNKNOWN", ack=acks[2])
    p.tap(GUID, chat="iMessage;-;other@example.invalid", ack=acks[3])
    assert [a["result"] for a in acks] == ["labelled", "no_label", "not_owned", "other_chat"]

    def boom(*a, **k):
        raise RuntimeError("synthetic")
    monkeypatch.setattr(p.feedback, "record_tapback", boom)
    err = {}
    with caplog.at_level(logging.WARNING, logger="ruby_feedback"):
        assert p.tap(GUID, "dislike", ack=err) is None                  # still an observer: no raise, no reply
    assert err == {"result": "hook_error:RuntimeError"}
    assert "code=hook_error:RuntimeError" in caplog.text and "synthetic" not in caplog.text
    assert _labels(conn, oid) == [("useful", "👍", "reaction")] and p.calls == []

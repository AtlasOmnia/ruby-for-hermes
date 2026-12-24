"""#43 round 2: approvals through the main assistant, followed to the grant ruby-hands checks.

Synthetic and offline (the ``w`` world of ``test_relay_assistant``: a temporary Hermes root with Ruby's profile, an
invented assistant profile ``aide`` and an invented ``ruby-hands`` workspace). A judged offer that would change
something goes through the relay only while the user has allowed approvals through the assistant; the confirmed
person's ``go`` then takes Telegram's own path (``feedback.record_text_feedback`` -> ``acting`` -> ``issuer``) and the
grant it writes is checked by the real Hands authority against the ``hands.json`` the Controls step wrote. No network,
chat or real profile.
"""
from __future__ import annotations

import json
from datetime import timedelta

import pytest

from acting_helpers import incoming, queue_dirs, respond
from send_helpers import Boom
from test_relay_assistant import CHAT, OK, OTHER, ROUND2, TEXT, Aide, _route, _send, set_up, w  # noqa: F401
from ruby import acting, commitments, host_relay as hr, native_offers, relay_assistant as ra, relay_setup, sender, store
from ruby.hands import authority

TYPE = "todoist.reschedule"
PLAN = [{"id": "101", "seen": "0123456789abcdef", "due_date": "2026-12-16"}]
TELEGRAM = {"chat_id": "424242", "user_ids": ["424242"]}        # the user's own Telegram entry, written by them


@pytest.fixture
def hands(w):
    ws = w.root / "profiles" / "ruby-hands" / "workspace"
    queue_dirs(ws / "queue")
    (ws / "hands-manifest.json").write_text("{}")
    (ws / "hands.json").write_text(json.dumps({"grant_source": TELEGRAM}))
    (ws / "hands.json").chmod(0o600)
    return ws


def hands_doc(ws):
    return json.loads((ws / "hands.json").read_text())


def allow(w, on=True):
    pv = relay_setup.command(w.data, {"op": "approvals", "on": on}, now=w.clock())
    return relay_setup.command(w.data, {"op": "approvals", "on": on, "confirm": pv["confirm"]}, now=w.clock())


def proposal_offer(w, text=TEXT + " Reply go and I'll move it to Wednesday (undo within 24 h)."):
    oid = store.create_offer(w.conn, tag=store.next_offer_tag(w.conn), lane="personal", item_ref="todoist:101",
                             text=text, now=w.clock(), band="weekday", kind="offer", shadow=False,
                             expires_at=w.clock() + timedelta(hours=3))
    acting.create_proposal(w.conn, kind="judge", action_type=TYPE, level="ask", plan=PLAN, origin_lane="personal",
                           offer_id=oid, now=w.clock(), reason_ref="todoist:101", evidence_sources=["todoist"])
    out = sender.deliver_offer(w.conn, oid, data=w.data, now=w.clock(), transport=Boom(), revalidate=OK,
                               work_taint=False, channel_binding=hr.route(w.data))
    return oid, out


def status(w):
    return w.conn.execute("SELECT status FROM proposals ORDER BY id DESC LIMIT 1").fetchone()[0]


def queue(ws):
    return ws / "queue"


def executor_check(ws, now):
    """What the ruby-hands executor does before any write: its own config, then the exact grant for the request."""
    from ruby.hands import executor
    cfg = executor.load_config(ws)
    (doc,) = incoming(queue(ws))
    return cfg, doc, authority.authorize(queue(ws), doc, now, source_cfg=cfg["grant_source"], stop=None)


# ---------------------------------------------------------------- off by default; an older relay unchanged

def test_approvals_are_off_by_default_and_a_change_is_not_offered_through_the_assistant(w, hands):
    set_up(w)
    st = relay_setup.command(w.data, {"op": "status"}, now=w.clock())["relay"]
    assert st["approvals"] == "off" and st["approvals_blocked"] is None
    assert native_offers.approvals(w.conn, hr.route(w.data)) == "plain"
    oid, out = proposal_offer(w)
    assert out == "refused:native:proposal" and w.aide.deliver() == []
    assert hands_doc(hands) == {"grant_source": TELEGRAM}           # nothing written to ruby-hands


def test_an_older_relay_without_a_confirmed_person_behaves_exactly_as_before(w, hands):
    from test_relay_assistant import enable_plugin_files
    enable_plugin_files(w.aide_home)
    digest = ra.chat_digest("telegram", CHAT)        # the terminal-only relay of base-33 (``rubyctl relay enable``)
    hr.enable(w.data, host="aide", platform="telegram", target_sha256=digest, now=w.clock(),
              confirm=hr.enable(w.data, host="aide", platform="telegram", target_sha256=digest,
                                now=w.clock())["confirm_relay"])
    r = hr.route(w.data)
    assert native_offers.approvals(w.conn, r) == "legacy" and ra.approvals_ready(w.data) is None
    oid, out = proposal_offer(w)
    assert out == "refused:native:proposal"                         # proposals are not handed over
    with pytest.raises(relay_setup.SetupError, match="relay:not_bound"):
        relay_setup.command(w.data, {"op": "approvals", "on": True}, now=w.clock())
    plain = store.create_offer(w.conn, tag=store.next_offer_tag(w.conn), lane="personal", item_ref="tasks:1",
                               text=TEXT, now=w.clock(), band="weekday", kind="offer", shadow=False,
                               expires_at=w.clock() + timedelta(hours=3))
    sender.deliver_offer(w.conn, plain, data=w.data, now=w.clock(), transport=Boom(), revalidate=OK,
                         work_taint=False, channel_binding=r)
    (h,) = hr.take(w.conn, data=w.data, now=w.clock(), generation=hr.status(w.data)["generation"])
    hr.confirm(w.conn, data=w.data, now=w.clock(), ref=h["ref"], message_ids=["555"])
    assert hr.feedback(w.conn, data=w.data, now=w.clock(), reply_to="555", inbound_id="556",
                       text="go")["result"] == "no_authority"
    assert ra.poll(w.conn, data=w.data, now=w.clock(), profile="aide")["mode"] == "off" if ROUND2 else True
    assert incoming(queue(hands)) == []


# ---------------------------------------------------------------- allowing approvals, then the whole path

def test_allowing_approvals_writes_one_separate_entry_and_go_reaches_the_hands_grant_check(w, hands):
    set_up(w)
    pv = relay_setup.command(w.data, {"op": "approvals", "on": True}, now=w.clock())
    assert "Sam can then approve" in pv["says"] and hands_doc(hands) == {"grant_source": TELEGRAM}   # preview only
    with pytest.raises(relay_setup.SetupError, match="relay:confirm_changed"):
        relay_setup.command(w.data, {"op": "approvals", "on": True, "confirm": "0" * 12}, now=w.clock())
    assert allow(w) == {"approvals": "on"}
    src = hands_doc(hands)["grant_source"]
    assert src[0] == TELEGRAM and len(src) == 2                      # the user's own entry is untouched
    entry = src[1]
    assert entry["chat_id"].startswith("imsg:") and entry["user_ids"][0].startswith("imsg:")
    assert CHAT not in json.dumps(entry) and entry["chat_id"] != TELEGRAM["chat_id"]   # never another chat's ids
    oid, out = proposal_offer(w)
    assert out == "unconfirmed"
    mid, = w.aide.deliver()
    assert w.aide.sent[-1].endswith("(undo within 24 h).")
    got = w.aide.say("go", reply_to=mid)
    assert got["owner"] == "ruby" and got["result"] == "handled"
    assert status(w) == "requested"
    cfg, doc, ok = executor_check(hands, w.clock())
    assert ok == (True, "ok")                                       # the executor accepts exactly this grant
    (gid,) = [r[0] for r in w.conn.execute("SELECT grant_id FROM grants_issued")]
    assert gid
    # the same grant source against only the user's Telegram entry would be refused: no other chat's grant is reused
    grant = json.loads(next((queue(hands) / "grants" / "used").glob("*.json")).read_text())
    assert grant["source"]["chat_id"] == entry["chat_id"] and grant["source"]["user_id"] == entry["user_ids"][0]
    assert authority.validate_grant(queue(hands) / "grants" / "x.json", {**grant}, doc, w.clock(),
                                    source_cfg=TELEGRAM, stop=None) in ("grant:malformed", "grant:source")
    # the confirmation goes out as a Ruby message through the assistant; "undo" to it is tied to the proposal
    conf, = w.aide.deliver()
    assert w.aide.sent[-1] == acting.APPLY_CONFIRM["requested"]
    early = w.aide.say("undo", reply_to=conf)
    assert early["owner"] == "ruby" and early["result"] == "handled"
    assert w.aide.deliver() == [] or w.aide.sent[-1] == acting.UNDO_EARLY


def test_the_outcome_report_comes_back_through_the_assistant_and_undo_works_there(w, hands):
    set_up(w)
    allow(w)
    oid, _ = proposal_offer(w)
    mid, = w.aide.deliver()
    w.aide.say("go", reply_to=mid)
    w.aide.deliver()                                                   # the "doing it now" confirmation
    (doc,) = incoming(queue(hands))
    respond(queue(hands), doc["request_id"], undo_token="u" + "a" * 31, now=w.clock())
    from ruby import paths
    w.clock.now += timedelta(hours=2)                                  # the same spacing as any message
    got = acting.collect(w.conn, w.data, paths.load_config(w.data), w.clock(), transport=Boom())
    assert got["executed"] == 1 and got["reports"] == 1
    rep, = w.aide.deliver()
    assert w.aide.sent[-1].startswith("Applied:") and "undo" in w.aide.sent[-1]
    got = w.aide.say("undo", reply_to=rep)
    assert got["owner"] == "ruby" and got["result"] == "handled"
    assert status(w) == "undo_requested"


def test_turning_approvals_or_the_relay_off_removes_exactly_its_entry(w, hands):
    set_up(w)
    allow(w)
    assert len(hands_doc(hands)["grant_source"]) == 2
    out = allow(w, on=False)
    assert out == {"approvals": "off", "hands_entry_removed": True}
    assert hands_doc(hands) == {"grant_source": TELEGRAM}           # back to the user's own entry, unchanged
    oid, res = proposal_offer(w)
    assert res == "refused:native:proposal"
    allow(w)
    pv = relay_setup.command(w.data, {"op": "off"}, now=w.clock())
    out = relay_setup.command(w.data, {"op": "off", "confirm": pv["confirm"]}, now=w.clock())
    assert out["hands_entry_removed"] is True and hands_doc(hands) == {"grant_source": TELEGRAM}
    assert ra.approvals_ready(w.data) is None and not (w.data / ra.MARKER).exists()


def test_without_ruby_hands_or_with_two_entries_approvals_are_not_offered(w):
    set_up(w)
    assert relay_setup.command(w.data, {"op": "status"}, now=w.clock())["relay"]["approvals_blocked"] == \
        "relay:hands_not_installed"
    ws = w.root / "profiles" / "ruby-hands" / "workspace"
    queue_dirs(ws / "queue")
    (ws / "hands-manifest.json").write_text("{}")
    two = [TELEGRAM, {"chat_id": "imsg:" + "a" * 32, "user_ids": ["imsg:" + "b" * 32]}]
    (ws / "hands.json").write_text(json.dumps({"grant_source": two}))
    with pytest.raises(relay_setup.SetupError, match="relay:hands_sources_full"):
        relay_setup.command(w.data, {"op": "approvals", "on": True}, now=w.clock())
    assert json.loads((ws / "hands.json").read_text()) == {"grant_source": two}


def test_an_entry_removed_from_hands_by_hand_stops_approvals_and_lapses_a_waiting_handoff(w, hands):
    set_up(w)
    allow(w)
    oid, out = proposal_offer(w)
    assert out == "unconfirmed"                                        # handed off, not taken yet
    (hands / "hands.json").write_text(json.dumps({"grant_source": TELEGRAM}))
    assert relay_setup.command(w.data, {"op": "status"}, now=w.clock())["relay"]["approvals"] == "hands_missing"
    assert w.aide.deliver() == []                                      # re-checked right before the handoff
    assert w.conn.execute("SELECT status, error FROM deliveries WHERE offer_id = ?", (oid,)).fetchone()[:] == \
        ("not_sent", "native:no_approval")


# ---------------------------------------------------------------- who may approve

@pytest.mark.parametrize("kw,result", [
    (dict(user=OTHER, name="Pat"), "not_owner"),
    (dict(chat_type="group", chat="-1007"), None),
    (dict(is_bot=True), "assistant_message"),
    (dict(forwarded=True), "not_direct"),
    (dict(edited=True), "not_direct"),
    (dict(sent_at="late"), "too_late"),
])
@pytest.mark.parametrize("quoted", [True, False])
def test_go_from_anyone_else_a_group_the_assistant_a_forward_an_edit_or_a_late_update_approves_nothing(
        w, hands, kw, result, quoted):
    set_up(w)
    allow(w)
    oid, _ = proposal_offer(w)
    mid, = w.aide.deliver()
    kw = dict(kw)
    if kw.get("sent_at") == "late":
        kw = dict(sent_at=w.clock() - timedelta(minutes=40))
    got = w.aide.say("go", reply_to=mid if quoted else None, **kw)
    assert status(w) == "offered" and incoming(queue(hands)) == []
    if result is not None and quoted:
        assert got["result"] == result
    assert w.conn.execute("SELECT COUNT(*) FROM grants_issued").fetchone()[0] == 0


def test_an_unquoted_go_is_rubys_only_while_the_change_is_the_one_waiting_message_and_counts_once(w, hands):
    set_up(w)
    allow(w)
    oid, _ = proposal_offer(w)
    mid, = w.aide.deliver()
    assert w.aide.poll()["unquoted"] == ["do it", "go"]
    got = w.aide.say("go", mid="901")
    assert got["owner"] == "ruby" and status(w) == "requested"
    again = w.aide.say("go", mid="901")                                # the same update delivered again
    assert again["result"] == "replay" and len(incoming(queue(hands))) == 1


def test_a_waiting_change_and_a_waiting_question_make_an_unquoted_go_the_assistants(w, hands):
    from ruby import questions
    set_up(w)
    allow(w)
    proposal_offer(w)
    w.aide.deliver()
    q = store.create_offer(w.conn, tag=store.next_offer_tag(w.conn), lane="personal", item_ref="tasks:2",
                           text="Is the library open on Sunday?", now=w.clock(), band="weekday", kind="question",
                           shadow=False, expires_at=w.clock() + timedelta(hours=3))
    questions.record_asked(w.conn, offer_id=q, text="Is the library open on Sunday?", item_ref="tasks:2",
                           lane="personal", category="routine", topic="library", shadow=False, now=w.clock())
    sender.deliver_offer(w.conn, q, data=w.data, now=w.clock(), transport=Boom(), revalidate=OK, work_taint=False,
                         channel_binding=hr.route(w.data))
    w.aide.deliver()
    assert w.aide.poll()["unquoted"] == []
    assert w.aide.say("go")["owner"] == "assistant" and status(w) == "offered"


def test_hold_refuses_go_as_on_telegram(w, hands):
    from ruby import paths
    set_up(w)
    allow(w)
    proposal_offer(w)
    mid, = w.aide.deliver()
    paths.hold_path(w.data).write_text("phone stop")
    got = w.aide.say("go", reply_to=mid)
    assert got["owner"] == "ruby" and incoming(queue(hands)) == [] and status(w) == "offered"


def test_a_stop_after_the_suggestion_voids_go_as_on_telegram(w, hands):
    from ruby import phone
    set_up(w)
    allow(w)
    proposal_offer(w)
    mid, = w.aide.deliver()
    w.clock.now += timedelta(minutes=1)
    phone.write_stop(w.data, command="stop", now=w.clock(), source={"chat_id": "424242", "message_id": "5",
                                                                    "user_id": "424242"})
    w.clock.now += timedelta(minutes=1)
    got = w.aide.say("go", reply_to=mid)
    assert got["owner"] == "ruby" and incoming(queue(hands)) == [] and status(w) != "requested"
    assert w.conn.execute("SELECT COUNT(*) FROM grants_issued").fetchone()[0] == 0


# ---------------------------------------------------------------- the user's own words, long messages, profiles

def test_done_and_later_do_what_they_do_on_telegram(w, hands):
    set_up(w)
    oid = store.create_offer(w.conn, tag=store.next_offer_tag(w.conn), lane="personal", item_ref="tasks:7",
                             text=f"Water the plants today. {commitments.ASK_LINE}", now=w.clock(), band="weekday",
                             kind="offer", shadow=False, expires_at=w.clock() + timedelta(hours=3))
    commitments.record_asked(w.conn, offer_id=oid, item_ref="tasks:7", lane="personal", shadow=False, now=w.clock())
    sender.deliver_offer(w.conn, oid, data=w.data, now=w.clock(), transport=Boom(), revalidate=OK,
                         work_taint=False, channel_binding=hr.route(w.data))
    mid, = w.aide.deliver()
    got = w.aide.say("later", reply_to=mid)
    assert got["owner"] == "ruby"
    assert w.conn.execute("SELECT state FROM commitments WHERE offer_id = ?", (oid,)).fetchone()[0] != "asked"
    other = store.create_offer(w.conn, tag=store.next_offer_tag(w.conn), lane="personal", item_ref="tasks:8",
                               text="Call the plumber about the sink.", now=w.clock(), band="weekday", kind="offer",
                               shadow=False, expires_at=w.clock() + timedelta(hours=3))
    sender.deliver_offer(w.conn, other, data=w.data, now=w.clock(), transport=Boom(), revalidate=OK,
                         work_taint=False, channel_binding=hr.route(w.data))
    mid2, = w.aide.deliver()
    assert w.aide.say("done", reply_to=mid2)["owner"] == "ruby"
    assert w.conn.execute("SELECT state FROM handling WHERE item_ref = ?", ("tasks:8",)).fetchone()[0] == "done"


def test_a_reply_to_any_piece_of_a_split_message_is_rubys(w, hands):
    set_up(w)
    oid = store.create_offer(w.conn, tag=store.next_offer_tag(w.conn), lane="personal", item_ref="tasks:1",
                             text=TEXT, now=w.clock(), band="weekday", kind="offer", shadow=False,
                             expires_at=w.clock() + timedelta(hours=3))
    sender.deliver_offer(w.conn, oid, data=w.data, now=w.clock(), transport=Boom(), revalidate=OK,
                         work_taint=False, channel_binding=hr.route(w.data))
    first, = w.aide.deliver(pieces=3)
    last = str(int(first) + 2)
    assert last in w.aide.poll()["anchors"]
    got = w.aide.say("👍", reply_to=last)
    assert got["owner"] == "ruby" and got["result"] == "label"


def test_a_send_that_failed_after_a_piece_landed_stays_unknown_and_a_reply_to_that_piece_acts_on_nothing(w, hands):
    set_up(w)
    allow(w)
    oid, _ = proposal_offer(w)
    (h,) = w.aide.poll()["handoffs"]
    ra.record_unknown(w.data, now=w.clock(), ref=h["ref"], message_ids=["9100"])
    assert "9100" in w.aide.poll()["anchors"]
    got = w.aide.say("go", reply_to="9100")
    assert got["owner"] == "ruby" and got["result"] == "unknown_delivery" and got["reply"] == "Ruby: " + ra.UNKNOWN_PIECE
    assert status(w) == "offered" and incoming(queue(hands)) == []
    assert w.conn.execute("SELECT status FROM deliveries WHERE offer_id = ?", (oid,)).fetchone()[0] == "unconfirmed"
    assert w.aide.poll()["handoffs"] == []                             # never handed over again


def test_only_the_chosen_assistant_profile_is_handed_anything_and_its_chat_only_is_rubys(w, hands):
    set_up(w)
    other = Aide(w.data, w.clock, profile="helper")
    oid = store.create_offer(w.conn, tag=store.next_offer_tag(w.conn), lane="personal", item_ref="tasks:1",
                             text=TEXT, now=w.clock(), band="weekday", kind="offer", shadow=False,
                             expires_at=w.clock() + timedelta(hours=3))
    sender.deliver_offer(w.conn, oid, data=w.data, now=w.clock(), transport=Boom(), revalidate=OK,
                         work_taint=False, channel_binding=hr.route(w.data))
    doc = other.poll()
    assert doc["mode"] == "other" and doc["handoffs"] == [] and doc["anchors"] == []
    mid, = w.aide.deliver()
    got = other.say("👍", reply_to=mid)                                  # same chat and message ids, other profile
    assert got["owner"] == "assistant" and got["result"] == "other_chat"
    assert w.conn.execute("SELECT COUNT(*) FROM feedback").fetchone()[0] == 0


def test_max_supports_reset_is_offered_through_the_assistant_only_while_approvals_are_on(w, hands, monkeypatch):
    set_up(w)
    res = _send(w, _route(w, monkeypatch, lambda a: a.deliver(store_too=False)), ref="support:reset:1")
    assert res.state == "held" and res.reason == "channel:not_sent"    # numbered choices that could not be approved
    allow(w)
    res = _send(w, _route(w, monkeypatch, lambda a: a.deliver(store_too=False)), ref="support:reset:2")
    assert res.confirmed


def test_a_relay_grant_source_is_used_only_on_the_relay_transport(w, hands, monkeypatch):
    from ruby import feedback
    seen = []
    monkeypatch.setattr(acting, "apply_by_message", lambda conn, chat, mid, now, source: seen.append(source) or None)
    b = {"chat_sha256": "c" * 64, "owner_sha256": "d" * 64, "generation": 1}
    src = ra.relay_source(b, "901")
    for transport in ("telegram", "native:relay_telegram"):
        feedback.record_text_feedback(w.conn, home_chat_id="424242", chat_id="424242", chat_type="dm", from_bot=False,
                                      reply_to_message_id="77", text="go", now=w.clock(), sender_id="424242",
                                      allowed_users={"424242"}, message_id="901", transport=transport,
                                      relay_source=src)
    assert seen[0] != src and seen[0]["chat_id"] == "424242"          # Telegram: its own source, never the relay's
    assert seen[1] == src


def test_the_local_entry_answers_only_the_chosen_assistant_profile(w, hands, monkeypatch):
    from ruby import relay_cli
    set_up(w)
    monkeypatch.setattr(relay_cli, "_data", lambda: w.data)
    monkeypatch.setattr(relay_cli, "_now", w.clock)
    oid = store.create_offer(w.conn, tag=store.next_offer_tag(w.conn), lane="personal", item_ref="tasks:1",
                             text=TEXT, now=w.clock(), band="weekday", kind="offer", shadow=False,
                             expires_at=w.clock() + timedelta(hours=3))
    sender.deliver_offer(w.conn, oid, data=w.data, now=w.clock(), transport=Boom(), revalidate=OK,
                         work_taint=False, channel_binding=hr.route(w.data))
    (h,) = w.aide.poll()["handoffs"]
    for op, extra in (("confirm", {"message_ids": ["9100"]}), ("decline", {"reason": "late"}),
                      ("unknown", {"message_ids": ["9100"]})):
        assert relay_cli.run(op, {"profile": "helper", "ref": h["ref"], **extra}) == {"error": "other_profile"}
    assert w.conn.execute("SELECT status FROM deliveries WHERE offer_id = ?", (oid,)).fetchone()[0] == "unconfirmed"
    assert relay_cli.run("confirm", {"profile": "aide", "ref": h["ref"], "message_ids": ["9100"]})["state"] \
        == "confirmed"

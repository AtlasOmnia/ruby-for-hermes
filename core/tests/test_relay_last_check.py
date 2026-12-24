"""#43 review (revB3 R1, R2): after the destination proof (a service read that can take seconds) and directly before
the first request that can post, the ``ruby_relay`` plugin asks Ruby once more about the one taken message
(``relay_cli check``): the same profile, relay generation, selection and binding (or pairing); taken and not settled;
no HOLD, no STOP since it was taken; Ruby's mode and the approvals in force at the take unchanged; ``deliver_by`` at
least ``SEND_MARGIN`` away. Any no, error or no answer: declined, known not sent, never tried again. The plugin then
checks ``deliver_by`` itself and sends. Prove, then ask, then send, for every kind: offers, day-plan / support texts,
confirmations and the pairing test message. A send Ruby cleared in time is judged by that clearance when its receipt
comes late (this plugin only); the terminal relay keeps its rule. A pause that lands after the send has started stays
recorded as before. Invented ids only; no network, chat or profile."""
from __future__ import annotations

import json
from datetime import datetime, timedelta

import pytest

from test_relay_assistant import CHAT, Boom, _offline, enable_plugin_files, handoff, set_up, w  # noqa: F401
from test_relay_proof import plugin
from test_relay_calendar import cal  # noqa: F401  (fixture)
from test_dayplan_live import queues  # noqa: F401  (fixture)
from ruby import controls, host_relay as hr, paths, phone, relay_assistant as ra, relay_cli, relay_setup, sender

PRIVATE = {"chat": {"id": int(CHAT), "type": "private"}}


def wire(w, monkeypatch, mod, during=None):
    """The plugin in process: its Ruby calls go to the real ``relay_cli.run`` at the synthetic clock, the service's
    answers are ``PRIVATE`` (``during`` runs while the service answers, before the answer), the send is a double.
    Returns the order of steps and the sends."""
    steps, sent = [], []
    monkeypatch.setenv("HERMES_HOME", str(w.ruby))
    monkeypatch.delenv("RUBY_DATA", raising=False)

    def call(_ruby, op, payload):
        steps.append(op)
        monkeypatch.setenv("RUBY_NOW", w.clock().isoformat())
        try:
            return relay_cli.run(op, {**payload, "profile": "aide"})
        except ValueError as exc:
            return {"error": str(exc)}

    def facts(platform, chat):
        steps.append("proof")
        if during is not None:
            during()
        return PRIVATE

    def send(platform, chat, text):
        steps.append("send")
        sent.append(text)
        return "sent", [f"m{len(sent)}"]
    monkeypatch.setattr(mod, "_call", call)
    monkeypatch.setattr(mod, "_late", lambda value: datetime.fromisoformat(value) <= w.clock())
    mod.SENDER, mod.FACTS = send, facts
    return steps, sent


def row(w, oid):
    return dict(w.conn.execute("SELECT status, error FROM deliveries WHERE offer_id = ?", (oid,)).fetchone())


def refused(w):
    return relay_setup.command(w.data, {"op": "status"}, now=w.clock())["relay"]["refused"]


def test_prove_then_ask_then_send_and_the_clearance_is_recorded(w, monkeypatch):
    set_up(w)
    mod = plugin()
    steps, sent = wire(w, monkeypatch, mod)
    oid, _ = handoff(w, text="Your invented elm appointment is tomorrow.")
    assert mod._deliver(w.aide_home, w.ruby) == [("delivery:1", "sent")]
    assert steps == ["poll", "proof", "check", "send", "confirm"]
    assert row(w, oid) == {"status": "confirmed", "error": hr.CONFIRMED}
    assert ra.cleared_at(w.data, "delivery:1") == w.clock()


def _pause():
    def go(w):
        assert controls.control(w.data, "pause_1h", now=w.clock())["outcome"] == "hold_set"
    return go, "held"


def _stop():
    def go(w):          # a STOP on its own (no HOLD beside it): what was taken before it is void
        phone.write_stop(w.data, command="stop", now=w.clock(), source={"chat_id": "ui", "message_id": "0",
                                                                         "user_id": "ui"}, by="ui")
    return go, "stopped"


def _mode():
    def go(w):
        paths.set_mode(w.data, "shadow", by="t", now=w.clock())
    return go, "mode_changed"


def _expiry():
    def go(w):          # the proof took long enough that the send would no longer fit before deliver_by
        w.clock.now += hr.DELIVER_WINDOW - ra.SEND_MARGIN + timedelta(seconds=1)
    return go, "late"


@pytest.mark.parametrize("change", [_pause, _stop, _mode, _expiry], ids=["pause", "stop", "mode", "expiry"])
def test_a_change_during_the_proof_declines_the_offer_before_any_send(w, monkeypatch, change):
    set_up(w)
    mod = plugin()
    go, reason = change()
    steps, sent = wire(w, monkeypatch, mod, during=lambda: go(w))
    oid, _ = handoff(w, text="Your invented elm appointment is tomorrow.")
    assert mod._deliver(w.aide_home, w.ruby) == [("delivery:1", "not_sent")]
    assert sent == [] and "send" not in steps and steps[-1] == "check"
    assert row(w, oid) == {"status": "not_sent", "error": "relay:declined:" + reason}
    assert ra.cleared_at(w.data, "delivery:1") is None and "confirm" not in steps     # no receipt, no safety stop
    assert refused(w) == ("late" if reason == "late" else None)


def test_expiry_during_the_proof_is_shown_in_controls_and_never_stops_ruby(w, monkeypatch):
    set_up(w)
    mod = plugin()
    go, _ = _expiry()
    wire(w, monkeypatch, mod, during=lambda: go(w))
    handoff(w)
    mod._deliver(w.aide_home, w.ruby)
    assert refused(w) == "late" and not paths.hold_path(w.data).exists()


def test_turning_the_relay_off_during_the_proof_sends_nothing(w, monkeypatch):
    set_up(w)
    mod = plugin()

    def off():
        pv = relay_setup.command(w.data, {"op": "off"}, now=w.clock())
        assert relay_setup.command(w.data, {"op": "off", "confirm": pv["confirm"]}, now=w.clock())["off"] is True
    steps, sent = wire(w, monkeypatch, mod, during=off)
    oid, _ = handoff(w)
    assert mod._deliver(w.aide_home, w.ruby) == [("delivery:1", "not_sent")]
    assert sent == [] and steps[-2:] == ["check", "decline"]      # no answer from Ruby: declined, never sent
    assert row(w, oid)["status"] != "confirmed"


@pytest.mark.parametrize("answer", [{"error": "unknown_command"}, {"error": "timeout"}, {"ok": "yes"}, {}])
def test_no_clear_yes_from_ruby_is_a_decline_and_no_second_attempt(w, monkeypatch, answer):
    """An older Ruby without ``check``, a child that timed out, or anything but ``ok: true``: never sent."""
    set_up(w)
    mod = plugin()
    steps, sent = wire(w, monkeypatch, mod)
    real = mod._call
    monkeypatch.setattr(mod, "_call", lambda ruby, op, payload: (steps.append(op) or dict(answer)) if op == "check"
                        else real(ruby, op, payload))
    oid, _ = handoff(w)
    assert mod._deliver(w.aide_home, w.ruby) == [("delivery:1", "not_sent")]
    assert sent == []
    if "error" in answer:
        assert row(w, oid) == {"status": "not_sent", "error": "relay:declined:check_failed"}
        assert refused(w) == "check_failed"
    assert mod._deliver(w.aide_home, w.ruby) == []                     # never handed over again


def test_the_plugin_checks_deliver_by_itself_after_rubys_answer(w, monkeypatch):
    set_up(w)
    mod = plugin()
    steps, sent = wire(w, monkeypatch, mod)
    real = mod._call

    def call(ruby, op, payload):
        out = real(ruby, op, payload)
        if op == "check":            # Ruby said yes, then the answer took until just inside the margin
            w.clock.now += hr.DELIVER_WINDOW - timedelta(seconds=mod.SEND_MARGIN - 1)
        return out
    monkeypatch.setattr(mod, "_call", call)
    oid, _ = handoff(w)
    assert mod._deliver(w.aide_home, w.ruby) == [("delivery:1", "not_sent")]
    assert sent == [] and row(w, oid) == {"status": "not_sent", "error": "relay:declined:late"}


def test_the_margins_agree():
    assert plugin().SEND_MARGIN == ra.SEND_MARGIN.total_seconds()


def test_a_receipt_after_deliver_by_of_a_send_cleared_in_time_is_not_late_for_this_plugin_only(w, monkeypatch):
    set_up(w)
    mod = plugin()
    steps, sent = wire(w, monkeypatch, mod)
    real_send = mod.SENDER

    def slow(platform, chat, text):  # cleared and started in time, the service's answer came after deliver_by
        w.clock.now += hr.DELIVER_WINDOW
        return real_send(platform, chat, text)
    mod.SENDER = slow
    oid, _ = handoff(w)
    assert mod._deliver(w.aide_home, w.ruby) == [("delivery:1", "sent")]
    assert row(w, oid) == {"status": "confirmed", "error": hr.CONFIRMED}
    assert not paths.hold_path(w.data).exists()
    # the terminal relay's rule is unchanged: a late receipt there is late and stops Ruby
    oid2, _ = handoff(w, text="Your invented ash appointment is tomorrow.")
    h, = ra.poll(w.conn, data=w.data, now=w.clock(), profile="aide")["handoffs"]
    w.clock.now += hr.DELIVER_WINDOW
    assert hr.confirm(w.conn, data=w.data, now=w.clock(), ref=h["ref"], message_ids=["t1"])["safety_stop"] == \
        "relay_late"
    assert row(w, oid2) == {"status": "confirmed", "error": hr.CONFIRMED_LATE}


def test_a_pause_after_the_send_started_stays_recorded_as_before(w, monkeypatch):
    set_up(w)
    mod = plugin()
    steps, sent = wire(w, monkeypatch, mod)
    real_send = mod.SENDER

    def paused(platform, chat, text):
        out = real_send(platform, chat, text)
        controls.control(w.data, "pause_1h", now=w.clock())
        return out
    mod.SENDER = paused
    oid, _ = handoff(w)
    assert mod._deliver(w.aide_home, w.ruby) == [("delivery:1", "sent")]
    assert row(w, oid) == {"status": "confirmed", "error": hr.CONFIRMED_HELD}


def _text_route(w, monkeypatch, mod):
    def step(_seconds):
        w.clock.now += timedelta(seconds=0.5)
        mod._deliver(w.aide_home, w.ruby)
    monkeypatch.setattr(ra, "_pause", step)
    return ra.text_route(w.data)


@pytest.mark.parametrize("change", [_pause, _stop, _mode], ids=["pause", "stop", "mode"])
def test_day_plan_and_support_texts_are_asked_about_too(w, monkeypatch, change):
    set_up(w)
    mod = plugin()
    go, reason = change()
    hit = []
    steps, sent = wire(w, monkeypatch, mod, during=lambda: hit or (hit.append(1), go(w)))
    res = sender.send_on_route(_text_route(w, monkeypatch, mod), "Did the invented library run happen?", Boom(),
                               work=False, now=w.clock(), data=w.data, ref="support:checkin:1", conn=w.conn)
    assert sent == [] and not res.confirmed and res.state == "held"     # known not sent
    lconn = ra._ledger(w.data)
    try:
        assert [tuple(r) for r in lconn.execute("SELECT state, reason FROM texts WHERE kind = 'text'")] == \
            [("declined", "relay:declined:" + reason)]
    finally:
        lconn.close()


def test_an_undo_confirmation_text_is_asked_about_too(w, monkeypatch):
    set_up(w)
    mod = plugin()
    go, _ = _pause()
    steps, sent = wire(w, monkeypatch, mod, during=lambda: go(w))
    lconn = ra._ledger(w.data)
    try:          # what ``_confirm`` queues for a "doing it now" confirmation that offers an undo
        lconn.execute("INSERT INTO texts(ref, kind, generation, text, created_at, deliver_by, state) VALUES "
                      "('confirm:invented', 'confirm', ?, 'Doing it now.', ?, ?, 'pending')",
                      (hr._read(w.data)["generation"], ra._iso(w.clock()), ra._iso(w.clock() + ra.TEXT_WAIT)))
    finally:
        lconn.close()
    assert [o for _, o in mod._deliver(w.aide_home, w.ruby)] == ["not_sent"] and sent == []


def test_the_pairing_test_message_is_asked_about_too(w, monkeypatch):
    enable_plugin_files(w.aide_home)
    relay_setup.command(w.data, {"op": "pair", "profile": "aide", "platform": "telegram",
                                 "chat": ra.chat_digest("telegram", CHAT)}, now=w.clock())
    mod = plugin()
    go, _ = _pause()
    steps, sent = wire(w, monkeypatch, mod, during=lambda: go(w))
    assert [o for _, o in mod._deliver(w.aide_home, w.ruby)] == ["not_sent"] and sent == []
    assert steps == ["poll", "proof", "check"]
    assert relay_setup.command(w.data, {"op": "status"}, now=w.clock())["pairing"]["test"] == "not_sent"


def test_a_settled_text_is_not_sent_and_not_declined_again(w, monkeypatch):
    set_up(w)
    mod = plugin()
    steps, sent = wire(w, monkeypatch, mod)
    lconn = ra._ledger(w.data)
    try:
        lconn.execute("INSERT INTO texts(ref, kind, generation, text, created_at, deliver_by, state) VALUES "
                      "('support:x', 'text', ?, 'Invented.', ?, ?, 'pending')",
                      (hr._read(w.data)["generation"], ra._iso(w.clock()), ra._iso(w.clock() + ra.TEXT_WAIT)))
    finally:
        lconn.close()
    real = mod._call

    def call(ruby, op, payload):
        if op == "check":          # the text lapsed meanwhile (Ruby's own sweep)
            lc = ra._ledger(w.data)
            try:
                lc.execute("UPDATE texts SET state = 'unconfirmed' WHERE ref = 'support:x'")
            finally:
                lc.close()
        return real(ruby, op, payload)
    monkeypatch.setattr(mod, "_call", call)
    assert [o for _, o in mod._deliver(w.aide_home, w.ruby)] == ["not_sent"]
    assert sent == [] and steps[-1] == "check"


def test_a_check_for_a_ref_never_handed_over_or_for_another_profile_refuses(w):
    set_up(w)
    handoff(w)
    assert ra.check(w.conn, data=w.data, now=w.clock(), profile="aide", ref="delivery:1") == \
        {"ok": False, "ref": "delivery:1", "reason": "not_handed"}               # and it stays pending
    h, = ra.poll(w.conn, data=w.data, now=w.clock(), profile="aide")["handoffs"]
    assert ra.check(w.conn, data=w.data, now=w.clock(), profile="other", ref=h["ref"])["reason"] == "changed"
    with pytest.raises(hr.RelayError):
        ra.check(w.conn, data=w.data, now=w.clock(), profile="aide", ref="../x")


def test_approvals_stopped_during_the_proof_decline_what_was_handed_while_they_were_on(cal, monkeypatch):
    from types import SimpleNamespace
    from test_relay_calendar import allow, stop_approvals
    allow(cal)
    assert ra.approvals_ready(cal.data) is True and ra.calendar_ready(cal.data) is True
    w = SimpleNamespace(ruby=cal.data.parent, data=cal.data, clock=cal.clock, aide_home=cal.root / "profiles" / "aide")
    mod = plugin()
    steps, sent = wire(w, monkeypatch, mod, during=lambda: stop_approvals(cal))
    lconn = ra._ledger(cal.data)
    try:          # a message that may offer a change ("go"): written while approvals were on
        lconn.execute("INSERT INTO texts(ref, kind, generation, text, created_at, deliver_by, state) VALUES "
                      "('dayplan:invented', 'text', ?, 'Invented plan. Reply go.', ?, ?, 'pending')",
                      (hr._read(cal.data)["generation"], ra._iso(cal.clock()), ra._iso(cal.clock() + ra.TEXT_WAIT)))
    finally:
        lconn.close()
    assert [o for _, o in mod._deliver(w.aide_home, w.ruby)] == ["not_sent"] and sent == []
    lconn = ra._ledger(cal.data)
    try:
        assert lconn.execute("SELECT reason FROM texts WHERE ref = 'dayplan:invented'").fetchone()[0] == \
            "relay:declined:approvals_changed"
    finally:
        lconn.close()


def _hands_only(cal):            # the ruby-hands entry gone, the calendar entry still listed
    p = cal.handq.parent / "hands.json"
    raw = json.loads(p.read_text())
    raw.pop("grant_source")
    p.write_text(json.dumps(raw))


def _calendar_only(cal):         # the calendar entry gone, the ruby-hands entry still listed
    from ruby.calendar import setup as csetup
    from test_relay_calendar import OWN
    cfg = cal.ws / "calendar.json"
    csetup.save(cfg, {**csetup.read(cfg), "grant_sources": [OWN]})


@pytest.mark.parametrize("change, ready", [(_hands_only, (False, True)), (_calendar_only, (True, False))],
                         ids=["hands_entry", "calendar_entry"])
def test_either_approvals_entry_removed_during_the_proof_declines(cal, monkeypatch, change, ready):
    from types import SimpleNamespace
    from test_relay_calendar import allow
    allow(cal)
    w = SimpleNamespace(ruby=cal.data.parent, data=cal.data, clock=cal.clock, aide_home=cal.root / "profiles" / "aide")
    mod = plugin()
    steps, sent = wire(w, monkeypatch, mod, during=lambda: change(cal))
    lconn = ra._ledger(cal.data)
    try:
        lconn.execute("INSERT INTO texts(ref, kind, generation, text, created_at, deliver_by, state) VALUES "
                      "('dayplan:invented', 'text', ?, 'Invented plan. Reply go.', ?, ?, 'pending')",
                      (hr._read(cal.data)["generation"], ra._iso(cal.clock()), ra._iso(cal.clock() + ra.TEXT_WAIT)))
    finally:
        lconn.close()
    assert [o for _, o in mod._deliver(w.aide_home, w.ruby)] == ["not_sent"] and sent == []
    assert (ra.approvals_ready(cal.data), ra.calendar_ready(cal.data)) == ready


def _host(w):                    # another selection: the relay's state names another host
    doc = hr._read(w.data)
    hr._write(w.data, {**doc, "host": "helper"})


def _owner(w):                   # the confirmed person changed
    lc = ra._ledger(w.data)
    try:
        lc.execute("UPDATE binding SET owner_sha256 = ? WHERE singleton = 1", ("0" * 64,))
    finally:
        lc.close()


def _binding_profile(w):         # the binding now belongs to another profile
    lc = ra._ledger(w.data)
    try:
        lc.execute("UPDATE binding SET profile = 'other' WHERE singleton = 1")
    finally:
        lc.close()


def _generation(w):              # a new generation, the binding moved with it
    doc = hr._read(w.data)
    hr._write(w.data, {**doc, "generation": doc["generation"] + 1})
    lc = ra._ledger(w.data)
    try:
        lc.execute("UPDATE binding SET generation = ? WHERE singleton = 1", (doc["generation"] + 1,))
    finally:
        lc.close()


def _settled(w):                 # the offer's take expired meanwhile (Ruby's own sweep), its window still on record
    hr._expire(w.conn, 1)


def _text(w):
    lconn = ra._ledger(w.data)
    try:
        lconn.execute("INSERT INTO texts(ref, kind, generation, text, created_at, deliver_by, state) VALUES "
                      "('support:y', 'text', ?, 'Invented.', ?, ?, 'pending')",
                      (hr._read(w.data)["generation"], ra._iso(w.clock()), ra._iso(w.clock() + ra.TEXT_WAIT)))
    finally:
        lconn.close()


@pytest.mark.parametrize("kind", ["offer", "text"])
@pytest.mark.parametrize("change", [_host, _owner, _binding_profile, _generation, _settled],
                         ids=["selection", "owner", "binding_profile", "generation", "settled"])
def test_a_changed_selection_binding_or_settled_offer_during_the_proof_is_never_sent(w, monkeypatch, change, kind):
    """Texts pass no offer gate, so each of these conditions is the only one that stops them."""
    if kind == "text" and change is _settled:
        pytest.skip("a settled text: test_a_settled_text_is_not_sent_and_not_declined_again")
    set_up(w)
    mod = plugin()
    steps, sent = wire(w, monkeypatch, mod, during=lambda: change(w))
    if kind == "offer":
        oid, _ = handoff(w)
    else:
        _text(w)
    assert [o for _, o in mod._deliver(w.aide_home, w.ruby)] == ["not_sent"]
    assert sent == [] and "send" not in steps
    if kind == "offer":
        assert ra.cleared_at(w.data, "delivery:1") is None and row(w, oid)["status"] != "confirmed"


def test_a_ref_handed_to_one_profile_is_not_cleared_for_another_that_now_holds_the_binding(w):
    set_up(w)
    _text(w)
    h, = ra.poll(w.conn, data=w.data, now=w.clock(), profile="aide")["handoffs"]
    _binding_profile(w)
    assert ra.check(w.conn, data=w.data, now=w.clock(), profile="other", ref=h["ref"])["ok"] is False


def test_a_new_pairing_during_the_proof_voids_the_old_test_message(w, monkeypatch):
    enable_plugin_files(w.aide_home)
    relay_setup.command(w.data, {"op": "pair", "profile": "aide", "platform": "telegram",
                                 "chat": ra.chat_digest("telegram", CHAT)}, now=w.clock())
    mod = plugin()

    def again():                 # the same chat again: a new test message replaces the one being proven
        relay_setup.command(w.data, {"op": "pair", "profile": "aide", "platform": "telegram",
                                     "chat": ra.chat_digest("telegram", CHAT)}, now=w.clock())
    steps, sent = wire(w, monkeypatch, mod, during=again)
    assert [o for _, o in mod._deliver(w.aide_home, w.ruby)] == ["not_sent"] and sent == []


@pytest.mark.parametrize("change", [_host, _binding_profile], ids=["selection", "binding_profile"])
def test_ruby_itself_refuses_a_changed_selection_or_binding_even_to_a_direct_caller(w, change):
    """``relay_cli`` already answers only the chosen profile; ``check`` does not rely on that."""
    set_up(w)
    _text(w)
    h, = ra.poll(w.conn, data=w.data, now=w.clock(), profile="aide")["handoffs"]
    change(w)
    assert ra.check(w.conn, data=w.data, now=w.clock(), profile="aide", ref=h["ref"]) == \
        {"ok": False, "ref": h["ref"], "reason": "changed", "declined": True}

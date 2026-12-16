"""Native notifications, dispatch lane (``ruby.native_offers`` + ``sender.deliver_offer(channel_binding=NativeRoute)``).

Synthetic and offline: a temporary Ruby data dir with the real store, real offers (``store.create_offer`` and one real
judged tick), the real sender gates, budget, Controls, safety stops and sweep. No Telegram, iMessage, Hermes host,
socket or live profile is used; any transport call fails the test.
"""
from __future__ import annotations

import json
import logging
import socket
import sqlite3
from datetime import timedelta
from types import SimpleNamespace

import pytest

from conftest import et
from judge_helpers import MODEL, collectors, decision, make_router, ready_script, task
from send_helpers import CHAT, TOKEN, Boom, FakeTelegram
from ruby import acting, caps, native_offers as no, paths, phone, provider_runtime, safety, sender, store, tick
from ruby.validate import Verdict

T0 = et(2026, 12, 15, 10, 0)              # Tuesday 10:00 local, inside the legacy hours
FP = "fp-0123456789abcdef"
TEXT = "Your library card renewal is due today."
OK = lambda text: Verdict(True)  # noqa: E731


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("network used")
    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)


class Selection:
    """The parent's live selection check: ``current()`` answers from ``value`` and counts its calls."""

    def __init__(self, value=True):
        self.value, self.calls = value, 0

    def __call__(self):
        self.calls += 1
        v = self.value
        return v() if callable(v) else v


@pytest.fixture
def w(data_dir, monkeypatch):
    paths.set_mode(data_dir, "pilot", by="t", now=T0 - timedelta(days=3))
    conn = store.open_store(data_dir)

    def no_creds(*a, **k):
        raise AssertionError("credentials read on the native path")
    monkeypatch.setattr(sender, "load_credentials", no_creds)
    sel = Selection()
    yield SimpleNamespace(data=data_dir, conn=conn, sel=sel, t=Boom(),
                          route=no.NativeRoute(platform="discord", fingerprint=FP, current=sel))
    conn.close()


def offer(w, text=TEXT, lane="personal", kind="offer", now=T0, expires=None, shadow=False):
    return store.create_offer(w.conn, tag=store.next_offer_tag(w.conn), lane=lane, item_ref="tasks:1", text=text,
                              now=now, band="weekday", kind=kind, shadow=shadow,
                              expires_at=expires or now + timedelta(hours=3))


def deliver(w, oid, now=T0, route=None, **kw):
    kw.setdefault("revalidate", OK)
    kw.setdefault("work_taint", False)
    return sender.deliver_offer(w.conn, oid, data=w.data, now=now, transport=w.t,
                                channel_binding=w.route if route is None else route, **kw)


def take(w, now=T0 + timedelta(minutes=5), route=None):
    return no.take_notice(w.conn, data=w.data, now=now, route=w.route if route is None else route)


def delivery(w, oid):
    r = w.conn.execute("SELECT status, transport, chat_id, message_ref, error, onboarding FROM deliveries "
                       "WHERE offer_id = ?", (oid,)).fetchone()
    return None if r is None else dict(r)


def budget(w):
    return w.conn.execute("SELECT COUNT(*) FROM send_ledger").fetchone()[0]


def count(w, table):
    return w.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


# ---------- the route ----------

@pytest.mark.parametrize("over", [dict(platform=""), dict(platform="Discord"), dict(platform="a b"),
                                  dict(platform=None), dict(fingerprint="short"), dict(fingerprint="x" * 129),
                                  dict(fingerprint="has space here"), dict(current="yes")])
def test_route_is_one_explicit_platform_and_fingerprint(over):
    kw = dict(platform="discord", fingerprint=FP, current=lambda: True)
    kw.update(over)
    with pytest.raises(ValueError):
        no.NativeRoute(**kw)


def test_route_is_immutable_and_hides_its_selection_check():
    r = no.NativeRoute(platform="discord", fingerprint=FP, current=lambda: True)
    with pytest.raises(Exception):
        r.platform = "slack"
    assert "current" not in repr(r) and r.transport == "native:discord"


@pytest.mark.parametrize("answer", [False, None, 1, "true", [True]])
def test_selection_check_must_answer_exactly_true(answer):
    assert no.is_current(no.NativeRoute(platform="discord", fingerprint=FP, current=lambda: answer)) is False


def test_raising_or_async_selection_check_is_not_current():
    def boom():
        raise RuntimeError("settings unreadable")

    async def later():
        return True
    assert no.is_current(no.NativeRoute(platform="discord", fingerprint=FP, current=boom)) is False
    assert no.is_current(no.NativeRoute(platform="discord", fingerprint=FP, current=later)) is False
    assert no.is_current(object()) is False


# ---------- handoff through the real sender ----------

def test_handoff_runs_the_sender_and_records_an_honest_unconfirmed_claim(w, caplog):
    caplog.set_level(logging.DEBUG)
    oid = offer(w)
    assert deliver(w, oid) == "unconfirmed"
    assert w.t.calls == [] and w.sel.calls == 2                          # before the claim and after it
    assert delivery(w, oid) == {"status": "unconfirmed", "transport": "native:discord", "chat_id": "native:" + FP,
                                "message_ref": None, "error": no.PENDING, "onboarding": 0}
    assert store.offer_state(w.conn, oid) == "unconfirmed"
    assert budget(w) == 1                                                  # counted like any possible delivery
    assert count(w, "send_alerts") == 0 and count(w, "feedback") == 0     # a handoff is not a failure, no receipt
    assert sender.needs_onboarding(w.conn)                                 # no onboarding line rode on it
    assert TEXT not in caplog.text


def test_only_the_owner_can_review_a_native_offer(w):
    from ruby import feedback
    oid = offer(w)
    assert deliver(w, oid) == "unconfirmed"
    assert no.review(w.conn, data=w.data, now=T0)
    assert not feedback.open_offers(w.conn, T0)
    assert take(w) == no.NOTICE
    assert not feedback.open_offers(w.conn, T0)


def test_a_numeric_fingerprint_never_reads_as_a_feedback_channel(w):
    from ruby import outcomes
    w.route = no.NativeRoute(platform="telegram", fingerprint="1234567890", current=w.sel)
    oid = offer(w)
    assert deliver(w, oid) == "unconfirmed" and delivery(w, oid)["chat_id"] == "native:1234567890"
    assert outcomes._channel_of_chat(delivery(w, oid)["chat_id"]) == "unknown"      # never "ignored" by inference
    assert take(w) == no.NOTICE


def test_same_text_is_not_handed_off_twice_today(w):
    a, b = offer(w), offer(w)
    assert deliver(w, a) == "unconfirmed"
    assert deliver(w, b, now=T0 + timedelta(minutes=40)) == "refused:duplicate"
    assert store.offer_state(w.conn, b) == "expired" and budget(w) == 1


@pytest.mark.parametrize("lane,kind,why", [("work", "offer", "native:lane"), ("business", "offer", "native:lane"),
                                           ("personal", "question", "native:kind")])
def test_only_personal_offers_are_eligible(w, lane, kind, why):
    oid = offer(w, lane=lane, kind=kind)
    assert deliver(w, oid) == f"refused:{why}"
    assert store.offer_state(w.conn, oid) == "expired" and delivery(w, oid) is None and budget(w) == 0


def test_an_offer_carrying_a_proposal_is_never_handed_off(w):
    oid = offer(w)
    acting.create_proposal(w.conn, kind="judge", action_type="todoist.reschedule", level="ask",
                           plan=[{"id": "101", "seen": "0123456789abcdef"}], origin_lane="personal", offer_id=oid,
                           now=T0, reason_ref="todoist:101", evidence_sources=["todoist"])
    assert deliver(w, oid) == "refused:native:proposal" and delivery(w, oid) is None and budget(w) == 0


@pytest.mark.parametrize("taint", [True, None])          # None: no snapshot -> unknown = WORK (fail closed)
def test_work_tainted_text_is_held_and_its_budget_released(w, taint):
    oid = offer(w)
    assert deliver(w, oid, work_taint=taint) == "refused:held_work_imessage_only"
    assert delivery(w, oid)["status"] == "not_sent" and store.offer_state(w.conn, oid) == "expired"
    assert budget(w) == 0 and take(w) == ""


def test_selection_is_checked_before_anything_is_written(w):
    w.sel.value = False
    oid = offer(w)
    assert deliver(w, oid) == "refused:native_not_current"
    assert store.offer_state(w.conn, oid) == "prepared" and delivery(w, oid) is None and budget(w) == 0


def test_selection_lost_between_claim_and_handoff_is_known_unsent(w):
    answers = iter([True, False])
    w.sel.value = lambda: next(answers)
    oid = offer(w)
    assert deliver(w, oid) == "refused:native:not_current"
    assert delivery(w, oid)["status"] == "not_sent" and store.offer_state(w.conn, oid) == "expired"
    assert budget(w) == 0 and take(w) == ""


def test_existing_gates_hold_on_the_native_path(w):
    shadow = offer(w, shadow=True)
    assert deliver(w, shadow) == "refused:shadow_offer"
    oid = offer(w, text="Second personal reminder.")
    paths.hold_path(w.data).write_text("")
    assert deliver(w, oid) == "refused:held"
    paths.hold_path(w.data).unlink()
    paths.set_mode(w.data, "shadow", by="t", now=T0)
    assert deliver(w, oid) == "refused:not_pilot"
    paths.set_mode(w.data, "pilot", by="t", now=T0)
    assert deliver(w, oid, creds=sender.Credentials(token="x", chat_id="1")) == "refused:channel_conflict"
    assert deliver(w, oid, now=T0 + timedelta(hours=4)) == "refused:expired"
    assert budget(w) == 0 and w.t.calls == []


def test_final_validator_rejection_stops_and_hands_off_nothing(w):
    oid = offer(w)
    assert deliver(w, oid, revalidate=lambda t: Verdict(False, "street_address")) == "refused:validator"
    assert paths.hold_path(w.data).exists() and paths.load_config(w.data)["mode"] == "shadow"
    assert delivery(w, oid) is None and budget(w) == 0


def test_hold_landing_after_the_claim_is_a_safety_stop(w, monkeypatch):
    real = store.claim_send

    def claim_then_hold(*a, **k):
        did = real(*a, **k)
        paths.hold_path(w.data).write_text("")
        return did
    monkeypatch.setattr(store, "claim_send", claim_then_hold)
    oid = offer(w)
    assert deliver(w, oid) == "refused:held_after_claim"
    assert delivery(w, oid)["error"] == "held_after_claim" and take(w) == ""
    assert w.conn.execute("SELECT condition FROM safety_events").fetchone()[0] == "hold_violation"


def test_global_budget_and_quiet_hours_hold_before_the_claim(w):
    oid = offer(w, now=et(2026, 12, 15, 23, 30))
    assert deliver(w, oid, now=et(2026, 12, 15, 23, 30)) == "refused:global_cap"     # Controls send floor (hours)
    assert delivery(w, oid) is None and budget(w) == 0
    for i in range(caps.GLOBAL["per_hour"]):
        assert caps.global_claim(w.conn, T0 - timedelta(minutes=i), surface="offer", kind="offer", ref=f"x{i}") is None
    oid = offer(w, text="Third personal reminder.")
    assert deliver(w, oid) == "refused:global_cap" and delivery(w, oid) is None


def test_service_stop_and_firewall_hold_the_native_path(w):
    from ruby.collectors import config as ccfg
    from ruby.imsgcore import outbound
    (w.data / "collectors.json").write_text(json.dumps({
        "schema": ccfg.SCHEMA, "mail": {"mail_home": str(w.data / "m"), "accounts_db": str(w.data / "a.db")},
        "firewall": {"environment": "demo", "strict": True, "sources": {"mail": "demo"}}}))
    oid = offer(w)
    assert deliver(w, oid) == "refused:firewall:non_production_environment" and budget(w) == 0
    (w.data / "collectors.json").unlink()
    (w.data / "imsg").mkdir()
    (w.data / "imsg" / outbound.SERVICE_STOP).write_text("")
    oid = offer(w, text="Another personal reminder.")
    assert deliver(w, oid) == "unconfirmed" and delivery(w, oid)["error"] == "service_stop"
    (w.data / "imsg" / outbound.SERVICE_STOP).unlink()
    assert take(w) == ""                                                   # a refused claim is never a handoff


def test_other_surfaces_cannot_use_a_native_route(w):
    out = sender.send_text(sender.Credentials(token="", chat_id="native:" + FP, channel="native:discord"), "x", w.t,
                           now=T0, data=w.data, ref="digest:1", channel_binding=w.route)
    assert (out.state, out.reason) == ("held", "native:unsupported_surface")
    out = sender.send_text(sender.Credentials(token="", chat_id="other", channel="native:discord"), "x", w.t,
                           now=T0, data=w.data, ref="delivery:1", channel_binding=w.route)
    assert (out.state, out.reason) == ("held", "native:credentials_mismatch") and w.t.calls == []


# ---------- take_notice ----------

def test_notice_is_the_fixed_literal_once(w):
    a = offer(w)
    b = offer(w, text="Your passport renewal form is ready to send.")
    assert deliver(w, a) == deliver(w, b, now=T0 + timedelta(minutes=1)) == "unconfirmed"
    assert take(w) == "Ruby has a suggestion. Open Ruby to review it." == no.NOTICE
    assert take(w) == "" and take(w, now=T0 + timedelta(minutes=30)) == ""
    assert [delivery(w, o)["error"] for o in (a, b)] == [no.TAKEN, no.TAKEN]
    assert [store.offer_state(w.conn, o) for o in (a, b)] == ["unconfirmed", "unconfirmed"]   # still no receipt
    assert count(w, "feedback") == 0 and budget(w) == 2


def test_consume_is_atomic_across_connections(w, monkeypatch):
    deliver(w, offer(w))
    other = store.connect(paths.db_path(w.data))
    other.execute("PRAGMA busy_timeout = 50")
    seen = []
    real = no._gate

    def race(conn, data, now, route):        # a second job fires while the first holds the write transaction
        seen.append(no.take_notice(other, data=w.data, now=now, route=route))
        return real(conn, data, now, route)
    monkeypatch.setattr(no, "_gate", race)
    assert take(w) == no.NOTICE and seen == [""]
    monkeypatch.undo()
    assert no.take_notice(other, data=w.data, now=T0 + timedelta(minutes=6), route=w.route) == ""
    other.close()


LAPSE = {"hold": "native:held", "shadow": "native:not_pilot", "service_stop": "native:service_stop",
         "quiet": "native:controls_off_hours", "dnd": "native:controls_dnd", "stop": "native:stopped",
         "firewall": "native:firewall:non_production_environment"}


@pytest.mark.parametrize("gate", sorted(LAPSE))
def test_take_rechecks_every_gate_and_lapses_fail_closed(w, gate):
    from ruby.imsgcore import outbound
    at = et(2026, 12, 15, 22, 50) if gate == "quiet" else T0        # quiet: handed off at 22:50, taken at 23:10
    oid = offer(w, now=at)
    assert deliver(w, oid, now=at) == "unconfirmed" and budget(w) == 1
    now = at + timedelta(minutes=20 if gate == "quiet" else 5)
    if gate == "hold":
        paths.hold_path(w.data).write_text("")
    elif gate == "shadow":
        safety.stop(w.conn, w.data, "wrong_recipient", now)
        paths.hold_path(w.data).unlink()                    # mode stays shadow
    elif gate == "service_stop":
        (w.data / "imsg").mkdir()
        (w.data / "imsg" / outbound.SERVICE_STOP).write_text("")
    elif gate == "dnd":
        from ruby import controls
        doc = {"schema": controls.SCHEMA, "profile": controls.profile_of(w.data),
               "support": {"preset": "balanced", "checks": "balanced", "nudges": "balanced"},
               "dnd": {"enabled": True, "timezone": "America/New_York", "weekday": {"start": "09:00", "end": "12:00"},
                       "weekend": None}}
        controls.save(w.data, doc, base_revision=controls.read_revision(w.data), now=T0)
    elif gate == "stop":
        phone.write_stop(w.data, command="stop", now=now, source={"chat_id": "ui", "message_id": "0",
                                                                  "user_id": "ui"}, by="ui")
    elif gate == "firewall":
        from ruby.collectors import config as ccfg
        (w.data / "collectors.json").write_text(json.dumps({
            "schema": ccfg.SCHEMA, "mail": {"mail_home": str(w.data / "m"), "accounts_db": str(w.data / "a.db")},
            "firewall": {"environment": "demo", "strict": True, "sources": {"mail": "demo"}}}))
    assert take(w, now=now) == ""
    d = delivery(w, oid)
    assert (d["status"], d["error"]) == ("not_sent", LAPSE[gate]) and store.offer_state(w.conn, oid) == "expired"
    assert budget(w) == 0 and no.review(w.conn, data=w.data, now=now) == []
    for f in (paths.hold_path(w.data), w.data / "imsg" / outbound.SERVICE_STOP, w.data / "collectors.json"):
        if f.exists():
            f.unlink()
    paths.set_mode(w.data, "pilot", by="t", now=now)
    assert take(w, now=now + timedelta(minutes=1)) == ""                   # a lapsed handoff never comes back


def test_handoff_lapses_after_its_ttl_or_the_offer_expiry(w):
    a = offer(w)
    b = offer(w, text="Short-lived personal reminder.", expires=T0 + timedelta(minutes=20))
    deliver(w, a), deliver(w, b)
    assert take(w, now=T0 + timedelta(minutes=25)) == no.NOTICE           # a is live, b is past its expiry
    assert delivery(w, a)["error"] == no.TAKEN and delivery(w, b)["error"] == "native:lapsed"
    c = offer(w, text="Third personal reminder.")
    deliver(w, c, now=T0 + timedelta(minutes=30))
    assert take(w, now=T0 + timedelta(minutes=30) + no.NOTICE_TTL) == ""
    assert delivery(w, c)["status"] == "not_sent"


def test_selection_change_lapses_old_handoffs_and_never_reroutes(w):
    oid = offer(w)
    deliver(w, oid)
    w.sel.value = False
    other = no.NativeRoute(platform="slack", fingerprint="fp-other-target-01", current=lambda: False)
    assert take(w, route=other) == "" and delivery(w, oid)["error"] == no.PENDING   # not this route's handoff
    new = no.NativeRoute(platform="discord", fingerprint="fp-new-target-0001", current=lambda: True)
    assert take(w, route=new) == "" and delivery(w, oid)["error"] == "native:target_changed"
    oid = offer(w, text="Second personal reminder.")
    deliver(w, oid, route=new)
    w.sel.value = True
    assert take(w) == "" and delivery(w, oid)["error"] == "native:target_changed"   # old route current again: no


def test_deselected_route_lapses_its_handoffs(w):
    oid = offer(w)
    deliver(w, oid)
    w.sel.value = False
    assert take(w) == "" and delivery(w, oid)["error"] == "native:not_current" and budget(w) == 0


def test_take_refuses_another_store_unknown_routes_and_naive_times(w, tmp_path):
    deliver(w, offer(w))
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    assert no.take_notice(w.conn, data=elsewhere, now=T0, route=w.route) == ""
    assert no.review(w.conn, data=elsewhere, now=T0) == []
    assert no.take_notice(w.conn, data=w.data, now=T0, route=object()) == ""
    assert no.take_notice(w.conn, data=w.data, now=T0.replace(tzinfo=None), route=w.route) == ""
    assert w.conn.execute("SELECT error FROM deliveries").fetchone()[0] == no.PENDING


def test_take_errors_fail_closed_with_nothing_consumed(w, monkeypatch):
    deliver(w, offer(w))

    def broken(*a, **k):
        raise sqlite3.OperationalError("disk I/O error")
    monkeypatch.setattr(no, "_gate", broken)
    assert take(w) == "" and not w.conn.in_transaction
    assert w.conn.execute("SELECT error FROM deliveries").fetchone()[0] == no.PENDING


def test_sweep_expiry_lapses_a_pending_handoff_without_feedback(w):
    oid = offer(w, expires=T0 + timedelta(minutes=30))
    deliver(w, oid)
    sender.sweep(w.conn, T0 + timedelta(minutes=31))
    assert store.offer_state(w.conn, oid) == "expired" and count(w, "feedback") == 0      # no no_reaction label
    assert take(w, now=T0 + timedelta(minutes=32)) == "" and delivery(w, oid)["status"] == "not_sent"


def test_a_lapsed_handoff_frees_the_same_text_honestly(w):
    a = offer(w)
    deliver(w, a)
    paths.hold_path(w.data).write_text("")
    assert take(w) == ""
    paths.hold_path(w.data).unlink()
    b = offer(w, now=T0 + timedelta(minutes=10))
    assert deliver(w, b, now=T0 + timedelta(minutes=10)) == "unconfirmed"      # a was known never shown


# ---------- review ----------

def test_review_lists_open_private_texts_and_writes_nothing(w):
    a = offer(w)
    b = offer(w, text="Your passport renewal form is ready to send.")
    deliver(w, a), deliver(w, b, now=T0 + timedelta(minutes=1))
    take(w)
    c = offer(w, text="Book the dentist for next week.")
    deliver(w, c, now=T0 + timedelta(minutes=40))
    before = w.conn.total_changes
    got = no.review(w.conn, data=w.data, now=T0 + timedelta(minutes=41))
    assert got == [f"[H1] {TEXT}", "[H2] Your passport renewal form is ready to send.",
                   "[H3] Book the dentist for next week."]
    assert w.conn.total_changes == before and count(w, "feedback") == 0
    assert no.review(w.conn, data=w.data, now=T0 + timedelta(hours=4)) == []        # past the offers' expiry


def test_review_never_lists_telegram_deliveries(w):
    oid = offer(w)                                             # the legacy Telegram path, explicit invented creds
    t = FakeTelegram([(504, b"")])
    assert sender.deliver_offer(w.conn, oid, data=w.data, now=T0, transport=t, revalidate=OK, work_taint=False,
                                creds=sender.Credentials(token=TOKEN, chat_id=CHAT)) == "unconfirmed"
    assert no.review(w.conn, data=w.data, now=T0) == [] and take(w) == ""


# ---------- one real judged tick ----------

def test_real_tick_hands_off_take_and_review(data_dir, monkeypatch):
    ccfg = {"schema": "ruby-collectors/v1", "timeouts_s": {"default": 2},
            **{k: {} for k in ("calendar", "travel", "todoist", "reminders", "weather", "bills", "mail")}}
    (data_dir / "collectors.json").write_text(json.dumps(ccfg))
    (data_dir / "router.json").write_text(json.dumps({"schema": "ruby-router/v1", "model": MODEL}))
    paths.set_mode(data_dir, "pilot", by="t", now=T0 - timedelta(days=3))
    sel = Selection()
    route = no.NativeRoute(platform="discord", fingerprint=FP, current=sel)

    def wired(data, host, **kw):             # the parent's wiring point: the selected native route as channel_route
        return provider_runtime.Runtime(saved=frozenset({"messages"}), selected={"messages": "discord"},
                                        channel_route=route)
    monkeypatch.setattr(provider_runtime, "resolve", wired)
    monkeypatch.setattr(sender, "load_credentials", lambda *a, **k: pytest.fail("credentials read"))
    r, _, c = make_router(ready_script(decision("offer", "todoist:1", TEXT)))
    t = Boom()
    rec = tick.run(now=T0, collectors=collectors({"todoist": [task(1, "2026-12-15", title="Renew library card")]}),
                   judge_router=r, clock=c.monotonic, transport=t)
    assert (rec["decision"], rec["reason"], rec["outcome"]) == ("offer", "unconfirmed", "unconfirmed")
    assert t.calls == [] and not (data_dir.parent / ".env").exists()
    conn = store.open_store(data_dir)
    try:
        oid = rec["offer_id"]
        d = dict(conn.execute("SELECT transport, chat_id, status, error FROM deliveries WHERE offer_id = ?",
                              (oid,)).fetchone())
        assert d == {"transport": "native:discord", "chat_id": "native:" + FP, "status": "unconfirmed",
                     "error": no.PENDING}
        assert no.take_notice(conn, data=data_dir, now=T0 + timedelta(minutes=2), route=route) == no.NOTICE
        assert no.take_notice(conn, data=data_dir, now=T0 + timedelta(minutes=3), route=route) == ""
        assert no.review(conn, data=data_dir, now=T0 + timedelta(minutes=4)) == [f"[H{oid}] {TEXT}"]
        assert TEXT not in no.NOTICE and conn.execute("SELECT COUNT(*) FROM feedback").fetchone()[0] == 0
    finally:
        conn.close()

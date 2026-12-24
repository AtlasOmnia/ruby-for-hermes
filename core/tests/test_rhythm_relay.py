"""Daily Rhythm on the Hermes route and the host relay. With a relay route the brief becomes one ordinary personal
offer the host carries (take / confirm / decline / reply feedback unchanged); WORK-derived text is never relayed;
Day Driver and Max support stay fenced. Synthetic and offline."""
from __future__ import annotations

import json
import socket
import sys
import types

import pytest

from conftest import et
from judge_helpers import mail, task
from rhythm_helpers import Routed, q, rdoc, run, setup
from send_helpers import Boom
from ruby import native_offers as no, provider_runtime as pr

MON = (2026, 11, 23)
FP = "sha256-0123456789abcdef0123"
TASK = task(1, "2026-11-23", title="Renew library card")
WORK = mail(5, "Resident incident review", lane="work")


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("network used")
    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)


@pytest.fixture
def relay(relay_data, monkeypatch):
    data_dir = relay_data
    import ruby
    mod = types.ModuleType("ruby.native_jobs")
    mod.route = lambda data: no.NativeRoute(platform="relay_discord", fingerprint=FP, current=lambda: True)
    monkeypatch.setitem(sys.modules, "ruby.native_jobs", mod)
    monkeypatch.setattr(ruby, "native_jobs", mod, raising=False)
    p = data_dir / "native-notices.json"
    p.write_text("{}")
    p.chmod(0o600)
    return data_dir


def _offers(data):
    return q(data, "SELECT tag, lane, kind, item_ref, text, state FROM offers ORDER BY id")


def test_fence_truth_table():
    class R(pr.Runtime):
        pass
    rt = lambda saved, selected, route=None: pr.Runtime(saved=frozenset(saved), selected=frozenset(selected),
                                                        refused={}, channel_route=route)
    relay_route = no.NativeRoute(platform="relay_discord", fingerprint=FP, current=lambda: True)
    notice = no.NativeRoute(platform="discord", fingerprint=FP, current=lambda: True)
    assert not rt([], []).rhythm_fenced                                          # legacy: unchanged
    assert rt(["tasks"], ["tasks"]).rhythm_fenced                                 # no task binding in its snapshot
    assert rt(["model"], []).rhythm_fenced                                        # model saved but not usable
    assert rt(["model"], ["model"]).rhythm_fenced                                 # model-only: upstream fence preserved
    assert rt(["messages"], ["messages"]).rhythm_fenced                           # no relay selected
    assert rt(["messages"], ["messages"], notice).rhythm_fenced                   # a notice-only route carries no text
    assert not rt(["messages"], ["messages"], relay_route).rhythm_fenced
    assert rt(["messages"], [], relay_route).rhythm_fenced                        # relay not selected
    assert rt(["model", "messages"], ["messages"], relay_route).rhythm_fenced     # saved unusable model still fences
    assert not rt(["model", "messages"], ["model", "messages"], relay_route).rhythm_fenced
    assert rt(["messages"], ["messages"], relay_route).secondary_fenced           # Day Driver / Max stay fenced


def test_brief_goes_out_as_a_relayed_offer_and_the_host_can_take_and_confirm(relay):
    from ruby import host_relay, store
    setup(relay)
    r = Routed(rhythm_docs=[rdoc("brief", [("todoist:1", "Library card renewal is due today.")])])
    t = Boom()                               # no Telegram transport is ever used
    run(et(*MON, 8, 0), {"todoist": [TASK]}, r, t)
    assert t.calls == []
    offs = _offers(relay)
    assert [(o["lane"], o["kind"], o["item_ref"].rsplit(":", 1)[0], o["state"]) for o in offs] == [
        ("personal", "offer", "rhythm:brief", "unconfirmed")]
    assert offs[0]["item_ref"].rsplit(":", 1)[1].isdigit()                     # the run it belongs to
    assert offs[0]["text"].startswith("Morning brief") and "[R" not in offs[0]["text"]
    row = q(relay, "SELECT slot, outcome, state, reason FROM rhythm_runs ORDER BY id")[0]
    assert (row["slot"], row["outcome"], row["state"]) == ("brief", "unconfirmed", "unconfirmed")
    # the brief is one budgeted global send, like any offer
    assert q(relay, "SELECT count(*) n FROM deliveries")[0]["n"] == 1


def test_a_brief_with_work_content_is_never_relayed(relay):
    setup(relay)
    r = Routed(rhythm_docs=[rdoc("brief", [("mail:5", "Resident incident review needs a reply.")])])
    run(et(*MON, 8, 0), {"todoist": [TASK], "mail": [WORK]}, r, Boom())
    assert _offers(relay) == []
    row = q(relay, "SELECT outcome, reason FROM rhythm_runs ORDER BY id")[0]
    # #38 part 1 recorded pin edit (issue #38 item 1: on Telegram a WORK / local-only item is left out per item before composition;
    # was: refused for its WORK content): the WORK mail is never shown, so the line about it fails validation
    assert row["outcome"] in ("refused", "failed") and "Resident" not in r.rhythm_user()


def test_the_model_call_names_the_judge_scope_and_the_taint(relay, monkeypatch):
    from ruby import router as rt
    seen = {}
    real = rt.Router.complete

    def spy(self, *a, **k):
        if k.get("schema_name") == "ruby_rhythm" or (len(a) > 2 and a[2] == "ruby_rhythm"):
            seen.update(purpose=k.get("purpose"), restricted=k.get("restricted"))
        return real(self, *a, **k)
    monkeypatch.setattr(rt.Router, "complete", spy)
    setup(relay)
    run(et(*MON, 8, 0), {"todoist": [TASK]}, Routed(rhythm_docs=[rdoc("brief", [("todoist:1", "Renew card.")])]), Boom())
    assert seen == {"purpose": "judge", "restricted": False}


def _real_relay(relay):
    """Enable the real relay (its two-step consent) and let the tick use its route, so take / confirm / decline /
    feedback act on the very offers the rhythm creates."""
    from datetime import timedelta
    from ruby import host_relay as hr
    when = et(*MON, 7, 0) - timedelta(days=1)
    (relay / "native-notices.json").unlink()                 # the fixture's notice-route stand-in
    code = hr.enable(relay, host="parent", platform="discord", target_sha256="a" * 64, now=when)["confirm_relay"]
    hr.enable(relay, host="parent", platform="discord", target_sha256="a" * 64, now=when, confirm=code)
    sys.modules["ruby.native_jobs"].route = lambda data: hr.route(data)


def _brief(relay, hour=8, minute=0, text="Library card renewal is due today.", real=False):
    setup(relay)
    if real:
        _real_relay(relay)
    return run(et(*MON, hour, minute), {"todoist": [TASK]},
               Routed(rhythm_docs=[rdoc("brief", [("todoist:1", text)])]), Boom())


def test_the_relayed_brief_keeps_the_reserved_uncounted_slot(relay):
    """it is budgeted as 'brief' (reserved, uncounted), exactly like the Telegram path, not as an offer."""
    _brief(relay)
    assert [(r["kind"], r["counted"]) for r in q(relay, "SELECT kind, counted FROM send_ledger")] == [("brief", 0)]


def test_a_reply_to_the_brief_labels_its_run_and_feeds_the_auto_mute(relay):
    """replies reach rhythm.on_label, so the slot's mute logic sees the owner's verdict."""
    from datetime import timedelta
    from ruby import host_relay as hr, store
    _brief(relay, real=True)
    now = et(*MON, 8, 5)
    conn = store.open_store(relay)
    try:
        [h] = hr.take(conn, generation=1, data=relay, now=now)
        hr.confirm(conn, data=relay, now=now + timedelta(minutes=1), ref=h["ref"], message_ids=["500"])
        out = hr.feedback(conn, data=relay, now=now + timedelta(minutes=30), reply_to="500", inbound_id="900",
                          text="too much")
        assert out["result"] == "label"
        row = conn.execute("SELECT label FROM rhythm_runs WHERE slot = 'brief'").fetchone()
        assert row["label"] == "not_useful"
    finally:
        conn.close()


def test_a_declined_brief_reopens_its_slot_once_and_forgets_what_it_remembered(relay):
    """a host decline (quiet time, already covered) must not lose the day's brief, nor leave its items on
    cooldown; the retry is bounded."""
    from datetime import timedelta
    from ruby import host_relay as hr, store
    _brief(relay, real=True)
    conn = store.open_store(relay)
    try:
        assert conn.execute("SELECT count(*) FROM offer_topics").fetchone()[0] > 0
        [h] = hr.take(conn, generation=1, data=relay, now=et(*MON, 8, 5))
        hr.decline(conn, data=relay, now=et(*MON, 8, 6), ref=h["ref"], reason="already_covered")
        assert conn.execute("SELECT count(*) FROM offer_topics").fetchone()[0] == 0
        assert conn.execute("SELECT consumed FROM rhythm_runs").fetchone()[0] == 0
    finally:
        conn.close()
    run(et(*MON, 8, 10), {"todoist": [TASK]}, Routed(rhythm_docs=[rdoc("brief", [("todoist:1", "Card renewal, due today.")])]), Boom())
    assert len([o for o in _offers(relay) if o["state"] == "unconfirmed"]) == 1
    conn = store.open_store(relay)
    try:
        [h] = hr.take(conn, generation=1, data=relay, now=et(*MON, 8, 15))
        hr.decline(conn, data=relay, now=et(*MON, 8, 16), ref=h["ref"], reason="already_covered")
        assert conn.execute("SELECT count(*) FROM rhythm_runs WHERE consumed = 1").fetchone()[0] == 1   # not reopened twice
    finally:
        conn.close()


def test_a_refused_hand_off_leaves_no_orphan_offer_and_retries_at_most_twice(relay, monkeypatch):
    """no 'prepared' orphan behind a refusal; the model is not called on every tick of the window."""
    from ruby import sender
    monkeypatch.setattr(sender, "deliver_offer", lambda *a, **k: "refused:held_after_claim")
    setup(relay)
    r = Routed(rhythm_docs=[rdoc("brief", [("todoist:1", "Library card renewal is due today.")])] * 3)
    for minute in (0, 5, 10):
        run(et(*MON, 8, minute), {"todoist": [TASK]}, r, Boom())
    assert {o["state"] for o in _offers(relay)} == {"expired"}
    runs = q(relay, "SELECT outcome, consumed FROM rhythm_runs ORDER BY id")
    assert [(x["outcome"], x["consumed"]) for x in runs] == [("refused", 0), ("refused", 1)]    # then the slot is spent


def test_a_declined_mute_notice_is_owed_again_but_an_uncertain_receipt_is_not_duplicated(relay):
    """A taken notice declined by the host is known unsent; a lapsed notice may have arrived and is not re-sent."""
    from datetime import timedelta
    from ruby import host_relay as hr, store
    setup(relay)
    _real_relay(relay)
    conn = store.open_store(relay)
    try:
        conn.execute("INSERT INTO rhythm_mutes(slot, muted_at, detail) VALUES ('midday', ?, "
                     "'{\"not_useful\": 3, \"last\": 3}')", (store.iso(et(*MON, 7, 0)),))
    finally:
        conn.close()
    run(et(*MON, 10, 0), {}, Routed(), Boom())
    notices = [o for o in _offers(relay) if o["item_ref"].startswith("rhythm:mute:")]
    assert len(notices) == 1 and notices[0]["state"] == "unconfirmed"
    conn = store.open_store(relay)
    try:
        assert conn.execute("SELECT notified_at FROM rhythm_mutes WHERE slot = 'midday'").fetchone()[0] is not None
        [handoff] = hr.take(conn, generation=1, data=relay, now=et(*MON, 10, 1))
        out = hr.decline(conn, data=relay, now=et(*MON, 10, 2), ref=handoff["ref"], reason="not_relevant")
        assert out["state"] == "declined"
        assert conn.execute("SELECT notified_at FROM rhythm_mutes WHERE slot = 'midday'").fetchone()[0] is None
    finally:
        conn.close()
    run(et(*MON, 10, 5), {}, Routed(), Boom())
    notices = [o for o in _offers(relay) if o["item_ref"].startswith("rhythm:mute:")]
    assert [o["state"] for o in notices] == ["expired", "unconfirmed"]
    conn = store.open_store(relay)
    try:
        [handoff] = hr.take(conn, generation=1, data=relay, now=et(*MON, 10, 6))
        later = et(*MON, 10, 6) + hr.CONFIRM_TTL + timedelta(minutes=1)
        assert hr.take(conn, generation=1, data=relay, now=later) == []
        assert conn.execute("SELECT notified_at FROM rhythm_mutes WHERE slot = 'midday'").fetchone()[0] is not None
    finally:
        conn.close()
    run(later + timedelta(minutes=1), {}, Routed(), Boom())
    assert len([o for o in _offers(relay) if o["item_ref"].startswith("rhythm:mute:")]) == 2


def test_a_mute_notice_goes_out_on_the_relay_and_is_owed_until_it_does(relay, monkeypatch):
    """the owner hears about an auto-mute (it used to be marked notified and silently dropped)."""
    from ruby import sender, store
    setup(relay)
    conn = store.open_store(relay)
    conn.execute("INSERT INTO rhythm_mutes(slot, muted_at, detail) VALUES ('midday', '2026-11-23T00:00:00+00:00', "
                 "'{\"not_useful\": 3, \"last\": 3}')")
    conn.close()
    real = sender.deliver_offer
    monkeypatch.setattr(sender, "deliver_offer", lambda *a, **k: "refused:held_after_claim")
    run(et(*MON, 10, 0), {}, Routed(), Boom())                                   # outside every slot: only the notice runs
    assert q(relay, "SELECT notified_at FROM rhythm_mutes")[0]["notified_at"] is None      # still owed
    monkeypatch.setattr(sender, "deliver_offer", real)
    run(et(*MON, 10, 5), {}, Routed(), Boom())
    assert q(relay, "SELECT notified_at FROM rhythm_mutes")[0]["notified_at"] is not None
    notices = [o for o in _offers(relay) if o["item_ref"].startswith("rhythm:mute:")]
    assert len(notices) == 2 and notices[-1]["state"] == "unconfirmed" and "paused" in notices[-1]["text"]

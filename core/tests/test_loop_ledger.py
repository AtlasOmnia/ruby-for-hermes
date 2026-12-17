"""FR3/FR5 shadow mail loop (ruby.shadow_loop) through the real tick. Offline, fictional, zero delivery."""
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timedelta
from email.message import EmailMessage
import json
from zoneinfo import ZoneInfo

import pytest

from ruby import (mail_watch as mw, paths, phone, responsibilities as ledger, shadow_loop as sl,
                  shadow_policy as sp, store, tick, watch_controls as ctl, watch_feedback as wf)

ZONE = ZoneInfo("America/New_York")
SECRET = bytes(range(1, 33))
H = 3600
POLICY = sp.Policy(90, 500, 72 * H, 24 * H, (("hotel", 72 * H), ("return", 120 * H), ("renewal", 168 * H)), 900)
WORDS = ("Fennelglass", "Clayloop", "Inkspool", "courtyard", "January", "February", "payable", "occ-")


def at(m, d, hh=9, mm=0, y=2027):
    return datetime(y, m, d, hh, mm, tzinfo=ZONE)


def frame(subject, html):
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = "Front Desk <desk@fennelglass.invalid>", "Pat <pat@home.invalid>", subject
    msg["Date"] = "Tue, 15 Dec 2026 18:20:00 -0500"
    msg["Message-ID"] = "<loop-test@fixture.invalid>"
    msg.set_content(html, subtype="html")
    raw = msg.as_bytes()
    return str(len(raw)).encode() + b"\n" + raw


def hotel(day="January 8"):
    return frame("Your courtyard room is booked", "<html><body><table role=\"presentation\" width=\"100%\"><tr><td>"
                 "<b>Fennelglass Hotel</b></td></tr><tr><td>We confirmed your two-night stay. Free cancellation until "
                 f"<strong>{day}, 2027</strong>. After that, the first night is payable.</td></tr></table></body></html>")


MAIL = {
    "hotel": hotel(),
    "return": frame("Stoneware order delivered", "<html><body><p>Clayloop Supply</p><p>Your bowls have arrived. "
                    "Return your purchase for a full refund by <strong>February 14, 2027</strong>.</p></body></html>"),
    "renewal": frame("Your sketch library membership", "<html><body><p>Inkspool Plus</p><p>Your annual subscription "
                     "will automatically renew on <strong>February 20, 2027</strong>. We will charge $48 to your "
                     "saved payment method.</p></body></html>"),
}
EXACT = {"hotel": at(1, 8, 23, 59), "return": at(2, 14, 23, 59), "renewal": at(2, 20, 0)}
CORRECTION = frame("Correction to your return window", "<html><body><p>Clayloop Supply</p><p>You can return it "
                   "by February 12, 2027.</p></body></html>")


class World:
    """Trusted in-process harness: a mail source plus independent exact records, both fictional."""

    def __init__(self, data, account="home", generation=1):
        self.data, self.account, self.generation = data, account, generation
        self.records, self.reads, self.grant, self.now = {}, 0, None, None
        self.scope = mw.scope_of(SECRET, account, generation)

    def key(self, kind, occ="occ-1"):
        return ledger.Key(self.scope, mw.item_of(SECRET, self.scope, kind, occ), True)

    def record(self, kind, occ="occ-1", revision=1, deadline=None, value=None, seen=None, **kw):
        terms = mw.Terms(kind, int((deadline or EXACT[kind]).timestamp()), True,
                         4800 if value is None and kind == "renewal" else value)
        base = dict(key=self.key(kind, occ), revision=revision, evidence=mw.evidence_of(SECRET, self.scope, terms),
                    terms=terms, handled=False, permitted=True, corroborated=True, confidence=97,
                    checked_at=seen, valid_until=None, authenticated=True)   # the trusted harness vouches
        base.update(kw)
        self.records[base["key"]] = base

    def snapshot(self, keys):
        out = {}
        for key in keys:
            rec = self.records.get(key)
            if rec is not None:
                seen = rec["checked_at"] or self.now
                rec = sp.Proof(**{**rec, "checked_at": seen, "valid_until": rec["valid_until"] or seen + timedelta(hours=1)})
            out[key] = rec
        return out

    def item(self, kind, occ="occ-1", revision=1, raw=None, **kw):
        return mw.MailItem("personal", False, occ, revision, int(at(12, 15, 18, y=2026).timestamp()),
                           raw or MAIL[kind], **{"authenticated": True, **kw})

    def feed(self, mail=(), **kw):
        def read():
            self.reads += 1
            return tuple(mail)
        base = dict(consent=lambda: True, read=read, policy=POLICY, snapshot=self.snapshot, grant=self.grant)
        base.update(kw)
        return sl.MailFeed(SECRET, self.account, self.generation, ZONE, **base)

    def checkin(self, now, mail=(), **kw):
        self.now = now
        source = self.feed(mail, **kw)
        tick.run(now=now, practice_feed=source)
        return source

    def respond(self, receipt, label, now, until=None, scope=None):
        with closing(store.open_store(self.data)) as db:
            return sl.respond(db, receipt, label, scope=scope or self.scope, now=int(now.timestamp()),
                              until=None if until is None else int(until.timestamp()))

    def rows(self):
        with closing(store.open_store(self.data)) as db:
            if not ledger._exists(db):
                return {}
            return {r[0]: (r[1], r[2], r[3]) for r in db.execute(
                "SELECT item,status,revision,deadline FROM responsibilities WHERE scope=?", (self.scope,))}


def reasons(source):
    out = dict(zip(source.result.keys, source.result.decisions))
    out.update(source.result.waiting)
    return {k: c.reason for k, c in out.items()}


def choice(source, key):
    return dict(zip(source.result.keys, source.result.decisions))[key]


def silent_store(data):
    with closing(store.open_store(data)) as db:
        for table in ("offers", "deliveries", "send_ledger"):
            assert db.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0
        dump = "\n".join(db.iterdump())
    assert not any(word in dump for word in WORDS)


@pytest.fixture
def world(data_dir):
    (data_dir / "collectors.json").write_text(json.dumps({"schema": "ruby-collectors/v1", "firewall": {
        "environment": "synthetic", "strict": True, "sources": {}}}))
    return World(data_dir)


def test_discovery_due_unchanged_restart_duplicate_expiry(world):
    world.record("hotel")
    first = world.checkin(at(12, 16, y=2026), (world.item("hotel"),))
    key = world.key("hotel")
    assert (first.result.admitted, first.result.due, first.result.review) == (1, 0, 0)
    assert first.health.status == "ok" and reasons(first) == {key: "early"}
    assert world.rows()[key.item] == ("watching", 1, int(EXACT["hotel"].timestamp()))
    assert world.checkin(at(1, 5)).result.waiting[0][1].notify_at == EXACT["hotel"] - timedelta(hours=72)
    surfaced = world.checkin(at(1, 6))            # restart: a new store connection, no mail: still due
    c = choice(surfaced, key)
    assert c.reason == "preview" and c.receipt and {"quiet_ok", "budget_ok"} <= set(c.why)
    replay = world.checkin(at(1, 6, 10), (world.item("hotel"),))
    assert replay.result.admitted == 0 and reasons(replay) == {key: "duplicate"}
    assert reasons(world.checkin(at(1, 7))) == {key: "duplicate"}
    gone = world.checkin(at(1, 9))
    assert gone.result.due == 0 and world.rows()[key.item][0] == "expired"
    assert "occ-" not in repr(first.result) and c.receipt not in repr(c)
    silent_store(world.data)


def test_day_only_without_record_never_previews(world):
    key = world.key("return")
    first = world.checkin(at(12, 16, y=2026), (world.item("return"),))
    assert first.result.review == 1 and reasons(first) == {key: "review_only"}
    assert world.rows()[key.item] == ("watching", 1, int(at(2, 14, 0).timestamp()))
    later = world.checkin(at(2, 10))
    assert later.result.due == 1 and choice(later, key).reason != "preview"
    silent_store(world.data)


def test_mismatched_record_is_disagreement(world):
    world.record("return", deadline=at(2, 11, 23, 59))
    first = world.checkin(at(12, 16, y=2026), (world.item("return"),))
    assert reasons(first) == {world.key("return"): "disagreement"}


def test_stale_lower_revision_replay_and_superseding_record(world):
    world.record("hotel", revision=2, deadline=at(1, 9, 23, 59))
    world.checkin(at(12, 16, y=2026), (world.item("hotel", revision=2, raw=hotel("January 9")),))
    key = world.key("hotel")
    assert world.rows()[key.item][:2] == ("watching", 2)
    replay = world.checkin(at(12, 17, y=2026), (world.item("hotel", revision=1),))
    assert replay.result.admitted == 0 and reasons(replay) == {key: "stale"}
    assert world.rows()[key.item] == ("watching", 2, int(at(1, 9, 23, 59).timestamp()))


def test_same_revision_conflict_refuses_batch(world):
    world.record("hotel")
    other = world.item("hotel", raw=hotel("January 9"))
    source = world.checkin(at(12, 16, y=2026), (world.item("hotel"), other))
    assert source.result is None and source.health.status == "lost" and world.rows() == {}


def test_bad_metadata_refuses_and_never_starts_a_watch(world):
    world.record("hotel")
    bad = world.item("hotel", raw=b"999\n" + MAIL["hotel"].split(b"\n", 1)[1])
    source = world.checkin(at(12, 16, y=2026), (world.item("hotel"), bad))
    assert source.result is None and source.health.status == "lost" and world.rows() == {}


@pytest.mark.parametrize("label,status", [("handled", "handled"), ("dismiss", "dismissed"), ("correction", "dismissed"),
                                          ("mute", "dismissed")])
def test_reply_closes_and_tombstone_stays_silent(world, label, status):
    world.record("hotel")
    world.checkin(at(12, 16, y=2026), (world.item("hotel"),))
    receipt = choice(world.checkin(at(1, 6)), world.key("hotel")).receipt
    assert not world.respond(receipt, label, at(1, 6, 9, 30), scope="f" * 64)
    assert world.respond(receipt, label, at(1, 6, 9, 30))
    assert not world.respond(receipt, "handled", at(1, 6, 9, 40))
    replay = world.checkin(at(1, 7), (world.item("hotel"),))
    assert (replay.result.admitted, replay.result.due) == (0, 0)
    assert world.rows()[world.key("hotel").item][0] == status
    silent_store(world.data)


def test_no_reply_stays_unknown_and_expired_receipt_refused(world):
    world.record("renewal")
    world.checkin(at(12, 16, y=2026), (world.item("renewal"),))
    c = choice(world.checkin(at(2, 13)), world.key("renewal"))
    assert c.reason == "preview" and c.decide_by == at(2, 15)
    assert not world.respond(c.receipt, "handled", at(2, 15, 9, 1))
    with closing(store.open_store(world.data)) as db:
        assert wf.outcomes(db, world.scope) == {"unknown": 1}
    assert reasons(world.checkin(at(2, 16))) == {world.key("renewal"): "duplicate"}


def test_later_defers_and_reconsiders_once(world):
    world.record("renewal")
    key = world.key("renewal")
    world.checkin(at(12, 16, y=2026), (world.item("renewal"),))
    first = choice(world.checkin(at(2, 15)), key)
    assert first.reason == "preview"
    assert world.respond(first.receipt, "later", at(2, 15, 9, 30), until=at(2, 17))
    waiting = world.checkin(at(2, 16))
    assert reasons(waiting) == {key: "deferred"} and waiting.result.waiting[0][1].notify_at == at(2, 17)
    assert not world.respond(first.receipt, "handled", at(2, 16, 10))
    second = choice(world.checkin(at(2, 17)), key)
    assert second.reason == "preview" and "reconsider" in second.why and second.receipt != first.receipt
    assert world.respond(second.receipt, "later", at(2, 17, 9, 30), until=at(2, 18))
    third = world.checkin(at(2, 18))
    assert reasons(third) == {key: "reconsidered"} and choice(third, key).receipt is None
    with closing(store.open_store(world.data)) as db:
        assert wf.outcomes(db, world.scope) == {"later": 2}
    silent_store(world.data)


def test_quiet_hours_and_daily_budget(world):
    for occ, hour in (("a", 11), ("b", 15), ("c", 18)):
        world.record("hotel", occ, deadline=at(1, 28, hour))
    world.checkin(at(12, 16, y=2026), tuple(world.item("hotel", occ, raw=hotel("January 28")) for occ in "abc"))
    quiet = world.checkin(at(1, 25, 21, 30))
    assert {c.reason for c in quiet.result.decisions} == {"quiet"}
    assert {c.notify_at for c in quiet.result.decisions} == {at(1, 26, 8)}
    day = world.checkin(at(1, 26))
    got = {k: c for k, c in zip(day.result.keys, day.result.decisions)}
    assert [got[world.key("hotel", o)].reason for o in "abc"] == ["preview", "preview", "budget"]
    assert got[world.key("hotel", "c")].notify_at == at(1, 27, 8)
    nxt = world.checkin(at(1, 27))
    assert [choice(nxt, world.key("hotel", o)).reason for o in "abc"] == ["duplicate", "duplicate", "preview"]
    silent_store(world.data)


def test_low_value_and_confidence_hold(world):
    world.record("renewal", value=199)
    world.record("hotel", occ="h", confidence=70)
    world.checkin(at(12, 16, y=2026), (world.item("renewal"), world.item("hotel", "h")))
    assert choice(world.checkin(at(1, 6)), world.key("hotel", "h")).reason == "confidence"
    assert choice(world.checkin(at(2, 13)), world.key("renewal")).reason == "value"
    silent_store(world.data)


def test_outage_single_warning_and_fresh_recovery(world):
    world.record("hotel")
    world.checkin(at(12, 16, y=2026), (world.item("hotel"),))
    def down():
        raise OSError("offline")
    first = world.checkin(at(1, 5), read=down)
    second = world.checkin(at(1, 5, 10), read=down)
    assert (first.health.warning, second.health.warning) == (True, False) and first.result is None
    stale = world.checkin(at(1, 6), verified_at=int(at(1, 5, 9).timestamp()))
    assert stale.result is None and stale.health.status == "lost"
    partial = world.checkin(at(1, 6, 9, 30), complete=lambda: False)
    assert partial.result is None and partial.health.status == "lost"
    back = world.checkin(at(1, 6, 10))
    assert back.health == back.health.__class__(False, "ok", int(at(1, 6, 10).timestamp()))
    assert choice(back, world.key("hotel")).reason == "preview"


@pytest.mark.parametrize("control", ["pause", "stop", "hold", "revoke"])
def test_controls_prevent_the_read(world, control):
    world.record("hotel")
    world.grant = ctl.command(world.data, "opt-in")["grant"]
    world.checkin(at(12, 16, y=2026), (world.item("hotel"),))
    assert world.reads == 1
    if control in ("pause", "revoke"):
        assert ctl.command(world.data, control)["state"] in ("paused", "revoked")
    elif control == "stop":
        phone.write_stop(world.data, command="stop", now=at(1, 5, 8, y=2027), source={})
    else:
        paths.hold_path(world.data).touch()
    source = world.checkin(at(1, 6), (world.item("hotel"),))
    assert world.reads == 1 and source.result is None
    if control == "revoke":
        assert world.rows()[world.key("hotel").item][0] == "forgotten"


def test_resume_needs_new_grant_and_forget_removes_payload_and_replies(world):
    world.record("hotel")
    world.grant = ctl.command(world.data, "opt-in")["grant"]
    world.checkin(at(12, 16, y=2026), (world.item("hotel"),))
    ctl.command(world.data, "pause")
    ctl.command(world.data, "opt-in")
    assert world.checkin(at(1, 6)).result is None and world.reads == 1   # old grant: no read
    world.grant = ctl.command(world.data)["grant"]
    assert choice(world.checkin(at(1, 6, 9, 30)), world.key("hotel")).reason == "preview"
    token = ctl.command(world.data)["watches"][0]["token"]
    assert ctl.command(world.data, "forget", token=token)["watches"] == []
    with closing(store.open_store(world.data)) as db:
        assert db.execute("SELECT count(*) FROM practice_replies").fetchone()[0] == 0
    replay = world.checkin(at(1, 7), (world.item("hotel"),))
    assert (replay.result.admitted, replay.result.due) == (0, 0)
    assert world.rows()[world.key("hotel").item] == ("forgotten", None, None)


def test_feed_revoke_fences_scope_and_new_generation_is_separate(world):
    world.record("hotel")
    world.checkin(at(12, 16, y=2026), (world.item("hotel"),))
    gone = world.checkin(at(12, 17, y=2026), revoke=True)
    assert gone.health.status == "revoked" and world.rows()[world.key("hotel").item][0] == "forgotten"
    assert world.checkin(at(12, 18, y=2026), (world.item("hotel"),)).result is None and world.reads == 1
    fresh = World(world.data, generation=2)
    fresh.record("hotel")
    again = fresh.checkin(at(12, 18, 10, y=2026), (fresh.item("hotel"),))
    assert again.result.admitted == 1 and fresh.scope != world.scope
    assert world.rows()[world.key("hotel").item][0] == "forgotten"


def previews(data, scope):
    with closing(store.open_store(data)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='practice_previews'").fetchone():
            return 0
        return db.execute("SELECT count(*) FROM practice_previews WHERE scope=?", (scope,)).fetchone()[0]


def test_correction_hold_keeps_older_generation_silent_across_restarts(world):
    """A held rev-2 correction fences rev 1 durably: once it leaves the batch, rev 1 stays silent (review F4)."""
    world.record("return")
    key = world.key("return")
    twin = World(world.data, account="twin")                  # positive control: same mail, never corrected
    twin.record("return")
    for w, mm in ((world, 0), (twin, 30)):                    # one practice feed per tick slot
        assert w.checkin(at(12, 16, 9, mm, y=2026), (w.item("return"),)).result.admitted == 1
    held = world.checkin(at(2, 10), (world.item("return", revision=2, raw=CORRECTION),))
    assert held.result.review == 1 and reasons(held) == {key: "review_only"}
    assert not any(c.receipt for c in held.result.decisions) and previews(world.data, world.scope) == 0
    control = choice(twin.checkin(at(2, 10, 9, 30)), twin.key("return"))
    assert control.reason == "preview" and control.receipt              # rev 1 is due: only the hold silences it
    for when in (at(2, 10, 10), at(2, 11), at(2, 11, 12)):           # restart: fresh harness and store, no mail
        restarted = World(world.data)
        restarted.records = world.records                               # the record still reports revision 1
        src = restarted.checkin(when)
        assert reasons(src) == {key: "review_only"} and not any(c.receipt for c in src.result.decisions)
        assert previews(world.data, world.scope) == 0 and world.rows()[key.item][:2] == ("watching", 1)
    world.record("return", revision=2, deadline=at(2, 12, 23, 59))      # positive control: the record catches up
    lifted = world.checkin(at(2, 12, 9), (world.item("return", revision=2, raw=CORRECTION),))
    c = choice(lifted, key)
    assert world.rows()[key.item] == ("watching", 2, int(at(2, 12, 23, 59).timestamp()))
    assert c.reason == "preview" and c.receipt and previews(world.data, world.scope) == 1
    silent_store(world.data)


def test_policy_or_snapshot_swap_aborts_batch(world):
    world.record("hotel")
    world.checkin(at(12, 16, y=2026), (world.item("hotel"),))
    source = world.feed()
    def swap(keys):
        source.policy = replace(POLICY, minimum_confidence=0)
        return world.snapshot(keys)
    source.snapshot = swap
    world.now = at(1, 6)
    tick.run(now=at(1, 6), practice_feed=source)
    assert source.result is None
    other = world.feed()
    def read():
        other.snapshot = world.snapshot
        return ()
    other.read = read
    tick.run(now=at(1, 6, 9, 30), practice_feed=other)
    assert other.result is None
    with closing(store.open_store(world.data)) as db:
        assert not db.execute("SELECT 1 FROM sqlite_master WHERE name='practice_replies'").fetchone()


def test_slow_release_snapshot_invalidates_preview(world):
    world.record("hotel")
    world.checkin(at(12, 16, y=2026), (world.item("hotel"),))
    slow = world.checkin(at(1, 6), clock=lambda: at(1, 6, 9, 20))
    assert choice(slow, world.key("hotel")).reason == "stale"
    changed = iter([world.snapshot, lambda keys: {k: replace(v, confidence=96) for k, v in world.snapshot(keys).items()}])
    flips = world.feed()
    calls = []
    def snap(keys):
        calls.append(keys)
        return next(changed)(keys)
    flips.snapshot = snap
    world.now = at(1, 6, 9, 30)
    tick.run(now=world.now, practice_feed=flips)
    assert choice(flips, world.key("hotel")).reason == "changed" and len(calls) == 2
    with closing(store.open_store(world.data)) as db:
        assert not db.execute("SELECT 1 FROM sqlite_master WHERE name='practice_replies'").fetchone()


def test_later_survives_new_revision(world):
    world.record("hotel")
    key = world.key("hotel")
    world.checkin(at(12, 16, y=2026), (world.item("hotel"),))
    receipt = choice(world.checkin(at(1, 6)), key).receipt
    assert world.respond(receipt, "later", at(1, 6, 9, 30), until=at(1, 7, 12))
    world.record("hotel", revision=2)
    moved = world.checkin(at(1, 7), (world.item("hotel", revision=2),))
    assert moved.result.admitted == 1 and reasons(moved) == {key: "deferred"}
    assert choice(world.checkin(at(1, 7, 12)), key).reason == "preview"


def test_record_ahead_of_mail_never_starts_a_watch(world):
    world.record("hotel", revision=2)
    first = world.checkin(at(12, 16, y=2026), (world.item("hotel"),))
    assert first.result.admitted == 0 and world.rows() == {}

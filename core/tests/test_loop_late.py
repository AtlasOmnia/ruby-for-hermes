"""Late evidence and corrections (review F1-F5) through the real tick. Offline, fictional, zero delivery.

F1 a record that arrives after day-only mail, same revision, upgrades the watch in place.
F2 the same day-only mail re-delivered with an agreeing record is an upgrade, never a conflict.
F3 held (ambiguous) mail whose record arrives a check-in later is watched from the record.
F4 a held newer revision keeps fencing the older generation after it leaves the batch; stale receipts die.
F5 a `later` binds to the generation it answered; a correction is surfaced before its own deadline.
Every trusted synthetic record is explicitly ``authenticated=True``.
"""
from contextlib import closing
from dataclasses import replace
from datetime import timedelta
import re

import pytest

from ruby import responsibilities as ledger, shadow_loop as sl, store, watch_controls as ctl
from test_loop_ledger import EXACT, at, choice, frame, reasons, silent_store, world  # noqa: F401
from test_loop_integration import CUTOFF, HEDGED, INJECTED, TEMPLATE

RENEW_17 = frame("Your sketch library membership", "<html><body><p>Inkspool Plus</p><p>Your annual subscription "
                 "will automatically renew on <strong>February 17, 2027</strong>. We will charge $48 to your "
                 "saved payment method.</p></body></html>")


def trusted(world, kind, **kw):
    world.record(kind, **{"authenticated": True, **kw})


def got(src, key):
    out = dict(src.result.waiting)
    out.update(zip(src.result.keys, src.result.decisions))
    return out.get(key)


def holds(world):
    with closing(store.open_store(world.data)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='practice_holds'").fetchone():
            return []
        return db.execute("SELECT * FROM practice_holds WHERE scope=?", (world.scope,)).fetchall()


# ---------------------------------------------------------------- F1 late same-revision proof

def test_F1_late_record_upgrades_day_only_watch_in_place(world):
    key = world.key("return")
    first = world.checkin(at(12, 16, y=2026), (world.item("return"),))
    assert reasons(first) == {key: "review_only"}
    assert world.rows()[key.item] == ("watching", 1, int(at(2, 14, 0).timestamp()))
    assert choice(world.checkin(at(2, 9, 12)), key).reason != "preview"        # still no record: day-only
    trusted(world, "return")                                                   # exact, same revision, same day
    early = world.checkin(at(2, 9, 18))
    c = got(early, key)
    assert c.reason == "early" and c.notify_at == EXACT["return"] - timedelta(hours=120)
    assert world.rows()[key.item] == ("watching", 1, int(EXACT["return"].timestamp()))   # upgraded, not a new generation
    c = choice(world.checkin(at(2, 10)), key)
    assert c.reason == "preview" and c.receipt and "exact_terms" in c.why
    assert reasons(world.checkin(at(2, 11))) == {key: "duplicate"}
    silent_store(world.data)


@pytest.mark.parametrize("change", [
    {"deadline": at(2, 13, 23, 59)},     # a different local day
    {"authenticated": False},           # the source did not vouch for the record
    {"revision": 2},                    # a newer generation is not a same-revision upgrade
    {"corroborated": False},
    {"permitted": False},
    {"seen": at(12, 15, y=2026)},       # observed before the mail: chronology / stale
], ids=["day", "unauthenticated", "newer_revision", "uncorroborated", "permission", "chronology"])
def test_F1_late_record_never_upgrades_unless_every_gate_holds(world, change):
    key = world.key("return")
    world.checkin(at(12, 16, y=2026), (world.item("return"),))
    trusted(world, "return", **change)
    src = world.checkin(at(2, 10))
    c = choice(src, key)
    assert c.reason != "preview" and c.receipt is None
    assert world.rows()[key.item] == ("watching", 1, int(at(2, 14, 0).timestamp()))     # day-only row untouched


def test_F1_in_place_upgrade_rewrites_only_the_exact_day_only_row(world):
    key = world.key("return")
    world.checkin(at(12, 16, y=2026), (world.item("return"),))
    with closing(store.open_store(world.data)) as db:
        row = db.execute("""SELECT revision,evidence,checked_at,next_check,deadline FROM responsibilities
            WHERE item=?""", (key.item,)).fetchone()
        old = ledger.Signal(key, *row)
        new = ledger.Signal(key, 1, "e" * 64, old.checked_at, old.next_check, int(EXACT["return"].timestamp()))
        now = int(at(2, 10).timestamp())
        db.execute("BEGIN IMMEDIATE")
        for wrong in ({"evidence": "f" * 64}, {"checked_at": old.checked_at - 1}, {"deadline": old.deadline + 1},
                      {"revision": 2}):
            assert not sl._upgrade(db, replace(old, **wrong), replace(new, **{k: v for k, v in wrong.items()
                                                                                      if k == "revision"}), now)
        assert not sl._upgrade(db, old, replace(new, deadline=now), now)          # never to an elapsed instant
        assert sl._upgrade(db, old, new, now)
        db.rollback()


# ---------------------------------------------------------------- F2 re-delivered mail + agreeing record

def test_F2_redelivered_day_only_mail_with_agreeing_record_is_an_upgrade_not_a_conflict(world):
    key = world.key("return")
    world.checkin(at(12, 16, y=2026), (world.item("return"),))
    trusted(world, "return")
    src = world.checkin(at(2, 10), (world.item("return"),))
    c = choice(src, key)
    assert c.reason == "preview" and "terms_conflict" not in c.why and c.receipt
    assert src.health.status == "ok" and world.rows()[key.item] == ("watching", 1, int(EXACT["return"].timestamp()))


def test_F2_disagreeing_record_still_reports_disagreement(world):
    key = world.key("return")
    world.checkin(at(12, 16, y=2026), (world.item("return"),))
    trusted(world, "return", deadline=at(2, 11, 23, 59))
    c = choice(world.checkin(at(2, 10), (world.item("return"),)), key)
    assert c.reason == "disagreement" and c.receipt is None
    assert world.rows()[key.item] == ("watching", 1, int(at(2, 14, 0).timestamp()))


# ---------------------------------------------------------------- F3 held mail + delayed record

def test_F3_held_template_then_late_record_is_watched_and_surfaces_once(world):
    key = world.key("hotel")
    first = world.checkin(at(12, 16, y=2026), (world.item("hotel", raw=TEMPLATE),))
    assert first.result.review == 1 and world.rows() == {} and len(holds(world)) == 1
    stored = repr(holds(world))
    assert "2027-01-13" not in stored and "January" not in stored           # the claim is a keyed digest only
    trusted(world, "hotel", deadline=CUTOFF)
    src = world.checkin(at(1, 11))
    c = choice(src, key)
    assert c.reason == "preview" and c.receipt
    assert world.rows()[key.item] == ("watching", 1, int(CUTOFF.timestamp()))
    assert holds(world)[0][8] == 1                                          # the hotel kind is lifted, others stay held
    assert reasons(world.checkin(at(1, 12))) == {key: "duplicate"}
    silent_store(world.data)


@pytest.mark.parametrize("raw,change", [
    (TEMPLATE, {"deadline": at(1, 15, 15, 0)}),      # a date the mail names, but not as the cancellation term
    (TEMPLATE, {"authenticated": False}),
    (TEMPLATE, {"revision": 2}),
    (HEDGED, {}),                                     # no claim: never corroborable
    (INJECTED, {}),                                   # unverified tail: never corroborable
], ids=["other_day", "unauthenticated", "newer_record", "hedged", "injected"])
def test_F3_late_record_never_lifts_an_unclaimed_or_mismatched_hold(world, raw, change):
    world.checkin(at(12, 16, y=2026), (world.item("hotel", raw=raw),))
    trusted(world, "hotel", **{"deadline": CUTOFF, **change})
    src = world.checkin(at(1, 11))
    assert world.rows() == {} and not any(c.receipt for c in src.result.decisions)


# ---------------------------------------------------------------- F4 durable holds, stale receipts

@pytest.mark.parametrize("raw", [INJECTED, HEDGED], ids=["unverified_tail", "reviewable_no_claims"])
def test_F4_newer_held_revision_keeps_fencing_across_restarts(world, raw):
    trusted(world, "hotel")                                         # the record still reports revision 1
    key = world.key("hotel")
    world.checkin(at(12, 16, y=2026), (world.item("hotel"),))
    held = world.checkin(at(1, 6), (world.item("hotel", revision=2, raw=raw),))
    assert reasons(held) == {key: "review_only"}
    for when in (at(1, 6, 10), at(1, 7), at(1, 8, 12)):           # fresh store, no mail, every later check-in
        src = world.checkin(when)
        assert reasons(src) == {key: "review_only"} and not any(c.receipt for c in src.result.decisions)
    assert world.rows()[key.item][:2] == ("watching", 1)
    world.checkin(at(1, 9))                                         # rev 1 expired: nothing left to fence
    assert world.rows()[key.item][0] == "expired"
    silent_store(world.data)


def test_F4_receipt_issued_before_the_hold_is_refused(world):
    trusted(world, "hotel")
    key = world.key("hotel")
    world.checkin(at(12, 16, y=2026), (world.item("hotel"),))
    r1 = choice(world.checkin(at(1, 6)), key).receipt
    assert r1
    world.checkin(at(1, 6, 10), (world.item("hotel", revision=2, raw=INJECTED),))
    for label in ("handled", "later", "dismiss", "useful"):
        assert not world.respond(r1, label, at(1, 6, 10, 30), until=at(1, 7) if label == "later" else None)
    assert world.rows()[key.item][:2] == ("watching", 1)


def test_F4_hold_does_not_block_a_newer_corroborated_generation(world):
    trusted(world, "hotel")
    key = world.key("hotel")
    world.checkin(at(12, 16, y=2026), (world.item("hotel"),))
    world.checkin(at(1, 5), (world.item("hotel", revision=2, raw=HEDGED),))
    trusted(world, "hotel", revision=3)
    src = world.checkin(at(1, 6), (world.item("hotel", revision=3),))
    c = choice(src, key)
    assert world.rows()[key.item][:2] == ("watching", 3) and c.reason == "preview" and c.receipt


def test_F4_same_revision_replay_of_the_older_generation_stays_fenced(world):
    trusted(world, "hotel")
    key = world.key("hotel")
    world.checkin(at(12, 16, y=2026), (world.item("hotel"),))
    world.checkin(at(1, 5), (world.item("hotel", revision=2, raw=HEDGED),))
    src = world.checkin(at(1, 6), (world.item("hotel"),))          # the rev-1 mail delivered again
    assert reasons(src) == {key: "review_only"} and not any(c.receipt for c in src.result.decisions)


# ---------------------------------------------------------------- F5 deferral binds to the generation

def test_F5_later_on_old_generation_never_defers_the_correction(world):
    trusted(world, "renewal")                                       # rev 1: Feb 20 00:00
    key = world.key("renewal")
    world.checkin(at(12, 16, y=2026), (world.item("renewal"),))
    r1 = choice(world.checkin(at(2, 15)), key).receipt
    assert r1 and world.respond(r1, "later", at(2, 15, 9, 30), until=at(2, 19))
    trusted(world, "renewal", revision=2, deadline=at(2, 17, 0))    # correction moves the charge earlier
    src = world.checkin(at(2, 16), (world.item("renewal", revision=2, raw=RENEW_17),))
    assert world.rows()[key.item][:2] == ("watching", 2)
    c = got(src, key)
    assert c.reason == "preview" and c.receipt and c.decide_by <= at(2, 17, 0)
    assert not world.respond(r1, "handled", at(2, 16, 9, 30))       # the old generation's receipt is refused


def test_F5_later_still_defers_its_own_generation_and_identical_reissue(world):
    trusted(world, "hotel")
    key = world.key("hotel")
    world.checkin(at(12, 16, y=2026), (world.item("hotel"),))
    r1 = choice(world.checkin(at(1, 6)), key).receipt
    assert world.respond(r1, "later", at(1, 6, 9, 30), until=at(1, 7, 12))
    assert got(world.checkin(at(1, 6, 18)), key).reason == "deferred"
    trusted(world, "hotel", revision=2)                             # same terms, re-issued revision
    moved = world.checkin(at(1, 7), (world.item("hotel", revision=2),))
    assert reasons(moved) == {key: "deferred"} and got(moved, key).notify_at == at(1, 7, 12)
    assert choice(world.checkin(at(1, 7, 12)), key).reason == "preview"


# ---------------------------------------------------------------- forget, revoke, expiry, privacy

def _held_world(world):
    world.grant = ctl.command(world.data, "opt-in")["grant"]
    trusted(world, "hotel")
    world.checkin(at(12, 16, y=2026), (world.item("hotel"),))
    world.checkin(at(1, 5), (world.item("hotel", revision=2, raw=HEDGED),))
    assert len(holds(world)) == 1


def test_forget_drops_the_hold_with_the_watch(world):
    _held_world(world)
    token = ctl.command(world.data)["watches"][0]["token"]
    assert ctl.command(world.data, "forget", token=token)["watches"] == []
    assert holds(world) == []
    src = world.checkin(at(1, 6), (world.item("hotel", revision=2, raw=HEDGED),))
    assert holds(world) == [] and src.result.due == 0               # a forgotten occurrence keeps only its tombstone


def test_revoke_drops_every_hold_of_the_scope(world):
    _held_world(world)
    assert ctl.command(world.data, "revoke")["state"] == "revoked"
    assert holds(world) == []


def test_unwatched_hold_expires(world):
    world.checkin(at(12, 16, y=2026), (world.item("hotel", occ="x", raw=HEDGED),))
    assert len(holds(world)) == 1 and world.rows() == {}
    world.checkin(at(12, 29, y=2026))
    assert len(holds(world)) == 1
    world.checkin(at(12, 31, y=2026))                               # 14 days, nothing left to fence
    assert holds(world) == []


def test_hold_rows_store_only_digests_and_numbers(world):
    _held_world(world)
    world.checkin(at(1, 5, 10), (world.item("hotel", occ="t", raw=TEMPLATE),))
    for row in holds(world):
        texts = [v for v in row if isinstance(v, str)]
        assert all(re.fullmatch(r"[0-9a-f]{64}( [0-9a-f]{64})*|", t) for t in texts), row
        assert all(isinstance(v, (str, int)) for v in row)
    silent_store(world.data)

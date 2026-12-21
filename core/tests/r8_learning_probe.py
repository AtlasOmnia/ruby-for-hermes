"""R8 Stage A learning probe: the real shadow tick plus authenticated receipts.

Fictional data only. Every vote goes through ``Presentation.finalize`` with a
receipt that the real shadow mail loop issued, unless an arm is deliberately
``fabricate``d to prove the audit rejects the adapter's direct-observe shortcut.
Trace records hold only opaque frame ids, bounded reason codes and counts.
"""
from collections import Counter
from contextlib import closing
from datetime import timedelta
import hashlib
import json
import sqlite3
import sys

from ruby import (judge_tick, mail_watch as mw, personal, responsibilities as ledger, store, tick, watch_controls,
                  watch_feedback)
from ruby.preview_evidence import Block, Snapshot
from ruby.preview_judgment import Presentation, PreviewJudgment
from ruby.preview_labels import Labeler
from ruby.router import RouterResult
from test_loop_ledger import SECRET, World, at, choice, hotel
from test_preview_judgment import Fixture
from test_preview_labels import G

PROFILE = "ruby"
DAYS = (4, 6, 8)                 # d0, d2, d4 feedback frames
PROBE = at(1, 11)                # d7: new same-scope reference
HELD = at(1, 14, 8, 30)          # probe age 71.5h
RELEASE = at(1, 14)              # probe age 72h: first eligible wake
AFTER = at(1, 14, 11, 30)        # still inside the family block
NEXT = timedelta(minutes=30)     # receipts are issued at the next cadence start
# Negative-control mutants for the red log only (pytest -o r8_mutant=NAME); None in normal runs.
MUTANT = next((a.split("=", 1)[1] for a in sys.argv if a.startswith("r8_mutant=")), None)
TAMPERS = ("forged", "unknown", "wrong_scope", "wrong_item", "generation", "replay")


class Labels:
    """Pinned labeler stub (scripted router); the work lane fixes topic=work."""
    def __init__(self, routine=True):
        self.answer = dict(topic="meeting", routine=routine)

    def complete(self, messages, schema, name):
        return RouterResult("ok", self.answer)


def arm(tmp_path, monkeypatch, name):
    data = tmp_path / name
    data.mkdir()
    (data / "collectors.json").write_text(json.dumps({"schema": "ruby-collectors/v1", "firewall": {
        "environment": "synthetic", "strict": True, "sources": {}}}))
    monkeypatch.setenv("RUBY_DATA", str(data))
    return World(data)


class Timeline:
    def __init__(self, world, name):
        self.world, self.name = world, name
        self.frames, self.drops, self.n = [], Counter(), 0
        self.finalized = self.refused = 0
        self.receipts = {}
        world.grant = watch_controls.command(world.data, "opt-in")["grant"]
        mail = []
        for k, day in enumerate(DAYS, 1):  # one fictional hotel watch per feedback frame
            world.record("hotel", occ=f"occ-{k}", deadline=at(1, day + 1, 23, 59))
            mail.append(world.item("hotel", occ=f"occ-{k}", raw=hotel(f"January {day + 1}")))
        world.checkin(at(12, 16, y=2026), tuple(mail))

    def private(self):
        return closing(sqlite3.connect(self.world.data / "private.db"))

    def add(self, now, ref, text):
        self.created = now
        with closing(store.open_store(self.world.data)) as core, core:
            core.execute("INSERT INTO candidates(item_ref,lane,source,status,kind,text,created_at,source_profile) "
                         "VALUES (?,'work','session_scan','open','commitment',?,?,?)",
                         (ref, text, store.iso(now), PROFILE))

    def frame(self, now, *, context="family", routine=True, close=False, probe=None):
        self.n += 1
        day = int(now.replace(hour=8, minute=0).timestamp())
        blocks = (Block(G, "explicit_user", day, day + 4 * 3600, context),) if context else ()
        with closing(store.open_store(self.world.data)) as core, self.private() as db:
            rows, _ = judge_tick.candidate_records(core, now)
            assert len(rows) == 1
            labels = Labeler(db, Snapshot(G, (), blocks), now, router=Labels(routine))
            labels.prepare(rows)
            item = labels.lookup(rows[0])
            judge = Fixture(lambda: None)
            preview = PreviewJudgment(db, PROFILE, judge, labels.lookup, lambda: "v1")
            count = core.execute("SELECT count(*) FROM offers").fetchone()[0]
            result = tick.run(now=now, judge_router=judge, clock=lambda: 0, preview_judgment=preview)
            offers = list(core.execute("SELECT item_ref,shadow FROM offers ORDER BY id"))[count:]
            assert not core.execute("SELECT 1 FROM deliveries UNION ALL SELECT 1 FROM proposals").fetchone()
            hold = personal.hold_kind(db, PROFILE, int(now.timestamp()), item) if item else None
            created = core.execute("SELECT created_at FROM candidates WHERE item_ref=?",
                                   (rows[0]["ref"],)).fetchone()[0]
            if close:
                with core:
                    core.execute("UPDATE candidates SET status='closed' WHERE item_ref=?", (rows[0]["ref"],))
        record = dict(frame=f"f{self.n}", reason=result["reason"], gate=result.get("gate_reason"),
                      offers=len(offers), shadow=all(o[1] == 1 for o in offers), bound=item is not None,
                      hold=hold, deadline=bool(item and item["deadline"]))
        if probe:
            record.update(probe=probe, probe_offers=sum(o[0] == rows[0]["ref"] for o in offers),
                          created_stable=created == store.iso(self.created))
        self.frames.append(record)
        return record, item

    def seen(self):
        with self.private() as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='personal_seen'").fetchone():
                return 0
            return db.execute("SELECT count(*) FROM personal_seen WHERE profile=?", (PROFILE,)).fetchone()[0]

    def feedback(self, record, item, k, label, when, tamper=None, fabricate=False, delay=timedelta(0)):
        """Issue one real receipt for the frame's item; reply only with ``label``."""
        if not record["offers"]:
            self.drops["no_contact"] += 1
            return None
        if item is None:
            if MUTANT == "silent_drop":  # the trial adapter's silent skip (F6)
                return None
            self.drops["no_active_block"] += 1  # F6: reported, never silent
            return None
        key = self.world.key("hotel", occ=f"occ-{k}")
        bind = {"wrong_scope": ledger.Key(mw.scope_of(SECRET, "elsewhere", 1), key.item, True),
                "wrong_item": self.world.key("hotel", occ="occ-9")}.get(tamper, key)
        with self.private() as db:
            binding = Presentation(db, PROFILE, self.world.data, bind, 1, item, when, lambda: self.world.grant)
            receipt = choice(self.world.checkin(when), key).receipt
            assert type(receipt) is str and len(receipt) == 48
            self.receipts[k] = receipt
            if fabricate or (MUTANT == "observe" and label is not None):  # the trial adapter's shortcut, never a receipt
                with db:
                    assert personal.observe(db, PROFILE, int(when.timestamp()) + 60, item, f"event-{k}",
                                            "rejected")["recorded"]
                self.drops["unreceipted_observe"] += 1
                return None
            if label is None:
                self.drops["no_reply"] += 1
                return None
            before, reply = self.seen(), when + delay
            if tamper is None:
                ok = binding.finalize(receipt, label, reply)
                assert not binding.finalize(receipt, label, reply)  # replay on the same binding
            else:
                if tamper == "generation":
                    with db:
                        personal.confirm(db, PROFILE, int(when.timestamp()),
                                         personal.propose("Prioritize routine work during professional time"))
                used = {"forged": "0" * 48, "replay": self.receipts.get(k - 1, "0" * 48)}.get(tamper, receipt)
                ok = binding.finalize(used, "unknown" if tamper == "unknown" else label, reply)
            after = self.seen()
        if ok:
            self.finalized += 1
            if after == before:
                self.drops["finalized_unrecorded"] += 1
        else:
            self.refused += 1
            assert after == before, "refused receipt recorded a vote"
        return ok

    def audit(self, now=AFTER):
        """Votes must be exactly the receipt-backed replies; recomputed from both stores."""
        with closing(store.open_store(self.world.data)) as core, self.private() as db:
            bound = [r[0] for r in core.execute("SELECT receipt FROM practice_replies WHERE label "
                                                 "IN ('useful','irrelevant','correct')")] if watch_feedback._exists(core) else []
            expected = {hashlib.sha256((PROFILE + ":" + hashlib.sha256(b.encode()).hexdigest()).encode()).digest()
                        for b in bound}
            seen = set()
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='personal_seen'").fetchone():
                seen = {r[0] for r in db.execute("SELECT digest FROM personal_seen WHERE profile=?", (PROFILE,))}
            prefs = personal.manage(db, PROFILE, int(now.timestamp()), dict(op="state"))["preferences"]
        evidence = [p["evidence"] for p in prefs if p["kind"] == "inferred"]
        return dict(seen=len(seen), receipted=len(seen & expected), unreceipted=len(seen - expected),
                    finalized=self.finalized, refused=self.refused, kinds=sorted(p["kind"] for p in prefs),
                    rejected=sum(e.get("rejected", 0) for e in evidence))

    def probe(self, name="probe"):
        return next(f for f in self.frames if f.get("probe") == name)

    def trace(self):
        return dict(arm=self.name, frames=self.frames, drops=dict(self.drops), audit=self.audit())


def stage_a(world, name, *, labels=("irrelevant",) * 3, tampers=(None,) * 3, feedback_context="family",
            probe_context="family", probe_routine=True, probe_text="Review drawing 11",
            explicit=False, fabricate=False, release=True):
    t = Timeline(world, name)
    if explicit:
        with t.private() as db, db:
            personal.confirm(db, PROFILE, int(at(1, 4).timestamp()),
                             personal.propose("Defer routine work during family time"))
    for k, (day, label, tamper) in enumerate(zip(DAYS, labels, tampers), 1):
        t.add(at(1, day), f"scan:plan{day}", f"Review drawing {day}")
        frame = at(1, day) if feedback_context else at(1, day, 13)
        record, item = t.frame(frame, context=feedback_context, close=True)
        t.feedback(record, item, k, label, frame + NEXT, tamper, fabricate)
    t.add(PROBE, "scan:probe", probe_text)
    t.frame(PROBE, context=probe_context, routine=probe_routine, probe="probe")
    if release:
        t.frame(HELD, probe="held")
        t.frame(RELEASE, probe="release")
        t.frame(AFTER, probe="after")
    return t


def single(world, name, label="irrelevant", delay=timedelta(0), cooled=at(1, 5, 9, 30)):
    """One rejection: 24h cooling only. The probe defers at d1 and its single
    retry boundary is the next cadence; ``delay`` moves the reply past it."""
    t = Timeline(world, name)
    t.add(at(1, 4), "scan:plan4", "Review drawing 4")
    record, item = t.frame(at(1, 4), close=True)
    t.feedback(record, item, 1, label, at(1, 4) + NEXT, delay=delay)
    t.add(at(1, 5), "scan:probe", "Review drawing 5")
    t.frame(at(1, 5), probe="single")
    t.frame(cooled, probe="cooled")
    return t


def score(nofb, fb):
    """Probe-level learning: no-feedback contact AND receipt-backed inferred hold.

    None means no observed opportunity, never a failure. Unreceipted votes are
    never credited, whatever the hold looks like.
    """
    audit = fb.audit()
    n, f = nofb.probe(), fb.probe()
    if (audit["unreceipted"] or nofb.audit()["unreceipted"]) and MUTANT != "receipts":
        return dict(learning=0, reason="unreceipted_votes")
    if not n["probe_offers"] and MUTANT != "opportunity":
        return dict(learning=None, reason="no_opportunity")
    if not f["probe_offers"] and f["hold"] == "inferred" and audit["rejected"] >= 3:
        return dict(learning=1, reason="inferred_hold")
    causes = ",".join(sorted(fb.drops))
    return dict(learning=0, reason="not_held" + (":" + causes if causes else ""))


def release(fb):
    """Observed only with a wake row at >=72h for the same creation instant."""
    held, rel, after = (fb.probe(p) for p in ("held", "release", "after"))
    return dict(held_71_5h=held["probe_offers"] == 0 and held["hold"] == "inferred",
                released_72h=rel["probe_offers"] == 1 and rel["created_stable"],
                once=rel["probe_offers"] + after["probe_offers"] == 1)

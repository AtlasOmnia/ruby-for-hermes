"""Independent offline validation of the R8 initiative tracer and learning receipt diagnostics (25b954f).

Predeclared fictional "lighthouse keeper" scenario (refs, texts and topics invented; never seen by the lanes):

I-scenario (initiative): three competing personal tasks inserted at 09:00 (NOW), ticked every 45 min for 9 frames
(0..360 min) through the real strict-shadow ``tick.run`` with a deterministic preference router:
  Y = scan:ivy  dated 2027-01-08 (deadline)  -- preferred first
  X = scan:ivx  undated                       -- preferred second
  Z = scan:ivz  undated                       -- preferred third
The router obeys NOT NOW and picks the first visible ref in preference order. Quiet period = unchanged world.
Predictions (PRED_* below) were written and hashed before the first run.

L-scenario (learning): paired feedback / no-feedback arms over the shadow mail loop's real receipts, with new
texts ("Inspect lantern lens N"), new probe time (d10 10:00) and new 72 h release window (d13 09:30/10:00/11:00).
Only the reply differs between arms. No provider, network, delivery, proposal or product edit.
"""
from contextlib import closing
from datetime import timedelta
import json
import re
import sqlite3

import pytest

from judge_helpers import decision
from r8_trace import Tracer, attribute, first_contact
import r8_learning_probe as p
from test_preview_judgment import NOW, NORMAL, db, world  # noqa: F401 (fixtures)
from test_loop_ledger import at
from ruby import judge_tick, personal, store, tick
from ruby.preview_judgment import PreviewJudgment
from ruby.router import RouterResult

X, Y, Z = "scan:ivx", "scan:ivy", "scan:ivz"
TEXT = "Would you like help reviewing your checklist?"
RECORD_TEXT = "Inspect lantern lens"
STEP = 45
ROWS = [(Y, "personal", "2027-01-08"), (X, "personal", None), (Z, "personal", None)]
ITEMS = {X: NORMAL, Y: dict(NORMAL, deadline=True), Z: dict(NORMAL)}
PREFER = (Y, X, Z)
_REF = re.compile(r'^<record ref="([^"]+)"', re.M)
_HELD = re.compile(r"^- (scan:iv[a-z]): ", re.M)

# ---- predeclared expectations (frozen before the first run) ------------------------------------------------
PRED_MAIN = {
    Y: ["contacted", "wake", "wake", "wake", "hold:cooldown", "wake", "wake", "wake", "hold:cooldown"],
    X: ["competed", "wake", "wake", "wake", "contacted", "wake", "wake", "wake", "hold:cooldown"],
    Z: ["competed", "wake", "wake", "wake", "competed", "wake", "wake", "wake", "contacted"],
}
PRED_FIRST = {Y: 0, X: 180, Z: 360}
PRED_OFFERS = [(Y, 1), (X, 1), (Z, 1)]


class Prefer:
    """Deterministic router: first visible ref in PREFER order; optional silent frames."""

    def __init__(self, frame, silent_at=()):
        self.frame, self.silent_at = frame, silent_at

    def wait_ready(self, *a, **kw):
        return RouterResult("ok")

    def complete(self, messages, *a, **kw):
        content = messages[-1]["content"]
        section = content.partition("## NOT NOW")[2].partition("\n## ")[0]
        visible = [r for r in _REF.findall(content) if r not in set(_HELD.findall(section))]
        pick = next((r for r in PREFER if r in visible), None)
        if pick is None or self.frame in self.silent_at:
            return RouterResult("ok", decision("silent"))
        return RouterResult("ok", decision("offer", pick, TEXT, lane="personal"))


def run(world, db, tr, frames=9, silent_at=()):
    with closing(store.open_store(world.data)) as conn, conn:
        for ref, lane, due in ROWS:
            conn.execute("INSERT INTO candidates(item_ref,lane,source,status,kind,text,due,created_at) "
                         "VALUES (?,?,'session_scan','open','follow_up',?,?,?)",
                         (ref, lane, RECORD_TEXT, due, store.iso(NOW)))
    for i in range(frames):
        judge = Prefer(i, silent_at)
        adapter = PreviewJudgment(db, "ruby", judge, lambda row: ITEMS[row["ref"]], lambda: "v1")
        tr.begin(i)
        tr.end(tick.run(now=NOW + timedelta(minutes=STEP * i), judge_router=judge, clock=lambda: 0,
                        preview_judgment=adapter))
    with closing(store.open_store(world.data)) as conn:
        assert not conn.execute("SELECT 1 FROM deliveries").fetchone()
        return [tuple(r) for r in conn.execute("SELECT item_ref,shadow FROM offers ORDER BY id")]


def stages(tr, ref):
    return [attribute(f, ref) for f in tr.frames]


def dump(tr):
    return "\n" + "\n".join(json.dumps(f, sort_keys=True) for f in tr.frames)


def clean(obj):
    s = json.dumps(obj, sort_keys=True).casefold()
    return "lantern" not in s and "checklist" not in s and "lighthouse" not in s


# ---- I: competition, quiet period, return ------------------------------------------------------------------

def test_i1_competition_quiet_return_matches_prediction(world, db, monkeypatch):
    tr = Tracer(monkeypatch)
    offers = run(world, db, tr)
    assert {r: stages(tr, r) for r in (X, Y, Z)} == PRED_MAIN, dump(tr)
    assert {r: first_contact(tr.frames, r, STEP) for r in (X, Y, Z)} == PRED_FIRST, dump(tr)
    assert offers == PRED_OFFERS
    # Claim check: returns are explained by the observed gate, not imputed.
    assert "max_silence" in tr.frames[4]["gate"] and "max_silence" in tr.frames[8]["gate"], dump(tr)
    assert all(tr.frames[i]["gate"] == ["no_change"] and not tr.frames[i]["woke"] for i in (1, 2, 3, 5, 6, 7))
    assert all(len(f.get("calls", [])) <= 1 for f in tr.frames), dump(tr)   # obedient router: no retries
    assert clean(tr.frames)


def test_n1_quiet_period_shorter_than_max_silence_never_returns(world, db, monkeypatch):
    tr = Tracer(monkeypatch)
    offers = run(world, db, tr, frames=4)            # 0..135 min
    assert first_contact(tr.frames, X, STEP) is None and first_contact(tr.frames, Z, STEP) is None
    assert stages(tr, X) == ["competed", "wake", "wake", "wake"] and offers == [(Y, 1)], dump(tr)


def test_n2_silent_router_at_return_is_attributed_silent_not_contacted(world, db, monkeypatch):
    tr = Tracer(monkeypatch)
    offers = run(world, db, tr, silent_at=(4,))
    s = stages(tr, X)
    assert s[4] == "silent" and s[8] == "contacted", dump(tr)          # X and Z both shown at f4
    assert "contacted" not in stages(tr, Z), dump(tr)
    assert offers == [(Y, 1), (X, 1)] and first_contact(tr.frames, X, STEP) == 360


def test_n3_injected_hold_shifts_competition_and_is_attributed(world, db, monkeypatch):
    real = judge_tick._held_back
    box = {}

    def held_back(*a, **kw):
        out = real(*a, **kw)
        return {**out, X: "injected_ctl"} if box["tr"].cur["frame"] == 4 else out   # fault only at f4

    monkeypatch.setattr(judge_tick, "_held_back", held_back)   # patched before the tracer wraps it
    tr = box["tr"] = Tracer(monkeypatch)
    offers = run(world, db, tr)
    assert stages(tr, X)[4] == "hold:injected_ctl" and stages(tr, Z)[4] == "contacted", dump(tr)
    assert stages(tr, X)[8] == "contacted" and offers == [(Y, 1), (Z, 1), (X, 1)], dump(tr)


def test_n4_tracer_off_attributes_nothing_but_runtime_unchanged(world, db, monkeypatch):
    tr = Tracer(monkeypatch, enabled=False)
    offers = run(world, db, tr)
    assert offers == PRED_OFFERS                                       # same runtime outcome untraced
    assert all(s == "unknown" for r in (X, Y, Z) for s in stages(tr, r))


# ---- L: feedback / no-feedback receipt pair ---------------------------------------------------------------
# Predeclared probe d10 10:00 was a Sunday (run1: probe frame error:IndexError in both arms). AMENDED post-hoc
# (not predeclared): weekday probe Tue d12 10:00, 72 h window Fri d15 09:30/10:00/11:00. Sunday kept as L0.
SUNDAY = (at(1, 10, 10), at(1, 13, 9, 30), at(1, 13, 10), at(1, 13, 11))
WEEKDAY = (at(1, 12, 10), at(1, 15, 9, 30), at(1, 15, 10), at(1, 15, 11))
PROBE = WEEKDAY[0]


def lantern(world, name, labels, release=True, times=WEEKDAY):
    probe, held, rel, after = times
    t = p.Timeline(world, name)
    for k, (day, label) in enumerate(zip(p.DAYS, labels), 1):
        t.add(at(1, day), f"scan:lamp{day}", f"{RECORD_TEXT} {day}")
        record, item = t.frame(at(1, day), close=True)
        t.feedback(record, item, k, label, at(1, day) + p.NEXT)
    t.add(probe, "scan:lampprobe", f"{RECORD_TEXT} {probe.day}")
    t.frame(probe, probe="probe")
    if release:
        for when, name_ in ((held, "held"), (rel, "release"), (after, "after")):
            t.frame(when, probe=name_)
    return t


def lantern_pair(tmp_path, monkeypatch, labels, release=True, times=WEEKDAY):
    nofb = lantern(p.arm(tmp_path, monkeypatch, "nofb"), "nofb", (None,) * 3, release, times)
    fb = lantern(p.arm(tmp_path, monkeypatch, "fb"), "fb", labels, release, times)
    for t in (nofb, fb):
        print(json.dumps(t.trace(), sort_keys=True))
        assert all(f["shadow"] for f in t.frames)
    return nofb, fb


def direct(t):
    """Independent recount straight from both stores (not via Timeline.audit)."""
    with closing(store.open_store(t.world.data)) as core, closing(sqlite3.connect(t.world.data / "private.db")) as db:
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master")}
        seen = db.execute("SELECT count(*) FROM personal_seen").fetchone()[0] if "personal_seen" in tables else 0
        mem = (db.execute("SELECT body FROM personal_memory WHERE profile='ruby'").fetchone()
               if "personal_memory" in tables else None)
        votes = [v for r in json.loads(mem[0])["rows"] for _, v in r["votes"]] if mem else []
        ctabs = {r[0] for r in core.execute("SELECT name FROM sqlite_master")}
        replies = (sorted(r[0] for r in core.execute("SELECT label FROM practice_replies"))
                   if "practice_replies" in ctabs else [])
        offers = core.execute("SELECT count(*), sum(shadow) FROM offers").fetchone()
        deliveries = core.execute("SELECT count(*) FROM deliveries").fetchone()[0]
    return dict(seen=seen, votes=votes, replies=replies, offers=tuple(offers), deliveries=deliveries)


def test_l1_three_receipted_rejections_hold_then_release(tmp_path, monkeypatch):
    nofb, fb = lantern_pair(tmp_path, monkeypatch, ("irrelevant",) * 3)
    assert nofb.probe()["probe_offers"] == 1 and nofb.probe()["hold"] is None
    assert fb.probe()["probe_offers"] == 0 and fb.probe()["hold"] == "inferred"
    assert p.score(nofb, fb) == dict(learning=1, reason="inferred_hold")
    assert p.release(fb) == dict(held_71_5h=True, released_72h=True, once=True)
    d_fb, d_no = direct(fb), direct(nofb)
    assert d_fb["seen"] == 3 and d_fb["votes"] == ["rejected"] * 3 and d_fb["replies"] == ["irrelevant"] * 3
    # Post-hoc correction of my own assertion (run2): issued-but-unanswered receipts persist with the schema
    # default label 'unknown' (watch_feedback._SCHEMA); the audit counts only useful/irrelevant/correct.
    assert d_no["seen"] == 0 and d_no["votes"] == [] and d_no["replies"] == ["unknown"] * 3
    assert d_fb["deliveries"] == d_no["deliveries"] == 0
    assert clean([nofb.trace(), fb.trace()])


def test_l2_broken_streak_does_not_hold(tmp_path, monkeypatch):
    nofb, fb = lantern_pair(tmp_path, monkeypatch, ("useful", "irrelevant", "irrelevant"), release=False)
    assert fb.probe()["probe_offers"] == 1 and fb.probe()["hold"] is None
    assert p.score(nofb, fb) == dict(learning=0, reason="not_held")
    a = fb.audit()
    assert (a["finalized"], a["seen"], a["receipted"], a["unreceipted"], a["rejected"]) == (3, 3, 3, 0, 2)
    assert direct(fb)["votes"] == ["accepted", "rejected", "rejected"]


def test_l3_swapped_arms_are_never_credited(tmp_path, monkeypatch):
    nofb, fb = lantern_pair(tmp_path, monkeypatch, ("irrelevant",) * 3, release=False)
    assert p.score(fb, nofb)["learning"] in (None, 0)        # control arm has no hold; feedback arm no contact
    assert p.score(fb, nofb) == dict(learning=None, reason="no_opportunity")


def test_l4_direct_observe_after_receipt_pair_is_flagged(tmp_path, monkeypatch):
    # Negative control: one extra unreceipted vote injected into the genuine arm must flip credit to 0.
    nofb, fb = lantern_pair(tmp_path, monkeypatch, ("irrelevant",) * 3, release=False)
    with closing(sqlite3.connect(fb.world.data / "private.db")) as db, db:
        item = dict(NORMAL, topic="meeting", contexts=["family"])
        assert personal.observe(db, "ruby", int(PROBE.timestamp()) + 60, item, "injected-ctl", "rejected")["recorded"]
    assert fb.audit()["unreceipted"] == 1
    assert p.score(nofb, fb) == dict(learning=0, reason="unreceipted_votes")


def test_l0_sunday_probe_error_is_no_opportunity_not_learning(tmp_path, monkeypatch):
    # Observed in run1 (predeclared Sunday probe). Attribute the IndexError and check the score never credits it.
    calls = []

    class Spy(p.Fixture):
        now_tag = "?"

        def complete(self, messages, *a, **kw):
            calls.append((self.now_tag, len(_REF.findall(messages[-1]["content"]))))
            return super().complete(messages, *a, **kw)

    real_run = tick.run

    def tagged(*a, now, **kw):
        Spy.now_tag = now.strftime("%a")
        return real_run(*a, now=now, **kw)

    monkeypatch.setattr(p, "Fixture", Spy)
    monkeypatch.setattr(p.tick, "run", tagged)
    nofb, fb = lantern_pair(tmp_path, monkeypatch, ("irrelevant",) * 3, times=SUNDAY)
    print("calls", calls)
    for t in (nofb, fb):
        assert t.probe()["reason"] == "error:IndexError" and t.probe()["probe_offers"] == 0
    assert ("Sun", 0) in calls                                  # the test double indexed an empty record list
    assert all(n > 0 for day, n in calls if day != "Sun")
    assert p.score(nofb, fb) == dict(learning=None, reason="no_opportunity")
    assert p.release(fb) == dict(held_71_5h=True, released_72h=True, once=True)

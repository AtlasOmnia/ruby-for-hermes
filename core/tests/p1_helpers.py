"""P1 (anticipation, log only) fixtures: an invented replay night and a stub router. Every record is invented.

Night 2026-11-23 (Monday; the dream window opens 23:30). The fire is 00:30 on Tuesday 2026-11-24, so the 48 h horizon
runs to 00:30 on Thursday 2026-11-26. Router I/O goes through ``router_helpers.FakeTransport`` (in-process, no
socket); the calendar comes from a stub ``calendar_fn``; nothing touches the network or a real data dir.
"""
from __future__ import annotations

import json
from datetime import timedelta

from conftest import et
from judge_helpers import FETCHED, MODEL, cal, mail, task
from router_helpers import FakeClock, FakeTransport, completion_doc, models_doc, slots_doc
from ruby import router, store
from ruby.collectors import base
from ruby.collectors import notes as cnotes

NIGHT = "2026-11-23"
FIRE = et(2026, 11, 24, 0, 30)
DAY = et(2026, 11, 23, 18, 0)        # the last tick of the reviewed day
PLACE = "Room 12 Main Building"       # a WORK place: must never reach a prompt or a row
BODY_CANARY = "BODY-CANARY-7f3e"      # a mail body: must never reach a prompt or a row
FREE_TEXT_CANARY = "FREETEXT-CANARY-91c"
MAX_TOKENS = 2048                     # R2: the stub router's max_tokens -> the pass asks for at most 8 needs


def prep_doc(**over) -> dict:
    return {"schema": "ruby-prep/v1", "mode": "log", **over}


def write_prep(data_dir, doc=None, raw: str | None = None):
    d = data_dir / "controls"
    d.mkdir(exist_ok=True)
    (d / "prep.json").write_text(raw if raw is not None else json.dumps(doc if doc is not None else prep_doc()))


def obsidian_note(key: str, title: str, lane="personal"):
    """A note record as the tick snapshot keeps it (title / folder / body are dropped before saving)."""
    return base.record(lane, "notes_obsidian", f"note:obsidian:{cnotes.key_hash(key)}", FETCHED,
                       title=title, title_hash=cnotes.title_hash(title), folder="Meetings",
                       modified="2026-11-23T16:00:00-05:00", body="note text that is never stored", body_status="ok",
                       body_truncated=False, pointer_only=lane == "work", untrusted_content=True)


def p_task(tid, due, title, *, priority=None, deadline=None, lane="personal", deferrals=None, project="Home"):
    r = task(tid, due, lane=lane, title=title)
    if lane != "work":
        r["priority"] = priority
        r["project"] = project
        r["recurring"] = False
        r["deadline_state"], r["deadline"] = ("set", deadline) if deadline else (None, None)
    if deferrals is not None:
        r["deferrals"] = deferrals
    return r


# ---------- the six-commitment replay night ----------

MEETING = cal("m1", "2026-11-24T10:00:00-05:00", title="Budget review with the finance group",
              end="2026-11-24T11:00:00-05:00", calendar="Personal", recurring=False)
ROUTINE = cal("r1", "2026-11-24T09:00:00-05:00", title="Weekly sync", end="2026-11-24T09:30:00-05:00",
              calendar="Personal", recurring=True)
WORK = cal("w1", "2026-11-24T14:00:00-05:00", lane="work", title="Quarterly operations review",
           end="2026-11-24T15:30:00-05:00", location=PLACE)
TRIP = cal("t1", "2026-11-25T07:00:00-05:00", title="Flight to Denver", end="2026-11-25T10:00:00-05:00",
           calendar="Personal", recurring=False)
BARE = p_task("b1", "2026-11-24", "Submit expense report", priority="p1")
HANDLED = p_task("h1", "2026-11-24", "Call the plumber about the leak", priority="p2")
# related records (snapshot)
MEETING_MAIL = mail(501, "Budget review figures for Tuesday", body=BODY_CANARY, needs_reply=False)
MEETING_NOTE = obsidian_note("Meetings/Budget review.md", "Budget review with the finance group")
WORK_MAIL = mail(502, "Quarterly operations review draft numbers", lane="work", needs_reply=False)
PACK_TASK = p_task("p1", "2026-11-24", "Pack bags for Denver flight", priority="p3")


def snapshot_records():
    return [MEETING, ROUTINE, WORK, TRIP, BARE, HANDLED, MEETING_MAIL, MEETING_NOTE, WORK_MAIL, PACK_TASK]


def calendar_events():
    return [dict(MEETING), dict(ROUTINE), dict(WORK), dict(TRIP)]


def seed(data_dir, records=None, *, handled=True, at=DAY):
    conn = store.open_store(data_dir)
    store.save_snapshot(conn, "tick-p1-1", at, "weekday", records if records is not None else snapshot_records(), [])
    if handled:
        from ruby import handling
        handling.mark(conn, HANDLED["ref"], now=at, state="doing", until=FIRE + timedelta(days=1),
                      require_known=False)
    conn.close()


# ---------- stub router ----------

def need(commitment, text, capability, evidence, *, missing="a one-page summary", exists=(), habits=(),
         likelihood=4, value=4):
    return {"commitment": commitment, "need": text, "capability": capability, "exists": list(exists),
            "missing": missing, "evidence": list(evidence), "habit_refs": list(habits), "likelihood": likelihood,
            "value": value}


class Stub:
    """A real ``ruby.router.Router`` over a scripted in-process transport. ``answer`` may be a callable that receives
    the parsed user payload of the request and returns the JSON answer (so a test can cite the refs it was shown)."""

    def __init__(self, answer, *, cfg=None, completion_tokens=140, raw=None):
        self.answer = answer
        self.clock = FakeClock()
        self.payloads: list[dict] = []
        self.bodies: list[dict] = []
        self.deadlines: list[float] = []
        self.completion_tokens = completion_tokens
        self.raw = raw                      # R2: a raw (e.g. cut-off) content string instead of the JSON answer
        base_cfg = {"model": MODEL, "poll_interval_s": 30, "max_tokens": MAX_TOKENS}
        self.router = router.Router(dict(cfg or base_cfg), transport=self._transport, clock=self.clock.monotonic,
                                    sleep=self.clock.sleep)

    def _transport(self, method, url, body, connect_timeout, total_timeout, headers=None):
        if url.endswith("/models"):
            return 200, models_doc([(MODEL, "loaded")])
        if "/slots" in url:
            return 200, slots_doc([False])
        self.bodies.append(body)
        user = json.loads(body["messages"][-1]["content"])
        self.payloads.append(user)
        ans = self.answer(user) if callable(self.answer) else self.answer
        return 200, completion_doc(self.raw if self.raw is not None else ans, model=MODEL, prompt_tokens=900,
                                   completion_tokens=self.completion_tokens)

    @property
    def system(self) -> str:
        return self.bodies[-1]["messages"][0]["content"] if self.bodies else ""


def ref_of(user: dict, rec: dict) -> str:
    """The prompt ref (K… / R…) the pass gave this fixture record, found in the request payload by its visible
    fields (title / subject / text; a note by its kind, the fixtures hold one note per night)."""
    want = rec.get("title") or rec.get("subject") or rec.get("text")
    is_note = rec.get("source", "").startswith("notes_")
    for c in user["commitments"]:
        if want and not is_note and c.get("title") == want:
            return c["ref"]
    for r in user["records"]:
        if is_note and r.get("kind") == "note":
            return r["ref"]
        if want and want in (r.get("title"), r.get("subject"), r.get("text")):
            return r["ref"]
    raise KeyError(want)


def replay_answer(user: dict) -> dict:
    """The fixed stub answer for the replay night: 3 needs that pass every check and 5 that must be rejected (R2: at
    most 8 needs per answer; ``duplicate_in_answer`` is reached in its own test)."""
    k_meet, k_work, k_trip, k_bare = (ref_of(user, x) for x in (MEETING, WORK, TRIP, BARE))
    r_mail, r_note = ref_of(user, MEETING_MAIL), ref_of(user, MEETING_NOTE)
    r_wmail, r_pack = ref_of(user, WORK_MAIL), ref_of(user, PACK_TASK)
    return {"needs": [
        need(k_meet, "One-page brief on the budget figures from the related thread", "one_page_brief",
             [k_meet, r_mail, r_note], missing="a summary of the budget figures"),
        need(k_work, "Short outline of the quarterly operations numbers from the draft thread", "deck_outline",
             [k_work, r_wmail], missing="an outline of the draft numbers", likelihood=3, value=5),
        need(k_trip, "Packing checklist for the Denver flight", "checklist", [k_trip, r_pack],
             missing="a list of what to pack", likelihood=5, value=3),
        # rejected
        need(k_meet, "Prepare for the meeting", "materials_index", [k_meet, r_mail], missing="everything"),
        need("K99", "One-page brief on the budget figures", "one_page_brief", ["K99", r_mail]),
        need(k_bare, "Checklist of expense report receipts", "checklist", [k_bare], missing="receipts list"),
        need(k_bare, "Nothing is missing for this", "none", [k_bare, r_pack]),
        need(k_meet, "Materials index for the budget figures thread", "materials_index", [k_meet, r_mail],
             exists=[r_mail], missing=""),
    ]}


# accepted in answer order, and the reject code of each rejected one (first failing rule)
REPLAY_ACCEPTED = [("cal:m1", "one_page_brief"), ("cal:w1", "deck_outline"), ("cal:t1", "checklist")]
REPLAY_REJECTED = ["generic_need", "unknown_commitment", "evidence_count", "capability_none", "already_has_it"]
REPLAY_EXCLUDED = {"routine": 1, "handling": 1}


# ---------- R2 (review) ----------

def scan_item(data_dir, ref, text, due, *, lane="work", kind="commitment", local_only=False):
    """An open session-scan candidate as the scanner stores it (invented)."""
    conn = store.open_store(data_dir)
    conn.execute("INSERT INTO candidates (item_ref, lane, source, status, kind, text, due, local_only, created_at) "
                 "VALUES (?, ?, 'session_scan', 'open', ?, ?, ?, ?, ?)",
                 (ref, lane, kind, text, due, int(local_only), store.iso(DAY)))
    conn.commit()
    conn.close()


def write_nights(data_dir, nights: list[dict]):
    """Log invented nights through the shipped writer. Each item: night, status, reason, seconds, accepted:
    [(capability, likelihood), ...], tokens_out, shown (R3: commitments shown; 3 by default)."""
    from ruby import prepstore
    conn = store.open_store(data_dir)
    try:
        for n in nights:
            needs = [{"night": n["night"], "row_kind": "need", "status": "accepted", "commitment_key": f"cal:{n['night']}:{i}",
                      "commitment_type": "meeting", "lane": "personal", "capability": cap, "likelihood": lk, "value": 4,
                      "score": 0.0, "descriptor": "meeting", "created_at": "2026-12-01T05:00:00+00:00"}
                     for i, (cap, lk) in enumerate(n.get("accepted", ()))]
            counts = {"seconds": n.get("seconds", 30.0), "accepted": len(needs), "tokens_in": 900,
                      "tokens_out": n.get("tokens_out", 300), "commitments": {"shown": n.get("shown", 3)}}
            if "calendar" in n:                 # R4: the night's calendar source as the pass records it
                counts["calendar"] = n["calendar"]
            assert prepstore.write_night(conn, n["night"], needs, {
                "night": n["night"], "row_kind": "night", "status": n.get("status", "done"), "reason": n.get("reason"),
                "counts": counts, "created_at": "2026-12-01T05:00:00+00:00"})
    finally:
        conn.close()


def live_shape_answer(user: dict) -> dict:
    """R4: answers shaped like the live r3 nights of 2026-12-07 / 08 (structure only, every record invented): the
    model cited related records but never the commitment's own ref -- two related refs, one related ref, none at all
    -- plus one need that cites only its own ref."""
    k_meet, k_trip, k_bare = (ref_of(user, x) for x in (MEETING, TRIP, BARE))
    r_mail, r_note, r_pack = (ref_of(user, x) for x in (MEETING_MAIL, MEETING_NOTE, PACK_TASK))
    return {"needs": [
        need(k_meet, "One-page brief on the budget figures from the related thread", "one_page_brief", [r_mail, r_note],
             missing="a summary of the budget figures", likelihood=1),
        need(k_trip, "Packing checklist for the Denver flight", "checklist", [r_pack], missing="a list of what to pack",
             likelihood=1),
        need(k_bare, "Checklist of expense report receipts", "checklist", [], missing="receipts list", likelihood=1),
        need(k_bare, "Checklist of expense report receipts", "materials_index", [k_bare], missing="receipts list"),
    ]}


LIVE_SHAPE_REJECTED = ["evidence_no_commitment_ref", "evidence_no_commitment_ref", "evidence_no_commitment_ref",
                       "evidence_count"]


def rule_answer(user: dict) -> dict:
    """R4: the same needs written the way the r4 system text says: the commitment's own ref first, then refs from
    that commitment's own ``related`` list; a commitment with an empty ``related`` list is left out."""
    k_meet, k_trip = (ref_of(user, x) for x in (MEETING, TRIP))
    rel = {c["ref"]: c["related"] for c in user["commitments"]}
    return {"needs": [
        need(k_meet, "One-page brief on the budget figures from the related thread", "one_page_brief",
             [k_meet] + rel[k_meet][:5], missing="a summary of the budget figures"),
        need(k_trip, "Packing checklist for the Denver flight", "checklist", [k_trip] + rel[k_trip][:5],
             missing="a list of what to pack"),
    ]}


def stage_row(data_dir, night, status, *, exit_code=None, reason=None):
    """The dream's own ``ext:anticipate`` row for a night (invented)."""
    conn = store.open_store(data_dir)
    conn.execute("INSERT INTO dream_stages (night, stage, status, reason, started_at, finished_at, duration_ms, "
                 "exit_code) VALUES (?, 'ext:anticipate', ?, ?, ?, ?, 1000, ?)",
                 (night, status, reason, store.iso(DAY), store.iso(DAY), exit_code))
    conn.commit()
    conn.close()

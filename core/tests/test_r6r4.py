"""R6 r4 -- review R3 (Ruby R6 r3) findings 1-4, closed in code. Probes T4, M1-M3, F1-F4 and T5 of that
review are reused here as regression tests (invented data, fakes only; nothing is sent anywhere, no model is called).

Finding 1 (owner decision 3): Ruby's own earlier messages count as prompt content. A tick prompt whose YOUR EARLIER
MESSAGES section shows an earlier text that came from a WORK-lane offer, from a prompt that saw WORK content (the taint is
stored with the offer's topic rows, ``"u"``) or whose taint is unknown (no mark: an offer from before r4) is WORK: every
text written from it is iMessage only, held when iMessage cannot send.
Finding 2 (owner decision 2): a WORK meeting's place. Labelled place values in WORK mail / note bodies ("Where:",
"Location:", "Room:", ICS LOCATION, ...) are removed before any prompt and refused in every text; a place denylist
(WORK calendar places from 7 days back to 30 days ahead, from a place-only calendar pass, plus remembered labelled body
places) is compared with every text even when the event is outside the collected window.
Finding 3: ordinary words of a WORK place are refused only where the text writes them with a capital; spellings such as
"OR2", "O.R. 2", "icu", "4-B", "2-14" are refused. Finding 4: a learned fact with no lane taints the prompt.
"""
from __future__ import annotations

import json
from datetime import timedelta

import pytest

from imsg_helpers import NOT_STARTED
from judge_helpers import cal, collectors, decision, mail, make_router, ready_script, task
from send_helpers import Boom, FakeTelegram
from ruby import cooldown, prompt, sender, store, threads, tick, validate
from ruby.collectors import calendar as calendar_collector
from test_r6_work_offer import pilot, prun  # noqa: F401  (pilot = fixture: pilot mode + fake iMessage, Telegram fallback)
from test_tick_judge import T0  # Monday 2026-11-23 09:00 ET

PLACE = "Lakeside wing Room 214"
EVENT = cal("L", "2026-11-23T09:45:00-05:00", lane="work", title="Corrective action review", location=PLACE)
INVITE = mail(31, "Invitation: Corrective action review, Thu 9:45", lane="work",
              body="You are invited. When: Thursday 9:45 AM. Where: Lakeside wing Room 214. Bring the staffing grid.")
INVITE_TEXT = "New invite: corrective action review Thursday 9:45 in Lakeside wing Room 214."
BODY = "Marisol Quintero in room 214 fell before the huddle; Dr. Okafor wants the form by 3 PM."
WORK_MAIL = mail(12, "Fall incident report", lane="work", body=BODY)
PERSONAL = task(1, "2026-11-23", title="Renew library card")


def _q(data_dir, sql):
    conn = store.open_store(data_dir)
    try:
        return [dict(r) for r in conn.execute(sql)]
    finally:
        conn.close()


def _v(text, item, records, places=()):
    v = validate.validate(text, kind="offer", item=item, records=records, lane_label="WORK", places=places)
    return (v.ok, v.rule)


def _prun_prompt(now, recs, docs, tg, extra=None):
    r, t, c = make_router(ready_script(*docs))
    fns = collectors(recs)
    fns.update(extra or {})
    rec = tick.run(now=now, collectors=fns, judge_router=r, clock=c.monotonic, transport=tg)
    user = "\n".join(m["content"] for p in t.posts() for m in p[2]["messages"] if m["role"] == "user")
    return rec, user


# ---------------------------------------------------------------- finding 1: earlier messages are prompt content

def _day1_work_offer(pilot, tg):
    """Day 1: an offer filed under a WORK mail whose related_refs name a personal task; sent by iMessage."""
    pilot.set({"send": {"ok": "G1"}})
    d1 = decision("offer", "mail:12", "Fall report: " + BODY, lane="work")
    d1["related_refs"] = ["todoist:1"]
    r1 = prun(T0, {"mail": [WORK_MAIL], "todoist": [PERSONAL]}, [d1], tg)
    assert r1["reason"] == "sent"


def test_r4_t4_earlier_work_text_in_the_thread_section_holds_a_personal_follow_up(pilot, data_dir):
    """Probe T4: day 2 collects only the personal task; the prompt shows day 1's WORK text as an earlier message;
    iMessage is down. The follow-up repeating the mail's content is held, never sent by Telegram."""
    tg = FakeTelegram()
    _day1_work_offer(pilot, tg)
    pilot.set({"send": {"error": NOT_STARTED}})
    d2 = decision("offer", "todoist:1", "Still open from earlier: the fall report, " + BODY, lane="personal")
    r2, user = _prun_prompt(T0 + timedelta(days=1), {"todoist": [task(1, "2026-11-24", title="Renew library card")]},
                            [d2], tg)
    assert threads.SECTION in user and "Marisol Quintero" in user and '"lane": "work"' not in user
    assert r2["reason"] == "send_refused:held_work_imessage_only" and tg.calls == []
    assert _q(data_dir, "SELECT transport, status FROM deliveries ORDER BY id") == [
        {"transport": "imessage", "status": "confirmed"}, {"transport": "imessage", "status": "not_sent"}]


def test_r4_t4_same_follow_up_goes_by_imessage_when_it_can(pilot, data_dir):
    tg = Boom()
    _day1_work_offer(pilot, tg)
    pilot.set({"send": {"ok": "G2"}})
    d2 = decision("offer", "todoist:1", "Still open from earlier: the library card.", lane="personal")
    r2, _ = _prun_prompt(T0 + timedelta(days=1), {"todoist": [task(1, "2026-11-24", title="Renew library card")]},
                         [d2], tg)
    assert r2["reason"] == "sent" and tg.calls == []
    assert _q(data_dir, "SELECT transport FROM deliveries ORDER BY id DESC LIMIT 1") == [{"transport": "imessage"}]


def test_r4_taint_is_stored_with_the_topic_rows_and_carries_to_a_third_day(pilot, data_dir):
    """Day 2's personal offer was written from a prompt that showed a WORK earlier message: its rows carry u=1, so day
    3's prompt, which shows day 2's text (no WORK record, day 1 out of the thread window), is WORK as well."""
    tg = Boom()
    _day1_work_offer(pilot, tg)
    pilot.set({"send": {"ok": "G2"}})
    d2 = decision("offer", "todoist:1", "Still open: the fall report for Marisol Quintero.", lane="personal")
    assert _prun_prompt(T0 + timedelta(days=1), {"todoist": [task(1, "2026-11-24")]}, [d2], tg)[0]["reason"] == "sent"
    rows = _q(data_dir, "SELECT o.lane, t.topic, t.state FROM offer_topics t JOIN offers o ON o.id = t.offer_id "
                        "ORDER BY t.id")
    assert {(r["lane"], json.loads(r["state"])["u"]) for r in rows} == {("work", 1), ("personal", 1)}
    conn = store.open_store(data_dir)
    try:  # day 1's offer leaves the thread window; day 2's text stays
        conn.execute("UPDATE offer_topics SET created_at = ? WHERE offer_id = 1", (store.iso(T0 - timedelta(days=30)),))
        conn.commit()
    finally:
        conn.close()
    pilot.set({"send": {"error": NOT_STARTED}})
    tg3 = FakeTelegram()
    d3 = decision("offer", "todoist:1", "Library card: Marisol Quintero's report is still open.", lane="personal")
    r3, user = _prun_prompt(T0 + timedelta(days=2), {"todoist": [task(1, "2026-11-25")]}, [d3], tg3)
    assert "Marisol Quintero" in user and "Fall report:" not in user
    assert r3["reason"] == "send_refused:held_work_imessage_only" and tg3.calls == []


def test_r4_earlier_message_of_unknown_taint_counts_as_work(pilot, data_dir):
    """An earlier personal offer whose topic rows carry no taint mark (written before r4): unknown = WORK."""
    conn = store.open_store(data_dir)
    try:
        oid = store.create_offer(conn, tag="H9", lane="personal", item_ref="todoist:1", text="Renew the library card.",
                                 now=T0 - timedelta(days=1), band="weekday", tick_id="old")
        cooldown.record(conn, tick_id="old", offer_id=oid, item=PERSONAL, trigger="due_soon", records=[PERSONAL],
                        now=T0 - timedelta(days=1), shadow=False)
        conn.commit()
        assert "u" not in json.loads(conn.execute("SELECT state FROM offer_topics").fetchone()[0])
        assert cooldown.offer_work(conn, oid) is True
    finally:
        conn.close()
    pilot.set({"send": {"error": NOT_STARTED}})
    tg = FakeTelegram()
    rec, user = _prun_prompt(T0, {"todoist": [task(1, "2026-11-24")]},
                             [decision("offer", "todoist:1", "The library card is still open.")], tg)
    assert threads.SECTION in user
    assert rec["reason"] == "send_refused:held_work_imessage_only" and tg.calls == []


def test_r4_earlier_personal_message_from_a_personal_prompt_keeps_the_fallback(pilot, data_dir):
    pilot.set({"send": {"ok": "G1"}})
    tg = FakeTelegram()
    assert prun(T0, {"todoist": [PERSONAL]}, [decision("offer", "todoist:1", "Renew the library card today.")],
                tg)["reason"] == "sent"
    assert {json.loads(r["state"])["u"] for r in _q(data_dir, "SELECT state FROM offer_topics")} == {0}
    pilot.set({"send": {"error": NOT_STARTED}})
    rec, user = _prun_prompt(T0 + timedelta(days=1), {"todoist": [task(1, "2026-11-24")]},
                             [decision("offer", "todoist:1", "The library card is still open.")], tg)
    assert threads.SECTION in user
    assert rec["reason"] == "sent" and len(tg.calls) == 1                 # the Telegram fallback, as before


def test_r4_prompt_taint_from_shown_threads():
    msg = {"at": "2026-11-22 09:00", "ago": "1d 0h", "kind": "offer", "text": "Renew the library card.",
           "reaction": None, "reply": None, "since": None}
    th = {"status": "open", "messages": [msg], "commitment": None}
    assert prompt.build([PERSONAL], T0, band="weekday", facts=[], threads={"todoist:1": dict(th, work=False)}
                        ).work_taint is False
    assert prompt.build([PERSONAL], T0, band="weekday", facts=[], threads={"todoist:1": dict(th, work=True)}
                        ).work_taint is True
    built = prompt.build([PERSONAL], T0, band="weekday", facts=[], threads={"todoist:1": th})
    assert built.work_taint is True                                         # no mark: unknown = WORK
    assert '"work"' not in json.dumps(built.messages)                       # the mark is never shown to the model


def test_r4_offer_taint_reads_the_stored_mark(data_dir):
    conn = store.open_store(data_dir)
    try:
        store.save_snapshot(conn, "t-pers", T0, "weekday", [PERSONAL], [])
        a = store.create_offer(conn, tag="H1", lane="personal", item_ref="todoist:1", text="a", now=T0,
                               band="weekday", tick_id="t-pers")
        b = store.create_offer(conn, tag="H2", lane="personal", item_ref="todoist:1", text="b", now=T0,
                               band="weekday", tick_id="t-pers")
        for oid, taint in ((a, True), (b, False)):
            cooldown.record(conn, tick_id=f"t{oid}", offer_id=oid, item=PERSONAL, trigger=None, records=[PERSONAL],
                            now=T0, shadow=False, work_taint=taint)
        assert sender.offer_taint(conn, a) is True and sender.offer_taint(conn, b) is False
    finally:
        conn.close()


def test_r4_commitment_reply_of_an_unknown_offer_taints_the_thread(data_dir):
    conn = store.open_store(data_dir)
    try:
        oid = store.create_offer(conn, tag="H1", lane="personal", item_ref="todoist:1", text="When?", now=T0,
                                 band="weekday", tick_id="t")
        cooldown.record(conn, tick_id="t", offer_id=oid, item=PERSONAL, trigger=None, records=[PERSONAL], now=T0,
                        shadow=False, work_taint=False)
        th = threads.collect(conn, [PERSONAL], T0 + timedelta(hours=1), shadow=False)
        assert th["todoist:1"]["work"] is False
        old = store.create_offer(conn, tag="H0", lane="personal", item_ref="todoist:1", text="When?",
                                 now=T0 - timedelta(days=1), band="weekday", tick_id="t0")   # no taint mark stored
        conn.execute("INSERT INTO commitments(item_ref, offer_id, lane, shadow, asked_at, state, reply, updated_at) "
                     "VALUES ('todoist:1', ?, 'personal', 0, ?, 'open', 'after the report for Marisol', ?)",
                     (old, store.iso(T0), store.iso(T0)))
        th = threads.collect(conn, [PERSONAL], T0 + timedelta(hours=1), shadow=False)
        assert th["todoist:1"]["commitment"]["reply"] and th["todoist:1"]["work"] is True
    finally:
        conn.close()


# ---------------------------------------------------------------- finding 4: a learned fact with no lane

def test_r4_t5_a_fact_with_no_lane_taints_the_prompt():
    fact = {"fact": "Runs the Tuesday safety huddle", "category": "work", "topic": "", "inferred": 1, "lane": None,
            "local_only": 0}
    assert prompt.build([PERSONAL], T0, band="weekday", facts=[fact]).work_taint is True
    assert prompt.build([PERSONAL], T0, band="weekday", facts=[dict(fact, lane="personal")]).work_taint is False


# ---------------------------------------------------------------- finding 2: places in WORK mail / note bodies

# R6 r5 (review R4 findings 2, 3; recorded pin edit): a labelled value is the whole rest of its line, so the values
# of the one-line bodies below run to the end of the body (outlook_inline, ics_flattened, room_building,
# abbreviations)
@pytest.mark.parametrize("body,want", [
    ("You are invited. When: Thursday 9:45 AM. Where: Lakeside wing Room 214. Bring the staffing grid.",
     [PLACE + ". Bring the staffing grid"]),
    ("Corrective action review\nWhen: Thu 9:45\nLocation: Lakeside wing Room 214\nOrganizer: Q", [PLACE]),
    ("BEGIN:VEVENT\r\nSUMMARY:Review\r\nLOCATION:Lakeside wing\\, Room 214\r\nSEQUENCE:0\r\n", ["Lakeside wing, Room 214"]),
    ("BEGIN:VEVENT SUMMARY:Review LOCATION:Lakeside wing Room 214 SEQUENCE:0 END:VEVENT",
     [PLACE + " SEQUENCE:0 END:VEVENT"]),
    ("Corrective action review Thursday Location Lakeside wing Room 214 View map Join with Google Meet", [PLACE]),
    ("Meeting moved. Room: 4B. Building: East tower. Please be on time.",       # r6: "4B" and "East tower" are
     ["4B. Building: East tower. Please be on time"]),                          # still refused (test below)
    ("Where: Bldg. 4, Rm. 214. See you there.", ["Bldg. 4, Rm. 214. See you there"]),
    ("Marisol Quintero in room 214 fell before the huddle.", []),                       # free text: not recognised
], ids=["outlook_inline", "lines", "ics", "ics_flattened", "google", "room_building", "abbreviations", "free_text"])
def test_r4_labelled_places_in_a_body(body, want):
    assert validate.body_places(body) == want
    stripped = validate.strip_body_places(body)
    assert all(w not in stripped for w in want) and (stripped == body) == (not want)


# R6 r6 (review R5 finding 1; restores the r4 expectation the r5 pin edit above dropped): the room_building
# row's places "4B" and "East tower" are still refused, now through the head of each labelled value (``body_heads``)
# while the stored value stays the whole rest of the line. r5 passed "Supplies go to East tower today.".
def test_r4_room_building_east_tower_is_still_refused():
    m = mail(33, "Room change", lane="work", body="Meeting moved. Room: 4B. Building: East tower. Please be on time.")
    assert validate.body_heads(m["body"]) == ["Room 4B", "East tower"]
    for text in ("Supplies go to East tower today.", "Supplies go to 4B today."):
        v = validate.validate(text, kind="offer", item=PERSONAL, records=[m, PERSONAL], lane_label="WORK", places=[])
        assert (v.ok, v.rule) == (False, "work_location"), text


def test_r4_model_view_strips_body_places_of_work_records_only():
    view = validate.model_view(INVITE)
    assert PLACE not in view["body"] and validate.PLACE_WITHHELD in view["body"]
    assert view["body"] == "You are invited. When: Thursday 9:45 AM. Where: (place withheld)"   # r5: rest of the line
    assert INVITE["body"].startswith("You are invited")  # copy only
    personal = mail(32, "Dinner", body="Where: Maple Dental Studio. See you.")
    assert validate.model_view(personal) is personal


def test_r4_m1_invite_mail_place_is_refused_without_the_event(data_dir):
    """Probe M1: the event is not among the records; the invite mail's labelled place still refuses the text."""
    assert _v(INVITE_TEXT, INVITE, [INVITE, PERSONAL]) == (False, "work_location")
    assert _v("Renew the library card before the Lakeside wing Room 214 review.", PERSONAL,
              [INVITE, PERSONAL]) == (False, "work_location")
    assert _v("New invite: corrective action review Thursday 9:45.", INVITE, [INVITE, PERSONAL]) == (True, None)
    p = prompt.build([INVITE, PERSONAL], T0, band="weekday", facts=[])
    assert PLACE not in json.dumps(p.messages) and "You are invited. When: Thursday 9:45 AM." in json.dumps(p.messages)


def test_r4_m2_tick_invite_for_an_event_outside_the_window_never_sends_the_place(pilot, data_dir):
    """Probe M2: Monday tick, the Thursday event is not collected, the invite mail states the place."""
    pilot.set({"send": {"ok": "G1"}})
    tg = Boom()
    rec, user = _prun_prompt(T0, {"mail": [INVITE], "todoist": [PERSONAL]},
                             [decision("offer", "mail:31", INVITE_TEXT, lane="work")], tg)
    assert PLACE not in user and "Lakeside" not in user
    assert rec["render_from_rule"] == "work_location" and rec["reason"] == "sent"
    assert pilot.texts() and all("Lakeside" not in t and "214" not in t for t in pilot.texts())


def test_r4_body_places_are_remembered_for_later_texts(pilot, data_dir):
    """The labelled place is kept in the denylist after the mail leaves the snapshot (30 days)."""
    pilot.set({"send": {"ok": "G1"}})
    tg = Boom()
    prun(T0, {"mail": [INVITE], "todoist": [PERSONAL]}, [decision("silent")], tg)
    doc = json.loads((data_dir / validate.PLACES_FILE).read_text())
    assert [e["place"] for e in doc["body"]] == [PLACE + ". Bring the staffing grid"]   # r5: rest of the line
    assert validate.place_denylist(data_dir) == [PLACE + ". Bring the staffing grid"]
    later = T0 + timedelta(days=2)
    rec = prun(later, {"todoist": [task(1, "2026-11-25")]},
               [decision("offer", "todoist:1", "Renew the library card, then go to Lakeside wing Room 214.")], tg)
    assert rec["reason"] == "failed" or rec["validator_rule"] == "work_location"
    assert all("Lakeside" not in t for t in pilot.texts())
    assert validate.remember_body_places(data_dir, [], T0 + timedelta(days=31)) == 0
    assert validate.place_denylist(data_dir) == []                         # not seen for 30 days: dropped


# ---------------------------------------------------------------- finding 2: the place denylist (calendar)

class FakeAlmanac:
    def __init__(self, events, fail=False):
        self.events, self.fail, self.calls = events, fail, []

    def __call__(self, req, timeout):
        self.calls.append(req)
        if self.fail:
            from ruby.collectors.almanac import AlmanacError
            raise AlmanacError("unavailable")
        return {"events": self.events}


def test_r4_collect_places_keeps_only_work_locations():
    alm = FakeAlmanac([
        {"id": "1", "title": "Corrective action review", "start": "2026-11-26T09:45:00-05:00", "calendar": "Work",
         "location": PLACE},
        {"id": "2", "title": "Dentist", "start": "2026-11-27T16:00:00-05:00", "calendar": "Home",
         "location": "Maple Dental Studio"},
        {"id": "3", "title": "Other", "start": "2026-11-28T10:00:00-05:00", "calendar": "Mystery", "location": "OR 2"},
        {"id": "4", "title": "Muted", "start": "2026-11-28T10:00:00-05:00", "calendar": "Skip", "location": "Annex 9"},
        {"id": "5", "title": "Again", "start": "2026-12-01T09:45:00-05:00", "calendar": "Work", "location": PLACE},
    ])
    cfg = {"lanes": {"Work": "work", "Home": "personal", "Skip": "ignore"}, "unmapped_lane": "work"}
    res = calendar_collector.collect_places(cfg, T0, almanac=alm)
    assert res.coverage["ok"] and res.records == [{"place": PLACE}, {"place": "OR 2"}]   # places only, nothing else
    start, end = alm.calls[0]["start"], alm.calls[0]["end"]
    assert start.startswith("2026-11-16T00:00") and end.startswith("2026-12-23T09:00")   # 7 days back, 30 days ahead


def _cal_places(places, calls):
    def fn(cfg, now):
        calls.append(now)
        from ruby.collectors import base
        return base.Result([{"place": p} for p in places], base.coverage("calendar_places", True, None, len(places)))
    return fn


def test_r4_tick_place_pass_refuses_a_place_beyond_the_window(pilot, data_dir):
    """The Thursday event is neither collected nor mailed; the place-only pass knows its place."""
    pilot.set({"send": {"ok": "G1"}})
    tg = Boom()
    calls = []
    extra = {"calendar_places": _cal_places([PLACE], calls)}
    _prun_prompt(T0, {"todoist": [PERSONAL]}, [decision("silent")], tg, extra)
    assert len(calls) == 1 and validate.place_denylist(data_dir) == [PLACE]
    doc = json.loads((data_dir / validate.PLACES_FILE).read_text())
    assert set(doc) == {"schema", "calendar"} and set(doc["calendar"]) == {"places", "fetched_at", "attempted_at",
                                                                            "window", "failures", "count"}  # r5
    other = task(2, "2026-11-23", title="Return the library books")
    rec, user = _prun_prompt(T0 + timedelta(minutes=30), {"todoist": [PERSONAL, other]},
                             [decision("offer", "todoist:2", "Return the books before Lakeside wing Room 214.")],
                             tg, extra)
    assert len(calls) == 1                                                  # not due again within 6 h
    assert PLACE not in user
    assert rec["validator_rule"] == "work_location" and pilot.texts() == []
    _prun_prompt(T0 + timedelta(hours=7), {"todoist": [PERSONAL]}, [decision("silent")], tg, extra)
    assert len(calls) == 2


def test_r4_failed_place_pass_keeps_the_last_list(data_dir):
    validate.save_calendar_places(data_dir, [PLACE], T0, ok=True)
    later = T0 + timedelta(hours=7)
    assert validate.places_due(data_dir, later)
    validate.save_calendar_places(data_dir, [], later, ok=False)
    assert validate.place_denylist(data_dir) == [PLACE]
    assert not validate.places_due(data_dir, later + timedelta(minutes=30))  # retried after an hour
    assert validate.places_due(data_dir, later + timedelta(hours=1))
    validate.save_calendar_places(data_dir, ["OR 2"], later, ok=True, merge=True)   # a truncated pass adds
    assert sorted(validate.place_denylist(data_dir)) == sorted([PLACE, "OR 2"])


def test_r4_denylist_applies_to_every_text_and_title_exemption_needs_the_record():
    assert _v("Renew the library card, then Lakeside wing Room 214.", PERSONAL, [PERSONAL], [PLACE]) == \
        (False, "work_location")
    assert _v("Renew the library card, then room 214.", PERSONAL, [PERSONAL], [PLACE]) == (False, "work_location")
    assert _v("Renew the library card today.", PERSONAL, [PERSONAL], [PLACE]) == (True, None)
    ev = dict(EVENT, title="Lakeside planning")
    # R6 r5 (review R4 finding 1; recorded pin edit): a shown record's title no longer exempts a text filed under
    # another item, and an event's title never exempts its own place
    assert _v("Lakeside planning at 9:45.", PERSONAL, [ev, PERSONAL], [PLACE]) == (False, "work_location")
    assert _v("Lakeside planning at 9:45.", PERSONAL, [PERSONAL], [PLACE]) == (False, "work_location")
    assert _v("Lakeside planning at 9:45.", ev, [ev, PERSONAL], [PLACE]) == (False, "work_location")
    other = dict(ev, ref="cal:B", location="Board room 3")
    assert _v("Lakeside planning at 9:45.", other, [other, PERSONAL], [PLACE]) == (True, None)


def test_r4_validate_reads_the_data_dir_denylist(data_dir):
    validate.save_calendar_places(data_dir, ["OR 2"], T0, ok=True)
    v = validate.validate("Renew the library card, then OR 2.", kind="offer", item=PERSONAL, records=[PERSONAL])
    assert (v.ok, v.rule) == (False, "work_location")
    (data_dir / validate.PLACES_FILE).write_text("{not json")
    assert validate.place_denylist(data_dir) == []                          # unreadable: no extra places


# ---------------------------------------------------------------- findings 2/3: matching (probes F1, F4)

@pytest.mark.parametrize("place,text", [
    ("Safety Office", "Submit the safety committee minutes today."),
    ("Training Center", "The training roster is due today."),
    ("Education Room B", "Renew the library card; continuing education form is due."),
    ("Pharmacy", "Pick up the prescription at the pharmacy."),
])
def test_r4_f1_ordinary_lowercase_words_of_a_work_place_pass(place, text):
    ev = dict(EVENT, location=place)
    assert _v(text, PERSONAL, [ev, PERSONAL]) == (True, None)


@pytest.mark.parametrize("place,text", [
    ("Safety Office", "Bring the minutes to the Safety Office."),
    ("Pharmacy", "Pharmacy pickup before the review."),
    ("Dallas", "Flight to Dallas leaves at 6 PM."),
    ("Lakeside wing Room 214", "Lakeside first, then the library card."),
])
def test_r4_f1_a_place_word_written_with_a_capital_is_refused(place, text):
    ev = dict(EVENT, location=place)
    assert _v(text, PERSONAL, [ev, PERSONAL]) == (False, "work_location")


@pytest.mark.parametrize("place,text", [
    ("OR 2", "Corrective action review in OR2 at 9:45."),
    ("OR 2", "Corrective action review in O.R. 2 at 9:45."),
    ("ICU", "Corrective action review in the icu at 9:45."),
    ("Lakeside wing Room 214", "Corrective action review in room 2-14, lakeside."),
    ("4B", "Corrective action review on 4-B at 9:45."),
])
def test_r4_f4_other_spellings_are_refused(place, text):
    ev = dict(EVENT, location=place)
    assert _v(text, ev, [ev]) == (False, "work_location")
    other = text.replace("Corrective action review", "Staffing grid")
    assert _v(other, PERSONAL, [ev, PERSONAL]) == (False, "work_location")


def test_r4_short_name_guards_still_hold():
    for place, text in (("ED", "Ed from the library called."), ("OR 2", "Pick 1 or 2 errands for tonight."),
                        ("Room 12", "Renew the library card, it takes 12 minutes.")):
        ev = dict(EVENT, location=place)
        assert _v(text, PERSONAL, [ev, PERSONAL]) == (True, None), place

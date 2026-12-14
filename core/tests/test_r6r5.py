"""R6 r5 -- review R4 (Ruby R6 r4) findings 1-5. Probes M5, M5T, M6, M6T, M7 and M16 of that review are
reused here as regression tests (invented data, fakes only; nothing is sent anywhere, no model is called).

Finding 1 (owner decision 2): a place on the place list is never released by a title or subject. The only title
exemption left is the title of the calendar event a text is filed under, and never for that event's own place; a mail
or note subject never exempts; a labelled line only adds places.
Findings 2 and 3: a labelled value is the whole rest of its line (a collected mail / note body has no line breaks, so
the rest of the body), withheld from every prompt; what is compared and stored is cut to 120 characters, and a long
(run-on) value ignores common words and words past the 6th token of a segment.
Finding 4: the place-only calendar pass records success / failure; the Controls status shows it as ``place_list``.
Finding 5: invitation formats built like real ones (Outlook / Exchange plain text, Google Calendar HTML and plain
text, an .ics VEVENT with a folded LOCATION), through the mail collector's own body extraction where a mail is meant.
"""
from __future__ import annotations

import json
from datetime import timedelta
from email.message import EmailMessage

import pytest

from judge_helpers import cal, decision, mail, task
from send_helpers import Boom
from ruby import controls, validate
from ruby.collectors import base, mailbody
from test_r6_work_offer import pilot, prun  # noqa: F401  (pilot = fixture: pilot mode + fake iMessage, Telegram)
from test_controls_v4 import data, save, v4  # noqa: F401  (data = fixture: a profiles/ruby/workspace dir)
from test_r6r4 import _cal_places, _prun_prompt
from test_tick_judge import T0  # Monday 2026-11-23 09:00 ET

PLACE = "Lakeside wing Room 214"
PERSONAL = task(1, "2026-11-23", title="Renew library card")


def _v(text, item, records, places=()):
    v = validate.validate(text, kind="offer", item=item, records=records, lane_label="WORK", places=places)
    return (v.ok, v.rule)


def _vfile(text, item=PERSONAL):
    """The validator as every caller runs it: the data dir's place list is read (``places`` not given)."""
    v = validate.validate(text, kind="offer", item=item, records=[item], lane_label="WORK")
    return (v.ok, v.rule)


def _emlx(msg: EmailMessage) -> bytes:
    raw = bytes(msg)
    return f"{len(raw)}\n".encode() + raw + b'<?xml version="1.0"?><plist version="1.0"><dict/></plist>'


def _collected(plain: str | None = None, html: str | None = None) -> str:
    """The body exactly as the mail collector hands it to Ruby (``mailbody.extract``: line breaks removed)."""
    m = EmailMessage()
    m["Subject"], m["From"], m["To"] = "Invitation", "organizer@worklane.example", "me@worklane.example"
    m.set_content(plain or "plain part")
    if html is not None:
        m.add_alternative(html, subtype="html")
    return mailbody.extract(_emlx(m))["text"]


# ---------------------------------------------------------------- finding 1: no subject / title releases a list place

M5_OR2_BOTH = mail(41, "Safety huddle moved to OR 2", lane="work", body="Heads up. Location: OR 2. See you there.")
M5_OR2_SUBJ = mail(42, "Safety huddle moved to OR 2", lane="work", body="Heads up, see the calendar. See you there.")
M5_BOTH = mail(43, "Room change - Lakeside wing Room 214", lane="work",
               body="The review moved. Where: Lakeside wing Room 214. Thanks.")
M5_SUBJ = mail(44, "Room change - Lakeside wing Room 214", lane="work", body="The review moved. Thanks.")


@pytest.mark.parametrize("text,item,records,places", [
    ("Safety huddle moved to OR 2, Thursday 9:45.", M5_OR2_BOTH, [M5_OR2_BOTH, PERSONAL], ["OR 2"]),
    ("Safety huddle moved to OR 2, Thursday 9:45.", M5_OR2_SUBJ, [M5_OR2_SUBJ, PERSONAL], ["OR 2"]),
    ("Library card, then the huddle in OR 2.", PERSONAL, [M5_OR2_BOTH, PERSONAL], ["OR 2"]),
    ("Library card, then the huddle in OR 2.", PERSONAL, [M5_OR2_SUBJ, PERSONAL], ["OR 2"]),
    ("Room change: review is in Lakeside wing Room 214 on Thursday.", M5_BOTH, [M5_BOTH, PERSONAL], [PLACE]),
    ("Room change: review is in Lakeside wing Room 214 on Thursday.", M5_SUBJ, [M5_SUBJ, PERSONAL], [PLACE]),
    ("Room change: review is in Lakeside wing Room 214 on Thursday.", M5_BOTH, [M5_BOTH, PERSONAL], []),
], ids=["or2_subject_and_label", "or2_subject_only", "or2_other_item_label", "or2_other_item_subject",
        "lakeside_subject_and_label", "lakeside_subject_only", "lakeside_label_no_list"])
def test_r5_m5_a_subject_never_releases_the_place(text, item, records, places):
    """Probe M5: every row is refused (r4 passed rows 1, 3 and 5: the labelled line made the check looser)."""
    assert _v(text, item, records, places) == (False, "work_location")


def test_r5_m5t_room_change_mail_with_the_place_on_the_list_never_sends_it(pilot, data_dir):
    """Probe M5T (the review R4 blocking-1 run): 09:00 the place-only pass stores the Thursday room; 09:30 a WORK mail
    states it in its subject and on a "Where:" line. The model's text naming it is refused; the pointer goes out."""
    pilot.set({"send": {"ok": "G1"}})
    tg = Boom()
    extra = {"calendar_places": _cal_places([PLACE, "OR 2"], [])}
    _prun_prompt(T0, {"todoist": [PERSONAL]}, [decision("silent")], tg, extra)
    assert validate.place_denylist(data_dir)[:2] == [PLACE, "OR 2"]
    d = decision("offer", "mail:43", "Room change: the review is now in Lakeside wing Room 214.", lane="work")
    rec, user = _prun_prompt(T0 + timedelta(minutes=30), {"mail": [M5_BOTH], "todoist": [PERSONAL]}, [d], tg, extra)
    assert validate.PLACE_WITHHELD in user
    assert rec["render_from_rule"] == "work_location" and rec["reason"] == "sent"
    assert pilot.texts() and all("Lakeside" not in t and "214" not in t for t in pilot.texts())


def test_r5_a_labelled_line_only_tightens():
    """With and without the labelled line: never looser with it."""
    for text in ("Safety huddle moved to OR 2, Thursday 9:45.", "Library card, then the huddle in OR 2.",
                 "Heads up: see you there.", "Renew the library card today."):
        for places in ([], ["OR 2"]):
            with_label = _v(text, M5_OR2_BOTH, [M5_OR2_BOTH, PERSONAL], places)
            without = _v(text, M5_OR2_SUBJ, [M5_OR2_SUBJ, PERSONAL], places)
            assert not (with_label[0] and not without[0]), (text, places)


def test_r5_only_the_filed_under_events_title_exempts_and_never_for_its_own_place():
    board = cal("B", "2026-11-23T11:00:00-05:00", lane="work", title="Lakeside planning", location="Board room 3")
    here = cal("L", "2026-11-23T09:45:00-05:00", lane="work", title="Lakeside planning", location=PLACE)
    # filed under the event: its title words may be named against ANOTHER place on the list
    assert _v("Lakeside planning at 11.", board, [board, PERSONAL], [PLACE]) == (True, None)
    assert _v("Lakeside planning in Room 214 at 11.", board, [board, PERSONAL], [PLACE]) == (False, "work_location")
    # ... but never against the event's own place (record or list)
    assert _v("Lakeside planning at 9:45.", here, [here, PERSONAL], []) == (False, "work_location")
    assert _v("Lakeside planning at 9:45.", here, [PERSONAL], [PLACE]) == (False, "work_location")
    # filed under another item: no exemption at all (r4 exempted any shown record's title)
    assert _v("Lakeside planning at 11.", PERSONAL, [board, PERSONAL], [PLACE]) == (False, "work_location")
    # a mail subject never exempts, even as the filed-under item
    sub = mail(45, "Lakeside planning notes", lane="work", body="Agenda attached.")
    assert _v("Lakeside planning notes are in.", sub, [sub, PERSONAL], [PLACE]) == (False, "work_location")
    # an ordinary text with no place word still passes
    assert _v("Renew the library card at 11.", PERSONAL, [board, here, PERSONAL], [PLACE]) == (True, None)


# ---------------------------------------------------------------- findings 2 and 3: the whole rest of the line

M6 = {
    "conf_abbrev": ("When: Thursday 9:45 AM. Where: Lakeside Pavilion, Conf. Room 214. Bring the grid.",
                    "When: Thursday 9:45 AM. Where: (place withheld)"),
    "conf_abbrev_first": ("Where: Conf. Rm. B, 2nd Fl. When: Thursday 9:45 AM.", "Where: (place withheld)"),
    "admin_abbrev": ("Location: Admin. Bldg. Room 3C. Agenda attached.", "Location: (place withheld)"),
    "hosp_abbrev": ("Venue: Mercy Hosp. Auditorium. Lunch provided.", "Venue: (place withheld)"),
    "acronym_semicolon": ("Where: Lakeside ICU; bed 4 Agenda: none", "Where: (place withheld)"),
    "acronym_colon": ("Location: Main tower NICU: Conference Room 2. Thanks.", "Location: (place withheld)"),
}


@pytest.mark.parametrize("body,seen", list(M6.values()), ids=list(M6))
def test_r5_m6_nothing_after_the_label_reaches_the_model(body, seen):
    """Probe M6: r4 cut each value short and left "Room 214", "Rm. B", "Bldg. Room 3C", "Auditorium", "ICU; bed 4",
    "NICU: Conference Room 2" visible. Now the model sees the label and the marker only."""
    rec = mail(50, "Corrective action review", lane="work", body=body)
    assert validate.model_view(rec)["body"] == seen
    assert validate.body_places(body) and validate.strip_body_places(body) == seen


def test_r5_m6t_new_invite_not_on_the_list_never_sends_the_room(pilot, data_dir):
    """Probe M6T (the review R4 blocking-2 run): a new invitation, the event not on the place list yet."""
    pilot.set({"send": {"ok": "G1"}})
    tg = Boom()
    m = mail(61, "Invitation: Corrective action review, Thu 9:45", lane="work",
             body="You are invited. When: Thursday 9:45 AM. Where: Lakeside Pavilion, Conf. Room 214. Bring the grid.")
    d = decision("offer", "mail:61", "New invite: corrective action review Thursday 9:45, Room 214.", lane="work")
    rec, user = _prun_prompt(T0, {"mail": [m], "todoist": [PERSONAL]}, [d], tg)
    assert "214" not in user and "Pavilion" not in user and "Conf." not in user
    assert rec["render_from_rule"] == "work_location" and rec["reason"] == "sent"
    assert pilot.texts() and all("214" not in t and "Pavilion" not in t for t in pilot.texts())
    assert validate.place_denylist(data_dir) == ["Lakeside Pavilion, Conf. Room 214. Bring the grid"]


def test_r5_line_break_rules():
    assert validate.body_places("Where: Lakeside wing Room 214\nPlease bring the grid.") == [PLACE]
    # an empty label line: the next non-empty line is the value
    assert validate.body_places("When: Thursday\nWhere:\n\n  Lakeside wing Room 214\nBring the grid.") == [PLACE]
    assert validate.strip_body_places("Where:\nLakeside wing Room 214\nBring it.") == \
        "Where:\n(place withheld)\nBring it."
    # a line holding only the label word (Google's plain-text layout)
    assert validate.body_places("Review\nLocation\nLakeside wing Room 214\nJoin with Google Meet") == [PLACE]
    # an indented continuation line belongs to the value
    assert validate.body_places("Where: Lakeside Pavilion,\n  Conf. Room 214\nBring it.") == \
        ["Lakeside Pavilion, Conf. Room 214"]
    # a non-place line is withheld too (fails safe)
    assert validate.strip_body_places("Where: are we on the budget?\nAnswer by Friday.") == \
        "Where: (place withheld)\nAnswer by Friday."


NO_STOP = ("Hi all Location: Conference Room B Please review the attached agenda and send updates to Dana before "
           "Friday Thanks and please also bring the staffing grid, the Daylight audit binder and the Okafor forms")


def test_r5_m16_a_run_on_line_is_withheld_whole_but_stored_short_and_does_not_refuse_ordinary_nudges(pilot,
                                                                                                    data_dir):
    """Probe M16 (no full stop, ~190 characters after the label; r4 kept 160 characters as "the place" and then refused
    "Review the budget draft today.")."""
    assert len(NO_STOP) - NO_STOP.index("Location: ") > 160
    pilot.set({"send": {"ok": "G1"}})
    tg = Boom()
    m = mail(71, "Safety committee agenda", lane="work", body=NO_STOP)
    _, user = _prun_prompt(T0, {"mail": [m], "todoist": [PERSONAL]}, [decision("silent")], tg)
    assert "Conference Room B" not in user and "Dana" not in user
    assert '"body": "Hi all Location: (place withheld)"' in user
    stored = validate.place_denylist(data_dir)
    assert len(stored) == 1 and len(stored[0]) <= validate.PLACE_STORE_MAX and stored[0].startswith("Conference Room B")
    day2 = T0 + timedelta(days=1)
    p = task(2, "2026-11-24", title="Review the budget draft")
    rec = prun(day2, {"todoist": [p]}, [decision("offer", "todoist:2", "Review the budget draft today.")], tg)
    assert rec["reason"] == "sent" and rec["validator_rule"] is None
    for text in ("Please send the updates before Friday.", "Thanks for the agenda.", "Bring the library card today."):
        assert _vfile(text) == (True, None), text
    # the place part (the head of the value) still refuses
    assert _vfile("Library card, then Conference Room B.") == (False, "work_location")


def test_r5_m7_words_past_the_place_on_a_run_on_line_are_not_place_words(pilot, data_dir):
    """Probe M7: two days later, texts using words that followed the place on the same line pass; the place itself
    (its distinctive words and its number) is still refused."""
    pilot.set({"send": {"ok": "G1"}})
    tg = Boom()
    body = ("When: Thursday 9:45 AM Where: Lakeside wing Room 214 Bring the staffing grid and the Daylight audit "
            "binder for Dr. Okafor")
    prun(T0, {"mail": [mail(62, "Invitation: Corrective action review", lane="work", body=body)],
              "todoist": [PERSONAL]}, [decision("silent")], tg)
    assert validate.place_denylist(data_dir)[0].startswith(PLACE)
    for text in ("Daylight saving ends Sunday; move the clocks.",
                 "Staffing agency called about the library card.", "The audit binder for the library is due."):
        assert _vfile(text) == (True, None), text
    # R6 r8 (review R7): "Bring the" is a run with a capitalised word in the labelled value's 12-token window
    for text in ("Library card, then Lakeside.", "Library card, then room 214.",
                 "Renew it before Lakeside wing Room 214.", "Bring the library card to the desk today."):
        assert _vfile(text) == (False, "work_location"), text


def test_r5_calendar_places_are_never_relaxed_by_the_long_value_rule():
    long_cal = "Mercy Hospital Lakeside Pavilion East Wing Conference Room 214 Okafor Suite"
    assert _v("Library card, then Okafor.", PERSONAL, [PERSONAL], [long_cal]) == (False, "work_location")
    ev = cal("Q", "2026-11-23T11:00:00-05:00", lane="work", title="Review", location=long_cal)
    assert _v("Library card, then Okafor.", PERSONAL, [ev, PERSONAL]) == (False, "work_location")


# ---------------------------------------------------------------- finding 4: place-only pass health in the status

def test_r5_place_pass_health_is_recorded_and_shown_in_the_controls_status(data):
    h = validate.place_list_health(data, T0)
    assert h["state"] == "never" and h["calendar_places"] == 0 and h["failures"] == 0
    assert "place_list" not in controls.status(data, T0)   # v1-v3 / no settings: status bytes unchanged
    save(data, v4(), T0 - timedelta(hours=1))                # v4 settings: shown next to ``limits``
    assert controls.status(data, T0)["place_list"]["state"] == "never"
    validate.save_calendar_places(data, [PLACE, "OR 2"], T0, ok=True)
    h = validate.place_list_health(data, T0 + timedelta(hours=2))
    assert (h["state"], h["calendar_places"], h["failures"], h["fetched_at"], h["age_hours"]) == \
        ("ok", 2, 0, T0.isoformat(), 2.0)
    later = T0 + timedelta(hours=7)
    validate.save_calendar_places(data, [], later, ok=False)
    validate.save_calendar_places(data, [], later + timedelta(hours=1), ok=False)
    h = validate.place_list_health(data, later + timedelta(hours=1))
    assert (h["state"], h["failures"], h["calendar_places"]) == ("failing", 2, 2)    # the last list is still used
    assert h["failed_at"] == (later + timedelta(hours=1)).isoformat() and h["fetched_at"] == T0.isoformat()
    st = controls.status(data, later + timedelta(hours=1))["place_list"]
    assert st["state"] == "failing" and st["failures"] == 2 and PLACE not in json.dumps(st)   # counts, never places
    validate.save_calendar_places(data, ["OR 2"], later + timedelta(hours=2), ok=True)
    h = validate.place_list_health(data)
    assert h["state"] == "ok" and h["failures"] == 0
    (data / validate.PLACES_FILE).write_text("{not json")
    assert validate.place_list_health(data)["state"] == "unreadable"
    assert validate.place_denylist(data) == []          # unreadable: only the snapshot's places are checked


# ---------------------------------------------------------------- finding 5: invitation formats built like real ones

OUTLOOK_PLAIN = (
    "When: Thursday, December 10, 2026 9:45 AM-10:45 AM (UTC-05:00) Eastern Time (US & Canada).\n"
    "Where: Lakeside Pavilion, Conf. Room 214\n"
    "\n"
    "*~*~*~*~*~*~*~*~*~*\n"
    "\n"
    "Please bring the corrective action grid. Coffee in the Pavilion lobby.\n"
    "\n"
    "________________________________________________________________________________\n"
    "Microsoft Teams meeting\n"
    "Join on your computer, mobile app or room device\n"
    "Meeting ID: 000 000 000 000\n")

GOOGLE_HTML = (
    "<html><body><table><tr><td><h2>Corrective action review</h2></td></tr>"
    "<tr><td><b>When</b></td></tr>"
    "<tr><td>Thursday Dec 10, 2026 &#8901; 9:45am &ndash; 10:45am (Eastern Time - New York)</td></tr>"
    "<tr><td><b>Location</b></td></tr><tr><td><span>Lakeside wing Room 214</span>"
    "<a href=\"https://www.google.com/maps/search/Lakeside+wing+Room+214?hl=en\">View map</a></td></tr>"
    "<tr><td><b>Guests</b></td></tr><tr><td>Organizer A</td></tr>"
    "<tr><td>Reply for me@worklane.example</td></tr></table></body></html>")

GOOGLE_PLAIN = (
    "Corrective action review\n"
    "Thursday Dec 10, 2026 \u22c5 9:45am \u2013 10:45am\n"
    "Eastern Time - New York\n"
    "\n"
    "Location\n"
    "Lakeside wing Room 214\t\n"
    "https://www.google.com/maps/search/Lakeside+wing+Room+214?hl=en\n"
    "\n"
    "Guests\n"
    "Organizer A - organizer\n")

ICS = (
    "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nMETHOD:REQUEST\r\nBEGIN:VEVENT\r\n"
    "SUMMARY;LANGUAGE=en-US:Corrective action review\r\n"
    "DTSTART;TZID=Eastern Standard Time:20261210T094500\r\n"
    "LOCATION;LANGUAGE=en-US:Lakeside Pavilion\\, Conference Room 214 (east entra\r\n"
    " nce\\, second floor)\r\n"
    "X-MICROSOFT-LOCATIONS:[{\"DisplayName\":\"Lakeside Pavilion Conference Room 214\"}]\r\n"
    "SEQUENCE:0\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")


def _hidden(view: str, *words):
    return all(w not in view for w in words)


def test_r5_outlook_exchange_plain_text_invite_as_collected():
    body = _collected(plain=OUTLOOK_PLAIN)
    assert "Where: Lakeside Pavilion" in body                            # the collector's flattened body
    view = validate.model_view(mail(80, "Corrective action review", lane="work", body=body))["body"]
    assert view.startswith("When: Thursday, December 10, 2026") and view.endswith("Where: (place withheld)")
    assert _hidden(view, "Lakeside", "Pavilion", "214", "Conf")
    assert validate.body_places(body)[0].startswith("Lakeside Pavilion, Conf. Room 214")
    rec = mail(80, "Corrective action review", lane="work", body=body)
    assert _v("Review moved: Conf. Room 214.", PERSONAL, [rec, PERSONAL]) == (False, "work_location")
    assert _v("Corrective action review Thursday 9:45.", rec, [rec, PERSONAL]) == (True, None)


def test_r5_google_calendar_invite_html_as_collected():
    body = _collected(plain=GOOGLE_PLAIN, html=GOOGLE_HTML)
    assert "Location Lakeside wing Room 214" in body.replace("  ", " ")
    view = validate.model_view(mail(81, "Invitation: Corrective action review", lane="work", body=body))["body"]
    assert _hidden(view, "Lakeside", "214") and "Guests" in view and "Corrective action review" in view
    assert validate.body_places(body) == [PLACE]


def test_r5_google_calendar_invite_plain_text_part_with_line_breaks():
    """The plain-text part as a note / task description keeps its line breaks: "Location" alone on its line."""
    rec = dict(task(9, "2026-11-23", lane="work", title="Prep the review"), description=GOOGLE_PLAIN)
    view = validate.model_view(rec)["description"]
    assert _hidden(view, "Lakeside", "214") and "Guests" in view
    # flattened (no HTML part): the Google Maps link ends the value
    flat = _collected(plain=GOOGLE_PLAIN)
    view = validate.model_view(mail(82, "Invitation", lane="work", body=flat))["body"]
    assert _hidden(view, "Lakeside", "214", "google.com/maps") and "Guests" in view
    assert validate.body_places(flat) == [PLACE]


def test_r5_ics_vevent_with_a_folded_location():
    assert validate.body_places(ICS)[0] == "Lakeside Pavilion, Conference Room 214 (east entrance, second floor)"
    note = base.record("work", "notes_apple", "note:apple:ics", "2026-11-23T08:00:00-05:00", title="Invite",
                       body=ICS, pointer_only=True)
    view = validate.model_view(note)["body"]
    assert _hidden(view, "Lakeside", "214", "east entra", "second floor") and "SEQUENCE:0" in view
    assert view.count(validate.PLACE_WITHHELD) == 2                     # LOCATION and X-MICROSOFT-LOCATIONS
    # pasted into a mail body (flattened by the collector): everything after LOCATION is withheld
    flat = _collected(plain=ICS.replace("\r\n", "\n"))
    assert _hidden(validate.model_view(mail(83, "Invite", lane="work", body=flat))["body"], "Lakeside", "214")

"""R6 r6 -- review R5 (Ruby R6 r5) finding 1. Its probes N3, N3T, N6, N6T and N6U are reused here as
regression tests (invented data, fakes only; nothing is sent anywhere, no model is called).

Finding 1 (owner decision 2): a labelled room is not refused when the email carries on after it, unless the room has
a distinctive single word or number. Withholding stays as in r5 (everything after a label to the end of the body is
kept from the model). The text check now also compares the HEAD of each labelled value -- the text after the label up
to the first sentence / clause boundary, at most 60 characters -- as a whole phrase with every text, however common
its words are ("OR 2", "5 West", "Suite B", "East tower", "Great Hall", "Team Room", a room after the sixth word that
is still in the head). The long-value single-word rule is unchanged, so ordinary nudges still pass.
"""
from __future__ import annotations

import json
from datetime import timedelta
from email.message import EmailMessage

import pytest

from judge_helpers import decision, mail, task
from send_helpers import Boom
from ruby import validate
from ruby.collectors import mailbody
from test_r6_work_offer import pilot, prun  # noqa: F401  (pilot = fixture: pilot mode + fake iMessage, Telegram)
from test_r6r4 import _prun_prompt
from test_tick_judge import T0  # Monday 2026-11-23 09:00 ET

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


def _collected(plain: str) -> str:
    """The body exactly as the mail collector hands it to Ruby (``mailbody.extract``: line breaks removed)."""
    m = EmailMessage()
    m["Subject"], m["From"], m["To"] = "Invitation", "organizer@worklane.example", "me@worklane.example"
    m.set_content(plain)
    return mailbody.extract(_emlx(m))["text"]


OUTLOOK = ("When: Thursday, December 10, 2026 9:45 AM-10:45 AM (UTC-05:00) Eastern Time (US & Canada).\n"
           "Where: {room}\n\n*~*~*~*~*~*~*~*~*~*\n\nPlease bring the corrective action grid.\n")


# ---------------------------------------------------------------- the head of a labelled value

@pytest.mark.parametrize("value,head", [
    ("OR 2. See you there", "OR 2"),                                   # full stop + capital
    ("OR 2", "OR 2"),                                                  # the value ends the body
    ("OR 2, see you there", "OR 2"),                                   # comma + a new clause
    ("O.R. 2. See you", "O.R. 2"),                                     # initials are not a sentence end
    ("Admin. Bldg. Room 3C. Agenda attached, please review it today", "Admin. Bldg. Room 3C"),   # abbreviations
    ("Suite B. Lunch provided", "Suite B"),
    ("Team Room Please bring the forms for the audit", "Team Room"),   # a clause word with no punctuation
    ("5 West *~*~*~*~* Please bring the grid", "5 West"),             # Outlook's separator
    ("Great Hall! Bring the grid", "Great Hall"),
    ("Great Hall? Not sure", "Great Hall"),
    ("Great Hall; bring the grid", "Great Hall"),
    ("Great Hall - bring the grid", "Great Hall"),
    ("Room 4, East tower. Thanks", "Room 4, East tower"),              # comma + a place word or a capital: same place
    ("the Great Hall, Main Campus. Thanks", "Great Hall, Main Campus"),
    ("Main Campus 2nd Floor East Wing by the Magnolia Room. Thanks",
     "Main Campus 2nd Floor East Wing by the Magnolia Room"),
    ("4B. Building: East tower. Please be on time", "4B"),             # the next label ends it
    ("Lakeside wing Room 214 https://www.google.com/maps/x", "Lakeside wing Room 214"),
    ("Lakeside Pavilion Conference Center North Building Second Floor Room 214 East",
     "Lakeside Pavilion Conference Center North Building Second"),     # at most 60 characters, at a word boundary
])
def test_r6_place_head(value, head):
    assert validate.place_head(value) == head
    assert len(validate.place_head(value)) <= validate.HEAD_MAX


def test_r6_heads_of_a_body_one_per_label():
    body = "Meeting moved. Room: 4B. Building: East tower. Please be on time."
    assert validate.body_places(body) == ["4B. Building: East tower. Please be on time"]   # withheld whole, as r5
    assert validate.body_heads(body) == ["Room 4B", "East tower"]
    assert validate.place_heads(validate.body_places(body)[0]) == ["East tower"]   # also from the remembered value
    assert validate.body_heads("Room: 12 Thanks all") == ["Room 12"]
    assert validate.body_heads("Where: ICU please be on time") == []    # one word: the single-word rules apply
    assert validate.body_heads("Where: (place withheld)") == []


# ---------------------------------------------------------------- probe N6T / N6U (the review R5 blocking run)

def test_r6_n6t_mail_a_labels_the_room_mail_b_subject_names_it(pilot, data_dir):
    """Probe N6T: mail A labels the room ("Location: OR 2. See you there."), mail B's subject names it; the place list
    is empty (a new invitation). r5 sent "Reminder: the huddle is in OR 2 tomorrow." by iMessage."""
    pilot.set({"send": {"ok": "G1"}})
    tg = Boom()
    a = mail(42, "Invitation: Safety huddle", lane="work", body="Heads up. Location: OR 2. See you there.")
    b = mail(46, "Reminder: huddle in OR 2 tomorrow", lane="work", body="Bring the grid.")
    d = decision("offer", "mail:46", "Reminder: the huddle is in OR 2 tomorrow.", lane="work")
    rec, user = _prun_prompt(T0, {"mail": [a, b], "todoist": [PERSONAL]}, [d], tg)
    assert "Location: (place withheld)" in user and "See you there" not in user     # withholding as r5
    assert "huddle in OR 2" in user                                                  # mail B's subject (2c free text)
    assert rec["render_from_rule"] == "work_location" and rec["reason"] == "sent"
    sent = pilot.texts()
    assert sent and all("OR 2" not in t and "OR2" not in t for t in sent), sent      # the pointer wording
    assert not tg.calls


def test_r6_n6u_day_two_remembered_value_only(pilot, data_dir):
    """Probe N6U: day 1 mail A is collected (silent tick; its value and head are remembered); day 2 mail A is gone and
    a WORK task's own title names the room. r5 sent "Prep slides for the OR 2 huddle today." by iMessage."""
    pilot.set({"send": {"ok": "G1"}})
    tg = Boom()
    a = mail(42, "Invitation: Safety huddle", lane="work", body="Heads up. Location: OR 2. See you there.")
    prun(T0, {"mail": [a], "todoist": [PERSONAL]}, [decision("silent")], tg)
    doc = json.loads((data_dir / validate.PLACES_FILE).read_text())
    assert doc["body"] == [{"place": "OR 2. See you there", "seen": T0.isoformat(), "heads": ["OR 2"],
                            "windows": ["Location: OR 2. See you there"]}]          # r8: + the token window
    t = task(8, "2026-11-24", lane="work", title="Prep slides for the OR 2 huddle")
    d = decision("offer", "todoist:8", "Prep slides for the OR 2 huddle today.", lane="work")
    rec, _ = _prun_prompt(T0 + timedelta(days=1), {"todoist": [t]}, [d], tg)
    assert rec["render_from_rule"] == "work_location" and rec["reason"] == "sent"
    sent = pilot.texts()
    assert sent and all("OR 2" not in x for x in sent), sent
    assert not tg.calls


# ---------------------------------------------------------------- probe N6 (validator, the room named elsewhere)

N6 = [
    # id, labelled body as collected (None: the Outlook layout through the collector), the room, a WORK task title
    ("or2_then_sentence", "Heads up. Location: OR 2. See you there.", "OR 2", "Prep slides for the OR 2 huddle"),
    ("or2_outlook_invite", None, "OR 2", "Prep slides for the OR 2 huddle"),
    ("five_west_outlook_invite", None, "5 West", "Stock the cart on 5 West"),
    ("conf_room_b_short", "Where: Conference Room B. Thanks all.", "Conference Room B",
     "Set up Conference Room B projector"),
    ("conf_room_b_outlook_invite", None, "Conference Room B", "Set up Conference Room B projector"),
    ("meeting_room_2_outlook", None, "Meeting Room 2", "Book Meeting Room 2 for the debrief"),
    ("suite_b_then_sentence", "Venue: Suite B. Lunch provided.", "Suite B", "Drop the binders at Suite B"),
    ("board_room_outlook", None, "Board Room", "Set up the Board Room"),
    ("lakeside_outlook", None, "Lakeside wing Room 214", "Carry the grid to Lakeside wing Room 214"),
    ("icu_outlook", None, "ICU", "Bring forms to the ICU"),
    ("room_214_outlook", None, "Room 214", "Unlock Room 214"),
    ("or2_value_ends_body", "Heads up. Location: OR 2", "OR 2", "Prep slides for the OR 2 huddle"),
    ("or2_comma", "Heads up. Location: OR 2, see you there.", "OR 2", "Prep slides for the OR 2 huddle"),
    ("east_tower", "Meeting moved. Room: 4B. Building: East tower. Please be on time.", "East tower",
     "Supplies go to East tower"),
    ("great_hall", "Where: Great Hall. Bring the grid. Thanks all.", "Great Hall", "Chairs for the Great Hall"),
    ("team_room", "Where: Team Room Please bring the forms for the audit", "Team Room", "Debrief in the Team Room"),
]


@pytest.mark.parametrize("body,room,title", [r[1:] for r in N6], ids=[r[0] for r in N6])
def test_r6_n6_a_labelled_room_named_by_another_work_record_is_refused(body, room, title):
    """Probe N6: mail A labels the room (its subject does not name it), a WORK task's own title names it; the text is
    that title plus "today.", filed under the task; the place list is empty. r5 passed rows 1-7 and 12-13 shapes."""
    body = body if body is not None else _collected(OUTLOOK.format(room=room))
    a = mail(400, "Invitation: Corrective action review", lane="work", body=body)
    t = task(8, "2026-11-23", lane="work", title=title)
    assert room not in validate.model_view(a)["body"]                                # withholding as r5
    assert _v(title + " today.", t, [a, t, PERSONAL]) == (False, "work_location")
    assert _v(title + " today.", t, [t, PERSONAL]) == (True, None)                  # without mail A: 2c free text


# ---------------------------------------------------------------- probe N3 (subject + labelled line, not on the list)

N3 = [
    # id, subject, body, text
    ("or2_trailing_sentence", "Safety huddle moved to OR 2", "Heads up. Location: OR 2. See you there.",
     "Safety huddle moved to OR 2, Thursday 9:45."),
    ("five_west", "Skills fair on 5 West", "Where: 5 West. Bring your badge.", "Skills fair on 5 West Thursday."),
    ("suite_b", "Binders to Suite B", "Venue: Suite B. Lunch provided.", "Binders go to Suite B at noon."),
    ("east_tower", "Room change", "Meeting moved. Room: 4B. Building: East tower. Please be on time.",
     "Supplies go to East tower today."),
    ("room_12", "Fit testing in Room 12", "Room: 12 Thanks all", "Fit testing in Room 12 at 2."),
    ("great_hall", "Town hall moved to the Great Hall", "Where: Great Hall. Bring the grid. Thanks all.",
     "Town hall moved to the Great Hall."),
    ("team_room", "Debrief in the Team Room", "Where: Team Room Please bring the forms for the audit",
     "Debrief in the Team Room at 3."),
    ("name_after_six_words", "Review moved to the Magnolia Room",
     "Where: Main Campus 2nd Floor East Wing by the Magnolia Room. Thanks.", "Review moved to the Magnolia Room."),
]


@pytest.mark.parametrize("subject,body,text", [r[1:] for r in N3], ids=[r[0] for r in N3])
def test_r6_n3_a_labelled_short_room_is_refused_wherever_the_text_is_filed(subject, body, text):
    """Probe N3: r5 passed these rows (filed under a personal item for "OR 2", "5 West", "Room 12"; also filed under
    the mail itself for "Great Hall", "Team Room" and the room after the sixth word)."""
    m = mail(200, subject, lane="work", body=body)
    assert _v(text, m, [m, PERSONAL]) == (False, "work_location")
    assert _v(text, PERSONAL, [m, PERSONAL]) == (False, "work_location")


def test_r6_spellings_and_case_of_a_head():
    m = mail(210, "Invitation", lane="work", body="Heads up. Location: OR 2. See you there.")
    for text in ("Huddle in OR2 at 9.", "Huddle in O.R. 2 at 9.", "Huddle in OR-2 at 9."):
        assert _v(text, PERSONAL, [m, PERSONAL]) == (False, "work_location"), text
    assert _v("Pick 1 or 2 library books.", PERSONAL, [m, PERSONAL]) == (True, None)   # "OR" stays case-sensitive
    w = mail(211, "Invitation", lane="work", body="Where: Room 4-B. Thanks all.")
    assert _v("Drop it in room 4B.", PERSONAL, [w, PERSONAL]) == (False, "work_location")
    g = mail(212, "Invitation", lane="work", body="Where: Great Hall. Bring the grid.")
    assert _v("Chairs for the great hall.", PERSONAL, [g, PERSONAL]) == (False, "work_location")


def test_r6_ordinary_nudges_still_pass():
    """The long-value single-word rule is unchanged: words of a head alone, and words past it, do not refuse."""
    team = mail(220, "Debrief", lane="work", body="Where: Team Room Please bring the forms for the audit")
    hall = mail(221, "Town hall", lane="work", body="Where: Great Hall. Bring the grid. Thanks all.")
    mag = mail(222, "Review", lane="work", body="Where: Main Campus 2nd Floor East Wing by the Magnolia Room. Thanks.")
    recs = [team, hall, mag, PERSONAL]
    for text in ("Team meeting at 3.", "Great job on the library card.",
                 "Hall pass for the library.", "Review the budget draft today.", "Room for one more errand today."):
        assert _v(text, PERSONAL, recs) == (True, None), text
    # R6 r8 (review R7): "Bring the" (after "Great Hall.") is in that labelled value's 12-token window
    assert _v("Bring the forms for the audit today.", PERSONAL, recs) == (False, "work_location")


def test_r6_remembered_heads_refuse_from_the_file(pilot, data_dir):
    """The heads are stored with the remembered value and read back: a label past the 120-character cut keeps its
    head; an entry written by r5 (no ``heads``) still gets its head from the value."""
    pilot.set({"send": {"ok": "G1"}})
    tg = Boom()
    body = ("Where: please note that because of the renovation work the review usually held in the main administrative "
            "suite is moving Room: Suite B. Thanks.")
    prun(T0, {"mail": [mail(230, "Invitation", lane="work", body=body)], "todoist": [PERSONAL]}, [decision("silent")],
         tg)
    doc = json.loads((data_dir / validate.PLACES_FILE).read_text())
    assert len(doc["body"]) == 1 and "Suite B" not in doc["body"][0]["place"] and "Suite B" in doc["body"][0]["heads"]
    assert _vfile("Drop the binders at Suite B today.") == (False, "work_location")
    # an r5 entry: no heads key
    doc["body"] = [{"place": "OR 2. See you there", "seen": T0.isoformat()}]
    (data_dir / validate.PLACES_FILE).write_text(json.dumps(doc))
    assert _vfile("Prep slides for the OR 2 huddle today.") == (False, "work_location")
    assert _vfile("Renew the library card today.") == (True, None)

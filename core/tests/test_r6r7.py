"""R6 r7 -- review R6 (Ruby R6 r6) findings 1 and 2. Its probes Q1, Q2T, Q2U, Q5 and its ad hoc line-break
rows are reused here as regression tests (invented data, fakes only; nothing is sent anywhere, no model is called).

Finding 1 (owner decision 2): the collectors remove line breaks, so a room on its own labelled line runs on into the
next line ("Location: OR 2" / "Lunch will be provided." is collected as "Location: OR 2 Lunch will be provided.") and
r6 refused only "OR 2 Lunch will be provided" and "OR 2 Lunch", never "OR 2". r7 also refuses every leading prefix of
2+ tokens of a head ("OR 2", "OR 2 Lunch", ...), and a two-word label ("Dress code:") ends a head at its first word.
Withholding is unchanged. Finding 2: clock times and dates are no longer part of a head (nor of its prefixes).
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
from test_r6r6 import PERSONAL, _emlx, _v, _vfile
from test_tick_judge import T0  # Monday 2026-11-23 09:00 ET


def _collected(plain: str | None = None, html: str | None = None) -> str:
    """The body exactly as the mail collector hands it to Ruby (``mailbody.extract``: line breaks removed)."""
    m = EmailMessage()
    m["Subject"], m["From"], m["To"] = "Invitation", "organizer@worklane.example", "me@worklane.example"
    m.set_content(plain or "plain part")
    if html is not None:
        m.add_alternative(html, subtype="html")
    return mailbody.extract(_emlx(m))["text"]


ROOMS = [   # the room, a WORK task title that names it (review R6 probe Q1)
    ("OR 2", "Prep slides for the OR 2 huddle"),
    ("5 West", "Stock the cart on 5 West"),
    ("Suite B", "Drop the binders at Suite B"),
    ("East tower", "Supplies go to East tower"),
    ("Great Hall", "Set up chairs in the Great Hall"),
    ("Team Room", "Debrief in the Team Room"),
    ("Room 12", "Unlock Room 12"),
    ("Bed 4", "Rounding at Bed 4"),
    ("Conference Room B", "Set up Conference Room B projector"),
]

# name -> (kind, template); "flat": the body as collected; "plain" / "html": through the collector's mailbody.extract.
# Every row of review R6 finding 1 (probe Q1 and the ad hoc line-break rows), plus Q7's no-space and bullet shapes.
SHAPES = {
    "dot_then_capital": ("flat", "Heads up. Location: {room}. See you there."),
    "value_ends_body": ("flat", "Heads up. Location: {room}"),
    "comma_clause": ("flat", "Heads up. Location: {room}, see you there."),
    "outlook_stars": ("plain", "When: Thursday, December 10, 2026 9:45 AM-10:45 AM (UTC-05:00) Eastern Time.\n"
                               "Where: {room}\n\n*~*~*~*~*~*~*~*~*~*\n\nPlease bring the corrective action grid.\n"),
    "nl_next_label": ("plain", "Where: {room}\nWhen: Thursday 9:45\n"),
    "nl_please": ("plain", "Location: {room}\nPlease be on time.\n"),
    "nl_lunch": ("plain", "Details below.\nLocation: {room}\nLunch will be provided.\n"),
    "nl_lunch_heads_up": ("plain", "Heads up.\nLocation: {room}\nLunch will be provided.\n"),
    "nl_the_agenda": ("plain", "Location: {room}\nThe agenda is attached.\n"),
    "nl_this_meeting": ("plain", "Location: {room}\nThis meeting is mandatory.\n"),
    "nl_the_meeting": ("plain", "Location: {room}\nThe meeting is mandatory.\n"),
    "nl_i_will": ("plain", "Where: {room}\nI will send the slides.\n"),
    "nl_if_you": ("plain", "Location: {room}\nIf you cannot attend, tell Dana.\n"),
    "nl_parking": ("plain", "Location: {room}\nParking is in Lot C.\n"),
    "nl_looking_forward": ("plain", "Location: {room}\nLooking forward to it.\n"),
    "nl_light_refreshments": ("plain", "Date: Thursday\nTime: 9:45 AM\nLocation: {room}\n\n"
                                       "Light refreshments will be served.\n"),
    "nl_questions": ("plain", "Location: {room}\nQuestions? Call Dana.\n"),
    "nl_best_dana": ("plain", "Location: {room}\n\nBest,\nDana\n"),
    "nl_name_signature": ("plain", "Where: {room}\n\nDana Smith\nSafety Manager\n"),
    "nl_all_comma": ("plain", "When: Thursday 9:45 AM\nWhere: {room}\n\nAll,\n\nLunch will be provided.\n"),
    "nl_numbered_list": ("plain", "Where: {room}\n1. Budget\n2. Staffing\n"),
    "nl_dress_code": ("plain", "Location: {room}\nDress code: scrubs\n"),
    "nl_teams_block": ("plain", "Where: {room}\n\n____________________\nMicrosoft Teams meeting\n"
                                "Join on your computer\n"),
    "nl_sent_from": ("plain", "Location: {room}\nSent from my iPhone\n"),
    "nl_lower_next": ("plain", "Location: {room}\nlunch will be provided\n"),
    "html_two_p": ("html", "<p>Location: {room}</p><p>Lunch will be provided.</p>"),
    "html_br": ("html", "<div>Location: {room}<br>Lunch will be provided.</div>"),
    "inline_weekday": ("flat", "Location: {room} Thursday at 9:45."),
    "inline_and": ("flat", "Location: {room} and it starts at 9."),
    "dot_then_lower": ("flat", "Where: {room}. lunch provided."),
    "paren": ("flat", "Location: {room} (use the east entrance)"),
    "dash": ("flat", "Location: {room} - see the invite"),
    "pipe": ("flat", "Location: {room} | Thursday 9:45"),
    "abbrev_then_sentence": ("flat", "Location: {room} Bldg. Lunch provided."),
    "no_space_after_stop": ("flat", "Location: {room}.See you there"),
    "bullet": ("flat", "Location: {room} • Lunch provided"),
}


def _body(kind, tpl, room):
    s = tpl.format(room=room)
    if kind == "plain":
        return _collected(plain=s)
    if kind == "html":
        return _collected(html=s)
    return s


@pytest.mark.parametrize("shape", sorted(SHAPES))
def test_r7_q1_a_labelled_room_is_refused_whatever_follows_it(shape):
    """Probe Q1 (+ the ad hoc rows): mail A labels the room (its subject does not name it), a WORK task's own title
    names it; the text is that title plus " today.", filed under the task; the place list is empty. r6 passed 15 of
    these layouts for at least one room ("OR 2" in 12)."""
    kind, tpl = SHAPES[shape]
    for i, (room, title) in enumerate(ROOMS):
        body = _body(kind, tpl, room)
        a = mail(600 + i, "Invitation: Corrective action review", lane="work", body=body)
        t = task(8, "2026-11-23", lane="work", title=title)
        assert room not in validate.model_view(a)["body"], (shape, room)                # withholding as r5 / r6
        assert _v(title + " today.", t, [a, t, PERSONAL]) == (False, "work_location"), (shape, room, body)
        assert _v(title + " today.", t, [t, PERSONAL]) == (True, None), (shape, room)  # without mail A: 2c free text


@pytest.mark.parametrize("shape", sorted(SHAPES))
def test_r7_or2_spellings_refused_in_every_layout(shape):
    kind, tpl = SHAPES[shape]
    a = mail(650, "Invitation: Safety huddle", lane="work", body=_body(kind, tpl, "OR 2"))
    for text in ("Huddle in OR 2 at 9.", "Huddle in OR2 at 9.", "Huddle in O.R. 2 at 9.", "Huddle in OR-2 at 9."):
        assert _v(text, PERSONAL, [a, PERSONAL]) == (False, "work_location"), (shape, text)
    assert _v("Pick 1 or 2 library books.", PERSONAL, [a, PERSONAL]) == (True, None), shape


def test_r7_head_prefixes():
    head = validate.place_head("OR 2 Lunch will be provided")
    assert head == "OR 2 Lunch will be provided"                       # the head itself is unchanged
    assert [" ".join(p) for p in validate._head_prefixes(head)] == [
        "OR 2", "OR 2 Lunch", "OR 2 Lunch will", "OR 2 Lunch will be", "OR 2 Lunch will be provided"]
    assert validate._head_prefixes("Cafeteria") == []                 # one token: the single-word rules
    assert validate.place_head("OR 2 Dress code: scrubs") == "OR 2"   # a two-word label ends the head at its 1st word
    assert validate.place_head("Great Hall Dress code: scrubs") == "Great Hall"
    assert validate.place_head("Main tower NICU: Conference Room 2") == "Main tower"   # r6, unchanged
    assert validate.place_head("OR 2.See you there") == "OR 2"        # a full stop with no space after it
    assert validate.place_head("O.R. 2. See you") == "O.R. 2"         # initials still are not a sentence end


@pytest.mark.parametrize("plain,text", [
    ("Location: Room 12\nLunch will be provided.\n", "Unlock room 12 for the cleaners."),
    ("Location: 5 West\nThe meeting is mandatory.\n", "Skills fair on 5 West."),
    ("Location: East tower\nParking is in Lot C.\n", "Supplies go to the east tower."),
    ("Location: Great Hall\nI will send the slides.\n", "Chairs for the Great Hall."),
    ("Location: Conference Room B\nLunch will be provided.\n", "Book Conference Room B for Friday."),
    ("Location: Building 4, OR 2\nLunch will be provided.\n", "Huddle in OR 2."),       # the start of a comma part
])
def test_r7_the_rooms_of_the_brief_are_refused_in_any_text(plain, text):
    a = mail(660, "Invitation", lane="work", body=_collected(plain=plain))
    assert _v(text, PERSONAL, [a, PERSONAL]) == (False, "work_location")


def test_r7_documented_residual_a_room_inside_a_head_part():
    """r7's READY residual (a room that starts neither the head nor one of its comma parts, \"OR 2\" of \"Main OR 2\" /
    next line) is closed in r8: \"OR 2\" is a 2-token run with a distinctive token in the value's token window."""
    a = mail(661, "Invitation", lane="work", body=_collected(plain="Location: Main OR 2\nLunch will be provided.\n"))
    assert _v("Huddle in Main OR 2.", PERSONAL, [a, PERSONAL]) == (False, "work_location")
    assert _v("Huddle in OR 2.", PERSONAL, [a, PERSONAL]) == (False, "work_location")       # r8 (r7: passed)


# ---------------------------------------------------------------- probes Q2T / Q2U (the review R6 blocking run)

LB = "Heads up.\nLocation: OR 2\nLunch will be provided.\n"


def test_r7_q2t_line_break_after_the_room_mail_b_subject_names_it(pilot, data_dir):
    """Probe Q2T: mail A "Heads up." / "Location: OR 2" / "Lunch will be provided." through the collector, mail B's
    subject names the room; place list empty. r6 sent "Reminder: the huddle is in OR 2 tomorrow." by iMessage."""
    pilot.set({"send": {"ok": "G1"}})
    tg = Boom()
    body = _collected(plain=LB)
    assert body == "Heads up. Location: OR 2 Lunch will be provided."
    a = mail(42, "Invitation: Safety huddle", lane="work", body=body)
    b = mail(46, "Reminder: huddle in OR 2 tomorrow", lane="work", body="Bring the grid.")
    d = decision("offer", "mail:46", "Reminder: the huddle is in OR 2 tomorrow.", lane="work")
    rec, user = _prun_prompt(T0, {"mail": [a, b], "todoist": [PERSONAL]}, [d], tg)
    assert "Location: (place withheld)" in user and "Lunch will be provided" not in user   # withholding as r5
    assert "huddle in OR 2" in user                                                          # mail B (2c free text)
    assert rec["render_from_rule"] == "work_location" and rec["reason"] == "sent"
    sent = pilot.texts()
    assert sent and all("OR 2" not in t and "OR2" not in t for t in sent), sent              # the pointer wording
    assert not tg.calls
    doc = json.loads((data_dir / validate.PLACES_FILE).read_text())
    assert doc["body"] == [{"place": "OR 2 Lunch will be provided", "seen": T0.isoformat(),
                            "heads": ["OR 2 Lunch will be provided"],
                            "windows": ["Location: OR 2 Lunch will be provided"]}]      # r8: + the token window


def test_r7_q2u_day_two_remembered_value_only(pilot, data_dir):
    """Probe Q2U: day 1 mail A is collected (silent tick); day 2 it is gone and a WORK task's title names the room.
    r6 sent "Prep slides for the OR 2 huddle today." by iMessage."""
    pilot.set({"send": {"ok": "G1"}})
    tg = Boom()
    a = mail(42, "Invitation: Safety huddle", lane="work", body=_collected(plain=LB))
    prun(T0, {"mail": [a], "todoist": [PERSONAL]}, [decision("silent")], tg)
    t = task(8, "2026-11-24", lane="work", title="Prep slides for the OR 2 huddle")
    d = decision("offer", "todoist:8", "Prep slides for the OR 2 huddle today.", lane="work")
    rec, _ = _prun_prompt(T0 + timedelta(days=1), {"todoist": [t]}, [d], tg)
    assert rec["render_from_rule"] == "work_location" and rec["reason"] == "sent"
    sent = pilot.texts()
    assert sent and all("OR 2" not in x for x in sent), sent
    assert not tg.calls
    assert _vfile("Renew the library card today.") == (True, None)


def test_r7_r6_written_entry_refuses_by_prefix(data_dir):
    """An entry written by r6 (value and head "OR 2 Lunch will be provided") refuses "OR 2" after the update."""
    (data_dir / validate.PLACES_FILE).write_text(json.dumps({"schema": validate.PLACES_SCHEMA, "body": [
        {"place": "OR 2 Lunch will be provided", "seen": T0.isoformat(), "heads": ["OR 2 Lunch will be provided"]}]}))
    validate._PLACES_CACHE.clear()
    assert _vfile("Prep slides for the OR 2 huddle today.") == (False, "work_location")
    assert _vfile("Renew the library card today.") == (True, None)


# ---------------------------------------------------------------- finding 2: clock times and dates

@pytest.mark.parametrize("value,head", [
    ("OR 2 at 9:45 AM", "OR 2"),
    ("OR 2 at 9:45", "OR 2"),
    ("OR 2, Thursday December 10 at 9:45", "OR 2"),
    ("OR 2 on Dec 10", "OR 2"),
    ("OR 2 Thursday at 9:45", "OR 2"),
    ("Room 12, 2:30 PM", "Room 12"),
    ("OR 2 on 12/10 at noon", "OR 2"),
    ("Thursday, Dec 10 at 9:45 in Lakeside wing Room 214", "Lakeside wing Room 214"),   # a leading date is skipped
    ("9:45 AM in OR 2", "OR 2"),
    ("Thursday 9:45", ""),
    ("Sun Room 4. Thanks", "Sun Room 4"),                              # "Sun" is a weekday only before a date / time
])
def test_r7_no_clock_time_or_date_in_a_head(value, head):
    assert validate.place_head(value) == head


@pytest.mark.parametrize("body,text", [
    # review R6 finding 2 (refused on r6, passed on r5), filed under a personal task
    ("Where: OR 2 at 9:45 AM", "Dentist at 9:45 AM."),
    ("Where: OR 2 at 9:45", "School pickup at 9:45."),
    ("Location: OR 2, Thursday December 10 at 9:45", "Call the plumber at 9:45."),
    ("Where: OR 2 on Dec 10", "Dentist Dec 10, bring the card."),
    ("Location: OR 2 Thursday December 10 at 9:45", "Dentist Thursday December 10."),
    ("Location: Your office at 3 PM", "Dentist office at 3 PM."),
])
def test_r7_a_time_or_date_in_a_labelled_value_does_not_refuse_texts(body, text):
    a = mail(670, "Invitation", lane="work", body=body)
    assert _v(text, PERSONAL, [a, PERSONAL]) == (True, None)
    if "OR 2" in body:
        assert _v("Huddle in OR 2.", PERSONAL, [a, PERSONAL]) == (False, "work_location")   # the room still is


# ---------------------------------------------------------------- ordinary nudges

def test_r7_ordinary_nudges_still_pass():
    """Words of the line after a room are still refused by the r5 single-word rules of a short value when written
    with a capital ("Lunch ..." after "OR 2 Lunch will be provided", as on r5 / r6); these texts are not."""
    bodies = [
        "Hi all Location: Conference Room B Please review the attached agenda and send updates to Dana before Friday",
        "When: Thursday 9:45 AM Where: Lakeside wing Room 214 Bring the staffing grid and the Daylight audit binder",
        "Where: Team Room Please bring the forms for the audit",
        "Where: Great Hall. Bring the grid. Thanks all.",
        "Where: Main Campus 2nd Floor East Wing by the Magnolia Room. Thanks.",
    ] + [_body(kind, tpl, "OR 2") for kind, tpl in SHAPES.values()]
    recs = [mail(700 + i, "Invitation", lane="work", body=b) for i, b in enumerate(bodies)] + [PERSONAL]
    for text in ("Review the budget draft today.", "Daylight saving ends Sunday; move the clocks.",
                 "Team meeting at 3.", "Great job on the library card.", "Room for one more errand today.",
                 "Call the plumber at 9:45.", "School pickup at 9:45 on Thursday."):
        assert _v(text, PERSONAL, recs) == (True, None), text
    # R6 r8 (review R7): \"Bring the\" is in a labelled value's 12-token window (\"Great Hall. Bring the grid.\")
    assert _v("Bring the library card to the desk today.", PERSONAL, recs) == (False, "work_location")


def test_r7_newly_refused_common_prefixes_are_fail_safe():
    """READY lists these: a head that starts with common words refuses its 2-word start for 30 days (fails safe)."""
    full = mail(710, "Staffing", lane="work", body="There is no room: we are full. Bring the staffing grid to Dana.")
    assert _v("We are out of milk.", PERSONAL, [full, PERSONAL]) == (False, "work_location")
    conf = mail(711, "Agenda", lane="work", body="Location: Conference Room B Please review the agenda.")
    assert _v("Book the conference room for the book club.", PERSONAL, [conf, PERSONAL]) == (False, "work_location")

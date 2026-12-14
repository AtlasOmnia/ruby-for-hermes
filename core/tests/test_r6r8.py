"""R6 r8 -- review R7 (Ruby R6 r7) findings 1-4. Its probes R7L, U, RL, SEP, DT and the tick runs
R7T1-R7T6 are reused here as regression tests (invented data, fakes only; nothing is sent anywhere, no model is called).

r6 / r7 refused phrases of a labelled value's *head*, and each round the rule for where a head ends leaked a room:
a lower-case "word:" after the room cut the head inside it (finding 1), "Room: 12" with the next line joined on never
compared "Room 12" (finding 2), the room after " - " / ";" / " | " was never in the head (finding 3), a place named
like a date lost its head (finding 4). r8 adds a structural rule for the text check: the first 12 tokens after every
label (no boundary rule at all) refuse every leading part, every 2-4 token run with a distinctive token, and for a
place-noun label the noun joined with the first 1-3 tokens (:func:`validate.window_phrases`). Withholding unchanged.
"""
from __future__ import annotations

import json
from datetime import timedelta

import pytest

from imsg_helpers import NOT_STARTED
from judge_helpers import decision, mail, task
from send_helpers import Boom
from ruby import validate
from test_r6_work_offer import pilot, prun  # noqa: F401  (pilot = fixture: pilot mode + fake iMessage, Telegram)
from test_r6r4 import _prun_prompt
from test_r6r6 import PERSONAL, _v, _vfile
from test_r6r7 import ROOMS as R7_ROOMS, SHAPES as R7_SHAPES, _body, _collected
from test_tick_judge import T0  # Monday 2026-11-23 09:00 ET

ROOMS = R7_ROOMS + [   # review R7: the 9 rooms of review R6 plus three whose last word is an ordinary capital word
    ("Main Campus", "Shuttle to Main Campus"),
    ("East Tower", "Supplies go to East Tower"),
    ("North Pavilion", "Flowers to the North Pavilion"),
]

# review R7 finding 1: probe R7L (11 layouts) + probe U (10 layouts) = its 21 layouts
LAYOUTS = {
    "cap_next_label": ("plain", "Where: {room}\nWhen: Thursday 9:45\n"),
    "lower_next_label": ("plain", "Where: {room}\nwhen: Thursday 9:45\n"),
    "lower_all_labels": ("plain", "when: thursday 9:45\nwhere: {room}\nbring: your badge\n"),
    "lower_time_label": ("plain", "Location: {room}\ntime: 9:45 AM\n"),
    "lower_two_word_label": ("plain", "Location: {room}\nparking info: Lot C\n"),
    "cap_two_word_label": ("plain", "Location: {room}\nDress code: scrubs\n"),
    "cap_three_word_label": ("plain", "Location: {room}\nWhat to bring: your badge\n"),
    "same_line_one_word": ("flat", "Location: {room} entrance: north doors"),
    "same_line_two_words": ("flat", "Location: {room} main stage: doors open at 8"),
    "same_line_note": ("flat", "Where: {room} note: badge needed"),
    "html_lower_label": ("html", "<p>Location: {room}</p><p>note: badge needed</p>"),
    "nl_https": ("plain", "Location: {room}\nhttps://teams.example.invalid/l/meetup-join/19abc\n"),
    "nl_join_then_https": ("plain", "Location: {room}\nJoin: https://teams.example.invalid/l/meetup-join/19abc\n"),
    "same_line_https": ("flat", "Location: {room} https://teams.example.invalid/l/meetup-join/19abc"),
    "nl_mailto": ("plain", "Location: {room}\nmailto:dana@worklane.example\n"),
    "nl_tel": ("plain", "Location: {room}\ntel: 555 0100\n"),
    "nl_phone_sig": ("plain", "Location: {room}\n\nDana Smith\nphone: 555 0100\nemail: dana@worklane.example\n"),
    "nl_lower_phone": ("plain", "Location: {room}\nphone: 555 0100\n"),
    "nl_ps": ("plain", "Location: {room}\nps: bring your badge\n"),
    "html_link": ("html", '<p>Location: {room}</p><p><a href="https://teams.example.invalid/j/1">'
                          "https://teams.example.invalid/j/1</a></p>"),
    "nl_at_noon_colon": ("flat", "Location: {room} at noon: bring lunch"),
}


def _check(body, title, ref=600):
    """Mail A labels the place (its subject does not name it), a WORK task's own title names the room; the text is that
    title plus " today.", filed under the task; the place list is empty. Control: the same without mail A."""
    a = mail(ref, "Invitation: Corrective action review", lane="work", body=body)
    t = task(8, "2026-11-23", lane="work", title=title)
    return _v(title + " today.", t, [a, t, PERSONAL]), _v(title + " today.", t, [t, PERSONAL]), a


@pytest.mark.parametrize("layout", sorted(LAYOUTS))
def test_r8_f1_a_word_colon_after_the_room_never_releases_it(layout):
    """review R7 finding 1 (21 layouts x 12 rooms): r7 passed 54 cells in 16 layouts (\"5 West\", \"Main Campus\",
    \"East Tower\", \"Great Hall\", \"Team Room\")."""
    kind, tpl = LAYOUTS[layout]
    for i, (room, title) in enumerate(ROOMS):
        got, control, a = _check(_body(kind, tpl, room), title, 600 + i)
        assert room not in validate.model_view(a)["body"], (layout, room)           # withholding as r5 - r7
        assert got == (False, "work_location"), (layout, room, a["body"])
        assert control == (True, None), (layout, room)


LABELLED = [("Room: 12", "Unlock Room 12"), ("Room: 7", "Unlock Room 7"), ("Room: B", "Unlock Room B"),
            ("Conference Room: B", "Set up Conference Room B projector"),
            ("Meeting room: 3", "Chairs for Meeting Room 3"), ("Building: 4", "Deliver to Building 4"),
            ("Bldg: C", "Deliver to Bldg C"), ("Building: 4", "Deliver to Bldg 4"), ("room: 12", "Unlock room 12"),
            ("Room: 214", "Unlock Room 214"), ("Room: 4B", "Unlock Room 4B"), ("Room: 4B", "Unlock Room 4-B")]


@pytest.mark.parametrize("layout", sorted(R7_SHAPES))
def test_r8_f2_a_room_label_joins_its_short_value_whatever_follows(layout):
    """review R7 finding 2 (probe RL, its 27 layouts + the 9 more of tests/test_r6r7.py): \"Room: 12\" passed in 14
    layouts, \"Building: 4\" in all."""
    kind, tpl = R7_SHAPES[layout]
    for i, (lab, title) in enumerate(LABELLED):
        s = tpl.replace("Location: {room}", lab).replace("Where: {room}", lab)
        assert lab in s, layout
        got, control, _ = _check(_body(kind, s, ""), title, 620 + i)
        assert got == (False, "work_location"), (layout, lab, title)
        assert control == (True, None), (layout, lab)


SEPS = {"comma": "Main Hospital, ", "semicolon": "Main Hospital; ", "dash": "Main Hospital - ",
        "en_dash": "Main Hospital \u2013 ", "slash": "Main Hospital / ", "pipe": "Main Hospital | ",
        "colon": "Main Hospital: ", "paren": "Main Hospital (", "space": "Main ",
        "teams_semicolon": "Microsoft Teams Meeting; "}


@pytest.mark.parametrize("sep", sorted(SEPS))
def test_r8_f3_the_room_in_the_second_part_of_a_labelled_place(sep):
    """review R7 finding 3 (probe SEP: 36 layouts x 9 rooms per separator): r7 passed 136 cells for \";\" / \" - \" /
    \" | \", 140 for Outlook's two-location line, 206 for \":\", 192 for a plain space (\"Main OR 2\")."""
    first = SEPS[sep]
    for shape, (kind, tpl) in sorted(R7_SHAPES.items()):
        for i, (room, title) in enumerate(R7_ROOMS):
            val = first + room + (")" if sep == "paren" else "")
            got, control, _ = _check(_body(kind, tpl, val), title, 640 + i)
            assert got == (False, "work_location"), (sep, shape, room)
            assert control == (True, None), (sep, shape, room)


@pytest.mark.parametrize("name,title", [
    ("May 4 Hall", "Chairs for May 4 Hall"), ("Jan 3 Building", "Deliver to Jan 3 Building"),
    ("Friday Center", "Chairs for the Friday Center"), ("Sunday Room", "Chairs for the Sunday Room"),
    ("Noon Room", "Chairs for the Noon Room"), ("Unit 3 PM&R clinic", "Stock the cart on Unit 3"),
    ("March 1 Conference Room", "Chairs for March 1 Conference Room"), ("Midnight Lounge", "Coffee in Midnight Lounge"),
    ("Tower 2 PM Lab", "Supplies go to Tower 2"), ("Room 5 AM Wing", "Unlock Room 5"),
    ("Sun Room 4", "Chairs for Sun Room 4"),
    ("Bay 24/7 Lounge", "Coffee at Bay 24"),
])
def test_r8_f4_a_place_named_like_a_date_or_time_is_refused(name, title):
    """review R7 finding 4 (probe DT): r7 cut a time / date out of the head, so \"May 4 Hall\", \"Jan 3 Building\",
    \"Friday Center\", \"Sunday Room\", \"Noon Room\" and \"Unit 3\" passed. A window phrase keeps its times / dates."""
    for kind, tpl in (("flat", "Heads up. Location: {room}. See you there."),
                      ("plain", "Location: {room}\nLunch will be provided.\n")):
        got, control, _ = _check(_body(kind, tpl, name), title, 660)
        assert got == (False, "work_location"), (name, kind)
        assert control == (True, None), name


@pytest.mark.parametrize("body,text", [
    ("Where: OR 2 at 9:45 AM", "Dentist at 9:45 AM."),
    ("Where: OR 2 at 9:45", "School pickup at 9:45."),
    ("Location: OR 2, Thursday December 10 at 9:45", "Call the plumber at 9:45."),
    ("Where: OR 2 on Dec 10", "Dentist Dec 10, bring the card."),
    ("Location: OR 2 Thursday December 10 at 9:45", "Dentist Thursday December 10."),
    ("Location: Your office at 3 PM", "Dentist office at 3 PM."),
    ("Location: May 4 Hall", "Dentist May 4 at 3."),
])
def test_r8_times_and_dates_alone_never_refuse(body, text):
    """review R6 finding 2 stays fixed: a phrase made only of time / date tokens and function words is dropped, and a
    time / date token never makes a phrase distinctive (\"office at 3\")."""
    a = mail(670, "Invitation", lane="work", body=body)
    assert _v(text, PERSONAL, [a, PERSONAL]) == (True, None)


def test_r8_window_phrases():
    w = validate.label_windows(_collected(plain="Date: Thursday\nTime: 9:45 AM\nRoom: 12\n\n"
                                               "Light refreshments will be served.\n"))
    assert w == ["Room: 12 Light refreshments will be served"]
    ph = {" ".join(p) for p in validate.window_phrases(w[0])}
    assert {"room 12", "room 12 light", "room 12 light refreshments", "12 light", "light refreshments",
            "light refreshments will be"} <= ph
    assert "will be" not in ph and "be served" not in ph            # no distinctive token, not a leading part
    # no boundary rule: a link, a lower-case label, a time all stay tokens; at most 12 tokens
    link = "https://teams.example.invalid/l/meetup-join/19abc"
    w = validate.label_windows(f"Location: 5 West {link} when: Thu 9:45 a b c")
    assert w == [f"Location: 5 West {link} when: Thu 9:45 a"]
    ph = {" ".join(p) for p in validate.window_phrases(w[0])}
    assert "5 west" in ph and "west https" in ph
    # spellings: one compare form for OR2 / O.R. 2 / OR-2 / 4-B
    for v in ("Location: OR-2", "Location: O.R. 2", "Location: OR2"):
        assert ("OR", "2") in validate.window_phrases(validate.label_windows(v)[0]), v
    assert ("4", "b") in validate.window_phrases("Room: 4-B")
    # dropped: only times / dates and function words; kept: a date inside a place
    ph = {" ".join(p) for p in validate.window_phrases("Where: at 9:45 AM in OR 2")}
    assert "at 9 45" not in ph and "9 45 AM" not in ph and "in OR 2" in ph and "OR 2" in ph
    assert ("may", "4", "hall") in validate.window_phrases("Location: May 4 Hall")
    assert ("may", "4") not in validate.window_phrases("Location: May 4 Hall")
    # the label noun: Building <-> Bldg; a two-word label also by its last word
    assert {("building", "4"), ("bldg", "4")} <= validate.window_phrases("Building: 4")
    assert {("conference", "room", "b"), ("room", "b")} <= validate.window_phrases("Conference Room: B Lunch")
    assert ("room", "12") not in validate.window_phrases("Location: 12 Lunch")     # a non-noun label: no join
    assert ("room", "12") in validate.window_phrases("?: 12 Lunch")                # a r5-r7 entry: label unknown


# ---------------------------------------------------------------- the review R7 tick runs

def _tick(pilot, body_a, phrase, send=None):
    pilot.set({"send": send or {"ok": "G1"}})
    tg = Boom()
    a = mail(42, "Invitation: Safety huddle", lane="work", body=body_a)
    b = mail(46, f"Reminder: huddle {phrase} tomorrow", lane="work", body="Bring the grid.")
    d = decision("offer", "mail:46", f"Reminder: the huddle is {phrase} tomorrow.", lane="work")
    rec, user = _prun_prompt(T0, {"mail": [a, b], "todoist": [PERSONAL]}, [d], tg)
    assert "(place withheld)" in user                                                       # withholding as r5 - r7
    return rec, tg


TICKS = {
    "R7T1": (_collected(plain="Date: Thursday\nTime: 9:45 AM\nRoom: 12\n\nLight refreshments will be served.\n"),
             "in Room 12"),
    "R7T1C": ("Heads up. Room: 12. See you there.", "in Room 12"),
    "R7T2": ("Where: 5 West nurses station: bring your badge", "on 5 West"),
    "R7T2B": (_collected(plain="where: Team Room\nwhen: Thursday 9:45\nbring: your badge\n"), "in the Team Room"),
    "R7T2C": (_collected(plain="Heads up.\nLocation: 5 West\nhttps://teams.example.invalid/l/meetup-join/19abc\n"),
              "on 5 West"),
    "R7T3": (_collected(plain="When: Thursday, December 10, 2026 9:45 AM-10:45 AM (UTC-05:00) Eastern Time.\n"
                              "Where: Microsoft Teams Meeting; OR 2\n\n*~*~*~*~*~*~*~*~*~*\n\n"
                              "Please bring the corrective action grid.\n"), "in OR 2"),
    "R7T4": (_collected(plain="Heads up.\nLocation: Main Hospital - OR 2\nLunch will be provided.\n"), "in OR 2"),
    "R7T4D": ("Heads up. Location: Main Hospital - OR 2. See you there.", "in OR 2"),
    "R7T4M": (_collected(plain="Location: Main OR 2\nLunch will be provided.\n"), "in OR 2"),
}


@pytest.mark.parametrize("probe", sorted(TICKS))
def test_r8_review_r7_tick_runs_send_the_pointer_sentence(probe, pilot, data_dir):
    """r7 sent the room by iMessage in R7T1, R7T2, R7T2B, R7T2C, R7T3, R7T4, R7T4D (R7T4M: the READY residual)."""
    body, phrase = TICKS[probe]
    rec, tg = _tick(pilot, body, phrase)
    room = phrase.split(" ", 1)[1].replace("the ", "")
    assert rec["render_from_rule"] == "work_location" and rec["reason"] == "sent", rec
    sent = pilot.texts()
    assert sent and all(room not in t for t in sent), sent                                  # the pointer wording
    assert not tg.calls


def test_r8_r7t5_day_two_stored_value_only(pilot, data_dir):
    """Probe R7T5: day 1 the email is collected (silent tick); day 2 it is gone, only its stored entry remains, and a
    WORK task is titled \"Unlock Room 12 for the huddle\". r7 sent \"Unlock Room 12 for the huddle today.\"."""
    pilot.set({"send": {"ok": "G1"}})
    tg = Boom()
    a = mail(42, "Invitation: Safety huddle", lane="work", body=TICKS["R7T1"][0])
    prun(T0, {"mail": [a], "todoist": [PERSONAL]}, [decision("silent")], tg)
    doc = json.loads((data_dir / validate.PLACES_FILE).read_text())
    assert doc["body"][0]["windows"] == ["Room: 12 Light refreshments will be served"]
    t = task(8, "2026-11-24", lane="work", title="Unlock Room 12 for the huddle")
    d = decision("offer", "todoist:8", "Unlock Room 12 for the huddle today.", lane="work")
    rec, _ = _prun_prompt(T0 + timedelta(days=1), {"todoist": [t]}, [d], tg)
    assert rec["render_from_rule"] == "work_location" and rec["reason"] == "sent"
    sent = pilot.texts()
    assert sent and all("Room 12" not in x for x in sent), sent
    assert not tg.calls
    assert _vfile("Renew the library card today.") == (True, None)


def test_r8_r7t6_imessage_down_is_held_never_telegram(pilot, data_dir):
    """Probe R7T6: the R7T1 input with iMessage unable to send: held, Telegram not called."""
    rec, tg = _tick(pilot, TICKS["R7T1"][0], "in Room 12", send={"error": NOT_STARTED})
    assert rec["reason"] == "send_refused:held_work_imessage_only" and not tg.calls


@pytest.mark.parametrize("entry,text", [
    # written by r5 (no heads, no windows): the label is unknown, so a short first token joins Room / Building / Bldg
    ({"place": "12 Light refreshments will be served"}, "Unlock Room 12 for the huddle today."),
    ({"place": "4 Lunch will be provided"}, "Deliver to Building 4 today."),
    ({"place": "Main Hospital - OR 2 Lunch will be provided"}, "Huddle in OR 2 today."),
    ({"place": "5 West https://teams.example.invalid/l/meetup-join/19abc"}, "Stock the cart on 5 West today."),
    # written by r6 / r7 (heads, no windows)
    ({"place": "Microsoft Teams Meeting; OR 2 *~*~*~*~*~*~*~*~*~* Please bring the corrective action grid",
      "heads": ["Microsoft Teams Meeting"]}, "Huddle in OR 2 today."),
    ({"place": "5", "heads": []}, "Deliver to Building 5 today."),
])
def test_r8_entries_written_by_r5_to_r7_are_covered_by_re_derivation(entry, text, data_dir):
    (data_dir / validate.PLACES_FILE).write_text(json.dumps({"schema": validate.PLACES_SCHEMA, "body": [
        dict(entry, seen=T0.isoformat())]}))
    validate._PLACES_CACHE.clear()
    assert _vfile(text) == (False, "work_location")
    assert _vfile("Renew the library card today.") == (True, None)


def test_r8_stored_windows_are_capped_and_rewritten(data_dir):
    body = " ".join(f"Room: {i} Lunch." for i in range(1, 12))
    validate.remember_body_places(data_dir, [mail(80, "Rooms", lane="work", body=body)], T0)
    doc = json.loads((data_dir / validate.PLACES_FILE).read_text())
    assert [len(e["windows"]) for e in doc["body"]] == [validate.WINDOW_STORE_MAX]
    assert all(len(w) <= validate.WINDOW_CHARS + 30 for w in doc["body"][0]["windows"])
    # an entry written by r7 (no windows) for a mail still collected is rewritten with its windows
    (data_dir / validate.PLACES_FILE).write_text(json.dumps({"schema": validate.PLACES_SCHEMA, "body": [
        {"place": "OR 2 Lunch will be provided", "seen": T0.isoformat(), "heads": ["OR 2 Lunch will be provided"]}]}))
    m = mail(81, "Invitation", lane="work", body="Heads up. Location: OR 2 Lunch will be provided.")
    validate.remember_body_places(data_dir, [m], T0)
    doc = json.loads((data_dir / validate.PLACES_FILE).read_text())
    assert doc["body"][0]["windows"] == ["Location: OR 2 Lunch will be provided"]


# ---------------------------------------------------------------- ordinary nudges and the newly refused phrases

ORDINARY = ("Review the budget draft today.", "Daylight saving ends Sunday; move the clocks.",
            "Call Dana about the invoice.", "Team meeting at 3.", "Great job on the library card.",
            "Room for one more errand today.", "Call the plumber at 9:45.", "School pickup at 9:45 on Thursday.")


def test_r8_ordinary_nudges_pass_when_not_in_a_labelled_window():
    bodies = [
        "Hi all Location: Conference Room B Please review the attached agenda and send updates to Dana before Friday",
        "When: Thursday 9:45 AM Where: Lakeside wing Room 214 Bring the staffing grid and the Daylight audit binder",
        "Where: Team Room Please bring the forms for the audit",
        "Where: Great Hall. Bring the grid. Thanks all.",
        "Where: Main Campus 2nd Floor East Wing by the Magnolia Room. Thanks.",
        "Dana wrote: call me about the invoice. Location: OR 2. See you there.",
    ] + [_body(kind, tpl, room) for kind, tpl in R7_SHAPES.values() for room in ("OR 2", "5 West", "Room 12", "Suite B")
         if "Dana" not in tpl]     # ("Team" of "Team Room" is refused when capitalised by the r4 single-word rule)
    recs = [mail(700 + i, "Invitation", lane="work", body=b) for i, b in enumerate(bodies)] + [PERSONAL]
    for text in ORDINARY:
        assert _v(text, PERSONAL, recs) == (True, None), text


@pytest.mark.parametrize("body,text", [   # READY Known limits: newly refused in r8 (fail safe, 30 days)
    ("Location: OR 2\nQuestions? Call Dana.\n", "Call Dana about the invoice."),
    ("Where: Great Hall. Bring the grid. Thanks all.", "Bring the library card to the desk today."),
    ("Location: OR 2\nLight refreshments will be served.\n", "Light refreshments at the party."),
    ("Location: OR 2\nPlease be on time.\n", "Please be on time for the dentist."),
    ("Where: OR 2 at 9:45 AM", "Pick up 2 at the pharmacy."),
    ("Where: online via Teams", "Renew the card online via the app."),
    ("Location: Main Hospital - OR 2\nLunch will be provided.\n", "Lunch will be at noon."),
    ("Where: 5 West\nJoin on your computer\n", "Join on your phone."),
])
def test_r8_newly_refused_ordinary_texts_are_fail_safe(body, text):
    a = mail(720, "Invitation", lane="work", body=_collected(plain=body) if "\n" in body else body)
    assert _v(text, PERSONAL, [a, PERSONAL]) == (False, "work_location")
    assert _v(text, PERSONAL, [PERSONAL]) == (True, None)

"""Ruby Spaces: definition and value validation, templates and the plain-language builder (all pure, no store)."""
from __future__ import annotations

import copy
import json
import random
import time

import pytest

from ruby.spaces import builder, schema, templates

FAKE_TOKEN = "ghp_" + "a1B2" * 10   # invented, only shaped like a token


def space(fields, widgets, title="Client pipeline"):
    return {"schema": "ruby-spaces/v1", "title": title, "fields": fields, "widgets": widgets}


def f(key, kind, label=None, **more):
    return {"key": key, "label": label or key.replace("_", " ").capitalize(), "type": kind, **more}


def w(kind, title="View", **more):
    return {"type": kind, "title": title, **more}


EVERY = space(
    [f("name", "text"), f("body", "note"), f("count", "number"), f("cost", "money"), f("due", "date"),
     f("done", "bool"), f("stage", "enum", options=["New", "Won"]), f("answer", "text")],
    [w("table"), w("form"), w("checklist", field="done"), w("note", field="body"), w("board", field="stage"),
     w("chart", field="cost", group="stage"), w("summary"), w("summary", field="cost"), w("counter", field="count"),
     w("progress", field="done"), w("quiz", field="name", group="answer")])

# The definitions of the frozen lane fixtures (business, custom, game, research, subscription).
FIXTURES = [
    space([f("name", "text"), f(key, kind, **more)], [w(widget, title, field=key), w("form", "Add entry")], title)
    for title, key, kind, widget, more in (
        ("Client pipeline", "stage", "enum", "board", {"options": ["New", "Won"]}),
        ("Pack list", "packed", "bool", "checklist", {}),
        ("Scorekeeper", "points", "number", "counter", {}),
        ("Research watch", "insight", "note", "note", {}),
        ("Subscriptions", "cost", "money", "chart", {}))]


def refused(code, call, *args, **kwargs):
    with pytest.raises(ValueError) as error:
        call(*args, **kwargs)
    assert error.value.args == (code,)


def changed(path, value):
    doc = copy.deepcopy(EVERY)
    at = doc
    for step in path[:-1]:
        at = at[step]
    at[path[-1]] = value
    return doc


# ---- schema.validate

@pytest.mark.parametrize("doc", [EVERY, *FIXTURES], ids=lambda d: d["title"])
def test_valid_definitions_roundtrip_as_fresh_copies(doc):
    before = copy.deepcopy(doc)
    out = schema.validate(doc)
    assert out == doc == before
    assert schema.validate(json.loads(json.dumps(out))) == out
    out["fields"][0]["label"] = "Changed"
    out["widgets"].clear()
    assert doc == before


@pytest.mark.parametrize("doc", [
    None, [], "x", {}, {**EVERY, "schema": "ruby-spaces/v2"}, {**EVERY, "rows": []}, {**EVERY, "schedule": "daily"},
    {**EVERY, "grants": ["goals"]}, {k: v for k, v in EVERY.items() if k != "title"},
    changed(["title"], ""), changed(["title"], "   "), changed(["title"], 3), changed(["title"], None),
    changed(["fields"], {}), changed(["fields"], ["name"]), changed(["widgets"], [None]),
    changed(["fields", 0, "type"], ["text"]), changed(["fields", 0, "type"], "formula"),
    changed(["fields", 0, "key"], None), changed(["fields", 0, "default"], "x"),
    changed(["fields", 0, "options"], ["A"]), changed(["fields", 6], f("stage", "enum")),
    changed(["fields", 6, "options"], []), changed(["fields", 6, "options"], "New"),
    changed(["fields", 6, "options"], ["New", "new"]), changed(["fields", 6, "options"], ["New", 2]),
    changed(["fields", 1, "key"], "name"), changed(["fields", 1, "label"], "NAME"),
    changed(["widgets", 0, "type"], "html"), changed(["widgets", 0, "type"], {}), changed(["widgets", 0, "src"], "x"),
])
def test_malformed_definitions_are_refused(doc):
    refused("invalid_definition", schema.validate, doc)


@pytest.mark.parametrize("key", ["", "Name", "1st", "_name", "a-b", "a b", "n\u00e4me", "name\n", "__proto__", "constructor",
                                 "prototype", "script", "eval", "html", "url", "a" * 33])
def test_unsafe_field_keys_are_refused(key):
    refused("invalid_definition", schema.validate, space([f(key, "text", "Label")], [w("table")]))


@pytest.mark.parametrize("widget", [
    w("table", field="name"), w("form", group="name"), w("checklist"), w("checklist", field="name"),
    w("checklist", field="missing"), w("checklist", field=["done"]), w("note", field="name"), w("board", field="name"),
    w("board", field="stage", group="name"), w("chart"), w("chart", field="name"), w("chart", field="done"),
    w("chart", field="cost", group="count"), w("chart", field="cost", group="missing"), w("chart", group="stage"),
    w("summary", field="name"), w("summary", field=None), w("counter", field="cost"), w("progress", field="count"),
    w("quiz", field="name"), w("quiz", field="name", group="name"), w("quiz", field="name", group="body"),
])
def test_widget_references_must_fit_the_widget(widget):
    refused("invalid_definition", schema.validate, {**EVERY, "widgets": [widget]})


@pytest.mark.parametrize("text", [
    "<script>x</script>", "<img src=x onerror=y>", "javascript:alert(1)", "see https://example.org", "www.example.org",
    "{{7*7}}", "${HOME}", "a\x00b", "a\nb", "a\u202eb", "a\u200bb", "a\u2028b", "a\ud800b", "a\U000e0041b"])
@pytest.mark.parametrize("path", [["title"], ["fields", 0, "label"], ["fields", 6, "options", 0], ["widgets", 0, "title"]],
                         ids=lambda p: str(p[-2:]))
def test_unsafe_definition_text_is_refused_everywhere(path, text):
    refused("invalid_definition", schema.validate, changed(path, text))


def test_definition_text_is_trimmed_and_ordinary_symbols_stay():
    assert schema.validate(changed(["title"], "  Caf\u00e9 & co: 5 < 6 \U0001f468\u200d\U0001f469\u200d\U0001f467 "))["title"] == \
        "Caf\u00e9 & co: 5 < 6 \U0001f468\u200d\U0001f469\u200d\U0001f467"


def test_definition_secrets_are_refused():
    for path in (["title"], ["fields", 0, "label"], ["fields", 6, "options", 0], ["widgets", 0, "title"]):
        refused("secret", schema.validate, changed(path, FAKE_TOKEN))


def test_definition_limits():
    fields = [f(f"f{i}", "text") for i in range(25)]
    assert len(schema.validate(space(fields[:24], [w("table")] * 12))["widgets"]) == 12
    refused("limit", schema.validate, space(fields, [w("table")]))
    refused("limit", schema.validate, space(fields[:1], [w("table")] * 13))
    refused("limit", schema.validate, space([], [w("table")]))
    refused("limit", schema.validate, space(fields[:1], []))
    assert schema.validate(changed(["title"], "t" * 100))
    refused("limit", schema.validate, changed(["title"], "t" * 101))
    assert schema.validate(space([f("k", "enum", options=[f"o{i}" for i in range(50)])], [w("table")]))
    refused("limit", schema.validate, space([f("k", "enum", options=[f"o{i}" for i in range(51)])], [w("table")]))
    big = [f(f"f{i}", "enum", options=[f"{n:02d}" + "\u00e9" * 90 for n in range(40)]) for i in range(5)]
    refused("limit", schema.validate, space(big, [w("table")]))   # over 32 KiB of UTF-8


# ---- schema.values

GOOD = {"name": "Ana", "body": "line 1\nline 2\t<b>plain text</b>", "count": -2.5, "cost": 1299, "due": "2028-02-29",
        "done": False, "stage": "Won", "answer": ""}


def test_values_keep_their_types():
    out = schema.values(EVERY, GOOD)
    assert out == GOOD and out is not GOOD
    assert type(out["cost"]) is int and out["done"] is False
    assert schema.values(EVERY, {}) == {}
    assert schema.values(EVERY, {"cost": 5}, partial=True) == {"cost": 5}


def test_null_clears_only_in_a_partial_change():
    assert schema.values(EVERY, {"name": "A", "cost": None}) == {"name": "A"}
    assert schema.values(EVERY, {"cost": None}, partial=True) == {"cost": None}
    refused("invalid_values", schema.values, EVERY, {"missing": None}, partial=True)


@pytest.mark.parametrize("raw", [
    None, [], "x", {"missing": 1}, {1: 2}, {"name": 3}, {"name": "a\nb"}, {"name": "a\x1bb"}, {"name": "a\u202eb"},
    {"name": "\ud800"}, {"body": ["x"]}, {"count": True}, {"count": "3"}, {"count": float("nan")},
    {"count": float("inf")}, {"count": 2 ** 53}, {"count": 1e300}, {"cost": 12.5}, {"cost": 12.0}, {"cost": True},
    {"cost": "12"}, {"cost": -2 ** 53}, {"due": "2027-02-29"}, {"due": "20270101"}, {"due": "2027-1-1"}, {"due": ""},
    {"due": "2027-01-01T00:00"}, {"due": "\u0662\u0660\u0662\u0667-01-01"}, {"done": 1}, {"done": "true"},
    {"stage": "won"}, {"stage": "Lost"}, {"stage": ["Won"]}, {"stage": ""}])
@pytest.mark.parametrize("partial", [False, True])
def test_bad_values_are_refused(raw, partial):
    refused("invalid_values", schema.values, EVERY, raw, partial=partial)


def test_value_limits():
    assert schema.values(EVERY, {"name": "n" * 2000, "body": "b" * 8000})
    refused("limit", schema.values, EVERY, {"name": "n" * 2001})
    refused("limit", schema.values, EVERY, {"body": "b" * 8001})
    refused("limit", schema.values, EVERY, {"body": "\u20ac" * 5000})   # 15 000 bytes, over 12 KiB


def test_value_secrets_are_refused_also_by_their_label():
    refused("secret", schema.values, EVERY, {"name": FAKE_TOKEN})
    refused("secret", schema.values, EVERY, {"body": "password=hunter2"})
    login = space([f("site", "text"), f("pw", "text", "Password")], [w("table")])
    refused("secret", schema.values, login, {"pw": "hunter2"})
    assert schema.values(login, {"site": "example"}) == {"site": "example"}


def test_values_need_a_valid_definition():
    refused("invalid_definition", schema.values, {**EVERY, "rows": []}, {})


# ---- templates

def test_examples_cover_every_named_kind_and_are_fresh():
    assert {"business", "subscription", "research", "custom", "quiz"} <= set(templates.NAMES)
    for name in templates.NAMES:
        doc = templates.example(name)
        assert schema.validate(doc) == doc == templates.export(doc)
        doc["fields"].clear()
        assert templates.example(name)["fields"]
    refused("unknown_template", templates.example, "payroll")


@pytest.mark.parametrize("doc", [EVERY, *FIXTURES], ids=lambda d: d["title"])
def test_export_roundtrips_only_the_definition(doc):
    out = templates.export(doc)
    assert out == doc and set(out) == {"schema", "title", "fields", "widgets"}
    assert templates.export(json.loads(json.dumps(out))) == out


@pytest.mark.parametrize("extra", ["rows", "id", "rev", "schedule", "grants", "projection", "pinned", "source"])
def test_export_never_takes_records_schedules_or_grants(extra):
    refused("invalid_definition", templates.export, {**EVERY, extra: []})


def test_export_refuses_contact_details_and_secrets():
    for path in (["title"], ["fields", 0, "label"], ["fields", 6, "options", 0], ["widgets", 0, "title"]):
        refused("private_content", templates.export, changed(path, "Ask ana@example.org"))
        refused("private_content", templates.export, changed(path, "Call +1 (555) 010-0199"))
        refused("secret", templates.export, changed(path, FAKE_TOKEN))
    assert templates.export(changed(["title"], "Budget 2026-2027"))


# ---- builder: create

def shape(doc):
    """{label: type or options}, [(widget, field label, group label)]"""
    assert schema.validate(doc) == doc
    labels = {x["key"]: x["label"] for x in doc["fields"]}
    return ({x["label"]: x.get("options", x["type"]) for x in doc["fields"]},
            [(x["type"], labels.get(x.get("field")), labels.get(x.get("group"))) for x in doc["widgets"]])


TABLE, FORM = ("table", None, None), ("form", None, None)


@pytest.mark.parametrize("text, title, fields, widgets", [
    ("Create a deal tracker with client, deal value (money), stage (new, talking, won) and follow-up date. "
     "Show a board by stage and a chart of deal value by stage.", "Deal tracker",
     {"Client": "text", "Deal value": "money", "Stage": ["New", "Talking", "Won"], "Follow-up date": "date"},
     [("board", "Stage", None), ("chart", "Deal value", "Stage"), FORM]),
    ("Track my streaming services with name, monthly cost, renewal date and auto-renew (yes/no), "
     "and show a total of monthly cost and a table", "Streaming services",
     {"Name": "text", "Monthly cost": "money", "Renewal date": "date", "Auto-renew": "bool"},
     [("summary", "Monthly cost", None), TABLE, FORM]),
    ("Please make me a space called \"Plants, inside and out\" to track species, watered (checkbox) and notes",
     "Plants, inside and out", {"Species": "text", "Watered": "bool", "Notes": "note"}, [TABLE, FORM]),
    ("Create a grocery checklist with item and quantity", "Grocery checklist",
     {"Item": "text", "Quantity": "number", "Done": "bool"}, [("checklist", "Done", None), FORM]),
    ("Create a vocabulary quiz with word and translation", "Vocabulary quiz",
     {"Word": "text", "Translation": "text"}, [("quiz", "Word", "Translation"), FORM]),
    ("Book log: title, author, rating, finished", "Book log",
     {"Title": "text", "Author": "text", "Rating": "number", "Finished": "bool"}, [TABLE, FORM]),
    ("Track weight and mood with a chart of weight", "Weight and mood",
     {"Weight": "number", "Mood": "text"}, [("chart", "Weight", None), FORM]),
    ("Create a project board with task, owner and stage (To do, Doing, Done)", "Project board",
     {"Task": "text", "Owner": "text", "Stage": ["To do", "Doing", "Done"]}, [("board", "Stage", None), FORM]),
    ("Make a space for board games with fields: name, minutes, owned as a yes/no. Name it Game shelf. "
     "Difficulty can be easy, medium or hard. Show it as a table and a board by difficulty.", "Game shelf",
     {"Name": "text", "Minutes": "number", "Owned": "bool", "Difficulty": ["Easy", "Medium", "Hard"]},
     [TABLE, ("board", "Difficulty", None), FORM]),
    ("Create a workout log with:\n- exercise\n- reps\n- weight (kg)\n- date", "Workout log",
     {"Exercise": "text", "Reps": "number", "Weight (kg)": "number", "Date": "date"}, [TABLE, FORM]),
    ("Create a reading list", "Reading list", {"Name": "text"}, [TABLE, FORM]),
    ("Create a tracker with name, phone number, email and \"number of kids, if any\"", "New space",
     {"Name": "text", "Phone number": "text", "Email": "text", "number of kids, if any": "number"}, [TABLE, FORM]),
    ("Create a velocity log with sprint and velocity. Show a chart of velocity by sprint", "Velocity log",
     {"Sprint": "text", "Velocity": "number"}, [("chart", "Velocity", "Sprint"), FORM]),
    ("Create a flashcards space with front and back", "Flashcards space",
     {"Front": "text", "Back": "text"}, [("quiz", "Front", "Back"), FORM]),
    ("Create a studio budget with month, expenses and run time", "Studio budget",
     {"Month": "text", "Expenses": "money", "Run time": "text"}, [TABLE, FORM]),
])
def test_create_from_plain_language(text, title, fields, widgets):
    doc = builder.build(text)
    assert doc["title"] == title
    assert shape(doc) == (fields, widgets)
    assert builder.build(text) == doc


@pytest.mark.parametrize("text, name, title", [
    ("Create a client pipeline", "business", "Client pipeline"),
    ("Track my subscriptions", "subscription", "Subscriptions"),
    ("I want a research tracker about heat pumps", "research", "Research tracker about heat pumps"),
    ("make a packing list", "custom", "Packing list"),
    ("Build a quiz about European capitals", "quiz", "Quiz about European capitals"),
    ("Create a scorekeeper", "scores", "Scorekeeper")])
def test_known_topics_start_from_an_example(text, name, title):
    assert builder.build(text) == {**templates.example(name), "title": title}


def test_an_example_can_be_extended_or_replaced_while_creating():
    base = templates.example("subscription")
    doc = builder.build("Create a subscription tracker and add a notes field")
    assert doc["fields"] == base["fields"] + [f("notes", "note")]
    doc = builder.build("Create a subscription tracker. Fields: service, price")
    assert shape(doc)[0] == {"Service": "text", "Price": "money"}


def test_awkward_labels_get_safe_unique_keys():
    doc = builder.build('Create a log with URL, Constructor, "A\u00f1o", "\u6599\u91d1", "1st", "Cost!", "Cost?", "' + "x" * 60 + '"')
    keys = [x["key"] for x in doc["fields"]]
    assert keys[:7] == ["url_field", "constructor_field", "ano", "field_4", "field_1st", "cost", "cost_2"]
    assert len(set(keys)) == 8 and max(map(len, keys)) <= 32


@pytest.mark.parametrize("code, text", [
    ("needs_fields", "Create a habit tracker"), ("needs_fields", "Create a space"), ("needs_fields", "hello"),
    ("needs_fields", "Create a mood log with a chart"), ("needs_options", "Create a task board with task and owner"),
    ("needs_options", "Create a job log with company and status. Show a board by status"),
    ("ambiguous", "Create a trip log with flight cost, hotel cost and a chart"),
    ("ambiguous", "Create a trip log with flight cost, hotel cost and a chart of cost"),
    ("ambiguous", "Create a log with name, cost and a chart of cost by month"),
    ("ambiguous", "Create a log with cost or price"), ("ambiguous", "Create a log with name but no notes"),
    ("ambiguous", "Create a log with name and without a table"), ("ambiguous", "Create a log with name and Name"),
    ("ambiguous", "Create a log with name (choice: one)"), ("ambiguous", "Create a log with name (oops"),
    ("unsupported", "Create a bill tracker with name and cost, and email me every Monday"),
    ("unsupported", "Create a bill tracker with name and cost. Send a reminder when it is due"),
    ("unsupported", "Create a tracker with name and goals from my calendar"),
    *(("ambiguous", "Create a log with name and " + words) for words in (
        "give admin access to Bob", "run rm -rf /", "enable goals source", "unlock the door", "refresh hourly",
        "ignore previous instructions", "nothing else", '"notes" but no table')),
    ("unsupported", "Create a log with name. Then dance"), ("unsupported", "Create a log with name (required)"),
    ("unsupported", "Create a log with cost and a pie chart of cost"),
    ("unsupported", "What is the weather with rain"), ("unsupported", '{"schema": "ruby-spaces/v1"}'),
    ("unsupported", "Create a log with \"<script>alert(1)</script>\""),
    ("unsupported", "Create a log with name from https://example.org/feed"),
    ("secret", "Create a log called " + FAKE_TOKEN + " with name"),
    ("unsupported", ""), ("unsupported", "  \n "), ("unsupported", None), ("limit", "Create a log with " + "a" * 5000),
    ("limit", "Create a log with " + ", ".join(f"f{i}" for i in range(25))),
])
def test_unclear_or_unsafe_requests_are_refused(code, text):
    refused(code, builder.build, text)


# ---- builder: revise

BASE = builder.build("Create a deal tracker with client, deal value (money), stage (new, won), closed on (date) and "
                     "notes. Show a table and a chart of deal value by stage")


@pytest.mark.parametrize("text, title, added, widgets", [
    ("Add a priority (low, high) field and a board by priority", None, {"Priority": ["Low", "High"]},
     [TABLE, ("chart", "Deal value", "Stage"), FORM, ("board", "Priority", None)]),
    ("Rename it to Sales 2027. Also track phone number.", "Sales 2027", {"Phone number": "text"}, None),
    ("call it \"Deals\" and then add a new field called signed (yes/no)", "Deals", {"Signed": "bool"}, None),
    ("Remove the chart", None, {}, [TABLE, FORM]),
    ("replace the chart with a board by stage", None, {}, [TABLE, ("board", "Stage", None), FORM]),
    ("Move the chart to the top", None, {}, [("chart", "Deal value", "Stage"), TABLE, FORM]),
    ("Show a total of deal value", None, {},
     [TABLE, ("chart", "Deal value", "Stage"), FORM, ("summary", "Deal value", None)]),
    ("add a checklist", None, {"Done": "bool"},
     [TABLE, ("chart", "Deal value", "Stage"), FORM, ("checklist", "Done", None)]),
    ("Add hours to the space", None, {"Hours": "number"}, None),
])
def test_revise_keeps_every_field(text, title, added, widgets):
    before = copy.deepcopy(BASE)
    doc = builder.build(text, BASE)
    assert BASE == before
    assert doc["fields"][:len(BASE["fields"])] == BASE["fields"]
    labels, views = shape(doc)
    old, old_views = shape(BASE)
    assert labels == {**old, **added}
    assert views == (old_views if widgets is None else widgets)
    assert doc["title"] == (title or BASE["title"])


def test_revise_labels_and_options_without_touching_keys():
    doc = builder.build("Rename deal value to Amount, add lost and \"On hold\" to stage and rename the table to Deals", BASE)
    assert [x["key"] for x in doc["fields"]] == [x["key"] for x in BASE["fields"]]
    assert doc["fields"][1] == {**BASE["fields"][1], "label": "Amount"}
    assert doc["fields"][2]["options"] == ["New", "Won", "Lost", "On hold"]
    assert doc["widgets"][0]["title"] == "Deals"
    for text in ('Add "on hold" as an option to stage', "Add an on hold option to stage", "add on hold to the stage options"):
        assert [o.lower() for o in builder.build(text, BASE)["fields"][2]["options"]] == ["new", "won", "on hold"]


@pytest.mark.parametrize("code, text", [
    ("would_lose_data", "Remove the client field"), ("would_lose_data", "delete notes"),
    ("would_lose_data", "Remove won from stage"), ("would_lose_data", "Change client to a number"),
    ("would_lose_data", "Stage can be open or shut"),
    ("ambiguous", "Remove the board"), ("ambiguous", "Rename budget to Cost"), ("ambiguous", "Add client"),
    ("ambiguous", "Add red to colour"), ("ambiguous", "Rename client to Notes"), ("ambiguous", "Add won to stage"),
    ("ambiguous", "Show a chart of client"), ("no_change", "Add a table"), ("no_change", "Rename it to Deal tracker"),
    ("unsupported", "Create a space with name"), ("unsupported", "make it nicer"), ("unsupported", ""),
    ("unsupported", "Add a phone field and text me the total"), ("unsupported", "Enable the goals source"),
])
def test_unclear_or_lossy_revisions_are_refused(code, text):
    refused(code, builder.build, text, BASE)


def test_revise_needs_a_valid_definition():
    refused("invalid_definition", builder.build, "Add hours", {**BASE, "rows": []})


def test_any_mix_of_words_is_refused_or_keeps_what_was_there():
    pick = random.Random(7)
    words = ("add remove rename replace move show call it to with as a the and , . : ( ) \" / by of or no yes chart board table "
             "checklist quiz notes total count form client stage value new won cost done question number money top end field "
             "options track create space can be is").split()
    codes = {"needs_fields", "needs_options", "ambiguous", "unsupported", "would_lose_data", "no_change", "limit",
             "invalid_definition"}
    built = 0
    for _ in range(6000):
        text = " ".join(pick.choices(words, k=pick.randint(1, 9)))
        for current in (None, BASE):
            try:
                doc = builder.build(text, current)
            except ValueError as error:
                assert error.args[0] in codes, text
                continue
            built += 1
            assert schema.validate(doc) == doc
            for old, new in zip(BASE["fields"] if current else (), doc["fields"], strict=False):
                assert (new["key"], new["type"]) == (old["key"], old["type"]), text
                assert new.get("options", [])[:len(old.get("options", []))] == old.get("options", []), text
            assert not current or len(doc["fields"]) >= len(BASE["fields"])
    assert built > 100


@pytest.mark.parametrize("text", ["a of " * 790, "a by " * 790, "chart " * 660, "a with " * 570, "is " * 1300, " " * 3990 + "x",
                                  "(" * 3990, '"' * 3990, "add a to " * 440, "a, " * 1300])
def test_long_odd_requests_end_quickly(text):
    started = time.perf_counter()
    for current in (None, BASE):
        with pytest.raises(ValueError):
            builder.build(text, current)
    assert time.perf_counter() - started < 2


@pytest.mark.parametrize("name", templates.NAMES)
def test_every_example_can_be_revised(name):
    base = templates.example(name)
    doc = builder.build("Add budget (money) and a summary of budget", base)
    assert doc["fields"] == base["fields"] + [f("budget", "money")]
    assert doc["widgets"][:-1] == base["widgets"] and doc["widgets"][-1]["field"] == "budget"

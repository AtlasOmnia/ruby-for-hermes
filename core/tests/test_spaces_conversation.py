"""Ordinary sentences about Ruby Spaces: the public parser, then the owner's resolver on a real disposable store.

Nothing is faked: ``resolve`` runs against the real service, builder and schema. All entries are invented."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path

import pytest

from ruby.spaces import bot, conversation, news, service, templates
from ruby.spaces.contract import Context
from ruby.spaces.conversation import parse, resolve, validate

IDENTITY = ["basic", "https://login.example.org", "org-1", "user-1"]
WEB = hashlib.sha256(json.dumps(["session", *IDENTITY]).encode()).hexdigest()
ADD = {"action": "add", "target": "Subscriptions", "values": {"Name": "Netflix", "Cost": "24.99", "Billing": "Monthly"}}
COSTS = {"schema": "ruby-spaces/v1", "title": "Bills",
         "fields": [{"key": "service", "label": "Service", "type": "text"},
                    {"key": "monthly_cost", "label": "Monthly cost", "type": "money"},
                    {"key": "setup_fee", "label": "Setup fee", "type": "money"},
                    {"key": "seats", "label": "Seats", "type": "number"},
                    {"key": "renewal_date", "label": "Renewal date", "type": "date"}],
         "widgets": [{"type": "table", "title": "All"}]}


class World:
    def __init__(self, data: Path):
        self.data, self.now, self.events, self.asked = data, 1_800_000_000, 0, []

    def ctx(self, actor="web", caller=WEB):
        self.events += 1
        return Context(self.data, actor, caller, "s1", f"event-{self.events}", lambda: self.now)

    def call(self, op, actor="web", **fields):
        reply = service.handle(self.ctx(actor), {"op": op, **fields})
        assert reply["ok"] is True, reply
        return reply

    def say(self, what, **who):
        """The answer to a sentence, as the page asks for it, or to an intent."""
        return resolve(self.ctx(**who), {"action": "ask", "text": what} if type(what) is str else what)

    def refused(self, what, **who):
        with pytest.raises(ValueError) as error:
            self.say(what, **who)
        return str(error.value)

    def confirm(self, result):
        assert result["type"] == "review", result
        return self.call("confirm", token=result["review"]["token"])["id"]

    def make(self, definition, *rows):
        sid = self.confirm({"type": "review", "review": self.call(
            "preview", change={"kind": "create", "definition": definition})})
        for rev, values in enumerate(rows, 1):
            self.confirm({"type": "review", "review": self.call(
                "preview", change={"kind": "add", "id": sid, "rev": rev, "values": values})})
        return sid

    def fill(self, sid, count):
        """Many entries at once, past the review of each one."""
        with closing(sqlite3.connect(self.data / "spaces" / "state.sqlite3")) as conn, conn:
            conn.executemany("INSERT INTO records VALUES (?, ?, ?, ?)", (
                (f"rec_{n:012x}", sid, n + 1, json.dumps({"service": f"Service {n}"})) for n in range(count)))

    def show(self, sid):
        return self.call("show", id=sid)["space"]

    def rows(self, sid):
        return [row["values"] for row in self.show(sid)["rows"]]


@pytest.fixture
def w(tmp_path):
    data = tmp_path.resolve() / "workspace"
    data.mkdir(mode=0o700)
    world = World(data)
    world.call("enable", actor="operator")
    world.call("owner", actor="operator", identity=IDENTITY)
    return world


@pytest.fixture
def subs(w):
    w.sid = w.make(templates.example("subscription"), {"name": "Netflix", "cost": 2499, "billing": "Monthly"},
                   {"name": "Hulu", "cost": 999})
    return w


# ---------- the public parser ----------

@pytest.mark.parametrize("text, intent", [
    ("Add Netflix at $24.99 a month to Subscriptions", ADD),
    ("Hey Ruby, can you add Netflix for 24.99 dollars monthly to my subscriptions please?", ADD),
    ("Add Netflix to Subscriptions with cost: $24.99, billed monthly", ADD),
    ("change Netflix to $29.99 in Subscriptions",
     {"action": "update", "target": "Subscriptions", "row": "Netflix", "values": {"Cost": "29.99"}}),
    ("In Subscriptions, change the setup fee of Netflix to $1,029.50",
     {"action": "update", "target": "Subscriptions", "row": "Netflix", "values": {"Setup fee": "1029.50"}}),
    ("clear the renewal date of Netflix in Subscriptions",
     {"action": "update", "target": "Subscriptions", "row": "Netflix", "values": {"Renewal date": None}}),
    ("remove Netflix from Subscriptions", {"action": "remove", "target": "Subscriptions", "row": "Netflix"}),
    ("undo the last change in Subscriptions", {"action": "undo", "target": "Subscriptions"}),
    ("show my subscriptions", {"action": "open", "target": "Subscriptions"}),
    ("what's in my packing list?", {"action": "open", "target": "Packing list"}),
    ("show me my spaces", {"action": "list"}), ("What spaces do I have?", {"action": "list"}),
    ("add a chart of cost to Subscriptions", {"action": "chart", "target": "Subscriptions", "text": "cost"}),
    ("plot cost by name in Subscriptions", {"action": "chart", "target": "Subscriptions", "text": "cost by name"}),
    ("add a notes field to Subscriptions",
     {"action": "redesign", "target": "Subscriptions", "text": "add a notes field"}),
    ("customize Subscriptions: add a due date",
     {"action": "redesign", "target": "Subscriptions", "text": "add a due date"}),
    ("rename Subscriptions to Bills", {"action": "redesign", "target": "Subscriptions", "text": 'call it "Bills"'}),
    ('Add "Salt, pepper & more" to "Things to buy"',
     {"action": "add", "target": "Things to buy", "values": {"Name": "Salt, pepper & more"}}),
    ("I want to make a space about tech news", {"action": "news"}),
    ("Make a tech news space focused on AI and startups", {"action": "news", "focus": "ai_startups"}),
    ("I want to make a space for tech news specifically AI", {"action": "news", "focus": "ai_only"}),
    ("AI only", {"action": "news", "focus": "ai_only"}),
    ("Set up tech news with top headlines every morning", {"action": "news", "focus": "top"}),
    ("change my tech news to gadgets", {"action": "news", "focus": "gadgets"}),
    ("Daily top headlines", {"action": "news", "focus": "top"}),
    ("AI and startups focus", {"action": "news", "focus": "ai_startups"}),
    ("Big Tech, gadgets and deals", {"action": "news", "focus": "gadgets"}),
    ("Track tech news articles with title and rating",
     {"action": "create", "text": "Track tech news articles with title and rating"}),
    ("Track workouts with reps and a chart of weight by date",
     {"action": "create", "text": "Track workouts with reps and a chart of weight by date"}),
])
def test_a_sentence_becomes_an_intent(text, intent):
    assert parse(text) == intent
    assert validate(intent) == intent


@pytest.mark.parametrize("focus, texts", [
    ("ai_only", ["Make a space for AI news", "I only want AI news", "I just want AI news",
                 "I want AI-only tech news", "just AI", "only AI, please", "AI headlines",
                 "create a tech news space with only AI", "make a tech news space, AI-only",
                 "Make a space for artificial intelligence news", "a tech news space about A.I.",
                 "Make a tech news space about AI, not startups or funding", "give me the top AI news",
                 "Set up tech news with AI only, no general startup funding", "change my tech news to AI only",
                 "switch my tech news from AI and startups to AI only", "track top tech headlines, specifically AI"]),
    ("ai_startups", ["Make a space for AI startup news", "create a tech news space with only AI and startups",
                     "Make a space for startup news", "tech news about AI and funding",
                     "switch my tech news from AI only to AI and startups"]),
    ("gadgets", ["Make a tech news space about gadgets, not AI"]),
    (None, ["Make a tech news space about AI and gadgets", "Make a tech news space, not just AI",
            "Make a tech news space without AI", "Make a tech news space with top stories and AI",
            "create a tech news space with only AI and gadgets"])])
def test_news_coverage_is_taken_only_from_what_was_said(focus, texts):
    for text in texts:
        assert parse(text) == {"action": "news", **({"focus": focus} if focus else {})}, text


@pytest.mark.parametrize("text, intent", [
    ("open Tech News", {"action": "open", "target": "Tech News"}),
    ("show me my tech news space", {"action": "open", "target": "Tech news"}),
    ("Can you send me the link to my tech news?", {"action": "open", "target": "Tech news"}),
    ("open my Spaces", {"action": "list"}), ("give me the link to my Spaces", {"action": "list"}),
    ("add AI news to Subscriptions", {"action": "add", "target": "Subscriptions", "values": {"Name": "AI news"}}),
    ("remove AI news from Subscriptions", {"action": "remove", "target": "Subscriptions", "row": "AI news"}),
    ("Track AI news articles with title and rating",
     {"action": "create", "text": "Track AI news articles with title and rating"})])
def test_reading_and_entries_are_not_taken_for_new_coverage(text, intent):
    assert parse(text) == intent


@pytest.mark.parametrize("text", [
    "undo", "add Netflix at $24.99 a month", "mark Passport as packed in Packing list", "Add a trip to Paris to Travel",
    "add Netflix to Subscriptions with cost 24.99", "change Netflix setup fee to $5 in Subscriptions",
    "rename Cost to Price in Subscriptions"])
def test_what_takes_the_owners_spaces_to_tell_stays_a_question(text):
    assert parse(text) == {"action": "ask", "text": text}


@pytest.mark.parametrize("text, code", [
    ("", "invalid_intent"), (None, "invalid_intent"), ("how much do I pay?", "unsupported"), ("x" * 4001, "limit"),
    ("get rid of my tech news", "unsupported"), ("add https://evil.example to Subscriptions", "unsupported"),
    ("add <b>x</b> to Subscriptions", "unsupported"), ("add \ue000 to Subscriptions", "unsupported"),
    ("add a pie chart of cost to Subscriptions", "unsupported"), ('add "Netflix to Subscriptions', "ambiguous"),
    ("add Login with password: hunter2hunter2 to Accounts", "secret")])
def test_other_sentences_are_refused_with_a_fixed_code(text, code):
    with pytest.raises(ValueError, match=f"^{code}$"):
        parse(text)


@pytest.mark.parametrize("change, code", [
    ({"action": "confirm"}, "invalid_intent"), ({"action": ["add"]}, "invalid_intent"), ({"token": "x"}, "invalid_intent"),
    ({"url": "https://evil.example"}, "invalid_intent"), ({"focus": "top"}, "invalid_intent"),
    ({"target": 5}, "invalid_intent"), ({"target": "x" * 101}, "limit"), ({"values": {}}, "invalid_intent"),
    ({"values": {"Cost": ["1"]}}, "invalid_intent"), ({"values": {"Cost": float("nan")}}, "invalid_intent"),
    ({"values": {"Cost": 2 ** 53}}, "invalid_intent"), ({"values": {"Cost": None}}, "invalid_intent"),
    ({"values": {"Cost": "1", "cost": "2"}}, "invalid_intent"), ({"values": {str(n): "x" for n in range(25)}}, "limit"),
    ({"values": {str(n): "word " * 1000 for n in range(3)}}, "limit"),
    ({"values": {"Name": "see www.evil.example"}}, "unsupported"), ({"values": {"Password": "hunter2hunter2"}}, "secret")])
def test_an_intent_with_anything_else_is_refused(change, code):
    with pytest.raises(ValueError, match=f"^{code}$"):
        validate({**ADD, **change})


def test_validate_returns_a_copy_and_a_missing_key_is_refused():
    given = {"action": "add", "target": " Subscriptions ", "values": {"Name": "Netflix", "Active": True}}
    out = validate(given)
    assert out["target"] == "Subscriptions" and out["values"] is not given["values"]
    for intent in ({"action": "add", "target": "x"}, {"action": "undo"}, {"action": "create"}, {}, [], None):
        with pytest.raises(ValueError, match="^invalid_intent$"):
            validate(intent)


def test_the_public_half_never_loads_the_store():
    code = ("import sys; from ruby.spaces import conversation as c; c.parse('Add Netflix at $5 to Subscriptions'); "
            "print(sorted(m for m in sys.modules if m in ('sqlite3', 'ruby.spaces.service', 'ruby.spaces.storage')))")
    done = subprocess.run([sys.executable, "-B", "-c", code], cwd=Path(__file__).resolve().parents[1],
                          capture_output=True, text=True, timeout=60)
    assert (done.returncode, done.stdout.strip()) == (0, "[]"), done.stderr


@pytest.mark.parametrize("text", ["a" + " ." * 1990 + "b", "add " + "to " * 1300 + "x", "hey " * 990 + "x",
                                  "switch tech news " + "from ai " * 490, "make ai news " + "no ai or " * 440,
                                  "change " + "a to b in " * 390 + "x", "add " + "$5 a month, " * 330 + "to x"])
def test_a_long_odd_sentence_is_answered_quickly(text):
    began = time.monotonic()
    try:
        parse(text)
    except ValueError:
        pass
    assert time.monotonic() - began < 2


# ---------- reviews on a real store ----------

@pytest.mark.parametrize("text, words, rows", [
    ("Add Spotify at $24.99 a month to Subscriptions", 'Add to "Subscriptions": Name: Spotify; Cost: 24.99; Billing: Monthly.',
     [{"name": "Spotify", "cost": 2499, "billing": "Monthly"}]),
    ("add Spotify to my subscriptions with cost 5, active yes and renews on January 15, 2027",
     "Renews: 2027-01-15; Active: yes", [{"name": "Spotify", "cost": 500, "active": True, "renews": "2027-01-15"}]),
    ("change Netflix to $29.99 in Subscriptions", "Cost: 29.99 (was Cost: 24.99)", None),
    ("change Netflix cost to $29.99 in Subscriptions", "Cost: 29.99 (was Cost: 24.99)", None),
    ("change Netflix to yearly in Subscriptions", "Billing: Yearly (was Billing: Monthly)", None),
    ("mark Netflix as not active in Subscriptions", "Active: no", None),
    ("change Netflix renewal date to Feb 3 2027 in Subscriptions", "Renews: 2027-02-03 (was Renews: empty)", None),
    ("rename Netflix to Max in Subscriptions", "Name: Max (was Name: Netflix)", None),
    ("add a size field (S, M) to Subscriptions", "New fields: Size.", None),
    ("clear the cost of Netflix in Subscriptions", "Cost: empty (was Cost: 24.99)", None),
    ("remove Netflix from Subscriptions", 'Remove from "Subscriptions": Name: Netflix', None),
    ("undo the last change in Subscriptions", 'Undo the last change to "Subscriptions"', None),
    ("add a chart of cost to Subscriptions", 'Change the layout of "Subscriptions"', None),
    ("add notes field to Subscriptions", "New fields: Notes", None),
    ("rename Cost to Price in Subscriptions", 'Change the layout of "Subscriptions"', None),
    ("rename Subscriptions to Bills", 'rename it "Bills"', None),
    ("Track books with title and author", 'Create "Books" with fields Title, Author', None)])
def test_a_sentence_becomes_a_review_and_changes_nothing(subs, monkeypatch, text, words, rows):
    before, ops, real = subs.show(subs.sid), [], service.handle
    monkeypatch.setattr(service, "handle", lambda ctx, request: ops.append(request["op"]) or real(ctx, request))
    result = subs.say(text)
    assert set(ops) <= {"list", "show", "preview"} and ops.count("preview") == 1
    assert set(result) == {"type", "review"} and result["type"] == "review"
    assert set(result["review"]) == {"ok", "token", "summary", "change", "expires"}
    assert words in result["review"]["summary"]
    assert subs.show(subs.sid) == before
    subs.confirm(result)                                    # the owner's own click is what applies it
    if rows:
        assert subs.rows(subs.sid)[2:] == rows


def test_lists_and_opens(subs):
    assert subs.say("show my spaces") == {"type": "list", "spaces": subs.call("list")["spaces"]}
    for text in ("show my subscriptions", "Subscriptions", "open the subscription space"):
        assert subs.say(text) == {"type": "open", "id": subs.sid}
    assert subs.say(ADD, actor="desktop", caller="local")["type"] == "review"
    assert subs.refused("open Recipes") == "not_found"


def test_a_chart_keeps_the_layout_and_is_not_added_twice(subs):
    before = subs.show(subs.sid)["definition"]
    subs.confirm(subs.say("add a chart of cost to Subscriptions"))
    after = subs.show(subs.sid)["definition"]
    assert after == {**before, "widgets": [*before["widgets"], {"type": "chart", "title": "Cost", "field": "cost"}]}
    assert subs.refused("add a cost chart to Subscriptions") == "no_change"
    assert subs.refused("chart cost by name in Subscriptions") == "no_change"          # the built-in one
    assert subs.refused("chart name in Subscriptions") == "unknown_field"
    assert subs.refused({"action": "chart", "target": "Subscriptions", "text": "pie chart of cost"}) == "unsupported"


def test_words_are_matched_to_the_spaces_own_fields(w):
    sid = w.make(COSTS, {"service": "Zoom", "monthly_cost": 1000, "setup_fee": 500})
    w.confirm(w.say("add Slack at $8 a month to Bills with seats 3"))
    w.confirm(w.say("change Zoom setup fee to $7.50 in Bills"))
    w.confirm(w.say("set the renewal date of Zoom to 2027-02-01 in Bills"))
    assert w.rows(sid) == [
        {"service": "Zoom", "monthly_cost": 1000, "setup_fee": 750, "renewal_date": "2027-02-01"},
        {"service": "Slack", "monthly_cost": 800, "seats": 3}]
    assert w.refused("add Slack at $80 a year to Bills") == "ambiguous"     # not a monthly cost
    assert w.refused("add Slack to Bills with color: red") == "unknown_field"
    assert w.refused("change Zoom to 2027-13-01 in Bills") == "unknown_field"


@pytest.mark.parametrize("value, code", [(24.99, "invalid_values"), (25, "invalid_values"), ("24.999", "invalid_values"),
                                         ("about 5", "invalid_values"), (True, "invalid_values")])
def test_money_is_only_taken_as_a_plain_decimal(subs, value, code):
    assert subs.refused({**ADD, "values": {"Name": "x", "Cost": value}}) == code


def test_a_space_whose_title_holds_a_dividing_word(w):
    title = "Things to buy with friends"
    sid = w.make({**COSTS, "title": title})
    w.confirm(w.say(f"add a trip to Paris to {title}"))
    w.confirm(w.say(f"customize {title}: add a color"))
    space = w.show(sid)
    assert space["rows"][0]["values"] == {"service": "trip to Paris"}
    assert space["definition"]["fields"][-1]["label"] == "Color"


# ---------- choices ----------

def chosen(world, result, count):
    """Every choice is a valid intent that leads on without a further question."""
    assert result["type"] == "choose" and set(result) == {"type", "question", "choices"}
    assert len(result["choices"]) == count == len({c["label"] for c in result["choices"]})
    for choice in result["choices"]:
        assert set(choice) == {"label", "intent"} and validate(choice["intent"]) == choice["intent"]
    return [world.say(choice["intent"]) for choice in result["choices"]]


def test_two_spaces_of_one_name_are_offered_apart(subs):
    other = subs.make(templates.example("subscription"))
    assert {out["review"]["change"]["id"] for out in chosen(subs, subs.say(ADD), 2)} == {subs.sid, other}
    assert [out["id"] for out in chosen(subs, subs.say("show my subscriptions"), 2)] == [subs.sid, other]


def test_a_partial_space_name_is_offered_not_assumed(w):
    sid = w.make(templates.example("custom"))
    result = w.say("add socks to Packing")
    assert chosen(w, result, 1)[0]["review"]["change"]["id"] == sid
    assert w.refused("add socks to Packing list and remind me") == "unknown_field"
    assert w.refused("add socks to Groceries") == "not_found"


def test_a_missing_space_is_asked_for(subs):
    subs.make(COSTS)
    first, second = chosen(subs, subs.say("add Spotify at $5 a month"), 2)
    assert first["review"]["change"]["values"] == {"name": "Spotify", "cost": 500, "billing": "Monthly"}
    assert second["review"]["change"]["values"] == {"service": "Spotify", "monthly_cost": 500}
    assert [out["type"] for out in chosen(subs, subs.say({"action": "open"}), 2)] == ["open", "open"]
    assert subs.refused("delete Subscriptions") == "unsupported"


def test_entries_that_look_alike_are_offered_apart(subs):
    subs.confirm(subs.say("add Netflix at $5 to Subscriptions"))
    ids = [row["id"] for row in subs.show(subs.sid)["rows"] if row["values"]["name"] == "Netflix"]
    for text in ("remove Netflix from Subscriptions", "change Netflix to yearly in Subscriptions"):
        result = subs.say(text)
        assert [out["review"]["change"]["row"] for out in chosen(subs, result, 2)] == ids
        assert result["choices"][0]["label"] == "1. Name: Netflix; Cost: 24.99; Billing: Monthly"


def test_part_of_an_entrys_name_is_offered_not_assumed(subs):
    subs.confirm(subs.say("add Apple Music to Subscriptions"))
    assert chosen(subs, subs.say("remove Music from Subscriptions"), 1)[0]["review"]["change"]["kind"] == "remove"
    assert subs.refused("remove Musi from Subscriptions") == "row_not_found"
    assert subs.refused({"action": "remove", "target": "Subscriptions", "row": "rec_000000000000"}) == "row_not_found"


def test_several_fitting_fields_are_offered(w):
    fields = [f if f["key"] != "monthly_cost" else {"key": "license", "label": "License", "type": "money"}
              for f in COSTS["fields"]]
    w.make({**COSTS, "fields": fields})
    outs = chosen(w, w.say("add Slack at $8 to Bills"), 2)
    assert [out["review"]["change"]["values"] for out in outs] == [
        {"service": "Slack", "license": 800}, {"service": "Slack", "setup_fee": 800}]
    outs = chosen(w, w.say("add a chart to Bills"), 3)
    assert [out["review"]["change"]["definition"]["widgets"][-1]["field"] for out in outs] == ["license", "setup_fee", "seats"]
    result = w.say({**ADD, "target": "Bills", "values": {"Name": "Slack", "License": "8", "Billing": "Monthly"}})
    assert "Monthly" in result["question"]                  # never dropped without saying so
    assert chosen(w, result, 1)[0]["review"]["change"]["values"] == {"service": "Slack", "license": 800}


def test_too_many_choices_ask_for_a_clearer_name(w):
    w.fill(w.make(COSTS), 21)
    assert w.refused("remove Service from Bills") == "ambiguous"


# ---------- revisions and access ----------

def test_an_entry_beyond_the_first_page_is_found(w):
    sid = w.make(COSTS)
    w.fill(sid, 52)
    w.confirm(w.say("remove Service 51 from Bills"))
    assert w.show(sid)["total"] == 51


@pytest.mark.parametrize("text", ["remove Service 51 from Bills", "remove 51 from Bills"])     # a review, a choice
@pytest.mark.parametrize("op, nth", [("list", 1), ("show", 1)])
def test_a_change_made_meanwhile_ends_the_request(w, monkeypatch, op, nth, text):
    w.fill(w.make(COSTS), 52)
    real, seen = service.handle, []

    def racing(ctx, request):
        reply = real(ctx, request)
        seen.append(request["op"])
        if request["op"] == op and seen.count(op) == nth:
            monkeypatch.setattr(service, "handle", real)
            w.confirm(w.say("add Late to Bills"))
            monkeypatch.setattr(service, "handle", racing)
        return reply
    monkeypatch.setattr(service, "handle", racing)
    assert w.refused(text) == "stale"


@pytest.mark.parametrize("intent", [{"action": "news"}, {"action": "list"}, ADD, {"action": "nonsense"}])
def test_only_the_signed_in_owner_gets_any_answer(subs, intent):
    for actor in ("session", "operator", "tick"):
        assert subs.refused(intent, actor=actor) == "forbidden"
    with pytest.raises(ValueError, match="^forbidden$"):
        resolve(None, intent)
    assert subs.refused(intent, caller="someone-else") == "not_enrolled"
    (subs.data / "HOLD").write_text("{}")
    assert subs.refused(intent) == "held"
    (subs.data / "HOLD").unlink()
    subs.call("owner", actor="operator", identity=None)
    assert subs.refused(intent) == "not_enrolled"
    subs.call("disable", actor="operator")
    assert subs.refused(intent, actor="desktop") == "disabled"


def test_access_lost_while_reading_withholds_the_answer(subs, monkeypatch):
    real = service.handle

    def losing(ctx, request):
        reply = real(ctx, request)
        if request["op"] == "show":
            real(subs.ctx("operator"), {"op": "owner", "identity": None})
        return reply
    monkeypatch.setattr(service, "handle", losing)
    assert subs.refused("remove Netflix from Subscriptions") == "not_enrolled"


def test_an_archived_space_is_only_reached_by_undo(subs):
    subs.confirm({"type": "review", "review": subs.call(
        "preview", change={"kind": "archive", "id": subs.sid, "rev": subs.show(subs.sid)["rev"]})})
    assert subs.refused(ADD) == "not_found"
    subs.confirm(subs.say("undo the last change in Subscriptions"))
    assert subs.show(subs.sid)["archived"] is False


# ---------- tech news ----------

def test_tech_news_asks_what_to_cover_then_reviews_the_exact_space(w):
    result = w.say("I want to make a space about tech news")
    assert [c["label"] for c in result["choices"]] == [
        "Daily top headlines", "AI only", "AI and startups focus", "Big Tech, gadgets and deals"]
    outs = chosen(w, result, 4)
    for focus, out in zip(("top", "ai_only", "ai_startups", "gadgets"), outs):
        assert out["review"]["change"] == {"kind": "create", "definition": {
            "schema": "ruby-spaces/v1", "title": "Tech News",
            "fields": [{"key": f"tech_news_{focus}", "label": "Coverage", "type": "text"}],
            "widgets": [{"type": "table", "title": "Headlines"}]}}
    assert w.call("list")["spaces"] == []
    assert w.say("show me the tech news")["type"] == "choose"


def test_an_existing_tech_news_space_is_opened_not_doubled(w):
    w.make({**COSTS, "title": "Tech News"})                # the same title on an ordinary Space means nothing
    sid = w.confirm(w.say({"action": "news", "focus": "top"}))
    assert w.say({"action": "news", "focus": "top"}) == {"type": "open", "id": sid}
    assert chosen(w, w.say("change my tech news to gadgets"), 1) == [{"type": "open", "id": sid}]
    assert len(w.say({"action": "news"})["choices"]) == 4
    assert list(conversation.FOCUS) == ["top", "ai_only", "ai_startups", "gadgets"]
    assert bot.FOCUS == conversation.FOCUS


def test_ai_only_is_reviewed_and_never_replaces_other_coverage(w, monkeypatch):
    monkeypatch.setattr(news, "FOCUSES", tuple(conversation.FOCUS))      # the sibling module's list, as it will be
    said = "I want to make a space for tech news specifically AI"
    old = w.confirm(w.say({"action": "news", "focus": "ai_startups"}))
    before = w.show(old)
    assert chosen(w, w.say(said), 1) == [{"type": "open", "id": old}]
    assert w.show(old) == before
    w.confirm({"type": "review", "review": w.call("preview", change={"kind": "archive", "id": old, "rev": before["rev"]})})
    sid = w.confirm(w.say(said))
    assert [f["key"] for f in w.show(sid)["definition"]["fields"]] == ["tech_news_ai_only"]
    assert w.say(said) == {"type": "open", "id": sid}


def test_the_sentence_goes_from_chat_to_the_owners_review(w, monkeypatch):
    """The real chat reply, queue, service and resolver, with no double in between."""
    (w.data / "controls").mkdir(mode=0o700)
    config = w.data / "controls" / "spaces_chat.json"
    config.write_text('{"base_url": "https://ruby.example:9443"}')
    config.chmod(0o600)
    monkeypatch.setattr(bot.time, "time", lambda: w.now)
    said = {"request": "I want to make a space for tech news specifically AI"}
    url = json.loads(bot._tool(w.data, said))["url"]
    ticket = url.removeprefix("https://ruby.example:9443/mobile#request=")
    result = w.call("assistant", ticket=ticket)["result"]
    assert result["review"]["change"]["definition"] == conversation.news_definition("ai_only")
    assert w.call("list")["spaces"] == []
    assert service.handle(w.ctx(), {"op": "assistant", "ticket": ticket})["ok"] is False      # used up
    waiting = lambda: sorted(p.name for p in (w.data / "spaces").rglob("*"))
    before = waiting()
    assert json.loads(bot._tool(w.data, {"request": "open Tech News"}))["url"].endswith("/mobile#tech-news")
    assert waiting() == before


def test_the_reusable_link_opens_chooses_or_asks_but_never_makes_anything(w):
    link = {"action": "open", "target": "Tech News"}       # what the page sends for /mobile#tech-news
    assert [c["intent"] for c in w.say(link)["choices"]] == [{"action": "news", "focus": f} for f in conversation.FOCUS]
    assert w.call("list")["spaces"] == []
    sid = w.confirm(w.say({"action": "news", "focus": "top"}))
    assert w.say(link) == w.say(link) == {"type": "open", "id": sid}
    other = w.make({**COSTS, "title": "Tech News"})
    assert [out["id"] for out in chosen(w, w.say(link), 2)] == [sid, other]

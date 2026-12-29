"""Goal help in Ruby Controls ("About your goals": one fact about a goal, offers of legwork) through the real host
routes and Ruby's real v5 entry: GET ``/goal-notes``, POST ``/goal-notes/review``, POST ``/goal-offers/decline``,
POST ``/goal-offers/preview`` + ``/goal-offers/accept`` (the yes: preview, nonce, commit), GET ``/goal-offers/brief``
and GET ``/goal-offers/result``. Off by default; no model is called; a yes writes one file and starts nothing.

The offers are Ruby's real ``ruby/goal_offers.py`` (one scripted reply stands in for the night's model call). One
test runs Ruby's real ``ruby/goal_fact.py`` end to end, from a recorded working for an invented goal to the row it
writes and the page route. The other tests need facts of their own choosing (text that looks like HTML, two at once),
so for them the stand-in ``tests/goal_fact_double.py``, which has the fact module's two functions, is installed as the
synthetic Ruby's ``scripts/ruby/goal_fact.py`` and the real file is put back. Every goal, loan list, answer and result is
invented.
"""
from __future__ import annotations

import contextlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from conftest import RUBY_HOME
from test_backend_v5_ideas import BASE, BRIDGE, SCRIPTS, WS, _plugin, _state, swap  # noqa: F401

FACT_MODULE = SCRIPTS / "ruby" / "goal_fact.py"
OFFERS_MODULE = SCRIPTS / "ruby" / "goal_offers.py"
DOUBLE = Path(__file__).with_name("goal_fact_double.py")
SWITCH = WS / "controls" / "goal_help.json"
FACTS = WS / "goal_fact_double.json"
STORE = ("ruby.db", "ruby.db-wal", "ruby.db-shm")
KEPT = (*STORE, "goals", "handoffs")
NEED = "the name of the county"
ANSWER = {NEED: "Harrow Vale"}
TITLE = "Find three more cellos for the youth orchestra"
REPLY = {"kind": "assistant_brief", "returns": "table",
         "task": "Go through the county music service's loan list and list the cellos that are free to borrow",
         "columns": ["Instrument", "Holder", "Contact"], "needs": [NEED]}
FACT = {"id": 3, "goal": "save-450", "title": "Save 450 for the school kiln", "day": "2026-12-12",
        "text": "From your own numbers: weeks of saving = 15 (450 / 30)."}
HTML = {"id": 4, "goal": "shed", "title": "Tidy the shed", "day": "2026-12-11", "text": "The <b>12</b> boxes & 3 shelves leave 9."}

pytestmark = pytest.mark.skipif(not BRIDGE.exists() or "goal_offers_accept" not in BRIDGE.read_text(encoding="utf-8") or not OFFERS_MODULE.exists(),
                                reason="the candidate Ruby has no goal help in its v5 entry")


def turn(**on):
    SWITCH.write_text(json.dumps({"schema": "ruby-goal-help/v1", **{k: "on" if on.get(k) else "off" for k in ("check", "fact", "offers")}}))


@contextlib.contextmanager
def fresh_workspace(tmp_path):
    """The synthetic Ruby's workspace with a store of its own for one test, the Goals switch on and every goal-help
    switch off; Ruby's own package importable here. Everything is put back afterwards."""
    aside = tmp_path / "aside"
    aside.mkdir()
    keep = [n for n in KEPT if (WS / n).exists() or (WS / n).is_symlink()]
    for n in keep:
        shutil.move(str(WS / n), str(aside / n))
    ctl = WS / "controls"
    had_ctl = ctl.exists()
    ctl.mkdir(exist_ok=True)
    goals_switch = ctl / "goals.json"
    old_goals = goals_switch.read_bytes() if goals_switch.exists() else None
    goals_switch.write_text('{"schema": "ruby-goals/v1", "mode": "on"}')
    sys.path.insert(0, str(SCRIPTS))
    try:
        yield
    finally:
        sys.path.remove(str(SCRIPTS))
        for n in (*KEPT, FACTS.name):
            p = WS / n
            if p.is_dir() and not p.is_symlink():
                shutil.rmtree(p)
            elif p.exists() or p.is_symlink():
                p.unlink()
        SWITCH.unlink(missing_ok=True)
        if old_goals is None:
            goals_switch.unlink()
        else:
            goals_switch.write_bytes(old_goals)
        if not had_ctl:
            shutil.rmtree(ctl)
        for n in keep:
            shutil.move(str(aside / n), str(WS / n))


@pytest.fixture
def ruby(tmp_path, swap):  # noqa: F811
    """One invented goal with tonight's offer for it, and two invented facts behind the fact stand-in."""
    swap(FACT_MODULE, DOUBLE.read_text(encoding="utf-8"))
    with fresh_workspace(tmp_path):
        yield _offer()


def _offer() -> str:
    from ruby import goal_offers, goals, store
    from ruby.router import RouterResult

    class Night:
        def complete(self, messages, schema, **kw):
            return RouterResult("ok", data=REPLY)

    FACTS.write_text(json.dumps({"facts": [FACT, HTML], "answers": {}}))
    now = datetime.now(timezone.utc)
    conn = store.open_store(WS)
    try:
        ctx = goals.Ctx(conn=conn, data=WS, now=now, actor="controls", writable=True, tz=ZoneInfo("UTC"))
        g = goals.create(ctx, title=TITLE, category="other")["goal"]
        goals.progress(ctx, [g["id"]], text="The county music service keeps a list of instruments for loan online", provenance="told")
    finally:
        conn.close()
    turn(offers=True)
    out = goal_offers.run_night(WS, Night(), now)
    assert out["outcome"] == "offered", out
    turn()
    return out["offer_id"]


def notes(client, auth):
    r = client.get(f"{BASE}/goal-notes", headers=auth)
    assert r.status_code == 200, r.text
    return r.json()


def post(client, auth, path, **body):
    return client.post(f"{BASE}{path}", headers=auth, json={"target_profile": "ruby", **body})


def read(client, auth, what, oid):
    return client.get(f"{BASE}/goal-offers/{what}", headers=auth, params={"id": oid})


def preview(client, auth, oid, needs=ANSWER):
    r = post(client, auth, "/goal-offers/preview", id=oid, needs=needs)
    assert r.status_code == 200, r.text
    return r.json()


def say_yes(client, auth, oid, needs=ANSWER):
    pv = preview(client, auth, oid, needs)
    return post(client, auth, "/goal-offers/accept", id=oid, needs=needs, digest=pv["digest"], intent=pv["intent"])


def every_route(client, auth, oid):
    """One well-formed request to each route but the list itself (a fresh preview for the yes where Ruby allows one)."""
    return {"review": post(client, auth, "/goal-notes/review", id=3, useful=True),
            "decline": post(client, auth, "/goal-offers/decline", id=oid),
            "preview": post(client, auth, "/goal-offers/preview", id=oid, needs=ANSWER),
            "accept": post(client, auth, "/goal-offers/accept", id=oid, needs=ANSWER, digest="0" * 64, intent="n" * 32),
            "brief": read(client, auth, "brief", oid), "result": read(client, auth, "result", oid)}


def offer_state(oid):
    import sqlite3
    conn = sqlite3.connect(str(WS / "ruby.db"))
    try:
        return conn.execute("SELECT state FROM goal_offers WHERE id = ?", (oid,)).fetchone()[0]
    finally:
        conn.close()


# ---------------------------------------------------------------- off by default

def test_switched_off_the_list_is_empty_and_no_route_answers(host, ruby):
    client, auth = host
    oid = ruby
    for switch in (None, "garbage", json.dumps({"schema": "ruby-goal-help/v1", "check": "on", "fact": "off", "offers": "off"})):
        SWITCH.unlink(missing_ok=True)
        if switch is not None:
            SWITCH.write_text(switch)
        assert notes(client, auth) == {"ok": True, "on": {"fact": False, "offers": False}, "facts": [], "offers": []}
        got = every_route(client, auth, oid)
        assert {k: (r.status_code, r.json()) for k, r in got.items() if k != "accept"} == {
            k: (409, {"ok": False, "code": "goal_help_off"}) for k in got if k != "accept"}
        assert got["accept"].status_code == 409 and got["accept"].json()["code"] == "intent_invalid"   # there is no nonce to have
    assert offer_state(oid) == "offered" and not (WS / "handoffs").exists()
    assert json.loads(FACTS.read_text(encoding="utf-8"))["answers"] == {}


def test_the_existing_reads_do_not_change_with_the_switches(host, ruby):
    client, auth = host

    def reads():
        v5 = _state(client, auth)["v5"]
        prep = client.get(f"{BASE}/prep/state", headers=auth)
        return v5["describe"], {k: v for k, v in v5["status"].items() if k not in ("now", "activity")}, prep.status_code, prep.json()
    before = reads()
    turn(fact=True, offers=True)
    assert notes(client, auth)["on"] == {"fact": True, "offers": True}
    assert reads() == before
    assert "goal_notes" not in json.dumps(before) and "goal_offers" not in json.dumps(before)


def test_each_switch_opens_only_its_own_half(host, ruby):
    client, auth = host
    oid = ruby
    turn(fact=True)
    got = notes(client, auth)
    assert got["on"] == {"fact": True, "offers": False} and [f["id"] for f in got["facts"]] == [3, 4] and got["offers"] == []
    assert post(client, auth, "/goal-offers/decline", id=oid).json() == {"ok": False, "code": "goal_help_off"}
    assert read(client, auth, "brief", oid).json() == {"ok": False, "code": "goal_help_off"}
    turn(offers=True)
    got = notes(client, auth)
    assert got["on"] == {"fact": False, "offers": True} and got["facts"] == [] and [o["id"] for o in got["offers"]] == [oid]
    assert post(client, auth, "/goal-notes/review", id=3, useful=True).json() == {"ok": False, "code": "goal_help_off"}
    assert json.loads(FACTS.read_text(encoding="utf-8"))["answers"] == {}


# ---------------------------------------------------------------- facts

def test_a_fact_is_read_as_plain_text_and_answered_once(host, ruby):
    client, auth = host
    turn(fact=True)
    got = notes(client, auth)
    assert got["facts"] == [{"id": 3, "title": FACT["title"], "day": FACT["day"], "text": FACT["text"]},
                            {"id": 4, "title": HTML["title"], "day": HTML["day"], "text": "The <b>12</b> boxes & 3 shelves leave 9."}]
    intents = len(_plugin()._intents)
    r = post(client, auth, "/goal-notes/review", id=3, useful=False)
    assert r.status_code == 200 and r.json() == {"ok": True, "kind": "goal_notes", "saved": True, "id": 3, "useful": False}
    assert [f["id"] for f in notes(client, auth)["facts"]] == [4]
    assert json.loads(FACTS.read_text(encoding="utf-8"))["answers"] == {"3": "not_useful"}
    assert len(_plugin()._intents) == intents                                  # an answer mints no approval
    for body, status, code in (({"id": 4}, 400, "invalid:field"), ({"id": 4, "useful": "yes"}, 400, "invalid:field"),
                               ({"id": "4", "useful": True}, 400, "invalid:field"), ({"id": 4, "useful": True, "send": True}, 400, "invalid:field"),
                               ({"id": 99, "useful": True}, 404, "not_found")):
        r = post(client, auth, "/goal-notes/review", **body)
        assert (r.status_code, r.json()["code"]) == (status, code), body
    assert json.loads(FACTS.read_text(encoding="utf-8"))["answers"] == {"3": "not_useful"}
    assert client.get(f"{BASE}/goal-notes/review", headers=auth).status_code in (404, 405)


def test_a_real_fact_row_reaches_the_page_route_unchanged_and_the_answer_marks_it(host, tmp_path, monkeypatch):
    """No stand-in here: Ruby's real ``ruby/goal_fact.py`` checks a recorded working for an invented goal, writes the
    line and the ``goal_facts`` row; the row comes through Ruby's entry and GET ``/goal-notes`` to the character."""
    client, auth = host
    fixture = Path(os.environ["RC_RUBY_CORE"]) / "tests" / "fixtures" / "goal_fact" / "working.json"
    if not fixture.exists() or "def write(" not in FACT_MODULE.read_text(encoding="utf-8"):
        pytest.skip("the candidate Ruby has no recorded workings for its fact module")
    case = max((w for w in json.loads(fixture.read_text(encoding="utf-8")) if len(w["record"]["1"]) <= 120),
               key=lambda w: len(w["text"]))                     # the longest recorded line: three steps, two with dates
    record = {int(n): text for n, text in case["record"].items()}
    today = date.fromisoformat(case["today"])
    zone = ZoneInfo("America/New_York")
    with fresh_workspace(tmp_path):
        from ruby import goal_fact, goals, store
        from ruby.router import RouterResult

        class Night:
            cfg = {"max_tokens": 8192}

            def complete(self, messages, schema, schema_name="ruby", deadline_s=0.0, **kw):
                return RouterResult("ok", tokens_out=200, data={"steps": case["steps"]} if schema_name == "ruby_goal_working" else {
                    "items": [dict(noticed="The figures can be worked out.", lines=[1, 3, 4], can_do="work it out",
                                   protects="the goal", kind="problem")]})

        conn = store.open_store(WS)
        try:
            typed = datetime(today.year, today.month, today.day, 10, 0, tzinfo=zone) - timedelta(days=2)
            ctx = goals.Ctx(conn=conn, data=WS, now=typed, actor="controls", writable=True, tz=zone)
            g = goals.create(ctx, title=record[1], category="other", target=record[2][3:])["goal"]
            for n in sorted(record)[2:]:
                goals.progress(ctx, [g["id"]], text=record[n], provenance="told")
        finally:
            conn.close()
        turn(fact=True)
        out = goal_fact.run_night(WS, now=datetime(today.year, today.month, today.day, 0, 30, tzinfo=zone),
                                  night=(today - timedelta(days=1)).isoformat(), router=Night())
        assert (out["outcome"], out.get("facts")) == ("done", 1), out

        def row():
            db = sqlite3.connect(str(WS / "ruby.db"))
            try:
                return db.execute("SELECT id, sentence, answer FROM goal_facts").fetchall()
            finally:
                db.close()
        ((fact_id, sentence, answer),) = row()
        assert sentence == case["text"] and len(sentence) == 229 and answer is None
        # Ruby's entry reads the clock the harness names: the morning the fact is for
        morning = datetime(today.year, today.month, today.day, 9, 0, tzinfo=zone)
        monkeypatch.setenv("RUBY_NOW", morning.isoformat())
        got = notes(client, auth)
        assert got == {"ok": True, "on": {"fact": True, "offers": False}, "offers": [],
                       "facts": [{"id": fact_id, "title": record[1], "day": case["today"], "text": case["text"]}]}
        assert type(got["facts"][0]["id"]) is int
        monkeypatch.setenv("RUBY_NOW", (morning + timedelta(days=14)).isoformat())
        assert notes(client, auth)["facts"] == []                   # fourteen days on it is no longer shown
        monkeypatch.setenv("RUBY_NOW", morning.isoformat())
        r = post(client, auth, "/goal-notes/review", id=fact_id, useful=True)
        assert r.status_code == 200 and r.json() == {"ok": True, "kind": "goal_notes", "saved": True, "id": fact_id, "useful": True}
        assert row() == [(fact_id, case["text"], "useful")]
        assert notes(client, auth)["facts"] == []


# ---------------------------------------------------------------- offers

def test_an_offer_is_listed_and_a_yes_needs_the_previews_nonce(host, ruby):
    client, auth = host
    oid = ruby
    turn(offers=True)
    (o,) = notes(client, auth)["offers"]
    assert o["id"] == oid and o["state"] == "offered" and o["needs"] == [NEED] and o["goal"] == TITLE
    assert o["text"].startswith("I could ask your main assistant to ") and o["text"].endswith("Nothing starts unless you say yes.")
    assert str(RUBY_HOME) not in json.dumps(o)
    pv = preview(client, auth, oid)
    assert pv["kind"] == "goal_offer" and pv["normalized"] == {"id": oid, "needs": ANSWER} and pv["target_profile"] == "ruby"
    assert any("Nothing is started" in line for line in pv["effects"])
    yes = {"id": oid, "needs": ANSWER, "digest": pv["digest"]}
    refused = (
        (yes, "intent_invalid"),                                                             # no nonce at all
        ({**yes, "intent": "n" * 32}, "intent_invalid"),                                     # a made-up nonce
        ({**yes, "intent": pv["intent"], "digest": "0" * 64}, "intent_invalid"),             # another digest: the nonce is spent
        ({**yes, "intent": pv["intent"]}, "intent_invalid"),                                 # ... so the right one is too late
    )
    for body, code in refused:
        r = post(client, auth, "/goal-offers/accept", **body)
        assert (r.status_code, r.json()["code"]) == (409, code), (body, r.text)
        assert offer_state(oid) == "offered" and not (WS / "handoffs").exists()
    # a nonce minted for a goal change cannot say yes to an offer
    goal_pv = post(client, auth, "/goals/preview", op={"op": "create", "title": "Read 12 books", "category": "interests"}).json()
    r = post(client, auth, "/goal-offers/accept", **yes, intent=goal_pv["intent"])
    assert r.json()["code"] == "intent_invalid" and offer_state(oid) == "offered"
    # a nonce for these answers does not carry other answers: Ruby's digest check refuses, and the nonce is spent
    pv = preview(client, auth, oid)
    r = post(client, auth, "/goal-offers/accept", id=oid, needs={NEED: "Another county"}, digest=pv["digest"], intent=pv["intent"])
    assert (r.status_code, r.json()["code"]) == (409, "digest_mismatch")
    assert offer_state(oid) == "offered" and not (WS / "handoffs").exists()
    # an expired nonce
    pv = preview(client, auth, oid)
    _plugin()._intents[pv["intent"]]["expires"] = 0.0
    r = post(client, auth, "/goal-offers/accept", **yes, intent=pv["intent"])
    assert r.json()["code"] == "intent_expired" and not (WS / "handoffs").exists()
    # the yes
    r = say_yes(client, auth, oid)
    assert r.status_code == 200, r.text
    done = r.json()
    assert done["saved"] is True and done["state"] == "brief_ready" and done["id"] == oid
    assert f"Goal: {TITLE}" in done["brief"] and f"{NEED}: Harrow Vale" in done["brief"] and "Then stop." in done["brief"]
    assert (WS / "handoffs" / oid / "brief.md").read_text(encoding="utf-8") == done["brief"]
    assert sorted(p.name for p in (WS / "handoffs" / oid).iterdir()) == ["brief.md"]
    assert notes(client, auth)["offers"][0]["state"] == "brief_ready"


def test_a_yes_without_a_nonce_field_is_refused_before_ruby_is_asked(host, ruby, monkeypatch):
    client, auth = host
    oid = ruby
    turn(offers=True)
    pv = preview(client, auth, oid)
    plugin = _plugin()
    asked = []
    real = plugin._v5
    monkeypatch.setattr(plugin, "_v5", lambda home, cmd, payload=None: asked.append(cmd) or real(home, cmd, payload))
    for body in ({"id": oid, "needs": ANSWER, "digest": pv["digest"]},
                 {"id": oid, "needs": ANSWER, "digest": pv["digest"], "intent": None},
                 {"id": oid, "needs": ANSWER, "digest": pv["digest"], "intent": "n" * 32}):
        r = post(client, auth, "/goal-offers/accept", **body)
        assert r.status_code == 409 and r.json()["code"] == "intent_invalid", r.text
    assert "goal_offers_accept" not in asked and offer_state(oid) == "offered" and not (WS / "handoffs").exists()


@pytest.mark.parametrize("needs,status,code", [
    ({}, 409, "needs_mismatch"), ({NEED: "  "}, 409, "needs_missing"), ({NEED: 7}, 400, "invalid:field"),
    ({NEED: "x" * 201}, 400, "invalid:field"), ([NEED], 400, "invalid:field"),
])
def test_a_preview_that_does_not_fit_the_offer_mints_nothing(host, ruby, needs, status, code):
    client, auth = host
    turn(offers=True)
    before = len(_plugin()._intents)
    r = post(client, auth, "/goal-offers/preview", id=ruby, needs=needs)
    assert (r.status_code, r.json()["code"]) == (status, code)
    assert len(_plugin()._intents) == before and not (WS / "handoffs").exists()


def test_no_brief_before_the_yes_and_the_same_brief_after_it(host, ruby):
    client, auth = host
    oid = ruby
    turn(offers=True)
    for what in ("brief", "result"):
        r = read(client, auth, what, oid)
        assert (r.status_code, r.json()) == (409, {"ok": False, "code": "wrong_state"})
    preview(client, auth, oid)                                                   # a preview alone shows no brief either
    assert read(client, auth, "brief", oid).json()["code"] == "wrong_state" and not (WS / "handoffs").exists()
    brief = say_yes(client, auth, oid).json()["brief"]
    r = read(client, auth, "brief", oid)
    assert r.status_code == 200 and r.json() == {"ok": True, "kind": "goal_offer", "id": oid, "brief": brief}
    for bad in ("", "of123", "../x", "OF0123456789AB"):
        for what in ("brief", "result"):
            r = read(client, auth, what, bad)
            assert (r.status_code, r.json()["code"]) == (400, "invalid:field"), bad
    r = read(client, auth, "brief", "of" + "a" * 12)
    assert (r.status_code, r.json()["code"]) == (404, "not_found")


def test_the_result_is_a_table_of_text_and_only_a_small_plain_file(host, ruby):
    client, auth = host
    oid = ruby
    turn(offers=True)
    assert say_yes(client, auth, oid).status_code == 200
    r = read(client, auth, "result", oid)
    assert (r.status_code, r.json()) == (404, {"ok": False, "code": "no_result"})
    result = WS / "handoffs" / oid / "result.csv"
    result.write_text('Instrument,Holder,Contact\nCello & bow,"<img src=x onerror=alert(1)>",555-0100\nViola,Ada,ada at the music service\n')
    assert notes(client, auth)["offers"][0]["result_file"] is True
    r = read(client, auth, "result", oid)
    assert r.status_code == 200, r.text
    got = r.json()
    assert got["columns"] == ["Instrument", "Holder", "Contact"] and got["count"] == 2 and got["text_only"] is True
    assert got["rows"] == [["Cello & bow", "<img src=x onerror=alert(1)>", "555-0100"], ["Viola", "Ada", "ada at the music service"]]
    assert notes(client, auth)["offers"][0]["state"] == "result_in"
    for raw, code in (("a,b\n" + "1,2\n" * 201, "result_too_long"), (",".join("abcdefghi") + "\n", "result_too_wide"),
                      ("a,b\n=HYPERLINK(1),2\n", "result_formula"), ("x" * (256 * 1024 + 1), "result_too_large")):
        result.write_text(raw)
        r = read(client, auth, "result", oid)
        assert (r.status_code, r.json()) == (409, {"ok": False, "code": code})


def test_the_caps_of_the_result_table_are_checked_again_in_controls(host, ruby, monkeypatch):
    client, auth = host
    oid = ruby
    turn(offers=True)
    plugin = _plugin()
    real = plugin._v5
    table = {}

    def v5(home, cmd, payload=None):
        if cmd != "goal_offers_result":
            return real(home, cmd, payload)
        return {"ok": True, "kind": "goal_offer", "id": oid, "state": "result_in", "goal": TITLE, "text_only": True,
                "count": len(table["rows"]), **table}
    monkeypatch.setattr(plugin, "_v5", v5)
    for columns, rows in ((["a", "b"], [["1", "2"]] * 201), (list("abcdefghi"), [list("123456789")]),
                          (["a", "b"], [["1"]]), (["a", "b"], [["1", 2]]), (["a", "b"], "rows"), (None, [])):
        table.update(columns=columns, rows=rows)
        r = read(client, auth, "result", oid)
        assert (r.status_code, r.json()) == (502, {"ok": False, "code": "result_invalid"}), (columns, len(rows))
    table.update(columns=list("abcdefgh"), rows=[list("12345678")] * 200)
    r = read(client, auth, "result", oid)
    assert r.status_code == 200 and r.json()["count"] == 200


def test_no_thanks(host, ruby):
    client, auth = host
    oid = ruby
    turn(offers=True)
    r = post(client, auth, "/goal-offers/decline", id=oid)
    assert r.status_code == 200 and r.json() == {"ok": True, "kind": "goal_offer", "saved": True, "id": oid, "state": "declined"}
    assert notes(client, auth)["offers"] == [] and offer_state(oid) == "declined"
    r = post(client, auth, "/goal-offers/decline", id=oid)
    assert (r.status_code, r.json()["code"]) == (409, "wrong_state")
    r = post(client, auth, "/goal-offers/preview", id=oid, needs=ANSWER)
    assert (r.status_code, r.json()["code"]) == (404, "not_found")
    for body in ({"id": oid, "why": "x"}, {"id": "of123"}, {"id": 7}, {}):
        r = post(client, auth, "/goal-offers/decline", **body)
        assert (r.status_code, r.json()["code"]) == (400, "invalid:field"), body


# ---------------------------------------------------------------- who may ask, and what answers

def other_profile_refused(r) -> bool:
    """A dashboard serving another profile never reaches Ruby: this plugin answers ``not_ruby_profile`` there, or the
    host could not start that profile's plugin host at all (as on a host newer than the one this was written for)."""
    body = r.json()
    return (r.status_code, body.get("code")) == (403, "not_ruby_profile") if "code" in body else r.status_code >= 400


GETS = ("/goal-notes", "/goal-offers/brief", "/goal-offers/result")
POSTS = ("/goal-notes/review", "/goal-offers/decline", "/goal-offers/preview", "/goal-offers/accept")


def test_wrong_profile_and_no_session_are_refused_on_every_route(host, ruby):
    client, auth = host
    oid = ruby
    turn(fact=True, offers=True)
    bodies = {"/goal-notes/review": {"id": 3, "useful": True}, "/goal-offers/decline": {"id": oid},
              "/goal-offers/preview": {"id": oid, "needs": ANSWER},
              "/goal-offers/accept": {"id": oid, "needs": ANSWER, "digest": "0" * 64, "intent": "n" * 32}}
    for path in GETS:
        assert client.get(f"{BASE}{path}", params={"id": oid}).status_code == 401
    for path in POSTS:
        assert client.post(f"{BASE}{path}", json={"target_profile": "ruby", **bodies[path]}).status_code == 401
        for target in ("assistant", "default", None):
            r = client.post(f"{BASE}{path}", headers=auth, json={"target_profile": target, **bodies[path]})
            assert (r.status_code, r.json()["code"]) == (403, "wrong_profile"), (path, target)
    # one read and the yes, asked of a dashboard that serves another profile (each start of that profile's host is slow)
    assert other_profile_refused(client.get(f"{BASE}/goal-notes", headers=auth, params={"profile": "assistant"}))
    assert other_profile_refused(client.post(f"{BASE}/goal-offers/accept", headers=auth, params={"profile": "assistant"},
                                             json={"target_profile": "ruby", **bodies["/goal-offers/accept"]}))
    assert offer_state(oid) == "offered" and not (WS / "handoffs").exists()
    assert json.loads(FACTS.read_text(encoding="utf-8"))["answers"] == {}


def test_a_missing_entry_an_older_ruby_and_a_drifted_contract_are_refused_on_every_route(host, ruby, swap):  # noqa: F811
    client, auth = host
    oid = ruby
    turn(fact=True, offers=True)
    text = BRIDGE.read_text(encoding="utf-8")
    older = text.replace("if cmd in GOAL_COMMANDS:", "if cmd in ():")
    drift = text.replace(_plugin().CONTRACT_V5_SHA256, "0" * 64)
    assert older != text and drift != text
    for new, status, code in ((None, 501, "needs_v5"), (older, 501, "needs_goal_notes"), (drift, 409, "contract_mismatch")):
        swap(BRIDGE, new)
        r = client.get(f"{BASE}/goal-notes", headers=auth)
        assert (r.status_code, r.json()) == (status, {"ok": False, "code": code}), code
        got = every_route(client, auth, oid)
        for name, r in got.items():
            want = "intent_invalid" if name == "accept" and new is not None and code != "contract_mismatch" else code
            assert r.json() == {"ok": False, "code": want}, (name, code)
    assert offer_state(oid) == "offered" and not (WS / "handoffs").exists()
    assert json.loads(FACTS.read_text(encoding="utf-8"))["answers"] == {}


def test_every_route_keeps_the_short_time_limit_and_fails_closed_past_it(host, ruby, monkeypatch):
    client, auth = host
    oid = ruby
    turn(fact=True, offers=True)
    plugin = _plugin()
    seen = []
    real = subprocess.run

    def run(argv, **kw):
        seen.append((argv[-2].rsplit("/", 1)[-1], argv[-1], kw.get("timeout")))
        return real(argv, **kw)
    monkeypatch.setattr(plugin.subprocess, "run", run)
    assert notes(client, auth)["ok"]
    pv = preview(client, auth, oid)
    every_route(client, auth, oid)
    cmds = {cmd for _name, cmd, _t in seen}
    assert {"goal_notes", "goal_notes_review", "goal_offers_decline", "goal_offers_preview", "goal_offers_brief", "goal_offers_result"} <= cmds
    assert {(name, t) for name, _cmd, t in seen} == {("ruby_controls_goals.py", plugin.RUBY_TIMEOUT_S)} and plugin.RUBY_TIMEOUT_S == 20.0
    monkeypatch.setattr(plugin, "RUBY_TIMEOUT_S", 0.01)                         # Ruby cannot answer in time
    r = client.get(f"{BASE}/goal-notes", headers=auth)
    assert (r.status_code, r.json()) == (503, {"ok": False, "code": "ruby_unavailable"})
    for name, r in every_route(client, auth, oid).items():
        assert (r.status_code, r.json()) == (503, {"ok": False, "code": "ruby_unavailable"}), name
    r = post(client, auth, "/goal-offers/accept", id=oid, needs=ANSWER, digest=pv["digest"], intent=pv["intent"])
    assert (r.status_code, r.json()["code"]) == (503, "ruby_unavailable")       # a real nonce, and still no yes
    assert not (WS / "handoffs").exists()

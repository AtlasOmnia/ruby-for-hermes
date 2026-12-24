"""Issue #27: the review of the overnight ideas (``ruby.prepreview`` and the Controls bridge). Invented records only."""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

import p1_helpers as H
from child_env import bridge_env
from conftest import et
from ruby import anticipate, controls, prepreview as P, prepstore, store

REPO = Path(__file__).resolve().parents[1]
NOW = et(2026, 11, 24, 9, 0)
MEET = ("\u201cBudget review with the finance group\u201d is today at 10:00 AM. A one-page summary might help. "
        "I haven\u2019t prepared anything.")
TRIP = "\u201cFlight to Denver\u201d is tomorrow at 7:00 AM. A short checklist might help. I haven\u2019t prepared anything."


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.delenv("HERMES_HOME", raising=False)
    ws = tmp_path / "profiles" / "ruby" / "workspace"
    (ws / "controls").mkdir(parents=True)
    H.write_prep(ws)
    H.seed(ws)
    res = anticipate.run_night(ws, now=H.FIRE, night=H.NIGHT, router=H.Stub(H.replay_answer).router,
                               calendar_fn=lambda n, d: H.calendar_events())
    assert res["accepted"] == 3
    return ws.parent


def call(home, cmd, payload=None, now=NOW):
    env = bridge_env({"HERMES_HOME": str(home), "RUBY_NOW": now.isoformat(), "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"})
    p = subprocess.run([sys.executable, "-I", "-B", str(REPO / "ruby_controls_goals.py"), cmd], capture_output=True,
                       input=json.dumps(payload or {}), text=True, env=env, timeout=60)
    assert p.returncode == 0 and p.stderr == "", p.stderr
    return json.loads(p.stdout)


def db(home):
    return store.open_store(home / "workspace")


def look(home, now=NOW, withhold=None):
    conn = db(home)
    try:
        with controls.zone_scope(home / "workspace", now):
            return P.view(conn, now, withhold)
    finally:
        conn.close()


def dump(home, skip=()):
    conn = db(home)
    try:
        names = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
        return {n: [tuple(r) for r in conn.execute(f'SELECT * FROM "{n}"')] for n in names if n not in skip}
    finally:
        conn.close()


def test_the_exact_sentence_and_no_work_item(home):
    v = call(home, "prep_state")["prep"]
    assert [(i["text"], i["day"]) for i in v["ideas"]] == [(TRIP, "2026-11-24"), (MEET, "2026-11-24")]
    assert set(v["ideas"][0]) == {"id", "text", "day"} and "prep" not in call(home, "status")
    assert (v["looked"], v["found"], v["reviewed"], v["missed"], v["met"]) == (1, 3, 0, 0, False)
    assert "operations" not in json.dumps(v).lower()                      # the accepted work idea
    assert "figures" not in json.dumps(v) and "pack" not in json.dumps(v)     # the model's own words


def test_an_answer_is_kept_once_can_change_and_writes_nothing_else(home):
    before = dump(home)
    files = {p.name for p in (home / "workspace").iterdir()}
    trip = call(home, "prep_state")["prep"]["ideas"][0]["id"]
    assert "prep_reviews" not in before
    r = call(home, "prep_review", {"id": trip, "answer": "useful"})
    assert r["ok"] and r["saved"] and (r["id"], r["answer"], r["reviewed"], r["useful"]) == (trip, "useful", 1, 1)
    v = call(home, "prep_state")["prep"]
    assert [i["text"] for i in v["ideas"]] == [MEET] and (v["reviewed"], v["missed"]) == (1, 0)
    r = call(home, "prep_review", {"id": trip, "answer": "not_useful"})
    assert (r["answer"], r["reviewed"], r["useful"]) == ("not_useful", 1, 0)
    after = dump(home)
    rows = after.pop("prep_reviews")
    assert after == before                                               # no offer, delivery, candidate, feedback ...
    assert len(rows) == 1 and rows[0][0] == trip and len(rows[0]) == 4
    assert "Denver" not in json.dumps(rows)
    assert {p.name for p in (home / "workspace").iterdir()} - files <= {"ruby.db-wal", "ruby.db-shm"}
    conn = db(home)
    assert store.schema_version(conn) == store.SCHEMA_VERSION
    conn.close()


@pytest.mark.parametrize("payload,code", [
    ({}, "invalid:field"), ({"id": 1}, "invalid:field"), ({"id": "1", "answer": "useful"}, "invalid:field"),
    ({"id": True, "answer": "useful"}, "invalid:field"), ({"id": 1, "answer": "send"}, "invalid:field"),
    ({"id": 1, "answer": "useful", "note": "x"}, "invalid:field"), ({"id": 0, "answer": "useful"}, "invalid:field"),
    ({"id": 9999, "answer": "useful"}, "not_found")])
def test_other_writes_are_refused(home, payload, code):
    before = dump(home)
    r = call(home, "prep_review", payload)
    assert not r["ok"] and r["code"] == code and dump(home) == before


def test_a_work_idea_or_a_rejected_one_cannot_be_answered(home):
    conn = db(home)
    ids = [r[0] for r in conn.execute("SELECT id FROM prep_needs WHERE lane = 'work' OR status != 'accepted'")]
    conn.close()
    assert len(ids) >= 6
    for i in ids:
        assert call(home, "prep_review", {"id": i, "answer": "useful"})["code"] == "not_found"


def test_off_or_unreadable_shows_nothing_and_refuses(home):
    ws = home / "workspace"
    trip = call(home, "prep_state")["prep"]["ideas"][0]["id"]
    for raw, want in ((json.dumps(H.prep_doc(mode="off")), {"on": False}), ("{", {"on": False, "code": "prep_config"})):
        H.write_prep(ws, raw=raw)
        st = call(home, "prep_state")
        assert st["ok"] and st["prep"] == want
        assert call(home, "prep_review", {"id": trip, "answer": "useful"})["code"] == (want.get("code") or "prep_off")
    (ws / "controls" / "prep.json").unlink()
    assert call(home, "prep_state")["prep"] == {"on": False}
    assert "prep_reviews" not in dump(home)


def test_no_store_is_an_empty_view_and_creates_none(tmp_path):
    ws = tmp_path / "profiles" / "ruby" / "workspace"
    (ws / "controls").mkdir(parents=True)
    H.write_prep(ws)
    v = call(ws.parent, "prep_state")["prep"]
    assert v["on"] and v["ideas"] == [] and v["looked"] == 0 and not (ws / "ruby.db").exists()


def rewrite(home, fn):
    conn = db(home)
    for tid, raw in conn.execute("SELECT tick_id, records FROM tick_snapshots").fetchall():
        conn.execute("UPDATE tick_snapshots SET records = ? WHERE tick_id = ?",
                     (json.dumps([fn(r) for r in json.loads(raw)], sort_keys=True, ensure_ascii=False), tid))
    conn.close()


@pytest.mark.parametrize("change,missed", [({"lane": "work"}, 0), ({"lane": "odd"}, 0), ({"lane": None}, 0), ({"local_only": True}, 0),
                                           ({"title": ""}, 0), ({"title": "api key: sk-" + "Zq8" * 12}, 0),
                                           ({"title": "x" * 112 + " sk-" + "Zq8" * 12}, 0), ({"ref": "cal:other"}, 1)])
def test_an_item_that_is_work_local_nameless_or_secret_is_left_out(home, change, missed):
    rewrite(home, lambda r: {**r, **change} if r["ref"] == H.TRIP["ref"] else r)
    v = call(home, "prep_state", now=NOW + timedelta(days=2))["prep"]
    assert [i["text"] for i in v["ideas"]] == [MEET] and v["missed"] == missed
    assert "sk-" not in json.dumps(v)


def snap(home, name, hours, recs):
    conn = db(home)
    store.save_snapshot(conn, name, H.FIRE + timedelta(hours=hours), "weekday", recs, [])
    conn.close()


@pytest.mark.parametrize("change", [{"lane": "work"}, {"local_only": True}])
def test_an_item_marked_work_days_later_is_left_out_and_refused(home, change):
    trip = next(i["id"] for i in look(home)["ideas"] if i["text"] == TRIP)
    snap(home, "later", 24 * 6, [{**H.TRIP, **change, "title": "Trip"}])
    late = NOW + timedelta(days=7)
    assert [i["text"] for i in look(home, late)["ideas"]] == [MEET]
    assert call(home, "prep_review", {"id": trip, "answer": "useful"}, late)["code"] == "not_found"


def test_the_title_nearest_to_that_night_is_used(home):
    snap(home, "far", 30, [{**H.TRIP, "title": "Renamed much later"}])
    assert look(home, NOW + timedelta(days=2))["ideas"][0]["text"] == TRIP


def test_a_title_ruby_reads_only_later_is_not_called_missed(home):
    """The pass looks 48 h ahead, a snapshot 24 h: the title of tomorrow's dinner arrives during the day."""
    rewrite(home, lambda r: {**r, "ref": "cal:other"} if r["ref"] == H.TRIP["ref"] else r)
    v = look(home)
    assert [i["text"] for i in v["ideas"]] == [MEET] and (v["later"], v["missed"]) == (1, 0)
    snap(home, "day", 12, [H.TRIP])
    v = look(home, NOW + timedelta(hours=6))
    assert v["ideas"][0]["text"] == TRIP and v["later"] == 0


def test_a_ref_with_other_letters_is_found(home):
    ref = "cal:\u00e9\u4f1a\"x"
    rewrite(home, lambda r: {**r, "ref": ref} if r["ref"] == H.TRIP["ref"] else r)
    conn = db(home)
    conn.execute("UPDATE prep_needs SET commitment_key = ? WHERE commitment_key = ?", (ref, H.TRIP["ref"]))
    conn.close()
    assert look(home)["ideas"][0]["text"] == TRIP


def test_a_real_work_phrase_is_withheld_by_the_bridge(home):
    snap(home, "w", 1, [{"ref": "todoist:w9", "source": "todoist", "lane": "work", "title": "Flight to Denver"}])
    assert [i["text"] for i in call(home, "prep_state")["prep"]["ideas"]] == [MEET]


def test_a_work_phrase_still_counts_after_a_day_of_newer_snapshots(home):
    snap(home, "w", 1, [{"ref": "todoist:w9", "source": "todoist", "lane": "work", "title": "Re: Flight to Denver"}])
    for i in range(50):
        snap(home, f"n{i}", 2 + i / 2, [H.TRIP])
    late = NOW + timedelta(days=2)
    v = call(home, "prep_state", now=late)["prep"]
    assert [i["text"] for i in v["ideas"]] == [MEET]
    conn = db(home)
    trip = conn.execute("SELECT id FROM prep_needs WHERE commitment_key = ? AND status = 'accepted'", (H.TRIP["ref"],)).fetchone()[0]
    conn.close()
    assert call(home, "prep_review", {"id": trip, "answer": "useful"}, late)["code"] == "not_found"


def test_one_unknown_or_local_record_among_many_is_enough(home):
    for i, change in enumerate(({"lane": "odd"}, {"local_only": True})):
        snap(home, "x", 1, [{**H.TRIP, **change}])
        snap(home, "y", 2, [H.TRIP])
        assert [i["text"] for i in look(home)["ideas"]] == [MEET], change


def test_a_record_of_another_source_gives_no_title(home):
    rewrite(home, lambda r: {**r, "source": "todoist"} if r["ref"] == H.TRIP["ref"] else r)
    assert [i["text"] for i in look(home)["ideas"]] == [MEET]


def test_a_long_title_is_cut_in_the_sentence(home):
    rewrite(home, lambda r: {**r, "title": "Flight " + "word " * 60} if r["ref"] == H.TRIP["ref"] else r)
    text = look(home)["ideas"][0]["text"]
    assert "\u2026\u201d is tomorrow" in text and len(text) < 260


def test_the_store_at_another_version_is_said_and_never_written(home):
    trip = call(home, "prep_state")["prep"]["ideas"][0]["id"]
    conn = db(home)
    conn.execute(f"PRAGMA user_version = {store.SCHEMA_VERSION + 1}")
    conn.close()
    assert call(home, "prep_state")["code"] == "store_version"
    assert call(home, "prep_review", {"id": trip, "answer": "useful"})["code"] == "store_version"


def test_a_locked_store_is_said(home):
    trip = call(home, "prep_state")["prep"]["ideas"][0]["id"]
    conn = db(home)
    conn.execute("BEGIN IMMEDIATE")
    try:
        assert call(home, "prep_review", {"id": trip, "answer": "useful"})["code"] == "store_busy"
    finally:
        conn.execute("ROLLBACK")
        conn.close()


def test_a_protected_phrase_is_withheld(home):
    assert [i["text"] for i in look(home, withhold=lambda t: "Denver" in t)["ideas"]] == [MEET]


def test_after_two_weeks_an_idea_can_no_longer_be_reviewed_but_its_answer_counts(home):
    ids = {i["text"]: i["id"] for i in call(home, "prep_state")["prep"]["ideas"]}
    call(home, "prep_review", {"id": ids[TRIP], "answer": "useful"})
    late = NOW + timedelta(days=16)
    v = call(home, "prep_state", now=late)["prep"]
    assert v["ideas"] == [] and (v["reviewed"], v["useful"], v["looked"], v["found"], v["missed"]) == (1, 1, 0, 0, 1)
    assert call(home, "prep_review", {"id": ids[TRIP], "answer": "not_useful"}, late)["useful"] == 0       # an answer can change
    assert call(home, "prep_review", {"id": ids[MEET], "answer": "useful"}, late)["code"] == "not_found"


def test_a_new_table_with_old_ids_does_not_inherit_answers(home):
    trip = call(home, "prep_state")["prep"]["ideas"][0]["id"]
    call(home, "prep_review", {"id": trip, "answer": "useful"})
    conn = db(home)
    conn.execute("UPDATE prep_needs SET created_at = ? WHERE id = ?", (store.iso(H.FIRE + timedelta(minutes=1)), trip))
    conn.close()
    v = call(home, "prep_state")["prep"]
    assert v["reviewed"] == 0 and [i["id"] for i in v["ideas"]][0] == trip


D = date(2026, 12, 23)


@pytest.mark.parametrize("args,want", [
    (("meeting", "checklist", "Dentist", et(2026, 12, 24, 9), True), "\u201cDentist\u201d is tomorrow at 9:00 AM. A short checklist might help."),
    (("meeting", "one_page_brief", "Lunch", et(2026, 12, 25, 12, 5), True),
     "\u201cLunch\u201d is on Friday, December 25 at 12:05 PM. A one-page summary might help."),
    (("task", "materials_index", "Renew it", et(2026, 12, 24, 12), False),
     "\u201cRenew it\u201d is due tomorrow. A list of what you already have for it might help."),
    (("task", "time_block", "Renew it", et(2026, 12, 23, 17), True),
     "\u201cRenew it\u201d is due today at 5:00 PM. Setting aside time to get ready might help."),
    (("scan_deadline", "deck_outline", "Send slides", et(2026, 12, 24, 0, 30), True),
     "\u201cSend slides\u201d is due tomorrow at 12:30 AM. A presentation outline might help."),
    (("reply", "hand_off", "Saturday lunch", None, False),
     "You may still owe a reply to \u201cSaturday lunch\u201d. One of your other assistants might be able to help."),
    (("meeting", "checklist", "Early", et(2026, 12, 22, 23, 50), True), None),
    (("meeting", "none", "Dentist", et(2026, 12, 24, 9), True), None),
    (("meeting", "checklist", "", et(2026, 12, 24, 9), True), None),
    (("meeting", "checklist", "Dentist", None, True), None)])
def test_every_sentence_is_fixed_words_around_title_and_time(args, want):
    assert P.sentence(*args, D) == (f"{want} I haven\u2019t prepared anything." if want else None)


def test_every_capability_has_a_sentence_and_titles_are_one_short_line():
    assert set(P.SUGGESTS) == set(anticipate.CAPABILITIES)
    assert P._title(" a \n b ") == "a b" and len(P._cut("x" * 500)) == P.TITLE_MAX and P._cut("x" * 120) == "x" * 120
    assert "Main Street" not in P._title("Dinner Location: 12 Main Street")


def one(tmp_path, monkeypatch, row, recs, now=NOW, status=("done", None)):
    """The view of one invented accepted need of the night of 2026-11-23."""
    ws = tmp_path / "one"
    ws.mkdir()
    conn = store.open_store(ws)
    base = {"night": H.NIGHT, "created_at": store.iso(H.FIRE)}
    prepstore.write_night(conn, H.NIGHT, [{**base, "row_kind": "need", "status": "accepted", "lane": "personal", "capability": "checklist",
                                           **row}] if row else [], {**base, "row_kind": "night", "status": status[0], "reason": status[1]})
    if recs:
        store.save_snapshot(conn, "s", H.FIRE, "weekday", recs, [])
    v = P.view(conn, now)
    conn.close()
    return v


def test_a_date_only_task_keeps_its_date_in_another_zone_and_never_gets_a_time(tmp_path, monkeypatch):
    from zoneinfo import ZoneInfo
    monkeypatch.setattr(P, "current_zone", lambda: ZoneInfo("Asia/Tokyo"))
    c = {"kind": "task", "type": "task", "lane": "personal", "date_only": True, "day": date(2026, 11, 24), "start": et(2026, 11, 24, 12)}
    v = one(tmp_path, monkeypatch, {"commitment_type": "task", "commitment_key": "todoist:1", "commitment_start": "2026-11-24T12:00-05:00",
                                    "descriptor": anticipate._descriptor(c, "checklist", [])},
            [{"ref": "todoist:1", "source": "todoist", "lane": "personal", "title": "Renew it", "due": "2026-11-24T17:00:00-05:00"}])
    assert v["ideas"][0]["text"].startswith("\u201cRenew it\u201d is due today. ")


def test_a_reply_uses_the_subject_and_a_conversation_item_is_left_out(tmp_path, monkeypatch):
    v = one(tmp_path, monkeypatch, {"commitment_type": "reply", "commitment_key": "mail:1", "descriptor": "reply reply owed"},
            [{"ref": "mail:1", "source": "mail", "lane": "personal", "subject": "Saturday lunch", "title": "no"}])
    assert v["ideas"][0]["text"].startswith("You may still owe a reply to \u201cSaturday lunch\u201d. ")
    (tmp_path / "b").mkdir()
    v = one(tmp_path / "b", monkeypatch, {"commitment_type": "scan_deadline", "commitment_key": "scan:1"}, [])
    assert v["ideas"] == [] and (v["found"], v["later"], v["missed"]) == (1, 0, 0)


def test_what_starts_before_the_morning_is_left_out(tmp_path, monkeypatch):
    for h, n in ((7, 0), (8, 1)):
        (tmp_path / str(h)).mkdir()
        v = one(tmp_path / str(h), monkeypatch, {"commitment_type": "meeting", "commitment_key": "cal:1", "commitment_start": f"2026-11-24T{h:02d}:59-05:00"},
                [{"ref": "cal:1", "source": "calendar", "lane": "personal", "title": "Run"}])
        assert len(v["ideas"]) == n


def test_quiet_nights_count_and_tonight_does_not_yet(tmp_path, monkeypatch):
    v = one(tmp_path, monkeypatch, None, [], status=("skipped", "no_commitments"))
    assert (v["looked"], v["quiet"]) == (1, 1)
    for i, (status, now, want) in enumerate(((("skipped", "offline"), NOW, 0), (("done", None), et(2026, 11, 23, 23, 50), 0),
                                             (("done", None), et(2026, 12, 7, 9), 1), (("done", None), et(2026, 12, 8, 9), 0))):
        (tmp_path / str(i)).mkdir()
        assert one(tmp_path / str(i), monkeypatch, None, [], now=now, status=status)["looked"] == want


def bar(tmp_path, answers, step):
    """One reviewed idea per ``step`` days; ``answers`` = their labels."""
    ws = tmp_path / f"w{len(answers)}-{step}-{answers.count('useful')}"
    ws.mkdir()
    conn = store.open_store(ws)
    for i, a in enumerate(answers):
        night = (date(2026, 6, 1) + timedelta(days=int(i * step))).isoformat()
        base = {"night": night, "created_at": f"{night}T05:00:{i % 60:02d}+00:00"}
        if not prepstore.write_night(conn, night, [{**base, "row_kind": "need", "status": "accepted", "lane": "personal",
                                                 "commitment_type": "meeting", "commitment_key": "cal:1"}],
                                     {**base, "row_kind": "night", "status": "done"}):
            conn.execute("INSERT INTO prep_needs (night, row_kind, status, lane, commitment_type, commitment_key, created_at) "
                         "VALUES (?, 'need', 'accepted', 'personal', 'meeting', 'cal:1', ?)", (night, base["created_at"]))
        assert P.save(conn, conn.execute("SELECT max(id) FROM prep_needs WHERE row_kind = 'need'").fetchone()[0], a, NOW)
    v = P.view(conn, NOW)
    conn.close()
    return v["met"], v["reviewed"], v["useful"], v["span"]


def test_the_bar_needs_all_three(tmp_path):
    u, n = "useful", "not_useful"
    assert bar(tmp_path, [u] * 14 + [n] * 6, 1) == (True, 20, 14, 20)
    assert bar(tmp_path, [u] * 13 + [n] * 7, 1) == (False, 20, 13, 20)
    assert bar(tmp_path, [u] * 19, 1) == (False, 19, 19, 19)
    assert bar(tmp_path, [u] * 20, 0.65) == (False, 20, 20, 13)
    assert bar(tmp_path, [u] * 20, 0.7) == (True, 20, 20, 14)


def test_nothing_that_can_send_is_loaded_and_only_the_opt_in_step_reads_the_reviews():
    code = ("import sys, json; sys.path.insert(0, sys.argv[1]); import ruby.prepreview; "
            "print(json.dumps(sorted(m for m in sys.modules if m.startswith('ruby'))))")
    p = subprocess.run([sys.executable, "-I", "-B", "-c", code, str(REPO)], capture_output=True, text=True, timeout=60)
    from test_p1_anticipate import FORBIDDEN
    assert p.returncode == 0, p.stderr
    assert not [m for m in json.loads(p.stdout) if any(m == f or m.startswith(f + ".") for f in FORBIDDEN)]
    users = [f.relative_to(REPO).as_posix() for f in [*REPO.glob("*.py"), *(REPO / "ruby").rglob("*.py")]
             if "prepreview" in f.read_text(encoding="utf-8") or "prep_reviews" in f.read_text(encoding="utf-8")]
    assert sorted(users) == ["ruby/prep_offers.py", "ruby/prepreview.py", "ruby_controls_goals.py"]


def test_the_addendum_is_pinned_and_shipped(home):
    raw = (REPO / "docs" / "design" / "controls-contract-v5-prep.md").read_bytes()
    named = call(home, "describe")["prep_contract"]
    assert named == {"schema": "ruby-controls/v5-prep", "sha256": hashlib.sha256(raw).hexdigest()}
    import rubyctl
    assert "ruby/prepreview.py" in rubyctl.sources()

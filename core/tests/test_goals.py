"""Goals Slice 1 (docs/design/goals-ideas-v1.md §4 row 1, Appendix B; plan docs/design/goals-slice1-plan.md).

Goal store (lazy tables, ``user_version`` stays 24), validator, the chat agent's JSON entry ``ruby_goals.py`` and the
operator's ``rubyctl goals``, ``GOAL.md`` notes with outside-edit detection, and the P0 file import (dry run by
default). Every goal, record and note here is invented; no real person, employer or schedule appears.
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys

import pytest

from child_env import child_env
from conftest import REPO, et
from ruby import store

NOW = et(2026, 12, 12, 10, 0)            # Saturday 10:00 ET
FIX = REPO / "tests" / "fixtures" / "goals_p0"
TABLES = ("goals", "goal_milestones", "goal_entries", "goal_events")


# ---------------------------------------------------------------- helpers

def cli(data, *args, now=NOW):
    env = {"PATH": "/usr/bin:/bin", "RUBY_DATA": str(data), "RUBY_NOW": now.isoformat(), "LANG": "C"}
    p = subprocess.run([sys.executable, "-I", "-B", str(REPO / "ruby_goals.py"), *args], capture_output=True,
                       text=True, env=env, timeout=60)
    assert p.stderr == ""
    return p.returncode, json.loads(p.stdout)


def ok(data, *args, now=NOW):
    rc, out = cli(data, *args, now=now)
    assert rc == 0 and out.get("ok") is True, out
    return out


def refused(data, *args, now=NOW):
    rc, out = cli(data, *args, now=now)
    assert rc == 0 and out.get("ok") is False and set(out) == {"ok", "code"}, out
    return out["code"]


def switch(data, mode="on"):
    (data / "controls").mkdir(exist_ok=True)
    (data / "controls" / "goals.json").write_text(json.dumps({"schema": "ruby-goals/v1", "mode": mode}))


@pytest.fixture
def ws(data_dir):
    store.open_store(data_dir).close()
    switch(data_dir)
    return data_dir


def tables(data):
    conn = sqlite3.connect(str(data / "ruby.db"))
    try:
        return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    finally:
        conn.close()


def rows(data, sql, args=()):
    conn = sqlite3.connect(str(data / "ruby.db"))
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute(sql, args)]
    finally:
        conn.close()


def fund(data, *extra):
    return ok(data, "create", "--title", "Save a 10k emergency fund", "--category", "finance", "--why",
              "A surprise bill should not be a crisis.", "--target", "2027-12-31", "--milestone", "Reach 2,500",
              "--milestone", "Reach 5,000@2027-06-30", "--provenance", "told", *extra)


def snapshot(data, records):
    conn = store.open_store(data)
    try:
        store.save_snapshot(conn, "tick-goals-1", NOW, None, records, [])
    finally:
        conn.close()


WORK_MAIL = {"lane": "work", "source": "mail", "ref": "mail:101", "fetched_at": NOW.isoformat(),
            "subject": "Quarterly vendor audit checklist"}
PERSONAL_TASK = {"lane": "personal", "source": "todoist", "ref": "todoist:sav1", "fetched_at": NOW.isoformat(),
                 "title": "Transfer to savings"}


# ---------------------------------------------------------------- store: lazy tables, user_version 24, switch

def test_tables_are_lazy_and_user_version_stays_24(ws):
    out = ok(ws, "list")
    assert out["goals"] == [] and not set(TABLES) & tables(ws)          # a read never creates a table
    fund(ws)
    assert set(TABLES) <= tables(ws)
    conn = store.open_existing(ws)                                      # older readers still open the store
    assert conn is not None and store.schema_version(conn) == 24 == store.SCHEMA_VERSION
    assert store.migrate(conn) == 24
    conn.close()


def test_switch_off_refuses_every_write_and_creates_nothing(data_dir):
    store.open_store(data_dir).close()
    assert refused(data_dir, "create", "--title", "Read more", "--category", "interests",
                   "--provenance", "told") == "goals_off"
    switch(data_dir, "off")
    assert refused(data_dir, "create", "--title", "Read more", "--category", "interests",
                   "--provenance", "told") == "goals_off"
    assert ok(data_dir, "list")["goals"] == []
    assert not set(TABLES) & tables(data_dir) and not (data_dir / "goals").exists()
    (data_dir / "controls" / "goals.json").write_text("{not json")
    assert refused(data_dir, "list") == "goals_config"


def test_switch_symlink_refused(data_dir, tmp_path):
    store.open_store(data_dir).close()
    real = tmp_path / "elsewhere.json"
    real.write_text(json.dumps({"schema": "ruby-goals/v1", "mode": "on"}))
    (data_dir / "controls").mkdir()
    (data_dir / "controls" / "goals.json").symlink_to(real)
    assert refused(data_dir, "list") == "goals_config"


def test_cli_never_creates_a_store(tmp_path):
    d = tmp_path / "workspace"
    d.mkdir()
    assert cli(d, "list") == (0, {"ok": False, "code": "no_store"})
    assert os.listdir(d) == []


def test_usage_refusal_is_fixed(ws):
    assert cli(ws, "frobnicate") == (2, {"ok": False, "code": "usage"})
    assert cli(ws, "create", "--nope") == (2, {"ok": False, "code": "usage"})


# ---------------------------------------------------------------- create / show / list

def test_create_show_list_round_trip(ws):
    out = fund(ws)
    g = out["goal"]
    assert (g["slug"], g["kind"], g["category"], g["status"], g["lane"], g["momentum"]) == \
        ("save-a-10k-emergency-fund", "goal", "finance", "active", "personal", "unknown")
    assert g["target_date"] == "2027-12-31" and g["parent"] is None
    assert [(m["title"], m["due"]) for m in g["milestones"]] == [("Reach 2,500", None), ("Reach 5,000", "2027-06-30")]
    assert g["notes_path"] == "goals/save-a-10k-emergency-fund/GOAL.md"
    assert out["line"] == "Saved goal save-a-10k-emergency-fund: Save a 10k emergency fund (finance, by 2027-12-31)."
    notes = (ws / g["notes_path"]).read_text()
    for head in ("# Save a 10k emergency fund", "## Why", "## Setup notes", "## Current plan", "## Support set up"):
        assert head in notes
    assert "A surprise bill should not be a crisis." in notes
    shown = ok(ws, "show", "--goal", g["slug"])["goal"]
    assert shown["notes"] == notes and shown["notes_changed_outside"] is False
    assert ok(ws, "show", "--goal", str(g["id"]))["goal"]["slug"] == g["slug"]        # id or slug
    lst = ok(ws, "list")
    assert [(x["slug"], x["milestones_done"], x["milestones_total"], x["entries"]) for x in lst["goals"]] == \
        [(g["slug"], 0, 2, 0)]
    assert len(lst["lines"]) == 1
    ev = rows(ws, "SELECT kind, actor, provenance FROM goal_events")
    assert ev == [{"kind": "created", "actor": "chat", "provenance": "told"}]


def test_existing_goal_md_is_kept_as_the_notes_page(ws):
    d = ws / "goals" / "learn-to-swim"
    d.mkdir(parents=True)
    (d / "GOAL.md").write_text("# Learn to swim\n\nwritten by hand\n")
    ok(ws, "create", "--title", "Learn to swim", "--category", "health", "--provenance", "told")
    assert (d / "GOAL.md").read_text() == "# Learn to swim\n\nwritten by hand\n"
    assert ok(ws, "show", "--goal", "learn-to-swim")["goal"]["notes_changed_outside"] is False


def test_slugs_auto_collision_explicit_and_bad(ws):
    assert ok(ws, "create", "--title", "Read 12 books!", "--category", "interests",
              "--provenance", "told")["goal"]["slug"] == "read-12-books"
    assert ok(ws, "create", "--title", "Read 12 books", "--category", "interests",
              "--provenance", "told")["goal"]["slug"] == "read-12-books-2"
    assert refused(ws, "create", "--title", "Other", "--category", "other", "--slug", "read-12-books",
                   "--provenance", "told") == "slug_taken"
    for bad in ("../x", "Has Caps", "-lead", "a" * 49):
        assert refused(ws, "create", "--title", "Other", "--category", "other", f"--slug={bad}",
                       "--provenance", "told") == "bad_slug"
    assert refused(ws, "show", "--goal", "nope") == "not_found"


@pytest.mark.parametrize("args,code", [
    (("--title", ""), "bad_title"),
    (("--title", "two\nlines"), "bad_title"),
    (("--title", "x" * 121), "title_too_long"),
    (("--category", "hobbies"), "bad_category"),
    (("--why", "w" * 501), "why_too_long"),
    (("--target", "2027-13-01"), "bad_date"),
    (("--target", "next year"), "bad_date"),
    (("--lane", "work"), "work_lane"),
    (("--lane", "moon"), "bad_lane"),
    (("--milestone", "m" * 161), "text_too_long"),
    (("--milestone", "Halfway@someday"), "bad_date"),
])
def test_validator_refusals_write_nothing(ws, args, code):
    base = {"--title": "A fine goal", "--category": "career"}
    argv = ["create"]
    for k, v in base.items():
        if k not in args:
            argv += [k, v]
    argv += [*args, "--provenance", "told"]
    assert refused(ws, *argv) == code
    assert not set(TABLES) & tables(ws) and not (ws / "goals").exists()


def test_every_category_in_the_fixed_list(ws):
    for c in ("health", "finance", "relationships", "career", "interests", "productivity", "other"):
        assert ok(ws, "create", "--title", f"A {c} goal", "--category", c.capitalize(),
                  "--provenance", "told")["goal"]["category"] == c


# ---------------------------------------------------------------- WORK: lane, refs, text

def test_work_lane_goal_refused_and_business_allowed(ws):
    assert refused(ws, "create", "--title", "Ship the rollout", "--category", "career", "--lane", "work",
                   "--provenance", "told") == "work_lane"
    assert ok(ws, "create", "--title", "Ship the side project", "--category", "career", "--lane", "business",
              "--provenance", "told")["goal"]["lane"] == "business"


def test_work_refs_and_work_text_refused(ws):
    snapshot(ws, [WORK_MAIL, PERSONAL_TASK])
    slug = fund(ws)["goal"]["slug"]
    assert refused(ws, "progress", "--goal", slug, "--text", "Finished the quarterly vendor AUDIT checklist today",
                   "--provenance", "told") == "work_text"
    assert refused(ws, "progress", "--goal", slug, "--text", "Saved 50", "--ref", "mail:101",
                   "--provenance", "told") == "work_ref"
    assert refused(ws, "progress", "--goal", slug, "--text", "Saved 50", "--ref", "todoist:never",
                   "--provenance", "told") == "unknown_ref"
    assert refused(ws, "progress", "--goal", slug, "--text", "Saved 50", "--ref", "not a ref",
                   "--provenance", "told") == "bad_ref"
    e = ok(ws, "progress", "--goal", slug, "--text", "Saved 50", "--ref", "todoist:sav1",
           "--provenance", "told")["entries"][0]
    assert e["ref"] == "todoist:sav1"
    assert refused(ws, "create", "--title", "Quarterly vendor audit checklist", "--category", "career",
                   "--provenance", "told") == "work_text"
    assert refused(ws, "note", "--goal", slug, "--text", "see quarterly vendor audit checklist",
                   "--provenance", "told") == "work_text"
    assert refused(ws, "milestone-add", "--goal", slug, "--title", "quarterly vendor audit checklist",
                   "--provenance", "told") == "work_text"
    assert rows(ws, "SELECT count(*) AS n FROM goal_entries") == [{"n": 1}]


# ---------------------------------------------------------------- subgoals

def test_subgoals_one_level_and_delete_cascade(ws):
    p = ok(ws, "create", "--title", "Run a 5k", "--category", "health", "--provenance", "told")["goal"]
    c = ok(ws, "create", "--title", "Weekly long run", "--category", "health", "--parent", p["slug"],
           "--provenance", "told")["goal"]
    assert c["parent"] == p["slug"]
    assert refused(ws, "create", "--title", "Too deep", "--category", "health", "--parent", c["slug"],
                   "--provenance", "told") == "too_deep"
    assert refused(ws, "create", "--title", "Orphan", "--category", "health", "--parent", "nope",
                   "--provenance", "told") == "no_parent"
    shown = ok(ws, "show", "--goal", p["slug"])["goal"]
    assert shown["subgoals"] == [c["slug"]]
    lst = ok(ws, "list")["goals"]
    assert [(x["slug"], x["parent"]) for x in lst] == [(p["slug"], None), (c["slug"], p["slug"])]
    assert refused(ws, "complete", "--goal", p["slug"], "--provenance", "told") == "open_subgoals"
    out = ok(ws, "delete", "--goal", p["slug"], "--provenance", "told")
    assert out["deleted"] == [p["slug"], c["slug"]]
    assert ok(ws, "list", "--status", "all")["goals"] == []
    assert refused(ws, "show", "--goal", c["slug"]) == "not_found"
    st = rows(ws, "SELECT slug, status, closed_by FROM goals ORDER BY id")
    assert st == [{"slug": p["slug"], "status": "deleted", "closed_by": "user"},
                  {"slug": c["slug"], "status": "deleted", "closed_by": "user"}]
    assert refused(ws, "create", "--title", "Late child", "--category", "health", "--parent", p["slug"],
                   "--provenance", "told") == "no_parent"


def test_subgoal_of_a_completed_goal_refused(ws):
    p = ok(ws, "create", "--title", "Run a 5k", "--category", "health", "--provenance", "told")["goal"]
    ok(ws, "complete", "--goal", p["slug"], "--provenance", "told")
    assert refused(ws, "create", "--title", "Child", "--category", "health", "--parent", p["slug"],
                   "--provenance", "told") == "parent_closed"


# ---------------------------------------------------------------- progress: dated, told / inferred, two goals

def test_progress_told_inferred_and_two_goals(ws):
    a = fund(ws)["goal"]["slug"]
    b = ok(ws, "create", "--title", "Cook at home more", "--category", "health", "--provenance", "told")["goal"]["slug"]
    out = ok(ws, "progress", "--goal", a, "--text", "Moved 400 to savings", "--provenance", "told")
    e = out["entries"][0]
    assert (e["goal"], e["provenance"], e["source"], e["text"], e["at"]) == \
        (a, "told", "chat", "Moved 400 to savings", "2026-12-12T15:00:00+00:00")
    assert out["line"] == f"Logged on {a} (you said)."
    out = ok(ws, "log", "--goal", a, "--goal", b, "--text", "Skipped takeout all week",
             "--provenance", "inferred")
    assert [x["goal"] for x in out["entries"]] == [a, b] and {x["provenance"] for x in out["entries"]} == {"inferred"}
    assert out["line"] == f"Logged on 2 goals: {a}, {b} (Ruby inferred)."
    shown = ok(ws, "show", "--goal", a)["goal"]
    assert [x["text"] for x in shown["entries"]] == ["Skipped takeout all week", "Moved 400 to savings"]   # newest first
    for bad, code in (("", "bad_text"), ("x" * 401, "text_too_long")):
        assert refused(ws, "progress", "--goal", a, "--text", bad, "--provenance", "told") == code
    assert refused(ws, "progress", "--goal", a, "--text", "ok") == "missing_provenance"
    assert refused(ws, "progress", "--goal", a, "--text", "ok", "--provenance", "guessed") == "bad_provenance"
    assert refused(ws, "progress", "--goal", a, "--goal", "nope", "--text", "ok",
                   "--provenance", "told") == "not_found"
    assert rows(ws, "SELECT count(*) AS n FROM goal_entries") == [{"n": 3}]      # the refused pair wrote nothing


def test_progress_dated_at(ws):
    a = fund(ws)["goal"]["slug"]
    e = ok(ws, "progress", "--goal", a, "--text", "Weighed in", "--at", "2026-12-10",
           "--provenance", "told")["entries"][0]
    assert e["at"] == "2026-12-10T17:00:00+00:00"                               # a bare date = local noon
    e = ok(ws, "progress", "--goal", a, "--text", "Weighed in", "--at", "2026-12-11T07:30:00-05:00",
           "--provenance", "told")["entries"][0]
    assert e["at"] == "2026-12-11T12:30:00+00:00"
    assert refused(ws, "progress", "--goal", a, "--text", "x", "--at", "2026-12-13", "--provenance", "told") \
        == "at_future"
    assert refused(ws, "progress", "--goal", a, "--text", "x", "--at", "Tuesday", "--provenance", "told") \
        == "bad_date"


# ---------------------------------------------------------------- told rule, milestones, complete, update

@pytest.mark.parametrize("argv", [
    ("create", "--title", "New goal", "--category", "other"),
    ("update", "--goal", "save-a-10k-emergency-fund", "--title", "Changed"),
    ("milestone-add", "--goal", "save-a-10k-emergency-fund", "--title", "Reach 7,500"),
    ("milestone-done", "--goal", "save-a-10k-emergency-fund", "--milestone", "1"),
    ("complete", "--goal", "save-a-10k-emergency-fund"),
    ("delete", "--goal", "save-a-10k-emergency-fund"),
])
def test_chat_structural_writes_need_the_users_word(ws, argv):
    fund(ws)
    before = rows(ws, "SELECT * FROM goals"), rows(ws, "SELECT * FROM goal_milestones")
    assert refused(ws, *argv, "--provenance", "inferred") == "needs_told"
    assert refused(ws, *argv) == "missing_provenance"
    assert (rows(ws, "SELECT * FROM goals"), rows(ws, "SELECT * FROM goal_milestones")) == before


def test_milestones_add_and_done(ws):
    a = fund(ws)["goal"]
    m = ok(ws, "milestone-add", "--goal", a["slug"], "--title", "Reach 7,500", "--due", "2027-09-30",
           "--provenance", "told")["milestone"]
    assert (m["title"], m["due"], m["done_at"]) == ("Reach 7,500", "2027-09-30", None)
    first = a["milestones"][0]["id"]
    d = ok(ws, "milestone-done", "--goal", a["slug"], "--milestone", str(first), "--provenance", "told")["milestone"]
    assert d["done_at"] == "2026-12-12T15:00:00+00:00" and d["done_source"] == "user"
    assert refused(ws, "milestone-done", "--goal", a["slug"], "--milestone", str(first),
                   "--provenance", "told") == "already_done"
    assert refused(ws, "milestone-done", "--goal", a["slug"], "--milestone", "999",
                   "--provenance", "told") == "no_milestone"
    x = ok(ws, "list")["goals"][0]
    assert (x["milestones_done"], x["milestones_total"]) == (1, 3)


def test_complete_closes_and_refuses_further_progress(ws):
    a = fund(ws)["goal"]["slug"]
    g = ok(ws, "complete", "--goal", a, "--provenance", "told")["goal"]
    assert (g["status"], g["closed_by"], g["closed_at"]) == ("completed", "user", "2026-12-12T15:00:00+00:00")
    assert refused(ws, "progress", "--goal", a, "--text", "more", "--provenance", "told") == "goal_closed"
    assert refused(ws, "complete", "--goal", a, "--provenance", "told") == "goal_closed"
    assert ok(ws, "list")["goals"] == []
    assert [x["slug"] for x in ok(ws, "list", "--status", "completed")["goals"]] == [a]
    assert [x["slug"] for x in ok(ws, "list", "--status", "all")["goals"]] == [a]


def test_update_fields_and_event(ws):
    a = fund(ws)["goal"]["slug"]
    out = ok(ws, "update", "--goal", a, "--title", "Save a 12k emergency fund", "--momentum", "on_track",
             "--target", "2028-03-31", "--category", "Finance", "--provenance", "told")
    g = out["goal"]
    assert (g["title"], g["momentum"], g["target_date"], g["slug"]) == \
        ("Save a 12k emergency fund", "on_track", "2028-03-31", a)                   # the slug never changes
    assert out["changed"] == ["momentum", "target_date", "title"]
    assert refused(ws, "update", "--goal", a, "--momentum", "great", "--provenance", "told") == "bad_momentum"
    assert refused(ws, "update", "--goal", a, "--provenance", "told") == "nothing_to_change"
    ev = rows(ws, "SELECT kind, detail FROM goal_events WHERE kind = 'updated'")
    assert [json.loads(e["detail"]) for e in ev] == [{"fields": ["momentum", "target_date", "title"]}]


# ---------------------------------------------------------------- GOAL.md notes: appends, outside edits

def test_notes_append_dated_lines_with_tags(ws):
    g = fund(ws)["goal"]
    ok(ws, "note", "--goal", g["slug"], "--text", "Payday is the 1st and the 15th.", "--provenance", "told")
    ok(ws, "note", "--goal", g["slug"], "--text", "Prefers a monthly check-in.", "--provenance", "inferred")
    text = (ws / g["notes_path"]).read_text()
    setup = text.split("## Setup notes", 1)[1].split("## Current plan", 1)[0]
    assert "- 2026-12-12 (told): Payday is the 1st and the 15th.\n" in setup
    assert "- 2026-12-12 (inferred): Prefers a monthly check-in.\n" in setup
    assert setup.index("(told)") < setup.index("(inferred)")
    assert ok(ws, "show", "--goal", g["slug"])["goal"]["notes_changed_outside"] is False   # Ruby's own writes


def test_outside_edit_is_detected_and_logged_once(ws):
    g = fund(ws)["goal"]
    p = ws / g["notes_path"]
    p.write_text(p.read_text() + "\nAdded by hand: no spending freeze in December.\n")
    s = ok(ws, "show", "--goal", g["slug"])["goal"]
    assert s["notes_changed_outside"] is True and "Added by hand" in s["notes"]
    assert ok(ws, "show", "--goal", g["slug"])["goal"]["notes_changed_outside"] is False
    ev = rows(ws, "SELECT kind, actor, detail FROM goal_events WHERE kind = 'notes_outside_edit'")
    assert len(ev) == 1 and ev[0]["actor"] == "chat"
    assert set(json.loads(ev[0]["detail"])) == {"from_sha", "to_sha", "chars"}
    ok(ws, "note", "--goal", g["slug"], "--text", "Keep it light this month.", "--provenance", "told")
    assert "Added by hand" in p.read_text()                                     # Ruby only appends
    p.unlink()
    assert ok(ws, "list")["goals"][0]["notes_changed_outside"] is True            # list notices too
    assert len(rows(ws, "SELECT 1 FROM goal_events WHERE kind = 'notes_outside_edit'")) == 2


def test_outside_edit_not_logged_while_switched_off(ws):
    g = fund(ws)["goal"]
    p = ws / g["notes_path"]
    p.write_text(p.read_text() + "hand edit\n")
    switch(ws, "off")
    assert ok(ws, "show", "--goal", g["slug"])["goal"]["notes_changed_outside"] is True
    assert rows(ws, "SELECT 1 FROM goal_events WHERE kind = 'notes_outside_edit'") == []


def test_notes_size_cap_and_symlink_refused(ws, tmp_path):
    g = fund(ws)["goal"]
    p = ws / g["notes_path"]
    p.write_text(p.read_text() + "x" * (8000 - len(p.read_text()) - 10))
    assert refused(ws, "note", "--goal", g["slug"], "--text", "one more line", "--provenance", "told") == "notes_full"
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (ws / "goals" / "linked").symlink_to(elsewhere)
    assert refused(ws, "create", "--title", "Linked", "--category", "other", "--slug", "linked",
                   "--provenance", "told") == "unsafe_path"
    assert os.listdir(elsewhere) == []


# ---------------------------------------------------------------- import of P0 files (operator only)

def p0(ws):
    shutil.copytree(FIX, ws / "goals")
    return ws / "goals"


def rubyctl(data, *args, home):
    env = child_env({"PATH": "/usr/bin:/bin", "HOME": str(home), "RUBY_NOW": NOW.isoformat(), "LANG": "C"})
    p = subprocess.run([sys.executable, "-I", "-B", str(REPO / "rubyctl.py"), "goals", *args, "--data-dir", str(data)],
                       capture_output=True, text=True, env=env, timeout=60)
    return p.returncode, p.stdout, p.stderr


def test_import_dry_run_writes_nothing_then_apply_then_again(ws, tmp_path):
    src = p0(ws)
    before = {p: p.read_bytes() for p in src.rglob("*") if p.is_file()}
    rc, out, err = rubyctl(ws, "import", "--json", home=tmp_path)
    assert (rc, err) == (0, "")
    doc = json.loads(out)
    assert doc["ok"] and doc["applied"] is False
    plan = {g["slug"]: g for g in doc["goals"]}
    assert {s: g["result"] for s, g in plan.items()} == {
        "emergency-fund": "import", "run-a-5k": "import", "weekly-long-run": "import",
        "vendor-rollout": "skip", "pottery-wheel": "skip"}
    assert (plan["vendor-rollout"]["code"], plan["pottery-wheel"]["code"]) == ("work_lane", "bad_category")
    assert (plan["emergency-fund"]["entries"], plan["emergency-fund"]["milestones"],
            plan["emergency-fund"]["unparsed"]) == (3, 3, 1)
    assert not set(TABLES) & tables(ws)
    assert {p: p.read_bytes() for p in src.rglob("*") if p.is_file()} == before

    rc, out, err = rubyctl(ws, "import", "--apply", "--json", home=tmp_path)
    assert (rc, err) == (0, "") and json.loads(out)["applied"] is True
    lst = {g["slug"]: g for g in ok(ws, "list")["goals"]}
    assert set(lst) == {"emergency-fund", "run-a-5k", "weekly-long-run"}
    assert lst["weekly-long-run"]["parent"] == "run-a-5k"
    ef = ok(ws, "show", "--goal", "emergency-fund")["goal"]
    assert (ef["title"], ef["category"], ef["target_date"], ef["notes_changed_outside"]) == \
        ("Save a 10k emergency fund", "finance", "2027-12-31", False)
    assert ef["why"] == "Three months of costs set aside so a surprise bill is not a crisis."
    assert [(m["title"], m["due"], m["done_at"] is not None) for m in ef["milestones"]] == [
        ("Open a separate savings account", None, True), ("Reach 2,500", "2027-03-31", False),
        ("Reach 5,000", "2027-06-30", False)]
    got = [(e["at"], e["provenance"], e["source"], e["text"]) for e in reversed(ef["entries"])]
    assert got == [("2026-12-10T17:00:00+00:00", "told", "import", "Opened the savings account with 300."),
                   ("2026-12-11T14:15:00+00:00", "told", "import", "Moved 400 on payday."),
                   ("2026-12-11T17:00:00+00:00", "inferred", "import", "Skipped the takeout order to stay on budget.")]
    r5 = ok(ws, "show", "--goal", "run-a-5k")["goal"]
    assert (r5["category"], r5["target_date"], r5["why"]) == ("health", "2027-04-30", "More energy in the afternoons.")
    assert {p: p.read_bytes() for p in src.rglob("*") if p.is_file()} == before      # P0 files untouched
    assert len(rows(ws, "SELECT 1 FROM goal_events WHERE kind = 'imported' AND actor = 'import'")) == 3

    rc, out, err = rubyctl(ws, "import", "--apply", "--json", home=tmp_path)
    again = json.loads(out)
    assert {g["slug"]: (g["result"], g.get("code")) for g in again["goals"]
            if g["slug"] in lst} == {s: ("skip", "exists") for s in lst}
    assert len(rows(ws, "SELECT 1 FROM goals")) == 3


def test_import_apply_needs_the_switch_and_chat_cannot_import(ws, tmp_path):
    p0(ws)
    assert refused(ws, "import") == "operator_only"
    switch(ws, "off")
    rc, out, _ = rubyctl(ws, "import", "--json", home=tmp_path)               # the dry run still works
    assert rc == 0 and json.loads(out)["applied"] is False
    rc, out, _ = rubyctl(ws, "import", "--apply", "--json", home=tmp_path)
    assert rc == 2 and json.loads(out) == {"ok": False, "code": "goals_off"}
    assert not set(TABLES) & tables(ws)


# ---------------------------------------------------------------- rubyctl goals (operator)

def test_rubyctl_goals_human_and_json(ws, tmp_path):
    rc, out, err = rubyctl(ws, "create", "--title", "Learn to bake bread", "--category", "interests", home=tmp_path)
    assert (rc, err) == (0, "") and out == "Saved goal learn-to-bake-bread: Learn to bake bread (interests).\n"
    rc, out, err = rubyctl(ws, "progress", "--goal", "learn-to-bake-bread", "--text", "First loaf", home=tmp_path)
    assert (rc, out) == (0, "Logged on learn-to-bake-bread (you said).\n")
    e = rows(ws, "SELECT source, provenance FROM goal_entries")
    assert e == [{"source": "controls", "provenance": "told"}]
    rc, out, err = rubyctl(ws, "list", "--json", home=tmp_path)
    assert rc == 0 and [g["slug"] for g in json.loads(out)["goals"]] == ["learn-to-bake-bread"]
    rc, out, err = rubyctl(ws, "show", "--goal", "nope", home=tmp_path)
    assert (rc, out) == (2, "REFUSED: not_found\n")
    rc, out, err = rubyctl(ws, "progress", "--goal", "learn-to-bake-bread", "--text", "x", "--provenance",
                           "inferred", home=tmp_path)
    assert (rc, out) == (2, "REFUSED: operator_told_only\n")


def test_rubyctl_goals_never_creates_or_migrates_a_store(tmp_path):
    d = tmp_path / "workspace"
    d.mkdir()
    rc, out, _ = rubyctl(d, "list", home=tmp_path)
    assert (rc, out) == (2, "REFUSED: no_store\n") and os.listdir(d) == []


def test_ruby_goals_ships_with_rubyctl():
    import rubyctl
    assert "ruby_goals.py" in rubyctl.sources() and "ruby/goals.py" in rubyctl.sources()


# ================================================================ fix round R2 (review, VERDICT: REVISE)
# One test (or more) per finding: B1-B3 blocking, S1-S8 should-fix, cheap notes N4-N8 / N11. Tests named
# ``test_r2_<finding>_...``. The S7 tests pin rules the code already kept before S7 (each kills a named mutant).

import ast                                                                  # noqa: E402
import threading                                                            # noqa: E402
from pathlib import Path                                                    # noqa: E402

from conftest import ET                                                     # noqa: E402

PY39 = Path("/usr/bin/python3")
WORK_SUBJECT = "Quarterly vendor audit checklist"
WORK_TEXT = "Finished the quarterly vendor audit checklist today"


def _ctx(data, conn=None, actor="chat", now=NOW):
    from ruby import goals
    return goals.Ctx(conn=conn if conn is not None else store.open_existing(data), data=data, now=now, actor=actor,
                     writable=True, tz=ET)


class _FailNth:
    """A real connection that raises on the ``nth`` statement containing ``needle`` (an injected mid-write failure)."""

    def __init__(self, conn, needle, nth=1):
        self._c, self._n, self._nth, self._k = conn, needle, nth, 0

    def execute(self, sql, *a):
        if self._n in sql:
            self._k += 1
            if self._k == self._nth:
                raise sqlite3.OperationalError("injected")
        return self._c.execute(sql, *a)

    def __getattr__(self, k):
        return getattr(self._c, k)


def _write(data, slug, goal_md, log=None):
    d = data / "goals" / slug
    d.mkdir(parents=True, exist_ok=True)
    (d / "GOAL.md").write_text(goal_md)
    if log is not None:
        (d / "log.md").write_text(log)
    return d


# ---------------------------------------------------------------- B1: reply / forward prefixes

@pytest.mark.parametrize("subject", [
    "Re: Quarterly vendor audit checklist",
    "FWD: Quarterly vendor audit checklist",
    "Re: Fw: Quarterly vendor audit checklist",
    "RE[2]: Quarterly vendor audit checklist",
    "AW: Quarterly vendor audit checklist",
    "[EXTERNAL] Re: Quarterly vendor audit checklist",
])
def test_r2_b1_work_subject_with_reply_or_forward_prefix_is_caught(ws, subject):
    snapshot(ws, [dict(WORK_MAIL, subject=subject), PERSONAL_TASK])
    slug = fund(ws)["goal"]["slug"]
    assert refused(ws, "progress", "--goal", slug, "--text", WORK_TEXT, "--provenance", "told") == "work_text"
    assert refused(ws, "create", "--title", WORK_SUBJECT, "--category", "career", "--provenance", "told") == "work_text"
    assert rows(ws, "SELECT count(*) AS n FROM goal_entries") == [{"n": 0}]


# ---------------------------------------------------------------- B2: the slug is checked like other text

def test_r2_b2_explicit_slug_with_work_text_refused_and_nothing_created(ws):
    snapshot(ws, [WORK_MAIL])
    assert refused(ws, "create", "--title", "Work thing", "--category", "finance",
                   "--slug", "quarterly-vendor-audit-checklist", "--provenance", "told") == "work_text"
    assert not (ws / "goals").exists() and not set(TABLES) & tables(ws)


def test_r2_b2_import_folder_name_with_work_text_skipped(ws, tmp_path):
    snapshot(ws, [WORK_MAIL])
    _write(ws, "quarterly-vendor-audit-checklist", "# Tidy the garage\n\nCategory: Other\n")
    rc, out, err = rubyctl(ws, "import", "--json", home=tmp_path)
    g = json.loads(out)["goals"][0]
    assert (rc, err, g["result"], g["code"]) == (0, "", "skip", "work_text")


# ---------------------------------------------------------------- B3: key lines anywhere; the preview shows the lane

def test_r2_b3_import_reads_lane_anywhere_and_preview_shows_what_it_decided(ws, tmp_path):
    _write(ws, "side-work", "# Tidy the garage\n\nCategory: Other\n\n## Details\nLane: work\nStatus: completed\n")
    _write(ws, "mixed-lane", "# Tidy the shed\n\nLane: personal\n\n## Notes\n- **Lane:** WORK\n")
    _write(ws, "garden-beds", "# Build two garden beds\n\n## Details\n- **Category:** Interests\n"
                              "- **Status:** completed\n- **Target:** 2027-05-01\n\n## Milestones\n"
                              "- [x] Buy the lumber\n- [ ] Fill with soil\n")
    rc, out, err = rubyctl(ws, "import", "--json", home=tmp_path)
    assert (rc, err) == (0, "")
    plan = {g["slug"]: g for g in json.loads(out)["goals"]}
    assert (plan["side-work"]["result"], plan["side-work"]["code"]) == ("skip", "work_lane")
    assert (plan["mixed-lane"]["result"], plan["mixed-lane"]["code"]) == ("skip", "work_lane")
    assert plan["garden-beds"]["result"] == "import"
    assert plan["garden-beds"]["preview"] == {
        "title": "Build two garden beds", "lane": "personal", "category": "interests", "status": "completed",
        "parent": None, "target": "2027-05-01", "done_milestones": ["Buy the lumber"]}
    rc, out, err = rubyctl(ws, "import", home=tmp_path)                          # the human dry run
    assert (rc, err) == (0, "")
    i = out.splitlines().index(next(ln for ln in out.splitlines() if ln.startswith("garden-beds: import")))
    detail = "\n".join(out.splitlines()[i + 1:i + 4])
    for want in ("lane personal", "category interests", "status completed", "target 2027-05-01", "Buy the lumber"):
        assert want in detail, (want, out)
    rc, out, err = rubyctl(ws, "import", "--apply", "--json", home=tmp_path)
    assert rc == 0
    assert rows(ws, "SELECT slug, lane, status FROM goals") == [
        {"slug": "garden-beds", "lane": "personal", "status": "completed"}]


# ---------------------------------------------------------------- S1: concurrent writes (notes, same-slug creates)

def _race(monkeypatch, first, second):
    """Run ``first`` in a thread whose GOAL.md write waits (up to 1.5 s) for ``second`` to finish. Without a write
    lock taken before the page is read / the slug is chosen, ``second`` runs inside ``first``'s window."""
    from ruby import goals
    real = goals._write_notes
    gate, done, results = threading.Event(), threading.Event(), {}

    def slow(*a, **k):
        if threading.current_thread().name == "first" and not gate.is_set():
            gate.set()
            done.wait(1.5)
        return real(*a, **k)

    def run(name, fn):
        try:
            results[name] = ("ok", fn())
        except Exception as exc:  # noqa: BLE001
            results[name] = ("err", getattr(exc, "code", type(exc).__name__))
        finally:
            if name == "second":
                done.set()

    monkeypatch.setattr(goals, "_write_notes", slow)
    t1 = threading.Thread(target=run, args=("first", first), name="first")
    t1.start()
    gate.wait(5)
    t2 = threading.Thread(target=run, args=("second", second), name="second")
    t2.start()
    t1.join(30)
    t2.join(30)
    return results


def _in_thread(data, fn):
    def call():
        ctx = _ctx(data)
        try:
            return fn(ctx)
        finally:
            ctx.conn.close()
    return call


def test_r2_s1_two_notes_at_once_both_land_on_the_page(ws, monkeypatch):
    from ruby import goals
    g = fund(ws)["goal"]
    res = _race(monkeypatch,
                _in_thread(ws, lambda c: goals.note(c, g["slug"], text="first note", provenance="told")),
                _in_thread(ws, lambda c: goals.note(c, g["slug"], text="second note", provenance="told")))
    assert {k: v[0] for k, v in res.items()} == {"first": "ok", "second": "ok"}, res
    page = (ws / g["notes_path"]).read_text()
    assert "(told): first note" in page and "(told): second note" in page     # a reported success is on the page
    assert len(rows(ws, "SELECT 1 FROM goal_events WHERE kind = 'note_added'")) == 2
    assert ok(ws, "show", "--goal", g["slug"])["goal"]["notes_changed_outside"] is False


def test_r2_s1_two_same_title_creates_at_once_both_saved_each_with_its_page(ws, monkeypatch):
    from ruby import goals
    mk = _in_thread(ws, lambda c: goals.create(c, title="Learn to sail", category="interests"))
    res = _race(monkeypatch, mk, mk)
    assert {k: v[0] for k, v in res.items()} == {"first": "ok", "second": "ok"}, res
    saved = rows(ws, "SELECT slug FROM goals ORDER BY id")
    assert sorted(r["slug"] for r in saved) == ["learn-to-sail", "learn-to-sail-2"]
    for r in saved:
        assert (ws / "goals" / r["slug"] / "GOAL.md").is_file(), r


def _parallel(data, argvs):
    env = {"PATH": "/usr/bin:/bin", "RUBY_DATA": str(data), "RUBY_NOW": NOW.isoformat(), "LANG": "C"}
    procs = [subprocess.Popen([sys.executable, "-I", "-B", str(REPO / "ruby_goals.py"), *argv],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env) for argv in argvs]
    return [json.loads(p.communicate(timeout=120)[0]) for p in procs]


def test_r2_s1_eight_parallel_cli_notes_and_creates_report_only_the_truth(ws):
    g = fund(ws)["goal"]
    res = _parallel(ws, [("note", "--goal", g["slug"], "--text", f"parallel note {i}", "--provenance", "told")
                         for i in range(8)])
    page = (ws / g["notes_path"]).read_text()
    landed = sum(f"(told): parallel note {i}\n" in page for i in range(8))
    assert sum(r["ok"] for r in res) == landed == 8, (res, landed)
    assert len(rows(ws, "SELECT 1 FROM goal_events WHERE kind = 'note_added'")) == 8
    res = _parallel(ws, [("create", "--title", "Paint the hallway", "--category", "other", "--provenance", "told")] * 8)
    oks = [r["goal"]["slug"] for r in res if r["ok"]]
    assert len(oks) == 8 and len(set(oks)) == 8, res
    for s in oks:
        assert (ws / "goals" / s / "GOAL.md").is_file(), s


# ---------------------------------------------------------------- S2: a numeric name is never a goal number

def test_r2_s2_all_digit_slugs_refused_so_digits_always_mean_an_id(ws, tmp_path):
    a = fund(ws)["goal"]                                                        # id 1
    b = ok(ws, "create", "--title", "Cook at home more", "--category", "health", "--provenance", "told")["goal"]
    two = ok(ws, "create", "--title", "2", "--category", "other", "--provenance", "told")["goal"]
    assert not two["slug"].isdigit() and two["slug"] == "goal-2"
    assert refused(ws, "create", "--title", "Year plan", "--category", "other", "--slug", "2027",
                   "--provenance", "told") == "bad_slug"
    assert ok(ws, "show", "--goal", "2")["goal"]["slug"] == b["slug"]             # digits = the id
    assert ok(ws, "delete", "--goal", two["slug"], "--provenance", "told")["deleted"] == [two["slug"]]
    assert {r["slug"]: r["status"] for r in rows(ws, "SELECT slug, status FROM goals")} == {
        a["slug"]: "active", b["slug"]: "active", "goal-2": "deleted"}
    _write(ws, "2027", "# Year plan\n\nCategory: Other\n")
    rc, out, _ = rubyctl(ws, "import", "--json", home=tmp_path)
    g = next(x for x in json.loads(out)["goals"] if x["slug"] == "2027")
    assert (g["result"], g["code"]) == ("skip", "bad_slug")


# ---------------------------------------------------------------- S3: today before noon is not the future

def test_r2_s3_at_today_before_noon_is_accepted_and_dates_compare_locally(ws):
    a = fund(ws)["goal"]["slug"]
    e = ok(ws, "progress", "--goal", a, "--text", "Weighed in", "--at", "2026-12-12", "--provenance", "told")
    assert e["entries"][0]["at"] == "2026-12-12T15:00:00+00:00"                 # today = now (10:00 ET)
    late = et(2026, 12, 12, 23, 30)                                             # 04:30 UTC on the 13th
    e = ok(ws, "progress", "--goal", a, "--text", "Late walk", "--at", "2026-12-12", "--provenance", "told", now=late)
    assert e["entries"][0]["at"] == "2026-12-13T04:30:00+00:00"
    assert refused(ws, "progress", "--goal", a, "--text", "x", "--at", "2026-12-13", "--provenance", "told",
                   now=late) == "at_future"


def test_r2_s3_import_log_line_dated_today_is_imported(ws, tmp_path):
    _write(ws, "walk-daily", "# Walk daily\n\nCategory: Health\n", "- 2026-12-12: Walked this morning.\n")
    rc, out, _ = rubyctl(ws, "import", "--json", home=tmp_path)
    g = json.loads(out)["goals"][0]
    assert (g["result"], g["entries"], g["problems"]) == ("import", 1, [])
    rubyctl(ws, "import", "--apply", home=tmp_path)
    assert rows(ws, "SELECT at FROM goal_entries") == [{"at": "2026-12-12T15:00:00+00:00"}]   # today = now


# ---------------------------------------------------------------- S4: the chat entry runs under the Mac's python3

def _runtime_pep604(path):
    """Line numbers of ``X | Y`` annotations evaluated at definition time (a TypeError before Python 3.10)."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    if any(isinstance(n, ast.ImportFrom) and n.module == "__future__" and any(a.name == "annotations" for a in n.names)
           for n in tree.body):
        return []

    def bitor(node):
        return node is not None and any(isinstance(x, ast.BinOp) and isinstance(x.op, ast.BitOr)
                                        for x in ast.walk(node))
    bad = []
    for n in ast.walk(tree):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            a = n.args
            anns = [x.annotation for x in a.posonlyargs + a.args + a.kwonlyargs + [a.vararg, a.kwarg] if x is not None]
            if any(bitor(x) for x in anns + [n.returns]):
                bad.append(n.lineno)
        elif isinstance(n, (ast.Module, ast.ClassDef)):
            bad += [s.lineno for s in n.body if isinstance(s, ast.AnnAssign) and bitor(s.annotation)]
    return bad


def test_r2_s4_no_definition_time_pep604_in_the_chat_entry_import_closure():
    code = ("import json, sys; sys.path.insert(0, sys.argv[1]); import ruby_goals; "
            "print(json.dumps(sorted({m.__file__ for m in list(sys.modules.values()) "
            "if (getattr(m, '__file__', None) or '').startswith(sys.argv[1])})))")
    p = subprocess.run([sys.executable, "-I", "-B", "-c", code, str(REPO)], capture_output=True, text=True, timeout=60)
    files = [Path(f) for f in json.loads(p.stdout)]
    assert REPO / "ruby_goals.py" in files and REPO / "ruby" / "goals.py" in files
    assert {str(f.relative_to(REPO)): _runtime_pep604(f) for f in files if _runtime_pep604(f)} == {}


@pytest.mark.skipif(not PY39.exists(), reason="no /usr/bin/python3 on this host")
def test_r2_s4_ruby_goals_runs_under_usr_bin_python3(ws):
    env = {"PATH": "/usr/bin:/bin", "RUBY_DATA": str(ws), "RUBY_NOW": NOW.isoformat(), "LANG": "C"}

    def run(*args):
        p = subprocess.run([str(PY39), "-I", "-B", str(REPO / "ruby_goals.py"), *args], capture_output=True,
                           text=True, env=env, timeout=60)
        assert p.stderr == "" and p.returncode == 0, p.stderr[-400:]
        out = json.loads(p.stdout)
        assert out["ok"] is True, out
        return out
    g = run("create", "--title", "Walk 8k steps", "--category", "health", "--milestone", "First week@2026-12-19",
            "--provenance", "told")["goal"]
    run("progress", "--goal", g["slug"], "--text", "Walked 9k", "--at", "2026-12-11T07:30:00-05:00",
        "--provenance", "told")
    run("note", "--goal", g["slug"], "--text", "Mornings work best.", "--provenance", "inferred")
    run("milestone-done", "--goal", g["slug"], "--milestone", str(g["milestones"][0]["id"]), "--provenance", "told")
    assert [x["slug"] for x in run("list")["goals"]] == [g["slug"]]
    assert run("show", "--goal", g["slug"])["goal"]["entries"][0]["text"] == "Walked 9k"
    run("complete", "--goal", g["slug"], "--provenance", "told")


# ---------------------------------------------------------------- S5: import discloses user-confirmed state and dates

def test_r2_s5_import_discloses_p0_done_and_completed_and_import_dates(ws, tmp_path):
    p0(ws)
    _write(ws, "paint-the-fence", "# Paint the fence\n\nCategory: Other\nStatus: completed\n\n## Milestones\n"
                                  "- [x] Buy paint\n")
    rc, out, _ = rubyctl(ws, "import", home=tmp_path)
    assert "dated at import" in out and "Buy paint" in out and "Open a separate savings account" in out
    rubyctl(ws, "import", "--apply", home=tmp_path)
    ev = {r["slug"]: json.loads(r["detail"]) for r in rows(
        ws, "SELECT g.slug, e.detail FROM goal_events e JOIN goals g ON g.id = e.goal_id WHERE e.kind = 'imported'")}
    assert ev["emergency-fund"] == {"entries": 3, "milestones": 3, "done_in_p0": 1, "completed_in_p0": False,
                                    "dates": "import_time"}
    assert ev["paint-the-fence"] == {"entries": 0, "milestones": 1, "done_in_p0": 1, "completed_in_p0": True,
                                     "dates": "import_time"}


# ---------------------------------------------------------------- S6: local_only / pointer_only titles count as WORK

def test_r2_s6_local_only_and_pointer_only_titles_refused_in_text_refs_still_allowed(ws):
    lo = {"lane": "personal", "local_only": True, "source": "todoist", "ref": "todoist:lo1",
          "fetched_at": NOW.isoformat(), "title": "Private local only matter"}
    po = {"lane": "personal", "pointer_only": True, "source": "todoist", "ref": "todoist:po1",
          "fetched_at": NOW.isoformat(), "title": "Pointer only personal matter"}
    snapshot(ws, [lo, po])
    slug = fund(ws)["goal"]["slug"]
    for t in ("about the private local only matter", "about the pointer only personal matter"):
        assert refused(ws, "progress", "--goal", slug, "--text", t, "--provenance", "told") == "work_text"
    for ref in ("todoist:lo1", "todoist:po1"):                                  # a pointer stays a pointer
        assert ok(ws, "progress", "--goal", slug, "--text", "Done", "--ref", ref,
                  "--provenance", "told")["entries"][0]["ref"] == ref


# ---------------------------------------------------------------- S7: pin the rules the brief claims (mutants M01-M16)

def test_r2_s7_laneless_record_counts_as_work_for_text_and_refs(ws):                  # M01, M02
    snapshot(ws, [{"source": "todoist", "ref": "todoist:nolane", "fetched_at": NOW.isoformat(),
                   "title": "Laneless secret project"}])
    slug = fund(ws)["goal"]["slug"]
    assert refused(ws, "progress", "--goal", slug, "--text", "worked on laneless secret project",
                   "--provenance", "told") == "work_text"
    assert refused(ws, "progress", "--goal", slug, "--text", "x", "--ref", "todoist:nolane",
                   "--provenance", "told") == "work_ref"


def test_r2_s7_failed_first_write_rolls_back_tables_and_page(ws):                    # M03
    from ruby import goals
    conn = store.open_existing(ws)
    try:
        with pytest.raises(sqlite3.OperationalError):
            goals.create(_ctx(ws, _FailNth(conn, "INSERT INTO goal_events")), title="Will fail", category="other",
                         milestones=["one", "two"])
        assert not set(TABLES) & tables(ws) and not (ws / "goals" / "will-fail" / "GOAL.md").exists()
        g = goals.create(_ctx(ws, conn), title="Goal one", category="other")["goal"]
        page = ws / g["notes_path"]
        before = page.read_bytes()
        with pytest.raises(sqlite3.OperationalError):
            goals.note(_ctx(ws, _FailNth(conn, "INSERT INTO goal_events")), g["slug"], text="a line",
                       provenance="told")
        assert page.read_bytes() == before
    finally:
        conn.close()


def test_r2_s7_two_goal_progress_is_one_transaction(ws):                             # M14
    from ruby import goals
    a = fund(ws)["goal"]["slug"]
    b = ok(ws, "create", "--title", "Cook at home more", "--category", "health", "--provenance", "told")["goal"]["slug"]
    conn = store.open_existing(ws)
    try:
        with pytest.raises(sqlite3.OperationalError):
            goals.progress(_ctx(ws, _FailNth(conn, "INSERT INTO goal_entries", 2)), [a, b], text="both",
                           provenance="told")
    finally:
        conn.close()
    assert rows(ws, "SELECT count(*) AS n FROM goal_entries") == [{"n": 0}]


def test_r2_s7_update_title_and_why_checked_for_work_text(ws):                       # M05
    snapshot(ws, [WORK_MAIL])
    slug = fund(ws)["goal"]["slug"]
    assert refused(ws, "update", "--goal", slug, "--title", WORK_SUBJECT, "--provenance", "told") == "work_text"
    assert refused(ws, "update", "--goal", slug, "--why", "because of the " + WORK_SUBJECT,
                   "--provenance", "told") == "work_text"


def test_r2_s7_import_log_line_with_work_text_refused(ws, tmp_path):                 # M06
    snapshot(ws, [WORK_MAIL])
    _write(ws, "walk-daily", "# Walk daily\n\nCategory: Health\n",
           "- 2026-12-11 (told): Walked.\n- 2026-12-11 (told): " + WORK_TEXT + "\n")
    rc, out, _ = rubyctl(ws, "import", "--json", home=tmp_path)
    g = json.loads(out)["goals"][0]
    assert (g["result"], g["entries"], g["problems"]) == ("import", 1, [{"line": 2, "code": "work_text"}])


def test_r2_s7_symlinked_goal_md_refused_target_untouched(ws, tmp_path):            # M07
    target = tmp_path / "elsewhere.md"
    target.write_text("not Ruby's\n")
    (ws / "goals" / "linked-page").mkdir(parents=True)
    (ws / "goals" / "linked-page" / "GOAL.md").symlink_to(target)
    assert refused(ws, "create", "--title", "Linked page", "--category", "other", "--provenance", "told") \
        == "unsafe_path"
    assert target.read_text() == "not Ruby's\n"


def test_r2_s7_import_subgoal_of_completed_parent_refused(ws, tmp_path):           # M15
    _write(ws, "run-a-10k", "# Run a 10k\n\nCategory: Health\nStatus: completed\n")
    _write(ws, "hill-repeats", "# Hill repeats\n\nCategory: Health\nParent: run-a-10k\n")
    rc, out, _ = rubyctl(ws, "import", "--json", home=tmp_path)
    plan = {g["slug"]: g for g in json.loads(out)["goals"]}
    assert (plan["hill-repeats"]["result"], plan["hill-repeats"]["code"]) == ("skip", "no_parent")


def test_r2_s7_import_keeps_a_declared_business_lane(ws, tmp_path):                    # B3, M17
    _write(ws, "side-project", "# Ship the side project\n\nCategory: Career\n\n## Details\nLane: Business\n")
    rc, out, _ = rubyctl(ws, "import", "--apply", "--json", home=tmp_path)
    assert rc == 0 and rows(ws, "SELECT slug, lane FROM goals") == [{"slug": "side-project", "lane": "business"}]


def test_r2_s7_symlinked_controls_dir_and_oversize_switch_refused(data_dir, tmp_path):  # M16
    store.open_store(data_dir).close()
    real = tmp_path / "real-controls"
    real.mkdir()
    (real / "goals.json").write_text(json.dumps({"schema": "ruby-goals/v1", "mode": "on"}))
    (data_dir / "controls").symlink_to(real)
    assert refused(data_dir, "list") == "goals_config"
    (data_dir / "controls").unlink()
    (data_dir / "controls").mkdir()
    (data_dir / "controls" / "goals.json").write_text(
        json.dumps({"schema": "ruby-goals/v1", "mode": "on"}) + " " * 5000)
    assert refused(data_dir, "list") == "goals_config"


# ---------------------------------------------------------------- S8: show caps the notes page

def test_r2_s8_show_caps_the_notes_it_returns(ws):
    from ruby import goals
    g = fund(ws)["goal"]
    small = ok(ws, "show", "--goal", g["slug"])["goal"]
    assert small["notes_truncated"] is False and small["notes_chars"] == len(small["notes"])
    page = ws / g["notes_path"]
    page.write_bytes(page.read_bytes() + b"y" * 300_000)
    out = ok(ws, "show", "--goal", g["slug"])
    s = out["goal"]
    assert len(s["notes"]) == goals.SHOW_NOTES_MAX and s["notes_truncated"] is True
    assert s["notes_chars"] == len(page.read_bytes().decode("utf-8"))
    assert any(f"first {goals.SHOW_NOTES_MAX} of {s['notes_chars']} characters" in ln for ln in out["lines"])


# ---------------------------------------------------------------- notes N4-N8, N11 (cheap fixes)

def test_r2_n4_refused_note_writes_nothing(ws):
    g = fund(ws)["goal"]
    page = ws / g["notes_path"]
    page.write_text(page.read_text() + "z" * 8000)                              # an outside edit past the cap
    n0 = rows(ws, "SELECT count(*) AS n FROM goal_events")[0]["n"]
    assert refused(ws, "note", "--goal", g["slug"], "--text", "one more", "--provenance", "told") == "notes_full"
    assert rows(ws, "SELECT count(*) AS n FROM goal_events")[0]["n"] == n0
    assert ok(ws, "show", "--goal", g["slug"])["goal"]["notes_changed_outside"] is True  # logged on the next look


def test_r2_n5_page_that_is_not_utf8_is_never_rewritten(ws):
    g = fund(ws)["goal"]
    page = ws / g["notes_path"]
    page.write_bytes(page.read_bytes() + b"bytes \xff\xfe kept\r\n")
    before = page.read_bytes()
    assert refused(ws, "note", "--goal", g["slug"], "--text", "x", "--provenance", "told") == "notes_encoding"
    assert page.read_bytes() == before


def test_r2_n6_one_unsafe_page_does_not_break_the_list(ws, tmp_path):
    a = fund(ws)["goal"]
    b = ok(ws, "create", "--title", "Cook at home more", "--category", "health", "--provenance", "told")["goal"]
    target = tmp_path / "t.md"
    target.write_text("x\n")
    (ws / a["notes_path"]).unlink()
    (ws / a["notes_path"]).symlink_to(target)
    lst = {g["slug"]: g for g in ok(ws, "list")["goals"]}
    assert set(lst) == {a["slug"], b["slug"]}
    assert lst[a["slug"]]["notes_unsafe"] is True and lst[b["slug"]]["notes_unsafe"] is False
    assert refused(ws, "show", "--goal", a["slug"]) == "unsafe_path"


def test_r2_n7_failed_create_leaves_no_empty_goal_folder(ws):
    from ruby import goals
    conn = store.open_existing(ws)
    try:
        with pytest.raises(sqlite3.OperationalError):
            goals.create(_ctx(ws, _FailNth(conn, "INSERT INTO goal_events")), title="Will fail", category="other")
    finally:
        conn.close()
    assert not (ws / "goals" / "will-fail").exists()


@pytest.mark.parametrize("args,code", [
    (("progress", "--text", "a\x1b[31mred"), "bad_text"),
    (("note", "--text", "bell\x07"), "bad_text"),
    (("milestone-add", "--title", "esc\x1b"), "bad_text"),
    (("update", "--why", "why\x1b[2J"), "bad_why"),
])
def test_r2_n8_control_characters_refused_in_entry_why_and_milestone_text(ws, args, code):
    slug = fund(ws)["goal"]["slug"]
    assert refused(ws, args[0], "--goal", slug, *args[1:], "--provenance", "told") == code


def test_r2_n11_create_does_not_adopt_a_page_that_declares_the_work_lane(ws):
    _write(ws, "finish-the-migration", "# Finish the migration\n\nLane: work\n")
    assert refused(ws, "create", "--title", "Finish the migration", "--category", "career",
                   "--provenance", "told") == "work_lane"
    assert not set(TABLES) & tables(ws)

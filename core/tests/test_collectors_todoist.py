"""Todoist collector (REST API v1, v2 fallback): window, project->lane, priority, failures; token never leaks."""
from __future__ import annotations

import json

from collector_helpers import NOW, FakeHTTP, load
from ruby.collectors import base, todoist

CFG = {"projects": {"Biz Example": "business", "Work Example": "work"}, "unmapped_lane": "personal", "horizon_h": 48}
ENV = {"TODOIST_API_KEY": "tok-SECRET-123"}
V1 = "https://api.todoist.com/api/v1/"


def routes_v1():
    return {V1 + "projects": (200, load("todoist_v1_projects.json")),
            V1 + "tasks/filter": (200, load("todoist_v1_tasks.json"))}


def run(routes=None, env=ENV, cfg=CFG):
    http = FakeHTTP(routes if routes is not None else routes_v1())
    return todoist.collect(cfg, NOW, http=http, env=env), http


def recs(res):
    return {r["title"]: r for r in res.records}


def test_window_overdue_today_next_48h():
    res, http = run()
    assert set(recs(res)) == {"Buy printer paper", "Send invoice", "Review audit checklist"}
    assert res.coverage == {"source": "todoist", "ok": True, "error": None, "n": 3}
    r = recs(res)
    assert r["Buy printer paper"]["overdue"] is True and r["Buy printer paper"]["due"] == "2026-11-21"
    assert r["Send invoice"]["due"] == "2026-11-23T15:00:00-05:00" and r["Send invoice"]["due_has_time"] is True
    assert r["Review audit checklist"]["due"] == "2026-11-24T09:00:00-05:00"


def test_project_lane_mapping_and_work_fields():
    r = recs(run()[0])
    assert r["Buy printer paper"]["lane"] == "personal" and r["Send invoice"]["lane"] == "business"
    work = r["Review audit checklist"]
    assert work["lane"] == "work" and "project" not in work
    assert r["Send invoice"]["project"] == "Biz Example"


def test_priority_mapping_and_no_description():
    r = recs(run()[0])
    assert r["Send invoice"]["priority"] == "p1" and r["Buy printer paper"]["priority"] == "p4"
    assert all("description" not in x for x in r.values())
    assert all(x["ref"].startswith("todoist:") and x["source"] == "todoist" for x in r.values())


def test_token_sent_as_bearer_and_never_in_records():
    res, http = run()
    assert all(h.get("Authorization") == "Bearer tok-SECRET-123" for _, h in http.calls)
    assert "SECRET" not in json.dumps(res.records) and "SECRET" not in json.dumps(res.coverage)


def test_v2_fallback_when_v1_gone():
    routes = {V1: (410, {"error": "gone"}),
              "https://api.todoist.com/rest/v2/projects": (200, load("todoist_v1_projects.json")["results"]),
              "https://api.todoist.com/rest/v2/tasks": (200, load("todoist_v1_tasks.json")["results"])}
    res, http = run(routes=routes)
    assert res.coverage["ok"] is True and res.coverage["n"] == 3
    assert any("/rest/v2/tasks" in u for u, _ in http.calls)


def test_missing_key_and_http_errors():
    res, http = run(env={})
    assert res.coverage == {"source": "todoist", "ok": False, "error": "no_api_key", "n": 0} and http.calls == []
    res, _ = run(routes={V1: (401, {"error": "unauthorized"})})
    assert res.coverage["ok"] is False and res.coverage["error"] == "http_401"
    res, _ = run(routes={V1: OSError("dns")})
    assert res.coverage["ok"] is False and res.coverage["error"] == "OSError"


def test_env_value_falls_back_to_profile_env_file(tmp_path):
    f = tmp_path / ".env"
    f.write_text("# comment\nOTHER=1\nTODOIST_API_KEY=\"from-file\"\n")
    assert base.env_value("TODOIST_API_KEY", env={}, env_file=f) == "from-file"
    assert base.env_value("TODOIST_API_KEY", env={"TODOIST_API_KEY": "from-env"}, env_file=f) == "from-env"
    assert base.env_value("MISSING", env={}, env_file=f) is None


# ---- S18 FR06: deadline normalisation (public API v1 task view: ``deadline`` is required, ``null`` = none, else
# ``{"date": "YYYY-MM-DD", "lang": ...}``; a raw ``string``-only or any other shape is NOT a known deadline) -----------

def _task(tid, **over):
    t = {"id": tid, "project_id": "6Jf8VQXxpwv56VQ7", "content": f"Synthetic {tid}", "description": "",
         "priority": 1, "labels": [], "updated_at": "2026-11-20T10:00:00Z",
         "due": {"date": "2026-11-23", "is_recurring": False, "string": "today", "lang": "en", "timezone": None}}
    t.update(over)
    return t


def _run_tasks(tasks):
    routes = {V1 + "projects": (200, load("todoist_v1_projects.json")),
              V1 + "tasks/filter": (200, {"results": tasks, "next_cursor": None})}
    return {r["ref"]: r for r in run(routes=routes)[0].records}


def test_deadline_date_null_and_fail_closed_shapes():
    absent = _task("d0")
    absent.pop("deadline", None)
    got = _run_tasks([
        _task("d1", deadline={"date": "2026-11-25", "lang": "en"}),
        _task("d2", deadline=None),
        absent,
        _task("d3", deadline={"string": "next friday", "lang": "en"}),          # raw, unresolved
        _task("d4", deadline={"date": "2026-11-25T17:00:00", "lang": "en"}),    # deadlines carry no time
        _task("d5", deadline={"date": "2026-02-30"}),                           # not a calendar date
        _task("d6", deadline={"date": "2026-11-25", "time": "17:00"}),          # unknown key
        _task("d7", deadline="2026-11-25"),                                     # not the documented object
        _task("d8", deadline={"date": 20261125}),
    ])
    assert (got["todoist:d1"]["deadline"], got["todoist:d1"]["deadline_state"]) == ("2026-11-25", "date")
    assert (got["todoist:d2"]["deadline"], got["todoist:d2"]["deadline_state"]) == (None, "none")
    for tid in ("d0", "d3", "d4", "d5", "d6", "d7", "d8"):
        r = got[f"todoist:{tid}"]
        assert (r["deadline"], r["deadline_state"]) == (None, "unknown"), (tid, r)


def test_deadline_not_kept_on_work_lane_and_fp_unchanged():
    from ruby.hands import protocol
    work = _task("u1", project_id="6Jf8VQXxpwv56VQ9", deadline={"date": "2026-11-25", "lang": "en"})
    plain = _task("p1", deadline={"date": "2026-11-25", "lang": "en"})
    got = _run_tasks([work, plain])
    assert "deadline" not in got["todoist:u1"] and "deadline_state" not in got["todoist:u1"]
    assert got["todoist:p1"]["fp"] == protocol.fingerprint(plain)   # hands' drift fingerprint is unchanged


def test_parse_deadline_unit():
    pd = todoist.parse_deadline
    assert pd({"deadline": {"date": "2026-11-25", "lang": None}}) == ("date", "2026-11-25")
    assert pd({"deadline": None}) == ("none", None)
    assert pd({}) == ("unknown", None)
    assert pd({"deadline": {"date": " 2026-11-25"}}) == ("unknown", None)
    assert pd({"deadline": {"date": "2026-11-25", "lang": 5}}) == ("unknown", None)

"""Ruby Controls v5 bridge (``ruby_controls_goals.py``): Goals through Ruby's own Slice 1 code with preview/digest/
revision, Steering CAS + secret/WORK refusals, read-only Ideas/Activity. Synthetic data only; the real entry runs as
a subprocess with a synthetic ``HERMES_HOME`` (profile ``ruby``)."""
from __future__ import annotations

import hashlib
import json
import subprocess
from child_env import bridge_env
import sys

import pytest

from conftest import REPO
from ruby import store

NOW = "2026-12-12T15:00:00+00:00"


@pytest.fixture
def home(tmp_path):
    h = tmp_path / "profiles" / "ruby"
    ws = h / "workspace"
    (ws / "controls").mkdir(parents=True)
    store.open_store(ws).close()
    (ws / "controls" / "goals.json").write_text('{"schema": "ruby-goals/v1", "mode": "on"}')
    return h


def call(home, cmd, payload=None):
    env = {"HERMES_HOME": str(home), "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "RUBY_NOW": NOW}
    p = subprocess.run([sys.executable, "-I", "-B", str(REPO / "ruby_controls_goals.py"), cmd],
                       input=json.dumps(payload or {}), capture_output=True, text=True, env=bridge_env(env), timeout=60)
    assert p.returncode == 0 and p.stderr == "", p.stderr
    return json.loads(p.stdout)


def save_goal(home, op):
    pv = call(home, "goals_preview", {"op": op})
    assert pv["ok"], pv
    return call(home, "goals_save", {"op": op, "digest": pv["digest"], "base_revision": pv["revision"]})


def test_contract_pinned_and_shipped():
    doc = (REPO / "docs" / "design" / "controls-contract-v5.md").read_bytes()
    import ruby_controls_goals as m
    assert hashlib.sha256(doc).hexdigest() == m.CONTRACT_V5_SHA256
    import rubyctl
    assert "ruby_controls_goals.py" in rubyctl.sources()


def test_goal_lifecycle_through_ruby(home):
    r = save_goal(home, {"op": "create", "title": "Run a 10k", "category": "health", "target": "2027-05-01"})
    assert r["ok"] and r["goal"] == "run-a-10k" and r["revision"] == 1
    assert save_goal(home, {"op": "milestone_add", "goal": "run-a-10k", "title": "Run 5k twice"})["ok"]
    assert save_goal(home, {"op": "progress", "goal": "run-a-10k", "text": "Ran 4 km today"})["ok"]
    assert save_goal(home, {"op": "update", "goal": "run-a-10k", "momentum": "on_track"})["ok"]
    assert save_goal(home, {"op": "milestone_done", "goal": "run-a-10k", "milestone": "1"})["ok"]
    g = call(home, "goals_show", {"goal": "run-a-10k"})["goal"]
    assert g["momentum"] == "on_track" and g["milestones"][0]["done_at"] and g["entries"][0]["provenance"] == "told"
    assert g["entries"][0]["source"] == "controls"
    assert save_goal(home, {"op": "complete", "goal": "run-a-10k"})["ok"]
    st = call(home, "status")
    assert st["goals"]["completed"] == 1 and st["goals"]["active"] == 0


def test_stale_digest_and_unknown_fields_refused(home):
    op = {"op": "create", "title": "Save 1000", "category": "finance"}
    pv = call(home, "goals_preview", {"op": op})
    assert call(home, "goals_save", {"op": {**op, "title": "Other"}, "digest": pv["digest"],
                                     "base_revision": pv["revision"]})["code"] == "digest_mismatch"
    save_goal(home, {"op": "create", "title": "Read books", "category": "interests"})
    r = call(home, "goals_save", {"op": op, "digest": pv["digest"], "base_revision": pv["revision"]})
    assert r["code"] == "stale_revision" and r["current_revision"] == 1
    assert call(home, "goals_preview", {"op": {**op, "lane": "work"}})["code"] == "invalid:field"
    assert call(home, "goals_preview", {"op": {"op": "reopen", "goal": "x"}})["code"] == "invalid:op"
    assert call(home, "goals_preview", {"op": {"op": "create", "title": "x", "category": "work"}})["code"] == "bad_category"


def test_goals_off_reads_but_refuses_writes(home):
    save_goal(home, {"op": "create", "title": "Walk daily", "category": "health"})
    (home / "workspace" / "controls" / "goals.json").write_text('{"schema": "ruby-goals/v1", "mode": "off"}')
    st = call(home, "status")["goals"]
    assert st["switch"] == "off" and not st["writable"] and st["goals"][0]["slug"] == "walk-daily"
    assert call(home, "goals_preview", {"op": {"op": "complete", "goal": "walk-daily"}})["code"] == "goals_off"
    pv_like = {"op": {"op": "complete", "goal": "walk-daily"}, "digest": "0" * 64, "base_revision": 1}
    assert call(home, "goals_save", pv_like)["code"] in ("digest_mismatch", "goals_off")


def test_delete_preview_names_subgoals(home):
    save_goal(home, {"op": "create", "title": "Fitness", "category": "health"})
    save_goal(home, {"op": "create", "title": "Stretch", "category": "health", "parent": "fitness"})
    pv = call(home, "goals_preview", {"op": {"op": "delete", "goal": "fitness"}})
    assert "stretch" in pv["effects"][0] and "none" in pv["effects"][1]
    assert call(home, "goals_save", {"op": {"op": "delete", "goal": "fitness"}, "digest": pv["digest"],
                                     "base_revision": pv["revision"]})["ok"]
    assert call(home, "status")["goals"]["goals"] == []


def test_wrong_profile_refused(tmp_path):
    h = tmp_path / "profiles" / "assistant"
    (h / "workspace").mkdir(parents=True)
    assert call(h, "status")["code"] == "wrong_profile"


def test_steering_cas_secret_and_save(home):
    st = call(home, "status")["steering"]
    assert st["ok"] and not st["exists"] and st["sha"] == "absent"
    text = "## Tell me about\nRunning progress\n## Never tell me about\nSports scores\n"
    pv = call(home, "steering_preview", {"text": text})
    r = call(home, "steering_save", {"text": text, "digest": pv["digest"], "base_sha": pv["base_sha"]})
    assert r["ok"] and (home / "workspace" / "PROACTIVE_PREFERENCES.md").read_text() == text
    again = call(home, "steering_save", {"text": text, "digest": pv["digest"], "base_sha": pv["base_sha"]})
    assert again["code"] == "stale_revision"
    secret = "api key: sk-" + "Zq8" * 12
    assert call(home, "steering_preview", {"text": secret})["code"] == "steering_secret"
    assert call(home, "steering_preview", {"text": "x" * 4001})["code"] == "invalid:steering"
    assert call(home, "steering_preview", {"text": "bell\x07"})["code"] == "invalid:steering"


def test_steering_symlink_refused(home, tmp_path):
    other = tmp_path / "elsewhere.md"
    other.write_text("outside")
    (home / "workspace" / "PROACTIVE_PREFERENCES.md").symlink_to(other)
    assert call(home, "status")["steering"]["code"] == "unsafe_path"
    assert call(home, "steering_preview", {"text": "hi"})["code"] == "unsafe_path"
    assert other.read_text() == "outside"


def test_activity_reads_cron_codes_only_and_ideas_never_install(home):
    (home / "cron").mkdir()
    jobs = [{"name": "Ruby tick", "last_status": "ok", "failure_streak": 0, "last_run_at": NOW},
            {"name": "[ruby-p0] Inbox triage", "last_status": "error", "failure_streak": 2,
             "last_error": "Traceback: private detail /Users/someone/secret"},
            {"name": "Ruby digest", "state": "paused", "paused_at": NOW}]
    (home / "cron" / "jobs.json").write_text(json.dumps({"jobs": jobs}))
    before = (home / "cron" / "jobs.json").read_bytes()
    st = call(home, "status")
    a = st["activity"]
    assert [j["state"] for j in a["cron"]["jobs"]] == ["ok", "failed", "paused"]
    assert a["red_jobs"] == ["[ruby-p0] Inbox triage"] and a["alerts"] == 1
    assert "private detail" not in json.dumps(st) and "Traceback" not in json.dumps(st)
    assert st["ideas"]["installed"][0]["name"] == "[ruby-p0] Inbox triage"
    # v5-ideas addendum: a card is "routine" only when Ruby's Ideas engine names it as a capability (status itself
    # never schedules anything); every other card stays chat-only.
    caps = st["ideas"].get("capabilities") or {}
    assert all(i["availability"] == ("routine" if i["id"] in caps else "chat_only") for i in st["ideas"]["catalog"])
    assert (home / "cron" / "jobs.json").read_bytes() == before


def test_status_is_read_only_on_store(home):
    db = store.db_path(home / "workspace")
    before = hashlib.sha256(db.read_bytes()).hexdigest()
    call(home, "status")
    assert hashlib.sha256(db.read_bytes()).hexdigest() == before

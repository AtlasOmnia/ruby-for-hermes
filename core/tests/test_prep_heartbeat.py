"""PLAN-R3 F4: lookups are offered only while the prep worker is actually running (``ruby.prep.heartbeat``).

``prepctl install`` creates the poll job PAUSED, so the manifest and the queue folders alone ("installed") must not
turn lookups on: Ruby also needs the worker's heartbeat, written by ``scripts/ruby_prep.py`` on every poll, to be
fresh (``collect.HEARTBEAT_MAX_AGE``). Every queue, profile and record here is invented and lives under tmp_path;
no network, no model, no real worker run.
"""
from __future__ import annotations

import json
import os
import runpy
import subprocess
from contextlib import closing
from datetime import datetime, timedelta, timezone

import pytest

from acting_helpers import T0
from child_env import WINDOWS, privacy_gaps
from conftest import REPO
from judge_helpers import collectors, decision, make_router, ready_script
from send_helpers import FakeTelegram
from test_event_lookup import CHAT, MANIFEST, OTHER, PARAMS, VARIANT_LINE, body, delivered, files, go, item, offer, \
    q, system, world  # noqa: F401 -- ``world``: the installed (invented) prep profile fixture
from ruby import store, tick
from ruby.prep import collect as pc, heartbeat as hb, protocol as pp

PLAIN_LINE = "Ruby judgment prompt judge-v8+day_suggestion\n"


def tick_at(records, *docs, now=T0):
    """One real tick with the fake model; unlike ``test_event_lookup.run`` it writes no heartbeat."""
    r, transport, c = make_router(ready_script(*docs))
    tg = FakeTelegram()
    row = tick.run(now=now, collectors=collectors({"todoist": records}), judge_router=r, clock=c.monotonic,
                   transport=tg)
    return row, tg, transport


def lookup_variant(transport) -> bool:
    return system(transport).startswith(VARIANT_LINE) and "event_lookup" in json.dumps(
        body(transport)["response_format"])


def doubt(root, case):
    """Put the heartbeat into one 'not running' state for a tick or a reply at T0."""
    path = root / hb.NAME
    if case == "missing":
        return
    if case == "stale":
        assert hb.write(root, T0 - pc.HEARTBEAT_MAX_AGE - timedelta(seconds=1))
    elif case == "future":
        assert hb.write(root, T0 + timedelta(hours=1))
    elif case == "malformed":
        path.write_text("not a time", encoding="utf-8")
    elif case == "naive":
        path.write_text(T0.replace(tzinfo=None).isoformat(), encoding="utf-8")
    elif case == "oversized":
        path.write_text(T0.isoformat() + " " * hb.MAX_BYTES, encoding="utf-8")
    elif case == "symlink":
        real = root.parent / "elsewhere"
        assert hb.write(root.parent, T0)
        os.rename(root.parent / hb.NAME, real)
        path.symlink_to(real)
    elif case == "directory":
        path.mkdir()
    elif case == "unreadable":
        assert hb.write(root, T0)
        if WINDOWS:      # mode bits do not stop reading there; an entry denying "read data" to everyone does
            tool = os.path.join(os.environ["SYSTEMROOT"], "System32", "icacls.exe")
            subprocess.run([tool, str(path), "/deny", "*S-1-1-0:(RD)"], check=True, capture_output=True, timeout=30)
        else:
            path.chmod(0)


DOUBTS = ("missing", "stale", "future", "malformed", "naive", "oversized", "symlink", "directory", "unreadable")


# ---------------------------------------------------------------- the heartbeat file

def test_the_heartbeat_holds_only_a_timestamp_written_atomically_and_privately(tmp_path):
    root = tmp_path / "queue"
    root.mkdir()
    assert hb.write(root, T0) is True
    path = root / hb.NAME
    assert path.read_text(encoding="ascii") == T0.astimezone(timezone.utc).isoformat()
    assert privacy_gaps(path, 0o600) == []
    assert sorted(p.name for p in root.iterdir()) == [hb.NAME]             # no temp file left behind
    assert hb.fresh(root, T0 + pc.HEARTBEAT_MAX_AGE, pc.HEARTBEAT_MAX_AGE) is True
    assert hb.fresh(root, T0 + pc.HEARTBEAT_MAX_AGE + timedelta(seconds=1), pc.HEARTBEAT_MAX_AGE) is False
    assert hb.fresh(root, T0.replace(tzinfo=None), pc.HEARTBEAT_MAX_AGE) is False


def test_write_never_creates_the_queue_and_refuses_a_symlinked_queue_or_a_naive_time(tmp_path):
    assert hb.write(tmp_path / "absent", T0) is False and not (tmp_path / "absent").exists()
    (tmp_path / "real").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "real")
    assert hb.write(tmp_path / "link", T0) is False and list((tmp_path / "real").iterdir()) == []
    assert hb.write(tmp_path / "real", T0.replace(tzinfo=None)) is False and list((tmp_path / "real").iterdir()) == []


@pytest.mark.parametrize("case", DOUBTS)
def test_any_doubt_about_the_heartbeat_means_not_running(tmp_path, case):
    root = tmp_path / "queue"
    root.mkdir()
    doubt(root, case)
    assert hb.fresh(root, T0, pc.HEARTBEAT_MAX_AGE) is False


def test_max_age_is_one_constant_derived_from_the_every_minute_poll_schedule():
    spec = json.loads((REPO / "jobs" / "prep.json").read_text(encoding="utf-8"))
    assert [j["schedule"] for j in spec["jobs"]] == ["* 8-22 * * *"]      # every minute during 08:00-22:59
    assert pc.HEARTBEAT_MAX_AGE == timedelta(minutes=10)


def test_the_heartbeat_module_is_standard_library_only():
    import ast
    tree = ast.parse((REPO / "ruby" / "prep" / "heartbeat.py").read_text(encoding="utf-8"))
    mods = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    mods |= {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.level == 0}
    assert not any(isinstance(n, ast.ImportFrom) and n.level for n in ast.walk(tree))
    assert mods <= {"__future__", "os", "secrets", "stat", "datetime", "pathlib"}


# ---------------------------------------------------------------- the worker entry writes it on every poll

def test_the_worker_entry_writes_the_heartbeat_before_the_pipeline_runs(tmp_path, monkeypatch):
    from ruby.prep import worker
    work = tmp_path / "ruby-prep" / "workspace"
    (work / "queue").mkdir(parents=True)
    (work / worker.CONFIG_FILE).write_text(json.dumps({
        "grant_source": {"chat_id": "12345", "user_ids": ["777"]},
        "model": {"base_url": "http://127.0.0.1:1", "model": "m"}}))
    monkeypatch.setenv("PREP_DATA", str(work))
    seen = []

    def main():                                       # stands in for the pipeline: it sees the heartbeat already
        seen.append(hb.fresh(work / "queue", datetime.now(timezone.utc), pc.HEARTBEAT_MAX_AGE))
        return 0

    monkeypatch.setattr(worker, "main", main)
    with pytest.raises(SystemExit) as out:
        runpy.run_path(str(REPO / "scripts" / "ruby_prep.py"), run_name="__main__")
    assert out.value.code == 0 and seen == [True]


@pytest.mark.parametrize("config", [None, "{", json.dumps({"grant_source": {"chat_id": "12345", "user_ids": ["777"]}})])
def test_the_worker_entry_writes_no_heartbeat_without_usable_settings(tmp_path, monkeypatch, config):
    """A worker that cannot answer (settings missing, unreadable, or without a model) must not count as running."""
    from ruby.prep import worker
    work = tmp_path / "ruby-prep" / "workspace"
    (work / "queue").mkdir(parents=True)
    if config is not None:
        (work / worker.CONFIG_FILE).write_text(config)
    monkeypatch.setenv("PREP_DATA", str(work))
    monkeypatch.setattr(worker, "main", lambda: 0)
    with pytest.raises(SystemExit):
        runpy.run_path(str(REPO / "scripts" / "ruby_prep.py"), run_name="__main__")
    assert not hb.fresh(work / "queue", datetime.now(timezone.utc), pc.HEARTBEAT_MAX_AGE)
    assert not (work / "queue" / "worker-heartbeat").exists()


# ---------------------------------------------------------------- Ruby: offered only while running

def test_a_fresh_heartbeat_offers_the_lookup(world):
    data, root = world
    assert hb.write(root, T0 - timedelta(minutes=1))
    row, tg, t = tick_at([item(), OTHER], offer())
    assert lookup_variant(t)
    assert (row["decision"], row["outcome"], row.get("lookup")) == ("offer", "sent", "offered"), row


def test_a_paused_install_offers_nothing(world):
    """prepctl's default: manifest and queue folders present, the job paused, so no poll ever wrote a heartbeat."""
    data, root = world
    assert (root.parent / MANIFEST).is_file() and pc.installed(data) is True
    assert not (root / hb.NAME).exists() and pc.available(data, T0) is False
    _, _, t = tick_at([item(), OTHER], decision("silent"))
    assert system(t).startswith(PLAIN_LINE) and "event_lookup" not in json.dumps(body(t)["response_format"])
    with closing(store.open_store(data)) as conn:
        with pytest.raises(pc.IssueError) as err:
            pc.issue_request(conn, data, item=item(), params=dict(PARAMS), source={"chat_id": CHAT,
                             "message_id": "960", "user_id": CHAT}, now=T0, shown_sha256=pp.params_hash(PARAMS))
    assert err.value.code == "not_running"
    assert files(root, "incoming") == [] and files(root, "grants") == []


@pytest.mark.parametrize("case", DOUBTS)
def test_no_lookup_is_offered_without_a_fresh_heartbeat(world, case):
    data, root = world
    doubt(root, case)
    _, _, t = tick_at([item(), OTHER], decision("silent"))
    assert system(t).startswith(PLAIN_LINE)
    assert "event_lookup" not in json.dumps(body(t)["response_format"])


@pytest.mark.parametrize("case", DOUBTS)
def test_a_go_on_an_older_offer_after_the_worker_stopped_issues_nothing(world, case):
    data, root = world
    assert hb.write(root, T0 - timedelta(minutes=30))
    row, _, _ = tick_at([item(), OTHER], offer(), now=T0 - timedelta(minutes=25))
    assert row.get("lookup") == "offered", row
    (root / hb.NAME).unlink()
    doubt(root, case)
    out = go(data, delivered(data, row["offer_id"]), now=T0)
    assert (out["lookup"], out["code"], out["confirm"]) == ("refused", "not_running", pc.REFUSED_CONFIRM)
    assert q(data, "SELECT * FROM prep_requests") == [] and q(data, "SELECT * FROM prep_grants") == []
    assert files(root, "incoming") == [] and files(root, "grants") == []
    assert q(data, "SELECT state FROM prep_offers") == [{"state": "offered"}]


def test_the_check_is_read_once_per_tick_with_the_installed_check(world, monkeypatch):
    data, root = world
    assert hb.write(root, T0)
    calls = []
    real = pc.available
    monkeypatch.setattr(pc, "available", lambda d, now: calls.append(now) or real(d, now))
    tick_at([item(), OTHER], decision("silent"))
    assert calls == [T0]

"""Synthetic uninstall lifecycle; no host, CLI or external scheduler."""
from contextlib import nullcontext
import json

import pytest

import rubyctl as ctl
from ruby import ideas, mission_jobs


@pytest.fixture
def world(tmp_path, monkeypatch):
    p = ctl.paths(tmp_path)
    # The CLI sets process-wide paths; restore the caller's environment on teardown.
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    monkeypatch.setenv("RUBY_DATA", str(p["data"]))
    p["data"].mkdir(parents=True)
    p["scripts"].mkdir()
    target = p["scripts"] / "legacy.py"
    target.write_bytes(b"installed")
    p["manifest"].write_text(json.dumps({"files": {str(target): ctl.sha(target)},
                                         "jobs": {}, "baseline_job_ids": []}))
    events = []
    monkeypatch.setattr(ctl, "_scheduler_safe", lambda p: True)
    monkeypatch.setattr(ideas, "load_registry", lambda d: {})
    monkeypatch.setattr(ideas, "_locked", lambda d: nullcontext())
    monkeypatch.setattr(ideas, "store_transaction", lambda *a: nullcontext({}))
    monkeypatch.setattr(ideas, "snapshot", lambda *a: {})
    monkeypatch.setattr(ctl, "_ideas_job_ids", lambda *a: [])
    monkeypatch.setattr(ctl, "cron_api", lambda *a: None)
    monkeypatch.setattr(ctl, "plugin_listed_enabled", lambda *a: False)
    monkeypatch.setattr(ctl, "disable_plugin", lambda *a: (True, "disabled"))
    monkeypatch.setattr(ctl, "revoke_mission_actions", lambda p: (True, events.append("revoke")))
    monkeypatch.setattr(ctl, "_notice_call", lambda *a: events.append("notice"))
    monkeypatch.setattr(mission_jobs, "retire", lambda *a, **kw: events.append("retire") or {"fenced": True})
    monkeypatch.setattr(mission_jobs, "load", lambda d: {"pending": None, "job_id": None})
    return p, target, events


@pytest.mark.parametrize("change", ["bytes", "missing", "appeared", "tree", "file"])
def test_registry_drift_precedes_revocation(world, tmp_path, monkeypatch, change):
    p, target, events = world
    manifest = p["manifest"]
    original = manifest.read_bytes()
    if change == "appeared":
        manifest.unlink()

    def load(data):
        if change == "bytes":
            manifest.write_bytes(original + b"\n")
        elif change == "missing":
            manifest.unlink()
        elif change == "appeared":
            manifest.write_bytes(original)
        elif change == "tree":
            target.parent.rename(tmp_path / "old")
            target.parent.mkdir()
            target.write_bytes(b"installed")
        else:
            target.rename(tmp_path / "old.py")
            target.write_bytes(b"installed")
        return {"pending": None, "job_id": None}

    monkeypatch.setattr(mission_jobs, "load", load)
    assert ctl.uninstall(tmp_path, False) != 0
    assert not events
    assert target.read_bytes() == b"installed"
    assert not p["archive"].exists()


@pytest.mark.parametrize("stage", ["notice", "retire", "disable"])
def test_late_drift_stops_next_action(world, tmp_path, monkeypatch, stage):
    p, target, events = world

    def change(*args, **kwargs):
        events.append(stage)
        p["manifest"].write_bytes(p["manifest"].read_bytes() + b" ")
        return {"fenced": True} if stage == "retire" else (True, "disabled")

    owner, name = {"notice": (ctl, "_notice_call"), "retire": (mission_jobs, "retire"),
                   "disable": (ctl, "disable_plugin")}[stage]
    monkeypatch.setattr(owner, name, change)
    assert ctl.uninstall(tmp_path, False) != 0
    assert events == ["revoke", "notice", "retire", "disable"][:["notice", "retire", "disable"].index(stage) + 2]
    assert target.read_bytes() == b"installed"
    assert p["manifest"].exists()
    if stage != "disable":
        assert not p["archive"].exists()


def test_legacy_preview_and_stale_cleanup(world, tmp_path, monkeypatch):
    p, target, events = world
    assert ctl.uninstall(tmp_path, True) == 0
    p["manifest"].unlink()
    monkeypatch.setattr(ctl, "plugin_listed_enabled", lambda p, n: n == ctl.PLUGIN)
    monkeypatch.setattr(ctl, "disable_plugin", lambda p, n: (True, events.append(n)))
    assert ctl.uninstall(tmp_path, False) == 0
    assert events == [ctl.PLUGIN]
    assert target.exists()


def test_legacy_uninstall_archives_local_edit(world, tmp_path):
    p, target, events = world
    (p["data"] / ideas.DIRNAME).mkdir()
    target.write_bytes(b"local edit")
    assert ctl.uninstall(tmp_path, False) == 0
    assert events == ["revoke", "notice", "retire"]
    assert not target.exists()
    archive, = p["archive"].iterdir()
    assert (archive / "modified-files" / "scripts" / target.name).read_bytes() == b"local edit"
    assert (archive / "manifest.json").exists()

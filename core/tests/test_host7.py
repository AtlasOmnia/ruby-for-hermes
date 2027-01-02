"""host7: the real Hermes host behind the scheduled ``[ruby] Tick`` and the Controls setup inventory.

Everything Hermes-side runs in fresh processes against a synthetic Hermes root under the test's temp dir: the
installed public Hermes (``HERMES_AGENT_DIR``) supplies the tool registry, the built-in Kanban tools and board, the
profile identity checks and the cron runner. The end-to-end test installs Ruby with ``rubyctl install``, saves the
Kanban choice through ``provider_setup`` from ``setup_inventory`` (what Controls gets from ``set_provider_host``) and
fires the installed job through Hermes' own ``cron.scheduler.run_job``; no test code builds or passes a host.
"""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from child_env import child_env, script_exe
from conftest import REPO

AGENT = Path(os.environ.get("HERMES_AGENT_DIR", Path.home() / ".hermes" / "hermes-agent"))
CONTROLS_API = REPO.parent / "controls" / "dashboard" / "plugin_api.py"
SANDBOX = Path("/usr/bin/sandbox-exec")
NO_REMOTE = "(version 1)(allow default)(deny network-outbound (remote ip))"

pytestmark = pytest.mark.skipif(not (AGENT / "tools" / "kanban_tools.py").exists()
                                or not (AGENT / "cron" / "scheduler.py").exists(),
                                reason="installed Hermes (HERMES_AGENT_DIR) not present")


def _root(tmp_path: Path, *, kanban: bool = True) -> tuple[Path, Path]:
    root = tmp_path / "h" / ".hermes"
    profile = root / "profiles" / "ruby"
    (profile / "workspace").mkdir(parents=True)
    _toolsets(profile, kanban)
    return root, profile


def _toolsets(profile: Path, kanban: bool) -> None:
    (profile / "config.yaml").write_text("toolsets:\n  - kanban\n" if kanban else "toolsets: []\n")


def _env(tmp_path: Path, profile: Path, **extra) -> dict:
    env = {"PATH": "/opt/homebrew/bin:/usr/bin:/bin", "HOME": str(tmp_path / "h"), "TMPDIR": str(tmp_path),
           "HERMES_HOME": str(profile), "PYTHONDONTWRITEBYTECODE": "1", "RUBY_NO_NETWORK": "1",
           "HERMES_DISABLE_LAZY_INSTALLS": "1"}
    env.update(extra)
    return child_env(env)


def _py(tmp_path: Path, profile: Path, code: str, *, path: list, **extra) -> subprocess.CompletedProcess:
    """A fresh interpreter; ``path`` is prepended to sys.path inside the child (never via PYTHONPATH)."""
    src = "import sys\nsys.path[0:0] = " + repr([str(p) for p in path]) + "\n" + textwrap.dedent(code)
    argv = [sys.executable, "-c", src]
    if SANDBOX.exists():
        argv = [str(SANDBOX), "-p", NO_REMOTE] + argv
    return subprocess.run(argv, capture_output=True, text=True, timeout=240, cwd=str(tmp_path),
                          env=_env(tmp_path, profile, **extra))


def _json(r: subprocess.CompletedProcess):
    assert r.returncode == 0, r.stdout + r.stderr
    return json.loads(r.stdout.strip().splitlines()[-1])


SEED = """
from hermes_cli import kanban_db as kb
from hermes_cli.kanban_db_connect import connect
c = connect()
kb.create_task(c, title="Synthetic card one", priority=2)
kb.create_task(c, title="Synthetic card two")
print('{"seeded": 2}')
"""


# ---------------------------------------------------------------- setup inventory = set_provider_host contract

def test_setup_inventory_is_the_controls_host_answer_and_the_tick_inventory(tmp_path):
    _, profile = _root(tmp_path)
    out = _json(_py(tmp_path, profile, f"""
        import importlib.util, json, os
        from pathlib import Path
        from ruby import hermes_host, provider_choices
        spec = importlib.util.spec_from_file_location("rc_plugin_api", {str(CONTROLS_API)!r})
        api = importlib.util.module_from_spec(spec); spec.loader.exec_module(api)
        home = Path(os.environ["HERMES_HOME"])
        doc = hermes_host.setup_inventory(home)
        reduced = api._inventory_doc(doc)
        tick_inv = hermes_host.build_host(home / "workspace").inventory()
        setup_inv = provider_choices.discover(registry=doc["registry"], gateway=doc["gateway"],
                                              model_routes=doc["model_routes"], adapters=doc["adapters"])
        print(json.dumps({{"reduced": reduced, "same": tick_inv == setup_inv,
                          "offered": {{r: sorted(v) for r, v in tick_inv.items()}},
                          "loader": sorted(m for m in __import__("sys").modules
                                           if m.startswith(("hermes_cli.plugins", "hermes_cli.main")))}}))
    """, path=[REPO, AGENT]))
    assert out["reduced"] == {"adapters": [{"role": "tasks", "key": "hermes_kanban", "binding": "kanban_list",
                                            "features": ["read"], "location": ""}],
                              "tools": ["kanban_list"], "platforms": [], "model_routes": {}, "profile": "ruby"}
    assert out["same"] is True
    assert out["offered"] == {"tasks": ["hermes_kanban"], "model": [], "messages": []}
    # Compare cold processes. Hermes itself may load the plugin API on import (#181568).
    baseline = _json(_py(tmp_path, profile, """
        import json, sys, tools.kanban_tools
        from tools.registry import registry
        assert registry.get_entry("kanban_list").check_fn()
        print(json.dumps(sorted(m for m in sys.modules if m.startswith("hermes_cli.plugins"))))
    """, path=[AGENT]))
    assert set(out["loader"]) <= set(baseline)


def test_kanban_toolset_off_in_hermes_offers_nothing(tmp_path):
    _, profile = _root(tmp_path, kanban=False)
    out = _json(_py(tmp_path, profile, """
        import json, os
        from pathlib import Path
        from ruby import hermes_host
        doc = hermes_host.setup_inventory(Path(os.environ["HERMES_HOME"]))
        print(json.dumps(doc["registry"].get_all_tool_names()))
    """, path=[REPO, AGENT]))
    assert out == []


# ---------------------------------------------------------------- identity and policed reads

def test_only_verified_profiles_and_reviewed_reads(tmp_path):
    root, profile = _root(tmp_path)
    other = root / "profiles" / "other"
    other.mkdir()
    (other / "config.yaml").write_text("toolsets:\n  - kanban\n")
    ghost = root / "profiles" / "ghost"                  # no identity marker: not a Hermes profile
    (ghost / "workspace").mkdir(parents=True)
    custom = tmp_path / "custom-home"
    (custom / "workspace").mkdir(parents=True)
    assert _json(_py(tmp_path, profile, SEED, path=[AGENT]))["seeded"] == 2
    out = _json(_py(tmp_path, profile, f"""
        import json, os
        from pathlib import Path
        from ruby import hermes_host as hh
        def code(fn, *a, **k):
            try:
                fn(*a, **k)
                return "ok"
            except hh.HostUnavailable as e:
                return e.code
            except Exception as e:
                return type(e).__name__
        home = Path(os.environ["HERMES_HOME"])
        res = {{"other": code(hh.setup_inventory, {str(other)!r}), "ghost": code(hh.setup_inventory, {str(ghost)!r}),
               "custom": code(hh.build_host, {str(custom / "workspace")!r}), "relative": code(hh.verify_profile, "x"),
               "not_workspace": code(hh.build_host, home / "data"), "self": hh.verify_profile(home)}}
        host = hh.build_host(home / "workspace")
        read, args = host.tasks.read, dict(hh.REVIEWED_TASKS["kanban_list"][0].arguments)
        doc = read("kanban_list", args, account="ruby", timeout=5)
        res["read"] = [doc["count"], doc["truncated"], sorted(t["status"] for t in doc["tasks"])]
        res["accounts"] = dict(host.tasks.accounts)
        res["other_account"] = code(read, "kanban_list", args, account="other", timeout=5)
        res["unreviewed_args"] = code(read, "kanban_list", {{**args, "include_archived": True}}, account="ruby", timeout=5)
        res["unreviewed_tool"] = code(read, "kanban_create", {{"title": "x"}}, account="ruby", timeout=5)
        (home / "config.yaml").write_text("toolsets: []\\n")    # the user turns the Kanban toolset off in Hermes
        res["after_off"] = code(read, "kanban_list", args, account="ruby", timeout=5)
        res["inventory_after_off"] = sorted(host.inventory()["tasks"])
        res["model_channels"] = [host.model is None, host.channels is None]
        print(json.dumps(res))
    """, path=[REPO, AGENT]))
    assert out["self"] == "ruby"
    assert out["other"] == "profile_not_process_home" and out["custom"] == "profile_not_process_home"
    assert out["ghost"] == "profile_not_process_home" and out["relative"] == "profile_unverified"
    assert out["not_workspace"] == "workspace_mismatch"
    assert out["read"][:2] == [2, False] and set(out["read"][2]) <= {"triage", "todo", "ready"}
    assert out["accounts"] == {"hermes_kanban": "ruby"}
    assert out["other_account"] == out["unreviewed_args"] == out["unreviewed_tool"] == "PermissionError"
    assert out["after_off"] == "ToolRefused" and out["inventory_after_off"] == []
    assert out["model_channels"] == [True, True]


def test_ghost_process_home_is_unverified_custom_root_is_hermes_default(tmp_path):
    root, _ = _root(tmp_path)
    ghost = root / "profiles" / "ghost"                  # a profiles/ dir without an identity marker
    (ghost / "workspace").mkdir(parents=True)
    custom = tmp_path / "custom-home"                    # outside any profiles/ dir: its own Hermes root
    (custom / "workspace").mkdir(parents=True)
    probe = """
        import json, os
        from pathlib import Path
        from ruby import hermes_host as hh
        try:
            print(json.dumps(hh.build_host(Path(os.environ["HERMES_HOME"]) / "workspace").tasks.accounts))
        except hh.HostUnavailable as e:
            print(json.dumps(e.code))
    """
    assert _json(_py(tmp_path, ghost, probe, path=[REPO, AGENT])) == "profile_unverified"
    assert not (ghost / "SOUL.md").exists() and not (ghost / "config.yaml").exists()
    # Hermes itself names a custom root's home "default" (profile_name_for_home, get_profile_dir agree).
    assert _json(_py(tmp_path, custom, probe, path=[REPO, AGENT])) == {"hermes_kanban": "default"}


def test_profile_identity_alone_does_not_initialize_tools(tmp_path):
    _, home = _root(tmp_path)
    assert _json(_py(tmp_path, home, """
        import json, os, sys
        from pathlib import Path
        from ruby import hermes_host
        name = hermes_host.verify_profile(Path(os.environ["HERMES_HOME"]))
        print(json.dumps([name, "tools.kanban_tools" in sys.modules]))
    """, path=[REPO, AGENT])) == ["ruby", False]


def test_nothing_saved_is_standalone_and_never_imports_hermes(tmp_path):
    _, profile = _root(tmp_path)
    out = _json(_py(tmp_path, profile, """
        import json, os, sys
        from pathlib import Path
        from ruby import hermes_host
        host = hermes_host.scheduled_host(Path(os.environ["HERMES_HOME"]) / "workspace")
        print(json.dumps([host is None, [m for m in ("tools.registry", "hermes_constants", "hermes_cli")
                                         if m in sys.modules]]))
    """, path=[REPO, AGENT]))
    assert out == [True, []]


# ---------------------------------------------------------------- the scheduled entry, end to end

FAKE_HERMES = f"#!{sys.executable}\nraise SystemExit(0)\n"   # rubyctl's plugin enable/disable step only; never the real CLI


def _install(tmp_path: Path, root: Path) -> str:
    exe = script_exe(tmp_path / "fake-hermes", FAKE_HERMES)
    env = _env(tmp_path, root / "profiles" / "ruby", RUBY_HERMES_BIN=str(exe), HERMES_AGENT_DIR=str(AGENT))
    env.pop("HERMES_HOME")
    r = subprocess.run([sys.executable, str(REPO / "rubyctl.py"), "install", "--hermes-home", str(root)],
                       capture_output=True, text=True, timeout=240, cwd=str(tmp_path), env=env)
    assert "installed:" in r.stdout, r.stdout + r.stderr
    jobs = json.loads((root / "profiles" / "ruby" / "cron" / "jobs.json").read_text())["jobs"]
    (tick,) = [j for j in jobs if j["name"] == "[ruby] Tick"]
    assert tick["script"] == "ruby_tick.py" and tick["no_agent"] is True
    return tick["id"]


RUN_JOB = """
    import json, sys
    from cron.jobs import get_job
    from cron.scheduler import run_job
    ok, doc, final, err = run_job(get_job(sys.argv[1] if len(sys.argv) > 1 else JOB))
    print(json.dumps({"ok": ok, "final": final, "err": err}))
"""


def _last_tick(ws: Path) -> dict:
    conn = sqlite3.connect(ws / "ruby.db")
    conn.row_factory = sqlite3.Row
    try:
        row = conn.execute("SELECT decision, reason, outcome, coverage FROM ticks ORDER BY id DESC LIMIT 1").fetchone()
        n = conn.execute("SELECT COUNT(*) FROM ticks").fetchone()[0]
    finally:
        conn.close()
    return {**dict(row), "coverage": json.loads(row["coverage"]) if row["coverage"] else None, "rows": n}


def test_scheduled_tick_reads_saved_kanban_choice_through_hermes_cron(tmp_path):
    root, profile = _root(tmp_path)
    ws = profile / "workspace"
    job = _install(tmp_path, root)
    scripts = profile / "scripts"
    assert (scripts / "ruby" / "hermes_host.py").exists()
    (ws / "collectors.json").write_text(json.dumps({"schema": "ruby-collectors/v1", "timeouts_s": {"default": 2},
                                                    "todoist": {"projects": {}, "unmapped_lane": "work"}}))
    router = json.loads((REPO / "config" / "router.example.json").read_text())
    router.pop("_comment")
    (ws / "router.json").write_text(json.dumps({**router, "model": "synthetic-model"}))
    (ws / "judge.json").write_text(json.dumps({"schema": "ruby-judge/v1", "offline_grace_s": 0}))
    assert _json(_py(tmp_path, profile, SEED, path=[AGENT]))["seeded"] == 2

    # Setup, as Controls does it: the host's setup_inventory, then Ruby's provider_setup (installed copy).
    saved = _json(_py(tmp_path, profile, """
        import json, os
        from datetime import datetime, timezone
        from pathlib import Path
        from ruby import hermes_host, provider_choices, provider_setup
        home = Path(os.environ["HERMES_HOME"])
        doc = hermes_host.setup_inventory(home)
        inv = provider_choices.discover(registry=doc["registry"], gateway=doc["gateway"],
                                        model_routes=doc["model_routes"], adapters=doc["adapters"])
        got = provider_setup.select(home / "workspace", inv, "tasks", "hermes_kanban", now=datetime.now(timezone.utc))
        print(json.dumps(got["result"]))
    """, path=[scripts, AGENT]))
    assert saved == "selected"

    # The scheduled entry: Hermes' cron runner spawns the installed ruby_tick.py; nothing here passes a host.
    run = _json(_py(tmp_path, profile, f"JOB = {job!r}\n" + textwrap.dedent(RUN_JOB), path=[AGENT],
                    RUBY_NOW="2026-12-15T10:00:00-05:00"))
    assert run == {"ok": True, "final": "[SILENT]", "err": None}
    first = _last_tick(ws)
    srcs = first["coverage"]["sources"]
    assert len(srcs) == 1 and srcs[0]["source"].startswith("task_") and srcs[0]["ok"] and srcs[0]["complete"]
    assert srcs[0]["n"] == 2 and srcs[0]["task_contract"] == "ruby-task-sources/v1"      # the real board, read once
    assert (first["decision"], first["reason"]) == ("skipped_offline", "connect")   # legacy local router: no network
    print(json.dumps({"step": "1 saved kanban, scheduled", **{k: first[k] for k in ("decision", "reason")},
                      "sources": [(s["source"][:5], s["ok"], s["n"]) for s in srcs]}))

    # Revoked in Hermes: the Kanban toolset is turned off; the next scheduled tick refuses, nothing substitutes.
    _toolsets(profile, False)
    run = _json(_py(tmp_path, profile, f"JOB = {job!r}\n" + textwrap.dedent(RUN_JOB), path=[AGENT],
                    RUBY_NOW="2026-12-15T10:30:00-05:00"))
    assert run["ok"] is True and run["final"] == "[SILENT]"
    second = _last_tick(ws)
    assert second["rows"] == first["rows"] + 1
    assert (second["decision"], second["reason"]) == ("held", "provider:tasks:unavailable")
    print(json.dumps({"step": "2 toolset off in Hermes", **{k: second[k] for k in ("decision", "reason")}}))

    # Disconnected in Ruby: legacy again, and the entry no longer imports Hermes for the tick.
    _toolsets(profile, True)
    assert _json(_py(tmp_path, profile, """
        import json, os
        from pathlib import Path
        from ruby import provider_setup
        print(json.dumps(provider_setup.disconnect(Path(os.environ["HERMES_HOME"]) / "workspace", "all") is not None))
    """, path=[scripts])) is True
    run = _json(_py(tmp_path, profile, f"JOB = {job!r}\n" + textwrap.dedent(RUN_JOB), path=[AGENT],
                    RUBY_NOW="2026-12-15T11:00:00-05:00"))
    assert run["ok"] is True
    third = _last_tick(ws)
    assert third["rows"] == second["rows"] + 1 and not third["reason"].startswith("provider:")
    print(json.dumps({"step": "3 disconnected -> legacy", **{k: third[k] for k in ("decision", "reason")}}))
    blob = json.dumps(sqlite3.connect(ws / "ruby.db").execute("SELECT * FROM ticks").fetchall())
    assert "Synthetic card" not in blob and "kanban_list" not in blob            # ticks rows stay content-free
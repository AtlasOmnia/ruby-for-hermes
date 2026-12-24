"""lifecyclejoin: ``rubyctl.plugin_cli`` forces ``HERMES_DISABLE_LAZY_INSTALLS=1`` on the ``hermes plugins`` child only,
so enabling Ruby's plugin can never auto-install unrelated default plugins into a home. Verified with the variable
explicitly ABSENT from the parent environment, in a synthetic Hermes home, through a recording fake ``hermes``.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from child_env import script_exe
from conftest import REPO
from test_joinlife_support import HAS_HERMES, clean_env

import rubyctl

RECORDING_HERMES = """#!{python}
import json, os, sys
from pathlib import Path
with open(os.environ["RECORD_LOG"], "a") as fh:
    fh.write(json.dumps({{"argv": sys.argv[1:], "lazy": os.environ.get("HERMES_DISABLE_LAZY_INSTALLS"),
                         "home": os.environ.get("HERMES_HOME")}}) + "\\n")
import yaml
home = Path(os.environ["HERMES_HOME"])
verb, name = sys.argv[2], sys.argv[3]
if not (home / "plugins" / name / "plugin.yaml").exists():
    sys.exit(1)
cfg = home / "config.yaml"
doc = (yaml.safe_load(cfg.read_text()) or {{}}) if cfg.exists() else {{}}
p = doc.setdefault("plugins", {{}})
en, dis = set(p.get("enabled") or ()), set(p.get("disabled") or ())
(en.add(name), dis.discard(name)) if verb == "enable" else (en.discard(name), dis.add(name))
p.update(enabled=sorted(en), disabled=sorted(dis))
cfg.write_text(yaml.safe_dump(doc))
"""


def test_plugin_cli_child_env_disables_lazy_installs_without_touching_the_parent(tmp_path, monkeypatch):
    monkeypatch.delenv("HERMES_DISABLE_LAZY_INSTALLS", raising=False)
    seen = {}

    def fake_run(cmd, **kw):
        seen.update(cmd=cmd, env=kw["env"])
        return subprocess.CompletedProcess(cmd, 0, "", "")
    monkeypatch.setattr(rubyctl.subprocess, "run", fake_run)
    monkeypatch.setenv("RUBY_HERMES_BIN", str(tmp_path / "hermes"))
    ok, _ = rubyctl.plugin_cli(tmp_path / "profiles" / "ruby", "enable")
    assert ok and seen["env"]["HERMES_DISABLE_LAZY_INSTALLS"] == "1"
    assert seen["env"]["HERMES_HOME"] == str(tmp_path / "profiles" / "ruby")
    assert "HERMES_DISABLE_LAZY_INSTALLS" not in os.environ          # the parent process env is unchanged


@pytest.mark.skipif(not HAS_HERMES, reason="installed Hermes not present")
def test_real_install_and_uninstall_children_get_the_flag_with_the_parent_unset(tmp_path):
    hh = Path(os.path.realpath(tmp_path)) / "hh"
    (hh / "profiles" / "ruby" / "workspace").mkdir(parents=True)
    (tmp_path / "userhome").mkdir()
    exe = script_exe(tmp_path / "recording-hermes", RECORDING_HERMES.format(python=sys.executable))
    log = tmp_path / "calls.jsonl"
    env = clean_env(HOME=str(tmp_path / "userhome"), RUBY_HERMES_BIN=str(exe), RECORD_LOG=str(log))
    env.pop("HERMES_DISABLE_LAZY_INSTALLS", None)
    for verb in ("install", "uninstall"):
        r = subprocess.run([sys.executable, "-B", str(REPO / "rubyctl.py"), verb, "--hermes-home", str(hh)],
                           capture_output=True, text=True, timeout=180, cwd=str(hh), env=env)
        assert r.returncode == 0, r.stdout + r.stderr
    calls = [json.loads(line) for line in log.read_text().splitlines()]
    assert [c["argv"][:2] for c in calls] == [["plugins", "enable"], ["plugins", "disable"]]
    assert all(c["lazy"] == "1" and c["home"] == str(hh / "profiles" / "ruby") for c in calls), calls
    assert not (hh / "plugins").exists() and sorted(p.name for p in (tmp_path / "userhome").iterdir()) == []

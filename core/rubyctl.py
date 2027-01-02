#!/usr/bin/env python3
"""Install / upgrade / status / hold / unhold / uninstall / verify for Ruby in a Hermes home.

Run with Hermes' own Python so the supported cron store API (file-locked, same as the CLI) is used:
  ~/.hermes/hermes-agent/venv/bin/python rubyctl.py install   [--hermes-home ~/.hermes] [--dry-run]
                 [--shadow | --live] [--activate] [--production]
                 (a fresh install is practice (shadow) mode with every Ruby job PAUSED; --activate creates the
                  jobs active; --live is the explicit live opt-in: pilot at the week-1 ramp, implies --activate;
                  an existing workspace config.json is always kept)
  ~/.hermes/hermes-agent/venv/bin/python rubyctl.py upgrade   [--hermes-home ~/.hermes] [--dry-run] [--force]
  ~/.hermes/hermes-agent/venv/bin/python rubyctl.py reschedule [--hermes-home ~/.hermes] [--dry-run]   # v4: jobs -> jobs.json grid + tz
  ~/.hermes/hermes-agent/venv/bin/python rubyctl.py status|verify [--hermes-home ~/.hermes]
  HERMES_HOME=<synthetic-root>/profiles/ruby python rubyctl.py practice inspect|opt-in|pause|correct|forget|revoke [TOKEN]
  ~/.hermes/hermes-agent/venv/bin/python rubyctl.py hold|unhold   [--hermes-home ~/.hermes]
  ~/.hermes/hermes-agent/venv/bin/python rubyctl.py uninstall [--hermes-home ~/.hermes] [--dry-run]
  ~/.hermes/hermes-agent/venv/bin/python rubyctl.py facts list|show <id>|forget <id> [--json] [--data-dir DIR]
  ~/.hermes/hermes-agent/venv/bin/python rubyctl.py bench [--set FILE] [--runs N] [--baseline-only] [--json] [--data-dir DIR]
  ~/.hermes/hermes-agent/venv/bin/python rubyctl.py mode [pilot|shadow] [--by NAME] [--data-dir DIR]
  ~/.hermes/hermes-agent/venv/bin/python rubyctl.py digest [--data-dir DIR]        (on-demand shadow digest; sends)
  ~/.hermes/hermes-agent/venv/bin/python rubyctl.py bench-export [--data-dir DIR]  (shadow labels -> bench JSONL)
  ~/.hermes/hermes-agent/venv/bin/python rubyctl.py intake list|status [--json] [--data-dir DIR]
  ~/.hermes/hermes-agent/venv/bin/python rubyctl.py dream status [--json] | run --dry-run   [--data-dir DIR]
  ~/.hermes/hermes-agent/venv/bin/python rubyctl.py level [--json] | level set <type> <practice|ask|act> [--by NAME] [--override]
  ~/.hermes/hermes-agent/venv/bin/python rubyctl.py hands install|upgrade|status|verify|uninstall [--dry-run] [--json] [--force]
  ~/.hermes/hermes-agent/venv/bin/python rubyctl.py calendar install|upgrade|status|verify|uninstall|on|off|remove-all
  ~/.hermes/hermes-agent/venv/bin/python rubyctl.py hands undo <undo_token>   (S10: queue an undo for hands)
  ~/.hermes/hermes-agent/venv/bin/python rubyctl.py missions status|enable|disable|remove|recover [--dry-run] [--json]
                 (Beta 5: the optional mission job; install never creates it, and registering it authorizes nothing)
  ~/.hermes/hermes-agent/venv/bin/python rubyctl.py patterns list [--all] [--json] | export <file> [--all] | import <file>
                 | retire <id> | learn-gym <outcomes.jsonl>   (S13 learned need-patterns) [--data-dir DIR]
                 | reaudit [--apply] [--json]   (S13.1: remove false recurring-completion misses; dry run by default)
  ~/.hermes/hermes-agent/venv/bin/python rubyctl.py channels status|select|work-on|work-off|disconnect
                 [--choice CODE] [--confirmation CODE] [--hermes-home DIR]
  ~/.hermes/hermes-agent/venv/bin/python rubyctl.py notices status|review | feedback TAG helpful|not-helpful
                 | select PLATFORM --confirm CODE
                 | disconnect --revision REV | resume --revision REV | api   (W2 native notices for the ruby profile; api: one JSON request on
                 stdin, one status or {"error": code} line on stdout)
  ~/.hermes/hermes-agent/venv/bin/python rubyctl.py monitor status | enable --to PLATFORM [--own-scheduler] | test
                 | disable   (opt-in alert when Ruby's scheduled checks stop; run by the OS scheduler, not Hermes)
  ~/.hermes/hermes-agent/venv/bin/python rubyctl.py goals list|show|create|update|progress|note|milestone-add|milestone-done
                 |complete|delete [options as ruby_goals.py] | import [--apply]   (Goals Slice 1; P0 import dry run by
                 default) [--json] [--data-dir DIR]
  ~/.hermes/hermes-agent/venv/bin/python rubyctl.py goals on|off   (let goals be added and changed; off keeps them readable)
  ~/.hermes/hermes-agent/venv/bin/python rubyctl.py goals help [status] | check|fact|offers on|off   (goal help: three
                 optional additions, all off until turned on; `goals help` alone shows which are on)
  ~/.hermes/hermes-agent/venv/bin/python rubyctl.py notes status|on|off   (whether Ruby's check-ins and daily messages use
                 the "What Ruby should bring up" notes). A brand-new install starts with both on; upgrade changes neither

Native Windows: the same commands with Hermes' Windows layout (default home %LOCALAPPDATA%\\hermes, venv\\Scripts):
  & "$env:LOCALAPPDATA\\hermes\\hermes-agent\\venv\\Scripts\\python.exe" core\\rubyctl.py status
  (``--hermes-home`` defaults to %LOCALAPPDATA%\\hermes; printed ``hermes`` follow-up lines use a ``cmd /c "set
   HERMES_HOME=…&& hermes …"`` form that scopes the profile home to that one command in cmd.exe or PowerShell)

Everything lives in the profile ``<HERMES_HOME>/profiles/ruby`` (the profile must already exist;
creating it is a separate gate): scripts in ``scripts/`` (``ruby_tick.py``, ``ruby_digest.py``, ``ruby_dream.py`` + the ``ruby/``
package), the three jobs (tick, shadow digest, S12 dream) in the profile's own cron store, state in ``workspace/``, and (S5) the ``ruby_feedback`` plugin in the
profile's own ``plugins/`` dir, enabled for that profile only through the supported CLI
(``HERMES_HOME=<profile> hermes plugins enable ruby_feedback``; ``RUBY_HERMES_BIN`` overrides the binary). The root
cron store and the root plugins dir are never touched. Uninstall disables the plugin through the same CLI *before*
removing its files (the CLI resolves the plugin from its directory) and verifies it is off ``plugins.enabled``;
"enabled" follows Hermes' load rule: on ``plugins.enabled`` and not on ``plugins.disabled``.

W9 pack9: the opt-in ``ruby_model`` plugin (docs/HERMES-MODEL.md) ships beside it in the profile's ``plugins/`` and
is covered by the same manifest, upgrade backups, edit protection, verify and uninstall. Ruby NEVER enables it and
never writes its trust settings: the user runs ``hermes -p ruby plugins enable ruby_model`` and adds
``plugins.entries.ruby_model.llm``. Install / upgrade refuse to place its files where Hermes would activate them
without that step (still listed on ``plugins.enabled`` while its files are gone, a pre-opt-in config that Hermes'
migration would grandfather, or a copy in the root plugins dir); uninstall takes it off ``plugins.enabled`` through
the CLI before its files are removed.

Rollback levels:
  1. hold      -> creates workspace/HOLD; the tick records ``held`` and changes nothing else.
  2. uninstall -> removes exactly the jobs/files in the manifest; archives Ruby's state files to
                  ``profiles/ruby/ruby-archive/removed-<ts>/`` (other workspace files untouched).
  3. manual    -> pre-install cron snapshot path is in the manifest (last resort).
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent
sys.path.insert(0, str(REPO))
from ruby.paths import LEGACY_STATE_NAMES, STATE_NAMES  # noqa: E402  (single source of Ruby's state names)
from ruby.imsgcore import config as imsg_config, outbound as imsg_outbound
from ruby.imsgcore.rpc import RpcSession as ImsgRpcSession

PROFILE = "ruby"
PLUGIN = "ruby_feedback"
MODEL_PLUGIN = "ruby_model"   # W9 pack9: installed with Ruby, enabled only by the user (never by rubyctl)
IMSG_PLUGIN = "ruby_imsg"
PLUGINS = (PLUGIN, MODEL_PLUGIN, IMSG_PLUGIN)
# Hermes' config schema 21 made plugins opt-in; its 20 -> 21 migration grandfathers every plugin found in the
# profile's plugins/ dir into plugins.enabled when the config has an explicit older version and no such list.
HERMES_OPT_IN_CONFIG = 21
JOB_FIELDS = ("name", "script", "deliver", "enabled_toolsets", "no_agent", "timezone")
LEGACY_TICK = "*/30 8-22 * * *"   # pre-v4 tick grid: still valid (narrower) until `rubyctl reschedule` widens it
# S10: the executor, its Todoist write adapter and its action log ship only to the ruby-hands profile
# (``rubyctl hands install``); Ruby's own install carries just the text-free protocol and the queue writer.
HANDS_ONLY = frozenset({"ruby/hands/executor.py", "ruby/hands/todoist.py", "ruby/hands/log.py"})
# T7: the prep worker's network code (search / page adapters and the pipeline) ships only to the ruby-prep profile
# (``prepctl.py install``); Ruby's own install carries the Ruby-side prep modules only.
PREP_ONLY = frozenset({"ruby/prep/worker.py", "ruby/prep/adapters.py"})
# Beta 5: the optional mission job's registry and the mission ledger are Ruby state too (archived on uninstall).
MISSION_STATE_NAMES = ("mission_job", "missions")
MISSION_VERBS = ("status", "enable", "disable", "remove", "recover")
# W2 native notices: the guarded no-agent entry ``ruby.native_jobs`` pins its one notice job to (packaged here), the
# ``notices api`` request bound and the exact status vocabulary it passes through.
NOTICE_ENTRY = "ruby_notice.py"
MONITOR_STATE_NAMES = ("check-monitor.json", "check-monitor.lock")   # ruby.check_monitor (issue #25)
NOTICE_STATES = ("off", "active", "paused", "changed", "unavailable", "invalid", "held")
NOTICE_REQUEST_MAX = 4096
NOTICE_VALUE_MAX = 256


def _spaces_safe(data: Path) -> bool:
    try:
        (data / "spaces").lstat()
    except FileNotFoundError:
        return True
    except OSError:
        return False
    import sqlite3
    from ruby.spaces import storage
    try:
        storage.check_owned(data)
    except (storage.Refused, OSError, sqlite3.Error):
        return False
    return True


def _spaces_preflight(P: dict) -> bool:
    if _spaces_safe(P["data"]):
        return True
    print("REFUSED: cannot verify ownership of workspace/spaces. Check Recovery before retrying.")
    return False


def state_names() -> tuple[str, ...]:
    """Every workspace entry uninstall archives: ruby.paths' names plus the mission and check monitor ones
    (deduplicated)."""
    # A checked Spaces store must leave before HOLD; never infer ownership from its name.
    base = ("spaces",) + tuple(STATE_NAMES) + tuple(LEGACY_STATE_NAMES)
    return base + tuple(n for n in MISSION_STATE_NAMES + MONITOR_STATE_NAMES if n not in base)


# ---------------------------------------------------------------- platform (native Windows port)
# Hermes' own layout, mirrored from hermes_constants / scripts/install.ps1: on Windows the default Hermes home is
# %LOCALAPPDATA%\hermes (not ~/.hermes), the checkout is <home>\hermes-agent and the venv keeps its executables in
# venv\Scripts\*.exe (not venv/bin). Profiles, the per-profile cron store and the plugin layout are the same.


def _windows() -> bool:
    return os.name == "nt"


def default_hermes_home() -> Path:
    """The platform default Hermes home (root, not a profile). On macOS ``HERMES_HOME`` is deliberately not read:
    rubyctl takes the *root* home (``--hermes-home``) and a process HERMES_HOME commonly names a profile. On Linux,
    ``$HERMES_ROOT_HOME`` wins, else ``$HERMES_HOME`` when ``<it>/profiles`` exists (a root home, not a profile)."""
    if _windows():
        local = os.environ.get("LOCALAPPDATA", "").strip()
        return (Path(local) if local else Path.home() / "AppData" / "Local") / "hermes"
    if not _windows() and sys.platform.startswith("linux"):
        root = os.environ.get("HERMES_ROOT_HOME", "").strip()
        if root:
            return Path(root).expanduser()
        hh = os.environ.get("HERMES_HOME", "").strip()
        if hh and (Path(hh).expanduser() / "profiles").is_dir():
            return Path(hh).expanduser()
    return Path.home() / ".hermes"


def agent_dir() -> Path:
    """The Hermes checkout whose cron store API rubyctl uses (``HERMES_AGENT_DIR`` overrides)."""
    env = os.environ.get("HERMES_AGENT_DIR", "").strip()
    if env:
        return Path(env)
    cand = default_hermes_home() / "hermes-agent"
    if cand.is_dir():
        return cand
    if not _windows() and sys.platform.startswith("linux"):
        parent = Path(sys.prefix).parent
        if (parent / "cron").is_dir():
            return parent
        try:
            import cron
            cron_parent = Path(cron.__file__).resolve().parent.parent
            if (cron_parent / "cron").is_dir():
                return cron_parent
        except ImportError:
            pass
    return cand


def venv_exe(agent: Path, name: str) -> Path:
    """``venv/bin/<name>`` (POSIX) or ``venv\\Scripts\\<name>.exe`` (Windows)."""
    return agent / "venv" / "Scripts" / f"{name}.exe" if _windows() else agent / "venv" / "bin" / name


def with_profile_home(profile: Path, command: str) -> str:
    """A copy-pasteable line that runs one ``hermes`` command for the ruby profile only. POSIX:
    ``HERMES_HOME=<profile> hermes …``. Windows has no ``VAR=value cmd`` form; ``cmd /c "set …&& …"`` scopes the
    variable to one child shell and pastes unchanged into cmd.exe or PowerShell (no ``$`` for PowerShell to expand),
    so the profile home never leaks into the rest of the operator's session."""
    if _windows():
        return f'cmd /c "set HERMES_HOME={profile}&& {command}"'
    return f"HERMES_HOME={profile} {command}"


def _safe_console() -> None:
    """A status line must never crash on the console encoding: Windows pipes (SSH, redirection) default to the ANSI
    code page, which cannot encode the ``·`` / ``👎`` in the rhythm lines. Unencodable characters are escaped
    instead; the encoding itself (and therefore any consumer's decoding) is unchanged."""
    for stream in (sys.stdout, sys.stderr):
        enc = (getattr(stream, "encoding", None) or "").lower().replace("-", "").replace("_", "")
        if enc not in ("utf8", "utf8sig") and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(errors="backslashreplace")
            except (ValueError, OSError):
                pass


def _unlink(p: Path) -> None:
    """Remove one manifest-listed file. Windows refuses to delete a file with the read-only attribute (copy2 carries
    it over from a read-only checkout); clear it on that file only and retry once."""
    try:
        p.unlink()
    except PermissionError:
        if not _windows():
            raise
        os.chmod(p, stat.S_IWRITE | stat.S_IREAD)
        p.unlink()


_WIN_DELETE = 0x00010000
_WIN_SHARE_ALL = 0x7          # FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE
_WIN_OPEN_EXISTING = 3
_WIN_BACKUP_SEMANTICS = 0x02000000   # required to open a directory handle
_WIN_SHARING_VIOLATION = 32


def _win_open_for_delete(path: Path) -> bool:
    """True when *path* could be renamed / deleted now: a DELETE-access open with full sharing fails with a sharing
    violation exactly when another handle (a running tick's SQLite connection, an editor) was opened without
    FILE_SHARE_DELETE. The probe changes nothing and the handle is closed at once."""
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
                                wintypes.DWORD, wintypes.HANDLE]
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    h = k32.CreateFileW(str(path), _WIN_DELETE, _WIN_SHARE_ALL, None, _WIN_OPEN_EXISTING, _WIN_BACKUP_SEMANTICS, None)
    if h is None or h == wintypes.HANDLE(-1).value:
        return ctypes.get_last_error() != _WIN_SHARING_VIOLATION   # missing / denied: not "in use" (move reports it)
    k32.CloseHandle(h)
    return True


def _is_link(p: Path) -> bool:
    """A symlink, or (Windows) a junction / mount point: never followed by the in-use probe."""
    return p.is_symlink() or bool(getattr(p, "is_junction", lambda: False)())


def busy_state_files(state: list[Path], probe=None) -> list[str]:
    """Windows only: Ruby state paths another process holds open. POSIX can move an open file; Windows cannot, and a
    half-moved archive would strand state after the jobs are already gone, so uninstall checks first. ``[]`` on POSIX
    (or when nothing is held). Links and junctions are skipped, never followed."""
    if probe is None:
        if not _windows():
            return []
        probe = _win_open_for_delete
    busy: list[str] = []

    def walk(p: Path) -> None:
        if _is_link(p) or not (p.is_file() or p.is_dir()):
            return
        if not probe(p):
            busy.append(str(p))
        if p.is_dir():
            for child in sorted(p.iterdir()):
                walk(child)

    for root in state:
        walk(root)
    return busy


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def stamp() -> str:
    return datetime.now().strftime("%Y%m%dT%H%M%S")


def sources() -> dict[str, Path]:
    """Installed relative path (under the profile scripts dir) -> repo source. The whole package ships."""
    out = {"ruby_tick.py": REPO / "ruby_tick.py", "ruby_digest.py": REPO / "ruby_digest.py",
           "ruby_dream.py": REPO / "ruby_dream.py",
           "ruby_context.py": REPO / "ruby_context.py",
           "ruby_spaces.py": REPO / "ruby_spaces.py",
           "ruby_controls.py": REPO / "ruby_controls.py",  # Controls v0.1: the plugin's JSON entry
           "ruby_handling.py": REPO / "ruby_handling.py",  # tick focus: handling markers (Ruby's chat agent)
           "ruby_goals.py": REPO / "ruby_goals.py",  # Goals Slice 1: the chat agent's goal entry
           "ruby_controls_goals.py": REPO / "ruby_controls_goals.py",  # Controls v5: Goals/Ideas/Steering bridge
           "ruby_goal_check.py": REPO / "ruby_goal_check.py",  # goal help: the goal check at entry (Controls route only)
           "ruby_goal_fact.py": REPO / "ruby_goal_fact.py",  # goal help: one fact and offers (dream external stage)
           "ruby_ideas_run.py": REPO / "ruby_ideas_run.py",  # Ideas engine v1: fixed no-agent routine runner
           "ruby_anticipate.py": REPO / "ruby_anticipate.py",  # P1: anticipation pass (dream external stage, log only)
           "ruby_missions.py": REPO / "ruby_missions.py",  # Beta 5: fixed entry of the optional mission job
           "ruby_monitor.py": REPO / "ruby_monitor.py",  # opt-in check monitor, run by the OS scheduler
           NOTICE_ENTRY: REPO / NOTICE_ENTRY}  # W2: guarded entry of the native notice job (ruby.native_jobs)
    out.update({"calendarctl.py": REPO / "calendarctl.py", "rubyctl.py": REPO / "rubyctl.py",
                "ruby_calendar.py": REPO / "scripts" / "ruby_calendar.py"})
    for name in ("__init__.py", "plugin.yaml"):   # #43: the assistant plugin, copied by Controls only (never loaded here)
        out[f"plugins/ruby_relay/{name}"] = REPO / "plugins" / "ruby_relay" / name
    for src in sorted((REPO / "ruby").rglob("*.py")):  # subpackages too (ruby/collectors/ since S2)
        if "__pycache__" not in src.parts and src.relative_to(REPO).as_posix() not in HANDS_ONLY | PREP_ONLY:
            out[src.relative_to(REPO).as_posix()] = src
    for src in sorted((REPO / "ruby" / "packs").glob("*.json")):  # S13: shipped pattern packs (none in the repo)
        out[src.relative_to(REPO).as_posix()] = src
    for src in sorted((REPO / "ruby" / "schema").glob("*.json")):  # Controls v4: machine-readable settings schema
        out[src.relative_to(REPO).as_posix()] = src
    return out


def plugin_sources(names: tuple[str, ...] = PLUGINS) -> dict[str, Path]:
    """Installed relative path (under the profile plugins dir) -> repo source, for each plugin in *names*."""
    out: dict[str, Path] = {}
    for name in names:
        root = REPO / "plugins" / name
        out.update({f"{name}/{p.relative_to(root).as_posix()}": p for p in sorted(root.rglob("*"))
                    if p.is_file() and p.suffix in (".py", ".yaml")})
    return out


def spec() -> dict:
    return json.loads((REPO / "jobs" / "jobs.json").read_text(encoding="utf-8"))


def paths(home: Path) -> dict:
    profile = home / "profiles" / PROFILE
    data = profile / "workspace"
    return {"profile": profile, "data": data, "manifest": data / "manifest.json", "hold": data / "HOLD",
            "scripts": profile / "scripts", "package": profile / "scripts" / "ruby",
            "jobs_json": profile / "cron" / "jobs.json", "backups": profile / "cron" / "backups",
            "archive": profile / "ruby-archive", "plugins": profile / "plugins", "plugin_dir": profile / "plugins" / PLUGIN,
            "model_plugin_dir": profile / "plugins" / MODEL_PLUGIN,
            "imsg_plugin_dir": profile / "plugins" / IMSG_PLUGIN,
            "config_yaml": profile / "config.yaml", "root_plugin": home / "plugins" / PLUGIN,
            "root_model_plugin": home / "plugins" / MODEL_PLUGIN}


def _plugin_dir(P: dict, name: str) -> Path:
    return P["plugins"] / name


def targets(P: dict) -> dict[str, Path]:
    """Every installed file (absolute path string) -> repo source: scripts + plugin."""
    out = {str(P["scripts"] / rel): src for rel, src in sources().items()}
    out.update({str(P["plugins"] / rel): src for rel, src in plugin_sources().items()})
    return out


def _base(P: dict, path: Path) -> str:
    return "plugins" if P["plugins"] in path.parents else "scripts"


def hermes_bin() -> str:
    env = os.environ.get("RUBY_HERMES_BIN")
    if env:
        return env
    cand = venv_exe(agent_dir(), "hermes")   # venv\Scripts\hermes.exe on Windows
    return str(cand) if cand.exists() else (shutil.which("hermes") or "hermes")


def plugin_cli(profile: Path, verb: str, name: str = PLUGIN) -> tuple[bool, str]:
    """Supported route: ``hermes plugins enable|disable <name>`` with HERMES_HOME = the ruby profile.
    ``HERMES_DISABLE_LAZY_INSTALLS=1`` is forced on this child only: enabling one plugin must never let the Hermes
    CLI auto-install unrelated default plugins (or anything else) into the user's root home. rubyctl only ever
    *enables* ``ruby_feedback``; ``ruby_model`` is only ever disabled here (uninstall), never enabled."""
    if verb == "enable" and name != PLUGIN:
        raise ValueError(f"rubyctl never enables {name}")
    env = {**os.environ, "HERMES_HOME": str(profile), "HERMES_DISABLE_LAZY_INSTALLS": "1"}
    cmd = [hermes_bin(), "plugins", verb, name]
    for timeout in (120, 300):
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, env=env, stdin=subprocess.DEVNULL, timeout=timeout)
            if r.returncode != 0:   # Hermes prints its refusal on stdout (then a traceback on stderr): show its start
                return False, (r.stdout.strip() or r.stderr.strip())[:300]
            return True, (r.stdout + r.stderr).strip()[-300:]
        except subprocess.TimeoutExpired:
            continue
        except OSError as exc:
            return False, type(exc).__name__
    return False, "TimeoutExpired"


def _profile_config(P: dict) -> dict | None:
    """The profile's parsed ``config.yaml`` (read-only), ``{}`` when not a mapping, ``None`` when absent."""
    path = P["config_yaml"]
    if not path.exists():
        return None
    from ruby.yamlcompat import safe_load
    doc = safe_load(path.read_text(encoding="utf-8")) or {}
    return doc if isinstance(doc, dict) else {}


def plugin_lists(P: dict) -> tuple[list, list]:
    """``(plugins.enabled, plugins.disabled)`` from the profile config (read-only; writes go through the CLI)."""
    doc = _profile_config(P) or {}
    plugins = doc.get("plugins") or {}
    if not isinstance(plugins, dict):
        return [], []
    lists = [plugins.get(k) for k in ("enabled", "disabled")]
    return tuple(list(v) if isinstance(v, list) else [] for v in lists)  # type: ignore[return-value]


def _effectively_enabled(P: dict, name: str) -> bool:
    """Hermes' load rule for *name*: on the ``plugins.enabled`` allow-list and not on the ``plugins.disabled``
    deny-list (an explicit disable wins)."""
    enabled, disabled = plugin_lists(P)
    return name in enabled and name not in disabled


def plugin_enabled(P: dict) -> bool:
    """``ruby_feedback`` is effectively enabled (Hermes' load rule, see :func:`_effectively_enabled`)."""
    return _effectively_enabled(P, PLUGIN)


def model_plugin_enabled(P: dict) -> bool:
    """``ruby_model`` is effectively enabled: only ever by the user's own step, never by rubyctl."""
    return _effectively_enabled(P, MODEL_PLUGIN)


def plugin_listed_enabled(P: dict, name: str = PLUGIN) -> bool:
    """Still on the allow-list at all (even if the deny-list also names it): uninstall clears this."""
    return name in plugin_lists(P)[0]


def model_plugin_hazards(P: dict, name: str = MODEL_PLUGIN) -> list[str]:
    """Why placing (or keeping) the ``ruby_model`` files would let Hermes load it without the user's own enable, or
    load it outside the ruby profile; ``[]`` when safe. Read-only. Checked by install and upgrade before anything is
    written, and by verify.

    - a copy in the root plugins dir: the root (default) profile would discover it;
    - ``ruby_model`` effectively enabled while any of its files is missing: copying them would activate a stale
      allow-list entry (left by an earlier install, a hand edit or another tool) without a new user step;
    - a config with an explicit ``_config_version`` below Hermes' opt-in schema and no ``plugins.enabled`` list:
      Hermes' next config migration grandfathers every plugin in the profile's ``plugins/`` into ``plugins.enabled``.
    """
    root = P["profile"].parents[1] / "plugins" / name
    out = []
    if os.path.lexists(root):
        out.append(f"{name} is in the root plugins dir ({root}); the root profile would load "
                   "it. Remove that copy (Ruby installs it for the ruby profile only)")
    missing = [rel for rel in plugin_sources((name,)) if not (P["plugins"] / rel).exists()]
    if missing and _effectively_enabled(P, name):
        out.append(f"{name} is on plugins.enabled in {P['config_yaml']} but its files are not installed: "
                   "installing them would activate it without your step. Remove it from plugins.enabled "
                   "(or run `rubyctl uninstall`, which disables it through Hermes' CLI), then retry")
    doc = _profile_config(P)
    if doc is not None:
        plugins = doc.get("plugins")
        ver = doc.get("_config_version")
        listed = isinstance(plugins, dict) and isinstance(plugins.get("enabled"), list)
        if not listed and isinstance(ver, int) and not isinstance(ver, bool) and ver < HERMES_OPT_IN_CONFIG:
            out.append(f"{P['config_yaml']} predates Hermes' opt-in plugins (_config_version {ver}) and has no "
                       f"plugins.enabled list: Hermes' config migration would enable every plugin in {P['plugins']}, "
                       f"{name} included. Give it an explicit plugins.enabled list first, then retry")
    return out


def model_trust_present(P: dict) -> bool:
    """The user's own trust block ``plugins.entries.ruby_model.llm`` exists (Ruby never writes it)."""
    doc = _profile_config(P) or {}
    plugins = doc.get("plugins")
    entries = plugins.get("entries") if isinstance(plugins, dict) else None
    entry = entries.get(MODEL_PLUGIN) if isinstance(entries, dict) else None
    return isinstance(entry, dict) and isinstance(entry.get("llm"), dict)


def model_plugin_line(P: dict) -> str:
    """One status line for the opt-in model plugin: installed?, enabled by the user?, trust present?"""
    if not P["model_plugin_dir"].is_dir():
        return f"plugin {MODEL_PLUGIN} (opt-in): not installed"
    if not model_plugin_enabled(P):
        return (f"plugin {MODEL_PLUGIN} (opt-in): installed, NOT enabled (Ruby never enables it). To use a Hermes "
                f"model: {with_profile_home(P['profile'], 'hermes plugins enable ' + MODEL_PLUGIN)} and add "
                f"plugins.entries.{MODEL_PLUGIN}.llm (docs/HERMES-MODEL.md)")
    return (f"plugin {MODEL_PLUGIN} (opt-in): enabled by you; trust settings "
            + ("present" if model_trust_present(P) else f"MISSING (plugins.entries.{MODEL_PLUGIN}.llm; Hermes refuses "
               "every model call until you add them)"))


def disable_plugin(P: dict, name: str = PLUGIN) -> tuple[bool, str]:
    """Take *name* off the profile's allow-list through the supported CLI, idempotently.

    The real ``hermes plugins disable`` must resolve the plugin from its directory, so this runs while the
    files exist. When the directory is already gone (deleted by hand, or left by an older rubyctl) but the
    config still lists the plugin, the repo copy is restored first so the CLI can resolve it; the caller
    removes it again. Returns ``(ok, detail)``; ``ok`` means the allow-list no longer names the plugin.
    """
    if not plugin_listed_enabled(P, name):
        return True, "already not enabled"
    restored = []
    for rel, src in plugin_sources((name,)).items():  # restore only what is missing, so the CLI can resolve it
        dst = P["plugins"] / rel
        if not dst.exists():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            restored.append(dst)
    ok, out = plugin_cli(P["profile"], "disable", name)
    if restored:
        for dst in restored:
            dst.unlink(missing_ok=True)
        _prune_plugin_dir(P, name)
    if not ok:
        return False, f"hermes plugins disable failed: {out}"
    if plugin_listed_enabled(P, name) or _effectively_enabled(P, name):
        return False, f"hermes plugins disable returned 0 but {name} is still on plugins.enabled"
    return True, "disabled via hermes plugins disable" + (" (plugin files restored temporarily)" if restored else "")


def _prune_plugin_dir(P: dict, name: str = PLUGIN) -> None:
    """Drop __pycache__ and now-empty dirs under the plugin dir; anything else is kept."""
    root = _plugin_dir(P, name)
    if not root.exists():
        return
    for pycache in sorted(root.rglob("__pycache__"), reverse=True):
        shutil.rmtree(pycache)
    for d in sorted((p for p in root.rglob("*") if p.is_dir()), key=lambda p: len(p.parts),
                    reverse=True):
        if not any(d.iterdir()):
            d.rmdir()
    if not any(root.iterdir()):
        root.rmdir()


def cron_api(profile: Path):
    # Cron is per profile: point HERMES_HOME at the profile home *before* importing the store API.
    os.environ["HERMES_HOME"] = str(profile)
    sys.path.insert(0, str(agent_dir()))
    from cron import jobs as cj  # noqa: WPS433 (supported store API)
    return cj


# The cron.jobs calls rubyctl makes itself, on top of the Ideas interface (``ruby.ideas.CRON_INTERFACE``), in the same
# (positional count, keyword names) form: ``_create_job`` and the reschedule readback.
RUBYCTL_CRON_CALLS = {
    "create_job": [0, ["prompt", "schedule", "name", "deliver", "script", "enabled_toolsets", "no_agent",
                       "failure_deliver", "catch_up", "timezone", "paused", "paused_reason"]],
    "get_job": [1, []],
}


def compat_warning_lines(agent_dir) -> list[str]:
    """Soft Hermes-compat warnings (degraded native delivery) as printed lines for
    status / verify. Warnings only: a working fallback is not a dead assistant."""
    from ruby import compat
    return [f"WARNING: {w}" for w in compat.soft_problems(agent_dir)]


def hermes_incompatibility(P: dict) -> str | None:
    """``None`` when this Hermes' ``cron.jobs`` offers every function Ruby uses with a call shape Ruby supports
    (signatures are read, nothing is called); else the reason (``"Hermes at <dir>: it lacks …"``), naming what is
    wrong and what to do. Run before any install, upgrade or reschedule write, and by status / verify."""
    from ruby import ideas
    try:
        cj = cron_api(P["profile"])
    except Exception as exc:  # noqa: BLE001 — any import failure: no supported cron store API to vouch for
        return (f"Hermes at {agent_dir()}: cron.jobs cannot be imported ({type(exc).__name__}). "
                "Nothing was changed. Install a Hermes version Ruby supports or update Ruby.")
    cap = ideas.cron_capability(cj)
    missing, bad = list(cap["missing"]), list(cap["incompatible"])
    for name, call in RUBYCTL_CRON_CALLS.items():
        fn = getattr(cj, name, None)
        if not callable(fn):
            missing += [name] if name not in missing else []
        elif not ideas._binds(fn, call) and name not in bad:
            bad.append(name)
    if not missing and not bad:
        from ruby import compat
        probs = compat.hard_problems(agent_dir())   # hook renames + version range (ruby/compat.py)
        if probs:
            return "Hermes at " + str(agent_dir()) + ": " + " ".join(probs)
        return None
    what = []
    if missing:
        what.append("lacks " + ", ".join(f"cron.jobs.{n}" for n in missing))
    if bad:
        what.append("has a call signature Ruby does not support for " + ", ".join(f"cron.jobs.{n}" for n in bad))
    return (f"Hermes at {agent_dir()}: it " + " and ".join(what) + ". Nothing was changed. "
            "Install a Hermes version Ruby supports or update Ruby.")


def _linked_below_profile(P: dict, path: Path) -> bool:
    """Any component from the profile down to *path* (inclusive) is a symlink or junction."""
    cur = P["profile"]
    for part in path.relative_to(P["profile"]).parts:
        cur = cur / part
        if _is_link(cur):
            return True
    return False


def _manifest_entry_problem(P: dict, f) -> str | None:
    """Why a manifest file entry is not a plain path Ruby installed (absolute, no ``..``, inside ``scripts/``,
    ``plugins/ruby_feedback/`` or ``plugins/ruby_model/``, no link below the profile), or ``None``."""
    p = Path(f) if isinstance(f, str) else None
    if (p is None or not p.is_absolute() or ".." in p.parts
            or not any(root in p.parents for root in (P["scripts"], P["plugin_dir"], P["model_plugin_dir"], P["imsg_plugin_dir"]))):
        return f"manifest file entry outside the Ruby profile: {f}"
    if _linked_below_profile(P, p):
        return f"manifest file entry goes through a link: {f}"
    return None


def tree_problems(P: dict, manifest: dict | None = None) -> list[str]:
    """Fail closed before any install / upgrade / uninstall write: every installed file lands in the profile's own
    ``scripts/``, ``plugins/ruby_feedback/`` or ``plugins/ruby_model/`` through real directories (no link anywhere below
    the profile), and every manifest file entry is such a plain path. Read-only."""
    out = [f"target path goes through a link: {dst}" for dst in targets(P) if _linked_below_profile(P, Path(dst))]
    if manifest is None:
        return out
    files = manifest.get("files")
    if not isinstance(files, dict):
        return out + ["manifest file list is not a mapping"]
    return out + [why for why in (_manifest_entry_problem(P, f) for f in files) if why]


def repo_commit() -> str:
    try:
        rev = subprocess.run(["git", "-C", str(REPO), "rev-parse", "HEAD"], capture_output=True, text=True,
                             check=True, stdin=subprocess.DEVNULL, timeout=30).stdout.strip()
        dirty = subprocess.run(["git", "-C", str(REPO), "status", "--porcelain"], capture_output=True,
                               text=True, stdin=subprocess.DEVNULL, timeout=30).stdout.strip()
        return rev + ("-dirty" if dirty else "")
    except Exception:
        return "unknown"


PAUSED_REASON = "installed paused (practice default); resume explicitly when ready"


ZONE_FIX = ("fix the hours in Ruby Controls (one valid save), then run `rubyctl reschedule --dry-run` and "
            "`rubyctl reschedule`")


def job_timezone(P: dict, now: datetime | None = None) -> tuple[str | None, str]:
    """W2: the IANA zone Ruby's jobs are pinned to in this workspace, and where it came from (for the printed line).
    Valid ``ruby-controls/v4`` settings -> their ``hours.timezone`` (checked again with ``hours.zone``); absent, v1-v3
    or invalid v1-v3 / wrong-schema settings -> the legacy default, the ``timezone`` of ``jobs/jobs.json``
    (America/New_York). safety4 (audit3 F2): invalid v4 settings (``controls.Effective.fail_closed``) or a v4 zone
    this host cannot load -> ``None`` (zone unknown): callers refuse or fail, never repin the jobs to New York.
    Read-only: ``controls.effective`` never writes or raises."""
    from ruby import controls, hours as H
    legacy = next(j["timezone"] for j in spec()["jobs"] if j.get("timezone"))
    eff = controls.effective(P["data"], now or datetime.now(timezone.utc))
    if eff.source_state == "ok" and eff.v4:
        tz = eff.hours.get("timezone")
        try:
            H.zone(tz)
        except H.HoursError:
            return None, f"unknown (settings zone unusable here; {ZONE_FIX})"
        return str(tz), f"settings rev {eff.revision}"
    if eff.fail_closed:
        return None, f"unknown (v4 settings refused: {eff.code}; {ZONE_FIX})"
    if eff.source_state == "invalid":
        return legacy, f"legacy default (settings refused: {eff.code})"
    return legacy, "legacy default" + ("" if eff.source_state == "absent" else " (settings before v4)")


def _want_tz(job: dict, zone: str) -> str | None:
    """A job that pins a timezone in ``jobs/jobs.json`` runs on the workspace zone; one that pins none inherits."""
    return zone if job.get("timezone") else None


def _create_job(cj, job: dict, failure_deliver, *, paused: bool = True, zone: str | None = None):
    """Create one Ruby job. Jobs are created PAUSED unless the operator explicitly opted in (``--activate`` /
    ``--live``): a fresh install schedules nothing and makes no outbound call until then. *zone*: the workspace
    zone (:func:`job_timezone`); ``None`` keeps the ``jobs/jobs.json`` default."""
    tz = _want_tz(job, zone) if zone else job.get("timezone")
    extra = {"timezone": tz} if tz else {}   # Controls v4: Ruby's clock, pinned per job
    if paused:
        extra.update(paused=True, paused_reason=PAUSED_REASON)
    return cj.create_job(prompt="", schedule=job["schedule"], name=job["name"], deliver=job["deliver"],
                         script=job["script"], enabled_toolsets=job.get("enabled_toolsets", []),
                         no_agent=bool(job.get("no_agent", False)), failure_deliver=failure_deliver,
                         catch_up=False, **extra)


def _save(P: dict, manifest: dict) -> None:
    P["manifest"].write_text(json.dumps(manifest, indent=1), encoding="utf-8")


def mode_line(data: Path) -> str:
    """``mode shadow (ramp week1; set by install-default at …)`` — or why the config cannot be read. Read-only."""
    from ruby import paths as rpaths

    try:
        cfg = rpaths.load_config(data)
    except rpaths.ConfigError as exc:
        return f"config invalid: {exc}"
    return (f"mode {cfg['mode']} (ramp {cfg['ramp']}; set by {cfg.get('mode_set_by') or '-'} at "
            f"{cfg.get('mode_set_at') or '-'})")


def _install_mode_plan(data: Path, shadow: bool, live: bool = False) -> str:
    from ruby import paths as rpaths

    if (data / "config.json").exists():
        try:
            mode = rpaths.load_config(data)["mode"]
        except rpaths.ConfigError:
            mode = "invalid"
        return f"existing config.json kept (mode {mode})"
    if live:
        return "mode pilot (ramp week1, install --live: explicit live opt-in)"
    if shadow:
        return "mode shadow (practice mode, install --shadow)"
    return "mode shadow (practice mode, install default; live needs `install --live` or `mode pilot`)"


# The two owner switches of Goals and of the "What Ruby should bring up" notes. Controls never writes them.
GUIDANCE = {"goals": "goals", "notes": "steering"}


def _guidance_switch(kind: str) -> tuple[str, str]:
    from ruby import goals, steering
    return (goals.SWITCH_FILE, goals.SCHEMA_ID) if kind == "goals" else (steering.SWITCH_FILE, steering.SWITCH_SCHEMA)


def _guidance_mode(data: Path, kind: str) -> str:
    """``on`` / ``off`` / ``invalid`` as Ruby itself reads the switch."""
    from ruby import goals, steering
    if kind == "goals":
        try:
            return goals.load_switch(data)
        except goals.GoalError:
            return "invalid"
    mode = steering.switch(data)
    return mode if mode in steering.MODES else "invalid"


def _set_guidance(data: Path, kind: str, mode: str) -> None:
    from ruby import controls
    name, schema = _guidance_switch(kind)
    controls._atomic_write(controls._cdir(data, create=True), name, {"schema": schema, "mode": mode})


def _never_had_ruby(P: dict) -> bool:
    """Nothing Ruby keeps is here, not even one file: only then does install turn Goals and the notes on. Uninstall
    leaves ``controls/``, ``goals/`` and the notes page in the workspace, so a reinstall is not new."""
    from ruby import goals, steering
    names = (*state_names(), "controls", goals.GOALS_DIR, steering.FILE)
    return not any(os.path.lexists(P["data"] / n) for n in names) and not os.path.lexists(P["profile"] / "ruby-archive")


def _open_guidance_store(data: Path) -> None:
    """The store a goal needs, created empty when there is none. Called before ``controls/`` exists: opening a store
    makes the workspace owner-only only while it holds nothing but Ruby's own files. Never through a link."""
    from ruby import controls, store
    p = store.db_path(data)
    if os.path.lexists(p):
        if not stat.S_ISREG(os.lstat(p).st_mode):
            raise controls.ControlsError("unsafe_path")
        if os.lstat(p).st_size:   # an empty file is a creation that was cut short: finished below
            return
    store.open_store(data).close()


def _start_guidance(data: Path) -> str:
    """Brand-new install: an empty store and both switches on. A failure here never fails the install: it leaves both
    as the commands can still set them, and says so."""
    import sqlite3
    from ruby import controls
    try:
        _open_guidance_store(data)
        for kind in GUIDANCE:
            _set_guidance(data, kind, "on")
    except (controls.ControlsError, OSError, sqlite3.Error) as exc:
        return (f"goals and notes: could not be turned on ({type(exc).__name__}); "
                "run `rubyctl.py goals on` and `rubyctl.py notes on` after the install")
    return "goals and notes: on (new install)"


def _scheduler_safe(P: dict) -> bool:
    """Fail closed: every scheduler-touching command (install, upgrade, reschedule, uninstall, status, verify) first
    proves Ruby's scheduler guard can read the profile cron store safely. A guard that cannot even load on this
    platform (e.g. a POSIX-only lock primitive on native Windows) refuses with a reason instead of a traceback, and
    nothing is written."""
    try:
        from ruby import ideas
    except ImportError as exc:
        print(f"REFUSED: Ruby scheduler guard unavailable on this platform ({os.name}: "
              f"{type(exc).__name__}: {exc}); nothing was changed")
        return False
    try:
        ideas.snapshot(P["profile"])
    except ideas.IdeasError as exc:
        print(f"REFUSED: unsafe or unreadable Ruby scheduler ({exc.code})")
        return False
    except (AttributeError, NotImplementedError, OSError) as exc:   # POSIX-only flag/call on this platform
        print(f"REFUSED: unsafe or unreadable Ruby scheduler (platform_unsupported: {type(exc).__name__})")
        return False
    return True


# Zone names this computer may report under an old name (ICU still uses some), and the UTC family, mapped to the
# current IANA name the install note gives. The same list as ZONE_RENAMED in controls/desktop/plugin.js (the Setup step's
# pre-fill and the Schedule zone picker); tests/test_install_zone_question.py compares the two.
ZONE_RENAMED = {
    "Asia/Calcutta": "Asia/Kolkata", "Asia/Katmandu": "Asia/Kathmandu", "Asia/Saigon": "Asia/Ho_Chi_Minh",
    "Asia/Rangoon": "Asia/Yangon", "Europe/Kiev": "Europe/Kyiv", "America/Godthab": "America/Nuuk",
    "Atlantic/Faeroe": "Atlantic/Faroe", "Asia/Ulan_Bator": "Asia/Ulaanbaatar", "Pacific/Enderbury": "Pacific/Kanton",
    "Pacific/Truk": "Pacific/Chuuk", "Pacific/Ponape": "Pacific/Pohnpei", "Asia/Dacca": "Asia/Dhaka",
    "Asia/Thimbu": "Asia/Thimphu",
    "America/Buenos_Aires": "America/Argentina/Buenos_Aires", "America/Cordoba": "America/Argentina/Cordoba",
    "America/Catamarca": "America/Argentina/Catamarca", "America/Jujuy": "America/Argentina/Jujuy",
    "America/Mendoza": "America/Argentina/Mendoza", "America/Indianapolis": "America/Indiana/Indianapolis",
    "America/Louisville": "America/Kentucky/Louisville", "America/Coral_Harbour": "America/Atikokan",
    "Africa/Asmera": "Africa/Asmara",
    **dict.fromkeys(("Etc/UTC", "Etc/UCT", "Etc/GMT", "Etc/GMT0", "Etc/GMT+0", "Etc/GMT-0", "Etc/Greenwich",
                     "Etc/Universal", "Etc/Zulu", "GMT", "GMT0", "GMT+0", "GMT-0", "Greenwich", "UCT", "Universal",
                     "Zulu"), "UTC"),
}


def _zone_file_name(path: str) -> str:
    """The zone a tz file path names (``.../zoneinfo/Area/City`` -> ``Area/City``), or "". A path outside a zoneinfo
    tree (such as /etc/localtime) is followed link by link until the first path inside a zoneinfo tree, and no further:
    a zone file that is itself a tz link (Europe/Oslo -> Berlin) keeps its own name, as the computer's settings chose it."""
    for _ in range(40):   # a link loop (or a very long chain) reads as unread
        if "/zoneinfo/" in path:
            return path.rsplit("/zoneinfo/", 1)[1]
        try:
            target = os.readlink(path)
        except OSError:
            return ""
        path = os.path.normpath(os.path.join(os.path.dirname(path), target))
    return ""


# tz backward links whose tz target is a zone merged across countries, while ICU (and so Ruby Controls) names the
# country's own zone (Iceland -> Atlantic/Reykjavik, not Africa/Abidjan). Found by comparing every tz name with node 24 /
# ICU 79.1; every other link maps to its tz target the same way ICU does.
_LINK_COUNTRY_ZONE = {"Iceland": "Atlantic/Reykjavik", "Africa/Timbuktu": "Africa/Bamako",
                      "America/Virgin": "America/St_Thomas", "Antarctica/South_Pole": "Antarctica/McMurdo",
                      "Atlantic/Jan_Mayen": "Arctic/Longyearbyen", "Pacific/Yap": "Pacific/Chuuk"}


def _zone_names():
    """``(zone.tab names, {link: target})`` from the tz database this Python reads zones from (its TZPATH, then the
    ``tzdata`` package), or None when no zone.tab is found. zone.tab plus UTC is the list Ruby Controls offers (ICU's
    zones under their current names); the links (tzdata.zi ``L`` lines) say which zone an old name points to."""
    import zoneinfo
    tab = links = None
    for d in zoneinfo.TZPATH:
        try:
            tab = (Path(d) / "zone.tab").read_text(encoding="utf-8")
        except (OSError, ValueError):
            continue
        try:
            links = (Path(d) / "tzdata.zi").read_text(encoding="utf-8")
        except (OSError, ValueError):
            links = ""
        break
    if tab is None:
        try:
            from importlib import resources
            root = resources.files("tzdata").joinpath("zoneinfo")
            tab = root.joinpath("zone.tab").read_text(encoding="utf-8")
            try:
                links = root.joinpath("tzdata.zi").read_text(encoding="utf-8")
            except (OSError, ValueError):
                links = ""
        except Exception:  # noqa: BLE001 — no tzdata package: no list
            return None
    names = frozenset(f[2] for f in (line.rstrip("\r\n").split("\t") for line in tab.splitlines())
                      if len(f) >= 3 and not f[0].startswith("#"))
    pairs = {}
    for line in links.splitlines():
        f = line.split()
        if len(f) == 3 and f[0] == "L":
            pairs[f[2]] = f[1]
    return names, pairs


def _computer_zone(raw: str) -> tuple[str | None, str]:
    """The zone Ruby Controls would fill in for a computer on ``raw`` -> ``(name, "")``, or ``(None, "unread")`` /
    ``(None, "unsupported")`` as Controls' ``startComputerZone`` says. Controls gets the zone from ICU, which names a
    tz link by its main zone (US/Eastern -> America/New_York), maps it through ZONE_RENAMED and fills it in only when
    its list offers it, so: a zone.tab name (or UTC) stays, a link is followed to its zone, anything else is not used."""
    if not raw:
        return None, "unread"
    names = _zone_names()
    if names is None:
        return None, "unread"
    tab, links = names
    name = ZONE_RENAMED.get(raw) or _LINK_COUNTRY_ZONE.get(raw, raw)
    for _ in range(8):
        if name == "UTC" or name in tab:
            return name, ""
        if name not in links:
            break
        name = ZONE_RENAMED.get(links[name], links[name])
    if not re.fullmatch(r"UTC|[A-Za-z][A-Za-z0-9_+\-]*(/[A-Za-z0-9_+\-]+)+", ZONE_RENAMED.get(raw, raw)):
        return None, "unread"
    return None, "unsupported"


def install(home: Path, dry: bool, shadow: bool = False, live: bool = False, activate: bool = False, production: bool = False) -> int:
    """Fresh install. Default = practice (shadow) mode with every Ruby job created PAUSED: nothing runs, nothing is
    sent and no outbound call is made until the operator opts in (``--activate`` resumes-on-create the jobs;
    ``--live`` additionally starts in pilot at the week-1 ramp and implies ``--activate``)."""
    activate = activate or live
    P = paths(home)
    if not _scheduler_safe(P) or not _spaces_preflight(P):
        return 2
    from ruby import ideas
    if (P["data"] / ideas.DIRNAME).exists():
        print("REFUSED: unarchived Ideas state; reconcile before reinstall")
        return 2
    from ruby import mission_jobs
    if any(os.path.lexists(P["data"] / n) for n in (mission_jobs.DIRNAME, "missions", "mission_authority")):
        print("REFUSED: unarchived mission state; reconcile before reinstall")
        return 2
    S = spec()
    if not P["profile"].is_dir():
        print(f"REFUSED: profile {PROFILE!r} does not exist at {P['profile']} (create the profile first)")
        return 2
    reason = hermes_incompatibility(P)
    if reason:
        print(f"REFUSED: incompatible {reason}")
        return 2
    if P["manifest"].exists():
        print(f"REFUSED: already installed (manifest {P['manifest']}). Use upgrade, or uninstall first.")
        return 2
    problems = tree_problems(P)
    for dst_s, src in targets(P).items():
        dst = Path(dst_s)
        if dst.exists() and not _linked_below_profile(P, dst) and sha(dst) != sha(src):
            problems.append(f"file exists and differs: {dst}")
    if P["root_plugin"].exists():
        problems.append(f"{PLUGIN} is installed in the root plugins dir ({P['root_plugin']}); it must be ruby-only")
    problems += model_plugin_hazards(P) + model_plugin_hazards(P, IMSG_PLUGIN)
    model_was_enabled = model_plugin_enabled(P)
    cj = cron_api(P["profile"])
    existing = list(ideas.snapshot(P["profile"]).values())
    tagged = [j["id"] for j in existing if str(j.get("name", "")).startswith(S["tag"])]
    if tagged:
        problems.append(f"jobs already carry the {S['tag']} tag: {tagged}")
    zone, zsrc = job_timezone(P)
    if zone is None:
        problems.append(f"jobs timezone {zsrc}")
    if problems:
        print("REFUSED:\n  " + "\n  ".join(problems))
        return 2

    def zone_question() -> list[str]:
        """Issue #3: no zone was ever chosen here (no settings file), so ask for one, naming this computer's own zone
        under its current name. Text only: nothing is saved; the person chooses and confirms it in Ruby Controls."""
        from ruby import hours as H
        raw = os.environ.get("TZ", "").lstrip(":")
        if not raw or raw.startswith("/"):   # no TZ (or a file path): the zone file the computer's clock uses
            raw = _zone_file_name(raw or "/etc/localtime")
        name, why = _computer_zone(raw)
        where = "choose yours in Ruby Controls under Setup, in First goal and topics, or under Schedule"
        out = [f"time zone: not chosen yet; Ruby uses {zone} until you choose one."]
        if why == "unread":
            return out + [f"This computer's time zone could not be read, so nothing is filled in. Please {where}."]
        try:
            if name is None:
                raise H.HoursError("invalid:hours_timezone")
            H.zone(name)
        except H.HoursError:
            return out + [f"This computer's time zone ({raw}) is not one Ruby can use, so nothing is filled in. "
                          f"Please {where}."]
        if name == zone:
            return out + [f"This computer is on {name} too. To use another zone, choose it in Ruby Controls under Setup, "
                          "in First goal and topics, or under Schedule. Nothing is saved until you confirm it there."]
        return out + [f"This computer is on {name}. Ruby Controls asks for it under Setup, in First goal and topics, "
                      f"filled in with {name}, if you have no goals or notes yet; otherwise choose it under Schedule. "
                      "Nothing is saved until you confirm it there.",
                      f"After you save a zone other than {zone}, run `rubyctl.py reschedule` so the evening summary and "
                      "overnight jobs follow it."]

    ask_zone = zone_question() if zsrc == "legacy default" else []
    plan = [f"copy {src.relative_to(REPO)} -> {dst}" for dst, src in targets(P).items()]
    plan.append(f"config: {_install_mode_plan(P['data'], shadow, live)}")
    if ask_zone:
        plan.append(" ".join(ask_zone))
    new_here = _never_had_ruby(P)
    if new_here:
        plan.append("goals and notes: on (new install); turn off with `goals off` / `notes off`")
    if production:   # planning firewall: strict production policy + store binding, checked before anything is written
        from ruby import planning_boundary
        ok, lines = planning_boundary.provision(P["data"], datetime.now().astimezone(), dry=True)
        if not ok:
            print("REFUSED:\n  " + "\n  ".join(lines))
            return 2
        plan += lines
    plan.append(f"enable plugin {PLUGIN} for profile {PROFILE} only ({with_profile_home(P['profile'], 'hermes plugins enable ' + PLUGIN)})")
    plan.append(f"plugin {MODEL_PLUGIN}: files only, NOT enabled (opt-in: you enable it and add its trust settings)")
    state = "active (explicit opt-in)" if activate else "PAUSED until explicit opt-in"
    plan += [f"create job {j['name']!r} ({j['schedule']}, deliver {j['deliver']}, no_agent {j.get('no_agent')}, {state})"
             for j in S["jobs"]]
    plan.append("optional mission job: not created (only `rubyctl missions enable` registers it)")
    if dry:
        print("DRY RUN\n  " + "\n  ".join(plan) + f"\n  baseline jobs in profile store: {len(existing)}")
        return 0

    ts = stamp()
    P["data"].mkdir(parents=True, exist_ok=True)
    snapshot = None
    if P["jobs_json"].exists():
        P["backups"].mkdir(parents=True, exist_ok=True)
        snapshot = P["backups"] / f"jobs-before-ruby-{ts}.json"
        shutil.copy2(P["jobs_json"], snapshot)
    manifest = {"installed_at": datetime.now().astimezone().isoformat(timespec="seconds"), "repo": str(REPO),
                "commit": repo_commit(), "hermes_home": str(home), "profile": PROFILE,
                "cron_snapshot": str(snapshot) if snapshot else None,
                "baseline_job_ids": sorted(j["id"] for j in existing), "files": {}, "jobs": {},
                "upgrade_backups": []}
    _save(P, manifest)  # first, and after every step: a partial install is always uninstallable
    print(f"config: {_install_mode_plan(P['data'], shadow, live)}")
    from ruby import paths as rpaths
    rpaths.install_config(P["data"], shadow=shadow, live=live, now=datetime.now().astimezone())  # keeps existing
    if production:
        from ruby import planning_boundary
        ok, lines = planning_boundary.provision(P["data"], datetime.now().astimezone())
        print("\n".join(lines))
        if not ok:
            return 2
    if new_here:
        from ruby import conversations
        conversations.install_default(P["data"], home)
        print(_start_guidance(P["data"]))
    for dst_s, src in targets(P).items():
        dst = Path(dst_s)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        manifest["files"][str(dst)] = sha(dst)
        _save(P, manifest)
    with cj.use_cron_store(P["profile"]):
        zone, zsrc = job_timezone(P)
        print(f"jobs: timezone {zone} ({zsrc})")
        for job in S["jobs"]:
            rec = _create_job(cj, job, S.get("failure_deliver"), paused=not activate, zone=zone)
            manifest["jobs"][job["key"]] = rec["id"]
            _save(P, manifest)
    _enable_plugin(P, manifest)
    _keep_model_opt_in(P, model_was_enabled)
    if not activate:
        print("jobs: created PAUSED (practice default). Nothing runs until you opt in: "
              f"{with_profile_home(P['profile'], 'hermes cron resume <job id>')} for each job listed below.")
    if ask_zone:
        print("\n  ".join(ask_zone))
    return verify_installed(home, cj)


def _enable_plugin(P: dict, manifest: dict) -> None:
    ok, out = plugin_cli(P["profile"], "enable")
    manifest["plugin"] = {"name": PLUGIN, "enabled_via_cli": ok}
    _save(P, manifest)
    if not ok:
        print(f"plugin enable failed: {out}")


def _keep_model_opt_in(P: dict, was_enabled: bool) -> None:
    """``ruby_model`` must end an install / upgrade exactly as enabled as it started: if this command's own Hermes
    calls (the ``ruby_feedback`` enable, a config migration it triggered) put it on ``plugins.enabled``, take it off
    again through the CLI. Never enables anything."""
    if was_enabled or not model_plugin_enabled(P):
        return
    ok, detail = disable_plugin(P, MODEL_PLUGIN)
    print(f"plugin {MODEL_PLUGIN} was enabled as a side effect of this command; " +
          (f"disabled again ({detail})" if ok else f"could NOT disable it ({detail}): HOLD Ruby and disable it"))


def verify_installed(home: Path, cj=None) -> int:
    P = paths(home)
    if not _scheduler_safe(P):
        return 1
    from ruby import ideas
    m = json.loads(P["manifest"].read_text(encoding="utf-8"))
    want_jobs = {j["key"]: j for j in spec()["jobs"]}
    cj = cj or cron_api(P["profile"])
    bad = tree_problems(P, m)
    for f, h in m["files"].items():
        if _manifest_entry_problem(P, f):
            continue   # never read through an escaping or linked entry; reported above
        if not Path(f).exists() or sha(Path(f)) != h:
            bad.append(f"file missing/changed: {f}")
    expected_files = set(targets(P))
    if set(m["files"]) != expected_files:
        bad.append(f"installed file set differs from repo package: "
                   f"missing {sorted(expected_files - set(m['files']))}, extra {sorted(set(m['files']) - expected_files)}")
    pending: list = []
    zone, zsrc = job_timezone(P)
    with cj.use_cron_store(P["profile"]):
        stored = ideas.snapshot(P["profile"])
        # All of Ruby's zone-pinned jobs on one (other) valid zone = an earlier selection the settings have since
        # moved away from (a Controls save never reschedules). Mixed zones stay a plain fault.
        # safety4 (audit3 F3): a moved settings zone is no longer a NOTE. Digest and dream fire only on their cron
        # hours in the job's zone, so jobs left on another zone silently never reach the user's evening / night:
        # verify FAILS with the exact reschedule step (nothing is repinned here). An unknown zone (invalid v4
        # settings) fails too. A missing pin stays pending only while the settings zone is the legacy default.
        legacy = next(j["timezone"] for j in want_jobs.values() if j.get("timezone"))
        pinned = {(stored.get(m["jobs"].get(k)) or {}).get("timezone") for k, w in want_jobs.items() if w.get("timezone")}
        moved = len(pinned) == 1 and None not in pinned
        if zone is None:
            bad.append(f"jobs timezone {zsrc}")
        for key, want in want_jobs.items():
            jid = m["jobs"].get(key)
            j = stored.get(jid)
            if j is None:
                bad.append(f"job missing: {key} {jid}")
                continue
            expr = (j.get("schedule") or {}).get("expr")
            want = {**want, "timezone": _want_tz(want, zone)} if "timezone" in want else want
            for field in JOB_FIELDS:
                if field == "timezone" and zone is None:
                    continue                                   # reported once above
                if field in want and j.get(field) != want[field]:
                    if field == "timezone" and j.get(field) is None and want[field] == legacy:
                        pending.append(f"job {jid} timezone not pinned yet")   # v4: `rubyctl reschedule` pins it
                        continue
                    if field == "timezone" and want[field] and (moved or j.get(field) is None):
                        bad.append(f"job {key} {jid} timezone {j.get(field)!r}, settings now {want[field]!r}: "
                                   f"{key} will not run in your hours until you run `rubyctl reschedule` "
                                   "(preview with `rubyctl reschedule --dry-run`)")
                        continue
                    bad.append(f"job {jid} {field}={j.get(field)!r} want {want[field]!r}")
            if expr != want["schedule"]:
                if key == "tick" and expr == LEGACY_TICK:
                    pending.append(f"job {jid} still on the legacy grid {expr!r}")   # narrower grid, gated by hours
                else:
                    bad.append(f"job {jid} schedule={expr!r} want {want['schedule']!r}")
        if not ideas.runner_installed(P["profile"]):
            bad.append("missing or changed packaged Ideas runner")
        idea_jobs = []
        try:
            reg = ideas.load_registry(P["data"])
            for row in reg["routines"]:
                if ideas.ownership(row, stored)[0] != "ok" or stored[row["job_id"]]["enabled"] != row["enabled"]:
                    bad.append(f"Ideas job missing or changed: {row['id']}")
                else:
                    idea_jobs.append(row["job_id"])
                    if zone is not None and ideas.routine_zone(row) != zone:   # still runs, on its earlier clock
                        pending.append(f"routine {row['id']} still on {ideas.routine_zone(row)}")
            if reg.get("pending") is not None:
                bad.append("interrupted Ideas commit")
        except ideas.IdeasError:
            bad.append("Ideas registry unreadable")
        mission_ids, mission = _verified_mission_job(P, stored, bad)
        notice_ids, notice = _native_notice_jobs(P, stored, bad)
        expected_ids = [*m["baseline_job_ids"], *m["jobs"].values(), *idea_jobs, *mission_ids, *notice_ids]
        if set(stored) != set(expected_ids) or len(expected_ids) != len(set(expected_ids)):
            bad.append("profile job IDs differ from baseline, manifest and verified Ideas and mission ownership")
        total = len(stored) - len(idea_jobs) - len(mission_ids) - len(notice_ids)
    if pending:
        print("NOTE reschedule pending (run `rubyctl reschedule`): " + "; ".join(pending))
    expected = len(m["baseline_job_ids"]) + len(m["jobs"])
    print(f"installed: {len(m['files'])} files in {P['scripts']}, jobs {m['jobs']} (commit {m.get('commit')})")
    print(f"jobs timezone: {zone or 'unknown'} ({zsrc})")
    print(f"profile job count {total} (baseline {len(m['baseline_job_ids'])} + ruby {len(m['jobs'])} = {expected})"
          + (f"; plus {len(idea_jobs)} Ideas routine job(s)" if idea_jobs else "")
          + (f"; plus 1 optional mission job ({mission})" if mission_ids else "")
          + (f"; plus {len(notice_ids)} native notice job(s)" if notice_ids else ""))
    print(notice)
    print(f"hold: {'ON' if P['hold'].exists() else 'off'}")
    print(mode_line(P["data"]))
    enabled = plugin_enabled(P)
    print(f"plugin {PLUGIN}: {'enabled' if enabled else 'NOT enabled'} in {P['config_yaml']}")
    if not enabled:
        bad.append(f"plugin not enabled for profile {PROFILE}: {PLUGIN}")
    if P["root_plugin"].exists():
        bad.append(f"{PLUGIN} also present in the root plugins dir: {P['root_plugin']}")
    print(model_plugin_line(P))
    bad += model_plugin_hazards(P) + model_plugin_hazards(P, IMSG_PLUGIN)
    if total != expected:
        bad.append(f"profile job count {total} != expected {expected}")
    if bad:
        print("VERIFY FAILED:\n  " + "\n  ".join(bad))
        return 1
    print("VERIFY OK")
    return 0


def _native_notice_jobs(P: dict, stored: dict, bad: list) -> tuple[list[str], str]:
    """``(ids, status line)`` of the stored jobs that run the packaged notice entry. ``ruby.native_jobs`` owns, pins
    and guards that job (its entry prints nothing for any other job); verify checks the count against the native
    status: none without a native choice (``off``), never more than one, and an ``invalid`` state fails. Read-only;
    the line names the platform only, never the pinned target."""
    ids = sorted(jid for jid, job in stored.items() if job.get("script") == NOTICE_ENTRY)
    try:
        st = _notice_call(P, "status", P["data"])
    except Exception as exc:  # noqa: BLE001 — reported by code only
        bad.append(f"native notices status unreadable ({_notice_error(exc)})")
        return ids, "native notices: unknown"
    if st["state"] == "off" and ids:
        bad.append(f"native notice job(s) {ids} without a native notice choice")
    if len(ids) > 1:
        bad.append(f"more than one native notice job: {ids}")
    if st["state"] == "invalid":
        bad.append("native notice settings invalid (messages stay held; see `rubyctl notices status`)")
    return ids, f"native notices: {st['state']}" + (f" ({st['selected']})" if st["selected"] else "")


def _verified_mission_job(P: dict, stored: dict, bad: list) -> tuple[list[str], str | None]:
    """``([job id], state)`` for the optional mission job Ruby owns exactly as registered, else ``([], None)``; a
    registered job that is missing or changed, or an interrupted registration, is reported in *bad*."""
    from ruby import mission_jobs
    try:
        reg = mission_jobs.load(P["data"])
        if reg["pending"] is not None:
            bad.append("interrupted mission job registration (run `rubyctl missions recover`)")
            return [], None
        status, _job = mission_jobs.ownership(reg, stored)
    except mission_jobs.MissionJobError as exc:
        bad.append(f"mission job registry unreadable ({exc.code})")
        return [], None
    if reg["job_id"] is None:
        return [], None
    if status != "ok":
        bad.append(f"mission job missing or changed: {reg['job_id']} ({status})")
        return [], None
    return [reg["job_id"]], reg["state"]


def mission_line(P: dict) -> str:
    """One read-only status line for the optional mission job (never creates anything)."""
    from ruby import mission_jobs
    st = mission_jobs.status(P["profile"])
    if not st["ok"]:
        return f"mission job: unavailable ({st['code']})"
    if st["job_id"] is None:
        return "mission job: not registered (optional; `rubyctl missions enable`)" + (
            f"; interrupted {st['pending']} (run `rubyctl missions recover`)" if st["pending"] else "")
    return (f"mission job: {st['state']} {st['job_id']} ownership {st['ownership']} scheduler {st['scheduler']} "
            f"next {st['next_run_at'] or '-'}" + (f"; interrupted {st['pending']}" if st["pending"] else "")
            + ("" if st["worker_installed"] else "; worker NOT installed (fires refuse)"))


def _ruby_now() -> datetime:
    """Ruby's scheduler clock (``RUBY_NOW`` in tests), the one the mission job and the bridge run on."""
    from ruby import ideas
    return ideas._now()


def mission_actions_line(P: dict) -> str:
    """One read-only, content-free line for Beta 5 mission actions (``mission_bridge.status``: never creates
    anything; unresolved Hands receipts stay visible while mission actions are off)."""
    from ruby import mission_bridge
    if not os.path.lexists(P["data"] / mission_bridge.STATE):
        return "mission actions: not enrolled (off; `scripts/ruby_mission_offer.py enroll` opts in)"
    try:
        st = mission_bridge.status(P["data"], now=_ruby_now())
    except Exception as exc:  # noqa: BLE001 — fixed text only
        return f"mission actions: unavailable ({type(exc).__name__})"
    if not st.get("ok"):
        return f"mission actions: unavailable ({st.get('code')})"
    offers = st.get("offers") or []
    live = sum(1 for o in offers if o.get("state") in mission_bridge.LIVE_STATES)
    unresolved = sum(1 for o in offers if o.get("resolution") in ("unresolved", "in_flight"))
    return (f"mission actions: {'on' if st.get('enabled') else 'off (' + str(st.get('code')) + ')'}; "
            f"open offers {live}; unresolved {unresolved}; revocations pending {st.get('revocations_pending', 0)}")


def revoke_mission_actions(P: dict) -> tuple[bool, str]:
    """Beta 5: revoke every outstanding mission approval at Hands (``mission_bridge.invalidate``: a latched ``all``
    revocation per profile) before mission scheduling is disabled or Ruby is uninstalled. ``(ok, line)``; ok is
    False only when Hands' queue exists but the revocation could not be proven to reach it. Never enrolls or
    creates anything: without ``mission_authority`` there is nothing to revoke."""
    from ruby import mission_bridge
    if not os.path.lexists(P["data"] / mission_bridge.STATE):
        return True, "mission actions: not enrolled (nothing to revoke)"
    try:
        if mission_bridge.invalidate(P["data"], now=_ruby_now()):
            return True, "mission actions: every outstanding approval revoked at Hands"
    except Exception as exc:  # noqa: BLE001 — fixed text only
        return False, f"mission actions: revocation failed ({type(exc).__name__})"
    if not os.path.lexists(mission_bridge.queue_root(P["data"])):
        return True, "mission actions: revocation latched; Hands' queue is absent, so nothing queued can run"
    return False, "mission actions: revocation NOT confirmed at Hands"


def missions_cmd(home: Path, rest: list[str], dry: bool, as_json: bool) -> int:
    """Beta 5 (G): explicit lifecycle of the optional mission job (see ``ruby/mission_jobs.py``). ``status`` and
    ``--dry-run`` are read-only; ``enable`` / ``disable`` / ``remove`` / ``recover`` need an installed Ruby."""
    from ruby import mission_jobs
    P = paths(home)
    verb = rest[0] if rest else "status"
    if verb not in MISSION_VERBS or len(rest) > 1:
        print("usage: rubyctl.py missions status|enable|disable|remove|recover [--dry-run] [--json]")
        return 2
    if not P["profile"].is_dir():
        print(f"REFUSED: profile {PROFILE!r} does not exist at {P['profile']}")
        return 2
    if not _scheduler_safe(P):
        return 2
    reason = hermes_incompatibility(P)
    if reason:
        print(f"REFUSED: incompatible {reason}")
        return 2
    if verb == "status":
        doc = mission_jobs.status(P["profile"])
    elif dry:
        doc = mission_jobs.preview(P["profile"], verb)
    else:
        if not P["manifest"].exists():
            print("REFUSED: Ruby is not installed in this profile (no manifest); nothing was changed")
            return 2
        unsafe = tree_problems(P, json.loads(P["manifest"].read_text(encoding="utf-8")))
        if unsafe:
            print("REFUSED (nothing was changed):\n  " + "\n  ".join(unsafe))
            return 2
        revoked = None
        if verb in ("disable", "remove"):
            # Beta 5: outstanding mission approvals are revoked at Hands BEFORE scheduling stops. A revocation that
            # cannot be confirmed still lets the job stop (that only narrows); it stays latched and every Ruby tick
            # retries it, and the command reports the failure.
            revoked = revoke_mission_actions(P)
            if not as_json:
                print(revoked[1])
        doc = getattr(mission_jobs, verb)(P["profile"], cj=cron_api(P["profile"]))
        if revoked is not None:
            doc = dict(doc, revoked=revoked[0])
            if doc.get("ok") and not revoked[0]:
                doc = dict(doc, ok=False, code="revocation_unconfirmed")
    if as_json:
        print(json.dumps(doc, sort_keys=True))
    elif doc.get("code") == "revocation_unconfirmed":
        print(f"MISSIONS {verb.upper()} DONE: state {doc['state']}, job {doc['job_id'] or '-'}; but the mission "
              "revocation is NOT confirmed at Hands (retried by every Ruby tick; HOLD Ruby to stop everything now)")
    elif not doc.get("ok"):
        print(f"REFUSED: {doc['code']}" + ("".join(f"\n  {e}" for e in doc.get("effects", []))))
    elif verb == "status":
        print(mission_line(P))
        print(doc["note"])
    elif dry:
        print("DRY RUN MISSIONS " + verb + "\n  " + "\n  ".join(doc["effects"]))
    else:
        print(f"MISSIONS {verb.upper()} OK: state {doc['state']}, job {doc['job_id'] or '-'}"
              + ("" if doc["changed"] else " (nothing to do)"))
        if verb == "enable":
            print(mission_jobs.NOTE)
    return 0 if doc.get("ok") else 2


def reschedule(home: Path, dry: bool) -> int:
    """Controls v4 (P1.4): bring the schedule and timezone of Ruby's EXISTING jobs to ``jobs/jobs.json`` (the full-day
    tick grid, Ruby's clock pinned per job) through the supported cron API (``update_job``). A separate, explicit
    operator step (``upgrade`` never touches existing jobs). Prints one line per job; ``--dry-run`` changes nothing.
    Routines (Goals & routines) move to the same zone through ``ideas.move_routine``, one at a time; one that cannot
    be moved is named and left alone, and the command exits 1."""
    P = paths(home)
    if not _scheduler_safe(P):
        return 2
    reason = hermes_incompatibility(P)
    if reason:
        print(f"REFUSED: incompatible {reason}")
        return 2
    S = spec()
    manifest = json.loads(P["manifest"].read_text(encoding="utf-8"))
    cj = cron_api(P["profile"])
    from ruby import ideas
    zone, zsrc = job_timezone(P)
    if zone is None:                       # safety4: never move the jobs to New York in place of an unknown zone
        print(f"REFUSED: jobs timezone {zsrc}; nothing was changed")
        return 2
    stored = ideas.snapshot(P["profile"])
    plan = []
    with cj.use_cron_store(P["profile"]):
        for job in S["jobs"]:
            jid = manifest["jobs"].get(job["key"])
            cur = stored.get(jid)
            if cur is None:
                print(f"REFUSED: job missing: {job['key']} {jid} (run upgrade first)")
                return 2
            have = ((cur.get("schedule") or {}).get("expr"), cur.get("timezone"))
            want = (job["schedule"], _want_tz(job, zone))
            if have != want:
                plan.append((jid, job, have, want))
        half, dead, routines, left = None, None, [], []
        try:
            reg = ideas.load_registry(P["data"])
            half = (reg["pending"] or {}).get("id")
            for r in ideas.zone_moves(reg, zone):
                state = ideas.move_state(reg, r, stored)
                if state == "ok":
                    routines.append(r)
                    continue
                left.append(f"routine {r['id']}: left alone ({state})")
                if r["id"] == half and state != "registry_pending":
                    dead = half
        except ideas.IdeasError as exc:
            left.append(f"routines: left alone ({exc.code})")
        engine = P["scripts"] / "ruby" / "ideas.py"
        if routines and not (engine.is_file() and sha(engine) == sha(REPO / "ruby" / "ideas.py")):
            # routines run on the installed engine; an older one would read a moved routine as changed by hand
            routines, left = [], [*left, "routines: left alone (installed Ruby differs from this copy; run upgrade first)"]
        # an interrupted move first: until it is finished no other routine may change
        routines.sort(key=lambda r: r["id"] != half)
        print(("DRY RUN RESCHEDULE" if dry else "RESCHEDULE") + (" (nothing to do)" if not (plan or routines or left)
                                                                 else "")
              + f" timezone {zone} ({zsrc})")
        for jid, job, have, want in plan:
            print(f"  reschedule job {job['key']} {jid}: {have[0]!r} tz {have[1]!r} -> {want[0]!r} tz {want[1]!r}")
        for r in routines:
            print(f"  reschedule routine {r['id']}: {r['time']} {r['days']} tz {ideas.routine_zone(r)!r} -> "
                  f"tz {zone!r}")
        for line in left:
            print("  " + line)
        if dry:
            return 0
        if dead:
            try:                               # an interrupted move that can no longer be finished: release the others
                ideas.move_routine(cj, P["profile"], dead, zone)
            except ideas.IdeasError:
                pass                           # named above
        for jid, job, have, want in plan:
            upd = {"schedule": want[0]}
            if want[1]:
                upd["timezone"] = want[1]
            if cj.update_job(jid, upd) is None:
                print(f"FAILED: update_job {jid}")
                return 1
            got = cj.get_job(jid)
            if ((got.get("schedule") or {}).get("expr"), got.get("timezone")) != want:
                print(f"FAILED: readback {jid}")
                return 1
    for r in routines:
        try:
            ideas.move_routine(cj, P["profile"], r["id"], zone)
        except ideas.IdeasError as exc:
            left.append(r["id"])
            print(f"FAILED: routine {r['id']} not moved ({exc.code})")
    if left:
        print("RESCHEDULE INCOMPLETE: Ruby's own jobs are done; the routines named above were not moved. A routine "
              "whose job was changed outside Ruby can be removed and set up again; otherwise run `rubyctl reschedule` "
              "again")
        return 1
    print("RESCHEDULE OK")
    return 0


def upgrade(home: Path, dry: bool, force: bool) -> int:
    P = paths(home)
    if not _scheduler_safe(P) or not _spaces_preflight(P):
        return 2
    S = spec()
    if not P["manifest"].exists():
        print("REFUSED: upgrade requires an existing manifest-based install")
        return 2
    reason = hermes_incompatibility(P)
    if reason:
        print(f"REFUSED: incompatible {reason}")
        return 2
    manifest = json.loads(P["manifest"].read_text(encoding="utf-8"))
    unsafe = tree_problems(P, manifest)
    if unsafe:
        print("REFUSED (nothing was changed):\n  " + "\n  ".join(unsafe))
        return 2
    hazards = model_plugin_hazards(P) + model_plugin_hazards(P, IMSG_PLUGIN)
    if hazards:
        print("REFUSED (nothing was changed):\n  " + "\n  ".join(hazards))
        return 2
    model_was_enabled = model_plugin_enabled(P)
    current = targets(P)
    conflicts, actions = [], []
    for dst_s, src in current.items():
        dst, expected = Path(dst_s), manifest["files"].get(dst_s)
        if dst.exists():
            actual = sha(dst)
            if expected and actual != expected and not force:
                conflicts.append(f"edited since install: {dst}")
            elif not expected and actual != sha(src) and not force:
                conflicts.append(f"unmanaged file differs: {dst}")
            actions.append(f"replace {dst}" if actual != sha(src) else f"keep {dst}")
        else:
            actions.append(f"copy {src} -> {dst}")
    retired = [f for f in manifest["files"] if f not in current]
    actions += [f"retire {f}" for f in retired]
    cj = cron_api(P["profile"])
    from ruby import ideas
    existing = ideas.snapshot(P["profile"])
    missing = [j for j in S["jobs"] if manifest["jobs"].get(j["key"]) not in existing]
    if missing and job_timezone(P)[0] is None:   # safety4: a recreated job is never pinned to New York instead
        print(f"REFUSED (nothing was changed): jobs timezone {job_timezone(P)[1]}")
        return 2
    actions += [f"create job {j['name']!r}" for j in missing]
    if not plugin_enabled(P):
        actions.append(f"enable plugin {PLUGIN} for profile {PROFILE} only")
    actions.append(f"plugin {MODEL_PLUGIN}: " + ("enabled by you; left enabled" if model_was_enabled
                                                 else "NOT enabled; left off (opt-in: you enable it)"))
    if conflicts:
        print("REFUSED:\n  " + "\n  ".join(conflicts) + "\n  (re-run with --force to back up and replace)")
        return 2
    if dry:
        print("DRY RUN UPGRADE\n  " + "\n  ".join(actions))
        return 0

    ts = stamp()
    backup_root = P["data"] / "upgrade-backups" / ts
    cron_snapshot = None
    if P["jobs_json"].exists():
        P["backups"].mkdir(parents=True, exist_ok=True)
        cron_snapshot = P["backups"] / f"jobs-before-ruby-upgrade-{ts}.json"
        shutil.copy2(P["jobs_json"], cron_snapshot)

    def backup(dst: Path) -> None:
        base = _base(P, dst)
        b = backup_root / base / dst.relative_to(P[base])
        b.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(dst, b)

    for dst_s, src in current.items():
        dst = Path(dst_s)
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.exists() and sha(dst) != sha(src):
            backup(dst)
        if not dst.exists() or sha(dst) != sha(src):
            shutil.copy2(src, dst)
        manifest["files"][dst_s] = sha(dst)
        _save(P, manifest)
    for f in retired:
        p = Path(f)
        if p.exists():
            backup(p)
            _unlink(p)
        manifest["files"].pop(f, None)
        _save(P, manifest)
    with cj.use_cron_store(P["profile"]):
        zone = job_timezone(P)[0] if missing else None
        for job in missing:
            manifest["jobs"][job["key"]] = _create_job(cj, job, S.get("failure_deliver"), zone=zone)["id"]
            _save(P, manifest)
    if not plugin_enabled(P):
        _enable_plugin(P, manifest)
    _keep_model_opt_in(P, model_was_enabled)
    manifest.update(repo=str(REPO), commit=repo_commit(),
                    upgraded_at=datetime.now().astimezone().isoformat(timespec="seconds"))
    manifest["upgrade_backups"].append({"at": manifest["upgraded_at"],
                                        "cron_snapshot": str(cron_snapshot) if cron_snapshot else None,
                                        "scripts": str(backup_root) if backup_root.exists() else None})
    _save(P, manifest)
    print(f"upgrade backups: {backup_root if backup_root.exists() else 'none (no file changed)'}; "
          f"cron snapshot: {cron_snapshot}")
    from ruby import paths as rpaths
    try:  # upgrade never writes config.json: whatever mode the install had, it keeps
        kept = rpaths.load_config(P["data"])["mode"]
    except rpaths.ConfigError:
        kept = "unchanged (config invalid)"
    print(f"mode kept: {kept}")
    return verify_installed(home, cj)


def _ideas_job_ids(cj, data: Path) -> list[str]:
    """Ideas engine v1 routine jobs Ruby still owns: listed in Ruby's own registry AND exactly as Ruby set them up
    (``ruby.ideas.ownership`` == ok). A tag-alike job, a hand-edited (drifted) one or any other job is never touched."""
    from ruby import ideas
    jobs = ideas.snapshot(data.parent)
    reg = ideas.load_registry(data)
    if reg.get("pending") is not None:
        raise ideas.IdeasError("registry_pending")
    return [r["job_id"] for r in reg["routines"] if ideas.ownership(r, jobs)[0] == "ok"]


class _UninstallDrift(Exception):
    pass


def _uninstall_identity(path: Path):
    if _is_link(path):
        raise _UninstallDrift
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if stat.S_ISDIR(info.st_mode):
        return info.st_dev, info.st_ino
    if not stat.S_ISREG(info.st_mode):
        raise _UninstallDrift
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


class _UninstallSnapshot:
    """Only the preflight bytes authorize removals. Later reads are comparisons, never new plans."""

    def __init__(self, P):
        self.paths = P
        self.nodes = {p: _uninstall_identity(p) for p in (P["profile"], P["data"], P["manifest"], P["data"] / "spaces")}
        self.raw = None
        self.manifest = None
        if self.nodes[P["manifest"]] is not None:
            self.raw = P["manifest"].read_bytes()
            self.manifest = json.loads(self.raw.decode("utf-8"))
            if not isinstance(self.manifest, dict):
                raise _UninstallDrift

    def bind_targets(self):
        # Only walk already validated relative paths. Keep missing entries missing, too.
        if self.manifest is not None:
            for name in self.manifest["files"]:
                path = self.paths["profile"]
                for part in Path(name).relative_to(path).parts:
                    path /= part
                    if path not in self.nodes:
                        self.nodes[path] = _uninstall_identity(path)

    def check(self):
        if (any(_uninstall_identity(path) != expected for path, expected in self.nodes.items())
                or (self.raw is not None and self.paths["manifest"].read_bytes() != self.raw)
                or tree_problems(self.paths, self.manifest)):
            raise _UninstallDrift


def uninstall(home: Path, dry: bool) -> int:
    started = False
    P = paths(home)
    if not _scheduler_safe(P) or not _spaces_preflight(P):
        return 2
    from ruby import ideas
    try:
        # Fail closed before the Ideas lock, a job, the plugin CLI or a file is touched: nothing outside the profile's
        # own scripts / plugin dirs is ever removed, restored or pruned through a manifest entry or a link.
        plan = _UninstallSnapshot(P)
        unsafe = tree_problems(P, plan.manifest)
        if unsafe:
            print("REFUSED (nothing was changed):\n  " + "\n  ".join(unsafe))
            return 2
        plan.bind_targets()
        if ideas.load_registry(P["data"]).get("pending") is not None:
            print("REFUSED: interrupted Ideas operation; reconcile before uninstall")
            return 2
        from ruby import mission_jobs
        try:
            mreg = mission_jobs.load(P["data"])
        except mission_jobs.MissionJobError as exc:
            print(f"REFUSED: mission job registry unreadable ({exc.code}); nothing was changed")
            return 2
        if mreg["pending"] is not None:
            print("REFUSED: interrupted mission job registration; run `rubyctl missions recover` before uninstall")
            return 2
        if dry or plan.manifest is None:
            return _uninstall(P, dry, plan, mission_job=mreg["job_id"])
        # Windows cannot move a file another process holds open: refuse before any job or file is removed.
        busy = busy_state_files([P["data"] / n for n in state_names() if (P["data"] / n).exists()])
        if busy:
            print("REFUSED: Ruby state is in use by another process (Windows cannot move open files); nothing was "
                  "changed. Hold Ruby and pause its jobs (or stop the ruby profile's gateway), then retry:\n  "
                  + "\n  ".join(busy))
            return 2
        # Beta 5: every outstanding mission approval is revoked at Hands BEFORE anything is removed; the issuer ledger
        # is archived below, so a revocation that never reached Hands could not be retried afterwards.
        plan.check()
        started = True  # Revocation and later steps may already have changed the profile.
        ok, line = revoke_mission_actions(P)
        print(line)
        if not ok:
            print("REFUSED: outstanding mission approvals could not be revoked at Hands; nothing was changed. "
                  "Make Hands' queue reachable (or HOLD Ruby) and retry.")
            return 2
        post: dict = {}
        plan.check()
        with ideas._locked(P["data"]):        # lock order: Ideas -> native notices -> mission registry -> cron store
            # W2: the native notice job goes first, through ruby.native_jobs (its own job only), so nothing can
            # notify while Ruby's files and state are removed; a refusal leaves everything else in place.
            plan.check()
            try:
                _notice_call(P, "uninstall", P["data"])
            except Exception as exc:  # noqa: BLE001 — reported by code only
                print(f"UNINSTALL INCOMPLETE: native notice job not removed ({_notice_error(exc)}); Ruby's jobs, "
                      "files and state were left in place")
                return 1
            print("native notices: notice job removed through ruby.native_jobs.uninstall")
            import monitorctl
            try:
                monitorctl.disable(P)      # its LaunchAgent / timer would otherwise keep starting a removed file
            except (monitorctl.M.MonitorError, OSError) as exc:
                print(f"UNINSTALL INCOMPLETE: check monitor not removed ({_notice_error(exc)}); Ruby's jobs, files "
                      "and state were left in place")
                return 1
            # Host relay: disconnected before anything is archived, so no handoff can be taken meanwhile;
            # pending ones lapse and taken ones become relay:unconfirmed in the store that is archived below.
            os.environ["RUBY_DATA"] = str(P["data"])
            from ruby import host_relay, store
            if host_relay.present(P["data"]):
                rconn = store.open_existing(P["data"])
                try:
                    host_relay.disconnect(P["data"], now=datetime.now(timezone.utc), conn=rconn)
                except Exception as exc:  # noqa: BLE001 — reported by code only
                    print(f"UNINSTALL INCOMPLETE: host relay not disconnected ({_notice_error(exc)}); Ruby's jobs, "
                          "files and state were left in place")
                    return 1
                finally:
                    if rconn is not None:
                        rconn.close()
                print("host relay: disconnected")
            # The mission job goes first, through its own lifecycle (owned and unchanged only; a hand-edited one is
            # left in place and reported), and its entry is fenced under the registry lock, so a concurrent or later
            # `missions enable` can never register a job this uninstall would leave behind. The registry is
            # archived with the rest of Ruby's state below.
            cj = cron_api(P["profile"])
            plan.check()
            # retire() deliberately unlinks the packaged entry under its own
            # lock. Predict this one transition; never adopt a fresh file list.
            entry = P["profile"] / "scripts" / mission_jobs.ENTRY
            removes_entry = entry in plan.nodes and mission_jobs.entry_installed(P["profile"])
            res = mission_jobs.retire(P["profile"], cj=cj)
            if not res.get("fenced"):
                print(f"UNINSTALL INCOMPLETE: mission job not removed ({res['code']}); nothing else was changed")
                return 1
            if removes_entry:
                plan.nodes[entry] = None
            plan.check()
            if mreg["job_id"] is not None or res.get("changed") or res.get("code") == "job_drift":
                print(f"mission job {mreg['job_id'] or res.get('job_id') or '-'}: " +
                      ("removed" if res["ok"] else "changed by hand, left in place (review it separately)"))
            rc = _uninstall(P, dry, plan, post)
        return _finish_deferred(post, ideas.LOCK) if rc == 0 and post.get("ideas_dir") else rc
    except _UninstallDrift:
        if started:
            print("UNINSTALL INCOMPLETE: manifest or target changed; keep Ruby paused and inspect jobs, files and archive before retrying")
            return 1
        print("REFUSED: unsafe or changed uninstall manifest or target tree; inspect before retrying")
        return 2
    except (ideas.IdeasError, OSError, AttributeError, RuntimeError, ValueError):
        print("UNINSTALL INCOMPLETE: cannot verify scheduler or archive; reconcile before retrying")
        return 1


def _uninstall(P: dict, dry: bool, plan: _UninstallSnapshot, post: dict | None = None,
               mission_job: str | None = None) -> int:
    from ruby import ideas
    plan.check()
    m = plan.manifest
    if m is None:
        if (P["data"] / ideas.DIRNAME).exists():
            print("REFUSED: unarchived Ideas state without a manifest; reconcile before reinstall")
            return 2
        # Idempotent: a config still naming a Ruby plugin (files/manifest already gone) is cleaned up too; a stale
        # ruby_model entry would otherwise activate the plugin the moment a later install copied its files.
        stale = [n for n in PLUGINS if plugin_listed_enabled(P, n)]
        if not stale:
            print("nothing to uninstall (no manifest)")
            return 0
        if dry:
            print("DRY RUN\n  no manifest; disable stale plugin entr" + ("ies " if len(stale) > 1 else "y ")
                  + ", ".join(stale) + " (hermes plugins disable)")
            return 0
        failed = []
        for name in stale:
            plan.check()
            ok, detail = disable_plugin(P, name)
            print(f"no manifest; plugin {name}: {detail}")
            if not ok:
                failed.append(name)
        if failed:
            print(f"UNINSTALL INCOMPLETE: {', '.join(failed)} still on plugins.enabled in {P['config_yaml']}")
            return 1
        print(f"UNINSTALL OK: stale {', '.join(stale)} entr{'ies' if len(stale) > 1 else 'y'} disabled; "
              "nothing else was installed")
        return 0
    state = [P["data"] / n for n in state_names() if (P["data"] / n).exists()]
    if dry:
        print("DRY RUN\n  remove jobs " + ", ".join(m["jobs"].values())
              + "\n  remove Ideas routine jobs Ruby set up (registry-listed, unchanged; others are left alone)"
              + "\n  revoke every outstanding mission approval at Hands first (refused if not confirmed)"
              + "\n  remove the native notice job through ruby.native_jobs.uninstall (its own job only) before "
                "anything else"
              + "\n  turn off the check monitor and remove its LaunchAgent or systemd timer, if you enabled it"
              + (f"\n  remove optional mission job {mission_job} (owned and unchanged only)" if mission_job else "")
              + "\n  fence the mission entry (no later `missions enable` can register a job)"
              + f"\n  disable plugin {PLUGIN} (hermes plugins disable, before its files are removed)"
              + (f"\n  disable plugin {MODEL_PLUGIN} (you enabled it; hermes plugins disable, before its files are "
                 "removed)" if plugin_listed_enabled(P, MODEL_PLUGIN) else "")
              + "\n  remove files:\n    " + "\n    ".join(m["files"])
              + "\n  archive:\n    " + "\n    ".join(str(s) for s in state))
        return 0
    archive = P["archive"] / f"removed-{stamp()}"
    cj = cron_api(P["profile"])
    with ideas.store_transaction(cj, P["profile"]) as stored:
        idea_ids = _ideas_job_ids(cj, P["data"])
        baseline = set(m["baseline_job_ids"])
        targets = set(m["jobs"].values()) | set(idea_ids)
        standard = {j["key"]: j for j in spec()["jobs"]}
        for key, jid in m["jobs"].items():
            if key not in standard or (jid in stored and any(
                    stored[jid].get(k) != standard[key][k] for k in ("name", "script"))):
                raise ideas.IdeasError("job_drift")
        if targets & baseline or len(targets) != len(m["jobs"]) + len(idea_ids):
            raise ideas.IdeasError("job_drift")
        for jid, job in stored.items():
            if job.get("script") != ideas.RUNNER or jid in idea_ids:
                continue
            # Don't remove via a manifest alias, or strand a foreign job with an outbound failure route.
            if jid in targets or job.get("deliver") != "local" or job.get("failure_deliver") not in (None, "local"):
                raise ideas.IdeasError("job_drift")
        plan.check()
        archive.mkdir(mode=0o700, parents=True)
        for jid in targets:
            if jid not in stored:
                continue  # never let remove_job fall back to a similarly named job
            current = ideas.snapshot(P["profile"])
            plan.check()
            if ideas._canon(current.get(jid)) != ideas._canon(stored[jid]) or not cj.remove_job(jid):
                raise ideas.IdeasError("job_drift")
        if set(ideas.snapshot(P["profile"])) != set(stored) - targets:
            raise ideas.IdeasError("scheduler_error")
    # Disable first: the supported CLI resolves the plugin from its files, so they must still exist.
    disabled = {}
    for name in PLUGINS:
        plan.check()
        disabled[name], detail = disable_plugin(P, name)
        if name == PLUGIN or detail != "already not enabled":
            print(f"plugin {name}: {detail}")
    plan.check()
    for f, h in m["files"].items():
        p = Path(f)
        if not p.exists():
            continue
        if any(not disabled[n] and _plugin_dir(P, n) in p.parents for n in PLUGINS):
            continue  # keep the plugin resolvable so a retried uninstall can still disable it
        if sha(p) != h:  # edited after install: keep a copy instead of deleting work
            base = _base(P, p)
            kept = archive / "modified-files" / base / p.relative_to(P[base])
            kept.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, kept)
        _unlink(p)
    for name in PLUGINS:
        if disabled[name] and any(_plugin_dir(P, name) in Path(f).parents for f in m["files"]):
            _prune_plugin_dir(P, name)
    if P["package"].exists():
        for pycache in sorted(P["package"].rglob("__pycache__"), reverse=True):
            shutil.rmtree(pycache)
        # Remove now-empty package dirs bottom-up (subpackages first); anything left over is kept.
        for d in sorted((p for p in P["package"].rglob("*") if p.is_dir()), key=lambda p: len(p.parts),
                        reverse=True):
            if not any(d.iterdir()):
                d.rmdir()
        if not any(P["package"].iterdir()):
            P["package"].rmdir()
    spaces = P["data"] / "spaces"
    if _uninstall_identity(spaces) != plan.nodes[spaces] or (spaces in state) != (plan.nodes[spaces] is not None):
        raise _UninstallDrift
    for s in state:
        if s.name == "HOLD" and os.path.lexists(spaces):
            raise _UninstallDrift
        _archive_one(s, archive / s.name, post if s.name == ideas.DIRNAME else None, ideas.LOCK)
    jobs = ideas.snapshot(P["profile"])
    left = sorted(targets.intersection(jobs))
    deferred = post.get("ideas_dir") if post is not None else None
    if ((P["data"] / ideas.DIRNAME).exists() and deferred is None) or not (archive / ideas.DIRNAME).is_dir():
        print("UNINSTALL INCOMPLETE: Ideas archive not verified")
        return 1
    files_left = [f for f in m["files"] if Path(f).exists()]
    still_enabled = plugin_listed_enabled(P)
    model_left = (any(P["model_plugin_dir"] in Path(f).parents for f in m["files"]) and P["model_plugin_dir"].exists()) \
        or plugin_listed_enabled(P, MODEL_PLUGIN)
    print(f"archived Ruby state -> {archive}")
    print(f"profile job count now {len(jobs)} (baseline at install {len(m['baseline_job_ids'])})")
    if left or files_left or P["package"].exists() or P["plugin_dir"].exists() or still_enabled or model_left:
        print(f"UNINSTALL INCOMPLETE: jobs {left}, files {files_left}, package dir exists={P['package'].exists()}, "
              f"plugin dir exists={P['plugin_dir'].exists()}, plugin still on plugins.enabled={still_enabled}, "
              f"{MODEL_PLUGIN} left (dir or plugins.enabled)={model_left}")
        return 1
    ok = ["UNINSTALL OK: verified Ruby jobs and package removed; plugin not enabled"]
    if model_trust_present(P):
        ok.append(f"NOTE: your trust settings plugins.entries.{MODEL_PLUGIN} in {P['config_yaml']} were left as you "
                  "wrote them (Ruby never edits them); remove them if you no longer trust the plugin")
    if any(job.get("script") == ideas.RUNNER for job in jobs.values()):
        ok.append("NOTE: unowned jobs still reference the removed Ideas runner; review them separately")
    from ruby import mission_jobs
    if any(job.get("script") == mission_jobs.ENTRY for job in jobs.values()):
        ok.append("NOTE: unowned jobs still reference the removed mission entry; review them separately")
    if any(job.get("script") == NOTICE_ENTRY for job in jobs.values()):
        ok.append("NOTE: unowned jobs still reference the removed notice entry; review them separately")
    if deferred is not None:
        post["ok"] = ok   # printed by uninstall() once the held Ideas lock is released and its dir removed
        return 0
    print("\n".join(ok))
    return 0


def _archive_one(src: Path, dst: Path, post: dict | None, lock_name: str) -> None:
    """Move one state entry into the archive. POSIX: ``shutil.move`` as before. Windows: a plain rename only (never
    shutil's copy-then-delete fallback, which leaves a half-deleted original beside a full copy when a file is held
    open), and for the Ideas directory, which uninstall archives while holding ``ideas/<lock>`` open (Windows cannot
    rename a directory with an open handle inside), the contents move now and the emptied directory plus its lock
    file are removed by :func:`_finish_deferred` right after the lock is released."""
    if src.name == "spaces":
        if not _spaces_safe(src.parent) or os.path.lexists(dst):
            raise _UninstallDrift
        os.rename(src, dst)  # no copy/delete fallback for this shared-workspace name
        return
    if not _windows():
        shutil.move(str(src), str(dst))
        return
    try:
        os.rename(src, dst)
        return
    except PermissionError:
        if post is None or not src.is_dir() or src.is_symlink():
            raise
    dst.mkdir(mode=0o700)
    for child in sorted(src.iterdir()):
        if child.name != lock_name:
            os.rename(child, dst / child.name)
    post["ideas_dir"] = src


def _finish_deferred(post: dict, lock_name: str) -> int:
    """Windows: drop the emptied Ideas directory once the uninstall's own lock handle is closed. Anything other than
    the lock file found there now was written after the archive (a concurrent Ideas writer): keep it and report."""
    d: Path = post["ideas_dir"]
    try:
        extra = sorted(c.name for c in d.iterdir() if c.name != lock_name)
        if extra:
            print(f"UNINSTALL INCOMPLETE: Ideas state written after the archive, kept in {d}: {extra}")
            return 1
        if (d / lock_name).exists():
            _unlink(d / lock_name)
        d.rmdir()
    except OSError as exc:
        print(f"UNINSTALL INCOMPLETE: emptied Ideas directory not removed ({type(exc).__name__}): {d}")
        return 1
    print("\n".join(post.get("ok") or []))
    return 0


def _patterns_reaudit(data: Path, now, apply: bool, as_json: bool) -> int:
    """S13.1 (F4): ``patterns reaudit [--apply]`` — find (dry run, default) or remove (``--apply``) ``missed`` evidence
    0.13.0 recorded from recurring / recurrence-unknown task moves, proven from the retained tick snapshots. Counts
    only; idempotent."""
    from ruby import dream as dr
    from ruby import learn
    from ruby import store as st

    if not (data / "ruby.db").exists():
        print(json.dumps({"checked": 0}) if as_json else "no store yet: nothing to reaudit")
        return 0
    try:
        bulk_min = int(dr.load_config(data)["learn"]["bulk_min"])
    except dr.ConfigError as exc:
        print(f"REFUSED: dream.json invalid: {exc}")
        return 2
    conn = st.open_store(data)
    try:
        conn.execute("BEGIN IMMEDIATE")
        try:
            rep = learn.reaudit(conn, now, bulk_min=bulk_min, apply=apply)
            conn.execute("COMMIT" if apply else "ROLLBACK")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
    finally:
        conn.close()
    if as_json:
        print(json.dumps(rep, sort_keys=True))
        return 0
    head = "APPLIED" if apply else "DRY RUN (use --apply to remove)"
    print(f"{head}: reschedule-miss evidence checked {rep['checked']}, false {rep['false']}, kept {rep['kept']}, "
          f"unverifiable {rep['unverifiable']}")
    for pid, n in rep["patterns"].items():
        print(f"  {pid}  false misses {n}")
    return 0


def _patterns_deny_audit(data: Path, now, as_json: bool) -> int:
    """S14.5: ``patterns deny-audit [--json]`` — read-only. For each shipped need type (``patterns.OFFER_SHAPES``):
    ok, or blocked plus the deny *source categories* that block it; and the number of deny terms per source. Never
    prints a term."""
    from ruby import patterns as pt
    from ruby import store as st

    conn = st.open_store(data) if (data / "ruby.db").exists() else None
    try:
        rep = pt.deny_audit(pt.deny_terms(data, conn, now))
    finally:
        if conn is not None:
            conn.close()
    if as_json:
        print(json.dumps(rep, sort_keys=True))
        return 0
    width = max(len(nt) for nt in rep["need_types"])
    for nt, v in rep["need_types"].items():
        print(f"{nt:<{width}}  " + ("ok" if v["ok"] else "blocked by " + ", ".join(v["blocked_by"] or ["unknown"])))
    n_bad = sum(1 for v in rep["need_types"].values() if not v["ok"])
    print(f"{len(rep['need_types'])} need types: {len(rep['need_types']) - n_bad} ok, {n_bad} blocked")
    print("deny terms per source: " + ", ".join(f"{k}={v}" for k, v in rep["term_counts"].items()))
    return 0


def patterns_cmd(data: Path, rest: list[str], as_json: bool, include_all: bool, by: str | None,
                 apply: bool = False) -> int:
    """S13 learned need-patterns: ``list [--all] [--json]`` | ``export <file> [--all]`` | ``import <file>`` |
    ``retire <id>`` | ``learn-gym <outcomes.jsonl>`` (synthetic harness train-split outcomes; held-out refused) |
    ``deny-audit [--json]`` (S14.5: per shipped need type, ok / blocked and the blocking deny *source category* —
    never a term). Patterns are generic by construction; every import / export re-runs the genericness validator."""
    import getpass
    from datetime import datetime, timezone

    from ruby import patterns as pt
    from ruby import store as st

    usage = ("usage: rubyctl.py patterns list [--all] [--json] | export <file> [--all] | import <file> | "
             "retire <id> | learn-gym <outcomes.jsonl> | reaudit [--apply] [--json] | deny-audit [--json]")
    verbs = {"list": 1, "export": 2, "import": 2, "retire": 2, "learn-gym": 2, "reaudit": 1, "deny-audit": 1}
    if not rest or rest[0] not in verbs or len(rest) != verbs[rest[0]]:
        print(usage)
        return 2
    verb = rest[0]
    now = datetime.now(timezone.utc)
    if os.environ.get("RUBY_NOW"):
        now = datetime.fromisoformat(os.environ["RUBY_NOW"])
    if verb == "reaudit":
        return _patterns_reaudit(data, now, apply, as_json)
    if verb == "deny-audit":
        return _patterns_deny_audit(data, now, as_json)
    if verb in ("list", "export") and not (data / "ruby.db").exists():
        if verb == "list":
            print("[]" if as_json else "no patterns (no store yet)")
            return 0
    conn = st.open_store(data)
    try:
        deny = pt.deny_terms(data, conn, now)
        if verb == "list":
            rows = pt.listing(conn, include_retired=include_all)
            if as_json:
                print(json.dumps(rows, indent=1, sort_keys=True))
            elif not rows:
                print("no patterns")
            for r in rows if not as_json else []:
                print(f"{r['id']}  {r['status']:<9} {r['origin']:<4} conf={r['confidence']:.2f} "
                      f"+{r['useful'] + r['missed']}/-{r['not_useful']}/~{r['ignored']}  {r['need_type']:<20} "
                      f"{pt.describe_signals(r['signals'])}  [{','.join(r['lane_scope'])}]")
            return 0
        if verb == "export":
            pack = pt.export_pack(conn, include_retired=include_all, now=now, deny=deny)
            Path(rest[1]).expanduser().write_text(json.dumps(pack, indent=1, sort_keys=True) + "\n")
            print(f"exported {len(pack['patterns'])} pattern(s) to {rest[1]}")
            return 0
        if verb == "import":
            try:
                doc = json.loads(Path(rest[1]).expanduser().read_text())
                conn.execute("BEGIN IMMEDIATE")
                res = pt.import_pack(conn, doc, now=now, deny=deny)
                conn.execute("COMMIT")
            except (OSError, ValueError) as exc:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                print(f"REFUSED: {type(exc).__name__}: {exc}")
                return 2
            rej = ", ".join(f"{k}={v}" for k, v in sorted(res["rejected"].items())) or "none"
            print(f"imported {res['imported']}, updated {res['updated']}, unchanged {res['unchanged']}, "
                  f"rejected {sum(res['rejected'].values())} ({rej})")
            return 0
        if verb == "retire":
            if pt.retire(conn, rest[1], f"owner:{by or getpass.getuser()}"[:60], now):
                print(f"retired {rest[1]}")
                return 0
            print(f"no active pattern {rest[1]}")
            return 1
        from ruby import planning_boundary, planning_firewall
        try:   # planning firewall: gym outcomes are simulated (synthetic) by construction; never learned into production
            planning_boundary.require_input(data, planning_firewall.SYNTHETIC)
        except planning_firewall.FirewallError as exc:
            print(f"REFUSED: firewall:{exc.code} (nothing learned)")
            return 2
        conn.execute("BEGIN IMMEDIATE")
        try:
            res = pt.learn_gym_file(conn, Path(rest[1]).expanduser(), now)
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        if res["refused"]:
            print(f"REFUSED: {res['refused']} (nothing learned)")
            return 2
        print(f"learned from {res['rows']} train row(s): evidence {json.dumps(res['evidence'], sort_keys=True)}, "
              f"new patterns {res['proposed']}")
        return 0
    finally:
        conn.close()


def firewall_cmd(data: Path, rest: list[str], dry: bool, as_json: bool) -> int:
    """Planning firewall: ``status [--json]`` | ``provision [--dry-run]`` (strict production policy + store binding for a
    real install; refuses harness seams and any other environment)."""
    from ruby import planning_boundary as mb

    if rest == ["status"]:
        st = mb.status(data)
        print(json.dumps(st, sort_keys=True) if as_json else
              f"firewall: environment {st['environment'] or 'none (legacy)'}, strict {st['strict']}, "
              f"store bound {st['bound'] or 'no'}, live output {st['live']}")
        return 0
    if rest == ["provision"]:
        ok, lines = mb.provision(data, datetime.now().astimezone(), dry=dry)
        print(("DRY RUN\n  " if dry and ok else "") + "\n  ".join(lines))
        return 0 if ok else 2
    print("usage: rubyctl.py firewall status [--json] | provision [--dry-run] [--data-dir DIR]")
    return 2


def facts_cmd(data: Path, rest: list[str], as_json: bool) -> int:
    """Inspect / delete learned-profile facts (spec §11). Local terminal only; never edits other profiles."""
    from datetime import datetime, timezone

    from ruby import learned
    from ruby import store as st

    if not rest or rest[0] not in ("list", "show", "forget") or (rest[0] != "list" and len(rest) != 2):
        print("usage: rubyctl.py facts list | show <id> | forget <id>")
        return 2
    verb = rest[0]
    if not (data / "ruby.db").exists():
        if verb == "list":
            print("[]" if as_json else "no facts (no store yet)")
            return 0
        print("no store")
        return 1
    conn = st.open_existing(data)
    if conn is None:
        print("REFUSED: store schema differs from this code (run a tick to migrate first)")
        return 2
    try:
        if verb == "list":
            rows = [dict(r) for r in learned.active_facts(conn)]
            if as_json:
                keep = ("id", "fact", "category", "topic", "source", "inferred", "lane", "local_only", "confidence",
                        "learned_at", "review_by")
                print(json.dumps([{k: r[k] for k in keep} for r in rows], indent=1))
            elif not rows:
                print("no facts")
            for r in rows if not as_json else []:
                kind = "inferred" if r["inferred"] else "answer"
                conf = f"{r['confidence']:.2f}" if r["confidence"] is not None else "-"
                print(f"{r['id']:>5}  {kind:<8} {r['source']:<16} {r['category']:<10} {r['lane'] or '-':<8} "
                      f"conf={conf}  {r['fact']}")
            return 0
        try:
            fid = int(rest[1])
        except ValueError:
            print("fact id must be an integer")
            return 2
        if verb == "show":
            row = learned.get(conn, fid)
            if row is None:
                print(f"no fact {fid}")
                return 1
            r = dict(row)
            r["kind"] = "inferred" if r["inferred"] else "answer"
            print(json.dumps(r, indent=1, sort_keys=True))
            return 0
        if learned.forget(conn, fid, datetime.now(timezone.utc)):
            print(f"forgotten {fid}")
            return 0
        print(f"no active fact {fid}")
        return 1
    finally:
        conn.close()


def admin_report(profile: Path) -> str:
    """``status`` / ``verify``: warn (never fail) when Ruby's home chat is a group and the bot is not an admin there
    (Telegram then drops reaction feedback). Read-only ``getChatMember``; never prints the token."""
    try:
        from ruby import sender
        return sender.group_admin_check(profile, timeout=5.0)[1]
    except Exception as exc:  # noqa: BLE001 — a diagnostic must never break status/verify
        return f"WARNING: telegram admin status unknown (error:{type(exc).__name__})"


def budgets_report(data: Path, now=None) -> str:
    """S6 budgets for ``status``: questions today vs the daily limit of the Controls level in force
    (``questions.daily_max``: 1 at Quiet and Balanced, 2 at Active, 3 at Close and Max; 1 without valid settings),
    profile asks today vs 6/day and 2/target, in flight. Read-only: never creates or migrates the store."""
    from datetime import timezone

    from ruby import asks, controls, questions
    from ruby import store as st

    if not (data / "ruby.db").exists():
        return "budgets: no store yet"
    conn = st.open_existing(data)
    if conn is None:
        return "budgets: store schema differs from this code"
    try:
        now = now or datetime.now(timezone.utc)
        try:
            acfg = asks.load(data)
        except asks.ConfigError:
            acfg = None
        b = asks.budget(conn, now, acfg)
        q = questions.questions_asked_today(conn, now)
    finally:
        conn.close()
    eff = controls.effective(data, now)   # read-only, never raises
    qmax = questions.daily_max(eff.level if eff.source_state == "ok" and not eff.fail_closed else None)
    per = ", ".join(f"{t} {b['by_target'][t]}/{b['per_target_max']}"
                    for t in asks.scanner.effective_profiles((acfg or {}).get(asks.scanner.PROFILE_NAMES_KEY)))
    state = "off (no asks.json)" if acfg is None else ("enabled" if acfg["enabled"] else "disabled")
    return (f"budgets: questions {q}/{qmax} today; asks {b['used']}/{b['max']} today ({per}); "
            f"in flight {b['in_flight']}; asks {state}")


def prompt_report(data: Path) -> str:
    """S14.1 ``status`` line: the last judged tick's prompt budget (counts only). Read-only: never creates or migrates
    the store."""
    from ruby import store as st
    from ruby.schedule import to_local

    if not (data / "ruby.db").exists():
        return "prompt: no store yet"
    conn = st.open_existing(data)
    if conn is None:
        return "prompt: store schema differs from this code"
    try:
        row = conn.execute("SELECT started_at, band, records_total, records_shown, prompt_dropped, dropped_by_source, "
                           "profile_facts_total, profile_facts_shown, profile_chars FROM ticks "
                           "WHERE records_total IS NOT NULL ORDER BY started_at DESC, rowid DESC LIMIT 1").fetchone()
    finally:
        conn.close()
    if row is None:
        return "prompt: no judged tick yet"
    try:
        by = json.loads(row["dropped_by_source"] or "{}")
    except ValueError:
        by = {}
    per = ", ".join(f"{k} {v}" for k, v in sorted(by.items(), key=lambda kv: (-kv[1], kv[0])) if v)
    when = to_local(datetime.fromisoformat(row["started_at"])).strftime("%Y-%m-%d %H:%M")
    return (f"prompt (last judged tick {when} {row['band'] or '-'}): records {row['records_shown']}/"
            f"{row['records_total']} shown, {row['prompt_dropped']} dropped{f' ({per})' if per else ''}; "
            f"profile {row['profile_facts_shown']}/{row['profile_facts_total']} facts, {row['profile_chars']} chars")


def follow_report(data: Path, now=None) -> str:
    """S14.4 ``status`` line: the last judged tick's thread block (counts only), follow-ups sent today and the
    commitments by state (live rows). Read-only: never creates or migrates the store."""
    from datetime import timezone

    from ruby import commitments
    from ruby import store as st
    from ruby.schedule import local_day_bounds

    if not (data / "ruby.db").exists():
        return "follow-through: no store yet"
    conn = st.open_existing(data)
    if conn is None:
        return "follow-through: store schema differs from this code"
    try:
        now = now or datetime.now(timezone.utc)
        lo, hi = local_day_bounds(now)
        row = conn.execute("SELECT thread_items_shown, thread_chars FROM ticks WHERE thread_items_shown IS NOT NULL "
                           "ORDER BY started_at DESC, rowid DESC LIMIT 1").fetchone()
        sent = conn.execute("SELECT count(*) FROM ticks WHERE followup = 1 AND outcome IN ('sent', 'unconfirmed', "
                            "'prepared') AND started_at >= ? AND started_at < ?", (st.iso(lo), st.iso(hi))).fetchone()[0]
        c = commitments.counts(conn, shadow=False)
    finally:
        conn.close()
    shown = f"{row['thread_items_shown']} items / {row['thread_chars']} chars" if row is not None else "none yet"
    return (f"follow-through: thread (last judged tick) {shown}; follow-ups sent {sent} today; commitments open "
            f"{c['open']}, kept {c['kept']}, missed {c['missed']}, done {c['done']}")


def questions_cmd(data: Path, rest: list[str], as_json: bool) -> int:
    """List Ruby's questions to the user (spec §11) and their state. Local terminal only."""
    from ruby import questions
    from ruby import store as st

    if rest != ["list"]:
        print("usage: rubyctl.py questions list [--json]")
        return 2
    conn = st.open_existing(data) if (data / "ruby.db").exists() else None
    rows = []
    if conn is not None:
        try:
            rows = questions.list_rows(conn)
        finally:
            conn.close()
    if as_json:
        print(json.dumps(rows, indent=1))
        return 0
    if not rows:
        print("no questions")
    for r in rows:
        print(f"{r['id']:>4} {r['tag'] or '-':<6} {r['state']:<9} {'shadow' if r['shadow'] else 'live':<6} "
              f"{r['lane']:<8} asked {r['asked_at']} answered {r['answered_at'] or '-'}  {r['text'] or '(withheld)'}")
    return 0


def asks_cmd(data: Path, rest: list[str], as_json: bool) -> int:
    """List Ruby's look-up-only asks to other profiles (spec §7b): routing and accounting only, never question or
    answer text."""
    from ruby import asks
    from ruby import store as st

    if rest != ["list"]:
        print("usage: rubyctl.py asks list [--json]")
        return 2
    conn = st.open_existing(data) if (data / "ruby.db").exists() else None
    rows = []
    if conn is not None:
        try:
            rows = asks.list_rows(conn)
        finally:
            conn.close()
    if as_json:
        print(json.dumps(rows, indent=1))
        return 0
    if not rows:
        print("no asks")
    for r in rows:
        print(f"{r['id']:>4} {r['target']:<9} {r['status']:<9} {r['reason'] or '-':<34} mode={r['mode'] or '-':<7} "
              f"ref={r['candidate_ref'] or '-'} tokens={r['tokens'] if r['tokens'] is not None else '-'}"
              f"{' cloud' if r['cloud'] else ''} facts={r['facts_added']} at {r['asked_at']}")
    return 0


def _count_json_files(directory: Path) -> int:
    """Count regular JSON files in one real directory without following symlinks or reading contents."""
    try:
        if not stat.S_ISDIR(directory.lstat().st_mode):
            return 0
        return sum(1 for entry in directory.iterdir()
                   if entry.name.endswith(".json") and stat.S_ISREG(entry.lstat().st_mode))
    except OSError:
        return 0


def intake_cmd(data: Path, rest: list[str], as_json: bool) -> int:
    """List configured external sidecar sources or show content-free intake queue counts."""
    from ruby import intake as intake_mod

    if rest not in (["list"], ["status"]):
        print("usage: rubyctl.py intake list|status [--json]")
        return 2
    try:
        config = intake_mod.load_config(data)
    except intake_mod.ConfigError as exc:
        print(f"intake config invalid: {exc}")
        return 2

    if rest == ["list"]:
        sources = [] if config is None else [
            {"source": name, **details} for name, details in sorted(config["sources"].items())
        ]
        if as_json:
            print(json.dumps(sources, indent=1, sort_keys=True))
        elif not sources:
            print("intake off (intake.json absent)" if config is None else "no configured intake sources")
        else:
            for source in sources:
                print(f"{source['source']}: live={source['live']} max_per_day={source['max_per_day']} "
                      f"counts_toward_precision={str(source['counts_toward_precision']).lower()} "
                      f"mute_namespace={source['mute_namespace']}")
        return 0

    statuses = []
    if config is not None:
        for name, source_cfg in sorted(config["sources"].items()):
            intake_root = data / "intake"
            root = intake_root / name
            try:
                safe_root = stat.S_ISDIR(intake_root.lstat().st_mode) and stat.S_ISDIR(root.lstat().st_mode)
            except OSError:
                safe_root = False
            if safe_root:
                pending = _count_json_files(root) + _count_json_files(root / "processing")
                done = _count_json_files(root / "done")
                rejected = _count_json_files(root / "rejected")
            else:
                pending = done = rejected = 0
            statuses.append({
                "source": name,
                "live": source_cfg["live"],
                "counts_toward_precision": source_cfg["counts_toward_precision"],
                "max_per_day": source_cfg["max_per_day"],
                "pending_files": pending,
                "done_files": done,
                "rejected_files": rejected,
            })
    report = {"enabled": config is not None, "sources": statuses}
    if as_json:
        print(json.dumps(report, indent=1, sort_keys=True))
    elif config is None:
        print("intake off (intake.json absent)")
    elif not statuses:
        print("intake enabled; no configured sources")
    else:
        for source in statuses:
            print(f"{source['source']}: pending={source['pending_files']} done={source['done_files']} "
                  f"rejected={source['rejected_files']} live={source['live']} "
                  f"counts_toward_precision={str(source['counts_toward_precision']).lower()}")
    return 0


def bench_cmd(data: Path, set_path: str | None, runs: int | None, baseline_only: bool, as_json: bool) -> int:
    """Judgment bench (spec §9.2): labelled set from the Ruby workspace (never the repo), local router only.
    Prints metrics only — no record content, no model text."""
    from ruby import bench, judge
    from ruby import paths as rpaths
    from ruby import router as rrouter

    try:
        jcfg = judge.load_config(data)
    except judge.ConfigError as exc:
        print(f"REFUSED: {exc}")
        return 2
    path = Path(set_path).expanduser() if set_path else bench.default_set_path(data, jcfg)
    if not path.exists():
        print(f"no labelled set at {path} (see docs/bench.md)")
        return 1
    try:
        cases = bench.load_cases(path)
    except bench.BenchError as exc:
        print(f"REFUSED: labelled set invalid: {exc}")
        return 2
    router = None
    if not baseline_only:
        try:
            rcfg = rrouter.load_config(data)
        except rrouter.ConfigError as exc:
            print(f"REFUSED: {exc} in {data} (local router only; or use --baseline-only)")
            return 2
        lease = rcfg.get("gpu_lease_path") or rpaths.gpu_lease_path(data)
        router = rrouter.Router(rcfg, gpu_lease=rrouter.file_gpu_lease(lease))
    report = bench.run(cases, router=router, runs=int(runs or jcfg["bench_runs"]),
                       deadline_s=bench.default_deadline(jcfg), home_addresses=jcfg["home_address"],
                       employee_names=jcfg["employee_names"])
    report["set_sha256"] = sha(path)
    if report.get("model") and getattr(router, "chain", None):   # R7: label which chain entry answered each run
        report["model"]["endpoints"] = dict(router.answered)
    if as_json:
        print(json.dumps(report, indent=1, sort_keys=True))
        return 0
    b = report["baseline"]
    print(f"cases {report['cases']}  labels {report['label_counts']}")
    print(f"baseline  accuracy {b['accuracy']}  false_send {b['false_send_rate']}  miss {b['miss_rate']}")
    m = report["model"]
    if m:
        print(f"model     runs {m['runs']} (unavailable {m['unavailable']})  invalid {m['invalid_rate']}  "
              f"validator {m['validator_rejection_rate']}")
        print(f"          accuracy {m['accuracy']}  false_send {m['false_send_rate']}  miss {m['miss_rate']}  "
              f"agreement {m['agreement']}  latency p50/p95 {m['latency_ms_p50']}/{m['latency_ms_p95']} ms")
        if "endpoints" in m:   # R7: router.json has fallbacks — say which machine answered (not always the primary)
            print(f"          answered by {m['endpoints']} (router.json fallback chain)")
    return 0


def mode_cmd(data: Path, rest: list[str], by: str | None) -> int:
    """The owner's mode switch (spec §9): records who/when. A fresh install starts in shadow (``install-default``;
    pilot only with ``install --live``);
    Ruby's automatic safety (``ruby.safety``) can only switch to shadow."""
    import getpass
    from datetime import timezone

    from ruby import paths as rpaths

    if not rest:
        print(mode_line(data))
        return 0 if not mode_line(data).startswith("config invalid") else 2
    if len(rest) != 1 or rest[0] not in rpaths.MODES:
        print(f"usage: rubyctl.py mode [{'|'.join(rpaths.MODES)}] [--by NAME]")
        return 2
    raw = rpaths.set_mode(data, rest[0], by=by or getpass.getuser(), now=datetime.now(timezone.utc).astimezone())
    print(f"mode {raw['mode']} set by {raw['mode_set_by']} at {raw['mode_set_at']} ({data / 'config.json'})")
    return 0


def rhythm_report(data: Path, now=None) -> str:
    """S15a Daily Rhythm: mode (configured / effective), slot times, budget, today's runs and paused slots."""
    from datetime import timezone

    from ruby import paths as rpaths, rhythm, store

    now = now or datetime.now(timezone.utc)
    try:
        rcfg = rhythm.load_config(data)
        cfg = rpaths.load_config(data)
    except (rhythm.ConfigError, rpaths.ConfigError) as exc:
        return f"rhythm config invalid: {exc}"
    eff = rhythm.effective_mode(rcfg, cfg)
    stamp = f"; set by {rcfg['mode_set_by']} at {rcfg['mode_set_at']}" if rcfg.get("mode_set_by") else ""
    lines = [f"rhythm mode {rcfg['mode']} (effective {eff}{stamp})"]
    for dt in rhythm.DAY_TYPES:
        slots = [f"{s} {rcfg['slots'][s][dt]}" for s in rhythm.SLOTS if rcfg["slots"][s][dt]]
        lines.append(f"rhythm {dt}: {' · '.join(slots) or 'none'}  budget {rcfg['budget'][dt]}/day")
    lines.append(f"rhythm morning_empty {rcfg['morning_empty']}  mute {rcfg['mute']['threshold']} of last "
                 f"{rcfg['mute']['last']} 👎")
    conn = store.open_existing(data)
    try:
        lines += [f"rhythm {x}" for x in rhythm.status(conn, rcfg, cfg, now)] if conn is not None else []
    finally:
        if conn is not None:
            conn.close()
    return "\n".join(lines)


def rhythm_cmd(data: Path, rest: list[str], by: str | None) -> int:
    """S15a Daily Rhythm: ``status`` | ``set-mode off|shadow|live`` | ``unmute <slot>``. Ships off; every mode
    switch is stamped (who/when) and appended to ``mode-history.jsonl``. Ruby's own mode is never changed here."""
    import getpass
    from datetime import timezone

    from ruby import rhythm, store

    verb = rest[0] if rest else "status"
    if verb == "status" and len(rest) <= 1:
        out = rhythm_report(data)
        print(out)
        return 2 if out.startswith("rhythm config invalid") else 0
    now = datetime.now(timezone.utc).astimezone()
    if verb == "set-mode" and len(rest) == 2 and rest[1] in rhythm.MODES:
        try:
            block = rhythm.set_mode(data, rest[1], by=by or getpass.getuser(), now=now)
        except rhythm.ConfigError as exc:
            print(f"REFUSED: {exc}")
            return 2
        print(f"rhythm mode {block['mode']} set by {block['mode_set_by']} at {block['mode_set_at']} "
              f"({data / 'config.json'})")
        return 0
    if verb == "unmute" and len(rest) == 2 and rest[1] in rhythm.SLOTS:
        conn = store.open_store(data)
        try:
            n = rhythm.unmute(conn, rest[1], now)
        finally:
            conn.close()
        print(f"rhythm {rest[1]} {'resumed' if n else 'was not paused'}")
        return 0
    print(f"usage: rubyctl.py rhythm [status | set-mode {'|'.join(rhythm.MODES)} [--by NAME] | "
          f"unmute {'|'.join(rhythm.SLOTS)}]")
    return 2


def dayplan_report(data: Path, now=None) -> str:
    """S16b Day Driver (shadow): mode, caps, today's plan counts."""
    from datetime import timezone

    from ruby import store
    from ruby.dayplan import driver

    now = now or datetime.now(timezone.utc)
    try:
        dcfg = driver.load_config(data)
    except driver.ConfigError as exc:
        return f"dayplan config invalid: {exc}"
    conn = store.open_existing(data)
    try:
        return "\n".join(driver.status(conn, dcfg, now, data=data))
    finally:
        if conn is not None:
            conn.close()


def dayplan_cmd(data: Path, rest: list[str], by: str | None, day: str | None) -> int:
    """S16b/S16c Day Driver: ``status`` | ``show [--date YYYY-MM-DD]`` | ``set-mode off|shadow|live`` |
    ``set-calendar <id>``. Ships off; ``live`` (level ask) needs Ruby's calendar id first; ``ask`` / ``act`` are
    refused. Every switch is stamped and logged."""
    import getpass
    from datetime import date as date_, timezone

    from ruby import store
    from ruby.dayplan import driver
    from ruby.schedule import to_local

    verb = rest[0] if rest else "status"
    if day is not None and verb != "show":
        print("--date applies to `dayplan show` only")
        return 2
    now = datetime.now(timezone.utc).astimezone()
    if verb == "status" and len(rest) <= 1:
        out = dayplan_report(data)
        print(out)
        return 2 if out.startswith("dayplan config invalid") else 0
    if verb == "show" and len(rest) == 1:
        try:
            local = date_.fromisoformat(day).isoformat() if day else to_local(now).date().isoformat()
        except ValueError:
            print(f"bad --date {day!r} (want YYYY-MM-DD)")
            return 2
        conn = store.open_existing(data)
        try:
            print("\n".join(driver.show(conn, local)) if conn is not None else f"no day plan for {local}")
        finally:
            if conn is not None:
                conn.close()
        return 0
    if verb == "set-mode" and len(rest) == 2:
        try:
            block = driver.set_mode(data, rest[1], by=by or getpass.getuser(), now=now)
        except driver.ConfigError as exc:
            print(f"REFUSED: {exc}")
            return 2
        print(f"dayplan mode {block['mode']} set by {block['mode_set_by']} at {block['mode_set_at']} "
              f"({data / 'config.json'})")
        return 0
    if verb == "titles":
        from ruby import paths as rpaths
        keys = {"calendar": "calendar_titles", "messages": "work_message_titles"}
        if len(rest) != 1 and (len(rest) != 3 or rest[1] not in keys):
            print("usage: rubyctl.py dayplan titles [messages protected|private | calendar standard|protected]")
            return 2
        try:
            raw = rpaths._read_config(data)
            settings = driver.parse_config(raw.get("dayplan"))
            if len(rest) == 3:
                key = keys[rest[1]]
                block = dict(raw.get("dayplan") or {})
                block[key] = rest[2]
                settings = driver.parse_config(block)
                raw["dayplan"] = block
                data.mkdir(mode=0o700, parents=True, exist_ok=True)
                rpaths._write_config(data, raw)
                rpaths._history(data, {"at": now.isoformat(timespec="seconds"), "via": "rubyctl",
                                       "by": by or getpass.getuser(), key: settings[key]})
        except (OSError, driver.ConfigError, rpaths.ConfigError) as exc:
            print(f"Could not complete title settings operation: {exc}")
            return 2
        print(f"messages={settings['work_message_titles']} calendar={settings['calendar_titles']}")
        return 0
    if verb == "set-calendar" and len(rest) == 2:
        try:
            block = driver.set_calendar(data, rest[1], by=by or getpass.getuser(), now=now)
        except driver.ConfigError as exc:
            print(f"REFUSED: {exc}")
            return 2
        print(f"dayplan calendar_id set ({len(block['calendar_id'])} chars) by {block['calendar_set_by']} at "
              f"{block['calendar_set_at']} ({data / 'config.json'})")
        return 0
    if verb == "pick":
        return dayplan_pick(data, rest[1:], now)
    print(f"usage: rubyctl.py dayplan [status | titles | show [--date YYYY-MM-DD] | set-mode {'|'.join(driver.MODES)} "
          f"[--by NAME] | set-calendar <id>@group.calendar.google.com [--by NAME] | pick [REF ... | none]]  "
          f"({'/'.join(driver.REFUSED_MODES)} are not available)")
    return 2


def dayplan_pick(data: Path, refs: list[str], now) -> int:
    """#37 ``dayplan pick``: without refs, list the undated tasks Ruby can plan today (from the last check's read of
    your task list; nothing is read now) and today's picks; with refs, today's picks become exactly those
    (``none`` clears them). A pick lasts until the end of the day."""
    from ruby import store
    from ruby.dayplan import tasklist
    from ruby.schedule import to_local

    local = to_local(now).date().isoformat()
    conn = store.open_existing(data)
    if conn is None:
        print("no Ruby store yet: nothing to pick (Ruby lists your undated tasks after its next check)")
        return 0 if not refs else 2
    try:
        if refs:
            try:
                got = tasklist.pick(conn, [] if refs == ["none"] else refs, local_date=local, now=now)
                conn.commit()
            except tasklist.PickError as exc:
                print(f"REFUSED: {exc}; nothing was changed")
                return 2
            print(f"today's picks ({local}): {len(got)}")
            return 0
        rows = tasklist.choices(conn)
    finally:
        conn.close()
    if not rows:
        print("no undated tasks to pick (dated tasks are planned without a pick)")
        return 0
    for r in rows:
        mark = "[x]" if r["picked_on"] == local else "[ ]"
        print(f"{mark} {r['ref']}  {r['title']}" + (f"  ({r['lane']})" if r["lane"] != "personal" else ""))
    print("pick with: rubyctl.py dayplan pick REF [REF ...]   (none clears today's picks)")
    return 0


def lookups_cmd(data: Path, rest: list[str], by: str | None) -> int:
    """#37 ``lookups [status | on | off]``: web lookups' own switch. Lookups need the ruby-prep profile and a level
    with suggestions (Active, Close, Max); they do not need Todoist or ruby-hands."""
    import getpass
    from datetime import timezone

    from ruby.prep import collect as prep_collect
    verb = rest[0] if rest else "status"
    if verb == "status" and len(rest) <= 1:
        choice = prep_collect.lookups_choice(data)
        print("web lookups: " + {True: "on", False: "off", None: "not chosen (follows day suggestions, as before)"}[choice])
        return 0
    if verb in ("on", "off") and len(rest) == 1:
        try:
            block = prep_collect.set_lookups(data, verb == "on", by=by or getpass.getuser(),
                                             now=datetime.now(timezone.utc).astimezone())
        except (OSError, ValueError) as exc:
            print(f"REFUSED: {exc}")
            return 2
        print(f"web lookups {verb} set by {block['set_by']} at {block['set_at']} ({data / 'config.json'})")
        return 0
    print("usage: rubyctl.py lookups [status | on | off] [--by NAME]")
    return 2


def suggestions_cmd(data: Path, rest: list[str], by: str | None) -> int:
    """#37 ``suggestions [status | on | off]``: day suggestions for a task list other than Todoist (Apple Reminders,
    TickTick, any connected list with due dates). Ruby only names a day; it changes nothing in that list. Todoist's
    suggestions keep their own rule (Todoist changes at ask)."""
    import getpass
    from datetime import timezone

    from ruby import task_changes
    verb = rest[0] if rest else "status"
    if verb == "status" and len(rest) <= 1:
        print(f"day suggestions for other task lists: {'on' if task_changes.suggestions_on(data) else 'off'}")
        return 0
    if verb in ("on", "off") and len(rest) == 1:
        try:
            block = task_changes.set_suggestions(data, verb == "on", by=by or getpass.getuser(),
                                                 now=datetime.now(timezone.utc).astimezone())
        except (OSError, ValueError) as exc:
            print(f"REFUSED: {exc}")
            return 2
        print(f"day suggestions for other task lists {verb} set by {block['set_by']} at {block['set_at']}")
        return 0
    print("usage: rubyctl.py suggestions [status | on | off] [--by NAME]")
    return 2


def hands_reminders_cmd(data: Path, on: bool, by: str | None) -> int:
    """#37: Ruby's own switch for Apple Reminders day changes, written after Hands accepted its own."""
    import getpass
    from datetime import timezone

    from ruby import task_changes
    try:
        task_changes.set_permitted(data, "reminders", on, by=by or getpass.getuser(),
                                   now=datetime.now(timezone.utc).astimezone())
    except (OSError, ValueError) as exc:
        print(f"REFUSED: Ruby's side was not changed ({exc})")
        return 2
    print(f"Ruby asks for Apple Reminders day changes: {'on' if on else 'off'}")
    return 0


def digest_cmd(data: Path) -> int:
    """On-demand shadow digest: posts to Ruby's bot exactly like the scheduled job (same caps). Counts only."""
    os.environ["RUBY_DATA"] = str(data)
    from ruby import digest_tick

    out = digest_tick.run(trigger="manual")
    print("digest " + " ".join(f"{k}={v}" for k, v in sorted(out.items())))
    return 0 if out.get("outcome") in ("ok", "partial", "empty", "capped") else 1


def dream_cmd(data: Path, rest: list[str], dry: bool, as_json: bool) -> int:
    """S12 dream cycle: ``status`` (last nights, stage outcomes and counts; read-only) or ``run --dry-run`` (what a
    fire now would do; read-only). The dream itself runs only from its cron job; there is no manual live run."""
    from datetime import timezone

    from ruby import dream
    from ruby import store as st

    if rest == ["run"]:
        if not dry:
            print("REFUSED: the dream runs from its cron job ([ruby] Dream); use `rubyctl.py dream run --dry-run`")
            return 2
        try:
            p = dream.plan(datetime.now(timezone.utc), data)
        except dream.ConfigError as exc:
            print(f"dream config invalid: {exc}")
            return 2
        if as_json:
            print(json.dumps(p, indent=1, sort_keys=True))
            return 0
        print(f"DRY RUN dream: window {p['window']} night {p['night'] or '-'} phase {p['phase']} "
              f"(enabled={p['enabled']}, hold={p['hold']})")
        print(f"  run status {p['run_status'] or '-'}; pending stages {', '.join(p['pending']) or 'none'}")
        if p.get("retry_pending"):   # G1 / F7: a model part is waiting for the model (retried about hourly)
            print(f"  retry pending (model unavailable earlier): {', '.join(p['retry_pending'])}")
        print(f"  external stages {', '.join(p['external_stages']) or 'none'}; pending "
              f"{', '.join(p['external_pending']) or 'none'}")
        print(f"  gpu lease {'HELD' if p['gpu_lease_held'] else 'free'}; router "
              f"{'configured' if p['router_configured'] else 'not configured (model stage skipped)'}")
        if p["hermes_permission"]:
            print("  model: the model picked in Hermes, by your dream permission; overnight content may leave this "
                  "computer")
        print("  nothing is sent overnight; nothing was written")
        return 0
    if rest != ["status"]:
        print("usage: rubyctl.py dream status [--json] | dream run --dry-run")
        return 2
    conn = st.open_existing(data) if (data / "ruby.db").exists() else None
    rows = []
    if conn is not None:
        try:
            rows = dream.status_rows(conn, data=data)
        finally:
            conn.close()
    if as_json:
        print(json.dumps({"runs": rows}, indent=1, sort_keys=True))
        return 0
    if not rows:
        print("no dream runs")
    for r in rows:
        print(f"{r['night']}  {r['display'] or '-':<8} {r['reason'] or '-':<14} attempts={r['attempts']} "
              f"wait_ms={r['wait_ms']} finished={r['finished_at'] or '-'}")
        for name, s in r["stages"].items():
            c = s["counts"]
            brief = {k: v for k, v in c.items() if isinstance(v, (int, float)) and not isinstance(v, bool)}
            if isinstance(c.get("retired"), dict):
                brief["retired"] = sum(c["retired"].values())
            extra = f" exit={s['exit_code']}" if s["exit_code"] is not None else ""
            print(f"  {name:<14} {s['status']:<11} {s['reason'] or '-':<16} {s['duration_ms'] or 0}ms"
                  f"{extra} " + " ".join(f"{k}={v}" for k, v in sorted(brief.items())))
    return 0


def bench_export_cmd(data: Path) -> int:
    """Shadow-digest labels -> ``<data>/bench/shadow-labelled.jsonl`` (S4 bench format; workspace only)."""
    from ruby import feedback
    from ruby import store as st

    conn = st.open_existing(data)
    if conn is None:
        print("no store at the current schema")
        return 1
    try:
        path = data / feedback.BENCH_EXPORT
        counts = feedback.export_bench(conn, path)
    finally:
        conn.close()
    print(f"bench export {path}: " + " ".join(f"{k}={v}" for k, v in sorted(counts.items())))
    return 0


def level_cmd(data: Path, rest: list[str], by: str | None, override: bool, as_json: bool) -> int:
    """S10 action levels: ``level`` shows each allowlisted type's level, who set it and its eligibility stats;
    ``level set <type> <practice|ask|act> [--by NAME] [--override]`` is the only way up (one step, recorded)."""
    import getpass
    from datetime import timezone

    from ruby import acting
    from ruby import store as st

    if rest and (rest[0] != "set" or len(rest) != 3):
        print("usage: rubyctl.py level [--json] | level set <action_type> <practice|ask|act> [--by NAME] [--override]")
        return 2
    now = datetime.now(timezone.utc)
    if rest:
        conn = st.open_store(data)
        try:
            try:
                row = acting.set_level(conn, rest[1], rest[2], by=by or getpass.getuser(), now=now, override=override)
            except acting.LevelError as exc:
                print(f"REFUSED: {exc}")
                return 2
        finally:
            conn.close()
        print(f"level {rest[1]} = {row['level']} (set by {row['set_by']} at {row['set_at']}"
              f"{', override recorded' if override else ''})")
        return 0
    conn = st.open_existing(data) if (data / "ruby.db").exists() else None
    if conn is None:
        rows = [{"action_type": t, "level": acting.DEFAULT_LEVEL, "set_by": "default", "set_at": None,
                 "eligibility": None} for t in acting.ACTION_TYPES]
    else:
        try:
            rows = [{"action_type": t, **acting.level_of(conn, t), "eligibility": acting.eligibility(conn, t, now)}
                    for t in acting.ACTION_TYPES]
        finally:
            conn.close()
    if as_json:
        print(json.dumps(rows, indent=1, sort_keys=True))
        return 0
    for r in rows:
        e = r["eligibility"]
        line = f"{r['action_type']:<22} {r['level']:<8} set by {r['set_by']} at {r['set_at'] or '-'}"
        if e and e["next"]:
            stats = " ".join(f"{k}={v}" for k, v in sorted(e["stats"].items()))
            line += (f"\n  -> {e['next']}: {'ELIGIBLE' if e['eligible'] else 'not yet'} ({stats}; "
                     f"needs {json.dumps(e['thresholds'], sort_keys=True)}"
                     f"{'; missing ' + ', '.join(e['missing']) if e['missing'] else ''})")
        print(line)
    return 0


def hands_undo_cmd(data: Path, rest: list[str]) -> int:
    """``hands undo <undo_token>``: queue ``hands.undo`` (hands re-checks drift, then restores). Ruby never writes
    to Todoist itself."""
    from datetime import timezone

    from ruby import acting
    from ruby import store as st
    from ruby.hands import protocol
    from ruby.hands import queue as hqueue

    if len(rest) != 2 or not protocol.UNDO_TOKEN_RE.fullmatch(rest[1]):
        print("usage: rubyctl.py hands undo <undo_token>")
        return 2
    now = datetime.now(timezone.utc)
    conn = st.open_existing(data) if (data / "ruby.db").exists() else None
    if conn is not None:
        try:
            out = acting.undo(conn, data, token=rest[1], now=now, by="rubyctl")
        finally:
            conn.close()
        if out["undo"] == "blocked" and out.get("fix"):
            print(out["fix"])
            return 1
        if out["undo"] != "unknown":
            print(f"undo {out['undo']}" + (f" (request {out['request_id']})" if out.get("request_id") else ""))
            return 0 if out["undo"] in ("requested", "already_requested") else 1
    try:
        rid = acting.enqueue_undo_token(acting.queue_root(data), rest[1], now)
    except hqueue.QueueUnavailable:
        print(f"REFUSED: hands queue not found at {acting.queue_root(data)} (rubyctl hands install)")
        return 2
    print(f"undo requested (request {rid}); hands processes it within a minute during Ruby's bands")
    return 0


def deferrals_cmd(data: Path, rest: list[str], as_json: bool, titles: bool) -> int:
    """S14 ``deferrals [--json] [--titles]``: the observe-phase read-out — tracked items with their deferral counts,
    hands moves and the generic feedback mute, plus the latest observe stage's counts. Read-only. Titles are looked
    up in the latest tick snapshot only with ``--titles`` (local terminal only; never written anywhere)."""
    from datetime import datetime, timezone

    from ruby import changes, judge
    from ruby import store as st

    if rest:
        print("usage: rubyctl.py deferrals [--json] [--titles]")
        return 2
    now = datetime.fromisoformat(os.environ["RUBY_NOW"]) if os.environ.get("RUBY_NOW") else datetime.now(timezone.utc)
    try:
        jcfg = judge.load_config(data)
    except judge.ConfigError as exc:
        print(f"REFUSED: judge.json invalid: {exc}")
        return 2
    conn = st.open_existing(data) if (data / "ruby.db").exists() else None
    if conn is None:
        rep = {"mode": jcfg["deferrals"], "deferral_min": jcfg["deferral_min"], "tracked": 0, "at_or_above": 0,
               "last_observe": None, "items": []}
    else:
        try:
            rep = changes.listing(conn, now, jcfg, titles=titles)
        finally:
            conn.close()
    if as_json:
        print(json.dumps(rep, indent=1, sort_keys=True))
        return 0
    lo = rep["last_observe"] or {}
    print(f"deferrals mode {rep['mode']} (deferral_min {rep['deferral_min']}): tracked {rep['tracked']}, "
          f"at or above {rep['at_or_above']}")
    if lo:
        print(f"last observe {lo.get('night')} {lo.get('status')}: snapshots {lo.get('snapshots')}, deferrals "
              f"{lo.get('deferrals')}, sweeps {lo.get('sweeps')}, ruby moves {lo.get('ruby_moves')}, skipped "
              f"{json.dumps(lo.get('skipped') or {}, sort_keys=True)}"
              + (" (no snapshots)" if lo.get("no_snapshots") else ""))
    else:
        print("no observe stage has run yet")
    for i in rep["items"]:
        if not i["deferrals"] and not i["ruby_moves"]:
            continue
        flags = ("  >=min" if i["at_or_above"] else "") + ("  muted" if i["muted"] else "")
        line = (f"{i['ref']:<28} {i['lane']:<8} deferrals {i['deferrals']:<3} last {i['last_deferred_at'] or '-'}  "
                f"ruby_moves {i['ruby_moves']}{flags}")
        if titles:
            line += f"  {i.get('title') or '(not in latest snapshot)'}"
        print(line)
    return 0


def _redirected_home(home: Path) -> str | None:
    """The refusal line when the absolute *home* resolves elsewhere (a symlink or junction on the way), else None."""
    if home.resolve() == home:
        return None
    detail = ""
    if _windows():   # junctions, symlinks, subst drives and 8.3 short names (ABCDEF~1) all resolve away
        detail = f" ({home} resolves to {home.resolve()})"
    return "REFUSED: redirected Hermes home" + detail


# What a redirected --hermes-home means for each command (the whole table: tests/test_redirected_home_table.py).
# "refuse": never runs through one. "exempt": always runs (a stop must always work). "own": the command's own option
# parser refuses. A tuple: the read-only forms (the first word after the command; None = no word) of a command whose
# other forms change Ruby's state. A form that is not listed counts as state-changing.
HOME_POLICY = {
    "install": "refuse", "upgrade": "refuse", "reschedule": "refuse", "uninstall": "refuse", "status": "refuse",
    "verify": "refuse", "hands": "refuse", "missions": "refuse", "patterns": "refuse", "digest": "refuse",
    "bench-export": "refuse",
    "hold": "exempt", "unhold": "exempt",
    "goals": "own", "notes": "own", "notices": "own", "channels": "own", "monitor": "own", "calendar": "own", "relay": "own", "practice": "own", "context": "own", "providers": "own", "imessage": "own",
    "apple": "own",
    "checkins": "own", "research": "own", "adaptive-goals": "own", "autonomy": "own", "triage": "own",
    "facts": ("list", "show"), "mode": (None,), "level": (None,), "rhythm": (None, "status"),
    "dayplan": (None, "status", "show", "titles"), "firewall": ("status",), "dream": ("status", "run"),
    "lookups": (None, "status"), "suggestions": (None, "status"),
    "questions": ("list",), "asks": ("list",), "intake": ("list", "status"), "deferrals": (None,), "bench": (None,),
}


def _reads_only(cmd: str, rest: list[str]) -> bool:
    """True when ``cmd rest`` is one of the read-only forms in ``HOME_POLICY`` (never creates, migrates or writes)."""
    forms = HOME_POLICY.get(cmd)
    if not isinstance(forms, tuple) or (rest[0] if rest else None) not in forms:
        return False
    return not (cmd == "dayplan" and rest[0:1] == ["titles"] and len(rest) > 1)   # ``titles <kind> <value>`` writes


PERMIT_OPTS = ("label", "model", "scope", "daily_requests", "daily_tokens", "daily_cost_usd", "reserve_usd", "confirm_permission",
               "switch_router")


def setup_host(profile_home: Path):
    """The trusted host for ``providers``: ``ruby.hermes_host.setup_inventory(profile_home)`` (the same document
    Controls' ``set_provider_host`` takes), called fresh on every use. ``None`` when this checkout ships no
    ``ruby.hermes_host``; a module that fails to import is a host that fails (``host_error``), never no host."""
    import importlib
    try:
        hermes_host = importlib.import_module("ruby.hermes_host")
    except ModuleNotFoundError as exc:
        if exc.name == "ruby.hermes_host":
            return None
        return _failing_host
    except Exception:  # noqa: BLE001
        return _failing_host
    fn = getattr(hermes_host, "setup_inventory", None)
    if not callable(fn):
        return _failing_host
    def inventory():
        try:
            return fn(profile_home)
        except Exception as exc:
            if isinstance(exc, getattr(hermes_host, "HostUnavailable", ())):
                return None
            raise
    return inventory


def _failing_host():
    raise RuntimeError("ruby.hermes_host is unusable")


def providers_cmd(data: Path, argv: list[str], *, host=None) -> int:
    """``providers [status] | select <role> <key> [--confirm-cloud CODE] | change <role> <key> [...] |
    disconnect <role>|all | resume-collector <todoist|reminders> | permit model <key> --label L --model M --scope S [...] [--confirm-permission CODE]
    [--switch-router] | permit dream <key> --label L --model M [...] [--confirm-permission CODE] | revoke model|dream |
    rollback router`` over ``<data>/providers.json`` (:mod:`ruby.provider_setup`).
    Roles: tasks, model, messages. ``host`` is a zero-argument callable returning what the trusted Hermes host supplies
    (the ``set_provider_host`` document, or a ``provider_choices.discover`` inventory); ``None`` reports the
    actionable unavailable state. ``permit`` without ``--confirm-permission`` is the preview and writes nothing.
    Exit 0 done, 1 refused / unavailable, 2 usage or unsafe / malformed settings."""
    from ruby import hermes_model as hm, provider_setup as ps
    ap = argparse.ArgumentParser(prog="rubyctl.py providers", allow_abbrev=False)
    ap.add_argument("verb", nargs="?", default="status",
                    choices=["status", "preview", "select", "change", "disconnect", "resume-collector", "permit", "revoke", "rollback"])
    ap.add_argument("args", nargs="*")
    ap.add_argument("--confirm-cloud", dest="confirm")
    ap.add_argument("--label", "--auth-profile", dest="label",
                    help="permit: your name for this model choice, kept in Ruby only (router.json and the budget). It "
                         "is never sent and does not choose an account: Hermes uses the credentials it already has for "
                         "the provider. --auth-profile is the old spelling of this option")
    ap.add_argument("--model", help="permit: the exact model id")
    ap.add_argument("--scope", action="append", choices=list(hm.SCOPES), help="permit model: judge (check-ins). "
                    "dream is still accepted but does not let the overnight dream use the model: that needs its own "
                    "`permit dream`")
    ap.add_argument("--daily-requests", type=int, help="permit: requests per UTC day")
    ap.add_argument("--daily-tokens", type=int, help="permit: model tokens per UTC day")
    ap.add_argument("--daily-cost-usd", type=float, default=0.0, help="permit (cloud): USD per UTC day")
    ap.add_argument("--reserve-usd", type=float, default=0.0, help="permit (cloud): USD reserved per request")
    ap.add_argument("--confirm-permission", help="permit: the code the preview showed")
    ap.add_argument("--switch-router", action="store_true", help="permit: replace an existing router.json")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--data-dir")
    ap.add_argument("--hermes-home")
    a = ap.parse_args(argv)
    want = {"status": 0, "preview": 0, "select": 2, "change": 2, "disconnect": 1, "resume-collector": 1, "permit": 2, "revoke": 1,
            "rollback": 1}[a.verb]
    fixed = {"permit": ("model", "dream"), "revoke": ("model", "dream"), "rollback": ("router",)}.get(a.verb)
    dream = a.args[:1] == ["dream"]   # permit / revoke dream: the overnight dream's own permission
    used = [o for o in PERMIT_OPTS if getattr(a, o) not in (None, False, 0.0)]
    if len(a.args) != want or (fixed and a.args[0] not in fixed) or (a.confirm is not None and a.verb not in (
            "select", "change")) or (used and a.verb != "permit") or (a.verb == "permit" and not (
            a.label and a.model and bool(a.scope) != dream and not (dream and a.switch_router)
            and a.daily_requests is not None and a.daily_tokens is not None)):
        ap.error(f"usage: providers {a.verb}" + {
            "select": " <role> <key>", "change": " <role> <key>", "disconnect": " <role>|all", "resume-collector": " <todoist|reminders>",
            "permit": " model <key> --label L --model M --scope judge [--scope dream] --daily-requests N "
                      "--daily-tokens N [--daily-cost-usd C --reserve-usd R] [--confirm-permission CODE] [--switch-router]"
                      " | permit dream <key> --label L --model M --daily-requests N --daily-tokens N "
                      "--daily-cost-usd C --reserve-usd R [--confirm-permission CODE]",
            "revoke": " model|dream", "rollback": " router"}.get(a.verb, ""))

    def out(doc: dict, rc: int) -> int:
        if a.json:
            print(json.dumps(doc, sort_keys=True, ensure_ascii=True))
            return rc
        for role, row in doc.get("rows", {}).items():
            opts = ", ".join(o["key"] + (f" [{o['location']}]" if o["location"] else "") for o in row["options"])
            print(f"{role:9} {row['state']:18} {row['selected'] or '-':20} options: {opts or 'none'}")
            for o in row["options"]:
                if "disclosure" in o:
                    print(f"          cloud {o['key']}: {o['disclosure']} Confirm code: {o['confirm_code']}")
            if row.get("changed"):
                print(f"          changed: {', '.join(row['changed'])}")
            if row.get("remedy"):
                print(f"          {row['remedy']}")
        if doc.get("model_permission"):
            print(f"model permission: {doc['model_permission']}")
        if doc.get("dream_permission"):
            print(f"dream permission: {doc['dream_permission']} (overnight content may leave this computer; "
                  "`providers revoke dream` ends it)")
        if "router" in doc and isinstance(doc["router"], dict) and "client" in doc["router"]:
            r = doc["router"]
            print(f"router.json: {r['client'] or 'none'}" + ("; `providers rollback router` restores the earlier one"
                                                             if r["rollback"] else ""))
        if "preview" in doc:
            p = doc["preview"]
            print("Model permission preview (nothing has been granted or written):")
            print(p["disclosure"])
            print(p["router"]["text"])
            if p.get("note"):
                print(p["note"])
            print(f"To grant exactly this, repeat the command with --confirm-permission {p['confirm_permission']}"
                  + (" --switch-router" if p["router"]["action"] == "switch" else "") + ".")
        for k in ("result", "error"):
            if k in doc:
                print(f"{k}: {doc[k]}" + (f" ({doc['detail']})" if doc.get("detail") else ""))
        return rc

    got: dict = {}

    def view() -> tuple[dict | None, str | None]:
        if "inventory" not in got:
            try:
                doc = host() if host is not None else None
            except Exception:  # noqa: BLE001 — a failing host offers nothing; never a partial inventory
                raise ps.SetupError("host_error") from None
            got["inventory"], got["profile"] = ps.from_host(doc)
        return got["inventory"], got["profile"]

    def report(doc: dict) -> int:
        try:
            inventory, profile = view()
        except ps.SetupError as exc:   # the change itself needed no host: report it, rows unverified
            inventory, profile, doc = None, None, {**doc, "host": exc.code}
        overnight = ps.dream_permission_state(data, inventory, profile)
        if overnight is not None:
            doc = {**doc, "dream_permission": overnight}
        return out({**doc, "rows": ps.inspect(data, inventory),
                    "model_permission": ps.permission_state(data, inventory, profile),
                    "router": ps.router_client(data)}, 0)

    hint = {"confirm_cloud": "cloud route: read the disclosure in `providers status`, then repeat with "
                             "--confirm-cloud CODE",
            "confirm_cloud_mismatch": "the route or disclosure changed since that code was shown; check status",
            "unavailable": "not offered by this Hermes profile; nothing was changed and nothing else was chosen",
            "invalid_settings": "providers.json is malformed; `providers disconnect all` resets it",
            "host_unavailable": ps.HOST_REMEDY,
            "host_error": "the Hermes host failed to report this profile's connections; nothing was changed",
            "select_first": "choose this model first (providers select model <key>) and check it is `selected`",
            "profile_unverified": "Hermes did not supply a verified profile for the model permission",
            "invalid_permission": "label, model, scopes or limits are not valid for this route (a cloud route needs "
                                  "--daily-cost-usd and --reserve-usd; a local route has no cost)",
            "permission_mismatch": "the route, disclosure, router.json or profile changed since that code was shown, "
                                   "or the code is wrong; nothing was granted. Preview again",
            "permit_model_first": "the overnight dream uses only the route, label and model the check-ins use; run "
                                  "`providers permit model` for exactly these first",
            "router_switch_required": "router.json names another client; repeat with --switch-router to replace it "
                                      "(rollback: providers rollback router)",
            "switch_not_applicable": "router.json is not being replaced; drop --switch-router",
            "router_record_stale": "router.json changed after Ruby's last switch; Ruby will not guess which to keep",
            "router_changed": "router.json was edited after Ruby's switch; nothing was rolled back",
            "no_router_switch": "Ruby has not replaced or created router.json; nothing to roll back",
            "native_notices_present": "native notices are set up (or held after a disconnect) for this profile; a "
                                      "private channel is never chosen beside them (see `rubyctl notices status`)"}
    try:
        if a.verb in ("status", "preview"):
            view()   # a failing host is an error here, never rows that look checked
            return report({})
        if a.verb == "resume-collector":
            from ruby import almanac_setup
            almanac_setup.resume_collector(data, a.args[0])
            return out({"result": "resumed", "source": a.args[0]}, 0)
        if a.verb == "disconnect":
            res = ps.disconnect(data, a.args[0])
            withdrawn = ps.revoke_model_permission(data) if a.args[0] in ("model", "all") else "none"
            return report({**res, "withdrawn": withdrawn})
        if a.verb == "revoke" and dream:
            return report({"result": "revoked", "withdrawn": ps.revoke_dream_permission(data)})
        if a.verb == "revoke":
            return report({"result": "revoked", "withdrawn": ps.revoke_model_permission(data)})
        if a.verb == "rollback":
            res = ps.rollback_router(data)
            return report({"result": res["result"], "router_action": res["router"], "removed": res["removed"],
                           "withdrawn": res["model_permission"]})
        inventory, profile = view()
        if inventory is None:
            return out({"error": "host_unavailable", "detail": ps.HOST_REMEDY}, 1)
        if a.verb == "permit":
            try:
                limits = hm.Limits(a.daily_requests, a.daily_tokens, a.daily_cost_usd, a.reserve_usd)
            except (TypeError, ValueError):
                raise ps.SetupError("invalid_permission") from None
            if dream:
                terms = dict(account=a.label, model=a.model, limits=limits)
                if a.confirm_permission is None:
                    return out({"preview": ps.permit_dream_preview(data, inventory, profile, a.args[1], **terms)}, 0)
                res = ps.permit_dream(data, inventory, profile, a.args[1], **terms, confirm=a.confirm_permission,
                                      now=datetime.now().astimezone())
                return report({"result": res["result"], "router_action": res["router"]})
            terms = dict(account=a.label, model=a.model, scopes=a.scope, limits=limits)
            if a.confirm_permission is None:
                return out({"preview": ps.permit_preview(data, inventory, profile, a.args[1], **terms)}, 0)
            res = ps.permit(data, inventory, profile, a.args[1], **terms, confirm=a.confirm_permission,
                            switch_router=a.switch_router, now=datetime.now().astimezone())
            return report({"result": res["result"], "router_action": res["router"]})
        res = ps.select(data, inventory, a.args[0], a.args[1], now=datetime.now().astimezone(),
                        confirm_cloud=a.confirm, require_existing=a.verb == "change")
        return report(res)
    except ps.SetupError as exc:
        return out({"error": exc.code, "detail": hint.get(exc.code)},
                   2 if exc.code in ("invalid_settings", "unsafe_storage", "invalid_inventory") else 1)


# ---------------------------------------------------------------- W2 native notices (``rubyctl notices``)

_NOTICE_ERROR = re.compile(r"[a-z][a-z0-9_]{0,63}")
_NOTICE_PLATFORM = re.compile(r"[a-z][a-z0-9_]{0,31}")
_NOTICE_OPAQUE = re.compile(r"[A-Za-z0-9_-]{8,128}")
_NOTICE_OPS = {"status": {"op"}, "select": {"op", "platform", "code"}, "disconnect": {"op", "revision"},
               "resume": {"op", "revision"}}
NOTICE_STATE_TEXT = {
    "off": "not set up; Ruby's usual messaging is unchanged",
    "active": "the notice job is pinned to the selected platform's home channel",
    "paused": "the notice job is paused in Hermes, so nothing is sent; once Ruby's other jobs run, select the platform "
              "again to start it",
    "changed": "that home channel changed in Hermes since you chose it; nothing is sent until you select again",
    "unavailable": "that platform is not offered by this Hermes profile now; nothing is sent",
    "invalid": "the native notice settings cannot be read; nothing is sent",
    "held": "off, and Ruby's usual messages are held until you resume them or choose a channel"}


def _notice_call(P: dict, op: str, *args):
    """``ruby.native_jobs.<op>(*args)`` for the ruby profile only: ``HERMES_HOME`` is the profile home and Hermes' own
    checkout is importable (as for :func:`cron_api`), so the module verifies exactly that profile. Anything the module
    prints stays off this process' stdout and stderr. A ``status`` answer is passed through :func:`_notice_status`."""
    os.environ["HERMES_HOME"] = str(P["profile"])
    if str(agent_dir()) not in sys.path:
        sys.path.insert(0, str(agent_dir()))
    sink = io.StringIO()
    with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
        from ruby import native_jobs
        out = getattr(native_jobs, op)(*args)
    return _notice_status(out) if op == "status" else out


def _notice_status(st) -> dict:
    """A fresh copy of a ``native_jobs.status`` answer in exactly the W2 shape (``state``, ``selected``, ``options``
    of ``{platform, code}``, ``revision``), else ``ValueError("invalid_status")``: no other key, no deliver target and
    no private text ever passes through."""
    def text(v, rx):
        return isinstance(v, str) and type(v) is str and rx.fullmatch(v) is not None
    try:
        ok = (type(st) is dict and set(st) == {"state", "selected", "options", "revision"}
              and st["state"] in NOTICE_STATES and type(st["state"]) is str
              and (st["selected"] == "" and type(st["selected"]) is str or text(st["selected"], _NOTICE_PLATFORM))
              and text(st["revision"], _NOTICE_OPAQUE) and type(st["options"]) is list and len(st["options"]) <= 64
              and all(type(o) is dict and set(o) == {"platform", "code"} and text(o["platform"], _NOTICE_PLATFORM)
                      and text(o["code"], _NOTICE_OPAQUE) for o in st["options"]))
    except Exception:  # noqa: BLE001
        ok = False
    if not ok:
        raise ValueError("invalid_status")
    return {"state": st["state"], "selected": st["selected"], "revision": st["revision"],
            "options": [{"platform": o["platform"], "code": o["code"]} for o in st["options"]]}


def _notice_error(exc: BaseException) -> str:
    """The content-free code for a refusal: a ``ValueError`` whose single argument is a lower_snake code (else
    ``refused``), ``unavailable`` when the module cannot be imported, otherwise ``internal_error``."""
    if isinstance(exc, ImportError):
        return "unavailable"
    if isinstance(exc, ValueError):
        code = exc.args[0] if len(exc.args) == 1 else None
        return code if type(code) is str and _NOTICE_ERROR.fullmatch(code) else "refused"
    return "internal_error"


def _notice_request(raw: bytes) -> dict:
    """Exactly ``{"op": "status"}``, ``{"op": "select", "platform": str, "code": str}`` or ``{"op": "disconnect"
    | "resume", "revision": str}`` (strict JSON, one object, bounded); anything else raises ``ValueError``."""
    from ruby import provider_setup
    if len(raw) > NOTICE_REQUEST_MAX:
        raise ValueError("too_large")
    try:
        doc = provider_setup._strict_json(raw)         # duplicate keys and NaN / Infinity refused
    except (ValueError, RecursionError):
        raise ValueError("invalid_request") from None
    op = doc.get("op") if type(doc) is dict else None
    if type(op) is not str or op not in _NOTICE_OPS or set(doc) != _NOTICE_OPS[op] or not all(
            type(v) is str and 0 < len(v) <= NOTICE_VALUE_MAX for v in doc.values()):
        raise ValueError("invalid_request")
    return doc


def notices_api(home: Path) -> int:
    """``rubyctl notices api``: one request on stdin, one line on stdout -- the status dict after the operation, or
    ``{"error": code}``. Exit 0 status, 1 refused, 2 invalid request or redirected home. Never private text."""
    def out(doc: dict, rc: int) -> int:
        print(json.dumps(doc, sort_keys=True, ensure_ascii=True))
        return rc
    if _redirected_home(home):
        return out({"error": "redirected_home"}, 2)
    P = paths(home)
    try:
        req = _notice_request(sys.stdin.buffer.read(NOTICE_REQUEST_MAX + 1))
    except Exception:  # noqa: BLE001
        return out({"error": "invalid_request"}, 2)
    if not P["profile"].is_dir():
        return out({"error": "no_profile"}, 1)
    try:
        if req["op"] == "select":
            _notice_call(P, "select", P["data"], req["platform"], req["code"])
        elif req["op"] in ("disconnect", "resume"):
            _notice_call(P, req["op"], P["data"], req["revision"])
        return out(_notice_call(P, "status", P["data"]), 0)
    except (Exception, SystemExit) as exc:  # noqa: BLE001 — a code only, never the module's text
        return out({"error": _notice_error(exc)}, 1)


def _notice_review(data: Path) -> int:
    """``rubyctl notices review``: the owner reads, in this terminal only, the suggestions behind the notices
    (``native_offers.review``). Reading changes nothing and is not feedback."""
    from ruby import native_offers, store
    try:
        conn = store.open_existing(data)
    except Exception as exc:  # noqa: BLE001
        print(f"REFUSED: Ruby's store cannot be read here ({type(exc).__name__})")
        return 1
    lines = []
    if conn is not None:
        try:
            lines = native_offers.review(conn, data=data, now=datetime.now(timezone.utc))
        finally:
            conn.close()
    if not lines:
        print("nothing to review: no open suggestion is behind a notice")
        return 0
    print("Suggestions behind your notices (shown here only; reading changes nothing):")
    for line in lines:
        print(f"  {line}")
    print("Use the tag without brackets: rubyctl notices feedback TAG helpful|not-helpful (local only)")
    return 0


def _notice_feedback(P: dict, tag: str, choice: str) -> int:
    from ruby import notice_feedback, paths as ruby_paths
    try:
        data = P["data"]
        if data.resolve() != data or ruby_paths.db_path(data).resolve() != ruby_paths.db_path(data):
            raise ValueError("redirected_store")
        route = _notice_call(P, "route", data)
        sink = io.StringIO()
        with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
            notice_feedback.record(data, tag, choice, route=route, clock=lambda: datetime.now(timezone.utc))
    except (Exception, SystemExit):  # Never echo private text, target information or exception messages.
        print("REFUSED: check notices status and review; feedback requires a current, open notice without a hold")
        return 1
    print(f"Local feedback saved: {tag} {choice}")
    return 0


def apple_main(argv: list[str]) -> int:
    """Issue #39, the built-in Apple Calendar and Reminders reader: ``apple status`` (settings and the last scheduled
    check, read-only) and ``apple setup [calendar] [reminders] [--ask]`` (without ``--ask`` it only explains; with it,
    macOS is asked once). Never reads an event or reminder; never writes Ruby's settings (:mod:`ruby.apple_events_setup`)."""
    from ruby import apple_events_setup
    ap = argparse.ArgumentParser(prog="rubyctl.py apple", allow_abbrev=False)
    ap.add_argument("verb", choices=["status", "setup"])
    ap.add_argument("sources", nargs="*", metavar="calendar|reminders")
    ap.add_argument("--ask", action="store_true", help="setup: ask macOS for access now")
    ap.add_argument("--hermes-home", default=str(default_hermes_home()))
    a = ap.parse_args(argv)
    if any(s not in apple_events_setup.SOURCES for s in a.sources) or (a.verb == "status" and (a.sources or a.ask)):
        ap.error("usage: apple status | apple setup [calendar] [reminders] [--ask]")
    home = Path(a.hermes_home).expanduser().absolute()
    refusal = _redirected_home(home)
    if refusal:
        print(refusal)
        return 2
    if a.verb == "status":
        doc = apple_events_setup.status(paths(home)["data"])
    else:
        doc = apple_events_setup.setup(a.sources, a.ask)
    print(json.dumps(doc, indent=2, sort_keys=True, ensure_ascii=True))
    return 0 if doc.get("result") != "unsupported" and doc.get("settings") != "invalid" else 1


def channels_main(argv: list[str]) -> int:
    """The same channel selection / disclosure service as Ruby Controls; JSON stays local."""
    ap = argparse.ArgumentParser(prog="rubyctl.py channels", allow_abbrev=False)
    ap.add_argument("verb", nargs="?", default="status", choices=["status", "select", "work-on", "work-off", "disconnect"])
    ap.add_argument("--choice")
    ap.add_argument("--confirmation")
    ap.add_argument("--hermes-home", default=str(default_hermes_home()))
    a = ap.parse_args(argv)
    home = Path(a.hermes_home).expanduser().absolute()
    if _redirected_home(home):
        ap.error("requires an unredirected home")
    if (a.verb in ("select", "work-on")) != bool(a.choice) or (a.verb == "work-on") != bool(a.confirmation):
        ap.error("select needs --choice; work-on needs --choice and --confirmation from status")
    profile = home / "profiles" / "ruby"
    data = profile / "workspace"
    if not data.is_dir():
        print('{"ok":false,"code":"no_workspace"}')
        return 1
    from ruby import work_channel_setup, paths as ruby_paths
    from ruby.hermes_channels import _quiet
    req = {"op": a.verb.replace("-", "_")}
    if a.choice:
        req["choice"] = a.choice
    if a.confirmation:
        req["confirmation"] = a.confirmation
    old = os.environ.get("HERMES_HOME")
    os.environ["HERMES_HOME"] = str(profile)
    try:
        with _quiet():
            if a.verb not in ("work-off", "disconnect"):
                agent = ruby_paths.hermes_agent_dir()
                sys.path.insert(0, str(agent))
                ruby_paths.attach_hermes_packages(agent)
            answer = work_channel_setup.command(data, req, now=datetime.now(timezone.utc))
        print(json.dumps({"ok": True, **answer}, sort_keys=True))
        return 0
    except (Exception, SystemExit):
        print('{"ok":false,"code":"channel:unavailable"}')
        return 1
    finally:
        if old is None:
            os.environ.pop("HERMES_HOME", None)
        else:
            os.environ["HERMES_HOME"] = old


def notices_main(argv: list[str]) -> int:
    """Native notice management, local review and owner feedback for the ruby profile of ``--hermes-home``
    (never ``--data-dir``), through ``ruby.native_jobs``. Status writes nothing; no
    credential or deliver target is read or printed here."""
    if argv[:1] == ["api"]:
        rest = argv[1:]
        if rest == []:
            home_s = str(default_hermes_home())
        elif len(rest) == 2 and rest[0] == "--hermes-home":
            home_s = rest[1]
        elif len(rest) == 1 and rest[0].startswith("--hermes-home="):
            home_s = rest[0].split("=", 1)[1]
        else:
            print(json.dumps({"error": "invalid_request"}))
            return 2
        return notices_api(Path(home_s).expanduser().absolute())
    from ruby import native_offers
    ap = argparse.ArgumentParser(prog="rubyctl.py notices", allow_abbrev=False)
    ap.add_argument("verb", choices=["status", "select", "disconnect", "resume", "review", "feedback", "api"])
    ap.add_argument("platform", nargs="?", metavar="PLATFORM_OR_TAG", help="select: platform; feedback: review tag")
    ap.add_argument("label", nargs="?", choices=("helpful", "not-helpful"))
    ap.add_argument("--confirm", help="select: the code shown for that platform by `notices status`")
    ap.add_argument("--revision", help="disconnect / resume: the revision shown by `notices status`")
    ap.add_argument("--hermes-home", default=str(default_hermes_home()))
    a = ap.parse_args(argv)
    if a.verb == "feedback":
        if not a.platform or not a.label or a.confirm is not None or a.revision is not None:
            ap.error("usage: notices feedback TAG helpful|not-helpful")
    elif a.label is not None or (a.verb == "select") != (a.platform is not None and a.confirm is not None) \
            or (a.verb != "select" and (a.platform is not None or a.confirm is not None)) \
            or (a.verb in ("disconnect", "resume")) != (a.revision is not None):
        ap.error({"select": "usage: notices select PLATFORM --confirm CODE",
                  "disconnect": "usage: notices disconnect --revision REV",
                  "resume": "usage: notices resume --revision REV"}.get(a.verb, f"usage: notices {a.verb}"))
    home = Path(a.hermes_home).expanduser().absolute()
    refusal = _redirected_home(home)
    if refusal:
        print(refusal)
        return 2
    P = paths(home.resolve())
    if not P["profile"].is_dir():
        print(f"REFUSED: profile {PROFILE!r} does not exist at {P['profile']}")
        return 2
    if a.verb == "review":
        return _notice_review(P["data"])
    if a.verb == "feedback":
        return _notice_feedback(P, a.platform, a.label)
    try:
        if a.verb == "select":
            _notice_call(P, "select", P["data"], a.platform, a.confirm)
        elif a.verb in ("disconnect", "resume"):
            _notice_call(P, a.verb, P["data"], a.revision)
        st = _notice_call(P, "status", P["data"])
    except (Exception, SystemExit) as exc:  # noqa: BLE001
        print(f"error: {_notice_error(exc)} (see `rubyctl notices status`; use the code or revision it shows now)")
        return 1
    print(f"native notices: {st['state']} ({NOTICE_STATE_TEXT[st['state']]})")
    print(f"selected: {st['selected'] or 'none'}")
    for o in st["options"]:
        print(f"option {o['platform']} home channel: rubyctl notices select {o['platform']} --confirm {o['code']}")
    if not st["options"]:
        print("options: none (Ruby offers only a platform whose single home channel Hermes resolves exactly)")
    if st["state"] == "held":
        print(f"resume: rubyctl notices resume --revision {st['revision']}")
    elif st["state"] != "off":
        print(f"disconnect: rubyctl notices disconnect --revision {st['revision']}")
    print(f"What a notice is: for a personal (non-work) suggestion, the chosen home channel gets only the fixed alert "
          f"\"{native_offers.NOTICE}\" Read the suggestion here with `rubyctl notices review`. Replies or reactions "
          "to the alert do nothing, and nothing is approved from it. It replaces Ruby's usual message delivery for "
          "this profile; after a disconnect Ruby's messages stay held until `notices resume`.")
    return 0


GUIDANCE_SAYS = {
    ("goals", "on"): "Goals are on: you can add and change goals in Ruby Controls or with `rubyctl.py goals`.",
    ("goals", "off"): "Goals are off: saved goals are kept and can be read, but not added or changed.",
    ("notes", "on"): "Notes are on: Ruby's check-ins and daily messages use \"What Ruby should bring up\".",
    ("notes", "off"): "Notes are off: Ruby's check-ins and daily messages do not use \"What Ruby should bring up\". The text is kept.",
}


def _guidance_cmd(data: Path, kind: str, verb: str, as_json: bool) -> int:
    """``goals on|off`` and ``notes status|on|off``: one switch file, nothing else (``goals on`` also creates the
    empty store of an installed Ruby that has not run a check yet)."""
    import sqlite3
    from ruby import controls, store
    code = None
    if not (data / "manifest.json").is_file():
        code = "not_installed"
    elif verb != "status":
        try:
            store._private(data)
            if (kind, verb) == ("goals", "on"):
                _open_guidance_store(data)
            if _guidance_mode(data, kind) != verb:
                _set_guidance(data, kind, verb)
        except controls.ControlsError as exc:
            code = exc.code
        except (OSError, sqlite3.Error):
            code = "write_failed"
    mode = _guidance_mode(data, kind) if code is None else None
    if code is None and mode == "invalid":
        code = f"{GUIDANCE[kind]}_config"
    if as_json:
        print(json.dumps({"ok": True, "switch": mode} if code is None else {"ok": False, "code": code}, sort_keys=True))
    else:
        print(GUIDANCE_SAYS[kind, mode] if code is None else f"REFUSED: {code}")
    return 0 if code is None else 2


GOAL_HELP_SAYS = {
    "check": "when you type or rename a goal in Ruby Controls, Ruby reads it once and may suggest a clearer wording "
             "or ask up to two questions. When the model is busy this can take up to a minute, and the goal is then "
             "saved as you typed it",
    "fact": "on the overnight run, at most one plain fact about a goal (arithmetic on your own numbers and dates), "
            "shown in Ruby Controls under Overnight ideas. Ruby checks the sum, not the words in front of it, so read "
            "the working in the brackets",
    "offers": "on the overnight run, Ruby may offer one piece of legwork for a goal, shown in Ruby Controls; on your "
              "yes she writes a brief for you to paste into your main assistant, and starts nothing herself. The brief "
              "holds the goal's title, the task, the column names and the box labels in Ruby's words (which can repeat "
              "details you wrote under that goal), what you typed and a folder path that usually includes your computer "
              "user name, so pasting it into an assistant that uses a cloud model sends all of that there",
}
# Said whenever fact or offers is turned on, and by ``goals help`` alone: the switch is not all it takes.
GOAL_HELP_STAGE = ("fact and offers also need the overnight stage line in dream.json: one goal-help entry in "
                   "external_stages, with your own full paths. If there is none yet, copy it from "
                   "core/config/dream.example.json (docs/USER-GUIDE.md, \"Offers of legwork\"). Without that line "
                   "nothing is worked out and nothing is shown.")
GOAL_HELP_MORE = (
    "Turn one on or off: rubyctl.py goals help check|fact|offers on|off. All three are off until you turn them on.",
    GOAL_HELP_STAGE,
    "Goal help needs a local model route (router.json). On a Hermes model route every request is refused, so nothing "
    "is ever shown.",
    "Going back to an older Ruby: remove the goal-help line from dream.json first. The older Ruby has no "
    "ruby_goal_fact.py, and the missing script would mark each night partial.",
)


def _goal_help_cmd(data: Path, args: list[str], as_json: bool) -> int:
    """``goals help [status]`` and ``goals help check|fact|offers on|off``: the one settings file
    ``controls/goal_help.json`` (``ruby.goal_help``), nothing else. Absent or invalid = all off."""
    from ruby import controls, goal_help, store
    usage = "usage: rubyctl.py goals help [status] | check|fact|offers on|off [--json] [--data-dir DIR]"
    setting = len(args) == 2 and args[0] in goal_help.KEYS and args[1] in goal_help.MODES
    if not setting and args not in ([], ["status"]):
        print(usage)
        return 2
    code = None
    if not (data / "manifest.json").is_file():
        code = "not_installed"
    elif setting:
        try:
            store._private(data)
            goal_help.save(data, args[0], args[1] == "on")
        except controls.ControlsError as exc:
            code = exc.code
        except OSError:
            code = "write_failed"
    if code is not None:
        print(json.dumps({"ok": False, "code": code}, sort_keys=True) if as_json else f"REFUSED: {code}")
        return 2
    state = goal_help.load(data)
    if as_json:
        print(json.dumps({"ok": True, "goal_help": state}, sort_keys=True))
        return 0
    print("Goal help: " + ", ".join(f"{k} {'on' if state[k] else 'off'}" for k in goal_help.KEYS))
    if setting:
        print(f"{args[0]} is {args[1]}: {GOAL_HELP_SAYS[args[0]]}." if args[1] == "on"
              else f"{args[0]} is off.")
        if args[1] == "on" and args[0] in ("fact", "offers"):
            print(GOAL_HELP_STAGE)
    else:   # ``goals help`` alone explains all three switches
        for k in goal_help.KEYS:
            print(f"  {k} ({'on' if state[k] else 'off'}): {GOAL_HELP_SAYS[k]}.")
        print("\n".join(GOAL_HELP_MORE))
    return 0


def goals_cmd(argv: list[str], kind: str = "goals") -> int:
    """Goals Slice 1 for the operator: the same verbs as ``ruby_goals.py`` (actor ``controls``: the human, so every
    write is ``told``) plus ``import [--apply]`` of P0 goal folders (dry run by default). Never creates or migrates the
    store; writes need ``controls/goals.json`` on. Human lines, or ``--json`` for the document. ``on`` / ``off`` set
    that switch; ``kind="notes"`` is the ``notes`` command (only the switch of the notes page)."""
    import ruby_goals

    rest, opts, i = [], {"--data-dir": None, "--hermes-home": None}, 0
    as_json = False
    while i < len(argv):
        t = argv[i]
        key = t.split("=", 1)[0]
        if t == "--json":
            as_json = True
        elif key in opts and "=" in t:
            opts[key] = t.split("=", 1)[1]
        elif key in opts and i + 1 < len(argv):
            opts[key] = argv[i + 1]
            i += 1
        else:
            rest.append(t)
        i += 1
    home = Path(opts["--hermes-home"] or default_hermes_home()).expanduser().absolute()
    if not opts["--data-dir"] and (refusal := _redirected_home(home)):   # the store would come from the home
        print(refusal)
        return 2
    home = home.resolve()
    data = Path(opts["--data-dir"]).expanduser() if opts["--data-dir"] else paths(home)["data"]
    if len(rest) == 1 and rest[0] in (("on", "off") if kind == "goals" else ("status", "on", "off")):
        return _guidance_cmd(data, kind, rest[0], as_json)
    if kind == "goals" and rest[:1] == ["help"]:   # goal help: its own switch file; no goal verb is named "help"
        return _goal_help_cmd(data, rest[1:], as_json)
    if kind == "notes":
        print("usage: rubyctl.py notes status|on|off [--json] [--data-dir DIR]")
        return 2
    doc, _rc = ruby_goals.run_safe(rest, actor="controls", data=data)
    if as_json:
        print(json.dumps(doc, sort_keys=True))
    elif doc.get("ok"):
        lines = doc["lines"] if "lines" in doc else [doc["line"]]
        print("\n".join(lines) if lines else "no goals")
    elif doc.get("code") == "usage":
        print("usage: rubyctl.py goals list|show|create|update|progress|note|milestone-add|milestone-done|complete|"
              "delete|import|on|off [options] [--json] [--data-dir DIR]   (options: see ruby_goals.py)")
    else:
        print(f"REFUSED: {doc['code']}")
    return 0 if doc.get("ok") else 2


def practice_main(argv: list[str]) -> int:
    """No data-dir, shell, or provider options. HERMES_HOME must name the ruby profile."""
    from ruby import watch_controls
    ap = argparse.ArgumentParser(prog="rubyctl.py practice", allow_abbrev=False,
                                 description="Fictional personal watches only, in a strict synthetic shadow profile.")
    ap.add_argument("op", choices=("inspect", "opt-in", "pause", "correct", "forget", "revoke"))
    ap.add_argument("token", nargs="?", help="correct/forget only: the current token from inspect")
    args = ap.parse_args(argv)
    home = Path(os.environ.get("HERMES_HOME", ""))
    if not home.is_absolute() or home.parts[-2:] != ("profiles", "ruby"):
        print(json.dumps({"error": "ruby_profile_required"}))
        return 2
    result = watch_controls.command(home / "workspace", args.op, token=args.token)
    print(json.dumps(result, sort_keys=True))
    return 2 if "error" in result else 0


# ---------------------------------------------------------------- host relay (``rubyctl relay``)

RELAY_TEXT_MAX = 400


def relay_main(argv: list[str]) -> int:
    """``relay status | enable --host H --platform P --target-digest SHA256 [--confirm CODE] | disable | disconnect |
    take --generation N [--limit N] | confirm --ref delivery:N (--message-id ID [...] | --evidence host_ack) [--delivered-at ISO] |
    decline --ref delivery:N --reason CODE | feedback
    --reply-to ID --inbound-id ID [--ref delivery:N] (reply text on stdin) | history [--days N]`` for the ruby profile of ``--hermes-home`` (``ruby.host_relay``). One JSON object
    on stdout; refusals are ``{"error": code}`` (exit 1; ``take --limit`` outside 1..8 is ``invalid_limit``). ``take``
    is the only output that carries offer text."""
    ap = argparse.ArgumentParser(prog="rubyctl.py relay", allow_abbrev=False)
    ap.add_argument("verb", choices=["status", "enable", "disable", "disconnect", "take", "confirm", "decline",
                                     "feedback", "history"])
    ap.add_argument("--confirm")
    ap.add_argument("--delivered-at")
    ap.add_argument("--hermes-home", default=str(default_hermes_home()))
    ap.add_argument("--host")
    ap.add_argument("--platform")
    ap.add_argument("--target-digest")
    ap.add_argument("--ref")
    ap.add_argument("--message-id", action="append", default=[])
    ap.add_argument("--evidence", default="message_id", choices=["message_id", "host_ack"])
    ap.add_argument("--limit", type=int, default=1)
    ap.add_argument("--generation", type=int)
    ap.add_argument("--reason")
    ap.add_argument("--reply-to")
    ap.add_argument("--inbound-id")
    ap.add_argument("--days", type=int, default=7)
    a = ap.parse_args(argv)

    def out(doc, rc: int = 0) -> int:
        print(json.dumps(doc, sort_keys=True, ensure_ascii=True))
        return rc
    home = Path(a.hermes_home).expanduser().absolute()
    if _redirected_home(home):
        return out({"error": "redirected_home"}, 2)
    P = paths(home.resolve())
    if not P["profile"].is_dir() or not P["data"].is_dir():
        return out({"error": "not_installed"}, 1)
    os.environ["RUBY_DATA"] = str(P["data"])
    from ruby import host_relay, store
    now = datetime.now(timezone.utc)
    if os.environ.get("RUBY_NOW"):               # the same pinned clock convention as ``rubyctl context``
        try:
            now = datetime.fromisoformat(os.environ["RUBY_NOW"])
        except ValueError:
            return out({"error": "bad_clock"}, 2)
        if now.tzinfo is None:
            return out({"error": "bad_clock"}, 2)
        now = now.astimezone(timezone.utc)
    try:
        if a.verb == "status":
            return out(host_relay.status(P["data"]))
        if a.verb == "enable":
            return out(host_relay.enable(P["data"], host=a.host, platform=a.platform, target_sha256=a.target_digest,
                                         now=now, confirm=a.confirm))
        if a.verb in ("disable", "disconnect"):
            conn = store.open_existing(P["data"])
            try:
                fn = host_relay.disable if a.verb == "disable" else host_relay.disconnect
                return out(fn(P["data"], now=now, conn=conn))
            finally:
                if conn is not None:
                    conn.close()
        conn = store.open_existing(P["data"])
        if conn is None:
            return out({"error": "store_unavailable"}, 1)
        try:
            if a.verb == "take":
                if a.generation is None or not 1 <= a.generation < 10**9:
                    return out({"error": "generation_required"}, 1)
                if not 1 <= a.limit <= host_relay.MAX_TAKE:   # never the "nothing to send" answer (it took nothing)
                    return out({"error": "invalid_limit"}, 1)
                return out({"handoffs": host_relay.take(conn, data=P["data"], now=now, limit=a.limit,
                                                       generation=a.generation)})
            if a.verb == "confirm":
                when = None
                if a.delivered_at:
                    try:
                        when = datetime.fromisoformat(a.delivered_at)
                    except ValueError:
                        return out({"error": "invalid_delivered_at"}, 1)
                    if when.tzinfo is None:
                        return out({"error": "invalid_delivered_at"}, 1)
                return out(host_relay.confirm(conn, data=P["data"], now=now, ref=a.ref, message_ids=a.message_id,
                                              evidence=a.evidence, delivered_at=when))
            if a.verb == "decline":
                return out(host_relay.decline(conn, data=P["data"], now=now, ref=a.ref, reason=a.reason))
            if a.verb == "feedback":
                raw = sys.stdin.buffer.read(RELAY_TEXT_MAX * 4 + 1)
                text = raw.decode("utf-8", "replace") if len(raw) <= RELAY_TEXT_MAX * 4 else ""
                return out(host_relay.feedback(conn, data=P["data"], now=now, reply_to=a.reply_to,
                                               inbound_id=a.inbound_id, text=text, ref=a.ref))
            return out({"history": host_relay.history(conn, data=P["data"], now=now, days=a.days)})
        finally:
            conn.close()
    except Exception as exc:  # noqa: BLE001 — a code only, never the module's text
        return out({"error": _notice_error(exc)}, 1)


IMSG_TEST_TEXT = "iMessage setup test. Reply to this message to check Ruby's connection."
IMSG_PERMISSIONS = ("In System Settings > Privacy & Security, give Full Disk Access to the app that runs Ruby "
               "(your terminal for setup; the gateway host for background use). For sending, allow that app "
               "to control Messages under Automation. Sign in to Messages first. Restart that host after changing "
               "permissions. Contacts permission is optional; the handle is always shown.")


class ImsgSetupError(ValueError):
    pass


def imsg_binding_for(chat: dict, home: Path, binary: str) -> dict:
    if not isinstance(chat, dict):
        raise ImsgSetupError("Chat identity unavailable; update imsg and try again.")
    handle = imsg_config.handle_of(chat.get("guid")) if isinstance(chat.get("guid"), str) else None
    if (handle is None or chat.get("is_group") is not False or chat.get("participants") != [handle]
            or chat.get("service") not in ("iMessage", "iMessageLite")):
        raise ImsgSetupError("Only one-person iMessage chats are supported. Groups, SMS and unknown services are refused.")
    doc = {"enabled": True, "owner": home.name, "chat_guid": chat["guid"], "chat_rowid": chat.get("id"),
           "allowed_sender": handle, "imsg_bin": binary, "plain_owner": False}
    imsg_config.parse(doc, profile_home=home)
    return doc


def _imsg_private_home(home: Path) -> None:
    # Never write through a linked profile or parent; the CLI also fences redirected homes.
    if not home.is_dir() or any(p.is_symlink() for p in (home, *home.parents)):
        raise ImsgSetupError("Profile is missing or linked. Create a real Ruby profile first.")
    from ruby.missions.permissions import check_dir, UnsafeStorage
    try:
        check_dir(home)
    except UnsafeStorage:
        raise ImsgSetupError("Profile is not private. Restrict it to your user before setup.") from None


def _imsg_save_new(home: Path, doc: dict) -> None:
    """Create, never replace, an owner-only binding. Existing hand-installed settings are never changed."""
    _imsg_private_home(home)
    data = (json.dumps(doc, indent=2) + "\n").encode()
    fd = os.open(home / imsg_config.CONFIG_NAME, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
    except BaseException:
        # Leave a partial file for the operator rather than accidentally removing a raced replacement.
        raise


def imsg_guided(home: Path, *, ask=input, show=print, run=subprocess.run, which=shutil.which,
           system=platform.system, rpc_factory=None, send=None) -> int:
    try:
        if system() != "Darwin":
            raise ImsgSetupError("iMessage needs a Mac. Windows and Linux are not supported.")
        _imsg_private_home(home)
        if os.path.lexists(home / imsg_config.CONFIG_NAME):
            raise ImsgSetupError("imsg.json already exists; setup leaves it unchanged. See docs/IMESSAGE.md to review it.")
        binary = which("imsg")
        if not binary:
            raise ImsgSetupError("imsg is missing. Install it separately: brew install steipete/tap/imsg; then retry.")
        result = run([binary, "--help"], capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=15)
        if result.returncode or not re.search(r"\bimsg 0\.20\.0\b", result.stdout):
            raise ImsgSetupError("Setup is qualified for imsg 0.20.0. Install that version or check compatibility first.")
        show(IMSG_PERMISSIONS)
        with (rpc_factory(binary) if rpc_factory else ImsgRpcSession(binary)) as rpc:
            status = rpc.call("status", {}, timeout=15)
            if not isinstance(status, dict) or (status.get("database") or {}).get("ready") is not True:
                raise ImsgSetupError("Messages database unavailable: check Full Disk Access and sign-in. " + IMSG_PERMISSIONS)
            rows = rpc.call("chats.list", {"limit": 30}, timeout=15)
            chats = rows.get("chats", []) if isinstance(rows, dict) else []
            choices = []
            for chat in chats:
                try:
                    doc = imsg_binding_for(chat, home, binary)
                except (ImsgSetupError, imsg_config.ConfigError):
                    continue
                choices.append(chat)
                show(f"{len(choices)}. Person: {chat.get('contact_name') or chat.get('name') or doc['allowed_sender']!r}; "
                     f"handle: {doc['allowed_sender']!r}; chat: {doc['chat_guid']!r}; id: {doc['chat_rowid']}")
            if not choices:
                raise ImsgSetupError("No eligible private iMessage chat. Start a one-person iMessage conversation in Messages first.")
            selection = ask("Choose a chat number (blank cancels): ").strip()
            if not selection:
                return 0
            if not selection.isdecimal() or not 1 <= int(selection) <= len(choices):
                raise ImsgSetupError("Choose one of the displayed chat numbers; nothing was sent.")
            chosen = choices[int(selection) - 1]
            fresh = rpc.call("chats.get", {"chat_id": chosen["id"]}, timeout=15)
            doc = imsg_binding_for(fresh, home, binary)
            if any(fresh.get(k) != chosen.get(k) for k in ("id", "guid", "participants", "service", "is_group")):
                raise ImsgSetupError("Chat identity changed; nothing was sent. Start setup again.")
            show(f"Chosen person: {fresh.get('contact_name') or fresh.get('name') or doc['allowed_sender']!r}; "
                 f"handle: {doc['allowed_sender']!r}; chat: {doc['chat_guid']!r}; id: {doc['chat_rowid']}")
        if ask("Send ONE fixed test message to this person and select iMessage for Ruby sends if confirmed? Type yes: ") != "yes":
            show("Cancelled. Nothing sent or saved.")
            return 0
        _imsg_private_home(home)
        if os.path.lexists(home / imsg_config.CONFIG_NAME):
            raise ImsgSetupError("imsg.json appeared during setup; nothing was sent or changed.")
        cfg = imsg_config.parse(doc, profile_home=home)
        out = (send or imsg_outbound.send)(cfg, IMSG_TEST_TEXT, now=datetime.now(timezone.utc), correlation="setup")
        if not out.confirmed:
            show("Test not confirmed (" + out.state + "). It may have arrived. Never retry an uncertain send. "
                 "No binding saved; inspect the local ledger before another attempt. " + IMSG_PERMISSIONS)
            return 1
        _imsg_save_new(home, doc)
        show("Test confirmed; private imsg.json saved. Sending is now selected for Ruby; existing holds and practice "
             "mode still apply. Receiving stays off until you enable ruby_imsg and platforms.imsg in Hermes, "
             "set IMSG_ALLOWED_USERS to the chosen handle, and restart your Ruby gateway. See docs/IMESSAGE.md.")
        return 0
    except (ImsgSetupError, imsg_config.ConfigError, OSError, ValueError, TimeoutError, subprocess.SubprocessError) as exc:
        # Never print provider errors: they can contain private chat metadata.
        show(str(exc) if isinstance(exc, ImsgSetupError) else "Setup refused (" + type(exc).__name__ + "). " + IMSG_PERMISSIONS)
        return 2
    except Exception as exc:
        show("imsg unavailable (" + type(exc).__name__ + "). " + IMSG_PERMISSIONS)
        return 2

def imessage_cmd(argv: list[str]) -> int:
    """Explicit, local terminal setup; never run by install or upgrade."""
    ap = argparse.ArgumentParser(prog="rubyctl.py imessage", allow_abbrev=False)
    ap.add_argument("verb", choices=["setup"])
    ap.add_argument("--hermes-home", default=str(default_hermes_home()))
    a = ap.parse_args(argv)
    home = Path(a.hermes_home).expanduser().absolute()
    if refusal := _redirected_home(home):
        print(refusal)
        return 2
    return imsg_guided(paths(home)["profile"])


def checkins_cmd(argv: list[str]) -> int:
    """``checkins [status] | prose-mode strict|model_first | max-chars 320|600|800 | multi-item on|off``."""
    from ruby import checkin_mode, controls, store
    usage = ("usage: rubyctl.py checkins [status] | prose-mode strict|model_first | "
             "max-chars 320|600|800 | multi-item on|off [--json] [--data-dir DIR]")
    as_json = False
    opts: dict[str, str | None] = {"--data-dir": None, "--hermes-home": None}
    rest: list[str] = []
    i = 0
    while i < len(argv):
        t = argv[i]
        key = "--hermes-home" if t == "--home" else t
        if t == "--json":
            as_json = True
        elif key in opts and i + 1 < len(argv):
            opts[key] = argv[i + 1]
            i += 1
        else:
            rest.append(t)
        i += 1
    home = Path(opts["--hermes-home"] or default_hermes_home()).expanduser().absolute()
    if not opts["--data-dir"] and (refusal := _redirected_home(home)):
        print(refusal)
        return 2
    home = home.resolve()
    data = Path(opts["--data-dir"]).expanduser() if opts["--data-dir"] else paths(home)["data"]
    key_map = {"prose-mode": "prose_mode", "max-chars": "max_chars", "multi-item": "multi_item"}
    if rest and rest != ["status"]:
        if len(rest) != 2 or rest[0] not in key_map:
            print(usage)
            return 2
        k = key_map[rest[0]]
        raw_val = rest[1]
        val: object = int(raw_val) if k == "max_chars" and raw_val.isdigit() else raw_val
        if not checkin_mode.valid(k, val):
            print(usage)
            return 2
        try:
            checkin_mode.save(data, k, val)
        except (ValueError, controls.ControlsError) as exc:
            msg = str(exc)
            if as_json:
                print(json.dumps({"ok": False, "code": msg}, sort_keys=True))
            else:
                print(f"REFUSED: {msg}")
            return 2
    state = checkin_mode.load(data)
    if as_json:
        print(json.dumps({"ok": True, "checkins": state}, sort_keys=True))
        return 0
    print(f"Check-ins: prose_mode {state['prose_mode']}, max_chars {state['max_chars']}, "
          f"multi_item {state['multi_item']}")
    return 0


def research_cmd(argv: list[str]) -> int:
    """``research [status] | mode off|offer_only|auto_prepare | sources <csv> | daily-runs <1-10> | max-budget <usd> | auto-deliver on|off | jobs``."""
    from ruby import controls, research_mode, research_worker
    usage = ("usage: rubyctl.py research [status] | mode off|offer_only|auto_prepare | sources <csv> | "
             "daily-runs <1-10> | max-budget <usd> | auto-deliver on|off | jobs [--json] [--data-dir DIR]")
    as_json = False
    opts: dict[str, str | None] = {"--data-dir": None, "--hermes-home": None}
    rest: list[str] = []
    i = 0
    while i < len(argv):
        t = argv[i]
        key = "--hermes-home" if t == "--home" else t
        if t == "--json":
            as_json = True
        elif key in opts and i + 1 < len(argv):
            opts[key] = argv[i + 1]
            i += 1
        else:
            rest.append(t)
        i += 1
    home = Path(opts["--hermes-home"] or default_hermes_home()).expanduser().absolute()
    if not opts["--data-dir"] and (refusal := _redirected_home(home)):
        print(refusal)
        return 2
    home = home.resolve()
    data = Path(opts["--data-dir"]).expanduser() if opts["--data-dir"] else paths(home)["data"]
    if rest == ["jobs"]:
        jobs = research_worker.list_jobs(data)
        if as_json:
            print(json.dumps({"ok": True, "jobs": jobs}, sort_keys=True))
        else:
            for j in jobs:
                print(f"{j['id']} [{j['state']}] {j['topic'][:80]}")
            if not jobs:
                print("no research jobs")
        return 0
    key_map = {
        "mode": "mode", "sources": "sources", "daily-runs": "daily_runs",
        "max-budget": "max_budget_usd", "auto-deliver": "auto_deliver",
    }
    if rest and rest != ["status"]:
        if len(rest) != 2 or rest[0] not in key_map:
            print(usage)
            return 2
        k = key_map[rest[0]]
        raw_val = rest[1]
        val: object
        if k == "sources":
            val = [s.strip() for s in raw_val.split(",") if s.strip()]
        elif k == "daily_runs":
            val = int(raw_val) if raw_val.isdigit() else raw_val
        elif k == "max_budget_usd":
            try:
                val = float(raw_val)
            except ValueError:
                val = raw_val
        else:
            val = raw_val
        if not research_mode.valid(k, val):
            print(usage)
            return 2
        try:
            research_mode.save(data, k, val)
        except (ValueError, controls.ControlsError) as exc:
            msg = str(exc)
            if as_json:
                print(json.dumps({"ok": False, "code": msg}, sort_keys=True))
            else:
                print(f"REFUSED: {msg}")
            return 2
    state = research_mode.load(data)
    jobs = research_worker.list_jobs(data, limit=10)
    if as_json:
        print(json.dumps({"ok": True, "research": state, "jobs": jobs}, sort_keys=True))
        return 0
    print(f"Research: mode {state['mode']}, sources {','.join(state['sources'])}, "
          f"daily_runs {state['daily_runs']}, max_budget_usd {state['max_budget_usd']:.2f}, "
          f"auto_deliver {state['auto_deliver']}")
    return 0


def adaptive_goals_cmd(argv: list[str]) -> int:
    """``adaptive-goals [status] | mode off|suggest|auto_adjust_temp | max-days <1-14> | step-down on|off | spawn-prep on|off | list``."""
    from ruby import adaptive_goals, adaptive_goals_mode, controls
    usage = ("usage: rubyctl.py adaptive-goals [status] | mode off|suggest|auto_adjust_temp | "
             "max-days <1-14> | step-down on|off | spawn-prep on|off | list [--json] [--data-dir DIR]")
    as_json = False
    opts: dict[str, str | None] = {"--data-dir": None, "--hermes-home": None}
    rest: list[str] = []
    i = 0
    while i < len(argv):
        t = argv[i]
        key = "--hermes-home" if t == "--home" else t
        if t == "--json":
            as_json = True
        elif key in opts and i + 1 < len(argv):
            opts[key] = argv[i + 1]
            i += 1
        else:
            rest.append(t)
        i += 1
    home = Path(opts["--hermes-home"] or default_hermes_home()).expanduser().absolute()
    if not opts["--data-dir"] and (refusal := _redirected_home(home)):
        print(refusal)
        return 2
    home = home.resolve()
    data = Path(opts["--data-dir"]).expanduser() if opts["--data-dir"] else paths(home)["data"]
    if rest == ["list"]:
        rows = adaptive_goals.list_adaptations(data)
        if as_json:
            print(json.dumps({"ok": True, "adaptations": rows}, sort_keys=True))
        else:
            for r in rows:
                print(f"{r['id']} [{r['state']}] goal={r['goal_id']} {r['temp_cadence']} until {r['expires_on']}")
            if not rows:
                print("no adaptations")
        return 0
    if len(rest) == 2 and rest[0] in ("approve", "decline", "revert"):
        fn = {"approve": adaptive_goals.approve, "decline": adaptive_goals.decline,
              "revert": adaptive_goals.revert}[rest[0]]
        res = fn(data, rest[1])
        if as_json:
            print(json.dumps(res, sort_keys=True))
        else:
            print(f"{res.get('adaptation_id', rest[1])}: {res.get('state') or res.get('code')}")
        return 0 if res.get("ok") else 2
    key_map = {
        "mode": "mode", "max-days": "max_exception_days",
        "step-down": "allow_difficulty_step_down", "spawn-prep": "spawn_prep_work",
    }
    if rest and rest != ["status"]:
        if len(rest) != 2 or rest[0] not in key_map:
            print(usage)
            return 2
        k = key_map[rest[0]]
        raw_val = rest[1]
        val: object = int(raw_val) if k == "max_exception_days" and raw_val.isdigit() else raw_val
        if not adaptive_goals_mode.valid(k, val):
            print(usage)
            return 2
        try:
            adaptive_goals_mode.save(data, k, val)
        except (ValueError, controls.ControlsError) as exc:
            msg = str(exc)
            if as_json:
                print(json.dumps({"ok": False, "code": msg}, sort_keys=True))
            else:
                print(f"REFUSED: {msg}")
            return 2
    state = adaptive_goals_mode.load(data)
    rows = adaptive_goals.list_adaptations(data, limit=10)
    if as_json:
        print(json.dumps({"ok": True, "adaptive_goals": state, "adaptations": rows}, sort_keys=True))
        return 0
    print(f"Adaptive goals: mode {state['mode']}, max_exception_days {state['max_exception_days']}, "
          f"step_down {state['allow_difficulty_step_down']}, spawn_prep {state['spawn_prep_work']}")
    return 0


def autonomy_cmd(argv: list[str]) -> int:
    """``autonomy [status] | drafts off|ask|auto_draft | tasks-calendar off|ask|act_with_undo | browser off|read_only|ask_interactive | scans on|off | scan-categories <csv> | risk-review on|off | actions | opportunities``."""
    from ruby import autonomy_engine, autonomy_mode, controls
    usage = ("usage: rubyctl.py autonomy [status] | drafts off|ask|auto_draft | "
             "tasks-calendar off|ask|act_with_undo | browser off|read_only|ask_interactive | "
             "scans on|off | scan-categories <csv> | risk-review on|off | actions | opportunities [--json] [--data-dir DIR]")
    as_json = False
    opts: dict[str, str | None] = {"--data-dir": None, "--hermes-home": None}
    rest: list[str] = []
    i = 0
    while i < len(argv):
        t = argv[i]
        key = "--hermes-home" if t == "--home" else t
        if t == "--json":
            as_json = True
        elif key in opts and i + 1 < len(argv):
            opts[key] = argv[i + 1]
            i += 1
        else:
            rest.append(t)
        i += 1
    home = Path(opts["--hermes-home"] or default_hermes_home()).expanduser().absolute()
    if not opts["--data-dir"] and (refusal := _redirected_home(home)):
        print(refusal)
        return 2
    home = home.resolve()
    data = Path(opts["--data-dir"]).expanduser() if opts["--data-dir"] else paths(home)["data"]
    if rest == ["actions"]:
        rows = autonomy_engine.list_actions(data)
        if as_json:
            print(json.dumps({"ok": True, "actions": rows}, sort_keys=True))
        else:
            for r in rows:
                print(f"{r['id']} [{r['state']}] {r['capability']}:{r['operation']} — {r['target_summary'][:60]}")
            if not rows:
                print("no autonomy actions")
        return 0
    if rest == ["opportunities"]:
        rows = autonomy_engine.list_opportunities(data)
        if as_json:
            print(json.dumps({"ok": True, "opportunities": rows}, sort_keys=True))
        else:
            for r in rows:
                print(f"{r['id']} [{r['state']}] {r['category']} — {r['headline'][:80]}")
            if not rows:
                print("no opportunity findings")
        return 0
    if len(rest) == 2 and rest[0] in ("approve", "undo"):
        fn = autonomy_engine.approve_action if rest[0] == "approve" else autonomy_engine.undo_action
        res = fn(data, rest[1])
        if as_json:
            print(json.dumps(res, sort_keys=True))
        else:
            print(f"{res.get('action_id', rest[1])}: {res.get('state') or res.get('code')}")
        return 0 if res.get("ok") else 2
    key_map = {
        "drafts": "drafts", "tasks-calendar": "tasks_calendar", "browser": "browser_legwork",
        "scans": "opportunity_scans", "scan-categories": "scan_categories", "risk-review": "require_risk_review",
    }
    if rest and rest != ["status"]:
        if len(rest) != 2 or rest[0] not in key_map:
            print(usage)
            return 2
        k = key_map[rest[0]]
        raw_val = rest[1]
        val: object = [s.strip() for s in raw_val.split(",") if s.strip()] if k == "scan_categories" else raw_val
        if not autonomy_mode.valid(k, val):
            print(usage)
            return 2
        try:
            autonomy_mode.save(data, k, val)
        except (ValueError, controls.ControlsError) as exc:
            msg = str(exc)
            if as_json:
                print(json.dumps({"ok": False, "code": msg}, sort_keys=True))
            else:
                print(f"REFUSED: {msg}")
            return 2
    state = autonomy_mode.load(data)
    actions = autonomy_engine.list_actions(data, limit=10)
    opps = autonomy_engine.list_opportunities(data, limit=10)
    if as_json:
        print(json.dumps({"ok": True, "autonomy": state, "actions": actions, "opportunities": opps}, sort_keys=True))
        return 0
    print(f"Autonomy: drafts {state['drafts']}, tasks_calendar {state['tasks_calendar']}, "
          f"browser {state['browser_legwork']}, scans {state['opportunity_scans']} "
          f"({','.join(state['scan_categories'])}), risk_review {state['require_risk_review']}")
    return 0


def triage_cmd(argv: list[str]) -> int:
    """``triage [status] | mode off|glide9_triage | threshold <0.05-0.80> | endpoint <host:port> | fail-open on|off``."""
    from ruby import controls, triage_mode
    usage = ("usage: rubyctl.py triage [status] | mode off|glide9_triage | threshold <0.05-0.80> | "
             "endpoint <host:port> | fail-open on|off [--json] [--data-dir DIR]")
    as_json = False
    opts: dict[str, str | None] = {"--data-dir": None, "--hermes-home": None}
    rest: list[str] = []
    i = 0
    while i < len(argv):
        t = argv[i]
        key = "--hermes-home" if t == "--home" else t
        if t == "--json":
            as_json = True
        elif key in opts and i + 1 < len(argv):
            opts[key] = argv[i + 1]
            i += 1
        else:
            rest.append(t)
        i += 1
    home = Path(opts["--hermes-home"] or default_hermes_home()).expanduser().absolute()
    if not opts["--data-dir"] and (refusal := _redirected_home(home)):
        print(refusal)
        return 2
    home = home.resolve()
    data = Path(opts["--data-dir"]).expanduser() if opts["--data-dir"] else paths(home)["data"]
    key_map = {"mode": "mode", "threshold": "threshold", "endpoint": "endpoint", "fail-open": "fail_open"}
    if rest and rest != ["status"]:
        if len(rest) != 2 or rest[0] not in key_map:
            print(usage)
            return 2
        k = key_map[rest[0]]
        raw_val = rest[1]
        val: object
        if k == "threshold":
            try:
                val = float(raw_val)
            except ValueError:
                val = raw_val
        else:
            val = raw_val
        if not triage_mode.valid(k, val):
            print(usage)
            return 2
        try:
            triage_mode.save(data, k, val)
        except (ValueError, controls.ControlsError) as exc:
            msg = str(exc)
            if as_json:
                print(json.dumps({"ok": False, "code": msg}, sort_keys=True))
            else:
                print(f"REFUSED: {msg}")
            return 2
    state = triage_mode.load(data)
    if as_json:
        print(json.dumps({"ok": True, "triage": state}, sort_keys=True))
        return 0
    print(f"Triage: mode {state['mode']}, threshold {state['threshold']:.2f}, "
          f"endpoint {state['endpoint']}, fail_open {state['fail_open']}")
    return 0


def main() -> int:
    _safe_console()
    if sys.argv[1:2] == ["imessage"]:
        return imessage_cmd(sys.argv[2:])
    if sys.argv[1:2] == ["practice"]:
        return practice_main(sys.argv[2:])
    if sys.argv[1:2] == ["goals"]:   # its own option set (goal options would trip the shared parser below)
        return goals_cmd(sys.argv[2:])
    if sys.argv[1:2] == ["notes"]:   # the switch of the "What Ruby should bring up" notes
        return goals_cmd(sys.argv[2:], kind="notes")
    if sys.argv[1:2] == ["checkins"]:
        return checkins_cmd(sys.argv[2:])
    if sys.argv[1:2] == ["research"]:
        return research_cmd(sys.argv[2:])
    if sys.argv[1:2] == ["adaptive-goals"]:
        return adaptive_goals_cmd(sys.argv[2:])
    if sys.argv[1:2] == ["autonomy"]:
        return autonomy_cmd(sys.argv[2:])
    if sys.argv[1:2] == ["triage"]:
        return triage_cmd(sys.argv[2:])
    if sys.argv[1:2] == ["channels"]:
        return channels_main(sys.argv[2:])
    if sys.argv[1:2] == ["notices"]:   # W2 native notices: its own option set, the ruby profile only
        return notices_main(sys.argv[2:])
    if sys.argv[1:2] == ["apple"]:     # issue #39: built-in Apple Calendar / Reminders reader (status, setup)
        return apple_main(sys.argv[2:])
    if sys.argv[1:2] == ["calendar"]:
        import calendarctl
        target = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
        target.add_argument("--hermes-home", "--home", type=Path, default=default_hermes_home())
        opts, rest = target.parse_known_args(sys.argv[2:])
        return calendarctl.main(["--home", str(opts.hermes_home), *rest])
    if sys.argv[1:2] == ["monitor"]:   # opt-in check monitor (monitorctl): its own option set
        import monitorctl
        return monitorctl.main(sys.argv[2:])
    if sys.argv[1:2] == ["relay"]:     # host relay (ruby.host_relay): its own option set, the ruby profile only
        return relay_main(sys.argv[2:])
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["install", "upgrade", "reschedule", "uninstall", "status", "verify", "hold", "unhold", "facts",
                                        "bench", "mode", "digest", "bench-export", "questions", "asks", "intake", "context",
                                        "dream", "level", "hands", "patterns", "deferrals", "rhythm",
                                        "dayplan", "firewall", "missions", "providers", "lookups",
                                        "suggestions", "channels"])
    ap.add_argument("rest", nargs="*", help="facts: list | show <id> | forget <id>; mode: pilot | shadow; "
                                            "questions / asks: list; intake: list | status; "
                                            "dream: status | run --dry-run; level: [set <type> <level>]; "
                                            "hands: install | upgrade | status | verify | uninstall | undo <token> | "
                                            "reminders status|on|off; lookups / suggestions: status | on | off; "
                                            "rhythm: status | set-mode off|shadow|live | unmute <slot>; "
                                            "dayplan: status | titles | show [--date D] | set-mode off|shadow|live | set-calendar ID | "
                                            "pick [REF ... | none]; "
                                            "missions: status | enable | disable | remove | recover")
    ap.add_argument("--date", dest="day", help="dayplan show: local date YYYY-MM-DD (default today)")
    ap.add_argument("--by", help="mode / level / rhythm set: who is switching (default: the OS user)")
    ap.add_argument("--override", action="store_true",
                    help="level set: record an explicit owner level-up although the eligibility stats are not met")
    ap.add_argument("--data-dir", help="facts: Ruby data dir (default <hermes-home>/profiles/ruby/workspace)")
    ap.add_argument("--json", action="store_true", help="facts list / bench: JSON output")
    ap.add_argument("--all", dest="include_all", action="store_true", help="patterns list / export: include retired")
    ap.add_argument("--titles", action="store_true",
                    help="deferrals: show task titles from the latest tick snapshot (local terminal only)")
    ap.add_argument("--set", dest="bench_set", help="bench: labelled JSONL (default <data>/bench/labelled.jsonl)")
    ap.add_argument("--runs", type=int, help="bench: runs per case (default judge.json bench_runs = 5)")
    ap.add_argument("--baseline-only", action="store_true", help="bench: rule baseline only, no router calls")
    ap.add_argument("--hermes-home", default=str(default_hermes_home()),
                    help="Hermes root home (default ~/.hermes; Windows %%LOCALAPPDATA%%\\hermes)")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--apply", action="store_true", help="patterns reaudit: remove the false evidence (default: dry run)")
    ap.add_argument("--force", action="store_true", help="upgrade: back up and replace files edited since install")
    ap.add_argument("--shadow", action="store_true",
                    help="install: start in practice (shadow) mode (the default; kept for explicitness)")
    ap.add_argument("--live", action="store_true",
                    help="install: explicit opt-in to live mode (pilot at the week-1 ramp) with active jobs")
    ap.add_argument("--activate", action="store_true",
                    help="install: create Ruby's jobs active instead of paused (explicit opt-in; mode unchanged)")
    ap.add_argument("--production", action="store_true",
                    help="install: strict production firewall (collectors.json policy + ruby.db binding)")
    if sys.argv[1:2] == ["context"]:
        # Keep context-only flags out of the main parser; do not swallow --dry-run.
        from ruby_context import run_safe
        target = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
        target.add_argument("--data-dir")
        target.add_argument("--hermes-home", default=str(default_hermes_home()))
        opts, rest = target.parse_known_args(sys.argv[2:])
        home = Path(opts.hermes_home).expanduser().absolute()
        if not opts.data_dir and _redirected_home(home):
            ap.error("context requires an unredirected home")
        workspace = Path(opts.data_dir).expanduser() if opts.data_dir else paths(home)["data"]
        result, rc = run_safe(rest, workspace=workspace)
        print(json.dumps(result, sort_keys=True, ensure_ascii=True))
        return rc
    if sys.argv[1:2] == ["providers"]:
        # Own option set (--confirm-cloud, permit options). The host is Ruby's own in-process Hermes binding
        # (``ruby.hermes_host.setup_inventory``) when this checkout has it; without it choices can be inspected,
        # disconnected, revoked and rolled back, but not selected or granted (see providers_cmd).
        target = argparse.ArgumentParser(prog="rubyctl.py providers", allow_abbrev=False)
        target.add_argument("--data-dir")
        target.add_argument("--hermes-home", default=str(default_hermes_home()))
        opts, _ = target.parse_known_args(sys.argv[2:])
        home = Path(opts.hermes_home).expanduser().absolute()
        if not opts.data_dir and _redirected_home(home):
            ap.error("providers requires an unredirected home")
        workspace = Path(opts.data_dir).expanduser() if opts.data_dir else paths(home)["data"]
        return providers_cmd(workspace, sys.argv[2:], host=setup_host(paths(home)["profile"]))
    a = ap.parse_args()
    if a.cmd == "context":
        ap.error("put context before its options")
    if a.cmd == "providers":
        ap.error("put providers before its options")
    if (a.shadow or a.live or a.activate) and a.cmd != "install":
        ap.error("--shadow/--live/--activate apply to install only "
                 "(use `rubyctl.py mode pilot|shadow` and `hermes cron resume` on an existing install)")
    if a.shadow and a.live:
        ap.error("--shadow and --live are exclusive")
    if a.production and a.cmd != "install":
        ap.error("--production applies to install only (use `rubyctl.py firewall provision` on an existing install)")
    home = Path(a.hermes_home).expanduser().absolute()
    # Installer, scheduler and hands commands refuse a redirected --hermes-home (``hands undo`` only when its queue
    # comes from the home, i.e. without --data-dir); ``goals`` checks in goals_cmd. hold / unhold are unchanged.
    # Every other command refuses too when it would change the store it finds through the home (``HOME_POLICY``);
    # its read-only forms and an explicit --data-dir run as before.
    home_bound = ("install", "upgrade", "reschedule", "uninstall", "status", "verify", "hands", "missions")
    if a.cmd in home_bound:
        checked = not (a.cmd == "hands" and a.rest[:1] == ["undo"] and a.data_dir)
    else:
        checked = HOME_POLICY.get(a.cmd) != "exempt" and not a.data_dir and not _reads_only(a.cmd, a.rest)
    if checked and (refusal := _redirected_home(home)):
        print(refusal)
        return 2
    home = home.resolve()
    P = paths(home)
    data = Path(a.data_dir).expanduser() if a.data_dir else P["data"]
    if a.override and a.cmd != "level":
        ap.error("--override applies to `level set` only")
    if a.titles and a.cmd != "deferrals":
        ap.error("--titles applies to deferrals only")
    if a.cmd == "deferrals":
        return deferrals_cmd(data, a.rest, a.json, a.titles)
    if a.cmd == "level":
        return level_cmd(data, a.rest, a.by, a.override, a.json)
    if a.cmd == "patterns":
        return patterns_cmd(data, a.rest, a.json, a.include_all, a.by, apply=a.apply)
    if a.cmd == "hands":
        if a.rest[:1] == ["undo"]:
            return hands_undo_cmd(data, a.rest)
        import handsctl  # the ruby-hands profile skeleton (install | upgrade | status | verify | uninstall)
        if a.rest == ["reminders", "off"] and not a.dry_run:
            off = hands_reminders_cmd(data, False, a.by)    # #37: turning off always works on Ruby's side first
            return max(off, handsctl.hands_cmd(home, a.rest, a.dry_run, a.json, a.force))
        rc = handsctl.hands_cmd(home, a.rest, a.dry_run, a.json, a.force)
        if rc == 0 and a.rest == ["reminders", "on"] and not a.dry_run:
            return hands_reminders_cmd(data, True, a.by)     # #37: Ruby's own switch, after Hands accepted its own
        return rc
    if a.cmd == "missions":
        if a.data_dir:
            ap.error("--data-dir does not apply to missions (the job lives in the profile's own cron store)")
        return missions_cmd(home, a.rest, a.dry_run, a.json)
    if a.cmd == "intake":
        return intake_cmd(data, a.rest, a.json)
    if a.cmd == "dream":
        return dream_cmd(data, a.rest, a.dry_run, a.json)
    if a.cmd == "facts":
        return facts_cmd(data, a.rest, a.json)
    if a.cmd == "questions":
        return questions_cmd(data, a.rest, a.json)
    if a.cmd == "asks":
        return asks_cmd(data, a.rest, a.json)
    if a.cmd == "bench":
        return bench_cmd(data, a.bench_set, a.runs, a.baseline_only, a.json)
    if a.cmd == "mode":
        return mode_cmd(data, a.rest, a.by)
    if a.cmd == "rhythm":
        return rhythm_cmd(data, a.rest, a.by)
    if a.cmd == "dayplan":
        return dayplan_cmd(data, a.rest, a.by, a.day)
    if a.cmd == "lookups":
        return lookups_cmd(data, a.rest, a.by)
    if a.cmd == "suggestions":
        return suggestions_cmd(data, a.rest, a.by)
    if a.cmd == "digest":
        return digest_cmd(data)
    if a.cmd == "firewall":
        return firewall_cmd(data, a.rest, a.dry_run, a.json)
    if a.cmd == "bench-export":
        return bench_export_cmd(data)
    if a.rest:
        ap.error(f"unexpected arguments: {a.rest}")
    if a.cmd == "install":
        return install(home, a.dry_run, a.shadow, a.live, a.activate, production=a.production)
    if a.cmd == "reschedule":
        return reschedule(home, dry=a.dry_run)
    if a.cmd == "upgrade":
        return upgrade(home, a.dry_run, a.force)
    if a.cmd == "uninstall":
        return uninstall(home, a.dry_run)
    if a.cmd in ("status", "verify"):
        if not _scheduler_safe(P):
            return 1
        reason = hermes_incompatibility(P)
        if reason:
            print(f"INCOMPATIBLE {reason}")
            return 1
        if not P["manifest"].exists():
            print("not installed")
            return 0 if a.cmd == "status" else 1
        rc = verify_installed(home)
        if a.cmd == "status":
            import monitorctl
            print(monitorctl.status_line(P, datetime.now(timezone.utc)))
            print(mission_line(P))
            print(mission_actions_line(P))
            print(budgets_report(data))
            print(prompt_report(data))
            print(follow_report(data))
            print(rhythm_report(data))
            print(dayplan_report(data))
            firewall_cmd(data, ["status"], dry=False, as_json=False)
        print(admin_report(P["profile"]))   # a warning only: never changes the exit code
        for line in compat_warning_lines(agent_dir()):   # degraded native delivery: warning only
            print(line)
        return rc
    if a.cmd == "hold":
        if not P["profile"].is_dir():
            print(f"REFUSED: profile {PROFILE!r} does not exist at {P['profile']}")
            return 2
        P["data"].mkdir(parents=True, exist_ok=True)
        from ruby import hold_lock, host_relay, phone
        with hold_lock.writing(P["data"]):
            since = host_relay.hold_since(P["data"], datetime.now().astimezone())
            phone._atomic_write(P["hold"], since.isoformat(timespec="seconds"))
        print(f"HOLD on: {P['hold']}")
        return 0
    if a.cmd == "unhold":
        from ruby import hold_lock, phone
        try:
            if phone.workspace_present(P["data"]):
                with hold_lock.locked(P["data"]):
                    if phone.hold_present(P["data"]) and not phone._remove_hold(P["data"], None):
                        print("REFUSED: HOLD changed")
                        return 2
        except Exception as exc:  # noqa: BLE001 — a fixed code only, never a path or a marker
            print(f"FAILED: HOLD not lifted ({type(exc).__name__}). Check Ruby's workspace folder (including workspace/spaces), then run unhold again.")
            return 1
        print("HOLD off")
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())

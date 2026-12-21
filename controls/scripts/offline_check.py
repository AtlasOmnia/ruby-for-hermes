#!/usr/bin/env python3
"""Offline check of an installed Ruby Controls plugin and the Ruby entries it calls (Windows, macOS, Linux).

    python scripts/offline_check.py --profile-home <HERMES_HOME>/profiles/ruby [--hermes-agent-dir <checkout>]

Read only and offline. It loads the INSTALLED ``plugins/ruby-controls/dashboard/plugin_api.py`` (FastAPI stand-ins,
so the host's web stack is not needed) with ``hermes_constants`` bound to the given profile home, and runs the
backend's own code: the scope check, the child environment, ``GET /state`` and ``GET /v5/state`` (Ruby's real
``describe`` / ``status`` entries, the same interpreter, flags and environment the host would use). Python sockets
are disabled in this process for the duration; the Ruby children get no proxy or network variables.

Checks: the installed file set equals ``scripts/package_files.txt``; contract texts match their pins; the plugin is
listed in ``plugins.enabled``; the scope is ``ruby``; the child interpreter starts with the plugin's minimal
environment and has ``zoneinfo`` data for America/New_York (Windows: the ``tzdata`` package) and ``sqlite3``;
Ruby answers a pinned contract; the Missions trust manifest (``dashboard/mission_trust.json``) is valid; and every
file under the profile home has the same size and mtime afterwards. Missions themselves are reported, not required
(``GET /missions/state`` through the pinned snapshot of Ruby's mission adapter, counts only).
Output: one JSON object; exit 0 only when every required check passed.
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import rc_package as P  # noqa: E402
import rc_plugin_loader as L  # noqa: E402

PROBE = ("import json, sqlite3, sys, zoneinfo\n"
         "zoneinfo.ZoneInfo('America/New_York')\n"
         "print(json.dumps({'isolated': sys.flags.isolated, 'utf8': sys.flags.utf8_mode, "
         "'version': list(sys.version_info[:3]), 'sqlite': sqlite3.sqlite_version}))")
# SQLite's own WAL sidecars of Ruby's store. A reader left by an earlier command (e.g. `rubyctl status`) keeps them;
# the last connection to close (the check's Ruby children) checkpoints and removes them. Not a write by this check
# while the store itself is unchanged; any write lands in ruby.db once every connection has closed, and still fails.
STORE = "workspace/ruby.db"
SQLITE_SIDECARS = (STORE + "-wal", STORE + "-shm")


def _tree(home: Path) -> dict:
    """``rel -> (size, mtime_ns)`` for every file under the profile home (links not followed)."""
    out = {}
    for dirpath, dirnames, filenames in os.walk(home):
        for f in filenames:
            p = Path(dirpath, f)
            try:
                st = os.lstat(p)
            except OSError:
                continue
            out[p.relative_to(home).as_posix()] = (st.st_size, st.st_mtime_ns)
    return out


def _enabled(home: Path) -> bool | None:
    cfg = home / "config.yaml"
    if not P.single_file(cfg):
        return None
    text = cfg.read_text(encoding="utf-8", errors="replace")
    try:
        import yaml
        doc = yaml.safe_load(text) or {}
    except ImportError:
        try:
            from ruamel.yaml import YAML
            doc = YAML(typ="safe").load(text) or {}
        except ImportError:   # no YAML parser: a conservative text scan
            return any(line.strip() in (f"- {P.PLUGIN}", f"- '{P.PLUGIN}'", f'- "{P.PLUGIN}"') for line in text.splitlines())
        except Exception:  # malformed fallback YAML
            return False
    except Exception:  # noqa: BLE001
        return False
    plugins = doc.get("plugins") if isinstance(doc, dict) else None
    got = plugins.get("enabled") if isinstance(plugins, dict) else None
    return P.PLUGIN in got if isinstance(got, list) else False


class _NoNetwork:
    def __enter__(self):
        self._saved = socket.socket, socket.create_connection, socket.getaddrinfo

        def refuse(*a, **kw):
            raise OSError("offline_check: network disabled")
        socket.socket, socket.create_connection, socket.getaddrinfo = refuse, refuse, refuse
        return self

    def __exit__(self, *exc):
        socket.socket, socket.create_connection, socket.getaddrinfo = self._saved
        return False


def _probe(api, home: Path) -> dict:
    env = api._child_env(home)
    if env is None:
        return {"ok": False, "code": "no_child_env"}
    argv = api._child_argv(Path("__probe__"), "x")
    argv = argv[:argv.index("__probe__")] + ["-c", PROBE]
    try:
        p = subprocess.run(argv, capture_output=True, env=env, timeout=api.RUBY_TIMEOUT_S, cwd=str(home),
                           **api._child_options())
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        return {"ok": False, "code": f"spawn:{type(exc).__name__}"}
    if p.returncode != 0:
        last = (p.stderr or "").strip().splitlines()[-1:] or [""]
        code = "no_tzdata" if "ZoneInfoNotFoundError" in last[0] or "tzdata" in last[0] else "child_failed"
        return {"ok": False, "code": code, "error": last[0][:200]}
    doc = json.loads(p.stdout)
    return {"ok": bool(doc.get("isolated")), "env_keys": sorted(env), **doc}


def check(profile_home: str, agent_dir: str | None = None) -> dict:
    os.environ["RUBY_NO_NETWORK"] = "1"
    home = Path(profile_home)
    checks: dict[str, dict] = {}
    req = ("package_files", "contracts", "plugin_enabled", "scope", "interpreter", "ruby", "missions_trust", "read_only")
    if not home.is_absolute() or not P.chain_ok(home):
        return {"ok": False, "code": "profile_home_unsafe", "checks": {}}
    before = _tree(home)
    target = home / "plugins" / P.PLUGIN
    names = P.allowlist()
    got = P.installed_files(target) if P.real_dir(target) else []
    checks["package_files"] = {"ok": got == sorted(names), **({} if got == sorted(names) else {
        "missing": sorted(set(names) - set(got)), "extra": sorted(set(got) - set(names))})}
    try:
        files = {rel: (target / rel).read_bytes() for rel in names if P.single_file(target / rel)}
    except OSError:
        files = {}
    try:
        checks["contracts"] = {"ok": True, "sha256": P.check_contracts(files)} \
            if "dashboard/plugin_api.py" in files else {"ok": False, "code": "no_plugin_api"}
    except P.Refused as exc:
        checks["contracts"] = {"ok": False, "code": exc.code, **exc.detail}
    src_same = [rel for rel in names if rel in files and P.single_file(P.SOURCE / rel)
                and P.sha256((P.SOURCE / rel).read_bytes()) == P.sha256(files[rel])]
    checks["source_match"] = {"ok": len(src_same) == len(names), "same": len(src_same), "of": len(names),
                              "note": "informational: the installed copy vs this source tree"}
    en = _enabled(home)
    checks["plugin_enabled"] = {"ok": en is True, **({} if en else {"code": "no_config" if en is None else
                                                                    "not_enabled"})}
    if not (target / "dashboard" / "plugin_api.py").is_file():
        checks["scope"] = {"ok": False, "code": "plugin_not_installed"}
        return _finish(home, before, checks, req)
    api = L.load_plugin_api(target / "dashboard" / "plugin_api.py")
    saved = sys.modules.get("hermes_constants")
    sys.modules["hermes_constants"] = L.hermes_constants_stub(home, Path(agent_dir) if agent_dir else None)
    try:
        with _NoNetwork():
            scope = api._public(api._scope())
            checks["scope"] = {"ok": scope["state"] == "ruby", **scope}
            checks["interpreter"] = _probe(api, home)
            st = L.run_route(api.state())
            if scope["state"] != "ruby":
                checks["ruby"] = {"ok": False, "code": scope["state"]}
            elif st.get("ruby"):
                checks["ruby"] = {"ok": False, "code": st["ruby"].get("code")}
            else:
                checks["ruby"] = {"ok": bool(st.get("contract")), "contract": st.get("contract")}
            trust = api.MISSION_TRUST
            checks["missions_trust"] = {"ok": bool(trust), **({"files": len(trust)} if trust else
                                                              {"code": "missions_unpinned"})}
            ms = L.run_route(api.missions_state()).get("missions") or {}
            checks["missions"] = {"ok": ms.get("ok") is True, **({"revision": ms.get("revision"),
                                                                   "enabled": ms.get("enabled"),
                                                                   "missions": len(ms.get("missions") or [])}
                                                                  if ms.get("ok") else {"code": ms.get("code")}),
                                  "note": "optional: needs_missions / not set up means Missions stay off"}
            v5 = L.run_route(api.v5_state()).get("v5") or {}
            checks["v5"] = {"ok": bool(v5.get("ok")), "contract": v5.get("contract"),
                            **({"code": v5.get("code")} if not v5.get("ok") else {}),
                            "ideas_engine": ((v5.get("status") or {}).get("ideas") or {}).get("engine"),
                            "note": "optional: needs_v5 means the settings board only"}
    finally:
        if saved is None:
            sys.modules.pop("hermes_constants", None)
        else:
            sys.modules["hermes_constants"] = saved
    return _finish(home, before, checks, req)


def _finish(home: Path, before: dict, checks: dict, req) -> dict:
    after = _tree(home)
    changed = sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k)
                     and not (k in SQLITE_SIDECARS and before.get(STORE) == after.get(STORE)))
    checks["read_only"] = {"ok": not changed, **({"changed": changed[:20]} if changed else {})}
    ok = all(checks.get(k, {}).get("ok") for k in req)
    return {"ok": ok, "platform": sys.platform, "python": sys.version.split()[0], "checks": checks}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Offline check of an installed Ruby Controls plugin.")
    ap.add_argument("--profile-home", required=True)
    ap.add_argument("--hermes-agent-dir", help="the Hermes checkout (for the Ideas engine's cron store API)")
    a = ap.parse_args(argv)
    try:
        doc = check(a.profile_home, a.hermes_agent_dir)
    except P.Refused as exc:
        doc = {"ok": False, "code": exc.code, **exc.detail}
    sys.stdout.write(json.dumps(doc, indent=1, sort_keys=True) + "\n")
    return 0 if doc.get("ok") else 2


if __name__ == "__main__":
    sys.exit(main())

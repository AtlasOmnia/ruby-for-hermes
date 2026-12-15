"""Ruby Controls — authenticated backend for the desktop control board (contracts ``ruby-controls/v1``,
``ruby-controls/v2`` and ``ruby-controls/v3`` (daily Max hours); all pinned by SHA-256, the v2 / v3 texts shipped
byte for byte in ``contract/``).

Mounted by the host under ``/api/plugins/ruby-controls/``. Authentication is the host's documented, mandatory
plugin-route gate ("Plugin API routes sit behind the dashboard's normal auth gate — unauthenticated requests get a
401 before the plugin route runs", extending-the-dashboard.md): the session token, a verified gated-mode session, a
Desktop native grant, or the hosted plugin-host admission. This module imports no private Hermes API, invents no
authentication, trusts no caller-supplied flag and opens no listener.

This module never writes Ruby files. The scoped profile home (``hermes_constants.get_hermes_home()``, which the host
binds per request to the profile the request belongs to) must be the Ruby profile; then the backend runs Ruby's own
installed entry ``<home>/scripts/ruby_controls.py`` (stdlib only) with a minimal environment, JSON on stdin. Ruby's
code validates, enforces the revision CAS and writes atomically; only Ruby's tick acknowledges a revision as loaded.

Intent binding (Desktop ``ctx.rest`` cannot set custom headers, so the intent travels in the JSON body): a write is
two calls. ``POST /preview`` (or ``/control/intent``) returns a single-use nonce bound to the scoped profile home,
the target profile, the base revision and the exact normalized-settings digest (or the control action), valid for
120 s. ``POST /commit`` (or ``/control``) must present that nonce with the same values; a reused, expired,
mismatched or other-profile nonce is refused. The nonce is not a credential and not consent by itself: the host
gate authenticates the caller, the nonce binds the explicit Save / button press to what the user previewed.

Every preview and commit first asks Ruby's ``describe`` and goes on only when it names a pinned contract (v1-v4 for
settings and control, v5 and the pinned Ideas addendum for v5 writes): anything else is ``contract_mismatch`` before
Ruby's write command runs, and a settings / control nonce is also bound to the contract it was minted under.
Nonces live in this process only. A multi-worker (or restarted) dashboard is an unsupported topology for writes: a
nonce minted by another dashboard process is refused as ``unsupported_topology``, never shared or relaxed, and a
forked child starts with an empty nonce store (it never redeems its parent's nonces). Request bodies are counted
while they stream in (at most ``MAX_BODY`` bytes are ever buffered) and must be strict JSON: ``NaN``, ``Infinity``
and numbers that overflow to infinity are ``bad_json``.

No model-facing tool, hook or command is registered by this plugin.

Native Windows: the same code path, with Windows rules where POSIX ones do not apply. Every directory from the drive
root to the profile's ``workspace`` / ``scripts`` must be a real directory (a junction, symlink or other reparse point
is ``unsafe_path``; ``lstat`` alone reports a junction as a plain directory). Ruby's entry runs with a minimal
Windows environment (``SYSTEMROOT`` / ``WINDIR``, ``PATH`` = the system directories, the user's own ``TEMP`` / ``TMP``,
nothing else), ``-X utf8``, no console window, and the console ``python.exe`` beside a ``pythonw.exe`` host.

Ideas routines (addendum ``ruby-controls/v5-ideas``, ``contract/controls-contract-v5-ideas.md``): ``POST
/ideas/preview`` and ``POST /ideas/commit`` use the same nonce scheme, bound to kind ``ideas``, the base revision,
Ruby's digest and the sha256 of the exact op, and reach Ruby's routine engine only through Ruby's v5 entry. The
engine is optional: a Ruby without it keeps the read-only Ideas catalog and every Ideas write fails closed.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

PLUGIN = "ruby-controls"
VERSION = "0.6.0"
TARGET_PROFILE = "ruby"
CONTRACT_SHA256 = "7dba94251eb79c33b64de85c9c7dba54f56924c51529f4368aee613f52fe17e1"
CONTRACT_V2_SHA256 = "6e9b545151059e375b4d131c5a5f4a2471de33e4deb633dc30fd58102920378c"
CONTRACT_V3_SHA256 = "bbe1fee2969a13b42362d3c92c0ab29c073a9d9393df99e2978a895a472ec1fc"
CONTRACT_V4_SHA256 = "d02fdbb511a295a973fa62c73a95c1e17e8fc96b3f1a7ed429f60e077e9b171d"
CONTRACT_V1, CONTRACT_V2, CONTRACT_V3 = "ruby-controls/v1", "ruby-controls/v2", "ruby-controls/v3"
CONTRACT_V4 = "ruby-controls/v4"
CONTRACT_V5 = "ruby-controls/v5"   # 0.5.0: Goals / Ideas / Steering / Activity (separate Ruby entry, separate kind)
CONTRACT_V5_SHA256 = "1711b4f4408324ce1688d3ee2b3b3b3d5595ac306705f484d6f7ce813f23f28b"
# Ideas routines addendum (contract/controls-contract-v5-ideas.md): Ruby's engine behind the same v5 entry.
IDEAS_CONTRACT = "ruby-controls/v5-ideas"
IDEAS_CONTRACT_SHA256 = "2b0a17b817629da4662677cd6aa142775a16d0ae522c30746dffde2686fa50ba"
IDEAS_ENGINE = "v1"
IDEAS_OPS = {   # action -> the exact fields (all required, nothing else); Ruby's bridge and engine check again
    "create": ("recipe", "title", "description", "time", "days"),
    "edit": ("id", "recipe", "title", "description", "time", "days"),
    "pause": ("id",), "resume": ("id",), "remove": ("id",),
}
IDEAS_TEXT_MAX = {"id": 64, "recipe": 48, "title": 200, "description": 2000, "time": 5, "days": 16}
IDEAS_REV_MAX = 128
V5_SCRIPT = "ruby_controls_goals.py"
V5_KINDS = ("goals", "steering")
CONTRACTS = {CONTRACT_V1: CONTRACT_SHA256, CONTRACT_V2: CONTRACT_V2_SHA256, CONTRACT_V3: CONTRACT_V3_SHA256,
             CONTRACT_V4: CONTRACT_V4_SHA256}
INTENT_TTL_S = 120.0
MAX_INTENTS = 64
MAX_BODY = 16384
RUBY_TIMEOUT_S = 20.0
CONTROL_ACTIONS = ("pause_1h", "stop_today", "resume", "pause")   # 0.4.0: "pause" carries hours 1-24 (v4 Ruby)
_WINDOWS = os.name == "nt"
_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
POSIX_CHILD_ENV = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"}


def _pause_hours(action, doc):
    """``(ok, hours)``: ``pause`` needs an int 1-24 (Ruby re-checks it); every other action takes none."""
    h = doc.get("hours")
    if action == "pause":
        return (type(h) is int and 1 <= h <= 24), h
    return h is None, None

STATUS = {"stale_revision": 409, "intent_invalid": 409, "intent_expired": 409, "digest_mismatch": 409,
          "wrong_profile": 403, "not_ruby_profile": 403, "ruby_not_installed": 503, "ruby_unavailable": 503,
          "too_large": 413, "bad_json": 400, "unsafe_path": 409, "needs_v5": 501, "goals_off": 409,
          "steering_secret": 400, "work_content": 400, "work_text": 400, "not_found": 404,
          "needs_ideas": 501, "needs_ideas_engine": 501, "engine_error": 503, "contract_mismatch": 409,
          "ideas_secret": 400, "store_busy": 503, "unsupported_topology": 409}


router = APIRouter()
_intents: dict[str, dict] = {}
_WORKER_TAG_LEN = 8   # hex prefix of every nonce: the dashboard process that minted it


def _new_worker() -> None:
    """A fresh nonce store for this process: at import and in a forked child, so a copy of the parent's nonces is
    never honoured a second time by the child."""
    global _lock, _worker
    _lock = threading.Lock()
    _intents.clear()
    _worker = secrets.token_hex(_WORKER_TAG_LEN // 2)


_new_worker()
if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_new_worker)


def _fail(code: str, **extra) -> JSONResponse:
    status = STATUS.get(code, 400 if code.startswith("invalid") or code == "unknown_field" else 409)
    return JSONResponse({"ok": False, "code": code, **extra}, status_code=status)


# ---------- scope ----------

def _scope() -> dict:
    """Resolve on the request's own context (the host binds the profile home per request)."""
    from hermes_constants import get_hermes_home
    home = Path(get_hermes_home())
    name = home.name
    out = {"profile": name, "target": TARGET_PROFILE, "home": home}
    if name != TARGET_PROFILE or home.parent.name != "profiles":
        out["state"] = "not_ruby_profile"
        return out
    out["state"] = "unsafe_path"
    if not home.is_absolute() or ".." in home.parts:
        return out
    try:
        # Check ancestors first: lstat of a leaf alone follows links in its parents.
        for path in (*reversed(home.parents), home, home / "workspace", home / "scripts"):
            if not _real_dir(path.lstat()):
                return out
        if not _single_file(home / "scripts/ruby_controls.py"):
            return out
        if not _ideas_paths_ok(home):
            return out
        if not _store_paths_ok(home):
            return out
    except FileNotFoundError:
        out["state"] = "ruby_not_installed"
        return out
    except OSError:
        return out
    out["state"] = "ruby"
    return out


def _linkish(st) -> bool:
    """A symlink or, on Windows, any reparse point (junction, mount point, symlink, cloud placeholder)."""
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & _REPARSE_POINT)


def _real_dir(st) -> bool:
    return stat.S_ISDIR(st.st_mode) and not _linkish(st)


def _single_file(path: Path) -> bool:
    st = path.lstat()
    return stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and not _linkish(st)


def _ideas_paths_ok(home: Path) -> bool:
    # Optional on a fresh or older profile. No mkdir, repair or scheduler import during scope checks.
    for rel in ("cron", "cron/output", "workspace/ideas", "scripts/ruby"):
        try:
            if not _real_dir((home / rel).lstat()):
                return False
        except FileNotFoundError:
            continue
    for rel in ("cron/jobs.json", "cron/.jobs.lock", "workspace/ideas/routines.json", "workspace/ideas/results.json",
                "workspace/ideas/.lock", "scripts/ruby/ideas.py", "scripts/ruby_ideas_run.py"):
        try:
            if not _single_file(home / rel):
                return False
        except FileNotFoundError:
            continue
    return True


STORE_FILES = ("ruby.db", "ruby.db-wal", "ruby.db-shm", "ruby.db-journal")


def _store_paths_ok(home: Path) -> bool:
    """Ruby's store and its SQLite sidecars: each absent or a plain single-link file, so no Ruby entry is started for
    a profile whose ``workspace/ruby.db*`` is a link to (or a hard link of) another profile's store. Ruby's v5 bridge
    repeats this and reads only a private snapshot; lstat only, nothing opened or repaired here."""
    for name in STORE_FILES:
        try:
            if not _single_file(home / "workspace" / name):
                return False
        except FileNotFoundError:
            continue
    return True


def _public(scope: dict) -> dict:
    return {k: scope[k] for k in ("state", "profile", "target")}


def _hermes_agent_dir() -> dict:
    """``{"HERMES_AGENT_DIR": <live Hermes checkout>}`` for Ruby's v5 entry, whose Ideas engine imports Hermes' cron
    store API from the checkout that runs this dashboard (and Ruby's jobs). Located from the documented public module
    ``hermes_constants`` (its file only; nothing private is imported). Empty when the layout is not recognised: the
    engine then uses its own default and fails safe (no scheduler, no capabilities)."""
    try:
        import hermes_constants
        repo = Path(hermes_constants.__file__).resolve().parent
        if (repo / "cron" / "jobs.py").is_file():
            return {"HERMES_AGENT_DIR": str(repo)}
    except Exception:  # noqa: BLE001
        pass
    return {}


def _env_dir(value) -> str | None:
    """An absolute, existing, real directory usable in a Windows environment block (no ``;``, quote, NUL or line
    break), else ``None``."""
    if not isinstance(value, str) or not value or any(c in value for c in ';"\0\r\n') or not os.path.isabs(value):
        return None
    try:
        return value if _real_dir(os.lstat(value)) else None
    except OSError:
        return None


def _windows_root() -> str | None:
    for key in ("SYSTEMROOT", "WINDIR"):
        got = _env_dir(os.environ.get(key))
        if got:
            return got
    try:   # a host started with an emptied environment: ask Windows itself
        import ctypes
        buf = ctypes.create_unicode_buffer(260)
        n = ctypes.windll.kernel32.GetSystemWindowsDirectoryW(buf, 260)
        return _env_dir(buf.value) if 0 < n < 260 else None
    except Exception:  # noqa: BLE001
        return None


def _windows_temp(home: Path) -> str | None:
    """The host user's own temp dir (``tempfile.gettempdir``), never the profile home or a dir inside it."""
    got = _env_dir(tempfile.gettempdir())
    if got is None:
        return None
    t, h = os.path.normcase(os.path.abspath(got)), os.path.normcase(os.path.abspath(str(home)))
    return None if t == h or t.startswith(h.rstrip("\\/") + os.sep) else got


def _child_env(home: Path) -> dict | None:
    """The whole environment of Ruby's entry; ``None`` when the Windows minimum cannot be met (fail closed)."""
    if not _WINDOWS:
        return {"HERMES_HOME": str(home), **POSIX_CHILD_ENV}
    root, tmp = _windows_root(), _windows_temp(home)
    if root is None or tmp is None:
        return None
    # SYSTEMROOT: the interpreter cannot start without it. TEMP / TMP: Ruby's private snapshot dir stays out of the
    # profile (tempfile's last resort is the working directory, which is the profile home).
    return {"HERMES_HOME": str(home), "SYSTEMROOT": root, "WINDIR": root,
            "PATH": os.path.join(root, "System32") + ";" + root, "TEMP": tmp, "TMP": tmp}


def _child_python() -> str:
    """``sys.executable``; on Windows the console ``python.exe`` beside a ``pythonw.exe`` host (same install)."""
    exe = sys.executable or ""
    if _WINDOWS and os.path.basename(exe).lower() == "pythonw.exe":
        console = os.path.join(os.path.dirname(exe), "python.exe")
        if os.path.isfile(console):
            return console
    return exe


def _child_argv(script: Path, cmd: str) -> list[str]:
    if _WINDOWS:   # UTF-8 stdio whatever the console code page (-I ignores PYTHONUTF8)
        return [_child_python(), "-I", "-B", "-X", "utf8", str(script), cmd]
    return [_child_python(), "-I", "-B", str(script), cmd]


def _child_options() -> dict:
    if _WINDOWS:
        return {"encoding": "utf-8", "errors": "strict", "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}
    return {"text": True}


def _ruby(home: Path, cmd: str, payload: dict | None = None, script_name: str = "ruby_controls.py") -> dict:
    """Run Ruby's own entry for this profile; fixed codes only on failure."""
    script = home / "scripts" / script_name
    env = _child_env(home)
    if env is None:
        return {"ok": False, "code": "ruby_unavailable"}
    if os.environ.get("RUBY_NOW"):  # synthetic-clock harnesses only; Ruby refuses naive values
        env["RUBY_NOW"] = os.environ["RUBY_NOW"]
    if script_name == V5_SCRIPT:   # v5 may load the Ideas engine (Hermes cron store API); v1-v4 stay stdlib-only
        env.update(_hermes_agent_dir())
    try:
        p = subprocess.run(_child_argv(script, cmd), input=json.dumps(payload or {}), capture_output=True,
                           env=env, timeout=RUBY_TIMEOUT_S, cwd=str(home), **_child_options())
    except (OSError, ValueError, subprocess.SubprocessError):
        return {"ok": False, "code": "ruby_unavailable"}
    if p.returncode != 0:
        return {"ok": False, "code": "ruby_unavailable"}
    try:
        out = json.loads(p.stdout)
    except json.JSONDecodeError:
        return {"ok": False, "code": "ruby_unavailable"}
    return out if isinstance(out, dict) else {"ok": False, "code": "ruby_unavailable"}


def _finite_float(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):   # 1e999 and the like
        raise ValueError("non-finite number")
    return value


def _no_constant(name: str):
    raise ValueError("non-finite number")   # NaN, Infinity, -Infinity


def _bounded_json_depth(doc, limit=64):
    """Explicit nesting limit across interpreters and host recursion settings."""
    pending = [(doc, 1)]
    while pending:
        value, depth = pending.pop()
        if not isinstance(value, (list, dict)):
            continue
        if depth > limit:
            return False
        children = value.values() if isinstance(value, dict) else value
        pending.extend((child, depth + 1) for child in children)
    return True


async def _body(request: Request):
    """At most ``MAX_BODY`` bytes, counted as the body streams in (a larger declared length is refused unread)."""
    declared = (getattr(request, "headers", {}).get("content-length") or "").strip()
    if declared.isascii() and declared.isdigit() and (len(declared) > len(str(MAX_BODY)) or int(declared) > MAX_BODY):
        return None, "too_large"
    raw = bytearray()
    if hasattr(request, "stream"):
        async for chunk in request.stream():
            raw += chunk
            if len(raw) > MAX_BODY:
                return None, "too_large"
    else:   # scripts/rc_plugin_loader.py, the offline route harness, offers ``body()`` only
        raw += await request.body()
    if len(raw) > MAX_BODY:
        return None, "too_large"
    try:
        doc = json.loads(bytes(raw) or b"{}", parse_constant=_no_constant, parse_float=_finite_float)
    except (ValueError, RecursionError):   # JSONDecodeError, UnicodeDecodeError, the non-finite refusals, oversized integers
        return None, "bad_json"
    if not isinstance(doc, dict) or not _bounded_json_depth(doc):
        return None, "bad_json"
    return doc, None


def _target_ok(scope: dict, doc: dict) -> str | None:
    if scope["state"] != "ruby":
        return "not_ruby_profile" if scope["state"] == "not_ruby_profile" else scope["state"]
    if doc.get("target_profile") != TARGET_PROFILE:
        return "wrong_profile"
    return None


# ---------- intents ----------

def _mint(binding: dict) -> str:
    now = time.monotonic()
    nonce = _worker + secrets.token_urlsafe(24)
    with _lock:
        for k in [k for k, v in _intents.items() if v["expires"] <= now]:
            _intents.pop(k, None)
        while len(_intents) >= MAX_INTENTS:
            _intents.pop(next(iter(_intents)))
        _intents[nonce] = {**binding, "expires": now + INTENT_TTL_S}
    return nonce


def _redeem(nonce, binding: dict) -> str | None:
    """Single use: the nonce is consumed whether or not it matches."""
    if not isinstance(nonce, str) or not (16 <= len(nonce) <= 64):
        return "intent_invalid"
    with _lock:
        got = _intents.pop(nonce, None)
    if got is None:
        tag = nonce[:_WORKER_TAG_LEN]
        if len(nonce) == len(_worker) + 32 and tag != _worker and all(c in "0123456789abcdef" for c in tag):
            return "unsupported_topology"   # minted by another dashboard process (multi-worker or restarted)
        return "intent_invalid"
    if got["expires"] <= time.monotonic():
        return "intent_expired"
    if any(got.get(k) != v for k, v in binding.items()):
        return "intent_invalid"
    return None


# ---------- contracts ----------

def _describe(home: Path) -> dict:
    """Ask for v4, then v3, then v2. A v1-only Ruby ignores the payload and answers the v1 description (pinned v1
    hash); a Ruby that names the contract unknown is asked for the next older one, finally without a payload."""
    for contract in (CONTRACT_V4, CONTRACT_V3, CONTRACT_V2):
        d = _ruby(home, "describe", {"contract": contract})
        if d.get("code") != "unknown_contract":
            return d
    return _ruby(home, "describe")


def _pinned(desc: dict) -> str | None:
    contract = desc.get("schema") if desc.get("schema") in CONTRACTS else None
    return contract if contract and desc.get("contract_sha256") == CONTRACTS[contract] else None


def _contract(home: Path) -> tuple[str | None, str | None]:
    """``(contract, None)`` when Ruby names a pinned v1-v4 contract right now, else ``(None, code)``: asked before
    every settings / control preview and commit, so a drifted Ruby never reaches its write command."""
    desc = _describe(home)
    if not desc.get("ok"):
        return None, desc.get("code", "ruby_unavailable")
    contract = _pinned(desc)
    return (contract, None) if contract else (None, "contract_mismatch")


# ---------- routes ----------

@router.get("/state")
async def state():
    scope = _scope()
    out = {"ok": True, "plugin": PLUGIN, "version": VERSION, "contract_sha256": CONTRACT_SHA256,
           "scope": _public(scope)}
    if scope["state"] != "ruby":
        return out
    home = scope["home"]
    # v4: status {"contract": v4} also carries Ruby's own upgrade of a v1-v3 file (v4_upgrade / v4_upgrade_refused),
    # which the page saves instead of re-deriving it. Older Rubies are never sent the payload.
    def _both() -> tuple[dict, dict]:
        d = _describe(home)
        payload = {"contract": CONTRACT_V4} if d.get("ok") and d.get("schema") == CONTRACT_V4 else None
        return d, _ruby(home, "status", payload)
    desc, st = await run_in_threadpool(_both)
    if not desc.get("ok") or not st.get("ok"):
        out["ruby"] = {"ok": False, "code": (st if not st.get("ok") else desc).get("code", "ruby_unavailable")}
        return out
    contract = _pinned(desc)
    if contract is None:
        out["ruby"] = {"ok": False, "code": "contract_mismatch"}
        return out
    out["contract"], out["contract_sha256"] = contract, CONTRACTS[contract]
    out["describe"], out["status"] = desc, st
    return out


@router.post("/preview")
async def preview(request: Request):
    doc, err = await _body(request)
    if err:
        return _fail(err)
    scope = _scope()
    bad = _target_ok(scope, doc)
    if bad:
        return _fail(bad)
    base = doc.get("base_revision")
    if type(base) is not int or base < 0:
        return _fail("invalid:base_revision")
    home = scope["home"]
    contract, drift = await run_in_threadpool(_contract, home)
    if drift:
        return _fail(drift)
    res = await run_in_threadpool(_ruby, home, "preview", {"settings": doc.get("settings")})
    if not res.get("ok"):
        return _fail(res.get("code", "ruby_unavailable"))
    nonce = _mint({"kind": "settings", "home": str(home), "target": TARGET_PROFILE, "base_revision": base,
                   "digest": res["digest"], "contract": contract})
    return {"ok": True, "intent": nonce, "expires_in_s": INTENT_TTL_S, "digest": res["digest"],
            "normalized": res["normalized"], "effects": res["effects"], "base_revision": base,
            "target_profile": TARGET_PROFILE}


@router.post("/commit")
async def commit(request: Request):
    doc, err = await _body(request)
    if err:
        return _fail(err)
    scope = _scope()
    bad = _target_ok(scope, doc)
    if bad:
        return _fail(bad)
    home, base, dg = scope["home"], doc.get("base_revision"), doc.get("digest")
    contract, drift = await run_in_threadpool(_contract, home)
    why = _redeem(doc.get("intent"), {"kind": "settings", "home": str(home), "target": TARGET_PROFILE,
                                      "base_revision": base, "digest": dg, "contract": contract})
    if drift or why:   # the nonce is consumed either way
        return _fail(drift or why)
    res = await run_in_threadpool(_ruby, home, "save", {"settings": doc.get("settings"), "base_revision": base,
                                                        "digest": dg})
    if not res.get("ok"):
        extra = {"current_revision": res["current_revision"]} if "current_revision" in res else {}
        return _fail(res.get("code", "ruby_unavailable"), **extra)
    return {"ok": True, "revision": res["revision"], "digest": res["digest"], "loaded": False,
            "note": "Saved. Ruby loads it at its next check; this page shows Loaded only after Ruby confirms it."}


@router.post("/control/intent")
async def control_intent(request: Request):
    doc, err = await _body(request)
    if err:
        return _fail(err)
    scope = _scope()
    bad = _target_ok(scope, doc)
    if bad:
        return _fail(bad)
    action = doc.get("action")
    if action not in CONTROL_ACTIONS:
        return _fail("invalid:action")
    ok, hours = _pause_hours(action, doc)
    if not ok:
        return _fail("invalid:hours")
    contract, drift = await run_in_threadpool(_contract, scope["home"])
    if drift:
        return _fail(drift)
    nonce = _mint({"kind": "control", "home": str(scope["home"]), "target": TARGET_PROFILE, "action": action,
                   "hours": hours, "contract": contract})
    return {"ok": True, "intent": nonce, "expires_in_s": INTENT_TTL_S, "action": action}


@router.post("/control")
async def control(request: Request):
    doc, err = await _body(request)
    if err:
        return _fail(err)
    scope = _scope()
    bad = _target_ok(scope, doc)
    if bad:
        return _fail(bad)
    action = doc.get("action")
    if action not in CONTROL_ACTIONS:
        return _fail("invalid:action")
    ok, hours = _pause_hours(action, doc)
    if not ok:
        return _fail("invalid:hours")
    contract, drift = await run_in_threadpool(_contract, scope["home"])
    why = _redeem(doc.get("intent"), {"kind": "control", "home": str(scope["home"]), "target": TARGET_PROFILE,
                                      "action": action, "hours": hours, "contract": contract})
    if drift or why:   # the nonce is consumed either way
        return _fail(drift or why)
    res = await run_in_threadpool(_ruby, scope["home"], "control",
                                  {"action": action, **({"hours": hours} if action == "pause" else {})})
    if not res.get("ok"):
        return _fail(res.get("code", "ruby_unavailable"))
    return {k: v for k, v in res.items()}


# ---------- v5: Goals / Ideas / Steering / Activity (0.5.0) ----------
# A separate Ruby entry (``scripts/ruby_controls_goals.py``) serves a separate document kind; the routes above and
# the v1-v4 settings document are unchanged. Reads need the same scope; every write is preview -> nonce -> commit
# with ``kind`` in the binding, so a goals nonce can never commit steering (or settings, or a control action).

def _v5_script_ok(home: Path) -> str | None:
    script = home / "scripts" / V5_SCRIPT
    try:
        return None if _single_file(script) else "unsafe_path"
    except FileNotFoundError:
        return "needs_v5"
    except OSError:
        return "unsafe_path"


def _v5(home: Path, cmd: str, payload: dict | None = None) -> dict:
    return _ruby(home, cmd, payload, V5_SCRIPT)


def _v5_drift(home: Path, ideas: bool = False) -> dict | None:
    """``None`` when Ruby's v5 entry names the pinned v5 contract (and, for Ideas, no addendum but the pinned one);
    else the refusal: Ruby's own failure or ``contract_mismatch``. Asked before every v5 preview and commit."""
    desc = _v5(home, "describe")
    if not desc.get("ok"):
        return desc
    if desc.get("schema") != CONTRACT_V5 or desc.get("contract_sha256") != CONTRACT_V5_SHA256:
        return {"ok": False, "code": "contract_mismatch"}
    named = desc.get("ideas_contract")
    if ideas and named is not None and not (isinstance(named, dict) and named.get("schema") == IDEAS_CONTRACT
                                            and named.get("sha256") == IDEAS_CONTRACT_SHA256):
        return {"ok": False, "code": "contract_mismatch"}
    return None


def _v5_fail(res: dict) -> JSONResponse:
    extra = {k: res[k] for k in ("current_revision", "current_sha", "field") if k in res}
    return _fail(res.get("code", "ruby_unavailable"), **extra)


@router.get("/v5/state")
async def v5_state():
    scope = _scope()
    out = {"ok": True, "plugin": PLUGIN, "version": VERSION, "scope": _public(scope)}
    if scope["state"] != "ruby":
        return out
    home = scope["home"]
    bad = _v5_script_ok(home)
    if bad:
        out["v5"] = {"ok": False, "code": bad}
        return out

    def _both():
        return _v5(home, "describe"), _v5(home, "status")
    desc, st = await run_in_threadpool(_both)
    if not desc.get("ok") or not st.get("ok"):
        out["v5"] = {"ok": False, "code": (desc if not desc.get("ok") else st).get("code", "ruby_unavailable")}
        return out
    if desc.get("schema") != CONTRACT_V5 or desc.get("contract_sha256") != CONTRACT_V5_SHA256:
        out["v5"] = {"ok": False, "code": "contract_mismatch"}
        return out
    out["v5"] = {"ok": True, "contract": CONTRACT_V5, "contract_sha256": CONTRACT_V5_SHA256, "describe": desc,
                 "status": _ideas_fenced(desc, st)}
    return out


def _ideas_fenced(desc: dict, st: dict) -> dict:
    """Only a Ruby naming the pinned Ideas addendum may offer routines; otherwise the read-only catalog of v5."""
    ideas = st.get("ideas")
    if not isinstance(ideas, dict) or ideas.get("engine") != IDEAS_ENGINE:
        return st
    named = desc.get("ideas_contract")
    if isinstance(named, dict) and named.get("schema") == IDEAS_CONTRACT \
            and named.get("sha256") == IDEAS_CONTRACT_SHA256:
        return st
    keep = {k: v for k, v in ideas.items() if k not in ("revision", "routines", "capabilities")}
    keep["catalog"] = [{**{k: v for k, v in c.items() if k != "capability"}, "availability": "chat_only"}
                       for c in ideas.get("catalog") or [] if isinstance(c, dict)]
    keep.update(engine="unavailable", engine_code="contract_mismatch")
    return {**st, "ideas": keep}


async def _v5_scoped(request: Request):
    doc, err = await _body(request)
    if err:
        return None, None, _fail(err)
    scope = _scope()
    bad = _target_ok(scope, doc)
    if bad:
        return None, None, _fail(bad)
    bad = _v5_script_ok(scope["home"])
    if bad:
        return None, None, _fail(bad)
    return doc, scope, None


@router.post("/goals/show")
async def goals_show(request: Request):
    doc, scope, fail = await _v5_scoped(request)
    if fail:
        return fail
    res = await run_in_threadpool(_v5, scope["home"], "goals_show", {"goal": doc.get("goal")})
    return res if res.get("ok") else _v5_fail(res)


def _v5_binding(kind: str, scope: dict, doc: dict, res: dict | None = None) -> dict:
    base = (res or doc).get("revision" if kind == "goals" else "base_sha") if res else \
        doc.get("base_revision" if kind == "goals" else "base_sha")
    return {"kind": kind, "home": str(scope["home"]), "target": TARGET_PROFILE, "base": base,
            "digest": res["digest"] if res else doc.get("digest")}


def _v5_payload(kind: str, doc: dict) -> dict:
    return {"op": doc.get("op")} if kind == "goals" else {"text": doc.get("text")}


async def _v5_preview(kind: str, request: Request):
    doc, scope, fail = await _v5_scoped(request)
    if fail:
        return fail
    drift = await run_in_threadpool(_v5_drift, scope["home"])
    if drift:
        return _v5_fail(drift)
    res = await run_in_threadpool(_v5, scope["home"], f"{kind}_preview", _v5_payload(kind, doc))
    if not res.get("ok"):
        return _v5_fail(res)
    nonce = _mint(_v5_binding(kind, scope, doc, res))
    base_key = "base_revision" if kind == "goals" else "base_sha"
    return {"ok": True, "kind": kind, "intent": nonce, "expires_in_s": INTENT_TTL_S, "digest": res["digest"],
            "normalized": res["normalized"], "effects": res["effects"],
            base_key: res["revision" if kind == "goals" else "base_sha"], "target_profile": TARGET_PROFILE}


async def _v5_commit(kind: str, request: Request):
    doc, scope, fail = await _v5_scoped(request)
    if fail:
        return fail
    drift = await run_in_threadpool(_v5_drift, scope["home"])
    why = _redeem(doc.get("intent"), _v5_binding(kind, scope, doc))
    if drift:   # the nonce is consumed either way
        return _v5_fail(drift)
    if why:
        return _fail(why)
    payload = _v5_payload(kind, doc)
    if kind == "goals":
        payload.update(digest=doc.get("digest"), base_revision=doc.get("base_revision"))
    else:
        payload.update(digest=doc.get("digest"), base_sha=doc.get("base_sha"))
    res = await run_in_threadpool(_v5, scope["home"], f"{kind}_save", payload)
    return res if res.get("ok") else _v5_fail(res)


@router.post("/goals/preview")
async def goals_preview(request: Request):
    return await _v5_preview("goals", request)


@router.post("/goals/commit")
async def goals_commit(request: Request):
    return await _v5_commit("goals", request)


@router.post("/steering/preview")
async def steering_preview(request: Request):
    return await _v5_preview("steering", request)


@router.post("/steering/commit")
async def steering_commit(request: Request):
    return await _v5_commit("steering", request)


# ---------- v5 Ideas routines (addendum ruby-controls/v5-ideas) ----------
# Preview -> single-use nonce bound to kind "ideas", the profile home, the target, the base revision, Ruby's digest
# and the sha256 of the exact op; commit must present all of them. Ruby's bridge passes the op to Ruby's engine,
# which owns the schedule, its revision and its digest. Browsing never writes: GET /v5/state only reads.

def _ideas_op_sha(op: dict) -> str:
    return hashlib.sha256(json.dumps(op, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
                          .encode("utf-8")).hexdigest()


def _ideas_check(doc: dict) -> str | None:
    """Shape only, before any nonce is minted or consumed (Ruby's bridge and engine validate values again)."""
    base = doc.get("base_revision")
    if not isinstance(base, str) or not (1 <= len(base) <= IDEAS_REV_MAX) or not base.isprintable():
        return "invalid:base_revision"
    op = doc.get("op")
    if not isinstance(op, dict) or not isinstance(op.get("action"), str) or op["action"] not in IDEAS_OPS:
        return "invalid:op"
    want = IDEAS_OPS[op["action"]]
    if set(op) != {"action", *want}:
        return "invalid:field"
    for f in want:
        v = op[f]
        if not isinstance(v, str) or len(v) > IDEAS_TEXT_MAX[f] or (f != "description" and not v.strip()):
            return "invalid:field"
    return None


def _ideas_fail(res: dict) -> JSONResponse:
    if res.get("code") == "unknown_command":   # a v5 bridge from before the Ideas addendum
        return _fail("needs_ideas")
    extra = {k: res[k] for k in ("field",) if isinstance(res.get(k), str)}
    return _fail(res.get("code", "ruby_unavailable"), **extra)


@router.post("/ideas/preview")
async def ideas_preview(request: Request):
    doc, scope, fail = await _v5_scoped(request)
    if fail:
        return fail
    bad = _ideas_check(doc)
    if bad:
        return _fail(bad)
    op, base = doc["op"], doc["base_revision"]
    drift = await run_in_threadpool(_v5_drift, scope["home"], True)
    if drift:
        return _ideas_fail(drift)
    res = await run_in_threadpool(_v5, scope["home"], "ideas_preview", {"op": op, "base_revision": base})
    if not res.get("ok"):
        return _ideas_fail(res)
    if res.get("ideas_contract_sha256") != IDEAS_CONTRACT_SHA256:
        return _fail("contract_mismatch")
    dg, fx = res.get("digest"), res.get("effects")
    if not isinstance(dg, str) or not dg or not isinstance(fx, list) or not fx \
            or not all(isinstance(e, str) and e for e in fx):
        return _fail("engine_error")   # never an approval without a digest and the plain effects to show
    nonce = _mint({"kind": "ideas", "home": str(scope["home"]), "target": TARGET_PROFILE, "base": base,
                   "digest": dg, "op": _ideas_op_sha(op)})
    return {"ok": True, "intent": nonce, "digest": dg, "expires_in_s": INTENT_TTL_S, "effects": fx}


@router.post("/ideas/commit")
async def ideas_commit(request: Request):
    doc, scope, fail = await _v5_scoped(request)
    if fail:
        return fail
    bad = _ideas_check(doc)
    if bad:
        return _fail(bad)
    op, base, dg = doc["op"], doc["base_revision"], doc.get("digest")
    if not isinstance(dg, str) or not dg:
        return _fail("invalid:digest")
    drift = await run_in_threadpool(_v5_drift, scope["home"], True)
    why = _redeem(doc.get("intent"), {"kind": "ideas", "home": str(scope["home"]), "target": TARGET_PROFILE,
                                      "base": base, "digest": dg, "op": _ideas_op_sha(op)})
    if drift:   # the nonce is consumed either way
        return _ideas_fail(drift)
    if why:
        return _fail(why)
    res = await run_in_threadpool(_v5, scope["home"], "ideas_save", {"op": op, "base_revision": base, "digest": dg})
    if not res.get("ok"):
        return _ideas_fail(res)
    return {"ok": True}


# ---------- Missions (Beta 5): Ruby's mission command adapter ----------
# Ruby's runtime owns ``<core>/scripts/ruby_mission_control.py``: ``python ruby_mission_control.py --data-dir ABS``
# reads ONE JSON object ``{"op", "payload"}`` on stdin and writes ONE JSON object on stdout (exit 0 = success,
# non-zero = denial). Controls uses only the dashboard ops below. It never reads or shows mission text, titles or
# paths, and it never approves anything: approval of prepared work is Ruby's local CLI with an interactive human
# check, outside this page.
#
# Which checkout: only the core checkout Ruby was installed from (``repo`` in Ruby's install manifest
# ``workspace/manifest.json``, written by ``rubyctl.py install``), never a path from a request. It must be a
# physical directory chain outside the profile, owned by this user and not writable by group or others (on Windows:
# owned by this user, no NULL DACL and no write right for anyone but this user, SYSTEM and Administrators).
#
# What runs: never the checkout itself. ``dashboard/mission_trust.json`` (generated by ``scripts/pin_missions.py``)
# pins the sha256 of the adapter AND of every module of the checkout it can import. Each listed file is read once
# (no links, single link, owned, bounded), hashed, and the verified bytes are written to a fresh private snapshot
# directory in the host's temp dir; the adapter runs from there (``-I -B``: no PYTHONPATH, user site, script dir or
# bytecode writes) and the snapshot is removed afterwards. A file edited after the pin, an unlisted module, a
# planted ``__pycache__`` or package directory, or a writable checkout therefore cannot change what runs: a mismatch
# is ``contract_mismatch``, an absent or invalid manifest ``missions_unpinned``.
#
# STOP and HOLD: turning Missions on (off -> on) is Ruby's fresh consent: a STOP sent before it no longer pauses
# Missions. Nothing else here can give that consent:
# * ``held``: a HOLD in force or an unreadable STOP refuses enabling (``missions_held``). Ruby's own ``gate`` decides
#   when it reports one of ``MISSION_HELD_GATES``; the markers are read with Ruby's own rule as well (a well-formed
#   user HOLD whose ``expires_at`` has passed no longer holds; anything unreadable holds), so an expired Pause never
#   reads as paused and a HOLD Ruby's gate cannot see (Missions off) still refuses.
# * While a STOP pauses Missions that are on (Ruby's ``gate`` is ``stopped``, or a STOP is on record and the adapter
#   reports no gate), a save with Missions on is refused (``missions_stopped``): a mode change never resumes them. The
#   user turns Missions off, saves, then turns them on and saves; that second review names the STOP on record.
# * The STOP and HOLD markers reviewed (fingerprints, never content) are bound into the intent: a STOP or HOLD that
#   appears or changes after the review voids the confirmation. Turning Missions off, cancel and undo stay available.
# Restrictive ops also withdraw mission approvals Ruby handed to Hands. When Ruby reports that withdrawal as not yet
# confirmed (``revocations_pending: true``, optional in the summary and in an op's reply) the page says so and never
# claims anything outside this computer was cancelled.
#
# Writes use the same scheme as every other write here: an intent bound to kind ``missions``, the profile home, the
# target, the op, the base revision and the sha256 of the exact payload; it is single use, lasts 120 s and is
# per-process.

MISSION_ENTRY = "scripts/ruby_mission_control.py"
MISSION_TRUST_FILE = Path(__file__).resolve().with_name("mission_trust.json")
MISSION_TRUST_SCHEMA = "ruby-controls/mission-trust/1"
MISSION_TRUST_MAX_FILES = 400
MISSION_FILE_MAX = 1024 * 1024
MISSION_TOTAL_MAX = 16 * 1024 * 1024
MISSION_TIMEOUT_S = 20.0
MISSION_OUT_MAX = 262144
MANIFEST_MAX = 8 * 1024 * 1024
STOP_MAX = 64 * 1024
MISSION_CAPS = ("local_brief", "local_drafts", "deadline_check", "public_research")
MISSION_MODES = ("off", "ask", "auto")
MISSION_LABELS = ("useful", "not_useful", "too_late", "incorrect")
MISSION_STATES = ("proposed", "ready", "running", "verifying", "complete", "waiting_approval", "blocked",
                  "retry_at", "needs_review", "cancelled", "expired", "failed", "superseded", "undone")
MISSION_KINDS = ("conference", "meeting", "deadline", "comparison")
PROPOSAL_KINDS = ("raise_priority", "lower_priority")
# Ruby's own gate codes that mean "paused by the user / unreadable control state": enabling is refused while one holds
MISSION_HELD_GATES = ("held", "stop_invalid", "control_unavailable")
MISSION_OPS = {   # op -> exact payload fields (all required, nothing else)
    "configure": ("revision", "enabled", "capabilities"),
    "cancel": ("revision", "id"), "undo": ("revision", "id"),
    "feedback": ("revision", "id", "label"), "decide": ("revision", "id", "accept"),
    "reset": ("revision",),
}
MISSION_LIST_MAX = 200
PROPOSAL_LIST_MAX = 50
_MISSION_ID_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._:-")
_CODE_CHARS = frozenset("abcdefghijklmnopqrstuvwxyz0123456789_:")
_REL_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.-")
_HEX = frozenset("0123456789abcdef")
CAP_LABEL = {"local_brief": "Local brief", "local_drafts": "Local drafts", "deadline_check": "Deadline check",
             "public_research": "Public research"}
MODE_LABEL = {"off": "Off", "ask": "Ask each time", "auto": "Automatic"}
LABEL_TEXT = {"useful": "Useful", "not_useful": "Not useful", "too_late": "Too late", "incorrect": "Incorrect"}
PROPOSAL_TEXT = {"raise_priority": "prepare missions like this one earlier",
                 "lower_priority": "prepare missions like this one later"}
STATUS.update({"needs_missions": 501, "missions_unpinned": 501, "mission_unavailable": 503,
               "mission_bad_reply": 503, "mission_denied": 409, "no_change": 409, "not_set_up": 409,
               "missions_held": 409, "missions_stopped": 409, "crlf_checkout": 409,
               "checkout_group_writable": 409})
USER_HOLD_BY = ("phone", "ui")   # Ruby's user HOLDs (``ruby.phone.USER_HOLD_BY``): only these can expire


def _mission_rel_ok(rel) -> bool:
    if not isinstance(rel, str) or not rel.endswith(".py") or len(rel) > 200:
        return False
    parts = rel.split("/")
    if rel == MISSION_ENTRY:
        return True
    return (parts[0] == "ruby" and 2 <= len(parts) <= 6
            and all(p and p[0] != "." and p not in ("..", "__pycache__") and all(c in _REL_CHARS for c in p)
                    for p in parts))


def _trust_files(doc) -> dict | None:
    """The validated ``{relative path: sha256}`` of a trust manifest document, else ``None`` (unpinned)."""
    if not isinstance(doc, dict) or doc.get("schema") != MISSION_TRUST_SCHEMA or doc.get("entry") != MISSION_ENTRY:
        return None
    files = doc.get("files")
    if not isinstance(files, dict) or not 1 <= len(files) <= MISSION_TRUST_MAX_FILES or MISSION_ENTRY not in files:
        return None
    if type(doc.get("count")) is not int or doc["count"] != len(files):
        return None
    for rel, h in files.items():
        if not _mission_rel_ok(rel) or not isinstance(h, str) or len(h) != 64 or not set(h) <= _HEX:
            return None
    listing = "".join(f"{files[r]}  {r}\n" for r in sorted(files)).encode("utf-8")
    if doc.get("digest") != hashlib.sha256(listing).hexdigest():
        return None
    return dict(files)


def _load_trust() -> dict | None:
    try:
        st = MISSION_TRUST_FILE.lstat()
        if not stat.S_ISREG(st.st_mode) or st.st_size > MANIFEST_MAX:
            return None
        doc = json.loads(MISSION_TRUST_FILE.read_bytes(), parse_constant=_no_constant, parse_float=_finite_float)
    except (OSError, ValueError, RecursionError):
        return None
    return _trust_files(doc)


MISSION_TRUST = _load_trust()   # None = unpinned: Missions are refused (``missions_unpinned``)


def _mission_id_ok(v) -> bool:
    return (isinstance(v, str) and 1 <= len(v) <= 128 and v[0].isascii() and v[0].isalnum()
            and all(c in _MISSION_ID_CHARS for c in v))


def _mission_rev_ok(v) -> bool:
    return type(v) is int and 0 <= v <= 2 ** 53


# ---------- Windows owner / DACL check (pure parser and policy; only the two system calls are Windows-only) ----------

WIN_SYSTEM, WIN_ADMINISTRATORS, WIN_OWNER_RIGHTS, WIN_CREATOR_OWNER = "S-1-5-18", "S-1-5-32-544", "S-1-3-4", "S-1-3-0"
WIN_TRUSTED = frozenset({WIN_SYSTEM, WIN_ADMINISTRATORS, WIN_OWNER_RIGHTS, WIN_CREATOR_OWNER})
_WIN_DENY_TYPES = frozenset({0x1, 0x6, 0xA, 0xC})   # ACCESS_DENIED, _OBJECT, _CALLBACK, _CALLBACK_OBJECT
_WIN_INHERIT_ONLY = 0x8
# FILE_WRITE_DATA, FILE_APPEND_DATA, FILE_WRITE_EA, FILE_DELETE_CHILD, FILE_WRITE_ATTRIBUTES, DELETE, WRITE_DAC,
# WRITE_OWNER, MAXIMUM_ALLOWED, GENERIC_ALL, GENERIC_WRITE
WIN_WRITE_RIGHTS = (0x2 | 0x4 | 0x10 | 0x40 | 0x100 | 0x10000 | 0x40000 | 0x80000 | 0x02000000 | 0x10000000
                    | 0x40000000)


def _win_sid_at(blob: bytes, offset: int, end: int) -> tuple[str, int]:
    if offset < 0 or offset + 8 > end:
        raise ValueError("sid bounds")
    revision, count = blob[offset], blob[offset + 1]
    size = 8 + 4 * count
    if revision != 1 or count > 15 or offset + size > end:
        raise ValueError("sid shape")
    authority = int.from_bytes(blob[offset + 2:offset + 8], "big")
    subs = [int.from_bytes(blob[offset + 8 + 4 * i:offset + 12 + 4 * i], "little") for i in range(count)]
    return "S-1-" + str(authority) + "".join(f"-{s}" for s in subs), size


def win_parse_descriptor(blob: bytes) -> tuple[str | None, list | None]:
    """Self-relative security descriptor -> ``(owner SID or None, [(ace_type, flags, mask, sid)] or None)``; a
    ``None`` DACL is a NULL / absent DACL. Malformed input raises ``ValueError``."""
    blob = bytes(blob)
    if len(blob) < 20:
        raise ValueError("descriptor size")
    revision, control = blob[0], int.from_bytes(blob[2:4], "little")
    o_owner, o_dacl = int.from_bytes(blob[4:8], "little"), int.from_bytes(blob[16:20], "little")
    if revision != 1 or not control & 0x8000:   # SE_SELF_RELATIVE
        raise ValueError("descriptor revision")
    owner = _win_sid_at(blob, o_owner, len(blob))[0] if o_owner else None
    if not control & 0x0004 or not o_dacl:      # SE_DACL_PRESENT
        return owner, None
    if o_dacl + 8 > len(blob):
        raise ValueError("acl bounds")
    acl_rev, acl_size, count = blob[o_dacl], int.from_bytes(blob[o_dacl + 2:o_dacl + 4], "little"), \
        int.from_bytes(blob[o_dacl + 4:o_dacl + 6], "little")
    end = o_dacl + acl_size
    if acl_rev not in (2, 4) or acl_size < 8 or end > len(blob):
        raise ValueError("acl shape")
    pos, entries = o_dacl + 8, []
    for _ in range(count):
        if pos + 4 > end:
            raise ValueError("ace bounds")
        ace_type, flags, size = blob[pos], blob[pos + 1], int.from_bytes(blob[pos + 2:pos + 4], "little")
        if size < 4 or pos + size > end:
            raise ValueError("ace size")
        mask = sid = None
        if ace_type in (0x0, 0x1):   # ACCESS_ALLOWED / ACCESS_DENIED
            if size < 16:
                raise ValueError("ace size")
            mask = int.from_bytes(blob[pos + 4:pos + 8], "little")
            sid, sid_size = _win_sid_at(blob, pos + 8, pos + size)
            if 8 + sid_size > size:
                raise ValueError("ace sid")
        entries.append((ace_type, flags, mask, sid))
        pos += size
    return owner, entries


def win_evaluate(owner: str | None, entries: list | None, owners) -> bool:
    """True only when ``owner`` is one of this process's owner SIDs and nobody but that user, SYSTEM and
    Administrators holds a write right (deny entries and inherit-only entries do not apply to the object itself;
    an entry type this check does not interpret fails closed)."""
    owners = frozenset(owners)
    if owner is None or owner not in owners or entries is None:
        return False
    trusted = WIN_TRUSTED | owners
    for ace_type, flags, mask, sid in entries:
        if ace_type in _WIN_DENY_TYPES or flags & _WIN_INHERIT_ONLY:
            continue
        if ace_type != 0x0 or mask is None or sid is None:
            return False
        if sid not in trusted and mask & WIN_WRITE_RIGHTS:
            return False
    return True


_WIN_OWNERS: frozenset | None = None


def _win_owner_sids() -> frozenset:
    """This process's token user and default owner SIDs (cached; the token does not change)."""
    global _WIN_OWNERS
    if _WIN_OWNERS is None:
        import ctypes
        from ctypes import wintypes
        adv = ctypes.WinDLL("advapi32", use_last_error=True)
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        adv.OpenProcessToken.argtypes = (wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE))
        adv.GetTokenInformation.argtypes = (wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD,
                                            ctypes.POINTER(wintypes.DWORD))
        adv.GetLengthSid.argtypes, adv.GetLengthSid.restype = (wintypes.LPVOID,), wintypes.DWORD
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        k32.CloseHandle.argtypes = (wintypes.HANDLE,)
        token = wintypes.HANDLE()
        if not adv.OpenProcessToken(k32.GetCurrentProcess(), 0x8, ctypes.byref(token)):   # TOKEN_QUERY
            raise OSError("token")
        try:
            sids = set()
            for klass in (1, 4):   # TokenUser, TokenOwner: the SID pointer comes first
                need = wintypes.DWORD(0)
                adv.GetTokenInformation(token, klass, None, 0, ctypes.byref(need))
                buf = ctypes.create_string_buffer(max(need.value, 1))
                if not adv.GetTokenInformation(token, klass, buf, need, ctypes.byref(need)):
                    raise OSError("token")
                psid = ctypes.cast(buf, ctypes.POINTER(ctypes.c_void_p))[0]
                raw = ctypes.string_at(psid, adv.GetLengthSid(psid))
                sids.add(_win_sid_at(raw, 0, len(raw))[0])
        finally:
            k32.CloseHandle(token)
        _WIN_OWNERS = frozenset(sids)
    return _WIN_OWNERS


def _win_descriptor(path: Path) -> bytes:
    """Owner + DACL of ``path`` itself (a reparse point is opened, never followed)."""
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    adv = ctypes.WinDLL("advapi32", use_last_error=True)
    k32.CreateFileW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
                                wintypes.DWORD, wintypes.HANDLE)
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.CloseHandle.argtypes = (wintypes.HANDLE,)
    adv.GetKernelObjectSecurity.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
                                            ctypes.POINTER(wintypes.DWORD))
    # READ_CONTROL | FILE_READ_ATTRIBUTES, share all, OPEN_EXISTING, OPEN_REPARSE_POINT | BACKUP_SEMANTICS
    h = k32.CreateFileW(str(path), 0x00020000 | 0x80, 0x7, None, 3, 0x00200000 | 0x02000000, None)
    if h is None or h == wintypes.HANDLE(-1).value:
        raise OSError("open")
    try:
        need = wintypes.DWORD(0)
        adv.GetKernelObjectSecurity(h, 0x1 | 0x4, None, 0, ctypes.byref(need))   # OWNER | DACL
        if not need.value:
            raise OSError("descriptor")
        buf = ctypes.create_string_buffer(need.value)
        if not adv.GetKernelObjectSecurity(h, 0x1 | 0x4, buf, need, ctypes.byref(need)):
            raise OSError("descriptor")
        return buf.raw[:need.value]
    finally:
        k32.CloseHandle(h)


def _owned_private(path: Path, st) -> bool:
    """Owned by this user and writable by nobody else. POSIX: uid and mode bits. Windows: the owner SID and the
    DACL of the object itself (``win_evaluate``); anything unreadable is refused."""
    if _WINDOWS:
        try:
            return win_evaluate(*win_parse_descriptor(_win_descriptor(path)), _win_owner_sids())
        except (OSError, ValueError, AttributeError):
            return False
    return st.st_uid == os.getuid() and not (st.st_mode & (stat.S_IWGRP | stat.S_IWOTH))


def _unsafe_code(st, file: bool) -> str:
    """Why a checkout path failed ``_owned_private``, without naming it: ``checkout_group_writable`` when it is
    otherwise sound (a real dir / single-link regular file owned by this user) and only group or other write bits are
    set (a umask 002 clone); ``unsafe_path`` for everything else, and always on Windows (owner / DACL)."""
    if _WINDOWS or st is None or st.st_uid != os.getuid() or _linkish(st):
        return "unsafe_path"
    sound = (stat.S_ISREG(st.st_mode) and st.st_nlink == 1) if file else _real_dir(st)
    return "checkout_group_writable" if sound and st.st_mode & (stat.S_IWGRP | stat.S_IWOTH) else "unsafe_path"


def _read_pinned(path: Path, limit: int) -> bytes:
    """One read of a single-link regular file, owned and not writable by others, at most ``limit`` bytes, and the
    same file as the one checked (no link followed). ``PermissionError`` = unsafe; ``FileNotFoundError`` passes."""
    st = path.lstat()
    if not (stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and not _linkish(st) and _owned_private(path, st)) \
            or st.st_size > limit:
        raise PermissionError("unsafe")
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0))
    try:
        fst = os.fstat(fd)
        if (fst.st_dev, fst.st_ino) != (st.st_dev, st.st_ino) or not stat.S_ISREG(fst.st_mode):
            raise PermissionError("swapped")
        chunks, n = [], 0
        while True:
            b = os.read(fd, 65536)
            if not b:
                break
            n += len(b)
            if n > limit:
                raise PermissionError("grew")
            chunks.append(b)
    finally:
        os.close(fd)
    return b"".join(chunks)


def _mission_files(home: Path) -> tuple[dict | None, str | None]:
    """``({relative path: verified bytes}, None)`` for the pinned adapter and its modules in the trusted checkout,
    else ``(None, code)``. Reads only; nothing is created, repaired or executed here."""
    manifest = home / "workspace" / "manifest.json"
    try:
        raw = _read_pinned(manifest, MANIFEST_MAX)
    except FileNotFoundError:
        return None, "needs_missions"
    except OSError:
        return None, "unsafe_path"
    try:
        doc = json.loads(raw, parse_constant=_no_constant, parse_float=_finite_float)
    except (ValueError, RecursionError):
        return None, "needs_missions"
    repo = doc.get("repo") if isinstance(doc, dict) else None
    if not isinstance(repo, str) or not repo or "\0" in repo or not os.path.isabs(repo):
        return None, "needs_missions"
    if doc.get("profile") != TARGET_PROFILE:
        return None, "needs_missions"
    root = Path(repo)
    if ".." in root.parts or home == root or home in root.parents or root in home.parents:
        return None, "unsafe_path"
    trust = MISSION_TRUST
    est = None
    try:
        for path in (*reversed(root.parents), root):
            if not _real_dir(path.lstat()):
                return None, "unsafe_path"
        checked = set()
        for path in (root, root / "scripts", root / "ruby", root / "ruby" / "missions"):
            st = path.lstat()
            if not _real_dir(st) or not _owned_private(path, st):
                return None, _unsafe_code(st, False)
            checked.add(path)
        est = (root / MISSION_ENTRY).lstat()
        entry = _read_pinned(root / MISSION_ENTRY, MISSION_FILE_MAX)
    except FileNotFoundError:
        return None, "needs_missions"
    except OSError:
        return None, _unsafe_code(est, True)
    if not trust:
        return None, "missions_unpinned"
    out, total = {}, 0
    for rel in sorted(trust):
        path = root.joinpath(*rel.split("/"))
        fst = None
        try:
            for d in reversed(path.parents):
                if d in checked or root not in d.parents:
                    continue
                st = d.lstat()
                if not _real_dir(st) or not _owned_private(d, st):
                    return None, _unsafe_code(st, False)
                checked.add(d)
            if rel != MISSION_ENTRY:
                fst = path.lstat()
            body = entry if rel == MISSION_ENTRY else _read_pinned(path, MISSION_FILE_MAX)
        except FileNotFoundError:
            return None, "contract_mismatch"   # the checkout is not the pinned version
        except OSError:
            return None, _unsafe_code(fst, True)
        total += len(body)
        if total > MISSION_TOTAL_MAX:
            return None, "contract_mismatch"
        if hashlib.sha256(body).hexdigest() != trust[rel]:
            # Diagnosis only (the file is refused either way): the pinned bytes with LF turned into CRLF, as a Git
            # for Windows ``autocrlf`` clone writes them, are ``crlf_checkout``, not an outdated Ruby.
            lf = body.replace(b"\r\n", b"\n")
            return None, "crlf_checkout" if lf != body and hashlib.sha256(lf).hexdigest() == trust[rel] \
                else "contract_mismatch"
        out[rel] = body
    return out, None


def _host_temp(home: Path) -> str | None:
    """The host user's own temp dir, never the profile home or a dir inside it."""
    if _WINDOWS:
        return _windows_temp(home)
    try:
        got = tempfile.gettempdir()
    except OSError:
        return None
    t, h = os.path.realpath(got), os.path.realpath(str(home))
    return None if t == h or t.startswith(h.rstrip("/") + "/") else got


def _mission_snapshot(home: Path, files: dict) -> Path | None:
    """A fresh private directory holding exactly the verified bytes (exclusive creates, no links), or ``None``."""
    base = _host_temp(home)
    if base is None:
        return None
    snap = None
    try:
        snap = Path(tempfile.mkdtemp(prefix="rc-missions-", dir=base))
        st = snap.lstat()
        if not _real_dir(st) or not _owned_private(snap, st) or (not _WINDOWS and st.st_mode & 0o077):
            raise PermissionError("snapshot")
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
        for rel, body in files.items():
            dst = snap.joinpath(*rel.split("/"))
            for d in reversed(dst.parents):
                if snap in d.parents and not d.exists():
                    os.mkdir(d, 0o700)
            fd = os.open(dst, flags, 0o600)
            try:
                view = memoryview(body)
                while view:
                    view = view[os.write(fd, view):]
            finally:
                os.close(fd)
        return snap
    except (OSError, ValueError):
        if snap is not None:
            shutil.rmtree(snap, ignore_errors=True)
        return None


def _aware_ts(value) -> datetime | None:
    """Ruby's ``authority.parse_ts``: an ISO time with a zone (``Z`` allowed), at most 40 characters, else None."""
    if not isinstance(value, str) or len(value) > 40:
        return None
    try:
        got = datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)
    except ValueError:
        return None
    return got if got.tzinfo is not None and got.utcoffset() is not None else None


def _marker(path: Path) -> tuple[str | None, object]:
    """``(fingerprint, parsed JSON or None)`` of one control marker; ``(None, None)`` when absent. One bounded read,
    no link followed; an unsafe or unreadable marker is ``("unreadable", None)``. Its content is never shown."""
    try:
        body = _read_pinned(path, STOP_MAX)
    except FileNotFoundError:
        return (None, None) if not os.path.lexists(path) else ("unreadable", None)
    except OSError:
        return "unreadable", None
    try:
        doc = json.loads(body, parse_constant=_no_constant, parse_float=_finite_float)
    except (ValueError, RecursionError, UnicodeDecodeError):
        doc = None
    return hashlib.sha256(body).hexdigest(), doc


def _markers(home: Path, now: datetime | None = None) -> dict:
    """Ruby's STOP and HOLD markers, read with Ruby's own rule (``controls._held`` / ``authority.hold_state``):
    ``stop`` = a STOP marker is on record; ``hold`` = a HOLD marker or an unreadable STOP is on record; ``held`` = it
    holds: a HOLD that is not a well-formed user HOLD past its ``expires_at``, or a STOP that is present but not a
    well-formed ``{v: 1, stop_id, at}`` (fail closed). ``fp`` = the fingerprints bound into an enabling intent."""
    now = now or datetime.now(timezone.utc)
    ws = home / "workspace"
    hold_fp, hold = _marker(ws / "HOLD")
    stop_fp, stop = _marker(ws / "STOP")
    held = bad_stop = False
    if hold_fp is not None:
        expires = _aware_ts(hold.get("expires_at")) if isinstance(hold, dict) and hold.get("v") == 1 \
            and hold.get("by") in USER_HOLD_BY else None
        held = expires is None or now < expires
    if stop_fp is not None:
        sid = stop.get("stop_id") if isinstance(stop, dict) and stop.get("v") == 1 else None
        bad_stop = not (isinstance(sid, str) and len(sid) == 17 and sid[0] == "s"
                        and all(c in _HEX for c in sid[1:]) and _aware_ts(stop.get("at")) is not None)
    # ``hold``: a hold is on record (a HOLD marker, or a STOP Ruby cannot read, which holds as ``stop_invalid``)
    return {"hold": hold_fp is not None or bad_stop, "stop": stop_fp is not None, "held": held or bad_stop,
            "fp": (stop_fp, hold_fp)}


def _code_ok(v) -> bool:
    return isinstance(v, str) and 1 <= len(v) <= 64 and v[0].isalpha() and all(c in _CODE_CHARS for c in v)


def _mission_call(home: Path, op: str, payload: dict) -> dict:
    """Run the pinned adapter once, from a private snapshot of the verified bytes. Fixed codes only on failure;
    Ruby's own denial code passes only if it is a plain code (``[a-z][a-z0-9_:]*``), never text."""
    files, bad = _mission_files(home)
    if bad:
        return {"ok": False, "code": bad}
    env = _child_env(home)   # never a test clock: the adapter takes Ruby's real time
    if env is None:
        return {"ok": False, "code": "mission_unavailable"}
    snap = _mission_snapshot(home, files)
    if snap is None:
        return {"ok": False, "code": "mission_unavailable"}
    argv = [_child_python(), "-I", "-B", *(["-X", "utf8"] if _WINDOWS else []),
            str(snap.joinpath(*MISSION_ENTRY.split("/"))), "--data-dir", str(home / "workspace")]
    try:
        p = subprocess.run(argv, input=json.dumps({"op": op, "payload": payload}), capture_output=True, env=env,
                           timeout=MISSION_TIMEOUT_S, cwd=str(home), **_child_options())
    except (OSError, ValueError, subprocess.SubprocessError):
        return {"ok": False, "code": "mission_unavailable"}
    finally:
        shutil.rmtree(snap, ignore_errors=True)
    if len(p.stdout or "") > MISSION_OUT_MAX:
        return {"ok": False, "code": "mission_bad_reply"}
    try:
        out = json.loads(p.stdout, parse_constant=_no_constant, parse_float=_finite_float)
    except (ValueError, RecursionError, TypeError):
        out = None
    if p.returncode != 0:
        code = out.get("code") if isinstance(out, dict) and out.get("ok") is False else None
        return {"ok": False, "code": code if _code_ok(code) else "mission_denied"}
    if not isinstance(out, dict):
        return {"ok": False, "code": "mission_bad_reply"}
    return out


def _mission_summary(res: dict) -> dict:
    """Rebuild the summary from the allowlisted fields only; anything outside the frozen shape is refused."""
    bad = {"ok": False, "code": "mission_bad_reply"}
    if res.get("ok") is not True:
        code = res.get("code")
        return {"ok": False, "code": code if _code_ok(code) else "mission_denied"}
    rev, enabled, caps = res.get("revision"), res.get("enabled"), res.get("capabilities")
    if not _mission_rev_ok(rev) or type(enabled) is not bool or not isinstance(caps, dict):
        return bad
    if set(caps) != set(MISSION_CAPS) or not all(isinstance(caps[k], str) and caps[k] in MISSION_MODES
                                                 for k in MISSION_CAPS):
        return bad
    missions, proposals = res.get("missions"), res.get("proposals")
    if not isinstance(missions, list) or not isinstance(proposals, list) \
            or len(missions) > MISSION_LIST_MAX or len(proposals) > PROPOSAL_LIST_MAX:
        return bad
    out_m, out_p, seen = [], [], set()
    for m in missions:
        if not isinstance(m, dict) or not _mission_id_ok(m.get("id")) or m["id"] in seen \
                or not isinstance(m.get("state"), str) or not isinstance(m.get("kind"), str):
            return bad
        seen.add(m["id"])
        out_m.append({"id": m["id"], "state": m["state"] if m["state"] in MISSION_STATES else "unknown",
                      "kind": m["kind"] if m["kind"] in MISSION_KINDS else "unknown"})
    for q in proposals:
        if not isinstance(q, dict) or not _mission_id_ok(q.get("id")) or q["id"] in seen \
                or not isinstance(q.get("kind"), str):
            return bad
        seen.add(q["id"])
        out_p.append({"id": q["id"], "kind": q["kind"] if q["kind"] in PROPOSAL_KINDS else "unknown"})
    out = {"ok": True, "revision": rev, "enabled": enabled, "capabilities": {k: caps[k] for k in MISSION_CAPS},
           "missions": out_m, "proposals": out_p}
    if "gate" in res:   # optional: Ruby's own content-free gate code (None = open), when the adapter reports it
        gate = res["gate"]
        if gate is not None and not _code_ok(gate):
            return bad
        out["gate"] = gate
    if "revocations_pending" in res:   # optional, sent only while a withdrawal of Hands approvals is unconfirmed
        if type(res["revocations_pending"]) is not bool:
            return bad
        if res["revocations_pending"]:
            out["revocations_pending"] = True
    return out


def _with_markers(summary: dict, home: Path) -> dict:
    """The summary plus ``hold`` / ``stop`` (a hold / a STOP is on record) and ``held`` (enabling is refused: Ruby's
    gate reports a hold, or the markers hold by Ruby's own rule; an expired Pause does not). Never their content."""
    if summary.get("ok") is not True:
        return summary
    mk = _markers(home)
    return {**summary, "hold": mk["hold"], "stop": mk["stop"],
            "held": mk["held"] or summary.get("gate") in MISSION_HELD_GATES}


def _stop_applies(summary: dict) -> bool:
    """Ruby says its STOP pauses Missions, or (an adapter without a gate report) a STOP is on record."""
    return summary.get("gate") == "stopped" or ("gate" not in summary and bool(summary.get("stop")))


def _mission_check(doc: dict) -> tuple[str | None, dict | None, str | None]:
    """``(op, payload, None)`` for an exact dashboard op, else ``(None, None, code)``. Shape only (Ruby re-checks)."""
    op, payload = doc.get("op"), doc.get("payload")
    if not isinstance(op, str) or op not in MISSION_OPS:
        return None, None, "invalid:op"
    if not isinstance(payload, dict) or set(payload) != set(MISSION_OPS[op]):
        return None, None, "invalid:payload"
    if not _mission_rev_ok(payload["revision"]):
        return None, None, "invalid:revision"
    if "id" in payload and not _mission_id_ok(payload["id"]):
        return None, None, "invalid:id"
    if op == "feedback" and payload["label"] not in MISSION_LABELS:
        return None, None, "invalid:label"
    if op == "decide" and type(payload["accept"]) is not bool:
        return None, None, "invalid:accept"
    if op == "configure":
        caps = payload["capabilities"]
        if type(payload["enabled"]) is not bool:
            return None, None, "invalid:enabled"
        if not isinstance(caps, dict) or set(caps) != set(MISSION_CAPS) \
                or not all(isinstance(caps[k], str) and caps[k] in MISSION_MODES for k in MISSION_CAPS):
            return None, None, "invalid:capabilities"
    return op, payload, None


def _mission_sha(op: str, payload: dict) -> str:
    return hashlib.sha256(json.dumps({"op": op, "payload": payload}, sort_keys=True, separators=(",", ":"))
                          .encode("utf-8")).hexdigest()


def _mission_binding(scope: dict, op: str, payload: dict) -> dict:
    out = {"kind": "missions", "home": str(scope["home"]), "target": TARGET_PROFILE, "op": op,
           "base": payload["revision"], "op_sha": _mission_sha(op, payload)}
    if op == "configure" and payload["enabled"]:   # the STOP / HOLD record the review was shown against
        out["markers"] = _markers(scope["home"])["fp"]
    return out


HANDS_WITHDRAW = ("Ruby first withdraws the mission approvals it has handed to Hands, so an approved mission action "
                  "may need approving again in Ruby's local tool. If Ruby cannot confirm the withdrawal, this page "
                  "says so; it never reports anything outside this computer as cancelled.")


def _mission_effects(summary: dict, op: str, payload: dict) -> tuple[list[str] | None, str | None]:
    """Plain effects of the op against Ruby's current summary; refuses what cannot apply right now."""
    if payload["revision"] != summary["revision"]:
        return None, "stale_revision"
    if summary["revision"] == 0:
        return None, "not_set_up"   # nothing is set up: only Ruby's local setup can do that, never this page
    if op == "configure":
        fx = []
        on = payload["enabled"]
        if on and (summary.get("held") or summary.get("gate") in MISSION_HELD_GATES):
            return None, "missions_held"   # enabling is consent; it is never given while Ruby is held
        if on and summary["enabled"] and _stop_applies(summary):
            return None, "missions_stopped"   # only off -> on resumes after a STOP; a mode save never does
        if on != summary["enabled"]:
            fx.append("Turn Missions on." if on else "Turn Missions off: Ruby starts no new mission work.")
        for k in MISSION_CAPS:
            a, b = summary["capabilities"][k], payload["capabilities"][k]
            if a != b:
                fx.append(f"{CAP_LABEL[k]}: {MODE_LABEL[a]} \u2192 {MODE_LABEL[b]}.")
        if not fx:
            return None, "no_change"
        if on and not summary["enabled"] and summary.get("stop"):
            fx.append("A STOP is on record. Turning Missions on is your fresh consent from now: that STOP no longer "
                      "pauses Missions.")
        if payload["capabilities"]["public_research"] == "auto":
            fx.append("Automatic public research stays off until you set up its sources and accept the disclosure "
                      "in Ruby's own local setup. This page cannot do that.")
        fx.append(HANDS_WITHDRAW)
        fx.append("Ruby checks this change again. It cannot widen sources, lanes, limits, expiry or disclosures.")
        return fx, None
    if op == "reset":
        return ["Reset what Ruby learned from your mission feedback: counts and accepted suggestions. "
                "Settings and permissions stay as they are."], None
    if op == "decide":
        q = next((x for x in summary["proposals"] if x["id"] == payload["id"]), None)
        if q is None:
            return None, "not_found"
        what = PROPOSAL_TEXT.get(q["kind"], "an unrecognised suggestion")
        return [f"{'Accept' if payload['accept'] else 'Reject'} suggestion {q['id']}: {what}. "
                "Ruby's permissions do not change."], None
    m = next((x for x in summary["missions"] if x["id"] == payload["id"]), None)
    if m is None:
        return None, "not_found"
    name = f"mission {m['id']} ({m['kind']})"
    if op == "cancel":
        return [f"Cancel {name}. Ruby stops all further work on it and unlists its prepared files. "
                "Nothing is deleted.", HANDS_WITHDRAW,
                "A change Ruby already made in Todoist for this mission stays as it is; after a cancel Ruby cannot "
                "offer to undo it."], None
    if op == "undo":
        return [f"Undo {name}: Ruby unlists its prepared packet if it is still exactly as prepared. "
                "Files are never deleted. An edited packet is refused.", HANDS_WITHDRAW], None
    return [f"Record \u201c{LABEL_TEXT[payload['label']]}\u201d for {name}. One answer counts per prepared "
            "version; a newer answer replaces the older one."], None


def _mission_scoped(doc: dict) -> tuple[dict | None, JSONResponse | None]:
    scope = _scope()
    bad = _target_ok(scope, doc)
    if bad:
        return None, _fail(bad)
    return scope, None


@router.get("/missions/state")
async def missions_state():
    scope = _scope()
    out = {"ok": True, "plugin": PLUGIN, "version": VERSION, "scope": _public(scope)}
    if scope["state"] != "ruby":
        return out
    res = await run_in_threadpool(_mission_call, scope["home"], "summary", {})
    out["missions"] = _with_markers(_mission_summary(res), scope["home"])
    return out


@router.post("/missions/intent")
async def missions_intent(request: Request):
    doc, err = await _body(request)
    if err:
        return _fail(err)
    scope, fail = _mission_scoped(doc)
    if fail:
        return fail
    op, payload, bad = _mission_check(doc)
    if bad:
        return _fail(bad)
    summary = _with_markers(_mission_summary(await run_in_threadpool(_mission_call, scope["home"], "summary", {})),
                            scope["home"])
    if not summary["ok"]:
        return _fail(summary["code"])
    fx, why = _mission_effects(summary, op, payload)
    if why:
        return _fail(why, **({"current_revision": summary["revision"]} if why == "stale_revision" else {}))
    nonce = _mint(_mission_binding(scope, op, payload))
    return {"ok": True, "intent": nonce, "expires_in_s": INTENT_TTL_S, "op": op, "payload": payload,
            "effects": fx, "target_profile": TARGET_PROFILE}


@router.post("/missions/commit")
async def missions_commit(request: Request):
    doc, err = await _body(request)
    if err:
        return _fail(err)
    scope, fail = _mission_scoped(doc)
    if fail:
        return fail
    op, payload, bad = _mission_check(doc)
    if bad:   # nothing to bind against: the nonce is still consumed so it cannot be retried
        _redeem(doc.get("intent"), {"kind": "missions"})
        return _fail(bad)
    binding = _mission_binding(scope, op, payload)
    if "markers" in binding and _markers(scope["home"])["held"]:   # a HOLD now holds: refused, the nonce consumed
        _redeem(doc.get("intent"), {"kind": "missions"})
        return _fail("missions_held")
    why = _redeem(doc.get("intent"), binding)   # a STOP / HOLD changed after the review: intent_invalid
    if why:
        return _fail(why)
    res = await run_in_threadpool(_mission_call, scope["home"], op, payload)
    if res.get("ok") is not True:
        code = res.get("code")
        return _fail(code if _code_ok(code) else "mission_denied")
    out = {"ok": True, "op": op}
    if res.get("revocations_pending", False) is not False:   # anything but absent / false: not confirmed
        out["revocations_pending"] = True
    return out

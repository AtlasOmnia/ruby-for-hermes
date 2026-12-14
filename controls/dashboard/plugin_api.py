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
import stat
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

PLUGIN = "ruby-controls"
VERSION = "0.5.1"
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
    if not isinstance(doc, dict):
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

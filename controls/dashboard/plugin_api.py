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
while they stream in (at most ``MAX_BODY`` bytes are ever buffered, ``SPACES_BODY_MAX`` for Spaces) and must be strict
JSON: ``NaN``, ``Infinity`` and numbers that overflow to infinity are ``bad_json``.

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

Provider choices (Beta 6, ``/providers/*``): the task manager, model and private messaging choices of Ruby's
``provider_setup`` service. The inventory never comes from the request: from a trusted in-process host
(``set_provider_host``) when one is installed, else from Ruby's own pinned profile host (``HOST_TRUST``,
``ruby.hermes_host.setup_inventory`` in a child process); without either, saved choices are shown as unverifiable and
only disconnecting works. Ruby's service
runs from a private snapshot of the pinned files (``PROVIDER_TRUST``) of the trusted checkout, with the same nonce
scheme as Missions.

Ruby Spaces (``ruby-spaces/v1``, ``/spaces/*``): the one place with a browser page. See the section at the end.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import math
import os
import re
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
from urllib.parse import urlsplit

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

PLUGIN = "ruby-controls"
VERSION = "0.16.1"
TARGET_PROFILE = "ruby"
CONTRACT_SHA256 = "7dba94251eb79c33b64de85c9c7dba54f56924c51529f4368aee613f52fe17e1"
CONTRACT_V2_SHA256 = "6e9b545151059e375b4d131c5a5f4a2471de33e4deb633dc30fd58102920378c"
CONTRACT_V3_SHA256 = "bbe1fee2969a13b42362d3c92c0ab29c073a9d9393df99e2978a895a472ec1fc"
CONTRACT_V4_SHA256 = "0376a0e36d413bd76311699e88f39944c357d73c72f9264777e135674794bd78"
CONTRACT_V1, CONTRACT_V2, CONTRACT_V3 = "ruby-controls/v1", "ruby-controls/v2", "ruby-controls/v3"
CONTRACT_V4 = "ruby-controls/v4"
CONTRACT_V5 = "ruby-controls/v5"   # 0.5.0: Goals / Ideas / Steering / Activity (separate Ruby entry, separate kind)
CONTRACT_V5_SHA256 = "1711b4f4408324ce1688d3ee2b3b3b3d5595ac306705f484d6f7ce813f23f28b"
# Ideas routines addendum (contract/controls-contract-v5-ideas.md): Ruby's engine behind the same v5 entry.
IDEAS_CONTRACT = "ruby-controls/v5-ideas"
IDEAS_CONTRACT_SHA256 = "2b0a17b817629da4662677cd6aa142775a16d0ae522c30746dffde2686fa50ba"
IDEAS_ENGINE = "v1"
# Review of the overnight ideas (contract/controls-contract-v5-prep.md): one read and one answer.
CONVERSATIONS_CONTRACT = "ruby-controls/v5-conversations"
CONVERSATIONS_CONTRACT_SHA256 = "de5c2fb72c681cb29922ec4d9320916ee299ee6497a9a1dd7ae68ed9f1b5da07"
PREP_CONTRACT = "ruby-controls/v5-prep"
PREP_CONTRACT_SHA256 = "3f1ad31e981f79e66b514e7ed8468c8a07e2c12a995db9f81ac70e711731030e"
# The user's on/off choice for sending one of them a day (contract/controls-contract-v5-prep-offers.md).
PREP_OFFERS_CONTRACT = "ruby-controls/v5-prep-offers"
PREP_OFFERS_CONTRACT_SHA256 = "00017e7f26bb80ee605672241565846ada9d7d82fa8400c8ad4efc807d30f2fb"
# #37: today's tasks from a list without due dates (contract/controls-contract-v5-dayplan-picks.md).
PICKS_CONTRACT = "ruby-controls/v5-dayplan-picks"
PICKS_CONTRACT_SHA256 = "ae3c5794072104b8f48cfd6205d13b0e548e3502a869896a87326899c6889b9a"
PICKS_MAX = 20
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
          "needs_ideas": 501, "needs_prep": 501, "needs_prep_offers": 501, "needs_dayplan_picks": 501, "needs_calendar": 501, "prep_bar": 409, "prep_off": 409, "prep_config": 409, "store_version": 409, "no_store": 409, "needs_ideas_engine": 501, "engine_error": 503, "contract_mismatch": 409,
          "ideas_secret": 400, "store_busy": 503, "unsupported_topology": 409}


router = APIRouter()
_intents: dict[str, dict] = {}
_first_pending: dict[str, tuple] = {}   # first Spaces approvals; process-local like the other intents
_WORKER_TAG_LEN = 8   # hex prefix of every nonce: the dashboard process that minted it


def _new_worker() -> None:
    """A fresh nonce store for this process: at import and in a forked child, so a copy of the parent's nonces is
    never honoured a second time by the child."""
    global _lock, _worker
    _lock = threading.Lock()
    _intents.clear()
    _first_pending.clear()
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
    store API from the checkout that runs this dashboard (and Ruby's jobs); the TickTick switch reads Hermes' settings with its packages. Located from the documented public module
    ``hermes_constants`` (its file only; nothing private is imported). Empty when the layout is not recognised: the
    engine then uses its own default and fails safe (no scheduler, no capabilities)."""
    try:
        import hermes_constants
        repo = Path(hermes_constants.__file__).resolve().parent
        if (repo / "cron" / "jobs.py").is_file():
            # Windows: Hermes finds the packages it selected through the user's own folders (POSIX asks the system).
            user = {k: _env_dir(os.environ.get(k)) for k in (("LOCALAPPDATA", "USERPROFILE") if _WINDOWS else ())}
            return {"HERMES_AGENT_DIR": str(repo), **{k: v for k, v in user.items() if v}}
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


def _ruby(home: Path, cmd: str, payload: dict | None = None, script_name: str = "ruby_controls.py",
          timeout_s: float | None = None) -> dict:
    """Run Ruby's own entry for this profile; fixed codes only on failure. ``timeout_s``: only the goal check, which
    may wait for Ruby's local model, names its own limit; every other call keeps ``RUBY_TIMEOUT_S``."""
    script = home / "scripts" / script_name
    env = _child_env(home)
    if env is None:
        return {"ok": False, "code": "ruby_unavailable"}
    if os.environ.get("RUBY_NOW"):  # synthetic-clock harnesses only; Ruby refuses naive values
        env["RUBY_NOW"] = os.environ["RUBY_NOW"]
    if script_name == V5_SCRIPT or cmd in ("work-channels", "relay"):   # v5 may load the Ideas engine (Hermes cron store API); v1-v4 stay stdlib-only
        env.update(_hermes_agent_dir())
    try:
        p = subprocess.run(_child_argv(script, cmd), input=json.dumps(payload or {}), capture_output=True,
                           env=env, timeout=timeout_s or RUBY_TIMEOUT_S, cwd=str(home), **_child_options())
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


async def _body(request: Request, *, strict=False, limit=None):
    """At most ``limit`` (default ``MAX_BODY``) bytes, counted as the body streams in (a larger declared length is
    refused unread)."""
    limit = MAX_BODY if limit is None else limit
    declared = (getattr(request, "headers", {}).get("content-length") or "").strip()
    if declared.isascii() and declared.isdigit() and (len(declared) > len(str(limit)) or int(declared) > limit):
        return None, "too_large"
    raw = bytearray()
    if hasattr(request, "stream"):
        async for chunk in request.stream():
            if len(chunk) > limit - len(raw):
                return None, "too_large"
            raw += chunk
    else:   # Offline harness supplies an already materialized body; avoid a second, unbounded copy.
        raw = await request.body()
        if len(raw) > limit:
            return None, "too_large"
    try:
        if strict:
            doc = _preview_json(raw.decode("utf8"))
        else:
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
    return _take(nonce, binding)[1]


def _take(nonce, binding: dict) -> tuple[dict | None, str | None]:
    """``_redeem`` that also hands back the server-held record of a matching nonce (consumed either way)."""
    if not isinstance(nonce, str) or not (16 <= len(nonce) <= 64):
        return None, "intent_invalid"
    with _lock:
        got = _intents.pop(nonce, None)
    if got is None:
        tag = nonce[:_WORKER_TAG_LEN]
        if len(nonce) == len(_worker) + 32 and tag != _worker and all(c in "0123456789abcdef" for c in tag):
            return None, "unsupported_topology"   # minted by another dashboard process (multi-worker or restarted)
        return None, "intent_invalid"
    if got["expires"] <= time.monotonic():
        return None, "intent_expired"
    if any(got.get(k) != v for k, v in binding.items()):
        return None, "intent_invalid"
    return got, None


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



# Optional work-channel addendum: the frozen parent contracts remain unchanged.
WORK_CHANNEL_CONTRACT = "ruby-work-channels/v1"
WORK_CHANNEL_CONTRACT_SHA = "fd75f1ba00c95899a3a8c24846d06d4964edb9a3717989802bdacffdd4fb5066"


def _work_contract(home):
    desc = _ruby(home, "describe-work-channels")
    return (desc.get("ok") is True and desc.get("contract") == WORK_CHANNEL_CONTRACT
            and desc.get("contract_sha256") == WORK_CHANNEL_CONTRACT_SHA)


@router.get("/work-channels")
async def work_channels_state():
    scope = _scope()
    if scope["state"] != "ruby":
        return _fail("wrong_profile")
    home = scope["home"]
    if not await run_in_threadpool(_work_contract, home):
        return _fail("work_channels_unavailable")
    # #38 combine: opening the page reads only what is saved on this computer; no service is contacted
    return await run_in_threadpool(_ruby, home, "work-channels", {"op": "saved"})


@router.post("/work-channels")
async def work_channels_change(request: Request):
    doc, err = await _body(request, strict=True)
    if err:
        return _fail(err)
    scope = _scope()
    bad = _target_ok(scope, doc)
    if bad:
        return _fail(bad)
    op = doc.get("op")
    keys = {"check": set(), "select": {"choice"}, "work_on": {"choice", "confirmation"}, "work_off": set(),
            "disconnect": set()}
    if op not in keys or set(doc) != keys[op] | {"target_profile", "op"}:
        return _fail("invalid:payload")
    if any(not isinstance(doc[k], str) or re.fullmatch(r"[0-9a-f]{64}", doc[k]) is None for k in keys[op]):
        return _fail("invalid:payload")
    home = scope["home"]
    if not await run_in_threadpool(_work_contract, home):
        return _fail("work_channels_unavailable")
    req = {k: v for k, v in doc.items() if k != "target_profile"}
    if op == "check":   # Check my channels: the fresh service and membership reads, only on this press
        req = {"op": "status"}
    return await run_in_threadpool(_ruby, home, "work-channels", req)


# Optional #43 addendum: speak through the main assistant. The frozen parent contracts remain unchanged.
RELAY_CONTRACT = "ruby-relay-assistant/v1"
RELAY_CONTRACT_SHA = "47d15f3c2d6270681bd194ad4907917d77849f3d3f94d0060e844c383413e5e1"
_RELAY_KEYS = {"install": {"profile"}, "uninstall": {"profile"}, "pair": {"profile", "platform", "chat"},
               "on": set(), "off": set(), "approvals": {"on"}}
_RELAY_FORMS = {"profile": r"[a-z0-9][a-z0-9_-]{0,63}", "platform": r"[a-z][a-z0-9_]{0,23}", "chat": r"[0-9a-f]{64}",
                "confirm": r"[0-9a-f]{12}"}


def _relay_contract(home):
    desc = _ruby(home, "describe-relay")
    return (desc.get("ok") is True and desc.get("contract") == RELAY_CONTRACT
            and desc.get("contract_sha256") == RELAY_CONTRACT_SHA)


@router.get("/relay")
async def relay_state():
    scope = _scope()
    if scope["state"] != "ruby":
        return _fail("wrong_profile")
    home = scope["home"]
    if not await run_in_threadpool(_relay_contract, home):
        return _fail("relay_unavailable")
    return await run_in_threadpool(_ruby, home, "relay", {"op": "status"})


@router.post("/relay")
async def relay_change(request: Request):
    doc, err = await _body(request, strict=True)
    if err:
        return _fail(err)
    scope = _scope()
    bad = _target_ok(scope, doc)
    if bad:
        return _fail(bad)
    op = doc.get("op")
    if op not in _RELAY_KEYS:
        return _fail("invalid:payload")
    allowed = _RELAY_KEYS[op] | {"target_profile", "op"} | ({"confirm"} if op in ("on", "off", "approvals") else set())
    if not (_RELAY_KEYS[op] | {"target_profile", "op"} <= set(doc) <= allowed):
        return _fail("invalid:payload")
    if "on" in doc and type(doc["on"]) is not bool:
        return _fail("invalid:payload")
    if any(not isinstance(doc[k], str) or re.fullmatch(_RELAY_FORMS[k], doc[k]) is None
           for k in doc if k in _RELAY_FORMS):
        return _fail("invalid:payload")
    home = scope["home"]
    if not await run_in_threadpool(_relay_contract, home):
        return _fail("relay_unavailable")
    req = {k: v for k, v in doc.items() if k != "target_profile"}
    return await run_in_threadpool(_ruby, home, "relay", req)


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
    doc, err = await _body(request, strict=True)
    if err:
        return _fail(err)
    # The settings UI already owns /preview. Never fall through to its real
    # settings driver with a malformed or mixed developer envelope.
    if doc.keys() & {"feature", "revision", "request"}:
        return await _preview_change(doc)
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
    revision = None
    if action == "resume":
        observed = await run_in_threadpool(_ruby, scope["home"], "resume-intent")
        revision = observed.get("revision")
        if observed.get("ok") is not True or not isinstance(revision, str) or not re.fullmatch("[0-9a-f]{64}", revision):
            return _fail("resume_failed")
    nonce = _mint({"kind": "control", "home": str(scope["home"]), "target": TARGET_PROFILE, "action": action,
                   "hours": hours, "contract": contract, "resume_revision": revision})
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
    record, why = _take(doc.get("intent"), {"kind": "control", "home": str(scope["home"]), "target": TARGET_PROFILE,
                                           "action": action, "hours": hours, "contract": contract})
    if drift or why:   # the nonce is consumed either way
        return _fail(drift or why)
    if action == "resume":
        if not record or not record.get("resume_revision"):
            return _fail("intent_invalid")
        res = await run_in_threadpool(_ruby, scope["home"], "resume-checked",
                                      {"revision": record["resume_revision"]})
    else:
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


def _prep_named(desc: dict) -> str | None:
    """``None`` when Ruby names the pinned prep addendum, else the refusal code."""
    named = desc.get("prep_contract")
    if named is None:
        return "needs_prep"
    ok = isinstance(named, dict) and named.get("schema") == PREP_CONTRACT and named.get("sha256") == PREP_CONTRACT_SHA256
    return None if ok else "contract_mismatch"


def _prep_offers_named(desc: dict) -> str | None:
    """The same for the sending choice. Without it the review works as before."""
    named = desc.get("prep_offers_contract")
    if named is None:
        return "needs_prep_offers"
    ok = isinstance(named, dict) and named.get("schema") == PREP_OFFERS_CONTRACT \
        and named.get("sha256") == PREP_OFFERS_CONTRACT_SHA256
    return None if ok else "contract_mismatch"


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


# ---------- goal help: the goal check at entry ----------
# Asked by the Goals page before "Add goal" / "Save changes" while Ruby's switch (workspace/controls/goal_help.json,
# set with `rubyctl goals help check on`) is on. A separate Ruby entry, because it may call Ruby's local model once
# and so has its own time limit; the v5 bridge calls no model. It saves nothing: the save is still preview -> commit.
GOAL_CHECK_SCRIPT = "ruby_goal_check.py"
GOAL_CHECK_TIMEOUT_S = 60.0
GOAL_CHECK_FIELDS = ("title", "target", "why")
STATUS.update({"needs_goal_check": 501})


@router.post("/goals/check")
async def goals_check(request: Request):
    """Ruby reads one typed goal once: ``check`` is ``null`` (nothing to show: save as usual), a clearer wording
    (``verdict`` ``rewrite``) or one or two questions (``verdict`` ``ask``). The page offers it; nothing is saved."""
    doc, scope, fail = await _v5_scoped(request)
    if fail:
        return fail
    if set(doc) - {"target_profile", *GOAL_CHECK_FIELDS}:
        return _fail("invalid:field")
    try:
        if not _single_file(scope["home"] / "scripts" / GOAL_CHECK_SCRIPT):
            return _fail("unsafe_path")
    except FileNotFoundError:
        return _fail("needs_goal_check")
    except OSError:
        return _fail("unsafe_path")
    payload = {k: doc[k] for k in GOAL_CHECK_FIELDS if doc.get(k) not in (None, "")}
    res = await run_in_threadpool(_ruby, scope["home"], "check", payload, GOAL_CHECK_SCRIPT, GOAL_CHECK_TIMEOUT_S)
    if not res.get("ok"):
        return _v5_fail(res)
    return {"ok": True, "check": res["check"] if isinstance(res.get("check"), dict) else None}


@router.post("/steering/preview")
async def steering_preview(request: Request):
    return await _v5_preview("steering", request)


@router.post("/steering/commit")
async def steering_commit(request: Request):
    return await _v5_commit("steering", request)


def _conversations_call(home: Path, cmd: str, payload: dict | None = None) -> dict:
    desc = _v5(home, "describe")
    if not desc.get("ok"):
        return desc
    if desc.get("schema") != CONTRACT_V5 or desc.get("contract_sha256") != CONTRACT_V5_SHA256:
        return {"ok": False, "code": "contract_mismatch"}
    named = desc.get("conversations_contract")
    if named is None:
        return {"ok": False, "code": "needs_conversations"}
    if not isinstance(named, dict) or named.get("schema") != CONVERSATIONS_CONTRACT or named.get("sha256") != CONVERSATIONS_CONTRACT_SHA256:
        return {"ok": False, "code": "contract_mismatch"}
    return _v5(home, cmd, payload)


@router.get("/conversations/state")
async def conversations_state():
    scope = _scope()
    bad = _target_ok(scope, {"target_profile": TARGET_PROFILE}) or _v5_script_ok(scope["home"])
    if bad:
        return _fail(bad)
    res = await run_in_threadpool(_conversations_call, scope["home"], "conversations_state")
    return res if res.get("ok") else _v5_fail(res)


@router.post("/conversations/save")
async def conversations_save(request: Request):
    doc, scope, fail = await _v5_scoped(request)
    if fail:
        return fail
    if set(doc) != {"target_profile", "revision", "choice"}:
        return _fail("invalid:field")
    res = await run_in_threadpool(_conversations_call, scope["home"], "conversations_save",
                                 {"revision": doc["revision"], "choice": doc["choice"]})
    return res if res.get("ok") else _v5_fail(res)


def _prep_call(home: Path, cmd: str, payload: dict | None = None) -> dict:
    desc = _v5(home, "describe")
    if not desc.get("ok"):
        return desc
    if desc.get("schema") != CONTRACT_V5 or desc.get("contract_sha256") != CONTRACT_V5_SHA256:
        return {"ok": False, "code": "contract_mismatch"}
    bad = _prep_named(desc)
    no_offers = _prep_offers_named(desc)
    if cmd == "prep_offers":
        bad = bad or no_offers
    res = {"ok": False, "code": bad} if bad else _v5(home, cmd, payload)
    return {k: v for k, v in res.items() if k != "offers"} if no_offers else res


@router.get("/prep/state")
async def prep_state():
    """The overnight ideas. Its own read, so its cost or failure never touches ``/v5/state``."""
    scope = _scope()
    bad = _target_ok(scope, {"target_profile": TARGET_PROFILE}) or _v5_script_ok(scope["home"])
    if bad:
        return _fail(bad)
    res = await run_in_threadpool(_prep_call, scope["home"], "prep_state")
    return res if res.get("ok") else _v5_fail(res)


@router.post("/prep/review")
async def prep_review(request: Request):
    """Keep whether one overnight idea was useful. Sends nothing and turns nothing on."""
    doc, scope, fail = await _v5_scoped(request)
    if fail:
        return fail
    if set(doc) != {"target_profile", "id", "answer"}:
        return _fail("invalid:field")
    res = await run_in_threadpool(_prep_call, scope["home"], "prep_review", {"id": doc["id"], "answer": doc["answer"]})
    return res if res.get("ok") else _v5_fail(res)


@router.post("/prep/offers")
async def prep_offers(request: Request):
    """Keep the user's on/off choice for sending one idea a day. Ruby refuses "on" below the bar; nothing is sent here."""
    doc, scope, fail = await _v5_scoped(request)
    if fail:
        return fail
    if set(doc) != {"target_profile", "on"}:
        return _fail("invalid:field")
    res = await run_in_threadpool(_prep_call, scope["home"], "prep_offers", {"on": doc["on"]})
    return res if res.get("ok") else _v5_fail(res)


# ---------- goal help: "About your goals" (one fact about a goal, offers of legwork) ----------
# New routes beside the review of the overnight ideas; ``/v5/state`` and ``/prep/state`` are untouched. Ruby's v5
# entry answers all of them without calling a model. The two switches live in Ruby's own
# ``workspace/controls/goal_help.json`` (set only with ``rubyctl goals help fact|offers on|off``); Controls shows what
# Ruby reports and sets nothing. While a switch is off, Ruby answers its routes with ``goal_help_off`` and no data.
# A yes to an offer makes Ruby write a file (the brief), so it is preview -> nonce -> commit like a goal change, with
# its own ``kind`` in the binding: a goals or steering nonce can never say yes to an offer, nor the other way round.
# Nothing here starts, sends or schedules anything: the user pastes the brief into the main assistant.
GOAL_OFFER_ID_RE = re.compile(r"of[0-9a-f]{12}")
GOAL_RESULT_ROWS, GOAL_RESULT_COLUMNS = 200, 8     # the result table's caps (Ruby's own; refused here beyond them)
STATUS.update({"needs_goal_notes": 501, "goal_help_off": 409, "no_result": 404, "result_invalid": 502})


def _goal_call(home: Path, cmd: str, payload: dict | None = None) -> dict:
    drift = _v5_drift(home)
    if drift:
        return drift
    res = _v5(home, cmd, payload)
    if res.get("code") == "unknown_command":   # a Ruby from before goal help
        return {"ok": False, "code": "needs_goal_notes"}
    return res


def _goal_offer_id_ok(value) -> bool:
    return isinstance(value, str) and GOAL_OFFER_ID_RE.fullmatch(value) is not None


def _goal_offer_binding(scope: dict, doc: dict, digest) -> dict:
    return {"kind": "goal_offer", "home": str(scope["home"]), "target": TARGET_PROFILE, "base": doc.get("id"),
            "digest": digest}


@router.get("/goal-notes")
async def goal_notes():
    """The open facts about goals and the offers of legwork, together. Its own read: ``/v5/state`` never waits on it."""
    scope = _scope()
    bad = _target_ok(scope, {"target_profile": TARGET_PROFILE}) or _v5_script_ok(scope["home"])
    if bad:
        return _fail(bad)
    res = await run_in_threadpool(_goal_call, scope["home"], "goal_notes")
    if not res.get("ok"):
        return _v5_fail(res)
    on = res.get("on") if isinstance(res.get("on"), dict) else {}
    return {"ok": True, "on": {"fact": on.get("fact") is True, "offers": on.get("offers") is True},
            "facts": res.get("facts") if on.get("fact") is True and isinstance(res.get("facts"), list) else [],
            "offers": res.get("offers") if on.get("offers") is True and isinstance(res.get("offers"), list) else []}


@router.post("/goal-notes/review")
async def goal_notes_review(request: Request):
    """Keep whether one fact was useful. Sends nothing and turns nothing on."""
    doc, scope, fail = await _v5_scoped(request)
    if fail:
        return fail
    if set(doc) != {"target_profile", "id", "useful"}:
        return _fail("invalid:field")
    res = await run_in_threadpool(_goal_call, scope["home"], "goal_notes_review", {"id": doc["id"], "useful": doc["useful"]})
    return res if res.get("ok") else _v5_fail(res)


@router.post("/goal-offers/decline")
async def goal_offers_decline(request: Request):
    """"No thanks" to one offer. Nothing is deleted."""
    doc, scope, fail = await _v5_scoped(request)
    if fail:
        return fail
    if set(doc) != {"target_profile", "id"} or not _goal_offer_id_ok(doc["id"]):
        return _fail("invalid:field")
    res = await run_in_threadpool(_goal_call, scope["home"], "goal_offers_decline", {"id": doc["id"]})
    return res if res.get("ok") else _v5_fail(res)


@router.post("/goal-offers/preview")
async def goal_offers_preview(request: Request):
    """What a yes to this offer, with these answers, would do. Writes nothing; mints the nonce the yes must carry."""
    doc, scope, fail = await _v5_scoped(request)
    if fail:
        return fail
    if set(doc) != {"target_profile", "id", "needs"} or not _goal_offer_id_ok(doc["id"]):
        return _fail("invalid:field")
    res = await run_in_threadpool(_goal_call, scope["home"], "goal_offers_preview", {"id": doc["id"], "needs": doc["needs"]})
    if not res.get("ok"):
        return _v5_fail(res)
    nonce = _mint(_goal_offer_binding(scope, doc, res["digest"]))
    return {"ok": True, "kind": "goal_offer", "intent": nonce, "expires_in_s": INTENT_TTL_S, "digest": res["digest"],
            "normalized": res["normalized"], "effects": res["effects"], "target_profile": TARGET_PROFILE}


@router.post("/goal-offers/accept")
async def goal_offers_accept(request: Request):
    """The yes: exactly the previewed offer and answers, with the preview's nonce and digest. Ruby writes the brief
    and returns it. Nothing is started."""
    doc, scope, fail = await _v5_scoped(request)
    if fail:
        return fail
    drift = await run_in_threadpool(_v5_drift, scope["home"])
    why = _redeem(doc.get("intent"), _goal_offer_binding(scope, doc, doc.get("digest")))
    if drift:   # the nonce is consumed either way
        return _v5_fail(drift)
    if why:
        return _fail(why)
    if set(doc) != {"target_profile", "id", "needs", "digest", "intent"} or not _goal_offer_id_ok(doc["id"]):
        return _fail("invalid:field")
    res = await run_in_threadpool(_goal_call, scope["home"], "goal_offers_accept",
                                  {"id": doc["id"], "needs": doc["needs"], "digest": doc["digest"]})
    return res if res.get("ok") else _v5_fail(res)


async def _goal_offer_read(cmd: str, offer_id: str):
    scope = _scope()
    bad = _target_ok(scope, {"target_profile": TARGET_PROFILE}) or _v5_script_ok(scope["home"])
    if bad:
        return None, _fail(bad)
    if not _goal_offer_id_ok(offer_id):
        return None, _fail("invalid:field")
    res = await run_in_threadpool(_goal_call, scope["home"], cmd, {"id": offer_id})
    return (res, None) if res.get("ok") else (None, _v5_fail(res))


@router.get("/goal-offers/brief")
async def goal_offers_brief(id: str = ""):  # noqa: A002 - the query parameter's name
    """The brief of an offer the user already said yes to; Ruby refuses any other."""
    res, fail = await _goal_offer_read("goal_offers_brief", id)
    return fail or res


@router.get("/goal-offers/result")
async def goal_offers_result(id: str = ""):  # noqa: A002 - the query parameter's name
    """The result file of one offer as rows of plain text. Ruby accepts only a small plain CSV; the caps are checked
    again here, and every cell must be a string. No cell goes to a model."""
    res, fail = await _goal_offer_read("goal_offers_result", id)
    if fail:
        return fail
    columns, rows = res.get("columns"), res.get("rows")
    if not isinstance(columns, list) or not isinstance(rows, list) or len(columns) > GOAL_RESULT_COLUMNS \
            or len(rows) > GOAL_RESULT_ROWS or any(not isinstance(r, list) or len(r) != len(columns) for r in rows) \
            or not all(isinstance(c, str) for r in (columns, *rows) for c in r):
        return _fail("result_invalid")
    return res


# ---------- #45: optional calendar profile (separate pinned addendum) ----------
CALENDAR_CONTRACT = "ruby-controls/v5-calendar"
CALENDAR_CONTRACT_SHA256 = "2900886790ee85bab0d80cd6409a45f146d9e39c26165adc182310fc793097b0"
CALENDAR_OPS = {"install": (), "upgrade": (), "uninstall": (), "check_google": (), "choices": (),
                "create": ("zone",), "select": ("choice", "zone"), "on": (), "off": (),
                "remove_all": ("include_changed",), "delete_calendar": ()}


def _calendar_call(home, cmd, payload=None):
    desc = _v5(home, "describe")
    if not desc.get("ok"):
        return desc
    if desc.get("schema") != CONTRACT_V5 or desc.get("contract_sha256") != CONTRACT_V5_SHA256:
        return {"ok": False, "code": "contract_mismatch"}
    named = desc.get("calendar_contract")
    if named is None:
        return {"ok": False, "code": "needs_calendar"}
    if named != {"schema": CALENDAR_CONTRACT, "sha256": CALENDAR_CONTRACT_SHA256}:
        return {"ok": False, "code": "contract_mismatch"}
    return _v5(home, cmd, payload)


def _calendar_op(op):
    if (not isinstance(op, dict) or not isinstance(op.get("action"), str) or op["action"] not in CALENDAR_OPS
            or set(op) != {"action", *CALENDAR_OPS[op["action"]]}):
        return False
    return (("zone" not in op or isinstance(op["zone"], str) and 0 < len(op["zone"]) <= 64)
            and ("choice" not in op or type(op["choice"]) is int and op["choice"] == 1)
            and ("include_changed" not in op or type(op["include_changed"]) is bool))


@router.get("/calendar/state")
async def calendar_state():
    scope = _scope()
    bad = _target_ok(scope, {"target_profile": TARGET_PROFILE}) or _v5_script_ok(scope["home"])
    if bad:
        return _fail(bad)
    res = await run_in_threadpool(_calendar_call, scope["home"], "calendar_state")
    return res if res.get("ok") else _v5_fail(res)


@router.post("/calendar/preview")
async def calendar_preview(request: Request):
    doc, scope, fail = await _v5_scoped(request)
    if fail:
        return fail
    if set(doc) != {"target_profile", "op"} or not _calendar_op(doc["op"]):
        return _fail("invalid:field")
    res = await run_in_threadpool(_calendar_call, scope["home"], "calendar_preview", {"op": doc["op"]})
    if not res.get("ok"):
        return _v5_fail(res)
    review = res.get("review")
    if not isinstance(review, dict) or not isinstance(review.get("revision"), str):
        return _fail("ruby_unavailable")
    intent = _mint({"kind": "calendar", "home": str(scope["home"]), "target": TARGET_PROFILE,
                    "op": doc["op"], "revision": review["revision"], "contract": CALENDAR_CONTRACT_SHA256})
    return {"ok": True, "intent": intent, "review": review}


@router.post("/calendar/commit")
async def calendar_commit(request: Request):
    doc, scope, fail = await _v5_scoped(request)
    if fail:
        return fail
    if set(doc) != {"target_profile", "op", "intent"} or not _calendar_op(doc["op"]):
        return _fail("invalid:field")
    got, why = _take(doc["intent"], {"kind": "calendar", "home": str(scope["home"]), "target": TARGET_PROFILE,
                                     "op": doc["op"], "contract": CALENDAR_CONTRACT_SHA256})
    if why:
        return _fail(why)
    res = await run_in_threadpool(_calendar_call, scope["home"], "calendar_apply",
                                 {"op": doc["op"], "revision": got["revision"]})
    return res if res.get("ok") else _v5_fail(res)


# ---------- #37: today's tasks (addendum ruby-controls/v5-dayplan-picks) ----------
# Ruby lists the undated tasks it saw at its last check; the page only ticks which of them belong in today's plan.

def _picks_call(home: Path, cmd: str, payload: dict | None = None) -> dict:
    desc = _v5(home, "describe")
    if not desc.get("ok"):
        return desc
    if desc.get("schema") != CONTRACT_V5 or desc.get("contract_sha256") != CONTRACT_V5_SHA256:
        return {"ok": False, "code": "contract_mismatch"}
    named = desc.get("dayplan_picks_contract")
    if named is None:
        return {"ok": False, "code": "needs_dayplan_picks"}
    if not (isinstance(named, dict) and named.get("schema") == PICKS_CONTRACT
            and named.get("sha256") == PICKS_CONTRACT_SHA256):
        return {"ok": False, "code": "contract_mismatch"}
    return _v5(home, cmd, payload)


@router.get("/dayplan/picks")
async def dayplan_picks():
    """The undated tasks Ruby can plan today and today's picks. Reads no task list."""
    scope = _scope()
    bad = _target_ok(scope, {"target_profile": TARGET_PROFILE}) or _v5_script_ok(scope["home"])
    if bad:
        return _fail(bad)
    res = await run_in_threadpool(_picks_call, scope["home"], "dayplan_picks")
    return res if res.get("ok") else _v5_fail(res)


@router.post("/dayplan/picks")
async def dayplan_pick(request: Request):
    """Today's picks become exactly ``refs``. Changes nothing in the task list; turns nothing on."""
    doc, scope, fail = await _v5_scoped(request)
    if fail:
        return fail
    refs = doc.get("refs")
    if set(doc) != {"target_profile", "refs"} or not isinstance(refs, list) or len(refs) > PICKS_MAX \
            or not all(isinstance(r, str) and 0 < len(r) <= 200 for r in refs):
        return _fail("invalid:field")
    res = await run_in_threadpool(_picks_call, scope["home"], "dayplan_pick", {"refs": refs})
    return res if res.get("ok") else _v5_fail(res)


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
#   user HOLD and any retained stop must both have expired; anything unreadable holds). This also covers a HOLD
#   Ruby's gate cannot see (Missions off).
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
# Why a mission ended as ``failed`` (optional; the documented codes only). Any other value is left out, never echoed.
MISSION_FAILED_REASONS = ("insufficient_evidence", "transient_error", "prepare_error")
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


def _mission_snapshot(home: Path, files: dict, prefix: str = "rc-missions-") -> Path | None:
    """A fresh private directory holding exactly the verified bytes (exclusive creates, no links), or ``None``."""
    base = _host_temp(home)
    if base is None:
        return None
    snap = None
    try:
        snap = Path(tempfile.mkdtemp(prefix=prefix, dir=base))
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


def _hold_expired(doc, now: datetime) -> bool:
    """Mirror authority.phone_hold_expired without importing workspace code into the host."""
    if (not isinstance(doc, dict) or type(doc.get("v")) is not int or doc["v"] != 1
            or doc.get("by") not in USER_HOLD_BY or doc.get("command") == "stop"):
        return False
    expires = _aware_ts(doc.get("expires_at"))
    if expires is None or now < expires:
        return False
    if "keeps" not in doc:
        return True
    kept = doc["keeps"]
    if (doc.get("by") != "ui" or doc.get("command") not in ("pause", "pause_1h")
            or not isinstance(kept, dict) or set(kept) != {"by", "command", "set_at", "expires_at", "source"}
            or (kept["by"], kept["command"]) not in (("phone", "stop"), ("phone", "stop_today"),
                                                     ("phone", "pause"), ("ui", "stop_today"))
            or (kept["command"] == "stop" and kept["expires_at"] is not None)
            or _aware_ts(kept["set_at"]) is None or not isinstance(kept["source"], dict)):
        return False
    inner = _aware_ts(kept["expires_at"])
    return inner is not None and now >= inner


def _markers(home: Path, now: datetime | None = None) -> dict:
    """Ruby's STOP and HOLD markers, read with Ruby's own rule (``controls._held`` / ``authority.hold_state``):
    ``stop`` = a STOP marker is on record; ``hold`` = a HOLD marker or an unreadable STOP is on record; ``held`` = it
    holds: a HOLD not proven expired (including its retained record), or a STOP that is present but not a
    well-formed ``{v: 1, stop_id, at}`` (fail closed). ``fp`` = the fingerprints bound into an enabling intent."""
    now = now or datetime.now(timezone.utc)
    ws = home / "workspace"
    hold_fp, hold = _marker(ws / "HOLD")
    stop_fp, stop = _marker(ws / "STOP")
    held = bad_stop = False
    if hold_fp is not None:
        held = not _hold_expired(hold, now)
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
        if m["state"] == "failed" and isinstance(m.get("reason"), str) and m["reason"] in MISSION_FAILED_REASONS:
            out_m[-1]["reason"] = m["reason"]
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


# ---------- Personal briefs (Beta 8): one explicit approval, and the off switch ----------
# Ruby's consent for personal meeting briefs (its ``proactive`` module) through the SAME pinned mission adapter and
# snapshot as Missions (``proactive_state`` / ``proactive_review`` / ``proactive_apply``), never Ruby's CLI. Ruby
# decides everything: what the approval covers, the human effect lines, whether Missions must be set up or turned on
# first and whether a STOP is on record. This backend only passes an allowlisted, content-free view, binds the
# explicit review to what was shown and refuses anything else:
# * ``GET /proactive/state`` reads; ``POST /proactive/intent`` asks Ruby's review (which changes nothing) and returns
#   its state, effects and a single-use intent. Ruby's review stamp stays in this process; it is never sent to the
#   browser. Nothing is enabled on render or reload: only ``POST /proactive/commit`` with that intent applies.
# * The intent is bound to kind ``proactive``, the profile home, the target, the exact op, the caller (``_caller``:
#   the principal the host's own gate verified) and Ruby's original stamp. Enable also binds STOP / HOLD
#   fingerprints. The intent lasts ``INTENT_TTL_S`` (120 s) and is consumed by any commit that presents it.
# * Acknowledgements are the only client flags: ``ack_missions`` must be exactly ``enable and (setup_required or
#   enable_required)`` and ``ack_stop`` exactly ``enable and stop_at is not None`` as reviewed (both false for
#   disable). Bodies are exact: no destination, scope, stamp or text is ever taken from a request.
# * Re-read before apply: enable requires the entire reviewed view; disable requires the same revocation target.
#   Ruby re-checks the stamp under lock. Commits are serialised here (``proactive_busy``). Read back after apply:
#   stopped is not revoked, and off with cleanup outstanding is not done (``commit_unverified``).
# * Enable is refused while a HOLD holds (``missions_held``); disable stays available during a HOLD. STOP and HOLD are
#   never written here. A Ruby without these ops is ``proactive_unsupported``.

PROACTIVE_STATES = ("off", "on", "expired", "stopped", "invalid")
PROACTIVE_OPS = ("enable", "disable")
PROACTIVE_INTENT_BODY = frozenset({"target_profile", "op"})
PROACTIVE_COMMIT_BODY = frozenset({"target_profile", "op", "intent", "ack_missions", "ack_stop"})
PROACTIVE_FLAGS = ("setup_required", "enable_required", "can_enable", "can_disable")
PROACTIVE_EFFECTS_MAX = 24
PROACTIVE_EFFECT_MAX = 600
STATUS.update({"proactive_unsupported": 501, "cannot_enable": 409, "cannot_disable": 409, "ack_mismatch": 409,
               "stale_state": 409, "proactive_busy": 409, "commit_unverified": 503, "caller_unknown": 403})
_proactive_lock = threading.Lock()


def _caller(request) -> str | None:
    """Bind the review to the host-verified identity, never a rotating ticket or an identity header.
    Either hosted field rules out direct authentication, even with an older or incomplete IPC peer."""
    state = getattr(request, "state", None)
    if (state is None or getattr(state, "token_authenticated", False)
            or getattr(state, "token_principal", None) is not None):
        return None
    session = getattr(state, "session", None)
    grant = getattr(state, "native_http_principal", None)
    if hasattr(state, "hosted_http_authenticated") or hasattr(state, "hosted_http_caller_binding"):
        # Stock hosted admission does not attest to a stable caller. Never infer one from forwarded data.
        return None
    elif grant is not None:
        if (session is not None or not isinstance(grant, dict) or grant.get("purpose") != "native-http"
                or grant.get("scope") != "profile" or grant.get("capabilities") != {"http:owner"}):
            return None
        ident = [grant.get(k) for k in ("instance_id", "profile_id", "subject")]
        if not all(isinstance(x, str) and x.strip() for x in ident):
            return None
        parts = ["native-http", *ident]
    elif session is not None:
        user = getattr(session, "user_id", None)
        authority = [getattr(session, k, None) for k in ("provider", "issuer", "org_id")]
        if not isinstance(user, str) or not user.strip() or not all(isinstance(x, str) for x in authority):
            return None
        parts = ["session", *authority, user]
    else:
        # Only the directly mounted routes named here, after the mandatory loopback gate. This gate accepts either
        # credential, so with more than one candidate we cannot tell which the host actually verified.
        scope = getattr(request, "scope", {})
        app_state = getattr(scope.get("app"), "state", None)
        if (app_state is None or getattr(app_state, "auth_required", False)
                or (scope.get("method"), scope.get("endpoint")) not in (
                    ("GET", proactive_state), ("POST", proactive_intent), ("POST", proactive_commit),
                    ("GET", ticktick_state), ("POST", ticktick_change),
                    ("GET", collectors_state), ("POST", collectors_change),
                    ("GET", notes_state), ("POST", notes_change),
                    ("GET", checkin_mode_state), ("POST", checkin_mode_change),
                    ("GET", research_mode_state), ("POST", research_mode_change),
                    ("GET", adaptive_goals_state), ("POST", adaptive_goals_change),
                    ("GET", autonomy_mode_state), ("POST", autonomy_mode_change),
                    ("GET", conversation_memory_state), ("POST", conversation_memory_preview),
                    ("POST", conversation_memory_confirm),
                    ("GET", triage_mode_state), ("POST", triage_mode_change),
                    ("GET", spaces_status), ("POST", spaces_request))
                or not scope.get("path", "").startswith(f"/api/plugins/{PLUGIN}/")):
            return None
        tokens = request.headers.getlist("x-hermes-session-token")
        tokens.extend(v[7:] for v in request.headers.getlist("authorization") if v.startswith("Bearer "))
        if len(tokens) != 1 or not tokens[0]:
            return None
        parts = ["loopback", tokens[0]]
    return hashlib.sha256(json.dumps(parts).encode("utf-8")).hexdigest()


def _proactive_call(home: Path, op: str, payload: dict) -> dict:
    res = _mission_call(home, op, payload)
    if res.get("ok") is not True and res.get("code") == "unknown_op":   # a Ruby without the personal-brief ops
        return {"ok": False, "code": "proactive_unsupported"}
    return res


def _proactive_view(res: dict) -> dict:
    """``{"ok": True, <exactly the contract's state keys>}`` rebuilt from the allowlist, else ``{"ok": False,
    "code"}``. Every key must be present and well-formed; anything else Ruby sends is dropped."""
    if res.get("ok") is not True:
        code = res.get("code")
        return {"ok": False, "code": code if _code_ok(code) else "mission_denied"}
    bad = {"ok": False, "code": "mission_bad_reply"}
    if not isinstance(res.get("state"), str) or res["state"] not in PROACTIVE_STATES:
        return bad
    out = {"ok": True, "state": res["state"]}
    for k in PROACTIVE_FLAGS:
        if type(res.get(k)) is not bool:
            return bad
        out[k] = res[k]
    for k in ("stop_at", "expires_at"):
        if k not in res or (res[k] is not None and _aware_ts(res[k]) is None):
            return bad
        out[k] = res[k]
    if "reason" not in res or (res["reason"] is not None and not _code_ok(res["reason"])):
        return bad
    out["reason"] = res["reason"]
    return out


def _proactive_effects(fx) -> list | None:
    if not isinstance(fx, list) or not 1 <= len(fx) <= PROACTIVE_EFFECTS_MAX:
        return None
    if not all(isinstance(x, str) and 1 <= len(x) <= PROACTIVE_EFFECT_MAX and x.isprintable() for x in fx):
        return None
    return list(fx)


def _view_sha(view: dict, op: str) -> str:
    if op == "disable":
        # STOP/HOLD and Missions settings can change without replacing the grant. Keep cleanup-only
        # distinct from revocation. Only Ruby's original stamp can distinguish same-expiry grants.
        state = view["state"]
        view = {"target": "grant" if state in ("on", "stopped", "expired") else state,
                "can_disable": view["can_disable"], "expires_at": view["expires_at"]}
    return hashlib.sha256(json.dumps(view, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def _proactive_binding(scope: dict, op: str, caller: str) -> dict:
    return {"kind": "proactive", "home": str(scope["home"]), "target": TARGET_PROFILE, "op": op, "caller": caller}


def _proactive_review(scope: dict, op: str, caller: str):
    home, binding = scope["home"], _proactive_binding(scope, op, caller)
    if op == "enable":
        mk = _markers(home)
        if mk["held"]:
            return _fail("missions_held")   # enabling is consent; never given while Ruby is held
        binding["markers"] = mk["fp"]
    res = _proactive_call(home, "proactive_review", {"action": op})
    view = _proactive_view(res)
    if not view["ok"]:
        return _fail(view["code"])
    stamp, fx = res.get("stamp"), _proactive_effects(res.get("effects"))
    if not isinstance(stamp, str) or len(stamp) != 64 or not set(stamp) <= _HEX or fx is None:
        return _fail("mission_bad_reply")
    if not view["can_enable" if op == "enable" else "can_disable"]:
        return _fail(f"cannot_{op}")
    need = (op == "enable" and (view["setup_required"] or view["enable_required"]),
            op == "enable" and view["stop_at"] is not None)
    nonce = _mint({**binding, "stamp": stamp, "view": _view_sha(view, op), "need": need})
    return {**view, "intent": nonce, "effects": fx}


def _proactive_apply(scope: dict, op: str, caller: str, nonce, acks: tuple):
    spent = {"kind": "proactive"}
    if not _proactive_lock.acquire(blocking=False):
        _redeem(nonce, spent)
        return _fail("proactive_busy")
    try:
        home, binding = scope["home"], _proactive_binding(scope, op, caller)
        if op == "enable":
            mk = _markers(home)
            if mk["held"]:   # a HOLD now holds: refused, the intent consumed
                _redeem(nonce, spent)
                return _fail("missions_held")
            binding["markers"] = mk["fp"]   # a STOP / HOLD changed after the review: intent_invalid
        got, why = _take(nonce, binding)
        if why or got is None:
            return _fail(why or "intent_invalid")
        if acks != got["need"]:
            return _fail("ack_mismatch")
        fresh = _proactive_view(_proactive_call(home, "proactive_state", {}))
        if not fresh["ok"]:
            return _fail(fresh["code"])
        if _view_sha(fresh, op) != got["view"]:
            return _fail("stale_state")
        res = _proactive_call(home, "proactive_apply", {"action": op, "stamp": got["stamp"],
                                                        "ack_missions": acks[0], "ack_stop": acks[1]})
        if res.get("ok") is not True:
            code = res.get("code")
            return _fail(code if _code_ok(code) else "mission_denied")
        if not _proactive_view(res)["ok"]:
            return _fail("commit_unverified")
        after = _proactive_view(_proactive_call(home, "proactive_state", {}))
        if not after["ok"] or after["state"] != ("on" if op == "enable" else "off"):
            return _fail("commit_unverified")
        if op == "disable" and after["can_disable"]:
            return _fail("commit_unverified")
        return after
    finally:
        _proactive_lock.release()


@router.get("/proactive/state")
async def proactive_state(request: Request):
    scope = _scope()
    if scope["state"] != "ruby":
        return _fail(scope["state"])
    if _caller(request) is None:
        return _fail("caller_unknown")
    view = _proactive_view(await run_in_threadpool(_proactive_call, scope["home"], "proactive_state", {}))
    return view if view["ok"] else _fail(view["code"])


@router.post("/proactive/intent")
async def proactive_intent(request: Request):
    doc, err = await _body(request)
    if err:
        return _fail(err)
    if set(doc) != PROACTIVE_INTENT_BODY:
        return _fail("invalid:body")
    scope, fail = _mission_scoped(doc)
    if fail:
        return fail
    op = doc["op"]
    if not isinstance(op, str) or op not in PROACTIVE_OPS:
        return _fail("invalid:op")
    caller = _caller(request)
    if caller is None:
        return _fail("caller_unknown")
    return await run_in_threadpool(_proactive_review, scope, op, caller)


@router.post("/proactive/commit")
async def proactive_commit(request: Request):
    doc, err = await _body(request)
    if err:
        return _fail(err)
    nonce = doc.get("intent")

    def refuse(code: str):   # any refused commit consumes the intent it presented
        _redeem(nonce, {"kind": "proactive"})
        return _fail(code)

    if set(doc) != PROACTIVE_COMMIT_BODY:
        return refuse("invalid:body")
    scope = _scope()
    bad = _target_ok(scope, doc)
    if bad:
        return refuse(bad)
    op, acks = doc["op"], (doc["ack_missions"], doc["ack_stop"])
    if not isinstance(op, str) or op not in PROACTIVE_OPS:
        return refuse("invalid:op")
    if any(type(a) is not bool for a in acks):
        return refuse("invalid:ack")
    caller = _caller(request)
    if caller is None:
        return refuse("caller_unknown")
    return await run_in_threadpool(_proactive_apply, scope, op, caller, nonce, acks)


# ---------- Provider choices (Beta 6): task manager, model, private messaging ----------
# Ruby's ``provider_setup`` service decides; this backend only supplies the host's inventory, binds the explicit
# review to what was shown and passes back an allowlisted view. The inventory is never taken from a request: it comes
# from ``set_provider_host`` (trusted in-process wiring), so a browser cannot claim that a tool, platform or model
# route is connected. Ruby's code runs from a private snapshot of the files pinned in ``PROVIDER_TRUST`` (read from
# the trusted checkout the install manifest names, exactly as for Missions), never from the profile.

PROVIDER_ROLES = ("tasks", "model", "messages")
PROVIDER_FEATURES = {"tasks": ("complete", "edit", "read"), "model": ("chat", "structured"),
                     "messages": ("feedback", "notify")}
PROVIDER_LOCATIONS = {"tasks": ("",), "model": ("local", "cloud"), "messages": ("",)}
PROVIDER_STATES = ("off", "selected", "unavailable", "changed", "needs_confirmation", "unverified")
PROVIDER_CHANGED = ("binding", "location", "rights")
PROVIDER_GRANTS = ("granted", "missing", "stale", "outdated", "other_route", "unverified", "unreadable")
PROVIDER_LEGACY_TASKS = ("todoist", "reminders", "unreadable")
PROVIDER_LEGACY_MODEL = ("llama.cpp", "openai-local", "hermes", "unreadable")
ALMANAC_SOURCES = ("calendar", "reminders", "travel")
APPLE_READERS = ("builtin", "almanac")   # issue #39: Ruby's built-in EventKit reader, or Almanac
PROVIDER_OPS = {"almanac": (("source", "enabled"),), "reader": (("reader",),), "select": (("role", "key"), ("role", "key", "confirm_cloud")), "disconnect": (("role",),)}
PROVIDER_NOUN = {"tasks": "task manager", "model": "model route", "messages": "private messaging channel"}
PROVIDER_FEATURE_TEXT = {"read": "read tasks", "edit": "edit tasks", "complete": "complete tasks",
                         "chat": "answer prompts", "structured": "give structured answers",
                         "notify": "send you private messages", "feedback": "read your replies as feedback"}
PROVIDER_DRIVER = "rc_providers.py"
PROVIDER_TIMEOUT_S = 20.0
PROVIDER_OUT_MAX = 131072
PROVIDER_ADAPTERS_MAX = 64
PROVIDER_NAMES_MAX = 4096
PROVIDER_DISCLOSURE_MAX = 2000
_PROVIDER_LABEL_CHARS = frozenset("abcdefghijklmnopqrstuvwxyz0123456789_.-")
# controls11 (privacy10): a model route's endpoint descriptor, exactly Ruby's ``provider_choices.ENDPOINT``: either
# ``hermes:<provider id>`` (Hermes' built-in endpoint for that provider) or a normalized http(s) URL without user info,
# query or fragment (where a credential could hide). Bound into the adapter, the binding digest, the cloud code and the
# consent; shown to the user. ASCII only here (no look-alike host names on the page); Ruby refuses the rest itself.
PROVIDER_ENDPOINT = re.compile(r'(hermes:[a-z0-9][a-z0-9_.:-]{0,79}|https?://[^\s/?#@]{1,253}(/[^\s?#@]{0,200})?)')
PROVIDER_ENDPOINT_MAX = 300
# Ruby's provider_setup service and its whole static import closure (model_binding for the model permission check).
# Regenerate after any change to one of these files in Ruby core: sha256 of each file, exactly as committed (LF).
PROVIDER_TRUST = {
    "ruby/__init__.py": "63ea50df5e020ac80816ea10b760d938aa0d5fbc22d341dad63a0f16caee5fb2",
    "ruby/almanac_setup.py": "d23d4d086eb0404db790f1c8b68032e042d461548f145f8082453583fabe32c0",
    "ruby/collectors/__init__.py": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
    "ruby/collectors/almanac.py": "95b1191399f86fc3cdd3a3eab4480ea24b3bf5183986eb53e97cbe2a4ffe9308",
    "ruby/collectors/base.py": "d42bba4ed4b08767e875214a4468fd1af7169d89af96f8e56ff6b46620ce3ce7",
    "ruby/collectors/bills.py": "a94257a607d6b40f97f63b1022e653b302834bd4437fbfa5ca4dae82fc4bea64",
    "ruby/collectors/config.py": "9d28f896befbc6ee5cf43449a777e3e293905c82d9bd89ea04a53d26ced3ea46",
    "ruby/collectors/http.py": "4b88af3086665230809083688dc507d8316b65d6fc0ad06dd819cd2381af7510",
    "ruby/collectors/notes.py": "143cf8e618c6eff59d2c2b76354d5034bdd576d6558361725e8383179c5656cb",
    "ruby/collectors/notes_contract.py": "a9798513f1ec19b1ed299353b10f6fd9e4014095df646810fc89b40f76e51fff",
    "ruby/collectors/notes_keep.py": "79142510a71f6297661d7957bd332c2a35a241b6917c406d3c6c1717d0ff2c12",
    "ruby/collectors/notes_obsidian.py": "1911e0dc778ef23845445487d9e233f04cc2ec7cbde4dad83116a7c12705898b",
    "ruby/collectors/weather.py": "1c93a801f0ecf5348ce164c6f0350d433067e39bc9d167198c609868b6c1937d",
    "ruby/collectors_local_setup.py": "f15896a7d8fee3c76c5585a9d551b6c60fb8cbbb331af2c51e322482d557c48f",
    "ruby/collectors_setup.py": "5de00ba8f888bb43f3afe910450a57954b400dd68cfbd62a0b1f989fc0e2ae53",
    "ruby/hermes_model.py": "7e517da5994542ef75ccd573f69da0cc499486a81afe09cabbb4f1540da67a03",
    "ruby/hold_lock.py": "45141aa152dcd3fea923b7e40f81a6040e1e8d9b63ddc5c5245bc13691efd206",
    "ruby/host_relay.py": "233344f693c6c2c46fe7f28694c934d888e361aaf404c919c4468660f5f2e343",
    "ruby/hours.py": "6c5c97834de4ea09c670e0dd435404fd92502470451329bf8888ec3c009a0e8f",
    "ruby/missions/__init__.py": "a357ffc544ad410724c9c3879e0f3deb4328a0fc80e9979d96f80a60852ef71f",
    "ruby/missions/permissions.py": "2125b8502e7f63362d1d76275147aa36c7a90de791490fed7a559719a90a3432",
    "ruby/model_binding.py": "2715c8082433a5a6f86f02d8d85224f382dd572ae71369b2dccfe250dd8a6bc2",
    "ruby/native_offers.py": "8d653e880c7d9de7c6f2b6c2e09c91c0aaeb0b98404d35f990638790ce581466",
    "ruby/notes_setup.py": "07281548d80fe52aec98d59068e4dcde5754388b83ffcc0142d7293033b36c50",
    "ruby/outbound_http.py": "b1952013155d4efcabb6a0befb0c321cd41b4a0c1c8e56990e32840e1debd989",
    "ruby/paths.py": "8a29bca7bea313fa85f0a455d00da8b240b0bff6ad9c8bdef08326bd0b155c25",
    "ruby/planning_firewall.py": "73504bc865d2be98416bec2d03f969cb41e812dabfe9080c2c4bc3ab40fc50f3",
    "ruby/provider_choices.py": "905d54282535271870297b19b9bdef5aea5853ff0037bf42f525a9a59480057c",
    "ruby/provider_setup.py": "28dc6e8e0d558e21263c542f98e61d31c082cf5d00e8092fc8f9cc4aedd42c5e",
    "ruby/schedule.py": "61e12056c7e9ebc7bce33b4e15fb61b44ada8f5a7a312305348921bfa1680467",
    "ruby/secrets.py": "962f149d4e54141fd0f5a40f8202aa567dc0feb6c04dea724a121a31325aa026",
    "ruby/store.py": "ef1a33ba346bb5a2afc1a54d26e0756c78c12f1066988880cc4126acdfccd32c",
    "ruby/win_io.py": "8bf300ad51c41cb7ea85ee920a349e285e6fea7ec58363e2c8c14c2c4c47fb2d"
}
STATUS.update({"needs_providers": 501, "provider_unavailable": 503, "provider_bad_reply": 503,
               "provider_host_error": 503, "host_unavailable": 409})

# The driver Ruby Controls writes into the snapshot beside Ruby's pinned files. It only translates: the host's
# inventory into ``provider_choices.discover`` and one op into Ruby's ``provider_setup`` call. Legacy settings are
# reported as fixed codes; their content never leaves the child.
PROVIDER_DRIVER_SOURCE = r'''"""Ruby Controls provider driver (written by dashboard/plugin_api.py into a private snapshot)."""
import json
import os
import stat
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ruby import hermes_model as hm, model_binding as mb, provider_choices as pc, provider_setup as ps  # noqa: E402

LEGACY_MAX = 262144


class _Registry:
    def __init__(self, names):
        self._names = list(names)

    def get_all_tool_names(self):
        return list(self._names)


class _Platform:
    def __init__(self, value):
        self.value = value


class _Gateway:
    def __init__(self, values):
        self._values = list(values)

    def get_connected_platforms(self):
        return [_Platform(v) for v in self._values]


def _inventory(doc):
    if doc is None:
        return None
    adapters = [pc.Adapter(a["role"], a["key"], a["binding"], frozenset(a["features"]), a["location"],
                           a.get("endpoint", ""))
                for a in doc["adapters"]]
    return pc.discover(registry=_Registry(doc["tools"]), gateway=_Gateway(doc["platforms"]),
                       model_routes=dict(doc["model_routes"]), adapters=adapters)


def _plain(path):
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except FileNotFoundError:
        return None
    except OSError:
        return b""
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return b""
        raw = os.read(fd, LEGACY_MAX + 1)
    finally:
        os.close(fd)
    return b"" if len(raw) > LEGACY_MAX else raw


def _json(raw):
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return None


def _legacy(data):
    out = {"tasks": [], "model": None}
    raw = _plain(data / "collectors.json")
    if raw is not None:
        doc = _json(raw)
        if isinstance(doc, dict):
            out["tasks"] = [s for s in ("todoist", "reminders")
                            if isinstance(doc.get(s), dict) and doc[s].get("enabled", True) is not False]
        else:
            out["tasks"] = ["unreadable"]
    raw = _plain(data / "router.json")
    if raw is not None:
        doc = _json(raw)
        client = doc.get("client", "llama.cpp") if isinstance(doc, dict) else None
        out["model"] = client if client in ("llama.cpp", "openai-local", "hermes") else "unreadable"
    return out


def _grant(data, rows, inventory, profile):
    row = rows["model"]
    if inventory is None or row["state"] != "selected":
        return None
    path = data / mb.CONSENT_FILE
    if not os.path.lexists(path):
        return "missing"
    if not profile or not os.path.lexists(str(path) + ".lock"):
        return "unverified"   # never create the lock file on a read
    try:
        consent = mb.ConsentStore(data).load(profile)
    except hm.Refused as exc:
        return {"no_choice": "missing", "consent_stale": "stale", "consent_outdated": "outdated"}.get(str(exc),
                                                                                                     "unreadable")
    except (OSError, ValueError):
        return "unreadable"
    return "granted" if consent.route == inventory["model"].get(row["selected"]) else "other_route"


def _withdraw(data):
    if not os.path.lexists(data / mb.CONSENT_FILE):
        return "none"
    try:
        return "withdrawn" if mb.ConsentStore(data).revoke() else "none"
    except (hm.Refused, OSError, ValueError):
        return "unconfirmed"


def main():
    if len(sys.argv) != 3 or sys.argv[1] != "--data-dir":
        return 2
    data = Path(sys.argv[2])
    req = json.loads(sys.stdin.read())
    try:
        inventory = _inventory(req.get("inventory"))
    except (KeyError, TypeError, ValueError):
        print(json.dumps({"ok": False, "code": "invalid_inventory"}))
        return 3
    op = req.get("op")
    try:
        if op == "inspect":
            rows = ps.inspect(data, inventory)
            out = {"ok": True, "rows": rows, "legacy": _legacy(data),
                   "grant": _grant(data, rows, inventory, (req.get("inventory") or {}).get("profile"))}
            try:
                from ruby import almanac_setup
            except (ImportError, KeyError):  # zoneinfo may be unavailable on Windows
                pass
            else:
                out["almanac"] = almanac_setup.inspect(data, rows["tasks"]["state"] != "off")
        elif op == "almanac":
            from ruby import almanac_setup
            almanac_setup.change(data, req["source"], req["enabled"], req["expected"])
            out = {"ok": True, "result": "saved"}
        elif op == "reader":
            from ruby import almanac_setup
            almanac_setup.switch_reader(data, req["reader"], req["expected"])
            out = {"ok": True, "result": "saved"}
        elif op == "select":
            got = ps.select(data, inventory, req["role"], req["key"], now=datetime.now(timezone.utc),
                            confirm_cloud=req.get("confirm_cloud"))
            out = {"ok": True, "result": got["result"]}
        elif op == "disconnect":
            got = ps.disconnect(data, req["role"])
            out = {"ok": True, "result": got["result"], "removed": got["removed"],
                   "model_permission": _withdraw(data) if req["role"] in ("model", "all") else "none"}
        else:
            print(json.dumps({"ok": False, "code": "unknown_op"}))
            return 3
    except ps.SetupError as exc:
        print(json.dumps({"ok": False, "code": exc.code}))
        return 3
    print(json.dumps(out, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
'''

_provider_host = None


def set_provider_host(fn) -> None:
    """Install (``None``: remove) the trusted in-process provider host. Only Hermes-side code in this process can call
    it; no request can. ``fn(home)`` gets the scoped profile home and returns that profile's current inventory::

        {"registry": <initialized tools.registry.ToolRegistry or None>,
         "gateway": <loaded gateway.config.GatewayConfig or None>,
         "model_routes": {route id: "local" | "cloud"},            # reviewed processing location
         "adapters": [{"role", "key", "binding", "features", "location"}, ...],   # the REVIEWED catalog
         # model adapters also carry "endpoint" (controls11): "hermes:<provider id>" or the exact http(s) URL the
         # profile configures (no user info, query or fragment); never a credential. Required for model adapters.
         "profile": <Hermes profile alias the model permission is granted for, or None>}

    It is called on every read and again before every write; an exception or a malformed answer offers nothing."""
    global _provider_host
    if fn is not None and not callable(fn):
        raise TypeError("provider host must be callable")
    _provider_host = fn


def _plabel(v) -> bool:
    return (isinstance(v, str) and 1 <= len(v) <= 80 and v[0] not in "_.-" and all(c in _PROVIDER_LABEL_CHARS for c in v))


def _pbinding(v) -> bool:
    return isinstance(v, str) and 1 <= len(v) <= 200 and v.isprintable() and v.strip() == v


def _pendpoint(v) -> bool:
    return isinstance(v, str) and 1 <= len(v) <= PROVIDER_ENDPOINT_MAX and v.isascii() and v.isprintable() \
        and PROVIDER_ENDPOINT.fullmatch(v) is not None


def _adapter_doc(a) -> dict | None:
    """One reviewed catalog entry as plain data, or ``None``. controls11 (privacy10): a model adapter must name its
    endpoint descriptor (``endpoint``, see :data:`PROVIDER_ENDPOINT`), so the alias, the binding digest, the cloud code
    and the consent all bind the same endpoint the runtime will dial; other roles never carry one."""
    get = a.get if isinstance(a, dict) else (lambda k: getattr(a, k, None))
    base = {"role", "key", "binding", "features", "location"}
    if isinstance(a, dict) and set(a) not in (base, base | {"endpoint"}):
        return None
    role, key, binding, features, location = (get(k) for k in ("role", "key", "binding", "features", "location"))
    if role not in PROVIDER_ROLES or not _plabel(key) or not _pbinding(binding) or not isinstance(location, str):
        return None
    if not isinstance(features, (list, tuple, set, frozenset)) or not 1 <= len(features) <= 8 \
            or not all(isinstance(f, str) and len(f) <= 32 for f in features):
        return None
    endpoint = get("endpoint")
    if role == "model" and not _pendpoint(endpoint):
        return None   # an unbound (or unsafe) model endpoint is never offered: nothing could be consented to
    if role != "model" and endpoint not in (None, ""):
        return None
    out = {"role": role, "key": key, "binding": binding, "features": sorted(set(features)), "location": location}
    if role == "model":
        out["endpoint"] = endpoint
    return out


def _names(values, limit=PROVIDER_NAMES_MAX) -> set | None:
    out = set()
    for v in values:
        if len(out) >= limit:
            return None
        if isinstance(v, str):
            out.add(v)
    return out


def _inventory_doc(got) -> dict | None:
    """The host's answer reduced to what Ruby's ``discover`` reads: the reviewed catalog plus, of the host's tools,
    platforms and routes, only those the catalog names. ``None`` when the answer is not usable."""
    if not isinstance(got, dict) or not set(got) <= {"registry", "gateway", "model_routes", "adapters", "profile"}:
        return None
    raw = got.get("adapters")
    if not isinstance(raw, (list, tuple)) or len(raw) > PROVIDER_ADAPTERS_MAX:
        return None
    adapters = [_adapter_doc(a) for a in raw]
    if any(a is None for a in adapters):
        return None
    want = {role: {a["binding"] for a in adapters if a["role"] == role} for role in PROVIDER_ROLES}
    reg, gw, routes, profile = got.get("registry"), got.get("gateway"), got.get("model_routes"), got.get("profile")
    tools = set()
    if reg is not None:
        tools = _names(reg.get_all_tool_names())
    platforms = set()
    if gw is not None:
        platforms = _names(getattr(p, "value", p) for p in gw.get_connected_platforms())
    if tools is None or platforms is None:
        return None
    if routes is None:
        routes = {}
    if not isinstance(routes, dict) or not all(isinstance(k, str) and v in ("local", "cloud")
                                                 for k, v in routes.items()):
        return None
    if profile is not None and not _plabel(profile):
        return None
    return {"adapters": sorted(adapters, key=lambda a: (a["role"], a["key"], a["binding"])),
            "tools": sorted(tools & want["tasks"]), "platforms": sorted(platforms & want["messages"]),
            "model_routes": {k: routes[k] for k in sorted(routes) if k in want["model"]}, "profile": profile}


def _provider_inventory(home: Path) -> tuple[dict | None, str]:
    """``(inventory, host)``: host ``supplied`` with the reduced inventory, ``unavailable`` (no host here) or
    ``error`` (the host raised or answered something unusable): both without an inventory (nothing offered).
    An in-process host from ``set_provider_host`` wins; without one, Ruby's own pinned profile host answers
    (:func:`_builtin_host`)."""
    fn = _provider_host
    if fn is None:
        return _builtin_host(home)
    try:
        doc = _inventory_doc(fn(home))
    except Exception:  # noqa: BLE001 - a failing host offers nothing; never a partial inventory
        return None, "error"
    return (doc, "supplied") if doc is not None else (None, "error")


# ---------- Ruby's own profile host (controls8): discovery without set_provider_host ----------
# No Hermes component calls ``set_provider_host``, and this package may import only ``hermes_constants``, so the
# backend cannot read Hermes' registries itself. Instead it runs Ruby's reviewed host,
# ``ruby.hermes_host.setup_inventory(home)`` (the same answer ``rubyctl providers`` and the scheduled tick use), in a
# child process: from a private snapshot of the pinned bytes below (the trusted checkout the install manifest names,
# same rules as Missions and ``PROVIDER_TRUST``), with the interpreter that runs this dashboard, the Hermes checkout
# that ``hermes_constants`` comes from, and ``HERMES_HOME`` = the request's scoped Ruby profile home. Hermes itself
# verifies that home as a live profile and reports which reviewed tools its own registry gates expose to it; nothing
# is enabled, granted, selected or written, and nothing comes from the request.
HOST_DRIVER = "rc_host.py"
HOST_TIMEOUT_S = 30.0
HOST_OUT_MAX = 65536
HOST_ENTRY = "ruby/hermes_host.py"
# The module-level import closure of ``ruby.hermes_host`` at the reviewed core (sha256 of each file, LF). Regenerate
# with every Ruby core change to one of these files, together with ``PROVIDER_TRUST``.
HOST_TRUST = {
    "ruby/__init__.py": "63ea50df5e020ac80816ea10b760d938aa0d5fbc22d341dad63a0f16caee5fb2",
    "ruby/collectors/__init__.py": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
    "ruby/collectors/base.py": "d42bba4ed4b08767e875214a4468fd1af7169d89af96f8e56ff6b46620ce3ce7",
    "ruby/collectors/config.py": "9d28f896befbc6ee5cf43449a777e3e293905c82d9bd89ea04a53d26ced3ea46",
    "ruby/hermes_host.py": "b62a458e64a173da797cda194e6f9f96d0aabe3fd4bfc65c3a5c6485236b4c90",
    "ruby/hermes_model.py": "7e517da5994542ef75ccd573f69da0cc499486a81afe09cabbb4f1540da67a03",
    "ruby/hold_lock.py": "45141aa152dcd3fea923b7e40f81a6040e1e8d9b63ddc5c5245bc13691efd206",
    "ruby/host_relay.py": "233344f693c6c2c46fe7f28694c934d888e361aaf404c919c4468660f5f2e343",
    "ruby/hours.py": "6c5c97834de4ea09c670e0dd435404fd92502470451329bf8888ec3c009a0e8f",
    "ruby/missions/__init__.py": "a357ffc544ad410724c9c3879e0f3deb4328a0fc80e9979d96f80a60852ef71f",
    "ruby/missions/permissions.py": "2125b8502e7f63362d1d76275147aa36c7a90de791490fed7a559719a90a3432",
    "ruby/model_binding.py": "2715c8082433a5a6f86f02d8d85224f382dd572ae71369b2dccfe250dd8a6bc2",
    "ruby/native_offers.py": "8d653e880c7d9de7c6f2b6c2e09c91c0aaeb0b98404d35f990638790ce581466",
    "ruby/paths.py": "8a29bca7bea313fa85f0a455d00da8b240b0bff6ad9c8bdef08326bd0b155c25",
    "ruby/planning_dates.py": "2155c0f9d7dd2ed3d0051621c2e3cd36f55cb4bffc2f71d64a4c4e7113e66e1c",
    "ruby/planning_firewall.py": "73504bc865d2be98416bec2d03f969cb41e812dabfe9080c2c4bc3ab40fc50f3",
    "ruby/provider_choices.py": "905d54282535271870297b19b9bdef5aea5853ff0037bf42f525a9a59480057c",
    "ruby/schedule.py": "61e12056c7e9ebc7bce33b4e15fb61b44ada8f5a7a312305348921bfa1680467",
    "ruby/secrets.py": "962f149d4e54141fd0f5a40f8202aa567dc0feb6c04dea724a121a31325aa026",
    "ruby/store.py": "ef1a33ba346bb5a2afc1a54d26e0756c78c12f1066988880cc4126acdfccd32c",
    "ruby/task_sources.py": "eb361afe7f3df374d154d1dd30b0a77636cd77957aa047d2ca279d3eff50efb4",
    "ruby/validate.py": "919d10e98020b10c32d4a7dbc6b6da5a97e3023dc1ed89d61ffd08c08aa0f774",
    "ruby/verbatim.py": "939655dd4f849b51647a97cf22a8bf3c52936b6ace04c6746df9caf510f089d6",
    "ruby/win_io.py": "8bf300ad51c41cb7ea85ee920a349e285e6fea7ec58363e2c8c14c2c4c47fb2d"
}
HOST_REPLY_KEYS = frozenset({"ok", "tools", "platforms", "model_routes", "adapters", "profile"})

# Written beside the pinned files in the snapshot. It only calls Ruby's ``setup_inventory`` and prints the answer as
# plain JSON (names, the catalog and the verified profile alias): no credential, account or route target exists in it.
HOST_DRIVER_SOURCE = r'''"""Ruby Controls profile host driver (written by dashboard/plugin_api.py into a private snapshot)."""
import json
import os
import sys
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))


def _fail(code):
    print(json.dumps({"ok": False, "code": code}))
    return 3


def main():
    if len(sys.argv) != 5 or sys.argv[1] != "--home" or sys.argv[3] != "--agent":
        return 2
    sys.path[0:0] = [HERE, sys.argv[4]]   # the pinned snapshot first, then the Hermes that runs the dashboard
    try:
        from ruby import hermes_host as hh
    except Exception:  # noqa: BLE001
        return _fail("host_import")
    try:
        doc = hh.setup_inventory(Path(sys.argv[2]))
    except hh.HostUnavailable as exc:
        return _fail(exc.code if isinstance(exc.code, str) and len(exc.code) <= 64 else "host_refused")
    except Exception:  # noqa: BLE001
        return _fail("host_failed")
    for name, mod in list(sys.modules.items()):   # every Ruby module came from the verified snapshot
        if name == "ruby" or name.startswith("ruby."):
            f = getattr(mod, "__file__", None)
            if not f or not os.path.abspath(f).startswith(HERE + os.sep):
                return _fail("host_mixed")
    try:
        reg, gw = doc["registry"], doc["gateway"]
        out = {"ok": True,
               "tools": sorted(reg.get_all_tool_names()) if reg is not None else [],
               "platforms": sorted(getattr(p, "value", p) for p in gw.get_connected_platforms()) if gw is not None
               else [],
               "model_routes": dict(doc["model_routes"] or {}),
               "adapters": [{"role": a.role, "key": a.key, "binding": a.binding, "features": sorted(a.features),
                             "location": a.location, **({"endpoint": a.endpoint} if a.role == "model" else {})}
                            for a in doc["adapters"]],
               "profile": doc["profile"]}
        text = json.dumps(out, sort_keys=True)
    except Exception:  # noqa: BLE001
        return _fail("host_bad_answer")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
'''


class _HostTools:
    """``get_all_tool_names`` over the child's validated names (what :func:`_inventory_doc` reads)."""

    def __init__(self, names):
        self._names = list(names)

    def get_all_tool_names(self):
        return list(self._names)


class _HostPlatforms:
    def __init__(self, values):
        self._values = list(values)

    def get_connected_platforms(self):
        return list(self._values)


def _host_agent_dir() -> str | None:
    """The Hermes checkout this dashboard runs from (located by the public ``hermes_constants`` file only), when it
    has the registry, the built-in Kanban tools and the profile API Ruby's host reads; else ``None``."""
    try:
        import hermes_constants
        repo = Path(hermes_constants.__file__).resolve().parent
    except Exception:  # noqa: BLE001
        return None
    if not all((repo / rel).is_file() for rel in ("tools/registry.py", "tools/kanban_tools.py",
                                                    "hermes_cli/profiles.py")):
        return None
    return str(repo) if _env_dir(str(repo)) else None


def _host_names(v, limit=PROVIDER_NAMES_MAX) -> bool:
    return isinstance(v, list) and len(v) <= limit and all(isinstance(x, str) and 1 <= len(x) <= 200 for x in v)


def _host_reply(out, home: Path) -> dict | None:
    """The child's answer as a ``set_provider_host`` answer, or ``None`` unless it is exactly the expected shape for
    this profile."""
    if not isinstance(out, dict) or set(out) != HOST_REPLY_KEYS or out["ok"] is not True:
        return None
    if not _host_names(out["tools"]) or not _host_names(out["platforms"]) \
            or not isinstance(out["model_routes"], dict) or not isinstance(out["adapters"], list) \
            or out["profile"] != home.name:   # Hermes' own name for this home: never another profile's
        return None
    return {"registry": _HostTools(out["tools"]), "gateway": _HostPlatforms(out["platforms"]),
            "model_routes": out["model_routes"], "adapters": out["adapters"], "profile": out["profile"]}


def _builtin_host(home: Path) -> tuple[dict | None, str]:
    """Ruby's pinned profile host in a child process. ``unavailable`` when this Hermes or Ruby has no such host (no
    recognised Hermes checkout, no install record, a Ruby without ``ruby/hermes_host.py``); ``error`` when it exists
    but is not the reviewed version, refuses this profile or answers anything unusable. Never a partial answer."""
    agent = _host_agent_dir()
    if agent is None:
        return None, "unavailable"
    files, bad = _provider_files(home, HOST_TRUST, optional=HOST_ENTRY)
    if bad in ("host_absent", "needs_providers"):
        return None, "unavailable"
    if bad:
        return None, "error"
    env = _child_env(home)
    if env is None:
        return None, "error"
    env["HERMES_DISABLE_LAZY_INSTALLS"] = "1"   # a read never installs anything
    user_home = _env_dir(os.environ.get("USERPROFILE" if _WINDOWS else "HOME"))
    if user_home:   # Hermes locates its default root from the account home, as in this dashboard process
        env["USERPROFILE" if _WINDOWS else "HOME"] = user_home
    snap = _mission_snapshot(home, {**files, HOST_DRIVER: HOST_DRIVER_SOURCE.encode("utf-8")}, prefix="rc-host-")
    if snap is None:
        return None, "error"
    argv = [_child_python(), "-I", "-B", *(["-X", "utf8"] if _WINDOWS else []), str(snap / HOST_DRIVER),
            "--home", str(home), "--agent", agent]
    try:
        p = subprocess.run(argv, input="", capture_output=True, env=env, timeout=HOST_TIMEOUT_S, cwd=str(home),
                           **_child_options())
    except (OSError, ValueError, subprocess.SubprocessError):
        return None, "error"
    finally:
        shutil.rmtree(snap, ignore_errors=True)
    if p.returncode != 0 or len(p.stdout or "") > HOST_OUT_MAX:
        return None, "error"
    try:
        out = json.loads((p.stdout or "").strip().splitlines()[-1], parse_constant=_no_constant,
                         parse_float=_finite_float)
    except (ValueError, RecursionError, IndexError):
        return None, "error"
    got = _host_reply(out, home)
    doc = _inventory_doc(got) if got is not None else None
    return (doc, "supplied") if doc is not None else (None, "error")


def _provider_files(home: Path, pins: dict | None = None, optional: str | None = None) \
        -> tuple[dict | None, str | None]:
    """``({relative path: verified bytes}, None)`` for the pinned provider files (``pins``, default
    ``PROVIDER_TRUST``) of the trusted checkout the install manifest names, else ``(None, code)``. Same rules as
    :func:`_mission_files`; reads only. ``optional``: the one pinned file whose absence means an older checkout
    without that service (``host_absent``), not a mismatch."""
    pins = PROVIDER_TRUST if pins is None else pins
    try:
        raw = _read_pinned(home / "workspace" / "manifest.json", MANIFEST_MAX)
    except FileNotFoundError:
        return None, "needs_providers"
    except OSError:
        return None, "unsafe_path"
    try:
        doc = json.loads(raw, parse_constant=_no_constant, parse_float=_finite_float)
    except (ValueError, RecursionError):
        return None, "needs_providers"
    repo = doc.get("repo") if isinstance(doc, dict) else None
    if not isinstance(repo, str) or not repo or "\0" in repo or not os.path.isabs(repo) \
            or doc.get("profile") != TARGET_PROFILE:
        return None, "needs_providers"
    root = Path(repo)
    if ".." in root.parts or home == root or home in root.parents or root in home.parents:
        return None, "unsafe_path"
    checked = set()
    st = None
    try:
        for path in (*reversed(root.parents), root):
            if not _real_dir(path.lstat()):
                return None, "unsafe_path"
        for path in (root, root / "ruby"):
            st = path.lstat()
            if not _real_dir(st) or not _owned_private(path, st):
                return None, _unsafe_code(st, False)
            checked.add(path)
    except FileNotFoundError:
        return None, "needs_providers"
    except OSError:
        return None, "unsafe_path"
    out = {}
    for rel in sorted(pins, key=lambda r: (r != optional, r)):   # the optional file first: absent = older checkout
        path = root.joinpath(*rel.split("/"))
        fst = None
        try:
            for d in reversed(path.parents):
                if d in checked or root not in d.parents:
                    continue
                dst = d.lstat()
                if not _real_dir(dst) or not _owned_private(d, dst):
                    return None, _unsafe_code(dst, False)
                checked.add(d)
            fst = path.lstat()
            body = _read_pinned(path, MISSION_FILE_MAX)
        except FileNotFoundError:
            if rel == optional:
                return None, "host_absent"
            return None, "contract_mismatch"   # the checkout is not the pinned version (or predates the service)
        except OSError:
            return None, _unsafe_code(fst, True)
        if hashlib.sha256(body).hexdigest() != pins[rel]:
            lf = body.replace(b"\r\n", b"\n")
            return None, "crlf_checkout" if lf != body and hashlib.sha256(lf).hexdigest() == pins[rel] \
                else "contract_mismatch"
        out[rel] = body
    return out, None


def _provider_call(home: Path, req: dict) -> dict:
    """Run Ruby's service once through the driver, from a private snapshot of the verified bytes."""
    files, bad = _provider_files(home)
    if bad:
        return {"ok": False, "code": bad}
    env = _child_env(home)
    if env is None:
        return {"ok": False, "code": "provider_unavailable"}
    if sys.platform == "darwin":
        user_home = _env_dir(os.environ.get("HOME"))
        if user_home:
            env["HOME"] = user_home
    snap = _mission_snapshot(home, {**files, PROVIDER_DRIVER: PROVIDER_DRIVER_SOURCE.encode("utf-8")},
                             prefix="rc-providers-")
    if snap is None:
        return {"ok": False, "code": "provider_unavailable"}
    argv = [_child_python(), "-I", "-B", *(["-X", "utf8"] if _WINDOWS else []), str(snap / PROVIDER_DRIVER),
            "--data-dir", str(home / "workspace")]
    try:
        p = subprocess.run(argv, input=json.dumps(req), capture_output=True, env=env, timeout=PROVIDER_TIMEOUT_S,
                           cwd=str(home), **_child_options())
    except (OSError, ValueError, subprocess.SubprocessError):
        return {"ok": False, "code": "provider_unavailable"}
    finally:
        shutil.rmtree(snap, ignore_errors=True)
    if len(p.stdout or "") > PROVIDER_OUT_MAX:
        return {"ok": False, "code": "provider_bad_reply"}
    try:
        out = json.loads(p.stdout, parse_constant=_no_constant, parse_float=_finite_float)
    except (ValueError, RecursionError, TypeError):
        out = None
    if p.returncode != 0:
        code = out.get("code") if isinstance(out, dict) and out.get("ok") is False else None
        return {"ok": False, "code": code if _code_ok(code) else "provider_unavailable"}
    return out if isinstance(out, dict) and out.get("ok") is True else {"ok": False, "code": "provider_bad_reply"}


def _provider_option(role: str, o) -> dict | None:
    if not isinstance(o, dict):
        return None
    cloud = o.get("location") == "cloud"
    keys = {"key", "features", "location"} | ({"disclosure", "confirm_code"} if cloud else set())
    feats = o.get("features")
    if set(o) != keys or not _plabel(o["key"]) or o["location"] not in PROVIDER_LOCATIONS[role] \
            or not isinstance(feats, list) or not feats or not all(f in PROVIDER_FEATURES[role] for f in feats):
        return None
    out = {"key": o["key"], "features": sorted(set(feats)), "location": o["location"]}
    if cloud:
        text, code = o["disclosure"], o["confirm_code"]
        if not isinstance(text, str) or not 1 <= len(text) <= PROVIDER_DISCLOSURE_MAX or not text.isprintable() \
                or not isinstance(code, str) or len(code) != 12 or not set(code) <= _HEX:
            return None
        out["disclosure"], out["confirm_code"] = text, code
    return out


def _endpoint_text(endpoint: str) -> str:
    """How an endpoint descriptor is named on the page: the same words as Ruby's ``hermes_model.endpoint_text``."""
    if endpoint.startswith("hermes:"):
        return f"Hermes' built-in endpoint for provider {endpoint.split(':', 1)[1]}"
    return endpoint


def _model_route(opt: dict, inventory: dict | None) -> dict | None:
    """controls11: a model option with the provider and endpoint it is bound to, taken from the host inventory the
    view was read with (never from Ruby's reply or the request); ``None`` when the host did not supply exactly one such
    adapter, or when a cloud disclosure names any other provider or endpoint."""
    hits = [a for a in (inventory or {}).get("adapters", ()) if a["role"] == "model" and a["key"] == opt["key"]]
    if len(hits) != 1 or hits[0]["location"] != opt["location"]:
        return None
    provider, endpoint = hits[0]["binding"], hits[0]["endpoint"]
    if opt["location"] == "cloud" and f"to provider {provider} at {_endpoint_text(endpoint)}. " not in opt["disclosure"]:
        return None
    return {**opt, "provider": provider, "endpoint": endpoint}


def _almanac_valid(a):
    if not isinstance(a, dict) or set(a) - {"reader", "builtin"} != {"availability", "sources", "revision"}:
        return False
    if a["availability"] not in ("detected", "absent", "unsupported", "custom", "unavailable"):
        return False
    if ("reader" in a) != ("builtin" in a) or ("reader" in a and (
            a["reader"] not in APPLE_READERS or a["builtin"] not in ("available", "unsupported"))):
        return False
    rev, rows = a["revision"], a["sources"]
    if rev is not None and not (isinstance(rev, str) and len(rev) == 64 and set(rev) <= _HEX):
        return False
    blocks = (None, "unavailable", "demo", "settings_invalid", "legacy_travel", "calendar_conflict",
              "tasks_conflict", "needs_calendar")
    return isinstance(rows, dict) and set(rows) == set(ALMANAC_SOURCES) and all(
        isinstance(row, dict) and set(row) == {"enabled", "block"} and type(row["enabled"]) is bool
        and row["block"] in blocks for row in rows.values())


def _provider_view(res: dict, host: str, inventory: dict | None = None) -> dict:
    """Rebuild the reply from the allowlisted fields only (Ruby's remedy text is dropped: the page has its own).
    Model options also name the provider and endpoint they are bound to (:func:`_model_route`)."""
    bad = {"ok": False, "code": "provider_bad_reply"}
    if res.get("ok") is not True:
        code = res.get("code")
        return {"ok": False, "code": code if _code_ok(code) else "provider_unavailable"}
    rows, legacy, grant = res.get("rows"), res.get("legacy"), res.get("grant")
    if not isinstance(rows, dict) or set(rows) != set(PROVIDER_ROLES) or not isinstance(legacy, dict):
        return bad
    roles = {}
    for role in PROVIDER_ROLES:
        r = rows[role]
        if not isinstance(r, dict) or not set(r) <= {"selected", "state", "options", "host", "changed", "remedy"}:
            return bad
        sel, state, options, changed = r.get("selected"), r.get("state"), r.get("options"), r.get("changed", [])
        if (sel is not None and not _plabel(sel)) or state not in PROVIDER_STATES or (sel is None) != (state == "off") \
                or not isinstance(options, list) or len(options) > PROVIDER_ADAPTERS_MAX \
                or not isinstance(changed, list) or not all(c in PROVIDER_CHANGED for c in changed):
            return bad
        opts = [_provider_option(role, o) for o in options]
        if role == "model":
            opts = [None if o is None else _model_route(o, inventory) for o in opts]
        if any(o is None for o in opts) or len({o["key"] for o in opts}) != len(opts):
            return bad
        roles[role] = {"selected": sel, "state": state, "changed": sorted(set(changed)), "options": opts}
    tasks, model = legacy.get("tasks"), legacy.get("model")
    if set(legacy) != {"tasks", "model"} or not isinstance(tasks, list) \
            or not all(t in PROVIDER_LEGACY_TASKS for t in tasks) \
            or (model is not None and model not in PROVIDER_LEGACY_MODEL):
        return bad
    if grant is not None and (grant not in PROVIDER_GRANTS or roles["model"]["state"] != "selected"):
        return bad
    view = {"ok": True, "host": host, "roles": roles, "legacy": {"tasks": sorted(set(tasks)), "model": model},
            "model_permission": grant}
    if "almanac" in res:
        if not _almanac_valid(res["almanac"]):
            return bad
        view["almanac"] = res["almanac"]
    view["fingerprint"] = hashlib.sha256(json.dumps(view, sort_keys=True).encode("utf-8")).hexdigest()
    return view


def _provider_read(home: Path) -> tuple[dict, dict | None]:
    inventory, host = _provider_inventory(home)
    res = _provider_call(home, {"op": "inspect", "inventory": inventory})
    return _provider_view(res, host, inventory), inventory


def _provider_check(doc: dict) -> tuple[str | None, dict | None, str | None]:
    op, payload = doc.get("op"), doc.get("payload")
    if not isinstance(op, str) or op not in PROVIDER_OPS:
        return None, None, "invalid:op"
    if not isinstance(payload, dict) or tuple(sorted(payload)) not in {tuple(sorted(s)) for s in PROVIDER_OPS[op]}:
        return None, None, "invalid:payload"
    if op == "almanac":
        if payload["source"] not in ALMANAC_SOURCES or type(payload["enabled"]) is not bool:
            return None, None, "invalid:payload"
        return op, payload, None
    if op == "reader":
        if payload["reader"] not in APPLE_READERS:
            return None, None, "invalid:payload"
        return op, payload, None
    if payload["role"] not in (PROVIDER_ROLES + (("all",) if op == "disconnect" else ())):
        return None, None, "invalid:role"
    if op == "select" and not _plabel(payload["key"]):
        return None, None, "invalid:key"
    code = payload.get("confirm_cloud")
    if "confirm_cloud" in payload and not (isinstance(code, str) and len(code) == 12 and set(code) <= _HEX):
        return None, None, "invalid:confirm_cloud"
    return op, payload, None


def _provider_binding(scope: dict, op: str, payload: dict, view: dict, inventory: dict | None) -> dict:
    return {"kind": "providers", "home": str(scope["home"]), "target": TARGET_PROFILE, "op": op,
            "op_sha": _mission_sha(op, payload), "view": view.get("fingerprint"),
            "inventory": hashlib.sha256(json.dumps(inventory, sort_keys=True).encode("utf-8")).hexdigest()}


def _provider_effects(view: dict, op: str, payload: dict) -> tuple[list[str] | None, str | None]:
    """Plain effects of the op against Ruby's current rows; refuses what cannot apply right now."""
    roles = view["roles"]
    if op == "reader":
        a, reader = view.get("almanac"), payload["reader"]
        if not a or not a["revision"] or "reader" not in a:
            return None, "unavailable"
        if reader == a["reader"]:
            return None, "no_change"
        ready = a["builtin"] == "available" if reader == "builtin" else a["availability"] == "detected"
        if not ready or a["availability"] == "custom":
            return None, "unavailable"
        if reader == "builtin":
            return ["Read Apple Calendar and Reminders with macOS's own calendar framework, without Almanac. Ruby "
                    "only reads; it never changes an event or reminder.",
                    "macOS must allow access first: run `rubyctl.py apple setup` once (the question names osascript). "
                    "No access is tested or granted here.",
                    "Events and reminders keep their identity, so nothing already seen looks new. Travel times still "
                    "come from Almanac if it is installed."], None
        return ["Read Apple Calendar and Reminders through Almanac again. Ruby may open Almanac in the background "
                "on future reads.",
                "Events and reminders keep their identity, so nothing already seen looks new."], None
    if op == "almanac":
        a, source, enabled = view.get("almanac"), payload["source"], payload["enabled"]
        if not a or not a["revision"]:
            return None, "unavailable"
        row = a["sources"][source]
        builtin = source != "travel" and a.get("reader") == "builtin"
        if enabled == row["enabled"]:
            return None, "no_change"
        ready = a["builtin"] == "available" if builtin else a["availability"] == "detected"
        if enabled and (row["block"] or not ready):
            return None, row["block"] or "unavailable"
        if enabled and builtin:
            detail = {"calendar": "Read Apple Calendar event times, titles, calendars, accounts and locations.",
                      "reminders": "Read open Apple Reminders, including lists, titles and due dates."}
            return [detail[source], "Ruby reads it with macOS's own calendar framework, not Almanac. macOS must "
                    "allow access: run `rubyctl.py apple setup` once. No access is tested or granted here. Ruby "
                    "uses your existing privacy and delivery settings."], None
        if enabled:
            detail = {"calendar": "Read Apple Calendar event times, titles, calendars, accounts and locations.",
                      "reminders": "Read open Apple Reminders, including lists, titles and due dates. Discard note previews.",
                      "travel": "Use Apple Maps travel times. Route locations, even for events later filtered out by Ruby, may go to Apple. No OSRM fallback."}
            return [detail[source], "Ruby may open Almanac in the background on future reads. No access is tested "
                    "or granted here. Ruby uses your existing privacy and delivery settings."], None
        reader = "Apple" if builtin else "Almanac"
        fx = [f"Stop future {reader} {source} reads in Ruby. Saved history and macOS permissions stay in place."]
        if source == "calendar" and a["sources"]["travel"]["enabled"]:
            fx.append("Also turn off travel estimates, which need Calendar.")
        return fx, None
    if op == "disconnect":
        role = payload["role"]
        names = [r for r in PROVIDER_ROLES if roles[r]["selected"] is not None and role in (r, "all")]
        if not names:
            return None, "no_change"
        fx = [f"Remove your {PROVIDER_NOUN[r]} choice \u2018{roles[r]['selected']}\u2019. Ruby does not pick another "
              "one in its place." for r in names]
        if "tasks" in names:
            fx.append("Older Reminders and Todoist sources stay on hold until explicitly re-enabled.")
        if "model" in names:
            fx.append("Ruby also withdraws its model permission, so it uses no model until you choose one and that "
                      "permission is granted again.")
        fx.append("Nothing changes in Hermes: the connection stays there, and you can choose it again later.")
        return fx, None
    role, key = payload["role"], payload["key"]
    if view["host"] != "supplied":
        return None, "host_unavailable"
    row = roles[role]
    opt = next((o for o in row["options"] if o["key"] == key), None)
    if opt is None:
        return None, "unavailable"
    if row["selected"] == key and row["state"] == "selected":
        return None, "no_change"
    if opt["location"] == "cloud":
        if "confirm_cloud" not in payload:
            return None, "confirm_cloud"
        if payload["confirm_cloud"] != opt["confirm_code"]:
            return None, "confirm_cloud_mismatch"
    elif "confirm_cloud" in payload:
        return None, "confirmation_not_applicable"
    noun = PROVIDER_NOUN[role]
    fx = [f"Use \u2018{key}\u2019 as your {noun}." if row["selected"] in (None, key)
          else f"Change your {noun} from \u2018{row['selected']}\u2019 to \u2018{key}\u2019."]
    fx.append("It may " + ", ".join(PROVIDER_FEATURE_TEXT[f] for f in opt["features"]) + ", and nothing else.")
    if opt["location"] == "local":
        fx.append(f"Requests go through Hermes to provider {opt['provider']} at {_endpoint_text(opt['endpoint'])}. "
                  "Your Hermes setup reviewed this exact endpoint as local processing.")
    elif opt["location"] == "cloud":
        fx.append(opt["disclosure"])
        fx.append(f"You confirmed this disclosure (code {opt['confirm_code']}). A different provider or endpoint behind "
                  f"\u2018{key}\u2019 needs a new confirmation; Ruby never uses another route in its place.")
    if role == "model":
        fx.append("Choosing a model does not give Ruby permission to use it. Ruby uses a model only with its model "
                  "permission for this exact provider and endpoint (label, model and daily limits), which this page "
                  "does not grant. The label is kept in Ruby only; it does not choose a Hermes account.")
    fx.append("Ruby reuses what Hermes already authorized: nothing here signs in or stores a credential. Ruby checks "
              "the account, recipient, cost and content again each time, and never switches to another "
              f"{noun} on its own.")
    return fx, None


@router.get("/providers/state")
async def providers_state():
    scope = _scope()
    out = {"ok": True, "plugin": PLUGIN, "version": VERSION, "scope": _public(scope)}
    if scope["state"] != "ruby":
        return out
    view, _ = await run_in_threadpool(_provider_read, scope["home"])
    if "almanac" in view:
        view["almanac"].pop("revision")
    out["providers"] = view
    return out


@router.post("/providers/intent")
async def providers_intent(request: Request):
    doc, err = await _body(request)
    if err:
        return _fail(err)
    scope, fail = _mission_scoped(doc)
    if fail:
        return fail
    op, payload, bad = _provider_check(doc)
    if bad:
        return _fail(bad)
    view, inventory = await run_in_threadpool(_provider_read, scope["home"])
    if not view["ok"]:
        return _fail(view["code"])
    fx, why = _provider_effects(view, op, payload)
    if why:
        return _fail(why)
    nonce = _mint(_provider_binding(scope, op, payload, view, inventory))
    return {"ok": True, "intent": nonce, "expires_in_s": INTENT_TTL_S, "op": op, "payload": payload, "effects": fx,
            "target_profile": TARGET_PROFILE}


@router.post("/providers/commit")
async def providers_commit(request: Request):
    doc, err = await _body(request)
    if err:
        return _fail(err)
    scope, fail = _mission_scoped(doc)
    if fail:
        return fail
    op, payload, bad = _provider_check(doc)
    if bad:   # nothing to bind against: the nonce is still consumed so it cannot be retried
        _redeem(doc.get("intent"), {"kind": "providers"})
        return _fail(bad)
    view, inventory = await run_in_threadpool(_provider_read, scope["home"])
    # Bound to the rows and the host inventory the review was made on: any change since is ``intent_invalid``.
    why = _redeem(doc.get("intent"), _provider_binding(scope, op, payload, view, inventory))
    if why:
        return _fail(why)
    if not view["ok"]:
        return _fail(view["code"])
    _, why = _provider_effects(view, op, payload)
    if why:
        return _fail(why)
    req = {"op": op, "inventory": inventory, **payload}
    if op in ("almanac", "reader"):
        req["expected"] = view["almanac"]
    res = await run_in_threadpool(_provider_call, scope["home"], req)
    if res.get("ok") is not True:
        code = res.get("code")
        return _fail(code if _code_ok(code) else "provider_unavailable")
    if op in ("almanac", "reader"):
        if res.get("result") != "saved":
            return _fail("provider_bad_reply")
        return {"ok": True, "op": op, **payload, "result": "saved"}
    if op == "select":
        if res.get("result") not in ("selected", "unchanged"):
            return _fail("provider_bad_reply")
        return {"ok": True, "op": op, "role": payload["role"], "key": payload["key"], "result": res["result"]}
    removed, perm = res.get("removed"), res.get("model_permission")
    if res.get("result") not in ("disconnected", "unchanged") or not isinstance(removed, list) \
            or not all(r in PROVIDER_ROLES for r in removed) or perm not in ("withdrawn", "none", "unconfirmed"):
        return _fail("provider_bad_reply")
    return {"ok": True, "op": op, "role": payload["role"], "result": res["result"], "removed": sorted(set(removed)),
            "model_permission": perm}


# ---------- Native notices (W2): one opt-in platform for Ruby's fixed generic notice ----------
# ``GET /notices`` answers Ruby's ``ruby.native_jobs.status(data)`` exactly; ``POST /notices`` runs ``select``,
# ``disconnect`` or ``resume`` and answers the refreshed status. Ruby's module decides everything (eligibility through the parent's
# ``native_targets.eligible()``, the private-channel and messages-disconnected fences, the cron job lifecycle); this
# backend only scopes the request to the Ruby profile, checks the exact body, and reads back an allowlisted view. The
# Hermes deliver token never leaves the child: a view only ever names a platform key, an opaque code and a revision.
#
# Same trust rules as ``HOST_TRUST``: Ruby's code runs only from a private snapshot of the pinned bytes below (read
# from the trusted checkout the install manifest names), beside the driver source written by this module, with the
# interpreter that runs this dashboard, the Hermes checkout ``hermes_constants`` comes from and ``HERMES_HOME`` = the
# scoped Ruby profile home. ``rubyctl notices api`` is not used: running rubyctl would mean pinning rubyctl.py and the
# import closure of every command it serves.
#
# Intent binding: no separate nonce. A ``select`` code is Ruby's opaque digest of profile, platform, target and the
# current revision, and a ``disconnect`` or ``resume`` carries that revision; both come only from an authenticated
# ``GET /notices`` and go stale on any change (Ruby starts a fresh generation on every select), so the confirmed request is bound to
# exactly what was reviewed and cannot be replayed. The driver also re-reads the status and refuses a code or revision
# that is not current (``stale_choice`` / ``stale_revision``) before Ruby's own check runs.
NOTICES_ENTRY = "ruby/native_jobs.py"
NOTICES_DRIVER = "rc_notices.py"
NOTICES_TIMEOUT_S = 30.0
NOTICES_OUT_MAX = 16384
NOTICES_OPTIONS_MAX = 32
NOTICES_STATES = ("off", "active", "paused", "changed", "unavailable", "invalid", "held")
NOTICES_STATE_FILES = ("native-notices.json", "native-notices.lock")
NOTICES_BODY = {"select": frozenset({"target_profile", "op", "platform", "code"}),
                "disconnect": frozenset({"target_profile", "op", "revision"}),
                "resume": frozenset({"target_profile", "op", "revision"})}
_NOTICE_PLATFORM = re.compile(r"[a-z][a-z0-9_]{0,31}")   # native_targets._PLATFORM: never a token, '@' or topic
_NOTICE_OPAQUE = re.compile(r"[A-Za-z0-9_-]{16,128}")    # Ruby's opaque code / revision (hex or base64url digest)
# ``ruby.native_jobs`` and ``ruby.paths`` with their whole import closure (module level and lazy ``ruby.*`` imports),
# sha256 of each file exactly as committed (LF). Empty = unpinned: every notices request is ``notices_unpinned``.
# Regenerate with every Ruby core change to one of these files.
NOTICES_TRUST: dict[str, str] = {
    "ruby/adaptive_goals.py": "f9d19891ae2e2db96b14c831d33ac6cb444c40476f05976ffc68ba2daf04361a",
    "ruby/adaptive_goals_mode.py": "449fb401f41425cb703abb16016ae734e8988a1a078f138b100ee9ba083811e4",
    "ruby/autonomy_adapters.py": "9def994ff38bffd07e18eae5b45287f9d92b4931c442e8bb96a3eef01bd49ddf",
    "ruby/autonomy_engine.py": "8e3792bbeba848f010cc5f981e006ce07b9054b78576cb00a6152bc4d7102aaf",
    "ruby/autonomy_loop.py": "3cfbde2860c4e5288b30e5d55ec0dd626de56f2c9ff81c20914472d9bc8f3d28",
    "ruby/autonomy_mode.py": "e2a6d995e2a07f749f8f5bceef1f3b4928be7032faf7a3e2457c33cf9331a5c4",
    "ruby/chat_controls.py": "bcfda7bf1ca858aed941bcedf8f2f9e5735ae6f5b23ab7c684c75e1afa9f013a",
    "ruby/checkin_mode.py": "3770d6a06c46b42b2d57eef6bdc6bed6788a4bed46c6ca043337c27df135486d",
    "ruby/glide_triage.py": "112548c0febd10c6db1339ddf1877cf2703dd2ca7a4451f951247b5334ccdccd",
    "ruby/goal_help.py": "2eb4b8e3082185c62eeddc4e06bfd9ae095944ac35c972b4333cb2dbb5356826",
    "ruby/goal_offers.py": "dff752f3df173f03af5b120fb1bff724a96689798fff51cdbba717e303aa1285",
    "ruby/research_mode.py": "04c59e3a8378b76fd7c4d5337b584dcbf98a33eceaf56e7914cb386f33080907",
    "ruby/research_worker.py": "6126507b1e7b79e064174ca6f8092584a8da385ae64c7bcd09fb47c665f0555c",
    "ruby/spaces/__init__.py": "0c7eeaa3472670d33c684542c782a371547b7bcacfe1d4393a6137b6af587b4a",
    "ruby/spaces/contract.py": "71eb643da36bbd7914043877f34f2c90e5760ce5807532ff699a039c32a4ece3",
    "ruby/spaces/handoff.py": "7179f8ddb11cab2ab8ecec76b9ca8587c8804b3ff193d62d93876c68d248959d",
    "ruby/spaces/news.py": "2a1c21285e74f0818d496f11a6676ac3ef4b42e362b32647bf56c504e4e6709b",
    "ruby/spaces/schema.py": "f341139b29110c5531491968b83759b05abced2861ea1c9a1b54c0e41d4724b4",
    "ruby/spaces/policy.py": "04958031c406a361c9c7901782d87e3501b0fc9ae7097d233fb1d1ebb01b3697",
    "ruby/spaces/refresh.py": "a6c019891a6fe6b0a8d7731009b9becc3c03a72ad56435bef7a6d637e90680ea",
    "ruby/spaces/service.py": "1adf01169d3506b1b8ed9a43b8c3f8a442aafbc7c8a4d60ffc75c4a05cc49604",
    "ruby/spaces/storage.py": "f9f2d68f41472bf387c4b23c23ecda907064bfd3351919e039fec46b07485f0a",
    "ruby/triage_mode.py": "996f7a98ede63094350a2156652787d5039e24e2888c35c9bcd5fbf714fb70f5",
    "ruby/deadline_evidence.py": "f2b88201b0a6c85b1559aec7bb1fef6d16fed3af8c7cfb0186f6a7832e784ce4",
    "ruby/schedule_evidence.py": "2139e2a49b6b41ddd5b18c5e12063f4a8141bbd746457ac168da80406307371b",
    "ruby/am_dates.py": "54fa05b47600196d564fcd3dcc884c7abe49dc3382772fdc20255a8afb3d6247",
    "ruby/am_reconcile.py": "d7d8dfae5ac83f9a746fc6e91bafc71a213fc11532413aa38265d80ea726d26a",
    "ruby/__init__.py": "63ea50df5e020ac80816ea10b760d938aa0d5fbc22d341dad63a0f16caee5fb2",
    "ruby/acting.py": "f8cda8d78c7cac7a350c4a1c57fbe4cb563d52fb391413a3e216ed3e7cdc3fb6",
    "ruby/actions.py": "4916310c84cad1c62d49f6b2f07580b8a5626f3051600058e834ad3237e5e2c4",
    "ruby/asks.py": "16f25ca535fa17d221a05f427ea0722f8734868bf96204eb5cd1d81cdabcd775",
    "ruby/backlog.py": "dd5b26ef9810a592218a0dbe84159ce9e846aded5bf921731dd4b454b471daed",
    "ruby/caps.py": "fd4e1e24d41d774e6764bd21032f5282a1bc989b7ddebd60b665d8d3e66876f0",
    "ruby/changes.py": "54914467f25012b191f891e030927fee198e1ef06504d320c03dff29b8faf332",
    "ruby/channel_adapter.py": "9c89b64b5158cef4f7a4ff2a2e257840434ae0d3a98c8ecf4bb3a94bdd5f2f02",
    "ruby/checkin_style.py": "4ad622c2f918ed8ed7234a2eea73283ec5ffa4fa53cda66f7973a0feda1f10ec",
    "ruby/collectors/__init__.py": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
    "ruby/collectors/almanac.py": "95b1191399f86fc3cdd3a3eab4480ea24b3bf5183986eb53e97cbe2a4ffe9308",
    "ruby/collectors/base.py": "d42bba4ed4b08767e875214a4468fd1af7169d89af96f8e56ff6b46620ce3ce7",
    "ruby/collectors/bills.py": "a94257a607d6b40f97f63b1022e653b302834bd4437fbfa5ca4dae82fc4bea64",
    "ruby/collectors/calendar.py": "c27a79084e9ba959a634d7eedda5b71d50ec0da8b234e6305f3cb4d9ffc8a5c9",
    "ruby/collectors/config.py": "9d28f896befbc6ee5cf43449a777e3e293905c82d9bd89ea04a53d26ced3ea46",
    "ruby/collectors/connector_tasks.py": "4811546445d4c9d7a48de831c2bd0863790cb493a78ad3858e67c7ca065abba0",
    "ruby/collectors/gmail.py": "43a5728c8ced8c6f315da9dcf4af06a105a9dcbcea2cd131667a565741fab45f",
    "ruby/collectors/google_calendar.py": "f21c0d71cc394b83678a621f0da5177d75969d38028c0d8b54af872f1dc70a10",
    "ruby/collectors/hosted_read.py": "5e32458323e553810caaa16fa166578e4085bb8e19c362c42c8d49f1b35595d9",
    "ruby/collectors/http.py": "4b88af3086665230809083688dc507d8316b65d6fc0ad06dd819cd2381af7510",
    "ruby/collectors/mail.py": "a67578d4fb836a14254ab8db6ce2316fef3af16b7884ae87ff3926c298a31dac",
    "ruby/collectors/mailbody.py": "68aa7be9b994fe81c54c3ede809d25127b2c6e3b200226e89024de29163e2e76",
    "ruby/collectors/notes.py": "143cf8e618c6eff59d2c2b76354d5034bdd576d6558361725e8383179c5656cb",
    "ruby/collectors/notes_apple.py": "4c7a374fd0438e5258c53f32dd9122a937decc978ea3c8919ca4a2bfc1bf39ac",
    "ruby/collectors/notes_obsidian.py": "1911e0dc778ef23845445487d9e233f04cc2ec7cbde4dad83116a7c12705898b",
    "ruby/collectors/reminders.py": "58e18136c39e84897e6098698aedb179bb537f81a9ce1f352f587c3d86a81b15",
    "ruby/collectors/task_adapter.py": "14a456f6dcf56749774d75f86515a094b53e843299d0060d960408f90a1f1a98",
    "ruby/collectors/todoist.py": "af75552dab9ccf94b160dffe7df3ea1b588eb725c8e06abc93c4d2e1fa061992",
    "ruby/collectors/travel.py": "1358c633b3b07701b1be0a47fe111135d31e85d02e63c2e17346f741ba46926d",
    "ruby/collectors/weather.py": "1c93a801f0ecf5348ce164c6f0350d433067e39bc9d167198c609868b6c1937d",
    "ruby/commitments.py": "08019bebf6272571685f9c7d852da8ed0fef5092186e81b49feb0fd04b68b95c",
    "ruby/controls.py": "bc9923bfa651c7036e60fee45fd3ca6cbad57e6341f3fafee03bcad37aeb5da6",
    "ruby/cooldown.py": "16b381d6b07d80e4086022ac7fc4a84fe9dd70256e1135dc38a02263caf35109",
    "ruby/dayplan/__init__.py": "4f1cc96671541e42ffe29e71079261f97fd0062b8a57ccd4318df4e998c323a2",
    "ruby/dayplan/cadence.py": "59d2c8665b050f6cdc588ae4f9047de68d0b3bea4bb114e3127f031b34c4d16d",
    "ruby/dayplan/calq.py": "d71f66bfc7509be78513368fba83c80a63a064b08031d4cb9d23f7addf9536ac",
    "ruby/dayplan/driver.py": "40503dbc685ce43ff312d7af7dad3171f81b88190a43dd1eeafc0d31ad094ed2",
    "ruby/dayplan/placer.py": "855d316aad1978bea298ae3722ba024297fa6f0b873553e0ce10de7105350cfd",
    "ruby/dayplan/replan.py": "5270548d8e1448453fbf6d1a37480e742d25399b6e02e19bf1671d21ec50d9ad",
    "ruby/dayplan/replies.py": "a06c96b8f47a11e42967efdc934ed755ddbcfddc741585f4ac105efc2721c192",
    "ruby/dayplan/schema.py": "22c100387e1c00ec904b1f3f16eae9b708b0314fdcc46a8b759b7c1867b3223b",
    "ruby/digest.py": "2f354ba86da6b6c653f1bd2b3b0bbae7413daf5c26751b20441bc4ceafd94ff6",
    "ruby/dream.py": "41c0d76940d3582ceacd65861fe76c4aa789282bd95c77f3e26a7699ac45bfb9",
    "ruby/extract.py": "9c87d90146ecaf75748eb5b598f269aa709a9911c1487c1ea79be088d007b343",
    "ruby/findings.py": "75f1e590e2ddb6208490a30c7d53734b9aac19e90ceb32ecb686930b4d6c6fca",
    "ruby/followups.py": "30ecc1349e6d7fca8bb655fe4594cb6e6c25e0272515d422eb0a7c422c32e971",
    "ruby/freshness.py": "22a928342e4189597bde6bab3cb11727a4d833e25ba2beb3cb5d0f9609c756a6",
    "ruby/goals.py": "7e5ac9cad1217dfe6e64019ad41fba35756795d02a4d81e952629e2d38e23d21",
    "ruby/google_brief.py": "89445dabb0489412da27fecb78f2878e5c704f3a7c15ca2993bd8d50c6ceed76",
    "ruby/gpulease.py": "7eac6023c5b2fca63902324227e0302ad4e20f2e5d46fd788bd7a015f70ff1eb",
    "ruby/handling.py": "61d73f0adfcfab0604c0250755e4b57f6374ba818c24c16d2e71ced0dbb3f6f5",
    "ruby/hands/__init__.py": "768a98ab973ba6d09bc1b2d57bf19c1ae943261259d67242df05168c9880ea81",
    "ruby/hands/authority.py": "e343d55dcf24e59fed3fab34f9fd08947a9d89629fdbae58f1c9a3eb831ae083",
    "ruby/hands/mission_guard.py": "bfa9bd5c239dfaed9ad3c880d6da444c1858a2e620d296f27629c3bbbbb8af33",
    "ruby/hands/protocol.py": "83335b34f8abc5e2a01daae7bc53d43be6b5078b550ee83f1c3eec4bf6802dd3",
    "ruby/hands/queue.py": "6dfaf35424808a4ecda4a89abf4e263e04abf8dfec4d8ad23c9f360fd1b81a43",
    "ruby/hands/winacl.py": "e370327f8426b9a9611801334b8787509329a81216580d2504263bc1f96d266f",
    "ruby/hermes_host.py": "b62a458e64a173da797cda194e6f9f96d0aabe3fd4bfc65c3a5c6485236b4c90",
    "ruby/hermes_model.py": "7e517da5994542ef75ccd573f69da0cc499486a81afe09cabbb4f1540da67a03",
    "ruby/hold_lock.py": "45141aa152dcd3fea923b7e40f81a6040e1e8d9b63ddc5c5245bc13691efd206",
    "ruby/host_relay.py": "233344f693c6c2c46fe7f28694c934d888e361aaf404c919c4468660f5f2e343",
    "ruby/hours.py": "6c5c97834de4ea09c670e0dd435404fd92502470451329bf8888ec3c009a0e8f",
    "ruby/ideas.py": "89e54f45a3a07f01c98af01389a5430153ac2f1105ba043f9917fe326dd64543",
    "ruby/imsgcore/__init__.py": "8a6df0ce5cd7920f5c083b5ffccb1b7453cb4a7d4c2058a6df320c0321e37aa3",
    "ruby/imsgcore/config.py": "bf506bc6855f92b19a62c132b21ede47f51d5f25404e62a99c42bf76c4d661cd",
    "ruby/imsgcore/ledger.py": "a6cb50cbdcd5e89d6b9bb5ee3b84f1992dcb9c16c443adb74d01fb85a50043e3",
    "ruby/imsgcore/outbound.py": "da0d4c80243d1145f0cc5c6895dcd9701fae9acdb7f9049bb6cc8286453f3b95",
    "ruby/imsgcore/rpc.py": "15e11326144f6e5c56ae1c29d3a463ceb95371d71616a759d1539c8ee06ecc3c",
    "ruby/intake.py": "8039eb1dbe94a223f21b389c9e717b17b72d4534e9bbd71e15eabc447216365c",
    "ruby/intensity.py": "d971452ab9dbaf05c5f64096cab2d11181691d0c6b3263a29971f3390f33c9bb",
    "ruby/issuer.py": "e9ad80133db60ce9055f8453d4dbba80ba349ba8a9f1c09cb1908e17fee9128c",
    "ruby/judge.py": "0457ff91d645610e54e4ea038f911ff680d5746a5bdbf0b729ab96592976d2bf",
    "ruby/judge_tick.py": "72f5867e51a3cca038a668974da922b4ae79686de7fa027402430777983d0f4e",
    "ruby/preview_time.py": "01c01a297151e86ea9029a283892595795d931018478e0749f3fd48db933dd34",
    "ruby/offer_text.py": "c8d920628d9e134b0cf044d3e05896edb9c778bfe340eee6fe7da99765ba5861",
    "ruby/learn.py": "01efaa3a534103d0f5ef8e04fef2006ed14308125564551604b081d75fa1a322",
    "ruby/learned.py": "37f2532b885f8cb8eb4f3687c028160f78c3346045a03de43c76bb2281ccf064",
    "ruby/local_chat.py": "867af4282ab8ebbd1b6cac3f6700db12dd4ad9164b54c866d63bff43d77cb2d5",
    "ruby/local_transport.py": "66874b0f6d4c42e0212a7359d556be963d26d81826010c5623bbaa624dc99bd9",
    "ruby/mission_bridge.py": "03f347762bfb2428adf6b87aca184774bdb4047b6a0bcc4a078dfefefb6624fd",
    "ruby/mission_issuer.py": "2ba5f63434318f61cc45555e9eef9caf23256244fa8aa3ba4a0d0fed3fa201e6",
    "ruby/missions/__init__.py": "a357ffc544ad410724c9c3879e0f3deb4328a0fc80e9979d96f80a60852ef71f",
    "ruby/missions/configuration.py": "b2c472fc95e5db59bd8dd5d144212e4acb5d002eccb1129b99dce95d4278a91d",
    "ruby/missions/permissions.py": "2125b8502e7f63362d1d76275147aa36c7a90de791490fed7a559719a90a3432",
    "ruby/missions/policy.py": "79b9fe12b29c482de1d47cdcd4aa2ef4e1fdeea45bd8d3c5c617e4ba9832a72f",
    "ruby/missions/render.py": "525fc2a6e1e586ee29d0f85e79f819939fdb9db0767277a574fe9cac1f459d2b",
    "ruby/missions/research.py": "360ee74d2a91eb6e1fb5723837cf433b0969ad0f54bb508b46735cdfd9dd087c",
    "ruby/missions/store.py": "bf79c2d03c3ea211198b60ca4ae558c73f5856e4ff664af1f5f539a3e2c7fe14",
    "ruby/missions/transport.py": "f1a5b1b73685ffa4eeaf035e47392ee19879661116307e8db205546d848994c2",
    "ruby/model_binding.py": "2715c8082433a5a6f86f02d8d85224f382dd572ae71369b2dccfe250dd8a6bc2",
    "ruby/native_jobs.py": "d855ed311ddce5ea01d08ce60b419e3f6780610cf175115fed3099c4f2c71ec2",
    "ruby/native_offers.py": "8d653e880c7d9de7c6f2b6c2e09c91c0aaeb0b98404d35f990638790ce581466",
    "ruby/native_targets.py": "307c47a3de347fbae73fe0a8cc3e724732844d2bdd574a5fdeaf9e7e393f6b02",
    "ruby/outage.py": "3edb36399443d41429b91013990292553fd42ff5490f089cdbb68996b57761e5",
    "ruby/outbound_http.py": "b1952013155d4efcabb6a0befb0c321cd41b4a0c1c8e56990e32840e1debd989",
    "ruby/outcomes.py": "78677ac58cef4708ecca6bd4cb68e0138fbc0a2e5718a5015e42036c4844afda",
    "ruby/paths.py": "8a29bca7bea313fa85f0a455d00da8b240b0bff6ad9c8bdef08326bd0b155c25",
    "ruby/patterns.py": "6dc47abf70fb0464da5eabd19fc078cbd0169dcf9e675cdcf0a6b7829a6e4c4e",
    "ruby/phone.py": "fb4e1a6a08767f19fc2b2e5a53fa33c4a7f62df41a8bcac34fc643a48a8b33ab",
    "ruby/review_epoch.py": "842fe967256840808a56f452b8b19da689f049eaf86402c1a78695817e76dd58",
    "ruby/planning_boundary.py": "64ea20bbedf9b09ec38527f72189bf06f1fbc377fde7f5d91815142b2d9599b5",
    "ruby/planning_dates.py": "2155c0f9d7dd2ed3d0051621c2e3cd36f55cb4bffc2f71d64a4c4e7113e66e1c",
    "ruby/planning_drafts.py": "c5be52c00395cc93de4d2a447d3a68569827af7c298a4392c1e0b1c6fd9a06af",
    "ruby/planning_firewall.py": "73504bc865d2be98416bec2d03f969cb41e812dabfe9080c2c4bc3ab40fc50f3",
    "ruby/planning_gaps.py": "618eaa175f8d674b91de7916a9e57b272ce5879e89bf556d931b91d01b2edca8",
    "ruby/planning_learn.py": "d870a6adabdd854bcf5aaba69a38b6a40b6a045d3c0c48833378a19263eb8e76",
    "ruby/planning_outlook.py": "0b8a2af0b77da45a93fa19f2393e17da4d0db16d704b999c29a881400d045173",
    "ruby/planning_policy.py": "70529515e930f2e6e1716e9458309db0dcd2a04c9e7d15fe404d0788075693bc",
    "ruby/planning_verify.py": "3b479f8ccd20c762b664be90055b344411ac3315fef6b9c3d75134454f331834",
    "ruby/prompt.py": "d3bcaf7da81a7052bbcb50a8e41262de1243a5a232402516e7901237bc62cd26",
    "ruby/provider_choices.py": "905d54282535271870297b19b9bdef5aea5853ff0037bf42f525a9a59480057c",
    "ruby/provider_runtime.py": "a04d3806e8a168295cd656f884efe95bd8abbfc3057426ed7bfb832ded7f5342",
    "ruby/provider_setup.py": "28dc6e8e0d558e21263c542f98e61d31c082cf5d00e8092fc8f9cc4aedd42c5e",
    "ruby/questions.py": "641eabd74e169fc9b06949a9d150232dd9b9e4350736630b1329c853933a3bc7",
    "ruby/reschedule.py": "2e6d9b144690f58d4ced1b80d9004317a1ab3887dc3869d76f62b6b2aa58e386",
    "ruby/rhythm.py": "e0143720eda24eaafa99d7db5f377fc06c12cdf3b645b295a597c3c19066980b",
    "ruby/rollup.py": "9ee2d8dc2050cbae964412a589469a67292a2227ae93e042e89e410d56a5d6e4",
    "ruby/router.py": "0093de6a32e34d53132ba51c26b4a88f19be4eb6cb71d93e187a4c8a17123415",
    "ruby/saferender.py": "745843beff66c6ecd58fc2263640e1e590f4dbe423fa95d4d018f0cf4448949d",
    "ruby/safety.py": "7a47942da128ffe103e67882240439854646681e91d1e807645a1880472ee26c",
    "ruby/scan_recovery.py": "5f702b031a5448927bf666e6986ec98cf1df9cbf8021ede66346fc19df114f5c",
    "ruby/scan_tick.py": "24fb5476f473ed2c3e93b3dad205275aab08941da4e82f50e8920be57244eb91",
    "ruby/scanner.py": "246aa5dfcdbe090e0eb758a410222dc85cd77806fc835869d8e0077b729d1760",
    "ruby/schedule.py": "61e12056c7e9ebc7bce33b4e15fb61b44ada8f5a7a312305348921bfa1680467",
    "ruby/secrets.py": "962f149d4e54141fd0f5a40f8202aa567dc0feb6c04dea724a121a31325aa026",
    "ruby/sender.py": "56781e22f7e764c80f96b6b6268039228314dd881c2b5e5b72e99bd51fab4628",
    "ruby/snapshot.py": "0cf4a0cc62dfda1fbe9285a5166abcfd731d5a519760cfa3165871382b393ebd",
    "ruby/sqlite_observer.py": "64e29d03423e9969c3276a796fd240de2388ebfd30b16fd639903717f50a63fd",
    "ruby/stable_read.py": "ecd0470d102b12c08d6a8c976921e4826093a277f72ddf55af9a886b3a2f22be",
    "ruby/steering.py": "0d8a1fc7bd449f05dccfcf34baff69f9cac9a96946c2126bd768fa6a7a6a2912",
    "ruby/store.py": "ef1a33ba346bb5a2afc1a54d26e0756c78c12f1066988880cc4126acdfccd32c",
    "ruby/support_budget.py": "8d4931b0c66d64f42293e195dfe009561d3e9f8285fc7b17c8e430863ac0fb68",
    "ruby/task_sources.py": "eb361afe7f3df374d154d1dd30b0a77636cd77957aa047d2ca279d3eff50efb4",
    "ruby/threads.py": "8ddaac092825be6651fc09c2d953066532ca08ae49c4340ab5d70af4341f2411",
    "ruby/tick.py": "102164bef87bd220582f24cb16ca28ba4a340a333e26cfe5fbcef5f70d17ce61",
    "ruby/validate.py": "919d10e98020b10c32d4a7dbc6b6da5a97e3023dc1ed89d61ffd08c08aa0f774",
    "ruby/verbatim.py": "939655dd4f849b51647a97cf22a8bf3c52936b6ace04c6746df9caf510f089d6",
    "ruby/wake.py": "170a1ecd5a3dcb67b7b207377444598d6c05819cf82da184f0bbebb0b4a5b805",
    "ruby/win_io.py": "8bf300ad51c41cb7ea85ee920a349e285e6fea7ec58363e2c8c14c2c4c47fb2d",
    "ruby/yamlcompat.py": "497162676dbe109b9a44850d8d9f0bc1cab9f9e99d3d531316b4934daae7b21b",
    "ruby/prep/__init__.py": "b6bbdb32be9ad89cae5c30e0a23c6ff5024deddb022952ce97926109f3567123",
    "ruby/prep/collect.py": "cabfe6cc963b9901d52bc62fade3366fbf9dce590fdec147b49e5cf106b998b5",
    "ruby/prep/health.py": "fd095538ed90c08647408b97cdec5075b13be0ec77e05b92039cd04dc7a17571",
    "ruby/prep/protocol.py": "cf2d57e1de35facbb55eb5674d0ca29e7c88dcae629b77fe123edb5d82d61286",
    "ruby/prep/store.py": "479ae23021ba583c8ec9bc2b578c1f406d04bc6e504c63ec2e729ec7d9eb2619",
    "ruby/suggestions.py": "1c003950d54240328faa39c2640b66290797914b8c0b436ea53614c862270fd9",
    "ruby/prep/heartbeat.py": "8b51b6c2800ebb55c6561bb4710c93d91670ab4463e4535542d8cc7d19de7c62",
    "ruby/channel_feedback.py": "b18c3a77ebf78df87b77123d5a8193d45f53f87269b74915b8ad2bac35fb8a68",
    "ruby/feedback.py": "e971e96535eb93c6e2eaca8d3066d297ab161b01a8645b8da448de46f6f95a09",
    "ruby/ticktick_mcp.py": "05142f2ecfddafe430a62ba0de65cdb59377b1b58283f758cd2fcc3a3b374766",
    "ruby/ticktick_payload.py": "ac16795daeaa0e9d3586c5e0e8b8e7c10d43538a64e6122e033e5cd2144cf267",
    "ruby/ticktick_setup.py": "a36e93cccfc3e7e94b52884ced520b881c1d54471d9a75da6dfa08da2ae67958",
    "ruby/context_input.py": "ec0eeaadef11a7a8a9a74d2230f4900026a7929d21fdd97ca5d9d0e954fffe90",
    "ruby/context_judge.py": "5ff87686108d9a40fd705b9180c72ebf9227b1462f4c13b55eb39539b3838e2d",
    "ruby/context_review.py": "263a07f73eda26d5303d02b80aa90af6048b09dbd2ed3b7cc8c566e403af9284",
    "ruby/context_store.py": "857d5ab8e8e41a955d0c58654c43eda93f872b67280f0cf8c8105a1567ccd020",
    "ruby/collectors/mail_wider.py": "7eb96a6c93eddeec498ad7a4c5f4f43267201fd4fa32ab362557dd8dabc98e36",
    "ruby/stated_deadline.py": "d6854f509fc691d17c9d010b4a2d00bbc3bf437f29ce851ba3de9e7340c1e0ff",
    "ruby/anticipate.py": "eff7e11c82dc51da7ff9e729c19ec8bdc0786eb52987669f04da57544f5989de",
    "ruby/gate.py": "0673ad76b76e4957766edcfccf75a99e8d40ea171d1d34fd6a3c7a0915745707",
    "ruby/open_items.py": "80ce9ed90e3c96a3621a5630ae885249f0fec828eeb188f7c615693a91a0de8a",
    "ruby/prep_offers.py": "c6cd8ccd068a60521a3e4f7b109ac53696cd83da955b05b790009e6871d4257a",
    "ruby/prepreview.py": "27045b4f97e4ea4713fdf852f9e992d26f2b4d607ef786b2bd4fb0d40c341c40",
    "ruby/prepstore.py": "211f1e73d1d2cdd1d11a5f1a2de625e9def202ba150798681ac899d80fa0bf48",
    "ruby/settled.py": "d72f30dfaa60faff6a78e11a8755ebc39b29152dc82598bb7463440355713f1f",
    "ruby/collectors/apple_events.py": "689bda274dce5da26f89b1645c1e2e65a776a0c5cbb703cdfb46b0b93c936dd3",
    "ruby/collectors/notes_contract.py": "a9798513f1ec19b1ed299353b10f6fd9e4014095df646810fc89b40f76e51fff",
    "ruby/channel_contract.py": "62d20474a437fefcbb6b418e299b868e60ef1607b9d804e196e54be8dba6b8cd",
    "ruby/dayplan/tasklist.py": "8e8850e1c560806e7875d55eb954248b8e4701c7435236de49164bf9a74901e4",
    "ruby/hands/reminders.py": "ff7c73832194615dc58cedfc436ff1426647591ca08b26ccfbef1563c74c0c3b",
    "ruby/hermes_channels.py": "b9137b9bdc767327a94aa51372cb04198f21b805f4e5bb03d5c7af1d6f9cebc4",
    "ruby/relay_assistant.py": "af46a7cf31d87dd522439de212da15442822c05b690f15e9f6594f9f80b4d7e7",
    "ruby/task_changes.py": "7e56e8e7697ca01c2a94c10af576f6b5219947b7404f92202f1447ea19114af1",
    "ruby/task_contract.py": "c0a1bcfa98ef853af8125458062a4a1b0c613357fd7367f29b9c9ef41308b8ad",
    "ruby/work_channel_setup.py": "3f43f5bef44668aaf4f419f7f42125edfe8ee9d242b195204a0083c5114f9241",
    "ruby/work_channels.py": "04327320b4e5fe6a18aaf612c67fdea6493ff6880ce182ad5a08d7407cdcd228",
}
STATUS.update({"notices_unpinned": 503, "needs_notices": 501, "notices_unavailable": 503, "notices_bad_reply": 503,
               "notices_failed": 503, "notices_import": 503, "notices_mixed": 503, "refresh_failed": 503,
               "stale_choice": 409})

# Written beside the pinned files in the snapshot. Prints exactly one JSON line: the status dict or {"error": code}.
NOTICES_DRIVER_SOURCE = r'''"""Ruby Controls notices driver (written by dashboard/plugin_api.py into a private snapshot)."""
import json
import os
import re
import sys
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
CODE = re.compile(r"[a-z][a-z0-9_]{0,63}")


def _error(code):
    print(json.dumps({"error": code}))
    return 3


def _mixed(agent):
    for name, mod in list(sys.modules.items()):   # every Ruby module came from the verified snapshot
        if name == "ruby" or name.startswith("ruby."):
            f = getattr(mod, "__file__", None)
            if not f or not os.path.abspath(f).startswith(HERE + os.sep):
                return True
    hc = sys.modules.get("hermes_constants")
    return hc is None or Path(hc.__file__).resolve().parent != Path(agent).resolve()


def _offered(st, platform, code):
    opts = st.get("options") if isinstance(st, dict) else None
    return isinstance(opts, list) and {"platform": platform, "code": code} in opts


def _refusal(exc):
    code = exc.args[0] if exc.args else None
    return code if isinstance(code, str) and CODE.fullmatch(code) else "notices_refused"


def main():
    if len(sys.argv) != 5 or sys.argv[1] != "--home" or sys.argv[3] != "--agent":
        return 2
    home, agent = Path(sys.argv[2]), sys.argv[4]
    sys.path[0:0] = [HERE, agent]   # the pinned snapshot first, then the Hermes that runs the dashboard
    raw = sys.stdin.read(4097)
    try:
        req = json.loads(raw) if len(raw) <= 4096 else None
    except ValueError:
        req = None
    if not isinstance(req, dict):
        return _error("bad_request")
    try:
        import hermes_constants
        from ruby import native_jobs as nj, paths
    except Exception:  # noqa: BLE001
        return _error("notices_import")
    if _mixed(agent):
        return _error("notices_mixed")
    try:   # the verified profile: Hermes' own home and Ruby's own data dir for it, never a path from the request
        data = paths.data_dir()
        if Path(hermes_constants.get_hermes_home()) != home or data != home / "workspace":
            return _error("wrong_profile")
    except Exception:  # noqa: BLE001
        return _error("wrong_profile")
    op = req.get("op")
    try:
        if op == "select":
            if not _offered(nj.status(data), req.get("platform"), req.get("code")):
                return _error("stale_choice")
            nj.select(data, req["platform"], req["code"])
        elif op in ("disconnect", "resume"):
            st = nj.status(data)
            if not isinstance(st, dict) or st.get("revision") != req.get("revision"):
                return _error("stale_revision")
            (nj.disconnect if op == "disconnect" else nj.resume)(data, req["revision"])
        elif op != "status":
            return _error("unknown_op")
    except ValueError as exc:
        return _error(_refusal(exc))
    except Exception:  # noqa: BLE001
        return _error("notices_failed")
    try:
        text = json.dumps(nj.status(data), sort_keys=True)
    except ValueError as exc:
        return _error(_refusal(exc))
    except Exception:  # noqa: BLE001
        return _error("notices_failed" if op == "status" else "refresh_failed")
    if _mixed(agent):
        return _error("notices_mixed")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
'''


def _notices_agent_dir() -> str | None:
    """The Hermes checkout this dashboard runs from (by the public ``hermes_constants`` file only), when it has the
    cron store and delivery-target API Ruby's notice lifecycle uses; else ``None``."""
    try:
        import hermes_constants
        repo = Path(hermes_constants.__file__).resolve().parent
    except Exception:  # noqa: BLE001
        return None
    if not all((repo / rel).is_file() for rel in ("cron/jobs.py", "cron/scheduler_delivery.py")):
        return None
    return str(repo) if _env_dir(str(repo)) else None


def _notices_state_ok(home: Path) -> bool:
    """Ruby's notices state and lock: each absent or a plain single-link file (lstat only; nothing opened)."""
    for name in NOTICES_STATE_FILES:
        try:
            if not _single_file(home / "workspace" / name):
                return False
        except FileNotFoundError:
            continue
        except OSError:
            return False
    return True


def _notices_view(st) -> dict | None:
    """Ruby's status rebuilt from the contract fields only, or ``None`` unless it is exactly the contract shape:
    ``{"state", "selected", "options": [{"platform", "code"}], "revision"}``."""
    if not isinstance(st, dict) or set(st) != {"state", "selected", "options", "revision"}:
        return None
    state, sel, opts, rev = st["state"], st["selected"], st["options"], st["revision"]
    if state not in NOTICES_STATES or not isinstance(sel, str) or (sel and not _NOTICE_PLATFORM.fullmatch(sel)):
        return None
    if (state == "off" and sel) or (state in ("active", "paused", "changed") and not sel):
        return None
    if not isinstance(rev, str) or not _NOTICE_OPAQUE.fullmatch(rev):
        return None
    if not isinstance(opts, list) or len(opts) > NOTICES_OPTIONS_MAX:
        return None
    out = []
    for o in opts:
        if not isinstance(o, dict) or set(o) != {"platform", "code"} or not isinstance(o["platform"], str) \
                or not _NOTICE_PLATFORM.fullmatch(o["platform"]) or not isinstance(o["code"], str) \
                or not _NOTICE_OPAQUE.fullmatch(o["code"]):
            return None
        out.append({"platform": o["platform"], "code": o["code"]})
    if len({o["platform"] for o in out}) != len(out) or len({o["code"] for o in out}) != len(out):
        return None
    return {"state": state, "selected": sel, "options": out, "revision": rev}


def _notices_call(home: Path, req: dict) -> dict:
    """Run Ruby's ``native_jobs`` once through the driver from a private snapshot of the verified bytes:
    ``{"ok": True, "status": view}`` or ``{"ok": False, "code": fixed code}``."""
    if not NOTICES_TRUST:
        return {"ok": False, "code": "notices_unpinned"}
    files, bad = _provider_files(home, NOTICES_TRUST, optional=NOTICES_ENTRY)
    if bad:
        return {"ok": False, "code": "needs_notices" if bad in ("host_absent", "needs_providers") else bad}
    agent = _notices_agent_dir()
    env = _child_env(home)
    if agent is None or env is None:
        return {"ok": False, "code": "notices_unavailable"}
    env["HERMES_DISABLE_LAZY_INSTALLS"] = "1"
    user_home = _env_dir(os.environ.get("USERPROFILE" if _WINDOWS else "HOME"))
    if user_home:   # Hermes locates its default root from the account home, as in this dashboard process
        env["USERPROFILE" if _WINDOWS else "HOME"] = user_home
    snap = _mission_snapshot(home, {**files, NOTICES_DRIVER: NOTICES_DRIVER_SOURCE.encode("utf-8")},
                             prefix="rc-notices-")
    if snap is None:
        return {"ok": False, "code": "notices_unavailable"}
    argv = [_child_python(), "-I", "-B", *(["-X", "utf8"] if _WINDOWS else []), str(snap / NOTICES_DRIVER),
            "--home", str(home), "--agent", agent]
    try:
        p = subprocess.run(argv, input=json.dumps(req), capture_output=True, env=env, timeout=NOTICES_TIMEOUT_S,
                           cwd=str(home), **_child_options())
    except (OSError, ValueError, subprocess.SubprocessError):
        return {"ok": False, "code": "notices_unavailable"}
    finally:
        shutil.rmtree(snap, ignore_errors=True)
    if len(p.stdout or "") > NOTICES_OUT_MAX:
        return {"ok": False, "code": "notices_bad_reply"}
    try:
        out = json.loads(p.stdout, parse_constant=_no_constant, parse_float=_finite_float)
    except (ValueError, RecursionError, TypeError):
        out = None
    if p.returncode != 0:
        code = out.get("error") if isinstance(out, dict) and set(out) == {"error"} else None
        return {"ok": False, "code": code if _code_ok(code) else "notices_unavailable"}
    view = _notices_view(out)
    return {"ok": True, "status": view} if view is not None else {"ok": False, "code": "notices_bad_reply"}


def _notices_scope_fail(scope: dict) -> JSONResponse | None:
    if scope["state"] != "ruby":
        return _fail(scope["state"])
    return None if _notices_state_ok(scope["home"]) else _fail("unsafe_path")


def _notices_check(doc: dict) -> tuple[dict | None, str | None]:
    """``(request for the driver, None)`` for exactly one of the three mutation bodies, else ``(None, code)``."""
    op = doc.get("op")
    if not isinstance(op, str) or op not in NOTICES_BODY:
        return None, "invalid:op"
    if set(doc) != NOTICES_BODY[op]:
        return None, "invalid:payload"
    if op == "select":
        platform, code = doc["platform"], doc["code"]
        if not isinstance(platform, str) or not _NOTICE_PLATFORM.fullmatch(platform):
            return None, "invalid:platform"
        if not isinstance(code, str) or not _NOTICE_OPAQUE.fullmatch(code):
            return None, "invalid:code"
        return {"op": op, "platform": platform, "code": code}, None
    rev = doc["revision"]
    if not isinstance(rev, str) or not _NOTICE_OPAQUE.fullmatch(rev):
        return None, "invalid:revision"
    return {"op": op, "revision": rev}, None


@router.get("/notices")
async def notices_state():
    scope = _scope()
    fail = _notices_scope_fail(scope)
    if fail:
        return fail
    res = await run_in_threadpool(_notices_call, scope["home"], {"op": "status"})
    return res["status"] if res["ok"] else _fail(res["code"])


@router.post("/notices")
async def notices_change(request: Request):
    doc, err = await _body(request)
    if err:
        return _fail(err)
    scope = _scope()
    bad = _target_ok(scope, doc)
    if bad:
        return _fail(bad)
    fail = _notices_scope_fail(scope)
    if fail:
        return fail
    req, bad = _notices_check(doc)
    if bad:
        return _fail(bad)
    res = await run_in_threadpool(_notices_call, scope["home"], req)
    return res["status"] if res["ok"] else _fail(res["code"])


# Output history is only loaded on an explicit visit. One short-lived, single-use
# row reference per displayed item. No output text kept in the dashboard worker.
_OUTPUT_ENTRY = "ruby/output_feedback.py"
_OUTPUT_PIN = "a418868121af4378a20820aeffc3596fa3d59c366e13170425fcd2e90aedb511"
_OUTPUT_DRIVER = """
import json, os, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from ruby.output_feedback import command
print(json.dumps(command(Path(os.environ['HERMES_HOME']) / 'workspace', **json.load(sys.stdin))))
"""
_output_rows = {}


def _output_call(home, req):
    files, bad = _provider_files(home, {**NOTICES_TRUST, _OUTPUT_ENTRY: _OUTPUT_PIN}, optional=_OUTPUT_ENTRY)
    env = _child_env(home)
    if bad or not files or env is None:
        return None
    snap = _mission_snapshot(home, {**files, "outputs.py": _OUTPUT_DRIVER.encode()}, prefix="rc-outputs-")
    if snap is None:
        return None
    try:
        result = subprocess.run([_child_python(), "-I", "-B", str(snap / "outputs.py")], input=json.dumps(req),
                                capture_output=True, env=env, timeout=10, cwd=str(home), **_child_options())
        if result.returncode or len(result.stdout) > 2100000:
            return None
        return json.loads(result.stdout)
    except (OSError, ValueError, RecursionError, subprocess.SubprocessError):
        return None
    finally:
        shutil.rmtree(snap, ignore_errors=True)


def _output_key(value):
    return isinstance(value, str) and re.fullmatch(r"[srdpfmbaz]:[1-9][0-9]{0,18}", value) is not None


def _output_page(home, doc):
    if (not isinstance(doc, dict) or set(doc) != {"items", "next"} or not isinstance(doc["items"], list)
            or len(doc["items"]) > 20 or not _output_cursor(doc["next"])):
        return False
    for item in doc["items"]:
        if (not isinstance(item, dict) or set(item) != {"at","kind","state","text","key","revision","rating"}
                or not _output_key(item["key"]) or not _watch_ref(item["revision"])
                or item["state"] not in ("confirmed", "unconfirmed")
                or item["kind"] not in ("suggestion", "digest", "brief", "midday", "wrap", "checkin", "followup", "reminder", "reset")
                or item["rating"] not in (None, "useful", "not_useful")
                or not isinstance(item["at"], str) or not re.fullmatch(r"[0-9T:+.-]{19,35}", item["at"])
                or item["text"] is not None and (not isinstance(item["text"], str) or len(item["text"]) > 8000)):
            return False
    with _lock:
        now = time.monotonic()
        for token in list(_output_rows):
            if _output_rows[token][0] <= now:
                del _output_rows[token]
        for item in doc["items"]:
            while len(_output_rows) >= 512:
                del _output_rows[next(iter(_output_rows))]
            token = secrets.token_hex(32)
            _output_rows[token] = (now+INTENT_TTL_S, _worker, home, item["key"], item["revision"])
            item["revision"] = token
    return True


def _output_cursor(value):
    return value is None or isinstance(value, str) and re.fullmatch(r"[0-9T:+.-]{19,35}\|[srdpfmbaz]:[1-9][0-9]{0,18}", value)


@router.post("/output-feedback")
async def output_feedback(request: Request):
    doc, err = await _body(request)
    if err:
        return _fail(err)
    scope = _scope()
    bad = _target_ok(scope, doc)
    if bad:
        return _fail(bad)
    home = scope["home"]
    req = dict(doc)
    del req["target_profile"]
    if req.get("op") == "list" and set(req) == {"op","before"} and _output_cursor(req["before"]):
        page = await run_in_threadpool(_output_call, home, req)
        if _output_page(home, page):
            return JSONResponse(page, headers={"Cache-Control":"no-store"})
        return _fail("feedback_unavailable")
    if (set(req) != {"op","key","revision","rating"} or req["op"] != "rate" or not _output_key(req["key"])
            or req["rating"] not in ("useful","not_useful") or not _watch_ref(req["revision"])):
        return _fail("invalid:payload")
    with _lock:
        saved = _output_rows.pop(req["revision"], None)
    if not saved or saved[0] <= time.monotonic() or saved[1:4] != (_worker, home, req["key"]):
        return _fail("intent_invalid")
    req["revision"] = saved[4]
    result = await run_in_threadpool(_output_call, home, req)
    if result != {"saved": True}:
        return _fail("feedback_unavailable")
    return {"saved": True}


# Offline developer preview. Independent snapshots: never load the other engine.
PERSONAL_PREVIEW_TRUST = {
    "ruby/__init__.py": "63ea50df5e020ac80816ea10b760d938aa0d5fbc22d341dad63a0f16caee5fb2",
    "ruby/preview_controls.py": "7bad7a1105fc6fd938458b070ea60b247eeb0041a76e7eb88b89187512fde5ca",
    "ruby/win_io.py": "8bf300ad51c41cb7ea85ee920a349e285e6fea7ec58363e2c8c14c2c4c47fb2d",
    "ruby/missions/__init__.py": "a357ffc544ad410724c9c3879e0f3deb4328a0fc80e9979d96f80a60852ef71f",
    "ruby/missions/permissions.py": "2125b8502e7f63362d1d76275147aa36c7a90de791490fed7a559719a90a3432",
    "ruby/personal.py": "c2167e294a20265869afec53e63d5c65df1d3676a0b1ee8d6ece8944a85257b5",
}
COMMUNITY_PREVIEW_TRUST = {
    "ruby/__init__.py": "63ea50df5e020ac80816ea10b760d938aa0d5fbc22d341dad63a0f16caee5fb2",
    "ruby/preview_controls.py": "7bad7a1105fc6fd938458b070ea60b247eeb0041a76e7eb88b89187512fde5ca",
    "ruby/win_io.py": "8bf300ad51c41cb7ea85ee920a349e285e6fea7ec58363e2c8c14c2c4c47fb2d",
    "ruby/missions/__init__.py": "a357ffc544ad410724c9c3879e0f3deb4328a0fc80e9979d96f80a60852ef71f",
    "ruby/missions/permissions.py": "2125b8502e7f63362d1d76275147aa36c7a90de791490fed7a559719a90a3432",
    "ruby/community.py": "d5d1b1050d2cc0b01791d53dca6e4043af9b6bc926559ea69738f6176710c880",
}
_PREVIEW_DRIVER = """
import json, os, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from ruby.preview_controls import command
try:
    reply = command(os.environ['RUBY_OFFLINE_PREVIEW_ROOT'], os.environ['HERMES_HOME'], **json.load(sys.stdin))
    print(json.dumps(reply, allow_nan=False))
except Exception:
    sys.exit(1)
"""


def _preview_json(text):
    def unique(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("duplicate")
        return result

    doc = json.loads(text, parse_constant=_no_constant, parse_float=_finite_float, object_pairs_hook=unique)
    if not isinstance(doc, dict) or not _bounded_json_depth(doc):
        raise ValueError("object")
    json.dumps(doc, ensure_ascii=False).encode("utf8")  # no lone surrogates
    return doc


def _preview_root():
    # Refuse before ordinary scope resolution can inspect an installed workspace.
    raw = os.environ.get("RUBY_OFFLINE_PREVIEW_ROOT", "")
    root = Path(raw)
    if (not root.is_absolute() or root.name in (".hermes", "profiles", "") or ".." in root.parts
            or os.environ.get("RC_SYNTH_ROOT") != raw or os.environ.get("RUBY_NO_NETWORK") != "1"
            or os.environ.get("RUBY_MODE", "shadow") != "shadow"
            or os.environ.get("HOME") != str(root / "home")
            or os.environ.get("HERMES_HOME") != str(root / "profiles" / TARGET_PROFILE)):
        return None
    from hermes_constants import get_hermes_home
    home = Path(get_hermes_home())
    return root if home == root / "profiles" / TARGET_PROFILE else None


def _preview_reply(reply, feature, op):
    if reply.get("ok") is False and set(reply) == {"ok", "error"} and reply["error"] in ("stale", "invalid"):
        return reply
    if (set(reply) != {"ok", "revision", "result"} or reply["ok"] is not True
            or not _watch_ref(reply["revision"]) or not isinstance(reply["result"], dict)):
        return None
    schema = ({"preferences": list, "can_undo": bool} if feature == "personal" else
              {"catalog": list, "installed": list, "activity": list})
    schema = {
        "preview": {"package": dict, "review": str, "permissions": list, "added": list, "action": str},
        "export": {"package": dict}, "simulate": {"facts": list, "grants": list, "findings": list},
        "propose": {"rule": str, "summary": str, "threshold_cents": (int, type(None))},
    }.get(op, schema)
    result = reply["result"]
    if result.keys() == schema.keys() and all(isinstance(result[k], t) for k, t in schema.items()):
        return reply
    return None


def _preview_call(root, home, doc):
    feature = doc["feature"]
    pins = PERSONAL_PREVIEW_TRUST if feature == "personal" else COMMUNITY_PREVIEW_TRUST
    if not pins:
        return None
    files, bad = _provider_files(home, pins, optional="ruby/" + feature + ".py")
    env = _child_env(home)
    if bad or not files or env is None:
        return None
    env["RUBY_OFFLINE_PREVIEW_ROOT"] = str(root)
    snap = _mission_snapshot(home, {**files, "driver.py": _PREVIEW_DRIVER.encode()}, prefix="rc-preview-")
    if snap is None:
        return None
    try:
        p = subprocess.run([_child_python(), "-I", "-B", "-S", str(snap / "driver.py")],
                           input=json.dumps(doc), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                           cwd=str(snap), env=env, timeout=8, **_child_options())
        if not p.returncode and len(p.stdout) <= 262145 and _preview_root() == root:
            return _preview_reply(_preview_json(p.stdout), feature, doc["request"]["op"])
    except (OSError, ValueError, RecursionError, subprocess.SubprocessError):
        return None
    finally:
        shutil.rmtree(snap, ignore_errors=True)
    return None


async def _preview_change(doc):
    unavailable = {"ok": False, "error": "unavailable"}
    invalid = {"ok": False, "error": "invalid"}
    root = _preview_root()
    if root is None:
        return unavailable
    if set(doc) != {"target_profile", "feature", "revision", "request"}:
        return invalid
    scope = _scope()
    if _target_ok(scope, doc) or scope["home"] != root / "profiles" / TARGET_PROFILE:
        return unavailable
    feature, rev, req = doc["feature"], doc["revision"], doc["request"]
    if (feature not in ("personal", "community") or not isinstance(req, dict)
            or not isinstance(req.get("op"), str) or "grants" in req or "facts" in req
            or (rev != "" if req["op"] == "state" else not _watch_ref(rev))):
        return invalid
    if req["op"] == "preview":
        if feature != "community" or set(req) != {"op", "raw"} or not isinstance(req["raw"], str):
            return invalid
        try:
            doc["request"] = {"op": "preview", "package": _preview_json(req["raw"])}
        except (ValueError, RecursionError):
            return invalid
    del doc["target_profile"]
    return await run_in_threadpool(_preview_call, root, scope["home"], doc) or unavailable


# Practice has its own complete stdlib-only closure. No agent imports, provider pins or mission trust fallback.
WATCH_TRUST = {
    "ruby/__init__.py": "63ea50df5e020ac80816ea10b760d938aa0d5fbc22d341dad63a0f16caee5fb2",
    "ruby/responsibilities.py": "09d3850afe5e4b6530bb0db3ecaaf2ddaabc0b41eb566a5298cb452237f448c3",
    "ruby/watch_health.py": "bf5d814b54af86f4c49ba782f974bf5590c4fb8d3554c85030279ab4ff35d71d",
    "ruby/watch_controls.py": "bb9ef2a5b94a5569364c42dcaded96042f1fb1b62ca7f7fc369ffe910c0c3bbf",
}
_WATCH_DRIVER = """
import json, os, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from ruby.watch_controls import command
print(json.dumps(command(Path(os.environ['HERMES_HOME']) / 'workspace', **json.load(sys.stdin))))
"""


def _watch_ref(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _watch_view(doc):
    if (not isinstance(doc, dict) or set(doc) != {"state", "grant", "watches"}
            or doc["state"] not in ("off", "on", "paused", "revoked") or not _watch_ref(doc["grant"])
            or not isinstance(doc["watches"], list) or len(doc["watches"]) > 128
            or doc["state"] in ("off", "revoked") and doc["watches"]):
        return None
    for row in doc["watches"]:
        if (not isinstance(row, dict) or set(row) != {"token", "evidence", "checked_at", "next_check", "deadline"}
                or not _watch_ref(row["token"]) or not _watch_ref(row["evidence"])
                or not all(type(row[k]) is int for k in ("checked_at", "next_check", "deadline"))
                or not 0 <= row["checked_at"] <= row["next_check"] < row["deadline"] <= 253402300799):
            return None
    return doc


def _watch_call(home, req):
    if not WATCH_TRUST:
        return None
    files, bad = _provider_files(home, WATCH_TRUST, optional="ruby/watch_controls.py")
    env = _child_env(home)
    if bad or not files or env is None:
        return None
    snap = _mission_snapshot(home, {**files, "practice.py": _WATCH_DRIVER.encode()}, prefix="rc-practice-")
    if snap is None:
        return None
    try:
        p = subprocess.run([_child_python(), "-I", "-B", str(snap / "practice.py")], input=json.dumps(req),
                           capture_output=True, env=env, timeout=8, cwd=str(home), **_child_options())
        if not p.returncode and len(p.stdout) <= 65536:
            return _watch_view(json.loads(p.stdout))
    except (OSError, ValueError, RecursionError, subprocess.SubprocessError):
        return None
    finally:
        shutil.rmtree(snap, ignore_errors=True)
    return None


@router.get("/practice")
async def practice_state():
    scope = _scope()
    if scope["state"] != "ruby":
        return _fail(scope["state"])
    return await run_in_threadpool(_watch_call, scope["home"], {"op": "inspect"}) or _fail("practice_unavailable")


@router.post("/practice")
async def practice_change(request: Request):
    doc, err = await _body(request)
    if err:
        return _fail(err)
    scope = _scope()
    bad = _target_ok(scope, doc)
    if bad:
        return _fail(bad)
    op = doc.get("op")
    fields = {"target_profile", "op", "grant"}
    if op in ("correct", "forget"):
        fields.add("token")
        if not _watch_ref(doc.get("token")):
            return _fail("invalid:token")
    elif op not in ("opt-in", "pause", "revoke"):
        return _fail("invalid:op")
    if set(doc) != fields or not _watch_ref(doc.get("grant")):
        return _fail("invalid:payload")
    del doc["target_profile"]
    return await run_in_threadpool(_watch_call, scope["home"], doc) or _fail("practice_unavailable")


# Quote comparisons (Ruby's docs/design/assignments-v1.md). Its own stdlib-only closure, one process per request; Ruby
# validates every field and keeps the state. ``assignments_unavailable`` on a POST means the outcome is not known.
ASSIGNMENTS_TRUST = {
    "ruby/__init__.py": "63ea50df5e020ac80816ea10b760d938aa0d5fbc22d341dad63a0f16caee5fb2",
    "ruby/assignments/__init__.py": "a35fc90af3fb56fb977378bfaad6d2a0bb6fdd544f331f185551b64c356367a4",
    "ruby/assignments/lifecycle.py": "e3831c0037f354aaf3d2fcaf19e6f85e39c2a2dc398361e3d4afcb5cea107c30",
}
ASSIGNMENTS_OPS = ("create", "start", "answer", "revise", "pause", "close", "cancel")
STATUS.update({"needs_assignments": 501, "assignments_unavailable": 503})
_ASSIGNMENTS_DRIVER = """
import json, os, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from ruby.assignments.lifecycle import command
print(json.dumps(command(Path(os.environ['HERMES_HOME']) / 'workspace', json.load(sys.stdin))))
"""


def _assignments_call(home, req):
    files, bad = _provider_files(home, ASSIGNMENTS_TRUST, optional="ruby/assignments/lifecycle.py")
    if bad:
        return {"ok": False, "code": "needs_assignments" if bad in ("host_absent", "needs_providers") else bad}
    failed = {"ok": False, "code": "assignments_unavailable"}
    env = _child_env(home)
    if env is None:
        return failed
    snap = _mission_snapshot(home, {**files, "assignments.py": _ASSIGNMENTS_DRIVER.encode()}, prefix="rc-assignments-")
    if snap is None:
        return failed
    try:
        p = subprocess.run([_child_python(), "-I", "-B", str(snap / "assignments.py")], input=json.dumps(req),
                           capture_output=True, env=env, timeout=15, cwd=str(home), **_child_options())
        doc = json.loads(p.stdout) if p.returncode == 0 else None
    except (OSError, ValueError, RecursionError, subprocess.SubprocessError):
        return failed
    finally:
        shutil.rmtree(snap, ignore_errors=True)
    if isinstance(doc, dict) and (doc.get("ok") is True and isinstance(doc.get("items"), list)
                                  or doc.get("ok") is False and _code_ok(doc.get("code"))):
        return doc
    return failed


@router.get("/assignments")
async def assignments_state():
    scope = _scope()
    if scope["state"] != "ruby":
        return _fail(scope["state"])
    res = await run_in_threadpool(_assignments_call, scope["home"], {"op": "list"})
    return res if res["ok"] else _fail(res["code"])


@router.post("/assignments")
async def assignments_change(request: Request):
    doc, err = await _body(request)
    if err:
        return _fail(err)
    scope = _scope()
    bad = _target_ok(scope, doc)
    if bad:
        return _fail(bad)
    if doc.get("op") not in ASSIGNMENTS_OPS:
        return _fail("invalid:op")
    del doc["target_profile"]
    res = await run_in_threadpool(_assignments_call, scope["home"], doc)
    return res if res["ok"] else _fail(res["code"])


# TickTick is a separate, exclusive task reader. Never probe MCP here.
# Pin ruby/ticktick_setup.py and the Ruby files it imports, except ruby/feedback.py and ruby/channel_feedback.py: only
# ruby/host_relay.py imports those, inside its handler for relayed replies, which status and apply never reach. An import
# of an unpinned file fails, and the page reports unavailable. Empty means unavailable.
TICKTICK_TRUST = {
    "ruby/deadline_evidence.py": "f2b88201b0a6c85b1559aec7bb1fef6d16fed3af8c7cfb0186f6a7832e784ce4",
    "ruby/schedule_evidence.py": "2139e2a49b6b41ddd5b18c5e12063f4a8141bbd746457ac168da80406307371b",
    "ruby/__init__.py": "63ea50df5e020ac80816ea10b760d938aa0d5fbc22d341dad63a0f16caee5fb2",
    "ruby/acting.py": "f8cda8d78c7cac7a350c4a1c57fbe4cb563d52fb391413a3e216ed3e7cdc3fb6",
    "ruby/actions.py": "4916310c84cad1c62d49f6b2f07580b8a5626f3051600058e834ad3237e5e2c4",
    "ruby/am_dates.py": "54fa05b47600196d564fcd3dcc884c7abe49dc3382772fdc20255a8afb3d6247",
    "ruby/am_reconcile.py": "d7d8dfae5ac83f9a746fc6e91bafc71a213fc11532413aa38265d80ea726d26a",
    "ruby/asks.py": "16f25ca535fa17d221a05f427ea0722f8734868bf96204eb5cd1d81cdabcd775",
    "ruby/backlog.py": "dd5b26ef9810a592218a0dbe84159ce9e846aded5bf921731dd4b454b471daed",
    "ruby/caps.py": "fd4e1e24d41d774e6764bd21032f5282a1bc989b7ddebd60b665d8d3e66876f0",
    "ruby/changes.py": "54914467f25012b191f891e030927fee198e1ef06504d320c03dff29b8faf332",
    "ruby/channel_adapter.py": "9c89b64b5158cef4f7a4ff2a2e257840434ae0d3a98c8ecf4bb3a94bdd5f2f02",
    "ruby/checkin_style.py": "4ad622c2f918ed8ed7234a2eea73283ec5ffa4fa53cda66f7973a0feda1f10ec",
    "ruby/collectors/__init__.py": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
    "ruby/collectors/almanac.py": "95b1191399f86fc3cdd3a3eab4480ea24b3bf5183986eb53e97cbe2a4ffe9308",
    "ruby/collectors/base.py": "d42bba4ed4b08767e875214a4468fd1af7169d89af96f8e56ff6b46620ce3ce7",
    "ruby/collectors/bills.py": "a94257a607d6b40f97f63b1022e653b302834bd4437fbfa5ca4dae82fc4bea64",
    "ruby/collectors/calendar.py": "c27a79084e9ba959a634d7eedda5b71d50ec0da8b234e6305f3cb4d9ffc8a5c9",
    "ruby/collectors/config.py": "9d28f896befbc6ee5cf43449a777e3e293905c82d9bd89ea04a53d26ced3ea46",
    "ruby/collectors/connector_tasks.py": "4811546445d4c9d7a48de831c2bd0863790cb493a78ad3858e67c7ca065abba0",
    "ruby/collectors/gmail.py": "43a5728c8ced8c6f315da9dcf4af06a105a9dcbcea2cd131667a565741fab45f",
    "ruby/collectors/google_calendar.py": "f21c0d71cc394b83678a621f0da5177d75969d38028c0d8b54af872f1dc70a10",
    "ruby/collectors/hosted_read.py": "5e32458323e553810caaa16fa166578e4085bb8e19c362c42c8d49f1b35595d9",
    "ruby/collectors/http.py": "4b88af3086665230809083688dc507d8316b65d6fc0ad06dd819cd2381af7510",
    "ruby/collectors/mail.py": "a67578d4fb836a14254ab8db6ce2316fef3af16b7884ae87ff3926c298a31dac",
    "ruby/collectors/mailbody.py": "68aa7be9b994fe81c54c3ede809d25127b2c6e3b200226e89024de29163e2e76",
    "ruby/collectors/notes.py": "143cf8e618c6eff59d2c2b76354d5034bdd576d6558361725e8383179c5656cb",
    "ruby/collectors/notes_apple.py": "4c7a374fd0438e5258c53f32dd9122a937decc978ea3c8919ca4a2bfc1bf39ac",
    "ruby/collectors/notes_obsidian.py": "1911e0dc778ef23845445487d9e233f04cc2ec7cbde4dad83116a7c12705898b",
    "ruby/collectors/reminders.py": "58e18136c39e84897e6098698aedb179bb537f81a9ce1f352f587c3d86a81b15",
    "ruby/collectors/task_adapter.py": "14a456f6dcf56749774d75f86515a094b53e843299d0060d960408f90a1f1a98",
    "ruby/collectors/todoist.py": "af75552dab9ccf94b160dffe7df3ea1b588eb725c8e06abc93c4d2e1fa061992",
    "ruby/collectors/travel.py": "1358c633b3b07701b1be0a47fe111135d31e85d02e63c2e17346f741ba46926d",
    "ruby/collectors/weather.py": "1c93a801f0ecf5348ce164c6f0350d433067e39bc9d167198c609868b6c1937d",
    "ruby/commitments.py": "08019bebf6272571685f9c7d852da8ed0fef5092186e81b49feb0fd04b68b95c",
    "ruby/controls.py": "bc9923bfa651c7036e60fee45fd3ca6cbad57e6341f3fafee03bcad37aeb5da6",
    "ruby/cooldown.py": "16b381d6b07d80e4086022ac7fc4a84fe9dd70256e1135dc38a02263caf35109",
    "ruby/dayplan/__init__.py": "4f1cc96671541e42ffe29e71079261f97fd0062b8a57ccd4318df4e998c323a2",
    "ruby/dayplan/cadence.py": "59d2c8665b050f6cdc588ae4f9047de68d0b3bea4bb114e3127f031b34c4d16d",
    "ruby/dayplan/calq.py": "d71f66bfc7509be78513368fba83c80a63a064b08031d4cb9d23f7addf9536ac",
    "ruby/dayplan/driver.py": "40503dbc685ce43ff312d7af7dad3171f81b88190a43dd1eeafc0d31ad094ed2",
    "ruby/dayplan/placer.py": "855d316aad1978bea298ae3722ba024297fa6f0b873553e0ce10de7105350cfd",
    "ruby/dayplan/replan.py": "5270548d8e1448453fbf6d1a37480e742d25399b6e02e19bf1671d21ec50d9ad",
    "ruby/dayplan/replies.py": "a06c96b8f47a11e42967efdc934ed755ddbcfddc741585f4ac105efc2721c192",
    "ruby/dayplan/schema.py": "22c100387e1c00ec904b1f3f16eae9b708b0314fdcc46a8b759b7c1867b3223b",
    "ruby/digest.py": "2f354ba86da6b6c653f1bd2b3b0bbae7413daf5c26751b20441bc4ceafd94ff6",
    "ruby/dream.py": "41c0d76940d3582ceacd65861fe76c4aa789282bd95c77f3e26a7699ac45bfb9",
    "ruby/extract.py": "9c87d90146ecaf75748eb5b598f269aa709a9911c1487c1ea79be088d007b343",
    "ruby/findings.py": "75f1e590e2ddb6208490a30c7d53734b9aac19e90ceb32ecb686930b4d6c6fca",
    "ruby/followups.py": "30ecc1349e6d7fca8bb655fe4594cb6e6c25e0272515d422eb0a7c422c32e971",
    "ruby/freshness.py": "22a928342e4189597bde6bab3cb11727a4d833e25ba2beb3cb5d0f9609c756a6",
    "ruby/goals.py": "7e5ac9cad1217dfe6e64019ad41fba35756795d02a4d81e952629e2d38e23d21",
    "ruby/google_brief.py": "89445dabb0489412da27fecb78f2878e5c704f3a7c15ca2993bd8d50c6ceed76",
    "ruby/gpulease.py": "7eac6023c5b2fca63902324227e0302ad4e20f2e5d46fd788bd7a015f70ff1eb",
    "ruby/handling.py": "61d73f0adfcfab0604c0250755e4b57f6374ba818c24c16d2e71ced0dbb3f6f5",
    "ruby/hands/__init__.py": "768a98ab973ba6d09bc1b2d57bf19c1ae943261259d67242df05168c9880ea81",
    "ruby/hands/authority.py": "e343d55dcf24e59fed3fab34f9fd08947a9d89629fdbae58f1c9a3eb831ae083",
    "ruby/hands/mission_guard.py": "bfa9bd5c239dfaed9ad3c880d6da444c1858a2e620d296f27629c3bbbbb8af33",
    "ruby/hands/protocol.py": "83335b34f8abc5e2a01daae7bc53d43be6b5078b550ee83f1c3eec4bf6802dd3",
    "ruby/hands/queue.py": "6dfaf35424808a4ecda4a89abf4e263e04abf8dfec4d8ad23c9f360fd1b81a43",
    "ruby/hands/winacl.py": "e370327f8426b9a9611801334b8787509329a81216580d2504263bc1f96d266f",
    "ruby/hermes_host.py": "b62a458e64a173da797cda194e6f9f96d0aabe3fd4bfc65c3a5c6485236b4c90",
    "ruby/hermes_model.py": "7e517da5994542ef75ccd573f69da0cc499486a81afe09cabbb4f1540da67a03",
    "ruby/hold_lock.py": "45141aa152dcd3fea923b7e40f81a6040e1e8d9b63ddc5c5245bc13691efd206",
    "ruby/host_relay.py": "233344f693c6c2c46fe7f28694c934d888e361aaf404c919c4468660f5f2e343",
    "ruby/hours.py": "6c5c97834de4ea09c670e0dd435404fd92502470451329bf8888ec3c009a0e8f",
    "ruby/ideas.py": "89e54f45a3a07f01c98af01389a5430153ac2f1105ba043f9917fe326dd64543",
    "ruby/imsgcore/__init__.py": "8a6df0ce5cd7920f5c083b5ffccb1b7453cb4a7d4c2058a6df320c0321e37aa3",
    "ruby/imsgcore/config.py": "bf506bc6855f92b19a62c132b21ede47f51d5f25404e62a99c42bf76c4d661cd",
    "ruby/imsgcore/ledger.py": "a6cb50cbdcd5e89d6b9bb5ee3b84f1992dcb9c16c443adb74d01fb85a50043e3",
    "ruby/imsgcore/outbound.py": "da0d4c80243d1145f0cc5c6895dcd9701fae9acdb7f9049bb6cc8286453f3b95",
    "ruby/imsgcore/rpc.py": "15e11326144f6e5c56ae1c29d3a463ceb95371d71616a759d1539c8ee06ecc3c",
    "ruby/intake.py": "8039eb1dbe94a223f21b389c9e717b17b72d4534e9bbd71e15eabc447216365c",
    "ruby/intensity.py": "d971452ab9dbaf05c5f64096cab2d11181691d0c6b3263a29971f3390f33c9bb",
    "ruby/issuer.py": "e9ad80133db60ce9055f8453d4dbba80ba349ba8a9f1c09cb1908e17fee9128c",
    "ruby/judge.py": "0457ff91d645610e54e4ea038f911ff680d5746a5bdbf0b729ab96592976d2bf",
    "ruby/judge_tick.py": "72f5867e51a3cca038a668974da922b4ae79686de7fa027402430777983d0f4e",
    "ruby/learn.py": "01efaa3a534103d0f5ef8e04fef2006ed14308125564551604b081d75fa1a322",
    "ruby/learned.py": "37f2532b885f8cb8eb4f3687c028160f78c3346045a03de43c76bb2281ccf064",
    "ruby/local_chat.py": "867af4282ab8ebbd1b6cac3f6700db12dd4ad9164b54c866d63bff43d77cb2d5",
    "ruby/local_transport.py": "66874b0f6d4c42e0212a7359d556be963d26d81826010c5623bbaa624dc99bd9",
    "ruby/mission_bridge.py": "03f347762bfb2428adf6b87aca184774bdb4047b6a0bcc4a078dfefefb6624fd",
    "ruby/mission_issuer.py": "2ba5f63434318f61cc45555e9eef9caf23256244fa8aa3ba4a0d0fed3fa201e6",
    "ruby/missions/__init__.py": "a357ffc544ad410724c9c3879e0f3deb4328a0fc80e9979d96f80a60852ef71f",
    "ruby/missions/configuration.py": "b2c472fc95e5db59bd8dd5d144212e4acb5d002eccb1129b99dce95d4278a91d",
    "ruby/missions/permissions.py": "2125b8502e7f63362d1d76275147aa36c7a90de791490fed7a559719a90a3432",
    "ruby/missions/policy.py": "79b9fe12b29c482de1d47cdcd4aa2ef4e1fdeea45bd8d3c5c617e4ba9832a72f",
    "ruby/missions/render.py": "525fc2a6e1e586ee29d0f85e79f819939fdb9db0767277a574fe9cac1f459d2b",
    "ruby/missions/research.py": "360ee74d2a91eb6e1fb5723837cf433b0969ad0f54bb508b46735cdfd9dd087c",
    "ruby/missions/store.py": "bf79c2d03c3ea211198b60ca4ae558c73f5856e4ff664af1f5f539a3e2c7fe14",
    "ruby/missions/transport.py": "f1a5b1b73685ffa4eeaf035e47392ee19879661116307e8db205546d848994c2",
    "ruby/model_binding.py": "2715c8082433a5a6f86f02d8d85224f382dd572ae71369b2dccfe250dd8a6bc2",
    "ruby/native_jobs.py": "d855ed311ddce5ea01d08ce60b419e3f6780610cf175115fed3099c4f2c71ec2",
    "ruby/native_offers.py": "8d653e880c7d9de7c6f2b6c2e09c91c0aaeb0b98404d35f990638790ce581466",
    "ruby/native_targets.py": "307c47a3de347fbae73fe0a8cc3e724732844d2bdd574a5fdeaf9e7e393f6b02",
    "ruby/outage.py": "3edb36399443d41429b91013990292553fd42ff5490f089cdbb68996b57761e5",
    "ruby/outbound_http.py": "b1952013155d4efcabb6a0befb0c321cd41b4a0c1c8e56990e32840e1debd989",
    "ruby/outcomes.py": "78677ac58cef4708ecca6bd4cb68e0138fbc0a2e5718a5015e42036c4844afda",
    "ruby/paths.py": "8a29bca7bea313fa85f0a455d00da8b240b0bff6ad9c8bdef08326bd0b155c25",
    "ruby/patterns.py": "6dc47abf70fb0464da5eabd19fc078cbd0169dcf9e675cdcf0a6b7829a6e4c4e",
    "ruby/phone.py": "fb4e1a6a08767f19fc2b2e5a53fa33c4a7f62df41a8bcac34fc643a48a8b33ab",
    "ruby/review_epoch.py": "842fe967256840808a56f452b8b19da689f049eaf86402c1a78695817e76dd58",
    "ruby/planning_boundary.py": "64ea20bbedf9b09ec38527f72189bf06f1fbc377fde7f5d91815142b2d9599b5",
    "ruby/planning_dates.py": "2155c0f9d7dd2ed3d0051621c2e3cd36f55cb4bffc2f71d64a4c4e7113e66e1c",
    "ruby/planning_drafts.py": "c5be52c00395cc93de4d2a447d3a68569827af7c298a4392c1e0b1c6fd9a06af",
    "ruby/planning_firewall.py": "73504bc865d2be98416bec2d03f969cb41e812dabfe9080c2c4bc3ab40fc50f3",
    "ruby/planning_gaps.py": "618eaa175f8d674b91de7916a9e57b272ce5879e89bf556d931b91d01b2edca8",
    "ruby/planning_learn.py": "d870a6adabdd854bcf5aaba69a38b6a40b6a045d3c0c48833378a19263eb8e76",
    "ruby/planning_outlook.py": "0b8a2af0b77da45a93fa19f2393e17da4d0db16d704b999c29a881400d045173",
    "ruby/planning_policy.py": "70529515e930f2e6e1716e9458309db0dcd2a04c9e7d15fe404d0788075693bc",
    "ruby/planning_verify.py": "3b479f8ccd20c762b664be90055b344411ac3315fef6b9c3d75134454f331834",
    "ruby/prompt.py": "d3bcaf7da81a7052bbcb50a8e41262de1243a5a232402516e7901237bc62cd26",
    "ruby/provider_choices.py": "905d54282535271870297b19b9bdef5aea5853ff0037bf42f525a9a59480057c",
    "ruby/provider_runtime.py": "a04d3806e8a168295cd656f884efe95bd8abbfc3057426ed7bfb832ded7f5342",
    "ruby/provider_setup.py": "28dc6e8e0d558e21263c542f98e61d31c082cf5d00e8092fc8f9cc4aedd42c5e",
    "ruby/questions.py": "641eabd74e169fc9b06949a9d150232dd9b9e4350736630b1329c853933a3bc7",
    "ruby/reschedule.py": "2e6d9b144690f58d4ced1b80d9004317a1ab3887dc3869d76f62b6b2aa58e386",
    "ruby/rhythm.py": "e0143720eda24eaafa99d7db5f377fc06c12cdf3b645b295a597c3c19066980b",
    "ruby/rollup.py": "9ee2d8dc2050cbae964412a589469a67292a2227ae93e042e89e410d56a5d6e4",
    "ruby/router.py": "0093de6a32e34d53132ba51c26b4a88f19be4eb6cb71d93e187a4c8a17123415",
    "ruby/saferender.py": "745843beff66c6ecd58fc2263640e1e590f4dbe423fa95d4d018f0cf4448949d",
    "ruby/safety.py": "7a47942da128ffe103e67882240439854646681e91d1e807645a1880472ee26c",
    "ruby/scan_recovery.py": "5f702b031a5448927bf666e6986ec98cf1df9cbf8021ede66346fc19df114f5c",
    "ruby/scan_tick.py": "24fb5476f473ed2c3e93b3dad205275aab08941da4e82f50e8920be57244eb91",
    "ruby/scanner.py": "246aa5dfcdbe090e0eb758a410222dc85cd77806fc835869d8e0077b729d1760",
    "ruby/schedule.py": "61e12056c7e9ebc7bce33b4e15fb61b44ada8f5a7a312305348921bfa1680467",
    "ruby/secrets.py": "962f149d4e54141fd0f5a40f8202aa567dc0feb6c04dea724a121a31325aa026",
    "ruby/sender.py": "56781e22f7e764c80f96b6b6268039228314dd881c2b5e5b72e99bd51fab4628",
    "ruby/snapshot.py": "0cf4a0cc62dfda1fbe9285a5166abcfd731d5a519760cfa3165871382b393ebd",
    "ruby/sqlite_observer.py": "64e29d03423e9969c3276a796fd240de2388ebfd30b16fd639903717f50a63fd",
    "ruby/stable_read.py": "ecd0470d102b12c08d6a8c976921e4826093a277f72ddf55af9a886b3a2f22be",
    "ruby/steering.py": "0d8a1fc7bd449f05dccfcf34baff69f9cac9a96946c2126bd768fa6a7a6a2912",
    "ruby/store.py": "ef1a33ba346bb5a2afc1a54d26e0756c78c12f1066988880cc4126acdfccd32c",
    "ruby/support_budget.py": "8d4931b0c66d64f42293e195dfe009561d3e9f8285fc7b17c8e430863ac0fb68",
    "ruby/task_sources.py": "eb361afe7f3df374d154d1dd30b0a77636cd77957aa047d2ca279d3eff50efb4",
    "ruby/threads.py": "8ddaac092825be6651fc09c2d953066532ca08ae49c4340ab5d70af4341f2411",
    "ruby/tick.py": "102164bef87bd220582f24cb16ca28ba4a340a333e26cfe5fbcef5f70d17ce61",
    "ruby/ticktick_mcp.py": "05142f2ecfddafe430a62ba0de65cdb59377b1b58283f758cd2fcc3a3b374766",
    "ruby/ticktick_payload.py": "ac16795daeaa0e9d3586c5e0e8b8e7c10d43538a64e6122e033e5cd2144cf267",
    "ruby/ticktick_setup.py": "a36e93cccfc3e7e94b52884ced520b881c1d54471d9a75da6dfa08da2ae67958",
    "ruby/validate.py": "919d10e98020b10c32d4a7dbc6b6da5a97e3023dc1ed89d61ffd08c08aa0f774",
    "ruby/verbatim.py": "939655dd4f849b51647a97cf22a8bf3c52936b6ace04c6746df9caf510f089d6",
    "ruby/wake.py": "170a1ecd5a3dcb67b7b207377444598d6c05819cf82da184f0bbebb0b4a5b805",
    "ruby/win_io.py": "8bf300ad51c41cb7ea85ee920a349e285e6fea7ec58363e2c8c14c2c4c47fb2d",
    "ruby/yamlcompat.py": "497162676dbe109b9a44850d8d9f0bc1cab9f9e99d3d531316b4934daae7b21b",
    "ruby/offer_text.py": "c8d920628d9e134b0cf044d3e05896edb9c778bfe340eee6fe7da99765ba5861",
    "ruby/prep/__init__.py": "b6bbdb32be9ad89cae5c30e0a23c6ff5024deddb022952ce97926109f3567123",
    "ruby/prep/collect.py": "cabfe6cc963b9901d52bc62fade3366fbf9dce590fdec147b49e5cf106b998b5",
    "ruby/prep/health.py": "fd095538ed90c08647408b97cdec5075b13be0ec77e05b92039cd04dc7a17571",
    "ruby/prep/heartbeat.py": "8b51b6c2800ebb55c6561bb4710c93d91670ab4463e4535542d8cc7d19de7c62",
    "ruby/prep/protocol.py": "cf2d57e1de35facbb55eb5674d0ca29e7c88dcae629b77fe123edb5d82d61286",
    "ruby/prep/store.py": "479ae23021ba583c8ec9bc2b578c1f406d04bc6e504c63ec2e729ec7d9eb2619",
    "ruby/preview_time.py": "01c01a297151e86ea9029a283892595795d931018478e0749f3fd48db933dd34",
    "ruby/suggestions.py": "1c003950d54240328faa39c2640b66290797914b8c0b436ea53614c862270fd9",
    "ruby/context_input.py": "ec0eeaadef11a7a8a9a74d2230f4900026a7929d21fdd97ca5d9d0e954fffe90",
    "ruby/context_judge.py": "5ff87686108d9a40fd705b9180c72ebf9227b1462f4c13b55eb39539b3838e2d",
    "ruby/context_review.py": "263a07f73eda26d5303d02b80aa90af6048b09dbd2ed3b7cc8c566e403af9284",
    "ruby/context_store.py": "857d5ab8e8e41a955d0c58654c43eda93f872b67280f0cf8c8105a1567ccd020",
    "ruby/collectors/mail_wider.py": "7eb96a6c93eddeec498ad7a4c5f4f43267201fd4fa32ab362557dd8dabc98e36",
    "ruby/stated_deadline.py": "d6854f509fc691d17c9d010b4a2d00bbc3bf437f29ce851ba3de9e7340c1e0ff",
    "ruby/anticipate.py": "eff7e11c82dc51da7ff9e729c19ec8bdc0786eb52987669f04da57544f5989de",
    "ruby/gate.py": "0673ad76b76e4957766edcfccf75a99e8d40ea171d1d34fd6a3c7a0915745707",
    "ruby/open_items.py": "80ce9ed90e3c96a3621a5630ae885249f0fec828eeb188f7c615693a91a0de8a",
    "ruby/prep_offers.py": "c6cd8ccd068a60521a3e4f7b109ac53696cd83da955b05b790009e6871d4257a",
    "ruby/prepreview.py": "27045b4f97e4ea4713fdf852f9e992d26f2b4d607ef786b2bd4fb0d40c341c40",
    "ruby/prepstore.py": "211f1e73d1d2cdd1d11a5f1a2de625e9def202ba150798681ac899d80fa0bf48",
    "ruby/settled.py": "d72f30dfaa60faff6a78e11a8755ebc39b29152dc82598bb7463440355713f1f",
    "ruby/collectors/apple_events.py": "689bda274dce5da26f89b1645c1e2e65a776a0c5cbb703cdfb46b0b93c936dd3",
    "ruby/collectors/notes_contract.py": "a9798513f1ec19b1ed299353b10f6fd9e4014095df646810fc89b40f76e51fff",
    "ruby/channel_contract.py": "62d20474a437fefcbb6b418e299b868e60ef1607b9d804e196e54be8dba6b8cd",
    "ruby/dayplan/tasklist.py": "8e8850e1c560806e7875d55eb954248b8e4701c7435236de49164bf9a74901e4",
    "ruby/hands/reminders.py": "ff7c73832194615dc58cedfc436ff1426647591ca08b26ccfbef1563c74c0c3b",
    "ruby/hermes_channels.py": "b9137b9bdc767327a94aa51372cb04198f21b805f4e5bb03d5c7af1d6f9cebc4",
    "ruby/relay_assistant.py": "af46a7cf31d87dd522439de212da15442822c05b690f15e9f6594f9f80b4d7e7",
    "ruby/task_changes.py": "7e56e8e7697ca01c2a94c10af576f6b5219947b7404f92202f1447ea19114af1",
    "ruby/task_contract.py": "c0a1bcfa98ef853af8125458062a4a1b0c613357fd7367f29b9c9ef41308b8ad",
    "ruby/work_channel_setup.py": "3f43f5bef44668aaf4f419f7f42125edfe8ee9d242b195204a0083c5114f9241",
    "ruby/work_channels.py": "04327320b4e5fe6a18aaf612c67fdea6493ff6880ce182ad5a08d7407cdcd228",
}
STATUS.update({"ticktick_unavailable": 503})
_TICKTICK_DRIVER = """
import contextlib, json, os, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
try:
    # A bare Python (the dashboard's own) has none of the packages the Hermes settings are read with, and on Windows no
    # time zones either. Before anything else of Ruby; without Hermes, turning the selection off must still work.
    # The answer is this child's only output, so whatever Hermes or a package prints while loading goes to stderr.
    from ruby import paths
    with contextlib.redirect_stdout(sys.stderr):
        agent = paths.hermes_agent_dir()
        sys.path.append(str(agent))
        paths.attach_hermes_packages(agent)
except (Exception, SystemExit):
    pass
from ruby import ticktick_setup
workspace = Path(os.environ['HERMES_HOME']) / 'workspace'
change = json.load(sys.stdin)
if change is not None:
    if ticktick_setup.status(workspace) != change['expected']:
        sys.exit(42)
    # apply compares again under the core's lock. Never retry a failed write.
    applied = ticktick_setup.apply(workspace, **change)
view = ticktick_setup.status(workspace)
if change is not None and view != applied:
    sys.exit(1)
print(json.dumps(view))
"""


def _ticktick_source(server, lane):
    return (isinstance(server, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", server) is not None
            and lane in ("personal", "business", "work"))


def _ticktick_status(doc):
    if (not isinstance(doc, dict) or set(doc) != {"enabled", "configured", "server", "lane"}
            or type(doc["enabled"]) is not bool or type(doc["configured"]) is not bool):
        return False
    return (_ticktick_source(doc["server"], doc["lane"])
            or not doc["enabled"] and doc["server"] is None and doc["lane"] is None)


def _ticktick_call(home, change=None):
    failure = _fail("ticktick_unavailable")
    if not {"ruby/__init__.py", "ruby/ticktick_setup.py"} <= TICKTICK_TRUST.keys():
        return failure
    files, bad = _provider_files(home, TICKTICK_TRUST, optional="ruby/ticktick_setup.py")
    env = _child_env(home)
    if bad or not files or env is None:
        return failure
    env.update(_hermes_agent_dir())
    snap = _mission_snapshot(home, {**files, "ticktick.py": _TICKTICK_DRIVER.encode()}, prefix="rc-ticktick-")
    if snap is None:
        return failure
    try:
        child = subprocess.run([_child_python(), "-I", "-B", str(snap / "ticktick.py")],
                               input=json.dumps(change), capture_output=True, env=env, timeout=8,
                               cwd=str(home), **_child_options())
        if child.returncode == 42:
            return _fail("stale_state")
        if child.returncode or len(child.stdout) > 1024:
            return failure
        view = json.loads(child.stdout)
        if not _ticktick_status(view):
            return failure
        if change and (view["enabled"] != change["enabled"] or view["enabled"] and
                       any(view[k] != change[k] for k in ("server", "lane"))):
            return failure
        return view
    except (OSError, ValueError, RecursionError, subprocess.SubprocessError):
        return failure
    finally:
        shutil.rmtree(snap, ignore_errors=True)


@router.get("/ticktick")
async def ticktick_state(request: Request):
    scope = _scope()
    if scope["state"] != "ruby":
        return _fail(scope["state"])
    if _caller(request) is None:
        return _fail("caller_unknown")
    return await run_in_threadpool(_ticktick_call, scope["home"])


@router.post("/ticktick")
async def ticktick_change(request: Request):
    doc, err = await _body(request)
    if err:
        return _fail(err)
    scope, fail = _mission_scoped(doc)
    if fail:
        return fail
    if _caller(request) is None:
        return _fail("caller_unknown")
    if (set(doc) != {"target_profile", "enabled", "server", "lane", "expected", "consent_today_only"}
            or type(doc["enabled"]) is not bool or doc["consent_today_only"] is not doc["enabled"]
            or not _ticktick_source(doc["server"], doc["lane"]) or not _ticktick_status(doc["expected"])):
        return _fail("invalid:payload")
    if not doc["enabled"] and any(doc[k] != doc["expected"][k] for k in ("server", "lane")):
        return _fail("invalid:source")
    del doc["target_profile"], doc["consent_today_only"]
    return await run_in_threadpool(_ticktick_call, scope["home"], doc)

# Optional setup route. Old Ruby and unpinned closures stay unavailable, never Off.
STATUS.update({'collectors_unavailable': 503, 'collectors_invalid': 400})
_COLLECTORS_DRIVER = r"""
import json, os, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from ruby import collectors_local_setup as setup
from ruby.collectors import weather, http
req = json.load(sys.stdin)
data = Path(os.environ['HERMES_HOME']) / 'workspace'
try:
    op = req.pop('op')
    if op == 'state':
        result = setup.status(data)
    elif op == 'search':
        result = {'contract': setup.CONTRACT, 'contract_sha256': setup.CONTRACT_SHA256, 'places': weather.search_cities(req['query'], http=http.get_json)}
    elif op == 'weather':
        result = setup.save_weather(data, **req)
    elif op == 'bills':
        result = setup.save_bills(data, **req)
    else:
        raise ValueError('Unknown collector setup request.')
except ValueError as exc:
    result = {'ok': False, 'code': 'collectors_invalid', 'message': str(exc)}
    if isinstance(getattr(exc, 'declare', None), dict):
        result['declare'] = exc.declare
print(json.dumps(result, allow_nan=False))
"""


def _declare_ok(d):
    """The firewall declaration Ruby offered (or the person confirmed): one source and one environment, nothing else."""
    return (isinstance(d, dict) and set(d) == {'source', 'environment'} and d['environment'] in ('production', 'demo', 'synthetic')
            and isinstance(d['source'], str) and re.fullmatch(r'(?:bills|weather|notes_[a-z][a-z0-9]{1,23})', d['source']) is not None)


def _collectors_call(home, req):
    # Parent integration adds these modules to the provider closure and re-pins it.
    required = {'ruby/collectors_setup.py', 'ruby/collectors_local_setup.py',
                'ruby/collectors/weather.py', 'ruby/collectors/bills.py', 'ruby/collectors/http.py', 'ruby/outbound_http.py'}
    if not required <= PROVIDER_TRUST.keys():
        return _fail('collectors_unavailable')
    files, bad = _provider_files(home, optional='ruby/collectors_local_setup.py')
    env = _child_env(home)
    if bad or not files or env is None:
        return _fail('collectors_unavailable')
    snap = _mission_snapshot(home, {**files, 'collectors_driver.py': _COLLECTORS_DRIVER.encode()}, prefix='rc-collectors-')
    if snap is None:
        return _fail('collectors_unavailable')
    try:
        child = subprocess.run([_child_python(), '-I', '-B', str(snap / 'collectors_driver.py')],
                               input=json.dumps(req), capture_output=True, env=env, timeout=20,
                               cwd=str(home), **_child_options())
        if child.returncode or len(child.stdout) > 16384:
            return _fail('collectors_unavailable')
        result = json.loads(child.stdout)
        if isinstance(result, dict) and result.get('code') == 'collectors_invalid' and isinstance(result.get('message'), str):
            out = {'ok': False, 'code': 'collectors_invalid', 'message': result['message'][:300]}
            if _declare_ok(result.get('declare')):
                out['declare'] = result['declare']
            return out
        if not isinstance(result, dict) or (result.get('contract'), result.get('contract_sha256')) != ('ruby-collectors-setup/v1', '87f91287e5cc02a9fb0144d4fbd4f96075b89c80b3dcc024be9815a4a2dbaf58'):
            return _fail('collectors_unavailable')
        return result
    except (OSError, ValueError, subprocess.SubprocessError):
        return _fail('collectors_unavailable')
    finally:
        shutil.rmtree(snap, ignore_errors=True)


@router.get('/collectors-setup')
async def collectors_state(request: Request):
    scope = _scope()
    if scope['state'] != 'ruby':
        return _fail(scope['state'])
    if _caller(request) is None:
        return _fail('caller_unknown')
    return await run_in_threadpool(_collectors_call, scope['home'], {'op': 'state'})


@router.post('/collectors-setup')
async def collectors_change(request: Request):
    doc, err = await _body(request)
    if err:
        return _fail(err)
    scope, fail = _mission_scoped(doc)
    if fail:
        return fail
    if _caller(request) is None:
        return _fail('caller_unknown')
    fields = {'search': {'query'}, 'weather': {'lat', 'lon', 'city', 'temperature_unit', 'enabled', 'revision'},
              'bills': {'path', 'enabled', 'revision'}}
    op = doc.get('op')
    if not isinstance(op, str) or op not in fields or set(doc) - {'declare'} != fields[op] | {'target_profile', 'op'}:
        return _fail('invalid:payload')
    if 'declare' in doc and (op == 'search' or not _declare_ok(doc['declare'])):   # a confirmed firewall declaration
        return _fail('invalid:payload')
    if op == 'search':
        if not isinstance(doc['query'], str) or not 2 <= len(doc['query'].strip()) <= 100:
            return _fail('invalid:payload')
    elif (type(doc['enabled']) is not bool or not isinstance(doc['revision'], str)
          or re.fullmatch('[0-9a-f]{64}', doc['revision']) is None):
        return _fail('invalid:payload')
    return await run_in_threadpool(_collectors_call, scope['home'],
                                   {k: v for k, v in doc.items() if k != 'target_profile'})


# Issue #40: the Notes block under Setup. Optional route: an older Ruby (no ruby/notes_setup.py) or a closure the
# parent has not pinned yet answers notes_unavailable, never Off. Nothing here signs in, reads a notes app over the
# network or takes a password; previews read only the chosen local folder.
STATUS.update({"notes_unavailable": 503, "notes_invalid": 400})
NOTES_FILES = frozenset({"ruby/notes_setup.py", "ruby/collectors_setup.py", "ruby/collectors/notes.py",
                         "ruby/collectors/notes_obsidian.py", "ruby/collectors/notes_contract.py",
                         "ruby/collectors/notes_keep.py"})
NOTES_KINDS = ("obsidian", "apple", "notion", "evernote", "keep", "keepworkspace")
NOTES_LANES = ("personal", "business", "work", "ignore")
_NOTES_DRIVER = r"""
import json, os, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from ruby import notes_setup as setup
req = json.load(sys.stdin)
data = Path(os.environ['HERMES_HOME']) / 'workspace'
try:
    op = req.pop('op')
    if op == 'state':
        result = setup.status(data)
    elif op == 'preview':
        result = setup.preview(data, req.pop('kind'), **req)
    elif op == 'save':
        result = setup.save(data, req.pop('kind'), **req)
    else:
        raise ValueError('Unknown notes setup request.')
except ValueError as exc:
    result = {'ok': False, 'code': 'notes_invalid', 'message': str(exc)[:300]}
    if isinstance(getattr(exc, 'declare', None), dict):
        result['declare'] = exc.declare
print(json.dumps(result, allow_nan=False))
"""


def _notes_call(home, req):
    if not NOTES_FILES <= PROVIDER_TRUST.keys():
        return _fail("notes_unavailable")
    files, bad = _provider_files(home, optional="ruby/notes_setup.py")
    env = _child_env(home)
    if bad or not files or env is None:
        return _fail("notes_unavailable")
    snap = _mission_snapshot(home, {**files, "notes_driver.py": _NOTES_DRIVER.encode()}, prefix="rc-notes-")
    if snap is None:
        return _fail("notes_unavailable")
    try:
        child = subprocess.run([_child_python(), "-I", "-B", str(snap / "notes_driver.py")],
                               input=json.dumps(req), capture_output=True, env=env, timeout=20,
                               cwd=str(home), **_child_options())
        if child.returncode or len(child.stdout) > 65536:
            return _fail("notes_unavailable")
        result = json.loads(child.stdout)
        if isinstance(result, dict) and result.get("code") == "notes_invalid" and isinstance(result.get("message"), str):
            offer = {"declare": result["declare"]} if _declare_ok(result.get("declare")) else {}
            return _fail("notes_invalid", message=result["message"][:300], **offer)
        if not isinstance(result, dict) or result.get("contract") != "ruby-notes-setup/v1":
            return _fail("notes_unavailable")
        return result
    except (OSError, ValueError, RecursionError, subprocess.SubprocessError):
        return _fail("notes_unavailable")
    finally:
        shutil.rmtree(snap, ignore_errors=True)


def _notes_body(doc):
    """The exact request the driver may receive, or None. Only folder names, lanes and one location (a folder path or a
    Hermes server name); never a password, token or address."""
    op = doc.get("op")
    fields = {"preview": {"kind", "folders", "unmapped_lane", "location"},
              "save": {"kind", "folders", "unmapped_lane", "location", "enabled", "revision"}}
    optional = {"confirm_off", "declare"} if op == "save" else set()   # both only when the person confirmed them
    if (op not in fields or not fields[op] | {"target_profile", "op"} <= set(doc)
            or set(doc) - fields[op] - {"target_profile", "op", "mailbox"} - optional or doc["kind"] not in NOTES_KINDS):
        return None
    # Google Keep for Workspace (and only it) names the one address to read: never a password, token or key.
    if ("mailbox" in doc) != (doc["kind"] == "keepworkspace") or ("mailbox" in doc and (
            not isinstance(doc["mailbox"], str) or not 3 <= len(doc["mailbox"]) <= 254 or "\0" in doc["mailbox"])):
        return None
    if "declare" in doc and not _declare_ok(doc["declare"]):
        return None
    if "confirm_off" in doc and (not isinstance(doc["confirm_off"], list) or len(doc["confirm_off"]) > 30 or not all(
            isinstance(k, str) and re.fullmatch("[a-z][a-z0-9]{1,23}", k) for k in doc["confirm_off"])):
        return None
    folders, location = doc["folders"], doc["location"]
    if (not isinstance(folders, dict) or len(folders) > 100 or doc["unmapped_lane"] not in NOTES_LANES
            or not all(isinstance(k, str) and 0 < len(k) <= 200 and v in NOTES_LANES for k, v in folders.items())):
        return None
    if doc["kind"] == "apple" and location is not None:
        return None
    if doc["kind"] != "apple" and (not isinstance(location, str) or not 0 < len(location) <= 1000
                                   or "\0" in location):
        return None
    if op == "save" and (type(doc["enabled"]) is not bool or not isinstance(doc["revision"], str)
                         or re.fullmatch("[0-9a-f]{64}", doc["revision"]) is None):
        return None
    return {k: v for k, v in doc.items() if k != "target_profile"}


@router.get("/notes-setup")
async def notes_state(request: Request):
    scope = _scope()
    if scope["state"] != "ruby":
        return _fail(scope["state"])
    if _caller(request) is None:
        return _fail("caller_unknown")
    return await run_in_threadpool(_notes_call, scope["home"], {"op": "state"})


@router.post("/notes-setup")
async def notes_change(request: Request):
    doc, err = await _body(request)
    if err:
        return _fail(err)
    scope, fail = _mission_scoped(doc)
    if fail:
        return fail
    if _caller(request) is None:
        return _fail("caller_unknown")
    req = _notes_body(doc)
    if req is None:
        return _fail("invalid:payload")
    return await run_in_threadpool(_notes_call, scope["home"], req)


# Phase 1: Check-in mode (prose_mode, max_chars, multi_item) — all off/default until opted in.
_CHECKIN_MODE_CLI = {"prose_mode": "prose-mode", "max_chars": "max-chars", "multi_item": "multi-item"}
_CHECKIN_MODE_VALID = {
    "prose_mode": ("strict", "model_first"),
    "max_chars": (320, 600, 800),
    "multi_item": ("off", "on"),
}


def _checkin_mode_call(home: Path, key: str | None = None, value=None):
    script = home / "scripts" / "rubyctl.py"
    env = _child_env(home)
    if not script.is_file() or script.is_symlink() or env is None:
        return _fail("checkin_mode_unavailable")
    argv = [_child_python(), "-I", "-B", str(script), "checkins"]
    if key is not None:
        argv.extend([_CHECKIN_MODE_CLI[key], str(value)])
    else:
        argv.append("status")
    argv.extend(["--data-dir", str(home / "workspace"), "--json"])
    try:
        child = subprocess.run(argv, capture_output=True, env=env, timeout=15, cwd=str(home), **_child_options())
        if child.returncode or len(child.stdout) > 16384:
            return _fail("checkin_mode_unavailable")
        result = json.loads(child.stdout)
        if not isinstance(result, dict) or not result.get("ok") or not isinstance(result.get("checkins"), dict):
            return _fail("checkin_mode_unavailable")
        return {"ok": True, "contract": "ruby-checkin-mode/v1", "checkins": result["checkins"],
                "target_profile": TARGET_PROFILE}
    except (OSError, ValueError, subprocess.SubprocessError):
        return _fail("checkin_mode_unavailable")


@router.get("/checkin-mode")
async def checkin_mode_state(request: Request):
    scope = _scope()
    if scope["state"] != "ruby":
        return _fail(scope["state"])
    if _caller(request) is None:
        return _fail("caller_unknown")
    return await run_in_threadpool(_checkin_mode_call, scope["home"])


@router.post("/checkin-mode")
async def checkin_mode_change(request: Request):
    doc, err = await _body(request)
    if err:
        return _fail(err)
    scope, fail = _mission_scoped(doc)
    if fail:
        return fail
    if _caller(request) is None:
        return _fail("caller_unknown")
    if set(doc) != {"target_profile", "key", "value"}:
        return _fail("invalid:payload")
    key, value = doc.get("key"), doc.get("value")
    if key not in _CHECKIN_MODE_VALID:
        return _fail("invalid:payload")
    if key == "max_chars":
        if type(value) is not int or value not in _CHECKIN_MODE_VALID[key]:
            return _fail("invalid:payload")
    elif not isinstance(value, str) or value not in _CHECKIN_MODE_VALID[key]:
        return _fail("invalid:payload")
    return await run_in_threadpool(_checkin_mode_call, scope["home"], key, value)


# Phase 2: Autonomous background research settings (all off by default).
_RESEARCH_CLI = {
    "mode": "mode", "sources": "sources", "daily_runs": "daily-runs",
    "max_budget_usd": "max-budget", "auto_deliver": "auto-deliver",
}
_RESEARCH_MODES = ("off", "offer_only", "auto_prepare")
_RESEARCH_SOURCES = ("web", "local_docs", "mail")
_RESEARCH_DELIVER = ("off", "on")


def _research_mode_call(home: Path, key: str | None = None, value=None):
    script = home / "scripts" / "rubyctl.py"
    env = _child_env(home)
    if not script.is_file() or script.is_symlink() or env is None:
        return _fail("research_mode_unavailable")
    argv = [_child_python(), "-I", "-B", str(script), "research"]
    if key is not None:
        arg_val = ",".join(value) if key == "sources" else str(value)
        argv.extend([_RESEARCH_CLI[key], arg_val])
    else:
        argv.append("status")
    argv.extend(["--data-dir", str(home / "workspace"), "--json"])
    try:
        child = subprocess.run(argv, capture_output=True, env=env, timeout=15, cwd=str(home), **_child_options())
        if child.returncode or len(child.stdout) > 65536:
            return _fail("research_mode_unavailable")
        result = json.loads(child.stdout)
        if not isinstance(result, dict) or not result.get("ok") or not isinstance(result.get("research"), dict):
            return _fail("research_mode_unavailable")
        return {"ok": True, "contract": "ruby-research-mode/v1", "research": result["research"],
                "jobs": result.get("jobs") or [], "target_profile": TARGET_PROFILE}
    except (OSError, ValueError, subprocess.SubprocessError):
        return _fail("research_mode_unavailable")


@router.get("/research-mode")
async def research_mode_state(request: Request):
    scope = _scope()
    if scope["state"] != "ruby":
        return _fail(scope["state"])
    if _caller(request) is None:
        return _fail("caller_unknown")
    return await run_in_threadpool(_research_mode_call, scope["home"])


@router.post("/research-mode")
async def research_mode_change(request: Request):
    doc, err = await _body(request)
    if err:
        return _fail(err)
    scope, fail = _mission_scoped(doc)
    if fail:
        return fail
    if _caller(request) is None:
        return _fail("caller_unknown")
    if set(doc) != {"target_profile", "key", "value"}:
        return _fail("invalid:payload")
    key, value = doc.get("key"), doc.get("value")
    if key == "mode":
        if not isinstance(value, str) or value not in _RESEARCH_MODES:
            return _fail("invalid:payload")
    elif key == "sources":
        if (not isinstance(value, list) or not 1 <= len(value) <= len(_RESEARCH_SOURCES)
                or not all(isinstance(s, str) and s in _RESEARCH_SOURCES for s in value)
                or len(set(value)) != len(value)):
            return _fail("invalid:payload")
    elif key == "daily_runs":
        if type(value) is not int or not 1 <= value <= 10:
            return _fail("invalid:payload")
    elif key == "max_budget_usd":
        if type(value) is bool or not isinstance(value, (int, float)) or not 0.25 <= float(value) <= 10.0:
            return _fail("invalid:payload")
    elif key == "auto_deliver":
        if not isinstance(value, str) or value not in _RESEARCH_DELIVER:
            return _fail("invalid:payload")
    else:
        return _fail("invalid:payload")
    return await run_in_threadpool(_research_mode_call, scope["home"], key, value)


# Phase 3: Adaptive goals & living routines settings (all off by default).
_ADAPTIVE_CLI = {
    "mode": "mode", "max_exception_days": "max-days",
    "allow_difficulty_step_down": "step-down", "spawn_prep_work": "spawn-prep",
}
_ADAPTIVE_MODES = ("off", "suggest", "auto_adjust_temp")
_ADAPTIVE_TOGGLES = ("off", "on")


def _adaptive_goals_call(home: Path, key: str | None = None, value=None):
    script = home / "scripts" / "rubyctl.py"
    env = _child_env(home)
    if not script.is_file() or script.is_symlink() or env is None:
        return _fail("adaptive_goals_unavailable")
    argv = [_child_python(), "-I", "-B", str(script), "adaptive-goals"]
    if key is not None:
        argv.extend([_ADAPTIVE_CLI[key], str(value)])
    else:
        argv.append("status")
    argv.extend(["--data-dir", str(home / "workspace"), "--json"])
    try:
        child = subprocess.run(argv, capture_output=True, env=env, timeout=15, cwd=str(home), **_child_options())
        if child.returncode or len(child.stdout) > 65536:
            return _fail("adaptive_goals_unavailable")
        result = json.loads(child.stdout)
        if not isinstance(result, dict) or not result.get("ok") or not isinstance(result.get("adaptive_goals"), dict):
            return _fail("adaptive_goals_unavailable")
        return {"ok": True, "contract": "ruby-adaptive-goals/v1", "adaptive_goals": result["adaptive_goals"],
                "adaptations": result.get("adaptations") or [], "target_profile": TARGET_PROFILE}
    except (OSError, ValueError, subprocess.SubprocessError):
        return _fail("adaptive_goals_unavailable")


@router.get("/adaptive-goals")
async def adaptive_goals_state(request: Request):
    scope = _scope()
    if scope["state"] != "ruby":
        return _fail(scope["state"])
    if _caller(request) is None:
        return _fail("caller_unknown")
    return await run_in_threadpool(_adaptive_goals_call, scope["home"])


@router.post("/adaptive-goals")
async def adaptive_goals_change(request: Request):
    doc, err = await _body(request)
    if err:
        return _fail(err)
    scope, fail = _mission_scoped(doc)
    if fail:
        return fail
    if _caller(request) is None:
        return _fail("caller_unknown")
    if set(doc) != {"target_profile", "key", "value"}:
        return _fail("invalid:payload")
    key, value = doc.get("key"), doc.get("value")
    if key == "mode":
        if not isinstance(value, str) or value not in _ADAPTIVE_MODES:
            return _fail("invalid:payload")
    elif key == "max_exception_days":
        if type(value) is not int or not 1 <= value <= 14:
            return _fail("invalid:payload")
    elif key in ("allow_difficulty_step_down", "spawn_prep_work"):
        if not isinstance(value, str) or value not in _ADAPTIVE_TOGGLES:
            return _fail("invalid:payload")
    else:
        return _fail("invalid:payload")
    return await run_in_threadpool(_adaptive_goals_call, scope["home"], key, value)


# Phase 4: Scoped execution & opportunity discovery settings (all off by default).
_AUTONOMY_CLI = {
    "drafts": "drafts", "tasks_calendar": "tasks-calendar", "browser_legwork": "browser",
    "opportunity_scans": "scans", "scan_categories": "scan-categories", "require_risk_review": "risk-review",
}
_AUTONOMY_VALID = {
    "drafts": ("off", "ask", "auto_draft"),
    "tasks_calendar": ("off", "ask", "act_with_undo"),
    "browser_legwork": ("off", "read_only", "ask_interactive"),
    "opportunity_scans": ("off", "on"),
    "require_risk_review": ("off", "on"),
}
_AUTONOMY_CATS = ("bills_renewals", "price_watch")


def _autonomy_mode_call(home: Path, key: str | None = None, value=None):
    script = home / "scripts" / "rubyctl.py"
    env = _child_env(home)
    if not script.is_file() or script.is_symlink() or env is None:
        return _fail("autonomy_mode_unavailable")
    argv = [_child_python(), "-I", "-B", str(script), "autonomy"]
    if key is not None:
        arg_val = ",".join(value) if key == "scan_categories" else str(value)
        argv.extend([_AUTONOMY_CLI[key], arg_val])
    else:
        argv.append("status")
    argv.extend(["--data-dir", str(home / "workspace"), "--json"])
    try:
        child = subprocess.run(argv, capture_output=True, env=env, timeout=15, cwd=str(home), **_child_options())
        if child.returncode or len(child.stdout) > 65536:
            return _fail("autonomy_mode_unavailable")
        result = json.loads(child.stdout)
        if not isinstance(result, dict) or not result.get("ok") or not isinstance(result.get("autonomy"), dict):
            return _fail("autonomy_mode_unavailable")
        return {"ok": True, "contract": "ruby-autonomy-mode/v1", "autonomy": result["autonomy"],
                "actions": result.get("actions") or [], "opportunities": result.get("opportunities") or [],
                "target_profile": TARGET_PROFILE}
    except (OSError, ValueError, subprocess.SubprocessError):
        return _fail("autonomy_mode_unavailable")


@router.get("/autonomy-mode")
async def autonomy_mode_state(request: Request):
    scope = _scope()
    if scope["state"] != "ruby":
        return _fail(scope["state"])
    if _caller(request) is None:
        return _fail("caller_unknown")
    return await run_in_threadpool(_autonomy_mode_call, scope["home"])


@router.post("/autonomy-mode")
async def autonomy_mode_change(request: Request):
    doc, err = await _body(request)
    if err:
        return _fail(err)
    scope, fail = _mission_scoped(doc)
    if fail:
        return fail
    if _caller(request) is None:
        return _fail("caller_unknown")
    if set(doc) != {"target_profile", "key", "value"}:
        return _fail("invalid:payload")
    key, value = doc.get("key"), doc.get("value")
    if key == "scan_categories":
        if (not isinstance(value, list) or not 1 <= len(value) <= len(_AUTONOMY_CATS)
                or not all(isinstance(c, str) and c in _AUTONOMY_CATS for c in value)
                or len(set(value)) != len(value)):
            return _fail("invalid:payload")
    elif key in _AUTONOMY_VALID:
        if not isinstance(value, str) or value not in _AUTONOMY_VALID[key]:
            return _fail("invalid:payload")
    else:
        return _fail("invalid:payload")
    return await run_in_threadpool(_autonomy_mode_call, scope["home"], key, value)


# Opt-in GLiDE 9B local triage tier settings (off by default).
_TRIAGE_CLI = {"mode": "mode", "threshold": "threshold", "endpoint": "endpoint", "fail_open": "fail-open"}
_TRIAGE_MODES = ("off", "glide9_triage")
_TRIAGE_TOGGLES = ("off", "on")
_TRIAGE_EP_RE = re.compile(r"^(?:localhost|127\.0\.0\.1|10\.\d{1,3}\.\d{1,3}\.\d{1,3}|192\.168\.\d{1,3}\.\d{1,3}):(\d{2,5})$")


def _triage_mode_call(home: Path, key: str | None = None, value=None):
    script = home / "scripts" / "rubyctl.py"
    env = _child_env(home)
    if not script.is_file() or script.is_symlink() or env is None:
        return _fail("triage_mode_unavailable")
    argv = [_child_python(), "-I", "-B", str(script), "triage"]
    if key is not None:
        argv.extend([_TRIAGE_CLI[key], str(value)])
    else:
        argv.append("status")
    argv.extend(["--data-dir", str(home / "workspace"), "--json"])
    try:
        child = subprocess.run(argv, capture_output=True, env=env, timeout=15, cwd=str(home), **_child_options())
        if child.returncode or len(child.stdout) > 16384:
            return _fail("triage_mode_unavailable")
        result = json.loads(child.stdout)
        if not isinstance(result, dict) or not result.get("ok") or not isinstance(result.get("triage"), dict):
            return _fail("triage_mode_unavailable")
        return {"ok": True, "contract": "ruby-triage-mode/v1", "triage": result["triage"],
                "target_profile": TARGET_PROFILE}
    except (OSError, ValueError, subprocess.SubprocessError):
        return _fail("triage_mode_unavailable")


@router.get("/triage-mode")
async def triage_mode_state(request: Request):
    scope = _scope()
    if scope["state"] != "ruby":
        return _fail(scope["state"])
    if _caller(request) is None:
        return _fail("caller_unknown")
    return await run_in_threadpool(_triage_mode_call, scope["home"])


@router.post("/triage-mode")
async def triage_mode_change(request: Request):
    doc, err = await _body(request)
    if err:
        return _fail(err)
    scope, fail = _mission_scoped(doc)
    if fail:
        return fail
    if _caller(request) is None:
        return _fail("caller_unknown")
    if set(doc) != {"target_profile", "key", "value"}:
        return _fail("invalid:payload")
    key, value = doc.get("key"), doc.get("value")
    if key == "mode":
        if not isinstance(value, str) or value not in _TRIAGE_MODES:
            return _fail("invalid:payload")
    elif key == "threshold":
        if type(value) is bool or not isinstance(value, (int, float)) or not 0.05 <= float(value) <= 0.80:
            return _fail("invalid:payload")
    elif key == "endpoint":
        m = _TRIAGE_EP_RE.fullmatch(value.strip()) if isinstance(value, str) else None
        if not m or not 1024 <= int(m.group(1)) <= 65535:
            return _fail("invalid:payload")
    elif key == "fail_open":
        if not isinstance(value, str) or value not in _TRIAGE_TOGGLES:
            return _fail("invalid:payload")
    else:
        return _fail("invalid:payload")
    return await run_in_threadpool(_triage_mode_call, scope["home"], key, value)


# ---------- Ruby Spaces (ruby-spaces/v1) ----------
#
# * Ruby's ``ruby_spaces.py`` bridge owns the data, the rules, owner enrollment and normalization. This plugin
#   holds first-use reviews in memory, identifies the caller and runs the bridge from the files pinned in
#   ``spaces_trust.json``: a flat object {core file: sha256 hex}. No valid pin file = ``spaces_unpinned``.
# * ``_spaces_who`` is stricter than ``_caller``. ``desktop`` is a verified native owner grant for this very profile, or
#   the loopback session token presented directly on this machine by something other than a browser. ``web`` is an
#   unexpired cookie login behind the host's sign-in gate; it is never promoted, and Ruby still refuses it until the
#   operator enrolls that login locally. Hosted, service-token, deployment-token, bearer and mixed callers are refused.
# * The operator's operations (enable, disable, grant, revoke, owner) and ``tick`` have no route.
# * A browser gets the one profile its dashboard serves. An address that names a profile is refused, even Ruby's own.
#   The Desktop names its profile on every call; the host resolves that name before the scope is checked here.
# * A browser write must be JSON from this page's own origin. Every answer is ``no-store``. A ``spaces_unavailable``
#   answer to ``confirm`` means that the outcome is not known.

SPACES_CONTRACT = "ruby-spaces/v1"
SPACES_ENTRY = "ruby_spaces.py"
SPACES_TRUST_FILE = Path(__file__).resolve().with_name("spaces_trust.json")
SPACES_MOBILE_FILE = Path(__file__).resolve().with_name("spaces_mobile.js")
SPACES_BODY_MAX = 48 * 1024
SPACES_OUT_MAX = 1024 * 1024
SPACES_ASSET_MAX = 512 * 1024
SPACES_TIMEOUT_S = 20.0
SPACES_CHANGES = ("create", "revise", "add", "update", "remove", "archive", "restore", "duplicate", "undo",
                  "preferences", "describe", "redesign")
SPACES_REPLY = {   # op -> the exact keys (and types) of Ruby's answer beside ``ok``; anything else is dropped
    "assistant": {"result": dict}, "news": {"result": dict},
    "status": {"enabled": bool, "contract": str}, "list": {"spaces": list}, "show": {"space": dict},
    "export": {"definition": dict}, "preview": {"token": str, "summary": str, "change": dict, "expires": int},
    "confirm": {"id": str, "rev": int}, "cancel": {},
}
SPACES_HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
                  "Cross-Origin-Resource-Policy": "same-origin"}
SPACES_PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="color-scheme" content="light dark">
<title>Ruby Spaces</title>
<script src="./mobile.js" nonce="{nonce}" defer></script>
</head>
<body>
<main id="spaces"></main>
<noscript>Ruby Spaces needs JavaScript.</noscript>
</body>
</html>
"""
STATUS.update({"needs_spaces": 501, "spaces_unpinned": 501, "spaces_unavailable": 503, "wrong_origin": 403,
               "wrong_type": 415, "not_enrolled": 403, "row_not_found": 404})
_spaces_key = secrets.token_bytes(32)   # this process only: a restarted dashboard means a fresh review


def _load_spaces_trust(path: Path) -> dict | None:
    """The validated ``{core file: sha256}`` of ``spaces_trust.json``, else ``None`` (unpinned)."""
    try:
        files = _preview_json(_read_pinned(path, MANIFEST_MAX).decode("utf-8"))
    except (OSError, ValueError, RecursionError):
        return None
    if SPACES_ENTRY not in files or len(files) > MISSION_TRUST_MAX_FILES:
        return None
    for rel, digest in files.items():
        if (rel != SPACES_ENTRY and (rel == MISSION_ENTRY or not _mission_rel_ok(rel))
                or not isinstance(digest, str) or len(digest) != 64 or not set(digest) <= _HEX):
            return None
    return files


SPACES_TRUST = _load_spaces_trust(SPACES_TRUST_FILE)


def _spaces_fail(code: str) -> JSONResponse:
    out = _fail(code)
    out.headers.update(SPACES_HEADERS)
    return out


def _spaces_session(*parts) -> str:
    """An opaque name for the current login: keyed, so neither Ruby nor its store ever holds a token or its hash."""
    return hmac.new(_spaces_key, json.dumps(parts).encode("utf-8"), hashlib.sha256).hexdigest()


def _spaces_who(request: Request, home: Path) -> tuple[str, str, str] | None:
    """``(actor, caller, session)`` of a caller the host verified for this profile, else ``None``."""
    caller = _caller(request)
    if caller is None:
        return None
    headers = request.headers
    grant = getattr(request.state, "native_http_principal", None)
    session = getattr(request.state, "session", None)
    if grant is not None:
        return ("desktop", caller, _spaces_session("native", caller)) if Path(grant["profile_id"]) == home else None
    if session is not None:
        expires, token = getattr(session, "expires_at", None), getattr(session, "access_token", None)
        if (getattr(request.app.state, "auth_required", False) is not True
                or session.provider in ("", "session-token")   # the deployment's shared token names no person
                or "authorization" in headers or "x-hermes-session-token" in headers   # not the cookie login
                or type(expires) is not int or expires <= time.time() or not isinstance(token, str) or not token):
            return None
        return "web", caller, _spaces_session("session", caller, token)
    # ``_caller`` matched the loopback session token. A page on this machine can hold it too, so anything that a browser
    # or a proxy adds is refused.
    if (request.client is None or request.client.host not in ("127.0.0.1", "::1")
            or headers.getlist("sec-fetch-site") not in ([], ["none"])
            or any(k in ("origin", "cookie", "forwarded", "x-real-ip") or k.startswith("x-forwarded-") for k in headers)):
        return None
    return "desktop", caller, _spaces_session("loopback", caller)


def _spaces_refusal(request: Request, who: tuple | None) -> str | None:
    """Why this caller gets nothing here, or ``None``."""
    if who is None:
        return "caller_unknown"
    return "wrong_profile" if who[0] == "web" and "profile" in request.query_params else None


def _spaces_origin(value: str) -> tuple | None:
    """``(scheme, host, port)`` of one serialized http(s) origin, else ``None``."""
    try:
        u = urlsplit(value)
        port = u.port
    except ValueError:
        return None
    if u.scheme not in ("http", "https") or not u.hostname or value.lower() != f"{u.scheme}://{u.netloc}".lower() \
            or "@" in u.netloc:
        return None
    return u.scheme, u.hostname, port or (443 if u.scheme == "https" else 80)


def _spaces_own_origin(request: Request) -> bool:
    """A browser write from this listener's own page: exactly one Origin naming the host the browser addressed. The
    scheme must match too, unless the browser itself says ``same-origin`` (a TLS proxy in front: the app sees http)."""
    origins, sites = request.headers.getlist("origin"), request.headers.getlist("sec-fetch-site")
    if len(origins) != 1 or sites not in ([], ["same-origin"]):
        return False
    got = _spaces_origin(origins[0])
    scheme = got[0] if got and sites else request.url.scheme
    return got is not None and got == _spaces_origin(f"{scheme}://{request.headers.get('host', '')}")


def _spaces_check(doc: dict) -> str | None:
    """The contract's request shapes a dashboard may send; Ruby checks the contents again."""
    op = doc.get("op")
    if op == "first_preview":
        change = doc.get("change")
        if set(doc) == {"op", "change"} and type(change) is dict:
            if (set(change) == {"kind", "definition"} and change["kind"] == "create"
                    and type(change["definition"]) is dict):
                return None
            if set(change) == {"kind", "text"} and change["kind"] == "describe" and type(change["text"]) is str:
                return None
        return "invalid:payload"
    if op in ("first_confirm", "first_cancel"):
        if (set(doc) == {"op", "token"} and type(doc["token"]) is str
                and re.fullmatch(r"[A-Za-z0-9_-]{43}", doc["token"])):
            return None
        return "invalid:payload"
    if op == "assistant":
        if set(doc) == {"op", "intent"} and type(doc["intent"]) is dict:
            return None
        if (set(doc) == {"op", "ticket"} and type(doc["ticket"]) is str
                and re.fullmatch("[0-9a-f]{32}", doc["ticket"])):
            return None
        return "invalid:payload"
    if op == "news":
        action = doc.get("action")
        if type(action) is not str:
            return "invalid:payload"
        shape = {"read": {}, "save": {"story": str}, "unsave": {"story": str}, "refresh": {},
                 "settings_confirm": {"token": str},
                 "settings_preview": {"focus": str, "daily": bool, "brief": bool, "zone": str}}.get(action)
        if shape is None:
            return "invalid:payload"
        if action == "settings_preview" and "interests" in doc:
            items = doc["interests"]
            if type(items) is not list or len(items) > 8 or any(type(v) is not str or not 2 <= len(v) <= 48 for v in items):
                return "invalid:payload"
            shape["interests"] = list
        shape.update(op=str, action=str, id=str)
        if action not in ("read", "settings_confirm"):
            shape["version"] = int
        if (doc.keys() != shape.keys() or any(type(doc[k]) is not typ for k, typ in shape.items())
                or not 0 < len(doc["id"]) <= 256
                or action == "settings_confirm" and not re.fullmatch(r"[A-Za-z0-9_-]{43}", doc["token"])):
            return "invalid:payload"
        return None
    fields = {"list": set(), "show": {"id"}, "export": {"id"}, "preview": {"change"}, "confirm": {"token"},
              "cancel": {"token"}}.get(op) if isinstance(op, str) else None
    if fields is None:
        return "invalid:op"
    optional = {"list": {"archived"}, "show": {"offset"}}.get(op, set())
    if not fields | {"op"} <= set(doc) <= fields | optional | {"op"}:
        return "invalid:payload"
    change = doc.get("change")
    ok = (all(isinstance(doc[k], str) and 1 <= len(doc[k]) <= 256 for k in fields & {"id", "token"})
          and type(doc.get("archived", False)) is bool
          and type(doc.get("offset", 0)) is int and doc.get("offset", 0) >= 0
          and (op != "preview" or isinstance(change, dict) and change.get("kind") in SPACES_CHANGES))
    return None if ok else "invalid:payload"


def _spaces_keep(home: Path, who: tuple, event: str, out: dict) -> bool:
    """The only pending state before first creation. Keep immutable JSON, never the submitted description.
    The public token is just a single-use lookup key; no client-supplied review crosses into the bridge.
    """
    change, token, binding = out["change"], out["token"], out.get("binding")
    if (not re.fullmatch(r"[A-Za-z0-9_-]{43}", token) or not isinstance(binding, str)
            or not re.fullmatch(r"[a-f0-9]{64}", binding) or set(change) != {"kind", "definition"}
            or change["kind"] != "create" or type(change["definition"]) is not dict):
        return False
    review = json.dumps(dict(event=event, change=change, expires=out["expires"], binding=binding))
    key = _spaces_session("first", token)
    with _lock:
        now = time.monotonic()
        for stale, (deadline, *_) in list(_first_pending.items()):
            if deadline <= now:
                del _first_pending[stale]
        if len(_first_pending) >= 32:
            del _first_pending[next(iter(_first_pending))]
        _first_pending[key] = (now + INTENT_TTL_S, home, who, review)
    return True


def _spaces_take(home: Path, who: tuple, token: str) -> dict | None:
    with _lock:
        item = _first_pending.pop(_spaces_session("first", token), None)
    if item is None or item[0] <= time.monotonic() or item[1:3] != (home, who):
        return None
    return json.loads(item[3])


def _spaces_call(home: Path, who: tuple, req: dict) -> dict:
    """Run Ruby's bridge once for this caller; fixed codes only on failure."""
    op, review = req["op"], None
    if op in ("first_preview", "first_confirm", "first_cancel"):
        if who[0] != "desktop" or sys.platform != "darwin":
            return {"ok": False, "code": "forbidden"}
        if op != "first_preview":
            review = _spaces_take(home, who, req["token"])
            if review is None:
                return {"ok": False, "code": "unknown_token"}
    if not SPACES_TRUST:
        return {"ok": False, "code": "spaces_unpinned"}
    files, bad = _provider_files(home, SPACES_TRUST, optional=SPACES_ENTRY)
    if bad:
        return {"ok": False, "code": "needs_spaces" if bad in ("host_absent", "needs_providers") else bad}
    failed = {"ok": False, "code": "spaces_unavailable"}
    env = _child_env(home)
    snap = _mission_snapshot(home, files, prefix="rc-spaces-") if env is not None else None
    if snap is None:
        return failed
    actor, caller, session = who
    envelope = {"actor": actor, "caller": caller, "session": session, "event": secrets.token_hex(16), "request": req}
    if review is not None:
        envelope["first_review"] = review
    argv = [_child_python(), "-I", "-B", *(["-X", "utf8"] if _WINDOWS else []), str(snap / SPACES_ENTRY)]
    try:
        p = subprocess.run(argv, input=json.dumps(envelope), capture_output=True, env=env, timeout=SPACES_TIMEOUT_S,
                           cwd=str(home), **{**_child_options(), "encoding": "utf-8"})   # whatever the host's locale
        if len(p.stdout.encode("utf-8")) > SPACES_OUT_MAX:
            return failed
        out = _preview_json(p.stdout)
    except (OSError, ValueError, RecursionError, subprocess.SubprocessError):
        return failed
    finally:
        shutil.rmtree(snap, ignore_errors=True)
    if out.get("ok") is False and _code_ok(out.get("code")):
        return {"ok": False, "code": out["code"]}
    shape = SPACES_REPLY[op.removeprefix("first_")]
    if (p.returncode or out.get("ok") is not True or any(type(out.get(k)) is not t for k, t in shape.items())
            or out.get("contract", SPACES_CONTRACT) != SPACES_CONTRACT):
        return failed
    if op == "first_preview" and not _spaces_keep(home, who, envelope["event"], out):
        return failed
    if (op == "status" and actor == "desktop" and sys.platform == "darwin"
            and not out["enabled"] and out.get("first_use") is True):
        shape = {**shape, "first_use": bool}
    return {"ok": True, **{k: out[k] for k in shape}}


async def _spaces_answer(home: Path, who: tuple, req: dict) -> JSONResponse:
    res = await run_in_threadpool(_spaces_call, home, who, req)
    return JSONResponse(res, headers=SPACES_HEADERS) if res["ok"] else _spaces_fail(res["code"])


@router.get("/spaces/status")
async def spaces_status(request: Request):
    scope = _scope()
    if scope["state"] != "ruby":
        return _spaces_fail(scope["state"])
    who = _spaces_who(request, scope["home"])
    refused = _spaces_refusal(request, who)
    if refused:
        return _spaces_fail(refused)
    if request.headers.getlist("sec-fetch-site") not in ([], ["none"], ["same-origin"]):
        return _spaces_fail("wrong_origin")
    return await _spaces_answer(scope["home"], who, {"op": "status"})


@router.post("/spaces/request")
async def spaces_request(request: Request):
    doc, err = await _body(request, strict=True, limit=SPACES_BODY_MAX)
    scope = _scope()
    if scope["state"] != "ruby":
        return _spaces_fail(scope["state"])
    who = _spaces_who(request, scope["home"])   # after the body: a login that ran out meanwhile is refused
    refused = _spaces_refusal(request, who)
    if refused:
        return _spaces_fail(refused)
    if who[0] == "web" and not _spaces_own_origin(request):
        return _spaces_fail("wrong_origin")
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        return _spaces_fail("wrong_type")
    if (not err and doc.get("op") in ("first_preview", "first_confirm", "first_cancel")
            and (who[0] != "desktop" or sys.platform != "darwin")):
        return JSONResponse({"ok": False, "code": "forbidden"}, status_code=403, headers=SPACES_HEADERS)
    bad = err or _spaces_check(doc)
    if bad:
        return _spaces_fail(bad)
    return await _spaces_answer(scope["home"], who, doc)


def _spaces_asset(request: Request) -> tuple[bytes | None, JSONResponse | None]:
    """The mobile script for a signed-in browser on the Ruby profile, else the refusal."""
    scope = _scope()
    if scope["state"] != "ruby":
        return None, _spaces_fail(scope["state"])
    who = _spaces_who(request, scope["home"])
    refused = _spaces_refusal(request, who if who and who[0] == "web" else None)
    if refused:
        return None, _spaces_fail(refused)
    try:
        return _read_pinned(SPACES_MOBILE_FILE, SPACES_ASSET_MAX), None
    except OSError:
        return None, _spaces_fail("needs_spaces")


@router.get("/spaces/mobile")
async def spaces_mobile(request: Request):
    """The page itself holds nothing private: its script asks ``/spaces/status`` and ``/spaces/request``."""
    _, fail = _spaces_asset(request)
    if fail:
        return fail
    from fastapi.responses import HTMLResponse   # here: scripts/rc_plugin_loader.py stands in for JSONResponse only
    nonce = secrets.token_urlsafe(24)
    policy = (f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; img-src data:; connect-src 'self'; "
              "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
    # Under ``no-referrer`` a browser sends ``Origin: null`` with the page's own writes. ``same-origin`` keeps the real
    # origin there and still tells other sites nothing.
    return HTMLResponse(SPACES_PAGE.format(nonce=nonce), headers={
        **SPACES_HEADERS, "Referrer-Policy": "same-origin", "Content-Security-Policy": policy})


@router.get("/spaces/mobile.js")
async def spaces_mobile_script(request: Request):
    body, fail = _spaces_asset(request)
    if fail:
        return fail
    if request.headers.getlist("sec-fetch-site") not in ([], ["none"], ["same-origin"]):
        return _spaces_fail("wrong_origin")
    from fastapi.responses import Response
    return Response(body, media_type="text/javascript", headers=SPACES_HEADERS)


# ---------- Conversation memory: only the native profile owner or direct local Desktop ----------
_CM_REVIEWS = {}
_CM_LOCK = threading.Lock()
_CM_TTL = 120


def _cm_response(body, status=200):
    return JSONResponse(body, status_code=status, headers={"Cache-Control": "no-store", "Vary": "Authorization"})


def _cm_refuse(code, status=409):
    return _cm_response({"ok": False, "code": code}, status)


def _cm_admit(request, home):
    caller = _caller(request)
    if not caller or getattr(request.state, "session", None) is not None:
        return None
    grant = getattr(request.state, "native_http_principal", None)
    if grant is not None:
        return caller if grant.get("profile_id") == str(home) else None
    if (not request.client or request.client.host not in {"127.0.0.1", "::1"}
            or any(k in ("origin", "cookie", "sec-fetch-site", "forwarded", "x-real-ip")
                   or k.startswith("x-forwarded-") for k in request.headers)):
        return None
    return caller


def _cm_dispatch(home, caller, op, doc):
    with _CM_LOCK:
        try:
            if _scope() != {"profile": TARGET_PROFILE, "target": TARGET_PROFILE, "home": home, "state": "ruby"}:
                return _cm_refuse("wrong_profile", 403)
            now = time.monotonic()
            for key, row in list(_CM_REVIEWS.items()):
                if row[0] <= now:
                    del _CM_REVIEWS[key]
            if op == "preview":
                keys = {"mode", "revision"}
                if doc.get("mode") == "custom":
                    keys.update(("window", "threshold"))
                if (set(doc) != keys or type(doc["mode"]) is not str or type(doc["revision"]) is not str
                        or any(type(doc[k]) is not int for k in keys & {"threshold", "window"})):
                    return _cm_refuse("invalid_request", 400)
                plan = _cm_run(home, op, doc)
                if len(_CM_REVIEWS) >= 64:
                    return _cm_refuse("busy")
                token = secrets.token_hex(32)
                _CM_REVIEWS[token] = (time.monotonic() + _CM_TTL, home, caller, dict(doc), dict(plan))
                return _cm_response({"ok": True, **plan, "review": token, "expires": int(time.time()) + _CM_TTL})
            if op == "confirm":
                if set(doc) != {"review"} or type(doc["review"]) is not str or not re.fullmatch("[a-f0-9]{64}", doc["review"]):
                    return _cm_refuse("invalid_request", 400)
                row = _CM_REVIEWS.get(doc["review"])
                if row is None or row[1:3] != (home, caller):
                    return _cm_refuse("expired")
                del _CM_REVIEWS[doc["review"]]
                state = _cm_run(home, op, row[3], row[4], row[0])
            else:
                state = _cm_run(home, op)
            return _cm_response({"ok": True, **state, "usage": _cm_usage(home)})
        except ValueError as exc:
            code = str(exc)
            if code in {"stale_revision", "config_changed", "stale", "expired"}:
                return _cm_refuse(code)
            if code == "unsupported_host" and op == "state":
                return _cm_refuse(code, 404)
            if code in _CM_CODES and code not in {"write_failed", "verify_failed"}:
                return _cm_refuse(code, 400)
            return _cm_refuse("unavailable", 503)
        except Exception:  # The details of a config failure can include unrelated private fields.
            return _cm_refuse("unavailable", 503)


async def _cm_http(request, op):
    scope = _scope()
    if scope["state"] != "ruby":
        return _cm_refuse("wrong_profile", 403)
    who = _cm_admit(request, scope["home"])
    if not who:
        return _cm_refuse("caller_unknown", 403)
    doc = {}
    if op != "state":
        if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
            return _cm_refuse("invalid_request", 400)
        doc, error = await _body(request, strict=True)
        if error:
            return _cm_refuse("invalid_request", 400)
    return await run_in_threadpool(_cm_dispatch, scope["home"], who, op, doc)


@router.get("/conversation-memory")
async def conversation_memory_state(request: Request):
    return await _cm_http(request, "state")


@router.post("/conversation-memory/preview")
async def conversation_memory_preview(request: Request):
    return await _cm_http(request, "preview")


@router.post("/conversation-memory/confirm")
async def conversation_memory_confirm(request: Request):
    return await _cm_http(request, "confirm")


# Every code this engine can report or raise. Anything else (a host error may quote a value) becomes unsupported_host.
_CM_CODES = frozenset({
    "unsafe_path", "config_missing", "config_unreadable", "config_read_only", "config_changed", "bad_config",
    "config_aliases", "config_ignored", "managed", "unsupported_host", "unsupported_engine", "compression_disabled",
    "model_unset", "provider_unresolved", "route_ambiguous", "capacity_unknown", "catalog_unreadable",
    "below_host_minimum",
    "invalid_payload", "stale_revision", "unsupported_mode", "automatic_unavailable", "invalid_window",
    "invalid_threshold", "threshold_not_effective", "config_busy", "write_failed", "verify_failed"})
_CM_HELPER = "9b83c270b98cdd4025ec0ad238669d5194a9846590804b9c688b5d2660253724"


def _cm_run(home, op, doc=None, plan=None, until=None):
    """Invoke only the matching Ruby adapter, never the profile's mutable script in place."""
    import hermes_constants
    script = home / "scripts/ruby/conversation_memory.py"
    env = _child_env(home)
    try:
        if env is None or not _real_dir(script.parent.lstat()) or not _single_file(script):
            raise ValueError("unsupported_host")
        body = _read_pinned(script, 128 * 1024)
    except OSError:
        raise ValueError("unsupported_host") from None
    if hashlib.sha256(body).hexdigest() != _CM_HELPER:
        raise ValueError("unsupported_host")
    root = Path(hermes_constants.__file__).resolve().parent
    env.update(HERMES_DISABLE_LAZY_INSTALLS="1", UV_OFFLINE="1", PIP_NO_INDEX="1", RUBY_NO_NETWORK="1")
    for key in ("HERMES_MANAGED", "HERMES_MANAGED_DIR", "HERMES_IGNORE_USER_CONFIG", "HERMES_CONFIG_BACKEND"):
        if key in os.environ:
            env[key] = os.environ[key]
    snap = _mission_snapshot(home, {"memory.py": body}, prefix="rc-memory-")
    if snap is None:
        raise ValueError("unsafe_path")
    try:
        res = subprocess.run(_child_argv(snap / "memory.py", str(root)), cwd=snap, env=env,
                             input=json.dumps({"op": op, "doc": doc, "plan": plan, "until": until}),
                             capture_output=True, timeout=20, **_child_options())
        if res.returncode or len(res.stdout) > 32768:
            raise ValueError("verify_failed")
        out = json.loads(res.stdout)
        if "error" in out:
            raise ValueError(out["error"])
        return out["result"]
    finally:
        shutil.rmtree(snap, ignore_errors=True)


# ---------- conversation memory: Bot Chat context usage (ruby-context/v1 ``usage``) ----------
#
# Numbers only, from the metadata Hermes stores beside Ruby's own Bot Chat. The store is opened in a short-lived child
# process, never here: closing a second descriptor in the dashboard process would drop the POSIX locks Hermes holds on
# the same file. The child neither creates nor changes a SQLite sidecar (``readonly_shm`` beside a WAL it has locked in
# place, ``immutable`` only when no sidecar exists). Its authorizer refuses every table and column not listed below, so
# messages, prompts and routing stay unreadable. Session ids never leave the child.

_CM_USAGE_TIMEOUT_S = 6.0
_CM_USAGE_HISTORY_MAX = 50
_CM_USAGE_MAX_INT = 10 ** 9
_CM_USAGE_WORKER = r'''
import fcntl, json, os, resource, signal, sqlite3, sys

signal.alarm(5)
resource.setrlimit(resource.RLIMIT_CPU, (3, 3))
resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))   # no regular file can be written by this process
READS = {
    "sessions": {"id", "title", "archived", "chat_id", "chat_type", "session_key", "user_id", "profile_name", "source",
                 "parent_session_id", "ended_at", "end_reason", "model", "model_config", "compression_count"},
    "state_meta": {"key", "value"},
    "session_model_usage": {"session_id", "task", "last_seen", "api_call_count"},
}


def authorize(action, a, b, db, trigger):
    if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_FUNCTION):
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_READ and b in READS.get(a, ()):
        return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


def one(sql, *args):
    rows = c.execute(sql, args).fetchmany(2)
    return rows[0] if len(rows) == 1 else None


def optional(sql, *args):
    """A column or table an older store does not have reads as unknown."""
    try:
        row = one(sql, *args)
    except sqlite3.OperationalError:
        return None
    return row[0] if row else None


def bot_chat():
    """The current transcript of the one live, receipt-bound, local Bot Chat of this profile, else None."""
    named = one("SELECT id, chat_id FROM sessions WHERE title = 'Bot Chat' AND archived = 0")
    if named is None or not named[1]:
        return None
    owner = named[1]
    receipt = one("SELECT json_extract(value, '$.session_id'), json_extract(value, '$.principal_id'), "
                  "json_extract(value, '$.route'), json_extract(value, '$.entry.session_id'), "
                  "json_extract(value, '$.lineage') FROM state_meta WHERE key = ? AND json_valid(value)",
                  "gateway.local_policy.v1:" + owner)
    if receipt is None or receipt[0] != owner or not all(isinstance(v, str) for v in receipt[1:4]):
        return None
    _, principal, route, tip, stored = receipt
    lineage = json.loads(stored) if isinstance(stored, str) else [owner]
    if not isinstance(lineage, list) or named[0] not in lineage or lineage[-1] != tip:
        return None
    if not route.startswith(("agent:ruby:local:", "agent:main:local:")):
        return None
    row = one("SELECT chat_id, session_key, user_id, chat_type, profile_name, archived, end_reason "
              "FROM sessions WHERE id = ?", tip)
    if row is None or row[:4] != (owner, route, principal, "dm") or row[4] not in (None, "", "ruby"):
        return None
    return None if row[5] or row[6] == "compression" else tip


def rotations(tip):
    """When each older-style compression closed the previous part of this transcript, newest first."""
    found, seen = [], {tip}
    while len(seen) < 1000:
        row = one("SELECT p.id, p.ended_at FROM sessions s JOIN sessions p ON p.id = s.parent_session_id "
                  "WHERE s.id = ? AND p.end_reason = 'compression' AND COALESCE(s.source, '') != 'tool' "
                  "AND (s.model_config IS NULL OR (json_valid(s.model_config) "
                  "AND COALESCE(json_extract(s.model_config, '$._branched_from'), '') != p.id "
                  "AND COALESCE(json_extract(s.model_config, '$._delegate_from'), '') != p.id "
                  "AND COALESCE(json_extract(s.model_config, '$._reset_from'), '') != p.id))", tip)
        if row is None or row[0] in seen:
            break
        tip = row[0]
        seen.add(tip)
        found.append(row[1])
    return found


def read():
    tip = bot_chat()
    if tip is None:
        return None
    keys = ("_usage_anchor.prompt_tokens", "_usage_anchor.base_count", "_usage_anchor.base_last_fp",
            "_usage_anchor.base_prefix_fp", "_context_route.model", "_context_route.context_length",
            "_proactive_prune_cold_credit")
    row = one("SELECT model, " + ", ".join("json_extract(model_config, '$.%s')" % k for k in keys)
              + " FROM sessions WHERE id = ? AND json_valid(model_config)", tip)
    model, prompt, base, last_fp, prefix_fp, ran, window, credit = row or (None,) * 8
    priced = bool(base and isinstance(last_fp, str) and last_fp and isinstance(prefix_fp, str) and prefix_fp)
    return {
        "used": prompt if priced else None,
        "repriced": bool(credit),
        "limit": window if model and ran == model else None,
        "as_of": optional("SELECT MAX(last_seen) FROM session_model_usage WHERE session_id = ? AND task = ''", tip),
        "compressions": optional("SELECT compression_count FROM sessions WHERE id = ?", tip),
        "summarized": bool(optional("SELECT SUM(api_call_count) FROM session_model_usage "
                                    "WHERE session_id = ? AND task = 'compression'", tip)),
        "rotations": rotations(tip),
    }


try:
    if len(sys.argv) > 2:
        # SQLite's own SHARED lock range, held until exit: the last writer to close cannot remove the WAL meanwhile,
        # and a read that finds no WAL would create an empty one.
        held = os.open(sys.argv[2], os.O_RDONLY | os.O_NOFOLLOW)
        fcntl.lockf(held, fcntl.LOCK_SH | fcntl.LOCK_NB, 510, 0x40000002)
        for suffix in ("-wal", "-shm"):
            os.lstat(sys.argv[2] + suffix)
    c = sqlite3.connect(sys.argv[1], uri=True, timeout=0.5)
    c.execute("PRAGMA query_only=ON")
    c.execute("PRAGMA temp_store=MEMORY")
    c.execute("BEGIN")   # one snapshot for every query
    c.set_authorizer(authorize)
    sys.stdout.write(json.dumps(read()))
except Exception:
    sys.exit(1)
'''


def _cm_usage_files(home):
    """Identity of Ruby's ``state.db`` and its sidecars by ``lstat`` alone, or ``None`` when one is unsafe."""
    import stat
    found = {}
    if not stat.S_ISDIR(home.lstat().st_mode):
        return None
    for suffix in ("", "-wal", "-shm", "-journal"):
        try:
            st = (home / ("state.db" + suffix)).lstat()
        except FileNotFoundError:
            continue
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
            return None
        found[suffix] = (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns)
    return found if "" in found else None


def _cm_usage_target(home, live) -> list:
    """The child's arguments: a live WAL is read under a lock on the file, a closed store as an unchanging file."""
    db = home / "state.db"
    return [db.as_uri() + "?mode=ro&readonly_shm=1", str(db)] if live else [db.as_uri() + "?mode=ro&immutable=1"]


def _cm_usage_read(home) -> "dict | None":
    """The child's answer, or ``None`` for anything that is not a consistent, side-effect free read."""
    import json
    import os
    import subprocess
    import sys
    if os.name == "nt" or home.name != "ruby" or home.parent.name != "profiles":
        return None   # Windows: the child's write limits above do not exist there
    try:
        before = _cm_usage_files(home)
        if before is None:
            return None
        live = set(before) == {"", "-wal", "-shm"}
        if not live and set(before) != {""}:
            return None   # a rollback journal or half a WAL: reading it needs a recovery write
        got = subprocess.run([sys.executable, "-I", "-S", "-B", "-c", _CM_USAGE_WORKER, *_cm_usage_target(home, live)],
                             stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             timeout=_CM_USAGE_TIMEOUT_S, env={"PATH": "/usr/bin:/bin"}, check=False)
        after = _cm_usage_files(home)
        if got.returncode != 0 or after is None:
            return None
        # A live WAL has its own snapshot; only a replaced file matters. ``immutable`` has none: nothing may move.
        if (any(after.get(k, ())[:2] != v[:2] for k, v in before.items()) if live else after != before):
            return None
        doc = json.loads(got.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    return doc if isinstance(doc, dict) else None


def _cm_usage(home: "Path") -> dict:
    """``usage`` of ``GET /conversation-memory``: what Hermes last measured in Ruby's own Bot Chat.

    ``used`` is the prompt size the provider reported for the last kept reply (``estimate`` once Hermes has adjusted
    such a figure itself), never a running total; it is null from a compression until the next reply. ``as_of`` is the
    time of the last recorded reply. ``limit`` is the window Hermes confirmed for the model it last ran. Each
    ``history`` item is ``count`` compressions that completed at ``at``; Hermes dates only the older kind, which moved
    the chat to a new session, so the list can be shorter than ``compressions``. Anything unproven is null."""
    import math
    import time
    out = {"used": None, "limit": None, "as_of": None, "compressions": None, "history": [], "basis": "unknown"}
    doc = _cm_usage_read(home)
    if doc is None:
        return out

    def whole(value, low=1):
        return value if type(value) is int and low <= value <= _CM_USAGE_MAX_INT else None

    def when(value):
        ok = type(value) in (int, float) and math.isfinite(value) and 0 < value <= time.time() + 60
        return int(value) if ok else None

    used, as_of, limit = whole(doc.get("used")), when(doc.get("as_of")), whole(doc.get("limit"))
    if used is not None and as_of is not None:   # an undated figure may have been copied from an earlier session
        out.update(used=used, as_of=as_of, basis="estimate" if doc.get("repriced") else "prompt")
    if limit is not None and (out["used"] is None or out["used"] <= limit):
        out["limit"] = limit
    rotations = doc.get("rotations") or []
    count = whole(doc.get("compressions"), 0)
    # Hermes started storing the count late and defaults it to 0: a figure its own records contradict is unknown.
    if count is not None and count >= len(rotations) and not (count == 0 and doc.get("summarized")):
        out["compressions"] = count
    events: dict = {}
    for at in map(when, rotations):
        if at is not None:
            events[at] = events.get(at, 0) + 1
    out["history"] = [{"at": at, "count": events[at]} for at in sorted(events)[-_CM_USAGE_HISTORY_MAX:]]
    return out

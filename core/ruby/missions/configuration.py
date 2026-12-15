"""Mission runtime configuration: the one opt-in document behind the worker, the local CLI and Controls.

``<data>/missions/runtime/config.json`` (``ruby.missions.runtime/1``) holds, under ONE compare-and-swap revision:
the explicit enablement and its consent time, lanes, narrowing caps, per-capability modes, the retention choice,
the exact public-research disclosure, the approved catalogs (``ruby.missions.catalog/1``) and the user-configured
local events (series + immutable original occurrence ids). Missing document = missions disabled; reading never
creates anything. Every accepted mutation bumps ``revision`` (stale intents are refused) and, when the derived engine
settings change, ``policy_revision`` (the engine's settings revision: pending approvals then die).

Rules enforced here (see the W2 runtime report for the decisions):

* Policy, inputs and cancellation never change before ``ruby.mission_bridge.invalidate(data, now=)`` returned; if
  that module is absent, only while ``<data>/mission_authority`` does not exist. Nothing here authorizes a write.
  Exception (restrictive requests: turning Missions off, narrowing a mode, removing an event, cancel, undo): when
  invalidation fails they still apply locally, behind a durable local fence (``runtime/fence.json``) written first.
  While the fence exists the gate is closed (``revocations_pending``) and no mission work runs; it is removed only
  by :func:`reconcile` once ``invalidate`` succeeds and the bridge reports nothing pending. Ruby never claims the
  external revocation happened: results only carry ``revocations_pending: true``.
* STOP consent: only an off -> on change, or an explicit local-CLI enable that confirms the exact STOP marker it
  showed (``stop_marker``), records a fresh consent time. A mode save never lifts a STOP. Enabling (or any widening)
  is refused with ``missions_held`` while Ruby's own control gate is held (HOLD, unreadable STOP, no control dir).
* Controls (``configure``) can change ``enabled`` and the four modes only; lanes, caps, expiry, catalogs, events,
  retention and the disclosure are local-CLI only. ``public_research`` above ``off`` needs a current exact
  disclosure (digest of every public host and URL), which only the interactive local CLI records.
* Events require a matching enrolled catalog. Identity is ``<series>:<occurrence>``, never a time.
* Gates (:func:`gate_state`): document present, unchanged and enabled; no HOLD, no unreadable STOP and no STOP
  since the last explicit enable; a firewall policy whose environment and profile match the enrollment; inside
  the user's hours. Each call re-reads everything (fresh), so a change mid-run closes the gate.
* Storage is owner-only on every platform through :mod:`ruby.missions.permissions` (POSIX modes and macOS
  extended ACLs; Windows owner, DACL, reparse points and NTFS persistent ACLs), no links, single-link regular
  files; unsafe entries are refused, never fixed.
"""
from __future__ import annotations

import copy
import hashlib
import importlib
import json
import os
import re
import secrets
import stat
import time as _time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from ruby import win_io
from ruby.missions import permissions, policy, research, store

SCHEMA = "ruby.missions.runtime/1"
DIRNAME = "runtime"
CONFIG = "config.json"
LOCK = "config.lock"
MAX_BYTES = 4 * 1024 * 1024
MAX_CATALOGS = 16
MAX_EVENTS = 64
LOCK_TIMEOUT_S = 10.0
AUTHORITY_DIR = "mission_authority"
BRIDGE_MODULE = "ruby.mission_bridge"
SUPPORTED_KINDS = ("conference", "meeting", "deadline", "comparison")
PRESET_SUGGESTED = {"local_brief": "auto", "local_drafts": "auto", "deadline_check": "auto"}
DISCLOSURE_VERSION = "ruby.missions.disclosure/2"   # /2: the disclosure text names network-visible metadata
FENCE = "fence.json"
FENCE_SCHEMA = "ruby.missions.fence/1"
HELD_GATES = ("held", "stop_invalid", "control_unavailable")
STOP_MAX = 64 * 1024
_MODE_RANK = {"off": 0, "ask": 1, "auto": 2}
_UNCHECKED = object()
_PART = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,62}")
_DOC_KEYS = {"schema", "revision", "policy_revision", "updated_at", "enabled", "consent_at", "profile",
             "environment", "lanes", "capabilities", "caps", "retention", "disclosure", "catalogs", "events",
             "retired"}
_EVENT_INPUT = {"series", "occurrence", "lane", "kind", "title", "deadline", "goals", "catalog_id"}


class ConfigError(Exception):
    """Refused; ``code`` is stable and content-free."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _iso(now: datetime) -> str:
    if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
        raise ConfigError("bad_now")
    return now.isoformat(timespec="seconds")


def _aware(text) -> datetime | None:
    if not isinstance(text, str) or len(text) > 40:
        return None
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    return dt if dt.tzinfo is not None and dt.utcoffset() is not None else None


def _int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


# ---------------------------------------------------------------- paths (never fixed up; unsafe = refused)

def _platform() -> None:
    """Every supported platform has an owner-only check (:mod:`ruby.missions.permissions`); anything else (no
    POSIX ``getuid``, not Windows) fails closed."""
    if os.name != "nt" and not hasattr(os, "getuid"):
        raise ConfigError("unsupported_platform")


def _check_dir(path: Path, *, private: bool) -> bool:
    """False when absent; True for a real directory of this user that nobody else can access (``private``) or
    modify. POSIX mode / macOS extended ACL / Windows owner + DACL + reparse, through the portable helper."""
    try:
        permissions.check_dir(path, private=private)
    except permissions.UnsafeStorage as exc:
        if exc.code == "missing" and not os.path.lexists(path):
            return False
        raise ConfigError("unsafe_path") from None
    except OSError:
        raise ConfigError("unsafe_path") from None
    return True


def _check_file(path: Path) -> bool:
    """False when absent; True for a private (owner-only) single-link regular file; else ``unsafe_path``."""
    try:
        return permissions.check_file(path, private=True)
    except (permissions.UnsafeStorage, OSError):
        raise ConfigError("unsafe_path") from None


def check_data(data) -> Path:
    """``data`` must be an absolute, real (link-free) directory owned by this user and not group/other writable."""
    _platform()
    if not isinstance(data, (str, os.PathLike)):
        raise ConfigError("bad_data_dir")
    p = Path(data)
    if not p.is_absolute() or ".." in p.parts:
        raise ConfigError("bad_data_dir")
    try:
        if Path(os.path.realpath(p)) != p:
            raise ConfigError("unsafe_path")
    except OSError:
        raise ConfigError("unsafe_path") from None
    if not _check_dir(p, private=False):
        raise ConfigError("no_data_dir")
    return p


def runtime_dir(data) -> Path:
    return store.root(data) / DIRNAME


def _existing_dir(data: Path) -> Path | None:
    root = store.root(data)
    if not _check_dir(root, private=True):
        return None
    d = runtime_dir(data)
    return d if _check_dir(d, private=True) else None


def ensure_dir(data: Path) -> Path:
    """Create ``missions/`` (via the engine's root rules) and ``missions/runtime`` 0700; only on explicit setup."""
    try:
        store.ensure_root(data)
    except store.LedgerError as exc:
        raise ConfigError("ledger_" + exc.code) from None
    d = runtime_dir(data)
    try:
        permissions.make_private_dir(d)
    except (permissions.UnsafeStorage, OSError):
        raise ConfigError("unsafe_path") from None
    if not _check_dir(d, private=True):
        raise ConfigError("unsafe_path")
    return d


def _read_bytes(path: Path) -> bytes:
    fd = win_io.open_file(path, os.O_RDONLY)
    try:
        try:
            st = permissions.check_fd(fd, private=True)      # owner-only, one link, on the open no-follow handle
        except permissions.UnsafeStorage:
            raise ConfigError("unsafe_path") from None
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_size > MAX_BYTES \
                or not win_io.same_file(fd, path):
            raise ConfigError("unsafe_path")
        chunks, left = [], MAX_BYTES + 1
        while left > 0:
            chunk = os.read(fd, min(65536, left))
            if not chunk:
                break
            chunks.append(chunk)
            left -= len(chunk)
    finally:
        os.close(fd)
    raw = b"".join(chunks)
    if len(raw) > MAX_BYTES:
        raise ConfigError("config_too_large")
    return raw


def write_private_json(directory: Path, name: str, doc: dict) -> None:
    """Owner-only no-follow temp file in ``directory``, fsync, atomic replace, directory sync."""
    raw = json.dumps(doc, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(raw) > MAX_BYTES:
        raise ConfigError("config_too_large")
    tmp = directory / f".{name}.{secrets.token_hex(8)}.tmp"
    fd = win_io.open_file(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        try:
            view = memoryview(raw)
            while view:
                view = view[os.write(fd, view):]
            os.fsync(fd)
        finally:
            os.close(fd)
        win_io.replace(tmp, directory / name)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    win_io.sync_dir(directory, nofollow=True)


@contextmanager
def locked(data: Path):
    d = ensure_dir(data)
    path = d / LOCK
    fd = win_io.open_file(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        deadline = _time.monotonic() + LOCK_TIMEOUT_S
        while True:
            try:
                win_io.lock(fd, exclusive=True, blocking=False)
                break
            except BlockingIOError:
                if _time.monotonic() > deadline:
                    raise ConfigError("busy") from None
                _time.sleep(0.02)
        if not win_io.same_file(fd, path) or not _check_file(path):
            raise ConfigError("unsafe_path")
        yield d
    finally:
        os.close(fd)


# ---------------------------------------------------------------- document

def _validate_capabilities(caps) -> dict:
    if not isinstance(caps, dict) or set(caps) != set(policy.EXECUTABLE):
        raise ConfigError("config_invalid")
    for name, entry in caps.items():
        if (not isinstance(entry, dict) or "mode" not in entry or set(entry) - {"mode", "lanes", "expires"}
                or entry["mode"] not in policy.MODES):
            raise ConfigError("config_invalid")
        if "lanes" in entry and (not isinstance(entry["lanes"], list)
                                 or any(l not in policy.LANES for l in entry["lanes"])):
            raise ConfigError("config_invalid")
        if "expires" in entry and _aware(entry["expires"]) is None:
            raise ConfigError("config_invalid")
    return caps


def validate_doc(doc) -> dict:
    """Strict shape of the stored document; derived engine settings must load. Raises :class:`ConfigError`."""
    if not isinstance(doc, dict) or set(doc) != _DOC_KEYS or doc["schema"] != SCHEMA:
        raise ConfigError("config_invalid")
    for key in ("revision", "policy_revision"):
        if not _int(doc[key]) or doc[key] < 1:
            raise ConfigError("config_invalid")
    if not isinstance(doc["enabled"], bool) or _aware(doc["updated_at"]) is None:
        raise ConfigError("config_invalid")
    if doc["consent_at"] is not None and _aware(doc["consent_at"]) is None:
        raise ConfigError("config_invalid")
    if doc["enabled"] and doc["consent_at"] is None:
        raise ConfigError("config_invalid")
    lanes = doc["lanes"]
    if not isinstance(lanes, list) or not lanes or any(l not in policy.LANES for l in lanes) \
            or len(set(lanes)) != len(lanes):
        raise ConfigError("config_invalid")
    _validate_capabilities(doc["capabilities"])
    ret = doc["retention"]
    if (not isinstance(ret, dict) or set(ret) != {"cleanup_consent", "explained_at"}
            or not isinstance(ret["cleanup_consent"], bool) or _aware(ret["explained_at"]) is None):
        raise ConfigError("config_invalid")
    disc = doc["disclosure"]
    if disc is not None and (not isinstance(disc, dict) or set(disc) != {"digest", "acknowledged_at"}
                             or not isinstance(disc["digest"], str) or not re.fullmatch(r"[0-9a-f]{64}", disc["digest"])
                             or _aware(disc["acknowledged_at"]) is None):
        raise ConfigError("config_invalid")
    cats = doc["catalogs"]
    if not isinstance(cats, dict) or len(cats) > MAX_CATALOGS:
        raise ConfigError("config_invalid")
    for cid, cat in cats.items():
        try:
            research.validate_catalog(cat)
        except research.ResearchRefused:
            raise ConfigError("config_invalid") from None
        if cat["catalog_id"] != cid or cat["kind"] not in SUPPORTED_KINDS:
            raise ConfigError("config_invalid")
    events = doc["events"]
    if not isinstance(events, dict) or len(events) > MAX_EVENTS:
        raise ConfigError("config_invalid")
    for eid, ev in events.items():
        try:
            parsed = policy.parse_event(ev)
            research.validate_event(ev)
        except (policy.EventError, research.ResearchRefused):
            raise ConfigError("config_invalid") from None
        cat = cats.get(parsed.catalog_id)
        if parsed.id != eid or cat is None or cat["kind"] != parsed.kind or parsed.lane not in lanes:
            raise ConfigError("config_invalid")
    retired = doc["retired"]
    if not isinstance(retired, dict) or not all(isinstance(k, str) and _int(v) and v >= 1
                                                 for k, v in retired.items()):
        raise ConfigError("config_invalid")
    try:
        policy.load_settings(engine_settings(doc))
    except policy.SettingsError as exc:
        raise ConfigError("settings_" + exc.code) from None
    return doc


def load(data) -> dict | None:
    """The validated document, or ``None`` when missions were never set up. Never creates anything."""
    data = check_data(data)
    d = _existing_dir(data)
    if d is None or not _check_file(d / CONFIG):
        return None
    try:
        doc = json.loads(_read_bytes(d / CONFIG).decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise ConfigError("config_invalid") from None
    except OSError:
        raise ConfigError("config_unreadable") from None
    return validate_doc(doc)


def public_sources(doc: dict) -> list:
    out = []
    for cid in sorted(doc["catalogs"]):
        cat = doc["catalogs"][cid]
        urls = sorted(s["url"] for s in cat["sources"] if "url" in s)
        if urls:
            out.append({"catalog_id": cid, "hosts": sorted(cat["allowed_hosts"]), "urls": urls})
    return out


def disclosure_digest(doc: dict) -> str | None:
    pub = public_sources(doc)
    if not pub:
        return None
    return hashlib.sha256(policy.canonical({"v": DISCLOSURE_VERSION, "public": pub}).encode()).hexdigest()


def disclosure_current(doc: dict) -> bool:
    want = disclosure_digest(doc)
    return want is not None and doc["disclosure"] is not None and secrets.compare_digest(
        doc["disclosure"]["digest"], want)


def _body(doc: dict) -> dict:
    caps = {}
    for name in policy.EXECUTABLE:
        entry = dict(doc["capabilities"][name])
        caps[name] = entry
    return {"schema": policy.SETTINGS_SCHEMA, "enabled": doc["enabled"], "profile": doc["profile"],
            "environment": doc["environment"], "lanes": list(doc["lanes"]), "capabilities": caps,
            "caps": dict(doc["caps"]),
            "catalogs": {cid: {"source": "public" if any("url" in s for s in cat["sources"]) else "local"}
                         for cid, cat in sorted(doc["catalogs"].items())},
            "retention": {"cleanup_consent": doc["retention"]["cleanup_consent"]}}


def engine_settings(doc: dict) -> dict:
    """The engine's ``ruby.missions.settings/1`` dict derived from the document."""
    s = _body(doc)
    s["revision"] = doc["policy_revision"]
    s["public_disclosure"] = ({"acknowledged_revision": doc["policy_revision"]} if disclosure_current(doc) else {})
    return s


def event_list(doc: dict) -> list:
    """The complete authoritative event list (fresh copies)."""
    return [copy.deepcopy(doc["events"][k]) for k in sorted(doc["events"])]


def _settings_key(doc: dict) -> str:
    return policy.digest({"body": _body(doc), "ack": disclosure_current(doc)})


# ---------------------------------------------------------------- invalidation hook (reply lane)

def invalidate(data: Path, *, now: datetime) -> None:
    """Call ``ruby.mission_bridge.invalidate(data, now=)`` before policy, input or cancellation changes. Absent
    module: proceed only while ``<data>/mission_authority`` does not exist. False or an exception refuses."""
    authority_exists = os.path.lexists(Path(data) / AUTHORITY_DIR)
    try:
        bridge = importlib.import_module(BRIDGE_MODULE)
    except ModuleNotFoundError as exc:
        if exc.name != BRIDGE_MODULE:
            raise ConfigError("bridge_unavailable") from None
        if authority_exists:
            raise ConfigError("bridge_unavailable")
        return
    except Exception:  # noqa: BLE001 — a broken bridge never lets policy change
        raise ConfigError("bridge_unavailable") from None
    fn = getattr(bridge, "invalidate", None)
    if not callable(fn):
        raise ConfigError("bridge_unavailable")
    try:
        ok = fn(data, now=now)
    except Exception:  # noqa: BLE001
        raise ConfigError("invalidate_failed") from None
    if ok is True:
        return
    raise ConfigError("invalidate_failed")


def _bridge_pending(data: Path) -> bool:
    """The bridge's optional side-effect-free ``revocations_pending(data) -> bool``. Absent module (and no
    ``mission_authority``) = False; absent helper = False (``invalidate`` stays the proof); anything else unclear,
    a raise or a non-bool answer = True (fail closed)."""
    try:
        bridge = importlib.import_module(BRIDGE_MODULE)
    except ModuleNotFoundError as exc:
        return exc.name != BRIDGE_MODULE or os.path.lexists(Path(data) / AUTHORITY_DIR)
    except Exception:  # noqa: BLE001
        return True
    fn = getattr(bridge, "revocations_pending", None)
    if fn is None:
        return False
    try:
        out = fn(data)
    except Exception:  # noqa: BLE001
        return True
    return out is not False


# ---------------------------------------------------------------- local revocation fence

def _fence_path(data: Path) -> Path:
    return runtime_dir(data) / FENCE


def fence_present(data) -> bool:
    """True when a local fence is on record (or its state cannot be read: fail closed). Never creates anything."""
    try:
        data = check_data(data)
        d = _existing_dir(data)
        if d is None:
            return False
        return _check_file(d / FENCE)
    except ConfigError:
        return True


def _write_fence(d: Path, now: datetime) -> None:
    ops, since = 1, _iso(now)
    try:
        if _check_file(d / FENCE):
            old = json.loads(_read_bytes(d / FENCE).decode("utf-8"))
            if isinstance(old, dict) and _int(old.get("ops")) and _aware(old.get("since")) is not None:
                ops, since = min(old["ops"] + 1, 10 ** 6), old["since"]
    except (ConfigError, OSError, ValueError):
        pass                                          # an unreadable fence is rewritten (still a fence)
    write_private_json(d, FENCE, {"schema": FENCE_SCHEMA, "since": since, "updated_at": _iso(now), "ops": ops})


def _clear_fence(data: Path, d: Path) -> bool:
    """Remove the fence when the bridge reports nothing pending (caller holds the config lock and just saw
    ``invalidate`` succeed). True when no fence remains."""
    path = d / FENCE
    if not os.path.lexists(path):
        return True
    if _bridge_pending(data):
        return False
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass
    except OSError:
        return False
    win_io.sync_dir(d, nofollow=True)
    return True


def revocations_pending(data) -> bool:
    """Content-free: a local fence is on record, or the bridge reports unconfirmed revocations."""
    return fence_present(data) or _bridge_pending(Path(data))


def reconcile(data, *, now: datetime) -> bool:
    """Try to lift the local fence: ``invalidate`` must succeed and the bridge must report nothing pending. True
    when no fence remains. Never raises for bridge trouble (the fence simply stays)."""
    data = check_data(data)
    if not fence_present(data):
        return True
    if _bridge_pending(data):                         # the earlier revocation is still on its way: no new one
        return False
    with locked(data) as d:
        if not os.path.lexists(d / FENCE):
            return True
        try:
            invalidate(data, now=now)
        except ConfigError:
            return False
        return _clear_fence(data, d)


# ---------------------------------------------------------------- compare-and-swap mutation

def _environment(data: Path) -> str:
    from ruby import planning_boundary
    try:
        pol = planning_boundary.policy(data)
    except Exception:  # noqa: BLE001 — FirewallError or unreadable binding
        raise ConfigError("firewall_refused") from None
    if pol is None:
        raise ConfigError("firewall_unconfigured")
    return pol["environment"]


def _profile(data: Path) -> str:
    from ruby import controls
    name = controls.profile_of(data)
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", name or ""):
        raise ConfigError("bad_profile")
    return name


def _invalidate_or_fence(data: Path, d: Path, *, now: datetime, restrictive: bool) -> None:
    """Inside the config lock, before the change is written: ``invalidate``; on failure a restrictive change gets
    the durable fence first (then applies), anything else is refused. Success may lift an earlier fence."""
    try:
        invalidate(data, now=now)
    except ConfigError:
        if not restrictive:
            raise
        _write_fence(d, now)
        return
    _clear_fence(data, d)


def mutate(data, expected_revision, fn, *, now: datetime, invalidates: bool = True, create: bool = False,
           restrictive=False) -> dict:
    """Locked compare-and-swap: ``fn(doc copy) -> new doc`` (``doc`` is None before setup, then
    ``expected_revision`` must be 0). Validates, calls :func:`invalidate` first when ``invalidates`` and the change
    touches policy/inputs, bumps revisions and writes atomically. Returns the stored document. Only ``create``
    (setup) may create the directories; anything else on a workspace that was never set up creates nothing.
    ``restrictive`` (bool, or ``fn(old, new) -> bool``) marks a change that only narrows: it applies behind the local
    fence when invalidation fails."""
    stamp = _iso(now)
    data = check_data(data)
    if not _int(expected_revision) or expected_revision < 0:
        raise ConfigError("bad_revision")
    if load(data) is None and (not create or expected_revision != 0):
        raise ConfigError("not_set_up")
    with locked(data) as d:
        old = load(data)
        current = 0 if old is None else old["revision"]
        if expected_revision != current:
            raise ConfigError("stale_revision")
        new = fn(copy.deepcopy(old))
        if not isinstance(new, dict):
            raise ConfigError("config_invalid")
        new["revision"] = current + 1
        new["updated_at"] = stamp
        new["policy_revision"] = 1 if old is None else old["policy_revision"]
        validate_doc(new)
        if old is not None and _settings_key(new) != _settings_key(old):
            new["policy_revision"] = old["policy_revision"] + 1
            validate_doc(new)
        if invalidates:
            narrow = restrictive(old, new) if callable(restrictive) else bool(restrictive)
            _invalidate_or_fence(data, d, now=now, restrictive=narrow)
        write_private_json(d, CONFIG, new)
    return new


def _require(doc):
    if doc is None:
        raise ConfigError("not_set_up")
    return doc


# ---------------------------------------------------------------- local-CLI operations (callers do the challenge)

def setup(data, payload, *, revision: int, now: datetime) -> dict:
    """Create (``revision`` 0) or update lanes, narrowing caps and the retention choice. Disabled on creation."""
    if not isinstance(payload, dict) or set(payload) - {"lanes", "cleanup_consent", "caps"} \
            or not {"lanes", "cleanup_consent"} <= set(payload):
        raise ConfigError("bad_payload")
    lanes, consent, caps = payload["lanes"], payload["cleanup_consent"], payload.get("caps", {})
    if (not isinstance(lanes, list) or not lanes or any(l not in policy.LANES for l in lanes)
            or len(set(lanes)) != len(lanes) or not isinstance(consent, bool) or not isinstance(caps, dict)):
        raise ConfigError("bad_payload")
    data = check_data(data)
    environment, profile = _environment(data), _profile(data)

    def change(doc):
        if doc is None:
            doc = {"schema": SCHEMA, "revision": 0, "policy_revision": 1, "updated_at": _iso(now), "enabled": False,
                   "consent_at": None, "profile": profile, "environment": environment,
                   "capabilities": {n: {"mode": "off"} for n in policy.EXECUTABLE}, "disclosure": None,
                   "catalogs": {}, "events": {}, "retired": {}}
        elif doc["profile"] != profile or doc["environment"] != environment:
            raise ConfigError("environment_changed")
        if any(ev["lane"] not in lanes for ev in doc["events"].values()):
            raise ConfigError("lane_in_use")
        doc["lanes"] = list(lanes)
        doc["caps"] = dict(caps)
        doc["retention"] = {"cleanup_consent": consent, "explained_at": _iso(now)}
        return doc
    return mutate(data, revision, change, now=now, create=True)


def put_catalog(data, catalog, *, revision: int, now: datetime, replace: bool) -> dict:
    """Enroll (``replace`` False) or replace an approved catalog. Replacing bumps every event that uses it (a new
    generation), and a changed public source set voids the disclosure."""
    try:
        research.validate_catalog(catalog)
    except research.ResearchRefused as exc:
        raise ConfigError(exc.code) from None
    if catalog["kind"] not in SUPPORTED_KINDS:
        raise ConfigError("unsupported_kind")

    def change(doc):
        _require(doc)
        cid = catalog["catalog_id"]
        if (cid in doc["catalogs"]) != replace:
            raise ConfigError("catalog_exists" if not replace else "catalog_missing")
        if replace and doc["catalogs"][cid]["kind"] != catalog["kind"]:
            raise ConfigError("catalog_kind_changed")
        if replace and doc["catalogs"][cid] == catalog:
            return doc
        doc["catalogs"][cid] = copy.deepcopy(catalog)
        for ev in doc["events"].values():
            if ev["catalog_id"] == cid:
                ev["revision"] += 1
        return doc
    return mutate(data, revision, change, now=now)


def remove_catalog(data, catalog_id, *, revision: int, now: datetime) -> dict:
    def change(doc):
        _require(doc)
        if catalog_id not in doc["catalogs"]:
            raise ConfigError("catalog_missing")
        if any(ev["catalog_id"] == catalog_id for ev in doc["events"].values()):
            raise ConfigError("catalog_in_use")
        del doc["catalogs"][catalog_id]
        return doc
    return mutate(data, revision, change, now=now)


def _event_from(record, doc) -> dict:
    if not isinstance(record, dict) or set(record) != _EVENT_INPUT:
        raise ConfigError("event_fields")
    for key in ("series", "occurrence"):
        if not isinstance(record[key], str) or not _PART.fullmatch(record[key]):
            raise ConfigError("event_identity")
    if record["kind"] not in SUPPORTED_KINDS:
        raise ConfigError("unsupported_kind")
    ev = {"id": f"{record['series']}:{record['occurrence']}", "revision": 1, "lane": record["lane"],
          "kind": record["kind"], "title": record["title"], "deadline": record["deadline"], "goals": record["goals"],
          "catalog_id": record["catalog_id"]}
    try:
        policy.parse_event(ev)
        research.validate_event(ev)
    except policy.EventError as exc:
        raise ConfigError(exc.code) from None
    except research.ResearchRefused:
        raise ConfigError("event_invalid") from None
    cat = doc["catalogs"].get(ev["catalog_id"])
    if cat is None:
        raise ConfigError("catalog_missing")
    if cat["kind"] != ev["kind"]:
        raise ConfigError("catalog_kind_mismatch")
    if ev["lane"] not in doc["lanes"]:
        raise ConfigError("lane_disabled")
    return ev


def put_event(data, record, *, revision: int, now: datetime, replace: bool) -> dict:
    """Enroll or change one local structured occurrence. A change bumps its revision (new generation; only this
    occurrence's old packet is invalidated). Re-adding a removed id continues after its last revision."""
    def change(doc):
        _require(doc)
        ev = _event_from(record, doc)
        old = doc["events"].get(ev["id"])
        if (old is not None) != replace:
            raise ConfigError("event_exists" if not replace else "event_missing")
        if old is not None:
            if {k: v for k, v in old.items() if k != "revision"} == {k: v for k, v in ev.items() if k != "revision"}:
                return doc
            ev["revision"] = old["revision"] + 1
        else:
            ev["revision"] = doc["retired"].pop(ev["id"], 0) + 1
        doc["events"][ev["id"]] = ev
        return doc
    return mutate(data, revision, change, now=now)


def remove_event(data, event_id, *, revision: int, now: datetime) -> dict:
    """Cancellation by removal from the complete authoritative list (the engine tombstones it)."""
    def change(doc):
        _require(doc)
        ev = doc["events"].pop(event_id, None) if isinstance(event_id, str) else None
        if ev is None:
            raise ConfigError("event_missing")
        doc["retired"][event_id] = ev["revision"]
        return doc
    return mutate(data, revision, change, now=now, restrictive=True)


def acknowledge_disclosure(data, *, digest: str, revision: int, now: datetime) -> dict:
    """Record the exact disclosure the human confirmed (digest of every public host and URL)."""
    def change(doc):
        _require(doc)
        want = disclosure_digest(doc)
        if want is None:
            raise ConfigError("no_public_source")
        if not isinstance(digest, str) or not secrets.compare_digest(digest, want):
            raise ConfigError("disclosure_changed")
        doc["disclosure"] = {"digest": want, "acknowledged_at": _iso(now)}
        return doc
    return mutate(data, revision, change, now=now)


def _apply_modes(doc: dict, modes: dict) -> None:
    if not isinstance(modes, dict) or set(modes) != set(policy.EXECUTABLE) \
            or any(m not in policy.MODES for m in modes.values()):
        raise ConfigError("bad_capabilities")
    if modes["public_research"] != "off" and not disclosure_current(doc):
        raise ConfigError("disclosure_required")
    for name, mode in modes.items():
        doc["capabilities"][name]["mode"] = mode     # lanes and expiry stay exactly as enrolled


def _modes(doc: dict) -> dict:
    return {n: doc["capabilities"][n]["mode"] for n in policy.EXECUTABLE}


def _narrows(old: dict | None, new: dict) -> bool:
    """Only narrows: nothing widens (not enabled from off, no mode raised) and something actually narrows."""
    if old is None:
        return False
    o, n = _modes(old), _modes(new)
    if (new["enabled"] and not old["enabled"]) or any(_MODE_RANK[n[k]] > _MODE_RANK[o[k]] for k in o):
        return False
    return (old["enabled"] and not new["enabled"]) or any(_MODE_RANK[n[k]] < _MODE_RANK[o[k]] for k in o)


def control_code(data, now: datetime) -> str | None:
    """Ruby's own HOLD / STOP-readability / control-dir state (independent of enablement); None = not held."""
    try:
        from ruby import controls
        from ruby.hands import authority
        if controls._held(Path(data), now):
            return "held"
        held, reason = authority.hold_state(Path(data), now)
        return (reason or "held") if held else None
    except Exception:  # noqa: BLE001 — unreadable control state counts as held
        return "control_unavailable"


def stop_fingerprint(data) -> str | None:
    """sha256 of the raw STOP marker (the fingerprint Controls binds too), None when absent; ``unreadable``."""
    path = Path(data) / "STOP"
    try:
        fd = win_io.open_file(path, os.O_RDONLY)
    except FileNotFoundError:
        return None
    except OSError:
        return "unreadable"
    try:
        raw = os.read(fd, STOP_MAX + 1)
    except OSError:
        return "unreadable"
    finally:
        os.close(fd)
    return "unreadable" if len(raw) > STOP_MAX else hashlib.sha256(raw).hexdigest()


def stop_on_record(data, doc: dict | None) -> str | None:
    """ISO time of a valid STOP that would still close the gate for ``doc`` (at/after its consent), else None."""
    try:
        from ruby.hands import authority
        stop = authority.read_stop(Path(data))
    except Exception:  # noqa: BLE001
        return None
    if stop is None:
        return None
    consent = _aware(doc["consent_at"]) if doc else None
    if consent is not None and consent > stop["at"]:
        return None
    return stop["at"].isoformat()


def set_enabled(data, *, enabled: bool, modes: dict | None, revision: int, now: datetime,
                stop_marker=_UNCHECKED) -> dict:
    """Enable or disable; ``modes`` None keeps the current modes. Shared by the local CLI and Controls ``configure``.

    * A fresh consent time (a STOP before it no longer applies) is recorded only for an off -> on change or when
      the local CLI passes the exact ``stop_marker`` (STOP fingerprint or None) its challenge showed; a marker
      that no longer matches is refused (``stop_changed``). A mode save never refreshes consent.
    * Enabling or widening while Ruby's control gate is held (:data:`HELD_GATES`) is refused (``missions_held``)
      and nothing changes. Turning off and narrowing stay available, behind the local fence if invalidation fails.
    """
    if not isinstance(enabled, bool):
        raise ConfigError("bad_payload")
    explicit = stop_marker is not _UNCHECKED
    if explicit and stop_marker is not None and not isinstance(stop_marker, str):
        raise ConfigError("bad_payload")

    def change(doc):
        _require(doc)
        was_on = doc["enabled"]
        before = copy.deepcopy(doc)
        if modes is not None:
            _apply_modes(doc, modes)
        doc["enabled"] = enabled
        if not enabled:
            return doc
        if not _narrows(before, doc) and control_code(data, now) is not None:
            raise ConfigError("missions_held")
        if explicit:
            current = stop_fingerprint(data)
            if current == "unreadable" or current != stop_marker:
                raise ConfigError("stop_changed")
        if not was_on or explicit:
            doc["consent_at"] = _iso(now)
        return doc
    return mutate(data, revision, change, now=now, restrictive=_narrows)


def suggested_modes(doc: dict) -> dict:
    return {**PRESET_SUGGESTED, "public_research": "auto" if disclosure_current(doc) else "off"}


def bump(data, *, revision: int, now: datetime, invalidates: bool) -> dict:
    """Consume one revision without another change (stale replays are then refused)."""
    return mutate(data, revision, _require, now=now, invalidates=invalidates)


def consume(data, revision, action, *, now: datetime, invalidates: bool, restrictive: bool = False) -> dict:
    """Run one ledger action under the configuration lock and the compare-and-swap revision, then consume the
    revision. ``action(doc) -> dict`` returns an engine receipt; only ``ok: True`` consumes. With ``invalidates``
    the reply-lane invalidation runs before the action (cancellation, undo); a ``restrictive`` action still runs
    behind the local fence (written first) when invalidation fails."""
    stamp = _iso(now)
    data = check_data(data)
    if not _int(revision) or revision < 1:
        raise ConfigError("bad_revision")
    if load(data) is None:
        raise ConfigError("not_set_up")
    with locked(data) as d:
        doc = load(data)
        if doc is None:
            raise ConfigError("not_set_up")
        if doc["revision"] != revision:
            raise ConfigError("stale_revision")
        if invalidates:
            _invalidate_or_fence(data, d, now=now, restrictive=restrictive)
        result = action(copy.deepcopy(doc))
        if not isinstance(result, dict) or result.get("ok") is not True:
            return result if isinstance(result, dict) else {"ok": False, "reason": "action_failed"}
        doc["revision"] += 1
        doc["updated_at"] = stamp
        validate_doc(doc)
        write_private_json(d, CONFIG, doc)
    return result


# ---------------------------------------------------------------- live gates

def work_key(doc: dict) -> str:
    """Digest of everything a fire's work depends on (all but ``revision`` / ``updated_at``): learning feedback,
    decisions, approvals or cancelling another mission do not change it, so they never withhold a running mission."""
    return policy.digest({k: v for k, v in doc.items() if k not in ("revision", "updated_at")})


def gate_state(data, *, revision: int | None, now: datetime, hours: bool = True, pin: str | None = None) -> str | None:
    """``None`` = open; else a content-free closing code. Re-reads the document, the local revocation fence,
    HOLD/STOP, firewall and (unless ``hours`` is False, for a user's own learning feedback) the user's hours.
    ``revision`` pins the exact document; ``pin`` (a :func:`work_key`) pins only what the work depends on."""
    try:
        doc = load(data)
    except ConfigError as exc:
        return exc.code
    if doc is None:
        return "not_set_up"
    if revision is not None and doc["revision"] != revision:
        return "config_changed"
    if pin is not None and not secrets.compare_digest(work_key(doc), pin):
        return "config_changed"
    if not doc["enabled"]:
        return "disabled"
    if fence_present(data):
        return "revocations_pending"
    data = Path(data)
    try:
        from ruby import controls
        from ruby.hands import authority
        code = control_code(data, now)
        if code is not None:
            return code
        stop = authority.read_stop(data)
        if stop is not None and _aware(doc["consent_at"]) <= stop["at"]:
            return "stopped"
        try:
            env = _environment(data)
        except ConfigError as exc:
            return exc.code
        if env != doc["environment"] or _profile(data) != doc["profile"]:
            return "environment_changed"
        if hours and not controls.tick_gate(data, now):
            return "outside_hours"
    except Exception:  # noqa: BLE001 — any unreadable control state closes the gate
        return "gate_error"
    return None


def make_gate(data, *, revision: int | None = None, clock, pin: str | None = None):
    """Zero-argument fresh composite gate for the engine (``True`` only when :func:`gate_state` is open)."""
    def gate() -> bool:
        try:
            return gate_state(data, revision=revision, now=clock(), pin=pin) is None
        except Exception:  # noqa: BLE001
            return False
    return gate

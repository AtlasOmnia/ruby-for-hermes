"""Beta 6 setup5: preview, select, change and disconnect the three independent provider choices.

One reusable service behind ``rubyctl.py providers`` (and, later, Controls). The roles are ``tasks``, ``model`` and
``messages``; each is optional and independent of the others.

Inventory. The host (the Hermes plugin runtime) supplies the profile's current
``provider_choices.discover(registry=..., gateway=..., model_routes=..., adapters=REVIEWED)`` result. Ruby never builds
one itself, ships no demo catalog and never picks the first available option. Without a host every saved choice is
reported ``unverified`` and nothing can be selected (disconnect still works: removing a choice needs no host).

Settings. ``<workspace>/providers.json`` (``ruby-providers/v1``), owner-only, replaced atomically. Per role it stores
metadata only: the reviewed alias, a digest of the binding (tool / platform / route id), the processing location, the
rights and the time of the choice. Never an account id, credential, endpoint, URL or command. Other Ruby settings
(``config.json``, ``collectors.json`` ...) are never read or written here; ``router.json`` only by the model
permission steps below, and never replaced without an explicit switch.

A saved choice is usable only when the same alias still has the same binding digest, location and rights, so a
changed route behind an alias is ``changed`` (stale), never silently trusted. A cloud model also needs the shown
disclosure confirmed with its code; the code covers the exact route descriptor and disclosure version, so a changed
route or disclosure needs a new confirmation. Selecting is not authority: executors still call
``provider_choices.resolve`` and re-check account, recipient, cost and content at use time.

Choosing reuses what Hermes already authorized: there is no sign-in, token or account step here. A missing option is
reported with the one Hermes-side step that would make it appear.

Model permission (control7). A selected model is used only with ``model_binding.ConsentStore``'s current grant for
that exact route. :func:`permit_preview` shows the exact ``hermes_model.disclosure`` text plus what would happen to
``router.json`` and a confirmation code that covers both; it writes nothing. :func:`permit` re-derives everything
under the workspace lock and grants only for that code: a declined, stale or changed preview grants nothing. It
creates ``router.json`` for the Hermes client when there is none, keeps an identical one, and replaces any other
router only with ``switch_router=True``, after saving its exact bytes in ``router-switch.json`` so
:func:`rollback_router` can restore them. :func:`revoke_model_permission` ends the grant.

Dream permission. The overnight dream uses the chosen model only with its own grant (``model_binding.DreamConsentStore``),
previewed and confirmed the same way (:func:`permit_dream_preview`, :func:`permit_dream`) for the route, label and
model ``router.json`` already names; it never changes ``router.json``. It ends with :func:`revoke_dream_permission`,
and whenever the model choice or the model permission ends.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import secrets
import stat
from datetime import datetime
from pathlib import Path

from . import hermes_model as hm, model_binding as mb, provider_choices, win_io
from .missions import permissions

SCHEMA = "ruby-providers/v1"
FILE_NAME = "providers.json"
TICKTICK_FILE = "ticktick.json"
TMP_PREFIX = ".providers.json."
ROLES = ("tasks", "model", "messages")
CLOUD_DISCLOSURE = "ruby-cloud-disclosure/v2"   # privacy10: names provider and endpoint
MAX_BYTES = 16 * 1024
_LABEL = re.compile(r"[a-z0-9][a-z0-9_.-]{0,79}")
_SHA = re.compile(r"[0-9a-f]{64}")
_CODE = re.compile(r"[0-9a-f]{12}")
_RECORD_KEYS = {"key", "binding_sha256", "location", "features", "selected_at"}
_NOUN = {"tasks": "task manager", "model": "model route", "messages": "private messaging channel"}
HOST_REMEDY = ("Open provider choices from Hermes (the Ruby plugin or Controls), which supplies this profile's "
               "connected tools, gateway platforms and model routes. Ruby reuses them; it never signs in separately.")
NATIVE_FILE = "native-notices.json"   # ruby.native_jobs' state: while it exists no private channel can be chosen


class SetupError(ValueError):
    """A content-free refusal code (``invalid_settings``, ``unavailable``, ``confirm_cloud`` ...)."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


# ---------- descriptors ----------

def _binding_sha(adapter: provider_choices.Adapter) -> str:
    """Digest of what the alias is bound to. privacy10: a model route's endpoint is part of it, so a saved model choice
    whose provider or endpoint changed is ``changed`` (``binding``); roles without an endpoint keep their v1 digest."""
    body = f"ruby-provider-binding/v1\0{adapter.role}\0{adapter.binding}"
    if adapter.endpoint:
        body += f"\0endpoint\0{adapter.endpoint}"
    return hashlib.sha256(body.encode()).hexdigest()


def _descriptor(adapter: provider_choices.Adapter) -> dict:
    return {"key": adapter.key, "binding_sha256": _binding_sha(adapter), "location": adapter.location,
            "features": sorted(adapter.features)}


def confirm_code(adapter: provider_choices.Adapter) -> str:
    """The code a cloud choice must be confirmed with: covers the exact route descriptor and disclosure version."""
    body = json.dumps([adapter.role, _descriptor(adapter), CLOUD_DISCLOSURE], sort_keys=True)
    return hashlib.sha256(body.encode()).hexdigest()[:12]


def cloud_disclosure(adapter: provider_choices.Adapter) -> str:
    return (f"Choosing '{adapter.key}' sends the prompts Ruby builds from your selected tasks, calendar and messages "
            f"through Hermes to provider {adapter.binding} at {hm.endpoint_text(adapter.endpoint)}. Ruby treats it as "
            "remote: it cannot verify where that endpoint processes requests, even on this computer. Requests may be "
            "billed to the provider account Hermes already uses; budgets are set with the model route. Nothing is sent "
            "before this confirmation, a different provider or endpoint needs a new one, and disconnecting stops it.")


def _check_inventory(inventory) -> dict:
    if not isinstance(inventory, dict) or set(inventory) != set(ROLES):
        raise SetupError("invalid_inventory")
    for role, items in inventory.items():
        if not isinstance(items, dict):
            raise SetupError("invalid_inventory")
        for key, adapter in items.items():
            if not isinstance(adapter, provider_choices.Adapter) or adapter.role != role or adapter.key != key:
                raise SetupError("invalid_inventory")
    return inventory


# ---------- settings file ----------

def _path(data) -> Path:
    return Path(data) / FILE_NAME


def _check_workspace(data) -> None:
    try:
        permissions.check_dir(Path(data), private=False)
    except permissions.UnsafeStorage as exc:
        raise SetupError("no_workspace" if str(exc) == "missing" else "unsafe_storage") from None


def _present(data, name) -> bool:
    """``<data>/<name>`` exists in any form (file, link, directory, any mode; never opened or followed).
    An ``lstat`` that fails other than not-found is ``unsafe_storage``, so callers fail closed."""
    try:
        (Path(data) / name).lstat()
    except FileNotFoundError:
        return False
    except OSError:
        raise SetupError("unsafe_storage") from None
    return True


def native_file_present(data) -> bool:
    """``<data>/native-notices.json`` exists in any form (file, link, directory, any mode; never opened or followed)."""
    return _present(data, NATIVE_FILE)


def native_present(data) -> bool:
    """A native handoff route owns the ``messages`` role: native notices (:func:`native_file_present`) or a host relay
    (``ruby.host_relay``, ``host-relay.json``) exists in any form."""
    if native_file_present(data):
        return True
    from . import host_relay
    try:
        return host_relay.present(data)
    except host_relay.RelayError:
        raise SetupError("unsafe_storage") from None


def ticktick_present(data) -> bool:
    """Any entry fences competing task selections, including unreadable settings."""
    return _present(data, TICKTICK_FILE)


def _strict_json(raw: bytes):
    def pairs(items):
        keys = [k for k, _ in items]
        if len(keys) != len(set(keys)):
            raise ValueError("duplicate key")
        return dict(items)

    def const(_name):
        raise ValueError("constant")

    return json.loads(raw.decode("utf-8"), object_pairs_hook=pairs, parse_constant=const)


def _validate(raw: bytes) -> dict:
    try:
        doc = _strict_json(raw)
    except (UnicodeDecodeError, ValueError):
        raise SetupError("invalid_settings") from None
    if not isinstance(doc, dict) or set(doc) != {"schema", "choices"} or doc["schema"] != SCHEMA:
        raise SetupError("invalid_settings")
    choices = doc["choices"]
    if not isinstance(choices, dict) or not set(choices) <= set(ROLES):
        raise SetupError("invalid_settings")
    for role, rec in choices.items():
        keys = set(rec) if isinstance(rec, dict) else set()
        cloud = isinstance(rec, dict) and rec.get("location") == "cloud"
        if keys != (_RECORD_KEYS | ({"cloud_disclosure"} if cloud else set())):
            raise SetupError("invalid_settings")
        feats = rec["features"]
        allowed = provider_choices.ROLE_FEATURES[role]
        if (not isinstance(rec["key"], str) or not _LABEL.fullmatch(rec["key"])
                or not isinstance(rec["binding_sha256"], str) or not _SHA.fullmatch(rec["binding_sha256"])
                or rec["location"] not in (("local", "cloud") if role == "model" else ("",))
                or not isinstance(feats, list) or feats != sorted(set(feats)) or not feats
                or not all(isinstance(f, str) for f in feats) or not set(feats) <= allowed
                or provider_choices.BASE_FEATURE[role] not in feats
                or not isinstance(rec["selected_at"], str) or not _aware(rec["selected_at"])
                or (cloud and not isinstance(rec["cloud_disclosure"], str))):
            raise SetupError("invalid_settings")
    return choices


def _aware(text: str) -> bool:
    try:
        return datetime.fromisoformat(text).tzinfo is not None
    except ValueError:
        return False


def load(data) -> dict:
    """Saved choices (validated, metadata only); ``{}`` when nothing was ever saved. Raises :class:`SetupError`."""
    if not Path(data).exists():
        return {}
    _check_workspace(data)
    try:
        raw = permissions.read_private_file(_path(data), limit=MAX_BYTES)
    except permissions.UnsafeStorage as exc:
        raise SetupError("invalid_settings" if str(exc) == "too_large" else "unsafe_storage") from None
    return {} if raw is None else _validate(raw)


def _write(data, choices: dict) -> None:
    body = json.dumps({"schema": SCHEMA, "choices": choices}, sort_keys=True, indent=1).encode("utf-8") + b"\n"
    _write_bytes(data, FILE_NAME, body)


def _write_bytes(data, name: str, body: bytes) -> None:
    """Owner-only ``<data>/<name>``: exclusive temp file, fsync, atomic replace, directory sync."""
    target = Path(data) / name
    win_io.check_path_length(target, reserve=len(TMP_PREFIX) + 16)
    tmp = Path(data) / (TMP_PREFIX + secrets.token_hex(8))
    fd = win_io.open_file(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        try:
            if os.name == "posix":
                os.fchmod(fd, 0o600)
            permissions.check_fd(fd, private=True)
            view = memoryview(body)
            while view:
                view = view[os.write(fd, view):]
            os.fsync(fd)
        finally:
            os.close(fd)
        win_io.replace(tmp, target)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    win_io.sync_dir(Path(data), nofollow=True)


class _Locked:
    """One cooperating settings writer per workspace, through final verification.

    Windows uses exclusive creation of a global kernel object, not mutex ownership:
    even re-entry from the same thread refuses. The last handle disappearing (also
    on crash) releases the name. No workspace file is created on preview/refusal.
    """

    def _windows_lock(self):
        import ctypes
        from ctypes import wintypes
        st = self.data.stat()
        if not st.st_ino:
            raise SetupError("unsafe_storage")
        name = f"Global\\RubySettingsV1-{st.st_dev:x}-{st.st_ino:x}"
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        create = kernel.CreateMutexW
        create.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
        create.restype = wintypes.HANDLE
        close = kernel.CloseHandle
        close.argtypes = [wintypes.HANDLE]
        close.restype = wintypes.BOOL
        ctypes.set_last_error(0)
        handle = create(None, False, name)
        error = ctypes.get_last_error()
        if not handle:
            raise SetupError("unsafe_storage")
        try:
            if error == 183:  # ERROR_ALREADY_EXISTS: another process is still writing
                raise SetupError("busy")
            _check_workspace(self.data)
            if not os.path.samestat(st, self.data.stat()):
                raise SetupError("unsafe_storage")
            self._release = lambda: close(handle)
        except BaseException:
            close(handle)
            raise

    def __init__(self, data):
        self.data, self.fd, self._release = Path(data), None, None

    def __enter__(self):
        _check_workspace(self.data)
        if os.name == "posix":
            import fcntl
            self.fd = os.open(self.data, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0))
            try:
                fcntl.flock(self.fd, fcntl.LOCK_EX)
                _check_workspace(self.data)
            except BaseException:
                os.close(self.fd)
                raise
        elif os.name == "nt":
            self._windows_lock()
        else:
            raise SetupError("unsafe_storage")
        return self

    def __exit__(self, *exc):
        if self._release is not None:
            self._release()
        if self.fd is not None:
            os.close(self.fd)


# ---------- state ----------

def _row_state(role: str, rec: dict | None, inventory: dict | None) -> tuple[str, list[str]]:
    if rec is None:
        return "off", []
    if inventory is None:
        return "unverified", []
    adapter = inventory[role].get(rec["key"])
    if adapter is None:
        return "unavailable", []
    now = _descriptor(adapter)
    changed = [name for name, field in (("binding", "binding_sha256"), ("location", "location"), ("rights", "features"))
               if now[field] != rec[field]]
    if changed:
        return "changed", changed
    if adapter.location == "cloud" and rec.get("cloud_disclosure") != confirm_code(adapter):
        return "needs_confirmation", []
    return "selected", []


def _remedy(role: str, state: str, key: str | None, has_options: bool, host: bool) -> str | None:
    noun = _NOUN[role]
    if state == "unverified" or not host:
        return HOST_REMEDY
    if state == "unavailable":
        return (f"'{key}' is no longer available in this Hermes profile. Reconnect it in Hermes, or choose or "
                f"disconnect another {noun}; Ruby will not switch on its own.")
    if state == "changed":
        return f"'{key}' changed in Hermes since you chose it. Review it and select it again, or disconnect it."
    if state == "needs_confirmation":
        return f"Confirm the cloud disclosure for '{key}' again (providers select {role} {key} --confirm-cloud CODE)."
    if state == "off" and not has_options:
        return f"No reviewed {noun} is connected in this Hermes profile. Connect one in Hermes and it will appear here."
    return None


def inspect(data, inventory) -> dict:
    """Per-role rows for the choices screen: saved choice, state, why it is stale, options, remedy.

    ``inventory`` None means no host was supplied: options are empty, saved choices ``unverified``. States are
    ``off``, ``selected``, ``unavailable`` (alias gone), ``changed`` (same alias, other binding / location / rights)
    and ``needs_confirmation`` (cloud route whose confirmation does not cover the current descriptor)."""
    choices = load(data)
    if inventory is not None:
        _check_inventory(inventory)
    base = provider_choices.preview(inventory or {r: {} for r in ROLES}, {r: c["key"] for r, c in choices.items()})
    rows = {}
    for role in ROLES:
        rec = choices.get(role)
        state, changed = _row_state(role, rec, inventory)
        options = base[role]["options"]
        for opt in options:
            adapter = inventory[role][opt["key"]]
            if adapter.location == "cloud":
                opt["disclosure"] = cloud_disclosure(adapter)
                opt["confirm_code"] = confirm_code(adapter)
        row = {"selected": rec["key"] if rec else None, "state": state, "options": options,
               "host": "unavailable" if inventory is None else "supplied"}
        if changed:
            row["changed"] = changed
        remedy = _remedy(role, state, rec["key"] if rec else None, bool(options), inventory is not None)
        if remedy:
            row["remedy"] = remedy
        rows[role] = row
    return rows


def read_selection(data, inventory) -> dict:
    """``{role: key}`` of the saved choices that are confirmed and available exactly as chosen. Stale, unavailable
    or unconfirmed choices are omitted (see :func:`inspect` for why). Raises :class:`SetupError` on unsafe or
    malformed settings, so a caller fails closed rather than guessing."""
    _check_inventory(inventory)
    choices = load(data)
    return {role: rec["key"] for role, rec in choices.items() if _row_state(role, rec, inventory)[0] == "selected"}


# ---------- changes ----------

def select(data, inventory, role: str, key: str, *, now: datetime, confirm_cloud: str | None = None,
           require_existing: bool = False) -> dict:
    """Save ``key`` as the ``role`` choice (other roles unchanged). Returns ``{"result": "selected"|"unchanged",
    ...}``. A cloud model needs ``confirm_cloud`` equal to the code shown with its disclosure. Raises
    :class:`SetupError` (``unavailable``, ``confirm_cloud``, ``nothing_to_change`` ...); nothing is written then."""
    if role not in ROLES:
        raise SetupError("unknown_role")
    if not isinstance(key, str) or not _LABEL.fullmatch(key):
        raise SetupError("invalid_choice")
    if now.tzinfo is None:
        raise ValueError("naive datetime")
    if inventory is None:
        raise SetupError("host_unavailable")
    _check_inventory(inventory)
    try:
        adapter = provider_choices.resolve(inventory, role=role, key=key, feature=provider_choices.BASE_FEATURE[role],
                                           cloud_consent=inventory[role].get(key))
    except ValueError:
        raise SetupError("unavailable") from None
    if adapter.location == "cloud":
        if confirm_cloud is None:
            raise SetupError("confirm_cloud")
        if not isinstance(confirm_cloud, str) or confirm_cloud != confirm_code(adapter):
            raise SetupError("confirm_cloud_mismatch")
    elif confirm_cloud is not None:
        raise SetupError("confirmation_not_applicable")
    with _Locked(data):
        if role == "tasks" and ticktick_present(data):
            raise SetupError("tasks_conflict")
        if role == "messages" and native_present(data):   # native notices (even held) and a private channel never coexist
            raise SetupError("native_notices_present")
        choices = load(data)
        if require_existing and role not in choices:
            raise SetupError("nothing_to_change")
        old = choices.get(role)
        if old is not None and _row_state(role, old, inventory)[0] == "selected" and old["key"] == key:
            return {"result": "unchanged", "role": role, "key": key}
        rec = {**_descriptor(adapter), "selected_at": now.isoformat(timespec="seconds")}
        if adapter.location == "cloud":
            rec["cloud_disclosure"] = confirm_code(adapter)
        choices[role] = rec
        _write(data, choices)
    return {"result": "selected", "role": role, "key": key, "previous": old["key"] if old else None}


def disconnect(data, role: str) -> dict:
    """Remove the ``role`` choice (``all``: every choice). Needs no host and never selects anything else. ``all`` also
    clears a malformed settings file; a single role on malformed settings is refused (``invalid_settings``)."""
    if role not in ROLES and role != "all":
        raise SetupError("unknown_role")
    with _Locked(data):
        try:
            choices = load(data)
        except SetupError as exc:
            if exc.code != "invalid_settings" or role != "all":
                raise
            choices = None
        # An explicit disconnect is not permission to send via older credentials.
        # Write before removing the selection. A new explicit selection takes priority.
        if choices is None or (role in ("messages", "all") and "messages" in choices):
            _write_bytes(data, "messages-disconnected", b"held\n")
        # Removing a Hermes task choice must not wake dormant Apple/Todoist reads.
        ticktick = role in ("tasks", "all") and ticktick_present(data)
        if choices is None or ticktick or (role in ("tasks", "all") and "tasks" in choices):
            for source in ("reminders", "todoist"):
                _write_bytes(data, source + "-disconnected", b"held\n")
        if ticktick:
            try:
                permissions.check_file(Path(data) / TICKTICK_FILE)
                (Path(data) / TICKTICK_FILE).unlink()
                win_io.sync_dir(Path(data), nofollow=True)
            except (permissions.UnsafeStorage, OSError):
                raise SetupError("unsafe_storage") from None
        if choices is None:                             # role == "all" over malformed settings
            _write(data, {})
            _end_dream_permission(data)
            return {"result": "disconnected", "removed": [], "reset_invalid": True}
        removed = sorted(choices) if role == "all" else [role] if role in choices else []
        if removed:
            _write(data, {r: c for r, c in choices.items() if r not in removed})
        if ticktick and "tasks" not in removed:
            removed.append("tasks")
        if role in ("model", "all"):
            _end_dream_permission(data)
        if not removed:
            return {"result": "unchanged", "removed": []}
    return {"result": "disconnected", "removed": removed, "reset_invalid": False}


# ---------- model permission (control7) ----------

ROUTER_FILE = "router.json"
SWITCH_FILE = "router-switch.json"          # rollback record of the router.json Ruby replaced or created
SWITCH_SCHEMA = "ruby-router-switch/v1"
ROUTER_SCHEMA = "ruby-router/v1"
PERMIT_VERSION = "ruby-model-permission/v1"
ROUTER_MAX = 65_536
_PERMIT_CODE = re.compile(r"[0-9a-f]{16}")
_HOST_KEYS = {"registry", "gateway", "model_routes", "adapters", "profile"}


def from_host(doc) -> tuple[dict | None, str | None]:
    """``(inventory, profile)`` from what the trusted host returns: the ``set_provider_host`` document (``registry``,
    ``gateway``, ``model_routes``, ``adapters``, ``profile``) or an already discovered inventory (profile unknown).
    ``None`` is no host. Anything else is ``invalid_inventory``."""
    if doc is None:
        return None, None
    if isinstance(doc, dict) and set(doc) == set(ROLES):
        return _check_inventory(doc), None
    if not isinstance(doc, dict) or "adapters" not in doc or not set(doc) <= _HOST_KEYS:
        raise SetupError("invalid_inventory")
    profile = doc.get("profile")
    if profile is not None and not (isinstance(profile, str) and _LABEL.fullmatch(profile)):
        raise SetupError("invalid_inventory")
    try:
        adapters = [a if isinstance(a, provider_choices.Adapter) else _host_adapter(a) for a in doc["adapters"]]
        routes = doc.get("model_routes") or {}
        if not isinstance(routes, dict):
            raise ValueError("routes")
        inventory = provider_choices.discover(registry=doc.get("registry"), gateway=doc.get("gateway"),
                                              model_routes=dict(routes), adapters=adapters)
    except (AttributeError, KeyError, TypeError, ValueError):
        raise SetupError("invalid_inventory") from None
    return _check_inventory(inventory), profile


def _host_adapter(a) -> provider_choices.Adapter:
    """privacy10: ``endpoint`` is optional for compatibility (tasks / messages never have one); a model adapter without
    it is a different descriptor from the host's own, so it is never usable for a model permission."""
    base = {"role", "key", "binding", "features", "location"}
    if not isinstance(a, dict) or set(a) not in (base, base | {"endpoint"}) \
            or not isinstance(a["binding"], str) or not isinstance(a["features"], (list, tuple, set, frozenset)):
        raise ValueError("adapter")
    return provider_choices.Adapter(a["role"], a["key"], a["binding"], frozenset(a["features"]), a["location"],
                                    a.get("endpoint", ""))


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _read_plain(path: Path, limit: int, code: str) -> bytes | None:
    """Bytes of a regular file, no-follow, bounded; ``None`` when absent; anything else is ``SetupError(code)``."""
    try:
        fd = win_io.open_file(path, os.O_RDONLY)
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        raise SetupError(code) from None
    chunks, size = [], 0
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise SetupError(code)
        while size <= limit:
            chunk = os.read(fd, limit + 1 - size)
            if not chunk:
                break
            chunks.append(chunk)
            size += len(chunk)
    except OSError:
        raise SetupError(code) from None
    finally:
        os.close(fd)
    if size > limit:
        raise SetupError(code)
    return b"".join(chunks)


def _read_switch(data) -> dict | None:
    try:
        raw = permissions.read_private_file(Path(data) / SWITCH_FILE, limit=ROUTER_MAX * 2)
    except permissions.UnsafeStorage:
        raise SetupError("router_switch_unreadable") from None
    if raw is None:
        return None
    try:
        doc = _strict_json(raw)
        if not isinstance(doc, dict) or set(doc) != {"schema", "before", "written_sha256"} \
                or doc["schema"] != SWITCH_SCHEMA or not isinstance(doc["written_sha256"], str) \
                or not _SHA.fullmatch(doc["written_sha256"]):
            raise ValueError("record")
        if doc["before"] is not None:
            if not isinstance(doc["before"], str):
                raise ValueError("record")
            base64.b64decode(doc["before"].encode("ascii"), validate=True)
    except (UnicodeDecodeError, ValueError):
        raise SetupError("router_switch_unreadable") from None
    return doc


def _client_of(raw: bytes | None) -> str | None:
    if raw is None:
        return None
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return "unreadable"
    client = doc.get("client", "llama.cpp") if isinstance(doc, dict) else "unreadable"
    return client if client in ("llama.cpp", "openai-local", "hermes") else "unreadable"


def _router_plan(data, key: str, account: str, model: str) -> tuple[dict, bytes | None, dict]:
    """``(plan, current router bytes, router document Ruby would write)``. ``plan``: ``action`` create | keep | switch
    and ``from`` (the current client: llama.cpp, openai-local, hermes, unreadable; None when absent)."""
    raw = _read_plain(Path(data) / ROUTER_FILE, ROUTER_MAX, "router_unsafe")
    want = {"schema": ROUTER_SCHEMA, "client": "hermes", "model": model, "hermes": {"route": key, "account": account}}
    client = _client_of(raw)
    if raw is None:
        return {"action": "create", "from": None}, None, want
    if client == "hermes":
        doc = json.loads(raw.decode("utf-8"))
        if doc.get("hermes") == want["hermes"] and doc.get("model") == model:
            return {"action": "keep", "from": "hermes"}, raw, want
    return {"action": "switch", "from": client}, raw, want


def _router_text(plan: dict) -> str:
    if plan["action"] == "create":
        return "router.json: none yet. Ruby creates one that names only this Hermes route, label and model."
    if plan["action"] == "keep":
        return "router.json: already names exactly this Hermes route, label and model. It is left unchanged."
    return (f"router.json: currently the {plan['from']} client. It is replaced only with --switch-router; Ruby keeps "
            "its exact bytes so `providers rollback router` can restore them.")


def _permit_state(data, inventory, profile, key, account, model, scopes, limits) -> dict:
    if inventory is None:
        raise SetupError("host_unavailable")
    _check_inventory(inventory)
    if profile is None:
        raise SetupError("profile_unverified")
    if not isinstance(key, str) or not _LABEL.fullmatch(key):
        raise SetupError("invalid_choice")
    rec = load(data).get("model")
    if rec is None or rec["key"] != key or _row_state("model", rec, inventory)[0] != "selected":
        raise SetupError("select_first")
    adapter = inventory["model"][key]
    try:
        scopes = frozenset(scopes)
        if not isinstance(limits, hm.Limits):
            raise TypeError("limits")
        sha = hm.disclosure_sha256(adapter, account, model, profile, scopes, limits)
        hm.Consent(route=adapter, account=account, model=model, profile=profile, scopes=scopes, limits=limits,
                   disclosure_sha256=sha).check()
    except (TypeError, ValueError):
        raise SetupError("invalid_permission") from None
    plan, before, new = _router_plan(data, key, account, model)
    record = _read_switch(data)
    if record is not None and (before is None or _sha(before) != record["written_sha256"]):
        raise SetupError("router_record_stale")   # router.json changed since Ruby's last switch: never guess
    code = _sha(json.dumps([PERMIT_VERSION, profile, _descriptor(adapter), sha, plan["action"], plan["from"],
                            None if before is None else _sha(before)], sort_keys=True).encode())[:16]
    return {"adapter": adapter, "scopes": scopes, "plan": plan, "before": before, "new": new, "record": record,
            "disclosure": hm.disclosure(adapter, account, model, profile, scopes, limits),
            "disclosure_sha256": sha, "confirm": code}


def permit_preview(data, inventory, profile, key, *, account, model, scopes, limits) -> dict:
    """What granting the model permission for the selected model ``key`` would do; writes nothing. Returns the exact
    disclosure text, the ``router.json`` plan and the confirmation code covering both (16 hex)."""
    s = _permit_state(data, inventory, profile, key, account, model, scopes, limits)
    return {"route": key, "location": s["adapter"].location, "disclosure": s["disclosure"],
            "router": dict(s["plan"], text=_router_text(s["plan"])), "confirm_permission": s["confirm"]}


def permit(data, inventory, profile, key, *, account, model, scopes, limits, confirm, switch_router: bool = False,
           now: datetime) -> dict:
    """Grant the previewed model permission. Everything is re-derived under the workspace lock; ``confirm`` must be
    the code :func:`permit_preview` shows now, so a changed route, disclosure, router or profile grants nothing.
    Raises :class:`SetupError`; on refusal nothing is granted or written."""
    if confirm is None:
        raise SetupError("confirm_permission")
    if not isinstance(confirm, str) or not _PERMIT_CODE.fullmatch(confirm):
        raise SetupError("permission_mismatch")
    if now.tzinfo is None:
        raise ValueError("naive datetime")
    with _Locked(data):
        s = _permit_state(data, inventory, profile, key, account, model, scopes, limits)
        if confirm != s["confirm"]:
            raise SetupError("permission_mismatch")
        action = s["plan"]["action"]
        if action == "switch" and switch_router is not True:
            raise SetupError("router_switch_required")
        if action != "switch" and switch_router:
            raise SetupError("switch_not_applicable")
        store = mb.ConsentStore(data)
        try:
            store.grant(route=s["adapter"], account=account, model=model, profile=profile, scopes=s["scopes"],
                        limits=limits, confirmed_sha256=s["disclosure_sha256"], inventory=inventory, now=now)
        except hm.Refused as exc:
            raise SetupError(str(exc)) from None
        except ValueError:
            raise SetupError("unavailable") from None
        if action != "keep":
            body = json.dumps(s["new"], sort_keys=True, indent=1).encode("utf-8") + b"\n"
            before = s["record"]["before"] if s["record"] is not None else \
                (None if s["before"] is None else base64.b64encode(s["before"]).decode("ascii"))
            record = json.dumps({"schema": SWITCH_SCHEMA, "before": before, "written_sha256": _sha(body)},
                                sort_keys=True).encode("utf-8") + b"\n"
            try:
                _write_bytes(data, SWITCH_FILE, record)
                _write_bytes(data, ROUTER_FILE, body)
            except BaseException:
                store.revoke()   # the permission never outlives a router Ruby could not write
                raise
    return {"result": "granted", "route": key, "router": action}


def _permit_dream_state(data, inventory, profile, key, account, model, limits) -> dict:
    s = _permit_state(data, inventory, profile, key, account, model, hm.OVERNIGHT_SCOPES, limits)
    if s["plan"]["action"] != "keep":
        raise SetupError("permit_model_first")   # the dream only ever uses the route router.json already names
    return s


def permit_dream_preview(data, inventory, profile, key, *, account, model, limits) -> dict:
    """What letting the overnight dream use the selected model ``key`` would allow; writes nothing."""
    s = _permit_dream_state(data, inventory, profile, key, account, model, limits)
    out = {"route": key, "location": s["adapter"].location, "disclosure": s["disclosure"],
           "router": dict(s["plan"], text=_router_text(s["plan"])), "confirm_permission": s["confirm"]}
    if "tasks" in load(data):
        out["note"] = "A saved task choice holds the overnight dream, so this permission has no effect until you " \
                      "disconnect it."
    return out


def permit_dream(data, inventory, profile, key, *, account, model, limits, confirm, now: datetime) -> dict:
    """Grant the previewed dream permission, re-derived under the workspace lock as in :func:`permit`. The check-in
    permission and ``router.json`` are left alone."""
    if confirm is None:
        raise SetupError("confirm_permission")
    if now.tzinfo is None:
        raise ValueError("naive datetime")
    with _Locked(data):
        s = _permit_dream_state(data, inventory, profile, key, account, model, limits)
        if confirm != s["confirm"]:
            raise SetupError("permission_mismatch")
        try:
            mb.DreamConsentStore(data).grant(
                route=s["adapter"], account=account, model=model, profile=profile, scopes=s["scopes"], limits=limits,
                confirmed_sha256=s["disclosure_sha256"], inventory=inventory, now=now)
        except hm.Refused as exc:
            raise SetupError(str(exc)) from None
        except ValueError:
            raise SetupError("unavailable") from None
    return {"result": "granted", "route": key, "router": "keep"}


def _revoke(consents, data) -> str:
    if not os.path.lexists(Path(data) / consents.FILE):
        return "none"
    try:
        return "withdrawn" if consents(data).revoke() else "none"
    except hm.Refused as exc:
        raise SetupError(str(exc)) from None


def revoke_dream_permission(data) -> str:
    """End the overnight dream's permission only (``withdrawn`` or ``none``). Needs no host."""
    return _revoke(mb.DreamConsentStore, data)


def _end_dream_permission(data) -> None:
    """For :func:`disconnect`: its callers withdraw the check-in permission only after it succeeds, so a damaged dream
    permission file withdraws that one here before the error is reported."""
    try:
        revoke_dream_permission(data)
    except SetupError:
        _revoke(mb.ConsentStore, data)
        raise


def revoke_model_permission(data) -> str:
    """End Ruby's model permission (``withdrawn``; ``none`` when there was none), and the dream's with it. Needs no
    host. ``router.json`` is left as it is: without the permission the Hermes client refuses every request and nothing
    falls back."""
    try:
        return _revoke(mb.ConsentStore, data)
    finally:
        revoke_dream_permission(data)


def rollback_router(data) -> dict:
    """Undo Ruby's router switch: withdraw the model permission, remove the model choice, then restore the exact
    earlier ``router.json`` bytes (or remove the one Ruby created). Refused (``router_changed``) when router.json was
    edited after the switch. Needs no host."""
    with _Locked(data):
        rec = _read_switch(data)
        if rec is None:
            raise SetupError("no_router_switch")
        current = _read_plain(Path(data) / ROUTER_FILE, ROUTER_MAX, "router_unsafe")
        if current is None or _sha(current) != rec["written_sha256"]:
            raise SetupError("router_changed")
        choices = load(data)
        perm = revoke_model_permission(data)
        removed = []
        if "model" in choices:
            _write(data, {r: c for r, c in choices.items() if r != "model"})
            removed = ["model"]
        if rec["before"] is None:
            os.unlink(Path(data) / ROUTER_FILE)
            router = "removed"
        else:
            _write_bytes(data, ROUTER_FILE, base64.b64decode(rec["before"].encode("ascii")))
            router = "restored"
        os.unlink(Path(data) / SWITCH_FILE)
        win_io.sync_dir(Path(data), nofollow=True)
    return {"result": "rolled_back", "router": router, "removed": removed, "model_permission": perm}


def dream_permission_state(data, inventory, profile) -> str | None:
    """:func:`permission_state` for the overnight dream's own permission; also ``None`` when it was never given."""
    if not os.path.lexists(Path(data) / mb.DREAM_CONSENT_FILE):
        return None
    return permission_state(data, inventory, profile, consents=mb.DreamConsentStore)


def permission_state(data, inventory, profile, *, consents=mb.ConsentStore) -> str | None:
    """The selected model's permission, as Controls reports it: ``None`` (no selected model or no host), ``granted``,
    ``missing``, ``stale``, ``other_route``, ``unverified`` or ``unreadable``. Creates no file."""
    if inventory is None:
        return None
    rec = load(data).get("model")
    if rec is None or _row_state("model", rec, inventory)[0] != "selected":
        return None
    path = Path(data) / consents.FILE
    if not os.path.lexists(path):
        return "missing"
    if not profile or not os.path.lexists(str(path) + ".lock"):
        return "unverified"
    try:
        consent = consents(data).load(profile)
    except hm.Refused as exc:
        return {"no_choice": "missing", "consent_stale": "stale",
                "consent_outdated": "stale"}.get(str(exc), "unreadable")
    except (OSError, ValueError):
        return "unreadable"
    return "granted" if consent.route == inventory["model"].get(rec["key"]) else "other_route"


def router_client(data) -> dict:
    """``{"client": llama.cpp | openai-local | hermes | unreadable | None, "rollback": bool}`` for status lines."""
    try:
        client = _client_of(_read_plain(Path(data) / ROUTER_FILE, ROUTER_MAX, "router_unsafe"))
    except SetupError:
        client = "unreadable"
    return {"client": client, "rollback": os.path.lexists(Path(data) / SWITCH_FILE)}

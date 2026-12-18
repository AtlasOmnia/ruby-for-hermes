"""Controls approval of proactive personal meeting briefs (Beta 8): state, review and apply.

The ONLY scope this surface can record is fixed here, never taken from a request: personal lane, ``meeting_brief``
only, 72 h horizon, 12 local model requests per fire, 3 new previews a day, 7 days, no research route (no web).
The interactive local CLI (``proactive enable|disable``) is unchanged and stays available.

Operations (behind :func:`ruby.missions.service.command`, reached only through the authenticated Controls adapter):

* ``proactive_state`` ``{}`` -> the state below. Read-only: never creates, renews or changes anything.
* ``proactive_review`` ``{action: enable|disable}`` -> the state plus ``stamp`` (64 lowercase hex) and ``effects``
  (the human lines; authoritative). Read-only. A refusal is ``{ok: false, code}`` (the state's ``reason``).
* ``proactive_apply`` ``{action, stamp, ack_missions, ack_stop}`` -> the fresh state after the change, verified.

State (keys always present): ``state`` off|on|expired|stopped|invalid (the proactive consent), ``setup_required``
(Missions were never set up), ``enable_required`` (Missions must be turned on, or resumed after a STOP, for briefs
to run), ``stop_at`` (ISO time of a valid STOP that this approval would resume after, or a future STOP; else null),
``expires_at`` (the consent's expiry, or null), ``can_enable``, ``can_disable``, ``reason`` (short code or null).

Rules enforced here:

* ``ack_missions`` must be exactly ``enable and (setup_required or enable_required)`` and ``ack_stop`` exactly
  ``enable and stop_at is not None``; both false for ``disable``. Nothing is ever implied by another choice.
* Both stamps bind the action for less than 120 s (4 windows of 30 s). Enabling binds the entire snapshot:
  settings and revisions, consent and grant, STOP and HOLD fingerprints, control gates, stored inventory,
  disclosure digest, state and exact effects. Disabling binds only the reviewed consent and grant (for cleanup,
  the exact off transition). A new preview or a STOP must not keep that grant alive. Scope and ownership are
  checked afresh under lock. These are bindings, not authenticators: Controls owns the single-use intent,
  authentication and origin checks.
* First use (Missions never set up): personal-only Missions settings with ``cleanup_consent`` false and every
  Missions mode off, through :func:`ruby.missions.configuration.setup`. Existing settings are kept exactly; turning
  Missions on (or resuming them after the exact STOP shown) goes through :func:`configuration.set_enabled` with that
  STOP's fingerprint, and is refused when it would turn on web research or lanes beyond personal.
* STOP and HOLD markers are never written, renamed or removed. A HOLD, an unreadable or malformed STOP, a STOP in
  the future, an unavailable control state, pending revocations or a changed firewall environment refuse enabling.
  Disabling stays available during a HOLD or STOP. Disabling never turns Missions off.
* Never adopt a different consent or unowned leftovers. Before revoking, journal the reviewed grant and expected
  off document. A failed purge leaves only a cleanup retry. A CLI disable can replace the off document, but
  cannot transfer ownership of a ledger, a preview or an active grant.
* Already on: no silent renewal or re-enrolment (``already_on`` / ``missions_off``); turn off first.
* Nothing here runs research, a model, a tool or a manual action. Results carry codes, times, booleans and counts,
  never an item, title or path. A failure after a partial change is reported as ``partial_<step>:<code>``.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
from datetime import datetime, timedelta
from pathlib import Path

from ruby import win_io
from ruby.missions import configuration as C, policy, proactive as P, proactive_local

STAMP_VERSION = "ruby.missions.proactive-controls/1"
STAMP_WINDOW_S = 30
STAMP_WINDOWS = 4                      # a stamp is accepted for < STAMP_WINDOW_S * STAMP_WINDOWS = 120 s
ACTIONS = ("enable", "disable")
SETUP_PAYLOAD = {"lanes": ["personal"], "cleanup_consent": False}
STATE_KEYS = ("state", "setup_required", "enable_required", "stop_at", "expires_at", "can_enable", "can_disable",
              "reason")
MARKER_MAX = 64 * 1024
_CLEANUP = "proactive-controls-cleanup.json"
# Recovery must not need the server's settings. The receipt separately binds the exact consent bytes and grant.
_CLEANUP_SCOPE = hashlib.sha256(b"personal:meeting_brief:72:12:3:7:local/1").hexdigest()
_HEX64 = re.compile(r"[0-9a-f]{64}")
_SHAPES = {"proactive_state": set(), "proactive_review": {"action"},
           "proactive_apply": {"action", "stamp", "ack_missions", "ack_stop"}}


class Refused(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _deny(code) -> dict:
    return {"ok": False, "code": str(code)[:64]}


def scope_payload(model) -> dict:
    """The one consent payload this surface records (validated by the consent module itself)."""
    return P.payload(lanes=("personal",), kinds=("meeting_brief",), horizon_hours=72, calls=12, previews=3,
                     model=model, days=7)


def _canon(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


# ---------------------------------------------------------------- read-only facts

def _marker(path: Path):
    """sha256 of a small marker file's raw bytes; None when absent; ``unreadable`` otherwise."""
    try:
        fd = win_io.open_file(path, os.O_RDONLY)
    except FileNotFoundError:
        return None
    except OSError:
        return "unreadable"
    try:
        raw = os.read(fd, MARKER_MAX + 1)
    except OSError:
        return "unreadable"
    finally:
        os.close(fd)
    return "unreadable" if len(raw) > MARKER_MAX else hashlib.sha256(raw).hexdigest()


def _raw_sha(d: Path | None, name: str):
    if d is None:
        return None
    try:
        if not C._check_file(d / name):
            return None
        return hashlib.sha256(C._read_bytes(d / name)).hexdigest()
    except Exception:  # noqa: BLE001 — unsafe or unreadable: a fixed value (still bound, still refused later)
        return "unreadable"


def _unique_object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate key")
    return obj


def _check_preview(entry: Path, identity: str, receipt: dict) -> None:
    # Old receipts can include opaque previews (or a directory that couldn't be listed at revocation).
    # A late / replaced file needs positive proof. Never ignore an explicit conflicting grant or kind.
    try:
        preview = json.loads(C._read_bytes(entry).decode("utf-8"), object_pairs_hook=_unique_object,
                             parse_constant=P._no_constant)
    except (ValueError, RecursionError):
        raise Refused("cleanup_blocked") from None
    prior = receipt["previews"]
    known = identity in prior if prior is not None else receipt["directory"] is not None
    if (not isinstance(preview, dict) or preview.get("kind", "meeting_brief") != "meeting_brief"
            or ((not known or "grant" in preview) and preview.get("grant") != receipt["grant"])):
        raise Refused("cleanup_blocked")


def _preview_ids(d: Path | None, receipt: dict | None = None) -> list[str] | None:
    """Opaque identities only. Check ownership locally on retries; never return preview contents."""
    try:
        if d is None or not C._check_dir(d / P.PREVIEW_DIR, private=True):
            return []
        ids = []
        for entry in (d / P.PREVIEW_DIR).iterdir():
            if entry.suffix == ".json":
                if not C._check_file(entry):
                    return None
                st = entry.lstat()
                identity = [entry.name, st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns]
                key = hashlib.sha256(_canon(identity).encode()).hexdigest()
                if receipt is not None:
                    _check_preview(entry, key, receipt)
                ids.append(key)
        return sorted(ids)
    except (OSError, C.ConfigError):
        return None


def _read_receipt(path: Path) -> dict:
    receipt = json.loads(C._read_bytes(path), object_pairs_hook=_unique_object, parse_constant=P._no_constant)
    if not isinstance(receipt, dict) or set(receipt) != {
            "scope", "grant", "before", "off", "ledger", "previews", "directory"}:
        raise ValueError("receipt")
    previews, directory, ledger = receipt["previews"], receipt["directory"], receipt["ledger"]
    if (receipt["scope"] != _CLEANUP_SCOPE
            or not all(_HEX64.fullmatch(receipt[k]) for k in ("grant", "before", "off"))
            or (ledger not in (None, "unreadable") and not _HEX64.fullmatch(ledger))
            or (previews is not None and (not isinstance(previews, list) or not all(_HEX64.fullmatch(x) for x in previews)))
            or (directory is not None and (not isinstance(directory, list) or len(directory) != 2
                                           or not all(type(x) is int for x in directory)))):
        raise ValueError("receipt")
    return receipt


def _check_scope(d: Path | None, f: dict) -> None:
    """Both grant APIs purge the whole store. Establish ownership *before* considering lifetime or STOP."""
    doc = f["pdoc"]
    if doc and doc["enabled"]:
        # Compare the stored payload directly, not P.payload(**...) which normalizes lists and supplies defaults.
        consent = doc["consent"]
        start, end = C._aware(consent["at"]), C._aware(consent["expires_at"])
        if (P._payload_of(doc) != scope_payload(doc["model"]) or start is None or end is None
                or end - start != timedelta(days=doc["days"])):
            raise Refused("scope_mismatch")
        f["grant"] = P.grant_digest(doc)
    elif f["p_err"] and d is not None and f["consent_sha"] not in (None, "unreadable"):
        # Preserve the existing reset of a broken, empty file, but not of a recognizable damaged grant.
        try:
            raw = json.loads(C._read_bytes(d / P.FILE))
        except (ValueError, RecursionError):
            raw = None
        if isinstance(raw, dict) and (set(raw) & (P._KEYS_ON - {"schema", "updated_at"})):
            raise Refused("scope_mismatch")
    if f["consent_sha"] == "unreadable" or (doc is not None and not f["consent_sha"]):
        raise Refused("proactive_unreadable")

    if _raw_sha(d, P.FILE) != f["consent_sha"]:
        raise Refused("state_changed")
    if d is not None and C._check_file(d / _CLEANUP):
        if doc and not doc["enabled"] and C._aware(doc["updated_at"]) is not None:
            # The CLI writes a fresh timestamp even after an interrupted journal. A fresh review binds its
            # exact off bytes plus the original receipt. Don't accept an ambiguous off document.
            if json.loads(C._read_bytes(d / P.FILE), object_pairs_hook=_unique_object) != doc:
                raise Refused("state_changed")
            f["pending"] = True
        try:
            receipt = f["receipt"] = _read_receipt(d / _CLEANUP)
        except (C.ConfigError, OSError, ValueError, TypeError, RecursionError):
            raise Refused("cleanup_blocked" if f["pending"] else "scope_mismatch") from None
        if not f["pending"] and (receipt["before"] != f["consent_sha"] or receipt["grant"] != f["grant"]):
            raise Refused("scope_mismatch")  # even another matching grant cannot inherit this retry
        # Otherwise interrupted between journal and revocation: only the original grant can finish disabling.

    if d is not None:
        try:
            st = (d / P.PREVIEW_DIR).lstat()
            f["directory"] = [st.st_dev, st.st_ino]
        except FileNotFoundError:
            pass
    prior = f["receipt"]
    if prior and prior["previews"] is None and f["consent_sha"] != prior["off"]:
        # A changed off file cannot carry forward an unknown inventory. Require a matching grant on each.
        prior = dict(prior, previews=[])
    f["previews"] = _preview_ids(d, prior)
    f["ledger"] = _raw_sha(d, P.LEDGER)
    if prior is not None:
        # No grant is embedded in a ledger. Never infer its ownership from nearby previews. A first preview
        # can create a previously absent directory; a replacement of an existing nonempty store is not ours.
        if (f["ledger"] not in (None, "unreadable", prior["ledger"])
                or (f["previews"] and prior["directory"] is not None and f["directory"] != prior["directory"])):
            raise Refused("cleanup_blocked")
    elif not f["grant"] and (f["previews"] != [] or f["ledger"] is not None):
        raise Refused("scope_mismatch")  # off or missing without a receipt proves no ownership


def inspect(data: Path, now: datetime) -> dict:
    """Everything the state, the effects and the stamp depend on (fresh reads; nothing is created)."""
    f: dict = {"model": proactive_local.configured(data)}
    try:
        f["doc"], f["cfg_err"] = C.load(data), None
    except C.ConfigError as exc:
        f["doc"], f["cfg_err"] = None, exc.code
    try:
        d = C._existing_dir(data)
    except C.ConfigError:
        d = None
    f["config_sha"] = _raw_sha(d, C.CONFIG)
    f["consent_sha"] = _raw_sha(d, P.FILE)
    try:
        f["pdoc"], f["p_err"] = P.load(data), None
    except P.ProactiveError as exc:
        f["pdoc"], f["p_err"] = None, exc.code
    except Exception:  # noqa: BLE001 — any damage (deep nesting included) is an invalid consent
        f["pdoc"], f["p_err"] = None, "proactive_invalid"
    f.update(grant=None, receipt=None, pending=False, blocked=False, previews=None, ledger=None, directory=None)
    try:
        _check_scope(d, f)
    except Refused as exc:
        if exc.code == "cleanup_blocked" and f["pending"]:
            f["blocked"] = True  # consent is verifiably off, even though the remaining store isn't ours
        else:
            f["pdoc"], f["p_err"] = None, exc.code
    except Exception:  # noqa: BLE001 — unreadable or malformed ownership evidence never permits global deletion
        f["pdoc"], f["p_err"] = None, "scope_mismatch"
    # STOP: decided from the marker itself, independently of any HOLD
    f["stop_fp"] = C.stop_fingerprint(data)
    f["hold_fp"] = _marker(Path(data) / "HOLD")
    stop = None
    if f["stop_fp"] is None:
        f["stop"] = "absent"
    elif f["stop_fp"] == "unreadable":
        f["stop"] = "unreadable"
    else:
        try:
            from ruby.hands import authority
            stop = authority.read_stop(Path(data))
        except Exception:  # noqa: BLE001
            stop = None
        f["stop"] = "valid" if stop is not None else "malformed"
    f["stop_time"] = stop["at"] if stop is not None else None
    f["control"] = C.control_code(data, now)
    f["fence"] = C.fence_present(data)
    f["now_s"] = now.replace(microsecond=0)
    return f


def _proactive_state(f: dict) -> str:
    if f["p_err"] is not None:
        return "invalid"
    doc = f["pdoc"]
    if doc is None or not doc["enabled"]:
        return "off"
    if f["now_s"] >= C._aware(doc["consent"]["expires_at"]):
        return "expired"
    if f["stop"] in ("unreadable", "malformed"):
        return "stopped"
    if f["stop"] == "valid" and f["stop_time"] >= C._aware(doc["consent"]["at"]):
        return "stopped"
    return "on"


def _missions_stopped(f: dict) -> bool:
    """A valid STOP on record for the Missions consent (the Missions epoch rule, :func:`C.stop_on_record`)."""
    if f["stop"] != "valid":
        return False
    doc = f["doc"]
    consent = C._aware(doc["consent_at"]) if doc is not None and doc["consent_at"] else None
    return consent is None or consent <= f["stop_time"]


def _modes(doc: dict) -> dict:
    return {n: doc["capabilities"][n]["mode"] for n in policy.EXECUTABLE}


def _enable_block(f: dict, state: str, setup_required: bool, enable_required: bool) -> str | None:
    """Why enabling must be refused now (a short code), or None."""
    if state == "invalid":
        return f["p_err"]
    if f["blocked"]:
        return "cleanup_blocked"
    if f["receipt"] is not None:
        return "cleanup_pending" if f["pending"] else "state_changed"
    if f["cfg_err"] is not None:
        return f["cfg_err"]
    if f["model"] is None or (state == "on" and f["model"] != f["pdoc"]["model"]):
        return "local_model_required"
    if state == "on":
        return "missions_off" if enable_required else "already_on"
    if f["previews"] is None or f["ledger"] == "unreadable":
        return "unsafe_path"
    if f["stop"] in ("unreadable", "malformed"):
        return "stop_invalid"
    if f["control"] is not None:
        return f["control"]
    if f["stop"] == "valid" and f["stop_time"] >= f["now_s"]:
        return "stop_future"
    if f["fence"]:
        return "revocations_pending"
    doc = f["doc"]
    try:
        env, profile = C._environment(Path(f["data"])), C._profile(Path(f["data"]))
    except C.ConfigError as exc:
        return exc.code
    if doc is not None:
        if doc["environment"] != env or doc["profile"] != profile:
            return "environment_changed"
        if enable_required:
            if _modes(doc)["public_research"] != "off":
                return "missions_web_mode"
            if list(doc["lanes"]) != ["personal"]:
                return "missions_lanes_wider"
        else:
            return C.gate_state(f["data"], revision=None, now=f["now"], hours=False)
    return None


def _can_disable(f: dict) -> bool:
    return (not f["blocked"] and (_proactive_state(f) != "off" or f["pending"])
            and f["p_err"] in (None, "proactive_invalid"))


def state_of(f: dict) -> dict:
    doc = f["doc"]
    setup_required = doc is None and f["cfg_err"] is None
    if f["cfg_err"] is not None:
        enable_required = False
    else:
        enable_required = doc is None or not doc["enabled"] or _missions_stopped(f)
    state = _proactive_state(f)
    stop_at = None
    if f["stop"] == "valid":
        pdoc = f["pdoc"]
        hits_consent = pdoc is not None and pdoc["enabled"] and f["stop_time"] >= C._aware(pdoc["consent"]["at"])
        if _missions_stopped(f) or hits_consent or f["stop_time"] >= f["now_s"]:
            stop_at = f["stop_time"].isoformat()
    block = _enable_block(f, state, setup_required, enable_required)
    expires = f["pdoc"]["consent"]["expires_at"] if f["pdoc"] is not None and f["pdoc"]["enabled"] else None
    return {"state": state, "setup_required": setup_required, "enable_required": enable_required,
            "stop_at": stop_at, "expires_at": expires, "can_enable": block is None, "can_disable": _can_disable(f),
            "reason": block}


# ---------------------------------------------------------------- human effect lines (authoritative)

def _settings_line(doc: dict) -> str:
    modes = _modes(doc)
    return ("Your existing Missions settings are kept exactly: lanes " + ", ".join(doc["lanes"]) + "; modes "
            + ", ".join(f"{k} {modes[k]}" for k in policy.EXECUTABLE) + "; packet cleanup consent "
            + ("yes" if doc["retention"]["cleanup_consent"] else "no") + ".")


def _stop_line(f: dict, st: dict) -> str:
    resume = _missions_stopped(f)
    what = "Missions and these briefs" if resume else "these briefs"
    line = (f"A STOP from {st['stop_at']} is on record. Approving resumes {what} after that STOP "
            "(separate choice). The STOP stays on record and is never removed.")
    if not resume:
        return line
    if f["doc"] is None:
        return line + " With first-time setup, all Missions modes stay off."
    # Show what can actually run once enabled, not expired or lane-excluded settings.
    settings = policy.load_settings({**C.engine_settings(f["doc"]), "enabled": True})
    active = []
    for name in policy.EXECUTABLE:
        mode = policy.decide(settings, name, "personal", now=f["now"]).mode
        if mode != "off":
            active.append(f"{name} {mode}")
    if not active:
        return line + " No existing Missions mode can resume now."
    return (line + " These existing modes can resume: " + ", ".join(active)
            + ". Auto can run without asking; ask still requires approval.")


def effects(f: dict, st: dict, action: str) -> list:
    doc = f["doc"]
    if action == "disable":
        mission_word = "not set up" if doc is None else "on" if doc["enabled"] else "off"
        action_line = ("Personal meeting briefs are already off. Retry deleting the remaining local brief previews"
                       if f["pending"] else "Turn off personal meeting briefs now and delete every local brief preview")
        count = ("count unavailable" if f["previews"] is None else f"{len(f['previews'])} stored on this computer")
        return [
            f"{action_line} ({count}).",
            f"Ruby Missions stay {mission_word}: this does not turn Missions off, does not change STOP or HOLD and "
            "changes no other setting.",
            "The count and Missions status are as of this review. "
            + ("Only the remaining previews for this approval are removed." if f["pending"] else
               "Deletion includes any new previews for this approval."),
            "Briefs can be approved again later; that is a new 7-day choice.",
        ]
    lines = ["Approve personal meeting briefs only: for 7 days Ruby prepares local previews for your upcoming "
             "personal meetings."]
    if st["setup_required"]:
        lines.append("First-time personal setup (separate choice): creates Ruby Missions settings for the personal "
                     "lane only, with every Missions mode off (" + ", ".join(policy.EXECUTABLE) + ") and automatic "
                     "packet cleanup off. Nothing else is set up.")
    if st["enable_required"]:
        resume = _missions_stopped(f) and doc is not None and doc["enabled"]
        lines.append(("Resume Ruby Missions after the STOP below" if resume else "Turn Ruby Missions on")
                     + " (separate choice): briefs run only while Missions are on.")
        if doc is not None:
            lines.append(_settings_line(doc))
            lines.append("Turning Missions on or resuming them can withdraw pending Hands offers and invalidate their approvals. No action is approved here.")
    if st["stop_at"] is not None:
        lines.append(_stop_line(f, st))
    if st["state"] in ("expired", "stopped"):
        lines.append(f"This replaces the earlier {st['state']} brief consent; its local previews are deleted.")
    lines.extend(P.disclosure(scope_payload(f["model"]))[0])
    lines.append("No web search or web pages; nothing is sent, booked or bought; no new lanes, permissions or "
                 "other modes.")
    lines.append("Briefs are prepared only on the fires of Ruby's Missions schedule, inside your hours. Approving "
                 "here does not register that schedule: if it is not registered on this computer (rubyctl missions "
                 "enable), no brief is prepared.")
    lines.append("Turning briefs off later does not turn Missions off.")
    return lines


# ---------------------------------------------------------------- stamp (binding, < 120 s)

def _disable_key(f: dict) -> str:
    # Off documents have no grant ID. Only the original receipt identifies a cleanup retry. Re-check
    # the changing inventory (including any late preview) under both locks before cleanup.
    identity = {"action": "disable", "consent": f["consent_sha"], "grant": f["grant"],
                "cleanup": f["receipt"] if f["pending"] else None}
    return hashlib.sha256(_canon(identity).encode("utf-8")).hexdigest()


def _snapshot_key(f: dict, st: dict, action: str, fx: list) -> str:
    if action == "disable":
        return _disable_key(f)
    doc = f["doc"]
    snap = {"v": STAMP_VERSION, "action": action, "config": f["config_sha"], "config_err": f["cfg_err"],
            "consent": f["consent_sha"], "consent_err": f["p_err"], "grant": f["grant"], "stop": f["stop_fp"],
            "receipt": f["receipt"], "directory": f["directory"], "previews": f["previews"], "ledger": f["ledger"],
            "hold": f["hold_fp"], "control": f["control"], "fence": f["fence"],
            "revision": doc["revision"] if doc else 0, "policy_revision": doc["policy_revision"] if doc else 0,
            "disclosure": P.disclosure(scope_payload(f["model"]))[1],
            "effects": hashlib.sha256("\n".join(fx).encode("utf-8")).hexdigest(), "state": st}
    return hashlib.sha256(_canon(snap).encode("utf-8")).hexdigest()


def _window(now: datetime) -> int:
    return int(now.timestamp()) // STAMP_WINDOW_S


def _stamp(key: str, window: int) -> str:
    return hashlib.sha256(f"{STAMP_VERSION}|{key}|{window}".encode("ascii")).hexdigest()


def _stamp_ok(stamp: str, key: str, now: datetime) -> bool:
    w = _window(now)
    ok = False
    for i in range(STAMP_WINDOWS):
        ok |= secrets.compare_digest(stamp, _stamp(key, w - i))
    return ok


# ---------------------------------------------------------------- operations

def _facts(data: Path, now: datetime) -> dict:
    f = inspect(data, now)
    f["data"], f["now"] = data, now
    return f


def get_state(data: Path, now: datetime) -> dict:
    return {"ok": True, **state_of(_facts(data, now))}


def _allowed(st: dict, action: str) -> str | None:
    if action == "enable":
        return None if st["can_enable"] else (st["reason"] or "refused")
    if st["can_disable"]:
        return None
    return st["reason"] if st["state"] == "invalid" or st["reason"] == "cleanup_blocked" else "already_off"


def review(data: Path, action, now: datetime) -> dict:
    if action not in ACTIONS:
        return _deny("bad_action")
    f = _facts(data, now)
    st = state_of(f)
    why = _allowed(st, action)
    if why:
        return _deny(why)
    fx = effects(f, st, action)
    return {"ok": True, **st, "stamp": _stamp(_snapshot_key(f, st, action, fx), _window(now)), "effects": fx}


def _code(exc: BaseException) -> str:
    code = getattr(exc, "code", None)
    return code if isinstance(code, str) and code else "internal_" + type(exc).__name__.lower()[:30]


def _fail(done: list, code: str) -> dict:
    return _deny(f"partial_{done[-1]}:{code}" if done else code)


def apply(data: Path, payload: dict, now: datetime) -> dict:
    action, stamp = payload["action"], payload["stamp"]
    ack_m, ack_s = payload["ack_missions"], payload["ack_stop"]
    if action not in ACTIONS:
        return _deny("bad_action")
    if not isinstance(stamp, str) or not _HEX64.fullmatch(stamp) or type(ack_m) is not bool \
            or type(ack_s) is not bool:
        return _deny("bad_payload")
    f = _facts(data, now)
    st = state_of(f)
    why = _allowed(st, action)
    if why:
        return _deny(why)
    fx = effects(f, st, action)
    key = _snapshot_key(f, st, action, fx)
    if not _stamp_ok(stamp, key, now):
        return _deny("review_stale")
    want_m = action == "enable" and (st["setup_required"] or st["enable_required"])
    want_s = action == "enable" and st["stop_at"] is not None
    if ack_m is not want_m:
        return _deny("ack_missions_required" if want_m else "ack_missions_unexpected")
    if ack_s is not want_s:
        return _deny("ack_stop_required" if want_s else "ack_stop_unexpected")
    return _disable(data, key, now) if action == "disable" else _enable(data, f, st, now)


def _written_sha(doc: dict) -> str:
    # Match C.write_private_json, including non-ASCII settings. Derive from the writer's return value,
    # never a subsequent load that could already belong to someone else.
    raw = json.dumps(doc, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _rollback_missions(data: Path, f: dict, enabled: dict, now: datetime) -> bool:
    """One restrictive CAS, never a snapshot restore. Leave setup and all other settings alone."""
    def turn_off(doc):
        # C.mutate holds the configuration lock and has checked the revision. Also reject same-revision
        # replacements and any intervening grant writer, including an ambiguous post-replace error.
        d = C._existing_dir(data)
        if (d is None or doc != enabled or not doc["enabled"] or _raw_sha(d, C.CONFIG) != _written_sha(enabled)
                or _raw_sha(d, P.FILE) != f["consent_sha"] or C._check_file(d / _CLEANUP)):
            raise Refused("state_changed")
        doc["enabled"] = False
        # Ordinary disable retains the new epoch. Undo this enable's epoch too so a later approval
        # must still acknowledge any previously effective STOP. Never re-enable a stopped configuration.
        doc["consent_at"] = f["doc"]["consent_at"] if f["doc"] else None
        return doc

    try:
        off = C.mutate(data, enabled["revision"], turn_off, now=now, restrictive=True)
        return not off["enabled"] and C.load(data) == off
    except Exception:  # noqa: BLE001 — preserve the original failure; do not claim unverified compensation
        return False


def _enable(data: Path, f: dict, st: dict, now: datetime) -> dict:
    done: list = []
    enabled = None
    attempted = None
    try:
        rev = f["doc"]["revision"] if f["doc"] is not None else 0
        if st["setup_required"]:
            rev = C.setup(data, dict(SETUP_PAYLOAD), revision=0, now=now)["revision"]
            done.append("setup")
        if st["enable_required"]:
            enabled = C.set_enabled(data, enabled=True, modes=None, revision=rev, now=now,
                                    stop_marker=f["stop_fp"])
            rev = enabled["revision"]
            done.append("missions")
        p = scope_payload(f["model"])
        digest = P.disclosure(p)[1]
        config_sha = _written_sha(enabled) if enabled is not None else f["config_sha"]
        with C.locked(data) as d:  # one Controls apply at a time; re-check under lock
            g = _facts(data, now)
            if (g["model"] != f["model"] or g["consent_sha"] != f["consent_sha"] or g["stop_fp"] != f["stop_fp"] or g["hold_fp"] != f["hold_fp"]
                    or g["receipt"] is not None or g["directory"] != f["directory"]
                    or g["ledger"] != f["ledger"] or g["previews"] != f["previews"]
                    or g["control"] is not None or g["fence"] or g["doc"] is None or g["doc"]["revision"] != rev
                    or g["config_sha"] != config_sha or not g["doc"]["enabled"] or _missions_stopped(g)
                    or _proactive_state(g) != st["state"]):
                raise Refused("state_changed")

            def before_write(candidate):
                nonlocal attempted
                if (_raw_sha(d, C.CONFIG) != config_sha or _raw_sha(d, P.FILE) != f["consent_sha"]
                        or C.stop_fingerprint(data) != f["stop_fp"] or _marker(data / "HOLD") != f["hold_fp"]
                        or C.control_code(data, now) is not None or C.fence_present(data)):
                    raise Refused("state_changed")
                attempted = _written_sha(candidate)

            try:
                P.enable(data, p, digest=digest, now=now, before_write=before_write)
            except Exception:
                # A directory sync can fail after the atomic replacement. Only our exact new grant counts.
                if attempted is not None and _raw_sha(d, P.FILE) == attempted:
                    done.append("consent")
                raise
            done.append("consent")
        # After a committed grant, report verification errors without changing either authority.
        fresh = _facts(data, now)
        if fresh["cfg_err"]:
            return _fail(done, fresh["cfg_err"])
        out = state_of(fresh)
    except Exception as exc:  # noqa: BLE001 — a content-free code; a partial change is named, never masked
        if done and done[-1] == "missions" and enabled is not None and _rollback_missions(data, f, enabled, now):
            done.append("rollback")
        return _fail(done, _code(exc))
    if (out["state"] != "on" or out["setup_required"] or out["enable_required"]
            or fresh["model"] != f["model"] or fresh["consent_sha"] != attempted):
        return _fail(done, "not_in_force")
    return {"ok": True, **out}


def _withdraw(data: Path, d: Path, f: dict, now: datetime) -> None:
    """Called under the configuration lock. Keep the write-ahead receipt until *both* stores are empty."""
    receipt = f["receipt"]
    if not f["pending"] and f["grant"]:
        off = {"schema": P.SCHEMA, "enabled": False, "updated_at": C._iso(now)}
        receipt = {"scope": _CLEANUP_SCOPE, "grant": f["grant"], "before": f["consent_sha"],
                   "off": hashlib.sha256(_canon(off).encode()).hexdigest(),
                   "previews": f["previews"], "ledger": f["ledger"], "directory": f["directory"]}
        C.write_private_json(d, _CLEANUP, receipt)
    if _raw_sha(d, P.FILE) != f["consent_sha"]:
        raise Refused("state_changed")
    if not f["pending"]:
        try:
            P.disable(data, now=now)  # the existing API closes the gate before the first unlink
        except Exception:
            if receipt and _raw_sha(d, P.FILE) == receipt["off"]:
                raise Refused("partial_disable:cleanup_pending") from None
            raise
    if receipt is None:  # legacy invalid file, no grant and no stored data
        return
    off_sha = f["consent_sha"] if f["pending"] else receipt["off"]
    if _raw_sha(d, P.FILE) != off_sha:
        raise Refused("partial_disable:not_in_force")
    try:
        # A fire could have passed its final gate before revocation. Don't certify deletion while it can write.
        fd = P._take_lock(d)
        if fd is None:
            raise Refused("busy")
        try:
            if f["pending"]:
                # Both locks held. Re-read the proof, including late preview grant IDs, before any unlink.
                current = inspect(data, now)
                if current["blocked"]:
                    raise Refused("cleanup_blocked")
                if (not current["pending"] or current["p_err"] or current["receipt"] != receipt
                        or current["consent_sha"] != off_sha or current["previews"] is None
                        or current["ledger"] == "unreadable" or current["ledger"] != f["ledger"]
                        or current["previews"] != f["previews"] or current["directory"] != f["directory"]
                        or _raw_sha(d, P.FILE) != off_sha):
                    raise Refused("state_changed")
                if current["previews"] or current["ledger"] is not None:
                    P._purge(d)
            if (_preview_ids(d) != [] or _raw_sha(d, P.LEDGER) is not None
                    or _raw_sha(d, P.FILE) != off_sha or _read_receipt(d / _CLEANUP) != receipt):
                raise Refused("cleanup_pending")
            (d / _CLEANUP).unlink()
        finally:
            P._release_lock(fd)
    except Refused as exc:
        reason = "cleanup_blocked" if exc.code == "cleanup_blocked" else "cleanup_pending"
        raise Refused("partial_disable:" + reason) from None
    except Exception:  # noqa: BLE001 — a failed enumeration is not an empty directory
        raise Refused("partial_disable:cleanup_pending") from None


def _disable(data: Path, key: str, now: datetime) -> dict:
    try:
        with C.locked(data) as d:
            g = _facts(data, now)
            if not _can_disable(g) or _disable_key(g) != key:
                raise Refused("state_changed")
            _withdraw(data, d, g, now)
    except Exception as exc:  # noqa: BLE001
        return _deny(_code(exc))
    out = state_of(_facts(data, now))
    if out["state"] != "off":
        return _deny("partial_disable:not_in_force")
    if out["reason"] == "cleanup_blocked":
        return _deny("partial_disable:cleanup_blocked")
    if out["can_disable"]:
        return _deny("partial_disable:cleanup_pending")
    return {"ok": True, **out}


def command(data: Path, op: str, payload, *, now: datetime) -> dict:
    """Entry from :func:`ruby.missions.service.command` (which already checked ``data`` and ``now``)."""
    if op not in _SHAPES:
        return _deny("unknown_op")
    if not isinstance(payload, dict) or set(payload) != _SHAPES[op]:
        return _deny("bad_payload")
    try:
        if op == "proactive_state":
            return get_state(data, now)
        if op == "proactive_review":
            return review(data, payload["action"], now)
        return apply(data, payload, now)
    except (C.ConfigError, P.ProactiveError, Refused) as exc:
        return _deny(exc.code)
    except Exception as exc:  # noqa: BLE001 — never leak detail across the dashboard boundary
        return _deny("internal_" + type(exc).__name__.lower()[:30])

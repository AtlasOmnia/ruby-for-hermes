"""Beta 5 mission authority, executor side: deny-only binding, live revocation and sanitized receipts.

A mission request (``protocol.is_reserved``: id ``msn_<32 hex>`` or ``why_ref`` ``mission:...``) runs only when ALL of
these hold, and each is re-checked by Hands itself (never by the mission worker):

- Hands' local ``hands.json`` ``missions`` block is enabled and names this profile, environment and lane;
- Ruby's workspace is provably ``production`` (``authority.workspace_live``; an unconfigured legacy workspace is not);
- the issuer published ``<queue>/missions/bindings/<request_id>.json`` (``ruby-mission-binding/v1``) binding the exact
  request id, action, params hash, evidence, grant id, authenticated reply, verified delivery, profile / environment /
  lane, occurrence / generation, policy revision and expiry; it is used once;
- the exact grant it names is consumed (``authority.authorize_bound``);
- no live revocation (``<queue>/missions/revocations``) denies it, re-read before provider access and before every
  provider write, undo included;
- the approving reply came over the one qualified channel, Telegram (an iMessage-sourced binding, which earlier code
  could publish, is ``mission:channel``; legacy grants are not affected);
- on Windows, the mission areas, ``grants`` / ``grants/used``, the binding file and the grant file are owner-only
  (owner and DACL, ``ruby.hands.winacl``), re-checked with the guard; anything else is ``mission:storage_unsafe``.

Revocations are deny-only: a file can only narrow what runs; a missing, unreadable or malformed revocation area denies
every mission request; every valid revocation Hands has seen is latched in ``hands.db`` so deleting the file never
revives a binding. Receipts (``<queue>/missions/receipts/<request_id>.json``) carry status, fixed codes, counts and the
reconciliation verdict only: no task text, no inverse, no undo token (mission rows never get one).

Stdlib only; no Ruby imports (the executor runs from its own profile without Ruby's sources).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import authority, protocol, winacl

BINDING_SCHEMA = "ruby-mission-binding/v1"
REVOCATION_SCHEMA = "ruby-mission-revocation/v1"
RECEIPT_SCHEMA = "ruby-mission-receipt/v1"
AREA = "missions"
BINDINGS, REVOCATIONS, RECEIPTS = "bindings", "revocations", "receipts"
BINDING_ID_RE = re.compile(r"b[0-9a-f]{32}", re.ASCII)
PROFILE_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,31}", re.ASCII)
OCCURRENCE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}", re.ASCII)
SHA_RE = authority.SHA_RE
ENVIRONMENTS = ("production",)        # live Todoist writes only ever come from a provably production workspace
KINDS = ("act", "undo")
MAX_BINDING_BYTES = 4096
MAX_REVOCATIONS = 2048
RECEIPT_WINDOW = timedelta(days=30)
BINDING_KEYS = frozenset({
    "v", "schema", "binding_id", "kind", "request_id", "action_type", "params_sha256", "grant_id", "offer_digest",
    "evidence_sources", "evidence_digest", "profile", "environment", "lane", "occurrence", "generation",
    "policy_revision", "undo_of", "issued_at", "expires_at", "reply", "delivery", "binding_sha256",
})
DELIVERY_KEYS = frozenset({"chat_id", "message_id"})
REVOCATION_KINDS = {
    "binding": frozenset({"binding_id"}),
    "occurrence": frozenset({"lane", "occurrence", "min_generation"}),
    "cancel": frozenset({"lane", "occurrence"}),
    "policy": frozenset({"min_revision"}),
    "all": frozenset(),
}
_REVOCATION_BASE = frozenset({"v", "schema", "kind", "profile", "at"})
CONFIG_KEYS = frozenset({"enabled", "profile", "environment", "lanes"})
QUALIFIED_REPLY = "telegram"          # the only qualified mission approval channel (iMessage pointers are refused)
_WINDOWS = winacl.WINDOWS             # POSIX mode bits do not describe a Windows DACL


class MissionConfigError(ValueError):
    """The ``missions`` block of ``hands.json`` is malformed."""


def _positive_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 1


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="seconds")


# ---------- local configuration (Hands-owned, deny-only) ----------

def parse_config(raw) -> dict:
    """``hands.json`` ``missions``: absent or ``{"enabled": false}`` = mission dispatch off (the default). Enabled
    requires exactly ``{enabled, profile, environment, lanes}``; nothing here can authorize a request by itself."""
    if raw is None:
        return {"enabled": False}
    if not isinstance(raw, dict) or not isinstance(raw.get("enabled"), bool) or set(raw) - CONFIG_KEYS:
        raise MissionConfigError("missions must be {enabled, profile, environment, lanes}")
    if not raw["enabled"]:
        return {"enabled": False}
    lanes = raw.get("lanes")
    if (set(raw) != CONFIG_KEYS or not isinstance(raw.get("profile"), str) or
            PROFILE_RE.fullmatch(raw["profile"]) is None or raw.get("environment") not in ENVIRONMENTS or
            not isinstance(lanes, list) or not lanes or len(set(lanes)) != len(lanes) or
            not all(lane in protocol.ORIGIN_LANES for lane in lanes)):
        raise MissionConfigError("missions must be {enabled, profile, environment, lanes}")
    return {"enabled": True, "profile": raw["profile"], "environment": raw["environment"], "lanes": list(lanes)}


# ---------- layout ----------

def area(root) -> Path:
    return Path(root) / AREA


def ensure(root) -> None:
    """Create the private mission areas inside Hands' queue (Hands only; the issuer never creates them). Windows:
    created with a protected owner-only DACL (never the parent's inheritable ACL); an existing directory is left as
    found and refused at admission when it is not owner-only."""
    base = area(root)
    for directory in (base, base / BINDINGS, base / REVOCATIONS, base / RECEIPTS):
        if _WINDOWS:
            winacl.make_private_dir(directory)
        else:
            directory.mkdir(mode=0o700, exist_ok=True)
        if not authority._real_dir(directory):
            raise OSError("mission area is not a real directory")
        if not _WINDOWS:
            directory.chmod(0o700)


def available(root) -> bool:
    base = area(root)
    return all(authority._real_dir(d) for d in (base, base / BINDINGS, base / REVOCATIONS, base / RECEIPTS))


def binding_path(root, request_id: str) -> Path:
    return area(root) / BINDINGS / f"{request_id}.json"


def storage_refusal(root, binding: dict | None = None, request_id: str | None = None) -> str | None:
    """Windows only (``None`` elsewhere): ``mission:storage_unsafe`` unless every entry that carries mission
    authority is owner-only -- the mission areas, ``grants`` and ``grants/used``, and, when given, the request's
    binding file and the grant file its binding names. Nothing is repaired."""
    if not _WINDOWS:
        return None
    root = Path(root)
    base = area(root)
    try:
        for directory in (base, base / BINDINGS, base / REVOCATIONS, base / RECEIPTS, root / "grants",
                          root / "grants" / "used"):
            winacl.check_dir(directory)
        if request_id is not None:
            winacl.check_file(binding_path(root, request_id))
        if binding is not None and isinstance(binding.get("grant_id"), str) and \
                authority.GRANT_ID_RE.fullmatch(binding["grant_id"]):
            winacl.check_file(root / "grants" / f"{binding['grant_id']}.json")
    except (winacl.UnsafeStorage, OSError, ValueError):
        return "mission:storage_unsafe"
    return None


# ---------- binding ----------

def binding_digest(binding: dict) -> str:
    return hashlib.sha256(authority.canonical_json(
        {k: v for k, v in binding.items() if k != "binding_sha256"})).hexdigest()


def load_binding(root, request_id: str) -> dict | None:
    path = binding_path(root, request_id)
    try:
        info = path.lstat()
    except OSError:
        return None
    if not os.path.isfile(path) or path.is_symlink() or info.st_size > MAX_BINDING_BYTES:
        return None
    doc = authority.read_json(path)
    return doc if isinstance(doc, dict) else None


def _binding_shape_ok(b) -> bool:
    if not isinstance(b, dict) or set(b) != BINDING_KEYS or b.get("v") != 1 or b.get("schema") != BINDING_SCHEMA:
        return False
    strings = ("binding_id", "kind", "request_id", "action_type", "params_sha256", "grant_id", "offer_digest",
               "evidence_digest", "profile", "environment", "lane", "occurrence", "issued_at", "expires_at",
               "binding_sha256")
    if not all(isinstance(b.get(k), str) for k in strings):
        return False
    delivery = b.get("delivery")
    return (BINDING_ID_RE.fullmatch(b["binding_id"]) is not None and b["kind"] in KINDS and
            protocol.MISSION_REQUEST_ID_RE.fullmatch(b["request_id"]) is not None and
            SHA_RE.fullmatch(b["params_sha256"]) is not None and SHA_RE.fullmatch(b["offer_digest"]) is not None and
            SHA_RE.fullmatch(b["evidence_digest"]) is not None and SHA_RE.fullmatch(b["binding_sha256"]) is not None and
            authority.GRANT_ID_RE.fullmatch(b["grant_id"]) is not None and
            PROFILE_RE.fullmatch(b["profile"]) is not None and OCCURRENCE_RE.fullmatch(b["occurrence"]) is not None and
            _positive_int(b.get("generation")) and _positive_int(b.get("policy_revision")) and
            authority.check_source(b.get("reply")) and
            isinstance(delivery, dict) and set(delivery) == DELIVERY_KEYS and
            all(authority.id_ok(delivery[k]) for k in DELIVERY_KEYS) and
            delivery["chat_id"] == b["reply"]["chat_id"] and delivery["message_id"] != b["reply"]["message_id"] and
            authority.clean_sources(b.get("evidence_sources")) == b.get("evidence_sources") and
            (b["undo_of"] is None if b["kind"] == "act" else
             isinstance(b["undo_of"], str) and protocol.MISSION_REQUEST_ID_RE.fullmatch(b["undo_of"]) is not None) and
            binding_digest(b) == b["binding_sha256"])


def check_binding(binding, doc: dict, now: datetime, *, config: dict, stop) -> str | None:
    """The refusal code for ``binding`` against ``doc`` and Hands' local mission config, or ``None``."""
    if not _binding_shape_ok(binding):
        return "mission:binding_invalid"
    b = binding
    if b["reply"]["chat_id"].startswith("imsg:"):
        return "mission:channel"            # not a qualified approval channel; never downgraded or retried
    is_undo = doc.get("action_type") == protocol.UNDO
    params = doc.get("params") if isinstance(doc.get("params"), dict) else {}
    try:
        params_hash = authority.params_sha256(doc.get("params"))
    except (TypeError, ValueError):
        return "mission:binding_mismatch"
    if (doc.get("why_ref") != protocol.MISSION_WHY + b["binding_id"] or doc.get("request_id") != b["request_id"] or
            b["kind"] != ("undo" if is_undo else "act") or doc.get("action_type") != b["action_type"] or
            params_hash != b["params_sha256"] or doc.get("origin_lane") != b["lane"] or
            doc.get("evidence_sources") != b["evidence_sources"] or
            doc.get("level") != ("undo" if is_undo else "ask") or
            (is_undo and params.get("undo_of") != b["undo_of"])):
        return "mission:binding_mismatch"
    if (b["profile"] != config.get("profile") or b["environment"] != config.get("environment") or
            b["lane"] not in (config.get("lanes") or ())):
        return "mission:local_binding"
    issued, expires = authority.parse_ts(b["issued_at"]), authority.parse_ts(b["expires_at"])
    created, req_expires = authority.parse_ts(doc.get("created_at")), authority.parse_ts(doc.get("expires_at"))
    if (issued is None or expires is None or created is None or req_expires is None or
            not timedelta(0) < expires - issued <= authority.GRANT_TTL or issued > now + authority.CLOCK_SKEW or
            created < issued - authority.CLOCK_SKEW or req_expires > expires):
        return "mission:binding_invalid"
    if now >= expires:
        return "mission:expired"
    if stop is not None and issued <= stop["at"]:
        return "stopped"
    return None


# ---------- live revocation (deny-only, latched) ----------

def _ensure_tables(conn) -> None:
    conn.execute("CREATE TABLE IF NOT EXISTS mission_bindings (binding_id TEXT PRIMARY KEY, request_id TEXT NOT NULL "
                 "UNIQUE, kind TEXT NOT NULL, profile TEXT NOT NULL, environment TEXT NOT NULL, lane TEXT NOT NULL, "
                 "occurrence TEXT NOT NULL, generation INTEGER NOT NULL, policy_revision INTEGER NOT NULL, "
                 "undo_of TEXT, consumed_at TEXT NOT NULL)")
    conn.execute("CREATE TABLE IF NOT EXISTS mission_revocations (name TEXT PRIMARY KEY, doc TEXT NOT NULL, "
                 "seen_at TEXT NOT NULL)")


def revocation_name(doc: dict) -> str:
    return "r" + hashlib.sha256(authority.canonical_json(doc)).hexdigest()[:32] + ".json"


def valid_revocation(doc) -> bool:
    """``ruby-mission-revocation/v1``: ``{v, schema, kind, profile, at}`` plus exactly the kind's fields."""
    if not isinstance(doc, dict) or doc.get("v") != 1 or doc.get("schema") != REVOCATION_SCHEMA:
        return False
    extra = REVOCATION_KINDS.get(doc.get("kind"))
    if extra is None or set(doc) != _REVOCATION_BASE | extra:
        return False
    if not isinstance(doc.get("profile"), str) or PROFILE_RE.fullmatch(doc["profile"]) is None:
        return False
    if authority.parse_ts(doc.get("at")) is None:
        return False
    kind = doc["kind"]
    if kind == "binding":
        return isinstance(doc["binding_id"], str) and BINDING_ID_RE.fullmatch(doc["binding_id"]) is not None
    if kind in ("occurrence", "cancel"):
        if doc["lane"] not in protocol.ORIGIN_LANES or not isinstance(doc["occurrence"], str) or \
                OCCURRENCE_RE.fullmatch(doc["occurrence"]) is None:
            return False
        return kind == "cancel" or _positive_int(doc["min_generation"])
    if kind == "policy":
        return _positive_int(doc["min_revision"])
    return True


def read_revocations(conn, root, now: datetime) -> tuple[list | None, str | None]:
    """Every revocation in force: the live files (fresh read) plus every one latched earlier. ``(None, code)`` when
    the area is missing or holds anything unreadable / malformed / over the cap (deny every mission request)."""
    directory = area(root) / REVOCATIONS
    if not authority._real_dir(directory):
        return None, "mission:revocations_unavailable"
    try:
        names = sorted(n for n in os.listdir(directory) if not n.startswith("."))
    except OSError:
        return None, "mission:revocations_unavailable"
    if len(names) > MAX_REVOCATIONS:
        return None, "mission:revocations_unreadable"
    _ensure_tables(conn)
    fresh = []
    for name in names:
        path = directory / name
        doc = authority.read_json(path) if name.endswith(".json") and not path.is_symlink() else None
        if not valid_revocation(doc) or revocation_name(doc) != name:
            return None, "mission:revocations_unreadable"
        fresh.append((name, doc))
    for name, doc in fresh:
        conn.execute("INSERT OR IGNORE INTO mission_revocations(name, doc, seen_at) VALUES (?,?,?)",
                     (name, authority.canonical_json(doc).decode("utf-8"), _iso(now)))
    conn.commit()
    latched = []
    for (text,) in conn.execute("SELECT doc FROM mission_revocations ORDER BY name"):
        try:
            doc = json.loads(text)
        except (TypeError, json.JSONDecodeError):
            return None, "mission:revocations_unreadable"
        if not valid_revocation(doc):
            return None, "mission:revocations_unreadable"
        latched.append(doc)
    return latched, None


def denied_by(revocations: list, b: dict) -> str | None:
    for r in revocations:
        kind = r["kind"]
        if kind == "binding":
            if r["binding_id"] == b["binding_id"]:
                return "mission:revoked"
            continue
        if r["profile"] != b["profile"]:
            continue
        if kind == "all" and authority.parse_ts(b["issued_at"]) <= authority.parse_ts(r["at"]):
            return "mission:revoked"
        if kind == "policy" and b["policy_revision"] < r["min_revision"]:
            return "mission:stale_policy"
        if kind in ("occurrence", "cancel") and r["lane"] == b["lane"] and r["occurrence"] == b["occurrence"]:
            if kind == "cancel":
                return "mission:cancelled"
            if b["generation"] < r["min_generation"]:
                return "mission:stale_generation"
    return None


def guard(conn, root, binding: dict, now: datetime, *, config: dict) -> str | None:
    """The fresh deny-only re-check run before provider access and before every provider write (undo included)."""
    if not config.get("enabled"):
        return "mission:disabled"
    expires = authority.parse_ts(binding.get("expires_at"))
    if expires is None or now >= expires:
        return "mission:expired"
    code = storage_refusal(root)
    if code:
        return code
    revocations, code = read_revocations(conn, root, now)
    if code:
        return code
    return denied_by(revocations, binding)


# ---------- admission and single use ----------

def admit(conn, root, doc: dict, now: datetime, *, config: dict, stop) -> tuple[dict | None, str | None]:
    """Admission for one validated mission request -> ``(binding, None)`` or ``(None, refusal code)``. A request
    that only partly claims the namespace, or has no binding, is refused: it never downgrades to the legacy path."""
    rid, why = doc.get("request_id"), doc.get("why_ref")
    if (not isinstance(rid, str) or protocol.MISSION_REQUEST_ID_RE.fullmatch(rid) is None or
            not isinstance(why, str) or not why.startswith(protocol.MISSION_WHY) or
            BINDING_ID_RE.fullmatch(why[len(protocol.MISSION_WHY):]) is None):
        return None, "mission:downgrade"
    code = storage_refusal(root, request_id=rid)
    if code:
        return None, code
    binding = load_binding(root, rid)
    if binding is None:
        return None, "mission:unbound"
    code = check_binding(binding, doc, now, config=config, stop=stop)
    if code:
        return None, code
    code = storage_refusal(root, binding, request_id=rid)
    if code:
        return None, code
    _ensure_tables(conn)
    used = conn.execute("SELECT 1 FROM mission_bindings WHERE binding_id = ? OR request_id = ?",
                        (binding["binding_id"], rid)).fetchone()
    if used is not None:
        return None, "mission:binding_used"
    code = guard(conn, root, binding, now, config=config)
    return (None, code) if code else (binding, None)


def known_profiles(conn, root, config: dict | None = None) -> list:
    """Every mission profile Hands could still see a binding for: the local config's, every consumed binding's and
    every published (unconsumed) binding file's. Malformed binding files are skipped (they can never run)."""
    found = set()
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='mission_bindings'").fetchone():
        found = {r[0] for r in conn.execute("SELECT DISTINCT profile FROM mission_bindings")}
    if config and config.get("enabled") and config.get("profile"):
        found.add(config["profile"])
    directory = area(root) / BINDINGS
    if authority._real_dir(directory):
        for name in sorted(os.listdir(directory))[:MAX_REVOCATIONS]:
            if not name.endswith(".json") or name.startswith("."):
                continue
            doc = load_binding(root, name[:-5])
            if isinstance(doc, dict) and isinstance(doc.get("profile"), str) and PROFILE_RE.fullmatch(doc["profile"]):
                found.add(doc["profile"])
    return sorted(found)


def latch_off(conn, root, now: datetime, *, config: dict | None = None) -> int:
    """Hands-local, deny-only switch-off (``handsctl missions disable`` / ``uninstall``): latch a ``kind: all``
    revocation for every known profile in ``hands.db``, so no binding issued at or before ``now`` can ever run here
    again — after a re-enable, or when the Ruby side can no longer revoke (rolled back, uninstalled). Ruby's issuer is
    not needed and nothing is written to the queue. -> number of profiles latched."""
    profiles = known_profiles(conn, root, config)
    if not profiles:
        return 0                                        # nothing was ever bound here: hands.db is left as it was
    _ensure_tables(conn)
    n = 0
    for profile in profiles:
        doc = {"v": 1, "schema": REVOCATION_SCHEMA, "kind": "all", "profile": profile, "at": _iso(now)}
        if not valid_revocation(doc):
            continue
        conn.execute("INSERT OR IGNORE INTO mission_revocations(name, doc, seen_at) VALUES (?,?,?)",
                     (revocation_name(doc), authority.canonical_json(doc).decode("utf-8"), _iso(now)))
        n += 1
    conn.commit()
    return n


def record_consumed(conn, binding: dict, now: datetime) -> bool:
    """Journal the binding's single use (committed before any provider access). False = already used."""
    import sqlite3
    _ensure_tables(conn)
    b = binding
    try:
        conn.execute("INSERT INTO mission_bindings(binding_id, request_id, kind, profile, environment, lane, occurrence, "
                     "generation, policy_revision, undo_of, consumed_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                     (b["binding_id"], b["request_id"], b["kind"], b["profile"], b["environment"], b["lane"],
                      b["occurrence"], b["generation"], b["policy_revision"], b["undo_of"], _iso(now)))
        conn.commit()
    except sqlite3.IntegrityError:
        conn.rollback()
        return False
    return True


def undo_target(conn, binding: dict, original) -> str | None:
    """A mission undo may only reverse a mission act consumed under the same profile, environment, lane and
    occurrence. ``None`` when it may proceed to the usual executed / window / drift checks."""
    if original is None:
        return "undo_unknown"
    _ensure_tables(conn)
    row = conn.execute("SELECT kind, profile, environment, lane, occurrence FROM mission_bindings WHERE request_id = ?",
                       (original["request_id"],)).fetchone()
    if row is None or row[0] != "act" or tuple(row[1:]) != (binding["profile"], binding["environment"],
                                                           binding["lane"], binding["occurrence"]):
        return "mission:undo_target"
    return None


# ---------- sanitized receipts ----------

_UNSURE = ("unverified", "partial_restored")


def receipt_of(conn, request_id: str) -> dict | None:
    """The sanitized receipt for one journaled mission request (fixed codes, counts, verdict counts only)."""
    row = conn.execute("SELECT request_id, action_type, status, code, response, undo_expires_at FROM actions "
                       "WHERE request_id = ?", (request_id,)).fetchone()
    if row is None:
        return None
    _ensure_tables(conn)
    bound = conn.execute("SELECT binding_id, kind FROM mission_bindings WHERE request_id = ?", (request_id,)).fetchone()
    try:
        response = json.loads(row["response"]) if row["response"] else {}
    except (TypeError, json.JSONDecodeError):
        response = {}
    counts = response.get("counts") if isinstance(response, dict) and isinstance(response.get("counts"), dict) else {}
    counts = {k: v for k, v in counts.items() if isinstance(k, str) and isinstance(v, int)}
    verdicts = None
    has_checks = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='planning_verify_checks'"
                              ).fetchone()
    if has_checks:
        last = conn.execute("SELECT MAX(at) FROM planning_verify_checks WHERE request_id = ? AND phase = 'reconcile'",
                            (request_id,)).fetchone()[0]
        if last is not None:
            verdicts = {"prior": 0, "applied": 0, "changed": 0, "unknown": 0}
            for (verdict,) in conn.execute("SELECT verdict FROM planning_verify_checks WHERE request_id = ? AND "
                                           "phase = 'reconcile' AND at = ?", (request_id, last)):
                if verdict in verdicts:
                    verdicts[verdict] += 1
    status, code = row["status"], row["code"]
    if status == "started":
        resolution = "in_flight"
    elif status == "undone":
        resolution = "reversed"
    elif status == "executed":
        resolution = "complete"
    elif status in ("refused", "rejected") or (status == "failed" and code not in _UNSURE):
        resolution = "no_effect"
    elif verdicts is not None and sum(verdicts.values()) and verdicts["prior"] == sum(verdicts.values()):
        resolution = "no_effect"       # interrupted / unsure, and an independent read-back shows every task prior
    else:
        resolution = "unresolved"      # interrupted / unsure: never inferred complete; Hands keeps reconciling
    return {"v": 1, "schema": RECEIPT_SCHEMA, "request_id": row["request_id"],
            "kind": bound["kind"] if bound else ("undo" if row["action_type"] == protocol.UNDO else "act"),
            "binding_id": bound["binding_id"] if bound else None, "status": status, "code": code,
            "resolution": resolution, "counts": counts, "reconcile": verdicts,
            "undo_expires_at": row["undo_expires_at"] if status == "executed" and bound and bound["kind"] == "act"
            else None}


def write_receipt(root, receipt: dict) -> bool:
    """Atomically replace one receipt (Hands-owned status). Unchanged content is not rewritten."""
    directory = area(root) / RECEIPTS
    if not authority._real_dir(directory):
        return False
    path = directory / f"{receipt['request_id']}.json"
    payload = authority.canonical_json(receipt)
    if os.path.isfile(path) and not path.is_symlink():
        try:
            if path.read_bytes() == payload:
                return False
        except OSError:
            pass
    temp = directory / f".{receipt['request_id']}.{secrets.token_hex(6)}.tmp"
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        authority.replace(temp, path)
    finally:
        try:
            temp.unlink()
        except FileNotFoundError:
            pass
    return True


def refresh_receipts(conn, root, now: datetime) -> int:
    """Rewrite the receipt of every mission request journaled in the last 30 days, and every unresolved one of any
    age, whatever the ``missions`` setting (an unresolved effect stays visible after mission dispatch is turned off)."""
    if not available(root):
        return 0
    rows = conn.execute("SELECT request_id FROM actions WHERE request_id LIKE 'msn\\_%' ESCAPE '\\' AND "
                        "(created_at >= ? OR status IN ('started', 'interrupted', 'failed')) ORDER BY id",
                        (_iso(now - RECEIPT_WINDOW),)).fetchall()
    n = 0
    for (rid,) in rows:
        receipt = receipt_of(conn, rid)
        if receipt is not None and write_receipt(root, receipt):
            n += 1
    return n

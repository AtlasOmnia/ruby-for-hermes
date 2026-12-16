"""Strict local file-drop intake for configured external sidecar sources."""
from __future__ import annotations

import errno
import hashlib
import json
import os
import re
import stat
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path

from . import schedule, store, win_io

SCHEMA = "ruby-intake/v1"
ITEM_SCHEMA = "ruby-intake-item/v1"
SOURCE_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
LIVE_MODES = ("deadline_only", "any", "never")
SOURCE_FIELDS = {"max_per_day", "live", "counts_toward_precision", "mute_namespace"}


class ConfigError(ValueError):
    """Invalid intake configuration; no source is ingested when this is raised."""


def parse_config(doc: object) -> dict:
    """Validate ``intake.json`` and return its normalized source map."""
    if not isinstance(doc, dict) or set(doc) != {"schema", "sources"}:
        raise ConfigError("intake.json must contain exactly schema and sources")
    if doc.get("schema") != SCHEMA:
        raise ConfigError(f"intake.json schema must be {SCHEMA}")
    sources = doc.get("sources")
    if not isinstance(sources, dict):
        raise ConfigError("intake.json sources must be an object")
    parsed = {}
    for name, config in sources.items():
        if not isinstance(name, str) or not SOURCE_NAME.fullmatch(name):
            raise ConfigError("intake source name must be a safe path component")
        if not isinstance(config, dict) or set(config) != SOURCE_FIELDS:
            raise ConfigError(f"intake source {name!r} must contain exactly {sorted(SOURCE_FIELDS)}")
        maximum = config["max_per_day"]
        if isinstance(maximum, bool) or not isinstance(maximum, int) or maximum < 0:
            raise ConfigError(f"intake source {name!r} max_per_day must be a non-negative integer")
        if config["live"] not in LIVE_MODES:
            raise ConfigError(f"intake source {name!r} live must be one of {LIVE_MODES}")
        if not isinstance(config["counts_toward_precision"], bool):
            raise ConfigError(f"intake source {name!r} counts_toward_precision must be a boolean")
        namespace = config["mute_namespace"]
        if (not isinstance(namespace, str) or not namespace.strip() or len(namespace) > 128
                or any(ord(ch) < 32 or ord(ch) == 127 for ch in namespace)):
            raise ConfigError(f"intake source {name!r} mute_namespace must be a non-empty plain string of at most 128 chars")
        parsed[name] = {
            "max_per_day": maximum,
            "live": config["live"],
            "counts_toward_precision": config["counts_toward_precision"],
            "mute_namespace": namespace,
        }
    return {"schema": SCHEMA, "sources": parsed}


def load_config(data_dir: Path) -> dict | None:
    """Load the optional config without following symlinks (Windows: any reparse point) or creating directories."""
    path = Path(data_dir) / "intake.json"
    try:
        fd = win_io.open_file(path, os.O_RDONLY)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise ConfigError(f"intake.json unreadable: {type(exc).__name__}") from exc
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise ConfigError("intake.json must be a regular file")
        if info.st_size > 1_048_576:
            raise ConfigError("intake.json exceeds 1 MiB")
        with os.fdopen(fd, "r", encoding="utf-8") as fh:
            fd = -1
            try:
                raw = fh.read(1_048_577)
            except UnicodeDecodeError as exc:
                raise ConfigError("intake.json unreadable: UnicodeDecodeError") from exc
        if len(raw) > 1_048_576:
            raise ConfigError("intake.json exceeds 1 MiB")
        try:
            doc = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ConfigError(f"intake.json unreadable: {type(exc).__name__}") from exc
        return parse_config(doc)
    finally:
        if fd >= 0:
            os.close(fd)


class ItemError(ValueError):
    """A content-free item rejection code safe to write beside the rejected file."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class UnsafePath(ValueError):
    """A configured intake path is not a real directory."""


def _ensure_directory(path: Path) -> Path:
    try:
        path.lstat()
    except FileNotFoundError:
        try:
            path.mkdir(mode=0o700)
        except FileExistsError:
            pass
    try:
        mode = path.lstat().st_mode
    except OSError as exc:
        raise UnsafePath(type(exc).__name__) from exc
    if stat.S_ISLNK(mode) or not stat.S_ISDIR(mode):
        raise UnsafePath("not_directory")
    return path


def _filename_key(name: str) -> str:
    if name.endswith(".json"):
        stem = name[:-5]
        try:
            if str(uuid.UUID(stem)) == stem:
                return stem
        except (ValueError, AttributeError):
            pass
    return "invalid-" + hashlib.sha256(name.encode("utf-8", errors="replace")).hexdigest()


def _json_pairs(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise ValueError("duplicate_key")
        out[key] = value
    return out


def _read_pending(path: Path) -> tuple[dict, str]:
    try:
        fd = win_io.open_file(path, os.O_RDONLY)
    except OSError as exc:
        if getattr(exc, "errno", None) == errno.ELOOP:
            # POSIX: only a symlink. Windows also refuses a directory this way: keep its POSIX code.
            raise ItemError("symlink" if win_io.is_link(path) else "not_regular") from exc
        raise ItemError("unreadable") from exc
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise ItemError("not_regular")
        if info.st_size > 16_384:
            raise ItemError("file_oversize")
        with os.fdopen(fd, "rb") as fh:
            fd = -1
            raw = fh.read(16_385)
        if len(raw) > 16_384:
            raise ItemError("file_oversize")
        digest = hashlib.sha256(raw).hexdigest()
        try:
            text = raw.decode("utf-8")
            doc = json.loads(text, object_pairs_hook=_json_pairs)
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
            raise ItemError("invalid_json") from exc
        if not isinstance(doc, dict):
            raise ItemError("invalid_item")
        return doc, digest
    finally:
        if fd >= 0:
            os.close(fd)


def _due(value) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value:
        raise ItemError("invalid_due")
    try:
        if len(value) <= 10:
            return date.fromisoformat(value).isoformat()
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ItemError("invalid_due") from exc
    if dt.tzinfo is None or dt.utcoffset() is None:
        dt = dt.replace(tzinfo=schedule.current_zone())
    return store.iso(dt)


def _expiry(value, now: datetime) -> str:
    if not isinstance(value, str) or not value:
        raise ItemError("missing_or_invalid_expiry")
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ItemError("missing_or_invalid_expiry") from exc
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ItemError("expiry_requires_timezone")
    if schedule.to_utc(dt) <= schedule.to_utc(now):
        raise ItemError("expired")
    if schedule.to_utc(dt) > schedule.to_utc(now) + timedelta(days=14):
        raise ItemError("expiry_too_far")
    return store.iso(dt)


def _validate_item(doc: dict, source: str, filename: str, now: datetime) -> dict:
    required = {"schema", "id", "source", "item_ref", "lane", "kind", "text", "due", "expires_at", "deadline"}
    allowed = required | {"detail_ref"}
    if set(doc) - allowed or required - set(doc):
        raise ItemError("invalid_fields")
    if doc["schema"] != ITEM_SCHEMA:
        raise ItemError("invalid_schema")
    item_id = doc["id"]
    try:
        canonical_id = str(uuid.UUID(item_id)) if isinstance(item_id, str) else ""
    except ValueError:
        canonical_id = ""
    if not canonical_id or canonical_id != item_id:
        raise ItemError("invalid_id")
    if filename != f"{canonical_id}.json":
        raise ItemError("invalid_filename")
    if doc["source"] != source:
        raise ItemError("source_mismatch")
    item_ref = doc["item_ref"]
    if not isinstance(item_ref, str) or len(item_ref) > 64 or not re.fullmatch(r"[a-z0-9:_-]+", item_ref):
        raise ItemError("invalid_item_ref")
    if doc["lane"] not in ("personal", "business"):
        raise ItemError("invalid_lane")
    kind = doc["kind"]
    if not isinstance(kind, str) or not kind.strip() or len(kind) > 32:
        raise ItemError("invalid_kind")
    text = doc["text"]
    if not isinstance(text, str) or not text.strip() or len(text) > 320:
        raise ItemError("invalid_text")
    due = _due(doc["due"])
    expires_at = _expiry(doc["expires_at"], now)
    if not isinstance(doc["deadline"], bool):
        raise ItemError("invalid_deadline")
    detail_ref = doc.get("detail_ref")
    if detail_ref is not None and (not isinstance(detail_ref, str) or len(detail_ref) > 128):
        raise ItemError("invalid_detail_ref")
    return {"id": canonical_id, "item_ref": item_ref, "lane": doc["lane"], "kind": kind, "text": text,
            "due": due, "expires_at": expires_at, "deadline": doc["deadline"], "detail_ref": detail_ref}


def _unused_path(directory: Path, name: str) -> Path:
    path = directory / name
    try:
        path.lstat()
    except FileNotFoundError:
        return path
    stem, suffix = os.path.splitext(name)
    while True:
        candidate = directory / f"{stem}-{uuid.uuid4().hex}{suffix}"
        try:
            candidate.lstat()
        except FileNotFoundError:
            return candidate


def _write_reason(rejected_dir: Path, name: str, reason: str) -> None:
    target = rejected_dir / f"{name}.reason.txt"
    while True:
        try:
            fd = win_io.open_file(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            break
        except FileExistsError:
            target = rejected_dir / f"{name}.{uuid.uuid4().hex}.reason.txt"
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(reason + "\n")


def _finish_file(staged: Path, target_dir: Path, target_name: str, reason: str | None = None) -> None:
    target = _unused_path(target_dir, target_name)
    os.rename(staged, target)
    if reason is not None:
        _write_reason(target_dir, target.name, reason)


def _accept(conn, source: str, source_cfg: dict, item: dict, digest: str, now: datetime) -> str:
    lo, hi = schedule.local_day_bounds(now)
    source_key = f"ext:{source}"
    created = store.iso(now)
    payload = {
        "intake_sha256": digest,
        "deadline": item["deadline"],
        "detail_ref": item["detail_ref"],
        "live": source_cfg["live"],
        "counts_toward_precision": source_cfg["counts_toward_precision"],
        "mute_namespace": source_cfg["mute_namespace"],
    }
    conn.execute("BEGIN IMMEDIATE")
    try:
        prior = conn.execute("SELECT payload FROM candidates WHERE intake_source = ? AND intake_id = ?",
                             (source, item["id"])).fetchone()
        if prior is not None:
            old_payload = json.loads(prior["payload"] or "{}")
            conn.execute("ROLLBACK")
            if old_payload.get("intake_sha256") == digest:
                return "recovered"
            raise ItemError("duplicate_id")
        n = conn.execute("SELECT count(*) FROM candidates WHERE source = ? AND created_at >= ? AND created_at < ?",
                         (source_key, store.iso(lo), store.iso(hi))).fetchone()[0]
        if n >= source_cfg["max_per_day"]:
            conn.execute("ROLLBACK")
            raise ItemError("daily_limit")
        conn.execute(
            "INSERT INTO candidates(item_ref, lane, source, status, expires_at, payload, created_at, kind, text, due, "
            "local_only, intake_id, intake_source, intake_item_ref, intake_deadline, intake_live, "
            "counts_toward_precision, mute_namespace, detail_ref) "
            "VALUES (?,?,?,'open',?,?,?,?,?,?,0,?,?,?,?,?,?,?,?)",
            (item["item_ref"], item["lane"], source_key, item["expires_at"], json.dumps(payload, sort_keys=True), created,
             item["kind"], item["text"], item["due"], item["id"], source, item["item_ref"], int(item["deadline"]),
             source_cfg["live"], int(source_cfg["counts_toward_precision"]), source_cfg["mute_namespace"],
             item["detail_ref"]))
        conn.execute("COMMIT")
        return "accepted"
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def _stage_key(name: str) -> str:
    return _filename_key(name)


def _stage_incoming(source_dir: Path, processing_dir: Path) -> list[tuple[Path, str]]:
    staged = []
    for path in sorted(source_dir.iterdir(), key=lambda p: p.name):
        if not path.name.endswith(".json"):
            continue  # .json.tmp is deliberately not ready for pickup
        key = _stage_key(path.name)
        target = processing_dir / f"{key}--{uuid.uuid4().hex}.json"
        try:
            os.rename(path, target)  # same-filesystem rename is the atomic pickup
        except OSError:
            continue
        staged.append((target, f"{key}.json"))
    return staged


def _recover_processing(processing_dir: Path) -> list[tuple[Path, str]]:
    staged = []
    for path in sorted(processing_dir.iterdir(), key=lambda p: p.name):
        if "--" not in path.name or not path.name.endswith(".json"):
            continue
        key = path.name.split("--", 1)[0]
        if not (re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", key)
                or re.fullmatch(r"invalid-[0-9a-f]{64}", key)):
            continue
        staged.append((path, f"{key}.json"))
    return staged


def ingest(data_dir: Path, conn, now: datetime, config: dict | None = None) -> dict:
    """Atomically pick up ready files; return content-free accepted/rejected counts."""
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("intake requires an aware datetime")
    config = load_config(data_dir) if config is None else config
    stats = {"accepted": 0, "rejected": 0, "skipped_sources": 0}
    if config is None or not config["sources"]:
        return stats
    try:
        root = _ensure_directory(Path(data_dir) / "intake")
    except UnsafePath:
        stats["skipped_sources"] = len(config["sources"])
        return stats
    for source, source_cfg in config["sources"].items():
        try:
            source_dir = _ensure_directory(root / source)
            processing_dir = _ensure_directory(source_dir / "processing")
            done_dir = _ensure_directory(source_dir / "done")
            rejected_dir = _ensure_directory(source_dir / "rejected")
        except UnsafePath:
            stats["skipped_sources"] += 1
            continue
        pending = _recover_processing(processing_dir) + _stage_incoming(source_dir, processing_dir)
        for staged, filename in pending:
            key = _filename_key(filename)
            try:
                doc, digest = _read_pending(staged)
                item = _validate_item(doc, source, filename, now)
                outcome = _accept(conn, source, source_cfg, item, digest, now)
            except ItemError as exc:
                try:
                    _finish_file(staged, rejected_dir, f"{key}.json", exc.code)
                except OSError:
                    continue
                stats["rejected"] += 1
                continue
            except Exception:
                # A database failure is not reclassified as bad input; keep the atomic pickup for retry.
                continue
            if outcome in ("accepted", "recovered"):
                try:
                    _finish_file(staged, done_dir, f"{item['id']}.json")
                except OSError:
                    continue
                if outcome == "accepted":
                    stats["accepted"] += 1
            else:
                stats["rejected"] += 1
    return stats

"""No-agent Hands runner: validate, budget, drift-check, execute, journal, and answer."""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import secrets
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import authority, log, mission_guard, protocol, queue, reminders, todoist

DEFAULT_BUDGETS = protocol.DEFAULT_BUDGETS
_ENV_KEY = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class ConfigError(ValueError):
    """Hands configuration is malformed or contains unsupported keys."""


def _read_local_text(path, max_bytes=256 * 1024) -> str | None:
    """Read one bounded regular file without following a profile-path symlink (Windows: any reparse point)."""
    try:
        fd = authority.open_nofollow(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                return None
            chunks = []
            remaining = max_bytes + 1
            while remaining:
                block = os.read(fd, min(8192, remaining))
                if not block:
                    break
                chunks.append(block)
                remaining -= len(block)
            data = b"".join(chunks)
        finally:
            os.close(fd)
        if len(data) > max_bytes:
            return None
        return data.decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def data_dir() -> Path:
    """Resolve only the dedicated Hands data directory, never Ruby's workspace."""
    explicit = os.environ.get("HANDS_DATA")
    if explicit:
        return Path(explicit).expanduser()
    hermes_home = os.environ.get("HERMES_HOME")
    if hermes_home:
        return Path(hermes_home).expanduser() / "workspace"
    return Path.home() / ".hermes" / "profiles" / "ruby-hands" / "workspace"


def queue_root(data) -> Path:
    return Path(data) / "queue"


def _nonnegative_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def load_config(data) -> dict:
    """Read the small optional Hands config and reject every unknown setting."""
    path = Path(data) / "hands.json"
    try:
        path.lstat()
    except FileNotFoundError:
        raw = {}
    except OSError as exc:
        raise ConfigError("invalid Hands configuration") from exc
    else:
        text = _read_local_text(path)
        if text is None:
            raise ConfigError("invalid Hands configuration")
        try:
            raw = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ConfigError("invalid Hands configuration") from exc
    if not isinstance(raw, dict) or set(raw) - {"todoist_base_url", "budgets", "ruby_workspace", "grant_source",
                                                 "missions", "reminders"}:
        raise ConfigError("unknown Hands configuration key")
    if "reminders" in raw and type(raw["reminders"]) is not bool:   # #37: Apple Reminders day changes, off unless true
        raise ConfigError("reminders must be true or false")
    try:
        missions = mission_guard.parse_config(raw.get("missions"))   # Beta 5: absent = mission dispatch off
    except mission_guard.MissionConfigError as exc:
        raise ConfigError("invalid missions configuration") from exc
    control = raw.get("ruby_workspace")
    if control is not None and (not isinstance(control, str) or not os.path.isabs(control)):
        raise ConfigError("ruby_workspace must be an absolute path")
    source = raw.get("grant_source")
    if source is not None:
        items = source if isinstance(source, list) else [source]
        if not items or len(items) > authority.MAX_GRANT_SOURCES:
            raise ConfigError("grant_source must be {chat_id, user_ids} of Telegram ids")
        for item in items:
            users = item.get("user_ids") if isinstance(item, dict) else None
            if (not isinstance(item, dict) or set(item) != {"chat_id", "user_ids"} or
                    not authority.id_ok(item.get("chat_id")) or
                    not isinstance(users, list) or not users or len(users) > 8 or
                    not all(authority.id_ok(u) and u.startswith("imsg:") == item["chat_id"].startswith("imsg:")
                            for u in users)):
                raise ConfigError("grant_source must be {chat_id, user_ids} of Telegram ids or imsg pointers")
    base_url = raw.get("todoist_base_url", todoist.DEFAULT_BASE)
    try:
        base_url = todoist.check_base_url(base_url)
    except (TypeError, ValueError) as exc:
        raise ConfigError("invalid Todoist base URL") from exc
    supplied = raw.get("budgets", {})
    if not isinstance(supplied, dict) or set(supplied) - set(protocol.ALLOWLIST):
        raise ConfigError("unknown budget action type")
    budgets = {name: dict(values) for name, values in DEFAULT_BUDGETS.items()}
    for action_type, values in supplied.items():
        if not isinstance(values, dict) or set(values) - {"tasks_per_day", "requests_per_day"}:
            raise ConfigError("unknown budget key")
        merged = dict(budgets[action_type])
        for key, value in values.items():
            if not _nonnegative_int(value):
                raise ConfigError("budget values must be non-negative integers")
            merged[key] = value
        budgets[action_type] = merged
    # S17: Ruby's control dir (HOLD / STOP): explicit, else the sibling profile <root>/profiles/ruby/workspace
    control_dir = Path(control) if control else Path(data).expanduser().absolute().parent.parent / "ruby" / "workspace"
    return {"todoist_base_url": base_url, "budgets": budgets, "control_dir": control_dir,
            "queue_root": queue_root(data), "grant_source": source, "missions": missions,
            "reminders": raw.get("reminders") is True}


def _env_value(value: str) -> str:
    value = value.strip()
    if value.startswith(("'", '\"')):
        quote = value[0]
        end = value.find(quote, 1)
        if end >= 0:
            return value[1:end]
    return value.split("#", 1)[0].strip()


def read_token(data) -> str | None:
    """Read the token from the process environment or the profile-local .env file."""
    token = os.environ.get("TODOIST_API_TOKEN")
    if token:
        return token
    path = Path(data).parent / ".env"
    text = _read_local_text(path, max_bytes=1024 * 1024)
    if text is None:
        return None
    lines = text.splitlines()
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if _ENV_KEY.fullmatch(key) and key == "TODOIST_API_TOKEN":
            parsed = _env_value(value)
            return parsed or None
    return None


def _unsafe_data_dir(data: Path) -> bool:
    resolved = data.resolve()
    ruby_db = resolved / ("ruby" + ".db")
    return resolved.parent.name == "ruby" or ruby_db.exists() or ruby_db.is_symlink()


def _now_value(now=None) -> datetime:
    if now is None:
        override = os.environ.get("HANDS_NOW") or os.environ.get("RUBY_NOW")
        if override:
            try:
                now = datetime.fromisoformat(override[:-1] + "+00:00" if override.endswith("Z") else override)
            except ValueError as exc:
                raise ValueError("invalid Hands time override") from exc
        else:
            now = datetime.now(timezone.utc)
    if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("aware datetime required")
    return now


def _utc_iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="seconds")


def _created_at(doc, now) -> datetime:
    value = doc.get("created_at") if isinstance(doc, dict) else None
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00" if isinstance(value, str) and value.endswith("Z") else value)
        if parsed.tzinfo is not None and parsed.utcoffset() is not None:
            return parsed
    except (TypeError, ValueError):
        pass
    return now


def _safe_request_id(doc) -> str:
    value = doc.get("request_id") if isinstance(doc, dict) else None
    if isinstance(value, str) and protocol.REQUEST_ID_RE.fullmatch(value):
        return value
    try:
        encoded = json.dumps(doc, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)
    except (TypeError, ValueError):
        encoded = type(doc).__name__
    return "invalid_" + hashlib.sha256(encoded.encode("utf-8", "replace")).hexdigest()[:16]


def _safe_fields(doc):
    if not isinstance(doc, dict):
        return "unknown", None, None, None
    action = doc.get("action_type")
    if action in (*protocol.ALLOWLIST, *protocol.CHANGERS, protocol.UNDO):
        pass
    elif isinstance(action, str):
        reason = protocol.never_reason(action)
        action = f"never.{reason}" if reason else "unknown"
    else:
        action = "unknown"
    level = doc.get("level") if doc.get("level") in protocol.LEVELS else None
    lane = doc.get("origin_lane") if doc.get("origin_lane") in (*protocol.ORIGIN_LANES, "work") else None
    why_ref = doc.get("why_ref")
    if not isinstance(why_ref, str) or protocol.WHY_REF_RE.fullmatch(why_ref) is None:
        why_ref = None
    return action, level, lane, why_ref


def _task_count(doc) -> int:
    if not isinstance(doc, dict):
        return 0
    params = doc.get("params")
    tasks = params.get("tasks") if isinstance(params, dict) else None
    return len(tasks) if isinstance(tasks, list) else 0


def _response(rid, status, code, now, *, ok=False, result_ref=None, undo_token=None,
              undo_expires_at=None, counts=None):
    return protocol.response(rid, status=status, code=code, ok=ok, result_ref=result_ref,
                             undo_token=undo_token, undo_expires_at=undo_expires_at,
                             counts=counts, now=now)


def _record_terminal(conn, doc, rid, status, code, now, *, counts=None, response_doc=None):
    action, level, lane, why_ref = _safe_fields(doc)
    created = _created_at(doc, now)
    response_doc = response_doc or _response(rid, status, code, now, counts=counts)
    log.record_terminal(
        conn, request_id=rid, action_type=action, level=level, origin_lane=lane, why_ref=why_ref,
        status=status, code=code, task_count=_task_count(doc), created_at=created,
        finished_at=now, response=response_doc,
    )
    return response_doc


def _stored_response(row, rid, now):
    try:
        value = json.loads(row["response"]) if row["response"] else None
    except (TypeError, json.JSONDecodeError):
        value = None
    if isinstance(value, dict):
        return value
    return _response(rid, "failed", "interrupted", now)


def _error_code(exc) -> str:
    if isinstance(exc, todoist.AdapterError):
        return exc.code
    if isinstance(exc, (TimeoutError,)):
        return "timeout"
    return f"error:{type(exc).__name__}"


def _adapter(factory, config):
    return factory(config)


def _valid_task_count(doc) -> int:
    return _task_count(doc)


def _log_started(conn, doc, rid, inverse, now, undo_expires_at=None):
    action, level, lane, why_ref = _safe_fields(doc)
    log.insert_started(conn, request_id=rid, action_type=action, level=level, origin_lane=lane,
                       why_ref=why_ref, task_count=_task_count(doc),
                       created_at=_created_at(doc, now), inverse=inverse,
                       undo_expires_at=undo_expires_at)


def _finish(conn, rid, status, code, now, response_doc, *, inverse=None,
            undo_token=None, undo_expires_at=None):
    log.finish(conn, rid, status=status, code=code, finished_at=now,
               response=response_doc, inverse=inverse, undo_token=undo_token,
               undo_expires_at=undo_expires_at)


def _restore_matches(task, body) -> bool:
    if "priority" in body:
        return task.get("priority") == body["priority"]
    due = task.get("due")
    if body.get("due_string", "").lower() == "no date":
        return due is None
    if "due_datetime" in body:
        return isinstance(due, dict) and due.get("datetime") == body["due_datetime"]
    if "due_date" in body:
        return isinstance(due, dict) and str(due.get("date", ""))[:10] == body["due_date"]
    if "due_string" in body:
        return isinstance(due, dict) and due.get("is_recurring") is True and due.get("string") == body["due_string"]
    return False


# ---------- planning verify: independent postconditions ----------
# A write's own answer is never its postcondition: every write is judged by a separate read-back. An outcome that
# cannot be read back is ``unverified`` and that task is never written again (no retry, no unguarded rollback).
UNSURE_CODES = ("unverified", "partial_restored")


def _ensure_checks(conn) -> None:
    conn.execute("CREATE TABLE IF NOT EXISTS planning_verify_checks (id INTEGER PRIMARY KEY, request_id TEXT NOT NULL, "
                 "task_id TEXT NOT NULL, phase TEXT NOT NULL, verdict TEXT NOT NULL, at TEXT NOT NULL)")


def _check(conn, rid, task_id, phase, verdict, now) -> None:
    """Journal one per-task postcondition verdict (ids and fixed words only); committed with the action row."""
    _ensure_checks(conn)
    conn.execute("INSERT INTO planning_verify_checks(request_id, task_id, phase, verdict, at) VALUES (?,?,?,?,?)",
                 (rid, str(task_id), phase, verdict, _utc_iso(now)))


def _read(adapter, task_id):
    """One independent read of one task; ``None`` when it fails or names another task. Never retried."""
    try:
        task = adapter.get_task(task_id)
    except Exception:
        return None
    return task if isinstance(task, dict) and str(task.get("id")) == str(task_id) else None


def _restore(conn, rid, adapter, item, now) -> str:
    """Guarded compensation: write the inverse only over the exact state of this request's own read-back, then
    verify it with another read. A task changed since (or unreadable) is left alone. A task that already shows its
    prior state (a rejected write that never landed) gets no same-value write: ``unchanged``."""
    current = _read(adapter, item["id"])
    if current is None:
        verdict = "skipped_unreadable"
    elif ((item.get("seen") and protocol.fingerprint(current) == item["seen"]) or
          (isinstance(item.get("body"), dict) and _restore_matches(current, item["body"]))):
        verdict = "unchanged"
    elif not item.get("after_fp") or protocol.fingerprint(current) != item["after_fp"]:
        verdict = "skipped_drift"
    else:
        try:
            adapter.update_task(item["id"], item["body"])
        except Exception:      # the answer is not the postcondition: the read-back below decides; never re-sent
            pass
        restored = _read(adapter, item["id"])
        verdict = "restored" if restored is not None and _restore_matches(restored, item["body"]) else "restore_failed"
    _check(conn, rid, item["id"], "rollback", verdict, now)
    return verdict


def _unsure_used(conn, action_type, since) -> tuple[int, int]:
    """Failed requests whose writes may have landed still spend the rolling budget."""
    row = conn.execute(
        f"SELECT COUNT(*), COALESCE(SUM(task_count), 0) FROM actions WHERE action_type=? AND created_at>=? "
        f"AND status='failed' AND code IN ({','.join('?' * len(UNSURE_CODES))})",
        (action_type, _utc_iso(datetime.fromisoformat(since)), *UNSURE_CODES)).fetchone()
    return int(row[0]), int(row[1])


def reconcile_request(conn, request_id, *, now, adapter_factory, config) -> dict:
    """Read-only reconciliation of one journaled request for the parent (after ``unverified``, ``partial_restored``
    or ``interrupted``). One GET per task; no write, retry, grant, budget or queue change. Each task is ``prior``
    (unchanged since the fresh read, or its target shows the pre-action value), ``applied`` (its target shows the
    requested value, journaled as ``want``), ``changed`` (neither) or ``unknown`` (unreadable); the per-task verdict
    is journaled and ``counts`` keeps its shape (``changed`` = not prior, ``applied`` included). ``settled``: every
    task is where the row's status says it should be (``executed`` needs every requested value when journaled).
    A ``started`` row is in flight (or its process died and the row is not yet marked ``interrupted``) and is never
    read against. Check rows are left uncommitted."""
    now = _now_value(now)
    row = log.get_by_request(conn, request_id)
    if row is None:
        return {"request_id": request_id, "reconcile": "unknown_request"}
    if row["status"] == "started":
        return {"request_id": request_id, "reconcile": "in_flight"}
    if not config.get("token"):
        return {"request_id": request_id, "reconcile": "no_token"}
    try:
        inverse = json.loads(row["inverse"] or "[]")
    except (TypeError, json.JSONDecodeError):
        inverse = None
    if not isinstance(inverse, list) or not all(isinstance(i, dict) and "id" in i for i in inverse):
        return {"request_id": request_id, "reconcile": "no_inverse"}
    try:
        adapter = _adapter(adapter_factory, config)
    except Exception:
        adapter = None
    counts = {"tasks": len(inverse), "prior": 0, "changed": 0, "unknown": 0}
    applied = 0
    for item in inverse:
        task = _read(adapter, item["id"]) if adapter is not None else None
        if task is None:
            verdict = "unknown"
        elif item.get("seen") and protocol.fingerprint(task) == item["seen"]:
            verdict = "prior"
        elif isinstance(item.get("want"), dict) and _wanted(task, item["want"]):
            verdict = "applied"
        elif isinstance(item.get("body"), dict) and _restore_matches(task, item["body"]):
            verdict = "prior"
        else:
            verdict = "changed"
        applied += verdict == "applied"
        counts["changed" if verdict == "applied" else verdict] += 1     # the answer's counts shape is unchanged
        _check(conn, request_id, item["id"], "reconcile", verdict, now)  # the journal keeps applied vs changed
    if row["status"] != "executed":
        settled = counts["prior"] == len(inverse)
    elif all(isinstance(i.get("want"), dict) for i in inverse):
        settled = applied == len(inverse)
    else:                                   # rows journaled before ``want`` existed: only "not prior" is provable
        settled = counts["changed"] == len(inverse)
    return {"request_id": request_id, "status": row["status"], "code": row["code"], "counts": counts,
            "settled": settled}


def _wanted(task, want) -> bool:
    """The task's target field shows the requested value (``{"due_date": D}`` or ``{"priority": P}``)."""
    if "priority" in want:
        return task.get("priority") == want["priority"]
    due = task.get("due")
    return "due_date" in want and isinstance(due, dict) and str(due.get("date") or "")[:10] == want["due_date"]


RECONCILE_WINDOW = timedelta(hours=48)


def reconcile_unsure(conn, *, now, adapter_factory, config) -> int:
    """The hands tick's read-only pass over recent ``interrupted`` / unsure ``failed`` rows: each is reconciled once
    (again only while its latest pass had an unreadable task), journaled and committed. -> requests reconciled.
    The pass is discretionary outbound Todoist traffic, so it never runs while Ruby is held or stopped
    (``authority.hold_state``: HOLD, an unreadable STOP or no control dir; a phone / UI STOP always sets HOLD), and
    HOLD / STOP is re-checked before every request's reads. Skipped rows stay pending for the next unpaused tick."""
    now = _now_value(now)
    if not config.get("token"):
        return 0
    control = config.get("control_dir")
    if authority.hold_state(control, now)[0]:
        return 0
    _ensure_checks(conn)
    marks = ",".join("?" * len(UNSURE_CODES))
    rows = conn.execute(f"SELECT request_id FROM actions WHERE created_at >= ? AND (status = 'interrupted' OR "
                        f"(status = 'failed' AND code IN ({marks}))) ORDER BY id",
                        (_utc_iso(now - RECONCILE_WINDOW), *UNSURE_CODES)).fetchall()
    n = 0
    for (rid,) in rows:
        if authority.hold_state(control, now)[0]:     # HOLD / STOP written mid-pass: no further reads
            break
        last = [r[0] for r in conn.execute(
            "SELECT verdict FROM planning_verify_checks WHERE request_id = ? AND phase = 'reconcile' AND at = "
            "(SELECT MAX(at) FROM planning_verify_checks WHERE request_id = ? AND phase = 'reconcile')", (rid, rid))]
        if last and "unknown" not in last:
            continue
        if "counts" in reconcile_request(conn, rid, now=now, adapter_factory=adapter_factory, config=config):
            n += 1
    conn.commit()
    return n


def _terminal_existing(conn, rid, now):
    row = log.get_by_request(conn, rid)
    if row is None:
        return None
    if row["status"] == "started":
        response_doc = _response(rid, "failed", "interrupted", now)
        log.mark_interrupted(conn, rid, now, response_doc)
        return response_doc
    return _stored_response(row, rid, now)


def _do_undo(conn, doc, rid, now, factory, config, *, binding=None, guard=None, stop=None):
    """Undo one executed request. Legacy (``binding`` None): by undo token, allowed under HOLD as before, and never
    for a mission row. Mission: by ``undo_of`` with its own consumed binding; HOLD / STOP and the deny-only guard are
    re-checked before provider access and before every write."""
    if binding is None:
        original = log.get_by_token(conn, doc["params"]["undo_token"])
        if original is not None and protocol.is_mission_id(original["request_id"]):
            return _record_terminal(conn, doc, rid, "refused", "mission:undo_unbound", now)
    else:
        original = log.get_by_request(conn, doc["params"]["undo_of"])
        why = mission_guard.undo_target(conn, binding, original)
        if why:
            return _record_terminal(conn, doc, rid, "refused", why, now)
    if original is None:
        return _record_terminal(conn, doc, rid, "refused", "undo_unknown", now)
    if original["status"] == "undone":
        return _record_terminal(conn, doc, rid, "refused", "undo_done", now)
    if original["status"] != "executed" or not original["undo_expires_at"]:
        return _record_terminal(conn, doc, rid, "refused", "undo_unknown", now)
    expiry = datetime.fromisoformat(original["undo_expires_at"])
    requested = _created_at(doc, now)
    if requested > expiry or now > expiry + timedelta(hours=12):
        return _record_terminal(conn, doc, rid, "refused", "undo_expired", now)
    try:
        inverse = json.loads(original["inverse"] or "[]")
    except (TypeError, json.JSONDecodeError):
        inverse = []
    if not isinstance(inverse, list) or not inverse:
        return _record_terminal(conn, doc, rid, "refused", "undo_unknown", now)
    if guard is not None:
        why = guard()                                   # mission: deny-only re-check before provider access
        if why:
            return _record_terminal(conn, doc, rid, "refused", why, now, counts={"tasks": len(inverse)})
    try:
        adapter = _adapter(factory, config)
        fresh = [adapter.get_task(item["id"]) for item in inverse]
    except Exception as exc:
        code = _error_code(exc)
        return _record_terminal(conn, doc, rid, "failed", code, now,
                                counts={"tasks": len(inverse)})
    drifted = sum(
        1 for item, task in zip(inverse, fresh)
        if not item.get("after_fp") or protocol.fingerprint(task) != item["after_fp"]
    )
    if drifted:
        return _record_terminal(conn, doc, rid, "refused", "undo_drift", now,
                                counts={"tasks": len(inverse), "drifted": drifted})
    if binding is not None:
        halt = _mission_halt(config, doc, now, stop, guard)
        if halt:
            return _record_terminal(conn, doc, rid, "refused", halt, now, counts={"tasks": len(inverse)})
    live, why = authority.workspace_live(config.get("control_dir"))   # provisioning re-check before writing
    if not live:
        return _record_terminal(conn, doc, rid, "refused", why, now, counts={"tasks": len(inverse)})
    _log_started(conn, doc, rid, [], now)
    written = 0
    failure = None
    unknown = 0
    for item in reversed(inverse):
        body = item["body"]
        halt = _mission_halt(config, doc, now, stop, guard) if binding is not None else None
        if halt:                                        # mission: before every undo write
            failure = halt
            break
        try:
            adapter.update_task(item["id"], body)        # planning verify: the answer is not the postcondition
            error = None
        except Exception as exc:
            error = _error_code(exc)
        observed = _read(adapter, item["id"])
        if observed is not None and _restore_matches(observed, body):
            state = "verified"
        elif observed is None:
            state = "unknown"
        elif error is None:
            state = "mismatch"
        elif protocol.fingerprint(observed) == item["after_fp"]:
            state = "not_applied"
        else:
            state = "unknown"
        _check(conn, rid, item["id"], "undo", state, now)
        if state == "verified":
            written += 1
            continue
        unknown = int(state == "unknown")
        failure = error or ("unverified" if unknown else "write_mismatch")
        break
    if failure:
        code = "unverified" if unknown else "partial_restored" if written else failure
        response_doc = _response(rid, "failed", code, now,
                                 counts={"tasks": len(inverse), "written": written})
        _finish(conn, rid, "failed", code, now, response_doc)
        return response_doc
    response_doc = _response(rid, "undone", "undone", now, ok=True,
                              result_ref=f"todoist:{len(inverse)}",
                              counts={"tasks": len(inverse), "written": len(inverse)})
    _finish(conn, rid, "executed", "undone", now, response_doc)
    log.mark_undone(conn, original["request_id"], rid, now)
    return response_doc


def _write_halt(config, doc, now, stop) -> str | None:
    """``held`` / ``stopped`` when the next external write must not happen: HOLD (or an unreadable STOP), or a valid
    STOP that was not there at authorization (new ``stop_id``) or that covers this request (created at or before it).
    Checked before the first write and before every later write of a batch, not only at authorization."""
    control = config.get("control_dir")
    if authority.hold_state(control, now)[0]:
        return "held"
    current = authority.read_stop(control) if control is not None else None
    if current is not None and (stop is None or current["stop_id"] != stop["stop_id"] or
                                _created_at(doc, now) <= current["at"]):
        return "stopped"
    return None


# A reminder change is not started with less than this left before its approval ends: one change takes a few seconds.
WRITE_MARGIN = timedelta(seconds=5)


def _reminders_halt(config, doc, now, stop, *, started, until=()) -> str | None:
    """:func:`_write_halt`, then what else can change while a reminder is being read: Hands' own Apple Reminders
    permission read again from ``hands.json`` (``not_permitted``), Hermes' shared folders (``unsafe_folder``), and the
    clock (``expired``: ``now`` plus the time since ``started`` against the request's and the grant's ``until``)."""
    halt = _write_halt(config, doc, now, stop)
    if halt:
        return halt
    try:
        data = Path(config["queue_root"]).parent
        on = load_config(data)["reminders"]
    except (ConfigError, KeyError, TypeError, OSError):
        return "not_permitted"
    if on is not True:
        return "not_permitted"
    if authority.shared_folder_unsafe(data):
        return "unsafe_folder"
    at = now + timedelta(seconds=time.monotonic() - started)
    if any(at + WRITE_MARGIN >= datetime.fromisoformat(end) for end in until):
        return "expired"
    return None


def _mission_halt(config, doc, now, stop, guard) -> str | None:
    """Mission writes: HOLD / new STOP (as :func:`_write_halt`), then the fresh deny-only binding / revocation guard."""
    return _write_halt(config, doc, now, stop) or (guard() if guard is not None else None)


def _do_action(conn, doc, rid, now, factory, config, stop=None, *, guard=None):
    tasks = doc["params"]["tasks"]
    action_type = doc["action_type"]
    mission = guard is not None
    try:
        adapter = _adapter(factory, config)
        fresh = [adapter.get_task(item["id"]) for item in tasks]
    except Exception as exc:
        return _record_terminal(conn, doc, rid, "failed", _error_code(exc), now,
                                counts={"tasks": len(tasks)})
    drifted = sum(
        1 for item, current in zip(tasks, fresh)
        if current.get("id") != item["id"] or protocol.fingerprint(current) != item["seen"] or
        bool(current.get("checked")) or bool(current.get("is_completed"))
    )
    if drifted:
        return _record_terminal(conn, doc, rid, "refused", "drift", now,
                                counts={"tasks": len(tasks), "drifted": drifted})
    # S18 FR06 r1: never write a due date past the task's fresh deadline (the fingerprint above binds the deadline the
    # user saw; this also covers a request that was not built against one). Unknown stays the caller's refusal.
    if action_type == "todoist.reschedule" and any(
            protocol.deadline_of(current)[0] == "date" and item["due_date"] > protocol.deadline_of(current)[1]
            for item, current in zip(tasks, fresh)):
        return _record_terminal(conn, doc, rid, "refused", "past_deadline", now, counts={"tasks": len(tasks)})
    halt = (_mission_halt(config, doc, now, stop, guard) if mission    # mission: guard again after the fresh reads
            else _write_halt(config, doc, now, stop))      # HOLD / new STOP re-check right before the first write
    if halt:
        return _record_terminal(conn, doc, rid, "refused", halt, now, counts={"tasks": len(tasks)})
    live, why = authority.workspace_live(config.get("control_dir"))   # Action verification: provisioning re-check too
    if not live:
        return _record_terminal(conn, doc, rid, "refused", why, now, counts={"tasks": len(tasks)})

    inverse = []
    for item, current in zip(tasks, fresh):
        if action_type == "todoist.reschedule":
            body, want = todoist.restore_due_body(current), {"due_date": item["due_date"]}
        else:
            body, want = todoist.priority_body(current.get("priority")), {"priority": item["priority"]}
        # ``seen`` / ``want`` let a later read-only reconciliation prove "unchanged" / "requested value landed"
        inverse.append({"id": item["id"], "body": body, "after_fp": None, "seen": item["seen"], "want": want})
    created = _created_at(doc, now)
    undo_expires_at = created + timedelta(seconds=protocol.UNDO_WINDOW_S)
    _log_started(conn, doc, rid, inverse, now, undo_expires_at)

    written = 0
    attempted = []
    failure = None
    for index, (item, before) in enumerate(zip(tasks, fresh)):
        task_id = item["id"]
        if mission:
            halt = _mission_halt(config, doc, now, stop, guard)   # mission: before every write, the first included
        else:
            halt = _write_halt(config, doc, now, stop) if index else None   # HOLD / STOP mid-batch: stop, roll back
        if halt:
            failure = halt
            break
        attempted.append((index, "unknown"))
        if action_type == "todoist.reschedule":
            body, expected, kind = todoist.reschedule_body(before, item["due_date"]), item["due_date"], "reschedule"
        else:
            body, expected, kind = todoist.priority_body(item["priority"]), item["priority"], "set_priority"
        try:
            adapter.update_task(task_id, body)       # planning verify: the answer is never the postcondition
            error = None
        except Exception as exc:
            error = _error_code(exc)
        # one independent read-back decides. Todoist has no conditional update, so a deadline / other edit can land
        # between the fresh read and this write; ``postcondition`` reveals it and the target is put back.
        observed = _read(adapter, task_id)
        if observed is not None:
            inverse[index]["after_fp"] = protocol.fingerprint(observed)
            log.update_inverse(conn, rid, inverse)
        code = todoist.postcondition(before, observed, kind, expected)
        if error is None and code is None:
            state = "verified"
        elif observed is None:
            state = "unknown"
        elif error is None:
            state = "mismatch"          # accepted: what it shows came with our write
        elif todoist.unchanged(before, observed):
            state = "not_applied"
        elif code is None:
            state = "applied"           # landed although the answer was lost
        else:
            state = "unknown"           # changed, not to what we asked: not attributable, never touched
        _check(conn, rid, task_id, "write", state, now)
        attempted[-1] = (index, state)
        if state != "verified":
            failure = error or code
            break
        written += 1

    if failure:
        unknown = sum(1 for _, state in attempted if state == "unknown")
        rollback_failed = False
        for index, state in reversed(attempted):
            if state == "unknown":
                continue
            verdict = _restore(conn, rid, adapter, inverse[index], now)
            rollback_failed |= verdict == "restore_failed"
            unknown += verdict.startswith("skipped") and state != "not_applied"
        code = "unverified" if unknown else "partial_restored" if rollback_failed else failure
        counts = {"tasks": len(tasks), "written": written}
        if unknown:
            counts["unverified"] = unknown
        response_doc = _response(rid, "failed", code, now, counts=counts)
        _finish(conn, rid, "failed", code, now, response_doc, inverse=inverse)
        return response_doc

    undo_token = None if mission else secrets.token_urlsafe(24)   # mission: no token ever leaves (or exists for) it
    expiry_iso = _utc_iso(undo_expires_at)
    response_doc = _response(rid, "executed", "ok", now, ok=True,
                             result_ref=f"todoist:{len(tasks)}", undo_token=undo_token,
                             undo_expires_at=expiry_iso,
                             counts={"tasks": len(tasks), "written": len(tasks)})
    _finish(conn, rid, "executed", "ok", now, response_doc, inverse=inverse,
            undo_token=undo_token, undo_expires_at=undo_expires_at)
    return response_doc


# ---------- #37: Apple Reminders day changes (``reminders.reschedule``) ----------

def _undo_type(conn, doc) -> str | None:
    """The action type of the request a legacy undo token names (None when unknown)."""
    token = (doc.get("params") or {}).get("undo_token") if isinstance(doc, dict) else None
    row = log.get_by_token(conn, token) if isinstance(token, str) else None
    return row["action_type"] if row is not None else None


def _rem_read(adapter, task_id):
    try:
        return adapter.get(task_id)
    except Exception:  # noqa: BLE001 — unreadable is never "absent"
        return None


def _do_reminders(conn, doc, rid, now, adapter, config, stop=None, *, started, until):
    """Read again, refuse drift / done / repeating / undated / unsupported alarms, change only the day, read back.
    One write per reminder; a write that cannot be read back is ``unverified`` and never retried."""
    tasks = doc["params"]["tasks"]
    try:
        fresh = [adapter.get(item["id"]) for item in tasks]
    except reminders.AdapterError as exc:
        return _record_terminal(conn, doc, rid, "failed", exc.code, now, counts={"tasks": len(tasks)})
    except Exception as exc:  # noqa: BLE001
        return _record_terminal(conn, doc, rid, "failed", _error_code(exc), now, counts={"tasks": len(tasks)})
    if any(current is None for current in fresh):
        return _record_terminal(conn, doc, rid, "refused", "drift", now,
                                counts={"tasks": len(tasks), "drifted": sum(c is None for c in fresh)})
    drifted = sum(1 for item, current in zip(tasks, fresh)
                  if reminders.fingerprint(current.get("title"), current.get("due")) != item["seen"])
    if drifted:
        return _record_terminal(conn, doc, rid, "refused", "drift", now,
                                counts={"tasks": len(tasks), "drifted": drifted})
    writes = []
    for item, current in zip(tasks, fresh):
        try:
            writes.append(reminders.plan_change(current, item["due_date"]))
        except reminders.AdapterError as exc:
            return _record_terminal(conn, doc, rid, "refused", exc.code, now, counts={"tasks": len(tasks)})
    halt = _reminders_halt(config, doc, now, stop, started=started, until=until)
    if halt:
        return _record_terminal(conn, doc, rid, "refused", halt, now, counts={"tasks": len(tasks)})
    live, why = authority.workspace_live(config.get("control_dir"))
    if not live:
        return _record_terminal(conn, doc, rid, "refused", why, now, counts={"tasks": len(tasks)})
    inverse = [{"id": item["id"], "seen": item["seen"], "old_day": reminders.due_key(cur["due"])[:10],
                "want": {"due_date": item["due_date"]}, "after_fp": None,
                "earlier": {k: cur.get(k) for k in ("due", "start", "alarms")}}
               for item, cur in zip(tasks, fresh)]
    created = _created_at(doc, now)
    undo_expires_at = created + timedelta(seconds=protocol.UNDO_WINDOW_S)
    _log_started(conn, doc, rid, inverse, now, undo_expires_at)
    written, failure, halt = 0, None, None
    for index, (item, before, write) in enumerate(zip(tasks, fresh, writes)):
        halt = _reminders_halt(config, doc, now, stop, started=started, until=until)   # the first one too: the
        if halt:                                                                       # log entry may have waited
            failure = halt
            break
        try:
            adapter.set(item["id"], write)
        except Exception:  # noqa: BLE001 — the answer is not the postcondition: the read-back decides
            pass
        observed = _rem_read(adapter, item["id"])
        if observed is not None:
            inverse[index]["after_fp"] = reminders.state_fp(observed)
            log.update_inverse(conn, rid, inverse)
        # Exactly the planned write, or "could not confirm": a read-back that differs in any field (even one that
        # looks like nothing changed) is never reported done and never "not changed".
        state = "verified" if reminders.landed(before, observed, write) else "unknown"
        _check(conn, rid, item["id"], "write", state, now)
        if state != "verified":
            failure = "unverified"
            break
        written += 1
    if failure:
        status = "refused" if halt and not written else "failed"        # refused = nothing was changed
        response_doc = _response(rid, status, failure, now, counts={"tasks": len(tasks), "written": written})
        _finish(conn, rid, status, failure, now, response_doc, inverse=inverse)
        return response_doc
    undo_token = secrets.token_urlsafe(24)
    response_doc = _response(rid, "executed", "ok", now, ok=True, result_ref=f"reminders:{len(tasks)}",
                             undo_token=undo_token, undo_expires_at=_utc_iso(undo_expires_at),
                             counts={"tasks": len(tasks), "written": len(tasks)})
    _finish(conn, rid, "executed", "ok", now, response_doc, inverse=inverse, undo_token=undo_token,
            undo_expires_at=undo_expires_at)
    return response_doc


def _undo_reminders(conn, doc, rid, now, adapter, config):
    """Put the old day back within 24 hours, only over exactly our own read-back (else ``undo_drift``)."""
    original = log.get_by_token(conn, doc["params"]["undo_token"])
    if original is None or original["action_type"] not in protocol.CHANGERS:
        return _record_terminal(conn, doc, rid, "refused", "undo_unknown", now)
    if original["status"] == "undone":
        return _record_terminal(conn, doc, rid, "refused", "undo_done", now)
    if original["status"] != "executed" or not original["undo_expires_at"]:
        return _record_terminal(conn, doc, rid, "refused", "undo_unknown", now)
    expiry = datetime.fromisoformat(original["undo_expires_at"])
    if _created_at(doc, now) > expiry or now > expiry + timedelta(hours=12):
        return _record_terminal(conn, doc, rid, "refused", "undo_expired", now)
    try:
        inverse = json.loads(original["inverse"] or "[]")
    except (TypeError, json.JSONDecodeError):
        inverse = []
    if not isinstance(inverse, list) or not inverse:
        return _record_terminal(conn, doc, rid, "refused", "undo_unknown", now)
    fresh = [_rem_read(adapter, item["id"]) for item in inverse]
    if any(f is None for f in fresh):
        return _record_terminal(conn, doc, rid, "failed", "read_failed", now, counts={"tasks": len(inverse)})
    drifted = sum(1 for item, cur in zip(inverse, fresh)
                  if not item.get("after_fp") or not isinstance(item.get("earlier"), dict)
                  or reminders.state_fp(cur) != item["after_fp"])
    if drifted:
        return _record_terminal(conn, doc, rid, "refused", "undo_drift", now,
                                counts={"tasks": len(inverse), "drifted": drifted})
    try:
        writes = [reminders.inverse_write(cur, item["earlier"]) for item, cur in zip(inverse, fresh)]
    except reminders.AdapterError:
        return _record_terminal(conn, doc, rid, "refused", "undo_drift", now, counts={"tasks": len(inverse)})
    live, why = authority.workspace_live(config.get("control_dir"))
    if not live:
        return _record_terminal(conn, doc, rid, "refused", why, now, counts={"tasks": len(inverse)})
    _log_started(conn, doc, rid, [], now)
    written, failure = 0, None
    for item, cur, write in zip(inverse, fresh, writes):
        try:
            adapter.set(item["id"], write)
        except Exception:  # noqa: BLE001 — the read-back decides
            pass
        observed = _rem_read(adapter, item["id"])
        state = "verified" if reminders.landed(cur, observed, write) else "unknown"
        _check(conn, rid, item["id"], "undo", state, now)
        if state != "verified":
            failure = "unverified"
            break
        written += 1
    if failure:
        response_doc = _response(rid, "failed", failure, now, counts={"tasks": len(inverse), "written": written})
        _finish(conn, rid, "failed", failure, now, response_doc)
        return response_doc
    response_doc = _response(rid, "undone", "undone", now, ok=True, result_ref=f"reminders:{len(inverse)}",
                             counts={"tasks": len(inverse), "written": len(inverse)})
    _finish(conn, rid, "executed", "undone", now, response_doc)
    log.mark_undone(conn, original["request_id"], rid, now)
    return response_doc


def _over_budget(conn, action_type, tasks_count, now, config) -> bool:
    since = _utc_iso(now - timedelta(hours=24))
    budgets = config["budgets"][action_type]
    used_requests, used_tasks = log.budget_used(conn, action_type, since)
    unsure_requests, unsure_tasks = _unsure_used(conn, action_type, since)
    used_requests, used_tasks = used_requests + unsure_requests, used_tasks + unsure_tasks
    return (used_requests + 1 > budgets["requests_per_day"] or
            used_tasks + tasks_count > budgets["tasks_per_day"])


def _process_mission(conn, doc, rid, now, factory, config) -> dict:
    """Beta 5 mission request: deny-only, never downgraded. Order: local mission switch, HOLD (undo included),
    production workspace, schema, binding admission (namespace, exact binding, local binding, expiry, single use,
    live revocation), STOP, budget, token, the exact bound grant (consumed), binding use journaled, guard again;
    then the guarded write path (the guard runs again before provider access and every write)."""
    control, root = config.get("control_dir"), config.get("queue_root")
    missions = config.get("missions") or {"enabled": False}
    counts0 = {"tasks": _task_count(doc)} if _task_count(doc) else {}
    if not missions.get("enabled"):
        return _record_terminal(conn, doc, rid, "refused", "mission:disabled", now, counts=counts0)
    if authority.hold_state(control, now)[0]:
        return _record_terminal(conn, doc, rid, "refused", "held", now, counts=counts0)
    live, why = authority.workspace_live(control)
    if not live:
        return _record_terminal(conn, doc, rid, "refused", why, now, counts=counts0)
    if why != "production":
        return _record_terminal(conn, doc, rid, "refused", "mission:environment", now, counts=counts0)
    valid, code = protocol.validate_request(doc, now)
    if not valid:
        return _record_terminal(conn, doc, rid, "rejected", code, now, counts=counts0)
    stop = authority.read_stop(control) if control is not None else None
    if stop is not None and _created_at(doc, now) <= stop["at"]:
        return _record_terminal(conn, doc, rid, "refused", "stopped", now, counts=counts0)
    binding, code = mission_guard.admit(conn, root, doc, now, config=missions, stop=stop)
    if code:
        return _record_terminal(conn, doc, rid, "refused", code, now, counts=counts0)
    is_undo = doc["action_type"] == protocol.UNDO
    if not is_undo and _over_budget(conn, doc["action_type"], _task_count(doc), now, config):
        return _record_terminal(conn, doc, rid, "rejected", "budget", now, counts=counts0)
    if not config.get("token"):
        return _record_terminal(conn, doc, rid, "failed", "no_token", now, counts=counts0)
    ok, gcode = authority.authorize_bound(root, doc, now, source_cfg=config.get("grant_source"), stop=stop,
                                          grant_id=binding["grant_id"], source=binding["reply"])
    if not ok:
        return _record_terminal(conn, doc, rid, "refused", gcode, now, counts=counts0)
    if not mission_guard.record_consumed(conn, binding, now):
        return _record_terminal(conn, doc, rid, "refused", "mission:binding_used", now, counts=counts0)

    def guard():
        return mission_guard.guard(conn, root, binding, now, config=missions)

    why = guard()                                   # revoked / moved after the grant was consumed: nothing runs
    if why:
        return _record_terminal(conn, doc, rid, "refused", why, now, counts=counts0)
    if is_undo:
        return _do_undo(conn, doc, rid, now, factory, config, binding=binding, guard=guard, stop=stop)
    return _do_action(conn, doc, rid, now, factory, config, stop, guard=guard)


def process(conn, doc, *, now, adapter_factory, config, reminders_adapter=None) -> dict:
    """Process one request exactly once; started rows are interrupted, never retried. #37: ``reminders.reschedule``
    (and its undo) runs on the Apple Reminders adapter, only with the Hands ``reminders`` permission; it needs no
    Todoist token. ``reminders_adapter``: injectable for tests (default: EventKit through osascript)."""
    now = _now_value(now)
    started = config.get("started") or time.monotonic()      # when ``now`` was read: the tick's, else this call's
    rid = _safe_request_id(doc)
    existing = _terminal_existing(conn, rid, now)
    if existing is not None:
        return existing
    if protocol.is_reserved(doc):          # Beta 5: the mission namespace never reaches the legacy path
        return _process_mission(conn, doc, rid, now, adapter_factory, config)
    control = config.get("control_dir")
    is_undo = isinstance(doc, dict) and doc.get("action_type") == protocol.UNDO
    counts0 = {"tasks": _task_count(doc)} if _task_count(doc) else {}
    if not is_undo:   # S17: per-item HOLD before validation; undo of executor-owned records is allowed under HOLD
        held, _why = authority.hold_state(control, now)
        if held:
            return _record_terminal(conn, doc, rid, "refused", "held", now, counts=counts0)
    # only a production (or unconfigured legacy) Ruby workspace drives live writes, undo
    # included (an undo is a Todoist write too); checked before any grant is consumed or any task is read.
    live, why = authority.workspace_live(control)
    if not live:
        return _record_terminal(conn, doc, rid, "refused", why, now, counts=counts0)
    valid, code = protocol.validate_request(doc, now)
    if not valid:
        return _record_terminal(conn, doc, rid, "rejected", code, now, counts=counts0)
    action_type = doc["action_type"]
    tasks_count = _task_count(doc)
    stop = authority.read_stop(control) if control is not None else None
    if not is_undo and stop is not None and _created_at(doc, now) <= stop["at"]:
        return _record_terminal(conn, doc, rid, "refused", "stopped", now, counts=counts0)
    if action_type != protocol.UNDO:
        if _over_budget(conn, action_type, tasks_count, now, config):
            return _record_terminal(conn, doc, rid, "rejected", "budget", now,
                                    counts={"tasks": tasks_count})
    on_reminders = action_type in protocol.CHANGERS or (
        action_type == protocol.UNDO and _undo_type(conn, doc) in protocol.CHANGERS)
    if action_type in protocol.CHANGERS and not config.get("reminders"):
        return _record_terminal(conn, doc, rid, "refused", "not_permitted", now, counts=counts0)
    if on_reminders:
        adapter = reminders_adapter if reminders_adapter is not None else reminders.Adapter()
        if action_type == protocol.UNDO:
            return _undo_reminders(conn, doc, rid, now, adapter, config)
        if authority.shared_folder_unsafe(Path(config["queue_root"]).parent):    # before the grant is used up
            return _record_terminal(conn, doc, rid, "refused", "unsafe_folder", now, counts=counts0)
        seen: dict = {}
        ok, gcode = authority.authorize(config.get("queue_root"), doc, now, source_cfg=config.get("grant_source"),
                                        stop=stop, seen=seen)
        if not ok:
            return _record_terminal(conn, doc, rid, "refused", gcode, now, counts=counts0)
        return _do_reminders(conn, doc, rid, now, adapter, config, stop, started=started,
                             until=(doc["expires_at"], seen["expires_at"]))
    if not config.get("token"):
        return _record_terminal(conn, doc, rid, "failed", "no_token", now,
                                counts={"tasks": tasks_count} if tasks_count else {})
    if action_type == protocol.UNDO:
        return _do_undo(conn, doc, rid, now, adapter_factory, config)
    # S17: the executor is the authority — never the request's ``level``. No standing policy exists for Todoist,
    # so every write needs the user's exact, unexpired, single-use grant (consumed atomically here).
    ok, gcode = authority.authorize(config.get("queue_root"), doc, now, source_cfg=config.get("grant_source"),
                                    stop=stop)
    if not ok:
        return _record_terminal(conn, doc, rid, "refused", gcode, now, counts=counts0)
    return _do_action(conn, doc, rid, now, adapter_factory, config, stop)


def _readable_rejection(conn, request_id, code, now):
    existing = _terminal_existing(conn, request_id, now)
    if existing is not None:
        return existing
    doc = {"request_id": request_id, "action_type": "unknown", "params": {}}
    return _record_terminal(conn, doc, request_id, "rejected", code, now)


def run_once(*, now=None, data=None, adapter_factory=None, transport=None) -> dict:
    """Claim, process, answer, and finish each pending request without printing."""
    now = _now_value(now)
    started = time.monotonic()
    directory = Path(data).expanduser() if data is not None else data_dir()
    if _unsafe_data_dir(directory):
        return {"tick": "refused", "reason": "not_hands_profile"}
    root = queue_root(directory)
    queue.ensure(root)
    conn = log.open_log(directory)
    try:
        try:
            config = load_config(directory)
        except ConfigError:
            return {"tick": "failed", "reason": "config"}
        config["token"] = read_token(directory)
        config["started"] = started
        factory = adapter_factory or (
            lambda cfg: todoist.Adapter(cfg["todoist_base_url"], cfg.get("token"), transport=transport)
        )
        counts: dict[str, int] = {}
        # One runner at a time: an overlapping tick must neither claim nor "recover" (interrupt) work a live runner
        # holds in processing/. A crashed runner's lock dies with it; its leftovers are recovered here, and process()
        # answers them from the journal (terminal = stored answer, started = interrupted) without replaying a write.
        with queue.runner_lock(root) as owner:
            if not owner:
                return {"tick": "busy"}
            if config["missions"].get("enabled"):
                mission_guard.ensure(root)         # Hands-owned mission areas, only once missions are enabled
            _void_on_stop(conn, directory, root, config, now, counts)
            for path, request_id in queue.claim(root):
                if protocol.REQUEST_ID_RE.fullmatch(request_id) is None:
                    queue.finish(root, path)
                    continue
                doc = queue.load(path)
                if doc is None:
                    response_doc = _readable_rejection(conn, request_id, "schema:unreadable", now)
                elif doc.get("request_id") != request_id:
                    response_doc = _readable_rejection(conn, request_id, "schema:request_id", now)
                else:
                    response_doc = process(conn, doc, now=now, adapter_factory=factory, config=config)
                queue.write_response(root, request_id, response_doc)
                code = response_doc.get("code")
                queue.finish(root, path, "held" if code == "held" else "voided" if code == "stopped" else "done")
                status = response_doc.get("status")
                if isinstance(status, str):
                    counts[status] = counts.get(status, 0) + 1
            if authority.workspace_live(config.get("control_dir"))[0]:
                reconciled = reconcile_unsure(conn, now=now, adapter_factory=factory, config=config)
                if reconciled:
                    counts["reconciled"] = reconciled
            # Beta 5: sanitized mission receipts, refreshed whatever the missions setting (unresolved stays visible)
            receipts = mission_guard.refresh_receipts(conn, root, now)
            if receipts:
                counts["receipts"] = receipts
            queue.prune(root, now)
        return counts
    finally:
        conn.close()


def _void_on_stop(conn, data: Path, root: Path, config: dict, now, counts: dict) -> None:
    """S17: a new STOP marker (by ``stop_id``) voids every pending non-undo request in ``incoming/`` (response
    ``refused: stopped``) and every pending grant, once. Later work is checked against the STOP time anyway."""
    control = config.get("control_dir")
    stop = authority.read_stop(control) if control is not None else None
    if stop is None:
        return
    seen_path = Path(data) / "stop.seen"
    if (_read_local_text(seen_path, 128) or "").strip() == stop["stop_id"]:
        return
    incoming = root / "incoming"
    for name in sorted(os.listdir(incoming)):
        if name.startswith(".") or not name.endswith(".json"):
            continue
        path = incoming / name
        doc = queue.load(path)
        if (isinstance(doc, dict) and doc.get("action_type") == protocol.UNDO and
                not protocol.is_reserved(doc)):
            continue                                   # a legacy undo is always allowed; a mission undo is not
        rid = path.stem
        if protocol.REQUEST_ID_RE.fullmatch(rid) is None:
            continue
        existing = _terminal_existing(conn, rid, now)
        response_doc = existing or _record_terminal(conn, doc if isinstance(doc, dict) else {"request_id": rid},
                                                    rid, "refused", "stopped", now)
        queue.write_response(root, rid, response_doc)
        queue.finish(root, path, "voided")
        counts["refused"] = counts.get("refused", 0) + 1
    authority.void_grants(root)
    temp = Path(data) / f".stop.seen.{secrets.token_hex(4)}"
    temp.write_text(stop["stop_id"] + "\n", encoding="utf-8")
    authority.replace(temp, seen_path)


def main() -> int:
    """Run one silent cron tick; failures return non-zero without exposing payloads."""
    try:
        result = run_once()
    except Exception:
        return 1
    # run_once reports tick-level problems as {"tick": "refused"/"failed"} return values and
    # never raises; a cron tick that could not run must exit non-zero or Hermes records
    # success and no failure notice can ever fire. {"tick": "busy"} is a normal overlap
    # (another runner holds the lock) and stays a clean exit. The "tick" key can never
    # collide with the counts dict, whose keys are per-request outcome statuses.
    return 0 if result.get("tick") in (None, "busy") else 1

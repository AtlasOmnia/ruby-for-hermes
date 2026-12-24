"""Optional Ruby calendar executor: apply. Adapted from the MIT calendar executor."""
from __future__ import annotations

import hashlib
import json
import secrets
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from . import authority as auth_mod
from . import journal, protocol, titles
from .google_adapter import RUBY_TAG, AdapterError, CalendarAdapter

DEFAULT_BUDGETS = {  # rolling 24 h, counted in blocks
    protocol.CREATE: 8,
    protocol.MOVE: 20,
    protocol.REMOVE: 8,
    protocol.MARK_DONE: 20,
}
EXECUTOR_TAG = "ruby_executor"


@dataclass
class Context:
    adapter: CalendarAdapter
    calendar_id: str
    resolver: titles.Resolver | None = None
    budgets: dict = field(default_factory=lambda: dict(DEFAULT_BUDGETS))
    authority: auth_mod.Authority | None = None  # None -> every write is refused (fail closed); undo still works


def event_id_for(block_id: str, salt: str) -> str:
    """Deterministic Google event id (base32hex alphabet: 0-9a-v) so a retried insert can never duplicate."""
    return "rb" + hashlib.sha256(f"{block_id}:{salt}".encode("ascii")).hexdigest()[:30]


def _response(rid, status, code, now, **kw):
    return protocol.response(rid, status=status, code=code, ok=kw.pop("ok", False), now=now, **kw)


def _safe_rid(doc) -> str:
    value = doc.get("request_id") if isinstance(doc, dict) else None
    if isinstance(value, str) and protocol.REQUEST_ID_RE.fullmatch(value):
        return value
    try:
        encoded = json.dumps(doc, sort_keys=True, ensure_ascii=True, default=str)
    except (TypeError, ValueError):
        encoded = type(doc).__name__
    return "invalid_" + hashlib.sha256(encoded.encode("ascii", "replace")).hexdigest()[:16]


def _safe_fields(doc):
    if not isinstance(doc, dict):
        return "unknown", None, None
    action = doc.get("action_type")
    if action not in (*protocol.ALLOWLIST, protocol.UNDO):
        reason = protocol.never_action(action) if isinstance(action, str) else None
        action = f"never.{reason}" if reason else "unknown"
    level = doc.get("level") if doc.get("level") in protocol.LEVELS else None
    lane = doc.get("origin_lane") if doc.get("origin_lane") in protocol.ORIGIN_LANES else None
    return action, level, lane


def _block_count(doc) -> int:
    params = doc.get("params") if isinstance(doc, dict) else None
    blocks = params.get("blocks") if isinstance(params, dict) else None
    return len(blocks) if isinstance(blocks, list) else 0


def _terminal(conn, doc, rid, status, code, now, counts=None, auth=None):
    action, level, lane = _safe_fields(doc)
    resp = _response(rid, status, code, now, counts=counts)
    journal.record_terminal(conn, request_id=rid, action_type=action, level=level, origin_lane=lane,
                            status=status, code=code, block_count=_block_count(doc), created_at=now,
                            finished_at=now, response=resp, auth=auth)
    return resp


def _error_code(exc) -> str:
    if isinstance(exc, AdapterError):
        return exc.code
    return f"error:{type(exc).__name__}"


def recover(conn, now) -> int:
    """Crash recovery (call under the run lock): every 'started' row becomes 'interrupted', never retried."""
    rows = journal.started_rows(conn)
    for row in rows:
        rid = row["request_id"]
        journal.mark_interrupted(conn, rid, now, _response(rid, "failed", "interrupted", now))
    return len(rows)


def _existing(conn, rid, now):
    row = journal.get_by_request(conn, rid)
    if row is None:
        return None
    if row["status"] == "started":
        resp = _response(rid, "failed", "interrupted", now)
        journal.mark_interrupted(conn, rid, now, resp)
        return resp
    try:
        stored = json.loads(row["response"]) if row["response"] else None
    except (TypeError, json.JSONDecodeError):
        stored = None
    return stored if isinstance(stored, dict) else _response(rid, "failed", "interrupted", now)


def live_never(event: dict, block_id: str, calendar_id: str) -> str | None:
    """Never-list on a live event: not Ruby's, other calendar, attendees/invites, recurrence."""
    private = ((event.get("extendedProperties") or {}).get("private") or {})
    if not isinstance(private, dict) or private.get(RUBY_TAG) != block_id:
        return "never:not_ruby_event"
    organizer = event.get("organizer")
    if isinstance(organizer, dict) and organizer.get("email") not in (None, calendar_id):
        return "never:other_calendar"
    if event.get("attendees") or event.get("conferenceData"):
        return "never:attendees"
    if event.get("recurrence") or event.get("recurringEventId"):
        return "never:recurrence"
    return None


def _event_start(event) -> datetime | None:
    start = event.get("start") or {}
    return protocol.parse_aware(start.get("dateTime")) if isinstance(start, dict) else None


def _time_only(value) -> dict:
    value = value if isinstance(value, dict) else {}
    return {key: value[key] for key in ("dateTime", "timeZone") if key in value}


def _create_body(event_id, block, title):
    return {
        "id": event_id,
        "summary": title,
        "start": {"dateTime": block["start"]},
        "end": {"dateTime": block["end"]},
        "extendedProperties": {"private": {RUBY_TAG: block["block_id"], EXECUTOR_TAG: "v1"}},
        "transparency": "opaque",
        "visibility": "private",
        "reminders": {"useDefault": False},
    }


def _reinsert_body(event_id, live, block_id):
    return {
        "id": event_id,
        "summary": live.get("summary") or "",
        "start": _time_only(live.get("start")),
        "end": _time_only(live.get("end")),
        "extendedProperties": {"private": {RUBY_TAG: block_id, EXECUTOR_TAG: "v1"}},
        "transparency": "opaque",
        "visibility": "private",
        "reminders": {"useDefault": False},
    }


def _verified(ctx, event_id, body=None):
    """A write response is not readback. Unknown results are terminal, never retried."""
    live = ctx.adapter.get(event_id)
    if body is None:
        if live is not None:
            raise AdapterError("readback_mismatch")
        return None
    def matches(actual, expected):
        if isinstance(expected, dict):
            return isinstance(actual, dict) and all(matches(actual.get(k), v) for k, v in expected.items())
        return actual == expected

    if live is None:
        raise AdapterError("readback_mismatch")
    for key, value in body.items():
        if key in ("start", "end"):
            expected_time = protocol.parse_aware(value.get("dateTime"))
            actual_time = protocol.parse_aware((live.get(key) or {}).get("dateTime"))
            if expected_time is None or actual_time != expected_time:
                raise AdapterError("readback_mismatch")
        elif not matches(live.get(key), value):
            raise AdapterError("readback_mismatch")
    return live


def _apply_inverse(conn, ctx, item, rid, now):
    op = item["op"]
    if op == "delete":
        ctx.adapter.delete(item["event_id"])
        _verified(ctx, item["event_id"])
        row = journal.get_block(conn, item["block_id"])
        if row is not None:
            journal.put_block(conn, block_id=item["block_id"], event_id=item["event_id"], lane=row["lane"],
                              etag=None, state="removed", created_request=row["created_request"], now=now)
    elif op == "patch":
        ctx.adapter.patch(item["event_id"], item["body"])
        after = _verified(ctx, item["event_id"], item["body"])
        row = journal.get_block(conn, item["block_id"])
        if row is not None:
            journal.put_block(conn, block_id=item["block_id"], event_id=item["event_id"], lane=row["lane"],
                              etag=after.get("etag"), state="active", created_request=row["created_request"],
                              now=now)
    elif op == "reinsert":
        ctx.adapter.insert(item["body"])
        after = _verified(ctx, item["body"]["id"], item["body"])
        row = journal.get_block(conn, item["block_id"])
        lane = row["lane"] if row is not None else item.get("lane", "personal")
        created = row["created_request"] if row is not None else rid
        journal.put_block(conn, block_id=item["block_id"], event_id=item["body"]["id"], lane=lane,
                          etag=after.get("etag"), state="active", created_request=created, now=now)
    else:  # pragma: no cover - inverse ops are produced only by this module
        raise AdapterError("inverse:unknown_op")


def _preflight(conn, ctx, doc, rid, now, mode="grant"):
    """Return (plan, None) or (None, (status, code, counts)). Reads only; writes nothing."""
    action = doc["action_type"]
    lane = doc["origin_lane"]
    blocks = doc["params"]["blocks"]
    plan = []
    drifted = 0
    for block in blocks:
        block_id = block["block_id"]
        row = journal.get_block(conn, block_id)
        if action == protocol.CREATE:
            if row is not None:
                return None, ("refused", "duplicate_block", None)
            title = titles.title_for(block, lane, ctx.resolver)
            if title is None:
                return None, ("failed", "title_unresolved", None)
            event_id = event_id_for(block_id, rid)
            plan.append({"block": block, "write": ("insert", _create_body(event_id, block, title)),
                         "inverse": {"op": "delete", "block_id": block_id, "event_id": event_id,
                                     "after_etag": None}})
            continue
        if row is None or row["state"] != "active":
            return None, ("refused", "unknown_block", None)
        if row["lane"] != lane:
            return None, ("refused", "lane_mismatch", None)
        try:
            live = ctx.adapter.get(row["event_id"])
        except Exception as exc:  # noqa: BLE001
            return None, ("failed", _error_code(exc), None)
        if live is None:
            return None, ("refused", "missing", None)
        never = live_never(live, block_id, ctx.calendar_id)
        if never:
            return None, ("refused", never, None)
        if mode == "policy" and not auth_mod.policy_live_ok(ctx.authority, live, now):
            return None, ("refused", "no_grant", None)
        if live.get("etag") != row["etag"]:
            drifted += 1
            continue
        event_id = row["event_id"]
        if action == protocol.MOVE:
            plan.append({"block": block,
                         "write": ("patch", event_id, {"start": {"dateTime": block["start"]},
                                                        "end": {"dateTime": block["end"]}}),
                         "inverse": {"op": "patch", "block_id": block_id, "event_id": event_id,
                                     "body": {"start": _time_only(live.get("start")),
                                              "end": _time_only(live.get("end"))},
                                     "after_etag": None}})
        elif action == protocol.MARK_DONE:
            summary = live.get("summary") or ""
            if summary.startswith(protocol.DONE_PREFIX):
                return None, ("refused", "already_done", None)
            plan.append({"block": block,
                         "write": ("patch", event_id, {"summary": protocol.DONE_PREFIX + summary}),
                         "inverse": {"op": "patch", "block_id": block_id, "event_id": event_id,
                                     "body": {"summary": summary}, "after_etag": None}})
        elif action == protocol.REMOVE:
            start = _event_start(live)
            if start is None or start <= now:
                return None, ("refused", "never:past_delete", None)
            new_id = event_id_for(block_id, rid + ":undo")
            plan.append({"block": block, "write": ("delete", event_id),
                         "inverse": {"op": "reinsert", "block_id": block_id, "lane": lane,
                                     "body": _reinsert_body(new_id, live, block_id), "after_etag": None}})
    if drifted:
        return None, ("refused", "drift", {"blocks": len(blocks), "drifted": drifted})
    return plan, None


def _origin_day(ctx, block) -> str | None:
    tz = ctx.authority.time_zone if ctx.authority is not None else None
    start = protocol.parse_rfc3339(block.get("start"))
    return auth_mod.local_day(start, tz) if tz is not None and start is not None else None


def _execute_write(conn, ctx, step, rid, lane, now):
    kind = step["write"][0]
    block_id = step["block"]["block_id"]
    if kind == "insert":
        body = step["write"][1]
        # Persist identity BEFORE a possibly successful insert whose readback can fail.
        journal.put_block(conn, block_id=block_id, event_id=body["id"], lane=lane, etag=None,
                          state="active", created_request=rid, now=now, origin_day=_origin_day(ctx, step["block"]))
        ctx.adapter.insert(body)
        after = _verified(ctx, body["id"], body)
        if ((after.get("extendedProperties") or {}).get("private") or {}).get(RUBY_TAG) != block_id:
            raise AdapterError("write_mismatch")
        journal.put_block(conn, block_id=block_id, event_id=body["id"], lane=lane, etag=after.get("etag"),
                          state="active", created_request=rid, now=now, origin_day=_origin_day(ctx, step["block"]))
        return after.get("etag")
    if kind == "patch":
        _, event_id, body = step["write"]
        ctx.adapter.patch(event_id, body)
        after = _verified(ctx, event_id, body)
        row = journal.get_block(conn, block_id)
        journal.put_block(conn, block_id=block_id, event_id=event_id, lane=row["lane"], etag=after.get("etag"),
                          state="active", created_request=row["created_request"], now=now)
        return after.get("etag")
    _, event_id = step["write"]
    ctx.adapter.delete(event_id)
    _verified(ctx, event_id)
    row = journal.get_block(conn, block_id)
    journal.put_block(conn, block_id=block_id, event_id=event_id, lane=row["lane"], etag=None, state="removed",
                      created_request=row["created_request"], now=now)
    return None


def _do_action(conn, ctx, doc, rid, now, *, mode, grant=None):
    action = doc["action_type"]
    lane = doc["origin_lane"]
    n = _block_count(doc)
    auth = ctx.authority
    plan, refusal = _preflight(conn, ctx, doc, rid, now, mode)
    if refusal:
        status, code, counts = refusal
        return _terminal(conn, doc, rid, status, code, now, counts=counts or {"blocks": n}, auth=mode)
    assert plan is not None
    why = auth.blocked(doc, now, grant)      # changed during the preflight reads: consent is not consumed
    if why:
        return _terminal(conn, doc, rid, "refused", why, now, counts={"blocks": n}, auth=mode)
    if mode == "grant":
        consumed = auth_mod.consume_grant(auth, conn, grant, now)
        if consumed != "ok":
            return _terminal(conn, doc, rid, "refused", consumed, now, counts={"blocks": n}, auth=mode)

    inverse = [step["inverse"] for step in plan]
    undo_token = secrets.token_urlsafe(24)
    undo_expires = now + timedelta(seconds=protocol.UNDO_WINDOW_S)
    # Undo log BEFORE the first external write.
    journal.insert_started(conn, request_id=rid, action_type=action, level=doc["level"], origin_lane=lane,
                           block_count=n, created_at=now, inverse=inverse, undo_token=undo_token,
                           undo_expires_at=undo_expires, auth=mode)
    written = []
    failure = None
    held = None
    for index, step in enumerate(plan):
        held = auth.blocked(doc, now, grant)     # immediate pre-call re-check, before every external write
        if held:
            break
        try:
            inverse[index]["after_etag"] = _execute_write(conn, ctx, step, rid, lane, now)
            written.append(index)
            journal.update_inverse(conn, rid, inverse)
        except Exception as exc:  # noqa: BLE001
            failure = _error_code(exc)
            break
    if failure or held:
        # Roll back our own writes of this request (bounded undo of journalled inverses; allowed under HOLD).
        rollback_failed = False
        for index in reversed(written):
            try:
                _apply_inverse(conn, ctx, inverse[index], rid, now)
            except Exception:  # noqa: BLE001
                rollback_failed = True
        if rollback_failed:
            status, code = "failed", "rollback_failed"
        elif held:
            status, code = "refused", held
        else:
            status, code = "failed", failure
        resp = _response(rid, status, code, now,
                         counts={"blocks": n, "written": len(written), "rolled_back": 0 if rollback_failed
                                 else len(written)})
        journal.finish(conn, rid, status=status, code=code, finished_at=now, response=resp, keep_token=False)
        return resp
    expiry_iso = journal.utc_iso(undo_expires)
    resp = _response(rid, "executed", "ok", now, ok=True, result_ref=f"calendar:{n}", undo_token=undo_token,
                     undo_expires_at=expiry_iso, counts={"blocks": n, "written": n})
    journal.finish(conn, rid, status="executed", code="ok", finished_at=now, response=resp)
    return resp


def undo(conn, ctx, token, *, rid, now, doc=None):
    """Undo an executed request within 24 h; refuses if any touched event drifted since our write."""
    if doc is None:  # CLI path: still exactly-once per rid
        existing = _existing(conn, rid, now)
        if existing is not None:
            return existing
    record = doc or {"request_id": rid, "action_type": protocol.UNDO, "level": "undo", "origin_lane": None}
    if not isinstance(token, str) or protocol.UNDO_TOKEN_RE.fullmatch(token) is None:
        return _terminal(conn, record, rid, "rejected", "schema:undo_token", now)
    original = journal.get_by_token(conn, token)
    if original is None:
        return _terminal(conn, record, rid, "refused", "undo_unknown", now)
    if original["status"] == "undone":
        return _terminal(conn, record, rid, "refused", "undo_done", now)
    if original["status"] != "executed" or not original["undo_expires_at"]:
        return _terminal(conn, record, rid, "refused", "undo_unknown", now)
    if now > datetime.fromisoformat(original["undo_expires_at"]):
        return _terminal(conn, record, rid, "refused", "undo_expired", now)
    try:
        inverse = json.loads(original["inverse"] or "[]")
    except (TypeError, json.JSONDecodeError):
        inverse = []
    if not isinstance(inverse, list) or not inverse:
        return _terminal(conn, record, rid, "refused", "undo_unknown", now)
    drifted = 0
    for item in inverse:
        row = journal.get_block(conn, item["block_id"])
        if item["op"] == "reinsert":
            if row is None or row["state"] != "removed":
                drifted += 1
            continue
        try:
            live = ctx.adapter.get(item["event_id"])
        except Exception as exc:  # noqa: BLE001
            return _terminal(conn, record, rid, "failed", _error_code(exc), now)
        if (live is None or live_never(live, item["block_id"], ctx.calendar_id) is not None
                or not item.get("after_etag") or live.get("etag") != item["after_etag"]
                or row is None or row["etag"] != item["after_etag"]):
            drifted += 1
            continue
        if item["op"] == "delete":
            start = _event_start(live)
            if start is None or start <= now:
                return _terminal(conn, record, rid, "refused", "never:past_delete", now,
                                 counts={"blocks": len(inverse)})
    if drifted:
        return _terminal(conn, record, rid, "refused", "undo_drift", now,
                         counts={"blocks": len(inverse), "drifted": drifted})
    journal.insert_started(conn, request_id=rid, action_type=protocol.UNDO, level="undo",
                           origin_lane=original["origin_lane"], block_count=0, created_at=now, inverse=[],
                           undo_token=None, undo_expires_at=None, auth="undo")
    done = 0
    failure = None
    for item in reversed(inverse):
        try:
            _apply_inverse(conn, ctx, item, rid, now)
            done += 1
        except Exception as exc:  # noqa: BLE001
            failure = _error_code(exc)
            break
    if failure:
        code = "partial_undo" if done else failure
        resp = _response(rid, "failed", code, now, counts={"blocks": len(inverse), "written": done})
        journal.finish(conn, rid, status="failed", code=code, finished_at=now, response=resp)
        return resp
    resp = _response(rid, "undone", "undone", now, ok=True, result_ref=f"calendar:{len(inverse)}",
                     counts={"blocks": len(inverse), "written": done})
    journal.finish(conn, rid, status="executed", code="undone", finished_at=now, response=resp)
    journal.mark_undone(conn, original["request_id"], rid, now)
    return resp


def process(conn, ctx: Context, doc, *, now: datetime) -> dict:
    """Process one request exactly once (idempotent by request_id).

    Order: stored response -> HOLD (non-undo; before validation) -> validate -> undo path -> STOP fence -> budget
    -> authority (grant, else standing policy, else refused) -> preflight reads -> HOLD -> consume grant ->
    undo log -> [HOLD re-check -> write] per block.
    """
    protocol.require_aware(now)
    rid = _safe_rid(doc)
    existing = _existing(conn, rid, now)
    if existing is not None:
        return existing
    is_undo = isinstance(doc, dict) and doc.get("action_type") == protocol.UNDO
    auth = ctx.authority
    if not is_undo:
        if auth is None:
            return _terminal(conn, doc, rid, "refused", "no_authority", now)
        if auth.hold_active():
            return _terminal(conn, doc, rid, "refused", "held", now)
    valid, code = protocol.validate_request(doc, now, ctx.calendar_id)
    if not valid:
        return _terminal(conn, doc, rid, "refused" if code.startswith("never:") else "rejected", code, now,
                         counts={"blocks": _block_count(doc)} if _block_count(doc) else None)
    if is_undo:
        return undo(conn, ctx, doc["params"]["undo_token"], rid=rid, now=now, doc=doc)
    action = doc["action_type"]
    n = _block_count(doc)
    epoch, _ = auth.observe_stop(conn, now)
    created = protocol.parse_aware(doc["created_at"])
    if epoch is not None and created <= epoch:
        return _terminal(conn, doc, rid, "refused", "stopped", now, counts={"blocks": n})
    limit = ctx.budgets.get(action, 0)
    if journal.budget_used(conn, action, now - timedelta(hours=24)) + n > limit:
        return _terminal(conn, doc, rid, "rejected", "budget", now, counts={"blocks": n})
    grant = auth_mod.find_grant(auth, conn, doc, now)
    if grant.code == "ok":
        return _do_action(conn, ctx, doc, rid, now, mode="grant", grant=grant)
    if grant.code == "no_grant" and auth_mod.policy_precheck(auth, conn, doc, now):
        return _do_action(conn, ctx, doc, rid, now, mode="policy")
    return _terminal(conn, doc, rid, "refused", grant.code, now, counts={"blocks": n})

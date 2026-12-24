"""Explicit owner setup and bounded cleanup; no model or credential handling."""
from __future__ import annotations

import json
import os
import secrets
from datetime import timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
from ..missions import permissions
from .. import win_io
from . import apply, journal, protocol

MARKER = "ruby-calendar/v1"


def read(path):
    path = Path(path)
    permissions.check_dir(path.parent, private=True)
    data = permissions.read_private_file(path, limit=65536)
    if data is None:
        raise ValueError("config_missing")
    return json.loads(data.decode("utf-8"))


def save(path, doc):
    path = Path(path)
    permissions.check_dir(path.parent, private=True)
    if path.exists() or path.is_symlink():
        permissions.check_file(path, private=True)
    tmp = path.with_name("." + path.name + "." + secrets.token_hex(8))
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(doc, f, sort_keys=True, allow_nan=False)
            f.flush()
            os.fsync(f.fileno())
        win_io.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def status(workspace):
    owned = Path(workspace) / "owned-calendar.json"
    try:
        if owned.is_file() and read(owned).get("state") == "deleted":
            return {"state": "not_set_up", "message": "The Ruby calendar was deleted; nothing will be added."}
    except (OSError, ValueError, permissions.UnsafeStorage):
        return {"state": "unknown", "message": "Ruby calendar setup could not be read; no changes are allowed."}
    path = Path(workspace) / "calendar.json"
    if not path.exists() and not path.is_symlink():
        return {"state": "not_set_up", "message": "No Ruby calendar is set up; nothing will be added."}
    try:
        doc = read(path)
        if protocol.CALENDAR_ID_RE.fullmatch(doc.get("calendar_id", "")) is None:
            raise ValueError("calendar")
        return {"state": "configured", "message": "Ruby calendar configured. Changes still need your reply."}
    except (OSError, ValueError, permissions.UnsafeStorage):
        return {"state": "unknown", "message": "Ruby calendar setup could not be read; no changes are allowed."}


def create(workspace, service, *, zone, allow=False):
    if allow is not True:
        raise ValueError("write_permission_required")
    ZoneInfo(zone)
    workspace = Path(workspace)
    permissions.check_dir(workspace, private=True)
    target = workspace / "owned-calendar.json"
    if target.exists() or target.is_symlink():
        # No switch to a different calendar while this journal exists.
        raise ValueError("calendar_already_created")
    created = service.calendars().insert(body={"summary": "Ruby", "description": MARKER, "timeZone": zone}).execute()
    cid = created.get("id")
    if not isinstance(cid, str) or protocol.CALENDAR_ID_RE.fullmatch(cid) is None:
        raise ValueError("calendar_create_unconfirmed")
    # Preserve the id for cleanup even if the readback fails. Never auto-retry creation.
    save(target, {"calendar_id": cid, "state": "unconfirmed"})
    live = service.calendars().get(calendarId=cid).execute()
    if live.get("id") != cid or live.get("description") != MARKER:
        raise ValueError("calendar_create_unconfirmed")
    save(target, {"calendar_id": cid, "state": "verified"})
    return {"choice": 1, "name": "Ruby"}


def select(workspace, service, *, choice, ruby_workspace, queue_root, sources, zone, allow=False):
    if allow is not True:
        raise ValueError("write_permission_required")
    if type(choice) is not int or choice != 1:
        raise ValueError("calendar_choice")
    workspace = Path(workspace)
    owned = read(workspace / "owned-calendar.json")
    cid = owned["calendar_id"]
    live = service.calendars().get(calendarId=cid).execute()
    if live.get("id") != cid or live.get("description") != MARKER:
        raise ValueError("calendar_not_owned")
    from .authority import parse_sources, load_time_zone
    parse_sources(sources)
    load_time_zone(zone)
    ruby_workspace, queue_root = Path(ruby_workspace), Path(queue_root)
    if not ruby_workspace.is_absolute() or not queue_root.is_absolute():
        raise ValueError("absolute_paths_required")
    permissions.check_dir(ruby_workspace, private=True)
    from . import queue
    queue.check(queue_root)
    cfg = {"calendar_id": cid, "queue_root": str(queue_root), "data_dir": str(workspace / "journal"),
           "hold_file": str(ruby_workspace / "HOLD"), "stop_file": str(ruby_workspace / "STOP"),
           "grant_sources": sources, "time_zone": zone, "standing_policies": []}
    # Selecting this verified calendar only configures the executor. The owner also
    # selects it in Ruby (calendarctl prints that explicit next step).
    save(workspace / "calendar.json", cfg)
    return cid


def _rows(conn):
    cursor = conn.execute("SELECT * FROM blocks WHERE state = 'active' ORDER BY block_id")
    while True:
        batch = cursor.fetchmany(64)
        if not batch:
            return
        yield from batch


def _owned(conn, ctx, row, live):
    # Both independent facts are required: this journal created it AND the live marker matches.
    creation = journal.get_by_request(conn, row["created_request"])
    private = ((live.get("extendedProperties") or {}).get("private") or {})
    return (creation is not None and creation["action_type"] == protocol.CREATE
            and creation["status"] in ("executed", "started", "interrupted", "failed", "undone")
            and live.get("id") == row["event_id"] and private.get(apply.EXECUTOR_TAG) == "v1"
            and apply.live_never(live, row["block_id"], ctx.calendar_id) is None)


def cleanup_preview(conn, ctx):
    """Re-read every journalled block, past or future. No writes, no title disclosure."""
    import hashlib
    ready, changed, left, missing, unknown, revisions = [], [], [], [], [], []
    etags = {}
    for row in _rows(conn):
        key = row["block_id"]
        try:
            live = ctx.adapter.get(row["event_id"])
            if live is None:
                missing.append(key)
            elif not _owned(conn, ctx, row, live):
                left.append(key)
            else:
                etags[key] = live.get("etag")
                creation = journal.get_by_request(conn, row["created_request"])
                uncertain = creation["status"] != "executed" or not row["etag"]
                (changed if uncertain or live.get("etag") != row["etag"] else ready).append(key)
            revisions.append([key, row["event_id"], live.get("etag") if live else None])
        except Exception:
            unknown.append(key)
            revisions.append([key, row["event_id"], "unknown"])
    stamp = hashlib.sha256(json.dumps([ready, changed, left, missing, unknown, revisions], sort_keys=True).encode()).hexdigest()
    return {"count": len(ready) + len(changed), "ready": ready, "changed": changed, "left": len(left),
            "unknown": len(unknown), "missing": missing, "revision": stamp, "etags": etags}


def remove_all(conn, ctx, *, now, include_changed=False, expected=None):
    """Explicit owner cleanup only. Automatic apply/undo caps and refusals are unchanged.

    Every delete gets fresh ownership checks and readback. An interrupted delete is
    resolved by GET on the next invocation, never by blindly replaying it.
    """
    preview = cleanup_preview(conn, ctx)
    if expected is not None and expected != preview["revision"]:
        raise ValueError("cleanup_changed_review_again")
    allowed = set(preview["ready"]) | (set(preview["changed"]) if include_changed is True else set())
    counts = {"removed": 0, "unconfirmed": preview["unknown"],
              "refused": preview["left"] + (0 if include_changed is True else len(preview["changed"]))}
    for row in _rows(conn):
        key = row["block_id"]
        if key not in allowed and key not in preview["missing"]:
            continue
        try:
            live = ctx.adapter.get(row["event_id"])
            if live is None:
                # It was already removed (including a crash between DELETE and local commit).
                journal.put_block(conn, block_id=key, event_id=row["event_id"], lane=row["lane"], etag=None,
                                  state="removed", created_request=row["created_request"], now=now)
                continue
            if (key not in allowed or not _owned(conn, ctx, row, live) or not live.get("etag")
                    or live.get("etag") != preview["etags"].get(key)
                    or (include_changed is not True and live.get("etag") != row["etag"])):
                counts["refused"] += 1
                continue
            rid = "cleanup-" + secrets.token_hex(12)
            journal.insert_started(conn, request_id=rid, action_type=protocol.REMOVE, level="ask",
                                   origin_lane=row["lane"], block_count=0, created_at=now, inverse=[],
                                   undo_token=None, undo_expires_at=None, auth="local_cleanup")
            ctx.adapter.delete_if_unchanged(row["event_id"], live["etag"])
            apply._verified(ctx, row["event_id"])
            journal.put_block(conn, block_id=key, event_id=row["event_id"], lane=row["lane"],
                              etag=None, state="removed", created_request=row["created_request"], now=now)
            journal.finish(conn, rid, status="executed", code="ok", finished_at=now, response=None)
            counts["removed"] += 1
        except Exception:
            counts["unconfirmed"] += 1
    return counts


def choices(workspace, service):
    """Only the calendar this profile created, re-read and displayed by name, never arbitrary IDs."""
    owned = read(Path(workspace) / "owned-calendar.json")
    live = service.calendars().get(calendarId=owned["calendar_id"]).execute()
    if live.get("id") != owned["calendar_id"] or live.get("description") != MARKER:
        raise ValueError("calendar_not_owned")
    return [{"choice": 1, "name": str(live.get("summary") or "Ruby")[:100]}]


def delete_empty_calendar(workspace, service, *, allow=False):
    if allow is not True:
        raise ValueError("calendar_delete_confirmation_required")
    owned = read(Path(workspace) / "owned-calendar.json")
    choices(workspace, service)  # positive creation journal and live marker
    cid = owned["calendar_id"]
    # No time window: even an ancient foreign event prevents deleting the calendar.
    page = service.events().list(calendarId=cid, maxResults=1, showDeleted=False).execute()
    if page.get("items") or page.get("nextPageToken"):
        raise ValueError("calendar_not_empty")
    service.calendars().delete(calendarId=cid).execute()
    try:
        service.calendars().get(calendarId=cid).execute()
    except Exception as exc:
        from .google_adapter import _status_of
        if _status_of(exc) in (404, 410):
            save(Path(workspace) / "owned-calendar.json", {**owned, "state": "deleted"})
            return {"deleted": True}
        raise ValueError("calendar_delete_unconfirmed") from None
    raise ValueError("calendar_delete_unconfirmed")

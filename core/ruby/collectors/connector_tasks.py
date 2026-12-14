"""Todoist via the hosted Hermes connector (``connectors__todoist_mcp__FIND_TASKS``), read-only.

The same window as :mod:`ruby.collectors.todoist`: the server filter is :func:`todoist.query_for` (``overdue | today |
next N days``) and every task is then kept or dropped by :func:`todoist.in_window` on :func:`todoist.parse_due`, so
overdue / today / horizon, timed vs date-only, floating times and the ``p1``..``p4`` priority labels mean exactly what
they mean for the REST collector. Records keep the existing source name ``todoist``.

Differences, all deliberate:

* Lane: every record gets ``cfg["connector_lane"]`` (an existing Ruby lane). The connector returns project ids, not
  names, so there is no project -> lane mapping and ``project`` is ``None``.
* Refs are ``todoist_mcp:<id>``, never ``todoist:<id>``, and records carry no hands drift fingerprint (``fp``): the
  direct-API write paths (``actions.check``, ``reschedule``, the day-plan hands reschedule) only accept
  ``todoist:<id>`` refs with an ``fp``, so a connector task can never be the target of a direct Todoist write.
* Fail closed: a malformed answer, a malformed task, an unknown cursor state, a repeated cursor or a list still paging
  after :data:`MAX_PAGES` yields no records and ``ok`` false (the REST collector keeps a capped list; this one does not).
* Errors are short codes only: a ``CollectorError`` code that is not a plain code, and every other exception, is
  reduced to a code / class name, never a message.

``read(tool, arguments, *, account, timeout) -> dict`` is injected (the hosted transport owns provider access); the
account only ever travels as the ``account`` keyword, never in ``arguments``. Descriptions, labels, project / section /
user ids are never collected; descriptions are only scanned for link kinds (``evidence_sources``, as in todoist).
"""
from __future__ import annotations

import math
import re
import time
from datetime import datetime

from ..hands import protocol
from . import base, todoist

SOURCE = todoist.SOURCE
TOOL = "connectors__todoist_mcp__FIND_TASKS"
PROVIDER = "hermes"
REF_PREFIX = "todoist_mcp:"
PAGE_LIMIT = 100              # the tool's maximum page size
MAX_PAGES = 5
MAX_CURSOR = 512
INCOMPLETE = todoist.INCOMPLETE
BAD = "bad_result"

_CODE = re.compile(r"^[a-z][a-z0-9_.:-]{0,39}$")
_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,39}$")
_clock = time.monotonic


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _settings(cfg) -> tuple[str, str, float, float, int]:
    """-> (account, lane, timeout_s, horizon_h, limit) or a content-free CollectorError."""
    if not isinstance(cfg, dict) or cfg.get("provider") != PROVIDER:
        raise base.CollectorError("bad_provider")
    account = cfg.get("account")
    if not isinstance(account, str) or not account.strip():
        raise base.CollectorError("bad_account")
    lane = cfg.get("connector_lane")
    if lane not in base.LANES:
        raise base.CollectorError("bad_lane")
    timeout = cfg.get("timeout_s")
    if not _num(timeout) or timeout <= 0:
        raise base.CollectorError("bad_timeout")
    horizon = cfg.get("horizon_h", 48)
    limit = cfg.get("limit", 100)
    if not _num(horizon) or horizon <= 0 or isinstance(limit, bool) or not isinstance(limit, int) or limit < 0:
        raise base.CollectorError("bad_config")
    return account, lane, float(timeout), float(horizon), limit


def _read(read, arguments: dict, account: str, deadline: float) -> dict:
    remaining = deadline - _clock()
    if remaining <= 0:
        raise base.CollectorError("timeout")
    try:
        doc = read(TOOL, arguments, account=account, timeout=remaining)
    except base.CollectorError as exc:
        code = exc.code if isinstance(exc.code, str) and _CODE.fullmatch(exc.code) else "read_failed"
        raise base.CollectorError(code) from None
    except Exception as exc:  # noqa: BLE001 — reduced to a class name, never a message
        name = type(exc).__name__
        raise base.CollectorError(name if _NAME.fullmatch(name) else "read_failed") from None
    if not isinstance(doc, dict):
        raise base.CollectorError(BAD)
    return doc


def _page(doc: dict) -> tuple[list, str | None]:
    tasks, cursor, more = doc.get("tasks"), doc.get("nextCursor"), doc.get("hasMore")
    if not isinstance(tasks, list) or len(tasks) > PAGE_LIMIT:
        raise base.CollectorError(BAD)
    if cursor is not None and (not isinstance(cursor, str) or not cursor or len(cursor) > MAX_CURSOR):
        raise base.CollectorError(BAD)
    if more is not None and not isinstance(more, bool):
        raise base.CollectorError(BAD)
    if more and cursor is None:
        raise base.CollectorError(INCOMPLETE)
    return tasks, cursor


def _fetch(read, query: str, account: str, deadline: float) -> list:
    base_args = {"filter": query, "limit": PAGE_LIMIT, "responsibleUserFiltering": "all"}
    out, cursor, seen = [], None, set()
    for _ in range(MAX_PAGES):
        args = dict(base_args, cursor=cursor) if cursor else dict(base_args)
        tasks, cursor = _page(_read(read, args, account, deadline))
        out.extend(tasks)
        if cursor is None:
            return out
        if cursor in seen:
            raise base.CollectorError(BAD)
        seen.add(cursor)
    raise base.CollectorError(INCOMPLETE)


def _due(t: dict):
    """-> (value, has_time, recurring); ValueError when the due fields are malformed."""
    if "due" in t:                                      # raw REST shape
        due = t["due"]
        if due is not None and not isinstance(due, dict):
            raise ValueError("due")
        raw = (due or {}).get("datetime") or (due or {}).get("date")
        recurring = (due or {}).get("is_recurring")
    else:                                               # connector shape
        raw, recurring = t.get("dueDate"), t.get("recurring")
    if recurring is not None and not isinstance(recurring, (bool, str)):
        raise ValueError("recurring")
    if raw is None:
        return None, False, bool(recurring)
    if not isinstance(raw, str) or (len(raw) <= 10 and not protocol._valid_date(raw)):
        raise ValueError("due")
    value, has_time = todoist.parse_due({"date": raw})
    return value, has_time, bool(recurring)


def _priority(p) -> str | None:
    if isinstance(p, bool):
        return None
    if isinstance(p, int) and 1 <= p <= 4:             # REST scale: 4 is p1
        return f"p{5 - p}"
    if isinstance(p, str) and p in ("p1", "p2", "p3", "p4"):
        return p
    return None


def _deadline(t: dict) -> tuple[str, str | None]:
    if "deadline" in t:                                 # raw REST shape: the shared normalisation
        return todoist.parse_deadline(t)
    if "deadlineDate" not in t:
        return "unknown", None
    raw = t["deadlineDate"]
    if raw is None:
        return "none", None
    return ("date", raw) if protocol._valid_date(raw) else ("unknown", None)


def _task_id(t: dict) -> str:
    tid = t.get("id")
    if isinstance(tid, bool) or not isinstance(tid, (str, int)):
        raise ValueError("id")
    tid = str(tid)
    if not protocol.TASK_ID_RE.fullmatch(tid):
        raise ValueError("id")
    return tid


def collect(cfg: dict, now: datetime, *, read) -> base.Result:
    def body() -> base.Result:
        base.admit(cfg)
        account, lane, timeout, horizon, limit = _settings(cfg)
        deadline = _clock() + timeout
        tasks = _fetch(read, todoist.query_for(now, horizon), account, deadline)
        fetched = base.stamp(now)
        records, ids = [], set()
        try:
            for t in tasks:
                if not isinstance(t, dict) or not isinstance(t.get("content"), str):
                    raise ValueError("task")
                tid = _task_id(t)
                if tid in ids:
                    raise ValueError("duplicate")
                ids.add(tid)
                checked = t.get("checked")
                if checked is not None and not isinstance(checked, bool):
                    raise ValueError("checked")
                value, has_time, recurring = _due(t)
                if checked or t.get("completedAt") or value is None:
                    continue
                include, overdue = todoist.in_window(value, has_time, now, horizon)
                if not include:
                    continue
                fields = {"title": base.clip(t["content"]),
                          "due": value.isoformat(timespec="seconds") if has_time else value.isoformat(),
                          "due_has_time": has_time, "overdue": overdue, "evidence_sources": todoist.provenance(t)}
                if lane != "work":
                    fields["priority"] = _priority(t.get("priority"))
                    fields["project"] = None
                    fields["recurring"] = recurring
                    fields["deadline_state"], fields["deadline"] = _deadline(t)
                records.append(base.record(lane, SOURCE, REF_PREFIX + tid, fetched, **fields))
        except (ValueError, TypeError, OverflowError) as exc:
            raise base.CollectorError(BAD) from exc
        records.sort(key=lambda r: (r["due"], r["ref"]))
        records = records[:limit]
        return base.Result(records, base.coverage(SOURCE, True, None, len(records)))

    return base.guarded(SOURCE, body)

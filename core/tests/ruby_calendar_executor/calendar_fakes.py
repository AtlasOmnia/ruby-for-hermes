"""Fakes for the Google Calendar v3 service shape and request builders (no network, ever)."""
from __future__ import annotations

import copy
import hashlib
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

from ruby.calendar import protocol

RUBY_CAL = "abcdef0123456789rubyblocks@group.calendar.google.com"
OTHER_CAL = "fedcba9876543210familyshare@group.calendar.google.com"
# Real Google secondary calendar id shape: c_ + 64 hex (local part 66, total 92 chars).
REAL_CAL = "c_" + "0123456789abcdef" * 4 + "@group.calendar.google.com"
NOW = datetime(2026, 12, 1, 9, 0, tzinfo=timezone(timedelta(hours=-5)))


class FakeHttpError(Exception):
    def __init__(self, status):
        super().__init__(f"http {status}")
        self.resp = SimpleNamespace(status=status)


class _Call:
    def __init__(self, fn):
        self._fn = fn
        self.headers = {}

    def execute(self):
        return self._fn()


class FakeService:
    """Mimics service.events().insert/patch/get/delete(...).execute() and service.calendars().insert()."""

    def __init__(self):
        self.store: dict[tuple[str, str], dict] = {}
        self.calls: list[tuple[str, dict]] = []
        self.counter = 0
        self.fail = {}  # (op, nth call of that op) -> status
        self.op_counts: dict[str, int] = {}
        self.hooks = []  # callables(op, kwargs) run before a write
        self.read_hooks = []  # callables(op, kwargs) run before a read (get)

    # -- helpers used by tests -------------------------------------------------------------------
    def _etag(self):
        self.counter += 1
        return f'"etag-{self.counter}"'

    def seed(self, calendar_id, event):
        event = copy.deepcopy(event)
        event.setdefault("status", "confirmed")
        event["etag"] = self._etag()
        self.store[(calendar_id, event["id"])] = event
        return event

    def external_edit(self, calendar_id, event_id, **changes):
        event = self.store[(calendar_id, event_id)]
        event.update(copy.deepcopy(changes))
        event["etag"] = self._etag()
        return event

    def live(self, calendar_id=RUBY_CAL):
        return {eid: e for (cal, eid), e in self.store.items() if cal == calendar_id and e["status"] != "cancelled"}

    def writes(self):
        return [(op, kw) for op, kw in self.calls if op in ("insert", "patch", "delete")]

    # -- service shape ---------------------------------------------------------------------------
    def events(self):
        return SimpleNamespace(insert=self._insert, patch=self._patch, get=self._get, delete=self._delete)

    def calendars(self):
        def insert(body):
            self.calls.append(("calendars.insert", {"body": body}))
            return _Call(lambda: {"id": "newcal@group.calendar.google.com", **body})
        return SimpleNamespace(insert=insert)

    def _maybe_fail(self, op):
        self.op_counts[op] = self.op_counts.get(op, 0) + 1
        status = self.fail.get((op, self.op_counts[op]))
        if status:
            raise FakeHttpError(status)

    def _write_guard(self, op, kwargs):
        assert kwargs.get("sendUpdates") == "none", "every write must pass sendUpdates='none'"
        for hook in self.hooks:
            hook(op, kwargs)

    def _insert(self, *, calendarId, body, sendUpdates=None):
        kwargs = {"calendarId": calendarId, "body": copy.deepcopy(body), "sendUpdates": sendUpdates}
        self.calls.append(("insert", kwargs))

        def run():
            self._write_guard("insert", kwargs)
            self._maybe_fail("insert")
            key = (calendarId, body["id"])
            if key in self.store and self.store[key]["status"] != "cancelled":
                raise FakeHttpError(409)
            event = copy.deepcopy(body)
            event.update(status="confirmed", etag=self._etag(), organizer={"email": calendarId, "self": True})
            self.store[key] = event
            return copy.deepcopy(event)
        return _Call(run)

    def _patch(self, *, calendarId, eventId, body, sendUpdates=None):
        kwargs = {"calendarId": calendarId, "eventId": eventId, "body": copy.deepcopy(body),
                  "sendUpdates": sendUpdates}
        self.calls.append(("patch", kwargs))

        def run():
            self._write_guard("patch", kwargs)
            self._maybe_fail("patch")
            event = self.store.get((calendarId, eventId))
            if event is None or event["status"] == "cancelled":
                raise FakeHttpError(404)
            event.update(copy.deepcopy(body))
            event["etag"] = self._etag()
            return copy.deepcopy(event)
        return _Call(run)

    def _get(self, *, calendarId, eventId):
        self.calls.append(("get", {"calendarId": calendarId, "eventId": eventId}))

        def run():
            for hook in self.read_hooks:
                hook("get", {"calendarId": calendarId, "eventId": eventId})
            self._maybe_fail("get")
            event = self.store.get((calendarId, eventId))
            if event is None:
                raise FakeHttpError(404)
            return copy.deepcopy(event)
        return _Call(run)

    def _delete(self, *, calendarId, eventId, sendUpdates=None):
        kwargs = {"calendarId": calendarId, "eventId": eventId, "sendUpdates": sendUpdates}
        self.calls.append(("delete", kwargs))

        def run():
            self._write_guard("delete", kwargs)
            self._maybe_fail("delete")
            event = self.store.get((calendarId, eventId))
            if event is None or event["status"] == "cancelled":
                raise FakeHttpError(410)
            if call.headers.get("If-Match", event["etag"]) != event["etag"]:
                raise FakeHttpError(412)
            event["status"] = "cancelled"
            event["etag"] = self._etag()
            return ""
        call = _Call(run)
        return call


class FakeResolver:
    def __init__(self, titles=None):
        self.titles = titles or {}
        self.calls = []

    def __call__(self, task_id):
        self.calls.append(task_id)
        return self.titles.get(task_id)


def t(hours=0, minutes=0, base=NOW):
    return (base + timedelta(hours=hours, minutes=minutes)).isoformat(timespec="seconds")


_seq = [0]


def rid(prefix="req"):
    _seq[0] += 1
    return f"{prefix}-{_seq[0]:06d}-x"


def bid(n):
    return f"blk-{n:08d}"


_MISSING = object()


def request(action, blocks, *, lane="personal", level="ask", now=NOW, request_id=None, calendar_id=RUBY_CAL,
            ttl_h=6, taint=_MISSING, evidence_sources=_MISSING):
    doc = {
        "v": 1,
        "request_id": request_id or rid(),
        "action_type": action,
        "params": {"calendar_id": calendar_id, "blocks": blocks},
        "origin_lane": lane,
        "level": level,
        "created_at": protocol.iso(now),
        "expires_at": protocol.iso(now + timedelta(hours=ttl_h)),
    }
    if taint is not _MISSING:
        doc["taint"] = taint
    if evidence_sources is not _MISSING:
        doc["evidence_sources"] = evidence_sources
    return doc


# --- grants (shared cross-repo contract; computed here independently of executor code) --------------------------

HOME_CHAT = 424242
HOME_USER = 424242
SOURCE = {"chat_id": HOME_CHAT, "message_id": 9001, "user_id": HOME_USER}
TZ_NAME = "America/New_York"


def contract_params_sha256(params) -> str:
    """The shared contract, written out literally (not imported from the executor)."""
    encoded = json.dumps(params, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


_gseq = [0]


def grant_doc(doc, *, grant_id=None, issued=NOW, ttl=timedelta(hours=1), expires=None, source=None,
              action_type=None, params=None, request_id=None):
    _gseq[0] += 1
    issued_at = issued
    return {
        "grant_id": grant_id or f"grant-{_gseq[0]:06d}-g",
        "request_id": request_id or doc["request_id"],
        "action_type": action_type or doc["action_type"],
        "params_sha256": contract_params_sha256(doc["params"] if params is None else params),
        "issued_at": protocol.iso(issued_at),
        "expires_at": protocol.iso(expires if expires is not None else issued_at + ttl),
        "source": dict(SOURCE if source is None else source),
    }


def write_grant(queue_root, grant, *, mode=0o600, name=None, raw=None) -> Path:
    """Write a grant exactly as the agent-free issuer would: <queue>/grants/<grant_id>.json, mode 0600."""
    directory = Path(queue_root) / "grants"
    directory.mkdir(mode=0o700, exist_ok=True)
    path = directory / f"{name or grant['grant_id']}.json"
    data = raw if raw is not None else json.dumps(grant, sort_keys=True).encode("utf-8")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(data)
    os.chmod(path, mode)
    return path


def grant_for(queue_root, doc, **kw) -> Path:
    return write_grant(queue_root, grant_doc(doc, **kw))


def create_block(n, *, start_h=1, dur_min=30, task="T100", policy="task"):
    return {"block_id": bid(n), "start": t(start_h), "end": t(start_h, dur_min), "title_ref": f"todoist:{task}",
            "title_policy": policy}

"""Optional Ruby calendar executor: google_adapter. Adapted from the MIT calendar executor."""
from __future__ import annotations

from typing import Any

WRITE_BODY_KEYS = frozenset({"id", "summary", "start", "end", "extendedProperties", "transparency",
                             "reminders", "visibility"})
PATCH_BODY_KEYS = frozenset({"summary", "start", "end"})
SEND_UPDATES = "none"
RUBY_TAG = "ruby_block_id"
CALENDAR_SCOPE = "https://www.googleapis.com/auth/calendar"


class AdapterError(RuntimeError):
    """A Google call failed; ``code`` is a fixed string safe to put in a response."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _status_of(exc) -> int | None:
    resp = getattr(exc, "resp", None)
    status = getattr(resp, "status", None)
    if status is None:
        status = getattr(exc, "status_code", None)
    try:
        return int(status) if status is not None else None
    except (TypeError, ValueError):
        return None


def _wrap(exc) -> AdapterError:
    if isinstance(exc, AdapterError):
        return exc
    status = _status_of(exc)
    if status is not None:
        return AdapterError(f"http_{status}")
    if isinstance(exc, TimeoutError):
        return AdapterError("timeout")
    return AdapterError(f"error:{type(exc).__name__}")


class CalendarAdapter:
    def __init__(self, service: Any, calendar_id: str):
        if not isinstance(calendar_id, str) or not calendar_id or calendar_id == "primary":
            raise ValueError("a dedicated calendar id is required")
        self._service = service
        self.calendar_id = calendar_id

    def get(self, event_id: str) -> dict | None:
        """Return the live event, or None if it does not exist / is cancelled on the Ruby calendar."""
        try:
            event = self._service.events().get(calendarId=self.calendar_id, eventId=event_id).execute()
        except Exception as exc:  # noqa: BLE001 - mapped to fixed codes
            if _status_of(exc) in (404, 410):
                return None
            raise _wrap(exc) from None
        if not isinstance(event, dict) or event.get("status") == "cancelled":
            return None
        return event

    def insert(self, body: dict) -> dict:
        _check_body(body, WRITE_BODY_KEYS)
        try:
            return self._service.events().insert(calendarId=self.calendar_id, body=body,
                                                 sendUpdates=SEND_UPDATES).execute()
        except Exception as exc:  # noqa: BLE001
            raise _wrap(exc) from None

    def patch(self, event_id: str, body: dict) -> dict:
        _check_body(body, PATCH_BODY_KEYS)
        try:
            return self._service.events().patch(calendarId=self.calendar_id, eventId=event_id, body=body,
                                                sendUpdates=SEND_UPDATES).execute()
        except Exception as exc:  # noqa: BLE001
            raise _wrap(exc) from None

    def delete_if_unchanged(self, event_id: str, etag: str) -> None:
        """Owner cleanup: a Google-side conditional delete closes the final read/write drift race."""
        if not isinstance(etag, str) or not etag:
            raise AdapterError("cleanup_etag_required")
        try:
            request = self._service.events().delete(calendarId=self.calendar_id, eventId=event_id,
                                                     sendUpdates=SEND_UPDATES)
            request.headers["If-Match"] = etag
            request.execute()
        except Exception as exc:
            raise _wrap(exc) from None

    def delete(self, event_id: str) -> None:
        try:
            self._service.events().delete(calendarId=self.calendar_id, eventId=event_id,
                                          sendUpdates=SEND_UPDATES).execute()
        except Exception as exc:  # noqa: BLE001
            raise _wrap(exc) from None


def _check_body(body, allowed) -> None:
    if not isinstance(body, dict) or not body or set(body) - allowed:
        raise AdapterError("adapter:body_keys")

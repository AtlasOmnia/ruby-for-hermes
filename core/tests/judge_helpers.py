"""Shared invented fixtures for S4 judgment tests (wake gate, prompt, judge, validator, tick, bench).

Every record here is invented. Router I/O goes through ``router_helpers.FakeTransport`` and time through
``router_helpers.FakeClock``; nothing touches the network or a real data dir.
"""
from __future__ import annotations

import json

from collector_helpers import NOW  # noqa: F401  (Monday 2026-11-23 09:00 ET)
from router_helpers import FakeClock, FakeTransport, completion_doc, models_doc, slots_doc
from ruby import router
from ruby.collectors import base

FETCHED = "2026-11-23T14:00:00+00:00"
MODEL = "daily/test-model"
ROUTER_CFG = {"model": MODEL, "poll_interval_s": 30}


def cal(eid, start, lane="personal", title="Dentist checkup", location=None, end=None, all_day=False, **extra):
    return base.record(lane, "calendar", f"cal:{eid}", FETCHED, event_id=eid, occurrence=start, title=title,
                       start=start, end=end or start, all_day=all_day, busy=not all_day, location=location,
                       virtual=False, **extra)


def travel(eid, depart_by, minutes=20, lane="personal"):
    return base.record(lane, "almanac_travel", f"travel:cal:{eid}", FETCHED, event_id=eid, event_ref=f"cal:{eid}",
                       minutes=minutes, depart_by=depart_by, provider="apple_maps", origin_kind="home", reason=None)


def task(tid, due, lane="personal", title="Renew library card", overdue=False, has_time=None, source="todoist"):
    has_time = ("T" in due) if has_time is None else has_time
    # S17 R6: the production Todoist collector always derives provenance (``evidence_sources``) for a task record
    return base.record(lane, source, f"{source}:{tid}", FETCHED, title=title, due=due, due_has_time=has_time,
                       overdue=overdue, evidence_sources=[source])


def bill(bid, next_due, eligible=True, payee="Water utility"):
    return base.record("personal", "bills", f"bill:{bid}", FETCHED, payee=payee, category="utilities",
                       due_rule="monthly", next_due=next_due, overdue=False, amount=40.0, autopay=False,
                       status="active" if eligible else "proposed", source_hint=None, last_seen=None,
                       eligible=eligible, needs_confirmation=not eligible)


def mail(mid, subject, lane="personal", body=None, needs_reply=True):
    return base.record(lane, "mail", f"mail:{mid}", FETCHED, account="Inbox", sender_role="person",
                       sender_domain="example.org", subject=subject, subject_hash="h" + str(mid),
                       received="2026-11-23T08:10:00-05:00", unread=True, flagged=False, needs_reply=needs_reply,
                       pointer_only=lane == "work", untrusted_content=True, body=body,
                       body_status="ok" if body else "disabled", body_truncated=False, attachments=[])


def ok(source, records):
    return base.Result(list(records), base.coverage(source, True, None, len(records)))


def collectors(records_by_source: dict, calls: list | None = None):
    """Fake collector map. ``records_by_source`` values may be lists or callables(call_index) -> list."""
    calls = calls if calls is not None else []

    def make(source):
        def fn(cfg, now, *rest):
            calls.append((source, now))
            val = records_by_source.get(source, [])
            n = sum(1 for s, _ in calls if s == source) - 1
            recs = val(n) if callable(val) else val
            return ok(source, recs)
        return fn
    return {s: make(s) for s in ("calendar", "travel", "todoist", "reminders", "weather", "bills", "mail")}


def decision(decision="offer", item_ref=None, text=None, trigger="due_soon", lane="personal", time_critical=False):
    return {"decision": decision, "item_ref": item_ref, "trigger": trigger if decision != "silent" else None,
            "lane": lane if decision != "silent" else None, "time_critical": time_critical,
            "text": text if decision != "silent" else None}


def ready_script(*completions, slots=None):
    return {"GET /models": [(200, models_doc([(MODEL, "loaded")]))],
            "GET /slots": slots or [(200, slots_doc([False]))],
            "POST /v1/chat/completions": [(200, completion_doc(c, model=MODEL)) if not isinstance(c, tuple) else c
                                          for c in completions] or [(200, completion_doc(decision("silent")))]}


def make_router(script, clock=None, gpu_lease=None, **over):
    clock = clock or FakeClock()
    t = FakeTransport(script, clock=clock)
    r = router.Router({**ROUTER_CFG, **over}, transport=t, clock=clock.monotonic, sleep=clock.sleep,
                      gpu_lease=gpu_lease)
    return r, t, clock


def posted_user_text(transport, n=-1) -> str:
    body = transport.posts()[n][2]
    return "\n".join(m["content"] for m in body["messages"] if m["role"] == "user")


def dumps(o) -> str:
    return json.dumps(o, sort_keys=True)

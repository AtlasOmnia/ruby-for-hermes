"""Contract tests for the shared Ruby/H hands request protocol."""
from __future__ import annotations

import copy
import importlib
from datetime import datetime, timedelta, timezone

import pytest


NOW = datetime(2026, 1, 2, tzinfo=timezone.utc)
FP = "0123456789abcdef"


def protocol():
    return importlib.import_module("ruby.hands.protocol")


def task(**changes):
    value = {"id": "task-001", "seen": FP, "due_date": "2026-02-03"}
    value.update(changes)
    return value


def request(action_type="todoist.reschedule", *, now=NOW, params=None, **changes):
    if params is None:
        if action_type == "todoist.set_priority":
            params = {"tasks": [{"id": "task-001", "seen": FP, "priority": 3}]}
        elif action_type == "hands.undo":
            params = {"undo_token": "undo_token_1234567890"}
        else:
            params = {"tasks": [task()]}
    value = {
        "v": 2,
        "request_id": "request_0001",
        "action_type": action_type,
        "params": params,
        "why_ref": "todoist:task-001",
        "origin_lane": "personal",
        "level": "undo" if action_type == "hands.undo" else "act",
        "created_at": now.isoformat(timespec="seconds"),
        "expires_at": (now + timedelta(hours=1)).isoformat(timespec="seconds"),
        "evidence_sources": ["user"] if action_type == "hands.undo" else ["todoist"],
        "taint": "none",
    }
    value.update(changes)
    return value


def test_allowlist_accepts_reschedule_priority_and_undo():
    p = protocol()
    assert p.validate_request(request(), NOW) == (True, "ok")
    assert p.validate_request(request("todoist.set_priority"), NOW) == (True, "ok")
    assert p.validate_request(request("hands.undo"), NOW) == (True, "ok")


def test_unknown_action_is_not_allowlisted():
    p = protocol()
    doc = request("todoist.add_comment")
    assert p.validate_request(doc, NOW) == (False, "not_allowlisted")


def test_version_must_be_integer_one_not_boolean():
    p = protocol()
    doc = request()
    doc["v"] = True
    assert p.validate_request(doc, NOW) == (False, "schema:v")


@pytest.mark.parametrize(
    ("action_type", "code"),
    [
        ("email.send", "never:email_send"),
        ("gmail.reply", "never:email_send"),
        ("payments.create", "never:payment"),
        ("calendar.book", "never:booking"),
        ("shop.purchase", "never:purchase"),
        ("todoist.delete", "never:delete"),
        ("todoist.remove_task", "never:delete"),
    ],
)
def test_never_list_precedes_allowlist(action_type, code):
    p = protocol()
    assert p.validate_request(request(action_type), NOW) == (False, code)


@pytest.mark.parametrize(
    "changes",
    [
        {"origin_lane": "work"},
        {"work": True},
        {"params": {"tasks": [task(lane="work")]}},
        {"params": {"tasks": [task(work=True)]}},
    ],
)
def test_work_is_refused_before_other_validation(changes):
    p = protocol()
    doc = request()
    doc.update(changes)
    assert p.validate_request(doc, NOW) == (False, "never:work_lane")


@pytest.mark.parametrize("key", ["text", "title"])
def test_unknown_source_text_field_is_rejected(key):
    p = protocol()
    doc = request()
    doc[key] = "private source text"
    assert p.validate_request(doc, NOW) == (False, "schema:keys")


def test_unknown_task_field_is_rejected():
    p = protocol()
    doc = request(params={"tasks": [task(content="source text")]})
    assert p.validate_request(doc, NOW) == (False, "schema:task_keys")


def test_batch_size_boundary_and_overflow():
    p = protocol()
    items = [task(id=f"task-{i:03d}") for i in range(51)]
    assert p.validate_request(request(params={"tasks": items}), NOW) == (False, "batch_too_large")
    items.pop()
    assert p.validate_request(request(params={"tasks": items}), NOW) == (True, "ok")


@pytest.mark.parametrize(
    ("action_type", "params", "code"),
    [
        ("todoist.reschedule", {"tasks": [task(due_date="2026-02-30")]}, "schema:due_date"),
        ("todoist.set_priority", {"tasks": [{"id": "task-001", "seen": FP, "priority": True}]}, "schema:priority"),
        ("todoist.reschedule", {"tasks": [task(seen="not-a-fingerprint")]}, "schema:seen"),
        ("todoist.reschedule", {"tasks": [task(id="bad id")]}, "schema:task_id"),
        ("todoist.reschedule", {"tasks": [task(), task(id="task-001")]}, "schema:duplicate_task"),
        ("todoist.reschedule", {"tasks": []}, "schema:tasks"),
        ("todoist.reschedule", {"tasks": "not a list"}, "schema:tasks"),
        ("todoist.reschedule", {"other": []}, "schema:params"),
        ("hands.undo", {"undo_token": "short"}, "schema:undo_token"),
    ],
)
def test_strict_action_parameter_validation(action_type, params, code):
    p = protocol()
    assert p.validate_request(request(action_type, params=params), NOW) == (False, code)


def test_expired_and_overlong_ttl_are_rejected():
    p = protocol()
    expired = request(now=NOW - timedelta(hours=2))
    assert p.validate_request(expired, NOW) == (False, "expired")
    long_ttl = request(expires_at=(NOW + timedelta(days=2)).isoformat(timespec="seconds"))
    assert p.validate_request(long_ttl, NOW) == (False, "schema:expires_at")


def test_future_creation_and_timestamp_schema_are_checked():
    p = protocol()
    future = request(now=NOW + timedelta(minutes=6))
    assert p.validate_request(future, NOW) == (False, "schema:created_at")
    naive = request(created_at="2026-01-02T00:00:00", expires_at="2026-01-02T01:00:00")
    assert p.validate_request(naive, NOW) == (False, "schema:created_at")


def test_naive_now_is_rejected_by_builders():
    p = protocol()
    with pytest.raises(ValueError):
        p.build_request(
            "todoist.reschedule", [task()], request_id="request_0001",
            why_ref="todoist:task-001", origin_lane="personal", level="act",
            now=datetime(2026, 1, 2), evidence_sources=["todoist"],
        )
    with pytest.raises(ValueError):
        p.build_undo("undo_token_1234567890", request_id="request_0002",
                     why_ref="todoist:task-001", now=datetime(2026, 1, 2))


def test_build_request_enforces_never_list_and_work_lane():
    p = protocol()
    kwargs = dict(request_id="request_0001", why_ref="todoist:task-001",
                  origin_lane="personal", level="act", now=NOW, evidence_sources=["todoist"])
    with pytest.raises(p.ProtocolError) as never:
        p.build_request("email.send", [task()], **kwargs)
    assert never.value.code == "never:email_send"
    with pytest.raises(p.ProtocolError) as work:
        p.build_request("todoist.reschedule", [task()], **{**kwargs, "origin_lane": "work"})
    assert work.value.code == "never:work_lane"


def test_fingerprint_is_stable_and_tracks_mutable_task_fields():
    p = protocol()
    original = {
        "content": "fixture task", "description": "fixture description", "priority": 1,
        "updated_at": "2026-01-01T00:00:00Z",
        "due": {"date": "2026-02-03", "string": "2026-02-03", "is_recurring": False,
                "timezone": None, "ignored": "not fingerprinted"},
    }
    baseline = p.fingerprint(original)
    assert p.fingerprint(copy.deepcopy(original)) == baseline
    for key, value in [
        ("content", "changed"), ("description", "changed"), ("priority", 2),
        ("updated_at", "2026-01-02T00:00:00Z"),
        ("due", {"date": "2026-02-04", "string": "2026-02-04", "is_recurring": False}),
    ]:
        changed = copy.deepcopy(original)
        changed[key] = value
        assert p.fingerprint(changed) != baseline
    assert len(baseline) == 16 and all(c in "0123456789abcdef" for c in baseline)


def test_any_oversized_string_is_rejected():
    p = protocol()
    doc = request(params={"tasks": [task(id="x" * 81)]})
    assert p.validate_request(doc, NOW) == (False, "schema:string_too_long")


def test_builders_emit_only_contract_keys_and_fixed_response_shape():
    p = protocol()
    doc = p.build_request(
        "todoist.reschedule", [task()], request_id="request_0001",
        why_ref="todoist:task-001", origin_lane="personal", level="act", now=NOW,
        evidence_sources=["todoist"],
    )
    assert set(doc) == p.REQUEST_KEYS
    undo = p.build_undo("undo_token_1234567890", request_id="request_0002",
                        why_ref="todoist:task-001", now=NOW)
    assert set(undo) == p.REQUEST_KEYS
    assert undo["action_type"] == p.UNDO and undo["level"] == "undo"
    response = p.response("request_0001", status="executed", code="ok", ok=True,
                          now=NOW, counts={"tasks": 1})
    assert set(response) == {"v", "request_id", "ok", "status", "code", "result_ref",
                             "undo_token", "undo_expires_at", "counts", "at"}

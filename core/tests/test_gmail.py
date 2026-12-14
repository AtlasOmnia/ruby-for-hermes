"""Gmail collector (Beta 4): hosted ``connectors__gmail__FETCH_EMAILS``, INBOX + UNREAD metadata only.

Everything is synthetic: ``read`` is an injected fake shaped like the hosted transport
(``read(tool, arguments, *, account, timeout) -> dict``). Nothing touches a provider, a profile or the network.
"""
from __future__ import annotations

import copy
import hashlib
import json
from datetime import timedelta

import pytest

from collector_helpers import NOW
from ruby import planning_firewall as firewall
from ruby.collectors import base, gmail
from ruby.schedule import to_utc

ACCOUNT = "acct-synthetic-1"
CFG = {"accounts": {}, "unmapped_lane": "work", "since_h": 24, "limit": 200,
       "bodies": {"enabled": True, "per_message_chars": 2000, "total_chars": 20000, "max_messages": 50},
       "provider": "hermes", "account": ACCOUNT, "connector_lane": "personal", "timeout_s": 10}


def ts(hours_ago: float) -> str:
    return (to_utc(NOW) - timedelta(hours=hours_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def msg(mid, subject="Dinner Saturday?", sender="A Friend <friend@pals.example>", hours_ago=2.0,
        labels=("INBOX", "UNREAD"), **extra):
    m = {"messageId": mid, "threadId": f"thread-{mid}", "subject": subject, "sender": sender,
         "to": "Me <me@home.example>", "messageTimestamp": ts(hours_ago), "labelIds": list(labels),
         "messageText": "SECRET BODY TEXT", "preview": {"body": "SECRET PREVIEW", "subject": subject},
         "payload": None, "attachmentList": []}
    m.update(extra)
    return m


class FakeRead:
    """Pages served in order; every call recorded. An Exception in ``pages`` is raised for that call."""

    def __init__(self, *pages):
        self.pages = list(pages)
        self.calls: list[dict] = []

    def __call__(self, tool, arguments, *, account, timeout):
        self.calls.append({"tool": tool, "arguments": copy.deepcopy(arguments), "account": account,
                           "timeout": timeout})
        page = self.pages.pop(0) if self.pages else {"messages": []}
        if isinstance(page, Exception):
            raise page
        return copy.deepcopy(page)


def run(read, cfg=CFG, now=NOW):
    return gmail.collect(cfg, now, read=read)


def ref_of(mid, account=ACCOUNT):
    return "mail:gmail:" + hashlib.sha256(f"{account}\0{mid}".encode()).hexdigest()[:16]


# ---------- request shape ----------

def test_request_is_inbox_unread_metadata_only_bound_to_account():
    read = FakeRead({"messages": [msg("m1")]})
    res = run(read)
    assert res.coverage == {"source": "mail", "ok": True, "error": None, "n": 1}
    (call,) = read.calls
    assert call["tool"] == "connectors__gmail__FETCH_EMAILS"
    assert call["account"] == ACCOUNT
    assert 0 < call["timeout"] <= CFG["timeout_s"]
    args = call["arguments"]
    assert args["verbose"] is False and args["include_payload"] is False
    assert args["ids_only"] is False and args["include_spam_trash"] is False
    assert args["label_ids"] == ["INBOX", "UNREAD"] and args["user_id"] == "me"
    assert 1 <= args["max_results"] <= 500
    assert args["query"] == "after:2026/11/21"          # one UTC day before the 24 h cutoff; exact window applied here
    assert "page_token" not in args


# ---------- record shape and privacy ----------

def test_record_fields_are_metadata_only():
    read = FakeRead({"messages": [msg("m1"), msg("m2", subject="Re: Quote?", labels=("INBOX", "UNREAD", "STARRED"),
                                                 hours_ago=1)]})
    recs = {r["ref"]: r for r in run(read).records}
    r1 = recs[ref_of("m1")]
    assert r1["lane"] == "personal" and r1["source"] == "mail" and r1["pointer_only"] is False
    assert r1["subject"] == "Dinner Saturday?" and r1["subject_hash"] == gmail.mail.subject_hash("Dinner Saturday?")
    assert r1["sender_role"] == "person" and r1["sender_domain"] == "pals.example"
    assert r1["unread"] is True and r1["flagged"] is False and r1["needs_reply"] is True
    assert r1["received"] == "2026-11-23T07:00:00-05:00" and r1["untrusted_content"] is True
    assert r1["body"] is None and r1["body_status"] == "disabled" and r1["attachments"] == []
    assert r1["body_truncated"] is False and r1["account"] is None
    assert r1["fetched_at"] == base.stamp(NOW)
    r2 = recs[ref_of("m2")]
    assert r2["flagged"] is True and r2["subject_hash"] == gmail.mail.subject_hash("Quote?")
    dumped = json.dumps(run(FakeRead({"messages": [msg("m1")]})).records)
    for leaked in ("friend@pals.example", "A Friend", "me@home.example", "SECRET", "thread-m1", '"m1"', ACCOUNT,
                   "INBOX", "messageId"):
        assert leaked not in dumped
    assert set(r1) == {"lane", "source", "ref", "fetched_at", "account", "sender_role", "sender_domain", "subject",
                       "subject_hash", "received", "unread", "flagged", "needs_reply", "pointer_only",
                       "untrusted_content", "body", "body_status", "body_truncated", "attachments"}


def test_payload_present_in_answer_is_never_read():
    m = msg("m1", payload={"parts": [{"body": {"data": "U0VDUkVUIFBBWUxPQUQ="}}]},
            attachmentList=[{"filename": "SECRET.pdf"}])
    dumped = json.dumps(run(FakeRead({"messages": [m]})).records)
    assert "SECRET" not in dumped and "U0VDUkVU" not in dumped


def test_subject_is_sanitized_and_clipped():
    raw = "Hello\u202e\u0000 there\n\tfriend " + "x" * 300
    (r,) = run(FakeRead({"messages": [msg("m1", subject=raw)]})).records
    assert "\u202e" not in r["subject"] and "\u0000" not in r["subject"] and "\n" not in r["subject"]
    assert r["subject"].startswith("Hello there friend ") and len(r["subject"]) == 160


def test_work_lane_is_pointer_only():
    cfg = {**CFG, "connector_lane": "work"}
    (r,) = run(FakeRead({"messages": [msg("m1", subject="Resident incident follow-up")]}), cfg).records
    assert r["lane"] == "work" and r["pointer_only"] is True
    assert r["subject_hash"] == hashlib.sha256(b"resident incident follow-up").hexdigest()[:12]


def test_ref_is_hashed_and_account_scoped():
    a = run(FakeRead({"messages": [msg("m1")]})).records[0]["ref"]
    b = run(FakeRead({"messages": [msg("m1")]}), {**CFG, "account": "acct-synthetic-2"}).records[0]["ref"]
    assert a == ref_of("m1") and a != b and "m1" not in a


def test_sender_roles_from_address_and_category_labels():
    read = FakeRead({"messages": [
        msg("a", sender="no-reply@shop.example", subject="Can you rate us?"),
        msg("p", sender="Deals <deals@shop.example>", labels=("INBOX", "UNREAD", "CATEGORY_PROMOTIONS")),
        msg("f", sender="Group <group@forum.example>", labels=("INBOX", "UNREAD", "CATEGORY_FORUMS")),
        msg("n", sender=None)]})
    recs = {r["ref"]: r for r in run(read).records}
    assert recs[ref_of("a")]["sender_role"] == "automated" and recs[ref_of("a")]["needs_reply"] is False
    assert recs[ref_of("p")]["sender_role"] == "automated"
    assert recs[ref_of("f")]["sender_role"] == "list" and recs[ref_of("f")]["needs_reply"] is False
    assert recs[ref_of("n")]["sender_domain"] is None


def test_drafts_spam_trash_and_out_of_window_are_dropped():
    read = FakeRead({"messages": [
        msg("keep"), msg("draft", labels=("INBOX", "UNREAD", "DRAFT")), msg("spam", labels=("INBOX", "UNREAD", "SPAM")),
        msg("trash", labels=("INBOX", "UNREAD", "TRASH")), msg("old", hours_ago=30), msg("future", hours_ago=-2)]})
    res = run(read)
    assert [r["ref"] for r in res.records] == [ref_of("keep")] and res.coverage["n"] == 1


def test_limit_keeps_newest():
    read = FakeRead({"messages": [msg(f"m{i}", hours_ago=i) for i in range(1, 6)]})
    res = run(read, {**CFG, "limit": 2})
    assert {r["ref"] for r in res.records} == {ref_of("m1"), ref_of("m2")}


def test_empty_inbox_is_ok():
    assert run(FakeRead({"messages": []})).coverage == {"source": "mail", "ok": True, "error": None, "n": 0}
    assert run(FakeRead({"resultSizeEstimate": 0})).coverage["ok"] is True


# ---------- pagination ----------

def test_pagination_follows_tokens_and_dedupes():
    read = FakeRead({"messages": [msg("m1")], "nextPageToken": "tok-1"},
                    {"messages": [msg("m1"), msg("m2")], "nextPageToken": "tok-2"},
                    {"messages": [msg("m3")]})
    res = run(read)
    assert res.coverage["ok"] is True and res.coverage["n"] == 3
    assert [c["arguments"].get("page_token") for c in read.calls] == [None, "tok-1", "tok-2"]
    assert all(c["arguments"]["label_ids"] == ["INBOX", "UNREAD"] for c in read.calls)


def test_too_many_pages_is_partial_and_rejected():
    pages = [{"messages": [msg(f"m{i}")], "nextPageToken": f"tok-{i}"} for i in range(gmail.MAX_PAGES + 1)]
    read = FakeRead(*pages)
    res = run(read)
    assert res.records == [] and res.coverage == {"source": "mail", "ok": False, "error": "incomplete_pages", "n": 0}
    assert len(read.calls) == gmail.MAX_PAGES


def test_repeated_page_token_is_rejected():
    read = FakeRead({"messages": [msg("m1")], "nextPageToken": "same"},
                    {"messages": [msg("m2")], "nextPageToken": "same"})
    res = run(read)
    assert res.records == [] and res.coverage["error"] == "malformed"


# ---------- malformed / partial answers ----------

@pytest.mark.parametrize("answer", [
    None, [], "text", {"messages": "x"}, {"messages": [None]}, {"messages": [], "nextPageToken": 5},
    {"messages": [], "nextPageToken": ""}, {"nextPageToken": "t"},
    {"messages": [{**msg("m1"), "messageId": ""}]},
    {"messages": [{**msg("m1"), "messageId": 7}]},
    {"messages": [{k: v for k, v in msg("m1").items() if k != "labelIds"}]},
    {"messages": [{**msg("m1"), "labelIds": ["INBOX", 3]}]},
    {"messages": [msg("m1", labels=("INBOX",))]},                 # not UNREAD: server filter not honoured
    {"messages": [msg("m1", labels=("UNREAD",))]},                # not INBOX
    {"messages": [{k: v for k, v in msg("m1").items() if k != "messageTimestamp"}]},
    {"messages": [{**msg("m1"), "messageTimestamp": "2026-11-23T07:00:00"}]},   # naive
    {"messages": [{**msg("m1"), "messageTimestamp": "yesterday"}]},
    {"messages": [{**msg("m1"), "subject": 5}]},
    {"messages": [{**msg("m1"), "sender": ["x@y.example"]}]},
    {"messages": [msg("m1")], "error": "boom"},
    {"messages": [msg("m1")], "successful": False},
])
def test_malformed_answer_fails_closed(answer):
    res = run(FakeRead(answer))
    assert res.records == [] and res.coverage == {"source": "mail", "ok": False, "error": "malformed", "n": 0}


def test_malformed_second_page_drops_first_page():
    read = FakeRead({"messages": [msg("m1")], "nextPageToken": "t"}, {"messages": "broken"})
    res = run(read)
    assert res.records == [] and res.coverage["error"] == "malformed"


def test_internal_date_is_accepted_when_timestamp_absent():
    m = {k: v for k, v in msg("m1").items() if k != "messageTimestamp"}
    m["internalDate"] = str(int((to_utc(NOW) - timedelta(hours=2)).timestamp() * 1000))
    (r,) = run(FakeRead({"messages": [m]})).records
    assert r["received"] == "2026-11-23T07:00:00-05:00"


# ---------- config ----------

@pytest.mark.parametrize("change", [
    {"provider": "composio"}, {"provider": None}, {"account": ""}, {"account": "  "}, {"account": 5},
    {"connector_lane": "ignore"}, {"connector_lane": "Work"}, {"connector_lane": None},
    {"timeout_s": 0}, {"timeout_s": -1}, {"timeout_s": True}, {"timeout_s": "10"}, {"timeout_s": float("nan")},
    {"since_h": 0}, {"limit": 0}, {"limit": True},
])
def test_invalid_config_never_reads(change):
    read = FakeRead({"messages": [msg("m1")]})
    res = run(read, {**CFG, **change})
    assert read.calls == [] and res.coverage == {"source": "mail", "ok": False, "error": "config_invalid", "n": 0}


@pytest.mark.parametrize("missing", ["provider", "account", "connector_lane", "timeout_s"])
def test_missing_required_key_never_reads(missing):
    read = FakeRead({"messages": [msg("m1")]})
    res = run(read, {k: v for k, v in CFG.items() if k != missing})
    assert read.calls == [] and res.coverage["error"] == "config_invalid"


def test_firewall_refusal_never_reads():
    read = FakeRead({"messages": [msg("m1")]})
    res = run(read, {**CFG, firewall.KEY: {"admitted": True}})      # not a parse-time Admission
    assert read.calls == [] and res.coverage["error"] == "firewall_refused"


def test_naive_now_fails_closed():
    read = FakeRead({"messages": [msg("m1")]})
    res = gmail.collect(CFG, NOW.replace(tzinfo=None), read=read)
    assert res.coverage["ok"] is False and res.records == []


# ---------- transport failures and timeouts ----------

def test_transport_code_is_kept_when_content_free():
    res = run(FakeRead(base.CollectorError("connector_revoked")))
    assert res.coverage == {"source": "mail", "ok": False, "error": "connector_revoked", "n": 0}


def test_transport_error_content_never_reaches_coverage():
    res = run(FakeRead(base.CollectorError("denied for friend@pals.example")))
    assert res.coverage["error"] == "read_failed"
    res = run(FakeRead(RuntimeError("token sk-SECRET for friend@pals.example")))
    assert res.coverage["error"] == "RuntimeError"
    assert "SECRET" not in json.dumps(res) and "pals" not in json.dumps(res)


def test_deadline_spent_before_next_page_is_timeout(monkeypatch):
    clock = iter([100.0, 100.0, 111.0])
    monkeypatch.setattr(gmail.time, "monotonic", lambda: next(clock))
    read = FakeRead({"messages": [msg("m1")], "nextPageToken": "t"}, {"messages": [msg("m2")]})
    res = run(read)
    assert len(read.calls) == 1 and res.records == []
    assert res.coverage == {"source": "mail", "ok": False, "error": "timeout", "n": 0}


def test_remaining_seconds_are_passed_down(monkeypatch):
    clock = iter([100.0, 100.0, 104.0])
    monkeypatch.setattr(gmail.time, "monotonic", lambda: next(clock))
    read = FakeRead({"messages": [msg("m1")], "nextPageToken": "t"}, {"messages": [msg("m2")]})
    run(read)
    assert [c["timeout"] for c in read.calls] == [10.0, 6.0]

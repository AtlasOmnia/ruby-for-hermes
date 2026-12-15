"""Private inbox counts: ``private_inbox.reduce`` over ``connectors__gmail__FETCH_EMAILS``, ids only, counts only.

Everything is synthetic: ``read`` is an injected fake shaped like the hosted transport
(``read(tool, arguments, *, account, timeout) -> dict``). Nothing touches a provider, a profile or the network.
"""
from __future__ import annotations

import copy
from datetime import datetime

import pytest

from collector_helpers import NOW
from ruby import planning_firewall as firewall
from ruby.collectors import base, private_inbox

ACCOUNT = "acct-synthetic-1"
TOOL = "connectors__gmail__FETCH_EMAILS"
SECTION = {"accounts": {}, "unmapped_lane": "work", "since_h": 24, "limit": 200,
           "provider": "hermes", "account": ACCOUNT, "connector_lane": "personal", "timeout_s": 10}


def test_hosted_end_cursor_with_estimate():
    assert private_inbox._ids({"messages": [{"messageId": "x"}], "nextPageToken": "",
                               "resultSizeEstimate": 1}, ("UNREAD",)) == ({"x"}, None)


def ids(*names):
    return {"messages": [{"messageId": n, "threadId": f"t-{n}"} for n in names]}


class FakeRead:
    """Answers keyed by which count is asked (``UNREAD`` in label_ids -> unread pages, else starred pages)."""

    def __init__(self, unread=(), starred=()):
        self.pages = {"unread": list(unread), "starred": list(starred)}
        self.calls: list[dict] = []

    def __call__(self, tool, arguments, *, account, timeout):
        self.calls.append({"tool": tool, "arguments": copy.deepcopy(arguments), "account": account,
                           "timeout": timeout})
        kind = "unread" if "UNREAD" in arguments.get("label_ids", []) else "starred"
        queue = self.pages[kind]
        page = queue.pop(0) if queue else {"messages": []}
        if isinstance(page, BaseException):
            raise page
        return copy.deepcopy(page)


def run(read, section=SECTION, now=NOW):
    return private_inbox.reduce(section, now, read=read)


def code_of(read, section=SECTION, now=NOW):
    with pytest.raises(base.CollectorError) as info:
        run(read, section, now)
    assert info.value.__cause__ is None
    return info.value.code


# ---------- request shape ----------

def test_counts_and_exact_request_shape():
    read = FakeRead(unread=[ids("a", "b", "c")], starred=[ids("s1")])
    assert run(read) == {"unread": 3, "starred": 1}
    unread_call, starred_call = read.calls
    for call in read.calls:
        assert call["tool"] == TOOL and call["account"] == ACCOUNT
        assert 0 < call["timeout"] <= SECTION["timeout_s"]
        args = call["arguments"]
        assert args["ids_only"] is True and args["verbose"] is False and args["include_payload"] is False
        assert args["include_spam_trash"] is False and args["user_id"] == "me"
        assert args["max_results"] == private_inbox.PAGE_SIZE <= 500
        assert "page_token" not in args
        q = args["query"]
        for term in ("-in:drafts", "-is:draft", "-in:spam", "-in:trash"):
            assert term in q.split()
        # explicit whole-UTC-day window: cutoff 2026-11-22T14:00Z -> after its day; before the day after now
        assert "after:2026/11/22" in q.split() and "before:2026/11/24" in q.split()
        assert set(args) == {"query", "label_ids", "max_results", "verbose", "include_payload", "ids_only",
                             "include_spam_trash", "user_id"}
    assert unread_call["arguments"]["label_ids"] == ["INBOX", "UNREAD"]
    assert {"in:inbox", "is:unread"} <= set(unread_call["arguments"]["query"].split())
    assert starred_call["arguments"]["label_ids"] == ["STARRED"]
    assert "is:starred" in starred_call["arguments"]["query"].split()


def test_result_is_exactly_two_plain_ints():
    out = run(FakeRead())
    assert out == {"unread": 0, "starred": 0}
    assert set(out) == {"unread", "starred"} and all(type(v) is int for v in out.values())


def test_since_h_widens_window_deterministically():
    read = FakeRead()
    run(read, {**SECTION, "since_h": 72})
    q = read.calls[0]["arguments"]["query"].split()
    assert "after:2026/11/20" in q and "before:2026/11/24" in q
    read2 = FakeRead()
    run(read2, {**SECTION, "since_h": 72})
    assert read.calls[0]["arguments"] == read2.calls[0]["arguments"]


def test_subject_and_body_are_never_used():
    page = {"messages": [{"messageId": "a", "subject": "SECRET SUBJECT", "messageText": "SECRET BODY",
                          "preview": {"body": "SECRET"}, "payload": {"parts": []}}]}
    out = run(FakeRead(unread=[page]))
    assert out == {"unread": 1, "starred": 0}
    assert "SECRET" not in repr(out)


# ---------- paging ----------

def test_paging_dedupes_and_reads_every_page_through_read():
    read = FakeRead(unread=[{**ids("a", "b"), "nextPageToken": "p2"}, {**ids("b", "c"), "nextPageToken": "p3"},
                            ids("d")])
    assert run(read)["unread"] == 4
    unread_calls = [c for c in read.calls if "UNREAD" in c["arguments"]["label_ids"]]
    assert [c["arguments"].get("page_token") for c in unread_calls] == [None, "p2", "p3"]
    first = {k: v for k, v in unread_calls[1]["arguments"].items() if k != "page_token"}
    assert first == unread_calls[0]["arguments"]


def test_gmail_native_id_key_is_accepted():
    assert run(FakeRead(starred=[{"messages": [{"id": "x"}, {"id": "y"}]}]))["starred"] == 2


def test_still_paging_after_max_pages_is_rejected_not_guessed():
    pages = [{**ids(f"m{i}"), "nextPageToken": f"p{i}"} for i in range(private_inbox.MAX_PAGES)]
    read = FakeRead(unread=pages)
    assert code_of(read) == "incomplete_pages"
    assert len(read.calls) == private_inbox.MAX_PAGES


def test_repeated_page_token_is_malformed():
    read = FakeRead(unread=[{**ids("a"), "nextPageToken": "p"}, {**ids("b"), "nextPageToken": "p"}])
    assert code_of(read) == "malformed"


@pytest.mark.parametrize("page", [
    None, [], "x", {"error": "boom"}, {"successful": False, "messages": []},
    {"messages": None}, {"messages": {}}, {"messages": ["a"]}, {"messages": [{}]},
    {"messages": [{"messageId": ""}]}, {"messages": [{"messageId": 3}]}, {"messages": [{"messageId": " a"}]},
    {"messages": [{"messageId": "a", "id": "b"}]}, {"messages": [{"messageId": "x" * 300}]},
    {"nextPageToken": "p"}, {"messages": [], "nextPageToken": ""}, {"messages": [], "nextPageToken": 5},
    {"messages": [], "nextPageToken": "t" * 600},
    {"messages": [{"messageId": "a", "labelIds": "INBOX"}]},
    {"messages": [{"messageId": "a", "labelIds": ["INBOX", "UNREAD", "DRAFT"]}]},
    {"messages": [{"messageId": "a", "labelIds": ["INBOX", "UNREAD", "SPAM"]}]},
    {"messages": [{"messageId": "a", "labelIds": ["INBOX", "UNREAD", "TRASH"]}]},
    {"messages": [{"messageId": "a", "labelIds": ["INBOX"]}]},
])
def test_malformed_or_contradicting_page_fails_closed(page):
    assert code_of(FakeRead(unread=[page])) == "malformed"


def test_labels_when_present_must_match_the_asked_count():
    ok = {"messages": [{"messageId": "a", "labelIds": ["STARRED", "IMPORTANT"]}]}
    assert run(FakeRead(starred=[ok]))["starred"] == 1
    bad = {"messages": [{"messageId": "a", "labelIds": ["STARRED", "DRAFT"]}]}
    assert code_of(FakeRead(starred=[bad])) == "malformed"


def test_partial_first_count_is_never_returned():
    read = FakeRead(unread=[ids("a")], starred=[base.CollectorError("data_use_restricted")])
    assert code_of(read) == "data_use_restricted"


# ---------- transport errors ----------

def test_transport_code_passes_through_without_chain():
    with pytest.raises(base.CollectorError) as info:
        run(FakeRead(unread=[base.CollectorError("connection_required")]))
    assert info.value.code == "connection_required" and info.value.__cause__ is None
    assert info.value.__suppress_context__ is True


@pytest.mark.parametrize("exc", [base.CollectorError("Not A Code: secret@x"), base.CollectorError(None),
                                 RuntimeError("secret provider text"), ValueError("SECRET")])
def test_non_code_failures_become_read_failed_without_content(exc):
    with pytest.raises(base.CollectorError) as info:
        run(FakeRead(unread=[exc]))
    assert info.value.code == "read_failed" and info.value.__cause__ is None
    assert info.value.__suppress_context__ is True and "secret" not in str(info.value).casefold()


def test_timeout_budget_is_shared_and_exhaustion_fails(monkeypatch):
    clock = iter([100.0, 100.0, 200.0])
    monkeypatch.setattr(private_inbox.time, "monotonic", lambda: next(clock))
    read = FakeRead(unread=[{**ids("a"), "nextPageToken": "p"}])
    assert code_of(read) == "timeout" and len(read.calls) == 1


# ---------- config / gates (fail closed before any read) ----------

@pytest.mark.parametrize("section", [
    None, [], {}, {**SECTION, "provider": "almanac"}, {**SECTION, "account": ""}, {**SECTION, "account": "  "},
    {**SECTION, "account": 5}, {**SECTION, "connector_lane": "ignore"}, {**SECTION, "timeout_s": 0},
    {**SECTION, "timeout_s": True}, {**SECTION, "timeout_s": float("nan")}, {**SECTION, "timeout_s": "10"},
    {**SECTION, "since_h": 0}, {**SECTION, "since_h": True}, {**SECTION, "since_h": float("inf")},
    {**SECTION, "since_h": private_inbox.MAX_SINCE_H + 1},
])
def test_invalid_section_never_reads(section):
    read = FakeRead()
    assert code_of(read, section) == "config_invalid" and read.calls == []


def test_firewall_refusal_never_reads():
    read = FakeRead()
    assert code_of(read, {**SECTION, firewall.KEY: {"admitted": True}}) == "firewall_refused"
    assert read.calls == []


@pytest.mark.parametrize("now", [datetime(2026, 11, 23, 9, 0), "2026-11-23", None])
def test_naive_or_bad_now_never_reads(now):
    read = FakeRead()
    assert code_of(read, now=now) == "config_invalid" and read.calls == []


def test_read_must_be_callable():
    with pytest.raises(base.CollectorError) as info:
        private_inbox.reduce(SECTION, NOW, read=None)
    assert info.value.code == "config_invalid"


def test_section_is_not_mutated():
    section = copy.deepcopy(SECTION)
    run(FakeRead(unread=[ids("a")]), section)
    assert section == SECTION


def test_no_raw_read_surface_is_exported():
    public = {n for n in dir(private_inbox) if not n.startswith("_")}
    assert "reduce" in public
    assert not {"read", "fetch", "collect", "messages", "ids"} & public

"""Proactive Gmail signals (``ruby.google_mail.signals``): bounded integers from ID-only filtered Gmail queries.

Everything is synthetic: the installed host dispatch (``hosted_read._host_dispatch``) is replaced by a fake Gmail that
answers ``connectors__gmail__FETCH_EMAILS`` list calls from an in-memory mailbox of made-up ids, shaped like the live
ids-only answer (``messageId`` / ``threadId`` items, terminal ``nextPageToken`` ``""`` plus ``resultSizeEstimate``).
No network, provider, account, credential or real profile is touched. Every page still passes the protected
``hosted_read._CountRead`` handle, so its data-use policy (exactly empty or ``{"no_training"}``), account binding,
page cap and deadline apply.
"""
from __future__ import annotations

import copy
import inspect
import json
import re
import time
from datetime import datetime

import pytest

from collector_helpers import NOW
from ruby import google_mail
from ruby import planning_firewall as firewall
from ruby.collectors import base, hosted_read
from ruby.collectors import config as ccfg
from ruby.collectors.base import CollectorError

GMAIL = "connectors__gmail__FETCH_EMAILS"
ACCOUNT = "synth-mail"
SECRET = "SYNTH-SECRET-4be1"
NT = frozenset({"no_training"})
KEYS = {"unread", "important", "reply", "urgent"}
EXCLUDE = ("-in:drafts", "-is:draft", "-in:spam", "-in:trash")

# Which fake flag a query asks for, by the Gmail search operator it carries (one independent flag per query).
MARKERS = (
    ("starred", lambda q: "is:starred" in q),
    ("important", lambda q: "is:important" in q),
    ("direct", lambda q: "to:me" in q),
    ("primary", lambda q: "category:primary" in q),
    ("automated", lambda q: "category:promotions" in q and "category:updates" in q),
    ("deadline", lambda q: "subject:" in q and "urgent" in q and "deadline" in q),
    ("ask", lambda q: "subject:" in q and "question" in q and "let me know" in q),
)

# A synthetic mailbox: (message id, flags). ``read`` messages are not unread and must never count.
MAILBOX = [
    ("m01", {"starred"}),                                       # important (explicit star)
    ("m02", {"important", "direct", "primary", "ask"}),         # important, reply (human + ask)
    ("m03", {"important", "automated", "deadline"}),            # nothing: automated priority is not trusted
    ("m04", {"direct", "primary", "deadline"}),                 # urgent (human + deadline), no reply evidence
    ("m05", {"direct", "primary"}),                             # nothing: human but no evidence of a needed reply
    ("m06", {"starred", "automated", "deadline"}),              # important + urgent (star overrides automation)
    ("m07", {"direct", "primary", "automated", "ask"}),         # nothing: automated is not human
    ("m08", {"starred", "direct", "primary"}),                  # important, reply (star as reply evidence)
    ("m09", {"deadline"}),                                      # nothing: deadline words alone are not urgent
    ("m10", {"important", "deadline"}),                         # important + urgent
    ("r01", {"read", "starred", "important", "direct", "primary", "ask", "deadline"}),
]
EXPECTED = {"unread": 10, "important": 5, "reply": 2, "urgent": 3}


def section(**over) -> dict:
    sec = {"provider": "hermes", "account": ACCOUNT, "connector_lane": "personal", "timeout_s": 20}
    sec.update(over)
    return sec


def flags_of(query: str) -> list:
    return [name for name, hit in MARKERS if hit(query)]


class FakeGmail:
    """Answers ids-only list calls from ``mailbox``; records every call. ``page_size`` overrides ``max_results``."""

    def __init__(self, mailbox, *, page_size=None, data_use=NT, account=ACCOUNT, extra=None, threads=None):
        self.mailbox = mailbox
        self.page_size = page_size
        self.data_use = data_use
        self.account = account
        self.extra = extra or {}          # flag name -> extra ids the provider (racily) lists for that query
        self.threads = threads or {}
        self.calls = []
        self.override = {}                # call index -> raw page dict (or exception / (raw, data_use))

    def ids(self, query: str) -> list:
        asked = flags_of(query)
        assert len(asked) <= 1, "each query carries one independent flag"
        out = []
        for mid, fl in self.mailbox:
            if "is:unread" in query and "read" in fl:
                continue
            if asked and asked[0] not in fl:
                continue
            out.append(mid)
        if asked:
            out += self.extra.get(asked[0], [])
        return out

    def __call__(self, tool, args):
        index = len(self.calls)
        self.calls.append((tool, copy.deepcopy(args)))
        if index in self.override:
            answer = self.override[index]
            if isinstance(answer, BaseException):
                raise answer
            if isinstance(answer, tuple):
                return answer
            return json.dumps({"response": answer, "account": self.account}), self.data_use
        ids = self.ids(args["query"])
        size = self.page_size or args["max_results"]
        start = int(args.get("page_token", "tok-0").removeprefix("tok-"))
        chunk = ids[start:start + size]
        nxt = start + size
        page = {"messages": [{"messageId": m, "threadId": self.threads.get(m, f"t-{m}")} for m in chunk],
                "nextPageToken": f"tok-{nxt}" if nxt < len(ids) else "", "resultSizeEstimate": len(ids)}
        return json.dumps({"response": page, "account": self.account}), self.data_use


@pytest.fixture
def bound(monkeypatch, tmp_path):
    """An explicit isolated profile: HERMES_HOME under tmp and Ruby's data dir as its workspace."""
    home = tmp_path / "profiles" / "ruby"
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setenv("RUBY_DATA", str(home / "workspace"))
    return home


@pytest.fixture
def gmail(bound, monkeypatch):
    fake = FakeGmail(MAILBOX)
    monkeypatch.setattr(hosted_read, "_host_dispatch", fake)
    return fake


def use(monkeypatch, fake):
    monkeypatch.setattr(hosted_read, "_host_dispatch", fake)
    return fake


def code_of(fn) -> CollectorError:
    with pytest.raises(CollectorError) as info:
        fn()
    exc = info.value
    assert type(exc) is CollectorError
    assert str(exc) == exc.code and exc.args == (exc.code,)
    assert re.fullmatch(r"[a-z][a-z0-9_]{0,39}", exc.code)
    assert exc.__cause__ is None and exc.__context__ is None      # no provider text on the chain
    assert SECRET not in repr(exc) and ACCOUNT not in repr(exc)
    return exc


# ---------------------------------------------------------------- happy path and request shape

def test_signals_from_independent_id_only_flags(gmail, capfd, caplog):
    sec = section()
    before = copy.deepcopy(sec)
    out = google_mail.signals(sec, NOW)
    assert out == EXPECTED
    assert type(out) is dict and set(out) == KEYS and all(type(v) is int for v in out.values())
    assert sec == before                                            # section never mutated
    assert capfd.readouterr() == ("", "")                           # nothing printed
    assert caplog.records == []                                     # nothing logged


def test_every_request_is_ids_only_unread_inbox_with_exclusions_and_window(gmail):
    google_mail.signals(section(), NOW)
    assert gmail.calls and all(tool == GMAIL for tool, _ in gmail.calls)
    queries = []
    for _, args in gmail.calls:
        assert args["connector_alias"] == ACCOUNT
        assert args["ids_only"] is True and args["verbose"] is False and args["include_payload"] is False
        assert args["include_spam_trash"] is False and args["user_id"] == "me"
        assert 0 < args["max_results"] <= 500
        assert {"INBOX", "UNREAD"} <= set(args["label_ids"])
        q = args["query"]
        assert "in:inbox" in q and "is:unread" in q
        assert all(term in q for term in EXCLUDE)
        # NOW = 2026-11-23 09:00 ET = 14:00 UTC; default window 24 h, whole UTC days, before: exclusive.
        assert "after:2026/11/22" in q and "before:2026/11/24" in q
        assert set(args) <= {"query", "label_ids", "max_results", "verbose", "include_payload", "ids_only",
                             "include_spam_trash", "user_id", "page_token", "connector_alias"}
        queries.append(q)
    asked = sorted(f for q in queries for f in flags_of(q))
    assert asked == sorted(name for name, _ in MARKERS)             # each flag asked once, independently
    assert sum(1 for q in queries if not flags_of(q)) == 1          # plus the one base unread query
    assert len(set(queries)) == len(queries)


def test_explicit_window_is_honoured(gmail):
    google_mail.signals(section(since_h=72), NOW)
    assert all("after:2026/11/20" in a["query"] and "before:2026/11/24" in a["query"] for _, a in gmail.calls)


def test_no_unread_reads_one_page_and_returns_zeros(bound, monkeypatch):
    fake = use(monkeypatch, FakeGmail([("r01", {"read", "starred", "important"})]))
    assert google_mail.signals(section(), NOW) == {"unread": 0, "important": 0, "reply": 0, "urgent": 0}
    assert len(fake.calls) == 1


def test_empty_page_without_messages_key(bound, monkeypatch):
    fake = use(monkeypatch, FakeGmail(MAILBOX))
    fake.override[0] = {"resultSizeEstimate": 0}
    assert google_mail.signals(section(), NOW) == {"unread": 0, "important": 0, "reply": 0, "urgent": 0}


def test_empty_data_use_set_is_accepted_too(bound, monkeypatch):
    use(monkeypatch, FakeGmail(MAILBOX, data_use=frozenset()))
    assert google_mail.signals(section(), NOW) == EXPECTED


def test_parsed_config_section_with_admitted_firewall_stamp(gmail):
    cfg = ccfg.parse({"mail": {"provider": "hermes", "account": ACCOUNT, "connector_lane": "work"},
                      "firewall": {"environment": "production"}})
    sec = dict(cfg["mail"], timeout_s=20)
    assert firewall.admitted(sec)
    assert google_mail.signals(sec, NOW) == EXPECTED


# ---------------------------------------------------------------- evidence semantics

def test_no_reply_or_urgency_without_evidence(bound, monkeypatch):
    box = [("h1", {"direct", "primary"}), ("h2", {"direct", "primary"}), ("i1", {"important"}),
           ("a1", {"automated", "ask", "deadline", "important"}), ("d1", {"deadline"}), ("k1", {"ask"})]
    use(monkeypatch, FakeGmail(box))
    assert google_mail.signals(section(), NOW) == {"unread": 6, "important": 1, "reply": 0, "urgent": 0}


def test_ask_needs_a_direct_primary_human(bound, monkeypatch):
    box = [("x1", {"direct", "ask"}), ("x2", {"primary", "ask"}), ("x3", {"direct", "primary", "ask"})]
    use(monkeypatch, FakeGmail(box))
    assert google_mail.signals(section(), NOW)["reply"] == 1


def test_flag_ids_outside_the_unread_set_never_count(bound, monkeypatch):
    # A message listed by a flag query but not by the unread query (arrived or was read between queries).
    extra = {name: ["ghost-1", "ghost-2"] for name, _ in MARKERS}
    use(monkeypatch, FakeGmail([("m1", {"direct", "primary"})], extra=extra))
    out = google_mail.signals(section(), NOW)
    assert out == {"unread": 1, "important": 0, "reply": 0, "urgent": 0}
    assert all(out[k] <= out["unread"] for k in KEYS)


def test_counts_saturate_at_500_and_stay_within_unread(bound, monkeypatch):
    box = [(f"s{i:04d}", {"starred", "direct", "primary", "ask", "deadline"}) for i in range(620)]
    fake = use(monkeypatch, FakeGmail(box))
    assert google_mail.signals(section(), NOW) == {"unread": 500, "important": 500, "reply": 500, "urgent": 500}
    assert any(a.get("page_token") == "tok-500" for _, a in fake.calls)    # second page asked, not guessed


def test_pagination_is_followed_to_the_terminal_empty_token(bound, monkeypatch):
    fake = use(monkeypatch, FakeGmail(MAILBOX, page_size=4))
    assert google_mail.signals(section(), NOW) == EXPECTED
    base_calls = [a for _, a in fake.calls if not flags_of(a["query"])]
    assert [a.get("page_token") for a in base_calls] == [None, "tok-4", "tok-8"]


# ---------------------------------------------------------------- fail closed

def test_query_still_paging_after_the_page_bound_is_incomplete(bound, monkeypatch):
    use(monkeypatch, FakeGmail([(f"p{i}", set()) for i in range(google_mail.MAX_PAGES + 1)], page_size=1))
    assert code_of(lambda: google_mail.signals(section(), NOW)).code == "incomplete_pages"


def test_whole_read_is_bounded_by_the_protected_page_cap(bound, monkeypatch):
    box = [(f"c{i}", {"starred", "important", "direct", "primary", "automated", "deadline", "ask"})
           for i in range(3)]
    fake = use(monkeypatch, FakeGmail(box, page_size=1))
    assert code_of(lambda: google_mail.signals(section(), NOW)).code == "too_many_pages"
    assert len(fake.calls) == hosted_read.COUNT_MAX_PAGES


def test_hosted_display_link_is_discarded():
    threads = {}
    page = {"messages": [{"messageId": "x", "threadId": "y", "display_url": "https://invalid.example/private"}]}
    assert google_mail._page(page, (), threads) == ({"x"}, None)
    assert threads == {"x": "y"}
    empty = {"messages": [], "resultSizeEstimate": 0, "nextPageToken": "", "composio_execution_message": "unused"}
    assert google_mail._page(empty, (), {}) == (set(), None)


def test_repeated_page_token_is_malformed(bound, monkeypatch):
    fake = use(monkeypatch, FakeGmail(MAILBOX))
    fake.override[0] = {"messages": [{"messageId": "m01", "threadId": "t-m01"}], "nextPageToken": "same"}
    fake.override[1] = {"messages": [{"messageId": "m02", "threadId": "t-m02"}], "nextPageToken": "same"}
    assert code_of(lambda: google_mail.signals(section(), NOW)).code == "malformed"


@pytest.mark.parametrize("data_use", [frozenset({"zero_retention"}), frozenset({"no_training", "zero_retention"}),
                                      frozenset({"NO_TRAINING"}), frozenset({"unknown"})])
def test_restricted_page_fails_closed_and_stops_reading(bound, monkeypatch, data_use):
    fake = use(monkeypatch, FakeGmail(MAILBOX))
    fake.override[2] = (json.dumps({"response": {"messages": [], "resultSizeEstimate": 0}, "account": ACCOUNT}),
                        data_use)
    assert code_of(lambda: google_mail.signals(section(), NOW)).code == "data_use_restricted"
    assert len(fake.calls) == 3


@pytest.mark.parametrize("data_use", [None, set(), ["no_training"], "no_training"])
def test_untyped_enforcement_fails_closed(bound, monkeypatch, data_use):
    use(monkeypatch, FakeGmail(MAILBOX, data_use=data_use))
    assert code_of(lambda: google_mail.signals(section(), NOW)).code == "data_use_unenforced"


def test_result_for_another_account_is_refused(bound, monkeypatch):
    use(monkeypatch, FakeGmail(MAILBOX, account="synth-other"))
    assert code_of(lambda: google_mail.signals(section(), NOW)).code == "account_mismatch"


def test_host_exception_text_never_leaves(bound, monkeypatch):
    fake = use(monkeypatch, FakeGmail(MAILBOX))
    fake.override[1] = RuntimeError(SECRET)
    assert code_of(lambda: google_mail.signals(section(), NOW)).code == "dispatch_failed"


def test_provider_error_is_a_fixed_code(bound, monkeypatch):
    fake = use(monkeypatch, FakeGmail(MAILBOX))
    fake.override[0] = (json.dumps({"error": {"code": "CONNECTION_EXPIRED", "message": SECRET}}), NT)
    assert code_of(lambda: google_mail.signals(section(), NOW)).code == "connection_expired"


@pytest.mark.parametrize("page", [
    [],                                                                              # not a dict
    {"messages": "m01"},                                                             # messages not a list
    {"messages": [["m01"]]},                                                         # item not a dict
    {"messages": [{"threadId": "t"}]},                                               # no id
    {"messages": [{"messageId": ""}]},                                               # empty id
    {"messages": [{"messageId": " m01"}]},                                           # padded id
    {"messages": [{"messageId": 7}]},                                                # non-string id
    {"messages": [{"messageId": "m\x0001"}]},                                        # unprintable id
    {"messages": [{"messageId": "m" * 300}]},                                        # oversized id
    {"messages": [{"messageId": "a", "id": "b"}]},                                   # conflicting ids
    {"messages": [{"messageId": "m01", "threadId": 3}]},                             # bad thread id
    {"messages": [{"messageId": "m01", "subject": SECRET}]},                         # content beyond ids
    {"messages": [{"messageId": "m01", "snippet": SECRET}]},
    {"messages": [{"messageId": "m01", "labelIds": ["INBOX", "UNREAD", "DRAFT"]}]},  # a draft
    {"messages": [{"messageId": "m01", "labelIds": ["INBOX", "UNREAD", "SPAM"]}]},
    {"messages": [{"messageId": "m01", "labelIds": ["INBOX"]}]},                     # not unread
    {"messages": [{"messageId": "m01", "labelIds": "INBOX"}]},
    {"messages": [], "nextPageToken": 5},                                            # bad token
    {"messages": [], "nextPageToken": "x" * 600},
    {"messages": [], "nextPageToken": ""},                                           # "" without an estimate
    {"messages": [], "nextPageToken": "", "resultSizeEstimate": -1},
    {"messages": [], "nextPageToken": "", "resultSizeEstimate": True},
    {"nextPageToken": "more"},                                                       # paging with no list
    {"messages": [], "resultSizeEstimate": 0, "raw": SECRET},                        # unexpected page field
    {"messages": [{"messageId": f"o{i}"} for i in range(501)]},                      # over the asked page size
])
def test_malformed_pages_reject_the_whole_answer(bound, monkeypatch, page):
    fake = use(monkeypatch, FakeGmail(MAILBOX))
    fake.override[0] = page
    expected = "malformed" if isinstance(page, dict) else "malformed_response"   # non-dicts stop in hosted_read
    assert code_of(lambda: google_mail.signals(section(), NOW)).code == expected


def test_flag_query_label_contradiction_is_malformed(bound, monkeypatch):
    fake = use(monkeypatch, FakeGmail(MAILBOX))
    google_mail.signals(section(), NOW)
    starred = next(i for i, (_, a) in enumerate(fake.calls) if flags_of(a["query"]) == ["starred"])
    fake2 = use(monkeypatch, FakeGmail(MAILBOX))
    fake2.override[starred] = {"messages": [{"messageId": "m01", "labelIds": ["INBOX", "UNREAD"]}],
                               "nextPageToken": "", "resultSizeEstimate": 1}
    assert code_of(lambda: google_mail.signals(section(), NOW)).code == "malformed"


def test_labels_consistent_with_the_query_are_accepted(bound, monkeypatch):
    fake = use(monkeypatch, FakeGmail(MAILBOX))
    fake.override[0] = {"messages": [{"messageId": "m01", "threadId": "t-m01",
                                      "labelIds": ["INBOX", "UNREAD", "STARRED"]}],
                        "nextPageToken": "", "resultSizeEstimate": 1}
    assert google_mail.signals(section(), NOW) == {"unread": 1, "important": 1, "reply": 0, "urgent": 0}


def test_thread_disagreement_between_queries_is_malformed(bound, monkeypatch):
    fake = use(monkeypatch, FakeGmail(MAILBOX))
    google_mail.signals(section(), NOW)
    starred = next(i for i, (_, a) in enumerate(fake.calls) if flags_of(a["query"]) == ["starred"])
    fake2 = use(monkeypatch, FakeGmail(MAILBOX))
    fake2.override[starred] = {"messages": [{"messageId": "m01", "threadId": "t-other"}],
                               "nextPageToken": "", "resultSizeEstimate": 1}
    assert code_of(lambda: google_mail.signals(section(), NOW)).code == "malformed"


def test_whole_read_is_bounded_by_the_section_timeout(bound, monkeypatch):
    def slow(tool, args):
        time.sleep(0.3)
        return json.dumps({"response": {"messages": [{"messageId": "m01"}], "nextPageToken": "",
                                        "resultSizeEstimate": 1}, "account": ACCOUNT}), NT
    monkeypatch.setattr(hosted_read, "_host_dispatch", slow)
    started = time.monotonic()
    assert code_of(lambda: google_mail.signals(section(timeout_s=0.5), NOW)).code == "timeout"
    assert time.monotonic() - started < 3


# ---------------------------------------------------------------- refused before any read

def refused(monkeypatch, sec, now=NOW) -> str:
    fake = use(monkeypatch, FakeGmail(MAILBOX))
    code = code_of(lambda: google_mail.signals(sec, now)).code
    assert fake.calls == []
    return code


@pytest.mark.parametrize("sec", [
    None, [], "mail",
    section(provider="gmail"), section(provider=None),
    section(account=None), section(account=""), section(account="Synth Mail"), section(account="-x"),
    section(account="a" * 33), section(account="synth_mail"),
    section(connector_lane=None), section(connector_lane="home"), section(connector_lane="Work"),
    section(timeout_s=0), section(timeout_s=-1), section(timeout_s=True), section(timeout_s="20"),
    section(timeout_s=float("nan")), section(timeout_s=10_000),
    section(enabled=False),
    section(since_h=0), section(since_h=-3), section(since_h=True), section(since_h="24"),
    section(since_h=float("inf")), section(since_h=24 * 8),
])
def test_invalid_sections_are_refused_before_reading(bound, monkeypatch, sec):
    assert refused(monkeypatch, sec) == "config_invalid"


def test_missing_lane_is_refused_not_defaulted(bound, monkeypatch):
    sec = section()
    del sec["connector_lane"]
    assert refused(monkeypatch, sec) == "config_invalid"


@pytest.mark.parametrize("now", [None, "2026-11-23T09:00:00-05:00", datetime(2026, 11, 23, 9, 0)])
def test_now_must_be_aware(bound, monkeypatch, now):
    assert refused(monkeypatch, section(), now) == "config_invalid"


@pytest.mark.parametrize("stamp", ["forged", None, {"admitted": True}])
def test_firewall_refused_section_is_never_read(bound, monkeypatch, stamp):
    assert refused(monkeypatch, dict(section(), **{firewall.KEY: stamp})) == "firewall_refused"


def test_unbound_profile_is_refused(bound, monkeypatch):
    monkeypatch.delenv("HERMES_HOME")
    assert refused(monkeypatch, section()) == "profile_unbound"


def test_profile_of_another_data_dir_is_refused(bound, monkeypatch, tmp_path):
    monkeypatch.setenv("RUBY_DATA", str(tmp_path / "elsewhere"))
    assert refused(monkeypatch, section()) == "profile_mismatch"


# ---------------------------------------------------------------- surface

def test_no_generic_read_surface_and_no_injected_transport():
    assert list(inspect.signature(google_mail.signals).parameters) == ["section", "now"]
    src = inspect.getsource(google_mail)
    assert "hosted_read.read(" not in src and "hosted_read.google_counts" not in src
    assert "_CountRead(" in src and "base.admit(" in src
    assert "_count_section(" in src and "_profile(" in src
    for banned in ("import logging", "print(", "open(", "subprocess", "socket", "urllib", "requests"):
        assert banned not in src
    public = {n for n in vars(google_mail) if not n.startswith("_") and callable(getattr(google_mail, n))}
    assert "signals" in public and not public & {"read", "fetch", "query", "messages", "list_ids"}


def test_queries_are_fixed_constants(gmail):
    google_mail.signals(section(), NOW)
    first = [a["query"] for _, a in gmail.calls]
    gmail.calls.clear()
    google_mail.signals(section(since_h=24.0), NOW)
    assert [a["query"] for _, a in gmail.calls] == first
    assert all(ACCOUNT not in q and "synth" not in q for q in first)
    assert all(re.fullmatch(r"[A-Za-z0-9:/()\" -]+", q) for q in first)    # fixed operator text, no ids or tokens


def test_output_is_a_fresh_plain_dict(gmail):
    a = google_mail.signals(section(), NOW)
    b = google_mail.signals(section(), NOW)
    assert a == b and a is not b
    a["unread"] = 99
    assert google_mail.signals(section(), NOW) == EXPECTED


def test_collector_error_is_the_base_class():
    assert google_mail.base.CollectorError is base.CollectorError

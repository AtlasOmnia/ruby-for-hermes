"""Protected Google counts (``ruby.collectors.hosted_read.google_counts``).

The private reducers (``ruby.collectors.private_inbox`` / ``private_agenda``) are not in this tree: every test injects a
stub module through ``sys.modules``. The host dispatch is replaced with a synthetic fake; no network, no account, no
real profile. Each page's data-use policy must be exactly empty or ``{"no_training"}``; everything else fails closed
with a fixed code, even when the reducer swallows the error.
"""
from __future__ import annotations

import copy
import json
import sys
import threading
import time
import types
from datetime import datetime

import pytest

from collector_helpers import NOW
from ruby import planning_firewall as firewall
from ruby.collectors import config as ccfg
from ruby.collectors import hosted_read
from ruby.collectors.base import CollectorError

GMAIL = "connectors__gmail__FETCH_EMAILS"
CAL = "connectors__googlecalendar__EVENTS_LIST"
TASKS = "connectors__todoist_mcp__FIND_TASKS"
ACCOUNT = "synth-work"
SECRET = "SYNTH-SECRET-91c2"
PAGE = {"messages": [{"messageId": "synth-m1", "labelIds": ["INBOX", "UNREAD"]}], "marker": "SYNTH-PAYLOAD-5d7e"}
INBOX = "ruby.collectors.private_inbox"
AGENDA = "ruby.collectors.private_agenda"
NT = frozenset({"no_training"})


def ok(data=None, account=ACCOUNT) -> str:
    return json.dumps({"response": PAGE if data is None else data, "account": account})


def section(**over) -> dict:
    sec = {"provider": "hermes", "account": ACCOUNT, "connector_lane": "personal", "timeout_s": 5}
    sec.update(over)
    return sec


@pytest.fixture
def host(monkeypatch, tmp_path):
    """Bound profile + fake host dispatch answering a queue of ``(raw, data_use)`` pages (last one repeats)."""
    home = tmp_path / "profiles" / "ruby"
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setenv("RUBY_DATA", str(home / "workspace"))
    state = {"calls": [], "pages": [(ok(), frozenset())]}

    def dispatch(tool, args):
        state["calls"].append((tool, args))
        pages = state["pages"]
        answer = pages.pop(0) if len(pages) > 1 else pages[0]
        if isinstance(answer, BaseException):
            raise answer
        return answer

    monkeypatch.setattr(hosted_read, "_host_dispatch", dispatch)
    return state


def install(monkeypatch, name, reduce):
    """Inject a stub reducer module (the real siblings are not present in this tree)."""
    mod = types.ModuleType(name)
    mod.reduce = reduce
    monkeypatch.setitem(sys.modules, name, mod)
    return mod


def paging_reducer(seen, pages=2, tool=GMAIL, out=None, swallow=False):
    def reduce(sec, now, *, read):
        seen.append({"section": sec, "now": now, "read": read, "docs": []})
        for i in range(pages):
            args = {"query": "in:inbox -in:drafts -is:draft", "max_results": 10}
            if i:
                args["page_token"] = f"p{i}"
            try:
                seen[-1]["docs"].append(read(tool, args, account=sec["account"], timeout=sec["timeout_s"]))
            except CollectorError as exc:
                if not swallow:
                    raise
                seen[-1]["swallowed"] = exc.code
        return {"unread": 3, "starred": 1} if out is None else out
    return reduce


def code_of(fn) -> CollectorError:
    with pytest.raises(CollectorError) as info:
        fn()
    exc = info.value
    assert str(exc) == exc.code and exc.args == (exc.code,)
    assert exc.__cause__ is None and exc.__context__ is None   # no provider / reducer text on the chain
    assert SECRET not in repr(exc) and ACCOUNT not in repr(exc)
    return exc


# ---------------------------------------------------------------- happy paths

def test_inbox_counts_through_policed_pages(host, monkeypatch, capfd, caplog):
    seen = []
    install(monkeypatch, INBOX, paging_reducer(seen))
    host["pages"] = [(ok(), frozenset()), (ok(), NT)]
    sec = section()
    before = copy.deepcopy(sec)
    assert hosted_read.google_counts("mail", sec, NOW) == {"unread": 3, "starred": 1}
    assert [t for t, _ in host["calls"]] == [GMAIL, GMAIL]
    assert all(a["connector_alias"] == ACCOUNT for _, a in host["calls"])
    assert seen[0]["docs"] == [PAGE, PAGE] and seen[0]["now"] is NOW
    assert seen[0]["read"] is not hosted_read.read
    assert sec == before and seen[0]["section"] is not sec          # reducer gets a detached copy
    assert capfd.readouterr() == ("", "")
    assert caplog.records == []


def test_agenda_counts_allow_no_next_event(host, monkeypatch):
    def reduce(sec, now, *, read):
        read(CAL, {"calendarId": "primary", "singleEvents": True}, account=sec["account"], timeout=2)
        return {"busy": 0, "next_minutes": -1}
    install(monkeypatch, AGENDA, reduce)
    host["pages"] = [(ok({"kind": "calendar#events", "items": []}), NT)]
    assert hosted_read.google_counts("calendar", section(), NOW) == {"busy": 0, "next_minutes": -1}
    assert [t for t, _ in host["calls"]] == [CAL]


def test_parsed_config_section_with_admitted_firewall_stamp_is_accepted(host, monkeypatch):
    cfg = ccfg.parse({"mail": {"provider": "hermes", "account": ACCOUNT, "connector_lane": "work"},
                      "firewall": {"environment": "production"}})
    sec = dict(cfg["mail"], timeout_s=5)
    assert firewall.admitted(sec)
    install(monkeypatch, INBOX, paging_reducer([], pages=1))
    assert hosted_read.google_counts("mail", sec, NOW) == {"unread": 3, "starred": 1}


# ---------------------------------------------------------------- data-use policy, page by page

@pytest.mark.parametrize("bad", [frozenset({"zero_retention"}), frozenset({"no_training", "zero_retention"}),
                                 frozenset({"unknown_rule"}), frozenset({"NO_TRAINING"}), frozenset({""}),
                                 frozenset({"no_training", "x"})])
@pytest.mark.parametrize("swallow", [False, True])
def test_any_page_outside_no_training_fails_closed(host, monkeypatch, bad, swallow):
    seen = []
    install(monkeypatch, INBOX, paging_reducer(seen, pages=3, swallow=swallow))
    host["pages"] = [(ok(), NT), (ok(), bad), (ok(), frozenset())]
    assert code_of(lambda: hosted_read.google_counts("mail", section(), NOW)).code == "data_use_restricted"
    assert len(seen[0]["docs"]) == 1                       # the restricted page's data never reached the reducer
    assert len(host["calls"]) == 2                         # and nothing is read after the refused page
    if swallow:
        assert seen[0]["swallowed"] == "data_use_restricted"


@pytest.mark.parametrize("bad", [None, set(), ["no_training"], ("no_training",), "no_training",
                                 frozenset({1}), {"no_training": True}])
def test_missing_or_untyped_enforcement_fails_closed(host, monkeypatch, bad):
    install(monkeypatch, INBOX, paging_reducer([], pages=1, swallow=True))
    host["pages"] = [(ok(), bad)]
    assert code_of(lambda: hosted_read.google_counts("mail", section(), NOW)).code == "data_use_unenforced"


def test_host_without_data_use_collector_is_never_dispatched(monkeypatch, tmp_path):
    home = tmp_path / "profiles" / "ruby"
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setenv("RUBY_DATA", str(home / "workspace"))
    handled = []
    monkeypatch.setattr(hosted_read, "_host", lambda: (lambda *a, **k: handled.append(a) or ok(), None))
    install(monkeypatch, INBOX, paging_reducer([], pages=1))
    assert code_of(lambda: hosted_read.google_counts("mail", section(), NOW)).code == "data_use_unenforced"
    assert code_of(lambda: hosted_read.read(GMAIL, {}, account=ACCOUNT, timeout=5)).code == "data_use_unenforced"
    assert handled == []


def test_read_stays_strict_after_a_no_training_count(host, monkeypatch):
    """google_counts accepts ``no_training`` only inside itself; it never clears the flag or relaxes ``read``."""
    install(monkeypatch, INBOX, paging_reducer([], pages=1))
    host["pages"] = [(ok(), NT)]
    assert hosted_read.google_counts("mail", section(), NOW) == {"unread": 3, "starred": 1}
    assert code_of(lambda: hosted_read.read(GMAIL, {}, account=ACCOUNT, timeout=5)).code == "data_use_restricted"
    with pytest.raises(CollectorError):
        hosted_read._unwrap(ok(), NT, ACCOUNT)


def test_data_use_flags_are_not_mutated(host, monkeypatch):
    flags = {"no_training"}
    install(monkeypatch, INBOX, paging_reducer([], pages=1))
    host["pages"] = [(ok(), frozenset(flags))]
    seen_flag = host["pages"][0][1]
    hosted_read.google_counts("mail", section(), NOW)
    assert seen_flag == NT and flags == {"no_training"}


# ---------------------------------------------------------------- exact tools, account, arguments, page bound

@pytest.mark.parametrize("source, tool", [("mail", CAL), ("mail", TASKS), ("calendar", GMAIL),
                                          ("mail", "connectors__gmail__SEND_EMAIL"), ("mail", "manage_connections"),
                                          ("mail", None)])
@pytest.mark.parametrize("swallow", [False, True])
def test_only_the_source_tool_is_read(host, monkeypatch, source, tool, swallow):
    install(monkeypatch, INBOX if source == "mail" else AGENDA,
            paging_reducer([], pages=1, tool=tool, swallow=swallow,
                           out=None if source == "mail" else {"busy": 1, "next_minutes": 5}))
    assert code_of(lambda: hosted_read.google_counts(source, section(), NOW)).code == "tool_not_allowed"
    assert host["calls"] == []


def test_other_account_is_refused_before_dispatch(host, monkeypatch):
    def reduce(sec, now, *, read):
        read(GMAIL, {}, account="synth-other", timeout=2)
    install(monkeypatch, INBOX, reduce)
    assert code_of(lambda: hosted_read.google_counts("mail", section(), NOW)).code == "account_mismatch"
    assert host["calls"] == []


@pytest.mark.parametrize("arguments", [{"connector_alias": "x"}, {"pull_to": "/tmp"}, {"device": "u"}, None, {1: 2}])
def test_reserved_or_invalid_arguments_are_refused(host, monkeypatch, arguments):
    def reduce(sec, now, *, read):
        read(GMAIL, arguments, account=sec["account"], timeout=2)
    install(monkeypatch, INBOX, reduce)
    assert code_of(lambda: hosted_read.google_counts("mail", section(), NOW)).code == "arguments_invalid"
    assert host["calls"] == []


def test_result_for_another_account_is_refused(host, monkeypatch):
    install(monkeypatch, INBOX, paging_reducer([], pages=1, swallow=True))
    host["pages"] = [(ok(account="synth-other"), frozenset())]
    assert code_of(lambda: hosted_read.google_counts("mail", section(), NOW)).code == "account_mismatch"


def test_page_count_is_bounded(host, monkeypatch):
    install(monkeypatch, INBOX, paging_reducer([], pages=hosted_read.COUNT_MAX_PAGES + 1))
    assert code_of(lambda: hosted_read.google_counts("mail", section(), NOW)).code == "too_many_pages"
    assert len(host["calls"]) == hosted_read.COUNT_MAX_PAGES


def test_counts_without_any_page_are_refused(host, monkeypatch):
    install(monkeypatch, INBOX, lambda sec, now, *, read: {"unread": 0, "starred": 0})
    assert code_of(lambda: hosted_read.google_counts("mail", section(), NOW)).code == "no_pages"


@pytest.mark.parametrize("swallow", [False, True])
def test_provider_errors_are_fixed_codes_even_when_swallowed(host, monkeypatch, swallow):
    install(monkeypatch, INBOX, paging_reducer([], pages=2, swallow=swallow))
    error = json.dumps({"error": {"code": "CONNECTION_EXPIRED", "message": SECRET}, "account": ACCOUNT})
    host["pages"] = [(ok(), frozenset()), (error, frozenset())]
    assert code_of(lambda: hosted_read.google_counts("mail", section(), NOW)).code == "connection_expired"


def test_read_handle_is_dead_after_return(host, monkeypatch):
    kept = []

    def reduce(sec, now, *, read):
        kept.append(read)
        read(GMAIL, {}, account=sec["account"], timeout=2)
        return {"unread": 1, "starred": 0}
    install(monkeypatch, INBOX, reduce)
    assert hosted_read.google_counts("mail", section(), NOW) == {"unread": 1, "starred": 0}
    assert code_of(lambda: kept[0](GMAIL, {}, account=ACCOUNT, timeout=2)).code == "read_closed"
    assert len(host["calls"]) == 1


def test_whole_count_is_bounded_by_section_timeout(host, monkeypatch):
    release = threading.Event()

    def slow(tool, args):
        host["calls"].append(tool)
        release.wait(5)
        return ok(), frozenset()
    monkeypatch.setattr(hosted_read, "_host_dispatch", slow)
    install(monkeypatch, INBOX, paging_reducer([], pages=1, swallow=True))
    t0 = time.monotonic()
    try:
        assert code_of(lambda: hosted_read.google_counts("mail", section(timeout_s=0.3), NOW)).code == "timeout"
        assert time.monotonic() - t0 < 3
    finally:
        release.set()
    deadline = time.monotonic() + 5
    while hosted_read._slots[GMAIL].locked() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert not hosted_read._slots[GMAIL].locked()


# ---------------------------------------------------------------- gates before any reducer or dispatch

def gated(host, monkeypatch, source, sec, now=NOW) -> str:
    called = []
    install(monkeypatch, INBOX, lambda *a, **k: called.append(1))
    install(monkeypatch, AGENDA, lambda *a, **k: called.append(1))
    code = code_of(lambda: hosted_read.google_counts(source, sec, now)).code
    assert called == [] and host["calls"] == []
    return code


@pytest.mark.parametrize("source", ["todoist", "inbox", "", None, "MAIL"])
def test_unknown_sources_are_refused(host, monkeypatch, source):
    assert gated(host, monkeypatch, source, section()) == "source_unsupported"


@pytest.mark.parametrize("sec", [None, [], section(provider="local"), section(provider=None),
                                 {k: v for k, v in section().items() if k != "provider"},
                                 section(account=""), section(account=" synth"), section(account="Synth-Work"),
                                 section(account="x" * 33), section(account=None), section(account=7),
                                 section(connector_lane="other"), section(connector_lane=None),
                                 section(enabled=False), section(enabled="yes"),
                                 section(timeout_s=0), section(timeout_s=-1), section(timeout_s=float("nan")),
                                 section(timeout_s=float("inf")), section(timeout_s=True), section(timeout_s="5"),
                                 section(timeout_s=None), section(timeout_s=121)])
def test_invalid_sections_are_refused(host, monkeypatch, sec):
    assert gated(host, monkeypatch, "mail", sec) == "config_invalid"


@pytest.mark.parametrize("now", [datetime(2026, 11, 23, 9, 0), "2026-11-23T09:00:00", None, 0])
def test_now_must_be_aware(host, monkeypatch, now):
    assert gated(host, monkeypatch, "mail", section(), now) == "config_invalid"


@pytest.mark.parametrize("stamp", [{"admitted": True}, firewall.Admission(source="mail", provenance="unknown",
                                                                          admitted=False, reason="unknown_provenance",
                                                                          environment="production")])
def test_firewall_refused_section_is_never_read(host, monkeypatch, stamp):
    assert gated(host, monkeypatch, "mail", section(**{firewall.KEY: stamp})) == "firewall_refused"


def test_unbound_profile_is_refused(host, monkeypatch):
    monkeypatch.delenv("HERMES_HOME")
    assert gated(host, monkeypatch, "mail", section()) == "profile_unbound"


def test_profile_of_another_data_dir_is_refused(host, monkeypatch, tmp_path):
    monkeypatch.setenv("RUBY_DATA", str(tmp_path / "profiles" / "other" / "workspace"))
    assert gated(host, monkeypatch, "mail", section()) == "profile_mismatch"


def test_missing_reducer_is_unavailable(host, monkeypatch):
    for name in (INBOX, AGENDA):
        monkeypatch.setitem(sys.modules, name, None)  # simulate missing installed modules
    assert code_of(lambda: hosted_read.google_counts("mail", section(), NOW)).code == "reducer_unavailable"
    assert code_of(lambda: hosted_read.google_counts("calendar", section(), NOW)).code == "reducer_unavailable"
    monkeypatch.setitem(sys.modules, INBOX, types.ModuleType(INBOX))       # no reduce
    assert code_of(lambda: hosted_read.google_counts("mail", section(), NOW)).code == "reducer_unavailable"
    assert host["calls"] == []


def test_no_injected_callback_parameter():
    import inspect
    assert list(inspect.signature(hosted_read.google_counts).parameters) == ["source", "section", "now"]


# ---------------------------------------------------------------- reducer output and failures

@pytest.mark.parametrize("out", [None, [], (3, 1), {"unread": 1}, {"unread": 1, "starred": 0, "subject": "x"},
                                 {"unread": True, "starred": 0}, {"unread": 1.0, "starred": 0},
                                 {"unread": -1, "starred": 0}, {"unread": "1", "starred": 0},
                                 {"unread": hosted_read.COUNT_MAX + 1, "starred": 0},
                                 {"busy": 1, "next_minutes": 2}])
def test_inbox_output_must_be_bounded_integers(host, monkeypatch, out):
    install(monkeypatch, INBOX, paging_reducer([], pages=1, out=out if out is not None else 0))
    assert code_of(lambda: hosted_read.google_counts("mail", section(), NOW)).code == "reducer_output_invalid"


@pytest.mark.parametrize("out", [{"busy": 1, "next_minutes": -2}, {"busy": -1, "next_minutes": 0},
                                 {"busy": 1, "next_minutes": hosted_read.MINUTES_MAX + 1}, {"busy": 1},
                                 {"busy": 1, "next_minutes": None}, {"unread": 1, "starred": 0}])
def test_agenda_output_must_be_bounded_integers(host, monkeypatch, out):
    def reduce(sec, now, *, read):
        read(CAL, {}, account=sec["account"], timeout=2)
        return out
    install(monkeypatch, AGENDA, reduce)
    assert code_of(lambda: hosted_read.google_counts("calendar", section(), NOW)).code == "reducer_output_invalid"


def test_output_is_a_fresh_plain_dict(host, monkeypatch):
    class Sub(dict):
        pass
    big = {"unread": hosted_read.COUNT_MAX, "starred": 0}
    install(monkeypatch, INBOX, paging_reducer([], pages=1, out=Sub(big)))
    out = hosted_read.google_counts("mail", section(), NOW)
    assert type(out) is dict and out == big


@pytest.mark.parametrize("raised, code", [(RuntimeError(f"boom {SECRET}"), "reducer_failed"),
                                          (KeyError(SECRET), "reducer_failed"),
                                          (CollectorError("malformed"), "malformed"),
                                          (CollectorError(f"Bad {SECRET}"), "reducer_failed"),
                                          (CollectorError(None), "reducer_failed")])
def test_reducer_exceptions_become_fixed_codes(host, monkeypatch, raised, code, capfd, caplog):
    def reduce(sec, now, *, read):
        read(GMAIL, {}, account=sec["account"], timeout=2)
        raise raised
    install(monkeypatch, INBOX, reduce)
    assert code_of(lambda: hosted_read.google_counts("mail", section(), NOW)).code == code
    out, err = capfd.readouterr()
    assert out == "" and SECRET not in err
    assert not any(SECRET in r.getMessage() for r in caplog.records)

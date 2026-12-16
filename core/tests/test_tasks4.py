"""W4 tasks4: provider-neutral read-only task ingestion through Ruby's planning ledger and commitments.

Two unrelated synthetic adapters (``boardly``: string states, date-only dues, word priorities; ``listwise``: boolean
completion, aware times, numeric ranks, per-item areas) go through ``provider_choices.discover`` / ``resolve``, the
collector, ``task_sources.sync`` -> ``planning_dates`` and ``commitments`` (ask -> reply -> silent close). Offline and
synthetic: every read is an injected fake; no Todoist, provider, account or credential is touched.
"""
from __future__ import annotations

import copy
import json
from datetime import date
from types import SimpleNamespace

import pytest

from conftest import et
from ruby import actions, commitments, handling, planning_dates, provider_choices, reschedule, store, task_sources
from ruby.collectors import base, task_adapter
from ruby.task_sources import TaskMapping

NOW = et(2026, 12, 14, 9, 0)            # Monday 09:00 local
LATER = et(2026, 12, 14, 12, 0)
ACCOUNT_A = "owner@boardly.example"
ACCOUNT_B = "acct-77-listwise"
SECRET = "SYNTHETIC-PRIVATE-NOTE-4417"
BIND_A, BIND_B = "plugin_boardly_cards_list", "mcp_listwise_query"
CHAT = "chat-1"

MAP_A = TaskMapping(binding=BIND_A, items=("cards",), complete=("complete",), complete_value=True, item_id="cardId",
                    title="name", completed="state", completed_values=frozenset({"done", "archived"}),
                    open_values=frozenset({"open"}), lane="personal", due="dueOn", priority="urgency",
                    priority_map=(("urgent", "p1"), ("normal", "p3"), ("low", "p4")),
                    arguments=(("status", "any"), ("limit", 200)), account_echo=("account",))
MAP_B = TaskMapping(binding=BIND_B, items=("result", "entries"), complete=("result", "truncated"),
                    complete_value=False, item_id="uid", title="label", completed="finished",
                    completed_values=frozenset({True}), open_values=frozenset({False}), lane="personal",
                    due="deadline", priority="rank", priority_map=((3, "p1"), (2, "p2"), (1, "p3"), (0, "p4")),
                    lane_field="area", lane_map=(("home", "personal"), ("job", "work")))

CATALOG = [provider_choices.Adapter("tasks", "boardly", BIND_A, frozenset({"read"})),
           provider_choices.Adapter("tasks", "listwise", BIND_B, frozenset({"read"}))]
CFG_A = {"adapter": "boardly", "account": ACCOUNT_A, "timeout_s": 10}
CFG_B = {"adapter": "listwise", "account": ACCOUNT_B, "timeout_s": 10}


def card(cid, name, due, state="open", urgency=None, **extra):
    return {"cardId": cid, "name": name, "dueOn": due, "state": state, "urgency": urgency, "notes": SECRET,
            "boardId": "board-private-3", **extra}


def doc_a(cards=None, **over):
    cards = [card("c-1", "Renew library card", "2026-12-14", urgency="urgent"),
             card("c-2", "Book dentist", "2026-12-17", urgency="normal"),
             card("c-3", "Old finished thing", "2026-12-13", state="done"),
             card("c-4", "Plan spring trip", "2026-12-28"),
             card("c-5", "Someday maybe", None)] if cards is None else cards
    return {"cards": cards, "complete": True, "account": ACCOUNT_A, **over}


def entry(uid, label, deadline, finished=False, rank=None, area="home"):
    return {"uid": uid, "label": label, "deadline": deadline, "finished": finished, "rank": rank, "area": area,
            "owner_email": "private-owner@example.invalid"}


def doc_b(entries=None, truncated=False):
    entries = [entry(101, "File expense report", "2026-12-15T16:00:00+01:00", rank=3, area="job"),
               entry(102, "Call plumber", "2026-12-14T20:30:00Z", rank=0),
               entry("c-1", "Water plants", "2026-12-16", rank=1, area="garden"),
               entry(104, "Finished already", "2026-12-14", finished=True)] if entries is None else entries
    return {"result": {"entries": entries, "truncated": truncated}}


class FakeRead:
    def __init__(self, answers):
        self.answers = dict(answers)
        self.calls = []

    def __call__(self, binding, arguments, *, account, timeout):
        self.calls.append({"binding": binding, "arguments": copy.deepcopy(arguments), "account": account,
                           "timeout": timeout})
        ans = self.answers[binding]
        if isinstance(ans, BaseException):
            raise ans
        return copy.deepcopy(ans)


def inventory(tools=(BIND_A, BIND_B), adapters=CATALOG):
    registry = SimpleNamespace(get_all_tool_names=lambda: list(tools))
    return provider_choices.discover(registry=registry, gateway=None, model_routes={}, adapters=adapters)


def collect(cfg, mapping, answers, now=NOW, inv=None):
    read = FakeRead(answers)
    return task_adapter.collect(cfg, now, inventory=inventory() if inv is None else inv, mapping=mapping,
                                read=read), read


def both(a=None, b=None, now=NOW):
    ra, _ = collect(CFG_A, MAP_A, {BIND_A: doc_a() if a is None else a}, now)
    rb, _ = collect(CFG_B, MAP_B, {BIND_B: doc_b() if b is None else b}, now)
    return ra, rb


def by_item(res):
    return {r["item_id"]: r for r in res.records}


@pytest.fixture
def conn(data_dir):
    c = store.open_store(data_dir)
    yield c
    c.close()


def ask(conn, ref, lane, reply, msg_id, now=NOW):
    """The existing feedback pathway: an offer that asked when reached the user, who answered it."""
    oid = store.create_offer(conn, tag=store.next_offer_tag(conn), lane=lane, item_ref=ref,
                             text=f"This is due soon. {commitments.ASK_LINE}", now=now)
    did = store.claim_send(conn, oid, now, transport="discord", chat_id=CHAT)
    store.finish_send(conn, oid, did, now, confirmed=True, message_id=msg_id)
    commitments.record_asked(conn, offer_id=oid, item_ref=ref, lane=lane, shadow=False, now=now)
    return commitments.record_reply(conn, chat_id=CHAT, reply_to_message_id=msg_id, text=reply, now=now)


def ledger(conn):
    planning_dates.ensure(conn)
    return {r["ref"]: dict(r) for r in conn.execute(
        "SELECT l.ref, l.source, l.gone_at, i.state, i.title, i.lane, i.due_date, i.due_at, i.kind, i.owner, "
        "i.close_reason FROM planning_dates_links l JOIN planning_dates_items i ON i.id = l.item_id")}


def commitment(conn, ref):
    return conn.execute("SELECT state FROM commitments WHERE item_ref = ? ORDER BY id DESC", (ref,)).fetchone()[0]


# ---------------------------------------------------------------- normalization


def test_two_unrelated_adapters_normalize_to_portable_records():
    ra, rb = both()
    assert ra.coverage["ok"] and rb.coverage["ok"] and ra.coverage["complete"] is True
    a, b = by_item(ra), by_item(rb)
    assert sorted(a) == ["c-1", "c-2", "c-4", "c-5"] and sorted(b) == ["101", "102", "c-1"]   # completed dropped
    assert a["c-1"]["due"] == "2026-12-14" and a["c-1"]["due_has_time"] is False and a["c-1"]["priority"] == "p1"
    assert a["c-2"]["priority"] == "p3" and a["c-4"]["priority"] is None and a["c-5"]["due"] is None
    assert b["102"]["due"] == "2026-12-14T15:30:00-05:00" and b["102"]["due_has_time"] is True
    assert b["102"]["priority"] == "p4" and b["102"]["lane"] == "personal" and b["102"]["overdue"] is False
    assert b["101"]["lane"] == "work" and "priority" not in b["101"]                 # WORK lane: no priority
    assert b["c-1"]["lane"] == "work"                                                 # unmapped area -> strictest
    for res, key in ((ra, "boardly"), (rb, "listwise")):
        for r in res.records:
            assert r["source"] == res.coverage["source"] and r["ref"] == f"{r['source']}:{r['item_id']}"
            assert r["provider"] == key and r["task_contract"] == task_sources.CONTRACT
            assert handling.REF_RE.match(r["ref"])
    assert ra.coverage["source"] != rb.coverage["source"]
    assert a["c-1"]["ref"] != b["c-1"]["ref"]                                       # same item id, distinct refs


def test_request_is_the_resolved_binding_reviewed_arguments_and_exact_account():
    _, read = collect(CFG_A, MAP_A, {BIND_A: doc_a()})
    assert read.calls == [{"binding": BIND_A, "arguments": {"status": "any", "limit": 200}, "account": ACCOUNT_A,
                           "timeout": 10.0}]


def test_no_account_or_private_fields_reach_records_or_coverage():
    ra, rb = both()
    blob = json.dumps({"a": ra, "b": rb})
    for needle in (ACCOUNT_A, ACCOUNT_B, SECRET, "board-private-3", "private-owner", "notes", "owner_email"):
        assert needle not in blob


def test_accounts_and_aliases_get_distinct_stable_sources():
    s = task_sources.source_label
    assert s("boardly", ACCOUNT_A) == s("boardly", ACCOUNT_A)
    assert len({s("boardly", ACCOUNT_A), s("boardly", "other@boardly.example"), s("listwise", ACCOUNT_A)}) == 3
    assert ACCOUNT_A not in task_sources.account_ref(ACCOUNT_A)


def test_titles_are_portable_and_bounded():
    raw = "  Pay\u0000 rent\u200b\n now " + "x" * 300
    res, _ = collect(CFG_A, MAP_A, {BIND_A: doc_a([card("t", raw, "2026-12-15")])})
    title = res.records[0]["title"]
    assert title.startswith("Pay rent now ") and len(title) == base.MAX_TEXT and "\u0000" not in title
    assert "\u200b" not in title


BAD_A = {
    "naive_due": (lambda d: d["cards"][0].update(dueOn="2026-12-15T10:00:00"), "naive_due"),
    "bad_due": (lambda d: d["cards"][0].update(dueOn="next week"), "bad_result"),
    "duplicate": (lambda d: d["cards"][1].update(cardId="c-1"), "duplicate_item"),
    "bad_id": (lambda d: d["cards"][0].update(cardId="a b"), "bad_result"),
    "bool_id": (lambda d: d["cards"][0].update(cardId=True), "bad_result"),
    "empty_title": (lambda d: d["cards"][0].update(name="   "), "bad_result"),
    "unknown_state": (lambda d: d["cards"][0].update(state="maybe"), "bad_completion"),
    "missing_state": (lambda d: d["cards"][0].pop("state"), "bad_completion"),
    "unmapped_priority": (lambda d: d["cards"][0].update(urgency="critical"), "bad_priority"),
    "too_many": (lambda d: d.update(cards=[card(f"n{i}", "t", None) for i in range(task_sources.MAX_ITEMS + 1)]),
                 "too_many"),
    "account_mismatch": (lambda d: d.update(account="someone-else@boardly.example"), "account_mismatch"),
    "no_complete_flag": (lambda d: d.pop("complete"), "bad_result"),
    "incomplete": (lambda d: d.update(complete=False), "incomplete"),
    "complete_wrong_type": (lambda d: d.update(complete="true"), "incomplete"),
    "items_not_list": (lambda d: d.update(cards={"c-1": {}}), "bad_result"),
    "item_not_dict": (lambda d: d["cards"].append("c-9"), "bad_result"),
}


@pytest.mark.parametrize("name", sorted(BAD_A))
def test_malformed_or_partial_answers_fail_closed(name):
    d = doc_a()
    mutate, code = BAD_A[name]
    mutate(d)
    res, _ = collect(CFG_A, MAP_A, {BIND_A: d})
    assert res.records == [] and res.coverage["ok"] is False and res.coverage["error"] == code
    assert res.coverage["complete"] is False and res.coverage["source"] == task_sources.source_label("boardly",
                                                                                                    ACCOUNT_A)
    assert ACCOUNT_A not in json.dumps(res.coverage) and SECRET not in json.dumps(res.coverage)


def test_completion_values_are_type_exact():
    res, _ = collect(CFG_B, MAP_B, {BIND_B: doc_b([entry(1, "t", None, finished=1)])})
    assert res.coverage["error"] == "bad_completion"


@pytest.mark.parametrize("answer", ["not a dict", [], None])
def test_non_object_answer_fails_closed(answer):
    res, _ = collect(CFG_A, MAP_A, {BIND_A: answer})
    assert res.records == [] and res.coverage["error"] == "bad_result"


@pytest.mark.parametrize("exc, code", [(RuntimeError(f"boom {SECRET}"), "RuntimeError"),
                                       (base.CollectorError(f"Leaky {SECRET}"), "read_failed"),
                                       (base.CollectorError("http_503"), "http_503")])
def test_read_failures_are_sanitized(exc, code):
    res, _ = collect(CFG_A, MAP_A, {BIND_A: exc})
    assert res.records == [] and res.coverage["error"] == code and SECRET not in json.dumps(res.coverage)


def test_slow_read_past_timeout_fails_closed(monkeypatch):
    ticks = iter([0.0, 11.0])
    monkeypatch.setattr(task_adapter, "_clock", lambda: next(ticks))
    res, _ = collect(CFG_A, MAP_A, {BIND_A: doc_a()})
    assert res.records == [] and res.coverage["error"] == "timeout"


# ---------------------------------------------------------------- resolve gate, reviewed mapping only


def test_unavailable_adapter_is_never_read_and_never_falls_back():
    inv = inventory(tools=(BIND_B,))                         # boardly's tool is not in this profile
    res, read = collect(CFG_A, MAP_A, {BIND_A: doc_a(), BIND_B: doc_b()}, inv=inv)
    assert read.calls == [] and res.coverage["error"] == "capability_unavailable" and res.records == []


def test_edit_only_or_unknown_alias_is_not_a_read_capability():
    with pytest.raises(ValueError):                           # read is the base right of every tasks adapter
        provider_choices.Adapter("tasks", "edits", BIND_A, frozenset({"edit"}))
    res, read = collect({**CFG_A, "adapter": "nope"}, MAP_A, {BIND_A: doc_a()})
    assert read.calls == [] and res.coverage["error"] == "capability_unavailable"


def test_mapping_must_be_the_reviewed_one_for_the_resolved_binding():
    for mapping in (MAP_B, {"binding": BIND_A, "items": ["cards"]}, None):
        res, read = collect(CFG_A, mapping, {BIND_A: doc_a(), BIND_B: doc_b()})
        assert read.calls == [] and res.coverage["error"] == "mapping_mismatch"


@pytest.mark.parametrize("over", [{"arguments": (("cb", print),)}, {"priority_map": (("x", lambda: "p1"),)},
                                  {"items": ("__import__('os')",)}, {"lane": "secret"},
                                  {"completed_values": frozenset({"open"})}, {"priority_map": (("x", "high"),)},
                                  {"lane_field": "area"}, {"arguments": (("limit", {"nested": 1}),)}])
def test_mapping_is_plain_reviewed_data(over):
    fields = {f: getattr(MAP_A, f) for f in MAP_A.__dataclass_fields__}
    with pytest.raises(task_sources.SourceError, match="invalid_mapping"):
        TaskMapping(**{**fields, **over})


@pytest.mark.parametrize("cfg, code", [({**CFG_A, "account": " "}, "bad_account"),
                                       ({**CFG_A, "timeout_s": 0}, "bad_timeout"),
                                       ({**CFG_A, "timeout_s": True}, "bad_timeout"),
                                       ({**CFG_A, "tool": BIND_B}, "bad_config"),
                                       ({k: v for k, v in CFG_A.items() if k != "account"}, "bad_account")])
def test_bad_config_never_reads(cfg, code):
    res, read = collect(cfg, MAP_A, {BIND_A: doc_a()})
    assert read.calls == [] and res.coverage["error"] == code


# ---------------------------------------------------------------- planning ledger + commitments (real consumers)


def test_both_providers_reach_the_planning_ledger_outlook_and_reminders(conn):
    ra, rb = both()
    ca, cb = task_sources.sync(conn, ra, NOW), task_sources.sync(conn, rb, NOW)
    assert (ca["new"], ca["undated"], cb["new"]) == (3, 1, 3)
    led = ledger(conn)
    a, b = by_item(ra), by_item(rb)
    assert led[a["c-1"]["ref"]]["title"] == "Renew library card" and led[a["c-1"]["ref"]]["kind"] == "task"
    assert led[a["c-1"]["ref"]]["owner"] == "owner" and led[a["c-1"]["ref"]]["source"] == ra.coverage["source"]
    assert led[a["c-4"]["ref"]]["title"] is None                       # beyond TITLE_DAYS: no title kept
    assert led[b["102"]["ref"]]["due_at"] == "2026-12-14T20:30:00+00:00"
    assert led[b["101"]["ref"]]["lane"] == "work" and led[b["101"]["ref"]]["due_date"] == "2026-12-15"
    lines = " | ".join(planning_dates.outlook(conn, NOW)["lines"])
    assert "Renew library card" in lines and "Call plumber" in lines and "Book dentist" in lines
    staged = {tuple(e["refs"]): e["stage"] for e in planning_dates.entries(conn, NOW)}
    assert staged[(a["c-1"]["ref"],)] == "today" and staged[(b["101"]["ref"],)] == "d1"
    reminders = planning_dates.due_reminders(conn, NOW)
    assert {r["refs"][0] for r in reminders} >= {a["c-1"]["ref"], b["102"]["ref"]}
    work = next(r for r in reminders if r["refs"] == [b["101"]["ref"]])
    assert work["imessage_only"] is True
    assert ACCOUNT_A not in json.dumps(led) and ACCOUNT_B not in json.dumps(led)


def test_completion_in_each_provider_closes_ledger_item_and_commitment(conn):
    ra, rb = both()
    a, b = by_item(ra), by_item(rb)
    task_sources.sync(conn, ra, NOW)
    task_sources.sync(conn, rb, NOW)
    commitments.observe(conn, ra.records + rb.records, [ra.coverage, rb.coverage], NOW, False)
    assert ask(conn, a["c-2"]["ref"], "personal", "tomorrow at 7pm", "m-1")["state"] == "open"
    assert ask(conn, b["102"]["ref"], "personal", "in 2 hours", "m-2")["state"] == "open"
    # next collection: boardly marks c-2 done; listwise no longer lists 102 (removed)
    da = doc_a()
    da["cards"][1]["state"] = "done"
    ra2, rb2 = both(a=da, b=doc_b([e for e in doc_b()["result"]["entries"] if e["uid"] != 102]), now=LATER)
    assert task_sources.sync(conn, ra2, LATER)["closed"] == 1
    assert task_sources.sync(conn, rb2, LATER)["closed"] == 1
    out = commitments.observe(conn, ra2.records + rb2.records, [ra2.coverage, rb2.coverage], LATER, False)
    assert out["closed"] == 2
    assert commitment(conn, a["c-2"]["ref"]) == "kept"           # completed before the time the user gave
    assert commitment(conn, b["102"]["ref"]) == "done"           # completed after it (11:00 < 12:00)
    led = ledger(conn)
    for ref in (a["c-2"]["ref"], b["102"]["ref"]):
        assert led[ref]["state"] == "done" and led[ref]["close_reason"] == "gone" and led[ref]["title"] is None
    assert led[a["c-1"]["ref"]]["state"] == "open" and led[b["101"]["ref"]]["state"] == "open"
    # reopened in the provider: the ledger item opens again
    ra3, _ = both(now=LATER)
    assert task_sources.sync(conn, ra3, LATER)["reopened"] == 1
    assert ledger(conn)[a["c-2"]["ref"]]["state"] == "open"


def test_failed_or_partial_read_closes_nothing(conn):
    ra, rb = both()
    task_sources.sync(conn, ra, NOW)
    commitments.observe(conn, ra.records, [ra.coverage], NOW, False)
    ask(conn, by_item(ra)["c-2"]["ref"], "personal", "tomorrow at 7pm", "m-3")
    before = ledger(conn)
    for bad in (doc_a(complete=False), doc_a(account="x@y.example"), RuntimeError("down")):
        res, _ = collect(CFG_A, MAP_A, {BIND_A: bad}, LATER)
        assert task_sources.sync(conn, res, LATER).get("skipped") == 1
        assert commitments.observe(conn, res.records, [res.coverage], LATER, False)["closed"] == 0
    assert ledger(conn) == before and commitment(conn, by_item(ra)["c-2"]["ref"]) == "open"
    row = conn.execute("SELECT last_ok_at, last_error FROM planning_dates_sources WHERE source = ?",
                       (ra.coverage["source"],)).fetchone()
    assert row["last_ok_at"] == store.iso(NOW) and row["last_error"] == "runtimeerror"


def test_one_provider_never_closes_the_other(conn):
    ra, rb = both()
    task_sources.sync(conn, ra, NOW)
    task_sources.sync(conn, rb, NOW)
    commitments.observe(conn, ra.records + rb.records, [ra.coverage, rb.coverage], NOW, False)
    ask(conn, by_item(ra)["c-1"]["ref"], "personal", "tonight", "m-4")
    empty_b, _ = collect(CFG_B, MAP_B, {BIND_B: doc_b([])}, LATER)
    assert task_sources.sync(conn, empty_b, LATER)["closed"] == 3
    commitments.observe(conn, empty_b.records, [empty_b.coverage], LATER, False)
    led = ledger(conn)
    assert all(led[r["ref"]]["state"] == "open" for r in ra.records if r["due"])
    assert all(led[r["ref"]]["state"] == "done" for r in rb.records)
    assert commitment(conn, by_item(ra)["c-1"]["ref"]) == "open"


def test_sync_refuses_results_that_are_not_task_sources(conn):
    ra, _ = both()
    forged = [base.Result(ra.records, {**ra.coverage, "task_contract": None}),
              base.Result([{**ra.records[0], "source": "todoist"}], {**ra.coverage, "n": 1}),
              base.Result(ra.records, {**ra.coverage, "source": "todoist"}),
              base.Result(ra.records[:1], ra.coverage),                         # n does not match
              base.Result(ra.records, {**ra.coverage, "ok": False})]            # failed but carrying records
    for res in forged:
        with pytest.raises(task_sources.SourceError, match="not_a_task_source"):
            task_sources.sync(conn, res, NOW)
    assert ledger(conn) == {}


# ---------------------------------------------------------------- not Todoist; Todoist cannot write them


def test_records_are_not_todoist_and_carry_no_write_fingerprint():
    ra, rb = both()
    for r in ra.records + rb.records:
        assert "todoist" not in json.dumps(r) and "fp" not in r
        assert reschedule.TODOIST_REF_RE.search(r["ref"]) is None


@pytest.mark.parametrize("action_type, value", [("todoist.reschedule", "2026-12-16"), ("todoist.set_priority", "p1")])
def test_todoist_write_actions_refuse_neutral_tasks(action_type, value):
    rec = by_item(both()[0])["c-1"]
    pa = {"action_type": action_type, "params": {"tasks": [{"ref": rec["ref"], actions.SPECS[action_type]["value"]:
                                                            value}]}}
    for r in (rec, {**rec, "fp": "0" * 16}):
        checked = actions.check(pa, refs={r["ref"]: r}, item=r, today=date(2026, 12, 14))
        assert checked.ok is False and checked.code == "params:not_a_task"
    refusal = reschedule._task_pre(rec, reschedule.KIND_DATE)
    assert isinstance(refusal, reschedule.Refusal) and refusal.code == "malformed:source"


def test_todoist_reports_cannot_close_neutral_items_or_commitments(conn):
    ra, rb = both()
    task_sources.sync(conn, ra, NOW)
    task_sources.sync(conn, rb, NOW)
    commitments.observe(conn, ra.records + rb.records, [ra.coverage, rb.coverage], NOW, False)
    ask(conn, by_item(ra)["c-1"]["ref"], "personal", "tonight", "m-5")
    before = ledger(conn)
    todoist_ok = [{"source": "todoist", "ok": True, "error": None, "n": 0},
                  {"source": "todoist", "ok": True, "error": None, "n": 0, "ref_prefix": "todoist_mcp"},
                  {"source": "reminders", "ok": True, "error": None, "n": 0}]
    planning_dates.observe(conn, [], todoist_ok, LATER)
    commitments.observe(conn, [], todoist_ok, LATER, False)
    after = ledger(conn)
    assert {k: v["state"] for k, v in after.items()} == {k: v["state"] for k, v in before.items()}
    assert commitment(conn, by_item(ra)["c-1"]["ref"]) == "open"
    # and the dates observer ignores neutral records offered as if they were collected snapshot records
    counts = planning_dates.observe(conn, ra.records, [ra.coverage], LATER)
    assert counts["new"] == 0 and counts["closed"] == 0

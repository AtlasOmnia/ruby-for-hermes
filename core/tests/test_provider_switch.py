"""Todoist reader switch (REST <-> Hermes connector): a task-linked state closes only on the absence of a ref from the
reader that actually ran. The snapshot's todoist coverage names the active reader's ref prefix, so an empty but OK
list (n = 0) still says which refs it vouches for. REST ``todoist:`` refs never close on a connector tick and
connector ``todoist_mcp:`` refs never close on a REST tick; the active reader's own refs close as before. Every ref,
task and store here is synthetic (pytest tmp dirs, injected collectors, no network, no account).
"""
from __future__ import annotations

from datetime import timedelta

import pytest

import max_world as mw
from max_world import t
from ruby import commitments, followups, outcomes, paths, snapshot, store
from ruby.collectors import base
from ruby.collectors import config as ccfg
from send_helpers import FakeTelegram
from test_phase_a_outcomes import T0, _by_offer, _nudge

HOSTED = {"provider": "hermes", "account": "synthetic-tasks", "connector_lane": "personal"}
REST_REF, MCP_REF = "todoist:5101", "todoist_mcp:5102"


def _cfg(hosted: bool) -> dict:
    return ccfg.parse({"todoist": dict(HOSTED) if hosted else {}})


def _snap(hosted: bool, now, refs=()):
    recs = [base.record("personal", "todoist", ref, store.iso(now), title="Synthetic task", due="2026-12-14",
                        due_has_time=False, overdue=False) for ref in refs]
    fns = {"todoist": lambda sec, at: base.Result(list(recs), base.coverage("todoist", True, None, len(recs)))}
    return snapshot.build(_cfg(hosted), now, collectors=fns)


def _todoist_cov(snap) -> dict:
    return next(c for c in snap["coverage"] if c["source"] == "todoist")


# ---------- snapshot: the coverage names the active reader, even for an empty list ----------

@pytest.mark.parametrize("hosted,prefix", [(False, "todoist"), (True, "todoist_mcp")])
def test_empty_todoist_coverage_still_names_the_active_reader(hosted, prefix):
    snap = _snap(hosted, T0)
    cov = _todoist_cov(snap)
    assert cov["ok"] is True and cov["n"] == 0 and cov["ref_prefix"] == prefix
    assert snapshot.ok_ref_prefixes(snap["coverage"]) == {prefix}
    assert snapshot.summary(snap)["sources"] == snap["coverage"]          # the ticks row keeps it (content-free)


def test_a_failed_or_unmarked_todoist_entry_vouches_as_before():
    assert snapshot.ok_ref_prefixes([{"source": "todoist", "ok": False, "ref_prefix": "todoist_mcp"}]) == set()
    assert snapshot.ok_ref_prefixes([{"source": "todoist", "ok": True}]) == {"todoist"}     # legacy / hand-built
    assert snapshot.ok_ref_prefixes([{"source": "todoist", "ok": True, "ref_prefix": "other"}]) == set()
    other = [{"source": s, "ok": True} for s in ("mail", "calendar", "reminders", "bills")]
    assert snapshot.ok_ref_prefixes(other) == {"mail", "calendar", "reminders", "bills"}  # unchanged semantics
    assert snapshot.ok_ref_prefixes([]) == set()


def test_other_sources_coverage_is_untouched():
    fns = {"mail": lambda sec, now: base.Result([], base.coverage("mail", True, None, 0)),
           "todoist": lambda sec, now: base.Result([], base.coverage("todoist", True, None, 0))}
    snap = snapshot.build(ccfg.parse({"mail": {}, "todoist": dict(HOSTED)}), T0, collectors=fns)
    assert {c["source"]: c for c in snap["coverage"]}["mail"] == base.coverage("mail", True, None, 0)


# ---------- commitments.observe (+ thread_items, which outcomes R5 reads) ----------

def _commit(conn, ref, state="open", due=None):
    oid = store.create_offer(conn, tag=store.next_offer_tag(conn), lane="personal", item_ref=ref, text="x", now=T0)
    at = store.iso(T0)
    return conn.execute("INSERT INTO commitments(offer_id, item_ref, lane, state, due_at, asked_at, updated_at) "
                        "VALUES (?,?,?,?,?,?,?)", (oid, ref, "personal", state, store.iso(due) if due else None,
                                                   at, at)).lastrowid


def _states(conn) -> dict:
    return {r["item_ref"]: r["state"] for r in conn.execute("SELECT item_ref, state FROM commitments")}


def _gone(conn) -> set:
    return {r["ref"] for r in conn.execute("SELECT ref FROM thread_items WHERE gone_at IS NOT NULL")}


@pytest.mark.parametrize("hosted,closes,stays", [(True, MCP_REF, REST_REF), (False, REST_REF, MCP_REF)])
def test_switch_closes_only_the_active_readers_commitments_on_an_empty_list(tmp_path, hosted, closes, stays):
    conn = store.open_store(tmp_path)
    _commit(conn, REST_REF)
    _commit(conn, MCP_REF)
    now = T0 + timedelta(hours=1)
    counts = commitments.observe(conn, [], _snap(hosted, now)["coverage"], now, False)
    assert counts["closed"] == 1
    assert _states(conn) == {closes: "kept", stays: "open"}
    assert _gone(conn) == {closes}


def test_hosted_tick_keeps_a_present_connector_task_and_leaves_rest_refs_alone(tmp_path):
    """Review4 F3 probe: REST 1 still exists (now listed as todoist_mcp:1); connector task 2 is gone."""
    conn = store.open_store(tmp_path)
    _commit(conn, "todoist:1")
    _commit(conn, "todoist_mcp:2")
    now = T0 + timedelta(hours=1)
    snap = _snap(True, now, refs=("todoist_mcp:1",))
    commitments.observe(conn, snap["records"], snap["coverage"], now, False)
    assert _states(conn) == {"todoist:1": "open", "todoist_mcp:2": "kept"}


def test_unmarked_coverage_and_other_sources_close_as_before(tmp_path):
    conn = store.open_store(tmp_path)
    _commit(conn, REST_REF)
    _commit(conn, MCP_REF)
    _commit(conn, "mail:5104")
    now = T0 + timedelta(hours=1)
    commitments.observe(conn, [], [{"source": "todoist", "ok": True}, {"source": "mail", "ok": True}], now, False)
    assert _states(conn) == {REST_REF: "kept", MCP_REF: "open", "mail:5104": "kept"}


def test_no_coverage_closes_nothing(tmp_path):
    conn = store.open_store(tmp_path)
    _commit(conn, REST_REF)
    _commit(conn, MCP_REF)
    assert commitments.observe(conn, [], [], T0 + timedelta(hours=1), False)["closed"] == 0
    assert _states(conn) == {REST_REF: "open", MCP_REF: "open"}


# ---------- outcomes R5 (derived from the thread_items commitments.observe writes) ----------

def test_r5_unknown_only_for_the_active_readers_task(tmp_path):
    conn = store.open_store(tmp_path)
    rest = _nudge(conn, REST_REF, T0, tick="p1", records=[])
    mcp = _nudge(conn, MCP_REF, T0, tick="p2", records=[])
    for tick, oid, ref in (("p1", rest, REST_REF), ("p2", mcp, MCP_REF)):    # what cooldown.record keeps per offer
        conn.execute("INSERT INTO offer_topics(tick_id, offer_id, topic, created_at) VALUES (?,?,?,?)",
                     (tick, oid, ref, store.iso(T0)))
    now = T0 + timedelta(hours=2)
    commitments.observe(conn, [], _snap(True, now)["coverage"], now, False)
    got = _by_offer(outcomes.derive(conn, T0 + timedelta(days=1)))
    assert got[mcp]["outcome"] == "unknown" and got[mcp]["evidence"] == "thread_items:gone"
    assert got[rest]["outcome"] == "ignored" and got[rest]["evidence"] is None


# ---------- followups (both closure paths: before the first send and before the reminder) ----------

@pytest.fixture
def data(tmp_path, monkeypatch):
    e = mw.make_env(tmp_path / "w")
    for k in e["unset"]:
        monkeypatch.delenv(k, raising=False)
    for k, v in e["env"].items():
        monkeypatch.setenv(k, v)
    mw.setup(e["data"], commitments={})
    followups.set_mode(e["data"], "live", by="test", now=t(12, day=20))
    return e["data"]


def _followup_states(data) -> dict:
    return {r["ref"]: (r["state"], r["last_reason"]) for r in mw._q(data, "SELECT ref, state, last_reason FROM followups")}


def _step(data, now, hosted):
    conn = store.open_store(data)
    try:
        # no calendar in the snapshot: anything not closed is deferred busy_unknown, nothing is sent
        return followups.step(conn, data=data, cfg=paths.load_config(data), snap=_snap(hosted, now), now=now,
                              transport=FakeTelegram(), label="WORK")
    finally:
        conn.close()


def _agree(data, ref, sent=False):
    conn = store.open_store(data)
    try:
        fid = followups.agree(conn, kind="reset", ref=ref, lane="personal", title="Synthetic task", due_at=t(17, 0),
                              now=t(12, 5))
        if sent:
            conn.execute("UPDATE followups SET state = 'sent', sent_at = ?, chat_id = 'c', message_id = 'm' "
                         "WHERE id = ?", (store.iso(t(17, 0)), fid))
        conn.commit()
        return fid
    finally:
        conn.close()


@pytest.mark.parametrize("sent", [False, True])
@pytest.mark.parametrize("hosted,closes,stays", [(True, MCP_REF, REST_REF), (False, REST_REF, MCP_REF)])
def test_followups_close_gone_only_for_the_active_reader(data, sent, hosted, closes, stays):
    _agree(data, REST_REF, sent=sent)
    _agree(data, MCP_REF, sent=sent)
    _step(data, t(19, 0), hosted)
    got = _followup_states(data)
    assert got[closes] == ("closed", "gone")
    assert got[stays][1] != "gone" and got[stays][0] != "closed"

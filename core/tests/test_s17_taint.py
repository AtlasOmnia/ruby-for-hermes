"""S17b — taint provenance (plan Phase 2.4): every proposal / request records ``evidence_sources``; any ``mail``,
``web`` or ``notes`` source (or an unknown / missing one: fail closed) makes it ``taint: external``. A tainted item can
never reach ``act`` (stays ``ask``: it needs the user's exact consent); the provenance is carried into the hands
request and cannot be dropped or rewritten on the way. Invented records only."""
from __future__ import annotations

import json
from datetime import timedelta

import pytest

from acting_helpers import T0, overdue_records, queue_dirs
from send_helpers import write_env

TYPE = "todoist.reschedule"


@pytest.fixture
def pilot(data_dir, tmp_path, monkeypatch):
    from ruby import paths
    root = queue_dirs(tmp_path / "hands" / "workspace" / "queue")
    monkeypatch.setenv("RUBY_HANDS_QUEUE", str(root))
    paths.set_mode(data_dir, "pilot", by="t", now=T0 - timedelta(days=30))
    write_env(data_dir.parent)
    return data_dir


def _pa():
    return {"action_type": TYPE, "params": {"tasks": [{"ref": "todoist:100", "due_date": "2026-11-30"}]},
            "reason_ref": "todoist:100"}


@pytest.mark.parametrize("sources,taint", [
    (["todoist"], "none"), (["todoist", "calendar"], "none"), (["todoist", "mail"], "external"),
    (["web"], "external"), (["notes_apple"], "external"), (["notes"], "external"), (["mailbody"], "external"),
    (["dream_connect"], "external"), (None, "external"), ([], "external"),
])
def test_taint_rule(sources, taint):
    from ruby.hands import authority
    assert authority.taint_of(sources) == taint


def test_proposal_records_evidence_and_taint(pilot):
    from ruby import acting, store
    conn = store.open_store(pilot)
    plan = [{"id": "100", "seen": "0123456789abcdef", "due_date": "2026-11-30"}]
    a = acting.create_proposal(conn, kind="judge", action_type=TYPE, level="ask", plan=plan, origin_lane="personal",
                               offer_id=None, now=T0, evidence_sources=["todoist"])
    b = acting.create_proposal(conn, kind="judge", action_type=TYPE, level="ask", plan=plan, origin_lane="personal",
                               offer_id=None, now=T0, evidence_sources=["mail", "todoist"])
    c = acting.create_proposal(conn, kind="judge", action_type=TYPE, level="practice", plan=plan,
                               origin_lane="personal", offer_id=None, now=T0)            # dropped -> external
    rows = {r["id"]: r for r in conn.execute("SELECT id, evidence_sources, taint FROM proposals")}
    assert (json.loads(rows[a]["evidence_sources"]), rows[a]["taint"]) == (["todoist"], "none")
    assert (json.loads(rows[b]["evidence_sources"]), rows[b]["taint"]) == (["mail", "todoist"], "external")
    assert rows[c]["taint"] == "external"


def test_tainted_proposal_can_never_be_created_at_act(pilot):
    from ruby import acting, store
    conn = store.open_store(pilot)
    plan = [{"id": "100", "seen": "0123456789abcdef", "due_date": "2026-11-30"}]
    with pytest.raises(acting.ActingError, match="taint"):
        acting.create_proposal(conn, kind="judge", action_type=TYPE, level="act", plan=plan, origin_lane="personal",
                               offer_id=None, now=T0, evidence_sources=["mail", "todoist"])


def test_check_proposed_caps_a_tainted_item_at_ask(pilot):
    from ruby import acting, paths, store
    conn = store.open_store(pilot)
    acting.set_level(conn, TYPE, "ask", by="j", now=T0 - timedelta(days=20), override=True)
    acting.set_level(conn, TYPE, "act", by="j", now=T0 - timedelta(days=1), override=True)
    recs = overdue_records(3, 0)
    refs = {r["ref"]: r for r in recs}
    cfg = paths.load_config(pilot)
    clean = acting.check_proposed(conn, _pa(), refs=refs, item=recs[0], cfg=cfg, data=pilot, now=T0)
    assert clean.ok and clean.level == "act" and clean.evidence_sources == ["todoist"]
    mail_item = dict(recs[1], source="mail", ref="mail:abc")
    refs[mail_item["ref"]] = mail_item
    tainted = acting.check_proposed(conn, _pa(), refs=refs, item=mail_item, cfg=cfg, data=pilot, now=T0)
    assert tainted.ok and tainted.level == "ask" and tainted.evidence_sources == ["mail", "todoist"]


def test_request_carries_the_stored_provenance(pilot, tmp_path):
    from ruby import acting, store
    from ruby.hands import protocol
    conn = store.open_store(pilot)
    plan = [{"id": "100", "seen": "0123456789abcdef", "due_date": "2026-11-30"}]
    pid = acting.create_proposal(conn, kind="judge", action_type=TYPE, level="ask", plan=plan,
                                 origin_lane="personal", offer_id=None, now=T0, evidence_sources=["mail", "todoist"])
    assert acting.request(conn, pilot, pid, T0) == "requested"
    root = acting.queue_root(pilot)
    doc = json.loads(next((root / "incoming").glob("*.json")).read_text())
    assert doc["evidence_sources"] == ["mail", "todoist"] and doc["taint"] == "external"
    assert protocol.validate_request(doc, T0) == (True, "ok")


def test_legacy_proposal_without_provenance_is_requested_as_external(pilot):
    from ruby import acting, store
    conn = store.open_store(pilot)
    plan = [{"id": "100", "seen": "0123456789abcdef", "due_date": "2026-11-30"}]
    pid = acting.create_proposal(conn, kind="judge", action_type=TYPE, level="ask", plan=plan,
                                 origin_lane="personal", offer_id=None, now=T0, evidence_sources=["todoist"])
    conn.execute("UPDATE proposals SET evidence_sources = NULL, taint = NULL WHERE id = ?", (pid,))
    acting.request(conn, pilot, pid, T0)
    doc = json.loads(next((acting.queue_root(pilot) / "incoming").glob("*.json")).read_text())
    assert doc["taint"] == "external"


def test_day_driver_reschedule_proposal_is_todoist_evidence():
    # S17 R6: the reschedule proposal carries the block's own collector provenance (a clean Todoist task is
    # ["todoist"]; a task holding a mail link stays external — behaviour in test_s17_r6) instead of a constant
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "ruby" / "dayplan" / "driver.py").read_text(encoding="utf-8")
    assert 'evidence_sources=block_evidence(b)' in src and 'evidence_sources=["todoist"]' not in src


def test_store_v21_adds_provenance_ledger_and_control_tables(tmp_path):
    from ruby import store
    conn = store.open_store(tmp_path)
    assert store.SCHEMA_VERSION >= 21
    cols = {r[1] for r in conn.execute("PRAGMA table_info(proposals)")}
    assert {"evidence_sources", "taint"} <= cols
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert {"send_ledger", "control_events", "grants_issued"} <= tables
    gcols = {r[1] for r in conn.execute("PRAGMA table_info(grants_issued)")}
    assert gcols == {"id", "grant_id", "request_id", "action_type", "queue", "issued_at", "expires_at", "chat_id",
                     "message_id", "user_id"}

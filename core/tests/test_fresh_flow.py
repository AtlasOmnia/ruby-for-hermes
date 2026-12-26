"""Independent black-box probes of the observation-only freshness check in ``sender.deliver_offer``.

Invented world only: a fake Telegram transport, synthetic conversation-scan items written through the real scan write
path (``extract._commit``: the ``session_scan`` row shape and its ``done`` settlement), offers through
``store.create_offer``. Nothing is stubbed in the assessor: whatever ``ruby.freshness`` the tree ships is exercised
through ``deliver_offer`` and observed only through its log line ``ruby freshness=<code>``.

Contract probed (shared ABI): codes are ``current`` / ``stale`` / ``unknown`` only; ``stale`` only for an exact identity
(linked candidate, same item ref), personal lane, with positive superseding evidence (the linked item settled ``done``
after the draft); missing / mismatched / unlinked / WORK evidence is never ``stale``. The check is observation only:
sends, transport calls, delivery rows, alerts and budget rows are identical to the paired control. It runs after the
gates (no line for a refused offer) and before the claim / transport. The log line carries the code only.
"""
from __future__ import annotations

import ast
import logging
import re
from datetime import timedelta
from pathlib import Path

import pytest

from conftest import et
from send_helpers import FakeTelegram, write_env

CORE = Path(__file__).resolve().parents[1]
T_SCAN = et(2026, 11, 23, 8, 0)     # the item is seen in a conversation scan
T_DRAFT = et(2026, 11, 23, 9, 0)    # the offer is drafted
T_DONE = et(2026, 11, 23, 9, 20)    # later evidence: the person said it is done
T_SEND = et(2026, 11, 23, 9, 30)    # deliver_offer runs
CODES = {"current", "stale", "unknown"}
LINE = re.compile(r"ruby freshness=(\S*)")
EXACT = re.compile(r"^ruby freshness=(current|stale|unknown)$")
OFFER_TEXT = "Your invented library card renewal is still open today."
ITEM_TEXT = "renew the invented library card"


# ---------- invented world ----------

def _world(tmp_path, monkeypatch, name: str):
    from ruby import paths, store
    data = tmp_path / name / "workspace"
    data.mkdir(parents=True)
    monkeypatch.setenv("RUBY_DATA", str(data))
    paths.set_mode(data, "pilot", by="t", now=T_SCAN - timedelta(days=30))
    write_env(data.parent)
    return data, store.open_store(data)


def _scan_item(conn, *, lane: str = "personal", msg: str = "m:1") -> tuple[int, str]:
    """One open conversation-scan item through the real scan write path."""
    from ruby import extract
    item = {"lane": lane, "kind": "commitment", "text": ITEM_TEXT, "due": None, "source_profile": "ruby",
            "session_ref": "s:1", "message_ref": msg, "confidence": 0.9, "local_only": int(lane == "work")}
    extract._commit(conn, "ruby", [item], None, T_SCAN, "scan-1", 30)
    ref = extract.item_ref(item)
    cid = conn.execute("SELECT id FROM candidates WHERE item_ref = ?", (ref,)).fetchone()[0]
    return cid, ref


def _settle(conn, cid: int, at, status: str = "done") -> None:
    """Later scan evidence: the person said the item is done (real settle path: status + settled message ref/at)."""
    from ruby import extract
    closed: dict = {}
    extract._commit(conn, "ruby", [], None, at, "scan-2", 30, settle=[(cid, status, "m:2")], closed=closed)
    assert closed[status] == 1


def _draft(conn, *, lane: str, item_ref: str, cid, shadow: bool = False, text: str = OFFER_TEXT) -> int:
    from ruby import store
    return store.create_offer(conn, tag="H1", lane=lane, item_ref=item_ref, text=text, now=T_DRAFT, band="weekday",
                              candidate_id=cid, expires_at=T_DRAFT + timedelta(hours=3), shadow=shadow)


def _fresh(caplog) -> list:
    return [r for r in caplog.records if LINE.search(r.getMessage())]


def _send(conn, data, oid, caplog, **kw) -> dict:
    """Run the real deliver_offer once; return everything observable about the send."""
    from ruby import sender
    from ruby.validate import Verdict
    seen_before_transport: list[int] = []
    tg = FakeTelegram(on_call=lambda _u, _p: seen_before_transport.append(len(_fresh(caplog))))
    caplog.clear()
    cand_before = [tuple(r) for r in conn.execute("SELECT * FROM candidates ORDER BY id")]
    out = sender.deliver_offer(conn, oid, data=data, now=T_SEND, transport=tg,
                               revalidate=kw.pop("revalidate", lambda _t: Verdict(True)), work_taint=False, **kw)
    recs = _fresh(caplog)
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731
    return {
        "out": out,
        "texts": tg.texts(),
        "seen_before_transport": seen_before_transport,
        "offer_state": one(f"SELECT state FROM offers WHERE id = {int(oid)}"),
        "deliveries": [tuple(r) for r in conn.execute("SELECT transport, status, message_ref, error, chat_id, onboarding "
                                                      "FROM deliveries ORDER BY id")],
        "alerts": one("SELECT count(*) FROM send_alerts"),
        "ledger": [tuple(r) for r in conn.execute("SELECT surface, kind, counted FROM send_ledger ORDER BY id")],
        "candidates_unchanged": cand_before == [tuple(r) for r in conn.execute("SELECT * FROM candidates ORDER BY id")],
        "records": recs,
        "codes": [LINE.search(r.getMessage()).group(1) for r in recs],
    }


def _case(tmp_path, monkeypatch, caplog, name, *, offer_lane="personal", cand_lane="personal", link=True,
          same_ref=True, settle_at=T_DONE, settle_status="done", candidate=True) -> dict:
    data, conn = _world(tmp_path, monkeypatch, name)
    try:
        cid = ref = None
        if candidate:
            cid, ref = _scan_item(conn, lane=cand_lane)
        if not same_ref or ref is None:
            ref = "scan:000000000000000000000000"   # a different item than the linked one
        if settle_at is not None and settle_at < T_DRAFT and cid is not None:
            _settle(conn, cid, settle_at, settle_status)
        oid = _draft(conn, lane=offer_lane, item_ref=ref, cid=cid if link else None)
        if settle_at is not None and settle_at >= T_DRAFT and cid is not None:
            _settle(conn, cid, settle_at, settle_status)
        return _send(conn, data, oid, caplog)
    finally:
        conn.close()


def _same_send(a: dict, b: dict) -> None:
    """Observation only: everything but the freshness code is identical to the paired control."""
    for k in ("out", "texts", "offer_state", "deliveries", "alerts", "ledger"):
        assert a[k] == b[k], k


def _one_clean_line(res: dict) -> str:
    assert len(res["records"]) == 1, res["codes"]            # exactly one observation per send attempt
    rec = res["records"][0]
    msg = rec.getMessage()
    assert EXACT.match(msg), msg                               # the fixed code only: no id, tag, ref or text
    assert rec.levelno == logging.INFO
    for leak in ("H1", "scan:", OFFER_TEXT, ITEM_TEXT, "m:1", "m:2", "library"):
        assert leak not in msg
    assert res["seen_before_transport"] in ([], [1])           # logged before the transport is reached
    assert res["candidates_unchanged"]                         # the assessment wrote nothing to the evidence
    return res["codes"][0]


# ---------- active / stale / unknown, paired with an unchanged send ----------

@pytest.fixture
def control(tmp_path, monkeypatch, caplog):
    caplog.set_level(logging.INFO)
    return _case(tmp_path, monkeypatch, caplog, "control", settle_at=None)


def test_active_linked_personal_item_is_current_and_sends(control):
    assert control["out"] == "confirmed" and len(control["texts"]) == 1
    assert _one_clean_line(control) == "current"


def test_done_after_draft_is_stale_but_the_send_is_unchanged(tmp_path, monkeypatch, caplog, control):
    res = _case(tmp_path, monkeypatch, caplog, "stale")
    _same_send(res, control)
    assert res["out"] == "confirmed" and len(res["texts"]) == 1   # observation only: still sent, once
    assert _one_clean_line(res) == "stale"


def test_offer_with_no_linked_evidence_is_unknown_never_assumed_done(tmp_path, monkeypatch, caplog, control):
    res = _case(tmp_path, monkeypatch, caplog, "nolink", candidate=False, settle_at=None)
    _same_send(res, control)
    assert _one_clean_line(res) == "unknown"


@pytest.mark.parametrize("name,kw", [
    ("mismatched_ref", {"same_ref": False}),                 # linked candidate is another item
    ("unlinked_same_ref", {"link": False}),                  # same ref but no link from the offer
    ("candidate_work_lane", {"cand_lane": "work"}),          # evidence row is WORK, offer personal
])
def test_done_evidence_without_exact_personal_identity_is_never_stale(tmp_path, monkeypatch, caplog, control,
                                                                      name, kw):
    res = _case(tmp_path, monkeypatch, caplog, name, **kw)
    _same_send(res, control)
    code = _one_clean_line(res)
    assert code in CODES and code != "stale"


def test_work_lane_offer_with_done_evidence_is_never_stale_and_still_held(tmp_path, monkeypatch, caplog):
    caplog.set_level(logging.INFO)
    ctl = _case(tmp_path, monkeypatch, caplog, "work_ctl", offer_lane="work", cand_lane="work", settle_at=None)
    res = _case(tmp_path, monkeypatch, caplog, "work_done", offer_lane="work", cand_lane="work")
    _same_send(res, ctl)
    assert res["texts"] == []                                # WORK text never reaches Telegram, either way
    code = _one_clean_line(res)
    assert code in CODES and code != "stale"


def test_open_item_with_unrelated_settlement_is_not_stale(tmp_path, monkeypatch, caplog, control):
    """A different item settled done; the linked item stays open."""
    data, conn = _world(tmp_path, monkeypatch, "other_done")
    try:
        cid, ref = _scan_item(conn)
        other, _ = _scan_item(conn, msg="m:9")
        oid = _draft(conn, lane="personal", item_ref=ref, cid=cid)
        _settle(conn, other, T_DONE)
        assert conn.execute("SELECT status FROM candidates WHERE id = ?", (cid,)).fetchone()[0] == "open"
        res = _send(conn, data, oid, caplog)
    finally:
        conn.close()
    _same_send(res, control)
    assert _one_clean_line(res) == "current"


# ---------- placement: after the gates, before the claim ----------

@pytest.mark.parametrize("gate", ["shadow", "held", "validator"])
def test_refused_at_a_gate_logs_no_freshness(tmp_path, monkeypatch, caplog, gate):
    from ruby import paths
    from ruby.validate import Verdict
    caplog.set_level(logging.INFO)
    data, conn = _world(tmp_path, monkeypatch, gate)
    try:
        cid, ref = _scan_item(conn)
        oid = _draft(conn, lane="personal", item_ref=ref, cid=cid, shadow=gate == "shadow")
        _settle(conn, cid, T_DONE)
        kw = {}
        if gate == "held":
            paths.hold_path(data).write_text("held\n")
        if gate == "validator":
            kw["revalidate"] = lambda _t: Verdict(False, "invented_rule")
        r = _send(conn, data, oid, caplog, **kw)
    finally:
        conn.close()
    assert r["out"] == {"shadow": "refused:shadow_offer", "held": "refused:held", "validator": "refused:validator"}[gate]
    assert r["records"] == [] and r["texts"] == [] and r["deliveries"] == []


def test_freshness_is_logged_before_the_transport_is_reached(tmp_path, monkeypatch, caplog):
    caplog.set_level(logging.INFO)
    res = _case(tmp_path, monkeypatch, caplog, "order")
    assert res["texts"] and res["seen_before_transport"] == [1]


# ---------- inventory: the six production callers all go through deliver_offer ----------

EXPECTED_CALLERS = {("ruby/acting.py", 1), ("ruby/judge_tick.py", 1), ("ruby/mission_bridge.py", 1),
                    ("ruby/prep_offers.py", 1), ("ruby/rhythm.py", 2)}


def _calls(name: str) -> dict:
    found: dict = {}
    for path in sorted(CORE.rglob("*.py")):
        rel = path.relative_to(CORE).as_posix()
        if rel.startswith(("tests/", "examples/")):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        n = sum(1 for node in ast.walk(tree) if isinstance(node, ast.Call)
                and ((isinstance(node.func, ast.Attribute) and node.func.attr == name)
                     or (isinstance(node.func, ast.Name) and node.func.id == name)))
        if n:
            found[rel] = n
    return found


def test_six_production_callers_share_deliver_offer_and_only_it_claims():
    callers = _calls("deliver_offer")
    assert set(callers.items()) == EXPECTED_CALLERS and sum(callers.values()) == 6
    assert _calls("claim_send") == {"ruby/sender.py": 1}       # no caller claims an offer around the shared gate
    src = (CORE / "ruby" / "sender.py").read_text(encoding="utf-8")
    fn = next(n for n in ast.walk(ast.parse(src)) if isinstance(n, ast.FunctionDef) and n.name == "deliver_offer")
    body = ast.get_source_segment(src, fn) or ""
    assert "freshness" in body                                 # the observation lives in the shared function

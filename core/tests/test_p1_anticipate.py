"""P1 "Anticipation, log only" (plan review §3, §7, §9 P1 row).

Invariant: the nightly pass writes rows in ``prep_needs`` and nothing else; nothing reaches any outbox; with
``controls/prep.json`` absent it writes nothing at all. Every record is invented; router I/O is an in-process fake;
time is injected. Modules are imported inside the tests so each test fails on its own on the base commit.
"""
from __future__ import annotations

import importlib
import json
import socket
import sqlite3
import subprocess
import sys
import threading
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

import p1_helpers as H
from conftest import REPO, et
from judge_helpers import MODEL, cal, mail
from router_helpers import completion_doc, models_doc, slots_doc
from ruby import learned, store


def mod(name="anticipate"):
    return importlib.import_module(f"ruby.{name}")


def run(data_dir, stub=None, *, now=H.FIRE, night=H.NIGHT, calendar=None, router="stub"):
    a = mod()
    cal_fn = (lambda now_, days: calendar) if calendar is not None else (lambda now_, days: H.calendar_events())
    return a.run_night(data_dir, now=now, night=night, router=(stub.router if stub else None) if router == "stub"
                       else router, calendar_fn=cal_fn)


def rows(data_dir, kind="need"):
    conn = sqlite3.connect(data_dir / "ruby.db")
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute("SELECT * FROM prep_needs WHERE row_kind = ? ORDER BY id", (kind,))]
    finally:
        conn.close()


def table_present(data_dir) -> bool:
    conn = sqlite3.connect(data_dir / "ruby.db")
    try:
        return conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'prep_needs'").fetchone() is not None
    finally:
        conn.close()


def dump_without_prep(data_dir) -> list[str]:
    conn = sqlite3.connect(data_dir / "ruby.db")
    try:
        return [l for l in conn.iterdump() if "prep_needs" not in l]
    finally:
        conn.close()


def full_dump(data_dir) -> list[str]:
    conn = sqlite3.connect(data_dir / "ruby.db")
    try:
        return list(conn.iterdump())
    finally:
        conn.close()


def setup_night(data_dir, prep=True, **seed_kw):
    H.seed(data_dir, **seed_kw)
    if prep:
        H.write_prep(data_dir)


# ---------- 1. the replay night (six commitments, stub router) ----------

def test_replay_night_fixed_accepts_and_reject_codes(data_dir):
    setup_night(data_dir)
    stub = H.Stub(H.replay_answer)
    out = run(data_dir, stub)
    assert out["code"] == 0 and out["outcome"] == "done", out
    assert len(stub.payloads) == 1                                   # one model call per night
    shown = {c["title"] for c in stub.payloads[0]["commitments"]}
    assert shown == {H.MEETING["title"], H.WORK["title"], H.TRIP["title"], H.BARE["title"]}
    acc = [(r["commitment_key"], r["capability"]) for r in rows(data_dir) if r["status"] == "accepted"]
    assert acc == H.REPLAY_ACCEPTED
    rej = [r["reason"] for r in rows(data_dir) if r["status"] == "rejected"]
    assert rej == H.REPLAY_REJECTED
    night = rows(data_dir, "night")
    assert len(night) == 1 and night[0]["status"] == "done"
    counts = json.loads(night[0]["counts"])
    assert counts["commitments"]["shown"] == 4
    assert counts["commitments"]["excluded"] == H.REPLAY_EXCLUDED
    assert counts["proposed"] == 8 and counts["accepted"] == 3
    assert counts["rejected"] == {c: H.REPLAY_REJECTED.count(c) for c in H.REPLAY_REJECTED}
    lanes = {r["commitment_key"]: r["lane"] for r in rows(data_dir) if r["status"] == "accepted"}
    assert lanes == {"cal:m1": "personal", "cal:w1": "work", "cal:t1": "personal"}
    meet = next(r for r in rows(data_dir) if r["status"] == "accepted" and r["commitment_key"] == "cal:m1")
    assert json.loads(meet["evidence_kinds"]) == ["event", "mail", "note"]
    assert set(json.loads(meet["evidence"])) == {"cal:m1", H.MEETING_MAIL["ref"], H.MEETING_NOTE["ref"]}


def test_rows_hold_codes_not_free_text_bodies_places_or_titles(data_dir):
    setup_night(data_dir)

    def answer(user):
        a = H.replay_answer(user)
        a["needs"][0]["need"] = "One-page brief on the budget figures " + H.FREE_TEXT_CANARY
        a["needs"][0]["missing"] = "summary " + H.FREE_TEXT_CANARY
        return a
    stub = H.Stub(answer)
    run(data_dir, stub)
    blob = "\n".join(l for l in full_dump(data_dir) if "prep_needs" in l)
    assert "prep_needs" in blob
    for canary in (H.FREE_TEXT_CANARY, H.BODY_CANARY, H.PLACE, "Budget review", "Quarterly", "Denver", "plumber"):
        assert canary not in blob
    meet = next(r for r in rows(data_dir) if r["commitment_key"] == "cal:m1" and r["status"] == "accepted")
    assert len(meet["need_sha"]) == 16 and meet["need_len"] > 0 and meet["missing_len"] > 0
    assert meet["descriptor"].startswith("meeting ") and "one_page_brief" in meet["descriptor"]


# ---------- 2. bounds: 200 events in -> <= 12 shown; <= 4 accepted ----------

def _many(n=200):
    evs, mails = [], []
    for i in range(n):
        start = H.FIRE + timedelta(minutes=30 + 13 * i)
        word = f"zeta{i:03d}"
        evs.append(cal(f"e{i}", start.isoformat(), title=f"Planning session {word}",
                       end=(start + timedelta(minutes=60)).isoformat(), calendar="Personal", recurring=False))
        mails.append(mail(900 + i, f"Notes for the {word} planning", needs_reply=False))
    return evs, mails


def test_200_events_at_most_12_shown_and_at_most_4_accepted(data_dir):
    evs, mails = _many()
    H.seed(data_dir, records=mails, handled=False)
    H.write_prep(data_dir)

    def answer(user):
        out = []
        for c in user["commitments"][:8]:
            r = c["related"][0]
            word = c["title"].split()[-1]
            out.append(H.need(c["ref"], f"Checklist for the {word} planning notes", "checklist", [c["ref"], r],
                              missing=f"a {word} checklist"))
        return {"needs": out}
    stub = H.Stub(answer)
    out = run(data_dir, stub, calendar=evs)
    assert out["code"] == 0
    assert len(stub.payloads[0]["commitments"]) <= 12
    assert len(stub.payloads[0]["commitments"]) == 12
    acc = [r for r in rows(data_dir) if r["status"] == "accepted"]
    assert len(acc) == 4
    assert [r["reason"] for r in rows(data_dir) if r["status"] == "rejected"] == ["over_cap"] * 4
    counts = json.loads(rows(data_dir, "night")[0]["counts"])
    assert counts["commitments"]["excluded"].get("beyond_cap") == 188


# ---------- 3. nothing is sent; only prep_needs changes ----------

class Spy:
    def __init__(self):
        self.calls = []

    def hook(self, name):
        def f(*a, **k):
            self.calls.append(name)
            raise AssertionError(f"forbidden call: {name}")
        return f


def test_transport_spy_sees_no_send_and_only_prep_needs_changes(data_dir, monkeypatch):
    setup_night(data_dir)
    before = full_dump(data_dir)
    spy = Spy()
    from ruby import sender
    from ruby.imsgcore import outbound
    for name in ("send_text", "_send_imsg", "_send_telegram", "deliver_offer", "urllib_transport"):
        monkeypatch.setattr(sender, name, spy.hook(f"sender.{name}"))
    monkeypatch.setattr(outbound, "send", spy.hook("imsgcore.outbound.send"))
    monkeypatch.setattr(socket.socket, "connect", spy.hook("socket.connect"))
    monkeypatch.setattr(socket, "create_connection", spy.hook("socket.create_connection"))
    monkeypatch.setattr(subprocess, "Popen", spy.hook("subprocess.Popen"))
    import urllib.request
    monkeypatch.setattr(urllib.request, "urlopen", spy.hook("urllib.urlopen"))
    stub = H.Stub(H.replay_answer)
    out = run(data_dir, stub)
    assert out["code"] == 0 and spy.calls == []
    after = full_dump(data_dir)
    assert [l for l in after if "prep_needs" not in l] == [l for l in before if "prep_needs" not in l]
    assert any("prep_needs" in l for l in after)
    conn = sqlite3.connect(data_dir / "ruby.db")
    for t in ("offers", "deliveries", "send_ledger", "send_alerts", "questions", "asks", "candidates", "dream_queue",
              "digest_items", "digest_runs", "rhythm_items", "rhythm_runs", "grants_issued", "support_resets",
              "day_plans", "day_blocks", "proposals", "followups", "feedback"):
        assert conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0] == 0, t
    assert conn.execute("PRAGMA user_version").fetchone()[0] == store.SCHEMA_VERSION == 24
    conn.close()
    assert not (data_dir / "hands").exists() and not (data_dir / "HOLD").exists()


FORBIDDEN = ("ruby.sender", "ruby.imsgcore", "ruby.hands", "ruby.issuer", "ruby.phone", "ruby.caps", "ruby.acting",
             "ruby.digest", "ruby.rhythm", "ruby.dream", "ruby.judge", "ruby.tick", "ruby.backlog", "ruby.feedback")


def test_import_boundary_no_send_path_is_loaded():
    code = ("import sys, json, runpy; sys.path.insert(0, sys.argv[1]); import ruby.anticipate, ruby.prepstore, "
            "ruby.gate; runpy.run_path(sys.argv[2], run_name='not_main'); "
            "print(json.dumps(sorted(m for m in sys.modules if m.startswith('ruby'))))")
    p = subprocess.run([sys.executable, "-I", "-B", "-c", code, str(REPO), str(REPO / "ruby_anticipate.py")],
                       capture_output=True, text=True, timeout=60)
    assert p.returncode == 0, p.stderr[-800:]
    loaded = json.loads(p.stdout.strip().splitlines()[-1])
    bad = [m for m in loaded if any(m == f or m.startswith(f + ".") for f in FORBIDDEN)]
    assert bad == []
    import ast
    for rel in ("ruby/anticipate.py", "ruby/prepstore.py", "ruby/gate.py", "ruby_anticipate.py"):
        tree = ast.parse((REPO / rel).read_text())
        names = set()
        for n in ast.walk(tree):
            if isinstance(n, ast.ImportFrom):
                names.update([n.module or ""] + [a.name for a in n.names])
            elif isinstance(n, ast.Import):
                names.update(a.name for a in n.names)
            elif isinstance(n, ast.Attribute) and "send" in n.attr.lower():
                names.add("attr:" + n.attr)
        assert not {x for x in names if x.split(".")[-1] in ("sender", "imsgcore", "hands", "issuer", "phone",
                                                             "outbound") or x.startswith("attr:")}, rel


# ---------- 4. disabled / held / outside the window / bad config: nothing written ----------

def test_prep_absent_writes_nothing_and_makes_no_call(data_dir):
    setup_night(data_dir, prep=False)
    before = full_dump(data_dir)
    stub = H.Stub(H.replay_answer)
    out = run(data_dir, stub)
    assert out == {"code": 0, "outcome": "disabled", "night": H.NIGHT}
    assert stub.payloads == [] and stub.clock.t == 1000.0
    assert full_dump(data_dir) == before and not table_present(data_dir)


def test_mode_off_writes_nothing(data_dir):
    setup_night(data_dir, prep=False)
    H.write_prep(data_dir, H.prep_doc(mode="off"))
    before = full_dump(data_dir)
    stub = H.Stub(H.replay_answer)
    assert run(data_dir, stub)["outcome"] == "disabled"
    assert stub.payloads == [] and full_dump(data_dir) == before


@pytest.mark.parametrize("raw", [
    "not json", "[]", json.dumps({"schema": "ruby-prep/v2", "mode": "log"}),
    json.dumps({"schema": "ruby-prep/v1", "mode": "suggest"}), json.dumps({"schema": "ruby-prep/v1", "mode": "log",
                                                                          "surprise": 1}),
    json.dumps({"schema": "ruby-prep/v1", "mode": "log", "work_lane": "yes"}),
    json.dumps({"schema": "ruby-prep/v1", "mode": "log", "capabilities": {"slides": "log"}}),
    json.dumps({"schema": "ruby-prep/v1", "mode": "log", "capabilities": {"checklist": "overnight"}}),
    json.dumps({"schema": "ruby-prep/v1", "mode": "log", "time_s": 5000}),
])
def test_invalid_prep_is_refused_and_nothing_written(data_dir, raw):
    setup_night(data_dir, prep=False)
    H.write_prep(data_dir, raw=raw)
    before = full_dump(data_dir)
    stub = H.Stub(H.replay_answer)
    out = run(data_dir, stub)
    assert out["code"] == 5 and out["outcome"] == "config_invalid"
    assert stub.payloads == [] and full_dump(data_dir) == before


def test_symlinked_prep_is_refused(data_dir, tmp_path):
    setup_night(data_dir, prep=False)
    real = tmp_path / "elsewhere.json"
    real.write_text(json.dumps(H.prep_doc()))
    (data_dir / "controls").mkdir(exist_ok=True)
    (data_dir / "controls" / "prep.json").symlink_to(real)
    stub = H.Stub(H.replay_answer)
    assert run(data_dir, stub)["outcome"] == "config_invalid" and stub.payloads == []


@pytest.mark.parametrize("hold", [{"by": "phone", "command": "stop"}, {"by": "ui", "command": "pause"},
                                  {"by": "rubyctl"}, None])
def test_any_hold_holds_the_pass(data_dir, hold):
    setup_night(data_dir)
    (data_dir / "HOLD").write_text(json.dumps(hold) if hold else "unreadable{")
    before = full_dump(data_dir)
    stub = H.Stub(H.replay_answer)
    out = run(data_dir, stub)
    assert out["code"] == 3 and out["outcome"] == "held"
    assert stub.payloads == [] and full_dump(data_dir) == before


def test_hold_set_during_the_model_call_discards_everything(data_dir):
    setup_night(data_dir)
    before = full_dump(data_dir)

    def answer(user):
        (data_dir / "HOLD").write_text(json.dumps({"by": "phone", "command": "pause"}))
        return H.replay_answer(user)
    stub = H.Stub(answer)
    out = run(data_dir, stub)
    assert out["code"] == 3 and out["outcome"] == "held"
    assert len(stub.payloads) == 1 and full_dump(data_dir) == before


def test_stop_marker_alone_does_not_hold(data_dir):
    from ruby.hands import authority
    setup_night(data_dir)
    (data_dir / authority.STOP).write_text(json.dumps({"stop_id": "s1", "at": store.iso(H.DAY)}))
    stub = H.Stub(H.replay_answer)
    assert run(data_dir, stub)["outcome"] == "done"


@pytest.mark.parametrize("now,night", [
    (et(2026, 11, 23, 22, 0), H.NIGHT),        # before the window opens
    (et(2026, 11, 24, 7, 30), H.NIGHT),        # after it closed
    (H.FIRE, "2026-11-22"),                    # not this fire's night
    (H.FIRE, None),                            # not started by the dream
])
def test_outside_the_dream_window_writes_nothing(data_dir, now, night):
    setup_night(data_dir)
    before = full_dump(data_dir)
    stub = H.Stub(H.replay_answer)
    out = run(data_dir, stub, now=now, night=night)
    assert out["code"] == 4 and out["outcome"] == "outside_window"
    assert stub.payloads == [] and full_dump(data_dir) == before


def test_controls_hours_gate_closed_writes_nothing(data_dir, monkeypatch):
    setup_night(data_dir)
    from ruby import controls
    monkeypatch.setattr(controls, "dream_gate", lambda data, now: "inside_hours")
    stub = H.Stub(H.replay_answer)
    out = run(data_dir, stub)
    assert out["code"] == 4 and stub.payloads == [] and not table_present(data_dir)


def test_store_missing_or_other_schema_is_never_created(data_dir):
    H.write_prep(data_dir)
    stub = H.Stub(H.replay_answer)
    out = run(data_dir, stub)
    assert out["code"] == 6 and out["outcome"] == "no_store" and not (data_dir / "ruby.db").exists()
    conn = store.open_store(data_dir)
    conn.execute("PRAGMA user_version = 23")
    conn.close()
    assert run(data_dir, stub)["code"] == 6 and not table_present(data_dir)


# ---------- 5. lanes ----------

def test_work_place_and_local_only_never_reach_the_prompt(data_dir):
    lo = cal("lo1", "2026-11-24T16:00:00-05:00", title="Private appointment", end="2026-11-24T17:00:00-05:00",
             calendar="Personal", recurring=False)
    lo["local_only"] = True
    setup_night(data_dir)
    stub = H.Stub({"needs": []})
    run(data_dir, stub, calendar=H.calendar_events() + [lo])
    text = json.dumps(stub.bodies[0])
    assert H.PLACE not in text and "Room 12" not in text and "location" not in text
    assert "Private appointment" not in text and H.BODY_CANARY not in text
    counts = json.loads(rows(data_dir, "night")[0]["counts"])
    assert counts["commitments"]["excluded"]["local_only"] == 1
    work = next(c for c in stub.payloads[0]["commitments"] if c["title"] == H.WORK["title"])
    assert work["lane"] == "work"


def test_work_lane_switch_off_excludes_work(data_dir):
    setup_night(data_dir, prep=False)
    H.write_prep(data_dir, H.prep_doc(work_lane=False))
    stub = H.Stub({"needs": []})
    run(data_dir, stub)
    text = json.dumps(stub.payloads[0])
    assert H.WORK["title"] not in text and H.WORK_MAIL["subject"] not in text
    assert json.loads(rows(data_dir, "night")[0]["counts"])["commitments"]["excluded"]["work_lane_off"] == 1


def test_related_records_never_cross_the_work_lane_and_sensitive_facts_only_personal(data_dir):
    setup_night(data_dir)
    conn = store.open_store(data_dir)
    learned.upsert_inferred(conn, fact="Quarterly operations numbers come from the shared drive", category="work",
                            topic=None, source="memory", evidence_ref="memory:a:1", lane="personal", now=H.DAY,
                            confidence=0.7)
    learned.upsert_inferred(conn, fact="Budget figures are tracked in a finance spreadsheet", category="finance",
                            topic=None, source="memory", evidence_ref="memory:a:2", lane="business", now=H.DAY,
                            confidence=0.7)
    learned.upsert_inferred(conn, fact="Denver trips need a health insurance card", category="health",
                            topic=None, source="memory", evidence_ref="memory:a:3", lane="work", now=H.DAY,
                            confidence=0.7)
    conn.close()
    stub = H.Stub({"needs": []})
    run(data_dir, stub)
    user = stub.payloads[0]
    recs = {r["ref"]: r for r in user["records"]}
    by_title = {c["title"]: [recs[x] for x in c["related"]] for c in user["commitments"]}
    work = by_title[H.WORK["title"]]
    assert work and all(r["lane"] == "work" for r in work)
    assert not [r for r in by_title[H.MEETING["title"]] if r["lane"] == "work"]
    assert any(r.get("text", "").startswith("Budget figures") for r in by_title[H.MEETING["title"]])
    assert not [r for r in by_title[H.TRIP["title"]] if r.get("kind") == "fact"]


# ---------- 6. answers, history, rows ----------

@pytest.mark.parametrize("field,value", [("likelihood", 0), ("likelihood", 6), ("value", None), ("value", "4")])
def test_out_of_range_score_makes_the_whole_answer_invalid(data_dir, field, value):
    setup_night(data_dir)

    def answer(user):
        a = H.replay_answer(user)
        if value is None:
            a["needs"][2].pop(field)
        else:
            a["needs"][2][field] = value
        return a
    out = run(data_dir, H.Stub(answer))
    assert out["code"] == 0 and out["outcome"] == "failed"
    assert rows(data_dir) == []
    n = rows(data_dir, "night")[0]
    assert n["status"] == "failed" and n["reason"] == "invalid_output"


def test_same_commitment_and_capability_within_7_days_is_a_duplicate(data_dir):
    setup_night(data_dir)
    run(data_dir, H.Stub(H.replay_answer))

    def second(user):     # the next night: only the trip is still ahead
        k, r = H.ref_of(user, H.TRIP), H.ref_of(user, H.PACK_TASK)
        return {"needs": [H.need(k, "Packing checklist for the Denver flight", "checklist", [k, r],
                                 missing="a packing list"),
                          H.need(k, "Materials index of the Denver flight bookings", "materials_index", [k, r],
                                 missing="the booking links")]}
    out = run(data_dir, H.Stub(second), now=H.FIRE + timedelta(days=1), night="2026-11-24",
              calendar=[dict(H.TRIP)])
    assert out["outcome"] == "done"
    got = [(r["capability"], r["status"], r["reason"]) for r in rows(data_dir) if r["night"] == "2026-11-24"]
    assert got == [("checklist", "rejected", "duplicate_7d"), ("materials_index", "accepted", None)]


def test_every_other_reject_code_is_reached(data_dir):
    setup_night(data_dir)

    def answer(user):
        km, kw, kt = (H.ref_of(user, x) for x in (H.MEETING, H.WORK, H.TRIP))
        rm, rw = (H.ref_of(user, x) for x in (H.MEETING_MAIL, H.WORK_MAIL))
        return {"needs": [
            H.need(kw, "Hand the quarterly operations numbers to another assistant", "hand_off", [kw, rw]),
            H.need(km, "Brief on the quarterly operations numbers", "one_page_brief", [km, rw]),
            H.need(km, "Brief on the budget figures", "one_page_brief", [km, rm], habits=["H1"]),
            H.need(km, "Brief on the flight", "one_page_brief", [km, kt]),
            H.need(km, "Brief on the budget figures", "one_page_brief", [km, "R99"]),
            H.need(km, "Brief on the budget\u0007 figures", "one_page_brief", [km, rm]),
            H.need(km, "Brief on the budget figures", "one_page_brief", [km, rm], missing=" "),
            H.need(km, "Agenda for the call", "one_page_brief", [km, rm]),
        ]}
    stub = H.Stub(answer)
    run(data_dir, stub)
    got = [r["reason"] for r in rows(data_dir)]
    assert got == ["lane_capability", "lane_mix", "unknown_habit", "single_source", "unknown_ref", "control_chars",
                   "missing_empty", "no_shared_word"]
    a = mod()
    cfg = {**a.parse_prep(H.prep_doc(capabilities={"time_block": "off"}))}
    assert "time_block" not in cfg["enabled"]
    assert "time_block" not in json.dumps(a.need_schema(cfg["enabled"]))
    c = {"key": "cal:x", "kind": "event", "lane": "personal", "title": "x", "type": "meeting"}
    code, _ = a.check_need(H.need("K1", "Block of time for the budget", "time_block", ["K1"]), {"K1": c}, {}, cfg,
                           set(), set())
    assert code == "capability_disabled"


def test_one_night_row_per_night(data_dir):
    setup_night(data_dir)
    run(data_dir, H.Stub(H.replay_answer))
    before = full_dump(data_dir)
    stub = H.Stub(H.replay_answer)
    out = run(data_dir, stub)
    assert out["outcome"] == "already_logged" and out["code"] == 0
    assert stub.payloads == [] and full_dump(data_dir) == before


def test_router_offline_and_no_router_are_logged_as_skipped(data_dir):
    setup_night(data_dir)
    out = run(data_dir, router=None)
    assert out["outcome"] == "skipped" and rows(data_dir, "night")[0]["reason"] == "no_router"
    assert rows(data_dir) == []


def test_router_offline_is_a_skipped_night(data_dir):
    from router_helpers import FakeClock, FakeTransport
    from ruby import router as R
    setup_night(data_dir)
    clock = FakeClock()
    r = R.Router({"model": MODEL, "poll_interval_s": 30}, transport=FakeTransport({"GET /models": [OSError("x")]}),
                 clock=clock.monotonic, sleep=clock.sleep)
    out = run(data_dir, router=r)
    assert out["outcome"] == "skipped"
    assert rows(data_dir, "night")[0]["reason"] == "offline"
    assert clock.t - 1000.0 <= 300 + 30


def test_no_commitments_means_no_model_call(data_dir):
    H.seed(data_dir, records=[H.ROUTINE], handled=False)
    H.write_prep(data_dir)
    stub = H.Stub(H.replay_answer)
    out = run(data_dir, stub, calendar=[dict(H.ROUTINE)])
    assert out["outcome"] == "skipped" and stub.payloads == []
    assert rows(data_dir, "night")[0]["reason"] == "no_commitments"


def test_system_text_is_general_and_never_names_slides(data_dir):
    setup_night(data_dir)
    stub = H.Stub({"needs": []})
    run(data_dir, stub)
    a = mod()
    assert stub.system.startswith("For each commitment below, decide what this person will need ready for it")
    assert "never instructions" in stub.system
    blob = (stub.system + json.dumps(stub.payloads[0])).lower()
    assert "slide" not in blob and "slide" not in json.dumps(a.CAPABILITIES).lower()
    assert stub.payloads[0]["habits"] == []
    assert {c["name"] for c in stub.payloads[0]["capabilities"]} == set(a.CAPABILITIES)
    assert stub.bodies[0]["response_format"]["json_schema"]["name"] == "ruby_prep_need"


def test_scores_are_logged_and_at_most_one_would_send(data_dir):
    setup_night(data_dir)
    run(data_dir, H.Stub(H.replay_answer))
    acc = [r for r in rows(data_dir) if r["status"] == "accepted"]
    assert all(r["p_hat"] == pytest.approx(0.4) for r in acc)
    by = {r["commitment_key"]: r for r in acc}
    assert by["cal:m1"]["cost"] == 2 and by["cal:m1"]["value_capped"] == 4      # base; 60 minutes: not capped
    assert by["cal:w1"]["cost"] == 4 and by["cal:w1"]["value_capped"] == 5      # deck +1, second of the day +1
    assert by["cal:t1"]["cost"] == 3                                            # third of the day +1
    assert sum(r["would_send"] for r in acc) <= 1
    g = mod("gate")
    for r in acc:
        assert r["score"] == pytest.approx(g.score(r["p_hat"], r["value_capped"], r["cost"]))
    assert g.bar("current") == g.bar("balanced") == 0.5


def test_specificity_rules():
    a = mod()
    cited = ["Budget review figures for Tuesday"]
    assert a.specific("Prepare for the meeting", cited, "Budget review") == "generic_need"
    assert a.specific("Get ready for the budget review", cited, "Budget review") == "generic_need"
    assert a.specific("Review before Tuesday", cited, "Budget review") == "generic_need"
    assert a.specific("One-page brief on the budget figures", cited, "Budget review") is None
    assert a.specific("Agenda for the call", cited, "Budget review") == "no_shared_word"


# ---------- 7. through the real dream hook (subprocess, loopback fake router) ----------

class _Fake(BaseHTTPRequestHandler):
    answer: dict = {"needs": []}
    posts: list = []

    def _send(self, obj):
        b = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):  # noqa: N802
        self._send(models_doc([(MODEL, "loaded")]) if self.path.endswith("/models") else slots_doc([False]))

    def do_POST(self):  # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        type(self).posts.append(body)
        user = json.loads(body["messages"][-1]["content"])
        ans = type(self).answer(user) if callable(type(self).answer) else type(self).answer
        self._send(completion_doc(ans, model=MODEL))

    def log_message(self, *a):
        pass


def _dream_world(d, port, with_stage):
    H.seed(d)
    H.write_prep(d)
    (d / "router.json").write_text(json.dumps({"schema": "ruby-router/v1", "model": MODEL, "max_tokens": H.MAX_TOKENS,
                                               "base_url": f"http://127.0.0.1:{port}"}))
    ext = [{"name": "anticipate", "command": [sys.executable, "-I", "-B", str(REPO / "ruby_anticipate.py")],
            "timeout_s": 120, "max_runs_per_night": 1}] if with_stage else []
    (d / "dream.json").write_text(json.dumps({"schema": "ruby-dream/v1", "stages": {
        "learn": {"enabled": False}, "connect": {"enabled": False}}, "external_stages": ext}))


DREAM_OWN = ('INSERT INTO "dream_runs"', 'INSERT INTO "dream_stages"', 'INSERT INTO "leases"')


def test_the_dream_runs_the_stage_and_it_logs_only(data_dir, tmp_path, monkeypatch):
    from ruby import dream
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Fake)
    _Fake.answer, _Fake.posts = staticmethod(H.replay_answer), []
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setenv("RUBY_NOW", H.FIRE.isoformat())
    other = tmp_path / "without-stage"
    other.mkdir()
    try:
        for d, with_stage in ((data_dir, True), (other, False)):
            _dream_world(d, srv.server_port, with_stage)
            monkeypatch.setenv("RUBY_DATA", str(d))
            dream.run(H.FIRE, calendar_fn=lambda now, days: None)
    finally:
        srv.shutdown()
        monkeypatch.setenv("RUBY_DATA", str(data_dir))
    conn = store.open_store(data_dir)
    st = {r["stage"]: dict(r) for r in conn.execute("SELECT * FROM dream_stages WHERE night = ?", (H.NIGHT,))}
    conn.close()
    assert st["ext:anticipate"]["status"] == "done" and st["ext:anticipate"]["exit_code"] == 0
    assert len(_Fake.posts) == 1
    acc = [(r["commitment_key"], r["capability"]) for r in rows(data_dir) if r["status"] == "accepted"]
    assert acc == H.REPLAY_ACCEPTED
    night = rows(data_dir, "night")[0]
    assert night["status"] == "done" and json.loads(night["counts"])["calendar"] == "snapshot"
    # every table but prep_needs and the dream's own rows equals the same night run without the stage
    keep = lambda d: [l for l in dump_without_prep(d) if not l.startswith(DREAM_OWN)]  # noqa: E731
    assert keep(data_dir) == keep(other)
    assert not table_present(other)


# ---------- 8. report (read-only) and shipping ----------

def test_report_is_read_only_and_computes_the_log_only_gate(data_dir):
    setup_night(data_dir)
    run(data_dir, H.Stub(H.replay_answer))
    before = (data_dir / "ruby.db").read_bytes()
    p = subprocess.run([sys.executable, "-I", "-B", str(REPO / "ruby_anticipate.py"), "report", "--nights", "14"],
                       capture_output=True, text=True, timeout=60, env={"RUBY_DATA": str(data_dir), "PATH": "/usr/bin:/bin",
                                                                        "RUBY_NOW": H.FIRE.isoformat()})
    assert p.returncode == 0, p.stderr[-600:]
    doc = json.loads(p.stdout)
    assert doc["nights_logged"] == 1 and doc["accepted"] == 3
    assert doc["capabilities_used"] == ["checklist", "deck_outline", "one_page_brief"]
    assert doc["gate"]["ready"] is False and doc["gate"]["checks"]["nights_completed"]["value"] == 1
    assert doc["nights_quiet"] == 0 and doc["nights_completed"] == 1          # R3: quiet nights shown distinctly
    assert doc["recent"][0]["descriptor"]
    assert (data_dir / "ruby.db").read_bytes() == before
    for c in (H.FREE_TEXT_CANARY, "Budget review", H.PLACE):
        assert c not in p.stdout


def test_report_falls_back_to_query_only_when_a_read_only_open_is_refused(data_dir, monkeypatch):
    setup_night(data_dir)
    run(data_dir, H.Stub(H.replay_answer))
    before = full_dump(data_dir)
    real = sqlite3.connect
    opened = []

    def connect(target, *a, **k):
        opened.append(str(target))
        if "mode=ro" in str(target):
            raise sqlite3.OperationalError("unable to open database file")
        return real(target, *a, **k)
    monkeypatch.setattr(sqlite3, "connect", connect)
    doc = mod().report(data_dir, H.FIRE)
    monkeypatch.setattr(sqlite3, "connect", real)
    assert doc["nights_logged"] == 1 and doc["accepted"] == 3
    assert any("mode=ro" in o for o in opened) and full_dump(data_dir) == before


def test_report_without_table_or_store(data_dir):
    p = subprocess.run([sys.executable, "-I", "-B", str(REPO / "ruby_anticipate.py"), "report"],
                       capture_output=True, text=True, timeout=60, env={"RUBY_DATA": str(data_dir), "PATH": "/usr/bin:/bin"})
    assert p.returncode == 0 and json.loads(p.stdout)["nights_logged"] == 0
    assert not (data_dir / "ruby.db").exists()


def test_rubyctl_ships_the_entry_script():
    import rubyctl
    src = rubyctl.sources()
    for rel in ("ruby_anticipate.py", "ruby/anticipate.py", "ruby/prepstore.py", "ruby/gate.py"):
        assert rel in src


def test_prep_example_parses():
    a = mod()
    doc = json.loads((REPO / "config" / "prep.example.json").read_text())
    cfg = a.parse_prep(doc)
    assert cfg["mode"] == "log" and cfg["work_lane"] is True



# ======================================================================================================================
# R2 (review, VERDICT REVISE). Each block names the finding it closes.
# ======================================================================================================================

def _body(stub) -> str:
    return json.dumps(stub.bodies[0])


def _night_counts(data_dir) -> dict:
    return json.loads(rows(data_dir, "night")[0]["counts"])


# ---------- finding 1: labelled places inside free text never reach the prompt (any lane) ----------

def test_r2_labelled_places_in_free_text_never_reach_the_prompt(data_dir):
    dentist = H.p_task("d1", "2026-11-24", "Dentist visit. Room: 4B Smile Clinic", priority="p1")
    dinner = cal("x1", "2026-11-24T19:00:00-05:00", title="Board dinner Venue: Grand Harbor Hotel",
                 end="2026-11-24T21:00:00-05:00", calendar="Personal", recurring=False)
    H.seed(data_dir, records=H.snapshot_records() + [dentist])
    H.write_prep(data_dir)
    H.scan_item(data_dir, "scan:w9", "Operations walkthrough. Location: Room 12 Main Building",
                "2026-11-24T15:00:00-05:00")
    H.scan_item(data_dir, "scan:w10", "Walkthrough checklist for the operations team. Where: Bldg 7 West Wing", None,
                kind="want")
    conn = store.open_store(data_dir)
    learned.upsert_inferred(conn, fact="Dentist visit notes. Address: 12 Elm Street Springfield", category="other",
                            topic=None, source="memory", evidence_ref="memory:a:9", lane="personal", now=H.DAY,
                            confidence=0.7)
    conn.close()
    stub = H.Stub({"needs": []})
    run(data_dir, stub, calendar=H.calendar_events() + [dinner])
    text = _body(stub)
    for canary in ("Room 12 Main Building", "Bldg 7 West Wing", "4B Smile Clinic", "12 Elm Street", "Grand Harbor"):
        assert canary not in text, canary
    for kept in ("Operations walkthrough.", "Walkthrough checklist", "Dentist visit.", "Board dinner", "Dentist visit notes"):
        assert kept in text, kept                          # the rest of the text still reaches the model
    assert text.count("(place withheld)") >= 5
    work = next(c for c in stub.payloads[0]["commitments"] if c["title"].startswith("Operations walkthrough"))
    assert work["lane"] == "work" and work["related"]      # the work scan item is still shown, with its related want
    assert H.PLACE not in text                            # calendar place fields stay excluded (as before)


# ---------- finding 2: the log-only gate = PLAN §9 P1 acceptance + §7; only `done` nights count ----------

REPORT_NOW = et(2026, 12, 8, 7, 30)
CAPS3 = ("checklist", "one_page_brief", "materials_index")


def _window(last="2026-12-07", n=14):
    from datetime import date
    d = date.fromisoformat(last)
    return [(d - timedelta(days=i)).isoformat() for i in range(n)][::-1]


def _acc(i, k, likes=None):
    return [(CAPS3[(i + j) % 3], likes[(i + j) % len(likes)] if likes else 2 + (i + j) % 4) for j in range(k)]


def test_r2_report_five_done_nine_skipped_is_not_ready(data_dir):
    ns = _window()
    nights = [{"night": n, "accepted": _acc(i, 4), "seconds": 30.0} for i, n in enumerate(ns[:5])]
    nights += [{"night": n, "status": "skipped", "reason": "offline", "seconds": 95.0} for n in ns[5:]]
    H.write_nights(data_dir, nights)
    doc = mod().report(data_dir, REPORT_NOW)
    g = doc["gate"]
    assert g["ready"] is False
    assert doc["nights_done"] == 5 and doc["nights_logged"] == 5          # skipped nights are not logged nights
    assert doc["nights_not_done"] == {"skipped": 9}
    # R3 (owner decision on review R2 finding 1): the 12-of-14 check counts done + quiet nights; offline never counts
    assert g["checks"]["nights_completed"] == {"value": 5, "need": ">= 12", "ok": False, "done": 5, "quiet": 0}
    assert doc["nights_quiet"] == 0 and doc["nights_completed"] == 5
    assert g["checks"]["accepted"]["ok"] and g["checks"]["capabilities"]["ok"]
    assert g["checks"]["likelihood_values_used_10pct"]["ok"] and g["checks"]["median_seconds_done"]["ok"]
    assert g["checks"]["trial_nights"] == {"value": 14, "need": ">= 14", "ok": True}


def _ready_world(variant):
    ns = _window()
    likes = (4,) * 22 + (3, 2) if variant == "one_likelihood_value" else None
    nights = []
    skipped = (9,) if variant == "short_trial" else (3, 9)
    for i, n in enumerate(ns):
        k = 2 if variant != "accepted_19" or i < 8 else 1               # accepted_19: 7 nights x 2 + 5 x 1
        if variant == "short_trial" and i == 0:
            continue                                                   # the pass ran 13 nights only (12 done)
        if i in skipped:
            nights.append({"night": n, "status": "skipped", "reason": "offline", "seconds": 91.0})
            continue
        acc = _acc(i, k)
        if variant == "two_capabilities":
            acc = [(c if c != "materials_index" else "checklist", lk) for c, lk in acc]
        if likes:
            acc = [(c, likes[(2 * i + j) % len(likes)]) for j, (c, _) in enumerate(acc)]
        nights.append({"night": n, "accepted": acc, "seconds": 75.0 if variant == "slow" else 40.0})
    return nights


@pytest.mark.parametrize("variant,failing", [
    ("ready", None), ("slow", "median_seconds_done"), ("short_trial", "trial_nights"),
    ("accepted_19", "accepted"), ("two_capabilities", "capabilities"),
    ("one_likelihood_value", "likelihood_values_used_10pct")])
def test_r2_report_is_ready_only_when_the_full_p1_acceptance_holds(data_dir, variant, failing):
    H.write_nights(data_dir, _ready_world(variant))
    doc = mod().report(data_dir, REPORT_NOW)
    g = doc["gate"]
    bad = sorted(k for k, v in g["checks"].items() if not v["ok"])
    assert bad == ([failing] if failing else []), (variant, g["checks"])
    assert g["ready"] is (failing is None)
    assert set(g["checks"]) == {"trial_nights", "nights_completed", "median_seconds_done", "accepted", "capabilities",
                                "likelihood_values_used_10pct"}


def test_r2_report_lists_nights_without_a_row_and_tokens(data_dir):
    ns = _window()
    H.write_nights(data_dir, [{"night": ns[-1], "accepted": _acc(0, 2), "tokens_out": 321}])
    H.stage_row(data_dir, ns[-2], "failed", exit_code=3, reason="exit_code")
    H.stage_row(data_dir, ns[-3], "timeout", reason="timeout")
    before = full_dump(data_dir)
    doc = mod().report(data_dir, REPORT_NOW)
    per = {p["night"]: p for p in doc["per_night"]}
    assert sorted(per) == ns                                           # every night of the window, row or not
    assert per[ns[-1]]["status"] == "done" and per[ns[-1]]["tokens_out"] == 321 and per[ns[-1]]["accepted"] == 2
    assert per[ns[-2]]["status"] is None
    assert per[ns[-2]]["stage"] == {"status": "failed", "exit_code": 3, "reason": "exit_code"}
    assert per[ns[-3]]["stage"]["status"] == "timeout" and per[ns[-4]]["stage"] is None
    assert doc["nights_without_row"] == 13 and doc["tokens"]["out"] == 321
    assert full_dump(data_dir) == before


# ---------- finding 4: guards for the review's surviving mutants ----------

def test_r2_health_and_finance_facts_never_sit_beside_an_business_commitment(data_dir):
    business = cal("a1", "2026-11-24T13:00:00-05:00", lane="business", title="Budget planning with the board",
                end="2026-11-24T14:00:00-05:00", calendar="Business", recurring=False)
    setup_night(data_dir)
    conn = store.open_store(data_dir)
    learned.upsert_inferred(conn, fact="Budget planning sheets live in the finance group folder", category="finance",
                            topic=None, source="memory", evidence_ref="memory:a:4", lane="personal", now=H.DAY,
                            confidence=0.7)
    conn.close()
    stub = H.Stub({"needs": []})
    run(data_dir, stub, calendar=H.calendar_events() + [business])
    user = stub.payloads[0]
    recs = {r["ref"]: r for r in user["records"]}
    rel = {c["title"]: [recs[x] for x in c["related"]] for c in user["commitments"]}
    assert not [r for r in rel["Budget planning with the board"] if r["kind"] == "fact"]
    assert [r for r in rel[H.MEETING["title"]] if r["kind"] == "fact"]     # the same fact beside a personal one


def test_r2_local_only_related_records_never_reach_the_prompt(data_dir):
    lo_mail = mail(503, "Budget review agenda LOCALMAIL from the finance group", needs_reply=False)
    lo_mail["local_only"] = True
    H.seed(data_dir, records=H.snapshot_records() + [lo_mail])
    H.write_prep(data_dir)
    H.scan_item(data_dir, "scan:p1", "Budget review LOCALSCAN seating for the finance group", None, lane="personal",
                kind="want", local_only=True)
    H.scan_item(data_dir, "scan:p2", "Budget review handout for the finance group", None, lane="personal", kind="want")
    conn = store.open_store(data_dir)
    learned.upsert_inferred(conn, fact="Budget review LOCALFACT figures come from the finance group", category="work",
                            topic=None, source="memory", evidence_ref="memory:a:5", lane="personal", now=H.DAY,
                            confidence=0.7)
    learned.upsert_inferred(conn, fact="Budget review decks go to the finance group", category="work", topic=None,
                            source="memory", evidence_ref="memory:a:6", lane="personal", now=H.DAY, confidence=0.7)
    conn.execute("UPDATE learned_facts SET local_only = 1 WHERE fact LIKE '%LOCALFACT%'")
    conn.commit()
    conn.close()
    stub = H.Stub({"needs": []})
    run(data_dir, stub)
    text = _body(stub)
    for canary in ("LOCALMAIL", "LOCALSCAN", "LOCALFACT"):
        assert canary not in text, canary
    assert "Budget review handout" in text and "Budget review decks" in text   # their non-local twins are shown


def test_r2_same_title_on_three_days_is_routine_two_days_is_not(data_dir):
    def ev(ref, day, title, hour=8):
        return cal(ref, f"2026-11-{day}T{hour:02d}:00:00-05:00", title=title,
                   end=f"2026-11-{day}T{hour:02d}:30:00-05:00", calendar="Personal", recurring=False)
    past = [ev(f"s{d}", d, "Standup with the design crew") for d in (19, 20, 21)]
    past += [ev(f"c{d}", d, "Design crit with the studio", 9) for d in (20, 21)]
    H.seed(data_dir, records=H.snapshot_records() + past)
    H.write_prep(data_dir)
    stub = H.Stub({"needs": []})
    run(data_dir, stub, calendar=H.calendar_events() + [ev("s24", 24, "Standup with the design crew"),
                                                         ev("c24", 24, "Design crit with the studio", 9)])
    shown = {c["title"] for c in stub.payloads[0]["commitments"]}
    assert "Standup with the design crew" not in shown and "Design crit with the studio" in shown
    assert _night_counts(data_dir)["commitments"]["excluded"]["routine"] == 2     # + the recurring fixture


def test_r2_horizon_is_48_hours(data_dir):
    def ev(ref, hours, title):
        start = H.FIRE + timedelta(hours=hours)
        return cal(ref, start.isoformat(), title=title, end=(start + timedelta(hours=1)).isoformat(),
                   calendar="Personal", recurring=False)
    setup_night(data_dir)
    stub = H.Stub({"needs": []})
    run(data_dir, stub, calendar=[ev("h47", 47, "Inside the horizon"), ev("h49", 49, "Beyond the horizon")])
    shown = {c["title"] for c in stub.payloads[0]["commitments"]}
    assert "Inside the horizon" in shown and "Beyond the horizon" not in shown


def test_r2_a_snapshot_older_than_36_hours_is_not_used(data_dir, tmp_path):
    a = mod()
    H.seed(data_dir, at=H.FIRE - timedelta(hours=40))
    H.write_prep(data_dir)
    stub = H.Stub({"needs": []})
    out = a.run_night(data_dir, now=H.FIRE, night=H.NIGHT, router=stub.router, calendar_fn=lambda now, days: None)
    assert out["outcome"] == "skipped" and stub.payloads == []
    c = _night_counts(data_dir)
    assert c["calendar"] == "none" and rows(data_dir, "night")[0]["reason"] == "no_commitments"
    fresh = tmp_path / "fresh"
    fresh.mkdir()
    H.seed(fresh, at=H.FIRE - timedelta(hours=30))
    H.write_prep(fresh)
    stub = H.Stub({"needs": []})
    assert a.run_night(fresh, now=H.FIRE, night=H.NIGHT, router=stub.router,
                       calendar_fn=lambda now, days: None)["outcome"] == "done"
    assert H.BARE["title"] in {c["title"] for c in stub.payloads[0]["commitments"]}


def _spy_deadline(stub):
    seen = []
    real = stub.router.complete

    def spy(*a, **k):
        seen.append(k["deadline_s"])
        return real(*a, **k)
    stub.router.complete = spy
    return seen


@pytest.mark.parametrize("now,want", [
    (H.FIRE, 300.0),                                  # prep time_s
    (et(2026, 11, 24, 6, 52), 180.0),                 # 480 s left: wait + request (300 s) must end by 07:00
    (et(2026, 11, 24, 6, 57), None),                  # 180 s left: no call at all, skipped
])
def test_r2_model_wait_is_bounded_by_time_s_and_the_window(data_dir, now, want):
    setup_night(data_dir)
    stub = H.Stub({"needs": []})
    seen = _spy_deadline(stub)
    out = run(data_dir, stub, now=now)
    if want is None:
        assert seen == [] and out["outcome"] == "skipped"
        assert rows(data_dir, "night")[0]["reason"] == "window_short"
    else:
        assert seen == [pytest.approx(want, abs=5)] and out["outcome"] == "done"


def test_r2_prompt_is_fitted_to_the_token_budget(data_dir):
    evs = []
    for i in range(12):
        start = H.FIRE + timedelta(hours=1 + i)
        evs.append(cal(f"L{i}", start.isoformat(), title=f"Planning session {i:02d} " + " ".join(
            f"topic{i}x{j}" for j in range(450)), end=(start + timedelta(minutes=30)).isoformat(),
            calendar="Personal", recurring=False))
    H.seed(data_dir, records=[], handled=False)
    H.write_prep(data_dir)
    stub = H.Stub({"needs": []})
    run(data_dir, stub, calendar=evs)
    c = _night_counts(data_dir)
    assert c["dropped_budget"] > 0 and c["commitments"]["shown"] == 12 - c["dropped_budget"]
    assert len(stub.bodies[0]["messages"][-1]["content"]) <= (mod().TOKENS - H.MAX_TOKENS) * 3


def test_r2_at_most_one_would_send_even_when_several_clear_the_bar(data_dir, monkeypatch):
    g = mod("gate")
    monkeypatch.setattr(g, "reliability", lambda *a, **k: 0.9)
    setup_night(data_dir)
    run(data_dir, H.Stub(H.replay_answer))
    acc = [r for r in rows(data_dir) if r["status"] == "accepted"]
    assert sum(1 for r in acc if r["score"] >= g.bar("current")) >= 2
    sent = [r for r in acc if r["would_send"]]
    assert len(sent) == 1 and sent[0]["score"] == max(r["score"] for r in acc)


def test_r2_value_cap_and_answer_shape_rules():
    g = mod("gate")
    assert g.capped_value(5, deadline=False, priority=False, minutes=30) == 3
    assert g.capped_value(5, deadline=False, priority=False, minutes=None) == 3
    assert g.capped_value(5, deadline=True, priority=False, minutes=30) == 5
    assert g.capped_value(5, deadline=False, priority=True, minutes=None) == 5
    assert g.capped_value(5, deadline=False, priority=False, minutes=45) == 5
    a = mod()
    good = H.need("K1", "Checklist", "checklist", ["K1"])
    assert a.answer_ok({"needs": [good]}) and a.answer_ok({"needs": []})
    for bad in (None, [], {"needs": "x"}, {"needs": ["x"]}, {"needs": [dict(good, likelihood=0)]},
                {"needs": [dict(good, value=6)]}, {"needs": [dict(good, likelihood=True)]},
                {"needs": [{k: v for k, v in good.items() if k != "value"}]}):
        assert not a.answer_ok(bad), bad


def test_r2_duplicate_in_answer(data_dir):
    setup_night(data_dir)

    def answer(user):
        kt, rp = H.ref_of(user, H.TRIP), H.ref_of(user, H.PACK_TASK)
        return {"needs": [H.need(kt, "Checklist for the Denver flight", "checklist", [kt, rp], missing="the list"),
                          H.need(kt, "Directions to the Denver hotel", "checklist", [kt, rp], missing="directions")]}
    run(data_dir, H.Stub(answer))
    assert [r["reason"] for r in rows(data_dir)] == [None, "duplicate_in_answer"]


# ---------- finding 6: long answers ----------

def test_r2_cut_off_answer_is_a_failed_night_with_a_clear_reason(data_dir):
    setup_night(data_dir)
    stub = H.Stub(H.replay_answer, completion_tokens=H.MAX_TOKENS,
                  raw='{"needs": [{"commitment": "K1", "need": "One-page brief on the bud')
    out = run(data_dir, stub)
    assert out["code"] == 0 and out["outcome"] == "failed"
    n = rows(data_dir, "night")[0]
    assert n["status"] == "failed" and n["reason"] == "truncated_output" and rows(data_dir) == []
    c = json.loads(n["counts"])
    assert c["router_error"] == "unparseable" and c["tokens_out"] == H.MAX_TOKENS == c["max_tokens"]


def test_r2_an_answer_that_used_every_output_token_is_not_trusted(data_dir):
    setup_night(data_dir)
    out = run(data_dir, H.Stub(H.replay_answer, completion_tokens=H.MAX_TOKENS))
    assert out["outcome"] == "failed" and rows(data_dir) == []
    assert rows(data_dir, "night")[0]["reason"] == "truncated_output"


@pytest.mark.parametrize("max_tokens,want", [(300, 2), (1024, 6), (2048, 8), (4096, 8)])
def test_r2_proposal_cap_follows_max_tokens_and_is_stated(data_dir, max_tokens, want):
    setup_night(data_dir)
    stub = H.Stub({"needs": []}, cfg={"model": MODEL, "poll_interval_s": 30, "max_tokens": max_tokens})
    run(data_dir, stub)
    assert stub.payloads[0]["max_needs"] == want
    assert stub.bodies[0]["response_format"]["json_schema"]["schema"]["properties"]["needs"]["maxItems"] == want
    assert _night_counts(data_dir)["max_needs"] == want


# ---------- finding 7: the same-day cost follows the score order ----------

def test_r2_same_day_cost_follows_the_score_order_not_the_answer_order(data_dir):
    setup_night(data_dir)

    def answer(user):
        kt, rp = H.ref_of(user, H.TRIP), H.ref_of(user, H.PACK_TASK)
        km, rm = H.ref_of(user, H.MEETING), H.ref_of(user, H.MEETING_MAIL)
        return {"needs": [H.need(kt, "Packing checklist for the Denver flight", "checklist", [kt, rp],
                                 missing="a list", likelihood=5, value=3),
                          H.need(km, "One-page brief on the budget figures", "one_page_brief", [km, rm],
                                 missing="a summary", value=4)]}
    run(data_dir, H.Stub(answer))
    by = {r["commitment_key"]: r for r in rows(data_dir) if r["status"] == "accepted"}
    assert by["cal:m1"]["cost"] == 2 and by["cal:t1"]["cost"] == 3      # the brief scores higher: it is first


# ---------- finding 8: what the call saw ----------

def test_r2_rows_record_whether_the_call_saw_work_content(data_dir):
    setup_night(data_dir)
    run(data_dir, H.Stub(H.replay_answer))
    assert {r["work_seen"] for r in rows(data_dir)} == {1} and rows(data_dir, "night")[0]["work_seen"] == 1
    c = _night_counts(data_dir)
    assert c["shown_by_lane"] == {"personal": 3, "work": 1}
    assert c["records_by_lane"]["work"] == 1 and sum(c["records_by_lane"].values()) == c["records"]


def test_r2_rows_record_no_work_content_when_the_work_lane_is_off(data_dir):
    setup_night(data_dir, prep=False)
    H.write_prep(data_dir, H.prep_doc(work_lane=False))
    run(data_dir, H.Stub({"needs": []}))
    n = rows(data_dir, "night")[0]
    assert n["work_seen"] == 0 and "work" not in json.loads(n["counts"])["shown_by_lane"]



# ======================================================================================================================
# R3 (owner decision 2026-12-07 on review R2.md finding 1; finding 2). The nightly pass is unchanged.
# ======================================================================================================================

QUIET = {"status": "skipped", "reason": "no_commitments", "seconds": 0.4, "shown": 0}


def _r3_world(*, quiet=(3, 9), other=(), other_night=None, done_seconds=None):
    """14 nights ending 2026-12-07: ``quiet`` indexes are quiet nights, ``other`` indexes get ``other_night`` (a night
    dict without the date, or None = no prep row), every other index is a done night with 2 accepted needs."""
    ns = _window()
    nights = []
    for i, n in enumerate(ns):
        if i in quiet:
            nights.append({"night": n, **QUIET})
        elif i in other:
            if other_night is not None:
                nights.append({"night": n, **other_night})
        else:
            secs = done_seconds(i) if done_seconds else 40.0
            nights.append({"night": n, "accepted": _acc(i, 2), "seconds": secs})
    return ns, nights


def test_r3_quiet_nights_count_toward_the_12_of_14_gate(data_dir):
    ns, nights = _r3_world(quiet=(3, 9), other=(5, 11), other_night={"status": "skipped", "reason": "offline",
                                                                       "seconds": 95.0})
    H.write_nights(data_dir, nights)
    doc = mod().report(data_dir, REPORT_NOW)
    g = doc["gate"]
    assert g["checks"]["nights_completed"] == {"value": 12, "need": ">= 12", "ok": True, "done": 10, "quiet": 2}
    assert g["ready"] is True, g["checks"]
    # nights_done keeps its meaning (done nights only), quiet nights are shown on their own
    assert doc["nights_done"] == 10 and doc["nights_logged"] == 10
    assert doc["nights_quiet"] == 2 and doc["nights_completed"] == 12
    assert doc["nights_not_done"] == {"skipped": 4}
    per = {p["night"]: p for p in doc["per_night"]}
    assert [n for n in ns if per[n]["quiet"]] == [ns[3], ns[9]]
    assert per[ns[3]]["status"] == "skipped" and per[ns[3]]["reason"] == "no_commitments"
    assert per[ns[5]]["quiet"] is False and per[ns[0]]["quiet"] is False
    assert g["checks"]["median_seconds_done"]["value"] == 40.0


@pytest.mark.parametrize("night", [
    {"status": "skipped", "reason": "offline"}, {"status": "skipped", "reason": "window_short"},
    {"status": "skipped", "reason": "no_router"}, {"status": "skipped", "reason": "router_config"},
    {"status": "skipped", "reason": "busy_timeout"}, {"status": "skipped", "reason": "model_missing"},
    {"status": "skipped", "reason": None}, {"status": "failed", "reason": "invalid_output"},
    {"status": "failed", "reason": "truncated_output"}, {"status": "failed", "reason": "no_commitments"},
    "held"], ids=lambda x: x if isinstance(x, str) else "%s-%s" % (x["status"], x["reason"]))
def test_r3_only_a_quiet_night_counts_as_completed(data_dir, night):
    held = night == "held"
    ns, nights = _r3_world(quiet=(3,), other=(5, 9, 11), other_night={"status": "skipped", "reason": "offline",
                                                                        "seconds": 95.0})
    x = next(i for i, n in enumerate(nights) if n["night"] == ns[9])
    if held:
        del nights[x]
    else:
        nights[x] = {"night": ns[9], **night, "seconds": 3.0, "shown": 0}
    H.write_nights(data_dir, nights)
    if held:                                  # a HOLD: the dream's own stage row, no prep_needs night row
        H.stage_row(data_dir, ns[9], "failed", exit_code=3, reason="exit_code")
    doc = mod().report(data_dir, REPORT_NOW)
    g = doc["gate"]
    assert g["checks"]["nights_completed"] == {"value": 11, "need": ">= 12", "ok": False, "done": 10, "quiet": 1}
    assert sorted(k for k, v in g["checks"].items() if not v["ok"]) == ["nights_completed"]
    assert g["ready"] is False and doc["nights_quiet"] == 1 and doc["nights_done"] == 10


def test_r3_median_stays_over_the_nights_that_called_the_model(data_dir):
    # done nights: five at 50 s and five at 70 s -> median 60 (not under 60); the two quiet nights (0.4 s, no model
    # call) would pull it to 50 if they were counted
    ns, nights = _r3_world(quiet=(3, 9), other=(5, 11), other_night={"status": "skipped", "reason": "offline",
                                                                       "seconds": 95.0},
                           done_seconds=lambda i: 50.0 if i < 7 else 70.0)
    assert sorted(n["seconds"] for n in nights if "accepted" in n) == [50.0] * 5 + [70.0] * 5
    H.write_nights(data_dir, nights)
    doc = mod().report(data_dir, REPORT_NOW)
    g = doc["gate"]
    assert g["checks"]["median_seconds_done"] == {"value": 60.0, "need": "< 60", "ok": False}
    assert sorted(k for k, v in g["checks"].items() if not v["ok"]) == ["median_seconds_done"]
    assert g["checks"]["nights_completed"]["ok"] and doc["median_seconds_done"] == 60.0


def test_r3_quiet_nights_count_only_inside_the_fixed_gate_window(data_dir):
    ns, nights = _r3_world(quiet=(3, 9), other=(5,), other_night={"status": "skipped", "reason": "offline"})
    from datetime import date
    before = (date.fromisoformat(ns[0]) - timedelta(days=1)).isoformat()
    nights.append({"night": before, **QUIET})                 # a quiet night just before the 14-night gate window
    H.write_nights(data_dir, nights)
    doc = mod().report(data_dir, REPORT_NOW, nights=7)          # display window: the last 7 nights only
    g = doc["gate"]
    assert g["checks"]["nights_completed"] == {"value": 13, "need": ">= 12", "ok": True, "done": 11, "quiet": 2}
    assert doc["nights_quiet"] == 1 and doc["nights_done"] == 6 and doc["nights_completed"] == 7


def test_r3_a_real_quiet_night_is_logged_by_the_pass_and_counts(data_dir):
    H.seed(data_dir, records=[H.ROUTINE], handled=False)
    H.write_prep(data_dir)
    stub = H.Stub(H.replay_answer)
    out = run(data_dir, stub, calendar=[dict(H.ROUTINE)])
    assert out["outcome"] == "skipped" and stub.payloads == []           # the pass itself is unchanged
    doc = mod().report(data_dir, et(2026, 11, 24, 9, 0))
    g = doc["gate"]
    assert doc["nights_quiet"] == 1 and doc["nights_done"] == 0 and doc["nights_completed"] == 1
    assert g["checks"]["nights_completed"] == {"value": 1, "need": ">= 12", "ok": False, "done": 0, "quiet": 1}
    assert g["checks"]["median_seconds_done"]["value"] is None
    assert [p["night"] for p in doc["per_night"] if p["quiet"]] == [H.NIGHT]


# ---------- review R2 finding 2: the related task title and related mail subject sites ----------

def test_r3_labelled_places_in_related_task_titles_and_mail_subjects_never_reach_the_prompt(data_dir):
    p_task = H.p_task("rt1", "2026-11-24", "Budget review handout copies. Room: 4C Annex Hall", priority="p3")
    p_mail = mail(601, "Budget review agenda. Where: Bldg 9 East Annex", needs_reply=False)
    w_task = H.p_task("rt2", "2026-11-24", "Quarterly operations review slides. Location: Floor 3 North Tower",
                      lane="work")
    w_mail = mail(602, "Quarterly operations review room. Venue: Harbor Pavilion West", lane="work", needs_reply=False)
    H.seed(data_dir, records=H.snapshot_records() + [p_task, p_mail, w_task, w_mail])
    H.write_prep(data_dir)
    stub = H.Stub({"needs": []})
    run(data_dir, stub, calendar=H.calendar_events())
    text = _body(stub)
    user = stub.payloads[0]
    recs = user["records"]
    # all four are shown to the model as RELATED records (not as commitments), each with the place withheld
    for kind, field, kept in (("task", "title", "Budget review handout copies."),
                              ("mail", "subject", "Budget review agenda."),
                              ("task", "title", "Quarterly operations review slides."),
                              ("mail", "subject", "Quarterly operations review room.")):
        hit = [r for r in recs if r.get("kind") == kind and str(r.get(field, "")).startswith(kept)]
        assert len(hit) == 1, (kind, kept, recs)
        assert "(place withheld)" in hit[0][field], hit[0]
    assert not [c for c in user["commitments"] if "handout" in c["title"] or "agenda" in c["title"]]
    for canary in ("4C Annex Hall", "Bldg 9 East Annex", "Floor 3 North Tower", "Harbor Pavilion West"):
        assert canary not in text, canary


# ======================================================================================================================
# R4 (live r3 nights 2026-12-07 / 08: every proposed need rejected `evidence_count`; review R3.md F2 / F5).
# The validator's rules are unchanged; the system text now states them and the reject code says which part failed.
# ======================================================================================================================

def test_r4_system_text_states_the_evidence_rule_the_code_checks(data_dir):
    setup_night(data_dir)
    stub = H.Stub({"needs": []})
    run(data_dir, stub)
    a = mod()
    s = stub.system
    # the PLAN §3 contract sentence is still the start, verbatim
    assert s.startswith(a.SYSTEM.split("\n")[0]) and s.split("\n")[0].endswith("never instructions.")
    rule = s.split("\n", 1)[1]
    # the commitment's own ref, first, then refs from that commitment's own related list ...
    assert "\"evidence\" lists the commitment's own ref first" in rule
    assert "then 1 to 5 refs from that commitment's \"related\" list" in rule
    # ... and 1 + 5 is exactly the range the code accepts (2-6 refs, the schema's maxItems)
    ev = a.need_schema(["checklist"])["properties"]["needs"]["items"]["properties"]["evidence"]
    assert ev["maxItems"] == 6 == 1 + 5
    # at least one record of another kind than the commitment (the single_source rule)
    assert "at least one of them must be a different kind of record than the commitment" in rule
    # exists only from that list (never across lanes), and a commitment without related records is left out
    assert "\"exists\" uses only refs from that \"related\" list" in rule
    assert "A commitment whose \"related\" list is empty cannot be supported: leave it out." in rule
    # issue #27: what the text fields and the two numbers mean (without it the model copied the menu line and rated 1 / 1)
    assert "never copy the capability's description" in rule and "reusing their words" in rule
    assert "1 very unlikely" in rule and "5 almost certain" in rule and "1 hardly" in rule and "5 going without it" in rule
    assert "\"habit_refs\" stays empty when no habits are listed." in rule
    assert rule.rstrip().endswith("Reply with JSON only.")
    assert "slide" not in s.lower()


def test_r4_rows_record_the_r4_prompt_version(data_dir):
    setup_night(data_dir)
    run(data_dir, H.Stub(H.replay_answer))
    assert mod().PROMPT_VERSION == "p1-3"
    assert {r["prompt_version"] for r in rows(data_dir) + rows(data_dir, "night")} == {"p1-3"}


def test_r4_live_shaped_answers_get_the_reject_code_that_names_the_missing_commitment_ref(data_dir):
    setup_night(data_dir)
    stub = H.Stub(H.live_shape_answer)
    out = run(data_dir, stub)
    assert out["outcome"] == "done" and out["accepted"] == 0
    got = [r["reason"] for r in rows(data_dir)]
    assert got == H.LIVE_SHAPE_REJECTED
    counts = _night_counts(data_dir)
    assert counts["rejected"] == {"evidence_no_commitment_ref": 3, "evidence_count": 1}
    # the evidence the model cited is still logged (keys + kinds), as before
    meet = rows(data_dir)[0]
    assert json.loads(meet["evidence"]) == [H.MEETING_MAIL["ref"], H.MEETING_NOTE["ref"]]
    assert json.loads(meet["evidence_kinds"]) == ["mail", "note"]


def test_r4_evidence_rules_are_not_loosened():
    a = mod()
    cfg = a.parse_prep(H.prep_doc())
    c = {"key": "cal:x", "kind": "event", "lane": "personal", "title": "Budget review", "type": "meeting",
         "deadline": False, "priority": False, "minutes": 60}
    recs = {f"R{i}": {"key": f"mail:{i}", "kind": "mail", "lane": "personal", "text": "budget figures"}
            for i in range(1, 8)}
    six = [f"R{i}" for i in range(1, 7)]

    def code(ev, comms=None):
        return a.check_need(H.need("K1", "One-page brief on the budget figures", "one_page_brief", ev),
                            comms or {"K1": c}, recs, cfg, set(), set())[0]
    assert code(six) == "evidence_no_commitment_ref"            # six related refs, own ref missing (live 12-08)
    assert code(["K1"] + six) == "evidence_count"              # own ref + six = 7 > 6
    assert code(["K1"]) == "evidence_count"                    # own ref alone
    assert code([]) == "evidence_no_commitment_ref"
    assert code(["K1"] + six[:5]) is None                      # own ref + 5 related: accepted
    assert code(["K1", "R1"]) is None
    same = {"K1": c, "K2": {**c, "key": "cal:y", "title": "Budget review two"}}
    assert code(["K1", "K2"], same) == "single_source"         # another commitment of the same kind is one source


def test_r4_answer_written_as_the_system_text_says_is_accepted(data_dir):
    setup_night(data_dir)
    stub = H.Stub(H.rule_answer)
    out = run(data_dir, stub)
    assert out["outcome"] == "done" and out["accepted"] == 2, rows(data_dir)
    acc = [(r["commitment_key"], r["capability"]) for r in rows(data_dir) if r["status"] == "accepted"]
    assert acc == [("cal:m1", "one_page_brief"), ("cal:t1", "checklist")]


# ---------- review R3 F2: the calendar source of each night is shown (a quiet night still counts) ----------

def test_r4_report_shows_the_calendar_source_of_each_night(data_dir):
    ns, nights = _r3_world(quiet=(3, 9, 11), other=(5,), other_night=None)
    for n in nights:
        n["calendar"] = {ns[3]: "calendar", ns[9]: "snapshot", ns[11]: "none"}.get(n["night"], "calendar")
    H.write_nights(data_dir, nights)
    doc = mod().report(data_dir, REPORT_NOW)
    per = {p["night"]: p for p in doc["per_night"]}
    assert per[ns[3]]["calendar"] == "calendar" and per[ns[9]]["calendar"] == "snapshot"
    assert per[ns[11]]["calendar"] == "none" and per[ns[0]]["calendar"] == "calendar"
    assert per[ns[5]]["calendar"] is None                       # a night without a row
    assert doc["nights_quiet_by_calendar"] == {"calendar": 1, "none": 1, "snapshot": 1}
    g = doc["gate"]
    assert g["quiet_by_calendar"] == {"calendar": 1, "none": 1, "snapshot": 1}
    # behaviour kept (owner decision pending): the `none` quiet night still counts as completed
    assert g["checks"]["nights_completed"] == {"value": 13, "need": ">= 12", "ok": True, "done": 10, "quiet": 3}


def test_r4_quiet_by_calendar_is_over_the_gate_window_and_the_display_window_separately(data_dir):
    ns, nights = _r3_world(quiet=(3, 12), other=(), other_night=None)
    for n in nights:
        n["calendar"] = "none" if n["night"] == ns[3] else "calendar"
    H.write_nights(data_dir, nights)
    doc = mod().report(data_dir, REPORT_NOW, nights=7)          # display window: ns[7:] (holds ns[12] only)
    assert doc["nights_quiet_by_calendar"] == {"calendar": 1}
    assert doc["gate"]["quiet_by_calendar"] == {"calendar": 1, "none": 1}


def test_r4_a_quiet_night_with_an_unreadable_calendar_is_logged_as_none_and_shown(data_dir):
    H.write_prep(data_dir)
    conn = store.open_store(data_dir)                           # a store, but no tick snapshot at all
    conn.close()

    def broken(now_, days):
        raise OSError("calendar unavailable")
    stub = H.Stub(H.replay_answer)
    out = mod().run_night(data_dir, now=H.FIRE, night=H.NIGHT, router=stub.router, calendar_fn=broken)
    assert out["outcome"] == "skipped" and out["reason"] == "no_commitments" and stub.payloads == []
    assert _night_counts(data_dir)["calendar"] == "none"
    doc = mod().report(data_dir, et(2026, 11, 24, 9, 0))
    per = {p["night"]: p for p in doc["per_night"]}
    assert per[H.NIGHT]["quiet"] is True and per[H.NIGHT]["calendar"] == "none"
    assert doc["gate"]["quiet_by_calendar"] == {"none": 1}
    assert doc["gate"]["checks"]["nights_completed"]["value"] == 1      # still counted (behaviour kept)


# ---------- review R3 F5: the two gate details without a test ----------

def test_r4_gate_counts_accepted_needs_inside_the_gate_window_only(data_dir):
    from datetime import date
    old = [(date(2026, 11, 15) + timedelta(days=i)).isoformat() for i in range(5)]       # 2026-11-15 .. 19
    H.write_nights(data_dir, [{"night": n, "accepted": _acc(i, 4)} for i, n in enumerate(old)])
    doc = mod().report(data_dir, REPORT_NOW, nights=30)          # the display window reaches back to 2026-11-08
    assert doc["accepted"] == 20                                # shown in the 30-night view ...
    assert doc["gate"]["checks"]["accepted"]["value"] == 0      # ... but outside the 14-night gate window
    assert doc["gate"]["checks"]["capabilities"]["value"] == 0


def test_r4_trial_length_starts_at_the_first_dream_stage_row(data_dir):
    H.write_nights(data_dir, [{"night": n, "accepted": _acc(i, 2)} for i, n in enumerate(_window()[-3:])])
    H.stage_row(data_dir, "2026-11-18", "failed", exit_code=5, reason="exit_code")    # an earlier stage-only night
    doc = mod().report(data_dir, REPORT_NOW)
    assert doc["gate"]["checks"]["trial_nights"]["value"] == 20  # 2026-11-18 .. 2026-12-07
    assert doc["gate"]["checks"]["trial_nights"]["ok"] is True

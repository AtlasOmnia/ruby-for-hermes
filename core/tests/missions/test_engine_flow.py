"""End-to-end engine paths with injected offline prepare (criteria 02, 03, 04, 06, 09)."""
from __future__ import annotations

import errno
import os
from datetime import timedelta

import pytest

from ruby.missions import artifacts, engine, store
from test_engine_support import (GOAL_CANARY, NOW, OUTPUTS, TITLE_CANARY, Prep, dumps, event, ledger_bytes, listed,
                                 make_data, missions, rows, run, settings)

ASK = {"local_brief": {"mode": "auto"}, "local_drafts": {"mode": "ask"}}


def only(data):
    ms = missions(data)
    assert len(ms) == 1
    return ms[0]


# ---------------------------------------------------------------- happy path and idempotence

def test_conference_packet_is_verified_listed_and_readable(tmp_path):
    data = make_data(tmp_path)
    prep = Prep()
    out = run(data, settings(), [event()], prepare=prep)
    assert out["status"] == "ran" and out["completed"] == out["notify"] == out["admitted"]
    m = only(data)
    assert m["status"] == "complete" and m["listed"] == 1 and m["attempts"] == 1
    names = [a["name"] for a in listed(data)]
    assert names == ["brief", "comparison", "intro1", "intro2"]
    s = settings()
    for a in listed(data):
        got = engine.read_artifact(data, s, a["id"], now=NOW)
        assert got["ok"] and got["text"] == OUTPUTS["conference"][a["name"]]
        p = data / "missions" / "artifacts" / a["filename"]
        assert artifacts.sha256(p.read_bytes()) == a["digest"]
        if os.name == "posix":
            assert p.stat().st_mode & 0o777 == 0o600
    ins = engine.inspect(data, m["id"])
    assert [h["to"] for h in ins["history"]] == ["proposed", "ready", "running", "verifying", "complete"]
    assert ins["steps"] == {"prepare": "done", "verify": "done", "publish": "done"}
    again = run(data, settings(), [event()], now=NOW + timedelta(minutes=10), prepare=prep)
    assert again["admitted"] == again["completed"] == [] and len(prep.calls) == 1


def test_prepare_gets_only_the_shared_event_keys(tmp_path):
    data = make_data(tmp_path)
    prep = Prep()
    ev = event()
    run(data, settings(), [ev], prepare=prep)
    assert prep.calls == [ev]


# ---------------------------------------------------------------- gate throughout

def test_closed_gate_means_zero_work_and_zero_files(tmp_path):
    data = make_data(tmp_path)
    prep = Prep()
    assert run(data, settings(), [event()], gate=lambda: False, prepare=prep) == {"status": "gated"}
    assert run(data, settings(), [event()], gate=lambda: "yes", prepare=prep) == {"status": "gated"}

    def boom():
        raise RuntimeError("x")
    assert run(data, settings(), [event()], gate=boom, prepare=prep) == {"status": "gated"}
    assert prep.calls == [] and list(data.iterdir()) == []


def test_gate_closing_during_prepare_withholds_late_result(tmp_path):
    data = make_data(tmp_path)
    state = {"open": True}
    seen = []

    def hook(ev, gate):
        seen.append(gate())
        state["open"] = False                          # STOP / revision change arrives mid-flight
        seen.append(gate())
    prep = Prep(hook=hook)
    out = run(data, settings(), [event()], gate=lambda: state["open"], prepare=prep)
    assert seen == [True, False] and out["completed"] == [] and out["notify"] == []
    m = only(data)
    assert m["status"] == "ready" and m["reason"] == "withheld" and listed(data) == []
    assert list((data / "missions" / "artifacts").iterdir()) == []
    state["open"] = True
    prep.hook = None
    out = run(data, settings(), [event()], now=NOW + timedelta(minutes=10), gate=lambda: state["open"], prepare=prep)
    assert len(out["completed"]) == 1 and len(prep.calls) == 2


def test_gate_closing_after_write_keeps_packet_invisible_until_reverified(tmp_path, monkeypatch):
    data = make_data(tmp_path)
    state = {"open": True}

    def cp(name):
        if name == "written":
            state["open"] = False
    monkeypatch.setattr(engine, "_checkpoint", cp)
    prep = Prep()
    run(data, settings(), [event()], gate=lambda: state["open"], prepare=prep)
    assert only(data)["status"] == "verifying" and listed(data) == []
    monkeypatch.setattr(engine, "_checkpoint", lambda name: None)
    state["open"] = True
    out = run(data, settings(), [event()], now=NOW + timedelta(minutes=10), gate=lambda: state["open"], prepare=prep)
    assert len(out["completed"]) == 1 and len(prep.calls) == 1 and len(listed(data)) == 4


def test_invocation_time_budget_withholds(tmp_path, monkeypatch):
    data = make_data(tmp_path)
    clock = {"t": 1000.0}
    monkeypatch.setattr(engine, "_monotonic", lambda: clock["t"])

    def hook(ev, gate):
        clock["t"] += 31                               # past the 30 s invocation ceiling
    out = run(data, settings(), [event()], prepare=Prep(hook=hook))
    assert out["completed"] == [] and only(data)["reason"] == "withheld" and listed(data) == []


# ---------------------------------------------------------------- ask once for the exact preparation

def test_ask_mode_waits_and_exact_one_use_approval_runs_once(tmp_path):
    data = make_data(tmp_path)
    s = settings(capabilities=ASK)
    prep = Prep()
    out = run(data, s, [event()], prepare=prep)
    assert len(out["waiting_approval"]) == 1 and prep.calls == []
    (pending,) = engine.pending_approvals(data)
    mid, digest = pending["mission_id"], pending["plan_digest"]
    assert set(pending["capabilities"]) == {"local_brief", "local_drafts"}
    later = NOW + timedelta(minutes=5)
    assert engine.approve_preparation(data, s, mid, plan_digest="0" * 64, now=later, gate=lambda: True) == \
        {"ok": False, "reason": "digest_mismatch"}
    assert engine.approve_preparation(data, s, mid, plan_digest=digest, now=later, gate=lambda: False)["reason"] == \
        "gated"
    assert engine.approve_preparation(data, {**s, "profile": "other"}, mid, plan_digest=digest, now=later,
                                      gate=lambda: True)["reason"] == "wrong_profile"
    assert engine.approve_preparation(data, {**s, "revision": 2}, mid, plan_digest=digest, now=later,
                                      gate=lambda: True)["reason"] == "stale_policy"
    assert engine.approve_preparation(data, s, mid, plan_digest=digest, now=NOW + timedelta(hours=30),
                                      gate=lambda: True)["reason"] == "expired"
    ok = engine.approve_preparation(data, s, mid, plan_digest=digest, now=later, gate=lambda: True)
    assert ok["ok"] and ok["plan_digest"] == digest
    assert engine.approve_preparation(data, s, mid, plan_digest=digest, now=later, gate=lambda: True) == \
        {"ok": False, "reason": "not_waiting"}                                 # replay
    out = run(data, s, [event()], now=later, prepare=prep)
    assert out["completed"] == [mid] and len(prep.calls) == 1


def test_settings_revision_after_approval_revokes_it(tmp_path):
    data = make_data(tmp_path)
    s = settings(capabilities=ASK)
    prep = Prep()
    run(data, s, [event()], prepare=prep)
    (p,) = engine.pending_approvals(data)
    assert engine.approve_preparation(data, s, p["mission_id"], plan_digest=p["plan_digest"], now=NOW,
                                      gate=lambda: True)["ok"]
    s2 = {**s, "revision": 2}
    out = run(data, s2, [event()], now=NOW + timedelta(minutes=1), prepare=prep)
    assert out["waiting_approval"] == [p["mission_id"]] and prep.calls == []
    (p2,) = engine.pending_approvals(data)
    assert p2["plan_digest"] != p["plan_digest"]
    assert engine.approve_preparation(data, s2, p["mission_id"], plan_digest=p["plan_digest"], now=NOW,
                                      gate=lambda: True)["reason"] == "digest_mismatch"


def test_revocation_blocks_pending_work_and_restoring_unblocks(tmp_path):
    data = make_data(tmp_path)
    s = settings(capabilities=ASK)
    run(data, s, [event()])
    off = settings(revision=2, capabilities={"local_brief": {"mode": "auto"}})
    prep = Prep()
    out = run(data, off, [event()], now=NOW + timedelta(minutes=1), prepare=prep)
    assert out["blocked"] and only(data)["status"] == "blocked" and only(data)["reason"] == "capability_off"
    back = settings(revision=3)
    out = run(data, back, [event()], now=NOW + timedelta(minutes=2), prepare=prep)
    assert len(out["completed"]) == 1 and len(prep.calls) == 1


def test_stale_or_conflicting_settings_are_refused(tmp_path):
    data = make_data(tmp_path)
    run(data, settings(revision=3), [event()])
    prep = Prep()
    assert run(data, settings(revision=2), [event()], prepare=prep) == {"status": "refused",
                                                                        "reason": "stale_settings"}
    assert run(data, settings(revision=3, lanes=["personal"]), [event()], prepare=prep) == \
        {"status": "refused", "reason": "settings_conflict"}
    assert prep.calls == []


# ---------------------------------------------------------------- cancellation, moves, tombstones

def test_removal_from_complete_list_cancels_and_unlists(tmp_path):
    data = make_data(tmp_path)
    s = settings()
    run(data, s, [event()])
    aid = listed(data)[0]["id"]
    out = run(data, s, [], now=NOW + timedelta(minutes=10))
    assert len(out["cancelled"]) == 1 and listed(data) == []
    assert only(data)["status"] == "cancelled"
    assert engine.read_artifact(data, s, aid, now=NOW)["reason"] == "not_listed"
    prep = Prep()
    out = run(data, s, [event()], now=NOW + timedelta(minutes=20), prepare=prep)      # same revision returns
    assert out["refused"] == {"occ-1": "tombstoned"} and prep.calls == []
    out = run(data, s, [event(revision=2)], now=NOW + timedelta(minutes=30), prepare=prep)
    assert len(out["completed"]) == 1 and len(prep.calls) == 1
    assert [m["generation"] for m in missions(data)] == [1, 2]


def test_moving_one_occurrence_leaves_the_other_untouched(tmp_path):
    data = make_data(tmp_path)
    s = settings()
    run(data, s, [event("occ-a"), event("occ-b", hours=30)])
    b_mission = next(m for m in missions(data) if m["occurrence_id"] == "occ-b")
    b_ids = sorted(a["id"] for a in listed(data) if a["mission_id"] == b_mission["id"])
    assert len(b_ids) == 4
    moved = event("occ-a", revision=2, hours=40)
    out = run(data, s, [moved, event("occ-b", hours=30)], now=NOW + timedelta(minutes=10))
    assert len(out["superseded"]) == 1 and len(out["completed"]) == 1
    a_rows = [m for m in missions(data) if m["occurrence_id"] == "occ-a"]
    assert [(m["generation"], m["status"]) for m in a_rows] == [(1, "superseded"), (2, "complete")]
    assert sorted(a["id"] for a in listed(data) if a["mission_id"] == b_mission["id"]) == b_ids
    assert next(m for m in missions(data) if m["occurrence_id"] == "occ-b")["status"] == "complete"


def test_older_revision_replay_is_refused_and_blocks_nothing_new(tmp_path):
    data = make_data(tmp_path)
    s = settings()
    run(data, s, [event(revision=2)])
    prep = Prep()
    out = run(data, s, [event(revision=1)], now=NOW + timedelta(minutes=5), prepare=prep)
    assert out["refused"] == {"occ-1": "stale_revision"} and prep.calls == []
    assert only(data)["status"] == "complete" and len(listed(data)) == 4


def test_same_revision_with_other_content_is_ambiguous(tmp_path):
    data = make_data(tmp_path)
    s = settings(capabilities=ASK)
    run(data, s, [event()])
    out = run(data, s, [event(title="Different synthetic title")], now=NOW + timedelta(minutes=5))
    assert out["refused"] == {"occ-1": "conflicting_revision"} and only(data)["status"] == "blocked"


def test_cancel_during_prepare_withholds_everything(tmp_path):
    data = make_data(tmp_path)
    s = settings()
    holder = {}

    def hook(ev, gate):
        mid = missions(data)[0]["id"]
        holder["r"] = engine.cancel(data, s, mid, now=NOW)
        holder["gate"] = gate()
    out = run(data, s, [event()], prepare=Prep(hook=hook))
    assert holder["r"]["ok"] and holder["gate"] is False
    assert out["completed"] == [] and listed(data) == [] and only(data)["status"] == "cancelled"
    assert rows(data, "SELECT * FROM artifacts") == []
    prep = Prep()
    assert run(data, s, [event()], now=NOW + timedelta(minutes=10), prepare=prep)["refused"] == \
        {"occ-1": "tombstoned"} and prep.calls == []


def test_removal_from_the_fresh_list_mid_flight_withholds(tmp_path):
    data = make_data(tmp_path)
    events = [event()]

    def gate():                                          # caller's fresh composite: occurrence still present
        return any(e["id"] == "occ-1" for e in events)

    def hook(ev, g):
        events.clear()
    out = run(data, settings(), events[:], gate=gate, prepare=Prep(hook=hook))
    assert out["completed"] == [] and listed(data) == []
    out = run(data, settings(), events, now=NOW + timedelta(minutes=10), prepare=Prep())
    assert len(out["cancelled"]) == 1 and only(data)["status"] == "cancelled"


def test_dropping_an_event_after_its_deadline_keeps_the_settled_packet(tmp_path):
    data = make_data(tmp_path)
    run(data, settings(), [event(hours=20)])
    out = run(data, settings(), [], now=NOW + timedelta(hours=21))
    assert out["cancelled"] == [] and only(data)["status"] == "complete" and len(listed(data)) == 4


def test_api_cancel_of_complete_packet_and_final_states(tmp_path):
    data = make_data(tmp_path)
    s = settings()
    run(data, s, [event()])
    mid = only(data)["id"]
    assert engine.cancel(data, s, mid, now=NOW)["ok"] and listed(data) == []
    assert engine.cancel(data, s, mid, now=NOW)["reason"] == "already_final"
    assert engine.cancel(data, s, "m-missing", now=NOW)["reason"] == "not_found"


# ---------------------------------------------------------------- admission windows, caps and ranking

def test_daily_cap_and_urgency_ranking(tmp_path):
    data = make_data(tmp_path)
    evs = [event(f"occ-{i}", hours=h) for i, h in enumerate([50, 10, 30, 5, 70])]
    out = run(data, settings(), evs)
    admitted = sorted(m["occurrence_id"] for m in missions(data))
    assert admitted == ["occ-1", "occ-2", "occ-3"]                # the three soonest deadlines
    assert out["deferred"] == {"occ-0": "daily_cap", "occ-4": "daily_cap"}
    assert rows(data, "SELECT COUNT(*) AS n FROM reservations WHERE kind = 'mission_slot'")[0]["n"] == 3
    out = run(data, settings(), evs, now=NOW + timedelta(hours=1))
    assert out["deferred"]["occ-0"] == "daily_cap"                # still the same local day
    tomorrow = NOW + timedelta(days=1)
    out = run(data, settings(), [event(f"occ-{i}", hours=h, now=NOW) for i, h in enumerate([50, 10, 30, 5, 70])],
              now=tomorrow)
    assert len(out["admitted"]) == 2


def test_lead_window_and_latest_start(tmp_path):
    data = make_data(tmp_path)
    prep = Prep()
    out = run(data, settings(), [event("far", hours=24 * 10), event("near", hours=0.2)], prepare=prep)
    assert out["deferred"] == {"far": "not_yet"} and out["refused"] == {"near": "deadline_too_close"}
    assert prep.calls == [] and missions(data) == []


def test_public_catalog_reserves_bounded_reads_before_work(tmp_path):
    data = make_data(tmp_path)
    caps = {**settings()["capabilities"], "public_research": {"mode": "auto"}}
    s = settings(capabilities=caps, public_disclosure={"acknowledged_revision": 1},
                 caps={"public_reads_per_mission": 4})
    run(data, s, [event(catalog_id="cat-pub")])
    res = {r["kind"]: r["amount"] for r in rows(data, "SELECT * FROM reservations")}
    assert res == {"mission_slot": 1, "public_reads": 4}
    assert engine.status(data)["missions"][0]["reserved"] == {"mission_slot": 1, "public_reads": 4}


def test_unapproved_mission_expires(tmp_path):
    data = make_data(tmp_path)
    s = settings(capabilities=ASK)
    run(data, s, [event(hours=10)])
    out = run(data, s, [event(hours=10)], now=NOW + timedelta(hours=9, minutes=50))
    assert len(out["expired"]) == 1 and only(data)["status"] == "expired"


# ---------------------------------------------------------------- retries and failures

def test_transient_errors_retry_with_backoff_then_fail_finitely(tmp_path):
    data = make_data(tmp_path)
    prep = Prep(raises=[TimeoutError(), ConnectionError(), TimeoutError()])
    out = run(data, settings(), [event()], prepare=prep)
    assert len(out["retry"]) == 1 and only(data)["status"] == "retry_at"
    run(data, settings(), [event()], now=NOW + timedelta(minutes=5), prepare=prep)
    assert len(prep.calls) == 1                                   # not before retry_at
    for k in range(1, 4):
        run(data, settings(), [event()], now=NOW + timedelta(hours=k), prepare=prep)
    m = only(data)
    assert m["status"] == "failed" and m["attempts"] == 3 and len(prep.calls) == 3
    run(data, settings(), [event()], now=NOW + timedelta(hours=5), prepare=prep)
    assert len(prep.calls) == 3


def test_transient_then_success(tmp_path):
    data = make_data(tmp_path)

    class Flaky(Exception):
        transient = True
    prep = Prep(raises=[Flaky()])
    run(data, settings(), [event()], prepare=prep)
    out = run(data, settings(), [event()], now=NOW + timedelta(minutes=11), prepare=prep)
    assert len(out["completed"]) == 1 and len(prep.calls) == 2


def test_non_transient_error_fails_without_retry(tmp_path):
    data = make_data(tmp_path)
    prep = Prep(raises=[ValueError("bad catalog")])
    out = run(data, settings(), [event()], prepare=prep)
    assert len(out["failed"]) == 1 and only(data)["reason"] == "prepare_error"
    run(data, settings(), [event()], now=NOW + timedelta(hours=2), prepare=prep)
    assert len(prep.calls) == 1


def test_disk_full_leaves_nothing_listed_and_retries(tmp_path, monkeypatch):
    data = make_data(tmp_path)
    real = os.write
    calls = {"n": 0}

    def full(fd, b):
        calls["n"] += 1
        if calls["n"] == 2:
            raise OSError(errno.ENOSPC, "No space left on device")
        return real(fd, b)
    monkeypatch.setattr(artifacts.os, "write", full)
    out = run(data, settings(), [event()])
    assert len(out["retry"]) == 1 and listed(data) == []
    assert only(data)["reason"] == "local_write_error"
    on_disk = list((data / "missions" / "artifacts").iterdir())
    assert len(on_disk) == 1                                       # first file intact; the partial one was ours, removed
    assert {r["state"] for r in rows(data, "SELECT * FROM artifacts")} == {"orphaned"}
    monkeypatch.setattr(artifacts.os, "write", real)
    out = run(data, settings(), [event()], now=NOW + timedelta(minutes=11))
    assert len(out["completed"]) == 1 and len(listed(data)) == 4


# ---------------------------------------------------------------- verified artifacts, no clobber, undo

def test_competing_creator_is_never_clobbered(tmp_path, monkeypatch):
    data = make_data(tmp_path)
    run(data, settings(), [], prepare=Prep())                       # create the private root
    fixed = "a-" + "f" * 32
    competing = data / "missions" / "artifacts" / (fixed + ".md")
    competing.write_bytes(b"someone else's bytes")
    os.chmod(competing, 0o600)
    real_new = artifacts.new_filename
    monkeypatch.setattr(artifacts, "new_filename",
                        lambda name: (fixed, fixed + ".md") if name == "brief" else real_new(name))
    out = run(data, settings(), [event()])
    assert len(out["needs_review"]) == 1 and listed(data) == []
    assert competing.read_bytes() == b"someone else's bytes"
    assert only(data)["status"] == "needs_review"
    assert "review_conflict" == engine.status(data)["missions"][0]["next_step"]


def test_staged_file_changed_before_verify_is_never_listed(tmp_path, monkeypatch):
    data = make_data(tmp_path)
    seen = []

    def cp(name):
        if name == "written" and not seen:
            files = sorted((data / "missions" / "artifacts").iterdir())
            seen.append(files[0])
            files[0].write_bytes(b"tampered")
    monkeypatch.setattr(engine, "_checkpoint", cp)
    prep = Prep()
    run(data, settings(), [event()], prepare=prep)
    m = only(data)                                                 # readback caught it; re-prepared in this fire
    assert m["status"] == "complete" and m["attempts"] == 2 and len(prep.calls) == 2 and len(listed(data)) == 4
    assert engine.inspect(data, m["id"])["history"][4]["reason"] == "verify_changed"
    assert seen[0].read_bytes() == b"tampered"                    # never removed or overwritten
    assert seen[0].name not in {a["filename"] for a in listed(data)}


def test_tampered_listed_file_is_refused_by_viewer_and_undo(tmp_path):
    data = make_data(tmp_path)
    s = settings()
    run(data, s, [event()])
    a = listed(data)[0]
    p = data / "missions" / "artifacts" / a["filename"]
    p.write_bytes(p.read_bytes().replace(b"S", b"Z", 1))
    assert engine.read_artifact(data, s, a["id"], now=NOW)["reason"] == "artifact_changed"
    mid = only(data)["id"]
    assert engine.undo(data, s, mid, now=NOW)["reason"] == "artifact_changed"
    assert only(data)["status"] == "complete" and len(listed(data)) == 4        # no partial undo


def test_link_swapped_artifact_is_refused(tmp_path):
    data = make_data(tmp_path)
    s = settings()
    run(data, s, [event()])
    a = listed(data)[0]
    p = data / "missions" / "artifacts" / a["filename"]
    outside = tmp_path / "outside.md"
    outside.write_bytes(p.read_bytes())
    p.unlink()
    p.symlink_to(outside)
    assert engine.read_artifact(data, s, a["id"], now=NOW)["reason"] == "artifact_unsafe"


def test_intact_undo_unlists_without_deleting_and_is_confirmed(tmp_path):
    data = make_data(tmp_path)
    s = settings()
    run(data, s, [event()])
    mid = only(data)["id"]
    before = {a["filename"]: (data / "missions" / "artifacts" / a["filename"]).read_bytes() for a in listed(data)}
    aid = listed(data)[0]["id"]
    r = engine.undo(data, s, mid, now=NOW + timedelta(hours=1))
    assert r == {"ok": True, "mission_id": mid, "unlisted": 4, "restored": None}
    assert listed(data) == [] and only(data)["status"] == "undone"
    assert engine.read_artifact(data, s, aid, now=NOW)["reason"] == "not_listed"     # independent readback
    for name, content in before.items():
        assert (data / "missions" / "artifacts" / name).read_bytes() == content
    assert engine.undo(data, s, mid, now=NOW)["reason"] == "nothing_listed"
    prep = Prep()
    assert run(data, s, [event()], now=NOW + timedelta(hours=2), prepare=prep)["refused"] == \
        {"occ-1": "tombstoned"} and prep.calls == []


def test_undo_window_expires_with_the_artifact(tmp_path):
    data = make_data(tmp_path)
    s = settings(caps={"artifact_days": 1})
    run(data, s, [event()])
    mid = only(data)["id"]
    assert engine.undo(data, s, mid, now=NOW + timedelta(days=1, minutes=1))["reason"] == "undo_expired"


# ---------------------------------------------------------------- privacy: content-free ledger and status

def test_titles_goals_and_outputs_never_enter_ledger_or_status(tmp_path):
    data = make_data(tmp_path)
    s = settings()
    out = run(data, s, [event(), event("occ-2", kind="deadline", hours=30)])
    mids = [m["id"] for m in missions(data)]
    assert len(out["completed"]) == 2
    blob = ledger_bytes(data)
    texts = [TITLE_CANARY, GOAL_CANARY, "Synthetic Expo brief", "Hello Ada", "step one"]
    for t in texts:
        assert t.encode() not in blob, t
    public = dumps([out, engine.status(data), [engine.inspect(data, m) for m in mids], engine.pending_approvals(data)])
    for t in texts:
        assert t not in public, t


# ---------------------------------------------------------------- retention

def test_retention_unlists_then_removes_only_intact_files_with_consent(tmp_path):
    data = make_data(tmp_path)
    s = settings(retention={"cleanup_consent": True}, caps={"artifact_days": 1, "metadata_days": 2})
    run(data, s, [event()])
    files = {a["name"]: data / "missions" / "artifacts" / a["filename"] for a in listed(data)}
    files["intro1"].write_bytes(b"user edited this draft")
    later = NOW + timedelta(days=1, hours=1)
    run(data, s, [event(now=later)], now=later)
    states = {r["name"]: r["state"] for r in rows(data, "SELECT * FROM artifacts WHERE mission_id = ?",
                                                  (missions(data)[0]["id"],))}
    assert states["intro1"] == "retained_changed" and files["intro1"].read_bytes() == b"user edited this draft"
    assert all(states[n] == "purged" and not files[n].exists() for n in ("brief", "comparison", "intro2"))


def test_retention_without_consent_never_removes(tmp_path):
    data = make_data(tmp_path)
    s = settings(caps={"artifact_days": 1})
    run(data, s, [event()])
    names = {a["filename"] for a in listed(data)}
    later = NOW + timedelta(days=2)
    run(data, s, [], now=later)
    assert names <= {p.name for p in (data / "missions" / "artifacts").iterdir()}
    assert listed(data) == []


def test_status_without_ledger_creates_nothing(tmp_path):
    data = make_data(tmp_path)
    assert engine.status(data) == {"ledger": "absent", "missions": []}
    assert engine.inspect(data, "m-x") == {"ok": False, "reason": "no_ledger"}
    assert engine.cancel(data, settings(), "m-x", now=NOW)["reason"] == "no_ledger"
    assert list(data.iterdir()) == []


@pytest.mark.parametrize("bad_now", [None, NOW.replace(tzinfo=None)])
def test_now_must_be_aware(tmp_path, bad_now):
    with pytest.raises(ValueError):
        engine.run_once(make_data(tmp_path), settings(), [], now=bad_now, gate=lambda: True, prepare=Prep())


def test_status_view_explains_and_offers_controls(tmp_path):
    data = make_data(tmp_path)
    s = settings(capabilities=ASK)
    run(data, s, [event()])
    v = engine.status(data)["missions"][0]
    assert v["next_step"] == "approve_exact_plan_or_cancel" and "approve_preparation" in v["controls"]
    assert v["why"] == "deadline_within_lead_window" and v["expires_at"] and v["reserved"]["mission_slot"] == 1
    assert store.parse_ts(v["expires_at"]) <= NOW + timedelta(hours=24)

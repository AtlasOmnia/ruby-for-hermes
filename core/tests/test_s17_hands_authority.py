"""S17a — ruby-hands protocol v2: the executor is the authority (plan Phase 1; docs/design/s17-authority-contract.md).

Per-item HOLD, STOP voiding, grants (exact, expiring, single-use, authenticated source), forged ``level`` ignored,
undo always allowed, taint provenance validated at the boundary. Todoist is ``FakeTodoist`` on 127.0.0.1; every id
is invented.
"""
from __future__ import annotations

import json
import os
import stat
import threading
from datetime import timedelta
from pathlib import Path

import pytest

from fake_todoist import FakeTodoist
from s17_helpers import (CHAT, NOW, STRANGER, USER, grant_for, hands_env, load_cfg, posts, process,
                         reschedule_doc, source, write_cli_hold)

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "grants"


def _mods():
    from ruby.hands import authority, executor, log, protocol, queue, todoist
    return authority, executor, log, protocol, queue, todoist


# ---------- grants: the happy path and the shared serialization contract ----------

def test_params_sha256_is_the_contract_canonical_json():
    authority = _mods()[0]
    params = {"tasks": [{"seen": "0123456789abcdef", "id": "t1", "due_date": "2026-02-03"}], "z": "é"}
    canon = json.dumps(params, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    import hashlib
    assert authority.params_sha256(params) == hashlib.sha256(canon.encode("utf-8")).hexdigest()
    with pytest.raises(ValueError):
        authority.params_sha256({"x": float("nan")})


def test_grant_file_is_0600_with_exactly_the_contract_keys(tmp_path):
    authority, executor, *_ = _mods()
    with FakeTodoist() as fake:
        task = fake.add("task-001")
        data, _ = hands_env(tmp_path, fake.base_url)
        doc = reschedule_doc(task)
        grant = grant_for(data, doc)
    path = executor.queue_root(data) / "grants" / f"{grant['grant_id']}.json"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    body = json.loads(path.read_text(encoding="utf-8"))
    assert set(body) == {"grant_id", "request_id", "action_type", "params_sha256", "issued_at", "expires_at",
                         "source"}
    assert set(body["source"]) == {"chat_id", "message_id", "user_id"}
    assert body["params_sha256"] == authority.params_sha256(doc["params"])
    assert body["request_id"] == doc["request_id"] and body["action_type"] == doc["action_type"]


def test_valid_grant_executes_once_and_is_moved_to_used(tmp_path):
    _a, executor, *_ = _mods()
    with FakeTodoist() as fake:
        task = fake.add("task-001", due_date="2026-01-05")
        data, _ = hands_env(tmp_path, fake.base_url)
        doc = reschedule_doc(task)
        grant = grant_for(data, doc)
        response = process(data, doc)
        assert response["status"] == "executed", response
        assert fake.tasks["task-001"]["due"]["date"] == "2026-02-03"
    root = executor.queue_root(data)
    assert not (root / "grants" / f"{grant['grant_id']}.json").exists()
    assert (root / "grants" / "used" / f"{grant['grant_id']}.json").exists()


def test_forged_level_act_without_grant_is_refused_no_grant(tmp_path):
    with FakeTodoist() as fake:
        task = fake.add("task-001")
        data, _ = hands_env(tmp_path, fake.base_url)
        doc = reschedule_doc(task, level="act")
        response = process(data, doc)
        assert (response["status"], response["code"]) == ("refused", "no_grant")
        assert posts(fake) == []


@pytest.mark.parametrize("change,code", [
    ({"expires_at": "2026-01-02T14:59:00+00:00", "issued_at": "2026-01-02T14:00:00+00:00"}, "grant:expired"),
    ({"params_sha256": "0" * 64}, "grant:mismatch"),
    ({"action_type": "todoist.set_priority"}, "grant:mismatch"),
    ({"source": {"chat_id": CHAT, "message_id": "901", "user_id": STRANGER}}, "grant:source"),
    ({"source": {"chat_id": STRANGER, "message_id": "901", "user_id": USER}}, "grant:source"),
    ({"expires_at": "2026-01-02T17:30:00+00:00"}, "grant:malformed"),          # > 2 h after issue
    ({"issued_at": "2026-01-02T16:00:00+00:00", "expires_at": "2026-01-02T17:00:00+00:00"}, "grant:malformed"),
    ({"extra": "x"}, "grant:malformed"),
    ({"source": {"chat_id": CHAT, "user_id": USER}}, "grant:malformed"),
])
def test_bad_grants_are_refused_without_external_calls(tmp_path, change, code):
    with FakeTodoist() as fake:
        task = fake.add("task-001")
        data, _ = hands_env(tmp_path, fake.base_url)
        doc = reschedule_doc(task)
        grant_for(data, doc, **change)
        response = process(data, doc)
        assert (response["status"], response["code"]) == ("refused", code)
        assert posts(fake) == []


def test_grant_for_another_request_is_no_grant_and_duplicates_fail_closed(tmp_path):
    with FakeTodoist() as fake:
        task = fake.add("task-001")
        data, _ = hands_env(tmp_path, fake.base_url)
        doc = reschedule_doc(task)
        other = reschedule_doc(task, request_id="request_0099")
        grant_for(data, other)
        assert process(data, doc)["code"] == "no_grant"
        doc2 = reschedule_doc(task, request_id="request_0002")
        grant_for(data, doc2)
        grant_for(data, doc2)
        response = process(data, doc2)
        assert (response["status"], response["code"]) == ("refused", "grant:duplicate")
        assert posts(fake) == []


def test_malformed_grant_file_never_authorizes(tmp_path):
    _a, executor, *_ = _mods()
    with FakeTodoist() as fake:
        task = fake.add("task-001")
        data, _ = hands_env(tmp_path, fake.base_url)
        doc = reschedule_doc(task)
        grants = executor.queue_root(data) / "grants"
        (grants / "g" "0123456789abcdef0123456789abcdef.json").write_text("{not json")
        (grants / "gffffffffffffffffffffffffffffffff.json").write_text(json.dumps({"request_id": doc["request_id"]}))
        response = process(data, doc)
        assert response["status"] == "refused" and response["code"] in ("no_grant", "grant:malformed")
        assert posts(fake) == []


def test_reused_grant_is_refused(tmp_path):
    _a, executor, *_ = _mods()
    with FakeTodoist() as fake:
        task = fake.add("task-001")
        data, _ = hands_env(tmp_path, fake.base_url)
        doc = reschedule_doc(task)
        grant = grant_for(data, doc)
        assert process(data, doc)["status"] == "executed"
        # put the consumed grant back and bind a fresh request to the same grant id: still refused (used)
        root = executor.queue_root(data)
        used = root / "grants" / "used" / f"{grant['grant_id']}.json"
        doc2 = reschedule_doc(fake.tasks["task-001"], request_id="request_0002", due="2026-02-04")
        from ruby.hands import authority
        replay = dict(json.loads(used.read_text()), request_id=doc2["request_id"],
                      params_sha256=authority.params_sha256(doc2["params"]))
        (root / "grants" / f"{grant['grant_id']}.json").write_text(json.dumps(replay))
        response = process(data, doc2)
        assert (response["status"], response["code"]) == ("refused", "grant:used")


def test_unconfigured_grant_source_fails_closed(tmp_path):
    with FakeTodoist() as fake:
        task = fake.add("task-001")
        data, _ = hands_env(tmp_path, fake.base_url, grant_source=False)
        doc = reschedule_doc(task)
        grant_for(data, doc)
        response = process(data, doc)
        assert (response["status"], response["code"]) == ("refused", "grant:source")
        assert posts(fake) == []


def test_concurrent_consumption_lets_exactly_one_win(tmp_path):
    authority, executor, *_ = _mods()
    with FakeTodoist() as fake:
        task = fake.add("task-001")
        data, _ = hands_env(tmp_path, fake.base_url)
        doc = reschedule_doc(task)
        grant_for(data, doc)
        root = executor.queue_root(data)
        cfg = load_cfg(data)
        results = []
        barrier = threading.Barrier(8)

        def worker():
            barrier.wait()
            results.append(authority.authorize(root, doc, NOW, source_cfg=cfg["grant_source"], stop=None)[1])

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for th in threads:
            th.start()
        for th in threads:
            th.join()
        assert results.count("ok") == 1 and all(r in ("ok", "grant:used", "no_grant") for r in results)


# ---------- HOLD per item ----------

def test_held_request_is_not_executed_and_goes_to_held(tmp_path, monkeypatch):
    _a, executor, _l, _p, queue, _t = _mods()
    with FakeTodoist() as fake:
        task = fake.add("task-001")
        data, control = hands_env(tmp_path, fake.base_url)
        doc = reschedule_doc(task)
        grant = grant_for(data, doc)
        write_cli_hold(control)
        root = executor.queue_root(data)
        queue.enqueue(root, doc)
        monkeypatch.setenv("TODOIST_API_TOKEN", "synthetic-test-token-not-a-credential")
        executor.run_once(now=NOW, data=data)
        resp = queue.read_response(root, doc["request_id"])
        assert (resp["status"], resp["code"]) == ("refused", "held")
        assert (root / "held" / f"{doc['request_id']}.json").exists()
        assert not (root / "done" / f"{doc['request_id']}.json").exists()
        assert (root / "grants" / f"{grant['grant_id']}.json").exists()   # an unused grant is not burned by HOLD
        assert fake.requests == []


def test_hold_appearing_between_validation_and_the_external_call_stops_it(tmp_path):
    _a, _e, _l, _p, _q, todoist = _mods()
    with FakeTodoist() as fake:
        task = fake.add("task-001")
        data, control = hands_env(tmp_path, fake.base_url)
        doc = reschedule_doc(task)
        grant_for(data, doc)

        class HoldOnRead(todoist.Adapter):
            def get_task(self, task_id):
                out = super().get_task(task_id)
                write_cli_hold(control)        # HOLD lands after validation + grant, before the write
                return out

        response = process(data, doc, factory=lambda c: HoldOnRead(c["todoist_base_url"], c.get("token")))
        assert (response["status"], response["code"]) == ("refused", "held")
        assert posts(fake) == []


def test_expired_phone_hold_does_not_hold_but_malformed_hold_does(tmp_path):
    authority = _mods()[0]
    control = tmp_path / "ws"
    control.mkdir()
    assert authority.hold_state(control, NOW) == (False, "")
    (control / "HOLD").write_text(json.dumps({"v": 1, "by": "phone", "command": "pause", "set_at":
                                              "2026-01-02T12:00:00+00:00", "expires_at": "2026-01-02T14:00:00+00:00",
                                              "source": source()}))
    assert authority.hold_state(control, NOW)[0] is False
    assert authority.hold_state(control, NOW - timedelta(hours=2))[0] is True
    (control / "HOLD").write_text("{garbage")
    assert authority.hold_state(control, NOW)[0] is True
    assert authority.hold_state(tmp_path / "missing", NOW) == (True, "control_unavailable")


def test_missing_control_dir_fails_closed(tmp_path):
    with FakeTodoist() as fake:
        task = fake.add("task-001")
        data, control = hands_env(tmp_path, fake.base_url)
        control.rmdir()
        doc = reschedule_doc(task)
        grant_for(data, doc)
        response = process(data, doc)
        assert (response["status"], response["code"]) == ("refused", "held")
        assert fake.requests == []


def test_explicit_ruby_workspace_setting_is_honoured(tmp_path):
    with FakeTodoist() as fake:
        task = fake.add("task-001")
        elsewhere = tmp_path / "elsewhere"
        elsewhere.mkdir()
        data, control = hands_env(tmp_path, fake.base_url, extra={"ruby_workspace": str(elsewhere)})
        write_cli_hold(elsewhere)
        doc = reschedule_doc(task)
        grant_for(data, doc)
        assert process(data, doc)["code"] == "held"


# ---------- STOP ----------

def _stop(control: Path, at="2026-01-02T14:30:00+00:00", stop_id="s0123456789abcdef"):
    (control / "STOP").write_text(json.dumps({"v": 1, "stop_id": stop_id, "at": at, "by": "phone",
                                              "command": "stop"}))


def test_stop_voids_pending_requests_and_grants_once(tmp_path, monkeypatch):
    _a, executor, _l, _p, queue, _t = _mods()
    monkeypatch.setenv("TODOIST_API_TOKEN", "synthetic-test-token-not-a-credential")
    with FakeTodoist() as fake:
        task = fake.add("task-001")
        data, control = hands_env(tmp_path, fake.base_url)
        root = executor.queue_root(data)
        doc = reschedule_doc(task, now=NOW - timedelta(hours=1))
        grant = grant_for(data, doc, now=NOW - timedelta(hours=1))
        queue.enqueue(root, doc)
        _stop(control)
        executor.run_once(now=NOW, data=data)
        resp = queue.read_response(root, doc["request_id"])
        assert (resp["status"], resp["code"]) == ("refused", "stopped")
        assert (root / "voided" / f"{doc['request_id']}.json").exists()
        assert (root / "grants" / "voided" / f"{grant['grant_id']}.json").exists()
        assert fake.requests == []
        # STOP is handled once: a new request with a fresh (post-STOP) grant runs normally after the owner resumes
        doc2 = reschedule_doc(task, request_id="request_0002")
        grant_for(data, doc2)
        queue.enqueue(root, doc2)
        executor.run_once(now=NOW, data=data)
        assert queue.read_response(root, "request_0002")["status"] == "executed"


def test_old_consent_never_revives_after_stop(tmp_path):
    with FakeTodoist() as fake:
        task = fake.add("task-001")
        data, control = hands_env(tmp_path, fake.base_url)
        doc = reschedule_doc(task, now=NOW - timedelta(minutes=50))
        grant_for(data, doc, now=NOW - timedelta(minutes=50))   # consent given before the STOP
        _stop(control)                                         # STOP at 14:30, no HOLD any more (resumed)
        response = process(data, doc)
        assert (response["status"], response["code"]) == ("refused", "stopped")
        doc2 = reschedule_doc(task, request_id="request_0002")       # request after STOP, grant from before it
        grant_for(data, doc2, now=NOW - timedelta(minutes=50))
        assert process(data, doc2)["code"] == "grant:stopped"
        assert posts(fake) == []


def test_malformed_stop_marker_fails_closed(tmp_path):
    with FakeTodoist() as fake:
        task = fake.add("task-001")
        data, control = hands_env(tmp_path, fake.base_url)
        (control / "STOP").write_text("not json")
        doc = reschedule_doc(task)
        grant_for(data, doc)
        assert process(data, doc)["code"] == "held"
        assert fake.requests == []


# ---------- undo is always allowed, bounded to executor-owned records ----------

def test_undo_still_works_under_hold_and_after_stop(tmp_path):
    _a, _e, _l, p, _q, _t = _mods()
    with FakeTodoist() as fake:
        task = fake.add("task-001", due_date="2026-01-05")
        data, control = hands_env(tmp_path, fake.base_url)
        doc = reschedule_doc(task)
        grant_for(data, doc)
        done = process(data, doc)
        assert done["status"] == "executed"
        write_cli_hold(control)
        _stop(control, at=(NOW + timedelta(minutes=1)).isoformat())
        undo = p.build_undo(done["undo_token"], request_id="request_0002", why_ref="proposal:1",
                            now=NOW + timedelta(minutes=5))
        response = process(data, undo, now=NOW + timedelta(minutes=5))
        assert response["status"] == "undone", response
        assert fake.tasks["task-001"]["due"]["date"] == "2026-01-05"


def test_undo_of_an_unknown_token_is_refused_under_hold(tmp_path):
    _a, _e, _l, p, _q, _t = _mods()
    with FakeTodoist() as fake:
        data, control = hands_env(tmp_path, fake.base_url)
        write_cli_hold(control)
        undo = p.build_undo("unknown_token_1234567890", request_id="request_0001", why_ref="proposal:1", now=NOW)
        response = process(data, undo)
        assert (response["status"], response["code"]) == ("refused", "undo_unknown")
        assert posts(fake) == []


# ---------- protocol v2: version and taint provenance at the boundary ----------

def test_v1_requests_are_rejected():
    p = _mods()[3]
    doc = reschedule_doc({"id": "task-001", "content": "x"})
    assert doc["v"] == 2
    old = {k: v for k, v in doc.items() if k not in ("evidence_sources", "taint")}
    old["v"] = 1
    assert p.validate_request(old, NOW) == (False, "schema:keys")


@pytest.mark.parametrize("sources,taint", [(["todoist"], "none"), (["todoist", "mail"], "external"),
                                           (["web"], "external"), (["notes_obsidian"], "external"),
                                           (["somethingnew"], "external")])
def test_request_taint_is_derived_from_evidence(sources, taint):
    doc = reschedule_doc({"id": "task-001", "content": "x"}, sources=sources)
    assert doc["taint"] == taint and doc["evidence_sources"] == sorted(set(sources))


@pytest.mark.parametrize("mutate,code", [
    (lambda d: d.update(taint="none", evidence_sources=["mail", "todoist"]), "schema:taint"),
    (lambda d: d.pop("taint"), "schema:keys"),
    (lambda d: d.pop("evidence_sources"), "schema:keys"),
    (lambda d: d.update(evidence_sources=[]), "schema:evidence_sources"),
    (lambda d: d.update(evidence_sources=["Mail!"]), "schema:evidence_sources"),
    (lambda d: d.update(taint="clean"), "schema:taint"),
])
def test_forged_or_dropped_taint_is_rejected(mutate, code):
    p = _mods()[3]
    doc = reschedule_doc({"id": "task-001", "content": "x"}, sources=["todoist", "mail"])
    mutate(doc)
    assert p.validate_request(doc, NOW) == (False, code)


def test_tainted_request_executes_only_with_an_exact_grant(tmp_path):
    with FakeTodoist() as fake:
        task = fake.add("task-001")
        data, _ = hands_env(tmp_path, fake.base_url)
        doc = reschedule_doc(task, sources=["mail", "todoist"], level="act")
        assert process(data, doc)["code"] == "no_grant"
        doc2 = reschedule_doc(task, request_id="request_0002", sources=["mail", "todoist"])
        grant_for(data, doc2)
        assert process(data, doc2)["status"] == "executed"


# ---------- registered dispatch boundary (run_once over the file queue) and the cross-repo fixtures ----------

def test_run_once_executes_queued_request_with_grant_through_the_real_dispatch(tmp_path, monkeypatch):
    _a, executor, _l, _p, queue, _t = _mods()
    monkeypatch.setenv("TODOIST_API_TOKEN", "synthetic-test-token-not-a-credential")
    with FakeTodoist() as fake:
        task = fake.add("task-001", due_date="2026-01-05")
        data, _ = hands_env(tmp_path, fake.base_url)
        root = executor.queue_root(data)
        doc = reschedule_doc(task)
        grant_for(data, doc)
        queue.enqueue(root, doc)
        no_grant = reschedule_doc(task, request_id="request_0002", due="2026-02-09")
        queue.enqueue(root, no_grant)
        counts = executor.run_once(now=NOW, data=data)
        assert counts == {"executed": 1, "refused": 1}
        assert queue.read_response(root, "request_0002")["code"] == "no_grant"
        assert fake.tasks["task-001"]["due"]["date"] == "2026-02-03"


def test_queue_layout_has_grant_held_and_voided_dirs(tmp_path):
    queue = _mods()[4]
    root = tmp_path / "q"
    queue.ensure(root)
    for sub in ("incoming", "processing", "done", "responses", "held", "voided", "grants", "grants/used",
                "grants/voided"):
        assert (root / sub).is_dir() and stat.S_IMODE((root / sub).stat().st_mode) == 0o700


def test_shared_contract_fixtures_hold(tmp_path):
    """``tests/fixtures/grants/contract.json`` is the serialization contract the calendar executor tester reuses:
    each case is a request + grant + expected verdict at a fixed time and configured source."""
    authority = _mods()[0]
    spec = json.loads((FIXTURES / "contract.json").read_text(encoding="utf-8"))
    from datetime import datetime
    now = datetime.fromisoformat(spec["now"])
    assert spec["canonical"] == {"sort_keys": True, "separators": [",", ":"], "ensure_ascii": False,
                                 "allow_nan": False, "encoding": "utf-8"}
    for case in spec["cases"]:
        root = tmp_path / case["name"]
        (root / "grants" / "used").mkdir(parents=True)
        g = case["grant"]
        path = root / "grants" / f"{g['grant_id']}.json"
        path.write_text(json.dumps(g), encoding="utf-8")
        os.chmod(path, 0o600)
        ok, code = authority.authorize(root, case["request"], now, source_cfg=spec["grant_source"], stop=None)
        assert code == case["expect"], case["name"]
        assert ok is (case["expect"] == "ok")

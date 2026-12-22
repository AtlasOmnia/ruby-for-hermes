"""Session-only operator recovery: synthetic stores, inert router, independent gate cases."""
import importlib
import json
from datetime import timedelta

import pytest
from conftest import et
from ruby import asks, extract, learned, local_chat, local_transport, router, scan_tick, scanner, store
from test_tick_scan import setup, FakeRouter

NOW = et(2026, 11, 23, 10)
SLOT = "2026-11-23T09:00"


@pytest.fixture
def env(tmp_path, data_dir, monkeypatch):
    setup(tmp_path, data_dir)
    conn = store.open_store(data_dir)
    for _ in range(3):
        scan_tick._record(conn, NOW, SLOT, "offline", None)
    def forbidden(*a, **kw):
        pytest.fail("outbound ask or memory ingestion attempted")
    monkeypatch.setattr(asks, "maybe_ask", forbidden)
    monkeypatch.setattr(learned, "ingest_memories", forbidden)
    yield conn, data_dir
    conn.close()


def subject(monkeypatch):
    # An absent supported entry is an explicit missing-behavior assertion, not import-error RED.
    from ruby import scan_tick
    assert hasattr(scan_tick, "recover_sessions"), "bounded session-only recovery entry missing"
    mod = importlib.import_module("ruby.scan_recovery")
    monkeypatch.setattr(mod, "_now", lambda: NOW)
    return mod


class Ready(FakeRouter):
    def __init__(self, outcome="ok", ready="ok", hook=None):
        super().__init__(outcome)
        self.ready = ready
        self.hook = hook
        self.ready_calls = 0
    def wait_ready(self, *a, **kw):
        self.ready_calls += 1
        return router.RouterResult(self.ready)
    def complete(self, *a, **kw):
        if self.hook:
            self.hook()
        return super().complete(*a, **kw)


def run(mod, env, fr=None, slot=SLOT):
    c, d = env
    return mod.recover_sessions(c, d, slot=slot, router=fr or Ready())


def recovery_rows(c):
    return [dict(r) for r in c.execute("SELECT * FROM scans WHERE scan_id LIKE 'session-recovery:%'")]


def test_offline_exhausted_one_recovery_idempotent(env, monkeypatch):
    mod = subject(monkeypatch)
    c, d = env
    fr = Ready()
    assert run(mod, env, fr)["outcome"] == "ok"
    assert fr.calls == 1 and store.get_watermark(c, "default") is not None
    assert run(mod, env, fr)["reason"] == "already_recovered"
    assert len(recovery_rows(c)) == 1 and c.execute("SELECT count(*) FROM scans").fetchone()[0] == 4
    assert scan_tick.maybe_run(c, d, NOW, router=fr) is None
    assert fr.calls == 1


@pytest.mark.parametrize("outcome", ["ok", "partial", "busy_timeout", "error", "failed"])
def test_not_exclusively_offline(env, monkeypatch, outcome):
    mod = subject(monkeypatch)
    c, _ = env
    c.execute("UPDATE scans SET outcome=? WHERE id=(SELECT min(id) FROM scans)", (outcome,))
    fr = Ready()
    assert run(mod, env, fr)["reason"] == "not_offline_exhausted"
    assert fr.calls == 0 and fr.ready_calls == 0 and not recovery_rows(c)


def test_not_exhausted(env, monkeypatch):
    mod = subject(monkeypatch)
    c, d = env
    cfg = json.loads((d / "scan.json").read_text())
    cfg["max_attempts_per_slot"] = 4
    (d / "scan.json").write_text(json.dumps(cfg))
    assert run(mod, env)["reason"] == "not_offline_exhausted"
    assert not recovery_rows(c)


@pytest.mark.parametrize("marker", ["HOLD", "STOP"])
def test_held_or_invalid_stop_before_acquisition(env, monkeypatch, marker):
    mod = subject(monkeypatch)
    c, d = env
    (d / marker).write_text("on")
    assert run(mod, env)["reason"] in ("held", "stop_invalid")
    assert not recovery_rows(c)
    assert c.execute("SELECT count(*) FROM leases").fetchone()[0] == 0


def test_busy_scan_lease(env, monkeypatch):
    mod = subject(monkeypatch)
    c, _ = env
    store.acquire_lease(c, "scan", "other", 300, NOW)
    assert run(mod, env)["reason"] == "lease_busy"
    assert not recovery_rows(c)


@pytest.mark.parametrize("slot", ["2026-11-22T09:00", "2026-11-23T18:00", "garbage"])
def test_wrong_window(env, monkeypatch, slot):
    mod = subject(monkeypatch)
    assert run(mod, env, slot=slot)["reason"] == "window"
    assert not recovery_rows(env[0])


@pytest.mark.parametrize("outcome", ["offline", "busy_timeout", "model_missing"])
def test_readiness_before_source_read_consumes_one_shot(env, monkeypatch, outcome):
    mod = subject(monkeypatch)
    monkeypatch.setattr(scanner, "read_store", lambda *a, **kw: pytest.fail("read before readiness"))
    fr = Ready(ready=outcome)
    assert run(mod, env, fr)["outcome"] == outcome
    assert fr.calls == 0 and store.get_watermark(env[0], "default") is None
    assert run(mod, env)["reason"] == "already_recovered"


def test_failed_inference_no_watermark(env, monkeypatch):
    mod = subject(monkeypatch)
    assert run(mod, env, Ready("offline"))["outcome"] == "offline"
    assert store.get_watermark(env[0], "default") is None
    assert env[0].execute("SELECT count(*) FROM candidates").fetchone()[0] == 0
    assert run(mod, env)["reason"] == "already_recovered"


@pytest.mark.parametrize("mutation,reason", [("hold", "held"), ("stop", "stopped"), ("lease", "lease_lost"),
                                               ("window", "window"), ("deadline", "deadline")])
def test_revoked_during_inference_no_commit(env, monkeypatch, mutation, reason):
    mod = subject(monkeypatch)
    c, d = env
    def revoke():
        if mutation == "hold":
            (d / "HOLD").write_text("on")
        elif mutation == "stop":
            (d / "STOP").write_text(json.dumps({"v": 1, "stop_id": "s" + "1" * 16, "at": store.iso(NOW),
                                               "by": "phone", "command": "stop"}))
        elif mutation == "lease":
            c.execute("UPDATE leases SET holder='other' WHERE name='scan'")
        elif mutation == "window":
            monkeypatch.setattr(mod, "_now", lambda: NOW + timedelta(hours=9))
        else:
            monkeypatch.setattr(mod.time, "monotonic", lambda: 10**15)
    assert run(mod, env, Ready(hook=revoke))["reason"] == reason
    assert store.get_watermark(c, "default") is None
    assert c.execute("SELECT count(*) FROM candidates").fetchone()[0] == 0


def test_filtered_batch_guard_inside_commit(env, monkeypatch):
    mod = subject(monkeypatch)
    c, d = env
    original = extract._commit
    def revoke_then_commit(*args, **kwargs):
        (d / "HOLD").write_text("on")
        return original(*args, **kwargs)
    monkeypatch.setattr(extract, "_commit", revoke_then_commit)
    monkeypatch.setattr(scanner, "batches", lambda excerpt, cap: [])
    out = run(mod, env)
    assert out["reason"] == "held"
    assert store.get_watermark(c, "default") is None
    assert not c.in_transaction


def test_reentrant_competitor_and_crash_reservation(env, monkeypatch):
    mod = subject(monkeypatch)
    c, d = env
    peer = store.open_existing(d)
    assert peer is not None
    observed = []
    def compete():
        observed.append(run(mod, (peer, d))["reason"])
        raise RuntimeError("synthetic crash")
    try:
        assert run(mod, env, Ready(hook=compete))["outcome"] == "error"
        assert observed == ["lease_busy"]
        assert run(mod, env)["reason"] == "already_recovered"
        assert len(recovery_rows(c)) == 1
    finally:
        peer.close()


def test_normal_rechecks_budget_after_lease(env, monkeypatch):
    c, d = env
    c.execute("DELETE FROM scans WHERE id=(SELECT max(id) FROM scans)")  # synthetic fixture only
    acquire = store.acquire_lease
    def interleave(*a, **kw):
        scan_tick._record(c, NOW, SLOT, "offline", None)
        return acquire(*a, **kw)
    monkeypatch.setattr(store, "acquire_lease", interleave)
    fr = Ready()
    assert scan_tick.maybe_run(c, d, NOW, router=fr) is None, "stale normal budget admitted an extra scan"
    assert fr.calls == 0


def test_fake_time_refused(env, monkeypatch):
    mod = subject(monkeypatch)
    monkeypatch.setenv("RUBY_NOW", NOW.isoformat())
    assert run(mod, env)["reason"] == "environment_override"
    assert not recovery_rows(env[0])


class ItemRouter(Ready):
    def complete(self, messages, schema, **kwargs):
        self.calls += 1
        ref = json.loads(messages[-1]["content"])["messages"][0]["ref"]
        return router.RouterResult("ok", data={"items": [{"kind": "preference", "text": "Prefers quiet outings",
                                  "message_ref": ref, "due": None, "confidence": 0.9}]})


def test_session_facts_candidates_and_memory_excluded(env, monkeypatch):
    mod = subject(monkeypatch)
    c, d = env
    cfg = json.loads((d / "scan.json").read_text())
    cfg["memory"] = {"enabled": True, "notes": True}
    (d / "scan.json").write_text(json.dumps(cfg))
    out = run(mod, env, ItemRouter())
    assert out["candidates_added"] == 1 and out["facts_added"] == 1
    row = recovery_rows(c)[0]
    assert json.loads(row["memory"])["outcome"] == "excluded_session_only"


def test_revocation_after_writes_rolls_back_whole_batch(env, monkeypatch):
    mod = subject(monkeypatch)
    c, d = env
    set_watermark = store.set_watermark
    def revoked(*a, **kw):
        set_watermark(*a, **kw)
        (d / "HOLD").write_text("on")
    monkeypatch.setattr(store, "set_watermark", revoked)
    assert run(mod, env, ItemRouter())["reason"] == "held"
    assert store.get_watermark(c, "default") is None
    assert c.execute("SELECT count(*) FROM candidates").fetchone()[0] == 0
    assert c.execute("SELECT count(*) FROM learned_facts").fetchone()[0] == 0
    assert not c.in_transaction


def test_paraphrase_failure_cannot_advance_watermark(env, monkeypatch):
    mod = subject(monkeypatch)
    class CopyThenOffline(Ready):
        def complete(self, messages, schema, **kwargs):
            self.calls += 1
            if self.calls > 1:
                return router.RouterResult("offline")
            msg = json.loads(messages[-1]["content"])["messages"][0]
            return router.RouterResult("ok", data={"items": [{"kind": "want", "text": msg["text"],
                    "message_ref": msg["ref"], "due": None, "confidence": 0.8}]})
    # Force the existing verbatim retry seam; short synthetic fixtures normally do not meet its length floor.
    monkeypatch.setattr(extract.verbatim, "split", lambda items, key, sources: ([], items))
    fr = CopyThenOffline()
    run(mod, env, fr)
    assert fr.calls == 2
    assert store.get_watermark(env[0], "default") is None, "failed paraphrase must not commit recovery batch"


def test_interruption_is_not_success_and_is_consumed(env, monkeypatch):
    mod = subject(monkeypatch)
    def interrupt():
        raise KeyboardInterrupt()
    with pytest.raises(KeyboardInterrupt):
        run(mod, env, Ready(hook=interrupt))
    assert recovery_rows(env[0])[0]["outcome"] == "interrupted"
    assert run(mod, env)["reason"] == "already_recovered"


def test_abandoned_reservation_after_lease_expiry_cannot_replay(env, monkeypatch):
    mod = subject(monkeypatch)
    rec = scan_tick._base(NOW, SLOT)
    rec.update(scan_id=mod.PREFIX + SLOT, outcome="running")
    store.record_scan(env[0], rec)
    store.acquire_lease(env[0], "scan", "dead-process", 1, NOW - timedelta(hours=1))
    assert run(mod, env)["reason"] == "already_recovered"
    assert recovery_rows(env[0])[0]["outcome"] == "running"


@pytest.mark.parametrize("phase", ["before", "inference"])
def test_gpu_lease_gate(env, monkeypatch, phase):
    mod = subject(monkeypatch)
    c, d = env
    def hold():
        (d / "GPU_LEASE").write_text("held")
    if phase == "before":
        hold()
    assert run(mod, env, Ready(hook=hold))["reason"] == "gpu_lease"
    assert store.get_watermark(c, "default") is None
    assert len(recovery_rows(c)) == (phase == "inference")


def test_disabled_and_before_first_slot(env, monkeypatch):
    mod = subject(monkeypatch)
    c, d = env
    monkeypatch.setattr(mod, "_now", lambda: NOW - timedelta(hours=3))
    assert run(mod, env)["reason"] == "window"
    monkeypatch.setattr(mod, "_now", lambda: NOW)
    cfg = json.loads((d / "scan.json").read_text())
    cfg["enabled"] = False
    (d / "scan.json").write_text(json.dumps(cfg))
    assert run(mod, env)["reason"] == "disabled"
    assert not recovery_rows(c)


def test_recovery_rechecks_eligibility_under_lease(env, monkeypatch):
    mod = subject(monkeypatch)
    c, d = env
    acquire = store.acquire_lease
    def interleave(*a, **kw):
        c.execute("UPDATE scans SET outcome='ok' WHERE id=(SELECT min(id) FROM scans)")
        return acquire(*a, **kw)
    monkeypatch.setattr(store, "acquire_lease", interleave)
    assert run(mod, env)["reason"] == "not_offline_exhausted"
    assert not recovery_rows(c)


def test_configured_router_transport_is_bounded_and_local(env, monkeypatch):
    mod = subject(monkeypatch)
    c, d = env
    (d / "router.json").write_text(json.dumps({"base_url": "http://127.0.0.1:18080", "model": "synthetic"}))
    seen = []
    def transport(method, url, body, connect_timeout, total_timeout):
        seen.append((method, url, total_timeout))
        assert url.startswith("http://127.0.0.1:18080/")
        assert 0 < connect_timeout <= 5 and 0 < total_timeout <= 300
        if method == "GET":
            return (200, {"data": [{"id": "synthetic"}]}) if "/models" in url else (200, [{"is_processing": False}])
        assert body["model"] == "synthetic"
        return 200, {"choices": [{"message": {"content": '{"items": []}'}}]}
    monkeypatch.setattr(router, "http_transport", transport)
    assert mod.recover_sessions(c, d, slot=SLOT)["outcome"] == "ok"
    assert len([v for v in seen if v[0] == "POST"]) == 1


def test_cli_explicit_scope_and_no_creation(env, monkeypatch, capsys):
    mod = subject(monkeypatch)
    c, d = env
    with pytest.raises(SystemExit) as exc:
        mod.main(["--data-dir", str(d), "--slot", SLOT, "--apply"])
    assert exc.value.code == 2
    assert not recovery_rows(c)
    (d / "HOLD").write_text("on")
    assert mod.main(["--data-dir", str(d), "--slot", SLOT, "--session-only", "--apply"]) == 2
    assert '"reason": "held"' in capsys.readouterr().out


def test_completion_budget_includes_paraphrase_retry(env, monkeypatch):
    mod = subject(monkeypatch)
    monkeypatch.setattr(mod, "MAX_COMPLETIONS", 1)
    monkeypatch.setattr(extract.verbatim, "split", lambda items, key, sources: ([], items))
    fr = ItemRouter()
    assert run(mod, env, fr)["reason"] == "completion_budget"
    assert fr.calls == 1 and store.get_watermark(env[0], "default") is None


def test_deadline_during_readiness_blocks_source_and_post(env, monkeypatch):
    mod = subject(monkeypatch)
    c, d = env
    clock = [100.0]
    monkeypatch.setattr(mod.time, "monotonic", lambda: clock[0])
    (d / "router.json").write_text(json.dumps({"base_url": "http://127.0.0.1:18080", "model": "synthetic"}))
    monkeypatch.setattr(scanner, "read_store", lambda *a, **kw: pytest.fail("expired source read"))
    def transport(method, *args):
        assert method == "GET"
        clock[0] += mod.MAX_SECONDS
        return 200, {"data": [{"id": "synthetic"}]}
    monkeypatch.setattr(router, "http_transport", transport)
    assert mod.recover_sessions(c, d, slot=SLOT)["reason"] == "deadline"
    assert store.get_watermark(c, "default") is None


def test_expired_scan_lease_during_inference_blocks_commit(env, monkeypatch):
    mod = subject(monkeypatch)
    c, d = env
    def expire():
        c.execute("UPDATE leases SET expires_at=? WHERE name='scan'", (store.iso(NOW),))
    assert run(mod, env, Ready(hook=expire))["reason"] == "lease_lost"
    assert store.get_watermark(c, "default") is None


def test_cloud_config_refused_before_reservation(env, monkeypatch):
    mod = subject(monkeypatch)
    c, d = env
    (d / "router.json").write_text(json.dumps({"base_url": "https://api.openai.com/v1", "model": "m"}))
    assert mod.recover_sessions(c, d, slot=SLOT)["reason"] == "config_invalid"
    assert not recovery_rows(c)


def test_historical_stop_and_expired_hold_do_not_become_permanent_stop(env, monkeypatch):
    mod = subject(monkeypatch)
    c, d = env
    (d / "STOP").write_text(json.dumps({"v": 1, "stop_id": "s" + "2" * 16,
        "at": store.iso(NOW - timedelta(hours=2)), "by": "phone", "command": "stop"}))
    (d / "HOLD").write_text(json.dumps({"v": 1, "by": "phone", "expires_at": store.iso(NOW - timedelta(hours=1))}))
    assert run(mod, env)["outcome"] == "ok"
    assert (d / "STOP").exists() and (d / "HOLD").exists()


def test_interrupt_inside_batch_rolls_back(env, monkeypatch):
    mod = subject(monkeypatch)
    c, d = env
    original = store.set_watermark
    def interrupt(*a, **kw):
        original(*a, **kw)
        raise KeyboardInterrupt()
    monkeypatch.setattr(store, "set_watermark", interrupt)
    with pytest.raises(KeyboardInterrupt):
        run(mod, env, ItemRouter())
    assert not c.in_transaction
    assert store.get_watermark(c, "default") is None
    assert c.execute("SELECT count(*) FROM candidates").fetchone()[0] == 0
    assert c.execute("SELECT count(*) FROM learned_facts").fetchone()[0] == 0


def test_successful_cli_uses_exact_target_no_tick_or_send(env, monkeypatch, capsys):
    mod = subject(monkeypatch)
    c, d = env
    (d / "router.json").write_text(json.dumps({"base_url": "http://127.0.0.1:18080", "model": "synthetic"}))
    def transport(method, url, *args):
        if method == "GET":
            return (200, {"data": [{"id": "synthetic"}]}) if "/models" in url else (200, [{"is_processing": False}])
        return 200, {"choices": [{"message": {"content": '{"items": []}'}}]}
    monkeypatch.setattr(router, "http_transport", transport)
    monkeypatch.setattr(scan_tick, "run_scan", lambda *a, **kw: pytest.fail("ordinary full scan invoked"))
    from ruby import tick, dream, sender
    for module, name in [(tick, "run"), (dream, "main"), (sender, "deliver_offer")]:
        monkeypatch.setattr(module, name, lambda *a, **kw: pytest.fail("non-recovery effect invoked"))
    assert mod.main(["--data-dir", str(d), "--slot", SLOT, "--session-only", "--apply"]) == 0
    assert json.loads(capsys.readouterr().out)["scope"] == "session-only"
    assert len(recovery_rows(c)) == 1


# ---------- the openai-local client: its own loopback transport, the same bounds ----------

LOCAL_CFG = {"client": "openai-local", "base_url": "http://127.0.0.1:18080", "model": "synthetic"}
LOCAL_REPLY = json.dumps({"choices": [{"index": 0, "finish_reason": "stop", "message": {
    "role": "assistant", "content": '{"items": []}'}}]}).encode()


def local_server(monkeypatch, d, *, models=("synthetic",), get=None, post=None):
    """``router.json`` selects openai-local; the stock loopback transport is replaced at its lowest seam."""
    (d / "router.json").write_text(json.dumps(LOCAL_CFG))
    seen = []
    def request(method, port, path, body, connect_timeout, total_timeout):
        assert port == 18080 and 0 < connect_timeout <= 5 and 0 < total_timeout <= 300
        seen.append((method, path, connect_timeout, total_timeout))
        if method == "GET":
            if get:
                get(len(seen))
            return 200, json.dumps({"data": [{"id": m} for m in models]}).encode()
        if post:
            post()
        return 200, LOCAL_REPLY
    monkeypatch.setattr(local_transport, "request", request)
    monkeypatch.setattr(router, "http_transport", lambda *a, **kw: pytest.fail("llama.cpp transport used"))
    return seen


def test_openai_local_recovery_runs_over_its_own_transport(env, monkeypatch):
    mod = subject(monkeypatch)
    c, d = env
    seen = local_server(monkeypatch, d)
    out = mod.recover_sessions(c, d, slot=SLOT)
    assert (out["outcome"], out["reason"]) == ("ok", "session_only")
    assert [v[:2] for v in seen][:3] == [("GET", "/v1/models"), ("GET", "/v1/models"), ("POST", "/v1/chat/completions")]
    assert {v[:2] for v in seen[3:]} == {("GET", "/v1/models")}   # one availability check for each further store
    assert store.get_watermark(c, "default") is not None
    assert len(recovery_rows(c)) == 1 and "idle" not in json.dumps(recovery_rows(c)[0], default=str)
    n = len(seen)
    assert mod.recover_sessions(c, d, slot=SLOT)["reason"] == "already_recovered" and len(seen) == n


def test_openai_local_recovery_time_left_bounds_every_call(env, monkeypatch):
    mod = subject(monkeypatch)
    c, d = env
    monkeypatch.setattr(mod, "MAX_SECONDS", 4)
    seen = local_server(monkeypatch, d)
    assert mod.recover_sessions(c, d, slot=SLOT)["outcome"] == "ok"
    assert len(seen) >= 3 and all(connect <= 4 and total <= 4 for _, _, connect, total in seen)


def test_openai_local_recovery_without_the_model_reads_nothing(env, monkeypatch):
    mod = subject(monkeypatch)
    c, d = env
    seen = local_server(monkeypatch, d, models=("other",))
    monkeypatch.setattr(scanner, "read_store", lambda *a, **kw: pytest.fail("read before availability"))
    assert mod.recover_sessions(c, d, slot=SLOT)["outcome"] == "model_missing"
    assert len(seen) == 1 and store.get_watermark(c, "default") is None


def test_openai_local_recovery_does_not_wait_for_an_offline_server(env, monkeypatch):
    mod = subject(monkeypatch)
    c, d = env
    def down(_n):
        raise ConnectionRefusedError()
    seen = local_server(monkeypatch, d, get=down)
    monkeypatch.setattr(scanner, "read_store", lambda *a, **kw: pytest.fail("read before availability"))
    assert mod.recover_sessions(c, d, slot=SLOT)["outcome"] == "offline"
    assert len(seen) == 1


@pytest.mark.parametrize("name,reason", [("HOLD", "held"), ("GPU_LEASE", "gpu_lease")])
@pytest.mark.parametrize("when", ["before send", "during send"])
def test_openai_local_recovery_revoked_around_the_request(env, monkeypatch, name, reason, when):
    mod = subject(monkeypatch)
    c, d = env
    def revoke(*_):
        (d / name).write_text("on")
    hook = {"get": lambda n: revoke() if n == 2 else None} if when == "before send" else {"post": revoke}
    seen = local_server(monkeypatch, d, **hook)
    assert mod.recover_sessions(c, d, slot=SLOT)["reason"] == reason
    assert [v[0] for v in seen].count("POST") == (when == "during send")
    assert store.get_watermark(c, "default") is None


def test_openai_local_recovery_held_after_the_last_check_sends_nothing(env, monkeypatch):
    mod = subject(monkeypatch)
    c, d = env
    seen = local_server(monkeypatch, d)
    build = local_chat.build_request
    def held_while_building(**kw):
        if seen:   # the config check also builds one request, before anything is polled
            (d / "HOLD").write_text("on")
        return build(**kw)
    monkeypatch.setattr(local_chat, "build_request", held_while_building)
    assert mod.recover_sessions(c, d, slot=SLOT)["reason"] == "held"
    assert [v[0] for v in seen] == ["GET", "GET"] and store.get_watermark(c, "default") is None


def test_openai_local_recovery_deadline_during_availability(env, monkeypatch):
    mod = subject(monkeypatch)
    c, d = env
    clock = [100.0]
    monkeypatch.setattr(mod.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(scanner, "read_store", lambda *a, **kw: pytest.fail("expired source read"))
    def slow(_n):
        clock[0] += mod.MAX_SECONDS
    local_server(monkeypatch, d, get=slow)
    assert mod.recover_sessions(c, d, slot=SLOT)["reason"] == "deadline"

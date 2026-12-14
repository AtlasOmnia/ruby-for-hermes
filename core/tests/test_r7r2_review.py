"""R7 r2: review REVIEW (REVISE) findings 2-10 as regression tests, from the critic's probes
(``probes/levels.json`` D / D2 / D3 / C / C2 / C3, ``probes/chain.json`` B / G / E / K / F).

Every endpoint is a scripted fake or a loopback test server on an ephemeral port; no model endpoint is contacted.
"""
from __future__ import annotations

import http.server
import json
import socket
import threading

import pytest

import test_dream as td
import test_r7_router_chain as r7
import test_tick_judge as ttj
from conftest import et
from judge_helpers import MODEL, decision
from router_helpers import FakeClock, FakeTransport, completion_doc, models_doc, slots_doc
from ruby import bench, paths, rollup, router, store

PRIMARY, TI, TS, TI_MODEL = r7.PRIMARY, r7.TI, r7.TS, r7.TI_MODEL
DOWN, ready, MSGS, SCHEMA = r7.DOWN, r7.ready, r7.MSGS, r7.SCHEMA


@pytest.fixture
def env_file(tmp_path):
    p = tmp_path / ".env"
    p.write_text(f"{r7.TI_KEY}={r7.SECRET_TI}\n{r7.TS_KEY}={r7.SECRET_TS}\n")
    return p


def _metrics(data_dir):
    conn = store.open_store(data_dir)
    try:
        return rollup.build(conn, ttj.T0, paths.load_config(data_dir), hold=False)
    finally:
        conn.close()


def _att(res_or_list):
    items = res_or_list if isinstance(res_or_list, list) else res_or_list.attempts
    return [(a["endpoint"], a["outcome"], a["error"]) for a in items]


# ---------- finding 2: records say who answered and why each entry was passed over ----------

def test_a_tick_nobody_answered_names_no_answerer_and_keeps_the_attempts(data_dir, env_file):
    """probe D_500_then_down: relay down, the LAN GPU host returns 500, the VPN entry down."""
    r7._tick_setup(data_dir)
    scripts = {PRIMARY: DOWN, TI: ready(TI_MODEL, (500, {"error": "x"})), TS: DOWN}
    rec, row, t = r7._tick(data_dir, scripts, env_file)
    smp = json.loads(row["sampler"])
    assert row["decision"] == "skipped_offline" and "endpoint" not in smp
    assert ("lan-gpu", "http_error", "http_500") in _att(smp["attempts"])
    assert [a["endpoint"] for a in smp["attempts"]] == ["primary", "lan-gpu", "vpn-gpu"]
    h = _metrics(data_dir)["health"]
    assert h["answered_by"] == {}
    assert h["chain_passed_over"]["lan-gpu"] == {"http_error:http_500": 1}


def test_all_timeouts_are_a_failure_with_no_answerer(data_dir, env_file):
    """probe D2_all_timeout."""
    r7._tick_setup(data_dir)
    slow = lambda m: ready(m, socket.timeout("t"))   # noqa: E731
    rec, row, t = r7._tick(data_dir, {PRIMARY: slow(MODEL), TI: slow(TI_MODEL), TS: slow(MODEL)}, env_file)
    smp = json.loads(row["sampler"])
    assert row["decision"] == "failed" and "endpoint" not in smp
    assert {a["outcome"] for a in smp["attempts"]} == {"timeout"}
    assert _metrics(data_dir)["health"]["answered_by"] == {}


def test_a_wrong_lan_gpu_key_is_stored_with_the_tick_row(data_dir, env_file):
    """probe D3_wrong_key: 401 from the LAN GPU host, the VPN entry answers."""
    r7._tick_setup(data_dir)
    scripts = {PRIMARY: DOWN, TI: ready(TI_MODEL, (401, {"error": "auth"})), TS: ready(MODEL, decision("silent"))}
    rec, row, t = r7._tick(data_dir, scripts, env_file)
    smp = json.loads(row["sampler"])
    assert row["decision"] == "model_silent" and smp["endpoint"] == "vpn-gpu"
    assert ("lan-gpu", "http_error", "http_401") in _att(smp["attempts"])
    assert r7.SECRET_TI not in row["sampler"] and "invented" not in row["sampler"]
    h = _metrics(data_dir)["health"]
    assert h["answered_by"] == {"vpn-gpu": 1}
    # the primary was found down by the tick's readiness wait, so the judge request skipped it (health memory)
    assert h["chain_passed_over"] == {"primary": {"skipped:recently_unreachable": 1},
                                      "lan-gpu": {"http_error:http_401": 1}}


def test_a_broken_lan_gpu_entry_is_told_apart_from_a_down_one(data_dir, env_file):
    """the LAN GPU host lists another model id (broken entry: model_missing) while the relay is down (offline): the stored
    row says which is which, and the metrics count it."""
    r7._tick_setup(data_dir)
    other = {"GET /models": [(200, models_doc([("lan-gpu/some-other-model", "loaded")]))]}
    rec, row, t = r7._tick(data_dir, {PRIMARY: DOWN, TI: other, TS: ready(MODEL, decision("silent"))}, env_file)
    smp = json.loads(row["sampler"])
    assert row["decision"] == "model_silent" and smp["endpoint"] == "vpn-gpu"
    assert ("lan-gpu", "model_missing", "model_not_advertised") in _att(smp["attempts"])
    assert _metrics(data_dir)["health"]["chain_passed_over"]["lan-gpu"] == {"model_missing:model_not_advertised": 1}


def test_a_tick_whose_readiness_wait_found_nothing_stores_no_sampler_as_before(data_dir, env_file):
    """Known limit (judge_tick unchanged by R7, to keep the delta out of R6's files): a tick that never reached a
    judge request (all entries unusable at the readiness wait) is the usual skipped row without a sampler."""
    r7._tick_setup(data_dir)
    rec, row, t = r7._tick(data_dir, {PRIMARY: DOWN, TI: DOWN, TS: DOWN}, env_file)
    assert row["decision"] == "skipped_offline" and row["sampler"] is None
    assert "answered_by" not in _metrics(data_dir)["health"]


def test_without_fallbacks_the_tick_row_and_metrics_are_as_before(data_dir):
    r7._tick_setup(data_dir)
    (data_dir / "router.json").write_text(json.dumps({"base_url": PRIMARY, "model": MODEL, "max_tokens": 1024}))
    clock = FakeClock()
    ft = FakeTransport(ready(MODEL, decision("silent")), clock)
    r = router.Router({"base_url": PRIMARY, "model": MODEL, "max_tokens": 1024}, transport=ft, clock=clock.monotonic,
                      sleep=clock.sleep)
    from ruby import tick
    from judge_helpers import collectors
    tick.run(now=ttj.T0, collectors=collectors({"todoist": [ttj.TASK]}), judge_router=r, clock=clock.monotonic)
    conn = store.open_store(data_dir)
    try:
        row = dict(conn.execute("SELECT * FROM ticks ORDER BY rowid DESC LIMIT 1").fetchone())
    finally:
        conn.close()
    assert set(json.loads(row["sampler"])) == {"temperature", "top_p", "top_k", "max_tokens", "enable_thinking"}
    h = _metrics(data_dir)["health"]
    assert "answered_by" not in h and "chain_passed_over" not in h


def test_dream_failure_counts_name_no_answerer_but_keep_attempts(data_dir, env_file):
    conn = td.conn_(data_dir)
    td._connect_fixture(conn)
    bundle = r7._dream_router({PRIMARY: DOWN, TI: ready(TI_MODEL, (500, {"e": 1}), (500, {"e": 1})), TS: DOWN},
                              env_file)
    r7._dream_fire(data_dir, 23, 30, bundle)
    counts = json.loads(td.stage_rows(conn)["connect"]["counts"])
    assert "endpoint" not in counts
    assert ("lan-gpu", "http_error", "http_500") in _att(counts["attempts"])


def test_dream_success_counts_keep_endpoint_and_attempts(data_dir, env_file):
    conn = td.conn_(data_dir)
    f, c, _, _ = td._connect_fixture(conn)
    doc = td.connect_doc(td.proposal("Wednesday evening is free: a jazz outing for the book club would fit.",
                                     [f"F{f}", f"C{c}", "V1"]))
    bundle = r7._dream_router({PRIMARY: DOWN, TI: ready(TI_MODEL, doc, {"patterns": []}), TS: ready(MODEL)}, env_file)
    assert r7._dream_fire(data_dir, 23, 30, bundle)["outcome"] == "done"
    st = td.stage_rows(conn)
    counts = json.loads(st["connect"]["counts"])
    assert counts["endpoint"] == "lan-gpu" and _att(counts["attempts"])[-1] == ("lan-gpu", "ok", None)


def test_learn_model_counts_keep_endpoint_and_attempts(data_dir, env_file):
    import test_patterns_learn as tpl
    from acting_helpers import rec
    from datetime import timedelta
    from ruby import dream
    conn = store.open_store(data_dir)
    tpl._snap(conn, "t1", tpl.DAY, [rec(100 + i, f"Paint the fence {i}", due="2026-11-20") for i in range(4)])
    tpl._snap(conn, "t2", tpl.DAY + timedelta(hours=6),
              [rec(100 + i, f"Paint the fence {i}", due="2026-12-02", overdue=False) for i in range(4)])
    conn.close()
    r, t, clock = r7._dream_router({PRIMARY: DOWN, TI: ready(TI_MODEL, {"patterns": []}), TS: ready(MODEL)},
                                   env_file)
    dream.run(tpl.FIRE, router=r, calendar_fn=lambda now, days: [], clock=clock.monotonic, sleep=clock.sleep,
              sessions_fn=lambda since, until: [])
    conn = store.open_store(data_dir)
    try:
        _, counts = tpl._learn_counts(conn)
    finally:
        conn.close()
    m = counts["model"]
    assert m["outcome"] == "ok" and m["endpoint"] == "lan-gpu"
    assert _att(m["attempts"]) == [("primary", "skipped", "recently_unreachable"), ("lan-gpu", "ok", None)]


# ---------- finding 3: the dream's model-stage re-wait still waits for a connection ----------

def test_chain_regate_waits_up_to_the_deadline_like_the_single_endpoint(env_file):
    """probe C_chain_gate_then_regate: after the gate gave up (everything remembered down) a wait with no offline
    grace polls every entry in turn up to the deadline."""
    r, t, c = r7.make({PRIMARY: DOWN, TI: DOWN, TS: DOWN}, env_file)
    g = r.wait_ready(1500, offline_grace_s=90)
    assert g.outcome == "offline"
    t0, n = c.t, len(t.log)
    w = r.wait_ready(1500, offline_grace_s=None)
    assert w.outcome == "offline" and w.endpoint is None
    assert 1500 - 16 <= c.t - t0 <= 1500 + 1
    for base in (PRIMARY, TI, TS):
        assert len([x for x in t.log[n:] if x[0] == base]) >= 10
    assert [a["endpoint"] for a in w.attempts] == ["primary", "lan-gpu", "vpn-gpu"]


def test_chain_regate_takes_whichever_entry_comes_back_first(env_file):
    r, t, c = r7.make({PRIMARY: DOWN, TI: DOWN, TS: DOWN}, env_file)
    r.wait_ready(1500, offline_grace_s=90)
    t.fakes[TI].script["GET /models"] = [OSError("connect")] * 20 + [(200, models_doc([(TI_MODEL, "loaded")]))]
    t.fakes[TI].script["GET /slots"] = [(200, slots_doc([False]))]
    w = r.wait_ready(1500, offline_grace_s=None)
    assert w.outcome == "ok" and w.endpoint == "lan-gpu" and c.t - 1000 < 1500


def test_keys_missing_regate_is_the_single_endpoint_wait(tmp_path):
    """probe C2: both fallbacks unusable (key names absent): the regate is exactly the pre-R7 single-endpoint wait."""
    empty = tmp_path / ".env"
    empty.write_text("OTHER=1\n")
    r, t, c = r7.make({PRIMARY: DOWN, TI: ready(TI_MODEL), TS: ready(MODEL)}, empty)
    r.wait_ready(1500, offline_grace_s=90)
    t0, n = c.t, len(t.log)
    w = r.wait_ready(1500, offline_grace_s=None)
    chain = (round(c.t - t0, 1), len(t.log) - n)
    clock = FakeClock()
    ft = FakeTransport(DOWN, clock)
    single = router.Router({"base_url": PRIMARY, "model": MODEL, "poll_interval_s": 30}, transport=ft,
                           clock=clock.monotonic, sleep=clock.sleep)
    single.wait_ready(1500, offline_grace_s=90)
    t1, m = clock.t, len(ft.calls)
    single.wait_ready(1500, offline_grace_s=None)
    assert w.outcome == "offline" and chain == (round(clock.t - t1, 1), len(ft.calls) - m)


def test_all_model_missing_regate_returns_at_once_like_the_single_endpoint(env_file):
    other = {"GET /models": [(200, models_doc([("coder/other", "loaded")]))]}
    r, t, c = r7.make({PRIMARY: other, TI: other, TS: other}, env_file)
    w = r.wait_ready(1500, offline_grace_s=None)
    assert w.outcome == "model_missing" and c.t - 1000 < 1


def test_dream_relay_back_after_3_minutes_runs_the_model_stage_in_the_same_fire(data_dir, env_file):
    """probe C3_relay_back_after_180s: everything unreachable for 180 s, then the relay is back."""
    conn = td.conn_(data_dir)
    f, c, _, _ = td._connect_fixture(conn)
    doc = td.connect_doc(td.proposal("Wednesday evening is free: a jazz outing for the book club would fit.",
                                     [f"F{f}", f"C{c}", "V1"]))
    clock = FakeClock()
    calls = []

    def flap(method, url, body, ct, tt, **kw):
        calls.append((url, method))
        if clock.t - 1000 < 180 or not url.startswith(PRIMARY):
            raise ConnectionRefusedError()
        if "/models" in url:
            return 200, {"object": "list", "data": [{"id": MODEL, "status": {"value": "loaded"}}]}
        if "/slots" in url:
            return 200, [{"id": 0, "is_processing": False}]
        which = body["response_format"]["json_schema"]["name"]
        return 200, completion_doc(doc if "connect" in which else {"patterns": []}, model=MODEL)

    r = router.Router({**r7.chain_cfg(), router.ENV_FILE_KEY: str(env_file)}, transport=flap, clock=clock.monotonic,
                      sleep=clock.sleep, health=router.HealthMemory())
    out = td.run(data_dir, now=et(2026, 11, 23, 23, 30), router=r, clock=clock.monotonic, sleep=clock.sleep)
    st = td.stage_rows(conn)
    assert out["outcome"] == "done", out
    assert st["connect"]["status"] == "done" and json.loads(st["connect"]["counts"])["endpoint"] == "primary"
    assert clock.t - 1000 < 300


# ---------- finding 4: a busy / other-model FALLBACK moves on; the primary is still waited on ----------

def test_a_busy_lan_gpu_moves_on_to_vpn_after_a_short_wait(env_file):
    busy = {**ready(TI_MODEL), "GET /slots": [(200, slots_doc([True]))]}
    r, t, c = r7.make({PRIMARY: DOWN, TI: busy, TS: ready(MODEL)}, env_file)
    res = r.complete(MSGS, SCHEMA, deadline_s=600)
    assert res.outcome == "ok" and res.endpoint == "vpn-gpu" and t.posts(TI) == []
    assert ("lan-gpu", "busy_timeout", "slots_busy") in _att(res)
    assert c.t - 1000 <= 10 + router.FALLBACK_BUSY_WAIT_S + 1


def test_a_lan_gpu_on_another_model_moves_on(env_file):
    other = {"GET /models": [(200, models_doc([(TI_MODEL, "unloaded"), ("lan-gpu/coder", "loaded")]))]}
    r, t, c = r7.make({PRIMARY: DOWN, TI: other, TS: ready(MODEL)}, env_file)
    res = r.complete(MSGS, SCHEMA, deadline_s=600)
    assert res.endpoint == "vpn-gpu" and ("lan-gpu", "busy_timeout", "other_model") in _att(res)


def test_a_busy_last_entry_is_still_waited_on(env_file):
    busy = {**ready(MODEL), "GET /slots": [(200, slots_doc([True]))]}
    r, t, c = r7.make({PRIMARY: DOWN, TI: DOWN, TS: busy}, env_file)
    res = r.complete(MSGS, SCHEMA, deadline_s=300)
    assert res.outcome == "busy_timeout" and res.endpoint is None and t.posts() == []
    assert c.t - 1000 >= 300 - 1


def test_a_busy_primary_is_still_waited_on_to_the_deadline(env_file):
    busy = {**ready(MODEL), "GET /slots": [(200, slots_doc([True]))]}
    r, t, c = r7.make({PRIMARY: busy, TI: ready(TI_MODEL), TS: ready(MODEL)}, env_file)
    res = r.complete(MSGS, SCHEMA, deadline_s=300)
    assert res.outcome == "busy_timeout" and {x[0] for x in t.log} == {PRIMARY} and c.t - 1000 >= 299


# ---------- finding 5: a zero deadline gives every entry one readiness poll ----------

def test_deadline_zero_reaches_a_ready_fallback_without_waiting(env_file):
    """probe B_deadline0_wait_ready (scan_recovery calls wait_ready(0) / complete(deadline_s=0))."""
    r, t, c = r7.make({PRIMARY: DOWN, TI: ready(TI_MODEL), TS: ready(MODEL)}, env_file)
    w = r.wait_ready(0)
    assert w.outcome == "ok" and w.endpoint == "lan-gpu" and c.sleeps == []
    res = r.complete(MSGS, SCHEMA, deadline_s=0)
    assert res.outcome == "ok" and res.endpoint == "lan-gpu" and c.sleeps == []
    assert res.attempts[0] == {"endpoint": "primary", "outcome": "skipped", "error": "recently_unreachable"}


def test_deadline_zero_all_down_is_offline_at_once(env_file):
    r, t, c = r7.make({PRIMARY: DOWN, TI: DOWN, TS: DOWN}, env_file)
    w = r.wait_ready(0)
    assert w.outcome == "offline" and c.sleeps == [] and len(t.log) == 3


# ---------- finding 9: one 503 does not send the next 5 minutes elsewhere ----------

def test_one_503_does_not_mark_the_primary_down_but_two_do(env_file):
    """probe G_one_503_then."""
    ok = (200, completion_doc({"ok": True}, model=MODEL))
    r, t, c = r7.make({PRIMARY: ready(MODEL, (503, {"e": 1}), ok, (503, {"e": 1}), (503, {"e": 1})),
                       TI: ready(TI_MODEL), TS: ready(MODEL)}, env_file)
    assert r.complete(MSGS, SCHEMA, deadline_s=600).endpoint == "lan-gpu"
    assert r.complete(MSGS, SCHEMA, deadline_s=600).endpoint == "primary"     # a single 503: not remembered
    assert r.complete(MSGS, SCHEMA, deadline_s=600).endpoint == "lan-gpu"      # 503 (strike 1 again after the ok)
    assert r.complete(MSGS, SCHEMA, deadline_s=600).endpoint == "lan-gpu"      # 503 (strike 2: now remembered)
    res = r.complete(MSGS, SCHEMA, deadline_s=600)
    assert res.attempts[0] == {"endpoint": "primary", "outcome": "skipped", "error": "recently_unreachable"}


def test_an_unreachable_entry_is_still_remembered_at_once(env_file):
    r, t, c = r7.make({PRIMARY: DOWN, TI: ready(TI_MODEL), TS: ready(MODEL)}, env_file)
    r.complete(MSGS, SCHEMA, deadline_s=600)
    assert r.complete(MSGS, SCHEMA, deadline_s=600).attempts[0]["error"] == "recently_unreachable"


# ---------- finding 8: keys and hosts ----------

def test_a_key_a_header_cannot_carry_skips_that_entry(tmp_path):
    """probe E_unencodable_key: the entry is skipped with a reason, the next answers, nothing raises."""
    bad = tmp_path / ".env"
    bad.write_text(f"{r7.TI_KEY}=probe-key-\u2713-x\n{r7.TS_KEY}={r7.SECRET_TS}\n", encoding="utf-8")
    r, t, c = r7.make({PRIMARY: DOWN, TI: ready(TI_MODEL), TS: ready(MODEL)}, bad)
    res = r.complete(MSGS, SCHEMA, deadline_s=600)
    assert res.outcome == "ok" and res.endpoint == "vpn-gpu" and [x for x in t.log if x[0] == TI] == []
    assert ("lan-gpu", "skipped", "api_key_unusable") in _att(res)
    assert "\u2713" not in json.dumps(res.record()) and "probe-key" not in json.dumps(res.record())
    assert r.wait_ready(60).outcome == "ok"


class _Srv(http.server.ThreadingHTTPServer):
    daemon_threads = True


def test_a_key_a_header_cannot_carry_real_sockets(tmp_path):
    seen = []

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, doc):
            raw = json.dumps(doc).encode()
            self.send_response(code)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            seen.append(self.headers.get("Authorization"))
            self._send(200, {"data": [{"id": MODEL}]} if self.path.startswith("/models") else [])

        def do_POST(self):
            seen.append(self.headers.get("Authorization"))
            self.rfile.read(int(self.headers["Content-Length"]))
            self._send(200, completion_doc({"ok": True}, model=MODEL))

    srv = _Srv(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    bad = tmp_path / ".env"
    bad.write_text(f"{r7.TI_KEY}=probe-key-\u2713-x\n{r7.TS_KEY}={r7.SECRET_TS}\n", encoding="utf-8")
    try:
        cfg = {"schema": "ruby-router/v1", "base_url": f"http://127.0.0.1:{r7._closed_port()}", "model": MODEL,
               "connect_timeout_s": 1, "total_timeout_s": 10, "failover_grace_s": 0,
               "fallbacks": [{"label": "a", "base_url": f"http://127.0.0.1:{r7._closed_port()}", "model": TI_MODEL,
                              "api_key_env": r7.TI_KEY, "shares_primary_gpu": False},
                             {"label": "b", "base_url": f"http://127.0.0.1:{srv.server_port}", "model": MODEL,
                              "api_key_env": r7.TS_KEY}],
               router.ENV_FILE_KEY: str(bad)}
        rr = router.Router(cfg, health=router.HealthMemory())
        res = rr.complete(MSGS, SCHEMA, deadline_s=5, offline_grace_s=0)
        w = rr.wait_ready(5, offline_grace_s=0)
    finally:
        srv.shutdown()
        srv.server_close()
    assert res.outcome == "ok" and res.endpoint == "b" and ("a", "skipped", "api_key_unusable") in _att(res)
    assert w.outcome == "ok" and set(seen) == {"Bearer " + r7.SECRET_TS}


@pytest.mark.parametrize("name", ["TELEGRAM_BOT_TOKEN", "OPENAI_API_KEY", "HERMES_PROVIDER_X", "HERMES_PROVIDER__API_KEY",
                                  "hermes_provider_x_api_key", "HERMES_PROVIDER_X_API_KEY\n"])
def test_only_provider_key_names_may_be_named(name):
    """probe K_any_env_name_is_sent_as_bearer: a bot token (or any other variable) can no longer be named."""
    with pytest.raises(router.ConfigError):
        router.parse_config({**r7.chain_cfg(), "fallbacks": [r7._fb(api_key_env=name)]})


def test_the_example_chain_key_names_are_provider_key_names():
    names = [e["api_key_env"] for e in router.parse_config(r7.chain_cfg())["fallbacks"]]
    assert names == [r7.TI_KEY, r7.TS_KEY]
    assert all(n.startswith("HERMES_PROVIDER_CUSTOM_") and n.endswith("_API_KEY") for n in names)


@pytest.mark.parametrize("lit", ["2002:808:808::1", "2001:0:4136:e378:8000:63bf:3fff:fdd2", "2002:a00:2::1"])
def test_6to4_and_teredo_literals_are_refused_even_when_allow_listed(lit):
    for doc in ({**r7.chain_cfg(), "allowed_hosts": [lit], "fallbacks": [r7._fb(base_url=f"http://[{lit}]:80")]},
                {"base_url": f"http://[{lit}]:80", "model": MODEL, "allowed_hosts": [lit]}):
        with pytest.raises(router.ConfigError):
            router.parse_config(doc)


# ---------- finding 10: small items ----------

def test_a_fallback_does_not_inherit_the_primary_aliases():
    cfg = router.parse_config({**r7.chain_cfg(), "aliases": ["daily/alias"]})
    subs = {label: sub for label, _s, sub in router.chain_configs(cfg)}
    assert subs["primary"]["aliases"] == ["daily/alias"]
    assert subs["lan-gpu"]["aliases"] == [] and subs["vpn-gpu"]["aliases"] == []
    cfg = router.parse_config({**r7.chain_cfg(), "fallbacks": [r7._fb(aliases=["lan-gpu/alias"])]})
    assert router.chain_configs(cfg)[1][2]["aliases"] == ["lan-gpu/alias"]


def test_bench_labels_the_answering_endpoint(env_file):
    """rubyctl bench reports ``router.answered`` (bench.py itself is unchanged by R7)."""
    r, t, c = r7.make({PRIMARY: DOWN, TI: ready(TI_MODEL, decision("silent")), TS: ready(MODEL)}, env_file)
    bench.run([_bench_case()], router=r, runs=1, deadline_s=600)
    assert r.answered == {"lan-gpu": 1}
    clock = FakeClock()
    single = router.Router({"base_url": PRIMARY, "model": MODEL, "max_tokens": 1024},
                           transport=FakeTransport(ready(MODEL, decision("silent")), clock), clock=clock.monotonic,
                           sleep=clock.sleep)
    bench.run([_bench_case()], router=single, runs=1, deadline_s=600)
    assert single.chain == [] and single.answered == {}
    import inspect
    import rubyctl
    assert 'report["model"]["endpoints"] = dict(router.answered)' in inspect.getsource(rubyctl.bench_cmd)


def _bench_case():
    return {"id": "c1", "now": ttj.T0, "records": [], "profile": [], "label": {"decision": "silent"}}

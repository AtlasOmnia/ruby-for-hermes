"""R7: the scheduled jobs' local model fallback chain (router.json ``fallbacks``).

Primary = the :18080 relay to the primary GPU host; then the LAN GPU host (10.20.30.40:8082, 80K context, own key);
then the primary GPU host over a VPN (100.100.10.20:8080, same key as the primary's chat provider). All addresses are
invented examples. Every endpoint here is a fake (scripted
transport or a loopback test server on an ephemeral port); no model endpoint is ever contacted.
"""
from __future__ import annotations

import http.client
import http.server
import json
import socket
import threading
from pathlib import Path

import pytest

from judge_helpers import MODEL, collectors, decision, ready_script
from router_helpers import FakeClock, FakeTransport, completion_doc, models_doc, slots_doc
from ruby import router, store, tick

import test_dream as td
import test_tick_judge as ttj
from conftest import et

PRIMARY = "http://127.0.0.1:18080"
TI = "http://10.20.30.40:8082"
TS = "http://100.100.10.20:8080"
TI_MODEL = "lan-gpu/example-model-80k"
TI_KEY = "HERMES_PROVIDER_CUSTOM_LAN_GPU_API_KEY"
TS_KEY = "HERMES_PROVIDER_CUSTOM_VPN_GPU_API_KEY"
SECRET_TI = "test-not-a-real-key-lan-aaaaaaaaaaaaaaaa"
SECRET_TS = "test-not-a-real-key-vpn-bbbbbbbbbbbbbbbb"
SCHEMA = {"type": "object", "additionalProperties": False, "required": ["ok"], "properties": {"ok": {"type": "boolean"}}}
MSGS = [{"role": "user", "content": "invented"}]
SHIPPED = Path(__file__).resolve().parents[1] / "config" / "router.example.json"


def chain_cfg(**over):
    cfg = {"schema": "ruby-router/v1", "base_url": PRIMARY, "model": MODEL, "max_tokens": 1024,
           "allowed_hosts": ["10.20.30.40", "100.100.10.20"], "poll_interval_s": 30,
           "fallbacks": [
               {"label": "lan-gpu", "base_url": TI, "model": TI_MODEL, "api_key_env": TI_KEY,
                "context_limit_tokens": 81920, "shares_primary_gpu": False},
               {"label": "vpn-gpu", "base_url": TS, "model": MODEL, "api_key_env": TS_KEY,
                "shares_primary_gpu": True}]}
    cfg.update(over)
    return cfg


def ready(model, *completions):
    return {"GET /models": [(200, models_doc([(model, "loaded")]))], "GET /slots": [(200, slots_doc([False]))],
            "POST /v1/chat/completions": [c if isinstance(c, (tuple, BaseException)) else
                                          (200, completion_doc(c, model=model)) for c in completions] or [(200, completion_doc({"ok": True}, model=model))]}


DOWN = {"GET /models": [OSError("connect")], "POST /v1/chat/completions": [ConnectionRefusedError()]}


class ChainTransport:
    """Routes each call to the scripted fake of its base URL; records (base, method, path, headers) — never bodies."""

    def __init__(self, scripts: dict, clock: FakeClock):
        self.fakes = {base: FakeTransport(s, clock) for base, s in scripts.items()}
        self.log: list[tuple[str, str, str, dict | None]] = []

    def __call__(self, method, url, body, connect_timeout, total_timeout, **kw):
        base = next(b for b in self.fakes if url.startswith(b + "/"))
        self.log.append((base, method, url[len(base):].split("?")[0], kw.get("headers")))
        return self.fakes[base](method, url, body, connect_timeout, total_timeout)

    def posts(self, base=None):
        return [x for x in self.log if x[1] == "POST" and (base is None or x[0] == base)]

    def polls(self, base):
        return [x for x in self.log if x[0] == base and x[2] == "/models"]


@pytest.fixture
def env_file(tmp_path):
    p = tmp_path / ".env"
    p.write_text(f"# test profile env\nexport {TI_KEY}={SECRET_TI}\n{TS_KEY}='{SECRET_TS}'\nOTHER=1\n")
    return p


def make(scripts, env, clock=None, gpu_lease=None, health=None, **over):
    clock = clock or FakeClock()
    t = ChainTransport(scripts, clock)
    cfg = {**chain_cfg(**over), router.ENV_FILE_KEY: str(env)}
    r = router.Router(cfg, transport=t, clock=clock.monotonic, sleep=clock.sleep, gpu_lease=gpu_lease,
                      health=health or router.HealthMemory())
    return r, t, clock


# ---------- failover ----------

def test_primary_down_lan_gpu_answers_and_is_recorded(env_file):
    r, t, _ = make({PRIMARY: DOWN, TI: ready(TI_MODEL), TS: ready(MODEL)}, env_file)
    res = r.complete(MSGS, SCHEMA, deadline_s=600)
    assert res.outcome == "ok" and res.data == {"ok": True}
    assert res.endpoint == "lan-gpu" and res.sampler["endpoint"] == "lan-gpu" and res.model == TI_MODEL
    assert [a["endpoint"] for a in res.attempts] == ["primary", "lan-gpu"]
    assert res.attempts[0]["outcome"] == "offline"
    assert len(t.posts(TI)) == 1 and t.posts(PRIMARY) == [] and t.posts(TS) == []
    rec = res.record()
    assert rec["endpoint"] == "lan-gpu" and SECRET_TI not in json.dumps(rec) and "invented" not in json.dumps(rec)


def test_both_local_down_vpn_answers(env_file):
    r, t, _ = make({PRIMARY: DOWN, TI: DOWN, TS: ready(MODEL)}, env_file)
    res = r.complete(MSGS, SCHEMA, deadline_s=600)
    assert res.outcome == "ok" and res.endpoint == "vpn-gpu" and res.sampler["endpoint"] == "vpn-gpu"
    assert [(a["endpoint"], a["outcome"]) for a in res.attempts] == [
        ("primary", "offline"), ("lan-gpu", "offline"), ("vpn-gpu", "ok")]
    assert len(t.posts(TS)) == 1


def test_all_down_is_offline_as_today(env_file):
    r, t, c = make({PRIMARY: DOWN, TI: DOWN, TS: DOWN}, env_file)
    res = r.complete(MSGS, SCHEMA, deadline_s=600, offline_grace_s=90)
    assert res.outcome == "offline" and t.posts() == []
    # non-last entries re-poll for failover_grace_s (10 s); the last keeps the caller's grace (90 s)
    assert sum(c.sleeps) <= 10 + 10 + 90 + 1


def test_primary_up_answers_first_and_nothing_else_is_touched(env_file):
    r, t, _ = make({PRIMARY: ready(MODEL), TI: ready(TI_MODEL), TS: ready(MODEL)}, env_file)
    res = r.complete(MSGS, SCHEMA, deadline_s=600)
    assert res.outcome == "ok" and res.endpoint == "primary" and res.sampler["endpoint"] == "primary"
    assert {x[0] for x in t.log} == {PRIMARY}


def test_5xx_fails_over_but_4xx_invalid_output_and_answered_errors_do_not(env_file):
    r, t, _ = make({PRIMARY: ready(MODEL, (503, {"error": "loading"})), TI: ready(TI_MODEL), TS: ready(MODEL)},
                   env_file)
    res = r.complete(MSGS, SCHEMA, deadline_s=600)
    assert res.outcome == "ok" and res.endpoint == "lan-gpu" and res.attempts[0]["error"] == "http_503"

    for final in [(400, {"error": "bad"}), (404, {"error": "nf"}), (200, completion_doc("not json")),
                  (200, completion_doc({"nope": 1}))]:
        r, t, _ = make({PRIMARY: ready(MODEL, final), TI: ready(TI_MODEL), TS: ready(MODEL)}, env_file)
        res = r.complete(MSGS, SCHEMA, deadline_s=600)
        assert res.outcome in ("http_error", "invalid_output") and res.attempts[-1]["endpoint"] == "primary"
        # r2: ``endpoint`` names an entry only when it answered (a 200 body, even an invalid one)
        assert res.endpoint == ("primary" if res.outcome == "invalid_output" else None)
        assert t.posts(TI) == [] and t.posts(TS) == []

    exc = ConnectionResetError()
    exc.ruby_phase = router.RESPONSE_PHASE      # the server answered; the body read failed
    r, t, _ = make({PRIMARY: ready(MODEL, exc), TI: ready(TI_MODEL), TS: ready(MODEL)}, env_file)
    res = r.complete(MSGS, SCHEMA, deadline_s=600, transport_retries=1)
    assert res.outcome == "offline" and res.endpoint is None and len(t.posts()) == 1
    assert res.attempts == [{"endpoint": "primary", "outcome": "offline", "error": "ConnectionResetError"}]


def test_401_403_fail_over_like_a_refusal_before_processing(env_file):
    for code in (401, 403):
        r, t, _ = make({PRIMARY: DOWN, TI: ready(TI_MODEL, (code, {"error": "auth"})), TS: ready(MODEL)}, env_file)
        res = r.complete(MSGS, SCHEMA, deadline_s=600)
        assert res.outcome == "ok" and res.endpoint == "vpn-gpu"
        assert res.attempts[1] == {"endpoint": "lan-gpu", "outcome": "http_error", "error": f"http_{code}"}


def test_timeout_before_any_response_fails_over(env_file):
    r, t, _ = make({PRIMARY: ready(MODEL, socket.timeout("timed out")), TI: ready(TI_MODEL), TS: ready(MODEL)},
                   env_file)
    res = r.complete(MSGS, SCHEMA, deadline_s=600)
    assert res.outcome == "ok" and res.endpoint == "lan-gpu"
    assert res.attempts[0] == {"endpoint": "primary", "outcome": "timeout", "error": "total_timeout"}


def test_requests_are_never_streamed(env_file):
    r, t, _ = make({PRIMARY: DOWN, TI: ready(TI_MODEL), TS: ready(MODEL)}, env_file)
    r.complete(MSGS, SCHEMA, deadline_s=600)
    body = t.fakes[TI].posts()[0][2]
    assert body["stream"] is False and body["model"] == TI_MODEL


def test_busy_primary_is_waited_on_not_failed_over(env_file):
    busy = {**ready(MODEL), "GET /slots": [(200, slots_doc([True]))]}
    r, t, _ = make({PRIMARY: busy, TI: ready(TI_MODEL), TS: ready(MODEL)}, env_file)
    res = r.complete(MSGS, SCHEMA, deadline_s=120)
    assert res.outcome == "busy_timeout" and res.endpoint is None and t.posts() == []
    assert res.attempts == [{"endpoint": "primary", "outcome": "busy_timeout", "error": "slots_busy"}]


def test_model_missing_fails_over(env_file):
    other = {"GET /models": [(200, models_doc([("coder/other", "loaded")]))]}
    r, t, _ = make({PRIMARY: other, TI: ready(TI_MODEL), TS: ready(MODEL)}, env_file)
    res = r.complete(MSGS, SCHEMA, deadline_s=600)
    assert res.outcome == "ok" and res.endpoint == "lan-gpu" and res.attempts[0]["outcome"] == "model_missing"


def test_no_fallback_once_the_deadline_is_spent(env_file):
    r, t, c = make({PRIMARY: DOWN, TI: ready(TI_MODEL), TS: ready(MODEL)}, env_file)
    res = r.complete(MSGS, SCHEMA, deadline_s=5)
    assert res.outcome == "offline" and t.posts() == []
    assert ("lan-gpu", "skipped", "deadline") in {(a["endpoint"], a["outcome"], a["error"]) for a in res.attempts}


# ---------- context ----------

def test_oversize_prompt_skips_the_80k_entry(env_file):
    big = [{"role": "user", "content": "x" * (3 * 81920)}]        # ~81.9K estimated tokens + max_tokens > 81920
    r, t, _ = make({PRIMARY: DOWN, TI: ready(TI_MODEL), TS: ready(MODEL)}, env_file)
    res = r.complete(big, SCHEMA, deadline_s=600)
    assert res.outcome == "ok" and res.endpoint == "vpn-gpu"
    assert [(x["endpoint"], x["outcome"]) for x in res.attempts] == [          # chain order, skips in place
        ("primary", "offline"), ("lan-gpu", "skipped"), ("vpn-gpu", "ok")]
    assert res.attempts[1]["error"] == "context_limit"
    assert t.log and not [x for x in t.log if x[0] == TI]          # the LAN GPU host was not even polled


def test_estimate_is_conservative_and_tick_and_dream_prompts_fit_the_lan_gpu():
    assert router.estimate_prompt_tokens([{"role": "user", "content": "abc" * 1000}]) == 1000 + 16
    assert router.estimate_prompt_tokens([{"role": "user", "content": "é" * 300}]) == 200 + 16  # bytes, not chars
    # the dream's largest prompt: connect at its token budget (12000 default; input_char_budget reserves max_tokens)
    from ruby import dream
    budget = dream.input_char_budget(12000, 4096)
    connect = [{"role": "system", "content": dream.CONNECT_SYSTEM}, {"role": "user", "content": "x" * budget}]
    assert router.estimate_prompt_tokens(connect) + 4096 < 81920
    # the tick's judge prompt with the live snapshot cap (48000 chars) plus every other section at its cap
    from ruby import prompt
    tick_chars = 48000 + prompt.PROFILE_CHARS + prompt.THREAD_CHARS + 900 + 20000   # +20K system/schema allowance
    assert router.estimate_prompt_tokens([{"role": "user", "content": "x" * tick_chars}]) + 4096 < 81920


# ---------- health memory ----------

def test_down_primary_costs_its_grace_once_per_fire(env_file):
    health = router.HealthMemory()
    r, t, c = make({PRIMARY: DOWN, TI: ready(TI_MODEL), TS: ready(MODEL)}, env_file, health=health)
    assert r.complete(MSGS, SCHEMA, deadline_s=600).endpoint == "lan-gpu"
    polls_after_first = len(t.polls(PRIMARY))
    slept = sum(c.sleeps)
    for _ in range(3):
        res = r.complete(MSGS, SCHEMA, deadline_s=600)
        assert res.endpoint == "lan-gpu" and res.attempts[0] == {"endpoint": "primary", "outcome": "skipped",
                                                                  "error": "recently_unreachable"}
    assert len(t.polls(PRIMARY)) == polls_after_first and sum(c.sleeps) == slept
    # a second Router of the same process (the tick's scan router) shares the memory
    r2, t2, _ = make({PRIMARY: DOWN, TI: ready(TI_MODEL), TS: ready(MODEL)}, env_file, clock=c, health=health)
    assert r2.complete(MSGS, SCHEMA, deadline_s=600).endpoint == "lan-gpu" and t2.polls(PRIMARY) == []
    # after health_memory_s the primary is probed again
    c.t += 301
    r.complete(MSGS, SCHEMA, deadline_s=600)
    assert len(t.polls(PRIMARY)) > polls_after_first


def test_primary_back_is_used_again_after_the_memory_expires(env_file):
    clock = FakeClock()
    r, t, c = make({PRIMARY: {"GET /models": [OSError("connect")] * 12 + [(200, models_doc([(MODEL, "loaded")]))],
                              "GET /slots": [(200, slots_doc([False]))],
                              "POST /v1/chat/completions": [(200, completion_doc({"ok": True}, model=MODEL))]},
                    TI: ready(TI_MODEL), TS: ready(MODEL)}, env_file, clock=clock)
    assert r.complete(MSGS, SCHEMA, deadline_s=600).endpoint == "lan-gpu"
    t.fakes[PRIMARY].script["GET /models"] = [(200, models_doc([(MODEL, "loaded")]))]   # the relay is back
    assert r.complete(MSGS, SCHEMA, deadline_s=600).endpoint == "lan-gpu"                 # still remembered down
    c.t += 301
    assert r.complete(MSGS, SCHEMA, deadline_s=600).endpoint == "primary"


def test_all_remembered_down_skips_fast_as_offline(env_file):
    r, t, c = make({PRIMARY: DOWN, TI: DOWN, TS: DOWN}, env_file)
    assert r.complete(MSGS, SCHEMA, deadline_s=600, offline_grace_s=30).outcome == "offline"
    n, slept = len(t.log), sum(c.sleeps)
    res = r.complete(MSGS, SCHEMA, deadline_s=600, offline_grace_s=30)
    assert res.outcome == "offline" and res.error == "no_usable_endpoint" and len(t.log) == n and sum(c.sleeps) == slept


# ---------- GPU lease per endpoint ----------

def test_gpu_lease_blocks_the_primary_gpu_entries_but_not_the_lan_gpu(env_file):
    # primary relay down, another job holds the primary GPU lease: the LAN GPU host (own GPU) answers; the VPN entry (same GPU) never would
    r, t, _ = make({PRIMARY: DOWN, TI: ready(TI_MODEL), TS: ready(MODEL)}, env_file, gpu_lease=lambda: True)
    res = r.complete(MSGS, SCHEMA, deadline_s=600)
    assert res.outcome == "ok" and res.endpoint == "lan-gpu"
    r, t, _ = make({PRIMARY: DOWN, TI: DOWN, TS: ready(MODEL)}, env_file, gpu_lease=lambda: True)
    res = r.complete(MSGS, SCHEMA, deadline_s=300)
    assert res.outcome == "busy_timeout" and res.endpoint is None and res.wait_reason == "gpu_lease"
    assert res.attempts[-1] == {"endpoint": "vpn-gpu", "outcome": "busy_timeout", "error": "gpu_lease"}
    assert t.posts() == []


def test_gpu_lease_on_a_live_primary_is_waited_on(env_file):
    r, t, _ = make({PRIMARY: ready(MODEL), TI: ready(TI_MODEL), TS: ready(MODEL)}, env_file, gpu_lease=lambda: True)
    res = r.complete(MSGS, SCHEMA, deadline_s=120)
    assert res.outcome == "busy_timeout" and res.endpoint is None and t.posts() == []
    assert [a["endpoint"] for a in res.attempts] == ["primary"]


def test_allow_load_when_idle_is_per_endpoint(env_file):
    idle = {"GET /models": [(200, models_doc([(TI_MODEL, "unloaded")]))], "GET /slots": [(200, slots_doc([False]))],
            "POST /v1/chat/completions": [(200, completion_doc({"ok": True}, model=TI_MODEL))]}
    cfg = chain_cfg()
    cfg["fallbacks"][0]["allow_load_when_idle"] = False
    clock = FakeClock()
    t = ChainTransport({PRIMARY: DOWN, TI: idle, TS: ready(MODEL)}, clock)
    r = router.Router({**cfg, router.ENV_FILE_KEY: str(env_file)}, transport=t, clock=clock.monotonic,
                      sleep=clock.sleep, health=router.HealthMemory())
    res = r.complete(MSGS, SCHEMA, deadline_s=120)
    # r2 (REVIEW finding 4): an idle-not-loadable FALLBACK is waited on for FALLBACK_BUSY_WAIT_S, then the next entry
    assert res.outcome == "ok" and res.endpoint == "vpn-gpu"
    assert res.attempts[1] == {"endpoint": "lan-gpu", "outcome": "busy_timeout", "error": "idle"}
    assert t.posts(TI) == []


# ---------- keys ----------

def test_keys_come_from_the_profile_env_and_go_only_to_their_endpoint(env_file):
    r, t, _ = make({PRIMARY: DOWN, TI: DOWN, TS: ready(MODEL)}, env_file)
    res = r.complete(MSGS, SCHEMA, deadline_s=600)
    assert res.outcome == "ok"
    for base, _m, _p, headers in t.log:
        if base == PRIMARY:
            assert headers is None                                # the primary names no key: pre-R7 call shape
        elif base == TI:
            assert headers == {"Authorization": "Bearer " + SECRET_TI}
        else:
            assert headers == {"Authorization": "Bearer " + SECRET_TS}
    assert SECRET_TI not in repr(r.cfg) and SECRET_TS not in json.dumps(res.record())


def test_missing_key_skips_that_entry_and_never_sends_unauthenticated(tmp_path):
    env = tmp_path / ".env"
    env.write_text(f"{TS_KEY}={SECRET_TS}\n")
    r, t, _ = make({PRIMARY: DOWN, TI: ready(TI_MODEL), TS: ready(MODEL)}, env)
    res = r.complete(MSGS, SCHEMA, deadline_s=600)
    assert res.endpoint == "vpn-gpu" and [x for x in t.log if x[0] == TI] == []
    assert {"endpoint": "lan-gpu", "outcome": "skipped", "error": "api_key_missing"} in res.attempts


def test_load_config_points_keys_at_the_profile_env(tmp_path):
    data = tmp_path / "workspace"
    data.mkdir()
    (data / "router.json").write_text(json.dumps(chain_cfg()))
    cfg = router.load_config(data)
    assert cfg[router.ENV_FILE_KEY] == str(tmp_path / ".env")
    (data / "router.json").write_text(json.dumps({**chain_cfg(), "_env_file": "/tmp/elsewhere"}))
    with pytest.raises(router.ConfigError):
        router.load_config(data)


# ---------- validation ----------

def _fb(**over):
    return {"label": "x", "base_url": TI, "model": TI_MODEL, **over}


@pytest.mark.parametrize("entry", [
    _fb(base_url="https://api.openai.com"), _fb(base_url="http://openrouter.ai"), _fb(base_url="http://8.8.8.8:8080"),
    _fb(base_url="http://gpu-box.local:8082"), _fb(base_url="http://10.20.30.41:8082"),       # not allow-listed
    _fb(base_url="http://100.64.0.9:8080"), _fb(base_url="http://user:pw@10.20.30.40:8082"),
    _fb(base_url="http://10.20.30.40:8082/v1"), _fb(base_url="ftp://10.20.30.40"),
    _fb(label="primary"), _fb(label="Bad Label"), _fb(model=""), _fb(api_key_env="lower-case"),
    _fb(api_key_env="sk-live-0123456789"), _fb(context_limit_tokens=10), _fb(context_limit_tokens=True),
    _fb(shares_primary_gpu="no"), _fb(temperature=0.2), _fb(cloud=True), _fb(total_timeout_s=301),
    _fb(connect_timeout_s=6), {"base_url": TI, "model": TI_MODEL}, "http://10.20.30.40:8082",
])
def test_validator_rejects_bad_fallbacks(entry):
    with pytest.raises(router.ConfigError):
        router.parse_config({**chain_cfg(), "fallbacks": [entry]})


def test_validator_rejects_public_allow_list_and_repeats():
    with pytest.raises(router.ConfigError):     # a public address can never be allow-listed for a fallback
        router.parse_config({**chain_cfg(), "allowed_hosts": ["10.20.30.40", "1.1.1.1"],
                             "fallbacks": [_fb(base_url="http://1.1.1.1:8080")]})
    with pytest.raises(router.ConfigError):
        router.parse_config({**chain_cfg(), "fallbacks": [_fb(), _fb(label="y")]})
    with pytest.raises(router.ConfigError):
        router.parse_config({**chain_cfg(), "fallbacks": [_fb(base_url=PRIMARY, model=MODEL)]})
    with pytest.raises(router.ConfigError):
        router.parse_config({**chain_cfg(), "fallbacks": [_fb(label=f"e{i}", base_url=f"http://127.0.0.1:{9000 + i}")
                                                           for i in range(5)]})
    for bad in ({"fallbacks": {}}, {"failover_grace_s": -1}, {"health_memory_s": 99999}, {"api_key_env": "a b"}):
        with pytest.raises(router.ConfigError):
            router.parse_config({**chain_cfg(), **bad})


def test_parse_is_idempotent_and_router_reparses_a_loaded_config():
    cfg = router.parse_config(chain_cfg())
    assert router.parse_config(cfg) == cfg
    assert [e["label"] for e in cfg["fallbacks"]] == ["lan-gpu", "vpn-gpu"]
    r = router.Router(cfg, transport=FakeTransport({}))
    assert [label for label, _ in r.chain] == ["primary", "lan-gpu", "vpn-gpu"]


def test_shipped_router_example_is_loopback_only_without_keys_or_chain():
    """The public tree ships no deployment router.json; the example is the only router config it carries and it
    stays loopback-only, with no fallback chain, no allow-listed private hosts and no key reference."""
    doc = json.loads(SHIPPED.read_text())
    cfg = router.parse_config(doc)
    assert cfg["base_url"] == PRIMARY and cfg["api_key_env"] is None
    assert cfg["fallbacks"] == [] and doc["allowed_hosts"] == []
    assert "sk-" not in SHIPPED.read_text() and "Bearer" not in SHIPPED.read_text()
    assert not (SHIPPED.parent / "router.r7.json").exists()


def test_without_fallbacks_nothing_changes():
    clock = FakeClock()
    t = FakeTransport(ready(MODEL), clock)     # FakeTransport takes no headers kwarg: the call shape is pre-R7
    r = router.Router({"base_url": PRIMARY, "model": MODEL}, transport=t, clock=clock.monotonic, sleep=clock.sleep)
    res = r.complete(MSGS, SCHEMA, deadline_s=60)
    assert res.outcome == "ok" and res.endpoint is None and res.attempts == [] and "endpoint" not in res.sampler
    assert r.chain == []
    r2 = router.Router({"base_url": PRIMARY, "model": MODEL}, transport=FakeTransport({"GET /models": [OSError()]},
                                                                                     clock),
                       clock=clock.monotonic, sleep=clock.sleep)
    assert r2.wait_ready(30).outcome == "offline"


# ---------- real sockets (loopback test servers only) ----------

class _Srv(http.server.ThreadingHTTPServer):
    daemon_threads = True


def _server(model, seen):
    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, doc):
            raw = json.dumps(doc).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            seen.append(("GET", self.path, self.headers.get("Authorization")))
            if self.path.startswith("/models"):
                self._send(200, {"data": [{"id": model}]})          # single-model llama-server shape
            else:
                self._send(200, [{"id": 0, "is_processing": False}])

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append(("POST", self.path, self.headers.get("Authorization"), body["stream"]))
            self._send(200, completion_doc({"ok": True}, model=model))

    srv = _Srv(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def _closed_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def test_real_sockets_primary_refused_fallback_answers_with_its_key(env_file):
    seen: list = []
    srv = _server(TI_MODEL, seen)
    try:
        cfg = {"schema": "ruby-router/v1", "base_url": f"http://127.0.0.1:{_closed_port()}", "model": MODEL,
               "connect_timeout_s": 1, "total_timeout_s": 10, "failover_grace_s": 0,
               "fallbacks": [{"label": "lan-gpu", "base_url": f"http://127.0.0.1:{srv.server_port}",
                              "model": TI_MODEL, "api_key_env": TI_KEY, "context_limit_tokens": 81920,
                              "shares_primary_gpu": False}],
               router.ENV_FILE_KEY: str(env_file)}
        r = router.Router(cfg, health=router.HealthMemory())
        res = r.complete(MSGS, SCHEMA, deadline_s=5, offline_grace_s=0)
    finally:
        srv.shutdown()
        srv.server_close()
    assert res.outcome == "ok" and res.endpoint == "lan-gpu" and res.model == TI_MODEL
    assert res.attempts[0]["endpoint"] == "primary" and res.attempts[0]["outcome"] == "offline"
    assert ("POST", "/v1/chat/completions", "Bearer " + SECRET_TI, False) in seen
    assert all(s[2] == "Bearer " + SECRET_TI for s in seen)


# ---------- tick rows ----------

def _tick_setup(data_dir, env_dir_parent=True):
    (data_dir / "collectors.json").write_text(json.dumps(ttj.CCFG))
    (data_dir / "router.json").write_text(json.dumps(chain_cfg(model=MODEL)))
    (data_dir / "config.json").write_text(json.dumps({"mode": "shadow", "ramp": "week1"}))
    from ruby import paths
    paths.set_mode(data_dir, "shadow", by="test", now=ttj.T0)


def _tick(data_dir, scripts, env):
    clock = FakeClock()
    t = ChainTransport(scripts, clock)
    r = router.Router({**chain_cfg(), router.ENV_FILE_KEY: str(env)}, transport=t, clock=clock.monotonic,
                      sleep=clock.sleep, health=router.HealthMemory())
    rec = tick.run(now=ttj.T0, collectors=collectors({"todoist": [ttj.TASK]}), judge_router=r, clock=clock.monotonic)
    conn = store.open_store(data_dir)
    try:
        row = dict(conn.execute("SELECT * FROM ticks ORDER BY rowid DESC LIMIT 1").fetchone())
    finally:
        conn.close()
    return rec, row, t


def test_tick_row_records_the_lan_gpu_answer(data_dir, env_file):
    _tick_setup(data_dir)
    scripts = {PRIMARY: DOWN, TI: ready(TI_MODEL, decision("silent")), TS: ready(MODEL)}
    rec, row, t = _tick(data_dir, scripts, env_file)
    assert rec["decision"] == "model_silent"
    assert row["model_artifact"] == TI_MODEL and json.loads(row["sampler"])["endpoint"] == "lan-gpu"
    from ruby import rollup, paths
    conn = store.open_store(data_dir)
    try:
        m = rollup.build(conn, ttj.T0, paths.load_config(data_dir), hold=False)
    finally:
        conn.close()
    assert m["health"]["answered_by"] == {"lan-gpu": 1}


def test_tick_all_down_is_skipped_offline_as_today(data_dir, env_file):
    _tick_setup(data_dir)
    rec, row, t = _tick(data_dir, {PRIMARY: DOWN, TI: DOWN, TS: DOWN}, env_file)
    assert rec["decision"] == "skipped_offline" and row["decision"] == "skipped_offline" and t.posts() == []


# ---------- dream (G1) ----------

def _dream_router(scripts, env):
    clock = FakeClock()
    t = ChainTransport(scripts, clock)
    r = router.Router({**chain_cfg(), router.ENV_FILE_KEY: str(env)}, transport=t, clock=clock.monotonic,
                      sleep=clock.sleep, health=router.HealthMemory())
    return r, t, clock


def _dream_fire(data_dir, hh, mm, bundle):
    r, t, clock = bundle
    day = 23 if hh >= 12 else 24
    return td.run(data_dir, now=et(2026, 11, day, hh, mm), router=r, clock=clock.monotonic, sleep=clock.sleep)


def test_dream_fire_answered_by_the_lan_gpu_counts_as_done(data_dir, env_file):
    conn = td.conn_(data_dir)
    f, c, _, _ = td._connect_fixture(conn)
    doc = td.connect_doc(td.proposal("Wednesday evening is free: a jazz outing for the book club would fit.",
                                     [f"F{f}", f"C{c}", "V1"]))
    learn_ok = {"patterns": []}
    bundle = _dream_router({PRIMARY: DOWN, TI: ready(TI_MODEL, doc, learn_ok), TS: ready(MODEL)}, env_file)
    out = _dream_fire(data_dir, 23, 30, bundle)
    st = td.stage_rows(conn)
    assert out["outcome"] == "done", out
    counts = json.loads(st["connect"]["counts"])
    assert st["connect"]["status"] == "done" and counts["endpoint"] == "lan-gpu" and counts["model"] == TI_MODEL
    assert not bundle[1].posts(PRIMARY)


def test_dream_g1_retry_succeeds_when_any_chain_entry_answers(data_dir, env_file):
    conn = td.conn_(data_dir)
    f, c, _, _ = td._connect_fixture(conn)
    down = _dream_router({PRIMARY: DOWN, TI: DOWN, TS: DOWN}, env_file)
    out = _dream_fire(data_dir, 23, 30, down)
    assert out["outcome"] == "waiting" and "connect=offline" in out["reason"]
    doc = td.connect_doc(td.proposal("Wednesday evening is free: a jazz outing for the book club would fit.",
                                     [f"F{f}", f"C{c}", "V1"]))
    # an hour later the relay / primary GPU host are still down but the primary GPU host answers over the VPN
    back = _dream_router({PRIMARY: DOWN, TI: DOWN, TS: ready(MODEL, doc, {"patterns": []})}, env_file)
    out = _dream_fire(data_dir, 0, 30, back)
    st = td.stage_rows(conn)
    assert out["outcome"] == "done", out
    counts = json.loads(st["connect"]["counts"])
    assert st["connect"]["status"] == "done" and counts["endpoint"] == "vpn-gpu"
    assert counts["retry"]["attempts"] == 2

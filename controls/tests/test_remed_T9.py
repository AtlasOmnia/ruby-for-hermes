"""T9 remediation (issue #2, Controls backend) through the real host route, auth guard and plugin mount, with the
candidate Ruby's real entry scripts in a synthetic profile. Invented data only.

* Contract drift: state, preview and commit (settings, control, goals, steering, Ideas) refuse a Ruby whose
  ``describe`` names an unpinned contract, before Ruby's own write command ever runs; a pinned contract that changed
  between preview and commit is not committed either.
* Bodies: a streamed body is bounded while it arrives (never buffered past ``MAX_BODY``); a declared oversized
  ``Content-Length`` is refused before any byte is read.
* JSON: ``NaN`` / ``Infinity`` / ``-Infinity`` and overflowing floats are ``bad_json`` before any nonce or Ruby call.
* Intents: replay, expiry and worker changes (another process, a forked copy) fail closed; an intent minted by a
  different dashboard process is refused explicitly as ``unsupported_topology``.
"""
from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import shutil
from pathlib import Path

import pytest

from conftest import RUBY_HOME

BASE = "/api/plugins/ruby-controls"
SCRIPTS = RUBY_HOME / "scripts"
WS = RUBY_HOME / "workspace"
ENGINE = SCRIPTS / "ruby" / "ideas.py"
BRIDGE = SCRIPTS / "ruby_controls_goals.py"
DOUBLE = Path(__file__).with_name("ideas_double.py")
PLUGIN_FILE = RUBY_HOME / "plugins" / "ruby-controls" / "dashboard" / "plugin_api.py"
CREATE = {"action": "create", "recipe": "morning-plan", "title": "Morning plan", "description": "",
          "time": "07:30", "days": "weekdays"}

# A drop-in for one Ruby entry: logs each command, runs the real entry (a copy beside it, so its own imports still
# resolve) and, in a drift mode, alters only the ``describe`` answer.
WRAPPER = r'''import json, os, subprocess, sys
REAL, LOG, MODE = {real!r}, {log!r}, {mode!r}
cmd = sys.argv[1] if len(sys.argv) > 1 else ""
raw = sys.stdin.read()
with open(LOG, "a", encoding="utf-8") as fh:
    fh.write(cmd + "\n")
p = subprocess.run([sys.executable, "-I", "-B", REAL] + sys.argv[1:], input=raw, capture_output=True, text=True,
                   env=dict(os.environ))
out = p.stdout
mode = open(MODE, encoding="utf-8").read().strip() if os.path.exists(MODE) else ""
if cmd == "describe" and mode:
    d = json.loads(out)
    asked = (json.loads(raw) if raw.strip() else {{}}).get("contract")
    if mode == "sha":
        d["contract_sha256"] = "0" * 64
    elif mode == "schema":
        d["schema"] = "ruby-controls/v9"
    elif mode == "no_v4" and asked == "ruby-controls/v4":
        d = {{"ok": False, "code": "unknown_contract"}}
    elif mode == "ideas_sha" and isinstance(d.get("ideas_contract"), dict):
        d["ideas_contract"]["sha256"] = "f" * 64
    out = json.dumps(d)
sys.stdout.write(out)
'''


def _plugin():
    import sys
    for m in list(sys.modules.values()):
        if getattr(m, "PLUGIN", None) == "ruby-controls" and hasattr(m, "_intents"):
            return m
    raise AssertionError("plugin module not loaded by the host")


def _clean_ideas():
    for name in ("ideas_double.json", "ideas_double_calls.log", "ideas_double_mode"):
        (WS / name).unlink(missing_ok=True)


def _double_calls():
    p = WS / "ideas_double_calls.log"
    return p.read_text().split("\n")[:-1] if p.exists() else []


class Shim:
    def __init__(self, tmp_path: Path):
        self.tmp, self.saved = tmp_path, []

    def install(self, name: str) -> "Shim":
        entry = SCRIPTS / name
        keep = self.tmp / f"keep-{name}"
        shutil.copy2(entry, keep)
        real = SCRIPTS / f"_t9_real_{name}"
        shutil.copy2(entry, real)
        self.saved.append((entry, keep, real))
        self.log, self.mode = self.tmp / f"{name}.log", self.tmp / f"{name}.mode"
        entry.unlink()
        entry.write_text(WRAPPER.format(real=str(real), log=str(self.log), mode=str(self.mode)))
        return self

    def drift(self, mode: str) -> None:
        self.mode.write_text(mode)

    def calls(self) -> list[str]:
        return self.log.read_text().split("\n")[:-1] if self.log.exists() else []

    def restore(self) -> None:
        for entry, keep, real in reversed(self.saved):
            entry.unlink(missing_ok=True)
            shutil.copy2(keep, entry)
            real.unlink(missing_ok=True)


@pytest.fixture
def shim(tmp_path):
    s = Shim(tmp_path)
    yield s
    s.restore()


@pytest.fixture
def engine(tmp_path):
    _clean_ideas()
    keep, had = tmp_path / "keep-engine", ENGINE.exists()
    if had:
        shutil.copy2(ENGINE, keep)
    ENGINE.write_text(DOUBLE.read_text())
    yield
    if had:
        shutil.copy2(keep, ENGINE)
    else:
        ENGINE.unlink(missing_ok=True)
    _clean_ideas()


def _s(level="quiet"):
    return {"schema": "ruby-controls/v1", "profile": "ruby",
            "support": {"preset": level, "checks": level, "nudges": level}}


def _preview(client, auth, settings, base=0):
    return client.post(f"{BASE}/preview", headers=auth,
                       json={"target_profile": "ruby", "base_revision": base, "settings": settings})


def _commit(client, auth, pv, settings):
    return client.post(f"{BASE}/commit", headers=auth, json={
        "target_profile": "ruby", "intent": pv["intent"], "base_revision": pv["base_revision"],
        "digest": pv["digest"], "settings": settings})


def _intent(client, auth, action="pause_1h"):
    return client.post(f"{BASE}/control/intent", headers=auth, json={"target_profile": "ruby", "action": action})


def _control(client, auth, it, action="pause_1h"):
    return client.post(f"{BASE}/control", headers=auth,
                       json={"target_profile": "ruby", "action": action, "intent": it["intent"]})


def _settings_file():
    return WS / "controls" / "settings.json"


# ---------- contract drift: state, preview, commit ----------

@pytest.mark.parametrize("mode", ["sha", "schema"])
def test_state_reports_settings_contract_drift(host, ruby_ws, shim, mode):
    client, auth = host
    shim.install("ruby_controls.py").drift(mode)
    st = client.get(f"{BASE}/state", headers=auth).json()
    assert st["ruby"] == {"ok": False, "code": "contract_mismatch"} and "status" not in st


@pytest.mark.parametrize("mode", ["sha", "schema"])
def test_settings_preview_with_drift_refused_before_ruby_preview(host, ruby_ws, shim, mode):
    client, auth = host
    shim.install("ruby_controls.py").drift(mode)
    before = dict(_plugin()._intents)
    r = _preview(client, auth, _s())
    assert r.status_code == 409 and r.json() == {"ok": False, "code": "contract_mismatch"}
    assert _plugin()._intents == before                       # no intent minted
    assert set(shim.calls()) <= {"describe"}                  # Ruby's preview never ran
    assert not _settings_file().exists()


@pytest.mark.parametrize("mode", ["sha", "schema"])
def test_settings_commit_after_drift_refused_before_save(host, ruby_ws, shim, mode):
    client, auth = host
    shim.install("ruby_controls.py")
    s = _s()
    pv = _preview(client, auth, s).json()
    assert pv["ok"], pv
    shim.drift(mode)
    r = _commit(client, auth, pv, s)
    assert r.status_code == 409 and r.json() == {"ok": False, "code": "contract_mismatch"}
    assert "save" not in shim.calls() and not _settings_file().exists()
    shim.drift("")                                            # drift gone: the refused intent stays consumed
    r = _commit(client, auth, pv, s)
    assert r.status_code == 409 and r.json()["code"] == "intent_invalid"
    assert "save" not in shim.calls() and not _settings_file().exists()


def test_settings_commit_under_a_different_pinned_contract_than_previewed(host, ruby_ws, shim):
    client, auth = host
    shim.install("ruby_controls.py")
    if client.get(f"{BASE}/state", headers=auth).json().get("contract") != "ruby-controls/v4":
        pytest.skip("needs a v4 candidate Ruby")
    s = _s()
    pv = _preview(client, auth, s).json()
    shim.drift("no_v4")                                       # the Ruby now answers only v3 (still a pinned hash)
    assert client.get(f"{BASE}/state", headers=auth).json()["contract"] == "ruby-controls/v3"
    r = _commit(client, auth, pv, s)
    assert r.status_code == 409 and r.json()["code"] == "intent_invalid"
    assert "save" not in shim.calls() and not _settings_file().exists()


@pytest.mark.parametrize("mode", ["sha", "schema"])
def test_control_with_drift_refused_before_ruby_control(host, ruby_ws, shim, mode):
    client, auth = host
    shim.install("ruby_controls.py")
    it = _intent(client, auth).json()
    assert it["ok"], it
    shim.drift(mode)
    before = dict(_plugin()._intents)
    r = _intent(client, auth)
    assert r.status_code == 409 and r.json() == {"ok": False, "code": "contract_mismatch"}
    assert _plugin()._intents == before
    r = _control(client, auth, it)
    assert r.status_code == 409 and r.json() == {"ok": False, "code": "contract_mismatch"}
    assert "control" not in shim.calls()
    assert not (ruby_ws / "HOLD").exists() and not (ruby_ws / "STOP").exists()


@pytest.mark.parametrize("mode", ["sha", "schema"])
def test_v5_state_goals_and_steering_with_drift_refused_before_ruby(host, ruby_ws, shim, mode):
    client, auth = host
    if not BRIDGE.exists():
        pytest.skip("the candidate Ruby has no v5 entry")
    shim.install(BRIDGE.name)
    pref = WS / "PROACTIVE_PREFERENCES.md"
    keep = pref.read_bytes() if pref.exists() else None
    pv = client.post(f"{BASE}/steering/preview", headers=auth,
                     json={"target_profile": "ruby", "text": "Keep check-ins short."}).json()
    assert pv["ok"], pv
    n = len(shim.calls())
    shim.drift(mode)
    v5 = client.get(f"{BASE}/v5/state", headers=auth).json()["v5"]
    assert v5 == {"ok": False, "code": "contract_mismatch"}
    before = dict(_plugin()._intents)
    for path, body in (("/goals/preview", {"target_profile": "ruby", "op": {"action": "create", "title": "Run"}}),
                       ("/steering/preview", {"target_profile": "ruby", "text": "Keep check-ins short."})):
        r = client.post(BASE + path, headers=auth, json=body)
        assert r.status_code == 409 and r.json() == {"ok": False, "code": "contract_mismatch"}, path
    assert _plugin()._intents == before
    r = client.post(f"{BASE}/steering/commit", headers=auth, json={
        "target_profile": "ruby", "text": "Keep check-ins short.", "intent": pv["intent"], "digest": pv["digest"],
        "base_sha": pv["base_sha"]})
    assert r.status_code == 409 and r.json() == {"ok": False, "code": "contract_mismatch"}
    assert not {"goals_preview", "steering_preview", "steering_save"} & set(shim.calls()[n:])
    assert (pref.read_bytes() if pref.exists() else None) == keep


@pytest.mark.parametrize("mode", ["sha", "schema", "ideas_sha"])
def test_ideas_preview_and_commit_with_drift_refused_before_engine(host, engine, shim, mode):
    client, auth = host
    if not BRIDGE.exists():
        pytest.skip("the candidate Ruby has no v5 entry")
    shim.install(BRIDGE.name)
    body = {"target_profile": "ruby", "base_revision": "r0", "op": CREATE}
    pv = client.post(f"{BASE}/ideas/preview", headers=auth, json=body).json()
    assert pv["ok"], pv
    shim.drift(mode)
    before = dict(_plugin()._intents)
    r = client.post(f"{BASE}/ideas/preview", headers=auth, json=body)
    assert r.status_code == 409 and r.json() == {"ok": False, "code": "contract_mismatch"}
    assert _plugin()._intents == before
    r = client.post(f"{BASE}/ideas/commit", headers=auth, json={**body, "intent": pv["intent"], "digest": pv["digest"]})
    assert r.status_code == 409 and r.json() == {"ok": False, "code": "contract_mismatch"}
    assert _double_calls() == ["preview create"]              # the engine never committed (or previewed again)
    assert "ideas_save" not in shim.calls() and not (WS / "ideas_double.json").exists()


# ---------- bodies: bounded while streamed ----------

def _asgi_post(path: str, chunks: list[bytes], length: int | None = None):
    """POST through the real host ASGI app with a body that arrives in chunks; returns (status, json, bytes pulled)."""
    import hermes_cli.web_server as ws
    headers = [(b"host", b"testserver"), (b"content-type", b"application/json"),
               (ws._SESSION_HEADER_NAME.lower().encode(), ws._SESSION_TOKEN.encode())]
    if length is not None:
        headers.append((b"content-length", str(length).encode()))
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST", "scheme": "http",
             "path": BASE + path, "raw_path": (BASE + path).encode(), "root_path": "", "query_string": b"",
             "headers": headers, "client": ("testclient", 50000), "server": ("testserver", 80),
             "extensions": {}, "state": {}}
    pulled, sent = [0], {"status": None, "body": b""}

    async def run():
        done = asyncio.Event()
        queue = list(chunks)

        async def receive():
            if not queue:
                await done.wait()
                return {"type": "http.disconnect"}
            c = queue.pop(0)
            pulled[0] += len(c)
            return {"type": "http.request", "body": c, "more_body": bool(queue)}

        async def send(msg):
            if msg["type"] == "http.response.start":
                sent["status"] = msg["status"]
            elif msg["type"] == "http.response.body":
                sent["body"] += msg.get("body", b"")
                if not msg.get("more_body"):
                    done.set()
        await asyncio.wait_for(ws.app(scope, receive, send), 30)
    asyncio.run(run())
    return sent["status"], json.loads(sent["body"] or b"null"), pulled[0]


def test_streamed_body_bounded_before_buffering(host):
    max_body = _plugin().MAX_BODY
    chunks = [b"{"] + [b" " * 1024] * 1024 + [b"}"]          # ~1 MiB of valid JSON, no Content-Length
    status, doc, pulled = _asgi_post("/preview", chunks)
    assert status == 413 and doc == {"ok": False, "code": "too_large"}
    assert pulled <= max_body + 1024 + 1, pulled              # stopped at the first chunk past the limit


@pytest.mark.parametrize("path", ["/preview", "/commit", "/control", "/ideas/commit", "/steering/commit"])
def test_declared_oversized_length_refused_before_reading(host, path):
    status, doc, pulled = _asgi_post(path, [b"{}"], length=_plugin().MAX_BODY + 1)
    assert status == 413 and doc == {"ok": False, "code": "too_large"} and pulled == 0


def test_streamed_body_limit_is_exact(host):
    max_body = _plugin().MAX_BODY
    head = b'{"target_profile": "assistant"'
    exact = head + b" " * (max_body - len(head) - 1) + b"}"
    assert len(exact) == max_body
    status, doc, _ = _asgi_post("/preview", [exact[i:i + 1000] for i in range(0, len(exact), 1000)])
    assert status == 403 and doc["code"] == "wrong_profile"   # parsed: the limit itself is allowed
    over = exact[:-1] + b" }"
    status, doc, _ = _asgi_post("/preview", [over[i:i + 1000] for i in range(0, len(over), 1000)])
    assert status == 413 and doc == {"ok": False, "code": "too_large"}


# ---------- JSON: non-finite numbers refused ----------

ROUTES = ["/preview", "/commit", "/control/intent", "/control", "/goals/show", "/goals/preview", "/goals/commit",
          "/steering/preview", "/steering/commit", "/ideas/preview", "/ideas/commit"]


@pytest.mark.parametrize("const", ["NaN", "Infinity", "-Infinity", "1e999", "-1e400",
                                   pytest.param("[" * 1500 + "]" * 1500, id="depth1500"),
                                   pytest.param("9" * 5000, id="int5000digits")])
@pytest.mark.parametrize("path", ROUTES)
def test_nonfinite_json_is_bad_json_before_nonce_or_ruby(host, monkeypatch, path, const):
    client, auth = host
    mod = _plugin()
    monkeypatch.setattr(mod, "_ruby", lambda *a, **k: pytest.fail("Ruby launched for a non-finite body"))
    before = dict(mod._intents)
    raw = ('{"target_profile": "ruby", "base_revision": 0, "action": "pause", "hours": %s, "settings": {"v": %s},'
           ' "op": {"action": "pause", "id": "rt1", "v": %s}, "text": "x", "intent": "%s", "digest": "%s"}'
           % (const, const, const, "a" * 40, "d" * 64)).encode()
    r = client.post(BASE + path, headers={**auth, "content-type": "application/json"}, content=raw)
    assert r.status_code == 400 and r.json() == {"ok": False, "code": "bad_json"}
    assert mod._intents == before


# ---------- intents: replay, expiry, worker changes ----------

def test_depth_bound_counts_containers_not_punctuation(host):
    check = _plugin()._bounded_json_depth
    doc = {"value": "[" * 1000 + "}" * 1000}
    for _ in range(63):
        doc = [doc]
    assert check(doc) and not check({"extra": doc})


def test_intent_shape_unchanged(host, ruby_ws):
    client, auth = host
    pv = _preview(client, auth, _s()).json()
    it = _intent(client, auth).json()
    for nonce in (pv["intent"], it["intent"]):
        assert isinstance(nonce, str) and 16 <= len(nonce) <= 64
        assert all(c.isalnum() or c in "-_" for c in nonce)
    assert pv["expires_in_s"] == it["expires_in_s"] == 120


def test_settings_and_control_replay_refused(host, ruby_ws):
    client, auth = host
    s = _s()
    pv = _preview(client, auth, s).json()
    assert _commit(client, auth, pv, s).status_code == 200
    r = _commit(client, auth, pv, s)
    assert r.status_code == 409 and r.json()["code"] == "intent_invalid"
    assert json.loads(_settings_file().read_text())["revision"] == 1
    it = _intent(client, auth).json()
    assert _control(client, auth, it).json()["outcome"] == "hold_set"
    (ruby_ws / "HOLD").unlink()
    r = _control(client, auth, it)
    assert r.status_code == 409 and r.json()["code"] == "intent_invalid"
    assert not (ruby_ws / "HOLD").exists()


def test_settings_and_control_expiry_refused_and_consumed(host, ruby_ws):
    client, auth = host
    mod = _plugin()
    s = _s()
    pv = _preview(client, auth, s).json()
    it = _intent(client, auth).json()
    mod._intents[pv["intent"]]["expires"] = 0.0
    mod._intents[it["intent"]]["expires"] = 0.0
    for r in (_commit(client, auth, pv, s), _control(client, auth, it)):
        assert r.status_code == 409 and r.json()["code"] == "intent_expired"
    for r in (_commit(client, auth, pv, s), _control(client, auth, it)):
        assert r.status_code == 409 and r.json()["code"] == "intent_invalid"
    assert not _settings_file().exists() and not (ruby_ws / "HOLD").exists()


def _second_worker():
    """A second dashboard worker: the same installed plugin file, loaded into its own module (its own memory)."""
    spec = importlib.util.spec_from_file_location("rc_t9_second_worker", PLUGIN_FILE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_commit_landing_on_another_worker_is_unsupported_topology(host, ruby_ws, shim, monkeypatch):
    client, auth = host
    shim.install("ruby_controls.py")
    s = _s()
    pv = _preview(client, auth, s).json()
    it = _intent(client, auth).json()
    other = _second_worker()
    monkeypatch.setattr(_plugin(), "_take", other._take)    # both control and settings reach the other worker's intent store
    r = _commit(client, auth, pv, s)
    assert r.status_code == 409 and r.json()["code"] == "unsupported_topology"
    r = _control(client, auth, it)
    assert r.status_code == 409 and r.json()["code"] == "unsupported_topology"
    assert not {"save", "control"} & set(shim.calls())
    assert not _settings_file().exists() and not (ruby_ws / "HOLD").exists()
    # forged or unknown intents stay plain intent_invalid on either worker
    assert other._redeem("x" * 32, {}) == "intent_invalid" and other._redeem(None, {}) == "intent_invalid"


def test_restarted_worker_refuses_intents_of_its_previous_life(host, ruby_ws):
    client, auth = host
    pv = _preview(client, auth, _s()).json()
    fresh = _second_worker()                                    # what a restarted dashboard process loads
    assert fresh._redeem(pv["intent"], {}) == "unsupported_topology"
    assert fresh._intents == {}


@pytest.mark.skipif(not hasattr(os, "fork"), reason="POSIX fork only")
def test_forked_worker_cannot_redeem_inherited_intents(host, ruby_ws):
    client, auth = host
    mod = _plugin()
    s = _s()
    pv = _preview(client, auth, s).json()
    rfd, wfd = os.pipe()
    pid = os.fork()
    if pid == 0:   # the forked worker
        try:
            got = {"held": pv["intent"] in mod._intents, "redeem": mod._redeem(pv["intent"], {})}
            os.write(wfd, json.dumps(got).encode())
        finally:
            os._exit(0)
    os.close(wfd)
    with os.fdopen(rfd, "rb") as fh:
        got = json.loads(fh.read() or b"{}")
    os.waitpid(pid, 0)
    assert got == {"held": False, "redeem": "unsupported_topology"}
    c = _commit(client, auth, pv, s)                           # the minting worker still honours it, once
    assert c.status_code == 200 and c.json()["revision"] == 1
    assert _commit(client, auth, pv, s).json()["code"] == "intent_invalid"

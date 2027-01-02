"""model8: the scheduled ``[ruby] Tick`` reaches a real, host-issued Hermes ``PluginLlm`` for the bound profile.

Everything Hermes-side is the installed public Hermes (``HERMES_AGENT_DIR``) running in fresh processes against a
synthetic Hermes root under the test's temp dir: its profile checks, config readers, plugin loader and CLI
(``hermes_cli.main.main``), ``PluginContext.llm``, ``agent.auxiliary_client.call_llm`` with its OpenAI-compatible
transport, and the cron runner (``cron.scheduler.run_job``). Ruby is installed with ``rubyctl install`` and the
``ruby_model`` plugin is copied into the profile's ``plugins/`` (the parent's install wiring); the choice is saved and
the permission granted through ``provider_setup`` from ``hermes_host.setup_inventory``. The only substitute is the
network edge: the profile's ``custom`` endpoint is a loopback HTTP server inside this test, and every Hermes process
runs under ``sandbox-exec`` with remote network denied (loopback only). No test code builds a host, a ``PluginLlm``
or a ``PluginContext`` for the scheduled path.
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import textwrap
import threading
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from conftest import ET, REPO

AGENT = Path(os.environ.get("HERMES_AGENT_DIR", Path.home() / ".hermes" / "hermes-agent"))
SANDBOX = Path("/usr/bin/sandbox-exec")
LOOPBACK_ONLY = '(version 1)(allow default)(deny network-outbound (remote ip))(allow network-outbound (remote ip "localhost:*"))'
MODEL = "synthetic-model-1"
ACCOUNT = "synthetic-acct"
PLUGIN_SRC = REPO / "plugins" / "ruby_model"

pytestmark = pytest.mark.skipif(not (AGENT / "agent" / "plugin_llm.py").exists()
                                or not (AGENT / "cron" / "scheduler.py").exists() or not SANDBOX.exists(),
                                reason="installed Hermes (HERMES_AGENT_DIR) or sandbox-exec not present")


# ---------------------------------------------------------------- the synthetic network edge

class Endpoint:
    """A loopback OpenAI-compatible endpoint: records request metadata only, answers one silent judgment."""

    def __init__(self):
        self.requests: list = []
        outer = self

        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get("content-length") or 0)) or b"{}"
                body = json.loads(raw)
                outer.requests.append({"path": self.path, "model": body.get("model"),
                                       "metadata": body.get("metadata"), "n_messages": len(body.get("messages") or []),
                                       # privacy10: what actually reached the endpoint (booleans only, no content)
                                       "bill": b"Synthetic bill" in raw, "card": b"Synthetic card" in raw,
                                       "label": ACCOUNT.encode() in raw})
                reply = {"decision": "silent", "item_ref": None, "trigger": None, "lane": None,
                         "time_critical": False, "text": None}
                out = json.dumps({"id": "c1", "object": "chat.completion", "created": 0, "model": body.get("model"),
                                  "choices": [{"index": 0, "finish_reason": "stop",
                                               "message": {"role": "assistant", "content": json.dumps(reply)}}],
                                  "usage": {"prompt_tokens": 40, "completion_tokens": 8, "total_tokens": 48}}).encode()
                self.send_response(200)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)

            def log_message(self, *a):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def endpoint():
    e = Endpoint()
    yield e
    e.close()


# ---------------------------------------------------------------- the synthetic Hermes profile

def _config(port: int, *, enabled=True, trust=True, provider="custom", isolation=None, model=MODEL) -> str:
    lines = ["toolsets:", "  - kanban", "model:", f"  provider: {provider}", f"  base_url: http://127.0.0.1:{port}/v1",
             f"  default: {model}", "  api_key: synthetic-not-a-secret", "plugins:"]
    if isolation:
        lines.append(f"  isolation: {isolation}")
    lines.append("  enabled: [ruby_model]" if enabled else "  enabled: []")
    if trust:
        lines += ["  entries:", "    ruby_model:", "      llm:", "        allow_provider_override: true",
                  "        allowed_providers: [custom]", "        allow_model_override: true",
                  f"        allowed_models: [{MODEL}]"]   # privacy10: no allow_profile_override needed
    return "\n".join(lines) + "\n"


def _env(tmp_path: Path, profile: Path, **extra) -> dict:
    # privacy10 (review9 F5): no HERMES_DISABLE_LAZY_INSTALLS here; hermes_host.main() must pin it itself.
    env = {"PATH": "/opt/homebrew/bin:/usr/bin:/bin", "HOME": str(tmp_path / "h"), "TMPDIR": str(tmp_path),
           "HERMES_HOME": str(profile), "PYTHONDONTWRITEBYTECODE": "1",
           "RUBY_NO_NETWORK": "0"}   # Ruby's own route calls the endpoint this test opened
    env.update(extra)
    return {k: v for k, v in env.items() if v is not None}


def _py(tmp_path: Path, profile: Path, code: str, *, path: list, **extra) -> subprocess.CompletedProcess:
    """A fresh, loopback-only interpreter; ``path`` is prepended to sys.path inside the child (never PYTHONPATH)."""
    src = "import sys\nsys.path[0:0] = " + repr([str(p) for p in path]) + "\n" + textwrap.dedent(code)
    return subprocess.run([str(SANDBOX), "-p", LOOPBACK_ONLY, sys.executable, "-c", src], capture_output=True,
                          text=True, timeout=300, cwd=str(tmp_path), env=_env(tmp_path, profile, **extra))


def _json(r: subprocess.CompletedProcess):
    assert r.returncode == 0, r.stdout + r.stderr
    return json.loads(r.stdout.strip().splitlines()[-1])


FAKE_HERMES = "#!/bin/sh\nexit 0\n"   # rubyctl's own plugin enable/disable step only; never the real CLI


def _install(tmp_path: Path, root: Path) -> str:
    exe = tmp_path / "fake-hermes"
    exe.write_text(FAKE_HERMES)
    exe.chmod(0o755)
    env = _env(tmp_path, root / "profiles" / "ruby", RUBY_HERMES_BIN=str(exe), HERMES_AGENT_DIR=str(AGENT),
               RUBY_NO_NETWORK="1", HERMES_HOME=None)
    r = subprocess.run([sys.executable, str(REPO / "rubyctl.py"), "install", "--hermes-home", str(root)],
                       capture_output=True, text=True, timeout=240, cwd=str(tmp_path), env=env)
    assert "installed:" in r.stdout, r.stdout + r.stderr
    jobs = json.loads((root / "profiles" / "ruby" / "cron" / "jobs.json").read_text())["jobs"]
    (tick,) = [j for j in jobs if j["name"] == "[ruby] Tick"]
    assert tick["script"] == "ruby_tick.py" and tick["no_agent"] is True
    return tick["id"]


SEED = """
import sys
from hermes_cli import kanban_db as kb
from hermes_cli.kanban_db_connect import connect
kb.create_task(connect(), title="Synthetic card " + sys.argv[-1], priority=2)
print('{"seeded": 1}')
"""

SETUP = """
import json, os
from datetime import datetime, timezone
from pathlib import Path
from ruby import hermes_host, hermes_model as hm, provider_choices, provider_setup as ps
home = Path(os.environ["HERMES_HOME"]); ws = home / "workspace"; now = datetime.now(timezone.utc)
doc = hermes_host.setup_inventory(home)
inv = provider_choices.discover(registry=doc["registry"], gateway=doc["gateway"], model_routes=doc["model_routes"],
                                adapters=doc["adapters"])
out = {"offered": {r: sorted(v) for r, v in inv.items()},
       "endpoint": {k: a.endpoint for k, a in inv["model"].items()}}
opt = {o["key"]: o for o in ps.inspect(ws, inv)["model"]["options"]}
out["select_disclosure"] = opt["hermes-cloud"]["disclosure"]
if ps.load(ws).get("tasks") is None:
    out["tasks"] = ps.select(ws, inv, "tasks", "hermes_kanban", now=now)["result"]
if ps.read_selection(ws, inv).get("model") is None:   # the user's explicit choice, with the code shown beside it
    out["model"] = ps.select(ws, inv, "model", "hermes-cloud", now=now,
                             confirm_cloud=opt["hermes-cloud"]["confirm_code"])["result"]
kw = dict(account=%(account)r, model=%(model)r, scopes=("judge",), limits=hm.Limits(20, 100_000, 1.0, 0.01))
pre = ps.permit_preview(ws, inv, doc["profile"], "hermes-cloud", **kw)
out["disclosure"] = pre["disclosure"]
out["permit"] = ps.permit(ws, inv, doc["profile"], "hermes-cloud", confirm=pre["confirm_permission"],
                          switch_router=pre["router"]["action"] == "switch", now=now, **kw)["result"]
print(json.dumps(out))
""" % {"account": ACCOUNT, "model": MODEL}

RESELECT = """
import json, os
from datetime import datetime, timezone
from pathlib import Path
from ruby import hermes_host, provider_choices, provider_setup as ps
home = Path(os.environ["HERMES_HOME"]); ws = home / "workspace"
doc = hermes_host.setup_inventory(home)
inv = provider_choices.discover(registry=doc["registry"], gateway=doc["gateway"], model_routes=doc["model_routes"],
                                adapters=doc["adapters"])
code = {o["key"]: o for o in ps.inspect(ws, inv)["model"]["options"]}["hermes-cloud"]["confirm_code"]
res = ps.select(ws, inv, "model", "hermes-cloud", now=datetime.now(timezone.utc), confirm_cloud=code)["result"]
print(json.dumps({"select": res, "permission": ps.permission_state(ws, inv, doc["profile"])}))
"""

RUN_JOB = """
import json
from cron.jobs import get_job
from cron.scheduler import run_job
ok, doc, final, err = run_job(get_job(JOB))
print(json.dumps({"ok": ok, "final": final, "err": err}))
"""


def personal_snapshot(ws: Path) -> None:
    """privacy10: the route is potentially remote, so the cloud rule keeps Hermes Kanban (a WORK-lane source) from
    ever being sent. Fires judge personal-lane bills instead (a local file read by the bills collector)."""
    (ws / "collectors.json").write_text(json.dumps({"schema": "ruby-collectors/v1", "timeouts_s": {"default": 2},
                                                    "bills": {"path": str(ws / "bills.md")}}))


def write_bills(ws: Path, n: int, due) -> None:
    """``n`` personal bills due on the fire's day: each new one makes a changed snapshot, never just ``no_change``."""
    rows = "".join(f"| Synthetic bill {i} | utilities | monthly | {due.isoformat()} | 10.00 | no | active | file | "
                   f"{due.isoformat()} |\n" for i in range(1, n + 1))
    (ws / "bills.md").write_text("bills-register/v1\n\n| payee | category | due_rule | next_due | amount | autopay | "
                                 "status | source | last_seen |\n|---|---|---|---|---|---|---|---|---|\n" + rows)


class World:
    def __init__(self, tmp_path: Path, endpoint: Endpoint):
        self.tmp, self.endpoint = tmp_path, endpoint
        day = datetime.now(ET).date() + timedelta(days=1)     # daytime slots after the choices were saved
        # Weekend slots are 90 minutes: 09:00 and 10:00 share a key. Use the common
        # weekday/weekend lattice, 09:00 through 18:00 ET, across two local days.
        self.slots = (datetime(day.year, day.month, day.day, 9, 0, tzinfo=ET) + timedelta(days=d, minutes=m)
                      for d in range(2) for m in range(0, 541, 90))
        self.root = tmp_path / "h" / ".hermes"
        self.profile = self.root / "profiles" / "ruby"
        (self.profile / "workspace").mkdir(parents=True)
        self.configure(enabled=False)
        self.job = _install(tmp_path, self.root)   # rubyctl installs plugins/ruby_model (pack9) and never enables it
        self.configure()                            # the user's own step: plugins.enabled + trust
        ws = self.profile / "workspace"
        personal_snapshot(ws)
        (ws / "judge.json").write_text(json.dumps({"schema": "ruby-judge/v1", "offline_grace_s": 0}))
        self.cards = self.bills = 0

    def bill(self, profile: Path, due) -> None:
        self.bills += 1
        write_bills(profile / "workspace", self.bills, due)

    def seed(self, profile: Path | None = None):
        """A new Hermes Kanban card (WORK lane)."""
        self.cards += 1
        code = f"sys.argv.append('{self.cards}')\n" + SEED
        assert _json(_py(self.tmp, profile or self.profile, code, path=[AGENT]))["seeded"] == 1

    def configure(self, profile: Path | None = None, **kw):
        (profile or self.profile).joinpath("config.yaml").write_text(_config(self.endpoint.port, **kw))

    def setup(self, profile: Path | None = None) -> dict:
        p = profile or self.profile
        return _json(_py(self.tmp, p, SETUP, path=[p / "scripts", AGENT]))

    def fire(self, profile: Path | None = None) -> dict:
        p = profile or self.profile
        jobs = json.loads((p / "cron" / "jobs.json").read_text())["jobs"]
        (job,) = [j["id"] for j in jobs if j["name"] == "[ruby] Tick"]
        slot = next(self.slots)
        self.bill(p, slot.date())
        before = len(self.endpoint.requests)
        run = _json(_py(self.tmp, p, f"JOB = {job!r}\n" + RUN_JOB, path=[AGENT], RUBY_NOW=slot.isoformat()))
        assert run["ok"] is True and run["final"] == "[SILENT]", run
        out = {**last_tick(p / "workspace"), "calls": len(self.endpoint.requests) - before}
        print(json.dumps({"fire": p.name, **out}))
        return out

    def py(self, code: str, profile: Path | None = None, **extra):
        p = profile or self.profile
        return _json(_py(self.tmp, p, code, path=[p / "scripts", AGENT], **extra))


def last_tick(ws: Path) -> dict:
    conn = sqlite3.connect(ws / "ruby.db")
    conn.row_factory = sqlite3.Row
    try:
        row = conn.execute("SELECT decision, reason, outcome FROM ticks ORDER BY id DESC LIMIT 1").fetchone()
        n = conn.execute("SELECT COUNT(*) FROM ticks").fetchone()[0]
    finally:
        conn.close()
    return {**dict(row), "rows": n}


@pytest.fixture
def world(tmp_path, endpoint):
    return World(tmp_path, endpoint)


# ---------------------------------------------------------------- the scheduled path, end to end

def test_scheduled_tick_reaches_the_host_issued_plugin_llm_and_every_gate_stops_it(world):
    w, ep = world, world.endpoint
    url = f"http://127.0.0.1:{ep.port}/v1"
    saved = w.setup()
    # privacy10 F1: the loopback custom endpoint is offered only as potentially remote, never as "local".
    assert saved["offered"]["model"] == ["hermes-cloud"] and saved["offered"]["tasks"] == ["hermes_kanban"]
    assert saved["tasks"] == saved["model"] == "selected" and saved["permit"] == "granted"
    # F3: both confirmations name the Hermes provider and the endpoint, never the key; F2: the label is not a credential.
    assert saved["endpoint"] == {"hermes-cloud": url}
    assert f"Hermes provider custom, endpoint {url}," in saved["disclosure"] and "treated as remote" in saved["disclosure"]
    assert "not sent and does not choose an account" in saved["disclosure"]
    assert f"provider custom at {url}" in saved["select_disclosure"]
    assert all("synthetic-not-a-secret" not in t for t in (saved["disclosure"], saved["select_disclosure"]))
    assert ep.requests == []                                         # setup never calls the model

    # 1. Hermes' cron fires the installed ruby_tick.py; the saved model choice runs through `hermes ruby-model tick`.
    first = w.fire()
    assert first["calls"] == 1, first
    (req,) = ep.requests
    assert req["path"] == "/v1/chat/completions" and req["model"] == MODEL and req["n_messages"] >= 1
    assert req["bill"] is True and req["card"] is False              # the judged snapshot really reached the endpoint
    assert req["metadata"] is None and req["label"] is False         # F2: no auth_profile, the label never leaves Ruby
    assert (first["decision"], first["outcome"]) == ("model_silent", "silent"), first
    usage = w.py("""
        import json, os
        from datetime import datetime, timezone
        from pathlib import Path
        from ruby import hermes_model as hm, model_binding as mb
        ws = Path(os.environ["HERMES_HOME"]) / "workspace"
        c = mb.ConsentStore(ws).load("ruby")
        print(json.dumps(hm.FileLedger(ws / mb.LEDGER_FILE).usage(c.key, datetime.now(timezone.utc).date().isoformat())))
    """)
    assert usage["requests"] == 1 and usage["tokens"] == 48          # the durable budget saw exactly that call
    assert usage["cost"] == 0.01                                     # cloud rules: the unreported cost keeps the reserve

    # A capacity failure could otherwise retry the request on the unapproved main model.
    w.configure(model="unapproved-other-model")
    mismatch = w.fire()
    assert mismatch["calls"] == 0 and mismatch["reason"] == "provider:model:main_model_changed", mismatch
    w.configure()

    # 1b. F4: the endpoint behind the same provider id moves. Neither endpoint is called, and the old consent stays
    #     bound to the old endpoint (moving back makes it usable again; nothing was re-granted).
    other = Endpoint()
    try:
        (w.profile / "config.yaml").write_text(_config(other.port))
        moved = w.fire()
        assert moved["calls"] == 0 and other.requests == [] and moved["decision"] == "held", moved
        assert moved["reason"] == "provider:model:changed", moved        # the saved choice names the old endpoint
        # The user re-selects the moved route (its new code), but grants no new permission: still no call anywhere.
        assert w.py(RESELECT) == {"select": "selected", "permission": "other_route"}
        reselected = w.fire()
        assert reselected["calls"] == 0 and other.requests == [] and reselected["decision"] == "held", reselected
        assert reselected["reason"] == "provider:model:route_changed", reselected   # the consent binds the endpoint
    finally:
        other.close()
    w.configure()
    assert w.py(RESELECT) == {"select": "selected", "permission": "granted"}   # back on the consented endpoint
    assert w.fire()["calls"] == 1

    # 2. Revoked consent in Ruby: no call, and nothing substitutes.
    assert w.py("""
        import json, os
        from pathlib import Path
        from ruby import provider_setup as ps
        print(json.dumps(ps.revoke_model_permission(Path(os.environ["HERMES_HOME"]) / "workspace")))
    """) == "withdrawn"
    revoked = w.fire()
    assert revoked["calls"] == 0 and revoked["decision"] == "held" and revoked["reason"] == "provider:model:no_choice"

    # 3. Permission granted again: the next scheduled tick calls again.
    assert w.setup()["permit"] == "granted"
    again = w.fire()
    assert again["calls"] == 1 and again["decision"] == "model_silent", again

    # 4. Hermes' trust gate withdrawn (no plugins.entries.ruby_model.llm): PluginLlmTrustError, no request sent.
    w.configure(trust=False)
    denied = w.fire()
    assert denied["calls"] == 0 and "host_denied" in json.dumps(denied), denied

    # 5. Plugin disabled in Hermes: no ctx.llm at all, the saved model role is refused, no request.
    w.configure(enabled=False)
    off = w.fire()
    assert off["calls"] == 0 and (off["decision"], off["reason"]) == ("held", "provider:model:host_capability_missing")

    # 6. plugins.isolation: host -> Hermes skips register_cli_command: the same refusal.
    w.configure(isolation="host")
    isolated = w.fire()
    assert isolated["calls"] == 0 and isolated["reason"] == "provider:model:host_capability_missing", isolated

    # 7. Wrong profile: a copy of this profile (plugin enabled, Ruby installed) with the ruby consent never calls.
    w.configure()
    other = w.root / "profiles" / "other"
    shutil.copytree(w.profile, other, ignore=shutil.ignore_patterns("*.lock", "ruby.db-*"))
    wrong = w.fire(other)
    assert wrong["calls"] == 0 and wrong["decision"] == "held" and "profile_mismatch" in wrong["reason"], wrong

    # Back on the bound profile it still works.
    back = w.fire()
    assert back["calls"] == 1, back

    # 8. privacy10 F1: WORK-lane content (a Hermes Kanban card) never leaves on this potentially remote route.
    # Issue #3: the card is left out and the rest of the check-in (the bill) is still judged.
    w.seed()
    work = w.fire()
    assert work["calls"] == 1 and "privacy_excluded" not in json.dumps(work), work
    assert ep.requests[-1]["bill"] is True
    assert not any(r["card"] for r in ep.requests)

    # The tick rows stay content-free.
    blob = json.dumps(sqlite3.connect(w.profile / "workspace" / "ruby.db").execute("SELECT * FROM ticks").fetchall())
    assert ACCOUNT not in blob and "Synthetic" not in blob and "127.0.0.1" not in blob
    # F5: the delegated CLI start never set up a package runtime (no uv sync) under the synthetic root. Hermes' own
    # boot home-maintenance record (installs/<id>/bootstrap/ruby.json) is written either way and is not this.
    synced = [p for p in (w.root / "installs").rglob("*") if "pm-runtime" in p.parts or p.name == "uv.lock"] \
        if (w.root / "installs").exists() else []
    assert synced == []


# ---------------------------------------------------------------- what serve() accepts

FACADES = """
import json, os
from pathlib import Path
from agent import plugin_llm as pl
from ruby import hermes_host as hh
def code(llm, profile="ruby"):
    try:
        host = hh.build_host(Path(os.environ["HERMES_HOME"]) / "workspace", llm=llm, plugin_profile=profile)
        return "ok" if host.model is not None and host.model.llm is llm else "no_model"
    except hh.HostUnavailable as e:
        return e.code
class Sub(pl.PluginLlm):
    pass
policy = pl._TrustPolicy(plugin_id="ruby_model", allow_provider_override=True)
print(json.dumps({
    "host_issued_shape": code(pl.PluginLlm(plugin_id="ruby_model")),
    "test_helper": code(pl.make_plugin_llm_for_test(plugin_id="ruby_model", policy=policy, sync_caller=lambda **k: 0)),
    "injected_caller": code(pl.PluginLlm(plugin_id="ruby_model", sync_caller=lambda **k: 0)),
    "own_policy": code(pl.PluginLlm(plugin_id="ruby_model", policy_loader=lambda _p: policy)),
    "other_plugin": code(pl.PluginLlm(plugin_id="ruby_feedback")),
    "subclass": code(Sub(plugin_id="ruby_model")),
    "duck": code(type("D", (), {"complete": lambda self, *a, **k: 0})()),
    "other_profile": code(pl.PluginLlm(plugin_id="ruby_model"), profile="other"),
}))
"""


def test_serve_accepts_only_the_facade_hermes_issues_to_this_plugin_for_this_profile(world):
    out = world.py(FACADES)
    assert out == {"host_issued_shape": "ok", "test_helper": "llm_unverified", "injected_caller": "llm_unverified",
                   "own_policy": "llm_unverified", "other_plugin": "llm_unverified", "subclass": "llm_unverified",
                   "duck": "llm_unverified", "other_profile": "plugin_profile_mismatch"}


def test_setup_offers_the_profile_model_route_only_as_classified_and_legacy_stays_hermes_free(world):
    w = world
    probe = """
        import json, os, sys
        from pathlib import Path
        from ruby import hermes_host
        doc = hermes_host.setup_inventory(Path(os.environ["HERMES_HOME"]))
        print(json.dumps({"routes": doc["model_routes"],
                          "models": [(a.key, a.binding, a.location, a.endpoint) for a in doc["adapters"]
                                     if a.role == "model"],
                          "loader": sorted(m for m in sys.modules if m.startswith(("hermes_cli.plugins", "hermes_cli.main")))}))
    """
    url = f"http://127.0.0.1:{w.endpoint.port}/v1"
    # Hermes itself may initialize plugins while registering tools. No extra loader or CLI.
    baseline = w.py("""
        import json, sys, tools.kanban_tools
        from tools.registry import registry
        registry.get_entry("kanban_list").check_fn()
        print(json.dumps(sorted(m for m in sys.modules if m.startswith("hermes_cli.plugins"))))
    """)
    # privacy10 F1: a loopback custom endpoint is never "local" from its address alone.
    assert w.py(probe) == {"routes": {"custom": "cloud"}, "models": [["hermes-cloud", "custom", "cloud", url]],
                           "loader": baseline}
    w.configure(model="gpt-oss:120b-cloud")                  # Ollama-style: served on localhost, computed remotely
    assert w.py(probe)["models"] == [["hermes-cloud", "custom", "cloud", url]]
    w.configure(provider="openrouter")                       # hosted provider can ignore model.base_url
    assert w.py(probe)["models"] == []
    w.configure(provider="auto")                             # Hermes picks the route itself: nothing reviewed
    assert w.py(probe)["models"] == []
    w.configure()
    # F6: a proxy no longer changes what is offered, so a Controls view without the proxy env agrees with the tick.
    assert w.py(probe, HTTPS_PROXY="http://127.0.0.1:9")["models"] == [["hermes-cloud", "custom", "cloud", url]]
    # Unsafe provenance (credential-bearing URL) is not offered at all.
    (w.profile / "config.yaml").write_text(_config(w.endpoint.port).replace("/v1", "/v1?key=synthetic", 1))
    assert w.py(probe)["models"] == [] and w.py(probe)["routes"] == {}
    w.configure()

    # Nothing saved / no model saved: the cron entry never imports Hermes' CLI (no delegation, legacy host path).
    legacy = """
        import json, os, sys
        from ruby import hermes_host
        hermes_host.main()
        print(json.dumps(sorted(m for m in sys.modules if m.startswith(("hermes_cli.main", "hermes_cli.plugins")))))
    """
    assert w.py(legacy) == []
    assert w.fire()["calls"] == 0 and w.endpoint.requests == []

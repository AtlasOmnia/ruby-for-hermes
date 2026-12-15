"""lifecyclejoin (Beta 5 W3) shared helpers; no tests here. Offline, synthetic, disposable roots only.

* :class:`InstalledWorld` — the reply lane's production world (real Ruby store, sender with an injected Telegram
  transport, mission engine, issuer and bridge), but Hands is the PACKAGE ``handsctl`` installs: its executor runs
  in a separate ``python -I`` process from ``profiles/ruby-hands/scripts`` only, against an in-memory Todoist double
  whose state lives in a JSON file (no socket, invented tasks).
* :func:`rubyctl` / :func:`handsctl` — the real CLIs in a subprocess with a fake ``hermes`` binary (the same rule as
  ``tests/test_rubyctl.py``) and the read-only Hermes cron store API.
"""
from __future__ import annotations

import copy
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

from conftest import REPO
from send_helpers import CHAT
from test_reply_support import T0, USER, ReplyWorld

from ruby import feedback
from ruby.hands import protocol

AGENT = Path(os.environ.get("HERMES_AGENT_DIR") or Path(sys.prefix).parent)
HAS_HERMES = (AGENT / "cron" / "jobs.py").exists()
TOKEN = "synthetic-token-never-sent"
BASELINE = "b511cd17fa6a2df27c72c8fdfe16c3cde0c885eb"      # Final Beta 4 package, pre-mission Hands

HANDS_DRIVER = r"""
import copy, json, os, sys
from datetime import datetime
from pathlib import Path
scripts, workspace, now, state_path = sys.argv[1:5]
sys.path.insert(0, scripts)
def guard(event, args):
    if event in ("socket.connect", "socket.getaddrinfo", "socket.bind", "subprocess.Popen", "os.system"):
        raise PermissionError(event)
sys.addaudithook(guard)
from ruby.hands import executor, todoist
st = json.loads(Path(state_path).read_text())
def factory(cfg):
    assert cfg.get("token") == os.environ["TODOIST_API_TOKEN"]
    class Adapter:
        def get_task(self, tid):
            st["calls"].append(["GET", tid])
            if tid not in st["tasks"]:
                raise todoist.AdapterError("http_404")
            return copy.deepcopy(st["tasks"][tid])
        def update_task(self, tid, body):
            st["calls"].append(["POST", tid])
            t = st["tasks"][tid]
            if "priority" in body:
                t["priority"] = body["priority"]
            elif "due_date" in body:
                t["due"] = {"date": body["due_date"], "string": body["due_date"], "is_recurring": False,
                            "timezone": None}
            else:
                raise todoist.AdapterError("http_400")
            st["n"] += 1
            t["updated_at"] = "2026-01-01T00:02:%02dZ" % st["n"]
            return copy.deepcopy(t)
    return Adapter()
out = executor.run_once(now=datetime.fromisoformat(now), data=Path(workspace), adapter_factory=factory)
st["last"] = out
st["modules"] = sorted({n for n, m in sys.modules.items() if n == "ruby" or n.startswith("ruby.")})
st["files"] = sorted({str(Path(m.__file__).resolve()) for n, m in sys.modules.items()
                      if (n == "ruby" or n.startswith("ruby.")) and getattr(m, "__file__", None)})
Path(state_path).write_text(json.dumps(st))
"""


def clean_env(**extra) -> dict:
    env = {k: v for k, v in os.environ.items()
           if k not in {"PYTHONPATH", "HERMES_HOME", "RUBY_DATA", "RUBY_MODE", "RUBY_NOW", "RUBY_GPU_LEASE",
                        "RUBY_HANDS_QUEUE", "HANDS_DATA", "HANDS_NOW", "TODOIST_API_TOKEN"}}
    env.update(HERMES_AGENT_DIR=str(AGENT), PYTHONDONTWRITEBYTECODE="1")
    env.update(extra)
    return env


def fake_hermes(where: Path) -> Path:
    from test_rubyctl import FAKE_HERMES
    exe = where / "fake-hermes"
    if not exe.exists():
        exe.write_text(FAKE_HERMES.format(python=sys.executable))   # never a shebang with spaces
        exe.chmod(0o755)
    return exe


def rubyctl(home: Path, tmp: Path, *args: str, script: str | None = None) -> subprocess.CompletedProcess:
    """The real ``rubyctl.py`` (or a driver ``script`` that imports it) for Hermes home ``home``."""
    (tmp / "userhome").mkdir(exist_ok=True)
    env = clean_env(HOME=str(tmp / "userhome"), RUBY_HERMES_BIN=str(fake_hermes(tmp)),
                    FAKE_HERMES_LOG=str(tmp / "fake.log"))
    cmd = [sys.executable, "-B"] + (["-c", script, str(REPO)] if script else [str(REPO / "rubyctl.py")])
    return subprocess.run(cmd + [*args, "--hermes-home", str(home)], capture_output=True, text=True, timeout=180,
                          cwd=str(home), env=env)


def handsctl(home: Path, *args: str, now: datetime | None = None) -> subprocess.CompletedProcess:
    env = clean_env(**({"HANDS_NOW": now.isoformat()} if now else {}))     # Hands' own clock override
    return subprocess.run([sys.executable, "-B", str(REPO / "handsctl.py"), *args, "--hermes-home", str(home)],
                          capture_output=True, text=True, timeout=180, cwd=str(home), env=env)


def cron_jobs(profile: Path) -> list:
    p = profile / "cron" / "jobs.json"
    return json.loads(p.read_text()).get("jobs", []) if p.exists() else []


def synthetic_task(task_id: str, due: str = "2026-12-20") -> dict:
    return {"id": task_id, "content": "Synthetic task", "description": "", "priority": 1, "checked": False,
            "deadline": None, "updated_at": "2026-01-01T00:00:00Z",
            "due": {"date": due, "string": due, "is_recurring": False, "timezone": None}}


class InstalledWorld(ReplyWorld):
    """ReplyWorld whose Hands is the installed ``ruby-hands`` package, run out of process."""

    def __init__(self, tmp_path: Path, monkeypatch):
        super().__init__(tmp_path, monkeypatch, missions=None, hands_areas=False,   # hands.json: missions absent
                         configured=True)                                          # Ruby missions set up and on
        self.tmp = tmp_path
        self.hands_profile = self.base / "profiles" / "ruby-hands"
        self.state = tmp_path / "todoist-double.json"
        self.state.write_text(json.dumps({"tasks": {}, "calls": [], "n": 0}))

    # ----- the installed Hands package -----
    def install_hands(self) -> subprocess.CompletedProcess:
        return handsctl(self.base, "install")

    def hands_cli(self, *args, now: datetime | None = None) -> subprocess.CompletedProcess:
        return handsctl(self.base, *args, now=now)

    def run_hands(self, now=T0) -> dict:
        r = subprocess.run([sys.executable, "-I", "-B", "-c", HANDS_DRIVER, str(self.hands_profile / "scripts"),
                            str(self.hands), now.isoformat(), str(self.state)],
                           capture_output=True, text=True, timeout=120, cwd=str(self.tmp),
                           env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "TODOIST_API_TOKEN": TOKEN,
                                "LANG": "C.UTF-8", "TMPDIR": os.environ.get("TMPDIR", str(self.tmp))})
        assert r.returncode == 0, r.stdout + r.stderr
        return self.todo()["last"]

    def todo(self) -> dict:
        return json.loads(self.state.read_text())

    def posts(self) -> list:
        return [c for c in self.todo()["calls"] if c[0] == "POST"]

    def plan(self, task_ids=("t1",), due="2026-12-16"):
        st = self.todo()
        tasks = []
        for t in task_ids:
            st["tasks"].setdefault(t, synthetic_task(t))
            tasks.append({"id": t, "seen": protocol.fingerprint(st["tasks"][t]), "due_date": due})
        self.state.write_text(json.dumps(st))
        return tasks

    # ----- the real authenticated inbound path (feedback.record_text_feedback, as the gateway plugin calls it) ----
    def inbound(self, offer_id, text, *, now, sender=USER, chat=CHAT, chat_type="private", to=None):
        mid = self.next_msg()
        return feedback.record_text_feedback(
            self.conn, home_chat_id=CHAT, chat_id=chat, chat_type=chat_type, from_bot=False,
            reply_to_message_id=to or self.message_of(offer_id), text=text, now=now, sender_id=sender,
            allowed_users={USER}, message_id=mid)


def copy_task(task: dict) -> dict:
    return copy.deepcopy(task)


def at(minutes: float) -> datetime:
    return T0 + timedelta(minutes=minutes)

"""Authority lane (Beta 5 H/I) shared offline world, plus the contract-level tests that need no executor run.

Everything is synthetic: an in-memory Todoist provider injected through ``adapter_factory`` (no socket, no network), a
disposable physical root whose path has spaces and non-ASCII characters, a production-declared Ruby workspace, the
real Hands queue / executor / journal, and the real issuer ledger. Helpers here are imported by the other
``test_authority_*`` modules.
"""
from __future__ import annotations

import copy
import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from ruby import mission_issuer as mi
from ruby.hands import authority, executor, log, mission_guard, protocol, queue, todoist

NOW = datetime(2026, 1, 2, 15, 0, tzinfo=timezone.utc)
CHAT, USER, STRANGER = "424242", "424242", "31337"
TOKEN = "synthetic-test-token-not-a-credential"
PROFILE = "ruby"
EVIDENCE = hashlib.sha256(b"synthetic evidence packet").hexdigest()


class Killed(BaseException):
    """Simulated process death (not an Exception: nothing in the executor may swallow it)."""


class FakeProvider:
    """In-memory Todoist double with the adapter's ``get_task`` / ``update_task`` surface and call capture."""

    def __init__(self):
        self.tasks: dict[str, dict] = {}
        self.calls: list[tuple] = []
        self.before_get = []          # callables(task_id) run before a read is answered
        self.before_post = []         # callables(task_id, body) run before a write lands
        self.after_post = []          # callables(task_id, body) run after a write landed (before it answers)
        self._n = 0

    def add(self, task_id, due="2026-01-20", priority=1) -> dict:
        self.tasks[task_id] = {"id": task_id, "content": "Synthetic task", "description": "", "priority": priority,
                               "checked": False, "deadline": None, "updated_at": "2026-01-01T00:00:00Z",
                               "due": {"date": due, "string": due, "is_recurring": False, "timezone": None}}
        return copy.deepcopy(self.tasks[task_id])

    def edit(self, task_id, **changes):
        self.tasks[task_id].update(changes)
        self._bump(task_id)

    def _bump(self, task_id):
        self._n += 1
        self.tasks[task_id]["updated_at"] = f"2026-01-01T00:01:{self._n:02d}Z"

    def posts(self) -> list:
        return [c for c in self.calls if c[0] == "POST"]

    def gets(self) -> list:
        return [c for c in self.calls if c[0] == "GET"]

    def factory(self, config):
        assert config.get("token") == TOKEN
        provider = self

        class Adapter:
            def get_task(self, task_id):
                provider.calls.append(("GET", task_id))
                for hook in list(provider.before_get):
                    hook(task_id)
                if task_id not in provider.tasks:
                    raise todoist.AdapterError("http_404")
                return copy.deepcopy(provider.tasks[task_id])

            def update_task(self, task_id, body):
                provider.calls.append(("POST", task_id, dict(body)))
                for hook in list(provider.before_post):
                    hook(task_id, body)
                task = provider.tasks[task_id]
                if "priority" in body:
                    task["priority"] = body["priority"]
                elif "due_date" in body:
                    task["due"] = {"date": body["due_date"], "string": body["due_date"], "is_recurring": False,
                                   "timezone": None}
                else:
                    raise todoist.AdapterError("http_400")
                provider._bump(task_id)
                for hook in list(provider.after_post):
                    hook(task_id, body)
                return copy.deepcopy(task)

        return Adapter()


class World:
    def __init__(self, tmp_path: Path, monkeypatch, *, missions=True, production=True, lanes=("personal",)):
        monkeypatch.setenv("TODOIST_API_TOKEN", TOKEN)
        for name in ("HANDS_DATA", "HANDS_NOW", "RUBY_NOW"):
            monkeypatch.delenv(name, raising=False)
        self.base = tmp_path / "disposable root é ü"
        self.data = self.base / "profiles" / "ruby-hands" / "workspace"
        self.control = self.base / "profiles" / "ruby" / "workspace"
        self.data.mkdir(parents=True)
        self.control.mkdir(parents=True)
        if production:
            (self.control / "collectors.json").write_text(json.dumps({"firewall": {"environment": "production"}}))
        self.write_config(missions=missions, lanes=lanes)
        self.root = executor.queue_root(self.data)
        queue.ensure(self.root)
        self.provider = FakeProvider()
        self.run()                              # Hands' first tick creates its own mission areas when enabled
        self.ledger = mi.open_ledger(self.control / "mission_authority")
        self._msg = 7000

    def write_config(self, *, missions=True, lanes=("personal",)):
        cfg = {"todoist_base_url": "https://todoist.invalid/api/v1/",
               "grant_source": {"chat_id": CHAT, "user_ids": [USER]}}
        if missions is not None:
            cfg["missions"] = ({"enabled": True, "profile": PROFILE, "environment": "production",
                                "lanes": list(lanes)} if missions else {"enabled": False})
        (self.data / "hands.json").write_text(json.dumps(cfg), encoding="utf-8")

    def run(self, now=NOW) -> dict:
        return executor.run_once(now=now, data=self.data, adapter_factory=self.provider.factory)

    def next_msg(self) -> str:
        self._msg += 1
        return str(self._msg)

    # ----- issuer side -----
    def act_offer(self, task_ids, *, due="2026-02-03", occurrence="conf-2026-03:occ-1", generation=1,
                  policy_revision=1, lane="personal", expires=NOW + timedelta(hours=6),
                  sources=("calendar", "todoist")) -> dict:
        tasks = [{"id": t, "seen": protocol.fingerprint(self.provider.tasks[t]), "due_date": due} for t in task_ids]
        return {"kind": "act", "profile": PROFILE, "environment": "production", "lane": lane,
                "occurrence": occurrence, "generation": generation, "policy_revision": policy_revision,
                "expires_at": expires.isoformat(), "action_type": "todoist.reschedule", "tasks": tasks,
                "undo_of": None, "evidence_sources": sorted(sources), "evidence_digest": EVIDENCE}

    def undo_offer(self, undo_of, *, occurrence="conf-2026-03:occ-1", generation=1, policy_revision=1,
                   lane="personal", expires=NOW + timedelta(hours=6)) -> dict:
        return {"kind": "undo", "profile": PROFILE, "environment": "production", "lane": lane,
                "occurrence": occurrence, "generation": generation, "policy_revision": policy_revision,
                "expires_at": expires.isoformat(), "action_type": protocol.UNDO, "tasks": None,
                "undo_of": undo_of, "evidence_sources": ["user"], "evidence_digest": EVIDENCE}

    def offer_and_deliver(self, offer, now=NOW) -> tuple[dict, str]:
        view = mi.register_offer(self.ledger, offer, now=now)
        delivered = self.next_msg()
        mi.record_delivery(self.ledger, view["offer_id"], chat_id=CHAT, message_id=delivered, now=now)
        return view, delivered

    def reply(self, view, delivered, *, code=None, msg=None, user=USER, channel="telegram",
              decision="approve") -> mi.AuthenticatedReply:
        return mi.AuthenticatedReply(channel=channel, chat_id=CHAT, message_id=msg or self.next_msg(), user_id=user,
                                     in_reply_to=delivered, decision=decision,
                                     confirm_code=view["confirm_code"] if code is None else code)

    def accept(self, reply, now=NOW) -> dict:
        return mi.accept_reply(self.ledger, reply, authorized={"chat_id": CHAT, "user_ids": [USER]}, now=now)

    def approve(self, offer, now=NOW, *, publish=True) -> dict:
        view, delivered = self.offer_and_deliver(offer, now)
        accepted = self.accept(self.reply(view, delivered), now)
        if publish:
            mi.publish(self.ledger, self.root, view["offer_id"], now=now)
        return {**accepted, "view": view}

    def revoke(self, now=NOW, **kw) -> dict:
        return mi.revoke(self.ledger, self.root, profile=PROFILE, now=now, **kw)

    # ----- observation -----
    def files(self, area: str) -> list[str]:
        d = self.root / area
        return sorted(p.name for p in d.iterdir() if not p.name.startswith(".") and p.is_file()) if d.is_dir() else []

    def row(self, request_id):
        conn = log.open_log(self.data)
        try:
            r = log.get_by_request(conn, request_id)
            return dict(r) if r is not None else None
        finally:
            conn.close()

    def response(self, request_id):
        return queue.read_response(self.root, request_id)

    def receipt(self, request_id, now=NOW):
        return mi.receipt(self.root, request_id, now=now)

    def all_bytes(self) -> bytes:
        """Every byte the mission side could read: queue areas, receipts, issuer ledger and Hands journal."""
        out = b""
        for base in (self.root, self.control / "mission_authority"):
            for path in sorted(base.rglob("*")):
                if path.is_file():
                    out += path.read_bytes()
        return out


@pytest.fixture
def world(tmp_path, monkeypatch):
    return World(tmp_path, monkeypatch)


# ---------- contract tests (no executor run needed) ----------

def test_missions_config_defaults_off_and_rejects_partial_blocks(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, missions=None)
    assert executor.load_config(w.data)["missions"] == {"enabled": False}
    assert not mission_guard.available(w.root)            # nothing is created while missions are off
    for bad in ({"enabled": True}, {"enabled": "yes"}, {"enabled": True, "profile": PROFILE,
                                                         "environment": "demo", "lanes": ["personal"]},
                {"enabled": True, "profile": PROFILE, "environment": "production", "lanes": ["work"]},
                {"enabled": False, "extra": 1}):
        (w.data / "hands.json").write_text(json.dumps({"missions": bad}))
        with pytest.raises(executor.ConfigError):
            executor.load_config(w.data)


def test_legacy_builders_refuse_the_reserved_mission_namespace():
    with pytest.raises(protocol.ProtocolError) as exc:
        protocol.build_request("todoist.reschedule", [{"id": "t1", "seen": "0" * 16, "due_date": "2026-02-03"}],
                               request_id="msn_" + "a" * 32, why_ref="proposal:1", origin_lane="personal",
                               level="ask", now=NOW, evidence_sources=["todoist"])
    assert exc.value.code == "schema:reserved"
    with pytest.raises(protocol.ProtocolError):
        protocol.build_request("todoist.reschedule", [{"id": "t1", "seen": "0" * 16, "due_date": "2026-02-03"}],
                               request_id="request_0001", why_ref="mission:b" + "0" * 32, origin_lane="personal",
                               level="ask", now=NOW, evidence_sources=["todoist"])
    with pytest.raises(protocol.ProtocolError):
        protocol.build_undo("t" * 24, request_id="msn_" + "b" * 32, why_ref="rubyctl:undo", now=NOW)
    # a mission undo carries its target, never a token; a legacy undo cannot borrow that shape
    doc = protocol.build_mission_undo("msn_" + "c" * 32, request_id="msn_" + "d" * 32, binding_id="b" + "e" * 32,
                                      origin_lane="personal", now=NOW, ttl_s=600)
    assert doc["params"] == {"undo_of": "msn_" + "c" * 32} and doc["level"] == "undo"
    legacy = dict(doc, request_id="u" + "1" * 20)
    assert protocol.validate_request(legacy, NOW) == (False, "schema:params")


def test_revocation_contract_is_exact_and_content_named():
    doc = {"v": 1, "schema": mission_guard.REVOCATION_SCHEMA, "kind": "occurrence", "profile": PROFILE,
           "at": NOW.isoformat(), "lane": "personal", "occurrence": "occ-1", "min_generation": 2}
    assert mission_guard.valid_revocation(doc)
    assert mission_guard.revocation_name(doc).startswith("r") and mission_guard.revocation_name(doc).endswith(".json")
    assert not mission_guard.valid_revocation({**doc, "min_generation": 0})
    assert not mission_guard.valid_revocation({**doc, "extra": True})
    assert not mission_guard.valid_revocation({**doc, "kind": "allow"})          # nothing can grant, only deny
    assert not mission_guard.valid_revocation({**doc, "lane": "work"})

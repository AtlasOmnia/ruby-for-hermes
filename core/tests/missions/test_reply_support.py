"""Reply lane (Beta 5 W2) shared synthetic world; no tests here. Offline only.

A disposable physical root (spaces and non-ASCII), a production-declared Ruby workspace in pilot mode, Ruby's real
store and sender with an injected Telegram transport (no socket), the real mission engine with an injected offline
``prepare``, the real Hands queue / executor / journal with an in-memory Todoist provider, the real issuer and the
bridge under test. Every record is invented.
"""
from __future__ import annotations

import json
import os
from datetime import timedelta
from pathlib import Path

from send_helpers import CHAT, FakeTelegram, write_env
from test_authority_world import TOKEN, FakeProvider
from test_engine_support import GOAL_CANARY, NOW, TITLE_CANARY, Prep, event, settings

from ruby import feedback, mission_bridge as mb, mission_issuer as mi, paths, store
from ruby.hands import executor, log, protocol, queue
from ruby.missions import configuration as C, engine

T0 = NOW + timedelta(minutes=30)          # Tue 2026-12-15 09:30 ET: inside the weekday band
USER = CHAT
STRANGER = "31337"
PROFILE = "ruby"


class ReplyWorld:
    def __init__(self, tmp_path: Path, monkeypatch, *, missions=True, production=True, hands_areas=True,
                 configured=True):
        monkeypatch.setenv("TODOIST_API_TOKEN", TOKEN)
        for name in ("HANDS_DATA", "HANDS_NOW", "RUBY_NOW", "RUBY_HANDS_QUEUE", "RUBY_MODE", "HERMES_HOME"):
            monkeypatch.delenv(name, raising=False)
        self.base = tmp_path / "disposable root é ü"
        self.data = self.base / "profiles" / "ruby" / "workspace"
        self.hands = self.base / "profiles" / "ruby-hands" / "workspace"
        self.data.mkdir(parents=True)
        os.chmod(self.data, 0o700)
        self.hands.mkdir(parents=True)
        monkeypatch.setenv("RUBY_DATA", str(self.data))
        if production:
            (self.data / "collectors.json").write_text(json.dumps({"firewall": {"environment": "production"}}))
        paths.set_mode(self.data, "pilot", by="t", now=T0 - timedelta(days=30))
        write_env(self.data.parent)
        self.conn = store.open_store(self.data)
        if production and configured:      # Ruby's actual mission gate (undo eligibility reads it); configure before acting
            self.configure()
        self.provider = FakeProvider()
        self.write_hands(missions=missions)
        self.root = executor.queue_root(self.hands)
        queue.ensure(self.root)
        if hands_areas:
            self.run_hands(T0 - timedelta(minutes=20))        # Hands creates its own mission areas when enabled
        self.tg = FakeTelegram(first_id=500)
        self.settings = settings()
        if production and configured:
            self.settings["revision"] = C.load(self.data)["policy_revision"]
        self.events: dict = {}
        self._msg = 900

    # ----- Ruby's mission gate -----
    def configure(self, now=T0 - timedelta(days=1)):
        """Missions set up and enabled through the configuration API: Ruby's actual gate (undo eligibility)."""
        doc = C.setup(self.data, {"lanes": ["personal"], "cleanup_consent": False}, revision=0, now=now)
        result = C.set_enabled(self.data, enabled=True, modes=C.suggested_modes(doc), revision=doc["revision"], now=now)
        if hasattr(self, "settings"):
            self.settings["revision"] = result["policy_revision"]
        return result

    # ----- Hands -----
    def write_hands(self, *, missions=True):
        cfg = {"todoist_base_url": "https://todoist.invalid/api/v1/", "ruby_workspace": str(self.data),
               "grant_source": {"chat_id": CHAT, "user_ids": [USER]}}
        if missions is not None:
            cfg["missions"] = ({"enabled": True, "profile": PROFILE, "environment": "production",
                                "lanes": ["personal"]} if missions else {"enabled": False})
        (self.hands / "hands.json").write_text(json.dumps(cfg), encoding="utf-8")

    def run_hands(self, now=T0) -> dict:
        return executor.run_once(now=now, data=self.hands, adapter_factory=self.provider.factory)

    def hands_row(self, request_id):
        conn = log.open_log(self.hands)
        try:
            r = log.get_by_request(conn, request_id)
            return dict(r) if r is not None else None
        finally:
            conn.close()

    def response(self, request_id):
        return queue.read_response(self.root, request_id)

    def incoming(self) -> list:
        d = self.root / "incoming"
        return sorted(p.name for p in d.iterdir() if p.suffix == ".json") if d.is_dir() else []

    def grants(self) -> list:
        out = []
        for area in ("grants", "grants/used", "grants/voided"):
            d = self.root / area
            out += sorted(p.name for p in d.iterdir() if p.is_file() and p.suffix == ".json") if d.is_dir() else []
        return out

    # ----- missions -----
    def mission(self, *, revision=1, s=None, now=NOW, ident="occ-1") -> str:
        self.events[ident] = event(ident, revision=revision, hours=30, now=NOW)   # the complete authoritative list
        out = engine.run_once(self.data, s or self.settings, list(self.events.values()), now=now,
                              gate=lambda: True, prepare=Prep())
        assert out["status"] == "ran", out
        st = engine.status(self.data)
        live = [m for m in st["missions"] if m["occurrence_id"] == ident and m["status"] == "complete"]
        return live[-1]["mission_id"] if live else None

    def enroll(self, now=T0):
        return mb.enroll(self.data, profile=PROFILE, lanes=["personal"],
                         authorized=[{"chat_id": CHAT, "user_ids": [USER]}], now=now)

    def plan(self, task_ids=("t1",), due="2026-12-16"):
        tasks = []
        for t in task_ids:
            if t not in self.provider.tasks:
                self.provider.add(t, due="2026-12-20")
            tasks.append({"id": t, "seen": protocol.fingerprint(self.provider.tasks[t]), "due_date": due})
        return tasks

    def propose(self, mission_id, task_ids=("t1",), now=T0, **kw):
        return mb.propose(self.data, mission_id=mission_id, action_type="todoist.reschedule",
                          tasks=self.plan(task_ids, **kw), evidence_sources=["todoist"], now=now)

    def deliver(self, offer_id, now=T0):
        return mb.deliver(self.data, offer_id, now=now, transport=self.tg)

    def message_of(self, offer_id) -> str:
        led = mi.open_ledger(self.data / mb.STATE)
        try:
            ruby_offer = led.execute("SELECT ruby_offer_id FROM links WHERE offer_id = ?", (offer_id,)).fetchone()[0]
        finally:
            led.close()
        return self.conn.execute("SELECT message_ref FROM deliveries WHERE offer_id = ? AND status = 'confirmed'",
                                 (ruby_offer,)).fetchone()[0]

    def next_msg(self) -> str:
        self._msg += 1
        return str(self._msg)

    def reply(self, offer_id, text, *, now=T0 + timedelta(minutes=2), sender=USER, to=None, msg=None):
        mid = msg or self.next_msg()
        source = feedback.grant_source(CHAT, sender, {USER}, mid)     # the real authenticated identity rule
        return mb.on_reply(self.conn, chat_id=CHAT, reply_to_message_id=to or self.message_of(offer_id), text=text,
                           now=now, source=source)

    def ready_offer(self, now=T0):
        """Enrolled, one complete mission, one delivered act offer -> (mission_id, view)."""
        self.enroll(now)
        mid = self.mission()
        view = self.propose(mid, now=now)
        out = self.deliver(view["offer_id"], now)
        assert out["ok"], out
        return mid, view

    def approve(self, view, now=T0 + timedelta(minutes=2)):
        return self.reply(view["offer_id"], f"approve {view['confirm_code']}", now=now)

    def request_of(self, offer_id) -> str | None:
        led = mi.open_ledger(self.data / mb.STATE)
        try:
            row = led.execute("SELECT request_id FROM acceptances WHERE offer_id = ?", (offer_id,)).fetchone()
            return row[0] if row else None
        finally:
            led.close()

    def state_bytes(self) -> bytes:
        out = b""
        for base in (self.data / mb.STATE, self.root):
            if base.is_dir():
                for p in sorted(base.rglob("*")):
                    if p.is_file():
                        out += p.read_bytes()
        return out


CANARIES = (TITLE_CANARY.encode(), GOAL_CANARY.encode(), b"occ-1", b"Synthetic task")

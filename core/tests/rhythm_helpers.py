"""Shared invented fixtures for S15a Daily Rhythm tests. Records, refs and texts are invented; the router and
Telegram are fakes; nothing touches the network or a real data dir."""
from __future__ import annotations

import json
from datetime import datetime

from judge_helpers import MODEL, ROUTER_CFG, collectors, decision, task  # noqa: F401
from router_helpers import FakeClock, FakeTransport, completion_doc
from send_helpers import write_env
from ruby import paths, router, store, tick

CCFG = {"schema": "ruby-collectors/v1", "timeouts_s": {"default": 2},
        **{k: {} for k in ("calendar", "travel", "todoist", "reminders", "weather", "bills", "mail")}}
RHYTHM_SCHEMA_NAME = "ruby_rhythm"


class Routed:
    """Router transport: GETs answer ready; completions are dispatched on the response-format schema name, so the
    interrupt judgment and the rhythm call are scripted separately. Interrupts default to silent; an unscripted
    rhythm call fails the test."""

    def __init__(self, interrupt=None, rhythm_docs=None):
        from judge_helpers import ready_script
        self.base = FakeTransport(ready_script())
        self.iq = list(interrupt or [])
        self.rq = list(rhythm_docs or [])
        self.posts: list = []

    def __call__(self, method, url, body, connect_timeout, total_timeout):
        if method == "POST":
            name = body["response_format"]["json_schema"]["name"]
            self.posts.append((name, body))
            if name == RHYTHM_SCHEMA_NAME:
                if not self.rq:
                    raise AssertionError("unexpected rhythm call")
                doc = self.rq.pop(0)
            else:
                doc = self.iq.pop(0) if self.iq else decision("silent")
            return 200, completion_doc(doc, model=MODEL)
        return self.base(method, url, body, connect_timeout, total_timeout)

    def rhythm_posts(self) -> list:
        return [b for n, b in self.posts if n == RHYTHM_SCHEMA_NAME]

    def rhythm_user(self, n=-1) -> str:
        body = self.rhythm_posts()[n]
        return "\n".join(m["content"] for m in body["messages"] if m["role"] == "user")

    def rhythm_system(self, n=-1) -> str:
        body = self.rhythm_posts()[n]
        return "\n".join(m["content"] for m in body["messages"] if m["role"] == "system")


def rdoc(slot: str, items=(), suggestion=None) -> dict:
    out = {"slot": slot, "items": [{"ref": r, "why": w, "related_refs": None} for r, w in items]}
    if suggestion is not None:
        out["suggestion"] = suggestion
    return out


def setup(data, *, ruby_mode="pilot", rhythm_mode="live", **block) -> None:
    (data / "collectors.json").write_text(json.dumps(CCFG))
    (data / "router.json").write_text(json.dumps({"schema": "ruby-router/v1", "model": MODEL}))
    (data / "judge.json").write_text(json.dumps({"max_silence_h": 12}))
    now = datetime.fromisoformat("2026-11-20T12:00:00-05:00")
    paths.set_mode(data, ruby_mode, by="test", now=now)
    write_env(data.parent)
    if rhythm_mode is not None:
        from ruby import rhythm  # imported lazily so a missing module fails each test, not collection
        rhythm.set_mode(data, rhythm_mode, by="test", now=now)
    if block:
        raw = json.loads((data / "config.json").read_text())
        raw.setdefault("rhythm", {}).update(block)
        (data / "config.json").write_text(json.dumps(raw))


def run(now, recs, transport_r: Routed, telegram):
    clock = FakeClock()
    r = router.Router(dict(ROUTER_CFG), transport=transport_r, clock=clock.monotonic, sleep=clock.sleep)
    return tick.run(now=now, collectors=collectors(recs), judge_router=r, clock=clock.monotonic, transport=telegram)


def q(data, sql, *a) -> list[dict]:
    conn = store.open_store(data)
    try:
        return [dict(r) for r in conn.execute(sql, a)]
    finally:
        conn.close()

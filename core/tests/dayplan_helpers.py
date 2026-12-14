"""Shared invented fixtures for S16b Day Driver (shadow) tests. Records, refs and titles are invented; the router and
Telegram are fakes; nothing touches the network, a real data dir, the hands queue or the calendar request queue."""
from __future__ import annotations

import json
from datetime import datetime
from zoneinfo import ZoneInfo

from judge_helpers import MODEL, ROUTER_CFG, cal, decision, ok, ready_script, task  # noqa: F401
from router_helpers import FakeClock, FakeTransport, completion_doc
from send_helpers import FakeTelegram, write_env
from ruby import paths, router, store, tick

ET = ZoneInfo("America/New_York")
CCFG = {"schema": "ruby-collectors/v1", "timeouts_s": {"default": 2},
        **{k: {} for k in ("calendar", "travel", "todoist", "reminders", "weather", "bills", "mail")}}
DAYPLAN_SCHEMA_NAME = "ruby_dayplan"
RHYTHM_SCHEMA_NAME = "ruby_rhythm"
SOURCES = ("calendar", "travel", "todoist", "reminders", "weather", "bills", "mail")


def t(hh, mm=0, day=23):
    """2026-11-<day> local (23 = Monday, 28 = Saturday)."""
    return datetime(2026, 11, day, hh, mm, tzinfo=ET)


def pin_check_in_style(data_dir, style="quick_replies", now=None):
    """Save a Ruby Controls check-in style exactly as the page does (preview digest -> save). An absent style is
    ``adaptive``; tests that pin the legacy end-check wording (soft plan without ``tomorrow``, accepted plan with it)
    choose ``quick_replies``, the exact legacy text."""
    from ruby import controls
    now = now or t(7, 0)
    doc = {"schema": "ruby-controls/v1", "profile": controls.profile_of(data_dir),
           "follow_through": {"check_in_style": style}}
    pv = controls.preview(data_dir, doc, now)
    controls.save(data_dir, doc, base_revision=controls.read_revision(data_dir), now=now, digest=pv["digest"])


def item(ref_rec, minutes=30, energy="any", must_today=True, earliest=None, latest=None, why="Due today."):
    return {"ref": ref_rec, "why": why, "est_minutes": minutes, "earliest": earliest, "latest": latest,
            "energy": energy, "must_today": must_today}


class World:
    """Time-keyed collectors: each record is visible in ``[appears, gone)``."""

    def __init__(self):
        self.rows: list = []   # (record, appears, gone)

    def add(self, rec, appears=None, gone=None):
        self.rows.append((rec, appears or t(0, day=1), gone))
        return rec

    def collectors(self):
        def make(source):
            def fn(cfg, now, *rest):
                return ok(source, [r for r, a, g in self.rows if r["source"] == source and a <= now
                                   and (g is None or now < g)])
            return fn
        return {s: make(s) for s in SOURCES}


class Routed:
    """Interrupt calls are silent; day-plan calls answer from ``plans`` (a list of docs, consumed in order); rhythm
    calls answer ``rhythm_doc`` (or fail the test when absent)."""

    def __init__(self, plans=(), rhythm_doc=None):
        self.base = FakeTransport(ready_script())
        self.plans = list(plans)
        self.rhythm_doc = rhythm_doc
        self.posts: list = []

    def __call__(self, method, url, body, connect_timeout, total_timeout):
        if method != "POST":
            return self.base(method, url, body, connect_timeout, total_timeout)
        name = body["response_format"]["json_schema"]["name"]
        self.posts.append((name, body))
        if name == DAYPLAN_SCHEMA_NAME:
            if not self.plans:
                raise AssertionError("unexpected day-plan call")
            return 200, completion_doc(self.plans.pop(0), model=MODEL)
        if name == RHYTHM_SCHEMA_NAME:
            if self.rhythm_doc is None:
                raise AssertionError("unexpected rhythm call")
            doc = self.rhythm_doc(body) if callable(self.rhythm_doc) else self.rhythm_doc
            return 200, completion_doc(doc, model=MODEL)
        return 200, completion_doc(decision("silent"), model=MODEL)

    def names(self) -> list:
        return [n for n, _ in self.posts]

    def dayplan_user(self, n=-1) -> str:
        body = [b for n_, b in self.posts if n_ == DAYPLAN_SCHEMA_NAME][n]
        return "\n".join(m["content"] for m in body["messages"] if m["role"] == "user")


def setup(data, *, ruby_mode="pilot", dayplan_mode="shadow", rhythm_mode=None, **block) -> None:
    (data / "collectors.json").write_text(json.dumps(CCFG))
    (data / "router.json").write_text(json.dumps({"schema": "ruby-router/v1", "model": MODEL}))
    (data / "judge.json").write_text(json.dumps({"max_silence_h": 12}))
    now = t(12, day=20)
    paths.set_mode(data, ruby_mode, by="test", now=now)
    write_env(data.parent)
    if rhythm_mode is not None:
        from ruby import rhythm
        rhythm.set_mode(data, rhythm_mode, by="test", now=now)
    if dayplan_mode is not None:
        from ruby import dayplan  # lazily: a missing seam fails each test, not collection
        dayplan.set_mode(data, dayplan_mode, by="test", now=now)
    if block:
        raw = json.loads((data / "config.json").read_text())
        raw.setdefault("dayplan", {}).update(block)
        (data / "config.json").write_text(json.dumps(raw))


def run(now, world: World, routed: Routed, telegram: FakeTelegram | None = None):
    clock = FakeClock()
    r = router.Router(dict(ROUTER_CFG), transport=routed, clock=clock.monotonic, sleep=clock.sleep)
    return tick.run(now=now, collectors=world.collectors(), judge_router=r, clock=clock.monotonic,
                    transport=telegram if telegram is not None else FakeTelegram())


def q(data, sql, *a) -> list[dict]:
    conn = store.open_store(data)
    try:
        return [dict(r) for r in conn.execute(sql, a)]
    finally:
        conn.close()


def events(data, kind=None, **eq) -> list[dict]:
    sql, args = "SELECT * FROM day_events WHERE 1=1", []
    if kind:
        sql += " AND kind = ?"
        args.append(kind)
    for k, v in eq.items():
        sql += f" AND {k} = ?"
        args.append(v)
    return q(data, sql + " ORDER BY id", *args)


def blocks(data) -> list[dict]:
    return q(data, "SELECT * FROM day_blocks ORDER BY planned_start, part")


def hm(iso: str) -> str:
    return datetime.fromisoformat(iso).astimezone(ET).strftime("%H:%M")

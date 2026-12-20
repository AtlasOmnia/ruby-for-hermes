"""S15a.1 interrupt-equivalence world: a small, fully invented three-day world (Mon, Tue, Sat) ticked every 30 min
from 07:00 to 16:30 local, through every Daily Rhythm slot minute (08:00 / 09:00 / 11:30 / 14:30). Collectors are
time-keyed (not call-count keyed), so a rhythm slot that reads the collectors cannot shift what an interrupt tick
sees; the judge is a deterministic policy keyed on the request's response-format schema name.

Only APIs that already existed in S14.5 are used, so the identical driver can be run against the pre-S15
tree to record ``fixtures/interrupt_equivalence_pre_s15.json`` (see ``scripts`` note in that file).
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from judge_helpers import MODEL, ROUTER_CFG, cal, decision, ok, ready_script, task
from router_helpers import FakeClock, FakeTransport, completion_doc
from send_helpers import FakeTelegram, write_env
from ruby import paths, router, store, tick

ET = ZoneInfo("America/New_York")
DAYS = ((2026, 11, 23), (2026, 11, 24), (2026, 11, 28))  # Mon, Tue (weekday slots) and Sat (weekend brief 09:00)
RHYTHM_SCHEMA_NAME = "ruby_rhythm"
DAYPLAN_SCHEMA_NAME = "ruby_dayplan"
SIDE_SCHEMAS = (RHYTHM_SCHEMA_NAME, DAYPLAN_SCHEMA_NAME)
CCFG = {"schema": "ruby-collectors/v1", "timeouts_s": {"default": 2},
        **{k: {} for k in ("calendar", "travel", "todoist", "reminders", "weather", "bills", "mail")}}


def _t(y, m, d, hh, mm=0):
    return datetime(y, m, d, hh, mm, tzinfo=ET)


# (ref, appears_at, record, interrupt text, rhythm why) — invented
WORLD = [
    ("todoist:1", _t(2026, 11, 23, 7), task(1, "2026-11-23", title="Renew library card"),
     "Your library card renewal is due today.", "Library card renewal is due today."),
    ("todoist:3", _t(2026, 11, 23, 7), task(3, "2026-11-23", lane="business", title="Quote follow-up for the office job"),
     "The office job quote follow-up is due today.", "Office job quote follow-up is due today."),
    ("todoist:2", _t(2026, 11, 23, 10), task(2, "2026-11-24", title="Return the drill"),
     "The drill return is due tomorrow.", "Drill return is due tomorrow."),
    ("todoist:7", _t(2026, 11, 23, 11, 30), task(7, "2026-11-23", title="Water the garden beds"),
     "Watering the garden beds is due today.", "Garden beds need watering today."),
    ("todoist:8", _t(2026, 11, 23, 14, 30), task(8, "2026-11-23", title="Mail the birthday card"),
     "Mailing the birthday card is due today.", "Birthday card mailing is due today."),
    ("todoist:4", _t(2026, 11, 24, 7), task(4, "2026-11-24", title="Call the plumber"),
     "Calling the plumber is due today.", "Plumber call is due today."),
    ("cal:dent", _t(2026, 11, 24, 7), cal("dent", "2026-11-24T15:00:00-05:00", title="Dentist checkup"),
     "Your dentist checkup is at 3 PM today.", "Dentist checkup at 3 PM."),
    ("todoist:5", _t(2026, 11, 28, 7), task(5, "2026-11-28", title="Book the vet visit"),
     "Booking the vet visit is due today.", "Vet visit booking is due today."),
    ("todoist:6", _t(2026, 11, 28, 11), task(6, "2026-11-28", title="Pick up the dry cleaning"),
     "The dry cleaning pickup is due today.", "Dry cleaning pickup is due today."),
]
TEXT = {ref: text for ref, _, _, text, _ in WORLD}
WHY = {ref: why for ref, _, _, _, why in WORLD}
ORDER = [ref for ref, *_ in WORLD]


def tick_times() -> list[datetime]:
    out = []
    for y, m, d in DAYS:
        t = _t(y, m, d, 7)
        while t <= _t(y, m, d, 16, 30):
            out.append(t)
            t += timedelta(minutes=30)
    return out


def collectors_at():
    """Time-keyed fake collectors: every source returns the world's records visible at the tick's ``now``."""
    def make(source):
        def fn(cfg, now, *rest):
            recs = [rec for _ref, at, rec, _x, _y in WORLD if rec["source"] == source and at <= now]
            # The scripted judge may first select the card on Monday or Tuesday.
            # Model the task being moved overnight so 'today' remains truthful
            # in both schedules without changing the recorded sends or decisions.
            if now.astimezone(ET).date() >= _t(2026, 11, 24, 0).date():
                recs = [dict(r, due="2026-11-24") if r['ref'] == 'todoist:8' else r for r in recs]
            return ok(source, recs)
        return fn
    return {s: make(s) for s in ("calendar", "travel", "todoist", "reminders", "weather", "bills", "mail")}


class PolicyTransport:
    """Deterministic judge. Interrupt calls offer the first world ref (in WORLD order) present in the prompt that
    the policy has not offered before; else silent. Rhythm calls (only reached when the rhythm runs) list up to two
    present refs (brief / wrap) and nothing at midday."""

    def __init__(self):
        self.base = FakeTransport(ready_script())
        self.offered: list = []
        self.calls: list = []

    @staticmethod
    def _user(body) -> str:
        return "\n".join(m["content"] for m in body["messages"] if m["role"] == "user")

    def __call__(self, method, url, body, connect_timeout, total_timeout):
        if method != "POST":
            return self.base(method, url, body, connect_timeout, total_timeout)
        name = body["response_format"]["json_schema"]["name"]
        text = self._user(body)
        present = [r for r in ORDER if re.search(re.escape(r) + r"\b", text)]
        self.calls.append(name)
        if name == DAYPLAN_SCHEMA_NAME:   # S16b: the shadow day plan (only reached when dayplan is shadow)
            picks = [r for r in present if r.startswith("todoist:")][:3]
            doc = {"items": [{"ref": r, "why": WHY[r], "est_minutes": 30, "earliest": None, "latest": None,
                              "energy": "any", "must_today": True} for r in picks]}
            return 200, completion_doc(doc, model=MODEL)
        if name == RHYTHM_SCHEMA_NAME:
            m = re.search(r"^slot: (brief|midday|wrap)\b", text, re.M)
            slot = m.group(1) if m else "brief"
            picks = [] if slot == "midday" else present[:2]
            doc = {"slot": slot, "items": [{"ref": r, "why": WHY[r], "related_refs": None} for r in picks]}
            return 200, completion_doc(doc, model=MODEL)
        fresh = [r for r in present if r not in self.offered]
        if not fresh:
            return 200, completion_doc(decision("silent"), model=MODEL)
        ref = fresh[0]
        self.offered.append(ref)
        lane = "business" if ref == "todoist:3" else "personal"
        return 200, completion_doc(decision("offer", ref, TEXT[ref], lane=lane), model=MODEL)


def setup(data, rhythm_mode: str | None, dayplan_mode: str | None = None) -> None:
    (data / "collectors.json").write_text(json.dumps(CCFG))
    (data / "router.json").write_text(json.dumps({"schema": "ruby-router/v1", "model": MODEL}))
    (data / "judge.json").write_text(json.dumps({"max_silence_h": 12}))
    now = _t(2026, 11, 20, 12)
    paths.set_mode(data, "pilot", by="test", now=now)
    write_env(data.parent)
    if rhythm_mode is not None:
        from ruby import rhythm  # S15a+ only; the pre-S15 recording passes None
        rhythm.set_mode(data, rhythm_mode, by="test", now=now)
    if dayplan_mode is not None:
        from ruby import dayplan  # S16b+ only
        if dayplan_mode == "live":  # S16c: live needs Ruby's calendar id (synthetic) first
            dayplan.set_calendar(data, "c_" + "0123456789abcdef" * 4 + "@group.calendar.google.com", by="test",
                                 now=now)
        dayplan.set_mode(data, dayplan_mode, by="test", now=now)


TICK_KEYS = ("decision", "reason", "outcome", "item_ref")


def run_world(data, rhythm_mode: str | None, dayplan_mode: str | None = None) -> dict:
    """-> {"ticks": [[local HH:MM date, decision, reason, outcome, item_ref]], "offers": [interrupt texts sent],
    "rhythm_texts": [...], "judge_calls": n interrupt router calls}"""
    setup(data, rhythm_mode, dayplan_mode)
    policy = PolicyTransport()
    tg = FakeTelegram()
    ticks = []
    for now in tick_times():
        clock = FakeClock()
        r = router.Router(dict(ROUTER_CFG), transport=policy, clock=clock.monotonic, sleep=clock.sleep)
        rec = tick.run(now=now, collectors=collectors_at(), judge_router=r, clock=clock.monotonic, transport=tg)
        ticks.append([now.strftime("%Y-%m-%d %H:%M")] + [rec.get(k) for k in TICK_KEYS])
    texts = tg.texts()
    conn = store.open_store(data)
    try:
        offer_texts = [r["text"] for r in conn.execute("SELECT text FROM offers ORDER BY id")]
    finally:
        conn.close()
    return {"ticks": ticks, "offers": offer_texts,
            "sent": [t for t in texts if not t.startswith(("[R", "[D"))],
            "dayplan_texts": [t for t in texts if t.startswith("[D")],
            "rhythm_texts": [t for t in texts if t.startswith("[R")],
            "judge_calls": sum(1 for n in policy.calls if n not in SIDE_SCHEMAS)}

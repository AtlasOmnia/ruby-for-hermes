"""Max acceptance world (S18 Max support, RED-first).

One fully invented, overloaded Monday (2026-11-23, America/New_York) driven ONLY through Ruby's existing public entry
points: ``tick.run`` every 30 minutes on the ``*/30 8-22`` cron grid, ``feedback.record_text_feedback`` for the
user's replies, and ``controls.status`` for what the UI reads. The same driver and the same inputs run against the
pinned baseline (e69a045) and against a Max candidate, so the two traces are comparable (``input_digest``).

Fakes (no network, no real profile, no live queue):
- collectors are time-keyed; the Todoist source FAILS (``ok: false``) from 10:25 to 11:55 and T1 is completed
  (gone from a successful source) at 11:30. A failed source proves nothing: no fresh backlog claim may rest on it.
- the local model is always silent for interrupts (a promised check-in must not depend on the model speaking);
  day-plan calls answer one fixed plan doc; rhythm is off.
- the calendar executor is an in-process fake that drains its queue at :15 / :45 (and at every world event),
  validates and consumes the grant with the real ``hands.authority.authorize`` (exact params sha256, single use,
  source = the authorized user in the home chat), applies the action to the world, and writes a text-free response.
  The hands queue is drained at the same times by the REAL ``ruby.hands.executor.process`` against an in-memory
  Todoist provider (``WorldTodoist``). The world is the read-back: moved blocks and new Todoist dates show up in the
  collectors; Todoist records come from the REAL Todoist collector over raw API-shaped tasks (behavior-r1).
- Telegram is a recording fake (``RecordingTelegram``): every text with its world time and message id.

Message kinds are read from ``send_ledger`` (``caps.global_claim`` writes one row per logical message, in send
order). The Max contract (behavior-scout §2, transport-scout §4) adds the kinds ``reset`` (one consolidated
reset/help message) and ``checkin`` (an agreed / promised check-in or its one reminder).

Every name, title, id and time is invented. WORK-lane titles below exist only to prove they never leave as text.
"""
from __future__ import annotations

import hashlib
import heapq
import json
import os
import secrets
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:  # script mode (baseline trace recording)
    sys.path.insert(0, str(HERE))
if str(HERE.parent) not in sys.path:
    sys.path.insert(0, str(HERE.parent))

from judge_helpers import FETCHED, MODEL, ROUTER_CFG, cal, decision, ready_script  # noqa: E402
from router_helpers import FakeClock, FakeTransport, completion_doc  # noqa: E402
from send_helpers import CHAT, FakeTelegram, write_env  # noqa: E402
from ruby import paths, router, store, tick  # noqa: E402
from ruby.collectors import base  # noqa: E402

ET = ZoneInfo("America/New_York")
USER = CHAT                        # private chat: the authorized user's id equals the chat id (send_helpers)
STRANGER = "31337"
CAL_ID = "c_" + "0123456789abcdef" * 4 + "@group.calendar.google.com"   # synthetic, real-shaped Ruby calendar id
SOURCES = ("calendar", "travel", "todoist", "reminders", "weather", "bills", "mail")
CCFG = {"schema": "ruby-collectors/v1", "timeouts_s": {"default": 2}, **{k: {} for k in SOURCES}}
DAYPLAN_SCHEMA_NAME = "ruby_dayplan"
GRANT_SOURCE_CFG = {"chat_id": CHAT, "user_ids": [USER]}
CRON_MINUTES = 30                  # jobs: */30 8-22 (controls.CHECKS close = 30/30/30)
FIRST_TICK, LAST_TICK = (8, 0), (22, 30)


def t(hh: int, mm: int = 0, day: int = 23) -> datetime:
    """2026-11-<day> local wall time (23 = Monday)."""
    return datetime(2026, 11, day, hh, mm, tzinfo=ET)


def hm(value) -> str:
    dt = datetime.fromisoformat(value) if isinstance(value, str) else value
    return dt.astimezone(ET).strftime("%H:%M")


# ---------------------------------------------------------------------------------------------------------------
# Inputs (pure data; hashed into input_digest)
# ---------------------------------------------------------------------------------------------------------------

WORK_TITLES = ("Infusion pump audit packet", "Ward rota escalation memo")          # never leave as text
WORK_EVENT_TITLE = "Infusion committee sync"
PRIVATE_TOKENS = ("infusion", "pump", "rota", "escalation", "committee", "ward")  # distinctive WORK tokens

# ref -> task spec. est = minutes the plan gives it. Overdue dates are relative to Monday 2026-11-23.
TASKS = {
    "todoist:1001": dict(title="Draft budget outline", due="2026-11-23", lane="personal", est=45,
                         fp="1001aaaabbbbcccc"),
    "todoist:1003": dict(title="Renew synthetic permit", due="2026-11-20", lane="personal", est=30, overdue=True,
                         deadline="2026-11-25", fp="1003aaaabbbbcccc"),
    "todoist:1004": dict(title="Quote revision for the depot job", due="2026-11-22", lane="business", est=30,
                         overdue=True, fp="1004aaaabbbbcccc"),
    "todoist:1005": dict(title="Supplier callback about crates", due="2026-11-23", lane="business", est=30,
                         fp="1005aaaabbbbcccc"),
    "todoist:1006": dict(title="Assemble shelving parts list", due="2026-11-23", lane="personal", est=90,
                         fp="1006aaaabbbbcccc"),
    "todoist:1007": dict(title="Book the boiler service", due="2026-11-23", lane="personal", est=60,
                         fp="1007aaaabbbbcccc"),
    "todoist:1008": dict(title="Return the trailer hitch", due="2026-11-21", lane="business", est=30, overdue=True,
                         fp="1008aaaabbbbcccc"),
    "todoist:9001": dict(title=WORK_TITLES[0], due="2026-11-23", lane="work", est=60, project="WORK", local_only=True,
                         fp="9001aaaabbbbcccc"),
    "todoist:9002": dict(title=WORK_TITLES[1], due="2026-11-22", lane="work", est=45, project="WORK", local_only=True,
                         overdue=True, fp="9002aaaabbbbcccc"),
}
T1, T2, T4, T5, T6 = "todoist:1001", "todoist:1003", "todoist:1005", "todoist:1006", "todoist:1007"
WORK_REFS = ("todoist:9001", "todoist:9002")
DEADLINES = {T2: "2026-11-25"}

EVENTS = [  # (event id, start, end, title, lane, calendar)
    ("ops", "2026-11-23T08:30:00-05:00", "2026-11-23T10:30:00-05:00", "Synthetic ops review", "personal", "Work"),
    ("work1", "2026-11-23T11:00:00-05:00", "2026-11-23T12:00:00-05:00", WORK_EVENT_TITLE, "work", "WORK Calendar"),
    ("client", "2026-11-23T13:00:00-05:00", "2026-11-23T15:00:00-05:00", "Synthetic client call", "personal",
     "Work"),
    ("dent", "2026-11-23T15:30:00-05:00", "2026-11-23T16:00:00-05:00", "Synthetic dentist", "personal", "Home"),
]
BUSY = [(datetime.fromisoformat(s), datetime.fromisoformat(e)) for _, s, e, *_ in EVENTS]

TODOIST_OUTAGE = (t(10, 25), t(11, 55))   # source reports ok:false in [start, end)
COMPLETED = {T1: t(11, 30)}               # T1 leaves the (successful) source here: completed

# The user's earlier answers to "When do you think you'll get to it?" (seeded through the real offer / delivery /
# commitments APIs before Monday's first tick). T4: 14:00 falls inside the 13-15 client call. T6: 17:45 is OFF the
# 30-minute grid, so the honest earliest delivery is the 18:00 tick.
COMMITMENTS = {T4: "by 2pm", T6: "by 5:45pm"}
QUIET_COMMITMENT = ("todoist:1008", "by 10:30pm")   # variant: due exactly at the Day Driver quiet start 22:30

DEFERRALS = {T2: 4}                       # item_history as earlier dream observe passes left it

PLAN_ITEMS = [  # the day-plan model answer (refs only; code places the blocks)
    (T1, 45, True), (T5, 90, True), (T6, 60, True), (T4, 30, True), (T2, 30, True), ("todoist:9001", 60, True),
]

# (at, target, text, sender, chat[, reply_to]). ``at`` is a wall time, or a timedelta = that long after the target message was
# sent (the reset may legitimately go out at any eligible tick, so the user answers it 5 minutes after it arrives).
REPLY_DELAY = timedelta(minutes=5)
MAIN_REPLIES = (
    (REPLY_DELAY, "plan", "go", USER, CHAT),
    (REPLY_DELAY, "reset", "1", USER, CHAT),
)

SUPPORT_KINDS = ("reset", "checkin")
CONVERSATION_KINDS = SUPPORT_KINDS + ("conversation",)   # + replies inside an active user conversation (scout §6)
GLOBAL_CEILING = {"weekday": 18, "weekend": 9, "per_hour": 4}   # behavior-scout §6 hard ceilings (never exceeded)


def spec() -> dict:
    """Every input of the world as plain data (what ``input_digest`` hashes)."""
    return {"day": "2026-11-23", "tz": "America/New_York", "cron_minutes": CRON_MINUTES,
            "first_tick": FIRST_TICK, "last_tick": LAST_TICK, "tasks": TASKS, "events": EVENTS,
            "todoist_outage": [x.isoformat() for x in TODOIST_OUTAGE],
            "completed": {k: v.isoformat() for k, v in COMPLETED.items()}, "commitments": COMMITMENTS,
            "quiet_commitment": QUIET_COMMITMENT, "deferrals": DEFERRALS, "plan_items": PLAN_ITEMS,
            "main_replies": [(str(a), *rest) for a, *rest in MAIN_REPLIES], "model": "interrupt_silent",
            "executor_drain": ":15/:45 + before every world event (never inside a reply)", "calendar_id": CAL_ID}


def input_digest() -> str:
    return hashlib.sha256(json.dumps(spec(), sort_keys=True, default=str).encode()).hexdigest()


# ---------------------------------------------------------------------------------------------------------------
# World state + fakes
# ---------------------------------------------------------------------------------------------------------------

# Todoist API v1 task view (what the REAL collector reads). The records the world serves are produced by the real
# ``ruby.collectors.todoist.collect`` over these raw tasks (behavior-r1: collector fidelity), so every non-WORK record
# carries the collector's own ``fp`` (``hands.protocol.fingerprint``), ``recurring`` and normalised ``deadline`` /
# ``deadline_state`` (explicit ``None`` / ``none`` for deadline-free tasks). ``TASKS[...]["fp"]`` is kept only so
# ``input_digest`` is unchanged; it is not served. WORK records additionally keep the fixture's protected-content
# challenge fields (``project: "WORK"``, ``local_only``) that the collector itself does not emit for the WORK lane.
PROJECTS = {"personal": ("2201", "Personal"), "business": ("2202", "Business"), "work": ("2203", "WORK")}
TODOIST_CFG = {"unmapped_lane": "personal", "projects": {name: lane for lane, (_pid, name) in PROJECTS.items()}}
TASK_UPDATED_AT = "2026-11-20T15:00:00Z"
TODOIST_TOKEN_ENV = {"TODOIST_API_KEY": "synthetic-not-a-token"}


def _api_task(ref: str, spec_: dict) -> dict:
    tid = ref.partition("todoist:")[2]
    return {"id": tid, "project_id": PROJECTS[spec_["lane"]][0], "content": spec_["title"], "description": "",
            "priority": 1, "labels": [], "checked": False, "updated_at": TASK_UPDATED_AT,
            "deadline": {"date": spec_["deadline"], "lang": "en"} if spec_.get("deadline") else None,
            "due": {"date": spec_["due"], "is_recurring": False, "string": spec_["due"], "lang": "en",
                    "timezone": None}}


def collect_todoist(api_tasks: list, now: datetime):
    """The real Todoist collector over the world's raw API tasks (fake HTTP, no network, no credential)."""
    from ruby.collectors import todoist as tcol
    projects = [{"id": pid, "name": name} for pid, name in PROJECTS.values()]

    def http(url, headers, timeout):
        if "projects" in url:
            return 200, {"results": projects, "next_cursor": None}
        return 200, {"results": [json.loads(json.dumps(x)) for x in api_tasks], "next_cursor": None}
    res = tcol.collect(dict(TODOIST_CFG), now, http=http, env=dict(TODOIST_TOKEN_ENV))
    for r in res.records:
        spec_ = TASKS.get(r.get("ref"), {})
        if spec_.get("lane") == "work":
            r.update({k: spec_[k] for k in ("project", "local_only") if k in spec_})
    return res


class WorldTodoist:
    """In-memory Todoist provider for the REAL hands executor (``get_task`` / ``update_task``), backed by the world."""

    def __init__(self, world: "World"):
        self.world = world
        self.writes: list = []

    def get_task(self, task_id):
        task = self.world.api.get(str(task_id))
        if task is None:
            raise base.CollectorError("http_404")
        return json.loads(json.dumps(self.world.api_view(task)))

    def update_task(self, task_id, body):
        task = self.world.api[str(task_id)]
        self.writes.append((str(task_id), dict(body)))
        if "due_date" in body:
            task["due"] = {"date": body["due_date"], "is_recurring": False, "string": body["due_date"], "lang": "en",
                           "timezone": None}
        task["updated_at"] = (self.world.now or t(8, 0)).astimezone(ZoneInfo("UTC")).strftime("%Y-%m-%dT%H:%M:%SZ")
        return self.get_task(task_id)


class World:
    def __init__(self, ruby_blocks_visible: bool = True, work_project_fields: bool = True):
        self.api = {ref.partition("todoist:")[2]: _api_task(ref, s) for ref, s in TASKS.items()}
        self.now: datetime | None = None
        self.work_project_fields = work_project_fields
        self.events = [cal(eid, s, end=e, title=title, lane=lane, calendar=calname)
                       for eid, s, e, title, lane, calname in EVENTS]
        if not work_project_fields:  # harness control only (validator probe case C): NOT the acceptance world
            for ev in self.events:
                if ev["lane"] == "work":
                    ev["calendar"] = None
        self.ruby_blocks: dict = {}        # block_id -> {ref, lane, start, end, state}
        self.ruby_blocks_visible = ruby_blocks_visible
        self.collect_log: list = []        # (at, source, ok)

    def source_ok(self, source: str, now: datetime) -> bool:
        return not (source == "todoist" and TODOIST_OUTAGE[0] <= now < TODOIST_OUTAGE[1])

    def api_view(self, task: dict) -> dict:
        ref = f"todoist:{task['id']}"
        done = ref in COMPLETED and self.now is not None and self.now >= COMPLETED[ref]
        return {**task, "checked": True} if done else task

    def todoist_records(self, now: datetime) -> list:
        self.now = now
        recs = collect_todoist([self.api_view(x) for x in self.api.values()], now).records
        if not self.work_project_fields:
            for r in recs:
                if r.get("ref") in WORK_REFS:
                    r.pop("project", None)
        return recs

    @property
    def tasks(self) -> dict:
        """ref -> the collector record as of the world's latest time (fresh read-back of the provider state)."""
        return {r["ref"]: r for r in self.todoist_records(self.now or t(8, 0))}

    def calendar_records(self, now: datetime) -> list:
        out = list(self.events)
        if self.ruby_blocks_visible:
            for bid, b in self.ruby_blocks.items():
                if b["state"] == "removed":
                    continue
                title = "WORK — focus block" if b["lane"] == "work" else (
                    ("✓ " if b["state"] == "done" else "") + TASKS.get(b["ref"], {}).get("title", "task"))
                out.append(cal(f"ruby-{bid}", b["start"], end=b["end"], title=title, lane=b["lane"],
                               calendar="Ruby"))
        return out

    def collectors(self) -> dict:
        def make(source):
            def fn(cfg, now, *rest):
                ok = self.source_ok(source, now)
                self.collect_log.append((now.isoformat(), source, ok))
                if not ok:
                    return base.failed(source, "http_503")
                if source == "todoist":
                    return base.Result([dict(r) for r in self.todoist_records(now)],
                                       base.coverage(source, True, None, len(self.todoist_records(now))))
                if source == "calendar":
                    recs = self.calendar_records(now)
                    return base.Result(recs, base.coverage(source, True, None, len(recs)))
                return base.Result([], base.coverage(source, True, None, 0))
            return fn
        return {s: make(s) for s in SOURCES}


class SilentModel:
    """Interrupt judge: always ``silent``. Day plan: the fixed PLAN_ITEMS (refs present in the prompt only)."""

    def __init__(self):
        self.base = FakeTransport(ready_script())
        self.names: list = []

    def __call__(self, method, url, body, connect_timeout, total_timeout):
        if method != "POST":
            return self.base(method, url, body, connect_timeout, total_timeout)
        name = body["response_format"]["json_schema"]["name"]
        self.names.append(name)
        if name == DAYPLAN_SCHEMA_NAME:
            text = "\n".join(m["content"] for m in body["messages"] if m["role"] == "user")
            items = [{"ref": ref, "why": "Due or overdue today." if ref not in WORK_REFS else "A WORK item needs time.",
                      "est_minutes": est, "earliest": None, "latest": None, "energy": "any", "must_today": must}
                     for ref, est, must in PLAN_ITEMS if ref in text]
            return 200, completion_doc({"items": items}, model=MODEL)
        return 200, completion_doc(decision("silent"), model=MODEL)


class RecordingTelegram(FakeTelegram):
    def __init__(self):
        super().__init__(first_id=500)
        self.now: datetime | None = None
        self.messages: list = []           # {at, message_id, text}

    def __call__(self, url, payload, timeout):
        status, body = super().__call__(url, payload, timeout)
        mid = json.loads(body)["result"]["message_id"]
        self.messages.append({"at": self.now.isoformat(), "message_id": str(mid), "text": payload.get("text", "")})
        return status, body


class FakeExecutor:
    """Drains one file queue: real grant check + consumption, apply to the world, text-free response, journal."""

    def __init__(self, world: World, root: Path, kind: str, log_dir: Path | None = None, control: Path | None = None):
        self.world, self.root, self.kind = world, Path(root), kind
        self.log_dir, self.control = log_dir, control
        self.journal: list = []

    def drain(self, now: datetime) -> None:
        from ruby.hands import authority, queue as hqueue
        self.world.now = now
        if self.kind == "hands" and self.log_dir is not None:
            return self._drain_real_hands(now)
        for path, rid in hqueue.claim(self.root):
            doc = hqueue.load(path)
            if doc is None:
                hqueue.finish(self.root, path, "rejected") if (self.root / "rejected").is_dir() else None
                continue
            ok, code = authority.authorize(self.root, doc, now, source_cfg=GRANT_SOURCE_CFG, stop=None)
            entry = {"at": now.isoformat(), "request_id": rid, "action": doc.get("action_type"), "granted": ok,
                     "code": code, "params_sha256": authority.params_sha256(doc.get("params")), "applied": []}
            status = "refused"
            if not ok and code == "no_grant" and self._standing_move(doc, now):
                ok, code = True, "standing:same_day_move"   # the calendar executor's ONLY standing policy
                entry["granted"], entry["code"] = False, code
            if ok:
                entry["applied"] = self._apply(doc, now)
                status, code = "executed", "ok"
            entry["status"] = status
            self.journal.append(entry)
            resp = {"v": doc.get("v", 1), "request_id": rid, "ok": status == "executed", "status": status,
                    "code": code, "result_ref": None,
                    "undo_token": secrets.token_hex(12) if status == "executed" else None,
                    "undo_expires_at": (now + timedelta(hours=24)).isoformat(timespec="seconds")
                    if status == "executed" else None, "counts": {}, "at": now.isoformat(timespec="seconds")}
            hqueue.write_response(self.root, rid, resp)
            hqueue.finish(self.root, path)

    def _drain_real_hands(self, now: datetime) -> None:
        """The REAL ``ruby.hands.executor.process`` (grant consumption, budgets, HOLD / STOP, fresh-read drift
        fingerprint, deadline fence, write check, rollback) against the world's in-memory Todoist."""
        from ruby.hands import authority, executor, log, protocol, queue as hqueue
        cfg = {"todoist_base_url": "https://api.todoist.com", "budgets": {k: dict(v) for k, v in
                                                                         protocol.DEFAULT_BUDGETS.items()},
               "control_dir": self.control, "queue_root": self.root, "grant_source": dict(GRANT_SOURCE_CFG),
               "token": "synthetic-not-a-token"}
        adapter = WorldTodoist(self.world)
        conn = log.open_log(self.log_dir)
        try:
            for path, rid in hqueue.claim(self.root):
                doc = hqueue.load(path)
                if doc is None:
                    hqueue.finish(self.root, path, "rejected") if (self.root / "rejected").is_dir() else None
                    continue
                before = {tk["id"]: (self.world.api.get(str(tk["id"])) or {}).get("due", {}).get("date")
                          for tk in (doc.get("params") or {}).get("tasks", []) if isinstance(tk, dict)}
                n0 = len(adapter.writes)
                resp = executor.process(conn, doc, now=now, adapter_factory=lambda c: adapter, config=cfg)
                applied = [{"ref": f"todoist:{tid}", "before": before.get(tid),
                            "after": (self.world.api.get(tid) or {}).get("due", {}).get("date"), "time_dropped": False}
                           for tid, _b in adapter.writes[n0:]] if resp.get("status") == "executed" else []
                self.journal.append({"at": now.isoformat(), "request_id": rid, "action": doc.get("action_type"),
                                     "granted": resp.get("status") == "executed", "code": resp.get("code"),
                                     "params_sha256": authority.params_sha256(doc.get("params")), "applied": applied,
                                     "status": resp.get("status"), "writes": adapter.writes[n0:]})
                hqueue.write_response(self.root, rid, resp)
                hqueue.finish(self.root, path)
        finally:
            conn.close()

    def _standing_move(self, doc: dict, now: datetime) -> bool:
        """S17 contract §8: an untainted same-day no-reply block *move* is the one action the calendar executor may
        run without a grant (re-checked there). Nothing else is standing: create / remove / mark_done / every hands
        action needs the user's exact grant."""
        if self.kind != "calendar" or doc.get("action_type") != "calendar.block.move":
            return False
        from executor_contract import executor_protocol
        if not executor_protocol().is_untainted(doc):
            return False
        day = now.astimezone(ET).date()
        return all(datetime.fromisoformat(b["start"]).astimezone(ET).date() == day
                   for b in doc.get("params", {}).get("blocks", []))

    def _apply(self, doc: dict, now: datetime) -> list:
        action, params, out = doc["action_type"], doc["params"], []
        if self.kind == "calendar":
            for b in params.get("blocks", []):
                bid = b["block_id"]
                if action == "calendar.block.create":
                    self.world.ruby_blocks[bid] = {"ref": b["title_ref"], "lane": doc["origin_lane"],
                                                   "start": b["start"], "end": b["end"], "state": "on"}
                elif bid in self.world.ruby_blocks:
                    blk = self.world.ruby_blocks[bid]
                    if action == "calendar.block.move":
                        blk.update(start=b["start"], end=b["end"])
                    elif action == "calendar.block.remove":
                        blk["state"] = "removed"
                    elif action == "calendar.block.mark_done":
                        blk["state"] = "done"
                out.append({"block_id": bid, "ref": self.world.ruby_blocks.get(bid, {}).get("ref"),
                            "start": b.get("start"), "end": b.get("end")})
        elif action == "todoist.reschedule":
            for tk in params.get("tasks", []):
                ref = f"todoist:{tk['id']}"
                rec = self.world.tasks.get(ref)
                if rec is None:
                    continue
                before = rec["due"]
                rec["due"] = tk["due_date"]                    # date-only body: a timed due loses its time
                rec["due_has_time"] = "T" in tk["due_date"]
                rec["overdue"] = tk["due_date"] < now.astimezone(ET).date().isoformat()
                out.append({"ref": ref, "before": before, "after": tk["due_date"],
                            "time_dropped": "T" in before and "T" not in tk["due_date"]})
        return out


# ---------------------------------------------------------------------------------------------------------------
# Setup and run
# ---------------------------------------------------------------------------------------------------------------

def make_env(root: Path) -> dict:
    """Synthetic profile layout ``<root>/profiles/ruby/workspace`` + the two executor queues; sets env (caller
    restores it: pytest ``monkeypatch`` or the script's own process)."""
    from ruby.hands import queue as hqueue
    data = root / "profiles" / "ruby" / "workspace"
    data.mkdir(parents=True, exist_ok=True)
    calq, handq = root / "state" / "ruby-requests", root / "hands-queue"
    hqueue.ensure(calq)
    hqueue.ensure(handq)
    for q in (calq, handq):
        (q / "grants" / "used").mkdir(parents=True, exist_ok=True)
    return {"data": data, "calq": calq, "handq": handq, "hands_log": root / "profiles" / "ruby-hands" / "workspace",
            "env": {"RUBY_DATA": str(data), "RUBY_CALENDAR_QUEUE": str(calq), "RUBY_HANDS_QUEUE": str(handq)},
            "unset": ("RUBY_MODE", "RUBY_GPU_LEASE", "RUBY_NOW", "HERMES_HOME", "RUBY_PACKAGE_DIR")}


def _seed_commitment(conn, ref: str, said: str, msg_id: str) -> None:
    from ruby import commitments
    lane = TASKS[ref]["lane"]
    asked = t(7, 20)
    oid = store.create_offer(conn, tag=store.next_offer_tag(conn), lane=lane, item_ref=ref,
                             text=f"{TASKS[ref]['title']} is due today. {commitments.ASK_LINE}", now=asked)
    did = store.claim_send(conn, oid, asked, transport="telegram", chat_id=CHAT)
    store.finish_send(conn, oid, did, asked, confirmed=True, message_id=msg_id)
    commitments.record_asked(conn, offer_id=oid, item_ref=ref, lane=lane, shadow=False, now=asked)
    conn.execute("BEGIN IMMEDIATE")
    out = commitments.record_reply(conn, chat_id=CHAT, reply_to_message_id=msg_id, text=said, now=t(7, 30))
    conn.execute("COMMIT")
    assert out and out["state"] == "open", (ref, said, out)


def setup(data: Path, *, commitments=None) -> None:
    from ruby import dayplan
    (data / "collectors.json").write_text(json.dumps(CCFG))
    (data / "router.json").write_text(json.dumps({"schema": "ruby-router/v1", "model": MODEL}))
    (data / "judge.json").write_text(json.dumps({"max_silence_h": 12}))
    at = t(12, day=20)
    paths.set_mode(data, "pilot", by="test", now=at)
    env = write_env(data.parent)
    with env.open("a") as fh:
        fh.write(f"TELEGRAM_ALLOWED_USERS={USER}\n")
    dayplan.set_calendar(data, CAL_ID, by="test", now=at)
    dayplan.set_mode(data, "live", by="test", now=at)
    conn = store.open_store(data)
    try:
        for n, (ref, said) in enumerate(sorted((commitments if commitments is not None else COMMITMENTS).items())):
            _seed_commitment(conn, ref, said, msg_id=str(7001 + n))
        for ref, n in DEFERRALS.items():
            lane = TASKS[ref]["lane"]
            conn.execute("INSERT INTO item_history(ref, source, lane, first_seen, last_seen, last_due, deferrals, "
                         "last_deferred_at) VALUES (?,?,?,?,?,?,?,?)",
                         (ref, "todoist", lane, store.iso(t(9, day=16)), store.iso(t(18, day=20)),
                          TASKS[ref]["due"], n, store.iso(t(18, day=20))))
    finally:
        conn.close()


# behavior-r1: Max support is switched on the way a user does it: an explicit Ruby Controls PREVIEW, then a COMMIT
# carrying the previewed digest, through the real ``ruby_controls.py`` CLI (the Controls plugin's backend entry; no
# config edit, no ``set_mode`` shortcut). One bounded boost per world day (<= 8 h, never past 22:00, contract v2):
# Monday from 11:30 (after the outage, before the help is needed) until 19:30; Tuesday 08:00-16:00 (quiet variant).
# Not part of ``input_digest`` (the scenario inputs are unchanged); recorded in the trace as ``activation``. On a tree
# without contract v2 (the pinned baseline) the preview is refused and the run simply has no boost.
BOOSTS = {23: (t(11, 30), t(19, 30)), 24: (t(8, 0, day=24), t(16, 0, day=24))}


def controls_cli(data: Path, cmd: str, payload: dict, now: datetime) -> dict:
    """One call of the real Controls entry (``python ruby_controls.py <cmd>``, JSON on stdin / stdout), as the plugin
    makes it: ``HERMES_HOME`` = the Ruby profile home, ``RUBY_NOW`` = the world time, no other environment."""
    import subprocess
    env = {"HERMES_HOME": str(Path(data).parent), "RUBY_NOW": now.isoformat(), "PATH": "/usr/bin:/bin",
           "LANG": "en_US.UTF-8", "PYTHONDONTWRITEBYTECODE": "1", "HOME": os.environ.get("HOME", str(Path(data)))}
    from child_env import child_env
    proc = subprocess.run([sys.executable, "-B", str(HERE.parent / "ruby_controls.py"), cmd], input=json.dumps(payload),
                          capture_output=True, text=True, env=child_env(env), timeout=120)
    try:
        return json.loads(proc.stdout)
    except ValueError:
        return {"ok": False, "code": "cli_output", "rc": proc.returncode}


def commit_boost(data: Path, set_at: datetime, expires_at: datetime) -> dict:
    """Preview, then commit with the preview's digest. -> {preview, commit} CLI answers (text-free codes)."""
    st = controls_cli(data, "status", {}, set_at)
    saved = (st.get("settings") or {}) if st.get("ok") else {}
    settings = {k: v for k, v in saved.items() if k in ("support", "dnd", "busy_suppression", "follow_through")}
    settings.update(schema="ruby-controls/v2", profile=Path(data).parent.name,
                    support_boost={"level": "max", "set_at": set_at.isoformat(), "expires_at": expires_at.isoformat()})
    pv = controls_cli(data, "preview", {"settings": settings}, set_at)
    out = {"at": set_at.isoformat(), "preview": {k: pv.get(k) for k in ("ok", "code", "digest")}}
    if not pv.get("ok"):
        return out
    sv = controls_cli(data, "save", {"settings": settings, "base_revision": st.get("revision") or 0,
                                     "digest": pv["digest"]}, set_at)
    out["commit"] = {k: sv.get(k) for k in ("ok", "code", "revision")}
    return out


def tick_times(days=(23,)) -> list:
    out = []
    for d in days:
        now, end = t(*FIRST_TICK, day=d), t(*LAST_TICK, day=d)
        while now <= end:
            out.append(now)
            now += timedelta(minutes=CRON_MINUTES)
    return out


def executor_times(days=(23,)) -> list:
    return [x + timedelta(minutes=15) for x in tick_times(days)]


def _q(data, sql, *a) -> list:
    conn = store.open_store(data)
    try:
        return [dict(r) for r in conn.execute(sql, a)]
    finally:
        conn.close()


class Run:
    """One world run. ``trace`` is plain JSON (written by the baseline / target recordings)."""

    def __init__(self, env: dict, *, replies=MAIN_REPLIES, days=(23,), hold_at=None, commitments=None,
                 status_at=(), ruby_blocks_visible=True, work_project_fields=True, boosts=None):
        self.data, self.calq, self.handq = env["data"], env["calq"], env["handq"]
        self.world = World(ruby_blocks_visible=ruby_blocks_visible, work_project_fields=work_project_fields)
        self.model = SilentModel()
        self.tg = RecordingTelegram()
        self.cal_exec = FakeExecutor(self.world, self.calq, "calendar")
        self.hands_exec = FakeExecutor(self.world, self.handq, "hands", log_dir=env.get("hands_log"),
                                       control=self.data)
        self.replies = list(replies)
        self.days = days
        self.hold_at = hold_at
        self.commitments = commitments
        self.status_at = list(status_at)
        self.ticks: list = []
        self.reply_log: list = []
        self.statuses: dict = {}
        self.kinds: dict = {}            # message_id -> send_ledger kind
        self._ledger_seen = 0
        self._msg_seen = 0
        self._user_msg = 950
        self.unanswered_targets: list = []
        self.boosts = [BOOSTS[d] for d in days if d in BOOSTS] if boosts is None else list(boosts)
        self.activation: list = []

    # -- bookkeeping ------------------------------------------------------------------------------------------
    def _map_kinds(self) -> None:
        rows = _q(self.data, "SELECT id, kind FROM send_ledger WHERE id > ? ORDER BY id", self._ledger_seen)
        msgs = self.tg.messages[self._msg_seen:]
        for row, msg in zip(rows, msgs):
            self.kinds[msg["message_id"]] = row["kind"]
        for msg in msgs[len(rows):]:
            self.kinds[msg["message_id"]] = "unledgered"
        if rows:
            self._ledger_seen = rows[-1]["id"]
        self._msg_seen = len(self.tg.messages)

    def messages(self, kind=None) -> list:
        out = [dict(m, kind=self.kinds.get(m["message_id"])) for m in self.tg.messages]
        return [m for m in out if kind is None or m["kind"] == kind]

    def _candidates(self, target: str, now: datetime) -> list | None:
        """Messages a reply target names: ``plan``, ``reset``, ``checkin``, ``<kind>@<ref>`` (that kind naming the
        task's title) or ``about:<ref>`` (any message naming it). None = a literal message id."""
        if target == "plan":
            got = [m for m in self.messages() if m["kind"] == "plan" or "Reply go" in m["text"]]
        elif target in SUPPORT_KINDS:
            got = self.messages(target)
        elif "@" in target:
            kind, ref = target.split("@", 1)
            got = [m for m in self.messages(kind) if TASKS[ref]["title"] in m["text"]]
        elif target.startswith("about:"):
            got = [m for m in self.messages() if TASKS[target[len("about:"):]]["title"] in m["text"]]
        else:
            return None
        return [m for m in got if datetime.fromisoformat(m["at"]) <= now]

    def _target_message(self, target: str, now: datetime) -> dict | None:
        got = self._candidates(target, now)
        return got[0] if got else None

    def _target(self, target: str, now: datetime) -> str | None:
        got = self._candidates(target, now)
        if got is None:
            return target                            # a literal message id (e.g. another assistant's message)
        return got[-1]["message_id"] if got else None

    def _reply(self, at, target, text, sender, chat, reply_to=None) -> None:
        """``target`` anchors the time (and is the replied-to message); ``reply_to`` overrides the replied-to id,
        e.g. a message of another assistant in the same chat that Ruby never sent."""
        from ruby import feedback
        mid = reply_to if reply_to is not None else self._target(target, at)
        self._user_msg += 1
        entry = {"at": at.isoformat(), "target": target, "target_message_id": mid, "text": text, "sender": sender,
                 "chat": chat, "user_message_id": str(self._user_msg), "result": None}
        if mid is not None:
            self.tg.now = at
            conn = store.open_store(self.data)
            try:
                out = feedback.record_text_feedback(conn, home_chat_id=CHAT, chat_id=chat, chat_type="private",
                                                    from_bot=False, reply_to_message_id=mid, text=text, now=at,
                                                    sender_id=sender, allowed_users={USER},
                                                    message_id=str(self._user_msg))
            finally:
                conn.close()
            entry["result"] = json.loads(json.dumps(out, default=str)) if out is not None else None
            self._map_kinds()
            confirm = out.get("confirm") if isinstance(out, dict) else None
            if isinstance(confirm, str) and confirm:   # the plugin sends this back to the user as Ruby's reply
                mid_c = f"reply:{self._user_msg}"
                self.tg.messages.append({"at": at.isoformat(), "message_id": mid_c, "text": confirm})
                self.kinds[mid_c] = "reply_confirm"
                self._msg_seen = len(self.tg.messages)
        self.reply_log.append(entry)

    def _tick(self, now: datetime) -> None:
        clock = FakeClock()
        r = router.Router(dict(ROUTER_CFG), transport=self.model, clock=clock.monotonic, sleep=clock.sleep)
        self.tg.now = now
        rec = tick.run(now=now, collectors=self.world.collectors(), judge_router=r, clock=clock.monotonic,
                       transport=self.tg)
        self._map_kinds()
        self.ticks.append({"at": now.isoformat(), "decision": rec.get("decision"), "reason": rec.get("reason"),
                           "outcome": rec.get("outcome"), "todoist_ok": self.world.source_ok("todoist", now)})

    def _drain(self, now: datetime) -> None:
        self.cal_exec.drain(now)
        self.hands_exec.drain(now)

    def _status(self, now: datetime) -> None:
        from ruby import controls
        self.statuses[now.isoformat()] = json.loads(json.dumps(controls.status(self.data, now), default=str))

    # -- run ------------------------------------------------------------------------------------------------------
    def run(self) -> "Run":
        setup(self.data, commitments=self.commitments)
        events = [(x, 1, "tick", None) for x in tick_times(self.days)]
        events += [(x, 0, "drain", None) for x in executor_times(self.days)]
        events += [(r[0], 2, "reply", r) for r in self.replies if isinstance(r[0], datetime)]
        events += [(x, 3, "status", None) for x in self.status_at]
        if self.hold_at is not None:
            events.append((self.hold_at, -1, "hold", None))
        events += [(b[0], -2, "boost", b) for b in self.boosts]
        relative = [r for r in self.replies if not isinstance(r[0], datetime)]
        heap = [(at, prio, n, kind, arg) for n, (at, prio, kind, arg) in enumerate(events)]
        heapq.heapify(heap)
        seq = len(heap)
        end = tick_times(self.days)[-1] + timedelta(minutes=CRON_MINUTES)
        while heap:
            now, _prio, _n, kind, arg = heapq.heappop(heap)
            self._drain(now)
            if kind == "tick":
                self._tick(now)
            elif kind == "reply":              # executors run on their own :15 / :45 cadence, not inside a reply
                self._reply(*arg)
            elif kind == "status":
                self._status(now)
            elif kind == "hold":
                paths.hold_path(self.data).write_text("hold")
            elif kind == "boost":
                self.activation.append(commit_boost(self.data, *arg))
            for r in list(relative):           # schedule a relative reply once its target message exists
                sent = self._target_message(r[1], end)
                if sent is not None:
                    at = datetime.fromisoformat(sent["at"]) + r[0]
                    if at > now:
                        relative.remove(r)
                        seq += 1
                        heapq.heappush(heap, (at, 2, seq, "reply", (at, *r[1:])))
        self.unanswered_targets = [r[1] for r in relative]   # replies whose target message never appeared
        return self

    # -- trace ----------------------------------------------------------------------------------------------------
    def ledger(self) -> list:
        return _q(self.data, "SELECT id, at, local_date, surface, kind, counted, ref FROM send_ledger ORDER BY id")

    def grants(self) -> list:
        return _q(self.data, "SELECT grant_id, request_id, action_type, queue, issued_at, chat_id, message_id, "
                             "user_id FROM grants_issued ORDER BY id")

    def day_events(self) -> list:
        return _q(self.data, "SELECT kind, ping_kind, ref, at, outcome, reason, message_id, action, status "
                             "FROM day_events ORDER BY id")

    def blocks(self) -> list:
        return _q(self.data, "SELECT block_id, ref, start, end, state, cal FROM day_blocks ORDER BY start")

    def commitments_rows(self) -> list:
        return _q(self.data, "SELECT item_ref, state, due_at, checkin_offer_id FROM commitments ORDER BY id")

    def queue_files_text(self) -> str:
        parts = []
        for root in (self.calq, self.handq):
            for p in sorted(root.rglob("*.json")):
                parts.append(p.read_text(errors="replace"))
        return "\n".join(parts)

    def manifest(self) -> dict:
        """behavior-r2: the comparison manifest = the unchanged ``input_digest`` + this run's boost windows (the only
        harness input outside ``spec()``). A baseline and a target trace are comparable only with equal manifests."""
        return {"input_digest": input_digest(),
                "boosts": [[s.isoformat(), e.isoformat()] for s, e in self.boosts]}

    def trace(self) -> dict:
        man = self.manifest()
        return {"input_digest": input_digest(), "manifest": man,
                "manifest_digest": hashlib.sha256(json.dumps(man, sort_keys=True).encode()).hexdigest(),
                "activation": self.activation, "messages": self.messages(),
                "ticks": self.ticks,
                "replies": self.reply_log, "unanswered_targets": self.unanswered_targets, "ledger": self.ledger(), "grants_issued": self.grants(),
                "calendar_executor": self.cal_exec.journal, "hands_executor": self.hands_exec.journal,
                "ruby_blocks_world": self.world.ruby_blocks,
                "todoist_world_due": {ref: r["due"] for ref, r in self.world.tasks.items()},
                "day_events": self.day_events(), "day_blocks": self.blocks(),
                "commitments": self.commitments_rows(), "statuses": self.statuses,
                "model_calls": {n: self.model.names.count(n) for n in sorted(set(self.model.names))}}


def main(argv=None) -> int:
    """``python tests/max_world.py <empty synthetic dir> <trace.json>``: record the main scenario's trace."""
    argv = list(sys.argv[1:] if argv is None else argv)
    root, out = Path(argv[0]), Path(argv[1])
    root.mkdir(parents=True, exist_ok=True)
    if any(root.iterdir()):
        raise SystemExit(f"refusing non-empty synthetic root {root}")
    env = make_env(root)
    for k in env["unset"]:
        os.environ.pop(k, None)
    os.environ.update(env["env"])
    r = Run(env, status_at=(t(17, 0), t(18, 10))).run()
    out.write_text(json.dumps(r.trace(), indent=1, sort_keys=True, default=str) + "\n")
    print(json.dumps({"input_digest": input_digest(), "manifest_digest": r.trace()["manifest_digest"],
                      "messages": len(r.tg.messages),
                      "ledger_kinds": sorted({x["kind"] for x in r.ledger()})}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

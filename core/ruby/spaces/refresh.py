"""Read-only projections of Ruby's own goals and web research for a Space (docs/design/controls-spaces-v1.md).

:func:`project` answers one question for the Spaces service: what may the named source show right now? The service owns
the per-Space grant and calls this on every ``show`` as well as on ``tick``, so a withdrawn item is gone on the next
read. Nothing is written, sent, scheduled or fetched, and no model is called.

``None`` means "no data": the source is off, or something it depends on could not be verified (workspace or store path,
store version, firewall policy and binding, HOLD or an unreadable STOP, the WORK check, a change during the read). An
empty ``items`` list means the source was read and has nothing to show. A single item that cannot be verified is left
out.

- ``goals``: active goals in a personal or business lane, soonest target date first, while the goals switch is on.
- ``research``: web research for one of those goals, newest first, while research mode is on and allows ``web``. Jobs
  that also read mail or local documents carry no lane, so they are left out, as are jobs without such a goal. A job
  made from a goal offer also needs goal offers on and its own offer still open or answered. A finished job needs its
  result file, and jobs expire like goal offers.

Only a title and a short status leave this module: no reasons, notes, milestones, results, links or error text. As in
``ruby.goals``, the WORK text check covers the most recent tick snapshots; the lane column is the authority.
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from .. import goal_help, goal_offers, goals, planning_firewall, research_mode, research_worker, secrets, store, win_io
from ..collectors import config as collectors_config
from . import policy
from ..stable_read import stable_read

SOURCES = ("goals", "research")
MAX_ITEMS = 50
RUNNING_MAX = timedelta(hours=1)      # a run takes minutes; an older ``running`` row belongs to one that died
RESEARCH_AGE = timedelta(days=goal_offers.EXPIRY_DAYS)
OFFER_STATES = ("accepted", "brief_ready", "result_in")
FOLDER_RE = re.compile(r"(?:of|rj)[0-9a-f]{12}")      # an offer id or a job id


class _Refused(Exception):
    """Nothing may be shown. Never leaves this module."""


def project(data: Path, source: str, now: int) -> dict | None:
    """``{"source", "as_of", "items": [{"title", "status"}]}`` read at ``now`` (Unix seconds), or ``None``."""
    try:
        if source not in SOURCES or type(now) is not int or now <= 0:
            return None
        when = datetime.fromtimestamp(now, timezone.utc)
        if not isinstance(data, Path) or data.resolve(strict=True) != data:
            return None
        gates = _gates(data, source, when)
        with stable_read(data) as conn:
            if conn is None:
                return None
            _check_store(conn, gates[0])
            withheld = _withholder(conn, data, when)
            eligible = _goals(conn, data, withheld)
            items = list(eligible.values()) if source == "goals" else \
                _research(conn, data, when, eligible, withheld, offers=gates[1])
        if _gates(data, source, when) != gates:
            return None
        return {"source": source, "as_of": now, "items": items[:MAX_ITEMS]}
    except Exception:  # noqa: BLE001 — anything unverified shows nothing, and no source text reaches an error
        return None


def _gates(data: Path, source: str, now: datetime) -> tuple:
    """The settings outside the store, checked before the read and compared after it."""
    policy.gate(data, int(now.timestamp()))
    if goals.load_switch(data) != "on":
        raise _Refused
    if source == "research":
        mode = research_mode.load(data)
        if mode["mode"] == "off" or "web" not in mode["sources"]:
            raise _Refused
    return _policy(data), goal_help.load(data)["offers"]


def _policy(data: Path):
    """The firewall policy, or ``None`` without one. Any unsafe or invalid ``collectors.json`` raises."""
    path = collectors_config.path(data)
    if not os.path.lexists(path):
        return None
    if not win_io.is_reg_stat(os.lstat(path)):
        raise _Refused
    with os.fdopen(win_io.open_file(path, os.O_RDONLY), "rb") as f:
        raw = f.read(collectors_config.MAX_SETTINGS + 1)
    return planning_firewall.policy_of(collectors_config.parse(collectors_config.decode(raw)))


def _check_store(conn, policy) -> None:
    if conn.execute("PRAGMA user_version").fetchone()[0] != store.SCHEMA_VERSION:
        raise _Refused
    bound = planning_firewall.read_binding(conn)
    planning_firewall.verify_binding(bound, policy)
    if policy is not None and bound is None:      # the tick has not tied this store to the policy yet
        raise _Refused


def _withholder(conn, data: Path, now: datetime):
    """``goals.check_work_text`` plus the secret rule. ``goals.work_phrases`` skips snapshots it cannot read; here one
    unreadable snapshot refuses the whole read. One row per query keeps each reply under the observer's limit."""
    ctx = goals.Ctx(conn=conn, data=data, now=now, actor="controls", writable=False, tz=ZoneInfo("UTC"))
    ticks = conn.execute("SELECT tick_id FROM tick_snapshots ORDER BY captured_at DESC LIMIT ?", (ctx.scan,)).fetchall()
    phrases = set()
    for (tick,) in ticks:
        row = conn.execute("SELECT records FROM tick_snapshots WHERE tick_id = ?", (tick,)).fetchone()
        records = json.loads(row[0])
        if not isinstance(records, list) or not all(isinstance(r, dict) for r in records):
            raise _Refused
        for text in (r.get(k) for r in records if goals._protected(r) for k in goals.WORK_FIELDS):
            if isinstance(text, str):
                phrases |= {goals._norm(text), goals._norm(goals._strip_prefixes(text))}
    ctx._phrases = sorted(p for p in phrases if len(p) >= goals.WORK_PHRASE_MIN)

    def withheld(text: str) -> bool:
        if secrets.contains(text):
            return True
        try:
            goals.check_work_text(ctx, text)
        except goals.GoalError:
            return True
        return False
    return withheld


def _goals(conn, data: Path, withheld) -> dict:
    """Goal id -> item, for every goal that may be shown."""
    if not goals.present(conn):
        return {}
    kept = {}
    for g in conn.execute("SELECT id, slug, parent_id, title, target_date, momentum, lane FROM goals "
                          "WHERE status = 'active' AND kind = 'goal' ORDER BY target_date IS NULL, target_date, id"):
        try:
            if g["lane"] not in goals.LANES or goals.v_title(g["title"]) != g["title"] or withheld(g["title"]):
                continue
            page = goals._read_small(goals.notes_file(data, g["slug"])) or ""
            if any(lane and lane not in goals.LANES for lane in goals._page_keys(page).get("lane", ())):
                continue
            due = goals.v_date(g["target_date"])
            status = "active" if goals.v_momentum(g["momentum"]) == "unknown" else g["momentum"].replace("_", " ")
        except (goals.GoalError, OSError):
            continue
        kept[g["id"]] = g["parent_id"], {"title": g["title"], "status": status + (f", by {due}" if due else "")}
    return {i: item for i, (parent, item) in kept.items() if parent is None or parent in kept}


def _research(conn, data: Path, now: datetime, eligible: dict, withheld, *, offers: bool) -> list[dict]:
    if not _has(conn, research_worker.TABLE):
        return []
    linked = {}
    if offers and _has(conn, goal_offers.TABLE):
        linked = {o["id"]: o for o in conn.execute("SELECT id, goal_id, state, task FROM goal_offers")}
    items = []
    for j in conn.execute("SELECT id, offer_id, goal_id, topic, sources, state, local_day, created_at, started_at, "
                          "finished_at FROM research_jobs WHERE state IN ('queued','running','completed') "
                          "ORDER BY created_at DESC, id"):
        try:
            title, folder = j["topic"], j["id"]
            if j["goal_id"] not in eligible or json.loads(j["sources"]) != ["web"]:
                continue
            if j["offer_id"] is not None:
                o = linked.get(j["offer_id"])
                if o is None or o["goal_id"] != j["goal_id"] or o["state"] not in OFFER_STATES:
                    continue
                title, folder = o["task"], j["offer_id"]      # the topic also holds the goal's title at that time
            title = goals.v_text(title)
            if research_worker.screen_topic(title) or withheld(title):
                continue
            at, limit, status = {
                "queued": (j["created_at"], RESEARCH_AGE, "queued"),
                "running": (j["started_at"], RUNNING_MAX, "running"),
                "completed": (j["finished_at"], RESEARCH_AGE, f"completed {goals.v_date(j['local_day'])}")}[j["state"]]
            if not timedelta(0) <= now - store.parse_iso(at) < limit:
                continue
            if j["state"] == "completed" and not _result(data, folder):
                continue
        except (goals.GoalError, OSError, TypeError, ValueError):
            continue
        items.append({"title": title, "status": status})
    return items


def _has(conn, table: str) -> bool:
    return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone())


def _result(data: Path, folder: str) -> bool:
    """The job's result file is still where the worker put it, with no link on the way. Never opened."""
    root = data / research_worker.HANDOFFS
    if not FOLDER_RE.fullmatch(folder) or not all(win_io.is_dir_stat(os.lstat(p)) for p in (root, root / folder)):
        return False
    st = os.lstat(root / folder / research_worker.CSV_NAME)
    return win_io.is_reg_stat(st) and st.st_nlink == 1

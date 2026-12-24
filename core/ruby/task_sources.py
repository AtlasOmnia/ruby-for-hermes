"""Provider-neutral, read-only task sources (``ruby-task-sources/v1``): normalize one reviewed adapter's answer and
feed Ruby's planning ledger (:mod:`ruby.planning_dates`) without pretending the provider is Todoist.

The host (never configuration) supplies three things, all reviewed:

* a :class:`ruby.provider_choices.Adapter` resolved for ``tasks`` / ``read`` (the collector,
  :mod:`ruby.collectors.task_adapter`, calls ``provider_choices.resolve``);
* a :class:`TaskMapping`: plain data that says where the items, the completeness flag and each portable field sit in
  that adapter's answer. Values are JSON scalars and tuples only; nothing in it is called, imported or evaluated;
* the exact profile account and an explicit ``read(binding, arguments, *, account, timeout) -> dict`` callable.

Normalization (:func:`normalize`) fails closed on the whole answer: no completeness flag with the reviewed value, more
than :data:`MAX_ITEMS` items, a missing / duplicate / malformed id, an empty title, a naive or unreadable due, a
completion value outside the reviewed open / completed values, an unmapped priority, or an account echo that is not the
exact account. Due is either date-only (``YYYY-MM-DD``) or an aware ISO time. Priority uses Ruby's record labels
``p1`` (highest) .. ``p4``. Lane is the reviewed source lane, or a reviewed per-item lane map whose unmapped values fall
to the strictest lane (``work``); a WORK-lane record carries no priority.

Refs: ``task_<16 hex>:<item id>`` where the prefix is a digest of (adapter alias, exact account), so two providers, or
two accounts, never share a ref or vouch for each other's absence; the prefix is also the record and coverage
``source``, which is what :func:`ruby.snapshot.ok_ref_prefixes` (and so :func:`ruby.commitments.observe`) already
uses. No record carries a hands fingerprint (``fp``) or a ``todoist`` source / ref, so no Todoist write path
(``actions.check``, ``reschedule``, day-plan hands) accepts one, and ``planning_dates.observe`` (Todoist / Reminders /
calendar / bills only) can neither create nor close their ledger items.

Planning (:func:`sync`): one complete, OK answer upserts its dated open items as ``owner`` / ``task`` ledger items
(titles only while due within ``planning_dates.TITLE_DAYS``, protected records keep none) and closes, as ``gone``, the
items whose every live link left this exact source (an owner-told link keeps an item open, as for collectors). A
failed or partial answer records source health only and changes no item. A validated window updates only returned
tasks and never infers absence. Nothing here sends, writes to a provider,
calls a model or reads the network.

Snapshot wiring (W5): the host builds one :class:`TaskBinding` (:func:`bind`) and passes it as
``snapshot.build(cfg, now, task_binding=...)``; the snapshot runs the collector beside the other independent sources
and keeps the task coverage marks (``task_contract`` / ``complete``). :func:`sync_snapshot` then feeds that snapshot's
task sources to :func:`sync` (call it next to ``planning_policy.fresh_snapshot``). Reviewed catalog entry for an
existing public Hermes tool: :data:`HERMES_KANBAN_ADAPTER` / :data:`HERMES_KANBAN_LIST` (``kanban_list``).
"""
from __future__ import annotations

import hashlib
import math
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from . import planning_dates, provider_choices, store, validate
from .collectors import base
from .schedule import to_local, to_utc

CONTRACT = "ruby-task-sources/v1"
MAX_ITEMS = 200
MAX_PATH = 4
PRIORITIES = ("p1", "p2", "p3", "p4")
PREFIX_RE = re.compile(r"task_[0-9a-f]{16}")
ID_RE = re.compile(r"[A-Za-z0-9_.-]{1,64}", re.ASCII)
_FIELD = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,39}", re.ASCII)
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}", re.ASCII)
_SCALARS = (str, int, bool, type(None))


class SourceError(ValueError):
    """A refused answer or declaration, with a short content-free code."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _scalar(v) -> bool:
    return isinstance(v, _SCALARS) and not (isinstance(v, str) and len(v) > 80)


def _typed(v) -> tuple:
    """Type-exact identity: ``True`` and ``1`` are different provider values."""
    return (type(v).__name__, v)


def _path(p) -> bool:
    return isinstance(p, tuple) and 1 <= len(p) <= MAX_PATH and all(isinstance(x, str) and _FIELD.fullmatch(x)
                                                                       for x in p)


def _pairs(m, value_ok) -> bool:
    return (isinstance(m, tuple) and len(m) <= 32 and all(isinstance(x, tuple) and len(x) == 2 and _scalar(x[0])
                                                          and x[0] is not None and value_ok(x[1]) for x in m)
            and len({_typed(k) for k, _ in m}) == len(m))


@dataclass(frozen=True)
class TaskMapping:
    """A reviewed, declarative description of one adapter's read answer (host code, never user configuration).

    ``complete`` / ``complete_value``: the answer's own completeness flag and the exact value meaning "every item of
    this read is here" (e.g. ``("complete",), True`` or ``("page", "more"), False``). ``completed_values`` /
    ``open_values``: the exact completion field values. ``priority_map``: provider value -> ``p1``..``p4`` pairs.
    ``lane_field`` + ``lane_map``: an optional per-item lane; else every item gets ``lane``.
    """
    binding: str
    items: tuple
    complete: tuple
    complete_value: object
    item_id: str
    title: str
    completed: str
    completed_values: frozenset
    open_values: frozenset
    lane: str
    due: str | None = None
    priority: str | None = None
    priority_map: tuple = ()
    lane_field: str | None = None
    lane_map: tuple = ()
    arguments: tuple = ()
    account_echo: tuple | None = None
    windowed: bool = False  # validated query window; absence is not evidence of completion

    def __post_init__(self):
        fields = (self.item_id, self.title, self.completed)
        optional = (self.due, self.priority, self.lane_field)
        done, todo = self.completed_values, self.open_values
        if (not isinstance(self.binding, str) or not self.binding or len(self.binding) > 120
                or not _path(self.items) or not _path(self.complete) or not _scalar(self.complete_value)
                or self.complete_value is None
                or not all(isinstance(f, str) and _FIELD.fullmatch(f) for f in fields)
                or not all(f is None or (isinstance(f, str) and _FIELD.fullmatch(f)) for f in optional)
                or not isinstance(done, frozenset) or not isinstance(todo, frozenset) or not done or not todo
                or not all(_scalar(v) for v in done | todo)
                or {_typed(v) for v in done} & {_typed(v) for v in todo}
                or type(self.windowed) is not bool or self.lane not in base.LANES
                or not _pairs(self.priority_map, lambda v: v in PRIORITIES)
                or not _pairs(self.lane_map, lambda v: v in base.LANES)
                or bool(self.priority_map) != (self.priority is not None)
                or bool(self.lane_map) != (self.lane_field is not None)
                or not _pairs(self.arguments, _scalar) or not all(isinstance(k, str) and _FIELD.fullmatch(k)
                                                                  for k, _ in self.arguments)
                or not (self.account_echo is None or _path(self.account_echo))):
            raise SourceError("invalid_mapping")


# Reviewed against the public Hermes source (NousResearch/hermes-agent ``tools/kanban_tools.py`` ``_handle_list`` and
# ``tools/kanban_tools_schemas.py`` ``KANBAN_LIST_SCHEMA``): ``{"tasks": [{"id", "title", "status", "priority", ...}],
# "truncated": bool, ...}``; ids ``t_<8 hex>``; statuses = the default workflow columns. The tool has no due date and
# its integer priority is open-ended, so neither is mapped (items stay undated: snapshot + commitments, no ledger item).
# Archived cards are not listed (``include_archived`` false), so archiving reads as "left the source". A custom
# workflow column is an unreviewed completion value and fails the whole answer closed. Lane: the strictest, ``work``
# (a host may review another lane with ``dataclasses.replace``). The host ``read`` returns the tool's JSON as a dict.
HERMES_KANBAN_KEY = "hermes_kanban"
HERMES_KANBAN_LIST = TaskMapping(
    binding="kanban_list", items=("tasks",), complete=("truncated",), complete_value=False, item_id="id",
    title="title", completed="status", completed_values=frozenset({"done"}),
    open_values=frozenset({"triage", "todo", "scheduled", "ready", "running", "blocked", "review"}), lane="work",
    arguments=(("include_archived", False), ("limit", MAX_ITEMS)))
HERMES_KANBAN_ADAPTER = provider_choices.Adapter("tasks", HERMES_KANBAN_KEY, HERMES_KANBAN_LIST.binding,
                                                 frozenset({"read"}))


@dataclass(frozen=True)
class TaskBinding:
    """One host-selected task source for ``snapshot.build(..., task_binding=...)``; build it with :func:`bind`.

    ``adapter``: the selected alias; ``account``: the exact profile account (only ever passed to ``read`` as
    ``account``; records and coverage carry a digest); ``inventory``: this profile's current
    ``provider_choices.discover`` result (resolved again on every build, so a revoked tool reads nothing);
    ``mapping``: the reviewed :class:`TaskMapping` of that adapter; ``read``: the host reader. Nothing is resolved,
    read or selected here and there is no default reader."""
    adapter: str
    account: str = field(repr=False)
    inventory: dict = field(repr=False)
    mapping: TaskMapping
    read: object = field(repr=False)
    timeout_s: float = 20.0

    def __post_init__(self):
        t = self.timeout_s
        if (not isinstance(self.adapter, str) or not self.adapter or not isinstance(self.account, str)
                or not self.account.strip() or len(self.account) > 200 or not isinstance(self.inventory, dict)
                or not isinstance(self.mapping, TaskMapping) or not callable(self.read)
                or isinstance(t, bool) or not isinstance(t, (int, float)) or not math.isfinite(t) or not 0 < t <= 120):
            raise SourceError("invalid_binding")

    @property
    def label(self) -> str:
        return source_label(self.adapter, self.account)

    def section(self) -> dict:
        """The collector config (``ruby.collectors.task_adapter.collect``) of this binding."""
        return {"adapter": self.adapter, "account": self.account, "timeout_s": float(self.timeout_s)}


def capabilities(mapping: TaskMapping):
    """#37: what a reviewed mapping lets Ruby rely on (``ruby.task_contract.TaskCapabilities``). Every mapping meets
    the minimum: ids are required and unique, titles required, a lane per item, and the answer's own completeness
    flag tells "no tasks" from "couldn't read". Only an unwindowed mapping returns the whole open set. Nothing here
    can change a date: these lists are read-only."""
    from .task_contract import TaskCapabilities
    if not isinstance(mapping, TaskMapping):
        return TaskCapabilities()
    return TaskCapabilities(read_open=True, stable_ids=True, titles=True, privacy=True, read_outcome=True,
                            due_dates=mapping.due is not None, priorities=mapping.priority is not None,
                            complete_open_set=not mapping.windowed)


def bind(*, adapter: str, account: str, inventory: dict, mapping: TaskMapping, read, timeout_s: float = 20.0
         ) -> TaskBinding:
    return TaskBinding(adapter=adapter, account=account, inventory=inventory, mapping=mapping, read=read,
                       timeout_s=timeout_s)


def _digest(*parts: str) -> str:
    return hashlib.sha256("\0".join((CONTRACT, *parts)).encode()).hexdigest()


def source_label(key: str, account: str) -> str:
    """The record / coverage source and ref prefix of one (adapter alias, exact account)."""
    if not isinstance(key, str) or not key or not isinstance(account, str) or not account.strip():
        raise SourceError("bad_account")
    return "task_" + _digest("source", key, account)[:16]


def account_ref(account: str) -> str:
    """A short digest of the exact account (records never carry the account itself)."""
    return _digest("account", account)[:12]


def _get(doc, path):
    cur = doc
    for name in path:
        if not isinstance(cur, dict) or name not in cur:
            raise SourceError("bad_result")
        cur = cur[name]
    return cur


def _same(a, b) -> bool:
    return _typed(a) == _typed(b)


def _title(raw) -> str:
    if not isinstance(raw, str):
        raise SourceError("bad_result")
    t = unicodedata.normalize("NFC", raw)
    t = "".join(" " if unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp", "Co", "Cs") else c for c in t)
    t = base.clip(t)
    if not t:
        raise SourceError("bad_result")
    return t


def _due(raw):
    """-> (date | aware datetime | None, has_time)."""
    if raw is None:
        return None, False
    if not isinstance(raw, str) or not 10 <= len(raw) <= 40:
        raise SourceError("bad_result")
    try:
        if _DATE.fullmatch(raw):
            return date.fromisoformat(raw), False
        dt = datetime.fromisoformat(raw[:-1] + "+00:00" if raw.endswith("Z") else raw)
    except ValueError:
        raise SourceError("bad_result") from None
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise SourceError("naive_due")
    return dt, True


def _item_id(raw) -> str:
    if isinstance(raw, bool) or not isinstance(raw, (str, int)):
        raise SourceError("bad_result")
    tid = str(raw)
    if not ID_RE.fullmatch(tid):
        raise SourceError("bad_result")
    return tid


def normalize(doc, mapping: TaskMapping, *, key: str, account: str, now: datetime) -> list[dict]:
    """One adapter answer -> lane-tagged open task records (soonest first), or a content-free :class:`SourceError`.
    Completed items are dropped (their absence is the completion :func:`sync` sees)."""
    if not isinstance(mapping, TaskMapping):
        raise SourceError("invalid_mapping")
    if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
        raise SourceError("naive_now")
    if not isinstance(doc, dict):
        raise SourceError("bad_result")
    if mapping.account_echo is not None and not _same(_get(doc, mapping.account_echo), account):
        raise SourceError("account_mismatch")
    flag = _get(doc, mapping.complete)
    if not _same(flag, mapping.complete_value):
        raise SourceError("incomplete")
    items = _get(doc, mapping.items)
    if not isinstance(items, list):
        raise SourceError("bad_result")
    if len(items) > MAX_ITEMS:
        raise SourceError("too_many")
    prefix, acct = source_label(key, account), account_ref(account)
    done = {_typed(v) for v in mapping.completed_values}
    todo = {_typed(v) for v in mapping.open_values}
    prio = {_typed(k): v for k, v in mapping.priority_map}
    lanes = {_typed(k): v for k, v in mapping.lane_map}
    fetched, today = base.stamp(now), to_local(now).date()
    out, ids = [], set()
    for it in items:
        if not isinstance(it, dict):
            raise SourceError("bad_result")
        tid = _item_id(it.get(mapping.item_id))
        if tid in ids:
            raise SourceError("duplicate_item")
        ids.add(tid)
        state = it.get(mapping.completed)
        if not _scalar(state) or _typed(state) not in done | todo:
            raise SourceError("bad_completion")
        title = _title(it.get(mapping.title))
        value, has_time = _due(it.get(mapping.due) if mapping.due else None)
        p = it.get(mapping.priority) if mapping.priority else None
        if p is not None and (not _scalar(p) or _typed(p) not in prio):
            raise SourceError("bad_priority")
        lane = mapping.lane
        if mapping.lane_field:
            lv = it.get(mapping.lane_field)
            lane = lanes.get(_typed(lv), base.STRICT_LANE) if _scalar(lv) else base.STRICT_LANE
        if _typed(state) in done:
            continue
        if value is None:
            due, overdue = None, False
        elif has_time:
            due, overdue = base.local_iso(value), to_utc(value) < to_utc(now)
        else:
            due, overdue = value.isoformat(), value < today
        fields = {"title": title, "due": due, "due_has_time": has_time, "overdue": overdue, "provider": key,
                  "account_ref": acct, "item_id": tid, "task_contract": CONTRACT}
        if lane != "work":
            fields["priority"] = None if p is None else prio[_typed(p)]
        out.append(base.record(lane, prefix, f"{prefix}:{tid}", fetched, **fields))
    out.sort(key=lambda r: (r["due"] is None, r["due"] or "", r["ref"]))
    return out


def coverage(label: str, ok: bool, error: str | None, n: int) -> dict:
    return {**base.coverage(label, ok, error, n), "task_contract": CONTRACT, "complete": bool(ok)}


# ---------------------------------------------------------------- planning ledger


def _usable(cov) -> bool:
    return cov.get("ok") is True and (cov.get("complete") is True or cov.get("windowed") is True)


def _check(result) -> tuple[str, list, dict]:
    records, cov = (result.records, result.coverage) if isinstance(result, base.Result) else (None, None)
    if not isinstance(cov, dict) or cov.get("task_contract") != CONTRACT or not isinstance(cov.get("source"), str) \
            or not PREFIX_RE.fullmatch(cov["source"]) or not isinstance(records, list):
        raise SourceError("not_a_task_source")
    label = cov["source"]
    if not _usable(cov):
        if records:
            raise SourceError("not_a_task_source")
        return label, [], cov
    for r in records:
        if not isinstance(r, dict) or r.get("source") != label or r.get("task_contract") != CONTRACT \
                or not isinstance(r.get("ref"), str) or not r["ref"].startswith(label + ":") \
                or r.get("lane") not in planning_dates.LANES:
            raise SourceError("not_a_task_source")
    if len(records) > MAX_ITEMS or len({r["ref"] for r in records}) != len(records) or int(cov.get("n", -1)) != len(records):
        raise SourceError("not_a_task_source")
    return label, records, cov


def sync(conn, result, now) -> dict:
    """Feed one :func:`ruby.collectors.task_adapter.collect` result into the planning ledger. Codes and counts only.
    A failed / partial result records the source's health and changes no item."""
    now = planning_dates._now(now)
    label, records, cov = _check(result)
    counts = {"new": 0, "rescheduled": 0, "reopened": 0, "closed": 0, "seen": 0, "undated": 0}
    title_until = (to_local(now).date() + timedelta(days=planning_dates.TITLE_DAYS)).isoformat()
    with planning_dates._sp(conn):
        at = store.iso(now)
        if not _usable(cov):
            conn.execute("INSERT INTO planning_dates_sources(source, last_fail_at, last_error) VALUES (?,?,?) "
                         "ON CONFLICT(source) DO UPDATE SET last_fail_at = excluded.last_fail_at, "
                         "last_error = excluded.last_error", (label, at, planning_dates._code(cov.get("error"))))
            counts["skipped"] = 1
            return counts
        conn.execute("INSERT INTO planning_dates_sources(source, last_ok_at) VALUES (?, ?) ON CONFLICT(source) "
                     "DO UPDATE SET last_ok_at = excluded.last_ok_at", (label, at))
        present = set()
        for r in records:
            present.add(r["ref"])
            due = planning_dates._parse_due(r.get("due"), strict=False) if r.get("due") else None
            if due is None:
                counts["undated"] += 1
                continue
            title = None if due[0] > title_until else planning_dates._title(r.get("title"))
            spec = planning_dates._spec(kind="task", owner="owner", lane=r["lane"], title=title,
                                        protected=validate.template_only(r), remind=True, surface="tasks", due=due)
            spec["collected"] = True
            item_id = planning_dates._upsert(conn, r["ref"], label, spec, now, counts)
            if title is None:   # a far or protected item keeps no title (the source gives it again when near)
                conn.execute("UPDATE planning_dates_items SET title = NULL WHERE id = ? AND NOT EXISTS (SELECT 1 FROM "
                             "planning_dates_links WHERE item_id = ? AND source != ?)", (item_id, item_id, label))
            counts["seen"] += 1
        if cov.get("complete") is not True or cov.get("windowed") is True:
            # A validated window supplies positive evidence only. Never mark unseen links gone.
            return counts
        touched = set()
        for ln in conn.execute("SELECT l.ref, l.item_id FROM planning_dates_links l JOIN planning_dates_items i ON "
                               "i.id = l.item_id WHERE l.source = ? AND l.gone_at IS NULL AND l.last_seen IS NOT NULL "
                               "AND i.state = 'open'", (label,)).fetchall():
            if ln["ref"] not in present:
                conn.execute("UPDATE planning_dates_links SET gone_at = ? WHERE ref = ?", (at, ln["ref"]))
                touched.add(ln["item_id"])
        for item_id in sorted(touched):
            left = conn.execute("SELECT count(*) FROM planning_dates_links WHERE item_id = ? AND gone_at IS NULL AND "
                                "last_seen IS NOT NULL", (item_id,)).fetchone()[0]
            told = conn.execute("SELECT 1 FROM planning_dates_links WHERE item_id = ? AND source = 'told' LIMIT 1",
                                (item_id,)).fetchone()
            if left == 0 and not told:
                planning_dates._close(conn, item_id, "done", "gone", now)
                counts["closed"] += 1
        counts.update(planning_dates._prune(conn, now))
    return counts


def sync_snapshot(conn, snap, now) -> dict:
    """Feed every task source of one ``snapshot.build(..., task_binding=...)`` result to :func:`sync`.
    -> ``{source: counts}`` (``{"error": code}`` for a source that was refused). Never raises; ``{}`` when the snapshot
    has no task source (legacy). Each source runs in its own SAVEPOINT."""
    out = {}
    cov = snap.get("coverage") if isinstance(snap, dict) else None
    for c in cov if isinstance(cov, list) else ():
        if not isinstance(c, dict) or c.get("task_contract") != CONTRACT:
            continue
        label = str(c.get("source"))
        recs = [r for r in snap.get("records") or () if isinstance(r, dict) and r.get("source") == label]
        try:
            out[label] = sync(conn, base.Result(recs, dict(c)), now)
        except SourceError as exc:
            out[label] = {"error": exc.code}
        except Exception as exc:  # noqa: BLE001 — bookkeeping never breaks a tick; class name only
            out[label] = {"error": base.error_code(exc)}
    return out

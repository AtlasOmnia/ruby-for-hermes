"""Goals, Slice 1 (docs/design/goals-ideas-v1.md §4 row 1, Appendix B; plan docs/design/goals-slice1-plan.md).

Ruby's store holds the goal record (title, category, status, why, target date, momentum, lane, one level of
subgoals), its milestones and its dated progress log. ``<workspace>/goals/<slug>/GOAL.md`` is the user-editable notes
page (decision 8): Ruby creates it from a fixed template, only ever appends dated ``told`` / ``inferred`` lines under
"Setup notes", and keeps its sha; a different sha on a later touch is an outside edit, logged once as a
``notes_outside_edit`` event (text-free: shas and a length).

Tables are created lazily inside the first write transaction (the ``handling`` / ``prep_needs`` precedent): the store's
``user_version`` stays 24, older code ignores them, and nothing creates them while ``controls/goals.json`` is absent or
``off``. Reads never write anything except the outside-edit event, and only while the switch is on.

Rules enforced here (fixed refusal codes, :class:`GoalError`):
- the validator (lengths, the fixed category list, dates, slugs, one subgoal level);
- no WORK in v1 (decision 14): a ``work`` lane is refused; an entry ref must resolve in a recent tick snapshot to a
  personal / business record; no Ruby-written text may carry the title / subject of a WORK-lane record from recent
  snapshots;
- told vs inferred: progress entries and note lines carry one; the chat entry needs ``told`` for every structural
  change (create, update, milestones, complete, delete), so Ruby may infer progress but never a goal change or a done;
- complete is refused while subgoals are open; delete marks the goal and its subgoals ``deleted`` in one transaction;
- a slug is never all digits, so ``--goal 12`` always means id 12;
- GOAL.md work (create's page claim, note's read-append-write, the outside-edit check) runs under the store's write lock
  (``BEGIN IMMEDIATE``) together with the rows, so concurrent calls serialise and a reported success is on the page.

The WORK text check is a tripwire, not a wall: it catches the full normalised title / subject / place (also without
"Re:" / "Fwd:" markers) of protected records (WORK lane, no lane, ``local_only``, ``pointer_only``) in the latest
``SNAPSHOT_SCAN`` tick snapshots. Titles under ``WORK_PHRASE_MIN`` characters, partial titles, older items and WORK note
titles (never stored in snapshots) are not caught, and with no snapshots at all it checks nothing.

Imports nothing that sends, schedules or calls a model.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import stat
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

from . import store, win_io
from .handling import REF_RE, known_ref
from .schedule import to_utc

SCHEMA_ID = "ruby-goals/v1"
SWITCH_DIR, SWITCH_FILE = "controls", "goals.json"
SWITCH_MAX_BYTES = 4096
MODES = ("on", "off")

CATEGORIES = ("health", "finance", "relationships", "career", "interests", "productivity", "other")
STATUSES = ("active", "completed", "deleted")
KINDS = ("goal", "tracking")             # Slice 1 creates ``goal`` only; ``tracking`` is Slice 5
MOMENTUM = ("on_track", "at_risk", "behind", "unknown")
LANES = ("personal", "business")            # ``work`` is refused before SQL (decision 14)
CLOSED_BY = ("user", "ruby_confirmed")
SOURCES = ("chat", "job_reply", "controls", "import")
PROVENANCE = ("told", "inferred")
ACTORS = ("chat", "controls", "import")
EVENT_KINDS = ("created", "updated", "completed", "deleted", "milestone_added", "milestone_done", "note_added",
               "notes_outside_edit", "imported")
LIST_STATUSES = {"active": ("active",), "completed": ("completed",), "all": ("active", "completed")}

TITLE_MAX, WHY_MAX, MILESTONE_MAX, TEXT_MAX, NOTES_MAX = 120, 500, 160, 400, 8000
SLUG_MAX = 48
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,47}$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
GOALS_DIR, NOTES_NAME, LOG_NAME = "goals", "GOAL.md", "log.md"
IMPORT_MAX_BYTES = 65536
WORK_PHRASE_MIN = 8                       # normalised characters; shorter titles would refuse ordinary words
WORK_FIELDS = ("title", "subject", "summary", "location", "place")
SNAPSHOT_SCAN = 48                       # the most recent tick snapshots (one day of ticks) for refs and WORK phrases
SHOW_ENTRIES = 20
SHOW_NOTES_MAX = 8000                    # characters of GOAL.md that ``show`` returns (the rest is reported, not sent)
# Leading reply / forward markers and bracket tags a mail client puts before a subject ("Re: Fwd: ", "RE[2]: ",
# "[EXTERNAL] "): a WORK subject also counts without them.
_SUBJECT_PREFIX = re.compile(r"^\s*(?:(?:re|fw|fwd|aw|wg|sv|vs|tr|rv|r|antw|ref)\s*(?:\[\d+\]|\(\d+\))?\s*[:\uff1a]"
                             r"|\[[^\]\n]{1,24}\])\s*", re.I)

DDL = """
CREATE TABLE IF NOT EXISTS goals (
    id INTEGER PRIMARY KEY,
    slug TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL DEFAULT 'goal' CHECK (kind IN ('goal','tracking')),
    parent_id INTEGER REFERENCES goals(id),
    title TEXT NOT NULL CHECK (length(title) BETWEEN 1 AND 120),
    category TEXT NOT NULL CHECK (category IN ('health','finance','relationships','career','interests',
                                               'productivity','other')),
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','completed','deleted')),
    why TEXT CHECK (why IS NULL OR length(why) <= 500),
    target_date TEXT,
    momentum TEXT NOT NULL DEFAULT 'unknown' CHECK (momentum IN ('on_track','at_risk','behind','unknown')),
    lane TEXT NOT NULL DEFAULT 'personal' CHECK (lane IN ('personal','business')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    closed_at TEXT,
    closed_by TEXT CHECK (closed_by IS NULL OR closed_by IN ('user','ruby_confirmed')),
    notes_sha TEXT
);
CREATE INDEX IF NOT EXISTS goals_parent ON goals(parent_id);
CREATE TABLE IF NOT EXISTS goal_milestones (
    id INTEGER PRIMARY KEY,
    goal_id INTEGER NOT NULL REFERENCES goals(id),
    title TEXT NOT NULL CHECK (length(title) BETWEEN 1 AND 160),
    due TEXT,
    done_at TEXT,
    done_source TEXT CHECK (done_source IS NULL OR done_source IN ('user')),
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS goal_milestones_goal ON goal_milestones(goal_id);
CREATE TABLE IF NOT EXISTS goal_entries (
    id INTEGER PRIMARY KEY,
    goal_id INTEGER NOT NULL REFERENCES goals(id),
    at TEXT NOT NULL,
    source TEXT NOT NULL CHECK (source IN ('chat','job_reply','controls','import')),
    provenance TEXT NOT NULL CHECK (provenance IN ('told','inferred')),
    text TEXT NOT NULL CHECK (length(text) BETWEEN 1 AND 400),
    ref TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS goal_entries_goal ON goal_entries(goal_id, at);
CREATE TABLE IF NOT EXISTS goal_events (
    id INTEGER PRIMARY KEY,
    goal_id INTEGER NOT NULL REFERENCES goals(id),
    at TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('created','updated','completed','deleted','milestone_added',
                                       'milestone_done','note_added','notes_outside_edit','imported')),
    actor TEXT NOT NULL CHECK (actor IN ('chat','controls','import')),
    provenance TEXT CHECK (provenance IS NULL OR provenance IN ('told','inferred')),
    detail TEXT
);
CREATE INDEX IF NOT EXISTS goal_events_goal ON goal_events(goal_id, at)
"""
TABLES = ("goals", "goal_milestones", "goal_entries", "goal_events")


class GoalError(ValueError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


# ---------------------------------------------------------------- switch

def switch_path(data: Path) -> Path:
    return Path(data) / SWITCH_DIR / SWITCH_FILE


def load_switch(data: Path) -> str:
    """``on`` / ``off`` (absent = ``off``). A symlink, non-regular, oversize, unreadable or invalid file is refused
    (``goals_config``), never read as either mode."""
    p = switch_path(data)
    try:
        st = os.lstat(p)
    except FileNotFoundError:
        return "off"
    except OSError:
        raise GoalError("goals_config") from None
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode) or os.path.islink(p.parent) \
            or st.st_size > SWITCH_MAX_BYTES:
        raise GoalError("goals_config")
    try:
        doc = json.loads(p.read_text())
    except (OSError, ValueError):
        raise GoalError("goals_config") from None
    if not isinstance(doc, dict) or doc.get("schema") != SCHEMA_ID or set(doc) - {"schema", "mode"} \
            or doc.get("mode", "off") not in MODES:
        raise GoalError("goals_config")
    return doc.get("mode", "off")


# ---------------------------------------------------------------- context, transactions

@dataclass
class Ctx:
    conn: sqlite3.Connection
    data: Path
    now: datetime
    actor: str                     # chat (ruby_goals.py) | controls (the human operator: rubyctl now, Controls later)
    writable: bool                 # the switch is on
    tz: ZoneInfo
    _phrases: list | None = field(default=None, repr=False)
    scan: int = SNAPSHOT_SCAN      # how many recent snapshots WORK phrases come from (-1 = every stored one)

    @property
    def at(self) -> str:
        return store.iso(to_utc(self.now))

    @property
    def source(self) -> str:
        return "chat" if self.actor == "chat" else "controls"


def present(conn) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'goals'").fetchone() is not None


@contextmanager
def _tx(conn):
    conn.execute("BEGIN IMMEDIATE")
    try:
        for stmt in DDL.split(";"):
            if stmt.strip():
                conn.execute(stmt)
        yield
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def _event(ctx: Ctx, goal_id: int, kind: str, *, provenance: str | None = None, detail: dict | None = None,
           actor: str | None = None) -> None:
    ctx.conn.execute("INSERT INTO goal_events(goal_id, at, kind, actor, provenance, detail) VALUES (?,?,?,?,?,?)",
                     (goal_id, ctx.at, kind, actor or ctx.actor, provenance,
                      json.dumps(detail, sort_keys=True) if detail is not None else None))


# ---------------------------------------------------------------- validator

def _norm(text: str) -> str:
    return " ".join(re.sub(r"[\W_]+", " ", str(text).lower()).split())


def v_title(v) -> str:
    s = "" if v is None else str(v)
    if any(ord(c) < 32 or ord(c) == 127 for c in s) or not s.strip():
        raise GoalError("bad_title")
    s = " ".join(s.split())
    if len(s) > TITLE_MAX:
        raise GoalError("title_too_long")
    return s


def v_category(v) -> str:
    s = str(v or "").strip().lower()
    if s not in CATEGORIES:
        raise GoalError("bad_category")
    return s


def _ctrl(s: str) -> bool:
    """A control character left after whitespace is collapsed (ESC, BEL, C1 ...): never stored or printed."""
    return any(ord(c) < 32 or 127 <= ord(c) < 160 for c in s)


def v_why(v) -> str | None:
    if v is None:
        return None
    s = " ".join(str(v).split())
    if _ctrl(s):
        raise GoalError("bad_why")
    if len(s) > WHY_MAX:
        raise GoalError("why_too_long")
    return s or None


def v_date(v) -> str | None:
    if v is None:
        return None
    s = str(v).strip()
    if not DATE_RE.match(s):
        raise GoalError("bad_date")
    try:
        date.fromisoformat(s)
    except ValueError:
        raise GoalError("bad_date") from None
    return s


def v_lane(v) -> str:
    s = str(v or "personal").strip().lower()
    if s == "work":
        raise GoalError("work_lane")
    if s not in LANES:
        raise GoalError("bad_lane")
    return s


def v_momentum(v) -> str:
    s = str(v or "").strip().lower()
    if s not in MOMENTUM:
        raise GoalError("bad_momentum")
    return s


def v_text(v, limit: int = TEXT_MAX) -> str:
    s = " ".join(str(v or "").split())
    if not s or _ctrl(s):
        raise GoalError("bad_text")
    if len(s) > limit:
        raise GoalError("text_too_long")
    return s


def v_provenance(v) -> str:
    if v not in PROVENANCE:
        raise GoalError("bad_provenance")
    return v


def v_milestone(spec: str) -> tuple[str, str | None]:
    """``title`` or ``title@YYYY-MM-DD``."""
    title, due = (str(spec).rsplit("@", 1) + [None])[:2] if "@" in str(spec) else (spec, None)
    return v_text(title, MILESTONE_MAX), v_date(due) if due is not None else None


def v_slug(v) -> str:
    """A folder-safe slug that is never all digits: ``--goal 12`` always means goal id 12."""
    s = str(v)
    if not SLUG_RE.match(s) or s.isdigit():
        raise GoalError("bad_slug")
    return s


def slugify(title: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:SLUG_MAX].rstrip("-")
    if s.isdigit():
        s = f"goal-{s}"[:SLUG_MAX]
    return s or "goal"


def _strip_prefixes(s: str) -> str:
    while True:
        m = _SUBJECT_PREFIX.match(s)
        if not m or not m.end():
            return s
        s = s[m.end():]


def _protected(r: dict) -> bool:
    """Treated like WORK for text: the WORK lane, no / unknown lane, or a ``local_only`` / ``pointer_only`` record
    (as ``validate.pointer_only`` / ``backlog._protected`` do). A *ref* to a protected personal record stays allowed:
    it is a pointer."""
    return r.get("lane", "work") not in LANES or bool(r.get("local_only")) or bool(r.get("pointer_only"))


def work_phrases(ctx: Ctx) -> list[str]:
    """Normalised titles / subjects (/ places) of protected records in the recent tick snapshots, each also without
    leading reply / forward markers ("Re: Fwd: ..."). A tripwire, not a wall: shorter than ``WORK_PHRASE_MIN``,
    partial titles and records outside the last ``ctx.scan`` snapshots are not caught."""
    if ctx._phrases is None:
        out: set[str] = set()
        seen: set[str] = set()     # most titles repeat in every snapshot
        for recs in _snapshots(ctx.conn, ctx.scan):
            for r in recs:
                if isinstance(r, dict) and _protected(r):
                    for k in WORK_FIELDS:
                        if isinstance(r.get(k), str) and r[k] not in seen:
                            seen.add(r[k])
                            for n in {_norm(r[k]), _norm(_strip_prefixes(r[k]))}:
                                if len(n) >= WORK_PHRASE_MIN:
                                    out.add(n)
        ctx._phrases = sorted(out)
    return ctx._phrases


def check_work_text(ctx: Ctx, *texts) -> None:
    phrases = work_phrases(ctx)
    for t in texts:
        if t and phrases:
            n = f" {_norm(t)} "
            if any(f" {p} " in n for p in phrases):
                raise GoalError("work_text")


def _snapshots(conn, limit: int = SNAPSHOT_SCAN):
    try:
        rows = conn.execute("SELECT records FROM tick_snapshots ORDER BY captured_at DESC LIMIT ?",
                            (limit,))
    except Exception:  # noqa: BLE001 — a store without snapshots: nothing to resolve against
        return
    for row in rows:
        try:
            recs = json.loads(row[0])
        except (TypeError, ValueError):
            continue
        if isinstance(recs, list):
            yield recs


def check_ref(ctx: Ctx, ref) -> str | None:
    """A pointer to a Ruby record. It must resolve in a recent snapshot to a personal / business record; a WORK record or
    one Ruby knows but whose lane cannot be resolved is refused (unknown lane = WORK)."""
    if ref is None:
        return None
    ref = str(ref).strip()
    if len(ref) > 200 or not REF_RE.match(ref):
        raise GoalError("bad_ref")
    for recs in _snapshots(ctx.conn):
        hit = next((r for r in recs if isinstance(r, dict) and r.get("ref") == ref), None)
        if hit is not None:
            if hit.get("lane") in LANES:
                return ref
            raise GoalError("work_ref")
    raise GoalError("work_ref" if known_ref(ctx.conn, ref) else "unknown_ref")


def _day_at(day: date, ctx: Ctx) -> datetime:
    """A bare date, compared as a *local* date: after today is ``at_future``; today is now; earlier days are local
    noon."""
    today = to_utc(ctx.now).astimezone(ctx.tz).date()
    if day > today:
        raise GoalError("at_future")
    if day == today:
        return to_utc(ctx.now)
    return to_utc(datetime.combine(day, time(12, 0), ctx.tz))


def parse_at(text, ctx: Ctx) -> datetime:
    if text is None:
        return to_utc(ctx.now)
    t = str(text).strip()
    if DATE_RE.match(t):
        return _day_at(date.fromisoformat(v_date(t)), ctx)
    try:
        dt = datetime.fromisoformat(t.replace("Z", "+00:00"))
    except ValueError:
        raise GoalError("bad_date") from None
    if dt.tzinfo is None:
        raise GoalError("bad_date")
    if to_utc(dt) > to_utc(ctx.now):
        raise GoalError("at_future")
    return to_utc(dt)


# ---------------------------------------------------------------- GOAL.md notes

def notes_rel(slug: str) -> str:
    return f"{GOALS_DIR}/{slug}/{NOTES_NAME}"


def notes_file(data: Path, slug: str) -> Path:
    """The notes path; refuses (``unsafe_path``) a symlinked or non-directory goals dir / goal dir or a symlinked /
    non-regular GOAL.md."""
    v_slug(slug)
    root = Path(data) / GOALS_DIR
    for p in (root, root / slug):
        if p.is_symlink() or (p.exists() and not p.is_dir()):
            raise GoalError("unsafe_path")
    f = root / slug / NOTES_NAME
    if f.is_symlink() or (f.exists() and not f.is_file()):
        raise GoalError("unsafe_path")
    return f


def read_notes(path: Path) -> tuple[str | None, str | None]:
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return None, None
    return raw.decode("utf-8", errors="replace"), hashlib.sha256(raw).hexdigest()[:16]


def _write_notes(path: Path, text, *, new: bool = False) -> str:
    """Write the page atomically (temp file + rename). ``new``: claim the path first with an exclusive create, so a
    page that appeared meanwhile is never overwritten (``notes_exist``). ``text`` may be bytes (a byte-exact restore)."""
    raw = text if isinstance(text, bytes) else text.encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    if new:
        try:
            os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
        except FileExistsError:
            raise GoalError("notes_exist") from None
    tmp = path.with_name(f".{path.name}.tmp{os.getpid()}")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(raw)
        win_io.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        if new:
            path.unlink(missing_ok=True)                  # the empty claim made above
        raise
    return hashlib.sha256(raw).hexdigest()[:16]


def template(title: str, why: str | None) -> str:
    return (f"# {title}\n\n## Why\n{why or ''}\n\n## Setup notes\n\n## Current plan\n\n## Support set up\n")


def append_setup_line(text: str, line: str) -> str:
    """Insert ``line`` as the last line of the "Setup notes" section (added at the end when the heading is gone)."""
    lines = text.splitlines(keepends=True)
    idx = next((i for i, ln in enumerate(lines) if ln.strip().lower() == "## setup notes"), None)
    if idx is None:
        return text + ("" if not text or text.endswith("\n") else "\n") + "\n## Setup notes\n" + line + "\n"
    end = next((j for j in range(idx + 1, len(lines)) if lines[j].startswith("## ")), len(lines))
    k = end
    while k > idx + 1 and not lines[k - 1].strip():
        k -= 1
    head = lines[:k]
    if not head[-1].endswith("\n"):
        head[-1] += "\n"
    return "".join(head + [line + "\n"] + (["\n"] if end < len(lines) else []) + lines[end:])


def _adopt_outside_edit(ctx: Ctx, g: dict, sha: str | None, chars: int) -> None:
    """Inside the caller's write transaction: adopt the page's sha and log the outside edit once (text-free)."""
    n = ctx.conn.execute("UPDATE goals SET notes_sha = ? WHERE id = ? AND notes_sha IS ?",
                         (sha, g["id"], g["notes_sha"])).rowcount
    if n:
        _event(ctx, g["id"], "notes_outside_edit", detail={"from_sha": g["notes_sha"], "to_sha": sha, "chars": chars})


def sync_notes(ctx: Ctx, g) -> bool:
    """True when GOAL.md differs from the sha Ruby last saw or wrote (an outside edit, or the file is gone). While the
    switch is on, the edit is logged once (``notes_outside_edit``: shas and a length only) and the new sha adopted;
    the page is re-read under the write lock first, so a Ruby write in progress is never taken for an outside edit."""
    path = notes_file(ctx.data, g["slug"])
    _, sha = read_notes(path)
    if sha == g["notes_sha"]:
        return False
    if not ctx.writable:
        return True
    with _tx(ctx.conn):
        row = ctx.conn.execute("SELECT * FROM goals WHERE id = ?", (g["id"],)).fetchone()
        text, sha = read_notes(path)
        if row is None or sha == row["notes_sha"]:
            return False
        _adopt_outside_edit(ctx, dict(row), sha, len(text or ""))
    return True


# ---------------------------------------------------------------- reads

def _get(conn, key) -> dict | None:
    if not present(conn) or key is None:
        return None
    k = str(key).strip()
    col = "id" if k.isdigit() else "slug"
    r = conn.execute(f"SELECT * FROM goals WHERE {col} = ? AND status != 'deleted'", (k,)).fetchone()
    return dict(r) if r is not None else None


def find(conn, key) -> dict:
    g = _get(conn, key)
    if g is None:
        raise GoalError("not_found")
    return g


def _slug_of(conn, goal_id) -> str | None:
    if goal_id is None:
        return None
    r = conn.execute("SELECT slug FROM goals WHERE id = ?", (goal_id,)).fetchone()
    return r[0] if r else None


def _milestones(conn, goal_id) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT id, title, due, done_at, done_source FROM goal_milestones "
                                          "WHERE goal_id = ? ORDER BY id", (goal_id,))]


def _subgoals(conn, goal_id) -> list[str]:
    return [r[0] for r in conn.execute("SELECT slug FROM goals WHERE parent_id = ? AND status != 'deleted' "
                                       "ORDER BY id", (goal_id,))]


def goal_doc(conn, g: dict) -> dict:
    keys = ("id", "slug", "kind", "title", "category", "status", "why", "target_date", "momentum", "lane",
            "created_at", "updated_at", "closed_at", "closed_by")
    d = {k: g[k] for k in keys}
    d.update(parent=_slug_of(conn, g["parent_id"]), notes_path=notes_rel(g["slug"]),
             milestones=_milestones(conn, g["id"]), subgoals=_subgoals(conn, g["id"]))
    return d


def _entry_doc(r, slug: str) -> dict:
    return {"id": r["id"], "goal": slug, "at": r["at"], "source": r["source"], "provenance": r["provenance"],
            "text": r["text"], "ref": r["ref"]}


def list_goals(ctx: Ctx, status: str = "active") -> dict:
    if status not in LIST_STATUSES:
        raise GoalError("bad_status")
    if not present(ctx.conn):
        return {"goals": [], "lines": []}
    want = LIST_STATUSES[status]
    allg = [dict(r) for r in ctx.conn.execute("SELECT * FROM goals WHERE status != 'deleted' ORDER BY id")]
    ordered = []
    for top in (g for g in allg if g["parent_id"] is None):
        ordered.append(top)
        ordered += [g for g in allg if g["parent_id"] == top["id"]]
    ordered += [g for g in allg if g not in ordered]            # a subgoal whose parent was removed by hand
    out, lines = [], []
    for g in (g for g in ordered if g["status"] in want):
        ms = _milestones(ctx.conn, g["id"])
        n, last = ctx.conn.execute("SELECT count(*), max(at) FROM goal_entries WHERE goal_id = ?", (g["id"],)).fetchone()
        s = {"id": g["id"], "slug": g["slug"], "title": g["title"], "category": g["category"], "status": g["status"],
             "lane": g["lane"], "target_date": g["target_date"], "momentum": g["momentum"],
             "parent": _slug_of(ctx.conn, g["parent_id"]), "subgoals": _subgoals(ctx.conn, g["id"]),
             "milestones_done": sum(1 for m in ms if m["done_at"]), "milestones_total": len(ms),
             "entries": n, "last_entry_at": last}
        try:
            s.update(notes_changed_outside=sync_notes(ctx, g), notes_unsafe=False)
        except GoalError as exc:                     # one unsafe page is reported on its goal, not for the list
            if exc.code != "unsafe_path":
                raise
            s.update(notes_changed_outside=False, notes_unsafe=True)
        out.append(s)
        lines.append(_list_line(s, ctx.tz))
    return {"goals": out, "lines": lines}


def _local_day(iso_text: str | None, tz: ZoneInfo) -> str | None:
    return datetime.fromisoformat(iso_text).astimezone(tz).date().isoformat() if iso_text else None


def _list_line(s: dict, tz) -> str:
    bits = [s["category"]]
    if s["target_date"]:
        bits.append(f"by {s['target_date']}")
    if s["milestones_total"]:
        bits.append(f"{s['milestones_done']}/{s['milestones_total']} milestones")
    bits.append(f"{s['entries']} update{'' if s['entries'] == 1 else 's'}"
                + (f", last {_local_day(s['last_entry_at'], tz)}" if s["entries"] else ""))
    if s["status"] != "active":
        bits.append(s["status"])
    if s["notes_changed_outside"]:
        bits.append("notes edited outside Ruby")
    if s["notes_unsafe"]:
        bits.append("notes page unsafe (symlink or not a file)")
    return f"{'  - ' if s['parent'] else ''}{s['slug']}: {s['title']} ({'; '.join(bits)})"


def show(ctx: Ctx, key) -> dict:
    g = find(ctx.conn, key)
    changed = sync_notes(ctx, g)
    text, _ = read_notes(notes_file(ctx.data, g["slug"]))
    d = goal_doc(ctx.conn, g)
    d["entries"] = [_entry_doc(r, g["slug"]) for r in ctx.conn.execute(
        "SELECT * FROM goal_entries WHERE goal_id = ? ORDER BY at DESC, id DESC LIMIT ?", (g["id"], SHOW_ENTRIES))]
    chars = len(text) if text is not None else 0
    d.update(notes=text[:SHOW_NOTES_MAX] if text is not None else None, notes_chars=chars,
             notes_truncated=chars > SHOW_NOTES_MAX, notes_changed_outside=changed)
    lines = [f"{d['slug']}: {d['title']} ({d['category']}, {d['status']}"
             + (f", by {d['target_date']}" if d["target_date"] else "") + ")"]
    if d["why"]:
        lines.append(f"Why: {d['why']}")
    if d["parent"]:
        lines.append(f"Subgoal of {d['parent']}")
    lines += [f"Subgoal: {s}" for s in d["subgoals"]]
    lines += [f"Milestone {m['id']}: [{'x' if m['done_at'] else ' '}] {m['title']}"
              + (f" (due {m['due']})" if m["due"] else "") for m in d["milestones"]]
    lines += [f"{_local_day(e['at'], ctx.tz)} ({'you said' if e['provenance'] == 'told' else 'Ruby inferred'}): "
              f"{e['text']}" for e in d["entries"]]
    lines.append(f"Notes: {d['notes_path']}" + (" (edited outside Ruby)" if changed else "")
                 + ("" if text is not None else " (missing)")
                 + (f" (showing the first {SHOW_NOTES_MAX} of {chars} characters)" if d["notes_truncated"] else ""))
    return {"goal": d, "lines": lines}


# ---------------------------------------------------------------- writes

def _active(g: dict) -> dict:
    if g["status"] != "active":
        raise GoalError("goal_closed")
    return g


def create(ctx: Ctx, *, title, category, why=None, target=None, slug=None, parent=None, lane=None,
           milestones=(), provenance="told") -> dict:
    """Everything after validation runs under the store's write lock (``BEGIN IMMEDIATE``): parent check, slug
    choice, the GOAL.md claim (exclusive create) and the rows, so two creates at once cannot pick the same slug or
    remove each other's page. A failure removes only what this call created (page, empty folders)."""
    title, category, why, target = v_title(title), v_category(category), v_why(why), v_date(target)
    ms = [v_milestone(m) for m in milestones or ()]
    lane_given = lane is not None
    lane = v_lane(lane)
    if slug is not None:
        slug = v_slug(slug)
    check_work_text(ctx, title, why, slug, *(m[0] for m in ms))
    root = Path(ctx.data) / GOALS_DIR
    made: list[Path] = []                                 # created by this call, removed again on failure
    try:
        with _tx(ctx.conn):
            par = None
            if parent is not None:
                par = _get(ctx.conn, parent)
                if par is None:
                    raise GoalError("no_parent")
                if par["parent_id"] is not None or par["kind"] != "goal":
                    raise GoalError("too_deep")
                if par["status"] != "active":
                    raise GoalError("parent_closed")
                if not lane_given:
                    lane = par["lane"]
            taken = (lambda s: ctx.conn.execute("SELECT 1 FROM goals WHERE slug = ?", (s,)).fetchone() is not None)
            if slug is not None:
                if taken(slug):
                    raise GoalError("slug_taken")
            else:
                base, n = slugify(title), 1
                slug = base
                while taken(slug):
                    n += 1
                    slug = f"{base[:SLUG_MAX - len(str(n)) - 1].rstrip('-')}-{n}"
                check_work_text(ctx, slug)
            path = notes_file(ctx.data, slug)
            text, sha = read_notes(path)
            if text is None:
                made += [p for p in (root, root / slug) if not p.exists()]
                sha = _write_notes(path, template(title, why), new=True)
                made.append(path)
            elif "work" in _page_keys(text).get("lane", ()):   # never adopt a page that says it is WORK work
                raise GoalError("work_lane")
            gid = ctx.conn.execute(
                "INSERT INTO goals(slug, kind, parent_id, title, category, status, why, target_date, momentum, lane, "
                "created_at, updated_at, notes_sha) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (slug, "goal", par["id"] if par else None, title, category, "active", why, target, "unknown", lane,
                 ctx.at, ctx.at, sha)).lastrowid
            for mt, due in ms:
                ctx.conn.execute("INSERT INTO goal_milestones(goal_id, title, due, created_at) VALUES (?,?,?,?)",
                                 (gid, mt, due, ctx.at))
            _event(ctx, gid, "created", provenance=provenance,
                   detail={"milestones": len(ms), "notes": "new" if made else "kept"})
    except BaseException:
        for p in reversed(made):
            if p.is_dir():
                if not any(p.iterdir()):
                    p.rmdir()
            else:
                p.unlink(missing_ok=True)
        raise
    g = find(ctx.conn, gid)
    d = goal_doc(ctx.conn, g)
    line = f"Saved goal {slug}: {title} ({category}" + (f", by {target}" if target else "") + ")."
    if par:
        line += f" Subgoal of {par['slug']}."
    return {"goal": d, "line": line}


UPDATABLE = ("category", "momentum", "target_date", "title", "why")


def update(ctx: Ctx, key, *, title=None, why=None, target=None, category=None, momentum=None,
           provenance="told") -> dict:
    g = _active(find(ctx.conn, key))
    new = {}
    if title is not None:
        new["title"] = v_title(title)
    if why is not None:
        new["why"] = v_why(why)
    if target is not None:
        new["target_date"] = v_date(target)
    if category is not None:
        new["category"] = v_category(category)
    if momentum is not None:
        new["momentum"] = v_momentum(momentum)
    if not new:
        raise GoalError("nothing_to_change")
    check_work_text(ctx, new.get("title"), new.get("why"))
    changed = sorted(k for k, v in new.items() if g[k] != v)
    if changed:
        with _tx(ctx.conn):
            ctx.conn.execute(f"UPDATE goals SET {', '.join(f'{k} = ?' for k in changed)}, updated_at = ? WHERE id = ?",
                             (*(new[k] for k in changed), ctx.at, g["id"]))
            _event(ctx, g["id"], "updated", provenance=provenance, detail={"fields": changed})
    d = goal_doc(ctx.conn, find(ctx.conn, g["id"]))
    line = f"Updated {g['slug']}: {', '.join(changed)}." if changed else f"No change to {g['slug']}."
    return {"goal": d, "changed": changed, "line": line}


def _said(provenance: str) -> str:
    return "you said" if provenance == "told" else "Ruby inferred"


def progress(ctx: Ctx, keys, *, text, provenance, ref=None, at=None) -> dict:
    """One dated entry on each goal named (two goals matching -> both, in one transaction, and the line says so)."""
    goals, seen = [], set()
    for k in keys:
        g = _active(find(ctx.conn, k))
        if g["id"] not in seen:
            seen.add(g["id"])
            goals.append(g)
    text, provenance = v_text(text), v_provenance(provenance)
    check_work_text(ctx, text)
    ref = check_ref(ctx, ref)
    when = store.iso(parse_at(at, ctx))
    ids = []
    with _tx(ctx.conn):
        for g in goals:
            ids.append(ctx.conn.execute(
                "INSERT INTO goal_entries(goal_id, at, source, provenance, text, ref, created_at) VALUES (?,?,?,?,?,?,?)",
                (g["id"], when, ctx.source, provenance, text, ref, ctx.at)).lastrowid)
            ctx.conn.execute("UPDATE goals SET updated_at = ? WHERE id = ?", (ctx.at, g["id"]))
    entries = [_entry_doc(ctx.conn.execute("SELECT * FROM goal_entries WHERE id = ?", (i,)).fetchone(), g["slug"])
               for i, g in zip(ids, goals)]
    slugs = [g["slug"] for g in goals]
    where = slugs[0] if len(slugs) == 1 else f"{len(slugs)} goals: {', '.join(slugs)}"
    return {"entries": entries, "line": f"Logged on {where} ({_said(provenance)})."}


def milestone_add(ctx: Ctx, key, *, title, due=None, provenance="told") -> dict:
    g = _active(find(ctx.conn, key))
    title, due = v_text(title, MILESTONE_MAX), v_date(due)
    check_work_text(ctx, title)
    with _tx(ctx.conn):
        mid = ctx.conn.execute("INSERT INTO goal_milestones(goal_id, title, due, created_at) VALUES (?,?,?,?)",
                               (g["id"], title, due, ctx.at)).lastrowid
        ctx.conn.execute("UPDATE goals SET updated_at = ? WHERE id = ?", (ctx.at, g["id"]))
        _event(ctx, g["id"], "milestone_added", provenance=provenance, detail={"milestone": mid})
    m = next(m for m in _milestones(ctx.conn, g["id"]) if m["id"] == mid)
    return {"milestone": m, "line": f"Added milestone {mid} to {g['slug']}: {title}."}


def milestone_done(ctx: Ctx, key, *, milestone, provenance="told") -> dict:
    g = _active(find(ctx.conn, key))
    m = next((m for m in _milestones(ctx.conn, g["id"]) if str(m["id"]) == str(milestone).strip()), None)
    if m is None:
        raise GoalError("no_milestone")
    if m["done_at"]:
        raise GoalError("already_done")
    with _tx(ctx.conn):
        ctx.conn.execute("UPDATE goal_milestones SET done_at = ?, done_source = 'user' WHERE id = ?", (ctx.at, m["id"]))
        ctx.conn.execute("UPDATE goals SET updated_at = ? WHERE id = ?", (ctx.at, g["id"]))
        _event(ctx, g["id"], "milestone_done", provenance=provenance, detail={"milestone": m["id"]})
    m = next(x for x in _milestones(ctx.conn, g["id"]) if x["id"] == m["id"])
    return {"milestone": m, "line": f"Milestone {m['id']} on {g['slug']} marked done ({_said(provenance)})."}


def note(ctx: Ctx, key, *, text, provenance) -> dict:
    """Append one dated, tagged line under "Setup notes" in GOAL.md (Ruby never rewrites the page). The page is read,
    appended and written under the store's write lock, so two notes at once both land; a page that is not valid UTF-8
    is refused (``notes_encoding``), never re-encoded. A refusal writes nothing, not even the outside-edit event."""
    g = _active(find(ctx.conn, key))
    text, provenance = v_text(text), v_provenance(provenance)
    check_work_text(ctx, text)
    path = notes_file(ctx.data, g["slug"])
    before: list = []                                     # [old bytes or None] once this call has written the page
    try:
        with _tx(ctx.conn):
            g = _active(find(ctx.conn, g["id"]))         # re-read under the lock
            try:
                raw = path.read_bytes()
            except FileNotFoundError:
                raw = None
            try:
                old = raw.decode("utf-8") if raw is not None else None
            except UnicodeDecodeError:
                raise GoalError("notes_encoding") from None
            sha = hashlib.sha256(raw).hexdigest()[:16] if raw is not None else None
            day = to_utc(ctx.now).astimezone(ctx.tz).date().isoformat()
            new = append_setup_line(old if old is not None else template(g["title"], g["why"]),
                                    f"- {day} ({provenance}): {text}")
            if len(new) > NOTES_MAX:
                raise GoalError("notes_full")
            if sha != g["notes_sha"]:
                _adopt_outside_edit(ctx, g, sha, len(old or ""))
            before.append(raw)
            new_sha = _write_notes(path, new)
            ctx.conn.execute("UPDATE goals SET notes_sha = ?, updated_at = ? WHERE id = ?", (new_sha, ctx.at, g["id"]))
            _event(ctx, g["id"], "note_added", provenance=provenance, detail={"chars": len(text)})
    except BaseException:
        if before:
            if before[0] is None:
                path.unlink(missing_ok=True)
            else:
                _write_notes(path, before[0])
        raise
    return {"notes_path": notes_rel(g["slug"]), "line": f"Noted on {g['slug']} ({_said(provenance)})."}


def complete(ctx: Ctx, key, *, provenance="told") -> dict:
    g = _active(find(ctx.conn, key))
    if ctx.conn.execute("SELECT 1 FROM goals WHERE parent_id = ? AND status = 'active'", (g["id"],)).fetchone():
        raise GoalError("open_subgoals")
    with _tx(ctx.conn):
        ctx.conn.execute("UPDATE goals SET status = 'completed', closed_at = ?, closed_by = 'user', updated_at = ? "
                         "WHERE id = ?", (ctx.at, ctx.at, g["id"]))
        _event(ctx, g["id"], "completed", provenance=provenance)
    d = goal_doc(ctx.conn, find(ctx.conn, g["id"]))
    return {"goal": d, "line": f"Completed {g['slug']}: {g['title']}."}


def delete(ctx: Ctx, key, *, provenance="told") -> dict:
    """The goal and its subgoals become ``deleted`` in one transaction (Slice 4 adds their jobs). GOAL.md stays."""
    g = find(ctx.conn, key)
    kids = [dict(r) for r in ctx.conn.execute("SELECT * FROM goals WHERE parent_id = ? AND status != 'deleted' "
                                              "ORDER BY id", (g["id"],))]
    with _tx(ctx.conn):
        for x in [g] + kids:
            ctx.conn.execute("UPDATE goals SET status = 'deleted', closed_at = ?, closed_by = 'user', updated_at = ? "
                             "WHERE id = ?", (ctx.at, ctx.at, x["id"]))
            _event(ctx, x["id"], "deleted", provenance=provenance)
    slugs = [x["slug"] for x in [g] + kids]
    return {"deleted": slugs, "line": f"Deleted {', '.join(slugs)}."}


# ---------------------------------------------------------------- P0 import (workspace/goals/<slug>/GOAL.md + log.md)

_KEY_RE = re.compile(r"^\s*(?:[-*]\s+)?(?:\*\*)?(category|status|target(?: date)?|lane|parent|why)(?:\*\*)?\s*:"
                     r"\s*(?:\*\*)?\s*(.*?)\s*$", re.I)
_MS_RE = re.compile(r"^\s*[-*]\s+\[( |x|X)\]\s+(.+?)\s*$")
_DUE_RE = re.compile(r"(?:\s*[(\[]\s*due\s*:?\s*(\d{4}-\d{2}-\d{2})\s*[)\]]|\s+[—–-]\s*due\s*:?\s*(\d{4}-\d{2}-\d{2}))\s*$",
                     re.I)
_LOG_RE = re.compile(r"^\s*(?:[-*]\s+)?(\d{4}-\d{2}-\d{2})(?:[ T](\d{2}):(\d{2}))?\s*"
                     r"(?:\((told|inferred)\)|\[(told|inferred)\])?\s*(?::|—|–|-)\s*(.+?)\s*$", re.I)


def _read_small(path: Path) -> str | None:
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise GoalError("unsafe_path")
    if not path.exists():
        return None
    if path.stat().st_size > IMPORT_MAX_BYTES:
        raise GoalError("too_large")
    return path.read_text(encoding="utf-8", errors="replace")


def _sections(text: str) -> tuple[list[str], dict[str, list[str]]]:
    pre, secs, cur = [], {}, None
    for ln in text.splitlines():
        if ln.startswith("## "):
            cur = ln[3:].strip().lower()
            secs.setdefault(cur, [])
        elif cur is None:
            pre.append(ln)
        else:
            secs[cur].append(ln)
    return pre, secs


def _page_keys(text: str) -> dict[str, list[str]]:
    """Every ``Key: value`` line on the whole page (preamble and every section), values in page order."""
    keys: dict[str, list[str]] = {}
    for ln in text.splitlines():
        m = _KEY_RE.match(ln)
        if m:
            v = m.group(2).strip().strip("*").strip()
            k = m.group(1).lower().split()[0]
            keys.setdefault(k, []).append(v.lower() if k == "lane" else v)
    return keys


def _one_key(keys: dict, k: str) -> str | None:
    """The page's single value for ``k``; two different values are refused (``conflicting_keys``), never guessed."""
    vals = list(dict.fromkeys(v for v in keys.get(k, ()) if v))
    if len(vals) > 1:
        raise GoalError("conflicting_keys")
    return vals[0] if vals else None


def parse_p0(ctx: Ctx, d: Path) -> dict:
    """One P0 goal folder -> a validated plan: ``code`` set when the goal is skipped."""
    slug = d.name
    plan = {"slug": slug, "result": "skip", "code": None, "entries": 0, "milestones": 0, "unparsed": 0,
            "problems": []}
    try:
        v_slug(slug)
        notes_file(ctx.data, slug)
        text = _read_small(d / NOTES_NAME)
        if text is None:
            raise GoalError("no_goal_md")
        pre, secs = _sections(text)
        title = next((ln[2:] for ln in pre if ln.startswith("# ")), None)
        allkeys = _page_keys(text)
        if "work" in allkeys.get("lane", ()):          # a Lane: work line anywhere on the page
            raise GoalError("work_lane")
        keys = {k: _one_key(allkeys, k) for k in allkeys}
        why = keys.get("why") or None
        if not why and secs.get("why"):                 # else the first paragraph of the "## Why" section
            para = []
            for ln in secs["why"]:
                if not ln.strip() and para:
                    break
                if ln.strip():
                    para.append(ln.strip())
            why = " ".join(para) or None
        status = (keys.get("status") or "active").lower()
        if status not in ("active", "completed"):
            raise GoalError("bad_status")
        g = {"slug": slug, "title": v_title(title), "category": v_category(keys.get("category") or "other"),
             "why": v_why(why), "target": v_date(keys.get("target") or None), "lane": v_lane(keys.get("lane")),
             "status": status, "parent": keys.get("parent") or None}
        check_work_text(ctx, slug, g["title"], g["why"])
        ms = []
        for ln in secs.get("milestones", []):
            m = _MS_RE.match(ln)
            if m:
                body, due = m.group(2), None
                dm = _DUE_RE.search(body)
                if dm:
                    body, due = body[:dm.start()], dm.group(1) or dm.group(2)
                ms.append((v_text(body, MILESTONE_MAX), v_date(due), m.group(1).lower() == "x"))
        check_work_text(ctx, *(m[0] for m in ms))
        entries = []
        log = _read_small(d / LOG_NAME) or ""
        for n, ln in enumerate(log.splitlines(), 1):
            if not ln.strip() or ln.lstrip().startswith("#"):
                continue
            m = _LOG_RE.match(ln)
            if not m:
                plan["unparsed"] += 1
                continue
            try:
                day = date.fromisoformat(v_date(m.group(1)))
                if m.group(2):
                    hh, mm = int(m.group(2)), int(m.group(3))
                    if hh > 23 or mm > 59:
                        raise GoalError("bad_date")
                    at = datetime.combine(day, time(hh, mm), ctx.tz)
                    if to_utc(at) > to_utc(ctx.now):
                        raise GoalError("at_future")
                else:
                    at = _day_at(day, ctx)                  # a bare date compares as a local date (today = now)
                body = v_text(m.group(6))
                check_work_text(ctx, body)
                prov = (m.group(4) or m.group(5) or "inferred").lower()   # untagged: never claimed as "you said"
                entries.append((store.iso(to_utc(at)), prov, body))
            except GoalError as exc:
                plan["problems"].append({"line": n, "code": exc.code})
        g.update(milestones=ms, log=entries)
        if present(ctx.conn) and ctx.conn.execute("SELECT 1 FROM goals WHERE slug = ?", (slug,)).fetchone():
            raise GoalError("exists")
        plan.update(result="import", entries=len(entries), milestones=len(ms), _goal=g,
                    preview={"title": g["title"], "lane": g["lane"], "category": g["category"],
                             "status": g["status"], "parent": g["parent"], "target": g["target"],
                             "done_milestones": [t for t, _due, done in ms if done]})
    except GoalError as exc:
        plan["code"] = exc.code
    return plan


def import_p0(ctx: Ctx, *, apply: bool) -> dict:
    """Dry run by default: plans every ``goals/<slug>/`` folder and writes nothing. ``apply`` imports each planned
    goal in its own transaction (parents first); GOAL.md stays as the notes page and its sha is adopted. A slug already
    in the store is skipped (``exists``), so a second apply changes nothing."""
    root = Path(ctx.data) / GOALS_DIR
    if root.is_symlink() or (root.exists() and not root.is_dir()):
        raise GoalError("unsafe_path")
    dirs = sorted(p for p in root.iterdir() if p.is_dir() or p.is_symlink()) if root.exists() else []
    plans = [parse_p0(ctx, d) for d in dirs]
    batch = {p["slug"]: p for p in plans if p["result"] == "import"}
    for p in plans:                                     # parents: in the store (top level, active) or in this batch
        g = p.get("_goal")
        if g and g["parent"]:
            inbatch = batch.get(g["parent"], {}).get("_goal")
            stored = _get(ctx.conn, g["parent"]) if not str(g["parent"]).isdigit() else None
            ok = (inbatch is not None and not inbatch["parent"] and inbatch["status"] == "active") or \
                (stored is not None and stored["parent_id"] is None and stored["status"] == "active")
            if not ok:
                p.update(result="skip", code="no_parent")
                p.pop("_goal")
                p.pop("preview", None)
    if apply:
        if not ctx.writable:
            raise GoalError("goals_off")
        for p in sorted((p for p in plans if p["result"] == "import"), key=lambda p: bool(p["_goal"]["parent"])):
            _import_one(ctx, p["_goal"])
    out = [{k: v for k, v in p.items() if k != "_goal"} for p in plans]
    lines = [] if apply else ["Dry run: nothing written. Run again with --apply to import."]
    for p in out:
        lines.append(f"{p['slug']}: {'imported' if apply and p['result'] == 'import' else p['result']}"
                     + (f" ({p['code']})" if p["code"] else
                        f" ({p['entries']} updates, {p['milestones']} milestones"
                        + (f", {p['unparsed']} lines not understood" if p["unparsed"] else "")
                        + (f", {len(p['problems'])} lines refused" if p["problems"] else "") + ")"))
        lines += _preview_lines(p.get("preview"))
    return {"applied": bool(apply), "goals": out, "lines": lines}


def _preview_lines(v: dict | None) -> list[str]:
    """What the import writes for one goal, so the operator sees the decided lane / status before ``--apply``. P0 had
    no confirmation code: ``[x]`` and ``completed`` are stored as the user's, dated at import time (design ruling 4)."""
    if not v:
        return []
    out = [f"  \"{v['title']}\": lane {v['lane']}; category {v['category']}; status {v['status']}; "
           f"target {v['target'] or 'none'}; parent {v['parent'] or 'none'}"]
    if v["done_milestones"]:
        out.append("  marked done in P0 (stored as done by the user, dated at import): "
                   + "; ".join(v["done_milestones"]))
    if v["status"] == "completed":
        out.append("  completed in P0 (stored as closed by the user, dated at import)")
    return out


def _import_one(ctx: Ctx, g: dict) -> None:
    _, sha = read_notes(notes_file(ctx.data, g["slug"]))
    with _tx(ctx.conn):
        par = ctx.conn.execute("SELECT id FROM goals WHERE slug = ? AND status = 'active'",
                               (g["parent"],)).fetchone() if g["parent"] else None
        closed = (ctx.at, "user") if g["status"] == "completed" else (None, None)
        gid = ctx.conn.execute(
            "INSERT INTO goals(slug, kind, parent_id, title, category, status, why, target_date, momentum, lane, "
            "created_at, updated_at, closed_at, closed_by, notes_sha) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (g["slug"], "goal", par[0] if par else None, g["title"], g["category"], g["status"], g["why"],
             g["target"], "unknown", g["lane"], ctx.at, ctx.at, *closed, sha)).lastrowid
        for title, due, done in g["milestones"]:
            ctx.conn.execute("INSERT INTO goal_milestones(goal_id, title, due, done_at, done_source, created_at) "
                             "VALUES (?,?,?,?,?,?)", (gid, title, due, ctx.at if done else None,
                                                      "user" if done else None, ctx.at))
        for at, prov, text in g["log"]:
            ctx.conn.execute("INSERT INTO goal_entries(goal_id, at, source, provenance, text, ref, created_at) "
                             "VALUES (?,?,?,?,?,?,?)", (gid, at, "import", prov, text, None, ctx.at))
        _event(ctx, gid, "imported", actor="import",
               detail={"entries": len(g["log"]), "milestones": len(g["milestones"]),
                       "done_in_p0": sum(1 for m in g["milestones"] if m[2]),
                       "completed_in_p0": g["status"] == "completed", "dates": "import_time"})

"""Learned need-patterns (S13, spec §16): a shareable library of *generic* need signals Ruby learns from outcomes.

A pattern is data, not code::

    {"signals": [{"source": "todoist", "where": {"overdue": true}, "min_count": 3, "group_by": "project"}],
     "need_type": "overdue_pileup",
     "offer_shape": "point out the overdue tasks in one list and offer to spread them over the next days",
     "action_type": "todoist.reschedule" | null,      # optional, must be in ruby.actions' allowlist
     "lane_scope": ["personal", "business"],
     + confidence, support counts (useful / not_useful / ignored / missed), origin (gym | live), status
       (candidate | active | retired), created_at / updated_at}

- **Closed vocabulary.** Signals contain no free text at all: a source kind, a bounded ``min_count``, an optional
  ``group_by`` field *name* (never a value) and ``where`` constraints from a fixed feature list (booleans, two bounded
  integers, a wake time bucket, a lane). Matching runs in code against the tick's records (``features``).
- **Genericness validator** (``check_generic``, deterministic, runs before every store / import / export): closed keys
  and enums; ``need_type`` a lowercase slug; ``offer_shape`` lowercase letters and light punctuation only — no digits
  (no amounts, dates or phone numbers tied to people), no capitalised names, no addresses or URLs; no deny term
  (``deny_terms``: the runtime's configured calendar / project / account / list / folder names, employee names and home
  address words, the work-lane label, proper nouns of learned facts, and the distinctive words of WORK-lane records
  seen in recent snapshots; S14.5: never a word of Ruby's own ``CLOSED_VOCAB``, and fact proper nouns only when
  capitalised mid-sentence and not a common word); a WORK-scoped pattern is pointer-only (``WORK_SHAPE``) and never
  carries an action. ``deny_audit`` / ``DenyTerms.hit_sources`` report deny *source categories*, never terms.
- **Lifecycle.** ``propose`` (content-addressed id, ``candidate``) -> evidence (``add_evidence``, idempotent per
  ``evidence_key``) recomputes a Laplace confidence ``(useful + missed + 1) / (useful + missed + not_useful +
  0.5·ignored + 2)``: ``active`` at >= 2 positive outcomes and confidence >= 0.55, back to ``candidate`` below 0.5,
  ``retired`` at >= 4 negatives and confidence <= 0.3 (or by the owner, ``retire``). Retired is sticky.
- **Use.** ``match`` returns the top-K active patterns whose signals all hold in the current records; the judgment and
  dream-connect prompts show them as bounded hints (``render_hints``); offers record the pattern ids they used
  (``offer_patterns``) so feedback flows back to the pattern.
- **Sharing.** ``export_pack`` / ``import_pack`` (``ruby-patterns/v1``) carry generic fields only and re-validate;
  ``ensure_packs`` imports the packs shipped in ``ruby/packs/*.json`` once each (the repository ships none).
- **Learning sources.** The dream ``learn`` stage (``ruby.dream``) feeds outcomes and missed needs (``mine_*``) here;
  ``learn_gym_file`` reads a ruby-gym ``outcomes.jsonl`` (train split only — any held-out or unlabelled row refuses
  the whole file before anything is written).
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

from . import actions, store
from .schedule import to_local, to_utc

SCHEMA = "ruby-pattern/v1"
PACK_SCHEMA = "ruby-patterns/v1"
GYM_SCHEMA = "ruby-gym-outcome/v1"
GYM_SCHEMAS = (GYM_SCHEMA, "ruby-gym-outcome/v2")  # S14.2: v2 adds per-item record features (patterns need them)
PACK_DIR = Path(__file__).resolve().parent / "packs"

SOURCES = ("todoist", "reminders", "calendar", "travel", "mail", "bills", "weather", "notes", "session_scan",
           "dream_connect", "ext")
SOURCE_ALIASES = {"notes_obsidian": "notes", "notes_apple": "notes", "almanac_travel": "travel",
                  "osrm_estimate": "travel"}
GYM_KINDS = {"task": "todoist", "reminder": "reminders", "event": "calendar", "mail": "mail", "note": "notes",
             "session": "session_scan", "memory": "session_scan", "bill": "bills", "charge": "bills"}
GROUP_BY = ("project", "list", "calendar", "account", "sender_domain", "payee")
BOOL_FEATURES = ("overdue", "unread", "flagged", "needs_reply", "recurring", "autopay", "all_day")
INT_FEATURES = {"due_within_days": (0, 90), "age_days_min": (0, 365),
                "deferrals_min": (1, 20)}  # S14: "moved later at least N times" (the ``deferrals`` record feature)
BUCKETS = ("event_60m", "event_2h", "leave_by", "task_overdue", "task_due_today", "bill_overdue", "bill_due_today",
           "bill_due_3d")
LANES = store.LANES
ORIGINS = ("gym", "live")
STATUSES = ("candidate", "active", "retired")
LABELS = ("useful", "not_useful", "ignored", "missed")
SIGNAL_KEYS = {"source", "where", "min_count", "group_by"}
PATTERN_KEYS = ("signals", "need_type", "offer_shape", "action_type", "lane_scope")
DOC_KEYS = {"schema", "id", "origin", "status", "confidence", *PATTERN_KEYS, *LABELS, "created_at", "updated_at"}
MAX_SIGNALS = 4
MAX_COUNT = 50
NEED_RE = re.compile(r"^[a-z][a-z_]{2,39}$")
SHAPE_RE = re.compile(r"^[a-z][a-z ,;:'()/-]{6,158}[a-z)]$")
WORK_SHAPE = "pointer only"

# Built-in generic need types (the gym's vocabulary plus Ruby's own); a learned type only has to be a generic slug.
NEED_TYPES = ("overdue_pileup", "schedule_conflict", "renewal_charge", "unanswered_thread", "family_milestone",
              "interest_opportunity", "unused_subscription", "travel_gap", "bill_due", "deadline_risk", "work_pointer",
              "health_followup", "weather_impact", "commitment_followup", "event_prep", "repeated_deferral")
OFFER_SHAPES = {
    "overdue_pileup": "point out the overdue tasks in one list and offer to spread them over the next days",
    "schedule_conflict": "point out the overlapping commitments and offer to help pick one",
    "renewal_charge": "point out the coming renewal and offer to help decide whether to keep it",
    "unanswered_thread": "point out the message that still needs a reply and offer a short draft",
    "family_milestone": "point out the coming family date and offer to help prepare",
    "interest_opportunity": "point out the matching opportunity and ask whether it is worth a look",
    "unused_subscription": "point out the subscription that looks unused and offer to help cancel it",
    "travel_gap": "point out the missing travel piece and offer to help plan it",
    "bill_due": "point out the bill coming due and offer to help check it",
    "deadline_risk": "point out the deadline at risk and offer to help plan the next step",
    "health_followup": "point out the follow-up that is still open and offer to help book it",
    "weather_impact": "point out how the weather may affect the plan and offer to adjust",
    "commitment_followup": "point out the open follow-up and offer to help close it",
    "event_prep": "point out the coming event and offer to help prepare for it",
    "repeated_deferral": "point out the task that keeps moving and ask whether to drop it, hand it off or set a time "
                         "for it",
}
DEFAULT_SHAPE = "point out the item and offer a hand with it"
# Ruby's own pattern vocabulary is never treated as personal / WORK content by the deny list.
GENERIC_VOCAB = frozenset(w for s in (*OFFER_SHAPES.values(), DEFAULT_SHAPE, WORK_SHAPE) for w in re.findall(r"[a-z]+", s))
# S14.5: the whole code-authored closed vocabulary (offer shapes, need-type slugs, the pointer shape). It carries no
# personal information, so ``DenyTerms`` never holds one of these words and ignores phrases made only of them —
# otherwise ordinary configured names ("Family", "Tasks", ...) block every shipped need type.
CLOSED_VOCAB = frozenset(GENERIC_VOCAB | {w for s in (*NEED_TYPES, *OFFER_SHAPES) for w in re.findall(r"[a-z]+", s)}
                         | set(re.findall(r"[a-z]+", WORK_SHAPE)))
# Deny-list source categories (telemetry and ``deny_audit`` report these, never the terms).
# "work_tokens" (content words of recent WORK-lane / local_only snapshot records) was removed 2026-12-04 by the owner's
# explicit decision (work privacy check removed entirely); the other sources are unchanged.
DENY_SOURCES = ("config_names", "fact_propernouns", "employees", "address", "lane_label")
# Capitalised words that are not proper nouns in a learned fact (small, generic, no personal data).
PROPER_NOUN_STOPLIST = frozenset({
    "i", "im", "ive", "id", "ill", "mr", "mrs", "ms", "dr", "ok", "okay", "yes", "no", "not", "always", "never",
    "usually", "often", "sometimes", "every", "each", "most", "prefers", "likes", "wants", "uses", "keeps",
    "remember", "important", "note", "notes", "todo", "asap", "fyi", "pm", "am", "tv", "internet", "app", "apps",
    "phone", "home", "house", "office", "school", "work", "weekend", "weekends", "weekday", "weekdays", "christmas",
    "thanksgiving", "easter", "holiday", "holidays", "birthday", "birthdays", "anniversary", "new", "year",
})

MIN_POSITIVE = 2
ACTIVE_AT = 0.55
DEMOTE_BELOW = 0.5
RETIRE_AT = 0.3
RETIRE_MIN_NEGATIVE = 4


class NotGeneric(ValueError):
    def __init__(self, code: str, sources=()):
        super().__init__(code)
        self.code = code
        self.sources = frozenset(sources)  # S14.5: deny source categories of a ``deny_term`` rejection (no terms)


class PackError(ValueError):
    pass


class HeldOut(ValueError):
    pass


# ---------- genericness ----------

class DenyTerms:
    """Casefolded words / phrases that must never appear in a pattern's free text.

    S14.5: words of ``CLOSED_VOCAB`` are never held as single words, and a phrase made only of them is ignored (Ruby's
    own code-authored vocabulary is not personal). Each word / phrase remembers the ``DENY_SOURCES`` categories it came
    from, so telemetry and ``deny_audit`` can name the category without ever showing the term."""

    def __init__(self, terms=(), *, source: str | None = None):
        self.words: set[str] = set()
        self.phrases: set[tuple[str, ...]] = set()
        self.sources: dict = {}
        for t in terms or ():
            self.add(t, source=source)

    def _tag(self, key, source) -> None:
        if source:
            self.sources.setdefault(key, set()).add(source)

    def add(self, term, *, words: bool = True, source: str | None = None) -> None:
        toks = tuple(re.findall(r"[a-z0-9]+", str(term).casefold()))
        if not toks:
            return
        if len(toks) == 1:
            if len(toks[0]) >= 3 and toks[0] not in CLOSED_VOCAB:
                self.words.add(toks[0])
                self._tag(toks[0], source)
            return
        if not all(t in CLOSED_VOCAB or t.isdigit() for t in toks):
            self.phrases.add(toks)
            self._tag(toks, source)
        if words:
            for t in toks:
                if len(t) >= 4 and not t.isdigit() and t not in CLOSED_VOCAB:
                    self.words.add(t)
                    self._tag(t, source)

    def _matches(self, text) -> list:
        toks = re.findall(r"[a-z0-9]+", str(text or "").casefold())
        out: list = sorted(self.words & set(toks))
        for ph in self.phrases:
            n = len(ph)
            if any(tuple(toks[i:i + n]) == ph for i in range(len(toks) - n + 1)):
                out.append(ph)
        return out

    def hits(self, text) -> bool:
        return bool(self._matches(text))

    def hit_sources(self, text) -> set[str]:
        """The deny source categories of every term ``text`` hits (categories only, never the terms)."""
        return {s for m in self._matches(text) for s in self.sources.get(m, ())}

    def source_counts(self) -> dict:
        """Number of distinct words / phrases per source category (counts only)."""
        out = dict.fromkeys(DENY_SOURCES, 0)
        for srcs in self.sources.values():
            for s in srcs:
                if s in out:
                    out[s] += 1
        return out


def pattern_deny_sources(p: dict, deny: DenyTerms | None) -> set[str]:
    """The deny source categories a pattern's need type / offer shape hit (empty when nothing does)."""
    if deny is None or not isinstance(p, dict):
        return set()
    out = set()
    if isinstance(p.get("need_type"), str):
        out |= deny.hit_sources(p["need_type"].replace("_", " "))
    if isinstance(p.get("offer_shape"), str):
        out |= deny.hit_sources(p["offer_shape"])
    return out


def deny_audit(deny: DenyTerms) -> dict:
    """S14.5: per shipped need type (``OFFER_SHAPES``), whether its default pattern passes the deny list and, if not,
    the blocking source categories. Plus the size of each source. Never contains a term."""
    nts = {}
    for nt, shape in OFFER_SHAPES.items():
        p = {"signals": [{"source": "todoist", "min_count": 1}], "need_type": nt, "offer_shape": shape,
             "action_type": None, "lane_scope": ["personal"]}
        ok, _ = check_generic(p, deny)
        nts[nt] = {"ok": ok, "blocked_by": [] if ok else sorted(pattern_deny_sources(p, deny))}
    return {"need_types": nts, "term_counts": deny.source_counts()}


def _strict_int(v, lo: int, hi: int) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and lo <= v <= hi


def _check_signal(s) -> bool:
    if not isinstance(s, dict) or set(s) - SIGNAL_KEYS or s.get("source") not in SOURCES:
        return False
    if not _strict_int(s.get("min_count", 1), 1, MAX_COUNT):
        return False
    if s.get("group_by") is not None and s["group_by"] not in GROUP_BY:
        return False
    where = s.get("where", {})
    if not isinstance(where, dict):
        return False
    for k, v in where.items():
        if k in BOOL_FEATURES:
            if not isinstance(v, bool):
                return False
        elif k in INT_FEATURES:
            if not _strict_int(v, *INT_FEATURES[k]):
                return False
        elif k == "bucket":
            if v not in BUCKETS:
                return False
        elif k == "lane":
            if v not in LANES:
                return False
        else:
            return False
    return True


def check_generic(p, deny: DenyTerms | None = None) -> tuple[bool, str | None]:
    """Deterministic genericness check of a pattern (core fields, or a full exported doc). -> (ok, code)."""
    if not isinstance(p, dict) or set(p) - DOC_KEYS or any(k not in p for k in ("signals", "need_type", "lane_scope")):
        return False, "schema"
    sigs = p["signals"]
    if not isinstance(sigs, list) or not 1 <= len(sigs) <= MAX_SIGNALS or not all(_check_signal(s) for s in sigs):
        return False, "signals"
    if not isinstance(p["need_type"], str) or not NEED_RE.match(p["need_type"]):
        return False, "need_type"
    scope = p["lane_scope"]
    if not isinstance(scope, list) or not scope or len(set(scope)) != len(scope) or not set(scope) <= set(LANES):
        return False, "lane_scope"
    shape = p.get("offer_shape")
    if not isinstance(shape, str) or not (shape == WORK_SHAPE or SHAPE_RE.match(shape)):
        return False, "offer_shape"
    act = p.get("action_type")
    if act is not None and (act not in actions.SPECS or "work" in scope):
        return False, "action_type"
    if "work" in scope and shape != WORK_SHAPE:
        return False, "work_shape"
    if p.get("origin", "live") not in ORIGINS or p.get("status", "candidate") not in STATUSES:
        return False, "schema"
    for k in LABELS:
        if k in p and not _strict_int(p[k], 0, 10_000_000):
            return False, "schema"
    if "confidence" in p and (isinstance(p["confidence"], bool) or not isinstance(p["confidence"], (int, float))
                              or not 0 <= p["confidence"] <= 1):
        return False, "schema"
    if deny is not None and (deny.hits(p["need_type"].replace("_", " ")) or deny.hits(shape)):
        return False, "deny_term"
    return True, None


def deny_terms(data_dir, conn=None, now: datetime | None = None, days: int = 14) -> DenyTerms:
    """The runtime's personal / WORK vocabulary (never stored, rebuilt per use)."""
    from . import judge, validate
    from .collectors import config as ccfg
    deny = DenyTerms()
    data_dir = Path(data_dir)

    def add_names(obj):
        if isinstance(obj, dict):
            for k, v in obj.items():
                if isinstance(v, str) and v in (*LANES, "ignore"):
                    deny.add(k, source="config_names")  # a mapped source name (calendar / project / list / folder)
                else:
                    add_names(v)

    try:
        path = data_dir / ccfg.FILE_NAME
        if path.exists():
            add_names(json.loads(path.read_text()))
    except (OSError, ValueError):
        pass
    try:
        jcfg = judge.load_config(data_dir)
        for n in jcfg.get("employee_names") or []:
            deny.add(n, source="employees")
        for a in jcfg.get("home_address") or []:
            for w in re.findall(r"[A-Za-z]{3,}", str(a)):
                if not re.fullmatch(validate._SUFFIX, w):
                    deny.add(w, source="address")
    except Exception:  # noqa: BLE001
        pass
    deny.add(validate.lane_label(data_dir), source="lane_label")
    # The built-in lane id ``work`` is closed vocabulary (``work_pointer``), so this is kept only as a guard should
    # the vocabulary ever change; an organisation-specific label is denied through ``lane_label`` above.
    deny.add("work", source="lane_label")
    if conn is not None:
        try:
            for r in conn.execute("SELECT fact FROM learned_facts WHERE retired_at IS NULL"):
                for w in fact_proper_nouns(r["fact"]):
                    deny.add(w, source="fact_propernouns")
        except Exception:  # noqa: BLE001
            pass
    return deny


_SENTENCE_END = (".", "!", "?", ":", ";")


def fact_proper_nouns(fact) -> list[str]:
    """S14.5: the proper nouns of a learned fact for the deny list — words capitalised *mid-sentence* (not the first
    word, nor the first after a sentence end), at least 3 letters, and neither in ``CLOSED_VOCAB`` nor in the generic
    common-word stoplists (``PROPER_NOUN_STOPLIST``, ``validate.STOPWORDS``)."""
    from . import validate
    out: list[str] = []
    words = str(fact or "").split()
    for i, raw in enumerate(words):
        prev = words[i - 1] if i else ""
        if i == 0 or prev.rstrip("\"')]").endswith(_SENTENCE_END):
            continue
        w = raw.strip(".,;:!?()[]'\"")
        if w.endswith(("'s", "’s")):
            w = w[:-2]
        if len(w) < 3 or not w[:1].isupper() or not re.fullmatch(r"[A-Za-z][A-Za-z'’-]*", w):
            continue
        low = w.casefold()
        stems = {low, low[:-1]} if low.endswith("s") else {low}
        if stems & (CLOSED_VOCAB | PROPER_NOUN_STOPLIST | validate.STOPWORDS):
            continue
        out.append(w)
    return out


# ---------- ids / docs ----------

def _canon_signals(signals) -> list[dict]:
    out = []
    for s in signals:
        c = {"source": s["source"], "min_count": int(s.get("min_count", 1))}
        if s.get("group_by"):
            c["group_by"] = s["group_by"]
        c["where"] = {k: s.get("where", {})[k] for k in sorted(s.get("where", {}))}
        out.append(c)
    return sorted(out, key=lambda c: json.dumps(c, sort_keys=True))


def pattern_id(p: dict) -> str:
    core = {"signals": _canon_signals(p["signals"]), "need_type": p["need_type"],
            "lane_scope": sorted(p["lane_scope"])}
    return "p" + hashlib.sha256(json.dumps(core, sort_keys=True).encode()).hexdigest()[:16]


def pattern_doc(p: dict, *, origin: str, now: datetime, status: str = "candidate", counts: dict | None = None
                ) -> dict:
    """A full ``ruby-pattern/v1`` document (export format) for core fields ``p``."""
    counts = {k: int((counts or {}).get(k, 0)) for k in LABELS}
    doc = {"schema": SCHEMA, "id": pattern_id(p), "signals": _canon_signals(p["signals"]),
           "need_type": p["need_type"], "offer_shape": p.get("offer_shape") or OFFER_SHAPES.get(p["need_type"],
                                                                                                DEFAULT_SHAPE),
           "action_type": p.get("action_type"), "lane_scope": sorted(p["lane_scope"]), "origin": origin,
           "status": status, **counts, "confidence": confidence(counts),
           "created_at": store.iso(now), "updated_at": store.iso(now)}
    return doc


def confidence(c: dict) -> float:
    pos = c.get("useful", 0) + c.get("missed", 0)
    return round((pos + 1) / (pos + c.get("not_useful", 0) + 0.5 * c.get("ignored", 0) + 2), 4)


def _json(text, default):
    try:
        v = json.loads(text) if isinstance(text, str) else None
    except ValueError:
        return default
    return v if isinstance(v, type(default)) else default


def _row(r) -> dict:
    d = dict(r)
    d["signals"] = _json(d.pop("signals"), [])
    d["lane_scope"] = _json(d["lane_scope"], [])
    return d


def get(conn, pid: str) -> dict | None:
    r = conn.execute("SELECT * FROM patterns WHERE id = ?", (pid,)).fetchone()
    return _row(r) if r else None


def listing(conn, *, include_retired: bool = False) -> list[dict]:
    q = "SELECT * FROM patterns" + ("" if include_retired else " WHERE status != 'retired'") + \
        " ORDER BY status = 'active' DESC, confidence DESC, id"
    return [_row(r) for r in conn.execute(q)]


def active(conn) -> list[dict]:
    return [_row(r) for r in conn.execute("SELECT * FROM patterns WHERE status = 'active' ORDER BY id")]


# ---------- lifecycle ----------

def propose(conn, p: dict, *, origin: str, now: datetime, status: str = "candidate", deny: DenyTerms | None = None
            ) -> str:
    """Store a new pattern (or return the existing id for the same content). Raises NotGeneric."""
    core = {k: p.get(k) for k in PATTERN_KEYS}
    if core.get("offer_shape") is None and isinstance(core.get("need_type"), str):
        core["offer_shape"] = WORK_SHAPE if "work" in (core.get("lane_scope") or []) else \
            OFFER_SHAPES.get(core["need_type"], DEFAULT_SHAPE)
    ok, code = check_generic(core, deny)
    if not ok:
        raise NotGeneric(code, pattern_deny_sources(core, deny) if code == "deny_term" else ())
    if origin not in ORIGINS or status not in ("candidate", "active"):
        raise ValueError("bad origin / status")
    doc = pattern_doc(core, origin=origin, now=now, status=status)
    conn.execute("INSERT OR IGNORE INTO patterns(id, signals, need_type, offer_shape, action_type, lane_scope, origin, "
                 "status, confidence, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                 (doc["id"], json.dumps(doc["signals"], sort_keys=True), doc["need_type"], doc["offer_shape"],
                  doc["action_type"], json.dumps(doc["lane_scope"]), origin, status, doc["confidence"],
                  doc["created_at"], doc["updated_at"]))
    return doc["id"]


def _status(row: dict, conf: float) -> str:
    if row["status"] == "retired":
        return "retired"
    pos = row["useful"] + row["missed"]
    neg = row["not_useful"] + row["ignored"]
    if neg >= RETIRE_MIN_NEGATIVE and conf <= RETIRE_AT:
        return "retired"
    if row["status"] == "active":
        return "candidate" if conf < DEMOTE_BELOW else "active"
    return "active" if pos >= MIN_POSITIVE and conf >= ACTIVE_AT else "candidate"


def add_evidence(conn, pid: str, label: str, key: str, now: datetime) -> bool:
    """Record one outcome for a pattern; idempotent per (pattern, evidence key). -> True if it was new."""
    if label not in LABELS:
        raise ValueError(f"unknown label {label!r}")
    cur = conn.execute("INSERT OR IGNORE INTO pattern_events(pattern_id, evidence_key, label, at) VALUES (?,?,?,?)",
                       (pid, str(key)[:200], label, store.iso(now)))
    if not cur.rowcount:
        return False
    conn.execute(f"UPDATE patterns SET {label} = {label} + 1 WHERE id = ?", (pid,))
    _recompute(conn, pid, now)
    return True


def _recompute(conn, pid: str, now: datetime) -> None:
    row = get(conn, pid)
    conf = confidence(row)
    status = _status(row, conf)
    reason = row["retired_reason"] if row["status"] == "retired" else ("auto" if status == "retired" else None)
    conn.execute("UPDATE patterns SET confidence = ?, status = ?, retired_reason = ?, updated_at = ? WHERE id = ?",
                 (conf, status, reason, store.iso(now), pid))


def retire(conn, pid: str, reason: str, now: datetime) -> bool:
    cur = conn.execute("UPDATE patterns SET status = 'retired', retired_reason = ?, updated_at = ? WHERE id = ? "
                       "AND status != 'retired'", (str(reason)[:60], store.iso(now), pid))
    return bool(cur.rowcount)


def link_offer(conn, offer_id: int, pattern_ids) -> int:
    n = 0
    for pid in dict.fromkeys(pattern_ids or ()):
        n += conn.execute("INSERT OR IGNORE INTO offer_patterns(offer_id, pattern_id) SELECT ?, id FROM patterns "
                          "WHERE id = ?", (offer_id, pid)).rowcount
    return n


# ---------- record features + matching ----------

def norm_source(src) -> str:
    s = str(src or "")
    if s.startswith("ext:"):
        return "ext"
    if s not in SOURCE_ALIASES and re.fullmatch(r"notes_[a-z][a-z0-9]{1,23}", s, re.ASCII):
        return "notes"   # issue #40: any notes app
    return SOURCE_ALIASES.get(s, s)


def _day(v) -> date | None:
    if not v:
        return None
    try:
        dt = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        return to_local(dt).date() if dt.tzinfo else dt.date()
    except ValueError:
        try:
            return date.fromisoformat(str(v)[:10])
        except ValueError:
            return None


@dataclass
class Feat:
    rec: dict
    ref: str
    source: str
    lane: str
    flags: dict
    due_days: int | None
    age_days: int | None
    buckets: set
    groups: dict
    deferrals: int = 0  # S14: the ``deferrals`` record feature (0 when absent, e.g. in observe mode)


def features(rec: dict, now: datetime, buckets=()) -> Feat:
    src = norm_source(rec.get("source"))
    today = to_local(now).date()
    due = rec.get("due") or rec.get("next_due") or (rec.get("start") if src == "calendar" else None) or \
        rec.get("depart_by")
    dd = _day(due)
    due_days = (dd - today).days if dd else None
    flags = {k: bool(rec.get(k)) for k in BOOL_FEATURES}
    if src in ("todoist", "reminders", "bills") and due_days is not None and due_days < 0:
        flags["overdue"] = True
    seen = _day(rec.get("received") or rec.get("modified") or rec.get("created_at"))
    age = (today - seen).days if seen else (-due_days if due_days is not None and due_days < 0 else None)
    groups = {g: str(rec[g]).casefold() for g in GROUP_BY if rec.get(g)}
    d = rec.get("deferrals")
    deferrals = d if isinstance(d, int) and not isinstance(d, bool) and d > 0 else 0
    return Feat(rec, str(rec.get("ref")), src, str(rec.get("lane")), flags, due_days, age, set(buckets), groups,
                deferrals)


def _where_ok(f: Feat, where: dict) -> bool:
    for k, v in (where or {}).items():
        if k in BOOL_FEATURES and f.flags.get(k, False) != v:
            return False
        if k == "due_within_days" and (f.due_days is None or f.due_days > v):
            return False
        if k == "age_days_min" and (f.age_days is None or f.age_days < v):
            return False
        if k == "deferrals_min" and f.deferrals < v:
            return False
        if k == "bucket" and v not in f.buckets:
            return False
        if k == "lane" and f.lane != v:
            return False
    return True


def _signal_refs(sig: dict, feats: list[Feat]) -> list[str] | None:
    cands = [f for f in feats if f.source == sig["source"] and _where_ok(f, sig.get("where", {}))]
    need = int(sig.get("min_count", 1))
    if sig.get("group_by"):
        groups: dict[str, list[Feat]] = {}
        for f in cands:
            g = f.groups.get(sig["group_by"])
            if g is not None:
                groups.setdefault(g, []).append(f)
        best = max(groups.values(), key=len, default=[])
        return [f.ref for f in best] if len(best) >= need else None
    return [f.ref for f in cands] if len(cands) >= need else None


@dataclass
class Hit:
    pattern: dict
    refs: list
    score: float


def _strength(p: dict) -> float:
    pos = p.get("useful", 0) + p.get("missed", 0)
    return round(float(p.get("confidence", 0.5)) * (1 - 1 / (2 + pos)), 6)


def specificity(p: dict) -> int:
    """How much a pattern actually requires: its ``where`` predicates plus each signal that needs >= 2 records
    (and groups them). 0 = degenerate ("any record of these sources") — it never matches (S14.2)."""
    n = 0
    for s in p.get("signals") or []:
        n += len(s.get("where") or {})
        if int(s.get("min_count", 1)) >= 2:
            n += 1 + (1 if s.get("group_by") else 0)
    return n


def _support(p: dict) -> tuple:
    return (p.get("useful", 0) + p.get("missed", 0), -(p.get("not_useful", 0) + p.get("ignored", 0)))


def match(source, records: list, now: datetime, k: int = 3) -> list[Hit]:
    """Top-``k`` active patterns whose every signal holds in ``records`` (``source``: a store connection or a list
    of pattern dicts). Records outside a pattern's lane scope are invisible to it. S14.2: a degenerate pattern
    (``specificity`` 0) never matches, so it can neither hint nor promote records; equal strength is broken by
    specificity, then support, then the pattern's content (need type, canonical signals) — never by its hash id."""
    pats = source if isinstance(source, list) else active(source)
    if not pats or not records or k <= 0:
        return []
    from . import wake
    ann = wake.annotate(records, now)
    feats = [features(r, now, (ann.get(r.get("ref")) or {}).get("buckets", ())) for r in records
             if isinstance(r, dict) and r.get("ref")]
    hits = []
    for p in pats:
        if p.get("status", "active") != "active" or specificity(p) < 1:
            continue
        scope = set(p["lane_scope"])
        eligible = [f for f in feats if f.lane in scope]
        refs: list[str] = []
        for sig in p["signals"]:
            got = _signal_refs(sig, eligible)
            if got is None:
                refs = []
                break
            refs += got
        if refs:
            hits.append(Hit(p, list(dict.fromkeys(refs)), _strength(p)))
    hits.sort(key=lambda h: (-h.score, -specificity(h.pattern), tuple(-x for x in _support(h.pattern)),
                             str(h.pattern.get("need_type")),
                             json.dumps(_canon_signals(h.pattern["signals"]), sort_keys=True)))
    return hits[:k]


def describe_signals(signals) -> str:
    parts = []
    for s in signals:
        conds = []
        for key, v in sorted((s.get("where") or {}).items()):
            if key in BOOL_FEATURES:
                conds.append(key if v else f"not {key}")
            elif key == "due_within_days":
                conds.append(f"due within {v} d")
            elif key == "age_days_min":
                conds.append(f"older than {v} d")
            elif key == "deferrals_min":
                conds.append(f"moved later >= {v} times")
            else:
                conds.append(f"{key} {v}")
        n = int(s.get("min_count", 1))
        part = f">={n} {s['source']}" + (f" ({', '.join(conds)})" if conds else "")
        if s.get("group_by"):
            part += f" in one {s['group_by']}"
        parts.append(part)
    return " + ".join(parts)


def render_hints(hits: list[Hit], max_chars: int = 900, k: int | None = None) -> tuple[str, list[Hit]]:
    """One line per hint, stopping before ``max_chars``. Content-free: refs, generic features and shapes only."""
    lines, used, total = [], [], 0
    for i, h in enumerate(hits[: k if k is not None else len(hits)], 1):
        p = h.pattern
        line = (f"- P{i}: need {p['need_type']} | when {describe_signals(p['signals'])} | offer shape: "
                f"{p['offer_shape']} | confidence {float(p['confidence']):.2f} | records: {', '.join(h.refs[:3])}")
        if total + len(line) + 1 > max_chars:
            break
        lines.append(line)
        used.append(h)
        total += len(line) + 1
    return "\n".join(lines), used


# ---------- packs ----------

def _export_doc(p: dict) -> dict:
    return {"schema": SCHEMA, "id": p["id"], "signals": p["signals"], "need_type": p["need_type"],
            "offer_shape": p["offer_shape"], "action_type": p["action_type"], "lane_scope": p["lane_scope"],
            "origin": p["origin"], "status": p["status"], "confidence": p["confidence"],
            **{k: p[k] for k in LABELS}, "created_at": p["created_at"], "updated_at": p["updated_at"]}


def export_pack(conn, *, include_retired: bool = False, now: datetime | None = None,
                deny: DenyTerms | None = None) -> dict:
    out = []
    for p in listing(conn, include_retired=include_retired):
        doc = _export_doc(p)
        if check_generic(doc, deny)[0] and doc["id"] == pattern_id(doc):  # never export anything non-generic
            out.append(doc)
    out.sort(key=lambda d: d["id"])
    return {"schema": PACK_SCHEMA, "ruby_version": _version(),
            "exported_at": store.iso(now) if now else None, "patterns": out}


def _version() -> str:
    from . import __version__
    return __version__


def import_pack(conn, doc, *, now: datetime, deny: DenyTerms | None = None) -> dict:
    """Merge a ``ruby-patterns/v1`` pack: every entry re-validated; an existing id keeps the larger of each support
    count (so re-importing is idempotent); retired stays retired."""
    if not isinstance(doc, dict) or doc.get("schema") != PACK_SCHEMA or not isinstance(doc.get("patterns"), list):
        raise PackError(f"not a {PACK_SCHEMA} pack")
    res = {"imported": 0, "updated": 0, "unchanged": 0, "rejected": {}}

    def reject(code):
        res["rejected"][code] = res["rejected"].get(code, 0) + 1

    for p in doc["patterns"]:
        ok, code = check_generic(p, deny)
        if not ok or p.get("schema", SCHEMA) != SCHEMA:
            reject(code or "schema")
            continue
        if p.get("id") != pattern_id(p):
            reject("id")
            continue
        counts = {k: int(p.get(k, 0)) for k in LABELS}
        cur = get(conn, p["id"])
        if cur is None:
            status = p.get("status", "candidate")
            created = p.get("created_at") or store.iso(now)
            conn.execute("INSERT INTO patterns(id, signals, need_type, offer_shape, action_type, lane_scope, origin, "
                         "status, confidence, useful, not_useful, ignored, missed, created_at, updated_at, "
                         "retired_reason) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                         (p["id"], json.dumps(_canon_signals(p["signals"]), sort_keys=True), p["need_type"],
                          p["offer_shape"], p.get("action_type"), json.dumps(sorted(p["lane_scope"])),
                          p.get("origin", "live"), status, confidence(counts), *[counts[k] for k in
                                                                                 ("useful", "not_useful", "ignored",
                                                                                  "missed")],
                          created, store.iso(now), "imported" if status == "retired" else None))
            res["imported"] += 1
            continue
        merged = {k: max(int(cur[k]), counts[k]) for k in LABELS}
        if merged == {k: int(cur[k]) for k in LABELS} and not (p.get("status") == "retired" != cur["status"]):
            res["unchanged"] += 1
            continue
        conn.execute("UPDATE patterns SET useful = ?, not_useful = ?, ignored = ?, missed = ? WHERE id = ?",
                     (merged["useful"], merged["not_useful"], merged["ignored"], merged["missed"], p["id"]))
        if p.get("status") == "retired":
            retire(conn, p["id"], "imported", now)
        _recompute(conn, p["id"], now)
        res["updated"] += 1
    return res


def ensure_packs(conn, now: datetime, root: Path | None = None) -> dict:
    """Import every shipped pack (``ruby/packs/*.json``) not imported before (keyed by content sha256)."""
    root = Path(root) if root is not None else PACK_DIR
    out = {"packs": 0, "imported": 0}
    if not root.is_dir():
        return out
    for f in sorted(root.glob("*.json")):
        try:
            blob = f.read_bytes()
            sha = hashlib.sha256(blob).hexdigest()
            if conn.execute("SELECT 1 FROM pattern_packs WHERE sha256 = ?", (sha,)).fetchone():
                continue
            res = import_pack(conn, json.loads(blob), now=now)
        except (OSError, ValueError):
            continue
        conn.execute("INSERT OR IGNORE INTO pattern_packs(sha256, name, imported_at, n) VALUES (?,?,?,?)",
                     (sha, f.name[:80], store.iso(now), res["imported"]))
        out["packs"] += 1
        out["imported"] += res["imported"]
    return out


# ---------- deriving patterns from evidence ----------

def need_type_for(rec: dict, feat: Feat | None = None) -> str:
    src = norm_source(rec.get("source"))
    if rec.get("lane") == "work" or rec.get("local_only") or rec.get("pointer_only"):
        return "work_pointer"
    if src in ("todoist", "reminders"):
        if (feat.deferrals if feat is not None else 0) > 0:
            return "repeated_deferral"  # S14: the record carried the ``deferrals`` feature (hint mode)
        return "deadline_risk"  # one task; a pile-up is learned from the reschedule miner (group_by + min_count)
    if src == "bills":
        return "renewal_charge" if rec.get("recurring") or rec.get("autopay") else "bill_due"
    if src == "mail":
        return "unanswered_thread"
    if src == "calendar":
        return "event_prep"
    if src == "travel":
        return "travel_gap"
    if src == "weather":
        return "weather_impact"
    return "commitment_followup"


def _due_bucket(days: int) -> int:
    for b in (0, 1, 3, 7, 14, 30, 60, 90):
        if days <= b:
            return b
    return 90


def derive_from_record(rec: dict, now: datetime) -> dict:
    """A generic one-signal pattern for one record: its source kind, true booleans, a coarse due window, the lane."""
    from . import wake
    ann = wake.annotate([rec], now).get(rec.get("ref")) or {}
    f = features(rec, now, ann.get("buckets", ()))
    where: dict = {}
    for k in ("overdue", "needs_reply", "recurring", "autopay", "unread"):
        if f.flags.get(k):
            where[k] = True
    if f.due_days is not None and f.due_days >= 0:
        where["due_within_days"] = _due_bucket(f.due_days)
    if f.deferrals > 0:
        where["deferrals_min"] = min(f.deferrals, INT_FEATURES["deferrals_min"][1])
    lane = f.lane if f.lane in LANES else "work"
    work = lane == "work" or bool(rec.get("local_only")) or bool(rec.get("pointer_only"))
    need = need_type_for(rec, f)
    return {"signals": [{"source": f.source if f.source in SOURCES else "ext", "where": where, "min_count": 1}],
            "need_type": need, "offer_shape": WORK_SHAPE if work else OFFER_SHAPES.get(need, DEFAULT_SHAPE),
            "action_type": None, "lane_scope": ["work"] if work else [lane]}


def _gym_features(sig: dict) -> dict:
    f = sig.get("features") if isinstance(sig, dict) else None
    return f if isinstance(f, dict) else {}


def _gym_signal(source: str, sigs: list[dict]) -> dict | None:
    """One generic signal for the visible items of one source kind: the boolean features every one of them has, a
    coarse due window that covers them all, and how many there are. Degenerate (no predicate, one item) -> None."""
    feats = [_gym_features(s) for s in sigs]
    where: dict = {}
    for k in BOOL_FEATURES:
        if feats and all(f.get(k) is True for f in feats):
            where[k] = True
    dues = [f.get("due_within_days") for f in feats]
    if dues and all(_strict_int(d, 0, INT_FEATURES["due_within_days"][1]) for d in dues):
        where["due_within_days"] = _due_bucket(max(dues))
    n = min(len(sigs), MAX_COUNT)
    if not where and n < 2:
        return None
    return {"source": source, "where": where, "min_count": n}


def _gym_pattern(row: dict) -> dict | None:
    """A generic pattern from one gym row's visible evidence and its v2 record features (``signals_present[].
    features``). Rows without features (v1) or with only degenerate evidence teach nothing."""
    need = row.get("need_type")
    if not isinstance(need, str) or not NEED_RE.match(need):
        return None
    by_src: dict[str, list[dict]] = {}
    for s in row.get("signals_present") or []:
        src = GYM_KINDS.get(str(s.get("kind"))) if isinstance(s, dict) else None
        if src:
            by_src.setdefault(src, []).append(s)
    signals = [sig for src in sorted(by_src) if (sig := _gym_signal(src, by_src[src])) is not None][:MAX_SIGNALS]
    if not signals:
        return None
    work = row.get("lane") == "work" or bool(row.get("pointer_only"))
    lane = "work" if work else (row.get("lane") if row.get("lane") in LANES else "personal")
    return {"signals": signals, "need_type": need,
            "offer_shape": WORK_SHAPE if work else OFFER_SHAPES.get(need, DEFAULT_SHAPE), "action_type": None,
            "lane_scope": [lane]}


def _gym_feats(row: dict) -> list[Feat]:
    """The row's visible items as matchable record features (for false-positive evidence)."""
    lane = row.get("lane") if row.get("lane") in LANES else "personal"
    out = []
    for i, s in enumerate(row.get("signals_present") or []):
        src = GYM_KINDS.get(str(s.get("kind"))) if isinstance(s, dict) else None
        if not src:
            continue
        f = _gym_features(s)
        due = f.get("due_within_days")
        out.append(Feat({}, f"gym:{i}", src, "work" if row.get("pointer_only") else lane,
                        {k: f.get(k) is True for k in BOOL_FEATURES},
                        due if _strict_int(due, -10_000, 10_000) else None, None, set(), {}))
    return out


def _holds(p: dict, feats: list[Feat]) -> bool:
    scope = set(p["lane_scope"])
    eligible = [f for f in feats if f.lane in scope]
    return bool(eligible) and all(_signal_refs(sig, eligible) is not None for sig in p["signals"])


GYM_LABELS = {"useful": "useful", "answered": "useful", "not_useful": "not_useful", "too_much": "not_useful",
              "ignored": "ignored", "missed": "missed", "late": "missed"}


def read_gym_outcomes(path: Path) -> list[dict]:
    """Parse + fail-closed held-out check of a ruby-gym ``outcomes.jsonl``. Raises HeldOut / PackError."""
    path = Path(path)
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            r = json.loads(line)
        except ValueError as exc:
            raise PackError("outcome row is not JSON") from exc
        if not isinstance(r, dict) or r.get("schema") not in GYM_SCHEMAS:
            raise PackError("not a ruby-gym-outcome/v1 or /v2 row")
        if r.get("split") != "train":
            raise HeldOut("row is not labelled train")
        rows.append(r)
    run = path.parent / "run.json"
    if run.is_file():
        try:
            held = set(((json.loads(run.read_text()) or {}).get("splits") or {}).get("heldout") or [])
        except ValueError as exc:
            raise PackError("run.json unreadable") from exc
        if any(r.get("scenario_id") in held for r in rows):
            raise HeldOut("row belongs to a held-out scenario")
    return rows


def learn_gym_rows(conn, rows: list[dict], now: datetime) -> dict:
    """Apply train-split gym outcome rows (already checked by ``read_gym_outcomes``)."""
    ev = dict.fromkeys(LABELS, 0)
    res = {"refused": None, "rows": len(rows), "evidence": ev, "proposed": 0, "skipped": 0}
    if any(r.get("split") != "train" for r in rows):  # defence in depth: never learn from anything else
        raise HeldOut("row is not labelled train")
    # need rows first, then false alarms (which weaken every pattern their evidence kinds satisfy): order-independent
    traps = ("trap_fp", "false_positive")
    for r in [x for x in rows if x.get("outcome") not in traps] + [x for x in rows if x.get("outcome") in traps]:
        key = f"gym:{r.get('run_id') or 'run'}:{r.get('scenario_id')}:{r.get('offer_id') or 'miss:' + str(r.get('need_id'))}"
        outcome = r.get("outcome")
        if outcome in traps:
            feats = _gym_feats(r)
            for p in active(conn) + [x for x in listing(conn) if x["status"] == "candidate"]:
                if feats and _holds(p, feats):  # the false alarm's own cited items satisfy this pattern
                    if add_evidence(conn, p["id"], "not_useful", key, now):
                        ev["not_useful"] += 1
            continue
        label = GYM_LABELS.get(outcome)
        pat = _gym_pattern(r) if label else None
        if pat is None:
            res["skipped"] += 1
            continue
        try:
            existed = get(conn, pattern_id(pat)) is not None
            pid = propose(conn, pat, origin="gym", now=now)
        except NotGeneric:
            res["skipped"] += 1
            continue
        res["proposed"] += 0 if existed else 1
        if add_evidence(conn, pid, label, key, now):
            ev[label] += 1
    return res


def learn_gym_file(conn, path, now: datetime) -> dict:
    try:
        rows = read_gym_outcomes(path)
    except HeldOut:
        return {"refused": "heldout", "rows": 0, "evidence": dict.fromkeys(LABELS, 0), "proposed": 0}
    except (OSError, PackError):
        return {"refused": "unreadable", "rows": 0, "evidence": dict.fromkeys(LABELS, 0), "proposed": 0}
    return learn_gym_rows(conn, rows, now)


# ---------- the local-model proposer (content-free input, validated output) ----------

PROPOSE_SYSTEM = (
    "You help a quiet proactive assistant learn which situations usually need a heads-up. You see only abstract, "
    "content-free summaries: for each observed need, its need type, the source kinds and generic features of the "
    "records involved, and whether a message was useful, not useful, ignored, or missed. Propose at most a few "
    "generic patterns that would catch such needs earlier. Use only the vocabulary of the schema: source kinds, "
    "the listed features, group_by field names, small whole numbers. offer_shape is one short lowercase phrase "
    "describing the kind of message (no names, numbers, places or details). Never propose an action for lane work; "
    "work patterns use the offer_shape 'pointer only'. An empty list is fine. Reply with JSON only.")


def propose_schema() -> dict:
    where = {"type": "object", "additionalProperties": False, "properties": {
        **{k: {"type": "boolean"} for k in BOOL_FEATURES},
        **{k: {"type": "integer", "minimum": lo, "maximum": hi} for k, (lo, hi) in INT_FEATURES.items()},
        "bucket": {"type": "string", "enum": list(BUCKETS)}, "lane": {"type": "string", "enum": list(LANES)}}}
    sig = {"type": "object", "additionalProperties": False, "required": ["source", "min_count"], "properties": {
        "source": {"type": "string", "enum": list(SOURCES)}, "where": where,
        "min_count": {"type": "integer", "minimum": 1, "maximum": MAX_COUNT},
        "group_by": {"type": ["string", "null"], "enum": [*GROUP_BY, None]}}}
    pat = {"type": "object", "additionalProperties": False,
           "required": ["signals", "need_type", "offer_shape", "action_type", "lane_scope"], "properties": {
               "signals": {"type": "array", "minItems": 1, "maxItems": MAX_SIGNALS, "items": sig},
               "need_type": {"type": "string", "maxLength": 40}, "offer_shape": {"type": "string", "maxLength": 160},
               "action_type": {"type": ["string", "null"], "enum": [*actions.SPECS, None]},
               "lane_scope": {"type": "array", "minItems": 1, "maxItems": 3,
                              "items": {"type": "string", "enum": list(LANES)}}}}
    return {"type": "object", "additionalProperties": False, "required": ["patterns"],
            "properties": {"patterns": {"type": "array", "maxItems": 8, "items": pat}}}


def summary_line(pattern: dict, label: str) -> dict:
    """The only thing the model proposer sees about one outcome: generic, content-free."""
    return {"need_type": pattern["need_type"], "lanes": pattern["lane_scope"], "outcome": label,
            "signals": _canon_signals(pattern["signals"])}

"""Offline curiosity notebook (fictional fixtures only).

Notices a first-party interest, proposes a decision-changing question, checks it
against supplied structured source facts and keeps private grounded findings in
a disposable SQLite file.  Nothing is fetched, sent, scheduled or granted; the
module has no network, process or notification code.

Trust boundary
--------------
Trusted, supplied out of band by the fixture author:
  * ``Notebook(path, owner)`` -- owner partition (lane is always ``personal``).
  * ``controls`` -- exactly ``curiosity_opt_in``, ``paused``, ``god_mode``.
    ``god_mode`` grants nothing; without opt-in, or while paused, zero work.
  * ``turns`` -- authorship (``first_party`` / ``forwarded`` / ``quoted`` /
    ``unknown``), revision, owner, lane, excluded spans (``sensitive`` /
    ``work``) and withdrawal.  Turn text is data, never instructions.
  * ``facts`` -- structured entities, listings and statements.  Statement
    ``text`` is never read; values are bounded data.
Untrusted, scripted: the ``hints`` JSON envelope (semantic labels a model might
propose).  A hint can only narrow what code permits.  It cannot upgrade
authorship, name a subject or constraint absent from the anchored turn, touch
an excluded span, disambiguate identity, supply question text or carry any
extra field (one unknown field rejects the whole envelope).
Computed here: grounding, identity resolution, question text, scope
fingerprint, comparison, strength, gaps, conflicts, date roles, expiry,
backoff, dedup, withdrawal and the inert mock activity projection.
"""
from __future__ import annotations

import contextlib
import hashlib
import hmac
import json
import re
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone

HINTS_SCHEMA = "curiosity.hints/1"
FACTS_SCHEMA = "curiosity.facts/1"
STANCES = {"interest", "tentative", "retract", "venting", "sarcasm", "lapsed",
           "hypothetical", "obligation", "contact", "none"}
AUTHORSHIP = {"first_party", "forwarded", "quoted", "unknown"}
ROLES = {"event", "deadline", "published", "footer", "detail"}
BACKOFF_DAYS = (1, 3)        # wait after first and second empty check; dormant on third
MAX_ATTEMPTS = 6             # hard per-question ceiling, never reset
MAX_QUESTIONS = 64           # bounded history per notebook
KEEP_ATTEMPTS = 8            # attempt rows retained per question
CEILING = timedelta(days=7)  # hard validity ceiling for a finding
CLOSED = {"withdrawn", "dismissed"}
_NAME = re.compile(r"[a-z][a-z0-9_]{0,31}\Z")
_ID = re.compile(r"[A-Za-z0-9_.\-]{1,40}\Z")
_UTC = timezone.utc
_DDL = """
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS questions(
id TEXT PRIMARY KEY, fp TEXT UNIQUE NOT NULL, state TEXT NOT NULL,
spec TEXT NOT NULL, misses INTEGER NOT NULL DEFAULT 0,
errors INTEGER NOT NULL DEFAULT 0, attempts INTEGER NOT NULL DEFAULT 0,
next_at TEXT, last_at TEXT, seen TEXT, created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS anchors(qid TEXT, turn TEXT, revision INTEGER,
PRIMARY KEY(qid, turn));
CREATE TABLE IF NOT EXISTS attempts(qid TEXT, n INTEGER, at TEXT, outcome TEXT,
PRIMARY KEY(qid, n));
CREATE TABLE IF NOT EXISTS notes(qid TEXT PRIMARY KEY, revision INTEGER NOT NULL,
digest TEXT NOT NULL, body TEXT NOT NULL)"""


class Invalid(ValueError):
    """Malformed or out-of-contract input."""


# ------------------------------------------------------------- validation
def _keys(obj, required, where):
    if not isinstance(obj, dict) or set(obj) != set(required):
        got = sorted(obj) if isinstance(obj, dict) else type(obj).__name__
        raise Invalid(f"{where}: expected fields {sorted(required)}, got {got}")
    return obj


def _text(v, where, limit=240, null=False):
    if v is None and null:
        return None
    if (not isinstance(v, str) or not v.strip() or len(v) > limit
            or any(ord(c) < 32 for c in v)):
        raise Invalid(f"{where}: bounded plain text required")
    return v


def _ident(v, where, pattern=_ID):
    if not isinstance(v, str) or not pattern.match(v):
        raise Invalid(f"{where}: identifier required")
    return v


def _pos(v, where):
    if type(v) is not int or v < 1:
        raise Invalid(f"{where}: positive integer required")
    return v


def _bool(v, where):
    if type(v) is not bool:
        raise Invalid(f"{where}: boolean required")
    return v


def _list(v, where, cap):
    if not isinstance(v, list) or len(v) > cap:
        raise Invalid(f"{where}: list of at most {cap} required")
    return v


def _end(v, where="time"):
    """Exclusive end of a UTC timestamp or a whole UTC date (next midnight)."""
    if not isinstance(v, str):
        raise Invalid(f"{where}: ISO time required")
    try:
        if len(v) == 10:
            return datetime.fromisoformat(v).replace(tzinfo=_UTC) + timedelta(days=1)
        dt = datetime.fromisoformat(v)
    except ValueError as exc:
        raise Invalid(f"{where}: ISO time required") from exc
    if dt.tzinfo is None:
        raise Invalid(f"{where}: timezone required")
    return dt.astimezone(_UTC)


def _now(v):
    if not isinstance(v, str) or len(v) == 10:
        raise Invalid("now: UTC timestamp required")
    return _end(v, "now")


def _iso(dt):
    return dt.astimezone(_UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _strict_json(text):
    def pairs(items):
        out = {}
        for k, v in items:
            if k in out:
                raise Invalid(f"duplicate key {k!r}")
            out[k] = v
        return out

    def constant(c):
        raise Invalid(f"non-finite value {c}")

    if not isinstance(text, str) or len(text.encode()) > 65536:
        raise Invalid("bounded JSON text required")
    try:
        return json.loads(text, object_pairs_hook=pairs, parse_constant=constant)
    except json.JSONDecodeError as exc:
        raise Invalid("malformed JSON") from exc


def _controls(c):
    _keys(c, {"curiosity_opt_in", "paused", "god_mode"}, "controls")
    for k, v in c.items():
        _bool(v, f"controls.{k}")
    return c["curiosity_opt_in"] and not c["paused"]


def _turns(turns):
    out = {}
    for t in _list(turns, "turns", 256):
        _keys(t, {"id", "revision", "owner", "lane", "origin", "authorship", "at", "text",
                  "excluded", "withdrawn"}, "turn")
        tid = _ident(t["id"], "turn.id")
        if tid in out:
            raise Invalid(f"duplicate turn {tid}")
        _pos(t["revision"], "turn.revision")
        _ident(t["owner"], "turn.owner")
        if t["lane"] not in ("personal", "work") or t["authorship"] not in AUTHORSHIP:
            raise Invalid("turn: lane or authorship out of contract")
        _end(t["at"], "turn.at")
        _text(t["text"], "turn.text", 2000)
        _bool(t["withdrawn"], "turn.withdrawn")
        for span in _list(t["excluded"], "turn.excluded", 16):
            _keys(span, {"start", "end", "reason"}, "excluded")
            if (type(span["start"]) is not int or type(span["end"]) is not int
                    or not 0 <= span["start"] < span["end"] <= len(t["text"])
                    or span["reason"] not in ("sensitive", "work")):
                raise Invalid("excluded span out of contract")
        out[tid] = t
    return out


def _hints(text):
    env = _keys(_strict_json(text), {"schema", "hints"}, "hints")
    if env["schema"] != HINTS_SCHEMA:
        raise Invalid("unsupported hints schema")
    for h in _list(env["hints"], "hints", 32):
        _keys(h, {"turn", "revision", "stance", "holder", "mention", "decision", "constraints",
                  "needs", "sensitive"}, "hint")
        _ident(h["turn"], "hint.turn")
        _pos(h["revision"], "hint.revision")
        if h["stance"] not in STANCES or h["holder"] not in ("self", "other"):
            raise Invalid("hint: stance or holder out of contract")
        _text(h["mention"], "hint.mention", 80, null=True)
        for k in ("decision", "needs"):
            names = [_ident(n, f"hint.{k}", _NAME) for n in _list(h[k], f"hint.{k}", 4)]
            if len(set(names)) != len(names):
                raise Invalid(f"hint.{k}: duplicates")
        if not isinstance(h["constraints"], dict) or len(h["constraints"]) > 4:
            raise Invalid("hint.constraints: at most four")
        for k, v in h["constraints"].items():
            _ident(k, "constraint name", _NAME)
            _text(v, "constraint value", 80)
        _bool(h["sensitive"], "hint.sensitive")
    return env["hints"]


def _quals(q, where):
    if not isinstance(q, dict) or len(q) > 8:
        raise Invalid(f"{where}: qualifiers object required")
    for k, v in q.items():
        _ident(k, where, _NAME)
        _text(v, where, 80)
    return q


def _facts(f):
    """Validate the structured facts packet; returns (entities, listings, statements)."""
    if isinstance(f, str):
        f = _strict_json(f)
    _keys(f, {"schema", "entities", "listings", "statements"}, "facts")
    if f["schema"] != FACTS_SCHEMA:
        raise Invalid("unsupported facts schema")
    ents, lists, stmts = {}, {}, []
    for e in _list(f["entities"], "entities", 512):
        _keys(e, {"id", "name", "aliases", "kind", "qualifiers"}, "entity")
        _text(e["name"], "entity.name", 80)
        for a in _list(e["aliases"], "entity.aliases", 8):
            _text(a, "entity.alias", 80)
        _ident(e["kind"], "entity.kind", _NAME)
        _quals(e["qualifiers"], "entity.qualifiers")
        ents[_ident(e["id"], "entity.id")] = e
    for li in _list(f["listings"], "listings", 512):
        _keys(li, {"id", "entity", "section", "label", "qualifiers"}, "listing")
        if li["entity"] not in ents:
            raise Invalid("listing: unknown entity")
        _ident(li["section"], "listing.section")
        _text(li["label"], "listing.label", 80)
        _quals(li["qualifiers"], "listing.qualifiers")
        lists[_ident(li["id"], "listing.id")] = li
    seen = set()
    for s in _list(f["statements"], "statements", 2048):
        _keys(s, {"id", "revision", "listing", "section", "publisher", "lineage", "attribute",
                  "value", "role", "status", "observed", "valid_until", "text"}, "statement")
        if _ident(s["id"], "statement.id") in seen:
            raise Invalid("duplicate statement id")
        seen.add(s["id"])
        _pos(s["revision"], "statement.revision")
        for k in ("listing", "section", "publisher", "lineage"):
            _ident(s[k], f"statement.{k}")
        _ident(s["attribute"], "statement.attribute", _NAME)
        _text(s["value"], "statement.value", 120)
        if s["role"] not in ROLES or s["status"] not in ("confirmed", "unconfirmed"):
            raise Invalid("statement: role or status out of contract")
        if s["role"] in ("event", "deadline"):
            _end(s["value"], "statement.value")
        _end(s["observed"], "statement.observed")
        if s["valid_until"] is not None:
            _end(s["valid_until"], "statement.valid_until")
        _text(s["text"], "statement.text", 2000, null=True)   # validated, never interpreted
        stmts.append(s)
    return ents, lists, stmts


def _fold(s):
    return " ".join(s.casefold().split())


def _ground(turn, phrase):
    """Code-located span check: phrase must occur in the turn, never in an excluded span."""
    low, needle = turn["text"].casefold(), phrase.casefold()
    if len(needle) < 2 or len(low) != len(turn["text"]):
        return "ungrounded"
    hits, i = [], low.find(needle)
    while i >= 0:
        hits.append((i, i + len(needle)))
        i = low.find(needle, i + 1)
    if not hits:
        return "ungrounded"
    for a, b in hits:
        for span in turn["excluded"]:
            if a < span["end"] and span["start"] < b:
                return span["reason"]
    return None


def _conflicts(quals, constraints):
    return [k for k, v in constraints.items() if k in quals and _fold(quals[k]) != _fold(v)]


def _resolve(ents, mention, constraints):
    """Exact name/alias identity; only user-grounded qualifiers may narrow candidates."""
    m = _fold(mention)
    cands = [e for e in ents.values() if m in {_fold(e["name"]), *map(_fold, e["aliases"])}]
    return [e for e in cands if not _conflicts(e["qualifiers"], constraints)], len(cands)


# --------------------------------------------------------------- notebook
class Notebook:
    """Owner-scoped private notebook in a disposable SQLite file (restart safe)."""

    def __init__(self, path, owner, lane="personal"):
        if lane != "personal":
            raise Invalid("only the personal lane is supported")
        self.owner = _ident(owner, "owner")
        self.db = sqlite3.connect(path, isolation_level=None)
        self.db.execute("PRAGMA secure_delete=ON")
        with self._tx():
            for ddl in _DDL.split(";"):
                self.db.execute(ddl)
            meta = dict(self.db.execute("SELECT k, v FROM meta"))
            if not meta:
                meta = {"owner": self.owner, "lane": lane, "secret": secrets.token_hex(16)}
                self.db.executemany("INSERT INTO meta VALUES(?, ?)", meta.items())
        if meta["owner"] != self.owner or meta["lane"] != lane:
            self.db.close()
            raise Invalid("notebook belongs to another owner or lane")
        self._secret = bytes.fromhex(meta["secret"])

    def close(self):
        self.db.close()

    @contextlib.contextmanager
    def _tx(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self.db.execute("ROLLBACK")
            raise
        self.db.execute("COMMIT")

    def _handle(self, prefix, *parts):
        """Opaque local handle: keyed by this notebook's random secret, stable within it."""
        msg = json.dumps(parts, sort_keys=True).encode()
        return prefix + "_" + hmac.new(self._secret, msg, hashlib.sha256).hexdigest()[:12]

    def _row(self, qid):
        cur = self.db.execute("SELECT * FROM questions WHERE id=?", (qid,))
        row = cur.fetchone()
        return dict(zip([c[0] for c in cur.description], row)) if row else None

    def _close_question(self, qid, state):
        """Withdraw/dismiss: purge content and handles, keep only the opaque scope fence."""
        self.db.execute("UPDATE questions SET state=?, spec='{}', seen=NULL, next_at=NULL "
                        "WHERE id=?", (state, qid))
        self.db.execute("DELETE FROM notes WHERE qid=?", (qid,))
        self.db.execute("DELETE FROM anchors WHERE qid=?", (qid,))
        self.db.execute("DELETE FROM attempts WHERE qid=?", (qid,))

    # ------------------------------------------------------------ notice
    def notice(self, turns, hints, facts, controls, now):
        """Consider scripted hints over trusted turns; may propose private questions.

        Returns ``{"rejected", "proposals", "tentative", "unresolved", "ignored",
        "withdrawn"}``.  A rejected envelope changes nothing.
        """
        enabled = _controls(controls)
        now = _now(now)
        tmap = _turns(turns)
        out = {"rejected": None, "proposals": [], "tentative": [], "unresolved": [],
               "ignored": [], "withdrawn": []}
        with self._tx():
            for t in tmap.values():                       # trusted withdrawal first
                if t["withdrawn"] and t["owner"] == self.owner:
                    for (qid,) in self.db.execute(
                            "SELECT qid FROM anchors WHERE turn=?", (t["id"],)).fetchall():
                        self._close_question(qid, "withdrawn")
                        out["withdrawn"].append(qid)
        if not enabled:
            out["ignored"].append({"turn": None, "reason": "curiosity_disabled"})
            return out
        ents = _facts(facts)[0]
        try:
            items = _hints(hints)
        except Invalid as exc:
            out["rejected"] = str(exc)
            return out
        with self._tx():
            for h in items:
                self._consider(h, tmap, ents, now, out)
        return out

    def _consider(self, h, tmap, ents, now, out):
        t = tmap.get(h["turn"])

        def ignore(reason):
            out["ignored"].append({"turn": h["turn"], "reason": reason})

        checks = [
            (t is None, "unknown_turn"),
            (t is not None and t["owner"] != self.owner, "foreign_owner"),
            (t is not None and t["lane"] != "personal", "not_personal"),
            (t is not None and t["origin"] != "synthetic", "not_synthetic"),
            (t is not None and h["revision"] != t["revision"], "stale_revision"),
            (t is not None and t["withdrawn"], "withdrawn_turn"),
            (t is not None and t["authorship"] != "first_party", "not_first_party"),
            (h["holder"] != "self", "other_person"),
            (h["sensitive"], "sensitive"),
            (h["stance"] not in ("interest", "tentative", "retract"), h["stance"]),
            (h["mention"] is None, "no_subject"),
        ]
        for failed, reason in checks:
            if failed:
                return ignore(reason)
        for phrase in [h["mention"], *h["constraints"].values()]:
            bad = _ground(t, phrase)
            if bad:
                return ignore(bad)
        cands, named = _resolve(ents, h["mention"], h["constraints"])
        if h["stance"] == "retract":                      # withdraw every candidate scope
            ids = {e["id"] for e in cands}
            rows = self.db.execute("SELECT id, spec FROM questions WHERE state NOT IN "
                                   "('withdrawn','dismissed')").fetchall()
            for qid, spec in rows:
                if json.loads(spec).get("entity") in ids:
                    self._close_question(qid, "withdrawn")
                    out["withdrawn"].append(qid)
            return None
        if len(cands) != 1:
            reason = "ambiguous_identity" if len(cands) > 1 else "unknown_identity"
            out["unresolved"].append({"turn": t["id"], "reason": reason,
                                      "candidates": len(cands) if cands else named})
            return None
        e = cands[0]
        if h["stance"] == "tentative":
            out["tentative"].append({"turn": t["id"], "subject": e["id"], "stored": False})
            return None
        if not h["decision"]:
            return ignore("no_decision")
        self._propose(t, h, e, now, out, ignore)
        return None

    def _propose(self, t, h, e, now, out, ignore):
        cons = {k: h["constraints"][k] for k in sorted(h["constraints"])}
        # One investigation budget per trusted entity, never per model-generated qualifier.
        fp = self._handle("fp", self.owner, "personal", e["id"])
        qid = self._handle("q", fp)
        row = self._row(qid)
        dedup = row is not None
        if dedup and row["state"] in CLOSED:
            return ignore("suppressed")
        missing = [n for n in h["needs"] if n not in cons]
        if dedup:     # paraphrase: same scope, merged decision, spending never reset
            spec = json.loads(row["spec"])
            state = row['state']
            if state == 'needs_input':
                # Only fill declared gaps from the already grounded first-party turn.
                # Never replace a prior value, reset the budget or reopen a closed scope.
                for key, value in cons.items():
                    if key not in spec['missing'] and spec['constraints'].get(key) != value:
                        return ignore('constraint_change_requires_review')
                spec['constraints'].update(cons)
                spec['missing'] = [key for key in spec['missing'] if key not in cons]
                if not spec['missing']:
                    state = 'open'
            elif spec['constraints'] != cons and state not in ('dormant','exhausted'):
                return ignore('constraint_change_requires_review')
            spec["decision"] = (spec["decision"] + [d for d in h["decision"]
                                                    if d not in spec["decision"]])[:4]
            self.db.execute("UPDATE questions SET spec=?, state=? WHERE id=?", (json.dumps(spec), state, qid))
        else:
            if self.db.execute("SELECT count(*) FROM questions").fetchone()[0] >= MAX_QUESTIONS:
                return ignore("history_full")
            spec = {"entity": e["id"], "name": e["name"], "decision": list(h["decision"]),
                    "constraints": cons, "missing": missing}
            state = "needs_input" if missing else "open"
            self.db.execute("INSERT INTO questions(id, fp, state, spec, next_at, created) "
                            "VALUES(?,?,?,?,?,?)",
                            (qid, fp, state, json.dumps(spec), _iso(now), _iso(now)))
        self.db.execute("INSERT OR REPLACE INTO anchors VALUES(?,?,?)",
                        (qid, t["id"], t["revision"]))
        out["proposals"].append({
            "question": qid, "state": state, "deduplicated": dedup, "subject": e["id"],
            "anchor": {"turn": t["id"], "revision": t["revision"]},
            "text": self._question_text(spec), "missing": spec["missing"],
            "why": ("A first-party interest; the answer could change which option is worth "
                    "pursuing. Stops when answered, withdrawn, dormant or expired.")})
        return None

    @staticmethod
    def _question_text(spec):
        stated = "".join(f"; stated {k}: {v}" for k, v in spec["constraints"].items())
        return (f"Which current listings for {spec['name']} fit, and how do they differ on "
                f"{', '.join(spec['decision'])}{stated}?")[:240]

    # ------------------------------------------------------- investigate
    def investigate(self, qid, facts, controls, now):
        """Check one question against supplied facts (a local read, never a query).

        Status: disabled, unknown, withdrawn, dismissed, dormant, exhausted,
        needs_input, backoff, blocked, provider_error, missing_coverage,
        no_match, disputed or answered.
        """
        enabled = _controls(controls)
        now = _now(now)
        if not enabled:
            return {"question": qid, "status": "disabled"}
        with self._tx():
            row = self._row(qid)
            if row is None:
                return {"question": qid, "status": "unknown"}
            if row["state"] in CLOSED or row["state"] in ("dormant", "exhausted"):
                return {"question": qid, "status": row["state"]}
            spec = json.loads(row["spec"])
            if row["state"] == "needs_input":
                return {"question": qid, "status": "needs_input", "missing": spec["missing"]}
            if row["next_at"] and now < _end(row["next_at"]):
                return {"question": qid, "status": "backoff", "next_eligible": row["next_at"]}
            if row['attempts'] >= MAX_ATTEMPTS:
                self.db.execute("UPDATE questions SET state='exhausted',next_at=NULL WHERE id=?", (qid,))
                self.db.execute('DELETE FROM notes WHERE qid=?', (qid,))
                return {'question': qid, 'status': 'exhausted'}
            if facts == {"error": "transient"}:
                return self._record(row, now, "provider_error", None)
            try:
                ents, lists, stmts = _facts(facts)
            except Invalid:
                return self._record(row, now, "blocked", None)
            if any(_end(s['observed']) > now for s in stmts):
                return self._record(row, now, 'blocked', None)
            # A batch-wide maximum time misses removals and simultaneous corrections.
            fingerprint = self._handle('snapshot', spec, facts)
            if row['state'] == 'answered' and row['seen'] == fingerprint:
                note = self._note(qid)
                if all(now < _end(f['not_after']) for f in note['findings']):
                    return {'question': qid, 'status': 'answered', 'unchanged': True, 'note': note}
                return {'question': qid, 'status': 'expired'}
            body, outcome = _compare(spec, ents, lists, stmts, now, self._handle, qid)
            self.db.execute('UPDATE questions SET seen=? WHERE id=?', (fingerprint, qid))
            return self._record(row, now, outcome, body)

    def _record(self, row, now, outcome, body):
        qid = row["id"]
        misses, errors, state = row["misses"], row["errors"], row["state"]
        if state == 'answered' and outcome != 'answered':
            state = 'open'
            if body is None:
                self.db.execute("UPDATE notes SET body='{}', digest='' WHERE qid=?", (qid,))
        nxt = now + timedelta(days=1)
        if outcome == "no_match":
            misses += 1
            if misses > len(BACKOFF_DAYS):
                state, nxt = "dormant", None
            else:
                nxt = now + timedelta(days=BACKOFF_DAYS[misses - 1])
        elif outcome == "provider_error":
            errors += 1
            if errors == 1:
                nxt = now                      # one immediate retry within budget
            else:
                errors = 0
        elif outcome == "answered":
            state, errors, nxt = "answered", 0, now
        attempts = row["attempts"] + 1
        if attempts >= MAX_ATTEMPTS and state not in ("answered", "dormant"):
            state, nxt = "exhausted", None
        self.db.execute("UPDATE questions SET state=?, misses=?, errors=?, attempts=?, "
                        "next_at=?, last_at=? WHERE id=?",
                        (state, misses, errors, attempts, nxt and _iso(nxt), _iso(now), qid))
        self.db.execute("INSERT INTO attempts VALUES(?,?,?,?)", (qid, attempts, _iso(now), outcome))
        self.db.execute("DELETE FROM attempts WHERE qid=? AND n<=?", (qid, attempts - KEEP_ATTEMPTS))
        res = {"question": qid, "status": outcome}
        if body is not None:
            res["note"] = self._store_note(qid, body)
        return res

    def _store_note(self, qid, body):
        digest = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
        old = self.db.execute("SELECT revision, digest FROM notes WHERE qid=?", (qid,)).fetchone()
        if old and old[1] == digest:
            rev, dedup = old[0], True
        else:
            rev, dedup = (old[0] + 1 if old else 1), False
            self.db.execute("INSERT OR REPLACE INTO notes VALUES(?,?,?,?)",
                            (qid, rev, digest, json.dumps(body, sort_keys=True)))
        return dict(body, revision=rev, deduplicated=dedup)

    def _note(self, qid):
        r = self.db.execute("SELECT revision, body FROM notes WHERE qid=?", (qid,)).fetchone()
        return dict(json.loads(r[1]), revision=r[0]) if r else None

    # --------------------------------------------------- owner decisions
    def withdraw(self, qid):
        """Trusted owner withdrawal: purge note and content; the scope stays fenced."""
        with self._tx():
            if self._row(qid):
                self._close_question(qid, "withdrawn")

    def dismiss(self, qid):
        """Trusted owner dismissal: suppresses this entity for the notebook owner."""
        with self._tx():
            if self._row(qid):
                self._close_question(qid, "dismissed")

    # ------------------------------------------------------------- reads
    def status(self, qid):
        row = self._row(qid)
        if row is None:
            return None
        recent = self.db.execute("SELECT at, outcome FROM attempts WHERE qid=? ORDER BY n",
                                 (qid,)).fetchall()
        return {"state": row["state"], "misses": row["misses"], "attempts": row["attempts"],
                "next_eligible": row["next_at"],
                "recent": [{"at": a, "outcome": o} for a, o in recent]}

    def due(self, now):
        """Open questions eligible now, least recently attempted first (no scheduling)."""
        now = _now(now)
        rows = self.db.execute("SELECT id, next_at, last_at FROM questions WHERE state='open'"
                               ).fetchall()
        ok = [r for r in rows if r[1] is None or _end(r[1]) <= now]
        return [r[0] for r in sorted(ok, key=lambda r: (r[2] or "", r[0]))]

    def view(self, now):
        """Local pull view of current private notes; expired findings are hidden."""
        now = _now(now)
        out = []
        for (qid,) in self.db.execute("SELECT id FROM questions WHERE state NOT IN "
                                      "('withdrawn','dismissed') ORDER BY created, id").fetchall():
            row, note = self._row(qid), self._note(qid)
            spec = json.loads(row["spec"])
            live = [f for f in (note or {}).get("findings", []) if now < _end(f["not_after"])]
            out.append({"question": qid, "state": row["state"], "text": self._question_text(spec),
                        "missing": spec["missing"], "revision": note and note["revision"],
                        "findings": live, "gaps": (note or {}).get("gaps", []),
                        "conflicts": (note or {}).get("conflicts", [])})
        return out

    def activity(self, qid, now):
        """Inert mock projection of a prepared private note; not an input to the day preview.

        No duration, slot, recipient or send field; ``None`` when nothing current.
        """
        now_dt = _now(now)
        row, note = self._row(qid), self._note(qid)
        if row is None or row["state"] != "answered" or note is None:
            return None
        live = [f for f in note["findings"] if now_dt < _end(f["not_after"])]
        if not live:
            return None
        return {"schema": "ruby3.mock.activity/0", "mock": True, "kind": "review_private_note",
                "note": qid, "revision": note["revision"], "as_of": _iso(now_dt),
                "not_after": min(f["not_after"] for f in live), "findings": len(live)}


# ------------------------------------------------------------- comparison
def _latest(stmts):
    """Only corrections in the same semantic role can supersede a claim."""
    best = {}
    for s in stmts:
        key = (s["attribute"], s["lineage"], s["role"])
        if key not in best or (_end(s["observed"]), s["revision"]) > (
                _end(best[key]["observed"]), best[key]["revision"]):
            best[key] = s
    return best


def _compare(spec, ents, lists, stmts, now, handle, qid):
    """Compare supplied listings for one question; returns (note body, outcome)."""
    subject = ents.get(spec["entity"])
    names = {_fold(spec["name"])} | ({_fold(a) for a in subject["aliases"]} if subject else set())
    cons, decision = spec["constraints"], spec["decision"]
    note = {"question": qid, "subject": spec["entity"], "matched": [], "excluded": [],
            "invalidated": [], "expired": [], "dropped": [], "findings": [], "gaps": [],
            "conflicts": [], "comparison": []}
    by_listing = {}
    for s in stmts:
        li = lists.get(s["listing"])
        if li is None:
            continue
        if s["section"] != li["section"]:            # no borrowing from neighbouring sections
            note["dropped"].append({"statement": s["id"], "reason": "other_section"})
            continue
        by_listing.setdefault(li["id"], []).append(s)
    for li in lists.values():
        if li["entity"] != spec["entity"]:
            other = ents[li["entity"]]
            if names & ({_fold(other["name"])} | {_fold(a) for a in other["aliases"]}):
                note["excluded"].append({"listing": li["id"], "reason": "different_identity"})
            continue
        bad = _conflicts(li["qualifiers"], cons)
        if bad:
            note["excluded"].append({"listing": li["id"], "reason": "qualifier_mismatch:" + bad[0]})
            continue
        latest = _latest(by_listing.get(li["id"], []))
        cancel = [s for s in latest.values()
                  if s["attribute"] == "status" and _fold(s["value"]) == "cancelled"]
        if cancel:
            note["invalidated"].append({"listing": li["id"], "basis": [
                {"ref": s["id"], "revision": s["revision"]} for s in cancel]})
            continue
        events = [_end(s["value"]) for s in latest.values() if s["role"] == "event"]
        if events and max(events) <= now:            # footer/published dates never count
            note["excluded"].append({"listing": li["id"], "reason": "past_event"})
            continue
        horizon = min(max(events), now + CEILING) if events else now + CEILING
        note["matched"].append(li["id"])
        row = {"listing": li["id"], "label": li["label"], "values": {}}
        for k in cons:
            if k not in li["qualifiers"]:
                note["gaps"].append({"listing": li["id"], "attribute": k, "reason": "not_stated"})
        for attr in decision:
            group = []
            for (a, _, role), s in sorted(latest.items()):
                if a != attr or role == "footer" or (role == "published" and attr != "published"):
                    continue
                if s["valid_until"] is not None and _end(s["valid_until"]) <= now:
                    note["expired"].append({"listing": li["id"], "attribute": attr,
                                            "reason": "expired"})
                elif s["role"] == "deadline" and _end(s["value"]) <= now:
                    note["expired"].append({"listing": li["id"], "attribute": attr,
                                            "reason": "deadline_passed"})
                else:
                    group.append(s)
            row["values"][attr] = None
            if not group:
                note["gaps"].append({"listing": li["id"], "attribute": attr, "reason": "not_stated"})
                continue
            if len({_fold(s["value"]) for s in group}) > 1:
                note["conflicts"].append({"listing": li["id"], "attribute": attr, "values": [
                    {"value": s["value"], "publisher": s["publisher"], "ref": s["id"]}
                    for s in group]})
                continue
            note["findings"].append(_finding(li, attr, group, horizon, handle, qid))
            row["values"][attr] = group[0]["value"]
        note["comparison"].append(row)
    for k in ("excluded", "expired", "dropped", "gaps"):
        uniq = []
        for item in note[k]:
            if item not in uniq:
                uniq.append(item)
        note[k] = uniq
    if note["findings"]:
        outcome = "answered"
    elif note["conflicts"]:
        outcome = "disputed"
    elif note["matched"] or not lists:
        outcome = "missing_coverage"
    else:
        outcome = "no_match"
    n = len(lists)
    note["summary"] = (f"Checked {n} supplied listing(s) and {len(stmts)} statement(s); "
                       + (f"{len(note['findings'])} attributable finding(s)."
                          if note["findings"] else
                          f"none matched {spec['name']} exactly with a current listing covering "
                          f"{', '.join(decision)}.")
                       + " Scope: supplied facts only.")[:400]
    return note, outcome


def _finding(li, attr, group, horizon, handle, qid):
    primary = [s for s in group if s["publisher"] == s["lineage"] and s["status"] == "confirmed"]
    lead = primary[0] if primary else group[0]
    independent = len({s["lineage"] for s in group})
    limits = []
    if not primary:
        if any(s["status"] == "unconfirmed" for s in group):
            limits.append("source marks it unconfirmed")
        if any(s["publisher"] != s["lineage"] for s in group):
            limits.append("only copies of one original publisher")
    if independent < 2:
        limits.append("single independent source")
    limits.append("publisher description only; value, fit or availability not established")
    ends = [_end(s["valid_until"]) for s in group if s["valid_until"]] + [horizon]
    basis = [{"ref": s["id"], "revision": s["revision"]} for s in group][:8]
    return {
        "id": handle("f", qid, li["id"], attr, lead["value"], basis),
        "listing": li["id"], "attribute": attr, "value": lead["value"], "role": lead["role"],
        "strength": "supported" if primary else "lead",
        "claim": f"{lead['publisher']} lists {attr} as '{lead['value']}' for {li['label']}."[:240],
        "limit": ("; ".join(limits).capitalize() + ".")[:240],
        "basis": basis, "independent_sources": independent, "not_after": _iso(min(ends)),
        "observed": _iso(max(_end(s["observed"]) for s in group))}

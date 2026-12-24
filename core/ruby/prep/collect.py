"""PLAN-R3 T6 / RC7: Ruby's side of a prep lookup -- issue (grant + request), collect, expire, deliver, ready.

- :func:`issue_request` is the ONLY code that creates a prep request. It needs the authenticated reply's ``source``
  (as for every Hands grant) and the hash of the parameters the user was shown; it re-checks the parameters and the
  origin, enforces the daily cap, writes the single-use grant file first, then the request file, and records both
  in the prep tables. Nothing in :func:`collect` can reach it: a response can never create a request or an action.
- :func:`collect` (one call per tick, beside ``acting.collect``): reads the response file of each OPEN request
  Ruby issued; accepts it once, only if :func:`ruby.prep.protocol.parse_response` passes against Ruby's own row
  (request id, kind, parameter hash, approved city); stores the typed fields in ``prep_results`` (never ``offers``);
  expires unanswered requests; sends the result message, or exactly one "did not complete" notice, with
  ``sender.send_text`` after a ``caps.global_claim``, under the fixed label, the domain as plain text.
- :func:`ready` is the only view for models and chat context: ``{kind, age_min, request_id}``, content-free;
  :func:`prompt_section` renders it (and the user-set lookup city) for the judge.
- T6b, the ``event_lookup`` suggestion: :func:`check_suggestion` (the judge's ``{item_ref, name, city}`` against the
  offer's own item, in code), :func:`bind_offer` (the shown parameters and their hash, stored with the delivered
  offer) and :func:`accept_by_message` (a reply ``go`` to that message -> :func:`issue_request` with the reply's
  authenticated source; the only caller of it).
"""
from __future__ import annotations

import json
import os
import secrets
import stat
from datetime import datetime, timedelta
from pathlib import Path

from .. import store
from ..hands import authority, protocol as hands_protocol, queue as hqueue
from ..schedule import to_local, to_utc
from . import heartbeat
from . import protocol as pp
from . import store as ps

QUEUE_ENV = "RUBY_PREP_QUEUE"
QUEUE_DIRS = ("incoming", "responses", "grants", "grants/used")
MANIFEST = "prep-manifest.json"  # prepctl's install marker (``prepctl.paths(home)["manifest"]``)
MANIFEST_MAX_BYTES = 1 << 20
CITY_FILE = "prep_lookup.json"
CITY_SCHEMA = "ruby-prep-lookup/v1"
DAILY_REQUEST_CAP = 3            # requests issued per local day, whatever the level (code, not the model)
DELIVERY_WINDOW = timedelta(hours=24)
READY_WINDOW = timedelta(hours=24)
SURFACE = "prep"
SEND_KIND = "prep"               # an unlisted caps kind: always counted in the one global budget
HEARTBEAT_MAX_AGE = timedelta(minutes=10)   # F4: the worker polls every minute 08:00-22:59 (jobs/prep.json)


class IssueError(RuntimeError):
    """A refused request, with a short content-free code; nothing was written."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


# ---------------------------------------------------------------- where the prep profile lives

def queue_root(data) -> Path:
    """``RUBY_PREP_QUEUE`` (tests / ops) else the sibling profile ``<root>/profiles/ruby-prep/workspace/queue``.
    Ruby never creates it; the prep installer (T7) does."""
    env = os.environ.get(QUEUE_ENV)
    if env:
        return Path(env).expanduser()
    return Path(data).expanduser().parent.parent / "ruby-prep" / "workspace" / "queue"


def marker(data) -> Path:
    """The prep installer's marker: ``prepctl.paths(home)["manifest"]``, the manifest in the prep profile's workspace,
    which is the queue root's parent (``<root>/profiles/ruby-prep/workspace/prep-manifest.json`` by default)."""
    return queue_root(data).parent / MANIFEST


def installed(data) -> bool:
    """The prep profile is installed: the installer's manifest marker is a regular file holding a JSON object, and
    the prep queue exists as real directories. Read once per tick by the caller; any doubt means False."""
    try:
        m = marker(data)
        if m.is_symlink() or not m.is_file() or m.stat().st_size > MANIFEST_MAX_BYTES:
            return False
        if not isinstance(json.loads(m.read_text(encoding="utf-8")), dict):
            return False
        root = queue_root(data)
        return all(authority._real_dir(root / d) and not (root / d).is_symlink() for d in ("", *QUEUE_DIRS))
    except Exception:  # noqa: BLE001 -- any doubt: not installed
        return False


def available(data, now: datetime) -> bool:
    """F4: lookups may be offered / issued: :func:`installed` AND the worker's heartbeat in the prep queue is fresh
    (``heartbeat.fresh`` within :data:`HEARTBEAT_MAX_AGE`). A paused install never polls, so it offers nothing.
    Read once per tick by the caller; any doubt means False."""
    try:
        return installed(data) and heartbeat.fresh(queue_root(data), now, HEARTBEAT_MAX_AGE)
    except Exception:  # noqa: BLE001 -- any doubt: not available
        return False


def load_city(data) -> str | None:
    """The one user-set city (``<data>/prep_lookup.json``: exactly ``{"schema", "city"}``), or None on any doubt."""
    try:
        path = Path(data) / CITY_FILE
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 1024:
            return None
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return None
    if not isinstance(doc, dict) or set(doc) != {"schema", "city"} or doc["schema"] != CITY_SCHEMA:
        return None
    return doc["city"] if pp.check_param("city", doc["city"]) is None else None


# ---------------------------------------------------------------- the user's own web-lookup switch (#37)

LOOKUPS_KEY = "web_lookups"     # config.json: {"on": bool, "set_by", "set_at"}; absent = never chosen


def lookups_choice(data) -> bool | None:
    """The user's web-lookup switch: True / False, or None when never chosen (then the earlier rule applies: lookups
    rode on Todoist changes at ``ask``, so an existing setup keeps exactly what it had). Any doubt reads as off."""
    from .. import paths
    try:
        raw = paths._read_config(Path(data))
    except (paths.ConfigError, OSError):
        return False
    if LOOKUPS_KEY not in raw:
        return None
    block = raw[LOOKUPS_KEY]
    return block["on"] if isinstance(block, dict) and type(block.get("on")) is bool else False


def set_lookups(data, on: bool, *, by: str, now: datetime) -> dict:
    """Turn web lookups on or off (``rubyctl lookups on|off``). Stamped and logged like the other switches. It needs
    no task list and no ``ruby-hands``; lookups still need the ``ruby-prep`` profile to search."""
    from .. import paths
    if type(on) is not bool or not str(by or "").strip() or now.tzinfo is None:
        raise ValueError("lookups switch needs on/off, a non-empty 'by' and an aware time")
    d = Path(data)
    d.mkdir(parents=True, exist_ok=True)
    raw = paths._read_config(d)
    at = now.isoformat(timespec="seconds")
    raw[LOOKUPS_KEY] = {"on": on, "set_by": str(by).strip(), "set_at": at}
    paths._write_config(d, raw)
    paths._history(d, {"at": at, "web_lookups": "on" if on else "off", "by": raw[LOOKUPS_KEY]["set_by"],
                       "via": "rubyctl"})
    return raw[LOOKUPS_KEY]


# ---------------------------------------------------------------- issue (the authenticated reply only)

def issue_request(conn, data, *, item: dict, params: dict, source, now: datetime, shown_sha256: str,
                  categories=(), prep_city=None, related=()) -> str:
    """Create one request and its single-use grant from a verified acceptance. ``source`` is the authenticated
    reply's ``{chat_id, message_id, user_id}`` (``issuer.channel_source``); ``shown_sha256`` is
    :func:`ruby.prep.protocol.params_hash` of the parameters in the message the user accepted. -> request id.
    The categories connected with ``item`` now (:func:`connected_categories`, ``related``: the offer's refs) are
    checked with ``categories``. Raises :class:`IssueError` (nothing written to the tables, no request file) on any
    refusal."""
    from .. import controls, issuer
    if now.tzinfo is None:
        raise IssueError("naive_now")
    categories = (*(categories or ()), *connected_categories(conn, item, related))
    code = pp.check_lookup(item, params, categories=categories, prep_city=prep_city)
    if code:
        raise IssueError(code)
    sha = pp.params_hash(params)
    if shown_sha256 != sha:
        raise IssueError("params_changed")
    src = issuer.valid_source(source)
    if src is None:
        raise IssueError("no_grant_source")
    if controls.settings_fail_closed(conn, now):
        raise IssueError("settings_invalid")
    if not installed(data):
        raise IssueError("not_installed")
    if not available(data, now):
        raise IssueError("not_running")              # F4: the worker stopped (or never ran) since the offer
    root = queue_root(data)
    day = to_local(now).date().isoformat()
    expires = now + pp.REQUEST_TTL
    rid = "prep-" + secrets.token_hex(12)
    with ps.tx(conn):
        today, on = store.on_day(now, "created_at")
        n = conn.execute(f"SELECT count(*) FROM prep_requests WHERE {today}", on).fetchone()[0]
        if n >= DAILY_REQUEST_CAP:
            raise IssueError("daily_cap")
        try:
            grant = authority.build_grant(request_id=rid, action_type=pp.ACTION_TYPE, params=params, source=src,
                                          now=now, expires_at=expires)
            doc = pp.request_doc(request_id=rid, params=params, grant_id=grant["grant_id"],
                                 created_at=store.iso(now), expires_at=store.iso(expires))
            conn.execute("INSERT INTO prep_grants(grant_id, request_id, kind, params_sha256, issued_at, expires_at, "
                         "chat_id, message_id, user_id) VALUES (?,?,?,?,?,?,?,?,?)",
                         (grant["grant_id"], rid, pp.KIND, sha, store.iso(now), store.iso(expires),
                          src["chat_id"], src["message_id"], src["user_id"]))
            conn.execute("INSERT INTO prep_requests(request_id, kind, params, params_sha256, item_ref, grant_id, "
                         "created_at, expires_at, local_date) VALUES (?,?,?,?,?,?,?,?,?)",
                         (rid, pp.KIND, json.dumps(params, ensure_ascii=False, sort_keys=True), sha,
                          str(item.get("ref"))[:96] if item.get("ref") else None, grant["grant_id"],
                          store.iso(now), store.iso(expires), day))
            issuer.publish(root, grant)        # the grant first (issuer stays the only Ruby grant writer)
            hqueue.enqueue(root, doc)
        except (issuer.IssueError, authority.GrantError, hqueue.QueueUnavailable, ValueError, OSError) as exc:
            raise IssueError("queue_unavailable") from exc
    return rid


# ---------------------------------------------------------------- collect

def _read(root: Path, request_id: str):
    """-> None (no response yet) | bytes (at most MAX_RESPONSE_BYTES + 1: oversize is detected, never read whole)."""
    path = root / "responses" / f"{request_id}.json"
    try:
        info = path.lstat()
    except OSError:
        return None
    if not stat.S_ISREG(info.st_mode):
        return b"\x00" * (pp.MAX_RESPONSE_BYTES + 1)      # a link / directory in its place: refused as oversize
    try:
        fd = authority.open_nofollow(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
    except OSError:
        return None
    try:
        return os.read(fd, pp.MAX_RESPONSE_BYTES + 1)
    finally:
        os.close(fd)


def _age(now: datetime, at: str | None) -> timedelta:
    return to_utc(now) - to_utc(datetime.fromisoformat(at)) if at else timedelta(0)


def _send(conn, data, cfg, text: str, ref: str, now: datetime, transport, on_claim) -> tuple[str, str | None]:
    """One fixed-label text through Ruby's gates: live (pilot, no HOLD, firewall), the unchanged validator,
    credentials, ``caps.global_claim``, then one ``sender.send_text``. -> (outcome, message id)."""
    from .. import caps, paths, sender, validate
    from ..dayplan import driver
    if not driver.live_ok(data, cfg):
        return "suppressed", None
    if (len(text) > pp.MESSAGE_LIMIT or "\n" in text or "\r" in text
            or not validate.validate(text, kind="offer", item={"lane": "personal", "source": SURFACE},
                                     records=[]).ok):
        return "refused", None
    try:
        creds = sender.load_credentials(paths.profile_home(Path(data)))
    except sender.CredentialsError:
        return "suppressed", None
    channel = "imessage" if creds.channel == "imessage" else "telegram"
    if caps.global_claim(conn, now, surface=SURFACE, kind=SEND_KIND, ref=ref, channel=channel) is not None:
        return "suppressed", None
    on_claim()
    res = sender.send_text(creds, text, transport or sender.urllib_transport, now=now, data=Path(data), ref=ref,
                           conn=conn)
    if res.state == "held":                                   # known not sent: the budget slot is given back
        caps.release_unsent(conn, surface=SURFACE, ref=ref, now=now)
        return "held", None
    return ("sent", str(res.message_id)) if res.confirmed else ("unconfirmed", None)


def _deliver(conn, data, cfg, now, transport, *, table, key, col, at_col, ident, text, counts) -> None:
    def mark(state, mid=None):
        extra = ", message_id = ?" if table == "prep_results" else ""
        args = [state, store.iso(now)] + ([mid] if table == "prep_results" else []) + [ident]
        conn.execute(f"UPDATE {table} SET {col} = ?, {at_col} = ?{extra} WHERE {key} = ?", args)

    out, mid = _send(conn, data, cfg, text, f"prep:{ident}"[:64], now, transport, lambda: mark("sending"))
    if out in ("sent", "unconfirmed", "refused"):
        mark(out, mid)
    elif out == "held":
        mark("pending" if table == "prep_results" else "due")
    counts[out if out != "held" else "suppressed"] += 1


def collect(conn, data, cfg: dict, now: datetime, transport=None) -> dict:
    """Every tick: responses for open requests, expiry, result messages and notices. Never raises for a missing
    queue; creates no table on a store that never issued a lookup."""
    counts = dict.fromkeys(("accepted", "rejected", "expired", "sent", "unconfirmed", "suppressed", "refused",
                            "dropped"), 0)
    if not ps.exists(conn):
        return counts
    root = queue_root(data)
    at = store.iso(now)
    for row in conn.execute("SELECT * FROM prep_requests WHERE state = 'open' ORDER BY created_at").fetchall():
        raw = _read(root, row["request_id"])
        if raw is None:
            continue
        params = json.loads(row["params"])
        code, parsed = pp.parse_response(raw, request_id=row["request_id"], params_sha256=row["params_sha256"],
                                         city=params["city"])
        with ps.tx(conn):
            state, notice = ("answered", "none") if code is None else ("rejected", "due")
            if conn.execute("UPDATE prep_requests SET state = ?, closed_at = ?, close_code = ?, notice = ? "
                            "WHERE request_id = ? AND state = 'open'",
                            (state, at, code, notice, row["request_id"])).rowcount != 1:
                continue                                          # accepted once: already closed
            if code is not None:
                ps.log(conn, row["request_id"], code, at)
                counts["rejected"] += 1
                continue
            if parsed["status"] == "failed":                      # the worker gave up: the one notice, no result
                conn.execute("UPDATE prep_requests SET notice = 'due', close_code = 'failed' WHERE request_id = ?",
                             (row["request_id"],))
            res = parsed["result"] or {}
            conn.execute("INSERT INTO prep_results(request_id, status, date, venue, city, domain, received_at, "
                         "delivery) VALUES (?,?,?,?,?,?,?,?)",
                         (row["request_id"], parsed["status"], res.get("date"), res.get("venue"), res.get("city"),
                          parsed["domain"], at, "pending" if parsed["status"] != "failed" else "none"))
            counts["accepted"] += 1
    with ps.tx(conn):
        counts["expired"] = conn.execute(
            "UPDATE prep_requests SET state = 'expired', closed_at = ?, close_code = 'expired', notice = 'due' "
            "WHERE state = 'open' AND expires_at <= ?", (at, at)).rowcount
    for r in conn.execute("SELECT r.*, q.params FROM prep_results r JOIN prep_requests q USING (request_id) "
                          "WHERE r.delivery = 'pending' ORDER BY r.id").fetchall():
        if _age(now, r["received_at"]) >= DELIVERY_WINDOW:
            conn.execute("UPDATE prep_results SET delivery = 'dropped', delivered_at = ? WHERE id = ?", (at, r["id"]))
            counts["dropped"] += 1
            continue
        params = json.loads(r["params"])
        text = (pp.render_result(params, {"date": r["date"], "venue": r["venue"]}, r["domain"])
                if r["status"] == "found" else pp.render_not_found(params))
        _deliver(conn, data, cfg, now, transport, table="prep_results", key="id", col="delivery",
                 at_col="delivered_at", ident=r["id"], text=text, counts=counts)
        if conn.execute("SELECT delivery FROM prep_results WHERE id = ?", (r["id"],)).fetchone()[0] == "refused":
            conn.execute("UPDATE prep_requests SET notice = 'due' WHERE request_id = ? AND notice = 'none'",
                         (r["request_id"],))                        # the validator refused it: the fixed notice
    for q in conn.execute("SELECT * FROM prep_requests WHERE notice = 'due' ORDER BY created_at").fetchall():
        if _age(now, q["closed_at"] or q["created_at"]) >= DELIVERY_WINDOW:
            conn.execute("UPDATE prep_requests SET notice = 'dropped', notice_at = ? WHERE request_id = ?",
                         (at, q["request_id"]))
            counts["dropped"] += 1
            continue
        _deliver(conn, data, cfg, now, transport, table="prep_requests", key="request_id", col="notice",
                 at_col="notice_at", ident=q["request_id"], text=pp.render_notice(json.loads(q["params"])),
                 counts=counts)
    return counts


# ---------------------------------------------------------------- T6b: the event_lookup suggestion

SUGGESTION_KEYS = frozenset({"item_ref", "name", "city"})
ACCEPT_WINDOW = timedelta(hours=24)      # the ask-level reply window (``acting.ASK_WINDOW``)
ACCEPT_CONFIRM = ('Okay, sending exactly those words to the search service. The answer will come marked '
                  f'"{pp.LABEL}".')
REFUSED_CONFIRM = "Not sent: the lookup could not be started."


def connected_refs(item, related=()) -> list[str]:
    """RC11 (1): the refs a lookup's item stands for: its own ref, event ref and cited refs (``cooldown._keys``), plus
    the judge's related refs for the offer (at the reply: the offer's recorded topic refs, :func:`_offer_refs`)."""
    rec = item if isinstance(item, dict) else {}
    out: list[str] = []
    for v in [rec.get("ref"), rec.get("event_ref"), *(rec.get("cited_refs") or []), *(related or [])]:
        if isinstance(v, str) and v.strip() and v.strip() not in out:
            out.append(v.strip())
    return out


def _has_table(conn, name: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)).fetchone() is not None


def _evidence_item(conn, ref) -> str | None:
    """The item a learned fact's evidence ref is reliably about, or None when the store records none: only a user
    answer to a question (``question:<id>`` -> ``questions.item_ref``) or to a profile ask (``ask:<id>`` ->
    ``asks.candidate_ref``) names one. Memory, session and notes refs name a note, never an item."""
    kind, _, ident = str(ref).partition(":")
    if not ident.isdigit():
        return None
    sql = {"question": "SELECT item_ref AS ref FROM questions WHERE id = ?",
           "ask": "SELECT candidate_ref AS ref FROM asks WHERE id = ?"}.get(kind)
    row = conn.execute(sql, (int(ident),)).fetchone() if sql else None
    return row["ref"] if row is not None and row["ref"] else None


def connected_categories(conn, item, related=()) -> tuple[str, ...]:
    """RC11 (1), gate finding F-T10-2: the categories of every learned fact, goal and question connected with the
    lookup's item (:func:`connected_refs`), for :func:`ruby.prep.protocol.check_lookup`. Read only.

    - question: a ``questions`` row about one of the refs (any state, shadow too);
    - goal: a goal not deleted with a progress entry whose ``ref`` is one of the refs (goals are never shown to the
      judge; an entry ref is the only link the store records);
    - learned fact (active): connected ONLY when the store links it to the item: at least one evidence ref names one
      of the refs (:func:`_evidence_item`: an answer to a question, or a profile ask, about it). F7 (owner decision
      2026-12-21): a fact with no item link (learned from memory, sessions or general conversation) is not connected,
      so one health fact Ruby knows about the user in general does not turn lookups off for unrelated items.
    Any error reading the store returns ``("health",)``: doubt refuses."""
    try:
        from .. import learned
        refs = connected_refs(item, related)
        cats: set = set()
        for ref in refs:
            cats.update(r["category"] for r in conn.execute("SELECT category FROM questions WHERE item_ref = ?",
                                                            (ref,)))
        for f in learned.active_facts(conn):
            try:
                ev = json.loads(f["evidence_ref"]) if f["evidence_ref"] else []
            except (TypeError, ValueError):
                ev = [f["evidence_ref"]]
            named = {_evidence_item(conn, e) for e in (ev if isinstance(ev, list) else [ev])}
            if named & set(refs):                     # a source the store links to this item
                cats.add(f["category"])
        if refs and _has_table(conn, "goals") and _has_table(conn, "goal_entries"):
            marks = ",".join("?" * len(refs))
            cats.update(r["category"] for r in conn.execute(
                "SELECT DISTINCT g.category FROM goals g JOIN goal_entries e ON e.goal_id = g.id "
                f"WHERE g.status != 'deleted' AND e.ref IN ({marks})", refs))
        return tuple(sorted(c for c in cats if isinstance(c, str)))
    except Exception:  # noqa: BLE001 -- any doubt refuses the lookup
        return ("health",)


def _offer_refs(conn, offer_id) -> list[str]:
    """At the reply: the refs the delivered offer stood for (its ``item_ref`` and its recorded ``offer_topics``, which
    hold the judge's related refs), so the accept path re-checks the same connected records as the offer."""
    try:
        refs = [r["item_ref"] for r in conn.execute("SELECT item_ref FROM offers WHERE id = ?", (offer_id,))]
        refs += [r["topic"] for r in conn.execute("SELECT topic FROM offer_topics WHERE offer_id = ?", (offer_id,))]
    except Exception:  # noqa: BLE001 -- doubt refuses
        raise IssueError("health:unchecked") from None
    return refs


def check_suggestion(sugg, *, item, item_ref: str, data, text, conn=None,
                     related=()) -> tuple[str | None, dict | None]:
    """The judge's ``event_lookup`` ``{item_ref, name, city}`` -> ``(None, params)`` or ``(refusal code, None)``.
    Same item as the offer, no done-claim in the model text, then :func:`ruby.prep.protocol.check_lookup` against
    the offer's own record (city: the title or the one user-set prep city) and the categories connected with it
    (:func:`connected_categories`; ``related``: the judge's related refs). No store: ``health:unchecked``."""
    from .. import validate
    if not isinstance(sugg, dict) or set(sugg) != SUGGESTION_KEYS or not all(isinstance(sugg[k], str)
                                                                               for k in SUGGESTION_KEYS):
        return "schema", None
    if sugg["item_ref"] != item_ref:
        return "item_mismatch", None
    if validate.CLAIM_RE.search(str(text or "")):
        return "done_claim", None
    if conn is None:
        return "health:unchecked", None
    params = {"name": sugg["name"], "city": sugg["city"]}
    code = pp.check_lookup(item, params, categories=connected_categories(conn, item, related),
                           prep_city=load_city(data))
    return (code, None) if code else (None, params)


def bind_offer(conn, *, offer_id: int, item: dict, params: dict, now: datetime) -> None:
    """Store the parameters shown word for word in offer ``offer_id`` (and the record they were checked against)."""
    with ps.tx(conn):
        conn.execute("INSERT INTO prep_offers(offer_id, kind, item, params, params_sha256, created_at) "
                     "VALUES (?,?,?,?,?,?)",
                     (int(offer_id), pp.KIND, json.dumps(item, ensure_ascii=False, sort_keys=True, default=str),
                      json.dumps(params, ensure_ascii=False, sort_keys=True), pp.params_hash(params),
                      store.iso(now)))


def _bound(conn, chat_id, message_id):
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'prep_offers'").fetchone() is None:
        return None
    d = conn.execute("SELECT d.offer_id FROM deliveries d JOIN offers o ON o.id = d.offer_id WHERE d.chat_id = ? "
                     "AND d.message_ref = ? AND d.status = 'confirmed' AND o.shadow = 0 ORDER BY d.id DESC LIMIT 1",
                     (str(chat_id), str(message_id))).fetchone()
    if d is None:
        return None
    return conn.execute("SELECT * FROM prep_offers WHERE offer_id = ? AND state = 'offered'",
                        (d["offer_id"],)).fetchone()


def accept_by_message(conn, chat_id, message_id, now: datetime, source) -> dict | None:
    """A reply ``go`` to the delivered message of an ``event_lookup`` suggestion (the same accept words and reply
    binding as an ask-level offer): issue its request and single-use grant with the reply's authenticated
    ``source`` and the hash stored with the message. ``None`` = not a lookup offer / no usable source / outside the
    24 h window / from before the last STOP / already accepted; nothing is written then."""
    from .. import issuer, phone
    if issuer.valid_source(source) is None:
        return None
    row = _bound(conn, chat_id, message_id)
    if row is None or to_utc(now) - to_utc(datetime.fromisoformat(row["created_at"])) > ACCEPT_WINDOW:
        return None
    data = Path(conn.execute("PRAGMA database_list").fetchone()[2]).parent
    if phone.before_stop(data, row["created_at"]) or phone.before_stop(data, now):
        return None
    out = {"target": "offer", "offer_id": row["offer_id"]}
    try:
        with ps.tx(conn):
            if conn.execute("UPDATE prep_offers SET state = 'accepted', closed_at = ? WHERE offer_id = ? "
                            "AND state = 'offered'", (store.iso(now), row["offer_id"])).rowcount != 1:
                return None
            rid = issue_request(conn, data, item=json.loads(row["item"]), params=json.loads(row["params"]),
                                source=source, now=now, shown_sha256=row["params_sha256"],
                                prep_city=load_city(data), related=_offer_refs(conn, row["offer_id"]))
            conn.execute("UPDATE prep_offers SET request_id = ? WHERE offer_id = ?", (rid, row["offer_id"]))
    except IssueError as exc:                     # rolled back: the suggestion stays offered, nothing was written
        with ps.tx(conn):
            ps.log(conn, None, f"issue:{exc.code}", store.iso(now))
        return {**out, "lookup": "refused", "code": exc.code, "confirm": REFUSED_CONFIRM}
    return {**out, "lookup": "requested", "request_id": rid, "confirm": ACCEPT_CONFIRM}


# ---------------------------------------------------------------- the content-free ready record

def ready(conn, now: datetime) -> list[dict]:
    """Results received in the last 24 h as ``{kind, age_min, request_id}``: no field, venue, city or domain."""
    if not ps.exists(conn):
        return []
    since = store.iso(to_utc(now) - READY_WINDOW)
    out = []
    for r in conn.execute("SELECT r.request_id, q.kind, r.received_at FROM prep_results r JOIN prep_requests q "
                          "USING (request_id) WHERE r.status IN ('found', 'not_found') AND r.received_at >= ? "
                          "ORDER BY r.received_at, r.id", (since,)):
        out.append({"kind": r["kind"] if r["kind"] in pp.KINDS else "unknown",
                    "age_min": max(0, int(_age(now, r["received_at"]).total_seconds() // 60)),
                    "request_id": r["request_id"]})
    return out


READY_HEADER = ("## WEB LOOKUPS (content-free: code already sent each result to the user under its own label; no "
                "result text is shown here)")


def prompt_section(conn, data, now: datetime) -> str | None:
    """The judge's only prep view: the :func:`ready` records (kind, age, request id) and the one user-set lookup
    city (typed, from the user's own config). None when there is neither."""
    lines = [f"- {r['kind']} request {r['request_id']}, result received {r['age_min']} min ago"
             for r in ready(conn, now)
             if r["kind"] in pp.KINDS and hands_protocol.REQUEST_ID_RE.fullmatch(str(r["request_id"]))]
    city = load_city(data)
    if city:
        lines.append(f"- lookup city set by the user: {city}")
    return "\n".join([READY_HEADER, *lines]) if lines else None

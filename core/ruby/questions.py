"""Questions to the user (spec §11, S6): one short question instead of a guess, when a missing fact would change a
send/silent decision now.

Rules (code, not prompt):
- ≤ ``DAILY_MAX`` (1) question per local day, counted inside the band caps (a live question is an offer row, so
  ``caps.send_decision`` counts it; shadow is uncapped as for offers), never overnight (no band). PLAN-R3 T4 (J5): the
  daily cap follows the tick's trusted support level (:func:`daily_max`, :data:`LEVEL_DAILY_MAX`): 1 at Quiet and
  Balanced, 2 at Active, 3 at Close and Max; any other or doubtful level keeps ``DAILY_MAX``.
- Never the same question twice in ``REPEAT_DAYS`` (30): the key is the sorted set of normalized content words, so
  case, punctuation and word order do not make a new question. Never the same item twice in 30 days either.
- Never when an active user answer already settles the learned-profile slot (category + topic) the question names.
- State machine in ``questions``: ``asked -> answered | expired`` (``ANSWER_WINDOW`` after asking, swept by
  ``sender.sweep``). A shadow question is recorded and shown in the shadow digest only, never sent live.
- Answer capture is local and needs no model turn: the ``ruby_feedback`` plugin's ``pre_gateway_dispatch`` observer
  passes a Telegram reply to :func:`record_reply`. Only a reply in Ruby's home chat, from a non-bot, to the exact
  message that carried an open question (a live delivery or a shadow digest item) counts. When the home chat is a
  group, the sender must also be on Ruby's ``TELEGRAM_ALLOWED_USERS`` (the user, not another member; a wildcard
  never counts); a private home chat has only the user. A clear status reply (yes / no / not yet / done / a time /
  a bare choice) closes the question and stores nothing durable. Only an explicit preference ("I prefer ...") is
  stored, as the user's own scrubbed words (never the question's wording), as a learned fact ``source=answer``
  (inferred = 0),
  which supersedes inferred facts for the same slot and is never overridden by them (``learned.add_answer``).
  A later clear reply inside the answer window may correct the answer (:func:`_answer`); ambiguity stays chat.
- WORK-lane items never get a question (``validate``), and a WORK-lane question row is never answered here.
"""
from __future__ import annotations

import hashlib
import re
import sqlite3
import unicodedata
from datetime import datetime, timedelta

from . import learned, secrets, store
from .schedule import band_at, to_utc

DAILY_MAX = 1
LEVEL_DAILY_MAX = {"quiet": 1, "balanced": 1, "active": 2, "close": 3, "max": 3}   # PLAN-R3 J5
REPEAT_DAYS = 30
ANSWER_WINDOW = timedelta(hours=72)  # long enough for a shadow question to reach the evening digest and a reply
ANSWER_MAX_CHARS = 160
STOPWORDS = frozenset("a an the to for of and or is are be do does did you your i me my it this that like".split())
DEFAULT_CATEGORY = "preference"
# S14 spec §11/§17: a per-category rolling limit on top of the daily budget (energy: at most one per 7 days).
CATEGORY_COOLDOWN_DAYS = {"energy": 7}


def question_key(text: str) -> str:
    words = sorted({w for w in learned.normalize(text).split() if w not in STOPWORDS})
    return hashlib.sha256(" ".join(words).encode()).hexdigest()[:24]


def questions_asked_today(conn: sqlite3.Connection, now: datetime) -> int:
    lo, hi = store.counted_day(conn, now)
    return conn.execute("SELECT count(*) FROM offers WHERE kind = 'question' AND created_at >= ? AND created_at < ?",
                        (store.iso(lo), store.iso(hi))).fetchone()[0]


def daily_max(level=None) -> int:
    """Questions per local day at the trusted support ``level`` (J5); anything else gives ``DAILY_MAX``."""
    return LEVEL_DAILY_MAX.get(level, DAILY_MAX) if type(level) is str else DAILY_MAX


def questions_left(conn: sqlite3.Connection, now: datetime, level=None) -> int:
    if band_at(now) is None:
        return 0
    return max(0, daily_max(level) - questions_asked_today(conn, now))


def _answered_slot(conn: sqlite3.Connection, category: str | None, topic: str | None) -> bool:
    if not topic or not learned.normalize(topic):
        return False
    key = learned.fact_key(category or DEFAULT_CATEGORY, topic, "")
    return conn.execute("SELECT 1 FROM learned_facts WHERE fact_key = ? AND inferred = 0 AND deleted_at IS NULL "
                        "AND superseded_by IS NULL", (key,)).fetchone() is not None


def block_reason(conn: sqlite3.Connection, *, text: str, item_ref: str, category: str | None, topic: str | None,
                 now: datetime, level=None) -> str | None:
    """Why a question may not be asked now, or None."""
    if band_at(now) is None:
        return "overnight"
    if questions_asked_today(conn, now) >= daily_max(level):
        return "question_budget"
    since = store.iso(to_utc(now) - timedelta(days=REPEAT_DAYS))
    if conn.execute("SELECT 1 FROM questions WHERE qkey = ? AND asked_at >= ?",
                    (question_key(text), since)).fetchone():
        return "question_repeat"
    if conn.execute("SELECT 1 FROM questions WHERE item_ref = ? AND asked_at >= ?", (item_ref, since)).fetchone():
        return "question_item_repeat"
    days = CATEGORY_COOLDOWN_DAYS.get(category or "")
    if days and conn.execute("SELECT 1 FROM questions WHERE category = ? AND asked_at >= ?",
                             (category, store.iso(to_utc(now) - timedelta(days=days)))).fetchone():
        return "question_category_cooldown"
    if _answered_slot(conn, category, topic):
        return "question_answered"
    return None


def record_asked(conn: sqlite3.Connection, *, offer_id: int, text: str, item_ref: str, lane: str,
                 category: str | None, topic: str | None, shadow: bool, now: datetime) -> int:
    nowiso = store.iso(now)
    return conn.execute(
        "INSERT INTO questions(offer_id, qkey, item_ref, lane, category, topic, state, shadow, asked_at, expires_at, "
        "updated_at) VALUES (?,?,?,?,?,?,'asked',?,?,?,?)",
        (offer_id, question_key(text), item_ref, lane, category, str(topic)[:60] if topic else None, int(shadow),
         nowiso, store.iso(to_utc(now) + ANSWER_WINDOW), nowiso)).lastrowid


def discard(conn: sqlite3.Connection, offer_id: int) -> int:
    """A live question whose send was refused never reached the user: drop its row so it neither blocks a repeat
    nor waits for an answer (the offer row keeps the refusal)."""
    return conn.execute("DELETE FROM questions WHERE offer_id = ? AND state = 'asked'", (offer_id,)).rowcount


def expire(conn: sqlite3.Connection, now: datetime) -> int:
    """Expire open questions past their answer window."""
    cur = conn.execute("UPDATE questions SET state = 'expired', updated_at = ? WHERE state = 'asked' "
                       "AND expires_at <= ?", (store.iso(now), store.iso(now)))
    return cur.rowcount


def _clean(text) -> str:
    if not isinstance(text, str):
        return ""
    text = "".join(" " if unicodedata.category(ch) in ("Cc", "Cf", "Zl", "Zp") else ch for ch in text)
    return " ".join(text.split())


def _find(conn: sqlite3.Connection, chat_id: str, message_id: str):
    row = conn.execute("SELECT q.* FROM questions q JOIN deliveries d ON d.offer_id = q.offer_id "
                       "WHERE d.chat_id = ? AND d.message_ref = ? AND d.status = 'confirmed' ORDER BY q.id DESC "
                       "LIMIT 1", (chat_id, message_id)).fetchone()
    if row is not None:
        return row, "reply"
    row = conn.execute("SELECT q.* FROM questions q JOIN digest_items di ON di.offer_id = q.offer_id "
                       "WHERE di.kind = 'question' AND di.chat_id = ? AND di.message_id = ? AND di.state = 'confirmed' "
                       "ORDER BY q.id DESC LIMIT 1", (chat_id, message_id)).fetchone()
    return (row, "digest_reply") if row is not None else (None, None)


HOME_CHAT_KEY = "TELEGRAM_HOME_CHANNEL"
ALLOWED_USERS_KEY = "TELEGRAM_ALLOWED_USERS"
PRIVATE_TYPES = frozenset({"dm", "private"})
GROUP_TYPES = frozenset({"group", "supergroup", "forum", "thread"})  # Hermes reports forum topics as "thread"


def _read_env(path) -> dict:
    from .sender import read_env  # local import: sender imports this module
    return read_env(path)


def home_identity(profile_home) -> dict:
    """Ruby's Telegram home chat and allowed user ids, read from the profile: ``TELEGRAM_HOME_CHANNEL`` in ``.env``,
    else ``platforms.telegram.home_channel.chat_id`` in ``config.yaml``; ``TELEGRAM_ALLOWED_USERS`` (comma list)
    from ``.env``. Missing or unreadable files give ``None`` / an empty set (fail closed)."""
    from pathlib import Path
    home = Path(profile_home)
    env = {}
    try:
        if (home / ".env").exists():
            env = _read_env(home / ".env")
    except OSError:
        env = {}
    chat = env.get(HOME_CHAT_KEY) or None
    if not chat:
        try:
            from .yamlcompat import safe_load
            cfg = safe_load((home / "config.yaml").read_text()) or {}
            hc = ((cfg.get("platforms") or {}).get("telegram") or {}).get("home_channel") or {}
            chat = str(hc["chat_id"]) if isinstance(hc, dict) and hc.get("chat_id") else None
        except Exception:  # noqa: BLE001 — no / unreadable / malformed config: no home chat
            chat = None
    users = {u.strip() for u in str(env.get(ALLOWED_USERS_KEY) or "").split(",") if u.strip()}
    return {"home_chat_id": chat, "allowed_users": users}


def _is_the_user(chat_id, chat_type, sender_id, allowed_users) -> bool:
    """A private home chat has one human (the user). In a group home chat the sender must be on the allowlist; a
    wildcard identifies nobody, so it never counts. A Telegram group / channel id is negative, so a negative chat id
    is never treated as private whatever ``chat_type`` says."""
    if chat_type in PRIVATE_TYPES and not str(chat_id).startswith("-"):
        return True
    if chat_type not in GROUP_TYPES or sender_id is None:
        return False
    allowed = {str(u).strip() for u in (allowed_users or ()) if str(u).strip() and str(u).strip() != "*"}
    return str(sender_id).strip() in allowed


def record_reply(conn: sqlite3.Connection, *, home_chat_id, chat_id, chat_type, from_bot, reply_to_message_id, text,
                 now: datetime, sender_id=None, allowed_users=None) -> dict | None:
    """Record status or preference. Returns {question_id, fact_id (nullable), kind} or None (not a
    question reply / not the user / not open). Never raises for a non-matching message. S14.4: a reply to an offer
    that asked "when do you think you'll get to it?" (or to its check-in) goes to ``commitments.record_reply`` under
    the same identity rule and returns {commitment_id, state}.

    Accepted only in Ruby's home chat, from a non-bot, as a reply to the exact message that carried the question.
    A private home chat needs nothing more; a group home chat also needs ``sender_id`` on ``allowed_users``."""
    if not home_chat_id or chat_id is None or str(chat_id) != str(home_chat_id):
        return None
    if from_bot or reply_to_message_id is None or not _is_the_user(chat_id, chat_type, sender_id, allowed_users):
        return None
    reply = _clean(text)
    if not reply or reply.startswith("/"):
        return None
    from . import commitments  # S14.4: a reply to an offer that asked "when", or to a check-in (same identity rule)
    c = commitments.record_reply(conn, chat_id=str(chat_id), reply_to_message_id=str(reply_to_message_id), text=reply,
                                 now=now)
    if c is not None:
        return c
    row, via = _find(conn, str(chat_id), str(reply_to_message_id))
    return _answer(conn, row, via, reply, now)


def is_question_reply(conn, *, chat_id, reply_to_message_id) -> bool:
    """A non-answer to a question is discussion, not a second chance to apply a command."""
    row, _ = _find(conn, str(chat_id), str(reply_to_message_id))
    return row is not None


def answer_for_offer(conn: sqlite3.Connection, offer_id: int, text, now: datetime, via: str = "relay") -> dict | None:
    """The host relay's path: the user's reply to the delivered question ``offer_id`` (the host already bound it to
    that exact delivery and refused replays) -> the same status/preference rules as a Telegram reply.
    Only non-WORK questions inside their original answer window are eligible."""
    reply = _clean(text)
    if not reply or reply.startswith("/"):
        return None
    row = conn.execute("SELECT * FROM questions WHERE offer_id = ? ORDER BY id DESC LIMIT 1", (offer_id,)).fetchone()
    return _answer(conn, row, via, reply, now)


def _clear_answer(question: str, reply: str) -> bool:
    """High precision only: uncertainty stays in chat, not permanent memory."""
    text = unicodedata.normalize('NFKC', reply).casefold().replace('’', "'").strip(' .!')
    if len(reply) > ANSWER_MAX_CHARS or '?' in text or re.search(
            r"\b(what|why|where|when|who|which|how|explain|clarify|maybe|perhaps|unsure|"
            r"probably|unless|but|if|might|think|guess|not sure|don't know|tell me|can you|could you)\b", text):
        return False
    # Do not guess which half of a conflicting answer represents the user.
    if re.match(r"no,? i(?:'d| would)? prefer ", text):
        return False
    text = re.sub(r"^(?:yes,? )?i(?:'d| would)? prefer ", "i prefer ", text)
    # Short confirmations can include a time preference, not a second request.
    period = r'(?:morning|afternoon|evening|night)'
    day = r'(?:today|tomorrow|tonight|monday|tuesday|wednesday|thursday|friday|saturday|sunday)'
    clock = r'(?:1[0-2]|0?[1-9])(?::[0-5]\d)? ?[ap]m'
    timing = rf'(?:(?:before |after |on |by |at )?(?:{day}|{clock})|(?:the )?{period}(?: before| after)?)'
    prompt = question.casefold().replace('’', "'")
    if re.search(r'\bwhen\b|\bwhat (?:time|day)\b', prompt) and re.fullmatch(timing + r'(?: please)?', text):
        return True
    # A named choice must match an offered option or a known value of the
    # requested type. Never infer an answer merely from capitalization.
    if re.search(r'\b(?:which|what)\b', prompt):
        choice = re.sub(r"^i (?:use|prefer|choose|picked|chose) ", '', text)
        if re.fullmatch(r"[\w-]+(?: [\w-]+){0,2}", choice):
            options = re.search(r"\b([\w-]+) or ([\w-]+)\s*\?\s*$", prompt)
            if options and choice in options.groups() and choice not in STOPWORDS:
                return True
            if re.search(r'\b(?:which|what) (?:web )?browser\b', prompt):
                return choice in {'arc', 'brave', 'chrome', 'chromium', 'dia', 'edge', 'firefox',
                                  'google chrome', 'microsoft edge', 'opera', 'safari', 'vivaldi', 'zen'}
    # A polar response cannot select an option or name an item.
    if re.search(r'(?:^|[.!?]\s+)(?:which|what|where|who|why|how)\b', prompt):
        return False
    if re.fullmatch(rf'(?:yes|yeah|yep|no|nope|not yet|already done|done)(?:,? {timing})?(?:,? (?:please|thanks))?', text):
        return True

    # Match the entire assertion. Sharing a verb ("moved house") or mentioning
    # a product in a request for help does not establish a change of status.
    assertion = re.fullmatch(
        r"(?:(yes|no),? )?i(?:'ve| have| haven't| have not| am| 'm|'m)? (?:already |still |not )?"
        r"(moved|switched|finished|completed|exported|using|use|prefer)"
        r"(?: (?:my |the )?([\w'-]+(?: [\w'-]+){0,3}?))??(?: to ([\w'-]+))?"
        r"(?: (?:yesterday|today|last (?:week|month|night)))?", text)
    if not assertion:
        return False
    polar, verb, subject, destination = assertion.groups()
    terms = set(re.findall(r"[\w'-]+", prompt)) - STOPWORDS
    if destination and destination not in terms:
        return False
    if subject and subject not in {'it', 'everything'}:
        if not set(subject.split()) <= terms or not re.search(r'\b' + re.escape(subject) + r'\b', prompt):
            return False
    if verb in {'using', 'use', 'prefer'}:
        return bool(subject in terms and not destination)
    if verb in {'moved', 'switched'}:
        return bool(terms.intersection({'move', 'moved', 'switch', 'switched', 'migrate', 'migrated'})
                    and (polar or destination or subject or 'not ' in text or "n't " in text))
    return verb in terms and bool(subject or polar)


_PREFERENCE = re.compile(r"(?:yes,? )?i(?: prefer|'d prefer| would prefer) [\w'-].*")
_NOT_PREFERENCE = re.compile(r"n't\b|\b(?:not|never|no longer|dont|rather not|maybe|perhaps|unsure|probably|unless|"
                             r"but|if|might|think|guess|sometimes|depends|today|yesterday|tomorrow|tonight|last (?:week|month|night))\b")


def answer_kind(reply: str) -> str:
    """``preference`` only for an explicit first-person preference with no negation or hedge (the user's words are
    then durable); anything else that :func:`_clear_answer` accepted is ``status``: it closes the question and is
    never memory."""
    text = unicodedata.normalize('NFKC', _clean(reply)).casefold().replace('’', "'").strip(' .!')
    return "preference" if _PREFERENCE.fullmatch(text) and not _NOT_PREFERENCE.search(text) else "status"


def _open(row, now: datetime) -> bool:
    return (row is not None and row["state"] in ("asked", "answered") and row["lane"] != "work"
            and to_utc(datetime.fromisoformat(row["expires_at"])) > to_utc(now))


def _answer(conn, row, via, reply: str, now: datetime) -> dict | None:
    """A clear reply to an open question (or a correction inside its window) -> {question_id, fact_id, kind}.

    ``status`` closes the question with no learned fact (``fact_id`` None), so nothing blocks the slot and the
    question may be asked again after ``REPEAT_DAYS``. ``preference`` stores the user's own scrubbed words (never
    the question's wording) as an answer fact. A later clear reply may correct a status answer, or replace a
    preference with another preference; a status reply never rewrites a stored preference. Every decision is
    re-made inside the write transaction from the stored row and question text; a row that changed since the
    caller read it is refused."""
    if not _open(row, now):
        return None
    nowiso = store.iso(now)
    conn.execute("BEGIN IMMEDIATE")
    try:
        cur = conn.execute("SELECT * FROM questions WHERE id = ?", (row["id"],)).fetchone()
        # Candidate expiry governs offering, not the question's reply window.
        # Only positive terminal evidence or a conflicting binding vetoes a
        # reply. The send observer's “unknown” is not a decision about replies.
        offer = conn.execute("SELECT text, candidate_id, item_ref, lane, item_source FROM offers WHERE id = ?",
                             (row["offer_id"],)).fetchone()
        if offer is not None and offer["candidate_id"] is not None:
            linked = conn.execute("SELECT item_ref, lane, source, status FROM candidates WHERE id = ?",
                                  (offer["candidate_id"],)).fetchone()
            if (offer["item_ref"] != row["item_ref"] or offer["lane"] != row["lane"]
                    or (linked is not None and (
                        linked["item_ref"] != offer["item_ref"] or linked["lane"] != offer["lane"]
                        or (offer["item_source"] is not None and offer["item_source"] != linked["source"])
                        or linked["status"] in ("done", "dropped", "closed")))):
                conn.execute("ROLLBACK")
                return None
        ok = (cur is not None and dict(cur) == dict(row) and offer is not None       # == row: _open already held
              and _clear_answer(offer["text"], reply))
        kind = answer_kind(reply) if ok else None
        prev = cur["answer_fact_id"] if ok and cur["state"] == "answered" else None
        if (not ok or (prev is not None and kind != "preference")
                or nowiso < (cur["answered_at"] or cur["asked_at"])):
            conn.execute("ROLLBACK")
            return None
        fid = None
        if kind == "preference":
            # review 10: the whole answer is scrubbed before it is cut, never the other way round
            words = learned.cap_fact(secrets.scrub(reply)[:ANSWER_MAX_CHARS])
            old = learned.get(conn, prev) if prev is not None else None
            # Do not revive a forgotten answer or overwrite a newer decision
            # through an older message, even while its reply window is open.
            if prev is not None:
                if (old is None or old["deleted_at"] or old["superseded_by"]
                        or not learned.normalize(cur["topic"])):
                    conn.execute("ROLLBACK")
                    return None
            elif conn.execute("SELECT 1 FROM learned_facts WHERE fact_key = ? AND inferred = 0 "
                              "AND updated_at >= ? LIMIT 1",
                              (learned.fact_key(cur["category"] or DEFAULT_CATEGORY, cur["topic"], words),
                               cur["asked_at"])).fetchone():
                conn.execute("ROLLBACK")
                return None
            if old is not None and old["fact"] == words:
                conn.execute("ROLLBACK")                               # the same preference again: nothing new
                return {"question_id": cur["id"], "fact_id": prev, "kind": kind}
            fid = learned.add_answer(conn, fact=words, category=cur["category"] or DEFAULT_CATEGORY,
                                     topic=cur["topic"], now=now, lane=cur["lane"],
                                     evidence_ref=f"question:{cur['id']}")
        done = conn.execute("UPDATE questions SET state = 'answered', answered_at = ?, answer_fact_id = ?, "
                            "answer_via = ?, updated_at = ? WHERE id = ? AND state = ? AND updated_at = ?",
                            (nowiso, fid, via, nowiso, cur["id"], cur["state"], cur["updated_at"])).rowcount
        if done != 1:
            conn.execute("ROLLBACK")
            return None
        conn.execute("UPDATE offers SET state = 'resolved', state_reason = 'answered', updated_at = ? WHERE id = ? "
                     "AND state IN ('confirmed','unconfirmed')", (nowiso, cur["offer_id"]))
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    return {"question_id": cur["id"], "fact_id": fid, "kind": kind}


def counts(conn: sqlite3.Connection, lo: str, hi: str) -> dict:
    asked = conn.execute("SELECT count(*) FROM questions WHERE asked_at >= ? AND asked_at < ?", (lo, hi)).fetchone()[0]
    answered = conn.execute("SELECT count(*) FROM questions WHERE state = 'answered' AND answered_at >= ? "
                            "AND answered_at < ?", (lo, hi)).fetchone()[0]
    expired = conn.execute("SELECT count(*) FROM questions WHERE state = 'expired' AND updated_at >= ? "
                           "AND updated_at < ?", (lo, hi)).fetchone()[0]
    return {"asked": asked, "answered": answered, "expired": expired}


def list_rows(conn: sqlite3.Connection, limit: int = 50) -> list[dict]:
    out = []
    for r in conn.execute("SELECT q.*, o.tag, o.text FROM questions q JOIN offers o ON o.id = q.offer_id "
                          "ORDER BY q.id DESC LIMIT ?", (limit,)):
        d = {k: r[k] for k in ("id", "tag", "state", "shadow", "lane", "item_ref", "category", "topic", "asked_at",
                               "expires_at", "answered_at", "answer_via", "answer_fact_id")}
        d["text"] = None if r["lane"] == "work" else r["text"]
        out.append(d)
    return out

"""Empty results and open source faults in Ruby's existing proactive messages (goals-ideas-v1 §7.1).

Used by the Daily Rhythm messages (``ruby.rhythm``) and the interrupt check-ins (``ruby.judge_tick``). No new job, send,
table, column or source: everything is read from what a run already has (its snapshot coverage, its records, its
prompt budget) and from the existing ``ticks.coverage`` receipts.

- Coverage (:func:`gaps`): what this run could NOT check — an enabled source whose collector reported ``ok: False``,
  capped or incomplete lists, truncated bodies, a failed candidate read, prompt omissions and requested mail / note bodies
  not read (``error`` / ``unavailable`` / ``unparseable`` / ``budget_exhausted``; ``disabled`` is the owner's setting).
  :func:`complete` = no gap at all: only then is an absence finding a verified zero.
- Absence claims (:func:`absence_claim`): a fixed list of "nothing / none / nothing more / all clear" finding phrases
  (incl. "nothing is / 's / was <state>", "no overdue", "zero <items>", "the only <item>", "only one <item> due").
  While a run has any gap, such model text is not shown: a rhythm item falls back to the deterministic saferender
  title + due wording (validated as usual; dropped if none), a check-in is refused.
  Unrelated negatives ("no rush", "nothing was added", "no need to reply") do not match.
- Clear-day wording only from complete coverage, naming the sources and the check time (:func:`checked_line`);
  otherwise the brief says what it couldn't check.
- Open faults (:func:`open_faults`): for each source failing in this run, the first failure of the current unbroken
  run of failures and the last verified-healthy check (``None`` = unknown), from ``ticks.coverage``. Only an ``ok``
  entry for that source is recovery; a tick that did not check it (gated, held, skipped, lease) is not. Dates stay in receipts;
  only the affected categories appear in the brief (:func:`fault_line`).
Fixed labels only: source ids map to fixed words; no error code, record text or title ever appears in a line.
"""
from __future__ import annotations

import json
import re
from datetime import datetime

from . import store
from .schedule import to_local

LABELS = {"calendar": "calendar", "travel": "travel times", "todoist": "tasks", "reminders": "reminders",
          "weather": "weather", "bills": "bills", "mail": "mail", "notes_obsidian": "notes", "notes_apple": "notes"}
BODY_LABELS = {"mail": "mail", "notes_obsidian": "note", "notes_apple": "note"}
NOTE_SOURCE = re.compile(r"notes_[a-z][a-z0-9]{1,23}", re.ASCII)   # issue #40: any notes app
OTHER = "another source"
CANDIDATES = "saved follow-ups"
MISSING_BODY = ("error", "unavailable", "unparseable", "budget_exhausted")
MAX_FAULTS = 3
HISTORY = 5000          # newest tick receipts read per run (~100 days at 30-minute ticks)

_ITEM = (r"(?:bills?|tasks?|to-?dos?|meetings?|events?|appointments?|deadlines?|reminders?|e-?mails?|messages?|"
         r"items?|things?|payments?|calls?)")
ABSENCE = re.compile(
    r"\bnothing(?:['\u2019]s|\s+(?:is|was|are|were))?\s+(?:else|new|more|urgent|pressing|due|overdue|late|left|"
    r"scheduled|planned|booked|needs|on|in|to|found|flagged|today|pending|open|outstanding|waiting)\b"
    r"|\bnone\b"
    r"|\bno\s+(?:other|new|further|outstanding|unread|upcoming|pending|open|overdue|late|remaining|bills?|tasks?|"
    r"to-?dos?|mail|e-?mails?|messages?|events?|meetings?|appointments?|deadlines?|reminders?|payments?|calls?|"
    r"replies|conflicts?)\b"
    r"|\b(?:zero|0)\s+(?:other\s+|new\s+|more\s+|overdue\s+|unread\s+)?" + _ITEM + r"\b"
    r"|\bthe\s+only\s+(?:one\s+|other\s+)?" + _ITEM + r"\b"
    r"|\bonly\s+(?:one\s+|1\s+)?" + _ITEM + r"\s+(?:is\s+|are\s+)?(?:due|overdue|left|today|scheduled|pending|open)\b"
    r"|\b(?:all|inbox(?:\s+is)?|calendar(?:\s+is)?|day(?:\s+is)?|schedule(?:\s+is)?)\s+clear\b"
    r"|\bclear\s+(?:day|calendar|inbox|schedule|morning)\b"
    r"|\b(?:inbox|calendar|schedule)\s+is\s+empty\b|\bempty\s+(?:inbox|calendar|day|schedule)\b"
    r"|\bnot\s+(?:a\s+)?(?:single|one)\s+(?:thing|bill|task|email|event|meeting)\b",
    re.I)


def label(source) -> str:
    return LABELS.get(str(source)) or ("notes" if NOTE_SOURCE.fullmatch(str(source)) else OTHER)


def _labels(sources) -> list[str]:
    out = []
    for s in sources:
        word = label(s)
        if word not in out:
            out.append(word)
    return out


def absence_claim(text) -> bool:
    return isinstance(text, str) and ABSENCE.search(text) is not None


def gaps(coverage, records=(), *, dropped=0, candidates_ok: bool = True, ccfg=None) -> dict:
    """What this run checked and what it could not (source ids and counts only)."""
    from . import planning_policy

    cov = [c for c in (coverage or []) if isinstance(c, dict) and c.get("source")]
    # Rows from a partial read remain usable, but cannot establish a zero.
    partial = {str(c["source"]) for c in cov if c.get("ok") and
               (c.get("complete", True) is not True or planning_policy._capped(ccfg, c))}
    bodies: dict = {}
    for r in records or ():
        if isinstance(r, dict) and (r.get("body_truncated") or r.get("body_status") in MISSING_BODY):
            src = str(r.get("source"))
            word = BODY_LABELS.get(src) or ("note" if NOTE_SOURCE.fullmatch(src) else None)
            if word:
                bodies[word] = bodies.get(word, 0) + 1
    return {"checked": sorted({str(c["source"]) for c in cov if c.get("ok")}),
            "failed": sorted({str(c["source"]) for c in cov if not c.get("ok")}),
            **({"partial": sorted(partial)} if partial else {}),
            "bodies_missing": dict(sorted(bodies.items())),
            "prompt_dropped": max(0, int(dropped or 0)),
            "candidates_failed": not candidates_ok}


def complete(g: dict) -> bool:
    return bool(g["checked"]) and not any((g["failed"], g.get("partial"), g["bodies_missing"],
                                          g["prompt_dropped"], g["candidates_failed"]))


def _join(words: list[str]) -> str:
    if len(words) <= 2:
        return " and ".join(words)
    return f"{', '.join(words[:-1])}, and {words[-1]}"


def checked_line(g: dict, now: datetime) -> str:
    sources = _join(_labels(g["checked"]))
    if not sources:
        return "I couldn't check any sources."
    return f"Checked at {to_local(now):%H:%M}: {sources}."


def dated_list(sources) -> str:
    return _join(["calendar events" if name == "calendar" else name for name in _labels(sources)])


def partial_line(sources) -> str | None:
    plural = {"calendar": "calendar events", "mail": "emails", "weather": "weather updates", OTHER: "items"}
    names = _join([plural.get(name, name) for name in _labels(sorted(sources))])
    return f"Some {names} may be missing." if names else None


def open_faults(conn, sources, now: datetime) -> list[dict]:
    """-> [{source, first_failure (iso), last_ok (iso | None)}] for ``sources`` failing in this run (``now``)."""
    want = sorted({str(s) for s in sources or ()})
    first = {s: store.iso(now) for s in want}
    last_ok: dict = {s: None for s in want}
    pending = set(want)
    if conn is not None and pending:
        try:
            rows = conn.execute("SELECT started_at, coverage FROM ticks WHERE coverage IS NOT NULL AND started_at <= ? "
                                "ORDER BY started_at DESC, id DESC LIMIT ?", (store.iso(now), HISTORY)).fetchall()
        except Exception:  # noqa: BLE001 — no receipts readable: dates stay this run / unknown
            rows = []
        for r in rows:
            if not pending:
                break
            try:
                srcs = (json.loads(r["coverage"]) or {}).get("sources") or []
            except (TypeError, ValueError, AttributeError):
                continue
            for c in srcs:
                s = c.get("source") if isinstance(c, dict) else None
                if s not in pending:
                    continue
                if c.get("ok"):
                    last_ok[s] = r["started_at"]
                    pending.discard(s)
                else:
                    first[s] = r["started_at"]
    return [{"source": s, "first_failure": first[s], "last_ok": last_ok[s]} for s in want]


def fault_line(g: dict, faults: list, now: datetime) -> str | None:
    """Keep counts, error codes and dates in the receipts, not in the brief."""
    names = _labels(fault["source"] for fault in faults)
    if len(names) > MAX_FAULTS:
        names[MAX_FAULTS:] = ["other sources"]
    if g["candidates_failed"]:
        names.append(CANDIDATES)
    parts = []
    if names:
        parts.append(f"I couldn't check {_join(names)}.")
    labels = {"mail": "emails", "note": "notes"}
    unread = [word for key, word in labels.items() if key in g["bodies_missing"]]
    if unread:
        parts.append(f"I couldn't read some {_join(unread)} in full.")
    if g["prompt_dropped"]:
        parts.append("Some items went unreviewed.")
    return " ".join(parts) or None

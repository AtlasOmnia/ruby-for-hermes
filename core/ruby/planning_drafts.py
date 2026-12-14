"""Grounded recipe drafts: every figure a draft shows is one of four kinds, enforced in code.

* verified   -- read by the draft itself from a source record the caller registered (a register row, a DB row, the
                clock, Ruby's own policy constants). A value is never passed in beside its source.
* calculated -- recomputed here (``count`` / ``sum`` / ``days_between``) from verified or calculated inputs; a
                ``claimed`` value that differs is refused. Estimates and missing inputs are refused, not blended.
* estimate   -- rendered ``about X (estimate: basis)``; a basis is required.
* missing    -- rendered ``[missing: label]`` with a follow-up line saying how to supply it. An absent or malformed
                source value becomes missing only when the caller gave a follow-up; otherwise the draft is refused.

Template literals may hold no digits at all (``{key}`` / ``{key?s}`` / ``{key?ies:y}`` slots only), and the
rendered text is checked once more so a figure added after rendering is refused too.

API::

    d = Draft(recipe, now)                    # aware now; dates and times shown on Ruby's clock
    d.source(ref, record)                     # "clock" is pre-registered as {"now": now}
    d.verified(key, ref, field, fmt="text", label=None, follow_up=None)
    d.calculated(key, op, inputs, claimed=None)   # count (may be empty: zero) / sum / days_between(a, b)
    d.estimate(key, value, basis, fmt="money")
    d.missing(key, label, follow_up)
    d.line(template, keep=False)              # keep: survives truncation (notes, disclaimers)
    d.render(limit=None) -> str               # whole lines only; raises DraftError
    unsupported(text, draft) -> [token]       # figures in any text that the draft did not render from a fact
    record(conn, draft, text)                 # provenance row in planning_drafts_ledger (keys/kinds/refs, no values)
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass
from typing import Any
from datetime import date, datetime
from zoneinfo import ZoneInfo

from . import hours

FORMATS = ("text", "int", "money", "date", "day", "hm", "wday", "clock")   # wday "Sat Dec 19", clock "6:30 PM"
NUMERIC = ("int", "money")
NUM_RE = re.compile(
    r"\d+(?:[.,:]\d+)*|\b(?:zero|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|"
    r"thirteen|fifteen|eighteen|(?:four|six|seven|nine)teen|twenty|thirty|forty|fifty|sixty|seventy|eighty|"
    r"ninety|hundred|thousand|million|billion|trillion|one(?=[ -]+(?:dollar|cent|percent|euro|pound)))\b", re.I)
SLOT_RE = re.compile(r"\{(\w+)(?:\?(\w*)(?::(\w*))?)?\}")
KEY_RE = re.compile(r"^\w{1,64}$")
FOLLOW = "Follow-up: "
MORE = "\u2026"
LEDGER_DDL = ("CREATE TABLE IF NOT EXISTS planning_drafts_ledger (id INTEGER PRIMARY KEY, recipe TEXT NOT NULL, "
              "rendered_at TEXT NOT NULL, digest TEXT NOT NULL UNIQUE, facts TEXT NOT NULL)")


class DraftError(ValueError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Fact:
    kind: str           # verified | calculated | estimate | missing
    value: Any          # normalised value (None when missing)
    fmt: str
    shown: str          # rendered text
    origin: str         # source ref.field, op, "estimate" or "missing" -- never a value
    follow_up: str | None = None


def _tz() -> ZoneInfo:
    return ZoneInfo(hours.RUNTIME_TZ)


def _aware(v) -> datetime:
    if isinstance(v, str):
        v = datetime.fromisoformat(v)
    if not isinstance(v, datetime) or v.utcoffset() is None:
        raise ValueError
    return v.astimezone(_tz())


def _normalise(value, fmt: str):
    """(normalised value, shown text); ValueError when the value is not a valid ``fmt``."""
    if fmt == "text":
        if not isinstance(value, str) or not value.strip():
            raise ValueError
        return value, value
    if fmt in NUMERIC:
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError
        if fmt == "int":
            if not isinstance(value, int):
                raise ValueError
            return value, str(value)
        return round(float(value), 2), f"${value:.2f}"
    if fmt in ("date", "wday"):
        if isinstance(value, datetime):
            d = _aware(value).date()
        elif isinstance(value, date):
            d = value
        elif isinstance(value, str):   # a plain date, or an aware timestamp shown as Ruby's local date
            d = date.fromisoformat(value) if len(value) == 10 else _aware(value).date()
        else:
            raise ValueError
        return d, (d.isoformat() if fmt == "date" else f"{d:%a %b} {d.day}")
    if fmt == "clock":
        dt = _aware(value)
        return dt, f"{dt.hour % 12 or 12}{f':{dt.minute:02d}' if dt.minute else ''} {'AM' if dt.hour < 12 else 'PM'}"
    if fmt == "day":
        dt = _aware(value)
        return dt, dt.strftime("%A %d %B")
    if fmt == "hm":
        dt = _aware(value)
        return dt, dt.strftime("%a %H:%M")
    raise DraftError("unknown_format")


def _literal(text: str) -> str:
    if not isinstance(text, str):
        raise DraftError("bad_text")
    if NUM_RE.search(SLOT_RE.sub("", text)):
        raise DraftError("unsupported_number")
    return text


class Draft:
    def __init__(self, recipe: str, now: datetime):
        if not isinstance(now, datetime) or now.utcoffset() is None:
            raise DraftError("naive_now")
        self.recipe, self.now = recipe, now
        self.sources: dict[str, dict] = {}
        self.facts: dict[str, Fact] = {}
        self.lines: list[str] = []
        self._keep: set[int] = set()
        self._used: set[str] = set()
        self.source("clock", {"now": now})

    # ------------------------------------------------------------ facts
    def source(self, ref: str, record: dict) -> str:
        if not isinstance(ref, str) or not ref or ref in self.sources:
            raise DraftError("duplicate_source")
        if not isinstance(record, dict):
            raise DraftError("bad_source")
        self.sources[ref] = record
        return ref

    def _add(self, key: str, fact: Fact) -> str:
        if not isinstance(key, str) or not KEY_RE.match(key) or key in self.facts:
            raise DraftError("duplicate_fact")
        self.facts[key] = fact
        return key

    def verified(self, key, ref, field, fmt="text", *, label=None, follow_up=None) -> str:
        if ref not in self.sources:
            raise DraftError("unknown_source")
        if fmt not in FORMATS:
            raise DraftError("unknown_format")
        raw = self.sources[ref].get(field)
        try:
            if raw is None or raw == "":
                raise LookupError
            value, shown = _normalise(raw, fmt)
        except (ValueError, TypeError, OverflowError, LookupError) as exc:
            if follow_up is None:
                raise DraftError("missing_follow_up" if isinstance(exc, LookupError) else "bad_value") from None
            return self.missing(key, label or field, follow_up)
        return self._add(key, Fact("verified", value, fmt, shown, f"{ref}.{field}"))

    def calculated(self, key, op, inputs, *, claimed=None) -> str:
        inputs = tuple(inputs)
        if not inputs and op != "count":   # counting an empty filtered set is a real zero
            raise DraftError("empty_input")
        if len(set(inputs)) != len(inputs):
            raise DraftError("duplicate_input")
        if op == "count":
            if not all(i in self.sources or i in self.facts for i in inputs):
                raise DraftError("unknown_input")
            value, fmt = len(inputs), "int"
        elif op in ("sum", "days_between"):
            facts = []
            for i in inputs:
                f = self.facts.get(i)
                if f is None:
                    raise DraftError("unknown_input")
                if f.kind in ("estimate", "missing"):
                    raise DraftError(f"{f.kind}_input")
                facts.append(f)
            if op == "sum":
                fmt = facts[0].fmt
                if fmt not in NUMERIC or any(f.fmt != fmt for f in facts):
                    raise DraftError("bad_input")
                total = math.fsum(f.value for f in facts)
                value = round(total, 2) if fmt == "money" else int(total)
            else:
                if len(facts) != 2 or any(f.fmt != "date" for f in facts):
                    raise DraftError("bad_input")
                value, fmt = (facts[1].value - facts[0].value).days, "int"
        else:
            raise DraftError("unknown_op")
        if claimed is not None and (isinstance(claimed, bool) or not isinstance(claimed, (int, float))
                                    or abs(claimed - value) >= 0.005):
            raise DraftError("calculation_mismatch")
        _, shown = _normalise(value, fmt)
        return self._add(key, Fact("calculated", value, fmt, shown, f"{op}({','.join(inputs)})"))

    def estimate(self, key, value, basis, fmt="money") -> str:
        if not isinstance(basis, str) or not basis.strip():
            raise DraftError("no_basis")
        _literal(basis)
        if fmt not in NUMERIC:
            raise DraftError("unknown_format")
        try:
            value, shown = _normalise(value, fmt)
        except ValueError:
            raise DraftError("bad_value") from None
        return self._add(key, Fact("estimate", value, fmt, f"about {shown} (estimate: {basis.strip()})", "estimate"))

    def missing(self, key, label, follow_up) -> str:
        if not isinstance(follow_up, str) or not follow_up.strip():
            raise DraftError("missing_follow_up")
        if not isinstance(label, str) or not label.strip():
            raise DraftError("bad_text")
        _literal(label)
        _literal(follow_up)
        return self._add(key, Fact("missing", None, "text", f"[missing: {label.strip()}]", "missing",
                                   follow_up.strip()))

    # ------------------------------------------------------------ text
    def _fill(self, template: str) -> str:
        def slot(m):
            f = self.facts.get(m.group(1))
            if f is None:
                raise DraftError("unknown_fact")
            if m.group(2) is None:
                self._used.add(m.group(1))
                return f.shown
            if f.fmt != "int" or f.kind == "missing":
                raise DraftError("bad_plural")
            return m.group(2) if f.value != 1 else (m.group(3) or "")
        return SLOT_RE.sub(slot, _literal(template))

    def line(self, template: str, *, keep: bool = False) -> None:
        text = self._fill(template)
        if keep:
            self._keep.add(len(self.lines))
        self.lines.append(text)

    def follow_ups(self) -> list[str]:
        out = []
        for key, f in self.facts.items():   # creation order
            if f.kind == "missing" and key in self._used:
                text = FOLLOW + self._fill(f.follow_up)
                if text not in out:
                    out.append(text)
        return out

    def render(self, limit: int | None = None) -> str:
        tail = self.follow_ups()
        lines = list(self.lines)
        if limit is not None and len("\n".join(lines + tail)) > limit:
            budget = limit - len("\n".join([MORE] + [lines[i] for i in sorted(self._keep)] + tail)) - 1
            kept, cut = [], False
            for i, text in enumerate(lines):
                if i in self._keep:
                    kept.append(text)
                elif not cut and len(text) + 1 <= budget:
                    kept.append(text)
                    budget -= len(text) + 1
                elif not cut:
                    cut = True
                    kept.append(MORE)
            lines = kept
        text = "\n".join(lines + tail)
        if unsupported(text, self) or (limit is not None and len(text) > limit):
            raise DraftError("unsupported_number" if unsupported(text, self) else "too_long")
        return text


def unsupported(text: str, draft: Draft) -> list[str]:
    """Figures in ``text`` that no shown fact of ``draft`` carries (for any boundary that rewords a draft)."""
    allowed = {t for k in draft._used for t in NUM_RE.findall(draft.facts[k].shown)}
    return [t for t in NUM_RE.findall(text) if t not in allowed]


def record(conn, draft: Draft, text: str) -> None:
    """Provenance for a rendered draft in the caller's connection: fact keys, kinds and origins, never values.
    Lazy and idempotent (same recipe, time and text = one row); never commits the caller's transaction."""
    digest = hashlib.sha256(json.dumps([draft.recipe, draft.now.isoformat(), text]).encode()).hexdigest()
    facts = [[k, f.kind, f.origin] for k, f in draft.facts.items()]
    conn.execute(LEDGER_DDL)
    conn.execute("INSERT OR IGNORE INTO planning_drafts_ledger (recipe, rendered_at, digest, facts) VALUES (?, ?, ?, ?)",
                 (draft.recipe, draft.now.isoformat(), digest, json.dumps(facts)))

"""Bills collector: the Bills Register markdown table (schema ``bills-register/v1``), personal lane only.

Columns: payee, category, due_rule, next_due, amount, autopay, status, source, last_seen. Eligible rows
are ``status`` ``active`` or ``autopay`` with ``next_due`` from ``overdue_days`` ago through
``horizon_days`` ahead. ``proposed`` rows are exposed as ``needs_confirmation`` (never eligible); any
other status is dropped. Runs of 4+ digits (account numbers) are masked in every text field.
"""
from __future__ import annotations

import hashlib
import re
from datetime import date, datetime, timedelta
from pathlib import Path

from ..schedule import to_local
from . import base

SOURCE = "bills"
SCHEMA = "bills-register/v1"
COLUMNS = ("payee", "category", "due_rule", "next_due", "amount", "autopay", "status", "source", "last_seen")
ELIGIBLE = {"active", "autopay"}
_DIGITS = re.compile(r"\d{4,}")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _mask(text):
    t = base.clip(text, 120)
    return _DIGITS.sub("••••", t) if t else t


def _cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def parse_table(text: str) -> list[dict] | None:
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if not line.strip().startswith("|"):
            continue
        header = [c.casefold() for c in _cells(line)]
        if not set(COLUMNS) <= set(header):
            continue
        rows = []
        for body in lines[i + 2:]:
            if not body.strip().startswith("|"):
                break
            cells = _cells(body)
            rows.append(dict(zip(header, cells + [""] * (len(header) - len(cells)))))
        return rows
    return None


def _amount(s: str):
    s = (s or "").replace("$", "").replace(",", "").strip()
    try:
        return round(float(s), 2)
    except ValueError:
        return None


def _yes(s: str) -> bool:
    return (s or "").strip().casefold() in {"yes", "y", "true", "1", "autopay"}


def collect(cfg: dict, now: datetime) -> base.Result:
    def body() -> base.Result:
        base.admit(cfg)
        if not cfg.get("path"):
            return base.failed(SOURCE, "not_configured")
        p = Path(cfg["path"]).expanduser()
        try:
            text = p.read_text(encoding="utf-8")
        except FileNotFoundError:
            return base.failed(SOURCE, "missing")
        if SCHEMA not in text:
            return base.failed(SOURCE, "schema_mismatch")
        rows = parse_table(text)
        if rows is None:
            return base.failed(SOURCE, "schema_mismatch")
        today = to_local(now).date()
        lo = today - timedelta(days=int(cfg.get("overdue_days", 14)))
        hi = today + timedelta(days=int(cfg.get("horizon_days", 7)))
        fetched = base.stamp(now)
        records = []
        for r in rows:
            status = r.get("status", "").strip().casefold()
            due_s = r.get("next_due", "").strip()
            due = date.fromisoformat(due_s) if _DATE.match(due_s) else None
            if status in ELIGIBLE:
                if due is None or not (lo <= due <= hi):
                    continue
                eligible, confirm = True, False
            elif status == "proposed":
                if due is not None and due > hi:
                    continue
                eligible, confirm = False, True
            else:
                continue
            payee = _mask(r.get("payee"))
            ref = "bill:" + hashlib.sha256(f"{payee}|{_mask(r.get('due_rule'))}".encode()).hexdigest()[:12]
            records.append(base.record(
                "personal", SOURCE, ref, fetched, payee=payee, category=_mask(r.get("category")),
                due_rule=_mask(r.get("due_rule")), next_due=due.isoformat() if due else None,
                overdue=bool(due and due < today), amount=_amount(r.get("amount", "")),
                autopay=_yes(r.get("autopay", "")), status=status, source_hint=_mask(r.get("source")),
                last_seen=_mask(r.get("last_seen")), eligible=eligible, needs_confirmation=confirm))
        records.sort(key=lambda x: (x["next_due"] or "9999", x["ref"]))
        records = records[: int(cfg.get("limit", 50))]
        return base.Result(records, base.coverage(SOURCE, True, None, len(records)))

    return base.guarded(SOURCE, body)

def validate_file(value):
    """Check a user-selected file before saving; does not change the register."""
    if not isinstance(value, str) or not Path(value).is_absolute():
        raise ValueError('Choose an absolute bills file path.')
    path = Path(value)
    try:
        if not path.is_file():
            raise ValueError('Bills file does not exist or is not a regular file.')
        with path.open('rb') as stream:
            raw = stream.read(2_000_001)
        if len(raw) > 2_000_000:
            raise ValueError('Bills file is too large (maximum 2 MB).')
        text = raw.decode('utf-8')
    except (OSError, UnicodeError) as exc:
        raise ValueError('Bills file could not be read as UTF-8 text.') from exc
    rows = parse_table(text)
    if SCHEMA not in text or rows is None:
        raise ValueError('Choose a bills-register/v1 Markdown table with all nine columns.')
    for row in rows:
        due = row.get('next_due', '').strip()
        if due:
            try:
                date.fromisoformat(due)
            except ValueError as exc:
                raise ValueError('Bills file has an invalid next_due date; use YYYY-MM-DD.') from exc
    return str(path)

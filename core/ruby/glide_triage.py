"""GLiDE 9B local first-stage triage & per-task selector (opt-in, off by default).

When ``controls/triage_mode.json`` sets ``mode == "glide9_triage"``, this module scores each visible item
individually on the local GLiDE 9B (8-bit) decision worker before invoking the main judge model:
- Computes real relative due timing (``due in N minutes`` / ``due in N days`` / ``due today`` / ``overdue``)
  against ``now`` rather than assuming raw records carry ``minutes_until``.
- Scrubs restricted titles (``work``, ``local_only``, ``pointer_only``, and recognized secrets) so no
  restricted title is sent in ``companion_task`` or over HTTP.
- Never silently drops overflow items when more than ``MAX_ITEMS`` records are visible.
- Respects ``fail_open`` (default ``on``) if the local worker is offline or times out.
"""
from __future__ import annotations

import json
import urllib.request
from datetime import date, datetime
from pathlib import Path

from . import secrets, triage_mode
from .schedule import to_local

MAX_ITEMS = 12
TIMEOUT_S = 8.0


def _when_label(rec: dict, now: datetime | None = None) -> str:
    mins = rec.get("minutes_until")
    if isinstance(mins, (int, float)) and 0 <= mins <= 180:
        return f"due in {int(mins)} minutes"
    due_raw = rec.get("due") or rec.get("next_due") or rec.get("start")
    if isinstance(due_raw, str) and now is not None:
        ref_local = to_local(now)
        if "T" in due_raw:
            try:
                due_dt = datetime.fromisoformat(due_raw)
                if due_dt.tzinfo is None:
                    due_dt = due_dt.replace(tzinfo=ref_local.tzinfo)
                delta_min = int(round((due_dt - ref_local).total_seconds() / 60.0))
                if delta_min < 0:
                    return "overdue"
                if delta_min <= 180:
                    return f"due in {delta_min} minutes"
            except ValueError:
                pass
        try:
            due_d = date.fromisoformat(due_raw[:10])
            days = (due_d - ref_local.date()).days
            if days < 0:
                return "overdue"
            if days == 0:
                return "due today"
            return f"due in {days} days"
        except ValueError:
            pass
    if rec.get("overdue") is True:
        return "overdue"
    if due_raw:
        return "due today"
    return "open"


def _is_restricted(rec: dict) -> bool:
    return bool(rec.get("lane") == "work" or rec.get("local_only") or rec.get("pointer_only"))


def _safe_title(rec: dict) -> str:
    if _is_restricted(rec):
        return "Protected item"
    title = str(rec.get("title") or rec.get("subject") or rec.get("payee") or rec.get("ref") or "").strip()
    if not title or secrets.contains(title):
        return "Protected item"
    return title[:160]


def format_items(records: list[dict], now: datetime | None = None) -> list[str]:
    lines = []
    for n, rec in enumerate((records or [])[:MAX_ITEMS], 1):
        if not isinstance(rec, dict):
            continue
        lines.append(f"{n}. {_safe_title(rec)} ({_when_label(rec, now)})")
    return lines


def format_per_task(records: list[dict], now: datetime | None = None) -> list[dict]:
    """Build privacy-scrubbed per-task dicts ``{ref, task, companion_task}`` for GLiDE 9B selection."""
    cleaned = []
    for rec in (records or [])[:MAX_ITEMS]:
        if not isinstance(rec, dict):
            continue
        ref = str(rec.get("ref") or "").strip()
        if not ref:
            continue
        restricted = _is_restricted(rec)
        cleaned.append((ref, f"{_safe_title(rec)} ({_when_label(rec, now)})", restricted))

    items = []
    for i, (ref, task_str, _) in enumerate(cleaned):
        # Never leak a restricted item's title into another item's companion_task
        others = [t for j, (_, t, restr) in enumerate(cleaned) if j != i and not restr][:2]
        companion = "; ".join(others) if others else "None"
        items.append({"ref": ref, "task": task_str, "companion_task": companion})
    return items


def _http_score(endpoint: str, items: list[dict]) -> tuple[float, str | None]:
    req = urllib.request.Request(
        f"http://{endpoint}/triage",
        data=json.dumps({"items": items}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
        doc = json.loads(resp.read(32768).decode("utf-8"))
    val = doc.get("best_p") if "best_p" in doc else doc.get("p_escalate")
    if not isinstance(val, (int, float)) or not 0.0 <= float(val) <= 1.0:
        raise ValueError("invalid_triage_score")
    best_ref = doc.get("best_ref")
    if best_ref is not None and not isinstance(best_ref, str):
        best_ref = None
    return float(val), best_ref


def evaluate(data: Path, records: list[dict], *, scorer=None, now: datetime | None = None) -> dict:
    """Return ``{'decision': 'skip'|'silent'|'escalate', 'selected_ref': str|None, ...}``."""
    cfg = triage_mode.load(data)
    if cfg["mode"] != "glide9_triage":
        return {"decision": "skip", "reason": "triage_off"}
    all_recs = [r for r in (records or []) if isinstance(r, dict) and str(r.get("ref") or "").strip()]
    overflow = len(all_recs) > MAX_ITEMS
    has_restricted = any(_is_restricted(r) for r in all_recs[:MAX_ITEMS])
    items = format_per_task(all_recs, now=now)
    if not items:
        return {"decision": "silent", "reason": "no_items", "p_escalate": 0.0, "threshold": cfg["threshold"]}
    try:
        if scorer is not None:
            raw = scorer(items)
            if isinstance(raw, tuple):
                p, best_ref = float(raw[0]), raw[1]
            elif isinstance(raw, dict):
                p = float(raw.get("best_p", raw.get("p_escalate")))
                best_ref = raw.get("best_ref")
            else:
                p, best_ref = float(raw), None
        else:
            p, best_ref = _http_score(cfg["endpoint"], items)
        if not 0.0 <= p <= 1.0:
            raise ValueError("score_out_of_range")
    except Exception as exc:  # noqa: BLE001 — fail_open protects urgent items when worker is down
        if cfg["fail_open"] == "on":
            return {"decision": "escalate", "selected_ref": None, "reason": f"glide_fail_open:{type(exc).__name__}"}
        return {"decision": "silent", "reason": f"glide_unavailable:{type(exc).__name__}"}

    valid_refs = {it["ref"] for it in items}
    if best_ref not in valid_refs:
        best_ref = None

    if p < cfg["threshold"]:
        # Never silence unscored overflow or scrubbed restricted items
        if overflow:
            return {"decision": "escalate", "reason": "glide_overflow_escalate", "p_escalate": round(p, 4),
                    "threshold": cfg["threshold"], "selected_ref": None}
        if has_restricted:
            return {"decision": "escalate", "reason": "glide_restricted_escalate", "p_escalate": round(p, 4),
                    "threshold": cfg["threshold"], "selected_ref": None}
        return {"decision": "silent", "reason": "glide_below_threshold", "p_escalate": round(p, 4),
                "threshold": cfg["threshold"], "selected_ref": best_ref}
    return {"decision": "escalate", "reason": "glide_escalate", "p_escalate": round(p, 4),
            "threshold": cfg["threshold"], "selected_ref": best_ref}

"""GLiDE 9B local first-stage triage & per-task selector (opt-in, off by default).

When ``controls/triage_mode.json`` sets ``mode == "glide9_triage"``, this module scores each visible item
individually on the local GLiDE 9B (8-bit) decision worker (~230 ms/item on RTX 5070 Ti) before invoking
the main judge model:
- If ``best_p < threshold`` -> short-circuits to ``silent`` (0 main/cloud model calls).
- If ``best_p >= threshold`` -> escalates to the main judge model with ``selected_ref`` so the writer
  focuses directly on the winning task.
- If the local worker is unreachable or times out -> respects ``fail_open`` (default ``on``: falls through
  to the main judge so urgent reminders are never dropped).
"""
from __future__ import annotations

import json
import urllib.request
from pathlib import Path

from . import triage_mode

MAX_ITEMS = 12
TIMEOUT_S = 8.0


def _when_label(rec: dict) -> str:
    mins = rec.get("minutes_until")
    if isinstance(mins, (int, float)) and 0 <= mins <= 120:
        return f"due in {int(mins)} minutes"
    if rec.get("overdue") is True:
        return "overdue"
    if rec.get("due") or rec.get("next_due"):
        return "due today"
    return "open"


def format_items(records: list[dict]) -> list[str]:
    lines = []
    for n, rec in enumerate((records or [])[:MAX_ITEMS], 1):
        if not isinstance(rec, dict):
            continue
        title = str(rec.get("title") or rec.get("subject") or rec.get("payee") or rec.get("ref") or "").strip()
        if not title:
            continue
        lines.append(f"{n}. {title[:160]} ({_when_label(rec)})")
    return lines


def format_per_task(records: list[dict]) -> list[dict]:
    """Build per-task dicts ``{ref, task, companion_task}`` for calibrated per-task GLiDE 9B selection."""
    cleaned = []
    for rec in (records or [])[:MAX_ITEMS]:
        if not isinstance(rec, dict):
            continue
        ref = str(rec.get("ref") or "").strip()
        title = str(rec.get("title") or rec.get("subject") or rec.get("payee") or ref).strip()
        if not ref or not title:
            continue
        cleaned.append((ref, f"{title[:160]} ({_when_label(rec)})"))

    items = []
    for i, (ref, task_str) in enumerate(cleaned):
        others = [t for j, (_, t) in enumerate(cleaned) if j != i][:2]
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


def evaluate(data: Path, records: list[dict], *, scorer=None) -> dict:
    """Return ``{'decision': 'skip'|'silent'|'escalate', 'selected_ref': str|None, ...}``."""
    cfg = triage_mode.load(data)
    if cfg["mode"] != "glide9_triage":
        return {"decision": "skip", "reason": "triage_off"}
    items = format_per_task(records)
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
        return {"decision": "silent", "reason": "glide_below_threshold", "p_escalate": round(p, 4),
                "threshold": cfg["threshold"], "selected_ref": best_ref}
    return {"decision": "escalate", "reason": "glide_escalate", "p_escalate": round(p, 4),
            "threshold": cfg["threshold"], "selected_ref": best_ref}

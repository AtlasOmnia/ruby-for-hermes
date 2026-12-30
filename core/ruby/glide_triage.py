"""GLiDE 9B local first-stage triage gate (opt-in, off by default).

When ``controls/triage_mode.json`` sets ``mode == "glide9_triage"``, this module scores the current tick's
visible items with the local GLiDE 9B (8-bit) decision worker (~230 ms on RTX 5070 Ti) before invoking the
main/cloud judge model:
- If ``p_escalate < threshold`` -> short-circuits to ``silent`` (saving main/cloud model calls and reducing
  unwanted interruptions).
- If ``p_escalate >= threshold`` -> escalates to the main judge model.
- If the local worker is unreachable or times out -> respects ``fail_open`` (default ``on``: falls through to
  the main judge so urgent reminders are never dropped).
"""
from __future__ import annotations

import json
import urllib.request
from pathlib import Path

from . import triage_mode

MAX_ITEMS = 12
TIMEOUT_S = 3.0


def format_items(records: list[dict]) -> list[str]:
    lines = []
    for n, rec in enumerate((records or [])[:MAX_ITEMS], 1):
        if not isinstance(rec, dict):
            continue
        title = str(rec.get("title") or rec.get("subject") or rec.get("payee") or rec.get("ref") or "").strip()
        if not title:
            continue
        mins = rec.get("minutes_until")
        if isinstance(mins, (int, float)) and 0 <= mins <= 120:
            when = f"in {int(mins)} minutes"
        elif rec.get("overdue") is True:
            when = "overdue"
        elif rec.get("due") or rec.get("next_due"):
            when = "due today"
        else:
            when = "open"
        lines.append(f"{n}. {title[:160]} ({when})")
    return lines


def _http_score(endpoint: str, lines: list[str]) -> float:
    req = urllib.request.Request(
        f"http://{endpoint}/triage",
        data=json.dumps({"tasks": lines}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
        doc = json.loads(resp.read(16384).decode("utf-8"))
    val = doc.get("p_escalate")
    if not isinstance(val, (int, float)) or not 0.0 <= float(val) <= 1.0:
        raise ValueError("invalid_triage_score")
    return float(val)


def evaluate(data: Path, records: list[dict], *, scorer=None) -> dict:
    """Return ``{'decision': 'skip'|'silent'|'escalate', ...}``."""
    cfg = triage_mode.load(data)
    if cfg["mode"] != "glide9_triage":
        return {"decision": "skip", "reason": "triage_off"}
    lines = format_items(records)
    if not lines:
        return {"decision": "silent", "reason": "no_items", "p_escalate": 0.0, "threshold": cfg["threshold"]}
    try:
        p = float(scorer(lines)) if scorer is not None else _http_score(cfg["endpoint"], lines)
        if not 0.0 <= p <= 1.0:
            raise ValueError("score_out_of_range")
    except Exception as exc:  # noqa: BLE001 — fail_open protects urgent items when worker is down
        if cfg["fail_open"] == "on":
            return {"decision": "escalate", "reason": f"glide_fail_open:{type(exc).__name__}"}
        return {"decision": "silent", "reason": f"glide_unavailable:{type(exc).__name__}"}

    if p < cfg["threshold"]:
        return {"decision": "silent", "reason": "glide_below_threshold", "p_escalate": round(p, 4),
                "threshold": cfg["threshold"]}
    return {"decision": "escalate", "reason": "glide_escalate", "p_escalate": round(p, 4),
            "threshold": cfg["threshold"]}

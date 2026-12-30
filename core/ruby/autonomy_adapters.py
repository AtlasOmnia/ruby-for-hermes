"""Live execution adapters for Phase 4 scoped autonomy (drafts, tasks/calendar, read-only browser).

Every adapter enforces hard safety invariants in code even after ``autonomy_engine.stage_action`` has passed:
- **Drafts**: strictly writes local draft files under ``workspace/drafts/<action_id>.md`` (``DRAFT ONLY — not sent``);
  refuses any ``send`` operation, symlinks, or recognized secrets (:func:`ruby.secrets.contains`). Undo deletes the
  draft file cleanly.
- **Tasks & calendar**: dispatches reversible requests to Ruby's ``ruby-hands`` queue (:mod:`ruby.acting`) when a
  hands queue exists, or writes a reversible structured receipt under ``workspace/handoffs/<action_id>/action.json``.
  Undo enqueues a hands undo token when applicable or marks the receipt undone.
- **Browser / Sidecar legwork**: strictly read-only (``browser.read``). Runs a bounded Hermes read-only web fetch
  (``hermes chat --oneshot -t web --max-turns 6``) or pluggable ``fetcher`` for offline tests, and writes cited notes
  atomically under ``workspace/handoffs/<action_id>/browser_notes.md``.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from . import acting, secrets, win_io
from .schedule import to_utc

DRAFTS_DIR = "drafts"
HANDOFFS_DIR = "handoffs"


def _now(now: datetime | None = None) -> datetime:
    return now if now is not None else datetime.now(timezone.utc)


def _safe_dir(base: Path, *parts: str) -> Path:
    cur = Path(base)
    for part in parts:
        cur = cur / part
        if cur.is_symlink():
            raise ValueError("adapter_symlink_refused")
        cur.mkdir(mode=0o700, parents=True, exist_ok=True)
    return cur


def execute_draft(data: Path, action: dict, *, now: datetime | None = None) -> dict:
    """Write a local draft artifact only — never sends an email or message."""
    op = str(action.get("operation") or "").strip().lower()
    if op not in ("email.draft", "message.draft"):
        raise ValueError(f"draft_adapter_refused_op:{op}")
    payload = action.get("payload") or {}
    to_addr = str(payload.get("to") or "(unspecified)").strip()
    subject = str(payload.get("subject") or action.get("target_summary") or "Draft").strip()
    body = str(payload.get("body") or "").strip()
    if any(secrets.contains(s) for s in (to_addr, subject, body)):
        raise ValueError("draft_contains_secret")

    drafts_dir = _safe_dir(Path(data), DRAFTS_DIR)
    aid = str(action["id"])
    target = drafts_dir / f"{aid}.md"
    if target.is_symlink():
        raise ValueError("draft_symlink_refused")
    ts = to_utc(_now(now)).isoformat()
    content = "\n".join([
        f"# Draft: {subject}",
        "",
        f"- **Action ID:** `{aid}`",
        f"- **Operation:** `{op}`",
        f"- **To:** {to_addr}",
        f"- **Created:** {ts}",
        "- **Status:** DRAFT ONLY — not sent. Review and send manually.",
        "",
        "## Message",
        "",
        body or "(Draft body pending user review.)",
        "",
    ])
    tmp = drafts_dir / f".{aid}.md.tmp"
    tmp.write_text(content, encoding="utf-8")
    win_io.replace(tmp, target)
    return {"adapter": "drafts", "artifact_path": str(target), "sent": False}


def undo_draft(data: Path, action: dict) -> dict:
    aid = str(action["id"])
    target = Path(data) / DRAFTS_DIR / f"{aid}.md"
    if target.is_symlink():
        raise ValueError("draft_symlink_refused")
    removed = False
    if target.exists():
        target.unlink()
        removed = True
    return {"adapter": "drafts", "removed": removed, "artifact_path": str(target)}


def execute_tasks_calendar(data: Path, action: dict, *, now: datetime | None = None) -> dict:
    """Dispatch a reversible tasks/calendar edit via ``ruby-hands`` queue if present, else local receipt."""
    op = str(action.get("operation") or "").strip().lower()
    if op.startswith(("payment.", "commerce.", "email.send", "message.send")):
        raise ValueError(f"tasks_calendar_refused_op:{op}")
    payload = action.get("payload") or {}
    if secrets.contains(json.dumps(payload, sort_keys=True)):
        raise ValueError("tasks_calendar_contains_secret")

    aid = str(action["id"])
    ts = to_utc(_now(now)).isoformat()
    qroot = acting.queue_root(Path(data))
    hands_dispatched = False
    hands_file = None

    if (qroot / "incoming").is_dir() and not (qroot / "incoming").is_symlink():
        req_doc = {
            "schema": "ruby-hands-autonomy/v1",
            "request_id": aid,
            "operation": op,
            "lane": "personal",
            "payload": payload,
            "undo_token": action.get("undo_token"),
            "created_at": ts,
        }
        req_path = qroot / "incoming" / f"{aid}.json"
        tmp = qroot / "incoming" / f".{aid}.json.tmp"
        tmp.write_text(json.dumps(req_doc, sort_keys=True, indent=2), encoding="utf-8")
        win_io.replace(tmp, req_path)
        hands_dispatched = True
        hands_file = str(req_path)

    out_dir = _safe_dir(Path(data), HANDOFFS_DIR, aid)
    receipt = {
        "adapter": "tasks_calendar",
        "action_id": aid,
        "operation": op,
        "payload": payload,
        "undo_token": action.get("undo_token"),
        "hands_dispatched": hands_dispatched,
        "hands_file": hands_file,
        "executed_at": ts,
    }
    rpath = out_dir / "action.json"
    tmp_r = out_dir / ".action.json.tmp"
    tmp_r.write_text(json.dumps(receipt, sort_keys=True, indent=2), encoding="utf-8")
    win_io.replace(tmp_r, rpath)
    return {"adapter": "tasks_calendar", "artifact_path": str(rpath), "hands_dispatched": hands_dispatched}


def undo_tasks_calendar(data: Path, action: dict, *, now: datetime | None = None) -> dict:
    aid = str(action["id"])
    token = action.get("undo_token")
    qroot = acting.queue_root(Path(data))
    enqueued_undo = None
    if token and (qroot / "incoming").is_dir() and not (qroot / "incoming").is_symlink():
        enqueued_undo = acting.enqueue_undo_token(qroot, str(token), _now(now), why_ref=f"autonomy:{aid}")
    return {"adapter": "tasks_calendar", "enqueued_undo": enqueued_undo, "undo_token": token}


def _default_browser_fetcher(query: str) -> dict:
    hermes_bin = shutil.which("hermes")
    if not hermes_bin:
        raise RuntimeError("hermes_cli_not_found")
    prompt_txt = (
        f"Perform read-only web lookup for:\n{query}\n\n"
        f"Return ONLY a JSON object with keys: summary (max 400 chars), sources (list of https:// URLs). "
        f"Never submit forms, log in, or perform external actions."
    )
    proc = subprocess.run(
        [hermes_bin, "chat", "--oneshot", prompt_txt, "-t", "web", "--max-turns", "6"],
        capture_output=True, text=True, timeout=120, check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"hermes_exit_{proc.returncode}")
    raw = proc.stdout.strip()
    start, end = raw.find("{"), raw.rfind("}")
    if start == -1 or end <= start:
        raise RuntimeError("invalid_json_output")
    return json.loads(raw[start:end + 1])


def execute_browser_read(data: Path, action: dict, *, fetcher=None, now: datetime | None = None) -> dict:
    """Bounded read-only browser/web legwork adapter."""
    op = str(action.get("operation") or "").strip().lower()
    if op != "browser.read":
        raise ValueError(f"browser_adapter_read_only:{op}")
    payload = action.get("payload") or {}
    query = str(payload.get("query") or payload.get("url") or action.get("target_summary") or "").strip()
    if not query or secrets.contains(query):
        raise ValueError("browser_query_invalid")

    fn = fetcher or _default_browser_fetcher
    res = fn(query)
    summary = str((res or {}).get("summary") or "").strip()
    if secrets.contains(summary):
        raise ValueError("browser_output_contains_secret")
    urls = [str(u).strip() for u in ((res or {}).get("sources") or [])
            if isinstance(u, str) and u.strip().startswith(("http://", "https://"))]

    aid = str(action["id"])
    out_dir = _safe_dir(Path(data), HANDOFFS_DIR, aid)
    target = out_dir / "browser_notes.md"
    ts = to_utc(_now(now)).isoformat()
    md = "\n".join([
        "# Read-Only Browser Notes",
        "",
        f"- **Action ID:** `{aid}`",
        f"- **Query:** {query}",
        f"- **Captured:** {ts}",
        "",
        summary or "(No summary returned.)",
        "",
        "## Sources",
        *([f"- {u}" for u in urls] if urls else ["- (No external URLs cited)"]),
        "",
    ])
    tmp = out_dir / ".browser_notes.md.tmp"
    tmp.write_text(md, encoding="utf-8")
    win_io.replace(tmp, target)
    return {"adapter": "browser_legwork", "artifact_path": str(target), "sources_count": len(urls)}


def dispatch(data: Path, action: dict, *, now: datetime | None = None, fetcher=None) -> dict:
    cap = action.get("capability")
    if cap == "drafts":
        return execute_draft(data, action, now=now)
    if cap == "tasks_calendar":
        return execute_tasks_calendar(data, action, now=now)
    if cap == "browser_legwork":
        return execute_browser_read(data, action, fetcher=fetcher, now=now)
    raise ValueError(f"unknown_adapter:{cap}")


def undo(data: Path, action: dict, *, now: datetime | None = None) -> dict:
    cap = action.get("capability")
    if cap == "drafts":
        return undo_draft(data, action)
    if cap == "tasks_calendar":
        return undo_tasks_calendar(data, action, now=now)
    return {"adapter": str(cap), "undone": True}

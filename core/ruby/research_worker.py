"""Bounded autonomous background research worker (Phase 2).

Off by default unless ``workspace/controls/research_mode.json`` sets ``mode`` to ``offer_only`` or
``auto_prepare`` (:mod:`ruby.research_mode`).

When enabled, this worker replaces the manual copy-paste handoff in :mod:`ruby.goal_offers`:
- Enqueues bounded, read-only research jobs (linked to an accepted ``goal_offers`` row or standalone goal topic).
- Enforces hard safety gates in code before any execution:
  1. Mode must not be ``off``.
  2. Daily run count (``daily_runs``) and daily spend cap (``max_budget_usd``) enforced from SQLite.
  3. Read-only topic screen: refuses tasks that ask to post, message, send, buy, book, delete, sign in, or handle
     passwords/credentials, and refuses any prompt containing a recognized secret (:mod:`ruby.secrets`).
  4. Output sanitization: writes formula-injection-safe ``result.csv`` + cited ``report.md`` atomically under
     ``workspace/handoffs/<offer_id or job_id>/``; never overwrites symlinks.
- When linked to a ``goal_offers`` row, automatically marks the offer ``result_in`` once ``result.csv`` is written,
  so Ruby Controls displays the completed table without manual copy-paste.

Supports a pluggable ``executor(job, allowed_sources)`` for offline deterministic tests, plus a built-in bounded
Hermes oneshot executor (:func:`hermes_web_executor`) for real web research.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from . import research_mode, secrets, store, win_io
from .schedule import to_local, to_utc

TABLE = "research_jobs"
STATES = ("queued", "running", "completed", "failed", "cancelled")
HANDOFFS = "handoffs"
CSV_NAME = "result.csv"
REPORT_NAME = "report.md"
MAX_ROWS = 200
MAX_COLS = 8
MAX_CELL_CHARS = 400
MAX_TOPIC_CHARS = 300

DDL = """CREATE TABLE IF NOT EXISTS research_jobs (
    id TEXT PRIMARY KEY,
    offer_id TEXT,
    goal_id INTEGER,
    topic TEXT NOT NULL,
    columns TEXT NOT NULL,
    sources TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('queued','running','completed','failed','cancelled')),
    local_day TEXT NOT NULL,
    created_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT,
    result_dir TEXT,
    summary TEXT,
    source_urls TEXT,
    cost_usd REAL NOT NULL DEFAULT 0.0,
    error TEXT
)"""

# Read-only screen: research jobs may gather, compare, list, and tabulate — never act externally or touch secrets.
_FORBIDDEN_ACTION_RE = re.compile(
    r"\b(?:"
    r"send\s+(?:an?\s+)?(?:email|message|text|dm|sms|reply)|"
    r"post\s+(?:[\w\s]{0,24}\s+)?(?:to|on)\b|publish\s+(?:[\w\s]{0,24}\s+)?(?:to|on)\b|tweet\b|"
    r"buy\s+|purchase\s+|place\s+an?\s+order|checkout\b|pay\s+(?:the|my|for)\b|wire\s+transfer\b|"
    r"book\s+(?:a|an|the|my)\s+(?:flight|hotel|table|room|trip|appointment|ticket)|"
    r"reserve\s+(?:a|an|the)\s+|cancel\s+(?:my|the)\s+|"
    r"(?:fill\s+(?:out|in)|submit)\s+(?:the\s+|a\s+|an\s+)?[\w\s]{0,24}\bform\b|"
    r"sign\s+in\b|log\s+in\b|login\b|password\b|passcode\b|otp\b|2fa\b|cvv\b|ssn\b"
    r")",
    re.I,
)
_FORMULA_LEAD = ("=", "+", "-", "@", "\t", "\r")
MIN_RUN_COST_USD = 0.25  # conservative per-run floor so max_budget_usd always enforces a ceiling


def _now(now: datetime | None = None) -> datetime:
    return now if now is not None else datetime.now(timezone.utc)


def _new_id(seed: str) -> str:
    return "rj" + hashlib.sha256(seed.encode("utf-8")).hexdigest()[:12]


@contextmanager
def _db(data: Path):
    conn = store.open_store(Path(data))
    try:
        conn.execute(DDL)
        has_idx = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='index' AND name='research_jobs_offer_unique'"
        ).fetchone()
        if not has_idx:
            # Atomic upgrade: reconcile any pre-existing duplicate offer_id rows before creating the unique index
            # Keep one surviving row (completed > running > queued > oldest); detach losers (offer_id=NULL) to preserve spend/history
            # and cancel any losing queued row so run_pending executes only the single surviving job.
            conn.execute("BEGIN IMMEDIATE")
            try:
                dups = conn.execute(
                    "SELECT offer_id FROM research_jobs WHERE offer_id IS NOT NULL "
                    "GROUP BY offer_id HAVING COUNT(*) > 1"
                ).fetchall()
                for (oid,) in dups:
                    rows = conn.execute(
                        "SELECT id, state FROM research_jobs WHERE offer_id = ? "
                        "ORDER BY CASE state WHEN 'completed' THEN 0 WHEN 'running' THEN 1 WHEN 'queued' THEN 2 ELSE 3 END, "
                        "created_at ASC, id ASC",
                        (oid,),
                    ).fetchall()
                    for loser in rows[1:]:
                        if loser["state"] == "queued":
                            conn.execute(
                                "UPDATE research_jobs SET offer_id = NULL, state = 'cancelled', "
                                "error = 'deduped_duplicate_offer' WHERE id = ?",
                                (loser["id"],),
                            )
                        else:
                            conn.execute("UPDATE research_jobs SET offer_id = NULL WHERE id = ?", (loser["id"],))
                conn.execute(
                    "CREATE UNIQUE INDEX IF NOT EXISTS research_jobs_offer_unique "
                    "ON research_jobs(offer_id) WHERE offer_id IS NOT NULL"
                )
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        conn.commit()
        yield conn
    finally:
        conn.close()


def screen_topic(topic: str) -> str | None:
    """Return a refusal code if ``topic`` violates read-only research boundaries, else None."""
    if not isinstance(topic, str) or not topic.strip():
        return "empty_topic"
    if len(topic) > MAX_TOPIC_CHARS:
        return "topic_too_long"
    if _FORBIDDEN_ACTION_RE.search(topic):
        return "forbidden_action"
    if secrets.contains(topic):
        return "contains_secret"
    return None


def _safe_cell(val) -> str:
    s = " ".join(str("" if val is None else val).split())[:MAX_CELL_CHARS]
    if s and s[0] in _FORMULA_LEAD:
        s = "'" + s
    return s


def _daily_usage(conn, local_day: str) -> tuple[int, float]:
    """Count jobs whose execution local_day matches ``local_day`` (running, completed, or failed)."""
    row = conn.execute(
        "SELECT COUNT(*), COALESCE(SUM(CASE WHEN cost_usd > 0 THEN cost_usd ELSE ? END), 0.0) "
        "FROM research_jobs "
        "WHERE local_day = ? AND state IN ('running', 'completed', 'failed')",
        (MIN_RUN_COST_USD, local_day),
    ).fetchone()
    return int(row[0] or 0), float(row[1] or 0.0)


def _write_deliverables(data: Path, folder_name: str, *, columns: list[str], rows: list[dict],
                        summary: str, source_urls: list[str], report_md: str | None = None) -> Path:
    # Scan headers, EVERY CSV cell (dict OR list/tuple rows), URLs, and summary/report for secrets
    if any(secrets.contains(str(c)) for c in columns):
        raise ValueError("output_contains_secret")
    if secrets.contains(summary) or (report_md and secrets.contains(report_md)):
        raise ValueError("output_contains_secret")
    for r in rows[:MAX_ROWS]:
        vals = r.values() if isinstance(r, dict) else (r if isinstance(r, (list, tuple)) else [r])
        if any(secrets.contains(str(v)) for v in vals):
            raise ValueError("output_contains_secret")
    if any(secrets.contains(str(u)) for u in source_urls):
        raise ValueError("output_contains_secret")

    base = Path(data) / HANDOFFS
    base.mkdir(parents=True, exist_ok=True)
    if base.is_symlink():
        raise ValueError("handoffs_symlink")
    out_dir = base / folder_name
    if out_dir.is_symlink():
        raise ValueError("result_dir_symlink")
    out_dir.mkdir(mode=0o700, exist_ok=True)

    cols = [str(c).strip()[:32] for c in (columns or ["Item", "Details", "Source"])[:MAX_COLS] if str(c).strip()]
    if not cols:
        cols = ["Item", "Details", "Source"]

    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(cols)
    for row in (rows or [])[:MAX_ROWS]:
        if isinstance(row, dict):
            writer.writerow([_safe_cell(row.get(c, "")) for c in cols])
        elif isinstance(row, (list, tuple)):
            padded = list(row)[:len(cols)] + [""] * max(0, len(cols) - len(row))
            writer.writerow([_safe_cell(v) for v in padded])
    csv_bytes = buf.getvalue().encode("utf-8")
    csv_tmp = out_dir / f".{CSV_NAME}.tmp"
    csv_tmp.write_bytes(csv_bytes)
    win_io.replace(csv_tmp, out_dir / CSV_NAME)

    urls = [str(u).strip() for u in (source_urls or []) if isinstance(u, str) and u.strip().startswith(("http://", "https://"))]
    md = report_md.strip() if isinstance(report_md, str) and report_md.strip() else "\n".join([
        "# Research Deliverable",
        "",
        summary.strip() or "(No summary provided.)",
        "",
        "## Sources",
        *([f"- {u}" for u in urls] if urls else ["- (No external URLs cited)"]),
        "",
        "_Prepared automatically by Ruby background research (read-only). Verify details before acting._",
    ])
    md_tmp = out_dir / f".{REPORT_NAME}.tmp"
    md_tmp.write_text(md + "\n", encoding="utf-8")
    win_io.replace(md_tmp, out_dir / REPORT_NAME)
    return out_dir


def enqueue(data: Path, *, topic: str, columns: list[str] | None = None, offer_id: str | None = None,
            goal_id: int | None = None, sources: list[str] | None = None, now: datetime | None = None) -> dict:
    """Queue one bounded research job if research_mode is enabled and topic passes safety screening."""
    cfg = research_mode.load(data)
    if cfg["mode"] == "off":
        return {"ok": False, "code": "research_off"}
    bad = screen_topic(topic)
    if bad:
        return {"ok": False, "code": bad}
    allowed = cfg["sources"]
    req_sources = list(sources) if sources is not None else list(allowed)
    if not req_sources or any(s not in allowed for s in req_sources):
        return {"ok": False, "code": "source_not_allowed"}
    cols = [str(c).strip()[:32] for c in (columns or ["Item", "Details", "Source"])[:MAX_COLS] if str(c).strip()]
    if not cols:
        cols = ["Item", "Details", "Source"]

    ts = _now(now)
    local_day = to_local(ts).date().isoformat()
    iso_utc = to_utc(ts).isoformat()
    jid = _new_id(f"{iso_utc}|{offer_id}|{goal_id}|{topic}")
    with _db(data) as conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            if offer_id is not None:
                dup = conn.execute("SELECT id FROM research_jobs WHERE offer_id = ?", (offer_id,)).fetchone()
                if dup is not None:
                    conn.execute("ROLLBACK")
                    return {"ok": False, "code": "offer_already_queued", "job_id": dup["id"]}
            runs, spent = _daily_usage(conn, local_day)
            if runs >= cfg["daily_runs"]:
                conn.execute("ROLLBACK")
                return {"ok": False, "code": "daily_cap_reached"}
            if spent + MIN_RUN_COST_USD > cfg["max_budget_usd"] + 1e-9:
                conn.execute("ROLLBACK")
                return {"ok": False, "code": "budget_exceeded"}
            conn.execute(
                "INSERT INTO research_jobs (id, offer_id, goal_id, topic, columns, sources, state, local_day, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, 'queued', ?, ?)",
                (jid, offer_id, goal_id, topic.strip(), json.dumps(cols), json.dumps(req_sources), local_day, iso_utc),
            )
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
    return {"ok": True, "job_id": jid, "state": "queued", "sources": req_sources}


def enqueue_for_offer(data: Path, offer_id: str, *, now: datetime | None = None) -> dict:
    """Queue a background research job for an accepted ``goal_offers`` row."""
    cfg = research_mode.load(data)
    if cfg["mode"] == "off":
        return {"ok": False, "code": "research_off"}
    with _db(data) as conn:
        row = conn.execute(
            "SELECT id, goal_id, state, goal_title, task, columns FROM goal_offers WHERE id = ?",
            (offer_id,),
        ).fetchone()
    if row is None:
        return {"ok": False, "code": "offer_not_found"}
    if row["state"] not in ("accepted", "brief_ready"):
        return {"ok": False, "code": "offer_not_accepted"}
    cols = json.loads(row["columns"] or "[]")
    topic = f"{row['goal_title']}: {row['task']}" if row["goal_title"] else str(row["task"] or "")
    return enqueue(data, topic=topic[:MAX_TOPIC_CHARS], columns=cols, offer_id=offer_id,
                   goal_id=row["goal_id"], now=now)


def list_jobs(data: Path, *, limit: int = 20) -> list[dict]:
    """Return recent research jobs newest-first."""
    if not (Path(data) / "ruby.db").exists():
        return []
    with _db(data) as conn:
        rows = conn.execute(
            "SELECT id, offer_id, goal_id, topic, columns, sources, state, local_day, created_at, started_at, "
            "finished_at, result_dir, summary, source_urls, cost_usd, error "
            "FROM research_jobs ORDER BY created_at DESC LIMIT ?",
            (max(1, min(100, int(limit))),),
        ).fetchall()
    out = []
    for r in rows:
        out.append({
            "id": r["id"],
            "offer_id": r["offer_id"],
            "goal_id": r["goal_id"],
            "topic": r["topic"],
            "columns": json.loads(r["columns"] or "[]"),
            "sources": json.loads(r["sources"] or "[]"),
            "state": r["state"],
            "local_day": r["local_day"],
            "created_at": r["created_at"],
            "started_at": r["started_at"],
            "finished_at": r["finished_at"],
            "result_dir": r["result_dir"],
            "summary": r["summary"],
            "source_urls": json.loads(r["source_urls"] or "[]"),
            "cost_usd": float(r["cost_usd"] or 0.0),
            "error": r["error"],
        })
    return out


def hermes_web_executor(job: dict, allowed_sources: list[str]) -> dict:
    """Bounded, read-only Hermes CLI oneshot web-research executor.

    Invokes ``hermes chat --oneshot`` fenced to ``-t web`` (read-only web search/extract, no terminal/file writes)
    with ``--max-turns 8`` and asks for strict JSON containing ``summary``, ``rows``, and ``sources``.
    """
    if "web" not in allowed_sources:
        raise RuntimeError("web_source_not_allowed")
    hermes_bin = shutil.which("hermes")
    if not hermes_bin:
        raise RuntimeError("hermes_cli_not_found")
    cols = job["columns"]
    prompt_txt = (
        f"Perform read-only web research on this topic:\n{job['topic']}\n\n"
        f"Return ONLY a single JSON object (no markdown fences) with keys:\n"
        f"- summary: concise plain-text summary (max 400 chars)\n"
        f"- rows: list of objects, each with exact keys {json.dumps(cols)} (max 25 rows)\n"
        f"- sources: list of full https:// URLs you verified\n"
        f"- cost_usd: estimated USD cost as a float (or 0.25 if unknown)\n"
        f"Never invent facts or URLs. Do not attempt any external action, login, or form submission."
    )
    proc = subprocess.run(
        [hermes_bin, "chat", "-q", prompt_txt, "-Q", "-t", "web", "--max-turns", "8"],
        capture_output=True, text=True, timeout=180, check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"hermes_exit_{proc.returncode}")
    raw = proc.stdout.strip()
    start = raw.find("{")
    end = raw.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise RuntimeError("invalid_json_output")
    parsed = json.loads(raw[start:end + 1])
    return {
        "summary": str(parsed.get("summary") or "")[:600],
        "rows": parsed.get("rows") if isinstance(parsed.get("rows"), list) else [],
        "sources": parsed.get("sources") if isinstance(parsed.get("sources"), list) else [],
        "cost_usd": float(parsed.get("cost_usd") or 0.0),
    }


def run_job(data: Path, job_id: str, *, executor=None, now: datetime | None = None) -> dict:
    """Execute one queued research job with cap/budget checks and atomic deliverable output."""
    cfg = research_mode.load(data)
    if cfg["mode"] == "off":
        return {"ok": False, "code": "research_off"}
    ts = _now(now)
    local_day = to_local(ts).date().isoformat()
    iso_start = to_utc(ts).isoformat()

    with _db(data) as conn:
        # Single atomic write transaction: check caps, verify offer, and claim queued -> running
        conn.execute("BEGIN IMMEDIATE")
        try:
            row = conn.execute("SELECT * FROM research_jobs WHERE id = ?", (job_id,)).fetchone()
            if row is None:
                conn.execute("ROLLBACK")
                return {"ok": False, "code": "job_not_found"}
            if row["state"] != "queued":
                conn.execute("ROLLBACK")
                return {"ok": False, "code": f"invalid_state:{row['state']}"}
            runs, spent = _daily_usage(conn, local_day)
            if runs >= cfg["daily_runs"]:
                conn.execute("ROLLBACK")
                return {"ok": False, "code": "daily_cap_reached"}
            if spent + MIN_RUN_COST_USD > cfg["max_budget_usd"] + 1e-9:
                conn.execute("ROLLBACK")
                return {"ok": False, "code": "budget_exceeded"}
            job_sources = json.loads(row["sources"] or "[]")
            if any(s not in cfg["sources"] for s in job_sources):
                conn.execute("ROLLBACK")
                return {"ok": False, "code": "source_not_allowed"}
            if row["offer_id"]:
                has_offers = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='goal_offers'"
                ).fetchone()
                if has_offers:
                    orow = conn.execute("SELECT state FROM goal_offers WHERE id = ?", (row["offer_id"],)).fetchone()
                    if orow is None or orow["state"] not in ("accepted", "brief_ready"):
                        conn.execute(
                            "UPDATE research_jobs SET state = 'cancelled', error = 'offer_no_longer_accepted' WHERE id = ?",
                            (job_id,),
                        )
                        conn.execute("COMMIT")
                        return {"ok": False, "code": "offer_no_longer_accepted"}
            job = {
                "id": row["id"],
                "offer_id": row["offer_id"],
                "goal_id": row["goal_id"],
                "topic": row["topic"],
                "columns": json.loads(row["columns"] or "[]"),
                "sources": job_sources,
            }
            cur = conn.execute(
                "UPDATE research_jobs SET state = 'running', local_day = ?, started_at = ?, cost_usd = ? "
                "WHERE id = ? AND state = 'queued'",
                (local_day, iso_start, MIN_RUN_COST_USD, job_id),
            )
            if cur.rowcount != 1:
                conn.execute("ROLLBACK")
                return {"ok": False, "code": "invalid_state:already_claimed"}
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise

    fn = executor or hermes_web_executor
    try:
        res = fn(job, job["sources"])
        if not isinstance(res, dict):
            raise ValueError("executor_invalid_return")
        summary = str(res.get("summary") or "").strip()
        if secrets.contains(summary):
            raise ValueError("output_contains_secret")
        rows = res.get("rows") or []
        source_urls = res.get("sources") or []
        cost_usd = max(MIN_RUN_COST_USD, float(res.get("cost_usd") or 0.0))
        folder_name = job["offer_id"] or job["id"]
        out_dir = _write_deliverables(
            Path(data), folder_name, columns=job["columns"], rows=rows,
            summary=summary, source_urls=source_urls, report_md=res.get("report_md"),
        )
        iso_end = to_utc(_now(now)).isoformat()
        with _db(data) as conn:
            conn.execute(
                "UPDATE research_jobs SET state = 'completed', finished_at = ?, result_dir = ?, "
                "summary = ?, source_urls = ?, cost_usd = ?, error = NULL WHERE id = ?",
                (iso_end, str(out_dir), summary[:600], json.dumps(source_urls[:30]), cost_usd, job_id),
            )
            if job["offer_id"]:
                # Transition linked goal_offers row to result_in if table exists
                has_offers = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='goal_offers'"
                ).fetchone()
                if has_offers:
                    conn.execute(
                        "UPDATE goal_offers SET state = 'result_in', state_at = ? "
                        "WHERE id = ? AND state IN ('accepted', 'brief_ready')",
                        (iso_end, job["offer_id"]),
                    )
            conn.commit()
        return {
            "ok": True,
            "job_id": job_id,
            "state": "completed",
            "result_dir": str(out_dir),
            "csv": str(out_dir / CSV_NAME),
            "report": str(out_dir / REPORT_NAME),
            "summary": summary[:600],
            "rows_count": min(len(rows), MAX_ROWS),
            "cost_usd": cost_usd,
        }
    except Exception as exc:  # noqa: BLE001 — record failure cleanly, never leave row stuck in running
        iso_end = to_utc(_now(now)).isoformat()
        err_msg = f"{type(exc).__name__}: {str(exc)[:200]}"
        with _db(data) as conn:
            conn.execute(
                "UPDATE research_jobs SET state = 'failed', finished_at = ?, error = ? WHERE id = ?",
                (iso_end, err_msg, job_id),
            )
            conn.commit()
        return {"ok": False, "code": "execution_failed", "job_id": job_id, "error": err_msg}


def run_pending(data: Path, *, executor=None, now: datetime | None = None) -> dict:
    """Run queued research jobs up to the configured daily cap and budget."""
    cfg = research_mode.load(data)
    if cfg["mode"] == "off":
        return {"ok": False, "code": "research_off", "ran": []}
    with _db(data) as conn:
        queued = [r["id"] for r in conn.execute(
            "SELECT id FROM research_jobs WHERE state = 'queued' ORDER BY created_at ASC"
        ).fetchall()]
    ran = []
    for jid in queued:
        r = run_job(data, jid, executor=executor, now=now)
        ran.append(r)
        if not r.get("ok") and r.get("code") in ("daily_cap_reached", "budget_exceeded", "research_off"):
            break
    return {"ok": True, "ran": ran}

"""Acceptance: goal follow-through as far as the offline surface reaches.

The only goal surface is the chat/operator entry point ``ruby_goals.py`` (Slice 1). This walks one synthetic goal
through its whole life as the chat agent would call it -- create (told) -> progress told + inferred -> milestone done
-> an inferred "complete" refused -> complete (told) -- and pins that none of it reaches Ruby's outbound or acting
surfaces: no offer, delivery, proposal, follow-up, grant or queue file. Synthetic goal text; temp store only.
"""
from __future__ import annotations

from test_goals import fund, ok, refused, rows, ws  # noqa: F401  (fixture)

OUTBOUND = ("offers", "deliveries", "proposals", "followups", "grants_issued")


def _outbound(data):
    return {t: rows(data, f"SELECT * FROM {t}") for t in OUTBOUND}


def test_goal_lifecycle_from_chat_is_bookkeeping_only(ws, tmp_path):
    before = _outbound(ws)
    files_before = sorted(p.relative_to(ws).as_posix() for p in ws.rglob("*") if p.is_file()
                          and not p.name.startswith("ruby.db"))
    g = fund(ws)["goal"]
    slug, first = g["slug"], g["milestones"][0]["id"]
    ok(ws, "progress", "--goal", slug, "--text", "Moved 300 to savings", "--provenance", "told")
    ok(ws, "progress", "--goal", slug, "--text", "Seems on track this month", "--provenance", "inferred")
    ok(ws, "milestone-done", "--goal", slug, "--milestone", str(first), "--provenance", "told")
    assert refused(ws, "complete", "--goal", slug, "--provenance", "inferred") == "needs_told"
    assert ok(ws, "show", "--goal", slug)["goal"]["status"] == "active"
    done = ok(ws, "complete", "--goal", slug, "--provenance", "told")["goal"]
    assert (done["status"], done["closed_by"]) == ("completed", "user")
    tags = [r["provenance"] for r in rows(ws, "SELECT provenance FROM goal_entries ORDER BY id")]
    assert tags == ["told", "inferred"]
    # follow-through stops at bookkeeping: nothing was offered, sent, proposed, scheduled or granted
    assert _outbound(ws) == before
    new_files = sorted(p.relative_to(ws).as_posix() for p in ws.rglob("*") if p.is_file()
                       and not p.name.startswith("ruby.db"))
    assert all(f in files_before or f.startswith("goals/") for f in new_files), new_files

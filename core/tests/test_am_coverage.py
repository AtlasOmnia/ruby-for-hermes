"""A partial list supports positive findings but never a verified absence."""
import json
from datetime import timedelta

import pytest

from judge_helpers import mail
from rhythm_helpers import Routed, rdoc, setup
from send_helpers import FakeTelegram
from test_brief_outlook import CCFG, MON, TASKS, brief, conn_for, last_run, prepare, world
from test_findings import run, runs
from test_weekly_lookahead import Server, collectors
from ruby import findings, planning_gaps, planning_outlook, rhythm


@pytest.mark.parametrize("receipts", [[], [dict(source="calendar", ok=True, complete=False)],
                                      [dict(source="mail", ok=True, error="partial_read")],
                                      [dict(source="reminders", ok=True, n=100)]])
def test_zero_requires_complete_receipts(receipts):
    assert not findings.complete(findings.gaps(receipts))


def test_missing_details_keep_counts_in_receipts(data_dir):
    records = [dict(source="mail", body_status="budget_exhausted")] * 13
    records.append(dict(source="notes_apple", body_status="error"))
    gaps = findings.gaps([], records, dropped=21, candidates_ok=False)
    assert gaps["bodies_missing"] == {"mail": 13, "note": 1} and gaps["prompt_dropped"] == 21
    assert findings.fault_line(gaps, [], MON) == (
        "I couldn't check saved follow-ups. I couldn't read some emails and notes in full. "
        "Some items went unreviewed.")


def test_weekly_limits_distinguish_failed_partial_and_short_windows():
    look = dict(failed=["calendar"], capped=["calendar", "reminders"],
                sources=["calendar", "todoist", "reminders"], todoist_days=2)
    assert planning_outlook._caveat(MON, look) == (
        "This week may be incomplete: I couldn't check calendar events; some reminders may be missing; "
        "tasks later in the week may be missing.")


@pytest.mark.parametrize("gap", ["pages", "limit", "history"])
@pytest.mark.parametrize("claim", [None, "Return the drill. Nothing else is due.",
                                   "Return the drill. No other tasks are due."])
def test_gaps_block_negative_claims_without_losing_verified_items(data_dir, gap, claim):
    prepare(data_dir)
    if gap == "history":
        conn = conn_for(data_dir)
        try:
            receipt = dict(source="notes_apple", ok=False, error="timeout", n=0)
            planning_gaps.observe_sources(conn, {"coverage": {"sources": [receipt]}},
                                          MON - timedelta(minutes=30), expected=("notes_apple",))
        finally:
            conn.close()
    if gap == "limit":
        cfg = dict(CCFG, todoist=dict(CCFG["todoist"], limit=1))
        (data_dir / "collectors.json").write_text(json.dumps(cfg))
    sources = collectors(Server(TASKS[:1], endless_pages=gap == "pages"))
    _, channel = brief(MON, sources, [("todoist:t1", claim)] if claim else [])
    text, = channel.texts()
    row = last_run(data_dir)
    dropped = json.loads(row["dropped"])
    assert row["clear_day"] == 0 and rhythm.CLEAR_DAY not in text
    if claim:
        assert "• Return the drill — due today." in text and claim not in text
        assert row["items_shown"] == dropped["absence"] == dropped["absence_rendered"] == 1
    else:
        assert rhythm.PARTIAL_DAY in text
    if gap == "history":
        assert text.endswith("I may have missed updates between checks.")
        assert "Gaps:" not in text and "timeout" not in text and "failing since" not in text
    else:
        assert text.endswith("Some tasks may be missing.") and "incomplete_pages" not in text
        assert dropped["coverage_gaps"]["partial"] == ["todoist"]
        assert dropped["coverage_gaps"]["failed"] == []


def test_truncated_message_cannot_verify_zero(data_dir):
    setup(data_dir)
    channel = FakeTelegram()
    message = dict(mail(3, "Receipt"), body_status="ok", body_truncated=True)
    run(MON, {"mail": [message]}, Routed(rhythm_docs=[rdoc("brief", [])]), channel)
    assert channel.texts() == ["[R1] " + rhythm.PARTIAL_DAY + "\nI couldn't read some emails in full."]
    assert runs(data_dir)[0]["clear_day"] == 0


def test_weekly_items_do_not_get_a_clear_day_header(data_dir):
    prepare(data_dir)
    _, channel = brief(MON, world(TASKS, []))
    text, = channel.texts()
    assert text.startswith("[R1] Morning brief\n") and "Renew the parking permit" in text
    assert last_run(data_dir)["clear_day"] == 0

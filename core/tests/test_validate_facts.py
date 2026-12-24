"""S13.1 (G2): learned facts that are ``local_only`` (WORK lane) are rendered into the judge prompt, so their distinctive
words join the output validator's WORK context: a personal / business offer echoing them is stopped
(``work_content_overlap``), while pointer-only WORK offers and ordinary personal offers are unchanged. Invented data.
"""
from __future__ import annotations

import json
from datetime import timedelta

import pytest

from conftest import et
from judge_helpers import MODEL, collectors, decision, make_router, ready_script, task
from send_helpers import FakeTelegram, allow_work, write_env
from ruby import learned, paths, store, tick, validate

CCFG = {"schema": "ruby-collectors/v1", "timeouts_s": {"default": 2},
        **{k: {} for k in ("calendar", "travel", "todoist", "reminders", "weather", "bills", "mail")}}
T0 = et(2026, 11, 23, 9, 0)
WORK_FACT = "The Halvorsen wing sprinkler binder is reviewed every quarter"
PERSONAL_TASK = task(1, "2026-11-30", title="Pick up groceries")


@pytest.fixture
def pilot(data_dir):
    (data_dir / "collectors.json").write_text(json.dumps(CCFG))
    (data_dir / "router.json").write_text(json.dumps({"schema": "ruby-router/v1", "model": MODEL}))
    paths.set_mode(data_dir, "pilot", by="test", now=T0 - timedelta(days=30))
    write_env(data_dir.parent)
    return data_dir


def _fact(data, text, lane):
    conn = store.open_store(data)
    try:
        learned.add_answer(conn, fact=text, category="work", topic=None, now=T0 - timedelta(days=1), lane=lane)
        conn.commit()
    finally:
        conn.close()


def run(now, recs, doc, transport):
    r, _, c = make_router(ready_script(doc))
    return tick.run(now=now, collectors=collectors(recs), judge_router=r, clock=c.monotonic, transport=transport)


def test_fact_records_cover_only_restricted_facts():
    facts = [{"id": 1, "fact": WORK_FACT, "lane": "work", "local_only": 1, "topic": None},
             {"id": 2, "fact": "Prefers morning texts", "lane": "personal", "local_only": 0, "topic": None},
             {"id": 3, "fact": "Keeps the binder private", "lane": "personal", "local_only": 1, "topic": "binder"}]
    recs = validate.fact_records(facts)
    assert [r["ref"] for r in recs] == ["fact:1", "fact:3"]
    assert all(validate.pointer_only(r) for r in recs)
    assert "Halvorsen" in recs[0]["text"] and "binder" in recs[1]["text"]


def test_work_fact_words_now_leave_in_a_personal_offer(pilot):
    """Former G2 canary, inverted 2026-12-04 by an explicit design decision (work_content_overlap removed): a personal
    offer that echoes a WORK-lane local_only fact is sent."""
    _fact(pilot, WORK_FACT, "work")
    t = FakeTelegram()
    doc = decision("offer", "todoist:1", "Grab groceries. The Halvorsen sprinkler binder gets a quarterly review.")
    rec = run(T0, {"todoist": [PERSONAL_TASK]}, doc, t)
    # #38 part 1 recorded pin edit (issue #38 item 1: on Telegram a WORK / local-only item is left out per item before composition;
    # was: held, since the prompt showed the WORK fact): the fact is not shown, so the text is personal and sent
    assert rec["reason"] == "sent" and len(t.texts()) == 1 and not rec.get("validator_rule")


def test_personal_offer_without_fact_words_still_sends(pilot):
    _fact(pilot, WORK_FACT, "work")
    t = FakeTelegram()
    rec = run(T0, {"todoist": [PERSONAL_TASK]}, decision("offer", "todoist:1", "Pick up groceries on the way home."), t)
    # #38 part 1 recorded pin edit (issue #38 item 1: on Telegram a WORK / local-only item is left out per item before composition;
    # was: held): the WORK fact is not shown, so the personal offer is sent (as before R6 r3)
    assert rec["reason"] == "sent" and len(t.texts()) == 1 and not rec.get("validator_rule")


def test_fact_cannot_supply_an_unrelated_deadline(pilot):
    _fact(pilot, WORK_FACT, "personal")
    t = FakeTelegram()
    doc = decision("offer", "todoist:1", "Grab groceries, and the Halvorsen sprinkler binder is due.")
    rec = run(T0, {"todoist": [PERSONAL_TASK]}, doc, t)
    # F12: the refused claim was the whole text: a judged silence (was: failed); nothing is sent
    assert rec["reason"] == "guard_unsupported" and not t.calls


def test_personal_fact_words_are_not_restricted(pilot):
    _fact(pilot, "The Halvorsen wing sprinkler binder is reviewed every quarter", "personal")
    t = FakeTelegram()
    doc = decision("offer", "todoist:1", "Grab groceries. The Halvorsen sprinkler binder gets a quarterly review.")
    assert run(T0, {"todoist": [PERSONAL_TASK]}, doc, t)["reason"] == "sent"


def test_pointer_only_work_offer_unchanged_with_work_fact(pilot):
    _fact(pilot, WORK_FACT, "work")
    work_task = task(7, "2026-11-23", lane="work", title="Halvorsen binder review")
    allow_work(pilot)   # #38 part 1 recorded pin edit: Telegram may carry this WORK offer only with the permission
    t = FakeTelegram()
    doc = decision("offer", "todoist:7", validate.POINTER_EXAMPLES[1].replace("calendar", "tasks"), lane="work")
    rec = run(T0, {"todoist": [work_task]}, doc, t)
    # #38 part 1 recorded pin edit (was: held, Telegram-only harness): validated and prepared as before; with the
    # permission for this exact bot and chat the WORK text is sent on Telegram
    assert rec["reason"] == "sent" and len(t.texts()) == 1 and not rec.get("validator_rule")


def test_restricted_facts_never_enter_snapshot_records(pilot):
    """The pseudo-records exist for the validator only: the stored tick snapshot holds the collected records."""
    _fact(pilot, WORK_FACT, "work")
    run(T0, {"todoist": [PERSONAL_TASK]}, decision("offer", "todoist:1", "Pick up groceries on the way home."),
        FakeTelegram())
    conn = store.open_store(pilot)
    try:
        rows = conn.execute("SELECT records FROM tick_snapshots").fetchall()
    finally:
        conn.close()
    assert rows and all("fact:" not in r["records"] for r in rows)

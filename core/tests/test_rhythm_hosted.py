"""Issue #3 (owner decision, hosted morning brief): with a Hermes model route treated as remote, the Daily Rhythm
leaves WORK-lane, local-only and no-lane records and WORK / no-lane learned facts out before its request is built and
runs with the rest, the same rule the check-in uses. None of them is ever sent; the router's refusal of a request that
still contains one stays as a backstop. Nothing left: a quiet slot with no request (consumed, never retried). The
reviewed local route is unchanged.

Synthetic only: the Hermes LLM facade is ``test_model4.FakeLlm``; Telegram is a fake; no sockets or real profiles.
"""
from __future__ import annotations

import json

from conftest import et
from judge_helpers import collectors, decision, task
from rhythm_helpers import q, setup
from send_helpers import FakeTelegram
from test_model4 import CLOUD, LOCAL, FakeLlm, _offline, hcfg, make  # noqa: F401
from ruby import learned, rhythm, store, tick

MON = (2026, 11, 23)
TASK = task(1, "2026-11-23", title="Renew library card")
WORK = task(2, "2026-11-23", lane="work", title="Quarterly planning deck")
LOCAL_ONLY = {**task(3, "2026-11-23", title="Dentist referral letter"), "local_only": True}
TASK2 = task(4, "2026-11-23", title="Return the drill")
WORK2 = task(5, "2026-11-23", lane="work", title="Northwind budget sheet")
GOOD1 = "Library card renewal is due today."
GOOD2 = "The drill return is due today."
WORK_FACT = "Leads the Northwind migration team"
OLD_FACT = "Reviews the Halvorsen contracts"
HIDDEN = ("Quarterly planning deck", "Dentist referral letter", "Northwind", "Halvorsen", "todoist:2", "todoist:3",
          "todoist:5")


class Llm(FakeLlm):
    """Rhythm requests get the scripted rhythm replies (an unscripted one fails the test); the check-in judge on the
    same tick gets a silent decision."""

    def __init__(self, *rhythm_docs):
        super().__init__(decision("silent"))
        self.rq = list(rhythm_docs)
        self.rhythm_calls: list = []

    def complete(self, messages, **kw):
        if str(messages[0]["content"]).startswith("Ruby rhythm prompt"):
            if not self.rq:
                raise AssertionError("unexpected rhythm call")
            self.rhythm_calls.append(messages)
            self.replies = [self.rq.pop(0)]
        else:
            self.replies = [decision("silent")]
        return super().complete(messages, **kw)

    def sent(self) -> str:
        return json.dumps(self.rhythm_calls)


def _doc(slot, items=()):
    return {"slot": slot, "items": [{"ref": r, "why": w, "related_refs": None} for r, w in items]}


def _setup(data, route=CLOUD):
    setup(data)                                                    # Ruby pilot, rhythm live, Telegram credentials
    (data / "router.json").write_text(json.dumps(hcfg(route)))


def _tick(route, now, recs, llm, tg, seen=None):
    """One real tick on a Hermes route; ``seen`` collects ``(restricted, error)`` of every rhythm router call."""
    r, _, clock = make(route, llm=llm)
    if seen is not None:
        complete = r.complete

        def spy(*a, **kw):
            res = complete(*a, **kw)
            if kw.get("schema_name") == rhythm.SCHEMA_NAME:
                seen.append((kw.get("restricted"), res.error))
            return res
        r.complete = spy
    return tick.run(now=now, collectors=collectors(recs), judge_router=r, clock=clock.monotonic, transport=tg)


def _seed_facts(data):
    conn = store.open_store(data)
    try:
        learned.upsert_inferred(conn, fact=WORK_FACT, category="work", topic="team", source="memory",
                                evidence_ref="mem:1", lane="work", now=et(*MON, 7, 0), confidence=0.9)
        _, fid = learned.upsert_inferred(conn, fact=OLD_FACT, category="work", topic="contracts", source="memory",
                                         evidence_ref="mem:2", lane="personal", now=et(*MON, 7, 0), confidence=0.9)
        conn.execute("UPDATE learned_facts SET lane = NULL WHERE id = ?", (fid,))   # a fact from before lanes
        conn.commit()
    finally:
        conn.close()


def _runs(data):
    return q(data, "SELECT * FROM rhythm_runs ORDER BY id")


def test_hosted_brief_leaves_work_local_only_and_no_lane_content_out_and_sends_the_rest(data_dir):
    _setup(data_dir)
    _seed_facts(data_dir)
    llm = Llm(_doc("brief", [("todoist:1", GOOD1)]))
    tg = FakeTelegram()
    _tick(CLOUD, et(*MON, 8, 0), {"todoist": [TASK, WORK, LOCAL_ONLY]}, llm, tg)
    assert len(llm.rhythm_calls) == 1
    sent = llm.sent()
    assert "Renew library card" in sent
    for words in HIDDEN:
        assert words not in sent
    row = _runs(data_dir)[0]
    assert (row["outcome"], row["consumed"], row["items_shown"]) == ("sent", 1, 1)
    (text,) = tg.texts()
    assert text.startswith(f"[R1] Morning brief\n• {GOOD1}")
    for words in HIDDEN:
        assert words not in text
    dropped = json.loads(row["dropped"])
    assert dropped["work_excluded"] == 4                        # 2 records + 2 learned facts: a count, never what
    for words in HIDDEN:
        assert words not in row["dropped"]


def test_hosted_brief_with_only_work_items_is_a_quiet_slot_with_no_request(data_dir):
    _setup(data_dir)
    llm = Llm()
    tg = FakeTelegram()
    _tick(CLOUD, et(*MON, 8, 0), {"todoist": [WORK, LOCAL_ONLY]}, llm, tg)
    assert llm.rhythm_calls == [] and tg.calls == []
    (row,) = _runs(data_dir)
    assert (row["outcome"], row["silent_reason"], row["consumed"]) == ("silent", "all_work_excluded", 1)
    assert json.loads(row["dropped"])["work_excluded"] == 2
    _tick(CLOUD, et(*MON, 8, 15), {"todoist": [WORK, LOCAL_ONLY]}, llm, tg)   # consumed: not retried in the window
    assert len(_runs(data_dir)) == 1 and llm.rhythm_calls == []


def test_left_out_items_never_make_an_empty_brief_a_clear_day(data_dir):
    _setup(data_dir)
    llm = Llm(_doc("brief"))
    tg = FakeTelegram()
    _tick(CLOUD, et(*MON, 8, 0), {"todoist": [TASK, WORK]}, llm, tg)
    (text,) = tg.texts()
    assert rhythm.CLEAR_DAY not in text and "clear day" not in text.lower()
    assert "Some items went unreviewed." in text
    for words in HIDDEN:
        assert words not in text
    assert _runs(data_dir)[0]["clear_day"] == 0


def test_a_line_about_a_left_out_item_is_dropped_like_any_unknown_ref(data_dir):
    _setup(data_dir)
    llm = Llm(_doc("brief", [("todoist:2", "The Quarterly planning deck is due today."), ("todoist:1", GOOD1)]))
    tg = FakeTelegram()
    _tick(CLOUD, et(*MON, 8, 0), {"todoist": [TASK, WORK]}, llm, tg)
    (text,) = tg.texts()
    assert text.startswith(f"[R1] Morning brief\n• {GOOD1}") and "Quarterly" not in text
    row = _runs(data_dir)[0]
    assert json.loads(row["dropped"])["model_lines"] == {"unknown_ref": 1}
    assert json.loads(row["items"]) == [{"ref": "todoist:1", "lane": "personal", "status": "item"}]


def test_hosted_midday_leaves_new_work_items_out(data_dir):
    _setup(data_dir)
    llm = Llm(_doc("brief", [("todoist:1", GOOD1)]), _doc("midday", [("todoist:4", GOOD2)]))
    tg = FakeTelegram()
    _tick(CLOUD, et(*MON, 8, 0), {"todoist": [TASK]}, llm, tg)
    _tick(CLOUD, et(*MON, 11, 30), {"todoist": [TASK, WORK2]}, llm, tg)        # only a new WORK item: quiet
    runs = _runs(data_dir)
    assert [(r["slot"], r["outcome"], r["silent_reason"]) for r in runs] == [
        ("brief", "sent", None), ("midday", "silent", "all_work_excluded")]
    assert len(llm.rhythm_calls) == 1


def test_hosted_midday_sends_the_new_personal_item_without_the_work_one(data_dir):
    _setup(data_dir)
    llm = Llm(_doc("brief", [("todoist:1", GOOD1)]), _doc("midday", [("todoist:4", GOOD2)]))
    tg = FakeTelegram()
    _tick(CLOUD, et(*MON, 8, 0), {"todoist": [TASK]}, llm, tg)
    _tick(CLOUD, et(*MON, 11, 30), {"todoist": [TASK, TASK2, WORK2]}, llm, tg)
    assert len(llm.rhythm_calls) == 2
    midday = json.dumps(llm.rhythm_calls[1])
    assert "Return the drill" in midday and "Northwind" not in midday
    assert tg.texts()[-1].startswith(f"[R2] Midday check\n• {GOOD2}")
    assert json.loads(_runs(data_dir)[1]["dropped"])["work_excluded"] == 1


def test_hosted_wrap_leaves_a_learned_fact_without_a_lane_out(data_dir):
    """The wrap already shows only personal, non-pointer records and no WORK facts; a fact without a lane was kept."""
    _setup(data_dir)
    _seed_facts(data_dir)
    llm = Llm(_doc("brief", [("todoist:1", GOOD1)]), _doc("wrap", [("todoist:1", "Library card renewed.")]))
    tg = FakeTelegram()
    _tick(CLOUD, et(*MON, 8, 0), {"todoist": [TASK, TASK2]}, llm, tg)
    _tick(CLOUD, et(*MON, 14, 30), {"todoist": [TASK2]}, llm, tg)            # the card is done; the drill still open
    assert len(llm.rhythm_calls) == 2
    wrap = json.dumps(llm.rhythm_calls[1])
    assert "todoist:1" in wrap and "Halvorsen" not in wrap and "Northwind" not in wrap
    runs = _runs(data_dir)
    assert [(r["slot"], r["outcome"]) for r in runs] == [("brief", "sent"), ("wrap", "sent")]
    assert json.loads(runs[1]["dropped"])["work_excluded"] == 1
    assert "Halvorsen" not in tg.texts()[-1]


def test_request_still_holding_work_content_is_refused_as_before(data_dir, monkeypatch):
    """The backstop: if anything restricted were still shown, the router refuses the whole request, unchanged."""
    _setup(data_dir)
    monkeypatch.setattr(rhythm, "_may_leave", lambda x: True, raising=False)
    from ruby import work_channels   # #38 part 1 recorded pin edit: the channel's own per-item filter is opened too,
    monkeypatch.setattr(work_channels.Carry, "keeps", lambda self, r: True)          # so the backstop is still reached
    monkeypatch.setattr(work_channels.Carry, "keeps_fact", lambda self, f: True)
    llm = Llm(_doc("brief", [("todoist:1", GOOD1)]))
    tg, seen = FakeTelegram(), []
    _tick(CLOUD, et(*MON, 8, 0), {"todoist": [TASK, WORK]}, llm, tg, seen)
    assert seen == [(True, "refused:privacy_excluded")]
    row = _runs(data_dir)[0]
    assert (row["outcome"], row["reason"], row["consumed"]) == ("failed", "router:error", 0)
    assert llm.rhythm_calls == [] and tg.calls == []


def test_reviewed_local_route_still_sees_everything(data_dir):
    _setup(data_dir, LOCAL)
    _seed_facts(data_dir)
    llm = Llm(_doc("brief", [("todoist:1", GOOD1)]))
    tg = FakeTelegram()
    _tick(LOCAL, et(*MON, 8, 0), {"todoist": [TASK, WORK, LOCAL_ONLY]}, llm, tg)
    sent = llm.sent()
    row = _runs(data_dir)[0]
    # #38 part 1 recorded pin edit (issue #38 item 1; was: the local model saw both and the whole brief was held as
    # work_imessage_only): this profile delivers on Telegram, which may not carry WORK (no permission) or local-only
    # items, so they are left out before composition whatever the model route; the personal brief is sent
    assert "Quarterly planning deck" not in sent and "Dentist referral letter" not in sent
    assert row["outcome"] == "sent" and json.loads(row["dropped"])["work_excluded"] >= 2 and len(tg.texts()) == 1


def test_what_may_leave_is_the_check_in_rule():
    ok = [{"lane": "personal"}, {"lane": "business"}, {"lane": "personal", "local_only": 0}]
    no = [{"lane": "work"}, {"lane": None}, {}, {"lane": "other"}, {"lane": "personal", "local_only": True},
          {"lane": "business", "local_only": 1}]
    may_leave = getattr(rhythm, "_may_leave", None)
    assert may_leave is not None
    assert [may_leave(x) for x in ok] == [True] * len(ok)
    assert [may_leave(x) for x in no] == [False] * len(no)

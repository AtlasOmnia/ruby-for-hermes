"""Review-privacy fixes for issue #3 on a hosted (remote) Hermes route: S1, S2, S3 and P1. Invented data only.

S1  a check-in never claims "only task / nothing else" over records it left out for the route;
S2  a stale re-judge whose re-collect leaves nothing that may be shown makes no second request;
S3  a brief line whose ref is joined to a shown ref (``/``, ``+``, ``.``, brackets) is refused, not dropped;
P1  one shared "may leave" rule (check-in and brief) that also leaves out pointer-only items and items holding a
    secret, as the overnight dream does.
"""
from __future__ import annotations

import json

import pytest

from conftest import et
from judge_helpers import collectors, decision, task
from rhythm_helpers import q, setup as rsetup
from send_helpers import FakeTelegram
from test_model4 import CLOUD, T0, FakeLlm, _offline, hcfg, make, rows, setup  # noqa: F401
from ruby import dream, judge, judge_tick, rhythm, secrets, tick

ERRAND = task(11, "2026-11-23", title="Collect the framed photo from Ellery's")
ERRAND2 = task(14, "2026-11-23", title="Book the boiler service")
WORKDUE = task(12, "2026-11-23", lane="work", title="Larkspur tender submission")
WORKNEW = task(13, "2026-11-23", lane="work", title="Brightwater audit memo")
KEY = "sk-proj-Q7rT2mX9vB4kL8nP3sW6yZ1cH5"   # an invented OpenAI-shaped key
POINTER = {**task(16, "2026-11-23", title="Pick up the Quillfeather parcel"), "pointer_only": True}
SECRET = task(17, "2026-11-23", title=f"Rotate the home router key {KEY}")
SECRET_NOTE = {**task(18, "2026-11-23", title="Renew the Marrowgate parking permit"), "notes": f"api_key={KEY}"}
HIDDEN = ("Larkspur", "Brightwater", "todoist:12", "todoist:13", "Quillfeather", "todoist:16", KEY, "todoist:17",
          "Marrowgate", "todoist:18")
ABSENT = "Collect the framed photo from Ellery's. It's the only task on your list."


def _sent(llm) -> str:
    return json.dumps([c["messages"] for c in llm.calls])


def _tick_row(data):
    return rows(data, "SELECT decision, reason, gate_reason FROM ticks ORDER BY id DESC LIMIT 1")[0]


def _checkin(items, llm):
    r, _, clock = make(CLOUD, llm=llm)
    return tick.run(now=T0, collectors=collectors({"todoist": items}), judge_router=r, clock=clock.monotonic)


# ---------------------------------------------------------------- S1

@pytest.mark.parametrize("text", [ABSENT, "Collect the framed photo from Ellery's — nothing else needs you.",
                                  "Want a reminder to collect the framed photo from Ellery's? No other tasks are "
                                  "waiting."])
def test_S1_absence_claim_over_a_left_out_work_item_is_refused(setup, text):
    data = setup(CLOUD)
    llm = FakeLlm(decision("offer", "todoist:11", text))
    rec = _checkin([ERRAND, WORKDUE], llm)
    for w in HIDDEN:
        assert w not in _sent(llm)
    assert (rec["decision"], rec["reason"]) == ("failed", "validator:absence_unchecked")
    assert rows(data, "SELECT text FROM offers") == []


def test_S1_control_same_claim_with_nothing_left_out_is_prepared(setup):
    setup(CLOUD)
    llm = FakeLlm(decision("offer", "todoist:11", ABSENT))
    rec = _checkin([ERRAND], llm)
    assert (rec["decision"], rec["reason"]) == ("offer", "shadow_prepared")


# ---------------------------------------------------------------- S2

def test_S2_stale_rejudge_with_only_work_left_sends_no_second_request(setup, monkeypatch):
    data = setup(CLOUD)
    real = judge.judge
    n = {"calls": 0}

    def stale(*a, **kw):
        j = real(*a, **kw)
        n["calls"] += 1
        if n["calls"] == 1:
            j.result.wait_ms = 400_000   # longer than rejudge_after_s (300 s): judged on a stale snapshot
        return j
    monkeypatch.setattr(judge, "judge", stale)
    llm = FakeLlm(decision("offer", "todoist:11", "The framed photo is ready to collect today."))
    r, _, clock = make(CLOUD, llm=llm)
    recs = {"todoist": lambda i: [ERRAND, WORKDUE] if i == 0 else [WORKDUE, WORKNEW]}
    rec = tick.run(now=T0, collectors=collectors(recs), judge_router=r, clock=clock.monotonic)
    assert n["calls"] == 1 and len(llm.calls) == 1, (len(llm.calls), rec["reason"])
    assert (rec["decision"], rec["reason"]) == ("gated_silent", "all_work_excluded")
    assert _tick_row(data)["reason"] == "all_work_excluded"
    for w in HIDDEN:
        assert w not in _sent(llm)


# ---------------------------------------------------------------- S3 (rhythm brief)

class Llm(FakeLlm):
    def __init__(self, *docs):
        super().__init__(decision("silent"))
        self.rq = list(docs)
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


MON = (2026, 11, 23)


def _brief(data, items, doc):
    rsetup(data)
    (data / "router.json").write_text(json.dumps(hcfg(CLOUD)))
    llm, tg = Llm(doc), FakeTelegram()
    r, _, clock = make(CLOUD, llm=llm)
    tick.run(now=et(*MON, 8, 0), collectors=collectors({"todoist": items}), judge_router=r, clock=clock.monotonic,
             transport=tg)
    return llm, tg, q(data, "SELECT outcome, reason, consumed, dropped, text FROM rhythm_runs ORDER BY id")[0]


def _doc(items):
    return {"slot": "brief", "items": [{"ref": r, "why": w, "related_refs": None} for r, w in items]}


@pytest.mark.parametrize("bad", ["todoist:11/todoist:99", "todoist:11+todoist:99", "todoist:11.todoist:99",
                                 "[todoist:11]", "(todoist:11)", "todoist:11>todoist:99"])
def test_S3_line_joining_a_shown_ref_to_another_is_refused_not_dropped(data_dir, bad):
    llm, tg, row = _brief(data_dir, [ERRAND, ERRAND2],
                          _doc([(bad, "The framed photo and the boiler booking both need you today."),
                                ("todoist:14", "The boiler service still needs booking today.")]))
    assert (row["outcome"], row["reason"], row["consumed"]) == ("failed", "invalid:unknown_ref", 0)
    assert tg.calls == []


@pytest.mark.parametrize("bad", ["todoist:110", "todoist:1", "xtodoist:11", "todoist:11-b", "todoist:404"])
def test_S3_control_a_different_ref_is_still_a_separable_bad_line(data_dir, bad):
    """Refs that only share characters with a shown one are other refs: the line is dropped, the rest is sent."""
    llm, tg, row = _brief(data_dir, [ERRAND, ERRAND2],
                          _doc([(bad, "Quietly mention the Ostrander bid."),
                                ("todoist:14", "The boiler service still needs booking today.")]))
    assert row["outcome"] == "sent", dict(row)
    assert json.loads(row["dropped"])["model_lines"] == {"unknown_ref": 1}
    assert "Ostrander" not in json.dumps(tg.texts()) and "boiler" in json.dumps(tg.texts())


# ---------------------------------------------------------------- P1

def test_P1_premise_the_invented_key_is_a_secret():
    assert secrets.contains(KEY) and not secrets.contains(ERRAND["title"])


def test_P1_one_shared_rule_for_check_in_and_brief():
    assert rhythm._may_leave is judge_tick._may_leave
    assert rhythm.HOSTED_LANES is judge_tick.HOSTED_LANES


def _cases():
    out = []
    for lane in ("personal", "business", "work", None, "other"):
        for lo in (None, 0, 1, True):
            for po in (None, False, True, 1):
                for where in (None, "text", "title", "category", "due"):
                    x = {"lane": lane, "local_only": lo, "pointer_only": po, "title": "Water the ferns"}
                    if where:
                        x[where] = f"note {KEY}"
                    out.append(x)
    return out


def test_P1_the_rule_matches_the_dream_on_every_field_the_dream_checks():
    cases = _cases()
    assert [judge_tick._may_leave(x) for x in cases] == [dream._may_leave(x) for x in cases]
    assert any(judge_tick._may_leave(x) for x in cases)   # not vacuous: some may leave


def test_P1_a_secret_anywhere_in_the_item_keeps_it_here():
    """The check-in shows every field of a record, so a secret in any of them keeps the record here (a superset of
    the dream's fields; whatever the dream leaves out, this leaves out too)."""
    for x in (SECRET_NOTE, {"lane": "personal", "tags": ["home", f"token={KEY}"]},
              {"lane": "personal", "meta": {"url": f"https://example.invalid/x?access_token={KEY}"}}):
        assert not judge_tick._may_leave(x)
    pairs = [("lane", "personal"), ("local_only", 0), ("title", f"router {KEY}")]   # sqlite-row-like
    assert not judge_tick._may_leave(pairs) and judge_tick._may_leave(pairs[:2])


def test_P1_hosted_check_in_leaves_pointer_only_and_secret_items_out(setup):
    data = setup(CLOUD)
    llm = FakeLlm(decision("offer", "todoist:11", "The framed photo is ready to collect today."))
    rec = _checkin([ERRAND, POINTER, SECRET, SECRET_NOTE], llm)
    sent = _sent(llm)
    assert len(llm.calls) == 1 and "framed photo" in sent
    for w in HIDDEN:
        assert w not in sent
    assert (rec["decision"], rec["reason"]) == ("offer", "shadow_prepared")
    assert "work_excluded:3" in (_tick_row(data)["gate_reason"] or "").split(",")


def test_P1_hosted_check_in_with_only_pointer_and_secret_items_makes_no_request(setup):
    data = setup(CLOUD)
    llm = FakeLlm(decision("silent"))
    rec = _checkin([POINTER, SECRET], llm)
    assert llm.calls == []
    assert (rec["decision"], rec["reason"]) == ("gated_silent", "all_work_excluded")
    assert _tick_row(data)["reason"] == "all_work_excluded"


def test_P1_hosted_brief_leaves_pointer_only_and_secret_items_out(data_dir):
    llm, tg, row = _brief(data_dir, [ERRAND, POINTER, SECRET, SECRET_NOTE],
                          _doc([("todoist:11", "The framed photo is ready to collect today.")]))
    sent = json.dumps(llm.rhythm_calls)
    assert llm.rhythm_calls and "framed photo" in sent
    for w in HIDDEN:
        assert w not in sent and w not in json.dumps(tg.texts())
    assert row["outcome"] == "sent"
    assert json.loads(row["dropped"])["work_excluded"] == 3

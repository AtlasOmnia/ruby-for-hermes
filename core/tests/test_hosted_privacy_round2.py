"""Review-2 privacy fixes for issue #3 on a hosted (remote) Hermes route. Invented data only.

N1     the secret walk of the shared "may leave" rule skips the opaque identifier keys of a record (a timed recurring
       Google Calendar instance id looks like a token), so such an event is shown again; a real secret in its title,
       location or notes still leaves it out;
claim  when items were left out, the hosted prompt carries one fixed note (no count, no names) that the list is not
       complete; the ``records:`` line is unchanged and the absence check stays;
edge   a brief line whose ref glues a shown ref to another (case, ``_``, digits, ``<letters>:``) is refused whole;
       a different unshown ref is still dropped as a separable line.
"""
from __future__ import annotations

import json

import pytest

from conftest import et
from judge_helpers import FETCHED, collectors, decision, task
from rhythm_helpers import q, setup as rsetup
from send_helpers import FakeTelegram
from test_model4 import CLOUD, LOCAL, T0, FakeLlm, hcfg, make, rows, setup  # noqa: F401
from ruby import dream, judge_tick, rhythm, secrets, tick
from ruby.collectors import google_calendar as gcal

MON = (2026, 11, 23)
ERRAND = task(41, "2026-11-23", title="Return the Harrowgate library atlas")
ERRAND2 = task(42, "2026-11-23", title="Buy candles for Odile's birthday cake")
WORKDUE = task(43, "2026-11-23", lane="work", title="Pemberton vendor audit sign-off")
PASSWORD = "Gr33nH0use!Lattice"
TOKEN = "Zk29XqLm0PwV8sTr4Yb1"
NOTE = ("Some of the user's items are not shown here, so never say or suggest that this list is complete, that "
        "anything is the only or last thing, or that nothing else needs attention.")
SERIES = "5rq8jv1mbn2k4c7te9d0slh3pa"
INSTANCE = SERIES + "_20261123T223000Z"   # Google singleEvents: <series id>_<UTC start> for a timed instance


def _gevent(eid=INSTANCE, summary="Cello lesson with Mrs Okafor", **kw):
    """A personal Google Calendar event through the REAL collector record builder."""
    e = {"id": eid, "status": "confirmed", "summary": summary, "visibility": "default",
         "start": {"dateTime": "2026-11-23T17:30:00-05:00"}, "end": {"dateTime": "2026-11-23T18:15:00-05:00"}, **kw}
    if eid != SERIES:
        e.update(recurringEventId=SERIES, originalStartTime={"dateTime": "2026-11-23T17:30:00-05:00"})
    return gcal._record(e, "personal", FETCHED)


CELLO = _gevent()


def _sent(llm) -> str:
    return json.dumps([c["messages"] for c in llm.calls])


def _gate(data) -> str:
    return rows(data, "SELECT gate_reason FROM ticks ORDER BY id DESC LIMIT 1")[0]["gate_reason"] or ""


def _checkin(route, items, llm):
    r, _, clock = make(route, llm=llm)
    return tick.run(now=T0, collectors=collectors(items), judge_router=r, clock=clock.monotonic)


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


def _doc(items):
    return {"slot": "brief", "items": [{"ref": r, "why": w, "related_refs": None} for r, w in items]}


def _brief(data, recs, doc):
    rsetup(data)
    (data / "router.json").write_text(json.dumps(hcfg(CLOUD)))
    llm, tg = Llm(doc), FakeTelegram()
    r, _, clock = make(CLOUD, llm=llm)
    tick.run(now=et(*MON, 8, 0), collectors=collectors(recs), judge_router=r, clock=clock.monotonic, transport=tg)
    return llm, tg, q(data, "SELECT outcome, reason, consumed, dropped, text FROM rhythm_runs ORDER BY id")[0]


# ---------------------------------------------------------------- N1: recurring Google Calendar instances

def test_N1_premise_the_instance_id_looks_like_a_token_and_the_event_holds_nothing_secret():
    assert CELLO["event_id"] == INSTANCE and secrets.contains(INSTANCE)
    assert not any(secrets.contains(v) for k, v in CELLO.items() if isinstance(v, str) and k != "event_id")
    assert dream._may_leave(CELLO)


def test_N1_the_shared_rule_lets_a_recurring_personal_instance_leave():
    assert judge_tick._may_leave(CELLO) and rhythm._may_leave(CELLO)
    assert judge_tick._may_leave(_gevent(SERIES))


def test_N1_only_these_opaque_identifier_keys_are_skipped():
    """Pinned: every other key, user text or not, is still walked (widening this list needs a reviewed edit)."""
    assert judge_tick._ID_KEYS == frozenset(("ref", "event_id", "event_ref", "occurrence", "candidate_id", "fp",
                                             "subject_hash", "title_hash"))


def test_N1_an_identifier_key_is_skipped_only_at_the_top_of_the_item():
    nested = {**CELLO, "attachments": [{"event_id": f"token={TOKEN}", "ref": f"password: {PASSWORD}"}]}
    assert not judge_tick._may_leave(nested)
    assert not judge_tick._may_leave({**CELLO, "notes": INSTANCE})   # the same string in a content key still counts


@pytest.mark.parametrize("where", ["title", "location", "notes"])
def test_N1_a_real_secret_in_a_recurring_instance_still_keeps_it_here(setup, where):
    secret = f"studio wifi password: {PASSWORD}"
    ev = {**_gevent(summary=f"Cello lesson, {secret}")} if where == "title" else \
        _gevent(location=f"Okafor Studio, {secret}") if where == "location" else {**CELLO, "notes": secret}
    assert not judge_tick._may_leave(ev)
    data = setup(CLOUD)
    llm = FakeLlm(decision("silent"))
    _checkin(CLOUD, {"calendar": [ev], "todoist": [ERRAND]}, llm)
    sent = _sent(llm)
    assert len(llm.calls) == 1 and "Harrowgate" in sent
    assert PASSWORD not in sent and "Cello" not in sent
    assert "work_excluded:1" in _gate(data).split(",")


def test_N1_recurring_personal_google_event_reaches_the_hosted_checkin(setup):
    """Reviewer probe test_red_N1, ported."""
    data = setup(CLOUD)
    llm = FakeLlm(decision("silent"))
    _checkin(CLOUD, {"calendar": [CELLO], "todoist": [ERRAND]}, llm)
    assert len(llm.calls) == 1
    assert "Cello lesson" in _sent(llm), f"recurring personal event left out; gate {_gate(data)}"
    assert "work_excluded" not in _gate(data)


def test_N1_recurring_personal_google_event_reaches_the_hosted_brief(data_dir):
    """Reviewer probe test_red_N2, ported: no 'Some items went unreviewed.' line for an item that may leave."""
    llm, tg, row = _brief(data_dir, {"calendar": [CELLO], "todoist": [ERRAND]},
                          _doc([(ERRAND["ref"], "Return the Harrowgate library atlas today.")]))
    assert "Cello lesson" in json.dumps(llm.rhythm_calls), f"left out of the hosted brief; dropped {row['dropped']}"
    assert "work_excluded" not in json.loads(row["dropped"])


# ---------------------------------------------------------------- claim: fixed note when items were left out

def _user(messages) -> str:
    return messages[-1]["content"]


def test_claim_hosted_checkin_that_left_items_out_carries_the_fixed_note(setup):
    setup(CLOUD)
    llm = FakeLlm(decision("silent"))
    _checkin(CLOUD, {"todoist": [ERRAND, WORKDUE]}, llm)
    user = _user(llm.calls[0]["messages"])
    assert user.count(NOTE) == 1
    lines = user.split("\n")
    assert lines[lines.index(NOTE) - 1] == "records: 1 shown, 0 omitted for length"   # records line unchanged
    assert "Pemberton" not in _sent(llm) and "todoist:43" not in _sent(llm)


def test_claim_hosted_checkin_with_nothing_left_out_has_no_note(setup):
    setup(CLOUD)
    llm = FakeLlm(decision("silent"))
    _checkin(CLOUD, {"todoist": [ERRAND, ERRAND2]}, llm)
    assert NOTE not in _sent(llm) and "not shown here" not in _sent(llm)


def test_claim_local_route_leaves_nothing_out_and_has_no_note(setup):
    setup(LOCAL)
    llm = FakeLlm(decision("silent"))
    _checkin(LOCAL, {"todoist": [ERRAND, WORKDUE]}, llm)
    assert "Pemberton" in _sent(llm) and NOTE not in _sent(llm)


def test_claim_absence_check_still_refuses_over_left_out_items(setup):
    data = setup(CLOUD)
    llm = FakeLlm(decision("offer", ERRAND["ref"], "Return the Harrowgate library atlas — nothing else needs you."))
    rec = _checkin(CLOUD, {"todoist": [ERRAND, WORKDUE]}, llm)
    assert (rec["decision"], rec["reason"]) == ("failed", "validator:absence_unchecked")
    assert rows(data, "SELECT text FROM offers") == []


def test_claim_hosted_brief_that_left_items_out_carries_the_fixed_note(data_dir):
    llm, tg, row = _brief(data_dir, {"todoist": [ERRAND, WORKDUE]},
                          _doc([(ERRAND["ref"], "Return the Harrowgate library atlas today.")]))
    user = _user(llm.rhythm_calls[0])
    assert user.count(NOTE) == 1
    lines = user.split("\n")
    assert lines[lines.index(NOTE) - 1] == "records: 1 shown, 0 omitted for length"
    assert "Pemberton" not in json.dumps(llm.rhythm_calls)
    assert row["outcome"] == "sent" and json.loads(row["dropped"])["work_excluded"] == 1


def test_claim_hosted_brief_with_nothing_left_out_has_no_note(data_dir):
    llm, tg, row = _brief(data_dir, {"todoist": [ERRAND, ERRAND2]},
                          _doc([(ERRAND["ref"], "Return the Harrowgate library atlas today.")]))
    assert llm.rhythm_calls and NOTE not in json.dumps(llm.rhythm_calls)


# ---------------------------------------------------------------- edge refs (morning brief)

def _edge(data_dir, bad):
    return _brief(data_dir, {"todoist": [ERRAND, ERRAND2]},
                  _doc([(bad, "The atlas and the candles both need you today."),
                        (ERRAND2["ref"], "Buy candles for Odile's birthday cake today.")]))


@pytest.mark.parametrize("bad", ["todoist:41_todoist:99", "todoist:41todoist:99", "TODOIST:41/todoist:99",
                                 "Todoist:41", "todoist:99todoist:41", "todoist:99_todoist:41",
                                 "todoist:41task_0a1b:7"])
def test_edge_glued_shown_ref_refuses_the_whole_brief(data_dir, bad):
    llm, tg, row = _edge(data_dir, bad)
    assert (row["outcome"], row["reason"], row["consumed"]) == ("failed", "invalid:unknown_ref", 0), (bad, dict(row))
    assert tg.calls == []


@pytest.mark.parametrize("bad", ["todoist:410", "todoist:41b", "xtodoist:41", "todoist:41-2", "todoist:41:2",
                                 "todoist:99", "todoist:4", "TODOIST:99"])
def test_edge_control_a_different_ref_is_still_dropped_and_the_rest_sent(data_dir, bad):
    llm, tg, row = _edge(data_dir, bad)
    assert row["outcome"] == "sent", (bad, dict(row))
    assert json.loads(row["dropped"])["model_lines"] == {"unknown_ref": 1}
    texts = json.dumps(tg.texts())
    assert "atlas" not in texts and "candles" in texts

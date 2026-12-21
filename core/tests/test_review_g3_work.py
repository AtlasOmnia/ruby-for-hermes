"""F11 (c15), review G3-8: a WORK-lane offer whose own text says nothing is needed is silence, never the R6
deterministic WORK wording. Invented data only; practice mode, so nothing is sent anywhere."""
from __future__ import annotations

import pytest

from judge_helpers import decision, ready_script
from test_r6_work_offer import WORK_CAL, WORK_MAIL, WORK_TASK, _offer
from test_tick_judge import T0, run, setup  # noqa: F401  (setup = fixture)


@pytest.mark.parametrize("item,ref,text", [
    (WORK_TASK, "todoist:7", "Nothing is pressing on the staffing grid."),
    (WORK_TASK, "todoist:7", "The staffing grid is on track; no action needed."),
    (WORK_CAL, "cal:U", "Nothing needs you for the Lakeside review."),
    (WORK_MAIL, "mail:11", "Nothing needed on the Lakeside incident thread."),
])
def test_a_work_offer_that_says_nothing_is_needed_stays_silent(setup, item, ref, text):
    data = setup()
    source = {"todoist:": "todoist", "cal:": "calendar", "mail:": "mail"}[ref.split(":")[0] + ":"]
    rec, _ = run(T0, {source: [item]}, ready_script(decision("offer", ref, text, lane="work")))
    assert (rec["decision"], rec["reason"], rec["validator_rule"]) == ("failed", "validator:nothing_needed",
                                                                        "nothing_needed"), rec
    assert "render_step" not in rec and _offer(data) == []


def test_a_work_offer_that_says_something_is_still_prepared(setup):
    data = setup()
    rec, _ = run(T0, {"todoist": [WORK_TASK]}, ready_script(decision("offer", "todoist:7", "The staffing grid is due "
                                                                     "today.", lane="work")))
    assert rec["decision"] == "offer" and "render_step" not in rec
    assert _offer(data)[0]["text"] == "The staffing grid is due today."

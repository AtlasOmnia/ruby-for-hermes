"""Unit checks on fictional, structured private-review inputs only."""
import json
from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha256

import pytest

from ruby.preview_review_queue import advance

T = int(datetime(2027, 1, 5, 12, tzinfo=timezone.utc).timestamp())
DAY = 86400


def item(n=1, **changes):
    return dict(dict(id=sha256(str(n).encode()).hexdigest(), kind="task",
                     text=f"Could you sort shelf {n} on Tuesday at 4 pm?",
                     priority=2, until=T + 10 * DAY, decision_by=None,
                     evidence=["time_fit"]), **changes)


def policy(t=T, **changes):
    return dict(dict(consent=True, generation=1, private_review=True, review_at=t,
                     zone="UTC", quiet=[1320, 420], budget=3, reserved=0), **changes)


def step(state, t=T, candidates=None, feedback=None, **changes):
    return advance(state, [item()] if candidates is None else candidates,
                   now=t, policy=policy(t, **changes),
                   feedback=[] if feedback is None else feedback)


def request(action="snooze", at=T + 3600):
    event = dict(id=item()["id"], action=action)
    if action != "dismiss":
        event["at"] = at
    return [event]


def pending(**changes):
    shown = step({}, **changes)["state"]
    return step(shown, T+1, feedback=request(), **changes)["state"]


def test_default_off_purity_and_privacy():
    assert not advance({}, [item()], now=T, policy={})["items"]
    args = [{}, [item()], policy()]
    before = deepcopy(args)
    result = advance(*args[:2], now=T, policy=args[2])
    assert args == before
    assert set(result) == {"state", "items", "counts"}
    assert result["items"] == [item()] and result["counts"] == {"shown": 1}
    stored = json.dumps(result["state"])
    assert "shelf" not in stored and "time_fit" not in stored
    state = json.loads(stored)
    before = deepcopy(state)
    assert not step(state, T+DAY, [item(text="Try a later slot.")])["items"]
    assert state == before


@pytest.mark.parametrize("change", [dict(consent=False), dict(private_review=False),
    dict(review_at=T+1), dict(review_at=T-900), dict(zone="America/Los_Angeles"),
    dict(quiet=[720, 721]), dict(budget=0), dict(reserved=3)])
def test_single_gate_controls(change):
    assert not step({}, **change)["items"]
    assert step({}, quiet=[719, 720])["items"]


def test_arbitration_and_simultaneous_reviews():
    low = item(1, priority=1, decision_by=T+600)
    high = item(2, priority=3, kind="concert")
    later = item(3, priority=3, decision_by=T+DAY*3)
    for batch in [[high, low, later, low], [later, low, high]]:
        out = step({}, candidates=batch)
        assert out["items"] == [low]
        assert not step(out["state"], T+1, [high])["items"]
        assert step(out["state"], T+3600, [high, later])["items"] == [later]
    assert step({}, candidates=[item(), high])["items"] == [high]
    assert not step({}, candidates=[low, dict(low, priority=2)])["items"]


def test_budget_and_duplicates_survive_restart_and_generation():
    state = json.loads(json.dumps(step({})["state"]))
    assert not step(state, T+3600, [item(2, text=item()["text"])])["items"]
    assert not step(state, T+3600, [item(2)], budget=2, reserved=1, generation=2)["items"]
    assert step(state, T+DAY, [item(2)], budget=2, reserved=1)["items"]
    assert not step(state, T+3600, [item()], generation=2)["items"]


@pytest.mark.parametrize("action", ["snooze", "follow_up"])
def test_one_deliberate_return(action):
    state = step({})["state"]
    hold = step(state, T+1, feedback=request(action), private_review=False)
    assert not hold["items"]
    assert not step(hold["state"], T+3599)["items"]
    due = step(hold["state"], T+3600)
    assert due["items"] == [item()]
    assert not step(due["state"], T+DAY)["items"]
    with pytest.raises(ValueError):
        step(due["state"], T+3601, feedback=request(action, T+7200))


def test_dismiss_no_chase_and_revocation_latch():
    state = pending()
    dismissed = step(state, T+2, feedback=request("dismiss"))["state"]
    assert not step(dismissed, T+3600)["items"]
    revoked = step(state, T+2, consent=False)["state"]
    assert not step(revoked, T+3600, [item(2)])["items"]
    assert step(revoked, T+3600, [item(), item(2)], generation=2)["items"] == [item(2)]
    assert not step(state, T+3600, generation=2)["items"]
    assert not step(state, T+3600+DAY)["items"]


@pytest.mark.parametrize("batch", [[], [item(text="A different plan.")],
    [item(decision_by=T+5000)], [item(until=T+3500)], [item(kind="concert")]])
def test_context_loss_cancels_permanently(batch):
    state = step(pending(), T+3500, batch)["state"]
    assert not step(state, T+3600)["items"]


def test_expiry_never_slides():
    short = item(until=T+3600)
    state = step({}, candidates=[short])["state"]
    with pytest.raises(ValueError):
        step(state, T+1, feedback=request())
    assert not step(state, T+3600)["items"]
    assert not step({}, candidates=[short], t=T+3600)["items"]
    assert not step({}, candidates=[item(decision_by=T)])["items"]


@pytest.mark.parametrize("events", [request("send"), request(at=T), request(at=T+8*DAY),
    request()*2, [dict(request()[0], id=item(2)["id"])], [dict(request()[0], at=True)]])
def test_feedback_requires_shown_and_bounded_request(events):
    with pytest.raises(ValueError):
        step(step({})["state"], T+1, feedback=events)
    with pytest.raises(ValueError):
        step({}, feedback=request())


def test_corrupt_stale_and_reversed():
    state = step({}, generation=2)["state"]
    for bad in [None, [], {"secret": 1}, dict(state, last=T-1), dict(state, rows={})]:
        with pytest.raises(ValueError):
            step(bad, T+3600, generation=2)
    for t, gen in [(T-1, 2), (T+1, 1), (T+31*DAY, 2)]:
        with pytest.raises(ValueError):
            step(state, t, generation=gen)


@pytest.mark.parametrize("bad", [dict(text="hidden\nlabel"), dict(text="https://example.test"),
    dict(text="private@example.test"), dict(text="a"*401), dict(id="SECRET"), dict(priority=True),
    dict(evidence=["SECRET"]), dict(until=1.5), dict(extra="SECRET"), dict(kind=[])])
def test_invalid_inputs_no_echo(bad):
    with pytest.raises(ValueError, match="^invalid review input$"):
        step({}, candidates=[item(**bad)])


@pytest.mark.parametrize("bad", [dict(consent=1), dict(zone="../SECRET"), dict(generation=False),
    dict(budget=4), dict(quiet=[0, 0]), dict(extra=1), dict(review_at=0.5)])
def test_invalid_policy(bad):
    with pytest.raises(ValueError, match="^invalid review input$"):
        step({}, **bad)


def test_bounded_history_and_batch():
    state = {}
    for n in range(110):
        state = step(state, T+n*DAY, [item(n, until=T+(n+1)*DAY)])["state"]
    assert len(state["rows"]) == 30
    with pytest.raises(ValueError):
        step({}, candidates=[item()]*257)


def test_refresh_cannot_extend_or_restore_an_earlier_cutoff():
    short = item(until=T+4000)
    state = step({}, candidates=[short])["state"]
    state = step(state, T+1, feedback=request())["state"]
    assert not step(state, T+4000)["items"]
    state = step(pending(), T+10, [item(until=T+3500)])["state"]
    assert not step(state, T+3600)["items"]


@pytest.mark.parametrize("block", [dict(private_review=False), dict(review_at=T),
                                  dict(quiet=[780, 800]), dict(reserved=2)])
def test_return_rechecks_gates_and_charges_budget(block):
    hold = step(pending(), T+3600, **block)
    assert not hold["items"]
    due = step(hold["state"], T+7200)
    assert due["items"] == [item()]
    assert not step(due["state"], T+10800, [item(2)], budget=2)["items"]


def test_no_unrequested_chase_with_identical_refresh():
    state = step({})["state"]
    assert not advance(state, [item()], now=T+3600, policy=policy(T+3600))["items"]
    assert not step(state, T+DAY, [item(until=T+20*DAY)])["items"]
    with pytest.raises(ValueError):
        advance(state, [item()], now=T+3600, policy=policy(T+3600), feedback=None)

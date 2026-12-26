"""Day lane: transition(previous, target, selected, now, not_before) -> (reason, state). Synthetic records only."""
from __future__ import annotations

import copy
import json

import pytest

from ruby.selective_day import transition

NOW = 1_800_000_000


def rec(source="calendar", **over):
    r = {
        "source": source, "lane": "personal", "account": "acct_a1", "entity": "ent_b2", "occurrence": "occ_c3",
        "status": "confirmed", "at": NOW + 7200, "observed": NOW - 60, "revision": 3,
        "coverage": "complete", "origin": "synthetic",
    }
    r.update(over)
    return r


def T(**over):
    return rec(**{"source": "calendar", **over})


def S(source="todoist", **over):
    return rec(source, **over)


def roundtrip(state):
    return json.loads(json.dumps(state))


# --- core sequence -------------------------------------------------------------------------------------------------

def test_first_eligible_is_changed_then_repeat_unchanged():
    reason, state = transition(None, T(), (S(),), NOW, None)
    assert reason == "changed"
    assert transition(state, T(), (S(),), NOW + 10, None)[0] == "unchanged"
    assert transition(roundtrip(state), T(), (S(),), NOW + 20, None)[0] == "unchanged"


def test_empty_selection_is_allowed():
    reason, state = transition(None, T(), (), NOW, None)
    assert reason == "changed"
    assert transition(state, T(), [], NOW + 1, None)[0] == "unchanged"


def test_deferred_before_boundary_due_once_on_crossing_then_unchanged():
    nb = NOW + 600
    reason, state = transition(None, T(), (S(),), NOW, nb)
    assert reason == "deferred"
    reason, state = transition(state, T(), (S(),), NOW + 300, nb)
    assert reason == "deferred"
    reason, state = transition(roundtrip(state), T(), (S(),), nb, nb)
    assert reason == "due"
    for t in (nb + 1, nb + 500):
        reason, state = transition(state, T(), (S(),), t, nb)
        assert reason == "unchanged"


def test_first_call_already_past_boundary_is_changed_not_due():
    assert transition(None, T(), (S(),), NOW, NOW - 1)[0] == "changed"
    assert transition(None, T(), (S(),), NOW, NOW)[0] == "changed"


def test_change_while_deferred_stays_deferred_then_changed_after_boundary():
    nb = NOW + 600
    _, state = transition(None, T(), (S(),), NOW, nb)
    reason, state = transition(state, T(status="pending"), (S(),), NOW + 10, nb)
    assert reason == "deferred"
    reason, _ = transition(state, T(status="cancelled"), (S(),), nb + 5, nb)
    assert reason == "changed"


# --- fingerprint material ------------------------------------------------------------------------------------------

def test_observation_and_revision_churn_is_unchanged():
    _, state = transition(None, T(), (S(),), NOW, None)
    churn_t = T(observed=NOW - 5, revision=9)
    churn_s = S(observed=NOW - 1, revision=40)
    assert transition(state, churn_t, (churn_s,), NOW + 30, None)[0] == "unchanged"


@pytest.mark.parametrize("target, selected, nb", [
    (T(status="cancelled"), (S(),), None),
    (T(at=NOW + 9000), (S(),), None),
    (T(occurrence="occ_other"), (S(occurrence="occ_other"),), None),
    (T(entity="ent_other"), (S(entity="ent_other"),), None),
    (T(account="acct_other"), (S(account="acct_other"),), None),
    (T(source="reminders"), (S(),), None),
    (T(), (S(status="partial"),), None),
    (T(), (S(at=NOW + 1),), None),
    (T(), (S(source="reminders"),), None),
    (T(), (S(), S("reminders")), None),
    (T(), (), None),
    (T(), (S(),), NOW - 100),
])
def test_material_change_is_changed(target, selected, nb):
    _, state = transition(None, T(), (S(),), NOW, None)
    assert transition(state, target, selected, NOW + 1, nb)[0] == "changed"


def test_not_before_change_is_material():
    _, state = transition(None, T(), (S(),), NOW, NOW + 600)
    assert transition(state, T(), (S(),), NOW + 1, NOW + 900)[0] == "deferred"
    _, state = transition(None, T(), (S(),), NOW, NOW - 10)
    assert transition(state, T(), (S(),), NOW + 1, None)[0] == "changed"


def test_support_order_does_not_matter():
    a, b = S("todoist"), S("reminders")
    _, state = transition(None, T(), (a, b), NOW, None)
    assert transition(state, T(), (b, a), NOW + 1, None)[0] == "unchanged"


# --- state privacy and shape ---------------------------------------------------------------------------------------

def test_state_is_json_roundtrippable_and_holds_no_plaintext_ids():
    t = T(account="acct_zz9secret", entity="ent_qq8secret", occurrence="occ_yy7secret")
    s = S(account="acct_zz9secret", entity="ent_qq8secret", occurrence="occ_yy7secret")
    for nb in (None, NOW + 600):
        _, state = transition(None, t, (s,), NOW, nb)
        text = json.dumps(state)
        assert roundtrip(state) == state
        for needle in ("acct_zz9secret", "ent_qq8secret", "occ_yy7secret", "calendar", "todoist", "confirmed",
                       str(NOW + 7200)):
            assert needle not in text


def test_inputs_are_not_mutated():
    t, sel = T(), (S(), S("reminders"))
    t0, sel0 = copy.deepcopy(t), copy.deepcopy(sel)
    _, state = transition(None, t, sel, NOW, NOW + 5)
    st0 = copy.deepcopy(state)
    transition(state, t, sel, NOW + 10, NOW + 5)
    assert t == t0 and sel == sel0 and state == st0


# --- negative: reject rather than infer ----------------------------------------------------------------------------

@pytest.mark.parametrize("previous", [
    {}, [], "x", 0, True,
    {"v": 1, "fp": "0" * 64},
    {"v": 1, "fp": "0" * 64, "pending": False, "extra": 1},
    {"v": 2, "fp": "0" * 64, "pending": False},
    {"v": True, "fp": "0" * 64, "pending": False},
    {"v": 1, "fp": "0" * 63, "pending": False},
    {"v": 1, "fp": "G" * 64, "pending": False},
    {"v": 1, "fp": "A" * 64, "pending": False},
    {"v": 1, "fp": "0" * 64, "pending": 0},
    {"v": 1, "fp": "0" * 64, "pending": "no"},
])
def test_malformed_previous_rejected(previous):
    with pytest.raises(ValueError):
        transition(previous, T(), (S(),), NOW, None)


@pytest.mark.parametrize("bad", [
    None, [], "rec",
    {**T(), "title": "Dentist"},
    {k: v for k, v in T().items() if k != "origin"},
    T(source="gmail"), T(lane="work"), T(status="booked"), T(coverage="partial"), T(origin="live"),
    T(account=""), T(account="A_upper"), T(entity="x" * 33), T(occurrence="occ-dash"), T(account=7),
    T(at=True), T(at=0), T(at=2_147_483_648), T(at=1.5), T(observed=False), T(revision=0), T(revision="3"),
])
def test_malformed_target_rejected(bad):
    with pytest.raises(ValueError):
        transition(None, bad, (S(),), NOW, None)


@pytest.mark.parametrize("selected", [
    None, "todoist", S(), {0: S()},
    (S(), {**S(), "raw": "x"}),
    (S(revision=True),),
    tuple(S() for _ in range(33)),
])
def test_malformed_selected_rejected(selected):
    with pytest.raises(ValueError):
        transition(None, T(), selected, NOW, None)


def test_thirty_two_selected_accepted():
    assert transition(None, T(), tuple(S() for _ in range(32)), NOW, None)[0] == "changed"


@pytest.mark.parametrize("now, nb", [
    (True, None), (0, None), (-1, None), (2_147_483_648, None), (float(NOW), None), ("1", None), (None, None),
    (NOW, True), (NOW, 0), (NOW, "1"), (NOW, float(NOW)), (NOW, 2_147_483_648),
])
def test_malformed_now_or_not_before_rejected(now, nb):
    with pytest.raises(ValueError):
        transition(None, T(), (S(),), now, nb)

"""Recheck the evidence behind a proposed message, not just the selected id."""
import pytest
from conftest import et
from judge_helpers import cal, decision
from rhythm_helpers import Routed, q, run, setup
from send_helpers import FakeTelegram
from test_am_group import INVALID, NOW
from ruby import dream, schedule_evidence as evidence


def pair():
    return [cal(k, '2026-11-23T19:00:00-05:00', title=k,
                end='2026-11-23T20:00:00-05:00', confirmed=True) for k in ('Dentist', 'Dinner')]


@pytest.mark.parametrize('remove', [True, False])
def test_uncited_overlap_refresh(data_dir, remove):
    setup(data_dir)
    wire = FakeTelegram()
    events = pair()
    offer = decision('offer', events[0]['ref'], 'You are double booked Monday at 7 pm.', trigger='follow_up')
    sources = {'calendar': lambda n: events[:1] if remove and n else events}
    row = run(NOW, sources, Routed([offer], [INVALID]), wire)
    assert row['rhythm_outcome'] == 'failed', row['reason']
    if remove:
        assert row['reason'] == 'stale_evidence'
        assert not wire.calls and not q(data_dir, 'SELECT * FROM offers')
    else:
        assert row['reason'] == 'sent' and len(wire.calls) == 1


def test_scheduled_pair():
    assert evidence.refusal('You have two meetings scheduled at the same time Friday.',
                            {'source':'dream_connect'}, []) == 'unconfirmed_conflict'


def test_pair_question():
    events = pair()
    assert not evidence.refusal('You are double booked Monday at 7 pm. Want to reschedule one?', events[0], events)


def test_proposal():
    assert not evidence.refusal('Should we set aside Friday evening for feedback?', {'source':'dream_connect'}, [])


@pytest.mark.parametrize('clock,minute', [('evening at 7', 0), ('at 7:30', 30)])
def test_implicit_evening(clock, minute):
    assert dream.evening_cutoff(['evening:2026-11-27'], f'Consider Friday {clock} for the launch poster.') == et(2026,11,27,19,minute)

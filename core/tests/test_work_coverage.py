"""#38b coverage regression: the real tick, no model-written gap notices."""
import json
import pytest
from conftest import et
from judge_helpers import collectors, ROUTER_CFG
from rhythm_helpers import setup, q, Routed
from router_helpers import FakeClock
from ruby import router, tick
from ruby.collectors import base
from test_work_scheduled import MORNING, LOCAL, WORK, Minimum, TG


@pytest.mark.parametrize('record', [LOCAL, WORK], ids=['local_only', 'work'])
@pytest.mark.parametrize('full_text', [False, True], ids=['telegram', 'minimum'])
def test_channel_exclusion_does_not_hide_a_failed_source(data_dir, record, full_text):
    setup(data_dir)
    cols = collectors({'todoist': [record]})
    cols['bills'] = lambda *args, **kw: base.failed('bills', 'http_503')
    clock = FakeClock()
    model = Routed()
    r = router.Router(dict(ROUTER_CFG), transport=model, clock=clock.monotonic, sleep=clock.sleep)
    tg, minimum = TG(), Minimum(data_dir)
    tick.run(now=MORNING, collectors=cols, judge_router=r, clock=clock.monotonic, transport=tg,
             host=minimum.host() if full_text else None)
    row, = q(data_dir, 'SELECT * FROM rhythm_runs')
    assert row['outcome'] == 'sent', row
    texts = minimum.sent if full_text else tg.texts()
    assert texts == ["[R1] Morning brief: I couldn't check everything, so I left out what I couldn't confirm.\nI couldn't check bills."]
    assert model.rhythm_posts() == []
    assert row['clear_day'] == 0 and record['title'] not in row['text']


def test_hosted_model_rule_stays_quiet_even_with_a_failed_source(data_dir):
    from test_rhythm_hosted import _setup, CLOUD, Llm, make
    _setup(data_dir)
    model = Llm()
    r, _, clock = make(CLOUD, llm=model)
    cols = collectors({'todoist': [WORK]})
    cols['bills'] = lambda *args, **kw: base.failed('bills', 'http_503')
    tg = TG()
    tick.run(now=MORNING, collectors=cols, judge_router=r, clock=clock.monotonic, transport=tg)
    row, = q(data_dir, 'SELECT * FROM rhythm_runs')
    assert row['outcome'] == 'silent' and row['silent_reason'] == 'all_work_excluded'
    assert tg.texts() == [] and model.rhythm_calls == []

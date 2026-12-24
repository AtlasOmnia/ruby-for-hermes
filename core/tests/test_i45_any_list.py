"""Actual day-plan/go/grant/worker journey from every supported kind of task list. Stand-in Google only."""
from pathlib import Path
from datetime import timedelta
import pytest

from dayplan_helpers import Routed, World, item, run, t
from test_dayplan_live import live, plan_msg, reply, incoming, queues, CAL  # noqa: F401
from test_dayplan_tasklists import (collectors_json, REMINDERS_ONLY, NO_LEGACY, reminder,
                                    Board, bind, through_snapshot, TICKTICK, KANBAN, MINIMUM, label)
from ruby import store
from ruby.calendar import queue, worker
from ruby.calendar.authority import parse_sources, load_time_zone
from ruby_calendar_executor.calendar_fakes import FakeService
from send_helpers import CHAT, FakeTelegram


@pytest.mark.skipif(__import__('os').name == 'nt', reason='Calendar writes explicitly refuse Windows')
@pytest.mark.parametrize('kind', ['reminders', 'ticktick', 'kanban', 'minimum'])
def test_go_from_any_list_reaches_calendar_with_exact_grant_and_generic_title(data_dir, queues, monkeypatch, kind):
    live(data_dir)
    world = World()
    if kind == 'reminders':
        collectors_json(data_dir, REMINDERS_ONLY)
        ref = 'reminder:invented-1'
        world.add(reminder('invented-1', '2026-11-23', 'Water the invented garden'))
    else:
        collectors_json(data_dir, NO_LEGACY)
        mapping = {'ticktick': TICKTICK, 'kanban': KANBAN, 'minimum': MINIMUM}[kind]
        answer = {'ticktick': {'window_ok': True, 'tasks': [{'id': 'invented-1', 'title': 'Water the invented garden', 'completed': False, 'due': '2026-11-23', 'priority': 'p1'}]},
                  'kanban': {'truncated': False, 'tasks': [{'id': 'invented-1', 'title': 'Water the invented garden', 'status': 'todo'}]},
                  'minimum': {'all': True, 'entries': [{'key': 'invented-1', 'name': 'Water the invented garden', 'state': 'open'}]}}[kind]
        through_snapshot(monkeypatch, bind(mapping, kind, Board(answer)))
        ref = label(kind) + ':invented-1'
        if kind in ('kanban', 'minimum'):
            from ruby.dayplan import tasklist
            conn = store.open_store(data_dir)
            tasklist._ensure(conn)
            conn.execute(f'INSERT INTO {tasklist.TABLE}(ref,source,title,lane,seen_at,picked_on,picked_at) VALUES (?,?,?,?,?,?,?)',
                         (ref, label(kind), 'Water the invented garden', 'personal', store.iso(t(7)), '2026-11-23', store.iso(t(7))))
            conn.commit(); conn.close()
    tg = FakeTelegram()
    run(t(8), world, Routed(plans=[{'items': [item(ref, 30)]}]), tg)
    root, _ = queues
    assert incoming(root) == []
    accepted = reply(data_dir, plan_msg(data_dir), 'go', t(8, 5), msg='901')
    assert accepted['accepted'] and accepted['blocks'] == 1
    assert accepted['confirm'] == 'I requested 1 block on your Ruby calendar. The changes are not confirmed yet.'
    docs = incoming(root)
    assert len(docs) == 1 and docs[0]['v'] == 2
    assert docs[0]['params']['blocks'][0]['title_ref'] == ref
    assert len(list((root / 'grants').glob('*.json'))) == 1
    service = FakeService()
    cfg = {'calendar_id': CAL, 'queue_root': root, 'data_dir': data_dir / 'calendar-journal',
           'budgets': dict(worker.apply.DEFAULT_BUDGETS), 'hold_file': data_dir / 'HOLD', 'stop_file': data_dir / 'STOP',
           'grant_sources': parse_sources([{'chat_id': CHAT, 'user_id': CHAT}]),
           'standing_policies': frozenset(), 'time_zone': load_time_zone('America/New_York')}
    assert worker.drain(cfg, now=t(8, 5), service_factory=lambda _: service) == {'executed': 1}
    assert len(service.live(CAL)) == 1
    assert next(iter(service.live(CAL).values()))['summary'] == 'Ruby — focus block'
    assert worker.drain(cfg, now=t(8, 6), service_factory=lambda _: service) is None
    assert len(service.live(CAL)) == 1

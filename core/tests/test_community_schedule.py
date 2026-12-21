"""Schedule safeguards: scripted model outputs, synthetic collectors and transport."""
import json
from contextlib import closing
import pytest
from conftest import et
from session_fixtures import db_for, make_root
from judge_helpers import collectors, decision, make_router, ready_script, posted_user_text, task
from test_tick_deliver import setup, q
from send_helpers import FakeTelegram
from ruby import tick, store, dream, router, am_reconcile, schedule_evidence, extract
from judge_helpers import cal

FRI = '2026-11-27'
REQUEST = 'Please make a poster draft before the launch.'
NEWS = 'The newsletter starts Friday. Please give feedback after the first two editions. No deadline.'
DONE = 'The launch poster is already published.'
ROUTINE = 'Remind me each Monday about the orchid watering.'
FACT = 'Weekly orchid care reminder on Mondays.'
SLOTS = ['Consider Friday at 7 pm for the launch poster.', 'Consider Friday at 7 pm for newsletter feedback.']
RESERVED = 'Friday at 7 pm is already reserved for the launch poster.'
CONFLICT = 'You are double booked Friday at 7 pm for the launch poster and newsletter feedback.'

class Scan:
    def __init__(self, due):
        self.due, self.inputs = due, []
    def complete(self, messages, schema, **kw):
        rows = json.loads(messages[-1]['content'])['messages']
        self.inputs.append([r['text'] for r in rows])
        script = {REQUEST: ('want', 'Draft the launch poster.', None),
                  NEWS: ('deadline', 'Review newsletter editions and send feedback.', self.due),
                  ROUTINE: ('routine', FACT, None)}
        # Deliberately extract no new item from DONE, even if scanner saw it.
        items = [dict(kind=k, text=t, due=d, confidence=.9, message_ref=row['ref'])
                 for row in rows if row['text'] in script for k,t,d in [script[row['text']]]]
        return router.RouterResult(outcome='ok', data={'items':items})

def scan(tmp_path, data, due=FRI):
    root = make_root(tmp_path)
    db = db_for(root, 'default')
    (data/'scan.json').write_text(json.dumps(dict(schema='ruby-scan/v1', hermes_root=str(root),
        times=['09:00','18:00'], memory={'enabled':False})))
    s = Scan(due)
    for h, group in [(9,[REQUEST,NEWS,ROUTINE]),(18,[DONE])]:
        at = et(2026,11,26,h-2)
        for text in group:
            db.msg(db.session(started=at), 'user', text, at)
        tick.run(et(2026,11,26,h), scan_router=s)
    db.close()
    rows = q(data, 'select id,kind,text,due,status,item_ref from candidates order by id')
    assert len(s.inputs)==2 and set(s.inputs[0])=={REQUEST,NEWS,ROUTINE} and s.inputs[1]==[DONE]
    assert len(rows)==3 and all(x['status']=='open' for x in rows)
    return rows

class Connect:
    cfg={}
    def complete(self,messages,schema,**kw):
        self.view=json.loads(messages[-1]['content'])
        v=next(e for e in self.view['free_evenings'] if e['date']==FRI and e['weekday']=='Friday')
        return router.RouterResult(outcome='ok',data={'candidates':[
            dict(text=t,refs=[next(c['ref'] for c in self.view['candidates'] if word in c['text']),v['ref']],
                 kind='suggestion',due=None,confidence=.85) for t,word in zip(SLOTS,['poster','newsletter'])]})

@pytest.fixture
def world(tmp_path,data_dir,setup):
    rows=scan(tmp_path,data_dir)
    with closing(store.open_store(data_dir)) as conn:
        c=Connect()
        res=dream.stage_connect(conn,'2026-11-26',dream.parse_config({'enabled':True}),et(2026,11,27,2),
            dict(router=c,calendar_fn=lambda *_:[],deadline_s=lambda:60))
        assert res['status']=='done'
        applied=res['apply']()
        print('connect',c.view,'applied',applied)
        assert applied['stored']==2
        conn.commit()
        assert not c.view['calendar'] and 'published' not in json.dumps(c.view)
    suggestions=q(data_dir,"select item_ref,text,payload from candidates where source='dream_connect' order by id")
    assert [x['text'] for x in suggestions]==SLOTS
    for x in suggestions:
        p=json.loads(x['payload']); assert 'evening:'+FRI in p['refs'] and p['proposed_action'] is None
    setup('pilot')
    return data_dir,FakeTelegram(),[x['item_ref'] for x in suggestions],next(x['item_ref'] for x in rows if 'poster' in x['text'])

def fire(world,h,ref,text,changed=False):
    data,wire,refs,_=world
    r,t,clock=make_router(ready_script(decision('offer',ref,text,trigger='follow_up')))
    rec=tick.run(et(2026,11,27,h),collectors=collectors({'todoist':[task(7,FRI,title='Return library books')] if changed else []}),
        judge_router=r,clock=clock.monotonic,transport=wire,scan_router=Scan(FRI))
    print('pilot',h,rec['decision'],rec['reason'],wire.texts())
    if t.posts():
        view=posted_user_text(t)
        print('records',[line for line in view.splitlines() if '<record ' in line])
        assert all(s in view for s in SLOTS) and 'published' not in view and 'dream_connect' in view
    return rec['reason'],len(t.posts())

@pytest.mark.parametrize('claim', [RESERVED, CONFLICT, 'Friday at 7 pm is booked.',
                                   'These slots overlap.', 'You have a scheduling conflict.',
                                   'You have two meetings at the same time Friday.'])
def test_claim_not_sent(world, claim):
    _, wire, refs, _ = world
    assert fire(world, 9, refs[0], claim)[0].startswith('validator:')
    assert not wire.calls


def test_successive(world):
    data, wire, refs, poster = world
    assert fire(world, 9, refs[0], SLOTS[0]) == ('sent', 1)
    assert SLOTS[0] in wire.texts()[0] and 'if still needed' in wire.texts()[0].lower()
    assert fire(world, 10, refs[1], CONFLICT) == ('no_change', 0)
    assert fire(world, 11, refs[1], CONFLICT, True)[0].startswith('validator:')
    assert len(wire.texts()) == 1


def test_derived_stale(world):
    _, wire, refs, _ = world
    assert fire(world, 9, refs[0], 'You must draft the launch poster now.') == ('sent', 1)
    assert "Confirm what's ready" in wire.texts()[0]


@pytest.mark.parametrize('claim', ['Newsletter feedback is due Friday.',
    'Newsletter feedback is due today — want to block out time this evening around 7 pm to get it done?'])
def test_deadline_not_sent(world, claim):
    data, wire, _, _ = world
    ref = q(data, "select item_ref from candidates where source='session_scan' and text like '%newsletter%'")[0]['item_ref']
    # F12: the wording guard removes the refused deadline; a compliant remainder may be sent (was: a validator
    # refusal and nothing sent)
    assert fire(world, 9, ref, claim)[0] in ('guard_unsupported', 'sent')
    assert not any('is due' in text for text in wire.texts())


@pytest.mark.parametrize('message, expected', [(NEWS, None), ('Newsletter starts Friday. Feedback after two editions.', None),
    ('Feedback due Friday.', FRI), ('Feedback due Thursday.', None), ('Feedback is due 2026-11-27.', FRI)])
def test_due(message, expected):
    batch = {'messages': [dict(message_ref='a', session_ref='s', profile='default', lane='personal', local_only=False, text=message)]}
    raw = dict(kind='deadline', text='Review newsletter feedback.', due=FRI, confidence=.9, message_ref='a')
    items, rejected = extract.parse_items({'items': [raw]}, batch)
    assert not rejected and items[0]['due'] == expected
    assert (items[0]['kind'] == 'deadline') == bool(expected)
    assert extract.parse_items({'items': [dict(raw, due='2026-11-31')]}, batch) == ([], 1)


def test_overlap_requires_two_distinct_busy_events(data_dir):
    def event(key, title, start, end):
        return cal(key, FRI + 'T' + start + ':00-05:00', title=title, status='confirmed', end=FRI + 'T' + end + ':00-05:00')
    a = event('a', 'Launch poster', '19:00', '20:00')
    b = event('b', 'Newsletter feedback', '18:45', '19:30')
    def ok(text, other):
        return schedule_evidence.refusal(text, a, [a, other]) is None
    assert ok(RESERVED, b) and ok(CONFLICT, b)
    assert not ok(RESERVED.replace('7 pm', '9 pm'), b)
    assert not ok(RESERVED.replace('launch poster', 'tennis lesson'), b)
    for bad in (a, dict(b, busy=False), dict(b, status='tentative'), dict(b, start=a['end']),
                dict(b, source='dream_connect'), dict(b, end='bad')):
        assert not ok(CONFLICT, bad)


def test_visible_status():
    refs = {'scan:a': dict(lane='personal', source='session_scan', kind='want', text='Draft the launch poster.'),
            'dream:b': dict(lane='personal', source='dream_connect', kind='suggestion', text=SLOTS[0])}
    for status in ('published', 'prepared', 'completed', 'cancelled'):
        matches = am_reconcile.reconcile(refs, [dict(lane='personal', fact='The launch poster is already '+status+'.')])
        assert 'confirm' in am_reconcile.wording(RESERVED, 'dream:b', matches).lower()


def test_stored_deadline_removed(world):
    row = q(world[0], "select kind,due from candidates where source='session_scan' and text like '%newsletter%'")[0]
    assert row['kind'] == 'want' and row['due'] is None


def test_confirmed_task_due(data_dir):
    item = task(8, FRI, title='Newsletter feedback')
    def ok(day):
        return schedule_evidence.refusal('Newsletter feedback is due '+day+'.', item, [item]) is None
    assert ok('Friday') and not ok('Thursday')

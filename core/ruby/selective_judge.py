"""Research only: trusted synthetic benchmark records, no delivery or tool use."""
import json
from datetime import datetime, timezone
from . import bench, judge, prompt, validate


def observe(replay, wire, now, record, target, evidence, deadline_s=300):
    prepared = _prepare(replay, now, record, target, evidence)
    if prepared is None:
        return None
    return _decide(replay, wire, record, *prepared, deadline_s)


def _prepare(replay, now, record, target, evidence, describe=None):
    # Fixture metadata binds the title-bearing benchmark record to slot zero.
    allowed = {'ref', 'title', 'lane', 'source', 'fetched_at', 'due', 'due_has_time',
               'overdue', 'start', 'end', 'busy', 'all_day', 'virtual'}
    if (type(record) is not dict or set(record) - allowed or type(target) is not dict
            or record.get('lane') != 'personal' or record.get('source') != target.get('source')
            or not all(type(v) in (str, bool) for v in record.values())
            or not all(type(record.get(k)) is str and record[k] for k in ('ref','title'))):
        return None
    try:
        event = datetime.fromisoformat(record.get('start') or record.get('due'))
        if event.tzinfo is None or event.timestamp() != target.get('at'):
            return None
    except (TypeError, ValueError, OverflowError):
        return None
    step = replay.step(now,target,evidence)
    if 'packet' not in step:
        return None
    when = datetime.fromtimestamp(now,timezone.utc)
    band = bench.band_at(when)
    p = prompt.build([record],when,band=band.name if band else None,facts=[])
    if set(p.refs) != {record['ref']}:
        return None
    support = step['packet']['support']
    if describe is not None:
        support = describe(support)
        if support is None:
            return None
    if support:
        note = ('Supporting evidence for the same occurrence of the sole target, not another item. '
                'Use only to assess whether this target still needs attention. Times are Unix seconds. '
                + json.dumps(support,sort_keys=True))
        end = 'Reply with the JSON object only.'
        text = p.messages[-1]['content']
        if not text.endswith(end):
            raise ValueError('unexpected prompt layout')
        p.messages[-1]['content'] = text[:-len(end)] + note + '\n' + end
        p.request_hash = prompt._sha(json.dumps(p.messages,sort_keys=True))
    return step, p


def _decide(replay, wire, record, step, p, deadline_s):
    j = judge.judge(wire,p,deadline_s)
    out = dict(outcome=j.outcome,decision=None,item_ref=None,invalid=True,rejected=None)
    if j.outcome != 'ok':
        return out
    slot = None if j.decision=='silent' else (0 if j.item_ref==record['ref'] else -1)
    if not replay.check(step['ticket'],dict(decision=j.decision,slot=slot)):
        return out
    out.update(invalid=False,decision=j.decision,item_ref=j.item_ref)
    if slot==0:
        v = validate.validate(j.text,kind=j.decision,item=record,records=[record],home_addresses=(),employee_names=())
        if not v.ok:
            out.update(decision='silent',item_ref=None,rejected=v.rule)
    return out
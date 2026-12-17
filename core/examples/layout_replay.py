"""Replay labeled synthetic single and alternative MIME messages, offline."""
from collections import Counter, defaultdict
from email.message import EmailMessage
from email.policy import SMTP
import hashlib
import json
from pathlib import Path

from examples.mail_replay import CTX
from ruby.mail_intake import inspect_mail

SHA = 'c343b2f3f6279a08a563281bfd1b2abb2074d1ca7c83dc40114e77e567eee5df'


def encode(row):
    msg = EmailMessage(policy=SMTP)
    msg['Subject'] = row['subject']
    if row['plain'] is None:
        msg.set_content(row['html'], subtype='html')
    else:
        msg.set_content(row['plain'])
        msg.add_alternative(row['html'], subtype='html')
        msg.set_boundary('ruby-fixture-' + row['id'])
    raw = msg.as_bytes()
    return str(len(raw)).encode() + b'\n' + raw


def replay():
    raw = (Path(__file__).resolve().parents[1] / 'tests/fixtures/mail3.json').read_bytes()
    if hashlib.sha256(raw).hexdigest() != SHA:
        raise ValueError('changed fixture')
    rows = json.loads(raw)
    if len(rows) != 40 or len({r['id'] for r in rows}) != 40:
        raise ValueError('fixture ids')
    groups = defaultdict(Counter)
    failures = {}
    for row in rows:
        found = inspect_mail(encode(row), **CTX)
        pos = row['kind'] is not None
        if pos != bool(row['day']) or (row['group'] == 'alternative') != (row['plain'] is not None):
            raise ValueError('fixture labels')
        if found.state == 'candidate':
            ok = pos and (found.kind, str(found.day)) == (row['kind'], row['day'])
            result = 'correct' if ok else 'wrong'
        else:
            result = 'miss' if pos else 'rejected'
        if result in ('wrong', 'miss'):
            failures[row['id']] = 'wrong' if result == 'wrong' else found.state
        for key in ('total', row['group']):
            groups[key]['positive' if pos else 'negative'] += 1
            groups[key][result] += 1
    return dict(groups), failures


if __name__ == '__main__':
    print(json.dumps(replay(), sort_keys=True, indent=2))

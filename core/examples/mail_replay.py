"""Offline only: python -m examples.mail_replay from core."""
from collections import Counter
from datetime import datetime, timezone
from email.message import EmailMessage
import hashlib
import json
from pathlib import Path

from ruby.collectors import mailbody
from ruby.document_intake import inspect_document

SHA = '6f52eff059ce0af4bb1bb72236dee3244297dec1d031e61382c3c3ebb7ed2591'
CTX = dict(now=datetime(2026, 12, 16, tzinfo=timezone.utc), lane='personal',
           protected=False, consent=True)


def message(html):
    mail = EmailMessage()
    mail.set_content(html, subtype='html')
    raw = mail.as_bytes()
    return str(len(raw)).encode() + b'\n' + raw


def replay(mode):
    data = (Path(__file__).resolve().parents[1] / 'tests/fixtures/mail2.json').read_bytes()
    if hashlib.sha256(data).hexdigest() != SHA:
        raise ValueError('changed fixture')
    score = Counter(correct=0, wrong=0, rejected=0)
    misses = {}
    for i, (kind, day, html) in enumerate(json.loads(data), 1):
        raw = message(html)
        if mode == 'flat':
            text = mailbody.extract(raw)['text']
            assert len(text) <= 2000
            result = inspect_document(text, **CTX)
        else:
            from ruby.mail_intake import inspect_mail
            result = inspect_mail(raw, mode=mode, **CTX)
        score['positive' if kind else 'negative'] += 1
        if result.state == 'candidate':
            match = kind and (kind, day) == (result.kind, str(result.day))
            score['correct' if match else 'wrong'] += 1
            if not match:
                misses[i] = 'wrong'
        elif kind:
            misses[i] = result.state
        else:
            score['rejected'] += 1
    return dict(score), misses


if __name__ == '__main__':
    for arm in ('flat', 'blocks', 'evidence'):
        print(arm, *replay(arm))

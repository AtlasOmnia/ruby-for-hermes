from email.message import EmailMessage
import pytest
from examples.layout_replay import encode, replay
from examples.mail_replay import CTX
from ruby.mail_intake import inspect_mail

CLAIM = 'Order confirmed. Return by 2027-01-17.'


def screen(plain=CLAIM, html='<p>' + CLAIM + '</p>', subject='Order details', cap=2000):
    return inspect_mail(encode(dict(id='probe', plain=plain, html=html, subject=subject)), **CTX, cap=cap)


def test_agreement():
    assert screen().state == 'candidate'
    assert screen(cap=len(CLAIM)).state == 'limit'


@pytest.mark.parametrize('other', ['Final sale.', CLAIM.replace('17', '18'), 'Security code: 902345',
    'Booking confirmed. Cancel by 2027-01-17.', CLAIM + ' Refunded.', '> ' + CLAIM,
    'Example: ' + CLAIM, 'Please read online.', 'A' * 2400 + CLAIM])
def test_disagreement(other):
    assert screen(plain=other).state != 'candidate'
    assert screen(html='<p>' + other + '</p>').state != 'candidate'


@pytest.mark.parametrize('subject', ['Your order was canceled', 'Final sale', 'Security code', 'Re: Order', 'Refund issued'])
def test_subject(subject):
    assert screen(subject=subject, plain=None).state != 'candidate'


def test_long_tail():
    assert screen(None, '<p>' + CLAIM + '</p><div>' + 'a' * 2400 + ' Final sale.</div>').state == 'limit'


def test_mixed():
    m = EmailMessage()
    m.set_content(CLAIM, subtype='html')
    m.add_attachment(b'attachment', maintype='application', subtype='octet-stream')
    raw = m.as_bytes()
    assert inspect_mail(str(len(raw)).encode() + b'\n' + raw, **CTX).state != 'candidate'


@pytest.mark.parametrize('args', [
    dict(html='<p>Returns are closed. ' + CLAIM + '</p>'),
    dict(plain=None, html='<p>Order confirmed. &#x202E;Return by 2027-01-17.</p>'),
    dict(plain=None, subject='Return window closed'),
    dict(plain='Returns are closed. ' + CLAIM),
])
def test_review_refusals(args):
    assert screen(**args).state != 'candidate'


def test_layouts():
    groups, misses = replay()
    s = groups['total']
    assert s['positive'] == 24 and s['negative'] == 16
    assert all(groups[g]['positive'] == 8 for g in ('layout', 'alternative', 'long'))
    assert s['wrong'] == 0 and s['rejected'] == 16, misses
    assert 10 * s['correct'] >= 7 * s['positive'], misses
    assert len(misses) == 24 - s['correct']

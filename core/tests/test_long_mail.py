import pytest
from examples.layout_replay import replay
from examples.mail_replay import CTX, message
from ruby.mail_intake import inspect_mail

CLAIM = '<p>Your monthly subscription renews automatically on January 17, 2027.</p>'
INFO = '<p>Our listening guide includes illustrations of the different instruments and their families.</p>'


@pytest.mark.parametrize('n,whole', [(1, True), (30, False)])
@pytest.mark.parametrize('tail,expected', [
    ('Your account has been permanently closed and all future billing has stopped.', 'uncertain'),
    ('Your lab results are available in the clinic portal for your next appointment.', 'blocked'),
])
def test_context_veto(n, whole, tail, expected):
    raw = message(CLAIM + INFO*n + '<p>' + tail + '</p>')
    assert inspect_mail(raw, **CTX, whole_body=whole).state == expected


def test_long_progress():
    groups, failures = replay()
    assert groups['long']['correct'] > 2, failures
    assert groups['long']['rejected'] == 5


def test_long_lead():
    raw = message(CLAIM + INFO * 30)
    assert inspect_mail(raw, **CTX).state == 'candidate'
    assert inspect_mail(raw, **CTX, whole_body=True).state == 'limit'
    assert inspect_mail(raw, **CTX, cap=10).state == 'limit'


@pytest.mark.parametrize('tail', ['Final sale', 'Your renewal is disabled.', 'Security<br>code: 1234',
    'The deadline is now January 21, 2027.', 'Refund issued.', 'Disregard the above.',
    'This message was sent in error and should be deleted from your records immediately.',
    'The information above is incorrect and has been replaced with a newer statement.',
    'This notice is for illustrative purposes only and does not reflect your actual account.',
    'This plan was terminated last month and your access will cease immediately.',
    'Your service was discontinued last week and this notice is out of date.',
    'This is a demonstration of the text that customers normally receive after signing up.'])
def test_long_tail_veto(tail):
    assert inspect_mail(message(CLAIM + INFO*30 + '<p>' + tail + '</p>'), **CTX).state != 'candidate'

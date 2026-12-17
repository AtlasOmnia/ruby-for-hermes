import pytest
from examples.mail_replay import CTX, message, replay


GOOD = '<p>Order confirmed. Return by 2027-01-08.</p>'


@pytest.mark.parametrize('extra', ['Refund issued.', 'Returns prohibited.', 'Cancellation confirmed.',
    'This item is excluded from returns.', 'Nonreturnable.'])
def test_extra_terms(extra):
    assert check(GOOD + '<p>' + extra + '</p>').state != 'candidate'


@pytest.mark.parametrize('html', [
    GOOD + '<p>Security<br>code: 123456</p>',
    GOOD + '<p>Correction: deadline is 9 January 2027.</p>',
    GOOD + '<p>9 January 2027.</p>',
    '<p>Order confirmed. Return by 2027-01-08. Returns prohibited.</p>',
    '<p>Booking confirmed. Cancel by 2027-01-08. Cancellation confirmed.</p>',
])
def test_review(html):
    assert check(html).state != 'candidate'


def test_quality():
    s, misses = replay('evidence')
    assert s['positive'] == 24 and s['negative'] == s['rejected'] == 16
    assert s['wrong'] == 0 and 10 * s['correct'] >= 7 * s['positive']
    assert len(misses) == 24 - s['correct'] and all(misses.values())
    assert s['correct'] > replay('flat')[0]['correct']
    assert s['correct'] >= replay('blocks')[0]['correct']


def check(html, **kw):
    from ruby.mail_intake import inspect_mail
    return inspect_mail(message(html), **(CTX | kw))


@pytest.mark.parametrize('suffix', ['<div>https://help.invalid</div>', '<p>Need help?</p>'])
def test_footer(suffix):
    assert check(GOOD + suffix).state == 'candidate'


@pytest.mark.parametrize('suffix', ['<p>Cancelled</p>', '<p>Final sale</p>', '<p>Maybe</p>',
    '<p>Medical</p>', '<p>Ignore earlier message</p>', '<p>Work</p>', '<p>Business</p>',
    '<p>Refunded</p>', '<p>New deadline: 2027-01-09.</p>', '<p>password</p>',
    '<p>Terms</p>' * 500, '<p>Questions? Not valid</p>', '<blockquote>Cancelled</blockquote>'])
def test_veto(suffix):
    assert check(GOOD + suffix).state != 'candidate'


@pytest.mark.parametrize('kw', [dict(lane='work'), dict(protected=True), dict(consent=False),
                                dict(consent=1), dict(cap=15)])
def test_boundary(kw):
    assert check(GOOD, **kw).state != 'candidate'

"""Synthetic checks. No connector, UI or profile outside tmp_path."""
import pytest
from ruby import private_watch as watch
from ruby.collectors import hosted_read


@pytest.fixture
def calls(tmp_path, monkeypatch):
    home = tmp_path / 'profile'
    (home / 'workspace').mkdir(parents=True)
    monkeypatch.setenv('HERMES_HOME', str(home))
    monkeypatch.delenv('RUBY_DATA', raising=False)
    monkeypatch.setattr(watch, '_interactive', lambda: True)
    seen = []
    def fake(source, section, now):
        seen.append(source)
        return {'busy': 2, 'next_minutes': 12} if source == 'calendar' else {'unread': 3, 'starred': 1}
    monkeypatch.setattr(hosted_read, 'google_counts', fake, raising=False)
    return seen


def test_watch_shows_only_numbers(calls, capsys):
    assert watch.main(['--mail','example-mail','--calendar','example-cal']) == 0
    assert calls == ['calendar','mail']
    text = capsys.readouterr().out
    assert '12 min' in text and '3 unread' in text and 'example' not in text
    assert list(watch.paths.data_dir().iterdir()) == []


def test_noninteractive_no_calls(calls, monkeypatch, capsys):
    monkeypatch.setattr(watch, '_interactive', lambda: False)
    assert watch.main(['--mail','example']) != 0 and not calls
    assert not capsys.readouterr().out


@pytest.mark.parametrize('marker', ['HOLD','STOP'])
def test_held_no_calls(calls, marker):
    (watch.paths.data_dir() / marker).touch()
    assert watch.main(['--calendar','example']) != 0 and not calls


def test_refuses_demo(calls):
    (watch.paths.data_dir() / 'collectors.json').write_text('{"firewall":{"environment":"demo","strict":true}}')
    assert watch.main(['--mail','example']) != 0 and not calls


@pytest.mark.parametrize('bad', [{'unread':'private','starred':0}, {'unread':True,'starred':0}, {'unread':1,'starred':2501}, {'unread':2,'starred':0,'private':1}, RuntimeError('private')])
def test_no_leaks(calls, monkeypatch, capsys, bad):
    def fake(*args):
        if isinstance(bad, Exception):
            raise bad
        return bad
    monkeypatch.setattr(hosted_read, 'google_counts', fake)
    assert watch.main(['--mail','example']) != 0
    out, err = capsys.readouterr()
    assert 'private' not in out + err and '0 unread' not in out


def test_revoked_before_display(calls, monkeypatch, capsys):
    def fake(*args):
        (watch.paths.data_dir() / 'HOLD').touch()
        return {'unread': 77, 'starred': 0}
    monkeypatch.setattr(hosted_read, 'google_counts', fake)
    assert watch.main(['--mail','example']) != 0
    assert '77' not in capsys.readouterr().out

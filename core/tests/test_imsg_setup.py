"""Guided setup against an invented RPC, never the real Messages database."""
import json
import os
from types import SimpleNamespace

import pytest

import rubyctl as S

pytestmark = pytest.mark.skipif(os.name == "nt", reason="Mac setup uses POSIX private profile files")

HANDLE = 'person@example.invalid'
CHAT = {'id': 7, 'guid': 'iMessage;-;' + HANDLE, 'participants': [HANDLE],
        'service': 'iMessage', 'is_group': False, 'name': 'Example Person'}


class World:
    def __init__(self, tmp_path):
        self.home = tmp_path / 'ruby'
        self.home.mkdir(mode=0o700)
        self.output, self.sent, self.calls = [], [], []
        self.chats, self.fresh = [dict(CHAT)], dict(CHAT)
        self.ready = True
        self.confirmed = True

    def call(self, method, params, timeout):
        self.calls.append((method, params))
        return {'status': {'database': {'ready': self.ready}}, 'chats.list': {'chats': self.chats},
                'chats.get': self.fresh}[method]

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return None

    def send(self, cfg, text, **kw):
        self.sent.append((cfg, text))
        return SimpleNamespace(confirmed=self.confirmed, state='confirmed' if self.confirmed else 'unconfirmed')

    def run(self, answers=('1', 'yes'), **kw):
        answers = iter(answers)
        return S.imsg_guided(self.home, ask=lambda _: next(answers), show=self.output.append,
                        run=lambda *a, **k: SimpleNamespace(returncode=0, stdout='imsg 0.20.0\n'),
                        which=lambda _: '/fictional/imsg', system=lambda: 'Darwin',
                        rpc_factory=lambda _: self, send=self.send, **kw)


def test_selection_shows_person_chat_and_sends_exactly_one_before_saving(tmp_path):
    w = World(tmp_path)
    assert w.run() == 0, w.output
    assert len(w.sent) == 1 and w.sent[0][1] == S.IMSG_TEST_TEXT
    assert 'Example Person' in '\n'.join(w.output) and CHAT['guid'] in '\n'.join(w.output)
    doc = json.loads((w.home / 'imsg.json').read_text())
    assert doc['allowed_sender'] == HANDLE and doc['chat_rowid'] == 7 and doc['enabled'] is True
    assert 'fallback' not in doc and doc['plain_owner'] is False
    assert (w.home / 'imsg.json').stat().st_mode & 0o777 == 0o600
    assert [m for m, _ in w.calls] == ['status', 'chats.list', 'chats.get']


@pytest.mark.parametrize('answer', ['no', 'y', 'YES', '', ' yes'])
def test_no_exact_yes_never_sends_or_saves(tmp_path, answer):
    w = World(tmp_path)
    assert w.run(('1', answer)) == 0
    assert not w.sent and not (w.home / 'imsg.json').exists()


@pytest.mark.parametrize('over', [{'is_group': True}, {'service': 'SMS'}, {'participants': [HANDLE, 'other@example.invalid']},
                                 {'guid': 'SMS;-;' + HANDLE}, {'service': 'unknown'}])
def test_groups_sms_and_unknown_identity_refused(tmp_path, over):
    w = World(tmp_path)
    w.chats = [{**CHAT, **over}]
    assert w.run(()) == 2
    assert not w.sent and not (w.home / 'imsg.json').exists()


def test_fresh_identity_rechecked_after_selection(tmp_path):
    w = World(tmp_path)
    w.fresh = {**CHAT, 'id': 8}
    assert w.run(('1',)) == 2 and not w.sent


def test_missing_permission_actionable_and_no_send(tmp_path):
    w = World(tmp_path)
    w.ready = False
    assert w.run(()) == 2 and not w.sent
    assert 'Full Disk Access' in '\n'.join(w.output)


def test_uncertain_send_never_saved_or_retried(tmp_path):
    w = World(tmp_path)
    w.confirmed = False
    assert w.run() == 1 and len(w.sent) == 1
    assert not (w.home / 'imsg.json').exists()
    assert 'Never retry' in '\n'.join(w.output)


def test_existing_hand_binding_untouched(tmp_path):
    w = World(tmp_path)
    path = w.home / 'imsg.json'
    path.write_bytes(b'unchanged private settings')
    assert w.run(()) == 2 and not w.calls and not w.sent
    assert path.read_bytes() == b'unchanged private settings'


def test_symlink_binding_refused(tmp_path):
    w = World(tmp_path)
    target = tmp_path / 'other'
    target.write_bytes(b'unchanged')
    (w.home / 'imsg.json').symlink_to(target)
    assert w.run(()) == 2 and not w.calls and not w.sent
    assert target.read_bytes() == b'unchanged'


@pytest.mark.parametrize('system,binary,version,needle', [('Linux', '/fictional/imsg', 'imsg 0.20.0', 'Mac'),
        ('Darwin', None, 'imsg 0.20.0', 'brew install'), ('Darwin', '/fictional/imsg', 'imsg 0.19.0', '0.20.0')])
def test_prerequisites_explain_remedy(tmp_path, system, binary, version, needle):
    w = World(tmp_path)
    rc = S.imsg_guided(w.home, show=w.output.append, system=lambda: system, which=lambda _: binary,
                  run=lambda *a, **k: SimpleNamespace(returncode=0, stdout=version))
    assert rc == 2 and needle in '\n'.join(w.output)
    assert not w.sent and not (w.home / 'imsg.json').exists()

"""#38 Controls, host membership and scheduled full-text journeys. No real service."""
import importlib
import json
from types import SimpleNamespace

import pytest

from ruby import store
from ruby.channel_contract import Channel, ChannelCapabilities, ChannelIdentity, TextPolicy
from ruby import work_channels as wc
from test_work_scheduled import MORNING, PERSONAL, WORK, TG, brief
from rhythm_helpers import setup, rdoc


def modules():
    from ruby import work_channel_setup as cs, hermes_channels as hc
    return cs, hc


class Hermes:
    def __init__(self, platform):
        self.platform = platform
        self.bot, self.owner, self.dest = '12345', '67890', '34567'
        if platform == 'matrix':
            self.bot, self.owner, self.dest = '@bot:example.invalid', '@user:example.invalid', '!room:example.invalid'
        self.members = [self.owner] if platform == 'discord' else [self.bot, self.owner]
        self.kind, self.encrypted, self.calls = 1, False, []
        self.answer = {'success': True, 'message_id': 'receipt-1'}

    def state(self, platform):
        assert platform == self.platform
        return SimpleNamespace(enabled=True, token='invented-only', home_channel=SimpleNamespace(chat_id=self.dest),
                               extra={'homeserver': 'https://example.invalid', 'e2ee_mode': 'off'})

    def get(self, platform, config, path):
        if platform == 'discord':
            if path == 'users/@me':
                return {'id': self.bot}
            return {'id': self.dest, 'type': self.kind, 'recipients': [{'id': m} for m in self.members]}
        if path.endswith('/whoami'):
            return {'user_id': self.bot}
        if path.endswith('/joined_members'):
            return {'joined': {m: {} for m in self.members}}
        if path.endswith('/state/m.room.encryption/'):
            return {'algorithm': 'm.megolm.v1.aes-sha2'} if self.encrypted else None
        raise AssertionError(path)

    def send(self, platform, config, destination, text):
        self.calls.append((platform, destination, text))
        return self.answer

    def wire(self, monkeypatch):
        cs, hc = modules()
        monkeypatch.setattr(hc, '_state', self.state)
        monkeypatch.setattr(hc, '_get', self.get)
        monkeypatch.setattr(hc, '_outbound', self.send)
        monkeypatch.setattr(hc, '_profile', lambda data: data.parent.name)
        return cs, hc


@pytest.mark.parametrize('platform', ['discord', 'matrix'])
def test_controls_choose_work_confirm_revoke_and_scheduled_brief(data_dir, monkeypatch, platform):
    assert importlib.util.find_spec('ruby.work_channel_setup') is not None, 'Controls journey missing'
    h = Hermes(platform)
    cs, hc = h.wire(monkeypatch)
    setup(data_dir)
    monkeypatch.setattr(cs, 'platforms', lambda data: [platform])
    status = cs.command(data_dir, {'op': 'status'}, now=MORNING)
    option, = status['options']
    assert option['work_enabled'] is False
    assert 'employer' in option['disclosure'] and platform in option['disclosure']
    cs.command(data_dir, {'op': 'select', 'choice': option['choice']}, now=MORNING)
    option, = cs.command(data_dir, {'op': 'status'}, now=MORNING)['options']
    from ruby.provider_runtime import RuntimeHost
    host = RuntimeHost(inventory=lambda: {}, full_text=lambda: cs.route(data_dir))
    row, model = brief(data_dir, {'todoist': [PERSONAL, WORK]}, [rdoc('brief', [('todoist:1', 'The library card renewal is due today.')])], TG(), host)
    assert row['outcome'] == 'sent' and 'staffing' not in str(h.calls) + model.rhythm_user()
    with pytest.raises(ValueError, match='confirmation'):
        cs.command(data_dir, {'op': 'work_on', 'choice': option['choice'], 'confirmation': 'no'}, now=MORNING)
    cs.command(data_dir, {'op': 'work_on', 'choice': option['choice'], 'confirmation': option['confirmation']}, now=MORNING)
    conn = store.open_store(data_dir)
    try:
        ch = cs.route(data_dir).read()
        assert wc.permission(conn, ch.identity)
        wc.deliver(cs.route(data_dir), 'Invented work line', conn=conn, ref='work1', now=MORNING,
                   policy=TextPolicy(work=True), gate=lambda: None)
        assert h.calls[-1][2] == 'Invented work line'
        cs.command(data_dir, {'op': 'work_off'}, now=MORNING)
        assert wc.permission(conn, ch.identity) is None
    finally:
        conn.close()


@pytest.mark.parametrize('platform', ['discord', 'matrix'])
@pytest.mark.parametrize('change', ['third_member', 'destination', 'group', 'unknown', 'encrypted'])
def test_host_membership_and_unknown_never_retried(data_dir, monkeypatch, platform, change):
    assert importlib.util.find_spec('ruby.hermes_channels') is not None, 'Hermes route missing'
    h = Hermes(platform)
    cs, hc = h.wire(monkeypatch)
    setup(data_dir)
    route = hc.route(data_dir, platform)
    assert route.read() is not None
    conn = store.open_store(data_dir)
    try:
        ch = route.read()
        wc.change(conn, ch, enabled=True, confirmation=wc.preview(conn, ch)['confirmation'], now=MORNING)
        if change == 'third_member':
            h.members.append('11111' if platform == 'discord' else '@third:example.invalid')
        elif change == 'destination':
            h.dest += '1'
        elif change == 'group':
            h.kind = 3
            if platform == 'matrix': h.members.append('@group:example.invalid')
        elif change == 'unknown':
            h.answer = {'error': 'unknown'}
        else:
            h.encrypted = True
            if platform == 'discord': h.kind = 3
        result = wc.deliver(route, 'Invented work line', conn=conn, ref='once', now=MORNING,
                            policy=TextPolicy(work=True), gate=lambda: None)
        if change == 'unknown':
            assert result.state == 'unconfirmed' and len(h.calls) == 1
            wc.deliver(route, 'Invented work line', conn=conn, ref='once', now=MORNING,
                       policy=TextPolicy(work=True), gate=lambda: None)
            assert len(h.calls) == 1
        else:
            assert result.state == 'held' and h.calls == []
    finally:
        conn.close()

@pytest.mark.parametrize('platform', ['discord', 'matrix'])
def test_controls_permission_carries_work_through_real_scheduled_entry(data_dir, monkeypatch, platform):
    h = Hermes(platform)
    cs, hc = h.wire(monkeypatch)
    setup(data_dir)
    monkeypatch.setattr(cs, 'platforms', lambda data: [platform])
    option, = cs.command(data_dir, {'op': 'status'}, now=MORNING)['options']
    cs.command(data_dir, {'op': 'select', 'choice': option['choice']}, now=MORNING)
    option, = cs.command(data_dir, {'op': 'status'}, now=MORNING)['options']
    cs.command(data_dir, {'op': 'work_on', 'choice': option['choice'], 'confirmation': option['confirmation']}, now=MORNING)
    from ruby import hermes_host, tick, router
    from judge_helpers import collectors, ROUTER_CFG
    from rhythm_helpers import Routed
    from router_helpers import FakeClock
    import types
    monkeypatch.setattr(hermes_host, 'verify_profile', lambda home: data_dir.parent.name)
    monkeypatch.setattr(hermes_host, '_hermes', lambda: (None, None, types.SimpleNamespace()))
    monkeypatch.setattr(hermes_host, '_inventory', lambda home: {})
    real_tick = tick.run
    clock = FakeClock()
    model = Routed(rhythm_docs=[rdoc('brief', [('todoist:1', 'The library card renewal is due today.'),
                                               ('todoist:2', 'The staffing sheet is due today.')])])
    r = router.Router(dict(ROUTER_CFG), transport=model, clock=clock.monotonic, sleep=clock.sleep)
    def fire(**kw):
        return real_tick(now=MORNING, collectors=collectors({'todoist': [PERSONAL, WORK]}), judge_router=r,
                         clock=clock.monotonic, transport=TG(), **kw)
    monkeypatch.setattr(tick, 'run', fire)
    assert hermes_host.main() == 0
    assert len(h.calls) == 1 and 'staffing sheet' in h.calls[0][2] and 'library card' in h.calls[0][2]


@pytest.mark.parametrize('platform', ['discord', 'matrix'])
def test_controls_off_needs_no_service_and_stale_choice_cannot_reenable(data_dir, monkeypatch, platform):
    h = Hermes(platform)
    cs, hc = h.wire(monkeypatch)
    setup(data_dir)
    monkeypatch.setattr(cs, 'platforms', lambda data: [platform])
    option, = cs.command(data_dir, {'op': 'status'}, now=MORNING)['options']
    cs.command(data_dir, {'op': 'work_on', 'choice': option['choice'], 'confirmation': option['confirmation']}, now=MORNING)
    monkeypatch.setattr(hc, '_get', lambda *a: (_ for _ in ()).throw(AssertionError('must not contact service')))
    assert cs.command(data_dir, {'op': 'work_off'}, now=MORNING) == {'disabled': True}
    h.wire(monkeypatch)
    with pytest.raises(ValueError, match='confirmation'):
        cs.command(data_dir, {'op': 'work_on', 'choice': option['choice'], 'confirmation': option['confirmation']}, now=MORNING)


def test_installed_hermes_outbound_called_once_without_a_second_bot(data_dir, monkeypatch):
    cs, hc = modules()
    import os
    monkeypatch.syspath_prepend(os.environ["HERMES_AGENT_DIR"])
    from gateway.outbound import send
    calls = []
    async def fake(platform, config, destination, text):
        calls.append((platform.value, config, destination, text))
        return {'success': True, 'message_id': 'receipt-2'}
    monkeypatch.setattr(send, '_send_to_platform', fake)
    cfg = SimpleNamespace(token='invented-only')
    assert hc._outbound('discord', cfg, '34567', 'Invented line')['message_id'] == 'receipt-2'
    assert calls == [('discord', cfg, '34567', 'Invented line')]


@pytest.mark.parametrize('platform', ['discord', 'matrix'])
def test_known_not_sent_is_not_called_confirmed_or_unknown(data_dir, monkeypatch, platform):
    h = Hermes(platform)
    cs, hc = h.wire(monkeypatch)
    setup(data_dir)
    h.answer = {'error': 'refused', 'nothing_sent': True}
    conn = store.open_store(data_dir)
    try:
        result = wc.deliver(hc.route(data_dir, platform), 'Invented personal line', conn=conn, ref='known-no',
                            now=MORNING, policy=TextPolicy(), gate=lambda: None)
        assert result.state == 'held' and result.reason == 'channel:not_sent' and len(h.calls) == 1
    finally:
        conn.close()

def test_permission_applies_to_wider_work_mail_in_the_real_brief(data_dir, monkeypatch):
    from test_mail_wider import message, NOTE
    h = Hermes('discord')
    cs, hc = h.wire(monkeypatch)
    setup(data_dir)
    monkeypatch.setattr(cs, 'platforms', lambda data: ['discord'])
    option, = cs.command(data_dir, {'op': 'status'}, now=MORNING)['options']
    cs.command(data_dir, {'op': 'select', 'choice': option['choice']}, now=MORNING)
    option, = cs.command(data_dir, {'op': 'status'}, now=MORNING)['options']
    cs.command(data_dir, {'op': 'work_on', 'choice': option['choice'], 'confirmation': option['confirmation']}, now=MORNING)
    from ruby.provider_runtime import RuntimeHost
    host = RuntimeHost(inventory=lambda: {}, full_text=lambda: cs.route(data_dir))
    record = message(lane='work', pointer_only=True)
    row, model = brief(data_dir, {'todoist': [PERSONAL], 'mail': [record]},
                       [rdoc('brief', [('todoist:1', 'The library card renewal is due today.'), ('mail:200', NOTE)])], TG(), host)
    assert row['outcome'] == 'sent', row
    assert len(h.calls) == 1 and 'bill' in h.calls[0][2] and 'evil' not in h.calls[0][2]

# The alert and full-text choices must remain independently visible and usable.
from test_work_scheduled import native


def test_saved_full_text_choice_keeps_a_separately_chosen_alert(data_dir, monkeypatch, native):
    from test_work_scheduled import _native_on
    from ruby.provider_runtime import RuntimeHost, resolve
    h = Hermes('discord')
    cs, hc = h.wire(monkeypatch)
    setup(data_dir)
    monkeypatch.setattr(cs, 'platforms', lambda data: ['discord'])
    option, = cs.command(data_dir, {'op': 'status'}, now=MORNING)['options']
    cs.command(data_dir, {'op': 'select', 'choice': option['choice']}, now=MORNING)
    _native_on(data_dir, native)
    rt = resolve(data_dir, RuntimeHost(inventory=lambda: {}, full_text=lambda: cs.route(data_dir)))
    assert rt.channel_route is native.answer and rt.text_route is not None
    assert rt.channel_reason('rhythm') is None


def test_status_does_not_claim_legacy_messages_while_only_alerts_are_chosen(data_dir, monkeypatch, native):
    from test_work_scheduled import _native_on
    cs, hc = modules()
    setup(data_dir)
    _native_on(data_dir, native)
    monkeypatch.setattr(cs, 'platforms', lambda data: [])
    view = cs.command(data_dir, {'op': 'status'}, now=MORNING)
    assert view['personal'] is None and view['work'] is None

def test_selection_also_holds_older_ruby_and_removed_hold_never_falls_back(data_dir, monkeypatch):
    h = Hermes('discord')
    cs, hc = h.wire(monkeypatch)
    setup(data_dir)
    monkeypatch.setattr(cs, 'platforms', lambda data: ['discord'])
    option, = cs.command(data_dir, {'op': 'status'}, now=MORNING)['options']
    cs.command(data_dir, {'op': 'select', 'choice': option['choice']}, now=MORNING)
    marker = data_dir / 'messages-disconnected'
    assert marker.is_file(), 'older Ruby must not resume the previous destination on rollback'
    assert cs.route(data_dir) is not None
    marker.unlink()  # an older resume operation must not revive the saved newer route
    assert cs.route(data_dir) is None

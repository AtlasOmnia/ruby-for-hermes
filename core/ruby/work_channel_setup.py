"""Owner-facing channel selection and exact-destination work permission.

One lazy selection row; no store migration, token, model or retry. A disconnected or
unverifiable selection is a hold, not a request to resume the previous channel.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
from dataclasses import asdict, replace
from pathlib import Path

from . import store, work_channels as wc
from .channel_contract import ChannelIdentity

CONTRACT = 'ruby-work-channels/v1'
TABLE = 'ruby_text_channel_selection'


@contextlib.contextmanager
def _conn(data, *, write=False):
    conn = store.open_store(Path(data)) if write else store.open_existing(Path(data))
    try:
        yield conn
    finally:
        if conn is not None:
            conn.close()


def _selection(conn):
    if conn is None or conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (TABLE,)).fetchone() is None:
        return None
    row = conn.execute('SELECT identity, revision FROM ruby_text_channel_selection WHERE singleton=1').fetchone()
    if row is None:
        return None
    return (ChannelIdentity(**json.loads(row[0])) if row[0] is not None else None, row[1])


def selection(data):
    with _conn(data) as conn:
        return _selection(conn)


def present(data):
    return selection(data) is not None


def platforms(data):
    return ['telegram', 'discord', 'matrix']


def _route(data, platform, conn=None):
    if platform == 'telegram':
        from . import paths, sender
        creds = sender.load_credentials(paths.profile_home(Path(data)))
        return wc.telegram_route(data, creds, conn=conn, require_permission=False)
    from . import hermes_channels
    return hermes_channels.route(data, platform)


def _choice(ch, revision):
    return hashlib.sha256(json.dumps([wc.identity_key(ch.identity), revision, CONTRACT]).encode()).hexdigest()


def _stamp(saved):
    identity, revision = saved
    return ("ruby-full-text:" + hashlib.sha256((wc.identity_key(identity) + ":" + str(revision)).encode()).hexdigest() + "\n").encode()


def owns_hold(data, saved=None):
    from .missions import permissions
    saved = selection(data) if saved is None else saved
    if saved is None or saved[0] is None:
        return False
    try:
        return permissions.read_private_file(Path(data, 'messages-disconnected'), limit=128) == _stamp(saved)
    except (OSError, permissions.UnsafeStorage):
        return False


def route(data):
    from . import provider_setup, host_relay
    if "messages" in provider_setup.load(data) or host_relay.present(data):
        return None
    saved = selection(data)
    if saved is None or saved[0] is None:
        return None
    if not owns_hold(data, saved) and not (os.path.lexists(Path(data, 'messages-disconnected'))
                                         and provider_setup.native_file_present(data)):
        return None
    identity, revision = saved
    candidate = _route(data, identity.platform)
    if candidate is None or candidate.channel.identity != identity:
        return None

    def current():
        if ("messages" in provider_setup.load(data) or host_relay.present(data) or selection(data) != saved
                or not (owns_hold(data, saved) or (os.path.lexists(Path(data, 'messages-disconnected'))
                                                   and provider_setup.native_file_present(data)))):
            return None
        return candidate.read()

    return replace(candidate, current=current)


def _view(data, conn):
    saved = _selection(conn)
    revision = saved[1] if saved else 0
    options, unavailable = [], []
    for platform in platforms(data):
        try:
            candidate = _route(data, platform, conn)
            ch = candidate.read() if candidate else None
            if ch is None:
                raise ValueError('channel:not_current')
            pv = wc.preview(conn, ch)
            options.append({'platform': platform, 'destination': ch.identity.destination,
                            'choice': _choice(ch, revision), 'work_enabled': pv['enabled'],
                            'confirmation': pv['confirmation'], 'disclosure': pv['disclosure'],
                            'replies': ch.capabilities.verified_replies})
        except Exception as exc:
            code = str(exc) if isinstance(exc, ValueError) and str(exc).startswith('channel:') else 'channel:unavailable'
            unavailable.append({'platform': platform, 'reason': code})
    chosen = saved[0] if saved else None
    current = next((o for o in options if chosen and o['platform'] == chosen.platform
                    and o['choice'] == _choice_for_identity(chosen, revision)), None)
    if chosen is not None:
        from . import provider_setup
        if not (owns_hold(data, saved) or (os.path.lexists(Path(data, 'messages-disconnected'))
                                          and provider_setup.native_file_present(data))):
            current = None
        personal = {'platform': chosen.platform, 'destination': chosen.destination, 'current': current is not None}
        work = personal if current and current['work_enabled'] else None
    elif saved:
        personal, work = None, None
    else:
        # A saved alert/provider choice or disconnect holds the legacy text path.
        from . import paths, sender, provider_setup
        try:
            if (provider_setup.native_present(data) or 'messages' in provider_setup.load(data)
                    or Path(data, 'messages-disconnected').exists()):
                raise sender.CredentialsError('held')
            creds = sender.load_credentials(paths.profile_home(Path(data)))
            personal = {'platform': creds.channel, 'destination': creds.chat_id, 'current': True}
            tg = next((o for o in options if o['platform'] == 'telegram'), None)
            work = personal if creds.channel == 'imessage' or tg and tg['work_enabled'] else None
        except (sender.CredentialsError, OSError):
            personal, work = None, None
    return {'contract': CONTRACT, 'revision': revision, 'personal': personal, 'work': work,
            'options': options, 'unavailable': unavailable, 'held': bool(saved and current is None)}


def _choice_for_identity(identity, revision):
    return hashlib.sha256(json.dumps([wc.identity_key(identity), revision, CONTRACT]).encode()).hexdigest()


def _saved_view(data, conn):
    """What is saved, from this computer only: no service, membership or chat is contacted (the page reads this when
    it opens; ``status`` with its fresh reads runs only when the person presses Check my channels). ``options`` stays
    empty, so nothing can be chosen from this view."""
    from . import provider_setup
    saved = _selection(conn)
    revision = saved[1] if saved else 0
    chosen = saved[0] if saved else None
    if chosen is not None:
        here = owns_hold(data, saved) or (os.path.lexists(Path(data, 'messages-disconnected'))
                                          and provider_setup.native_file_present(data))
        personal = {'platform': chosen.platform, 'destination': chosen.destination, 'current': here}
        work = personal if here and wc.permission(conn, chosen) is not None else None
    elif saved:
        personal, work = None, None
    else:
        from . import paths, sender
        try:
            if (provider_setup.native_present(data) or 'messages' in provider_setup.load(data)
                    or Path(data, 'messages-disconnected').exists()):
                raise sender.CredentialsError('held')
            creds = sender.load_credentials(paths.profile_home(Path(data)))
            personal = {'platform': creds.channel, 'destination': creds.chat_id, 'current': True}
            tg = wc.telegram_identity(data, creds) if creds.channel == 'telegram' else None
            work = personal if creds.channel == 'imessage' or (tg is not None and wc.permission(conn, tg)) else None
        except (sender.CredentialsError, OSError):
            personal, work = None, None
    return {'contract': CONTRACT, 'revision': revision, 'personal': personal, 'work': work,
            'options': [], 'unavailable': [], 'held': bool(chosen is not None and not personal['current']),
            'checked': False}


def command(data, req, *, now):
    if not isinstance(req, dict):
        raise ValueError('channel:invalid_request')
    op = req.get('op')
    keys = {'saved': {'op'}, 'status': {'op'}, 'select': {'op', 'choice'},
            'work_on': {'op', 'choice', 'confirmation'}, 'work_off': {'op'}, 'disconnect': {'op'}}
    if op not in keys or set(req) != keys[op]:
        raise ValueError('channel:invalid_request')
    with _conn(data, write=op not in ('status', 'saved')) as conn:
        if op == 'saved':
            return _saved_view(data, conn)
        if op == 'status':
            return {**_view(data, conn), 'checked': True}
        if op in ('select', 'work_on'):
            # Fresh membership and config at both review and save. Browser sends an opaque
            # choice, never an identity, token, capability flag or destination.
            view = _view(data, conn)
            option = next((o for o in view['options'] if o['choice'] == req['choice']), None)
            if option is None:
                raise ValueError('channel:choice_changed')
            candidate = _route(data, option['platform'], conn)
            ch = candidate.read() if candidate else None
            if ch is None or _choice(ch, view['revision']) != req['choice']:
                raise ValueError('channel:choice_changed')
            if op == 'work_on':
                wc.change(conn, ch, enabled=True, now=now, confirmation=req['confirmation'])
            else:
                from . import provider_setup, host_relay
                if 'messages' in provider_setup.load(data) or host_relay.present(data):
                    raise ValueError('channel:disconnect_other_messages_first')
                conn.execute('BEGIN IMMEDIATE')
                try:
                    saved = _selection(conn)
                    revision = saved[1] if saved else 0
                    if _choice(ch, revision) != req['choice']:
                        raise ValueError('channel:choice_changed')
                    # Existing Ruby versions understand this hold even though they do
                    # not understand our side table. Write first: a crash is a hold,
                    # never a rollback to the previous destination.
                    provider_setup._write_bytes(data, 'messages-disconnected', _stamp((ch.identity, revision + 1)))
                    _save(conn, ch.identity, revision + 1)
                    wc.change(conn, ch, enabled=False, now=now)
                    conn.commit()
                except Exception:
                    conn.rollback()
                    raise
        elif op == 'work_off':
            # One step, no network or live-membership dependency. Revoke ALL grants:
            # a switched destination cannot leave an older enabled channel behind.
            if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (wc.TABLE,)).fetchone():
                conn.execute('UPDATE ruby_work_channel_permissions SET enabled=0, revision=revision+1')
                conn.commit()
            return {'disabled': True}
        else:
            conn.execute('BEGIN IMMEDIATE')
            try:
                saved = _selection(conn)
                from . import provider_setup
                provider_setup._write_bytes(data, 'messages-disconnected', b'held\n')
                _save(conn, None, (saved[1] if saved else 0) + 1)
                if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (wc.TABLE,)).fetchone():
                    conn.execute('UPDATE ruby_work_channel_permissions SET enabled=0, revision=revision+1')
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            return {'disconnected': True}
        return {'saved': True}


def _save(conn, identity, revision):
    conn.execute('CREATE TABLE IF NOT EXISTS ruby_text_channel_selection '
                 '(singleton INTEGER PRIMARY KEY CHECK(singleton=1), identity TEXT, revision INTEGER NOT NULL)')
    conn.execute('INSERT INTO ruby_text_channel_selection VALUES (1,?,?) ON CONFLICT(singleton) '
                 'DO UPDATE SET identity=excluded.identity, revision=excluded.revision',
                 (wc.identity_key(identity) if identity is not None else None, revision))

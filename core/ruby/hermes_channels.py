"""Scheduled private text through the installed Hermes outbound senders.

No bot or credential store belongs to Ruby. Only the profile's enabled home destination
is offered. Membership is fetched from the service, not a directory label or m.direct.
Encrypted Matrix is refused here: the installed adapter can retry after an ambiguous
E2EE error. Ruby cannot promise at-most-once delivery on that path.
"""
from __future__ import annotations

import asyncio
import contextlib
import copy
import io
import json
import logging
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from types import SimpleNamespace

from . import work_channels as wc
from .channel_contract import Channel, ChannelCapabilities, ChannelIdentity

PLATFORMS = ('discord', 'matrix')


def _profile(data):
    from .hermes_host import verify_profile
    from . import paths
    return verify_profile(paths.profile_home(Path(data)))


@contextlib.contextmanager
def _quiet():
    # Host imports / exception logs may contain URLs or platform IDs. Never put them
    # in cron output, Controls replies or Ruby's own logs.
    previous = logging.root.manager.disable
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        logging.disable(logging.CRITICAL)
        try:
            yield
        finally:
            logging.disable(previous)


def _state(platform):
    with _quiet():
        from gateway.config import Platform, load_gateway_config
        from agent.secret_scope import get_secret
        cfg = copy.copy(load_gateway_config(strict=True).platforms.get(Platform(platform)))
        if cfg is None or not cfg.enabled or cfg.home_channel is None:
            raise ValueError('channel:not_connected')
        cfg.extra = dict(cfg.extra)
        if platform == 'discord':
            cfg.token = cfg.token or get_secret('DISCORD_BOT_TOKEN', '')
        else:
            cfg.token = cfg.token or get_secret('MATRIX_ACCESS_TOKEN', '')
            cfg.extra['homeserver'] = cfg.extra.get('homeserver') or get_secret('MATRIX_HOMESERVER', '')
        if not cfg.token:
            raise ValueError('channel:no_credential')
        return cfg


USER_AGENT = 'Ruby-Channels/0.1 (private channel identity check)'


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError('channel:redirect_refused')


def _get(platform, config, path):
    if platform == 'discord':
        base, auth = 'https://discord.com/api/v10', 'Bot ' + config.token
    else:
        base = str(config.extra.get('homeserver', '')).rstrip('/')
        parts = urllib.parse.urlsplit(base)
        if parts.scheme != 'https' or not parts.hostname or parts.username or parts.password or parts.query or parts.fragment:
            raise ValueError('channel:homeserver_invalid')
        auth = 'Bearer ' + config.token
    req = urllib.request.Request(base + '/' + path.lstrip('/'),
                                 headers={'Authorization': auth, 'Accept': 'application/json', 'User-Agent': USER_AGENT})
    try:
        with urllib.request.build_opener(_NoRedirect).open(req, timeout=10) as response:
            body = response.read(65537)
    except urllib.error.HTTPError as exc:
        # Only Matrix's positive M_NOT_FOUND proves absence of encryption state.
        if platform == 'matrix' and path.endswith('/state/m.room.encryption/') and exc.code == 404:
            doc = json.loads(exc.read(65537))
            if doc.get('errcode') == 'M_NOT_FOUND':
                return None
        raise ValueError('channel:membership_unavailable') from None
    if len(body) > 65536:
        raise ValueError('channel:membership_too_large')
    result = json.loads(body)
    if not isinstance(result, dict):
        raise ValueError('channel:membership_invalid')
    return result


def _observe(data, platform):
    if platform not in PLATFORMS:
        raise ValueError('channel:unsupported')
    profile = _profile(data)
    cfg = _state(platform)
    dest = str(cfg.home_channel.chat_id)
    if getattr(cfg.home_channel, 'thread_id', None):
        raise ValueError('channel:thread_refused')
    if platform == 'discord':
        if not dest.isascii() or not dest.isdigit():
            raise ValueError('channel:destination_invalid')
        bot = _get(platform, cfg, 'users/@me').get('id')
        room = _get(platform, cfg, 'channels/' + dest)
        recipients = room.get('recipients')
        if (room.get('id') != dest or type(room.get('type')) is not int or room['type'] != 1
                or not isinstance(recipients, list) or len(recipients) != 1
                or not isinstance(recipients[0], dict) or not isinstance(recipients[0].get('id'), str)
                or recipients[0].get('bot') is True):
            raise ValueError('channel:not_private')
        owner = recipients[0]['id']
        scope = None
    else:
        if not dest.startswith('!') or ':' not in dest:
            raise ValueError('channel:destination_invalid')
        bot = _get(platform, cfg, '_matrix/client/v3/account/whoami').get('user_id')
        prefix = '_matrix/client/v3/rooms/' + urllib.parse.quote(dest, safe='')
        members = _get(platform, cfg, prefix + '/joined_members').get('joined')
        if not isinstance(members, dict) or len(members) != 2 or bot not in members:
            raise ValueError('channel:not_private')
        owner, = (m for m in members if m != bot)
        encryption = _get(platform, cfg, prefix + '/state/m.room.encryption/')
        if encryption is not None or cfg.extra.get('e2ee_mode') != 'off':
            raise ValueError('channel:matrix_encrypted_path_unqualified')
        scope = cfg.extra['homeserver'].rstrip('/')
    if not isinstance(bot, str) or bot == owner:
        raise ValueError('channel:account_unverified')
    identity = ChannelIdentity(platform, profile=profile, account=bot, owner=owner, destination=dest, scope=scope)
    caps = ChannelCapabilities(private_chat=True, fixed_destination=True, confirmed_destination=True,
                               full_text=True, delivery_outcome=True)
    return Channel(identity, caps, current=True), cfg


def _outbound(platform, config, destination, text):
    # Hermes owns sending and credentials. No Ruby HTTP POST, bot, retry or fallback.
    with _quiet():
        from gateway.config import Platform
        from gateway.outbound.send import _send_to_platform
        return asyncio.run(_send_to_platform(Platform(platform), config, destination, text))


def _never_sent(answer) -> bool:
    """Hermes' own reading of a failed send (``gateway.platforms._shared.delivery_state``): True only for NONE."""
    try:
        with _quiet():
            from gateway.platforms._shared import NONE, delivery_state
        return delivery_state(answer) == NONE
    except Exception:  # noqa: BLE001 — unreadable: may have landed
        return False


def route(data, platform):
    ch, cfg = _observe(data, platform)
    latest = [cfg]

    def current():
        fresh, cfg = _observe(data, platform)
        latest[0] = cfg
        return fresh

    def send(identity, text, ref):
        cfg = latest[0]  # from the fresh proof, before deliver() re-reads permission
        if identity != ch.identity:
            return SimpleNamespace(success=False)
        answer = _outbound(platform, cfg, identity.destination, text)
        if not isinstance(answer, dict):
            return SimpleNamespace(success=False)
        ok = answer.get('success') is True and not answer.get('error')
        # Known not sent only when Hermes itself proves nothing reached the chat (its delivery state NONE). A long
        # message Hermes split into pieces that failed after a piece landed is PARTIAL: unknown, never "not sent".
        return SimpleNamespace(success=ok, message_id=answer.get('message_id'), chat_id=identity.destination,
                               nothing_sent=not ok and (answer.get('nothing_sent') is True or _never_sent(answer)))

    return wc.MinimumRoute(ch, current=current, send=send,
                           ledger_path=Path(data).absolute() / 'channels' / 'ledger.sqlite3')

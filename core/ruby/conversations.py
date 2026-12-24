"""Controls' conversation choices. Reads settings and Ruby's count summaries, never a Hermes session store."""
from __future__ import annotations

import hashlib
import json
import os
import stat
from pathlib import Path

from . import controls, scanner, win_io

MAX_BYTES = 65536


class ChoiceError(ValueError):
    pass


def _read(data: Path):
    try:
        fd = win_io.open_file(data / scanner.FILE_NAME, os.O_RDONLY)
    except FileNotFoundError:
        return None, None, 'absent'
    except OSError as exc:
        raise ChoiceError('scan_unreadable') from exc
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
            raise ChoiceError('unsafe_path')
        raw = os.read(fd, MAX_BYTES + 1)
    finally:
        os.close(fd)
    if len(raw) > MAX_BYTES:
        raise ChoiceError('scan_unreadable')
    try:
        doc = scanner.decode_doc(raw.decode('utf-8'))
        cfg = scanner.parse_config(doc)
    except (UnicodeError, ValueError, OSError) as exc:
        raise ChoiceError('scan_invalid') from exc
    return doc, cfg, hashlib.sha256(raw).hexdigest()


def _profiles(doc, cfg):
    chosen = cfg.get(scanner.CONVERSATIONS, {}).get('profiles', {})
    entries = {s['profile']: s for s in doc.get('stores', [])}
    out = []
    for role, name in zip(scanner.PROFILES, scanner.effective_profiles(cfg.get(scanner.PROFILE_NAMES_KEY))):
        entry = entries.get(name, {})
        out.append({'name': name, 'lane': entry.get('lane', scanner.DEFAULT_LANES[role]),
                    'enabled': entry.get('enabled', True) and chosen.get(name, True),
                    'available': entry.get('enabled', True)})
    for entry in doc.get('extra_stores', []):
        out.append({'name': entry['profile'], 'lane': entry['lane'],
                    'enabled': entry.get('enabled', True) and chosen.get(entry['profile'], True),
                    'available': entry.get('enabled', True)})
    return out


def view(data: Path, summaries=None) -> dict:
    doc, cfg, revision = _read(data)
    if doc is None:
        return {'configured': False, 'revision': revision}
    choice = scanner.conversation_choice(doc.get(scanner.CONVERSATIONS, {}))
    profiles = _profiles(doc, cfg)
    apps = set(cfg['sources']) | set(choice['apps'])
    for entry in doc.get('extra_stores', []):
        apps.update(entry.get('sources', []))
    summaries = summaries if isinstance(summaries, dict) else {}
    counts = {}
    observed = False
    for profile in profiles:
        summary = summaries.get(profile['name'], {})
        if not isinstance(summary, dict):
            continue
        seen = summary.get('conversation_apps', [])
        if isinstance(seen, list):
            apps.update(x for x in seen if isinstance(x, str) and scanner.APP_RE.fullmatch(x))
        skips = summary.get('conversation_skips')
        if isinstance(skips, dict):
            observed = True
            counts[profile['name']] = {k: v for k, v in skips.items() if k in scanner.CONVERSATION_REASONS
                                       and type(v) is int and 0 <= v <= 10_000_000}
    allowed = set(cfg['sources'])
    for entry in doc.get('extra_stores', []):
        allowed.update(entry.get('sources', []))
    return {'configured': True, 'revision': revision, 'enabled': cfg['enabled'], 'choice': choice,
            'profiles': profiles, 'apps': [{'name': a, 'enabled': choice['apps'].get(a, True)
                                           and (choice['mode'] == 'direct' or a in allowed)}
                                          for a in sorted(apps) if scanner.APP_RE.fullmatch(a)
                                          and a not in scanner.AUTOMATED_SOURCES],
            'counts_available': observed, 'skipped': counts}


def save(data: Path, payload: dict) -> dict:
    if set(payload) != {'revision', 'choice'} or not isinstance(payload['revision'], str):
        raise ChoiceError('invalid:field')
    try:
        choice = scanner.conversation_choice(payload['choice'])
    except scanner.ConfigError as exc:
        raise ChoiceError('invalid:choice') from exc
    with controls._Locked(controls._cdir(data, create=True)):
        doc, cfg, revision = _read(data)
        if revision != payload['revision']:
            raise ChoiceError('stale_revision')
        if doc is None:
            raise ChoiceError('scan_not_configured')
        profiles = {p['name']: p for p in _profiles(doc, cfg)}
        if any(p not in profiles or (on and not profiles[p]['available']) for p, on in choice['profiles'].items()):
            raise ChoiceError('invalid:profile')
        proposed = {**doc, scanner.CONVERSATIONS: choice}
        try:
            scanner.parse_config(proposed)
        except scanner.ConfigError as exc:
            raise ChoiceError('invalid:choice') from exc
        controls._atomic_write(data, scanner.FILE_NAME, proposed)
    return {'saved': True}


def install_default(data: Path, root: Path) -> bool:
    """Called only for a genuinely new install. Existing settings, including an empty file, are never replaced."""
    path = data / scanner.FILE_NAME
    if os.path.lexists(path):
        return False
    controls._atomic_write(data, scanner.FILE_NAME,
                           {'schema': scanner.SCHEMA, 'hermes_root': str(root), 'conversations': {'mode': 'direct'}})
    return True

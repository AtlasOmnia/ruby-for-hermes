"""Shared source-scoped collector settings writer. No defaults are written.

``revision(data)`` identifies the exact saved bytes (including an absent file).
``update(data, source, changes, expected_revision=...)`` changes only the named
keys in that source. Notes callers may use ``notes`` or ``notes.<kind>``.
``also`` names more ``notes`` / ``notes.<kind>`` keys for the same single write (the
notes switch, review revA1 F1). ``declare`` is a confirmed firewall declaration
(review revA1 F3): only the one Ruby offered for the source being saved.
All settings writers must use the existing workspace settings lock.
"""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path

from .collectors import config
from . import provider_setup
from .missions import permissions


class SetupError(ValueError):
    pass


def _read(data):
    provider_setup._check_workspace(Path(data))
    raw = permissions.read_private_file(config.path(Path(data)), limit=config.MAX_SETTINGS)
    doc = {} if raw is None else config.decode(raw)
    config.parse(doc)
    return raw, doc


def _revision(raw):
    return hashlib.sha256(b'absent' if raw is None else b'present\0' + raw).hexdigest()


def revision(data):
    """No write, creation, default application or network access."""
    try:
        return _revision(_read(data)[0])
    except (OSError, RuntimeError, permissions.UnsafeStorage) as exc:
        raise SetupError('Collector settings are unsafe or unreadable.') from exc


def _declarable(exc, doc, parts):
    """The one firewall declaration a strict firewall's refusal can be lifted with, or None.

    Offered only when the refusal is exactly one ``unknown_provenance``: the source being saved is not declared. It is
    declared as the environment the block already names. Any other refusal, an invalid block or a refusal of another
    source offers nothing."""
    cause, block = exc.__cause__, doc.get('firewall')
    name = config.NOTES_KINDS.get(parts[1], f'notes_{parts[1]}') if len(parts) == 2 else parts[0]
    env = block.get('environment') if isinstance(block, dict) else None
    if getattr(cause, 'code', None) != 'firewall_refused' or not isinstance(env, str):
        return None
    if str(cause).split(': ', 1)[-1].split(', ') != [f'{name}=unknown_provenance']:
        return None
    # Offer it only if the same checks accept a copy with it (review revA3 P2): a harness seam, such as a weather
    # test address, can never be declared production, so no declaration is offered for it.
    trial = copy.deepcopy(doc)
    try:
        trial['firewall'].setdefault('sources', {})[name] = env
        config.parse(trial)
    except (config.ConfigError, AttributeError, TypeError):
        return None
    return {'source': name, 'environment': env}


def _offer_words(offer):
    return (f'Not saved: the strict firewall in your settings does not declare {offer["source"]}. To read it as '
            f'{offer["environment"]} data, confirm the declaration Ruby Controls shows; it is saved together with this setting.')


def _paths(source, also):
    out = []
    for path, changes in [(source, None), *(also or {}).items()]:
        parts = path.split('.') if isinstance(path, str) else []
        if (not parts or parts[0] not in (*config.SOURCES, 'notes') or len(parts) > 2
                or (len(parts) == 2 and (parts[0] != 'notes' or not (parts[1] in config.NOTES_KINDS or (
                    path != source and config.NOTES_KIND_RE.fullmatch(parts[1])))))
                or (path != source and parts[0] != 'notes')):
            raise SetupError('Choose one collector source and named settings.')
        if changes is not None and (not isinstance(changes, dict) or not changes
                                    or not all(isinstance(k, str) for k in changes)):
            raise SetupError('Choose one collector source and named settings.')
        out.append(parts)
    return out


def _apply(out, parts, changes):
    section = out
    for part in parts:
        section = section.setdefault(part, {})
        if not isinstance(section, dict):
            raise SetupError('Collector source must be an object.')
    section.update(copy.deepcopy(changes))


def update(data, source, changes, *, expected_revision, also=None, declare=None):
    """Atomically save named source keys; stale drafts and unsafe files refuse.

    Unknown keys outside the source and unnamed keys inside it retain their JSON
    values exactly. Formatting may change. A revision is required, even on first save.
    Returns the new revision after reading back the exact saved bytes.
    """
    if not isinstance(changes, dict) or not changes or not all(isinstance(k, str) for k in changes):
        raise SetupError('Choose one collector source and named settings.')
    every = _paths(source, also)
    parts = every[0]
    data = Path(data)
    try:
        with provider_setup._Locked(data):
            raw, doc = _read(data)
            if expected_revision != _revision(raw):
                raise SetupError('Collector settings changed. Review again.')
            out = copy.deepcopy(doc)
            _apply(out, parts, changes)
            for more, extra in zip(every[1:], (also or {}).values()):
                _apply(out, more, extra)
            try:
                config.parse(out)
                if declare is not None:
                    raise SetupError('Not saved: there is nothing to declare in the firewall for this setting.')
            except config.ConfigError as exc:
                offer = _declarable(exc, out, parts)
                if offer is None:
                    raise
                if declare is None:
                    refused = SetupError(_offer_words(offer))
                    refused.declare = offer
                    raise refused from exc
                if declare != offer:
                    raise SetupError('Not saved: that firewall declaration is not the one Ruby offered for this '
                                     'setting. Review again.') from exc
                out['firewall'].setdefault('sources', {})[offer['source']] = offer['environment']
                config.parse(out)                       # the same checks, now with the declaration
            body = (json.dumps(out, ensure_ascii=False, indent=2, allow_nan=False) + '\n').encode('utf-8')
            config.parse(config.decode(body))
            # Recheck the entry immediately before replacing it, under the shared lock.
            if _read(data)[0] != raw:
                raise SetupError('Collector settings changed. Review again.')
            provider_setup._write_bytes(data, config.FILE_NAME, body)
            saved, _ = _read(data)
            if saved != body:
                raise SetupError('Could not confirm saved collector settings.')
            return _revision(saved)
    except (OSError, RuntimeError, permissions.UnsafeStorage) as exc:
        raise SetupError('Collector settings are unsafe or unreadable.') from exc

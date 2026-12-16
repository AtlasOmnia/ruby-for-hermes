"""Profile-scoped setup choices. No credentials, tool dispatch, or implicit fallback.

The host supplies its already initialized registries and reviewed adapter metadata.
Registration is NOT permission. The executor must check the selected account,
recipient, costs, and content policy again at use time.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

_ROLES = {'tasks': {'read', 'edit', 'complete'}, 'model': {'chat', 'structured'},
          'messages': {'notify', 'feedback'}}
_BASE = {'tasks': 'read', 'model': 'chat', 'messages': 'notify'}
_LABEL = re.compile(r'[a-z0-9][a-z0-9_.-]{0,79}')
# privacy10: a model route's endpoint descriptor. Either the normalized URL Hermes is configured to dial
# (scheme://host[:port][/path], no user info, query or fragment) or ``hermes:<provider id>`` for Hermes' built-in
# endpoint of that provider. Never a credential. ``''`` means no endpoint is bound (other roles always).
ENDPOINT = re.compile(r'(hermes:[a-z0-9][a-z0-9_.:-]{0,79}|https?://[^\s/?#@]{1,253}(/[^\s?#@]{0,200})?)')
# Public read-only views (setup5): the rights each role may declare and the base right every adapter must carry.
ROLE_FEATURES = {role: frozenset(features) for role, features in _ROLES.items()}
BASE_FEATURE = dict(_BASE)


@dataclass(frozen=True)
class Adapter:
    role: str
    key: str  # stable reviewed alias; separate aliases for different accounts
    binding: str  # task tool, gateway platform or model route id; never a credential
    features: frozenset[str]
    location: str = ''
    endpoint: str = ''  # privacy10: model routes only, see ENDPOINT; part of equality, so consent binds it

    def __post_init__(self):
        if (self.role not in _ROLES or not _LABEL.fullmatch(self.key)
                or not isinstance(self.features, frozenset) or not self.features <= _ROLES[self.role]
                or _BASE[self.role] not in self.features or not self.binding
                or self.location not in (('local', 'cloud') if self.role == 'model' else ('',))
                or not isinstance(self.endpoint, str)
                or (self.endpoint and (self.role != 'model' or not ENDPOINT.fullmatch(self.endpoint)))):
            raise ValueError('invalid adapter declaration')


def discover(*, registry, gateway, model_routes, adapters):
    """Intersect an explicit integration catalog with one profile's current inventory.

    model_routes maps stable route id to reviewed processing location. Neither
    an endpoint name nor a loopback address proves that computation is local.
    Return no raw routing targets or account details, and select nothing.
    """
    tools = set(registry.get_all_tool_names()) if registry is not None else set()
    platforms = {p.value for p in gateway.get_connected_platforms()} if gateway is not None else set()
    out = {role: {} for role in _ROLES}
    seen = set()
    for adapter in adapters:
        role, key = adapter.role, adapter.key
        if (role, key) in seen:
            raise ValueError('ambiguous adapter alias')
        seen.add((role, key))
        if role == 'tasks':
            available = adapter.binding in tools
        elif role == 'messages':
            available = adapter.binding in platforms
        else:
            available = model_routes.get(adapter.binding) == adapter.location
        if available:
            out[role][key] = adapter
    return out


def preview(inventory, selected):
    """Compute setup UI rows. Missing saved selections must never auto-switch."""
    if not selected.keys() <= _ROLES.keys():
        raise ValueError('unknown role')
    rows = {}
    for role, base in _BASE.items():
        key = selected.get(role)
        if key is not None and (not isinstance(key, str) or not _LABEL.fullmatch(key)):
            raise ValueError('invalid choice')
        rows[role] = {
            'selected': key,
            'state': 'off' if key is None else 'selected' if key in inventory[role] else 'unavailable',
            'options': [{'key': a.key, 'features': sorted(a.features), 'location': a.location}
                        for _, a in sorted(inventory[role].items())],
        }
    return rows


def resolve(inventory, *, role, key, feature, cloud_consent=None):
    """Resolve a requested capability, not authority to execute it.

    Cloud consent is scoped to the exact trusted route descriptor, not a global
    toggle. Changing the route behind an alias requires another explicit choice.
    """
    adapter = inventory.get(role, {}).get(key)
    if adapter is None or feature not in adapter.features:
        raise ValueError('capability unavailable')
    if adapter.location == 'cloud' and (not isinstance(cloud_consent, Adapter) or cloud_consent != adapter):
        raise ValueError('confirm cloud processing')
    return adapter

from types import SimpleNamespace
import pytest
from ruby.provider_choices import Adapter, discover, preview, resolve


def catalog(tasks='plugin_tasks_list', platform='matrix', route='assistant', location='cloud'):
    return [Adapter('tasks', 'inbox', tasks, frozenset({'read'})),
            Adapter('messages', 'private', platform, frozenset({'notify'})),
            Adapter('model', 'preferred', route, frozenset({'chat'}), location)]


def inventory(items, platforms=('matrix',), tools=('plugin_tasks_list',), routes=None):
    registry = SimpleNamespace(get_all_tool_names=lambda: list(tools))
    gateway = SimpleNamespace(get_connected_platforms=lambda: [SimpleNamespace(value=x) for x in platforms])
    return discover(registry=registry, gateway=gateway, model_routes=routes or {'assistant': 'cloud'}, adapters=items)


def test_none_required():
    rows = preview(discover(registry=None, gateway=None, model_routes={}, adapters=catalog()), {})
    assert all(x['state'] == 'off' and x['options'] == [] for x in rows.values())


def test_alternate_stack_and_scope():
    stack = catalog()
    m = inventory(stack)
    assert resolve(m, role='tasks', key='inbox', feature='read') == stack[0]
    assert resolve(m, role='messages', key='private', feature='notify') == stack[1]
    for role, key, feature in [('tasks', 'inbox', 'edit'), ('messages', 'private', 'feedback'),
                               ('messages', 'private', 'approve'), ('model', 'preferred', 'chat')]:
        with pytest.raises(ValueError):
            resolve(m, role=role, key=key, feature=feature)
    assert resolve(m, role='model', key='preferred', feature='chat', cloud_consent=stack[2]) == stack[2]
    assert 'plugin_tasks_list' not in str(preview(m, {}))


def test_revoked_never_falls_back():
    m = inventory(catalog(), platforms=('telegram',), tools=('unreviewed_list_tasks',))
    rows = preview(m, {'messages': 'private', 'tasks': 'inbox'})
    assert rows['messages']['state'] == rows['tasks']['state'] == 'unavailable'
    assert not m['messages'] and not m['tasks']


def test_local_or_cloud_cannot_inherit_other_routes_consent():
    a = catalog(location='local')
    assert not inventory(a)['model']
    m = inventory(a, routes={'assistant':'local'})
    assert resolve(m, role='model', key='preferred', feature='chat') == a[2]
    with pytest.raises(ValueError, match='confirm cloud'):
        resolve(inventory(catalog()), role='model', key='preferred', feature='chat', cloud_consent=catalog(route='old')[2])


def test_alias_collision():
    with pytest.raises(ValueError, match='ambiguous'):
        inventory(catalog() + catalog())


def test_unknown_rights():
    with pytest.raises(ValueError):
        Adapter('messages', 'bad', 'x', frozenset({'notify', 'approve'}))

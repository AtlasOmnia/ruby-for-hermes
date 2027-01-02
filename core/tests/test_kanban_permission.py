from types import SimpleNamespace

import pytest

from ruby import hermes_host as host


@pytest.mark.parametrize("check", [None, False, lambda: False, lambda: 1 / 0])
def test_kanban_checks_again_before_dispatch(check):
    binding = "kanban_list"
    entry = SimpleNamespace(toolset="kanban", check_fn=lambda: True)
    calls = []
    registry = SimpleNamespace(get_entry=lambda name: entry, is_builtin=lambda item: True,
                               dispatch=lambda *args: calls.append(args) or {})
    assert host._exposed(registry, binding)
    read = host._reader(registry, "ruby")
    entry.check_fn = check
    assert not host._exposed(registry, binding)
    with pytest.raises(host.ToolRefused):
        read(binding, host.REVIEWED_TASKS[binding][0].arguments, account="ruby", timeout=1)
    assert not calls

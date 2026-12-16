"""Standalone processes must not silently revert to the operator's old providers."""
import pytest
from ruby import digest, dream, sender, paths
from test_runtime6 import H, World, T0

pytestmark = pytest.mark.skipif(H is None, reason="HERMES_AGENT_DIR gateway source not importable")


def test_saved_channel_holds_digest_and_legacy_dispatch(data_dir, tmp_path, monkeypatch):
    w = World(data_dir, tmp_path, mode='shadow')
    w.choose(tasks=None, model=None)
    def forbidden(*args, **kwargs):
        pytest.fail('legacy fallback')
    monkeypatch.setattr(sender, 'load_credentials', forbidden)
    assert digest.run(None, data_dir, T0, trigger='scheduled', transport=forbidden)['outcome'] == 'held'
    monkeypatch.setattr(sender, '_firewall_refusal', lambda data: None)
    monkeypatch.setattr(sender, '_service_stop_dir', lambda *a: None)
    result = sender.send_text(sender.Credentials('unused', '1'), 'test', forbidden, data=data_dir)
    assert (result.state, result.reason) == ('held', 'channel:binding_required')


def test_custom_model_holds_legacy_dream(data_dir, tmp_path, monkeypatch):
    w = World(data_dir, tmp_path, mode='shadow')
    w.choose(tasks=None, messages=None)
    monkeypatch.setattr(paths, 'data_dir', lambda: data_dir)
    monkeypatch.setattr(dream, '_run', lambda *a, **kw: pytest.fail('legacy model'))
    assert dream.run(now=T0)['outcome'] == 'held'

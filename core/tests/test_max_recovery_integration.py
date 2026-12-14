"""Recovery and campaign state share v24 without clearing either authority ledger."""
import pytest
from test_scan_recovery import env, subject, run, Ready, recovery_rows
from ruby import store, scan_tick
from test_scan_recovery import NOW

@pytest.mark.parametrize('held', [False, True])
def test_max_support_state_survives_recovery(env, monkeypatch, held):
    c, d = env
    assert c.execute('PRAGMA user_version').fetchone()[0] == 24
    schema = list(c.execute('SELECT name,sql FROM sqlite_master ORDER BY name'))
    c.execute("INSERT INTO support_state(key,value,at) VALUES ('integration-marker','{\"max\":true}',?)", (store.iso(NOW),))
    before = [tuple(r) for r in c.execute('SELECT * FROM support_state')]
    if held:
        (d / 'HOLD').write_text('on')
    mod = subject(monkeypatch)
    result = run(mod, env, Ready())
    assert result['outcome'] == ('refused' if held else 'ok')
    assert [tuple(r) for r in c.execute('SELECT * FROM support_state')] == before
    assert [tuple(r) for r in c.execute('SELECT name,sql FROM sqlite_master ORDER BY name')] == [tuple(r) for r in schema]
    assert c.execute('PRAGMA user_version').fetchone()[0] == 24
    if not held:
        assert len(recovery_rows(c)) == 1
        assert run(mod, env)['reason'] == 'already_recovered'
        assert scan_tick.maybe_run(c, d, NOW, router=Ready()) is None

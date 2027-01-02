"""The dashboard must enforce retained HOLD independently of the adapter's gate."""
import pytest

from test_backend_missions import ON, _commit, _intent, _ops, _seed, _state, core  # noqa: F401
from test_backend_missions_trust import markers  # noqa: F401
from test_backend_missions_w4 import FUTURE, PAST, _hold


@pytest.mark.parametrize("kept", [None, "stop", {"by": "phone"}, {"by": "phone", "expires_at": PAST},
                                  {"by": "phone", "command": "pause", "expires_at": FUTURE},
                                  {"by": "phone", "command": "stop", "expires_at": None},
                                  {"by": "ui", "command": "stop_today", "expires_at": FUTURE}])
def test_retained_hold_blocks_enable_at_intent_and_commit(host, core, markers, kept):
    client, auth = host
    _seed(enabled=False)
    payload = {"revision": 3, "enabled": True, "capabilities": ON}
    _hold(expires_at=PAST, keeps={"by": "phone", "command": "pause", "expires_at": PAST,
                                 "set_at": "2001-01-01T00:00:00Z", "source": {}})
    assert not _state(client, auth)["missions"]["held"]
    intent = _intent(client, auth, "configure", payload).json()
    assert "intent" in intent
    _hold(expires_at=PAST, keeps=kept)
    assert _state(client, auth)["missions"]["held"]
    for result in (_intent(client, auth, "configure", payload), _commit(client, auth, intent)):
        assert result.status_code == 409 and result.json()["code"] == "missions_held"
    assert "configure" not in _ops()

"""B1 persistence and B3 observational runtime regression checks (synthetic only)."""
import json
from datetime import timedelta
import pytest
from ruby import followups, store
from max_world import t
from test_max_review_fix_r2 import (data, fake, _sent_commitment_checkin, _say, _step, _states)

@pytest.mark.parametrize("phrase", ["on track", "working on it"])
def test_progress_persists_fixed_metadata_without_completion(data, fake, monkeypatch, phrase):
    f = _sent_commitment_checkin(data, fake)
    _say(data, monkeypatch, fake, phrase)
    c = store.open_store(data)
    marker = dict(c.execute("SELECT value,at FROM support_state WHERE key=?", (f"progress:f{f['id']}",)).fetchone() or {})
    c.close()
    assert marker == {"value": json.dumps({"reason":"progress", "agreed_at":f["agreed_at"]}, sort_keys=True), "at":store.iso(t(11,10))}
    assert phrase not in marker['value']
    assert _states(data,f) == ("sent","missed","planned")
    _say(data, monkeypatch, fake, phrase, n=2)
    c = store.open_store(data)
    assert dict(c.execute("SELECT value,at FROM support_state WHERE key=?", (f"progress:f{f['id']}",)).fetchone()) == marker
    c.close()

@pytest.mark.parametrize("expiry", [False, True])
def test_progress_terminal_is_never_unanswered(data, fake, monkeypatch, expiry):
    f = _sent_commitment_checkin(data, fake)
    _say(data, monkeypatch, fake, "on track")
    if expiry:
        c=store.open_store(data); c.execute("UPDATE followups SET expires_at=? WHERE id=?",(store.iso(t(11,30)),f['id'])); c.close()
    fake.set({"send":{"ok":"G-REM1"}})
    _step(data,t(12)); _step(data,t(13)); _step(data,t(14))
    c=store.open_store(data)
    r=c.execute("SELECT state,last_reason FROM followups WHERE id=?",(f['id'],)).fetchone(); c.close()
    assert tuple(r) == ("closed","progress")
    assert _states(data,f)[1:] == ("missed","planned")

def test_late_progress_corrects_no_reply_without_reopening(data, fake, monkeypatch):
    f = _sent_commitment_checkin(data, fake)
    fake.set({"send":{"ok":"G-REM1"}})
    _step(data,t(12)); _step(data,t(13))
    c=store.open_store(data)
    assert c.execute("SELECT last_reason FROM followups WHERE id=?",(f['id'],)).fetchone()[0] == "no_reply"
    out=followups.on_reply(c,chat_id=f['chat_id'],message_id=f['message_id'],text="on track",now=t(13,10),source={"user_id":"synthetic"},data=data)
    assert out['state']=='closed'
    assert tuple(c.execute("SELECT state,last_reason FROM followups WHERE id=?",(f['id'],)).fetchone()) == ("closed","progress")
    c.close()
    _step(data,t(14))
    assert _states(data,f) == ("closed","missed","planned")


def test_observational_runtime_matches_controls_without_store_initialization(data, monkeypatch):
    from ruby import runtime_status, controls
    from pathlib import Path
    def forbidden(*a,**k): raise AssertionError("store initialization forbidden")
    monkeypatch.setattr(store,'open_store',forbidden)
    monkeypatch.setattr(store,'open_existing',forbidden)
    missing = data/'missing'
    out=runtime_status.snapshot(missing,t(12))
    assert out['store']['state']=='absent'
    assert not missing.exists()
    out=runtime_status.snapshot(data,t(12))
    assert out['support_budget']==controls._support_view(controls.effective(data,t(12)))

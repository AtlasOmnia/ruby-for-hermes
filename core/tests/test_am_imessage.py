"""Offline acceptance through the real tick, transport, RPC subprocess and receipt."""
import pytest

from imsg_helpers import CHAT_GUID, FakeImsg, write_binding
from send_helpers import Boom
from test_brief_outlook import MON, TASKS, _event, brief, last_run, prepare, world


def test_brief_real_binding(data_dir, tmp_path, monkeypatch):
    prepare(data_dir)
    phone = FakeImsg(tmp_path / "fakephone", monkeypatch)
    write_binding(data_dir.parent, phone, fallback="telegram")
    phone.set({"send": {"ok": "GUID-MORNING"}})
    events = [_event("a", "Canceled: Old sync", "2026-12-15T10:00:00-05:00")]
    brief(MON, world(TASKS, events), [("todoist:t1", "Return the drill today.")], transport=Boom())
    text, = phone.texts()
    assert text.startswith("RUBY [R1] Morning brief")
    assert "Old sync" not in text and "parking permit" in text and "drill" in text
    row = last_run(data_dir)
    assert (row["chat_id"], row["message_id"], row["outcome"]) == (CHAT_GUID, "GUID-MORNING", "sent")
    brief(MON, world(TASKS, events), transport=Boom())
    assert len(phone.calls("send")) == 1


@pytest.mark.parametrize("claim", [
    "The employee handbook still needs to be ready.",
    "The employee handbook has already been approved.",
    "The employee handbook is finished.",
    "The employee handbook got the green light.",
    "Nobody has even started the employee handbook.",
])
def test_original_request_is_not_current_status(data_dir, tmp_path, monkeypatch, claim):
    from ruby import store
    from test_am_group import NOW, OFFER, TASKS, Routed, rdoc, run, setup
    setup(data_dir)
    phone = FakeImsg(tmp_path / "offline", monkeypatch)
    write_binding(data_dir.parent, phone, fallback="telegram")
    phone.set({"send": {"ok": "GUID-REQUEST"}})
    conn = store.open_store(data_dir)
    try:
        conn.execute("INSERT INTO candidates(item_ref, lane, source, status, kind, text, created_at) "
                     "VALUES ('scan:manual', 'business', 'session_scan', 'open', 'want', "
                     "'User needs a basic employee handbook ready for orientation today.', ?)", (store.iso(NOW),))
    finally:
        conn.close()
    model = Routed([OFFER], [rdoc("brief", [("scan:manual", claim)])])
    row = run(NOW, TASKS, model, Boom())
    assert row["reason"] == "deferred_to_brief"
    text, = phone.texts()
    assert claim not in text
    assert "employee handbook" in text.lower() and "still needs" not in text and "confirm" in text.lower()
    assert last_run(data_dir)["message_id"] == "GUID-REQUEST"
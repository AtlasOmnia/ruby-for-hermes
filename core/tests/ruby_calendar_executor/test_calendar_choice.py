"""Setup service double: only Ruby-created calendar identifiers are ever accepted."""
from types import SimpleNamespace
from pathlib import Path
import pytest
from ruby.calendar import setup, queue
from .calendar_fakes import RUBY_CAL


class Call:
    def __init__(self, value):
        self.value = value

    def execute(self):
        return self.value


class Calendars:
    def __init__(self):
        self.doc = {}
        self.calls = []

    def insert(self, *, body):
        self.calls.append(("insert", body))
        self.doc = {"id": RUBY_CAL, **body}
        return Call(self.doc)

    def get(self, *, calendarId):
        self.calls.append(("get", calendarId))
        assert calendarId == RUBY_CAL
        return Call(self.doc)


def test_create_readback_and_choose_by_number(tmp_path):
    calendars = Calendars()
    svc = SimpleNamespace(calendars=lambda: calendars)
    ws = tmp_path / "calendar"
    ws.mkdir(mode=0o700)
    ruby = tmp_path / "ruby"
    ruby.mkdir(mode=0o700)
    qroot = queue.ensure(tmp_path / "queue")
    assert setup.create(ws, svc, zone="UTC", allow=True) == {"choice": 1, "name": "Ruby"}
    assert [op for op, _ in calendars.calls] == ["insert", "get"]
    cid = setup.select(ws, svc, choice=1, ruby_workspace=ruby, queue_root=qroot,
                       sources=[{"chat_id": "42", "user_id": "42"}], zone="UTC", allow=True)
    assert cid == RUBY_CAL
    assert setup.status(ws)["state"] == "configured"
    assert setup.read(ws / "calendar.json")["standing_policies"] == []
    with pytest.raises(ValueError, match="calendar_choice"):
        setup.select(ws, svc, choice=2, ruby_workspace=ruby, queue_root=qroot, sources=[], zone="UTC", allow=True)


def test_wrong_calendar_properties_refuse_selection(tmp_path):
    ws = tmp_path
    calendars = Calendars()
    svc = SimpleNamespace(calendars=lambda: calendars)
    setup.create(ws, svc, zone="UTC", allow=True)
    calendars.doc["description"] = "Not Ruby's calendar"
    with pytest.raises(ValueError, match="calendar_not_owned"):
        setup.select(ws, svc, choice=1, ruby_workspace=tmp_path, queue_root=tmp_path,
                     sources=[], zone="UTC", allow=True)
    assert not (ws / "calendar.json").exists()


def test_clear_deleted_calendar_only_clears_the_matching_choice(tmp_path):
    from ruby.dayplan import driver
    from .calendar_fakes import NOW, OTHER_CAL
    driver.set_calendar(tmp_path, RUBY_CAL, by='test', now=NOW)
    assert driver.clear_calendar(tmp_path, RUBY_CAL, by='test', now=NOW)
    assert driver.load_config(tmp_path)['calendar_id'] is None
    driver.set_calendar(tmp_path, OTHER_CAL, by='test', now=NOW)
    before = (tmp_path / 'config.json').read_bytes()
    assert driver.clear_calendar(tmp_path, RUBY_CAL, by='test', now=NOW) is False
    assert (tmp_path / 'config.json').read_bytes() == before

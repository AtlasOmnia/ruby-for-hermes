import os
import pytest


@pytest.fixture(autouse=True)
def supported_calendar_platform(request):
    if os.name == "nt" and request.node.name != "test_worker_and_ctl_import_without_posix_fcntl":
        pytest.skip("Ruby calendar writes explicitly refuse Windows; import/refusal is tested separately")

from ruby.calendar import apply, journal, queue
from ruby.calendar import protocol as p
from ruby.calendar.google_adapter import CalendarAdapter
from .calendar_fakes import HOME_CHAT, HOME_USER, RUBY_CAL, TZ_NAME, FakeResolver, FakeService, grant_for


class Env:
    """apply.process harness. Since v0.2.0 every write needs executor-side authority: by default each processed
    write request gets a valid, exact grant from the (fake) agent-free issuer, written to the shared grants dir."""

    def __init__(self, tmp_path, *, policies=()):
        from ruby.calendar import authority  # imported lazily so a missing module fails per test, not at collection

        self.svc = FakeService()
        self.resolver = FakeResolver({"T100": "Payroll review", "T200": "Quote follow-up", "T300": "Gym"})
        self.data = tmp_path / "data"
        self.qroot = queue.ensure(tmp_path / "queue")
        self.ruby_ws = tmp_path / "ruby-workspace"
        self.ruby_ws.mkdir()
        self.hold = self.ruby_ws / "HOLD"
        self.stop = self.ruby_ws / "STOP"
        self.conn = journal.open_journal(self.data)
        self.authority = authority.Authority(
            queue_root=self.qroot, hold_file=self.hold, stop_file=self.stop,
            sources=authority.parse_sources([{"chat_id": HOME_CHAT, "user_id": HOME_USER}]),
            policies=frozenset(policies), time_zone=authority.load_time_zone(TZ_NAME))
        self.ctx = apply.Context(adapter=CalendarAdapter(self.svc, RUBY_CAL), calendar_id=RUBY_CAL,
                                 resolver=self.resolver, authority=self.authority)

    def process(self, doc, now, *, grant=True, **grant_kw):
        if grant and isinstance(doc, dict) and doc.get("action_type") != p.UNDO and "request_id" in doc \
                and isinstance(doc.get("params"), dict):
            grant_kw.setdefault("issued", now)
            grant_for(self.qroot, doc, **grant_kw)
        return apply.process(self.conn, self.ctx, doc, now=now)


@pytest.fixture
def env(tmp_path):
    e = Env(tmp_path)
    yield e
    e.conn.close()


@pytest.fixture
def penv(tmp_path):
    """Env with the one code-defined standing policy enabled in config."""
    from ruby.calendar import authority

    e = Env(tmp_path, policies=(authority.SAME_DAY_MOVE,))
    yield e
    e.conn.close()

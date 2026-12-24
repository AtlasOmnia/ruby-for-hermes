"""Beta 11.15, last review round: what can change while something slow runs, asked again right before the act.
The relay's last check: a Pause that finishes while the clearance is being recorded wins; plan, support and other
scheduled texts keep the user's hours, do-not-disturb, busy time and transition-reminder choice, while a confirmation
and the pairing test do not wait for them. Apple Reminders and the Ruby calendar: Hermes' shared folders and the end
of the approval are checked before the approval is used up and before every write, against the time that really
passed; undo and Ruby's own rollback are not held back. Invented data, fake services; no network."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import timedelta

import pytest

import test_hands_reminders as R
from test_controls_v4 import hours_block, save, v4
from test_dayplan_live import queues  # noqa: F401  (fixture)
from test_relay_assistant import CHAT, handoff, set_up, w  # noqa: F401  (fixture)
from test_relay_last_check import wire
from test_relay_proof import plugin
from ruby import controls, host_relay as hr, relay_assistant as ra

pytestmark = pytest.mark.skipif(os.name == "nt", reason="the relay plugin, Reminders and calendar writes: POSIX here")


# ------------------------------------------------------------------------------------------------ the relay's check

def _text(w, ref, kind="text"):
    lconn = ra._ledger(w.data)
    try:
        tid = lconn.execute("INSERT INTO texts(ref, kind, generation, text, created_at, deliver_by, state) VALUES "
                            "(?, ?, ?, 'Invented cedar visit.', ?, ?, 'pending')",
                            (ref, kind, hr._read(w.data)["generation"], ra._iso(w.clock()),
                             ra._iso(w.clock() + ra.TEXT_WAIT))).lastrowid
    finally:
        lconn.close()
    return tid


def _reason(w, tid):
    lconn = ra._ledger(w.data)
    try:
        return lconn.execute("SELECT reason FROM texts WHERE id = ?", (tid,)).fetchone()[0]
    finally:
        lconn.close()


@pytest.mark.parametrize("kind", ["offer", "text"])
def test_a_pause_that_finishes_while_the_clearance_is_recorded_wins(w, monkeypatch, kind):
    set_up(w)
    mod = plugin()
    steps, sent = wire(w, monkeypatch, mod)
    handoff(w) if kind == "offer" else _text(w, "support:checkin:1")
    real, asked = ra._why_not, []

    def why_not(*a):
        got = real(*a)
        if not asked:                    # between the first read of every rule and Ruby's answer
            controls.control(w.data, "pause_1h", now=w.clock())
        asked.append(got[0])
        return got
    monkeypatch.setattr(ra, "_why_not", why_not)
    assert [o for _, o in mod._deliver(w.aide_home, w.ruby)] == ["not_sent"] and sent == []
    assert asked == [None, "held"]


def test_the_second_read_uses_the_time_it_is_then(w, monkeypatch):
    set_up(w)
    mod = plugin()
    steps, sent = wire(w, monkeypatch, mod)
    tid = _text(w, "support:checkin:1")
    ticks = iter([100.0, 100.0 + ra.TEXT_WAIT.total_seconds()])      # recording the clearance took that long
    monkeypatch.setattr(ra.time, "monotonic", lambda: next(ticks))
    assert [o for _, o in mod._deliver(w.aide_home, w.ruby)] == ["not_sent"] and sent == []
    assert _reason(w, tid) == "relay:declined:late"


def _close_hours(w):
    save(w.data, v4(default="balanced", hrs=hours_block(e="09:00")), w.clock())
    assert controls.send_block(w.conn, w.clock(), surface="support", kind="checkin") == "controls_off_hours"


@pytest.mark.parametrize("ref,kind,goes", [
    ("support:checkin:1", "text", False), ("support:reset:1", "text", False), ("dayplan:1", "text", False),
    ("rhythm:invented", "text", False), ("digest:1", "text", False), ("confirm:0011", "confirm", True)])
def test_hours_that_closed_during_the_proof_hold_every_scheduled_text_but_no_confirmation(w, monkeypatch, ref, kind,
                                                                                         goes):
    set_up(w)
    mod = plugin()
    steps, sent = wire(w, monkeypatch, mod, during=lambda: _close_hours(w))
    tid = _text(w, ref, kind)
    assert [o for _, o in mod._deliver(w.aide_home, w.ruby)] == ["sent" if goes else "not_sent"]
    assert len(sent) == int(goes)
    assert goes or _reason(w, tid) == "relay:declined:gate_closed"


def test_the_transition_reminder_choice_is_asked_for_a_nudge_and_not_for_a_plan(w, monkeypatch):
    seen = []
    monkeypatch.setattr(controls, "send_block", lambda conn, now, **kw: seen.append((kw["surface"], kw["kind"])))
    for n, ping in enumerate(("plan_offer", "start_nudge"), 1):
        w.conn.execute("INSERT INTO day_events(id, local_date, plan_id, kind, shadow, mode, at, outcome, ping_kind) "
                       "VALUES (?, '2026-12-24', 'invented', 'ping', 0, 'live', ?, 'send_claimed', ?)",
                       (n, ra._iso(w.clock()), ping))
    for ref in ("dayplan:1", "dayplan:2", "dayplan:9", "dayplan:x", "support:reset:7", "rhythm:r1"):
        assert ra._text_gate(w.conn, w.clock(), "text", ref) is None
    assert seen == [("dayplan", "plan"), ("dayplan", "ping"), ("dayplan", "ping"), ("dayplan", "ping"),
                    ("support", "reset"), ("rhythm", "rhythm")]
    assert ra._text_gate(None, w.clock(), "text", "support:checkin:1") == "store_unavailable"
    assert ra._text_gate(None, w.clock(), "confirm", "confirm:1") is None


# ------------------------------------------------------------------------------------------------ Apple Reminders

FOLDERS = ("", "profiles", "state")


def _hands(tmp_path):
    root = tmp_path / "hermes"
    data = R.configure(root / "profiles" / "ruby-hands" / "workspace")
    (root / "state").mkdir()
    for d in FOLDERS:
        (root / d).chmod(0o755)
    return root, data


def _slow(module, monkeypatch, seconds):
    """``module``'s monotonic clock, moved on by ``seconds()``."""
    real = module.time.monotonic
    monkeypatch.setattr(module, "time", type("T", (), {"monotonic": staticmethod(lambda: real() + seconds())}))


@pytest.mark.parametrize("when", ["before", "read"])
@pytest.mark.parametrize("folder", FOLDERS)
def test_reminders_are_not_changed_while_a_shared_folder_is_writable_by_others(tmp_path, folder, when):
    executor, p, log, r, authority = R.mods()
    root, data = _hands(tmp_path)
    rem = R.reminder()
    kit = R.FakeEventKit(**{R.RID: rem})
    open_up = (root / folder).chmod
    if when == "before":
        open_up(0o775)

    def ask(req):
        if req["op"] == "get":
            open_up(0o775)
        return kit(req)
    resp, conn = R.run(data, R.build(p, r, rem), ask)
    conn.close()
    assert (resp["status"], resp["code"]) == ("refused", "unsafe_folder") and kit.sets() == []
    assert (root / folder).stat().st_mode & 0o777 == 0o775                       # never changed by Ruby
    used = list((data / "queue" / "grants" / "used").glob("*.json"))
    assert len(used) == (0 if when == "before" else 1)


def test_ordinary_folders_and_a_missing_state_folder_are_accepted(tmp_path, monkeypatch):
    executor, p, log, r, authority = R.mods()
    root, data = _hands(tmp_path)
    assert authority.shared_folder_unsafe(data) is False
    (root / "state").rmdir()
    assert authority.shared_folder_unsafe(data) is False
    (root / "state").symlink_to(tmp_path)
    assert authority.shared_folder_unsafe(data) is True
    monkeypatch.setattr(authority, "_acl_lets_others_write", lambda path: False)
    assert authority.shared_folder_unsafe(data) is True                          # a link, whatever the list says
    assert authority.shared_folder_unsafe(tmp_path / "hands") is False           # not an installed profile


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS access lists")
@pytest.mark.parametrize("rights,safe", [
    ("everyone allow add_file", False), ("everyone allow add_subdirectory", False), ("everyone allow delete", False),
    ("everyone allow delete_child", False), ("everyone allow writeattr", False), ("everyone allow writeextattr", False),
    ("everyone allow writesecurity", False), ("everyone allow chown", False),
    ("everyone allow list,search,readattr", True), ("everyone deny delete", True)])
@pytest.mark.parametrize("folder", FOLDERS)
def test_an_access_list_counts_as_it_does_for_reminders_on(tmp_path, folder, rights, safe):
    from ruby.missions import permissions
    executor, p, log, r, authority = R.mods()
    root, data = _hands(tmp_path)
    path = root / folder
    subprocess.run(["/bin/chmod", "+a", rights, str(path)], check=True)
    try:
        full = True
        try:
            permissions.check_hermes_folders(root)
        except (ValueError, permissions.UnsafeStorage):
            full = False
        assert full is safe and authority.shared_folder_unsafe(data) is (not safe)
    finally:
        subprocess.run(["/bin/chmod", "-N", str(path)], check=True)


def test_a_pause_while_the_log_entry_waits_changes_nothing_and_says_refused(tmp_path, monkeypatch):
    executor, p, log, r, authority = R.mods()
    root, data = _hands(tmp_path)
    rem = R.reminder()
    kit = R.FakeEventKit(**{R.RID: rem})
    real = executor._log_started

    def waited(*a, **kw):
        real(*a, **kw)
        (executor.load_config(data)["control_dir"] / "HOLD").write_text("invented pause")
    monkeypatch.setattr(executor, "_log_started", waited)
    resp, conn = R.run(data, R.build(p, r, rem), kit)
    row = conn.execute("SELECT status, undo_token FROM actions WHERE request_id = ?", (resp["request_id"],)).fetchone()
    conn.close()
    assert (resp["status"], resp["code"], kit.sets()) == ("refused", "held", []) and tuple(row) == ("refused", None)


def _two(p, r, rem, other):
    tasks = [{"id": rid, "seen": r.fingerprint(rem["title"], rem["due"]), "due_date": "2026-11-24"}
             for rid in (R.RID, other)]
    return p.build_request("reminders.reschedule", tasks, request_id="slow_batch_1", why_ref="dayplan:b1",
                           origin_lane="personal", level="ask", now=R.NOW, evidence_sources=["dayplan", "reminders"])


@pytest.mark.parametrize("short,left,sets,status", [(60, 66, 1, "executed"), (60, 64, 0, "refused"),
                                                    (60, 50, 0, "refused")])
def test_a_request_that_ends_during_the_read_changes_no_reminder(tmp_path, monkeypatch, short, left, sets, status):
    executor, p, log, r, authority = R.mods()
    root, data = _hands(tmp_path)
    rem = R.reminder()
    kit = R.FakeEventKit(**{R.RID: rem})
    passed = [0]
    _slow(executor, monkeypatch, lambda: passed[0])
    doc = {**R.build(p, r, rem), "expires_at": (R.NOW + timedelta(seconds=left)).isoformat()}

    def ask(req):
        passed[0] = short                # the read took a minute
        return kit(req)
    resp, conn = R.run(data, doc, ask)
    conn.close()
    assert (resp["status"], len(kit.sets())) == (status, sets)
    assert status == "executed" or resp["code"] == "expired"


@pytest.mark.parametrize("ends", ["request", "grant"])
def test_the_end_of_either_approval_stops_the_second_reminder(tmp_path, monkeypatch, ends):
    executor, p, log, r, authority = R.mods()
    other = "4A1B2C3D-0000-4000-8000-00000000BB02"
    rem = R.reminder()
    kit = R.FakeEventKit(**{R.RID: rem, other: rem})
    root, data = _hands(tmp_path)
    passed = [0]
    _slow(executor, monkeypatch, lambda: passed[0])
    doc = _two(p, r, rem, other)
    soon = (R.NOW + timedelta(seconds=60)).isoformat()
    if ends == "request":
        doc["expires_at"] = soon
    else:
        real = authority._authorize

        def shorter(*a, seen=None, **kw):
            got = real(*a, seen=seen, **kw)
            assert seen["expires_at"]        # the grant's own end is handed on
            seen["expires_at"] = soon
            return got
        monkeypatch.setattr(authority, "_authorize", shorter)

    def ask(req):
        if req["op"] == "set":
            passed[0] = 60
        return kit(req)
    resp, conn = R.run(data, doc, ask)
    conn.close()
    assert (resp["status"], resp["code"], len(kit.sets())) == ("failed", "expired", 1)


def test_the_clock_starts_with_the_tick_not_with_the_request(tmp_path, monkeypatch):
    executor, p, log, r, authority = R.mods()
    root, data = _hands(tmp_path)
    rem = R.reminder()
    got = []
    monkeypatch.setattr(executor, "process", lambda conn, doc, **kw: got.append(kw["config"]["started"]) or
                        executor._response(doc["request_id"], "refused", "held", kw["now"]))
    doc = R.build(p, r, rem)
    executor.queue.ensure(data / "queue")
    (data / "queue" / "incoming" / f"{doc['request_id']}.json").write_text(json.dumps(doc))
    before = executor.time.monotonic()
    executor.run_once(now=R.NOW, data=data)
    assert len(got) == 1 and before <= got[0] <= executor.time.monotonic()


# ------------------------------------------------------------------------------------------------ the Ruby calendar

@pytest.fixture
def cal(tmp_path):
    pytest.importorskip("ruby_calendar_executor.calendar_fakes")
    from ruby_calendar_executor.calendar_fakes import HOME_CHAT, HOME_USER, RUBY_CAL, TZ_NAME, FakeResolver, \
        FakeService, grant_for
    from ruby.calendar import queue as cq, setup as csetup, worker
    root = tmp_path / "hermes"
    ws, rws = root / "profiles/ruby-calendar/workspace", root / "profiles/ruby/workspace"
    for d in (ws, rws):
        d.mkdir(parents=True, mode=0o700)
    (root / "state").mkdir()
    for d in FOLDERS:
        (root / d).chmod(0o755)
    qroot, cfgp = cq.ensure(root / "state" / "ruby-requests"), ws / "calendar.json"
    csetup.save(cfgp, {"calendar_id": RUBY_CAL, "queue_root": str(qroot), "data_dir": str(ws / "journal"),
                       "hold_file": str(rws / "HOLD"), "stop_file": str(rws / "STOP"),
                       "grant_sources": [{"chat_id": HOME_CHAT, "user_id": HOME_USER}], "time_zone": TZ_NAME,
                       "standing_policies": []})
    svc, resolver = FakeService(), FakeResolver({"T100": "Invented shelf", "T200": "Invented lantern"})

    def drain(doc, now, **grant):
        grant_for(qroot, doc, issued=now, **grant)
        cq.enqueue(qroot, doc)
        worker.drain(worker.load_config(cfgp), now=now, service_factory=lambda _c: svc,
                     resolver_factory=lambda _c: resolver)
        return json.loads((qroot / "responses" / f"{doc['request_id']}.json").read_text())
    return type("C", (), dict(root=root, svc=svc, drain=staticmethod(drain), qroot=qroot))


def _blocks():
    from ruby_calendar_executor.calendar_fakes import create_block
    return [create_block(1), create_block(2, start_h=3, task="T200")]


@pytest.mark.parametrize("when", ["before", "first_write"])
@pytest.mark.parametrize("folder", FOLDERS)
def test_no_block_is_written_while_a_shared_folder_is_writable_by_others(cal, folder, when):
    from ruby_calendar_executor.calendar_fakes import NOW, request
    from ruby.calendar import protocol as P
    if when == "before":
        (cal.root / folder).chmod(0o775)
    else:
        cal.svc.hooks.append(lambda op, kw: (cal.root / folder).chmod(0o775))
    out = cal.drain(request(P.CREATE, _blocks(), now=NOW), NOW)
    assert (out["status"], out["code"]) == ("refused", "unsafe_folder") and cal.svc.live() == {}
    inserts = [x for x in cal.svc.writes() if x[0] == "insert"]
    assert len(inserts) == (0 if when == "before" else 1)                        # the first one was taken back
    assert bool(list((cal.qroot / "grants").glob("*.json"))) == (when == "before")    # consent not used up


@pytest.mark.parametrize("ends,code", [("request", "expired"), ("grant", "grant:expired")])
@pytest.mark.parametrize("stage", ["read", "first_write"])
def test_an_approval_that_ends_during_a_google_call_writes_nothing_more(cal, monkeypatch, ends, code, stage):
    from ruby_calendar_executor.calendar_fakes import NOW, bid, request, t
    from ruby.calendar import authority as A, protocol as P
    passed = [0]
    _slow(A, monkeypatch, lambda: passed[0])
    assert cal.drain(request(P.CREATE, _blocks(), now=NOW), NOW)["status"] == "executed"
    before, live = len(cal.svc.writes()), dict(cal.svc.live())
    (cal.svc.read_hooks if stage == "read" else cal.svc.hooks).append(lambda op, kw: passed.__setitem__(0, 60))
    doc = request(P.MOVE, [{"block_id": bid(1), "start": t(5), "end": t(5, 30)},
                           {"block_id": bid(2), "start": t(6), "end": t(6, 30)}], now=NOW)
    soon = NOW + timedelta(seconds=60)
    grant = {}
    if ends == "request":
        doc["expires_at"] = soon.isoformat()
    else:
        grant["expires"] = soon
    out = cal.drain(doc, NOW, **grant)
    assert (out["status"], out["code"]) == ("refused", code)
    assert len(cal.svc.writes()) - before == (0 if stage == "read" else 2)       # one move, taken back
    assert len(cal.svc.live()) == len(live)


def test_with_time_left_the_blocks_are_written(cal, monkeypatch):
    from ruby_calendar_executor.calendar_fakes import NOW, request
    from ruby.calendar import authority as A, protocol as P
    passed = [0]
    _slow(A, monkeypatch, lambda: passed[0])
    cal.svc.read_hooks.append(lambda op, kw: passed.__setitem__(0, 60))
    doc = {**request(P.CREATE, _blocks(), now=NOW), "expires_at": (NOW + timedelta(seconds=90)).isoformat()}
    assert cal.drain(doc, NOW)["status"] == "executed" and len(cal.svc.live()) == 2

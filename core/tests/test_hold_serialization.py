"""Offline HOLD races: stop at the actual filesystem boundary, not at a sleep."""
import multiprocessing
import os
import sys
from datetime import datetime, timedelta
from concurrent.futures import ThreadPoolExecutor
from threading import Event, current_thread
from unittest.mock import patch

import pytest

import rubyctl
from ruby import controls, host_relay as hr, paths, phone, safety, store, win_io
from test_host_relay import T0, row, taken, w  # noqa: F401


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    data = tmp_path / "profiles" / "ruby" / "workspace"
    from ruby.missions import permissions
    data.parent.mkdir(parents=True)
    assert permissions.make_private_dir(data)
    monkeypatch.setenv("RUBY_DATA", str(data))
    monkeypatch.delenv("HERMES_HOME", raising=False)
    return data


@pytest.fixture
def relay_data(data_dir):
    # The CLI, phone and relay must all operate on the same private workspace.
    return data_dir


def at(n):
    return T0 + timedelta(minutes=n)


def operate(data, op, now):
    if op in ("hold", "unhold"):
        class ClockType(type):
            def __instancecheck__(cls, value):
                return isinstance(value, datetime)

        class Clock(datetime, metaclass=ClockType):
            @classmethod
            def now(cls, tz=None):
                return now.astimezone(tz)
        argv = ["rubyctl", op, "--hermes-home", str(data.parents[2])]
        with patch.object(sys, "argv", argv), patch.object(rubyctl, "datetime", Clock), patch.object(hr, "datetime", Clock):
            return rubyctl.main()
    elif op in ("expiry", "restore"):
        phone.expire_hold(data, now)
    elif op == "auto":
        conn = store.open_store(data)
        try:
            safety.stop(conn, data, "duplicate_send", now)
        finally:
            conn.close()
    elif op.startswith("phone-"):
        with patch.object(phone, "confirm", return_value="offline"):
            result = phone.handle(data.parent, None, ident={"home_chat_id": "1", "allowed_users": ["1"]},
                                  chat_id="1", user_id="1", from_bot=False, message_id="1", text=op[6:], now=now)
            assert result is not None
    else:
        controls.control(data, op, now=now)


def contender(data, op, pipe):
    # Observe actual kernel contention on the second process's own descriptor.
    lock = win_io.lock

    def observe(fd, *, exclusive, blocking):
        try:
            lock(fd, exclusive=exclusive, blocking=False)
        except BlockingIOError:
            pipe.send("blocked")
            lock(fd, exclusive=exclusive, blocking=blocking)
        else:
            pipe.send("uncontended")

    with patch.object(win_io, "lock", observe):
        assert operate(data, op, at(4)) in (0, None)
    pipe.send("finished")


@pytest.mark.parametrize("writer", ["stop_today", "phone-stop", "auto", "hold"])
@pytest.mark.parametrize("lift", ["resume", "phone-resume", "expiry", "restore", "unhold"])
@pytest.mark.parametrize("writer_first", [False, True])
def test_hold_order(w, writer, lift, writer_first, monkeypatch):
    oid, ref = taken(w)
    assert controls.write_ui_hold(w.data, command="pause", now=at(2), expires_at=at(3))
    if lift == "restore":
        operate(w.data, "phone-stop", at(2))
        assert controls.write_ui_hold(w.data, command="pause", now=at(2), expires_at=at(3))
    first, second = (writer, lift) if writer_first else (lift, writer)
    ctx = multiprocessing.get_context("spawn")
    recv, send = ctx.Pipe(duplex=False)
    child = ctx.Process(target=contender, args=(w.data, second, send))
    seen = []
    replace_api = win_io if win_io.IS_WINDOWS else os
    real_unlink, real_replace = os.unlink, replace_api.replace

    # A timed stop cannot replace the retained indefinite stop. Its STOP write
    # still runs under the same lock, so contend there in the writer-first case.
    retained_stop = lift == "restore" and writer == "stop_today"
    target = w.data / phone.authority.STOP if retained_stop and writer_first else paths.hold_path(w.data)

    def race(path):
        if path == target and not seen:
            child.start()
            assert recv.poll(15)
            seen.append(recv.recv())

    def unlink(path, *args, **kwargs):
        race(path)
        return real_unlink(path, *args, **kwargs)

    def replace(src, dst, *args, **kwargs):
        race(dst)
        return real_replace(src, dst, *args, **kwargs)

    try:
        with monkeypatch.context() as mp:
            mp.setattr(os, "unlink", unlink)
            mp.setattr(replace_api, "replace", replace)
            assert operate(w.data, first, at(3)) in (0, None)
        assert seen == ["blocked"]
        child.join(15)
        assert child.exitcode == 0 and recv.poll(1) and recv.recv() == "finished"
    finally:
        if child.is_alive():
            child.terminate()
            child.join(5)
        recv.close()
        send.close()

    removed = writer_first and (lift == "unhold" or (lift not in ("expiry", "restore") and writer not in ("auto", "hold")))
    assert paths.hold_path(w.data).exists() is not removed
    if not removed:
        if writer in ("auto", "hold"):
            assert phone.read_hold(w.data) == "other"
        else:
            assert phone.read_hold(w.data)["command"] == ("stop" if writer == "phone-stop" or retained_stop else writer)
    db = hr._ledger(w.data)
    try:
        assert hr._held_at(w.data, db, at(2.5))
        assert hr._held_at(w.data, db, at(3.5)) is (writer_first or lift == "restore")
        assert hr._held_at(w.data, db, at(4)) is not removed
    finally:
        db.close()
    out = hr.confirm(w.conn, data=w.data, ref=ref, now=at(5), evidence="host_ack",
                     delivered_at=at(3.5 if writer_first else 4.5))
    assert (row(w, oid)["error"], out.get("safety_stop")) == (hr.CONFIRMED_HELD, "hold_violation")


@pytest.mark.parametrize("lift", ["resume", "expiry", "unhold"])
def test_nested_stop_during_journal(w, monkeypatch, lift):
    oid, ref = taken(w)
    assert controls.write_ui_hold(w.data, command="pause", now=at(2), expires_at=at(3))
    remember = hr.remember_hold

    def nested(data, now):
        remember(data, now)
        assert controls.write_ui_hold(data, command="stop_today", now=at(4), expires_at=at(60))

    monkeypatch.setattr(hr, "remember_hold", nested)
    result = operate(w.data, lift, at(3))
    if lift == "unhold":
        assert result == 2
    assert phone.read_hold(w.data)["command"] == "stop_today"
    out = hr.confirm(w.conn, data=w.data, ref=ref, now=at(5), evidence="host_ack", delivered_at=at(4.5))
    assert (row(w, oid)["error"], out.get("safety_stop")) == (hr.CONFIRMED_HELD, "hold_violation")


@pytest.mark.parametrize("lift", ["resume", "expiry"])
def test_confirmation_waits_for_journal_without_owning_ledger(w, monkeypatch, lift):
    oid, ref = taken(w)
    assert controls.write_ui_hold(w.data, command="pause", now=at(2), expires_at=at(3))
    parent, waiting = current_thread(), Event()
    lock, remember = win_io.lock, hr.remember_hold

    def observe(fd, *, exclusive, blocking):
        if current_thread() is not parent and not waiting.is_set():
            with pytest.raises(BlockingIOError):
                lock(fd, exclusive=exclusive, blocking=False)
            waiting.set()
        lock(fd, exclusive=exclusive, blocking=blocking)

    def confirm():
        conn = store.open_store(w.data)
        try:
            return hr.confirm(conn, data=w.data, ref=ref, now=at(5), evidence="host_ack", delivered_at=at(2.5))
        finally:
            conn.close()

    with ThreadPoolExecutor(1) as pool:
        def journal(data, now):
            nonlocal receipt
            receipt = pool.submit(confirm)
            assert waiting.wait(5)
            # A ledger -> HOLD inversion would now prevent this insert.
            remember(data, now)

        receipt = None
        monkeypatch.setattr(win_io, "lock", observe)
        monkeypatch.setattr(hr, "remember_hold", journal)
        operate(w.data, lift, at(3))
        out = receipt.result(timeout=10)
    assert (row(w, oid)["error"], out.get("safety_stop")) == (hr.CONFIRMED_HELD, "hold_violation")
    assert paths.hold_path(w.data).read_text().startswith("auto-stop:hold_violation ")


def test_unlink_reentry_cannot_publish_then_lose_a_stop(w, monkeypatch):
    operate(w.data, "stop_today", at(2))
    unlink = os.unlink

    def reenter(path, *args, **kwargs):
        if path == paths.hold_path(w.data):
            operate(w.data, "phone-stop", at(4))
        return unlink(path, *args, **kwargs)

    with monkeypatch.context() as mp:
        mp.setattr(os, "unlink", reenter)
        with pytest.raises(RuntimeError, match="nested_hold_conflict"):
            phone.lift_phone_hold(w.data, now=at(3))
    assert phone.read_hold(w.data)["command"] == "stop_today"
    operate(w.data, "phone-stop", at(4))
    assert phone.read_hold(w.data)["command"] == "stop"


def test_hold_lock_private_and_failed_replace_releases_it(w):
    operate(w.data, "phone-stop", at(2))
    lock = w.data / ".HOLD.lock"
    assert lock.read_bytes() == b""
    if os.name == "posix":
        assert lock.stat().st_mode & 0o777 == 0o600
    before = paths.hold_path(w.data).read_bytes()
    with patch.object(win_io, "replace", side_effect=OSError("unavailable")):
        with pytest.raises(OSError):
            operate(w.data, "hold", at(3))
    assert paths.hold_path(w.data).read_bytes() == before
    assert not list(w.data.glob(".HOLD.*.tmp"))
    assert phone.lift_phone_hold(w.data, now=at(4)) == "lifted"

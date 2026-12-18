"""Synthetic consent, deadline, lease and concurrency guards."""
from __future__ import annotations

import io
import json
import os
from datetime import timedelta

import pytest

import proactive_world as PW
import proactive_support as W
from ruby import local_transport, win_io
from ruby.missions import cli, configuration as C, proactive as P, proactive_local as PL, worker
from test_proactive_prep import MEET, NOW, RELATED

DENTIST = {"source": "calendar", "ref": "cal:dent1", "title": "Dentist appointment checkup",
           "start": "2027-03-03T16:00:00+00:00", "end": "2027-03-03T17:00:00+00:00", "lane": "personal"}
DENTIST_REL = {"source": "todoist", "ref": "td:d1", "title": "Dentist insurance form", "lane": "personal"}
BRIEF_SCRIPT = {"choice": [{"action": 2, "terms": [], "records": [1]}],
                "brief": [{"known": [1], "questions": ["Which date suits?"], "missing": []}]}


def _script():
    return json.loads(json.dumps(BRIEF_SCRIPT))


def _meeting_world(tmp_path, records=None):
    data = PW.make_world(tmp_path, now=NOW, records=records or [MEET] + RELATED)
    PW.consent(data, now=NOW, kinds=("meeting_brief",))
    return data


def _stop(data, at):
    (data / "STOP").write_text(json.dumps({"v": 1, "stop_id": "s" + "1" * 16, "at": at.isoformat(), "by": "phone",
                                           "command": "stop", "source": {}}))


def _reenable_missions(data, at):
    doc = C.load(data)
    doc = C.set_enabled(data, enabled=False, modes=None, revision=doc["revision"], now=at)
    C.set_enabled(data, enabled=True, modes=None, revision=doc["revision"], now=at)


class _Tty(io.StringIO):
    def isatty(self):
        return True


def _runtime(data):
    return data / "missions" / "runtime"


# ---------------------------------------------------------------- STOP ends the proactive consent

def test_stop_after_proactive_consent_ends_it_even_when_missions_is_re_enabled(tmp_path):
    data = _meeting_world(tmp_path)
    _stop(data, NOW + timedelta(minutes=1))
    _reenable_missions(data, NOW + timedelta(minutes=2))       # Missions consent now postdates the STOP
    model = PW.ScriptedModel(_script())
    out = worker.run(data, now=NOW + timedelta(minutes=3), prep_model=model)
    assert out["status"] == "ran", out                         # Missions itself resumed
    assert out["proactive"] == {"state": "off", "code": "stopped"} and model.requests == []
    assert P.status(data, now=NOW + timedelta(minutes=3))["state"] == "stopped"
    assert not (_runtime(data) / P.PREVIEW_DIR).exists()


def test_stop_at_the_same_instant_as_the_consent_ends_it(tmp_path):
    data = _meeting_world(tmp_path)
    _stop(data, NOW)
    _reenable_missions(data, NOW + timedelta(minutes=2))
    model = PW.ScriptedModel(_script())
    out = worker.run(data, now=NOW + timedelta(minutes=3), prep_model=model)
    assert out["proactive"] == {"state": "off", "code": "stopped"} and model.requests == []


def test_previews_prepared_before_a_stop_are_withheld_from_show(tmp_path):
    data = _meeting_world(tmp_path)
    out = worker.run(data, now=NOW, prep_model=PW.ScriptedModel(_script()))
    assert out["proactive"]["prepared"] == 1 and len(P.previews(data, now=NOW)) == 1
    _stop(data, NOW + timedelta(minutes=1))
    later = NOW + timedelta(minutes=2)
    assert P.previews(data, now=later) == []
    shown = _Tty()
    assert cli.main(["--data-dir", str(data), "proactive", "show"], stdin=_Tty(), stdout=shown, now=later) == 0
    assert "Prepared for" not in shown.getvalue() and '"previews": 0' in shown.getvalue()
    assert worker.report_lines({"proactive": P.step(data, now=later, gate=lambda: True)}) == []


def test_stop_written_during_the_fire_refuses_the_next_request(tmp_path):
    data = _meeting_world(tmp_path)

    def script(kind, user):
        if kind == "choice":
            _stop(data, NOW)                                   # pre-dispatch check must see it
            return {"action": 2, "terms": [], "records": [1]}
        raise AssertionError("no request after the STOP")
    model = PW.ScriptedModel(script)
    out = worker.run(data, now=NOW, prep_model=model)
    assert [k for k, _ in model.requests] == ["choice"]
    assert out["proactive"]["state"] == "gated" and out["proactive"]["prepared"] == 0
    assert not (_runtime(data) / P.PREVIEW_DIR).exists()


def test_unreadable_stop_closes_proactive_even_if_the_gate_were_open(tmp_path):
    data = _meeting_world(tmp_path)
    (data / "STOP").write_text("{not json")
    model = PW.ScriptedModel(_script())
    res = P.step(data, now=NOW, gate=lambda: True, model=model)
    assert res == {"state": "off", "code": "stopped"} and model.requests == []


def test_a_consent_given_after_a_stop_works(tmp_path):
    data = PW.make_world(tmp_path, now=NOW - timedelta(hours=2), records=[MEET] + RELATED)
    _stop(data, NOW - timedelta(hours=1))
    _reenable_missions(data, NOW - timedelta(minutes=30))
    PW.consent(data, now=NOW - timedelta(minutes=20), kinds=("meeting_brief",))
    out = worker.run(data, now=NOW, prep_model=PW.ScriptedModel(_script()))
    assert out["proactive"]["state"] == "ran" and out["proactive"]["prepared"] == 1, out
    assert P.status(data, now=NOW)["state"] == "on"


# ---------------------------------------------------------------- run-once never runs the proactive step

def _forbid_local_model(monkeypatch):
    asked = []
    monkeypatch.setattr(P.LocalModel, "ask", lambda self, messages: asked.append(messages) or {"action": 0})
    return asked


def test_run_once_skips_the_proactive_step_and_reports_it(tmp_path, monkeypatch):
    data = _meeting_world(tmp_path)
    asked = _forbid_local_model(monkeypatch)
    out = _Tty()
    assert cli.main(["--data-dir", str(data), "run-once"], stdin=_Tty(), stdout=out, now=NOW) == 0
    res = json.loads(out.getvalue())
    assert asked == [] and res["proactive"] == {"state": "skipped", "code": "run_once"}, res
    assert not (_runtime(data) / P.LEDGER).exists() and not (_runtime(data) / P.PREVIEW_DIR).exists()


def test_run_once_output_without_a_proactive_consent_is_unchanged(tmp_path, monkeypatch):
    data = PW.make_world(tmp_path, now=NOW, records=[MEET] + RELATED)
    asked = _forbid_local_model(monkeypatch)
    out = _Tty()
    assert cli.main(["--data-dir", str(data), "run-once"], stdin=_Tty(), stdout=out, now=NOW) == 0
    res = json.loads(out.getvalue())
    assert asked == [] and "proactive" not in res and res["ok"] is True and res["ready"] == 0


# ---------------------------------------------------------------- the Dev GPU lease

def test_held_gpu_lease_ends_the_fire_before_any_model_request(tmp_path):
    data = _meeting_world(tmp_path)
    (data / "GPU_LEASE").write_text("dev session")
    model = PW.ScriptedModel(_script())
    out = worker.run(data, now=NOW, prep_model=model)
    assert model.requests == [] and out["proactive"]["refused"] == {"gpu_lease": 1}, out
    assert out["proactive"]["prepared"] == 0 and out["proactive"]["model_requests"] == 0
    (data / "GPU_LEASE").unlink()                               # nothing was recorded: the next fire prepares it
    out = worker.run(data, now=NOW + timedelta(minutes=10), prep_model=PW.ScriptedModel(_script()))
    assert out["proactive"]["prepared"] == 1, out


def test_gpu_lease_taken_between_requests_stops_the_next_one(tmp_path):
    data = _meeting_world(tmp_path)

    def script(kind, user):
        if kind == "choice":
            (data / "GPU_LEASE").write_text(json.dumps({"expires_at": (NOW + timedelta(hours=1)).isoformat()}))
            return {"action": 2, "terms": [], "records": [1]}
        raise AssertionError("no request while the lease is held")
    model = PW.ScriptedModel(script)
    out = worker.run(data, now=NOW, prep_model=model)
    assert [k for k, _ in model.requests] == ["choice"] and out["proactive"]["refused"] == {"gpu_lease": 1}


def test_expired_gpu_lease_does_not_block(tmp_path):
    data = _meeting_world(tmp_path)
    (data / "GPU_LEASE").write_text(json.dumps({"expires_at": (NOW - timedelta(minutes=1)).isoformat()}))
    out = worker.run(data, now=NOW, prep_model=PW.ScriptedModel(_script()))
    assert out["proactive"]["prepared"] == 1, out


# ---------------------------------------------------------------- lock and total deadline

def _hold_lock(data):
    fd = win_io.open_file(_runtime(data) / P.LOCK, os.O_RDWR | os.O_CREAT, 0o600)
    win_io.lock(fd, exclusive=True, blocking=False)
    return fd


def _lock_free(data) -> bool:
    fd = win_io.open_file(_runtime(data) / P.LOCK, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        win_io.lock(fd, exclusive=True, blocking=False)
        win_io.unlock(fd)
        return True
    except BlockingIOError:
        return False
    finally:
        os.close(fd)


def test_overlapping_fire_is_busy_and_prepares_nothing(tmp_path):
    data = _meeting_world(tmp_path)
    inner = {}

    def script(kind, user):
        if kind == "choice" and not inner:
            inner["out"] = worker.run(data, now=NOW + timedelta(minutes=10), prep_model=PW.ScriptedModel(_script()))
        return _script()[kind][0]
    out = worker.run(data, now=NOW, prep_model=PW.ScriptedModel(script))
    assert inner["out"]["status"] == "ran" and inner["out"]["proactive"] == {"state": "busy", "code": "locked"}
    assert out["proactive"]["prepared"] == 1
    led = json.loads((_runtime(data) / P.LEDGER).read_text())
    assert led["days"] == {NOW.date().isoformat(): 1} and len(list((_runtime(data) / P.PREVIEW_DIR).iterdir())) == 1
    assert _lock_free(data)


def test_lock_held_by_another_process_refuses_without_waiting(tmp_path):
    data = _meeting_world(tmp_path)
    fd = _hold_lock(data)
    try:
        model = PW.ScriptedModel(_script())
        out = worker.run(data, now=NOW, prep_model=model)
        assert out["proactive"] == {"state": "busy", "code": "locked"} and model.requests == []
    finally:
        win_io.unlock(fd)
        os.close(fd)
    assert worker.run(data, now=NOW, prep_model=PW.ScriptedModel(_script()))["proactive"]["prepared"] == 1


@pytest.mark.parametrize("boom", [RuntimeError("x"), P.ProactiveError("model_unavailable")])
def test_lock_is_released_after_an_error(tmp_path, boom):
    data = _meeting_world(tmp_path)

    class Bad:
        def ask(self, messages):
            raise boom
    out = worker.run(data, now=NOW, prep_model=Bad())
    assert out["proactive"]["state"] in ("ran", "refused") and _lock_free(data)


def test_symlinked_lock_is_refused(tmp_path):
    data = _meeting_world(tmp_path)
    target = tmp_path / "elsewhere"
    target.write_text("keep")
    (_runtime(data) / P.LOCK).symlink_to(target)
    model = PW.ScriptedModel(_script())
    out = worker.run(data, now=NOW, prep_model=model)
    assert out["proactive"]["state"] == "refused" and out["proactive"]["code"] == "unsafe_path"
    assert model.requests == [] and target.read_text() == "keep"


class _Mono:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def _reply_for(body: bytes) -> bytes:
    req = json.loads(body)
    system = req["messages"][0]["content"]
    content = BRIEF_SCRIPT["choice"][0] if system == P.CHOICE else BRIEF_SCRIPT["brief"][0]
    return json.dumps({"model": W.MODEL["model"], "choices": [{"finish_reason": "stop", "message": {
        "role": "assistant", "content": json.dumps(content)}}]}).encode()


def test_total_deadline_bounds_every_model_request_and_the_whole_fire(tmp_path, monkeypatch):
    data = _meeting_world(tmp_path, records=[MEET, DENTIST, DENTIST_REL] + RELATED)
    mono, timeouts = _Mono(), []

    def fake_request(method, port, path, body, connect_timeout, total_timeout, **kw):
        assert (method, port, path) == ("POST", 19431, "/v1/chat/completions")
        timeouts.append(total_timeout)
        mono.t += total_timeout                               # the server uses all the time it is given
        return 200, _reply_for(body)
    monkeypatch.setattr(local_transport, "request", fake_request)
    start = mono.t
    out = worker.run(data, now=NOW, monotonic=mono)
    assert timeouts == [120.0, 120.0, 120.0, P.STEP_SECONDS - 360.0], timeouts
    assert mono.t - start <= P.STEP_SECONDS                     # wall bound holds around the requests
    res = out["proactive"]
    assert res["prepared"] == 1 and res["refused"] == {"fire_deadline": 1}, res   # the late answer is discarded
    assert len(P.previews(data, now=NOW)) == 1


def test_no_request_starts_with_too_little_time_left(tmp_path, monkeypatch):
    sent = []
    monkeypatch.setattr(local_transport, "request", lambda *a, **k: sent.append(a) or (200, b""))
    m = P.LocalModel(W.MODEL, remaining=lambda: P.MIN_REQUEST_SECONDS - 0.5)
    with pytest.raises(P.ProactiveError) as exc:
        m.ask([{"role": "user", "content": "x"}])
    assert exc.value.code == "fire_deadline" and sent == [] and m.sent == 0


def test_local_model_request_timeout_is_capped_by_the_time_left(monkeypatch):
    got = []

    def fake_request(method, port, path, body, connect_timeout, total_timeout, **kw):
        got.append((connect_timeout, total_timeout))
        return 200, _reply_for(body)
    monkeypatch.setattr(local_transport, "request", fake_request)
    msgs = [{"role": "system", "content": P.CHOICE}, {"role": "user", "content": "{}"}]
    P.LocalModel(W.MODEL, remaining=lambda: 45.0).ask(msgs)
    P.LocalModel(W.MODEL, remaining=lambda: 1000.0).ask(msgs)
    P.LocalModel(W.MODEL).ask(msgs)
    assert got == [(PL.CONNECT_TIMEOUT_S, 45.0), (PL.CONNECT_TIMEOUT_S, PL.DEADLINE_S),
                   (PL.CONNECT_TIMEOUT_S, PL.DEADLINE_S)]


def test_deadline_stops_new_commitments_with_a_model_double(tmp_path):
    data = _meeting_world(tmp_path, records=[MEET, DENTIST, DENTIST_REL] + RELATED)
    mono = _Mono()

    def script(kind, user):
        mono.t += 150
        return _script()[kind][0]
    model = PW.ScriptedModel(script)
    out = worker.run(data, now=NOW, prep_model=model, monotonic=mono)
    # choice + brief (300 s) prepare one; the next choice (300 -> 450 s) ends past the deadline and is discarded
    assert [k for k, _ in model.requests] == ["choice", "brief", "choice"]
    assert out["proactive"]["prepared"] == 1 and out["proactive"]["refused"] == {"fire_deadline": 1}


# ---------------------------------------------------------------- damage never costs the Missions result

def test_unhashable_consent_lanes_keep_the_missions_result(tmp_path):
    data = _meeting_world(tmp_path)
    f = _runtime(data) / P.FILE
    doc = json.loads(f.read_text())
    doc["lanes"] = [["personal"]]
    f.write_text(json.dumps(doc))
    assert P.wanted(data) is True
    out = worker.run(data, now=NOW, prep_model=PW.ScriptedModel({}))
    assert out["status"] == "ran" and out["proactive"] == {"state": "refused", "code": "proactive_invalid"}, out
    assert P.status(data, now=NOW) == {"state": "invalid", "code": "proactive_invalid"}
    assert P.previews(data, now=NOW) == []


@pytest.mark.parametrize("where", ["wanted", "step"])
def test_a_failing_proactive_hook_keeps_the_engine_summary(tmp_path, monkeypatch, where):
    data = _meeting_world(tmp_path)

    def boom(*a, **k):
        raise TypeError("x")
    monkeypatch.setattr(P, where, boom)
    out = worker.run(data, now=NOW)
    assert out["status"] == "ran" and out["proactive"] == {"state": "refused", "code": "internal_typeerror"}, out
    assert worker.report_lines(out) == []

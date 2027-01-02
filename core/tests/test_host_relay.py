"""Host relay (``ruby.host_relay``): native handoffs whose text the parent host carries and confirms.

Synthetic and offline: a temporary Ruby data dir with the real store, real offers, the real sender gates, budget and
provider runtime. No Telegram, iMessage, Hermes host or socket is used.
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from conftest import REPO, et
from send_helpers import Boom
from ruby import host_relay as hr, native_offers as no, paths, provider_runtime, provider_setup, sender, store
from ruby.missions import permissions
from ruby.validate import Verdict

T0 = et(2026, 12, 15, 10, 0)
TEXT = "Your library card renewal is due today."
DIGEST = "a" * 64
OK = lambda text: Verdict(True)  # noqa: E731


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("network used")
    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


def enable(data, **kw):
    """The two-step consent: preview (nothing changes) then the same request with its code."""
    before = hr.status(data)
    code = hr.enable(data, **kw)["confirm_relay"]
    assert hr.status(data) == before
    return hr.enable(data, confirm=code, **kw)


@pytest.fixture
def w(relay_data, monkeypatch):
    data_dir = relay_data
    paths.set_mode(data_dir, "pilot", by="t", now=T0 - timedelta(days=3))
    conn = store.open_store(data_dir)
    monkeypatch.setattr(sender, "load_credentials", lambda *a, **k: pytest.fail("credentials read"))
    enable(data_dir, host="parent", platform="discord", target_sha256=DIGEST, now=T0 - timedelta(days=1))
    yield SimpleNamespace(data=data_dir, conn=conn, t=Boom())
    conn.close()


def offer(w, text=TEXT, kind="offer", lane="personal", now=T0):
    return store.create_offer(w.conn, tag=store.next_offer_tag(w.conn), lane=lane, item_ref="tasks:1", text=text,
                              now=now, band="weekday", kind=kind, shadow=False, expires_at=now + timedelta(hours=3))


def handoff(w, text=TEXT, now=T0, **kw):
    oid = offer(w, text=text, now=now, **kw)
    out = sender.deliver_offer(w.conn, oid, data=w.data, now=now, transport=w.t, revalidate=OK, work_taint=False,
                               channel_binding=hr.route(w.data))
    return oid, out


def row(w, oid):
    return dict(w.conn.execute("SELECT d.id, d.status, d.error, d.message_ref, d.transport, o.state FROM deliveries d "
                               "JOIN offers o ON o.id = d.offer_id WHERE d.offer_id = ?", (oid,)).fetchone())


def budget(w):
    return w.conn.execute("SELECT COUNT(*) FROM send_ledger").fetchone()[0]


# ---------- selection ----------

def test_status_never_shows_the_target_and_state_is_owner_only(w):
    st = hr.status(w.data)
    assert st == {"state": "active", "host": "parent", "platform": "discord", "generation": 1}
    permissions.check_dir(w.data)
    for name in (hr.STATE_FILE, hr.LEDGER_FILE):
        assert permissions.check_file(w.data / name)
        if os.name == "posix":
            assert (os.stat(w.data / name).st_mode & 0o777) == 0o600
    assert DIGEST not in json.dumps(st)


def test_relay_owns_the_messages_role_and_fences_other_paths(w):
    assert provider_setup.native_present(w.data) is True
    assert provider_runtime.messages_fenced(w.data) is True
    rt = provider_runtime.resolve(w.data, None)
    assert rt.selected == {"messages": "relay"} and isinstance(rt.channel_route, no.NativeRoute)
    assert rt.channel_route.transport == "native:relay_discord"


def test_relay_refuses_beside_native_notices_or_a_private_channel(w):
    (w.data / provider_setup.NATIVE_FILE).write_text("{}")
    with pytest.raises(hr.RelayError, match="native_notices_present"):
        hr.enable(w.data, host="parent", platform="discord", target_sha256=DIGEST, now=T0)
    assert provider_runtime.resolve(w.data, None).refused["messages"] == "native_conflict"


@pytest.mark.parametrize("kw", [dict(host="Uppercase"), dict(platform="a b"), dict(target_sha256="zz"),
                                dict(host=None)])
def test_enable_validates_every_field(w, kw):
    args = dict(host="parent", platform="discord", target_sha256=DIGEST, now=T0)
    args.update(kw)
    with pytest.raises(hr.RelayError, match="invalid_request"):
        hr.enable(w.data, **args)


def test_enable_refuses_another_data_dir(w, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    with pytest.raises(hr.RelayError, match="wrong_data"):
        hr.enable(other, host="parent", platform="discord", target_sha256=DIGEST, now=T0)


def test_disabled_or_invalid_relay_holds_and_never_falls_back(w):
    hr.disable(w.data, now=T0)
    assert hr.route(w.data) is None
    rt = provider_runtime.resolve(w.data, None)
    assert rt.refused["messages"] == "relay_held" and rt.channel_route is None
    assert rt.judgment_refusal("pilot") == "provider:messages:relay_held"
    (w.data / hr.STATE_FILE).write_text("not json")
    os.chmod(w.data / hr.STATE_FILE, 0o600)
    assert hr.status(w.data)["state"] == "invalid" and hr.route(w.data) is None


def _allow_other_read(path):
    """Broaden only a disposable relay fixture, and prove the native check detects it."""
    check = permissions.check_dir if path.is_dir() else permissions.check_file
    check(path)
    if os.name == "nt":
        tool = Path(os.environ["SYSTEMROOT"]) / "System32" / "icacls.exe"
        subprocess.run([tool, path, "/grant", "*S-1-1-0:R"], check=True)
    else:
        path.chmod(0o644)
    with pytest.raises(permissions.UnsafeStorage) as exc:
        check(path)
    assert exc.value.code == ("unsafe_acl" if os.name == "nt" else "unsafe_permissions")


@pytest.mark.skipif(os.name != "nt", reason="Windows inherited DACLs")
def test_wide_workspace_cannot_create_relay_files(relay_data):
    _allow_other_read(relay_data)
    with pytest.raises(hr.RelayError, match="unsafe_storage"):
        enable(relay_data, host="parent", platform="discord", target_sha256=DIGEST, now=T0)
    assert not list(relay_data.iterdir())
    with pytest.raises(permissions.UnsafeStorage):
        permissions.check_dir(relay_data)


def test_wide_mode_state_file_is_invalid(w):
    route = hr.route(w.data)
    path = w.data / hr.STATE_FILE
    _allow_other_read(path)
    assert hr.route(w.data) is None and hr.status(w.data)["state"] == "invalid"
    assert not route.current()
    assert provider_runtime.resolve(w.data, None).refused["messages"] == "relay_held"
    with pytest.raises(permissions.UnsafeStorage):  # no repair on read
        permissions.check_file(path)


def test_wide_ledger_is_refused_without_repair(w):
    path = w.data / hr.LEDGER_FILE
    before = path.read_bytes()
    _allow_other_read(path)
    with pytest.raises(hr.RelayError, match="unsafe_storage"):
        hr.disable(w.data, now=T0)
    assert path.read_bytes() == before
    with pytest.raises(permissions.UnsafeStorage):
        permissions.check_file(path)


# ---------- handoff + take ----------

def test_handoff_runs_every_sender_gate_and_sends_nothing(w):
    oid, out = handoff(w)
    assert out == "unconfirmed" and w.t.calls == []
    r = row(w, oid)
    assert (r["status"], r["error"], r["transport"], r["state"]) == ("unconfirmed", no.PENDING,
                                                                      "native:relay_discord", "unconfirmed")
    assert budget(w) == 1


def test_take_returns_the_text_once(w):
    oid, _ = handoff(w)
    got = hr.take(w.conn, data=w.data, generation=1, now=T0 + timedelta(minutes=5))
    assert got == [{"generation": 1, "ref": f"delivery:{row(w, oid)['id']}", "tag": f"H{oid}", "text": TEXT,
                    "expires_at": got[0]["expires_at"], "deliver_by": got[0]["deliver_by"]}]
    assert hr.take(w.conn, data=w.data, generation=1, now=T0 + timedelta(minutes=6)) == []
    assert row(w, oid)["error"] == no.TAKEN


def test_questions_are_eligible_on_the_relay_but_not_on_a_notice_route(w):
    oid, out = handoff(w, kind="question")
    assert out == "unconfirmed"                      # a relay route can carry the question and feed the reply back
    plain = no.NativeRoute(platform="discord", fingerprint="sha256-0123456789abcdef0123", current=lambda: True)
    oid2 = offer(w, kind="question", text="Another one?")
    assert sender.deliver_offer(w.conn, oid2, data=w.data, now=T0, transport=w.t, revalidate=OK, work_taint=False,
                                channel_binding=plain) == "refused:native:kind"


def test_proposals_stay_ineligible(w):
    from ruby import acting
    oid = offer(w)
    acting.create_proposal(w.conn, kind="offer", action_type="todoist.reschedule", level="practice",
                           plan=[{"id": "1", "seen": "2026-12-15", "due_date": "2026-12-16"}], origin_lane="personal",
                           offer_id=oid, now=T0)
    out = sender.deliver_offer(w.conn, oid, data=w.data, now=T0, transport=w.t, revalidate=OK, work_taint=False,
                               channel_binding=hr.route(w.data))
    assert out.startswith("refused:native:")


def test_take_rechecks_hold_and_lapses(w):
    handoff(w)
    paths.hold_path(w.data).write_text("x")
    assert hr.take(w.conn, data=w.data, generation=1, now=T0 + timedelta(minutes=5)) == []
    assert budget(w) == 0          # the slot was given back: known not sent


def test_regeneration_lapses_old_handoffs(w):
    oid, _ = handoff(w)
    enable(w.data, host="parent", platform="discord", target_sha256="b" * 64, now=T0 + timedelta(minutes=1))
    assert hr.take(w.conn, data=w.data, generation=2, now=T0 + timedelta(minutes=5)) == []
    assert row(w, oid)["error"] == "native:target_changed"


# ---------- confirm / decline / sweep ----------

def taken(w, now=T0, text=TEXT):
    oid, _ = handoff(w, now=now, text=text)
    [h] = hr.take(w.conn, data=w.data, generation=1, now=now + timedelta(minutes=1))
    return oid, h["ref"]


def test_confirm_records_the_real_receipt(w):
    oid, ref = taken(w)
    out = hr.confirm(w.conn, data=w.data, now=T0 + timedelta(minutes=2), ref=ref, message_ids=["111", "112"])
    assert out["state"] == "confirmed"
    r = row(w, oid)
    assert (r["status"], r["message_ref"], r["error"]) == ("confirmed", "111", hr.CONFIRMED)
    with pytest.raises(hr.RelayError, match="not_taken"):
        hr.confirm(w.conn, data=w.data, now=T0 + timedelta(minutes=3), ref=ref, message_ids=["113"])


@pytest.mark.parametrize("ids", [["a b"], ["1", "1"], ["x" * 200], [1]])
def test_confirm_validates_message_ids(w, ids):
    _, ref = taken(w)
    with pytest.raises(hr.RelayError, match="invalid_message_id"):
        hr.confirm(w.conn, data=w.data, now=T0 + timedelta(minutes=2), ref=ref, message_ids=ids)


@pytest.mark.parametrize("ids,evidence", [([], "message_id"), (["1"], "host_ack"), ([], "guess")])
def test_confirm_needs_matching_evidence(w, ids, evidence):
    _, ref = taken(w)
    with pytest.raises(hr.RelayError, match="invalid_evidence"):
        hr.confirm(w.conn, data=w.data, now=T0 + timedelta(minutes=2), ref=ref, message_ids=ids, evidence=evidence)


def test_host_ack_confirms_without_inventing_an_id_and_first_bound_reply_adopts_it(w):
    oid, ref = taken(w)
    out = hr.confirm(w.conn, data=w.data, now=T0 + timedelta(minutes=2), ref=ref, evidence="host_ack")
    assert out["evidence"] == "host_ack"
    r = row(w, oid)
    assert (r["status"], r["message_ref"]) == ("confirmed", None)
    assert fb(w, "👍", reply_to="700")["result"] == "no_receipt"           # unbound: no ref, no anchor
    assert fb(w, "👍", reply_to="700", ref=ref)["result"] == "label"
    assert row(w, oid)["message_ref"] == "700"
    assert fb(w, "👎", reply_to="701", inbound="902", ref=ref)["result"] == "receipt_mismatch"
    assert fb(w, "👎", reply_to="700", inbound="903")["result"] == "label"   # now bound by its adopted anchor
    assert labels(w, oid) == [("not_useful", "reply")]


def test_ref_bound_reply_must_match_an_existing_anchor(w):
    oid = confirmed(w)
    ref = f"delivery:{row(w, oid)['id']}"
    assert fb(w, "👍", reply_to="501", ref=ref)["result"] == "label"
    assert fb(w, "👍", reply_to="999", inbound="904", ref=ref)["result"] == "receipt_mismatch"
    assert fb(w, "👍", reply_to="501", inbound="905", ref="delivery:999")["result"] == "receipt_mismatch"


def test_take_limit_leaves_the_rest_pending(w):
    a, _ = handoff(w)
    b, _ = handoff(w, text="A second, different suggestion.")
    got = hr.take(w.conn, data=w.data, generation=1, now=T0 + timedelta(minutes=1))
    assert [g["tag"] for g in got] == [f"H{a}"] and row(w, b)["error"] == no.PENDING
    assert [g["tag"] for g in hr.take(w.conn, data=w.data, generation=1, now=T0 + timedelta(minutes=2))] == [f"H{b}"]
    assert hr.take(w.conn, data=w.data, generation=1, now=T0 + timedelta(minutes=3), limit=0) == []


def test_confirm_refuses_pending_unknown_and_late(w):
    oid, _ = handoff(w)
    ref = f"delivery:{row(w, oid)['id']}"
    with pytest.raises(hr.RelayError, match="not_taken"):
        hr.confirm(w.conn, data=w.data, now=T0, ref=ref, message_ids=["1"])
    with pytest.raises(hr.RelayError, match="unknown_ref"):
        hr.confirm(w.conn, data=w.data, now=T0, ref="delivery:999", message_ids=["1"])
    with pytest.raises(hr.RelayError, match="invalid_ref"):
        hr.confirm(w.conn, data=w.data, now=T0, ref="offer:1", message_ids=["1"])
    hr.take(w.conn, data=w.data, generation=1, now=T0 + timedelta(minutes=1))
    with pytest.raises(hr.RelayError, match="too_late"):
        hr.confirm(w.conn, data=w.data, now=T0 + hr.CONFIRM_TTL + timedelta(minutes=1), ref=ref, message_ids=["1"])


def test_duplicate_message_id_across_deliveries_is_refused(w):
    _, ref1 = taken(w)
    hr.confirm(w.conn, data=w.data, now=T0 + timedelta(minutes=2), ref=ref1, message_ids=["111"])
    oid2, out = handoff(w, text="Another distinct suggestion for today.", now=T0 + timedelta(minutes=3))
    [h] = hr.take(w.conn, data=w.data, generation=1, now=T0 + timedelta(minutes=4))
    with pytest.raises(hr.RelayError, match="duplicate_message_id"):
        hr.confirm(w.conn, data=w.data, now=T0 + timedelta(minutes=5), ref=h["ref"], message_ids=["111"])
    assert row(w, oid2)["status"] == "unconfirmed"


def test_decline_is_known_unsent_and_releases_budget(w):
    oid, ref = taken(w)
    assert budget(w) == 1
    hr.decline(w.conn, data=w.data, now=T0 + timedelta(minutes=2), ref=ref, reason="quiet_time")
    r = row(w, oid)
    assert (r["status"], r["error"], r["state"]) == ("not_sent", "relay:declined:quiet_time", "expired")
    assert budget(w) == 0
    with pytest.raises(hr.RelayError, match="invalid_reason"):
        hr.decline(w.conn, data=w.data, now=T0, ref=ref, reason="Free text!")


@pytest.mark.parametrize("operation", ["take", "confirm"])
def test_lifecycle_does_not_deadlock_with_concurrent_relay_operations(w, monkeypatch, operation):
    """disable/disconnect and take/confirm acquire the store and ledger locks in the same order."""
    import threading
    import time
    if operation == "take":
        handoff(w)
        extra = {}
    else:
        _, ref = taken(w)
        extra = {"ref": ref, "message_ids": ["111"]}
    was_read = threading.Event()
    release_disable = threading.Event()
    op_started = threading.Event()
    real_read = hr._read

    def paused_read(data):
        if threading.current_thread().name == "relay-disable":
            was_read.set()
            if not release_disable.wait(5):
                raise RuntimeError("disable release timed out")
        return real_read(data)

    monkeypatch.setattr(hr, "_read", paused_read)
    result = {}

    def do_disable():
        conn = store.open_store(w.data)
        conn.execute("PRAGMA busy_timeout = 250")
        try:
            result["disable"] = hr.disable(w.data, now=T0 + timedelta(minutes=2), conn=conn)
        except Exception as exc:  # noqa: BLE001
            result["disable_error"] = exc
        finally:
            conn.close()

    def do_op():
        conn = store.open_store(w.data)
        conn.set_trace_callback(
            lambda sql: op_started.set() if sql.strip().upper().startswith("BEGIN IMMEDIATE") else None)
        try:
            if operation == "take":
                result["op"] = hr.take(conn, data=w.data, generation=1, now=T0 + timedelta(minutes=2))
            else:
                result["op"] = hr.confirm(conn, data=w.data, now=T0 + timedelta(minutes=2), **extra)
        except Exception as exc:  # noqa: BLE001
            result["op_error"] = exc
        finally:
            conn.close()

    t_disable = threading.Thread(target=do_disable, name="relay-disable")
    t_op = threading.Thread(target=do_op, name="relay-op")
    t_disable.start()
    assert was_read.wait(5), result
    t_op.start()
    assert op_started.wait(5), result
    time.sleep(0.3)
    release_disable.set()
    t_disable.join(timeout=8)
    t_op.join(timeout=8)
    assert not t_disable.is_alive() and not t_op.is_alive(), "concurrent operations deadlocked"
    assert "disable_error" not in result and "op_error" not in result, result
    assert result["disable"]["state"] == "disabled"
    if operation == "take":
        assert result["op"] == []
    else:
        assert result["op"]["state"] == "confirmed"


def test_unreported_take_becomes_unconfirmed_never_a_receipt(w):
    oid, ref = taken(w)
    hr.take(w.conn, data=w.data, generation=1, now=T0 + hr.CONFIRM_TTL + timedelta(minutes=5))
    r = row(w, oid)
    assert (r["status"], r["error"], r["message_ref"]) == ("unconfirmed", hr.UNCONFIRMED, None)
    assert budget(w) == 1


# ---------- feedback ----------

def confirmed(w):
    oid, ref = taken(w)
    hr.confirm(w.conn, data=w.data, now=T0 + timedelta(minutes=2), ref=ref, message_ids=["500", "501"])
    return oid


def fb(w, text, reply_to="500", inbound="900", now=T0 + timedelta(hours=1), ref=None):
    return hr.feedback(w.conn, data=w.data, now=now, reply_to=reply_to, inbound_id=inbound, text=text, ref=ref)


def labels(w, oid):
    return [tuple(r) for r in w.conn.execute("SELECT label, source FROM feedback WHERE offer_id = ?", (oid,))]


def test_reply_vocabulary_becomes_one_native_label(w):
    oid = confirmed(w)
    assert fb(w, "👍")["result"] == "label"
    assert labels(w, oid) == [("useful", "reply")]
    assert fb(w, "👍")["result"] == "replay"
    assert fb(w, "too much", reply_to="501", inbound="901")["label"] == "not_useful"
    assert labels(w, oid) == [("not_useful", "reply")]


@pytest.mark.parametrize("text", ["yes", "approve", "go ahead", "undo", "stop"])
def test_control_words_carry_no_authority(w, text):
    oid = confirmed(w)
    assert fb(w, text)["result"] == "no_authority" and labels(w, oid) == []


def test_unbound_expired_echo_and_free_text_are_refused(w):
    oid = confirmed(w)
    assert fb(w, "👍", reply_to="777")["result"] == "no_receipt"
    assert fb(w, "👍", inbound="500")["result"] == "echo"
    assert fb(w, "nice one, thanks")["result"] == "not_feedback"
    assert fb(w, "👍", now=T0 + hr.FEEDBACK_WINDOW + timedelta(hours=1))["result"] == "expired"
    assert labels(w, oid) == []


def test_feedback_needs_the_active_relay(w):
    confirmed(w)
    hr.disable(w.data, now=T0 + timedelta(minutes=30))
    with pytest.raises(hr.RelayError, match="not_active"):
        fb(w, "👍")


def test_confirmed_relay_deliveries_feed_native_learning(w):
    from ruby import learn  # noqa: F401 — learning reads deliveries.status = 'confirmed' + feedback labels
    oid = confirmed(w)
    shown = w.conn.execute("SELECT EXISTS (SELECT 1 FROM deliveries x WHERE x.offer_id = ? AND x.status = "
                           "'confirmed')", (oid,)).fetchone()[0]
    assert shown == 1


def test_history_is_content_free(w):
    confirmed(w)
    _, ref = taken(w, now=T0 + timedelta(minutes=10), text="A second, different suggestion.")
    hr.decline(w.conn, data=w.data, now=T0 + timedelta(minutes=12), ref=ref, reason="not_relevant")
    fb(w, "👍")
    h = hr.history(w.conn, data=w.data, now=T0 + timedelta(hours=2))
    assert [x["state"] for x in h] == ["delivered", "declined"]
    assert h[0]["label"] == "useful" and TEXT not in json.dumps(h)


def test_remove_lapses_and_uninstall_archives_relay_state(w):
    assert hr.STATE_FILE in paths.STATE_NAMES and hr.LEDGER_FILE in paths.STATE_NAMES
    assert hr.LEDGER_FILE + "-journal" in paths.STATE_NAMES
    handoff(w)
    hr.remove(w.data)
    assert hr.route(w.data) is None and not (w.data / hr.STATE_FILE).exists()
    assert provider_setup.native_present(w.data) is False


# ---------- rubyctl relay ----------

def rubyctl(home: Path, *args, stdin=b""):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("RUBY_", "HERMES_"))}
    p = subprocess.run([sys.executable, str(REPO / "rubyctl.py"), "relay", *args, "--hermes-home", str(home)],
                       input=stdin, capture_output=True, env=env, timeout=60)
    return p.returncode, json.loads(p.stdout.decode() or "{}")


def test_rubyctl_relay_round_trip(tmp_path, monkeypatch):
    home = tmp_path / "hermes"
    data = home / "profiles" / "ruby" / "workspace"
    data.parent.mkdir(parents=True)
    assert permissions.make_private_dir(data)
    monkeypatch.setenv("RUBY_DATA", str(data))
    paths.set_mode(data, "pilot", by="t", now=T0 - timedelta(days=3))
    store.open_store(data).close()
    rc, st = rubyctl(home, "status")
    assert (rc, st["state"]) == (0, "off")
    rc, st = rubyctl(home, "enable", "--host", "parent", "--platform", "discord", "--target-digest", DIGEST)
    assert (rc, st["state"]) == (0, "off") and len(st["confirm_relay"]) == 12
    rc, out = rubyctl(home, "enable", "--host", "parent", "--platform", "discord", "--target-digest", DIGEST,
                      "--confirm", "0" * 12)
    assert (rc, out) == (1, {"error": "confirm_mismatch"})
    rc, st = rubyctl(home, "enable", "--host", "parent", "--platform", "discord", "--target-digest", DIGEST,
                     "--confirm", st["confirm_relay"])
    assert (rc, st["state"]) == (0, "active")
    assert rubyctl(home, "take") == (1, {"error": "generation_required"})
    rc, out = rubyctl(home, "take", "--generation", str(st["generation"]))
    assert (rc, out) == (0, {"handoffs": []})
    rc, out = rubyctl(home, "confirm", "--ref", "delivery:1", "--message-id", "5")
    assert (rc, out) == (1, {"error": "unknown_ref"})
    rc, out = rubyctl(home, "feedback", "--reply-to", "5", "--inbound-id", "6", stdin="👍".encode())
    assert (rc, out) == (0, {"result": "no_receipt"})
    rc, out = rubyctl(home, "history")
    assert (rc, out) == (0, {"history": []})
    rc, st = rubyctl(home, "disable")
    assert st["state"] == "disabled"
    rc, st = rubyctl(home, "disconnect")
    assert (rc, st["state"]) == (0, "off")
    rc, out = rubyctl(home, "confirm", "--ref", "delivery:1", "--evidence", "host_ack", "--delivered-at", "yesterday")
    assert rc == 1


# ---------- delivery deadline, HOLD at delivery, generations, disconnect, sweeps ----------


def test_take_returns_a_prompt_deliver_by_never_past_expiry(w):
    handoff(w)
    [h] = hr.take(w.conn, data=w.data, generation=1, now=T0 + timedelta(minutes=1))
    assert datetime.fromisoformat(h["deliver_by"]) == T0 + timedelta(minutes=1) + hr.DELIVER_WINDOW
    oid = offer(w, text="Short-lived suggestion here.", now=T0 + timedelta(minutes=2))
    w.conn.execute("UPDATE offers SET expires_at = ? WHERE id = ?",
                   (store.iso(T0 + timedelta(minutes=5)), oid))
    sender.deliver_offer(w.conn, oid, data=w.data, now=T0 + timedelta(minutes=2), transport=w.t, revalidate=OK,
                         work_taint=False, channel_binding=hr.route(w.data))
    [h2] = hr.take(w.conn, data=w.data, generation=1, now=T0 + timedelta(minutes=3))
    assert datetime.fromisoformat(h2["deliver_by"]) == T0 + timedelta(minutes=5)


def test_late_delivery_is_recorded_truthfully_and_trips_a_safety_stop(w):
    oid, ref = taken(w)
    late = T0 + timedelta(minutes=1) + hr.DELIVER_WINDOW + timedelta(minutes=5)
    out = hr.confirm(w.conn, data=w.data, now=late + timedelta(minutes=1), ref=ref, evidence="host_ack",
                     delivered_at=late)
    assert out["safety_stop"] == "relay_late"
    assert row(w, oid)["status"] == "confirmed" and row(w, oid)["error"] == hr.CONFIRMED_LATE
    assert paths.hold_path(w.data).exists() and paths.load_config(w.data)["mode"] == "shadow"


def test_delivery_after_a_hold_appeared_trips_hold_violation(w):
    oid, ref = taken(w)
    hold = paths.hold_path(w.data)
    hold.write_text("owner pause")
    at = T0 + timedelta(minutes=3)
    os.utime(hold, (at.timestamp() - 30, at.timestamp() - 30))
    out = hr.confirm(w.conn, data=w.data, now=at, ref=ref, evidence="host_ack", delivered_at=at)
    assert out["safety_stop"] == "hold_violation" and row(w, oid)["error"] == hr.CONFIRMED_HELD


def test_prompt_delivery_is_plain_confirmed(w):
    oid, ref = taken(w)
    out = hr.confirm(w.conn, data=w.data, now=T0 + timedelta(minutes=30), ref=ref, evidence="host_ack",
                     delivered_at=T0 + timedelta(minutes=1, seconds=4))
    assert "safety_stop" not in out and row(w, oid)["error"] == hr.CONFIRMED
    assert not paths.hold_path(w.data).exists()


@pytest.mark.parametrize("delta", [timedelta(minutes=-5), timedelta(hours=1)])
def test_delivered_at_must_lie_between_the_take_and_now(w, delta):
    _, ref = taken(w)
    with pytest.raises(hr.RelayError, match="invalid_delivered_at"):
        hr.confirm(w.conn, data=w.data, now=T0 + timedelta(minutes=2), ref=ref, evidence="host_ack",
                   delivered_at=T0 + timedelta(minutes=1) + delta)


def test_a_withdrawn_offer_cannot_be_confirmed(w):
    oid, ref = taken(w)
    w.conn.execute("UPDATE offers SET state = 'expired' WHERE id = ?", (oid,))
    with pytest.raises(hr.RelayError, match="offer_closed"):
        hr.confirm(w.conn, data=w.data, now=T0 + timedelta(minutes=2), ref=ref, evidence="host_ack")


def test_generation_never_goes_back_even_over_an_invalid_or_deleted_file(w):
    oid, _ = handoff(w)
    old_fp = hr.route(w.data).fingerprint
    enable(w.data, host="parent", platform="discord", target_sha256="b" * 64, now=T0)
    _allow_other_read(w.data / hr.STATE_FILE)
    assert hr.status(w.data)["state"] == "invalid"
    st = enable(w.data, host="parent", platform="discord", target_sha256=DIGEST, now=T0 + timedelta(minutes=1))
    assert st["generation"] == 3 and hr.route(w.data).fingerprint != old_fp
    assert hr.take(w.conn, data=w.data, generation=3, now=T0 + timedelta(minutes=2)) == []
    hr.disconnect(w.data, now=T0 + timedelta(minutes=3), conn=w.conn)
    assert enable(w.data, host="parent", platform="discord", target_sha256=DIGEST,
                  now=T0 + timedelta(minutes=4))["generation"] == 4


def test_disable_lapses_pending_handoffs_and_gives_the_slot_back(w):
    oid, _ = handoff(w)
    assert budget(w) == 1
    out = hr.disable(w.data, now=T0 + timedelta(minutes=1), conn=w.conn)
    assert out["state"] == "disabled" and out["lapsed"] == 1
    assert row(w, oid)["status"] == "not_sent" and budget(w) == 0


def test_disconnect_frees_the_messages_role_and_closes_taken_handoffs(w):
    oid1, _ = taken(w)
    oid2, _ = handoff(w, now=T0 + timedelta(minutes=5), text="Another, separate suggestion.")
    out = hr.disconnect(w.data, now=T0 + timedelta(minutes=6), conn=w.conn)
    assert out["state"] == "off" and not provider_setup.native_present(w.data)
    assert row(w, oid1)["error"] == hr.UNCONFIRMED and row(w, oid2)["status"] == "not_sent"


def test_stale_taken_handoffs_of_an_old_generation_are_swept(w):
    oid, _ = taken(w)
    enable(w.data, host="parent", platform="discord", target_sha256="b" * 64, now=T0 + timedelta(minutes=2))
    hr.take(w.conn, data=w.data, generation=2, now=T0 + hr.CONFIRM_TTL + timedelta(minutes=5))
    assert row(w, oid)["error"] == hr.UNCONFIRMED


def test_enable_refuses_a_wrong_consent_code(w):
    with pytest.raises(hr.RelayError, match="confirm_mismatch"):
        hr.enable(w.data, host="parent", platform="discord", target_sha256="b" * 64, now=T0, confirm="0" * 12)


def test_duplicate_keys_make_the_state_invalid(w):
    (w.data / hr.STATE_FILE).write_text('{"enabled": true, "enabled": false}')
    os.chmod(w.data / hr.STATE_FILE, 0o600)
    assert hr.status(w.data)["state"] == "invalid"


def test_a_reply_cannot_anchor_itself(w):
    oid, ref = taken(w)
    hr.confirm(w.conn, data=w.data, now=T0 + timedelta(minutes=2), ref=ref, evidence="host_ack")
    assert fb(w, "👍", reply_to="900", inbound="900", ref=ref)["result"] == "receipt_mismatch"


# ---------- questions, answers, handling words ----------

def _asked(w, text="When do you want the library card renewed?", lane="personal"):
    from ruby import questions
    oid = offer(w, text=text, kind="question", lane=lane)
    questions.record_asked(w.conn, offer_id=oid, text=text, item_ref="tasks:1", lane=lane, category="routine",
                           topic="library", shadow=False, now=T0)
    assert sender.deliver_offer(w.conn, oid, data=w.data, now=T0, transport=w.t, revalidate=OK, work_taint=False,
                                channel_binding=hr.route(w.data)) == "unconfirmed"
    ref = hr.take(w.conn, data=w.data, generation=1, now=T0 + timedelta(minutes=1))[0]["ref"]
    hr.confirm(w.conn, data=w.data, now=T0 + timedelta(minutes=2), ref=ref, message_ids=["600"])
    return oid


def _qstate(w, oid):
    r = w.conn.execute("SELECT state, answer_via FROM questions WHERE offer_id = ?", (oid,)).fetchone()
    return (r["state"], r["answer_via"])


def test_native_delivery_still_refuses_business_questions(w):
    _, result = handoff(w, kind="question", lane="business")
    assert result == "refused:native:lane"


def test_relay_personal_question_with_expired_open_candidate(w):
    from test_fresh_reply_review import _lane
    oid = _asked(w, text="Which editor do you prefer, Vim or Emacs?")
    _lane(w.conn, oid, "personal", expires=store.iso(T0 + timedelta(minutes=5)))
    assert fb(w, "Emacs", reply_to="600")["result"] == "answer"
    assert fb(w, "I'd prefer Vim", reply_to="600", inbound="901")["result"] == "answer"
    assert [r[0] for r in w.conn.execute("SELECT fact FROM learned_facts")] == ["I'd prefer Vim"]


def test_status_correction_inside_window_is_not_a_fact(w):
    oid = _asked(w, text="Which editor do you prefer, Vim or Emacs?")
    assert fb(w, "Vim", reply_to="600")["result"] == "answer"
    assert fb(w, "Emacs", reply_to="600", inbound="901")["result"] == "answer"
    assert not w.conn.execute("SELECT 1 FROM learned_facts").fetchone()
    assert fb(w, "Emacs", reply_to="600", inbound="901")["result"] == "replay"


def test_relay_only_explicit_preference_corrects_a_status(w):
    oid = _asked(w, text="Which editor do you prefer, Vim or Emacs?")
    assert fb(w, "Vim", reply_to="600")["result"] == "answer"
    assert not w.conn.execute("SELECT 1 FROM learned_facts").fetchone()
    assert fb(w, "I prefer Emacs", reply_to="600", inbound="901")["result"] == "answer"
    assert fb(w, "I prefer Vim", reply_to="600", inbound="901")["result"] == "replay"
    assert fb(w, "approve", reply_to="600", inbound="902")["result"] == "no_authority"
    assert [r[0] for r in w.conn.execute("SELECT fact FROM learned_facts")] == ["I prefer Emacs"]


def test_the_owner_reply_to_a_relayed_question_becomes_its_answer_once(w):
    oid = _asked(w)
    got = fb(w, "Before Friday please", reply_to="600")
    assert got["result"] == "answer" and _qstate(w, oid) == ("answered", "relay")
    fact = w.conn.execute("SELECT fact FROM learned_facts WHERE evidence_ref LIKE '%question:%'").fetchone()
    assert fact is None  # a time for this question only
    assert fb(w, "Another reply", reply_to="600", inbound="901")["result"] == "not_feedback"   # already answered
    assert w.conn.execute("SELECT COUNT(*) FROM learned_facts WHERE evidence_ref LIKE '%question:%'").fetchone()[0] == 0


def test_an_answer_may_use_a_word_that_is_a_control_word_elsewhere(w):
    oid = _asked(w)
    assert fb(w, "yes", reply_to="600")["result"] == "answer" and _qstate(w, oid)[0] == "answered"


def test_an_emoji_label_on_a_question_is_feedback_not_an_answer(w):
    oid = _asked(w)
    assert fb(w, "👍", reply_to="600")["result"] == "label" and _qstate(w, oid)[0] == "asked"


def test_a_work_lane_question_is_never_answered(w):
    from ruby import questions
    oid = offer(w, text="Work thing?", kind="question")
    questions.record_asked(w.conn, offer_id=oid, text="Work thing?", item_ref="tasks:1", lane="work",
                           category="routine", topic="w", shadow=False, now=T0)
    assert questions.answer_for_offer(w.conn, oid, "an answer", T0) is None


def test_on_it_and_done_set_a_reply_handling_marker_and_nothing_else(w):
    oid = confirmed(w)
    got = fb(w, "on it")
    assert got["result"] == "handling" and got["state"] == "doing"
    marks = w.conn.execute("SELECT item_ref, state, source FROM handling").fetchall()
    assert [tuple(m) for m in marks] == [("tasks:1", "doing", "reply")]
    assert labels(w, oid) == []                                  # never a label, never authority
    assert fb(w, "approve", inbound="901")["result"] == "no_authority"
    assert fb(w, "on it", inbound="900")["result"] == "replay"


def test_old_unbound_poller_cannot_consume_new_destination(w):
    enabled = enable(w.data, host="parent", platform="discord", target_sha256="b" * 64, now=T0)
    oid, _ = handoff(w)
    at = T0 + timedelta(minutes=1)
    assert hr.take(w.conn, data=w.data, now=at) == []
    with pytest.raises(hr.RelayError, match="generation_mismatch"):
        hr.take(w.conn, data=w.data, now=at, generation=1)
    for wrong in (True, "2", None, 2.0):
        assert hr.take(w.conn, data=w.data, now=at, generation=wrong) == []
    assert row(w, oid)["error"] == no.PENDING
    [item] = hr.take(w.conn, data=w.data, now=at, generation=enabled["generation"])
    assert item["generation"] == 2 and item["text"] == TEXT


@pytest.mark.parametrize("command", ["stop", "APPROVE!", "undo that", "pause 2h", "go", "resume", "mute", "do it",
                                     "approve " + "x" * 220])
def test_explicit_control_never_becomes_an_answer(w, command):
    oid = _asked(w)
    assert fb(w, command, reply_to="600")["result"] == "no_authority"
    assert _qstate(w, oid)[0] == "asked"
    assert not w.conn.execute("SELECT 1 FROM learned_facts").fetchone()
    assert fb(w, "no", reply_to="600")["result"] == "answer"


@pytest.mark.parametrize("offset", [-1, 0, 1, 1000000])
def test_delivery_expiry_is_exclusive_without_skew(w, offset):
    oid, _ = handoff(w)
    expiry = T0 + timedelta(minutes=4)
    w.conn.execute("UPDATE offers SET expires_at = ? WHERE id = ?", (store.iso(expiry), oid))
    [item] = hr.take(w.conn, data=w.data, generation=1, now=T0 + timedelta(minutes=1))
    out = hr.confirm(w.conn, data=w.data, now=expiry + timedelta(minutes=1), ref=item["ref"], evidence="host_ack",
                     delivered_at=expiry + timedelta(microseconds=offset))
    assert out.get("safety_stop") == ("relay_late" if offset >= 0 else None)


@pytest.mark.parametrize("minute", [1, 2, 3, 4, 5, 6, 7])
def test_delayed_receipt_after_resume_and_expiry(w, minute):
    from ruby import controls, phone
    oid, ref = taken(w)
    def at(n):
        return T0 + timedelta(minutes=n)
    # Both pauses end at four: the phone command must not shorten an existing pause.
    assert controls.write_ui_hold(w.data, command="pause", now=at(2), expires_at=at(4))
    assert phone.write_phone_hold(w.data, command="pause", now=at(3), expires_at=at(4), source={})
    assert phone.expire_hold(w.data, at(4))
    assert controls.write_ui_hold(w.data, command="pause", now=at(6), expires_at=at(9))
    assert controls.lift_user_hold(w.data, now=at(8)) == "lifted"
    assert not paths.hold_path(w.data).exists()
    out = hr.confirm(w.conn, data=w.data, now=at(8), ref=ref, evidence="host_ack", delivered_at=at(minute))
    held = minute in (2, 3, 6, 7)
    assert out.get("safety_stop") == ("hold_violation" if held else None)
    assert row(w, oid)["error"] == (hr.CONFIRMED_HELD if held else hr.CONFIRMED)


def test_confirmation_window_starts_at_pickup(w):
    oid, ref = taken(w)
    out = hr.confirm(w.conn, data=w.data, now=T0 + hr.CONFIRM_TTL + timedelta(seconds=59), ref=ref,
                     evidence="host_ack", delivered_at=T0 + timedelta(minutes=2))
    assert out["state"] == "confirmed" and row(w, oid)["error"] == hr.CONFIRMED


@pytest.mark.parametrize("first", ["decline", "confirm", "history", "disabled_history", "take"])
def test_timeout_at_exact_take_cutoff_without_prior_sweep(w, first):
    oid, ref = taken(w)
    at = T0 + hr.CONFIRM_TTL + timedelta(minutes=1)
    if first == "decline":
        with pytest.raises(hr.RelayError, match="too_late"):
            hr.decline(w.conn, data=w.data, now=at, ref=ref, reason="busy")
    elif first == "confirm":
        with pytest.raises(hr.RelayError, match="too_late"):
            hr.confirm(w.conn, data=w.data, now=at, ref=ref, evidence="host_ack")
    elif first == "take":
        assert hr.take(w.conn, data=w.data, generation=1, now=at) == []
    else:
        if first == "disabled_history":
            hr.disable(w.data, now=T0 + timedelta(minutes=2), conn=w.conn)
        assert hr.history(w.conn, data=w.data, now=at)[0]["state"] == "unconfirmed"
    assert row(w, oid)["error"] == hr.UNCONFIRMED and budget(w) == 1


def test_no_relay_journal_for_standalone_pause_resume(data_dir):
    from ruby import controls
    assert controls.write_ui_hold(data_dir, command="pause", now=T0, expires_at=T0 + timedelta(hours=1))
    assert controls.lift_user_hold(data_dir, now=T0 + timedelta(minutes=1)) == "lifted"
    assert not (data_dir / hr.LEDGER_FILE).exists()


def test_phone_resume_retains_interval_and_fails_closed_on_journal_error(w, monkeypatch):
    from ruby import phone
    _, ref = taken(w)
    at = T0 + timedelta(minutes=2)
    assert phone.write_phone_hold(w.data, command="stop", now=at, expires_at=None, source={})
    with monkeypatch.context() as mp:
        def broken(data):
            raise OSError("unavailable")
        mp.setattr(hr, "_ledger", broken)
        with pytest.raises(OSError):
            phone.lift_phone_hold(w.data, now=at + timedelta(minutes=1))
        assert paths.hold_path(w.data).exists()
    assert phone.lift_phone_hold(w.data, now=at + timedelta(minutes=1)) == "lifted"
    assert hr.confirm(w.conn, data=w.data, now=at + timedelta(minutes=2), ref=ref, evidence="host_ack",
                      delivered_at=at)["safety_stop"] == "hold_violation"


def test_pickup_before_attempt_based_sweep_is_still_reportable(w):
    oid, ref = taken(w)
    at = T0 + hr.CONFIRM_TTL + timedelta(seconds=20)
    assert not hr.take(w.conn, data=w.data, generation=1, now=at)
    assert hr.history(w.conn, data=w.data, now=at)[0]["state"] == "taken"
    assert hr.decline(w.conn, data=w.data, now=at, ref=ref, reason="busy")["state"] == "declined"
    assert row(w, oid)["status"] == "not_sent" and budget(w) == 0

"""Ruby over iMessage (imsg): every outbound surface keeps its gates and goes through one journaled, owner-bound,
single-attempt channel; Telegram is an explicit fallback only on definitive no-send evidence; replies bind to the
exact registered GUID. Synthetic binding, fake ``imsg rpc`` at the subprocess boundary, invented Telegram."""
from __future__ import annotations

import importlib.util
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from imsg_helpers import CHAT_GUID, HANDLE, MAY_HAVE, NOT_STARTED, FakeImsg, sms_status, write_binding
from s17_helpers import USER
from send_helpers import CHAT, Boom, FakeTelegram, write_env

REPO = Path(__file__).resolve().parents[1]
T0 = datetime.fromisoformat("2026-11-27T09:00:00-05:00")


@pytest.fixture
def world(tmp_path, monkeypatch):
    from ruby import paths, store
    from ruby.hands import queue as hq
    home = tmp_path / "profiles" / "ruby"
    data = home / "workspace"
    data.mkdir(parents=True)
    monkeypatch.setenv("RUBY_DATA", str(data))
    for k in ("RUBY_MODE", "RUBY_NOW", "RUBY_GPU_LEASE", "RUBY_PACKAGE_DIR"):
        monkeypatch.delenv(k, raising=False)
    root = tmp_path / "hands" / "workspace" / "queue"
    hq.ensure(root)
    monkeypatch.setenv("RUBY_HANDS_QUEUE", str(root))
    paths.set_mode(data, "pilot", by="t", now=T0 - timedelta(days=1))
    write_env(home)
    with (home / ".env").open("a") as fh:
        fh.write(f"TELEGRAM_ALLOWED_USERS={USER}\n")
    store.open_store(data).close()
    fake = FakeImsg(tmp_path / "imsgfake", monkeypatch)
    return SimpleNamespace(home=home, data=data, root=root, fake=fake, tmp=tmp_path)


def _offer(conn, text="A task offer", ref="todoist:101"):
    from ruby import store
    return store.create_offer(conn, tag=store.next_offer_tag(conn), lane="personal", item_ref=ref, text=text, now=T0,
                              band="weekday", expires_at=T0 + timedelta(hours=8))


def _deliver(conn, w, oid, transport=None, now=T0):
    from ruby import sender
    from ruby.validate import Verdict
    # R6 r3 recorded pin edit: hand-made offers (no model call): work_taint=False; a WORK-lane offer is still iMessage-only
    # by its lane (an unknown taint would be treated as WORK: fail closed)
    return sender.deliver_offer(conn, oid, data=w.data, now=now, transport=transport or Boom(),
                                revalidate=lambda x: Verdict(True), work_taint=False)


def _ask(conn, oid):
    from ruby import acting
    return acting.create_proposal(conn, kind="judge", action_type="todoist.reschedule", level="ask",
                                  plan=[{"id": "101", "seen": "0123456789abcdef", "due_date": "2026-11-30"}],
                                  origin_lane="personal", offer_id=oid, now=T0, reason_ref="todoist:101",
                                  evidence_sources=["todoist"])


def _delivery(conn, oid):
    return dict(conn.execute("SELECT transport, status, chat_id, message_ref FROM deliveries WHERE offer_id = ?",
                             (oid,)).fetchone())


def pointer_source(mid):
    import hashlib
    return {"chat_id": "imsg:" + hashlib.sha256(CHAT_GUID.encode()).hexdigest()[:32], "message_id": "imsg:" + mid,
            "user_id": "imsg:" + hashlib.sha256(HANDLE.encode()).hexdigest()[:32]}


def grants(root):
    return [json.loads(p.read_text()) for p in sorted((root / "grants").glob("*.json"))]


def _ledger(w):
    sys.path.insert(0, str(REPO))
    from ruby.imsgcore import ledger
    return ledger, ledger.open_ledger(w.data / "imsg" / "ledger.sqlite")


# ---------- binding / credentials ----------

def test_binding_makes_imessage_primary_and_ruby_owner(world):
    from ruby import sender
    write_binding(world.home, world.fake)
    creds = sender.load_credentials(world.home)
    assert creds.channel == "imessage" and creds.chat_id == CHAT_GUID and HANDLE not in repr(creds)


@pytest.mark.parametrize("over", [{"prefix": "ASSISTANT"}, {"owner": "assistant"}, {"chat_guid": f"SMS;-;{HANDLE}"},
                                  {"allowed_sender": "x@example.invalid"}])
def test_invalid_binding_fails_closed_never_silently_telegram(world, over):
    from ruby import sender, store
    write_binding(world.home, world.fake, **over)
    with pytest.raises(sender.CredentialsError):
        sender.load_credentials(world.home)
    conn = store.open_store(world.data)
    tg = FakeTelegram()
    assert _deliver(conn, world, _offer(conn), transport=tg) == "refused:no_credentials"
    assert tg.calls == [] and world.fake.calls("send") == []


def test_no_binding_keeps_telegram_exactly_as_before(world):
    from ruby import store
    conn = store.open_store(world.data)
    tg = FakeTelegram()
    oid = _offer(conn)
    assert _deliver(conn, world, oid, transport=tg) == "confirmed"
    assert tg.texts()[0].startswith("[H") and _delivery(conn, oid)["transport"] == "telegram"


# ---------- outbound ----------

def test_offer_goes_out_once_over_imessage_with_exact_prefix_and_owned_guid(world):
    from ruby import store
    write_binding(world.home, world.fake)
    world.fake.set({"send": {"ok": "G-OFFER"}})
    conn = store.open_store(world.data)
    oid = _offer(conn)
    before = conn.execute("SELECT COUNT(*) FROM send_ledger").fetchone()[0]
    assert _deliver(conn, world, oid) == "confirmed"
    texts = world.fake.texts()
    assert len(texts) == 1 and texts[0].startswith("RUBY [H") and "A task offer" in texts[0]
    assert _delivery(conn, oid) == {"transport": "imessage", "status": "confirmed", "chat_id": CHAT_GUID,
                                    "message_ref": "G-OFFER"}
    assert conn.execute("SELECT COUNT(*) FROM send_ledger").fetchone()[0] == before + 1      # one global budget unit
    ledger, lconn = _ledger(world)
    assert dict(ledger.owner_of(lconn, "G-OFFER"))["owner"] == "ruby"


def test_ambiguous_send_is_unconfirmed_never_retried_or_fallen_back(world):
    from ruby import store
    write_binding(world.home, world.fake, fallback="telegram")
    world.fake.set({"send": {"error": MAY_HAVE}})
    conn = store.open_store(world.data)
    oid = _offer(conn)
    tg = Boom()
    assert _deliver(conn, world, oid, transport=tg) == "unconfirmed"
    assert tg.calls == [] and len(world.fake.calls("send")) == 1
    assert _deliver(conn, world, oid, transport=tg).startswith("refused:state_")
    assert len(world.fake.calls("send")) == 1


def test_delayed_confirmation_is_adopted_and_then_a_bound_go_grants(world, monkeypatch):
    from ruby import sender, store
    write_binding(world.home, world.fake)
    world.fake.set({"send": {"error": MAY_HAVE}})
    conn = store.open_store(world.data)
    oid = _offer(conn)
    assert _deliver(conn, world, oid) == "unconfirmed"
    pid = _ask(conn, oid)
    sent = world.fake.texts()[0]
    world.fake.set({"history": [{"id": 50, "chat_id": 7, "chat_guid": CHAT_GUID, "is_group": False, "guid": "G-LATE",
                                 "sender": "", "is_from_me": True, "text": sent,
                                 "created_at": "2026-11-27T14:00:01Z"}]})
    out = sender.reconcile_imsg(conn, world.data, T0 + timedelta(minutes=2))
    assert out["adopted"] == 1 and len(world.fake.calls("send")) == 1
    assert _delivery(conn, oid)["status"] == "confirmed" and _delivery(conn, oid)["message_ref"] == "G-LATE"
    hook = _hook(world, monkeypatch)
    world.fake.set({"send": {"ok": "G-CONF"}})
    res = hook.call(_ev("go", reply_to="G-LATE", mid="A1B2C3D4-0001"), T0 + timedelta(minutes=3))
    assert res == {"action": "skip", "reason": "ruby_consent"}
    g = grants(world.root)
    assert len(g) == 1 and g[0]["source"] == pointer_source("A1B2C3D4-0001")
    assert HANDLE not in json.dumps(g)                                       # pointer-only provenance
    assert conn.execute("SELECT status FROM proposals WHERE id = ?", (pid,)).fetchone()[0] != "offered"
    assert world.fake.texts()[-1].startswith("RUBY ")                                  # confirmation, prefixed


def test_definitive_not_started_falls_back_to_telegram_once_and_records_the_real_chat(world):
    from ruby import paths, store
    write_binding(world.home, world.fake, fallback="telegram")
    world.fake.set({"send": {"error": NOT_STARTED}})
    conn = store.open_store(world.data)
    oid = _offer(conn)
    tg = FakeTelegram()
    assert _deliver(conn, world, oid, transport=tg) == "confirmed"
    assert len(tg.calls) == 1 and tg.texts()[0].startswith("RUBY [H")
    d = _delivery(conn, oid)
    assert d["transport"] == "telegram" and d["chat_id"] == CHAT and d["status"] == "confirmed"
    assert not paths.hold_path(world.data).exists()                     # the fallback chat is not a wrong recipient


def test_not_started_without_fallback_sends_nowhere(world):
    from ruby import store
    write_binding(world.home, world.fake)
    world.fake.set({"send": {"error": NOT_STARTED}})
    conn = store.open_store(world.data)
    tg = Boom()
    assert _deliver(conn, world, _offer(conn), transport=tg) == "unconfirmed" and tg.calls == []


def test_sms_service_row_is_a_stop_and_never_a_fallback(world):
    from ruby import paths, store
    write_binding(world.home, world.fake, fallback="telegram")
    world.fake.set({"send": {"ok": "G-SMS"}, "status": {"G-SMS": sms_status("G-SMS")}})
    conn = store.open_store(world.data)
    tg = Boom()
    assert _deliver(conn, world, _offer(conn), transport=tg) == "unconfirmed"
    assert tg.calls == [] and paths.hold_path(world.data).exists()


def test_hold_during_dispatch_sends_on_no_channel(world, monkeypatch):
    from ruby import paths, store
    write_binding(world.home, world.fake, fallback="telegram")
    conn = store.open_store(world.data)
    real = store.claim_send

    def claim_then_hold(*a, **k):
        did = real(*a, **k)
        paths.hold_path(world.data).write_text("{}")
        return did
    monkeypatch.setattr(store, "claim_send", claim_then_hold)
    tg = Boom()
    assert _deliver(conn, world, _offer(conn), transport=tg).startswith("refused:held")
    assert world.fake.calls("send") == [] and tg.calls == []


def test_phone_hold_between_claim_and_send_is_caught_by_the_channel_gate(world):
    from ruby import phone, sender, store
    write_binding(world.home, world.fake, fallback="telegram")
    conn = store.open_store(world.data)
    creds = sender.load_credentials(world.home)
    phone.write_phone_hold(world.data, command="stop", now=T0, expires_at=None,
                           source={"chat_id": CHAT_GUID, "message_id": "1", "user_id": HANDLE})
    res = sender.send_text(creds, "x", Boom(), now=T0, data=world.data)
    assert not res.confirmed and res.reason.startswith("gate:") and world.fake.calls("send") == []
    conn.close()


# ---------- inbound via ruby_feedback (platform imsg) ----------

class FakeCtx:
    def __init__(self):
        self.hooks = {}

    def register_hook(self, name, cb):
        self.hooks.setdefault(name, []).append(cb)

    def __getattr__(self, name):
        raise AssertionError(f"plugin used ctx.{name}")       # no tools, no commands: six-tool restriction intact


def _hook(world, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(world.home))
    monkeypatch.setenv("RUBY_PACKAGE_DIR", str(REPO / "ruby"))
    name = f"ruby_feedback_imsg_{id(world)}"
    spec = importlib.util.spec_from_file_location(name, REPO / "plugins" / "ruby_feedback" / "__init__.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    ctx = FakeCtx()
    mod.register(ctx)
    mod.TRANSPORT = Boom()                               # Telegram must not be reached for imsg confirmations
    cb = ctx.hooks["pre_gateway_dispatch"][0]

    def call(ev, at):
        monkeypatch.setenv("RUBY_NOW", at.isoformat())
        return cb(event=ev, gateway=object(), session_store=None)
    return SimpleNamespace(call=call, mod=mod)


def _ev(text, *, reply_to=None, mid="IN-0", user=HANDLE, chat=CHAT_GUID):
    src = SimpleNamespace(platform=SimpleNamespace(value="imsg"), chat_id=chat, chat_type="dm", is_bot=False,
                          profile=None, user_id=user)
    return SimpleNamespace(text=text, source=src, reply_to_message_id=reply_to, internal=False, message_id=mid)


def _sent_ask(world, guid="G-ASK"):
    from ruby import store
    world.fake.set({"send": {"ok": guid}})
    conn = store.open_store(world.data)
    oid = _offer(conn)
    assert _deliver(conn, world, oid) == "confirmed"
    return conn, oid, _ask(conn, oid)


def test_go_bound_to_rubys_exact_guid_grants_once(world, monkeypatch):
    write_binding(world.home, world.fake)
    conn, oid, pid = _sent_ask(world)
    hook = _hook(world, monkeypatch)
    world.fake.set({"send": {"ok": "G-C1"}})
    assert hook.call(_ev("go", reply_to="G-ASK", mid="A1B2C3D4-0001"), T0 + timedelta(minutes=2)) == \
        {"action": "skip", "reason": "ruby_consent"}
    assert len(grants(world.root)) == 1
    hook.call(_ev("go", reply_to="G-ASK", mid="A1B2C3D4-0002"), T0 + timedelta(minutes=3))       # second go: nothing new
    assert len(grants(world.root)) == 1


def test_assistant_owned_or_unknown_reply_never_reaches_ruby(world, monkeypatch):
    write_binding(world.home, world.fake)
    conn, oid, pid = _sent_ask(world)
    ledger, lconn = _ledger(world)
    ledger.register_owned(lconn, guid="G-ASSISTANT", owner="assistant", chat_guid=CHAT_GUID, intent_id=None,
                          correlation=None, now=T0)
    hook = _hook(world, monkeypatch)
    sends = len(world.fake.calls("send"))
    for rt in ("G-ASSISTANT", "G-NOBODY"):
        assert hook.call(_ev("go", reply_to=rt, mid=f"A1B2C3D4-{rt[-4:]}"), T0 + timedelta(minutes=2)) == \
            {"action": "skip", "reason": "ruby_imsg_unbound"}
    assert grants(world.root) == [] and len(world.fake.calls("send")) == sends


def test_spoofed_sender_or_chat_is_not_the_user(world, monkeypatch):
    write_binding(world.home, world.fake)
    _sent_ask(world)
    hook = _hook(world, monkeypatch)
    for ev in (_ev("RUBY go", reply_to="G-ASK", user="other@example.invalid"),
               _ev("go", reply_to="G-ASK", chat=f"SMS;-;{HANDLE}")):
        assert hook.call(ev, T0 + timedelta(minutes=2)) == {"action": "skip", "reason": "ruby_imsg_unbound"}
    assert grants(world.root) == []


def test_plain_generic_go_clarifies_once_and_never_grants(world, monkeypatch):
    write_binding(world.home, world.fake, plain_owner=True)
    _sent_ask(world)
    hook = _hook(world, monkeypatch)
    world.fake.set({"sends": [{"ok": "G-CL1"}, {"ok": "G-CL2"}]})
    n = len(world.fake.calls("send"))
    assert hook.call(_ev("go", mid="A1B2C3D4-00P1"), T0 + timedelta(minutes=2)) == {"action": "skip",
                                                                             "reason": "ruby_clarify"}
    assert len(world.fake.calls("send")) == n + 1 and world.fake.texts()[-1].startswith("RUBY ")
    assert hook.call(_ev("yes", mid="A1B2C3D4-00P2"), T0 + timedelta(minutes=3)) == {"action": "skip",
                                                                              "reason": "ruby_clarify"}
    assert len(world.fake.calls("send")) == n + 1 and grants(world.root) == []            # no repeat


def test_plain_stop_over_imessage_holds_and_confirms_prefixed(world, monkeypatch):
    write_binding(world.home, world.fake, plain_owner=True)
    from ruby import store
    store.open_store(world.data).close()
    hook = _hook(world, monkeypatch)
    world.fake.set({"send": {"ok": "G-STOP"}})
    assert hook.call(_ev("stop", mid="A1B2C3D4-00S1"), T0) == {"action": "skip", "reason": "ruby_control"}
    assert (world.data / "HOLD").exists() and world.fake.texts()[-1].startswith("RUBY ")


def test_concurrent_assistant_and_ruby_pending_actions_stay_separate(world, monkeypatch):
    from ruby import store
    write_binding(world.home, world.fake)
    conn, oid, pid = _sent_ask(world, guid="G-RUBY-ASK")
    ledger, lconn = _ledger(world)
    ledger.register_owned(lconn, guid="G-ASSISTANT-ASK", owner="assistant", chat_guid=CHAT_GUID, intent_id=None,
                          correlation=None, now=T0)
    hook = _hook(world, monkeypatch)
    world.fake.set({"send": {"ok": "G-C9"}})
    hook.call(_ev("go", reply_to="G-ASSISTANT-ASK", mid="A1B2C3D4-00F1"), T0 + timedelta(minutes=2))
    assert grants(world.root) == []
    hook.call(_ev("go", reply_to="G-RUBY-ASK", mid="A1B2C3D4-00R1"), T0 + timedelta(minutes=3))
    g = grants(world.root)
    assert len(g) == 1 and g[0]["source"]["message_id"] == "imsg:A1B2C3D4-00R1"
    assert store.open_store(world.data).execute("SELECT COUNT(*) FROM grants_issued").fetchone()[0] == 1


# ---------- vendored core parity ----------

def test_vendored_imsgcore_matches_its_manifest_and_the_standalone_repo():
    import hashlib
    core = REPO / "ruby" / "imsgcore"
    manifest = dict(line.split("  ")[::-1] for line in (core / "SHA256SUMS").read_text().splitlines() if line)
    files = sorted(p.name for p in core.glob("*.py"))
    assert sorted(manifest) == files
    for name in files:
        assert hashlib.sha256((core / name).read_bytes()).hexdigest() == manifest[name]
    import os
    plugin = os.environ.get("RUBY_IMSG_PLUGIN_DIR")
    sibling = (Path(plugin) if plugin else REPO.parent / "ruby-imsg" / "ruby_imsg") / "imsgcore"
    if not sibling.is_dir():
        pytest.skip("no standalone ruby_imsg plugin to compare (set RUBY_IMSG_PLUGIN_DIR)")
    assert sorted(p.name for p in sibling.glob("*.py")) == files
    for name in files:
        assert (sibling / name).read_bytes() == (core / name).read_bytes(), name


# ---------- executor authority across channels ----------

def test_executor_accepts_an_imessage_grant_only_when_its_pointer_source_is_configured(world, monkeypatch):
    from ruby.hands import authority
    write_binding(world.home, world.fake)
    _sent_ask(world)
    hook = _hook(world, monkeypatch)
    world.fake.set({"send": {"ok": "G-CX"}})
    hook.call(_ev("go", reply_to="G-ASK", mid="A1B2C3D4-00X1"), T0 + timedelta(minutes=2))
    (g,) = grants(world.root)
    path = world.root / "grants" / f"{g['grant_id']}.json"
    doc = next(json.loads(p.read_text()) for p in (world.root / "incoming").glob("*.json"))
    at = T0 + timedelta(minutes=3)
    tg = {"chat_id": CHAT, "user_ids": [USER]}
    im = {"chat_id": pointer_source("x")["chat_id"], "user_ids": [pointer_source("x")["user_id"]]}
    assert authority.validate_grant(path, g, doc, at, source_cfg=tg, stop=None) == "grant:source"
    assert authority.validate_grant(path, g, doc, at, source_cfg=[tg, im], stop=None) == "ok"
    assert authority.validate_grant(path, g, doc, T0 + timedelta(hours=3), source_cfg=[tg, im],
                                    stop=None) == "grant:expired"


def test_mixed_channel_source_is_malformed():
    from ruby.hands import authority
    assert not authority.check_source({"chat_id": CHAT, "message_id": "imsg:A1B2C3D4", "user_id": USER})
    assert authority.check_source({"chat_id": CHAT, "message_id": "901", "user_id": USER})


def test_output_reply_is_not_consent(world, monkeypatch):
    write_binding(world.home, world.fake)
    conn, oid, pid = _sent_ask(world)
    hook = _hook(world, monkeypatch)
    for i, text in enumerate(("👍", "That was not helpful.")):
        result = hook.call(_ev(text, reply_to="G-ASK", mid=f"A1B2C3D4-000{i}"), T0 + timedelta(minutes=2))
        assert result == {"action": "skip", "reason": "ruby_feedback"}
        row = conn.execute("SELECT label, source FROM feedback WHERE offer_id=?", (oid,)).fetchone()
        assert tuple(row) == (("useful", "not_useful")[i], "reply")
    assert not grants(world.root)

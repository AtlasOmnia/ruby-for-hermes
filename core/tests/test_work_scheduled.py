"""#38 part 1: WORK and personal items apart on Ruby's own scheduled message flow.

Every case goes through a scheduled entry point (``tick.run``: check, brief, day plan; ``followups.step``: the support
step's follow-ups; ``digest.run``: the digest job). Invented data only; Telegram is a fake transport that also answers
``getChat``; nothing reaches the network. The permission is written with the round-1 API (exact identity, disclosure,
confirmation), so these bytes also run unchanged on the first-round commit for the red check.
"""
from __future__ import annotations

import json
import types
from datetime import timedelta
from pathlib import Path

import pytest

from conftest import et
from judge_helpers import ROUTER_CFG, collectors, decision, make_router, ready_script, task
from router_helpers import FakeClock
from rhythm_helpers import Routed, rdoc, setup as rsetup, q
from send_helpers import CHAT, TOKEN, Boom, FakeTelegram, write_env
from ruby import paths, router, store, tick
from ruby import work_channels as wc
from ruby.channel_contract import Channel, ChannelCapabilities, ChannelIdentity

DAY = "2026-11-23"
MORNING = et(2026, 11, 23, 8)          # Monday: the brief slot
CHECK = et(2026, 11, 23, 9)
PERSONAL = task(1, DAY, title="Renew library card")
WORK = task(2, DAY, lane="work", title="Invented staffing sheet")
LOCAL = dict(task(3, DAY, title="Invented clinic paperwork"), local_only=True)
BOT = TOKEN.split(":", 1)[0]
CAPS = ChannelCapabilities(private_chat=True, fixed_destination=True, confirmed_destination=True, full_text=True,
                           delivery_outcome=True, verified_replies=True, reactions=True)


class TG(FakeTelegram):
    """Fake Bot API: ``getChat`` answers Telegram's own chat data; every other call is ``sendMessage``."""

    def __init__(self, kind="private", chat=CHAT, on_lookup=None):
        super().__init__()
        self.kind, self.chat, self.lookups, self.on_lookup = kind, chat, [], on_lookup

    def __call__(self, url, payload, timeout):
        if url.endswith("/getChat"):
            self.lookups.append(dict(payload))
            if self.on_lookup:
                self.on_lookup(len(self.lookups))
            return 200, json.dumps({"ok": True, "result": {"id": int(self.chat), "type": self.kind}}).encode()
        return super().__call__(url, payload, timeout)


def ident(data, chat=CHAT, bot=BOT):
    return ChannelIdentity("telegram", profile=data.parent.name, account=bot, owner=chat, destination=chat)


def grant(data, identity=None, enabled=True):
    conn = store.open_store(data)
    try:
        ch = Channel(identity or ident(data), CAPS, current=True)
        wc.change(conn, ch, enabled=enabled, now=et(2026, 11, 20, 12),
                  confirmation=wc.preview(conn, ch)["confirmation"] if enabled else None)
    finally:
        conn.close()


def brief(data, recs, docs, tg, host=None):
    clock = FakeClock()
    scripted = Routed(rhythm_docs=docs)
    r = router.Router(dict(ROUTER_CFG), transport=scripted, clock=clock.monotonic, sleep=clock.sleep)
    tick.run(now=MORNING, collectors=collectors(recs), judge_router=r, clock=clock.monotonic, transport=tg,
             **({"host": host} if host is not None else {}))
    return q(data, "SELECT outcome, reason, text FROM rhythm_runs ORDER BY id")[0], scripted


def check(data, recs, ref, text, tg, at=CHECK, host=None):
    paths.set_mode(data, "pilot", by="test", now=at - timedelta(days=3))
    r, model, clock = make_router(ready_script(decision("offer", ref, text)))
    rec = tick.run(now=at, collectors=collectors(recs), judge_router=r, clock=clock.monotonic, transport=tg,
                   **({"host": host} if host is not None else {}))
    return rec, model


BOTH = [("todoist:1", "The library card renewal is due today."), ("todoist:2", "The staffing sheet is due today.")]


# ---------- 1. WORK filtered per item before composition; personal goes out ----------

def test_brief_without_permission_sends_the_personal_part_and_never_shows_work(data_dir):
    rsetup(data_dir)
    tg = TG()
    row, scripted = brief(data_dir, {"todoist": [PERSONAL, WORK]}, [rdoc("brief", BOTH[:1])], tg)
    assert row["outcome"] == "sent", row
    assert "staffing" not in scripted.rhythm_user() and "staffing" not in " ".join(tg.texts())
    assert "library card" in tg.texts()[0] and tg.lookups == []        # never opted in: no extra request


def test_check_without_permission_sends_the_personal_reminder(data_dir):
    rsetup(data_dir, rhythm_mode="off")
    tg = TG()
    rec, model = check(data_dir, {"todoist": [PERSONAL, WORK]}, "todoist:1", "Renew the library card today.", tg)
    assert rec["reason"] == "sent", rec["reason"]
    assert "staffing" not in str(model.posts()) and len(tg.texts()) == 1 and tg.lookups == []


def test_only_work_items_mean_a_quiet_check_not_a_held_one(data_dir):
    rsetup(data_dir, rhythm_mode="off")
    tg = TG()
    rec, model = check(data_dir, {"todoist": [WORK]}, "todoist:2", "Finish the staffing sheet.", tg)
    assert (rec["decision"], rec["reason"]) == ("gated_silent", "all_work_excluded") and not model.posts()
    assert tg.calls == []


# ---------- 2. Telegram carries WORK once allowed for the exact bot, chat and user ----------

def test_brief_with_permission_carries_work_on_ruby_s_own_bot(data_dir):
    rsetup(data_dir)
    grant(data_dir)
    tg = TG()
    row, scripted = brief(data_dir, {"todoist": [PERSONAL, WORK]}, [rdoc("brief", BOTH)], tg)
    assert row["outcome"] == "sent", row
    text, = tg.texts()
    assert "staffing sheet" in text and "library card" in text
    assert tg.lookups and all(x == {"chat_id": CHAT} for x in tg.lookups)    # Telegram's own private-chat proof


def test_check_with_permission_carries_a_work_offer(data_dir):
    rsetup(data_dir, rhythm_mode="off")
    grant(data_dir)
    tg = TG()
    rec, _ = check(data_dir, {"todoist": [PERSONAL, WORK]}, "todoist:2", "Finish the staffing sheet today.", tg)
    assert rec["reason"] == "sent", rec["reason"]
    assert len(tg.texts()) == 1 and q(data_dir, "SELECT lane FROM offers")[0]["lane"] == "work"
    assert q(data_dir, "SELECT transport, chat_id, status FROM deliveries") == [
        {"transport": "telegram", "chat_id": CHAT, "status": "confirmed"}]


def test_permission_is_read_again_right_before_sending(data_dir):
    rsetup(data_dir, rhythm_mode="off")
    grant(data_dir)

    def revoke(n):
        if n == 2:                        # after composition, before the send: the user turns it off
            grant(data_dir, enabled=False)
    tg = TG(on_lookup=revoke)
    rec, _ = check(data_dir, {"todoist": [PERSONAL, WORK]}, "todoist:2", "Finish the staffing sheet today.", tg)
    assert rec["reason"].startswith("send_refused:"), rec["reason"]
    assert tg.texts() == []                                 # never sent, and no fallback to any other path


@pytest.mark.parametrize("kind, chat", [("group", CHAT), ("supergroup", CHAT), ("private", "777")])
def test_telegram_s_own_data_must_prove_the_private_chat(data_dir, kind, chat):
    rsetup(data_dir)
    grant(data_dir)
    tg = TG(kind=kind, chat=chat)
    row, scripted = brief(data_dir, {"todoist": [PERSONAL, WORK]}, [rdoc("brief", BOTH[:1])], tg)
    assert row["outcome"] == "sent" and "staffing" not in scripted.rhythm_user() + " ".join(tg.texts())


@pytest.mark.parametrize("change", ["bot", "chat"])
def test_a_changed_bot_or_chat_has_no_permission(data_dir, change):
    rsetup(data_dir)
    grant(data_dir)
    if change == "bot":
        write_env(data_dir.parent, token="123456789:***")
    else:
        write_env(data_dir.parent, chat="515151")
    tg = TG(chat="515151" if change == "chat" else CHAT)
    row, scripted = brief(data_dir, {"todoist": [PERSONAL, WORK]}, [rdoc("brief", BOTH[:1])], tg)
    assert row["outcome"] == "sent" and "staffing" not in scripted.rhythm_user() and tg.lookups == []


def test_a_group_home_chat_is_refused_for_work(data_dir):
    rsetup(data_dir)
    write_env(data_dir.parent, chat="-1001234567")
    grant(data_dir, ident(data_dir, chat="-1001234567"))
    tg = TG(kind="supergroup", chat="-1001234567")
    row, scripted = brief(data_dir, {"todoist": [PERSONAL, WORK]}, [rdoc("brief", BOTH[:1])], tg)
    assert row["outcome"] == "sent" and "staffing" not in scripted.rhythm_user() and tg.lookups == []


def test_local_only_stays_off_telegram_even_with_work_permission(data_dir):
    rsetup(data_dir)
    grant(data_dir)
    tg = TG()
    row, scripted = brief(data_dir, {"todoist": [PERSONAL, LOCAL]}, [rdoc("brief", BOTH[:1])], tg)
    assert row["outcome"] == "sent" and "clinic" not in scripted.rhythm_user() + " ".join(tg.texts())


# ---------- day plan (tick -> Day Driver -> Live.send) ----------

def _dayplan(data_dir, tg, mode="private"):
    from dayplan_helpers import Routed as DRouted, World, cal, item, run, t, task as dtask
    from test_dayplan_live import live
    live(data_dir)
    cfg = json.loads((data_dir / "config.json").read_text())
    cfg["dayplan"]["work_message_titles"] = mode
    (data_dir / "config.json").write_text(json.dumps(cfg))
    world = World()
    world.add(cal("busy", DAY + "T08:00:00-05:00", end=DAY + "T09:00:00-05:00"))
    row = world.add(dtask(9, DAY, lane="work", title="File orange swatches"))
    world.add(dtask(4, DAY, title="Water plants"))
    row.update(fetched_at=store.iso(t(8)))
    run(t(8), world, DRouted(plans=[{"items": [item(row["ref"]), item("todoist:4")]}]), tg)
    return tg.texts()


def test_day_plan_on_telegram_keeps_the_pointer_without_permission(data_dir, queues):
    texts = _dayplan(data_dir, TG())
    assert len(texts) == 1 and "Water plants" in texts[0] and "swatches" not in texts[0]


def test_day_plan_carries_the_work_title_on_telegram_after_permission(data_dir, queues):
    grant(data_dir)
    texts = _dayplan(data_dir, TG())
    assert len(texts) == 1 and "Water plants" in texts[0] and "“File orange swatches”" in texts[0]


# ---------- follow-ups (the support step's followups.step -> send_support) ----------

def _followups(data_dir, tg):
    from ruby import followups
    rsetup(data_dir, rhythm_mode="off")
    followups.set_mode(data_dir, "live", by="test", now=et(2026, 11, 20, 12))
    conn = store.open_store(data_dir)
    try:
        due = et(2026, 11, 23, 17)
        followups.agree(conn, kind="reset", ref="todoist:2", lane="work", title="Invented staffing sheet", due_at=due,
                        now=et(2026, 11, 23, 12, 5))
        followups.agree(conn, kind="reset", ref="todoist:1", lane="personal", title="Renew library card", due_at=due,
                        now=et(2026, 11, 23, 12, 6))
        snap = {"records": [PERSONAL, WORK], "coverage": [{"source": "todoist", "ok": True},
                                                         {"source": "calendar", "ok": True}]}
        for at in (due, due + timedelta(minutes=30), due + timedelta(minutes=60)):   # one follow-up per tick
            followups.step(conn, data=data_dir, cfg=paths.load_config(data_dir), snap=snap, now=at, transport=tg,
                           label="WORK")
    finally:
        conn.close()
    return {r["lane"]: (r["state"], r["message_id"]) for r in q(data_dir, "SELECT lane, state, message_id FROM followups")}


DELIVERED = ("sent", "reminded")


def test_work_follow_up_never_holds_the_personal_one(data_dir):
    tg = TG()
    states = _followups(data_dir, tg)
    assert states["personal"][0] in DELIVERED and states["work"] == ("deferred", None), states
    assert "library card" in tg.texts()[0] and tg.lookups == []


def test_work_follow_up_goes_to_telegram_after_permission(data_dir):
    grant(data_dir)
    tg = TG()
    states = _followups(data_dir, tg)
    assert all(st in DELIVERED and mid for st, mid in states.values()), states
    assert tg.lookups


# ---------- digest (the digest job's digest.run) ----------

def _digest(data_dir, tg):
    from ruby import digest
    from test_digest import seed_offer
    write_env(data_dir.parent)
    conn = store.open_store(data_dir)
    try:
        seed_offer(conn, et(2026, 11, 23, 9))
        seed_offer(conn, et(2026, 11, 23, 10), text="The staffing sheet is due today.", item_ref="todoist:2",
                   lane="work", records=[WORK])
        out = digest.run(conn, data_dir, et(2026, 11, 23, 21), trigger="scheduled", transport=tg, silent_samples=0)
        alerts = [dict(r) for r in conn.execute("SELECT reason FROM send_alerts")]
        claims = [dict(r) for r in conn.execute("SELECT offer_id, state FROM digest_items")]
    finally:
        conn.close()
    return out, alerts, claims


def test_digest_leaves_a_work_line_out_before_composing(data_dir):
    out, alerts, claims = _digest(data_dir, tg := TG())
    assert out["posted"] == 1 and len(tg.texts()) == 1 and "library card" in tg.texts()[0]
    assert alerts == [] and [c["offer_id"] for c in claims] == [1]     # never claimed, never reported as held


def test_digest_work_line_goes_to_telegram_after_permission(data_dir):
    grant(data_dir)
    out, alerts, _ = _digest(data_dir, tg := TG())
    assert out["posted"] == 2 and any("staffing" in t for t in tg.texts()) and alerts == []


@pytest.fixture
def queues(tmp_path, monkeypatch):
    from ruby.hands import queue as hqueue
    calq, handq = tmp_path / "ruby-requests", tmp_path / "hands-queue"
    hqueue.ensure(calq)
    hqueue.ensure(handq)
    monkeypatch.setenv("RUBY_CALENDAR_QUEUE", str(calq))
    monkeypatch.setenv("RUBY_HANDS_QUEUE", str(handq))
    return calq, handq


# ---------- 4 + 5. a host full-text route (the part-2 hook): an invented minimum channel ----------

class Minimum:
    """An invented channel that meets only the minimum (one-way unless ``replies``), supplied by a trusted host."""

    def __init__(self, data, replies=False):
        self.sent, self.reads = [], 0
        self.identity = ChannelIdentity("examplechat", profile="ruby", account="bot-1", owner="user-1",
                                        destination="dm-1")
        self.channel = Channel(self.identity, ChannelCapabilities(
            private_chat=True, fixed_destination=True, confirmed_destination=True, full_text=True,
            delivery_outcome=True, verified_replies=replies), current=True)
        self.route = wc.MinimumRoute(channel=self.channel, current=self.current, send=self.send,
                                     ledger_path=Path(data).absolute() / "channels" / "ledger.sqlite3")

    def current(self):
        self.reads += 1
        return self.channel

    def send(self, identity, text, ref):
        self.sent.append(text)
        return types.SimpleNamespace(success=True, message_id=f"m{len(self.sent)}")

    def host(self):
        from ruby import provider_runtime as pr
        h = pr.RuntimeHost(inventory=lambda: {"tasks": {}, "model": {}, "messages": {}})
        object.__setattr__(h, "full_text", lambda: self.route)     # the documented hook (frozen field set here
        return h                                                    # so the same bytes run on the first round)


def test_an_invented_minimum_channel_carries_a_check_through_the_real_tick(data_dir):
    rsetup(data_dir, rhythm_mode="off")
    m = Minimum(data_dir)
    rec, model = check(data_dir, {"todoist": [PERSONAL, WORK]}, "todoist:1", "Renew the library card today.", Boom(),
                       host=m.host())
    assert rec["reason"] == "sent", rec["reason"]
    assert len(m.sent) == 1 and "library card" in m.sent[0] and "staffing" not in str(model.posts())
    assert q(data_dir, "SELECT transport, chat_id, status FROM deliveries") == [
        {"transport": "examplechat", "chat_id": "dm-1", "status": "confirmed"}]


def test_the_minimum_channel_carries_work_only_after_its_exact_permission(data_dir):
    rsetup(data_dir, rhythm_mode="off")
    m = Minimum(data_dir)
    conn = store.open_store(data_dir)
    try:
        wc.change(conn, m.channel, enabled=True, now=et(2026, 11, 20, 12),
                  confirmation=wc.preview(conn, m.channel)["confirmation"])
    finally:
        conn.close()
    rec, _ = check(data_dir, {"todoist": [PERSONAL, WORK]}, "todoist:2", "Finish the staffing sheet today.", Boom(),
                   host=m.host())
    assert rec["reason"] == "sent" and len(m.sent) == 1, rec["reason"]


@pytest.fixture
def native(monkeypatch):
    from test_native_runtime import Native
    import sys
    import ruby
    n = Native()
    mod = types.ModuleType("ruby.native_jobs")
    mod.route = n.route
    monkeypatch.setitem(sys.modules, "ruby.native_jobs", mod)
    monkeypatch.setattr(ruby, "native_jobs", mod, raising=False)
    return n


def _native_on(data_dir, native):
    from ruby import native_offers as no
    p = data_dir / "native-notices.json"
    p.write_text("{}")
    p.chmod(0o600)
    native.answer = no.NativeRoute(platform="discord", fingerprint="sha256-0123456789abcdef0123",
                                   current=lambda: True)


def test_a_fixed_alert_alone_still_means_only_alerts(data_dir, native):
    rsetup(data_dir)
    _native_on(data_dir, native)
    tg = TG()
    clock = FakeClock()
    r = router.Router(dict(ROUTER_CFG), transport=Routed(), clock=clock.monotonic, sleep=clock.sleep)
    rec = tick.run(now=MORNING, collectors=collectors({"todoist": [PERSONAL]}), judge_router=r,
                   clock=clock.monotonic, transport=tg)
    assert rec.get("rhythm_slot") is None and q(data_dir, "SELECT * FROM rhythm_runs") == [] and tg.calls == []


def test_a_fixed_alert_beside_a_full_text_route_no_longer_stops_the_brief(data_dir, native):
    rsetup(data_dir)
    _native_on(data_dir, native)
    m = Minimum(data_dir)
    row, _ = brief(data_dir, {"todoist": [PERSONAL, WORK]}, [rdoc("brief", BOTH[:1])], Boom(), host=m.host())
    assert row["outcome"] == "sent", row
    assert len(m.sent) == 1 and "library card" in m.sent[0] and "staffing" not in m.sent[0]


def test_a_fixed_alert_beside_a_full_text_route_no_longer_stops_day_plans(data_dir, native, queues):
    from dayplan_helpers import Routed as DRouted, World, cal, item, t, task as dtask
    from test_dayplan_live import live
    live(data_dir)
    _native_on(data_dir, native)
    m = Minimum(data_dir, replies=True)
    world = World()
    world.add(cal("busy", DAY + "T08:00:00-05:00", end=DAY + "T09:00:00-05:00"))
    world.add(dtask(4, DAY, title="Water plants"))
    clock = FakeClock()
    r = router.Router(dict(ROUTER_CFG), transport=DRouted(plans=[{"items": [item("todoist:4")]}]),
                      clock=clock.monotonic, sleep=clock.sleep)
    tick.run(now=t(8), collectors=world.collectors(), judge_router=r, clock=clock.monotonic, transport=Boom(),
             host=m.host())
    assert any(s.startswith("[D") and "Water plants" in s for s in m.sent), m.sent


def test_channel_reason_is_the_one_setting_for_every_secondary_surface(data_dir, native):
    from ruby import provider_runtime as pr
    rsetup(data_dir)
    assert {s: pr.resolve(data_dir, None).fence(s) for s in pr.SURFACES} == dict.fromkeys(pr.SURFACES)
    _native_on(data_dir, native)
    rt = pr.resolve(data_dir, None)
    assert {s: rt.channel_reason(s) for s in pr.SURFACES} == dict.fromkeys(pr.SURFACES, "channel:fixed_alert_only")
    one_way = pr.resolve(data_dir, Minimum(data_dir).host())
    assert {s: one_way.channel_reason(s) for s in pr.SURFACES} == {
        "dayplan": "channel:verified_replies_required", "support": "channel:verified_replies_required",
        "rhythm": None, "digest": None}
    assert pr.resolve(data_dir, Minimum(data_dir, replies=True).host()).fence("dayplan") is None
    assert pr.surface_reason(data_dir, "digest") == "channel:fixed_alert_only"


# ---------- #37 joined with #38: a non-Todoist list chosen through the real scheduled tick, on Telegram ----------

LIST_KEY, LIST_BIND, LIST_ACCOUNT = "listly", "plugin_listly_entries", "owner@listly.example"


def _list_host(data):
    """A saved task choice (providers.json) for an invented non-Todoist list with one personal and one WORK entry,
    and the trusted host that reads it. Legacy model (router.json) and Telegram messages stay as they are."""
    from ruby import provider_choices, provider_runtime as pr, provider_setup, task_sources
    mapping = task_sources.TaskMapping(
        binding=LIST_BIND, items=("entries",), complete=("all",), complete_value=True, item_id="key", title="name",
        completed="state", completed_values=frozenset({"closed"}), open_values=frozenset({"open"}), lane="personal",
        due="due", lane_field="board", lane_map=(("home", "personal"), ("office", "work")))
    answer = {"all": True, "entries": [
        {"key": "e1", "name": "Renew library card", "state": "open", "due": DAY, "board": "home"},
        {"key": "e2", "name": "Invented staffing sheet", "state": "open", "due": DAY, "board": "office"}]}
    adapters = [provider_choices.Adapter("tasks", LIST_KEY, LIST_BIND, frozenset({"read"}))]

    def inventory():
        return provider_choices.discover(registry=types.SimpleNamespace(get_all_tool_names=lambda: [LIST_BIND]),
                                         gateway=None, model_routes={}, adapters=adapters)
    provider_setup.select(data, inventory(), "tasks", LIST_KEY, now=et(2026, 11, 20, 12))
    host = pr.RuntimeHost(inventory=inventory, tasks=pr.TaskHost(
        read=lambda binding, arguments, *, account, timeout: json.loads(json.dumps(answer)),
        accounts={LIST_KEY: LIST_ACCOUNT}, mappings={LIST_BIND: mapping}))
    return host, task_sources.source_label(LIST_KEY, LIST_ACCOUNT)


@pytest.mark.parametrize("allowed", [False, True])
def test_a_chosen_list_keeps_the_brief_on_and_work_out_until_allowed(data_dir, allowed):
    rsetup(data_dir)
    host, src = _list_host(data_dir)
    if allowed:
        grant(data_dir)
    tg = TG()
    lines = [(f"{src}:e1", "The library card renewal is due today."),
             (f"{src}:e2", "The staffing sheet is due today.")]
    row, scripted = brief(data_dir, {}, [rdoc("brief", lines if allowed else lines[:1])], tg, host=host)
    assert row["outcome"] == "sent", row
    text, = tg.texts()
    assert "library card" in text and ("staffing" in text) == allowed
    assert ("staffing" in scripted.rhythm_user()) == allowed


def test_a_chosen_list_keeps_the_day_plan_on_with_work_as_its_pointer(data_dir, queues):
    from dayplan_helpers import Routed as DRouted, World, item, t
    from test_dayplan_live import live
    live(data_dir)
    host, src = _list_host(data_dir)
    tg = TG()
    clock = FakeClock()
    r = router.Router(dict(ROUTER_CFG), transport=DRouted(plans=[{"items": [item(f"{src}:e1"), item(f"{src}:e2")]}]),
                      clock=clock.monotonic, sleep=clock.sleep)
    rec = tick.run(now=t(8), collectors=World().collectors(), judge_router=r, clock=clock.monotonic, transport=tg,
                   host=host)
    assert rec["providers"]["tasks"] == "selected"
    plan = [x for x in tg.texts() if x.startswith("[D")]
    assert len(plan) == 1 and "Renew library card" in plan[0] and "staffing" not in plan[0], tg.texts()

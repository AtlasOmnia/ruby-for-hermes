"""A pause ends every Spaces review and proposal link from before it, and a cleanup that comes late ends nothing newer.

The store, HOLD lock, pause marker (:mod:`ruby.review_epoch`), conversation, news and schema are the real ones. ``lift``
is what every supported way to resume does under the HOLD lock; the ways themselves are in
``test_spaces_lift_paths.py`` and ``test_spaces_pause_cycle.py``. The clock stays within both lifetimes (120 s and
15 min) throughout, so nothing here is refused for its age. All data is invented.
"""
from __future__ import annotations

import ast
import hashlib
import json
import os
import sqlite3
import threading
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from ruby import controls, hold_lock, phone, review_epoch
from ruby.spaces import conversation, handoff, news, policy, service
from ruby.spaces.contract import Context

NOW = 1_800_000_000
IDENTITY = ["basic", "https://login.example.org", "org-1", "user-1"]
WEB = hashlib.sha256(json.dumps(["session", *IDENTITY]).encode()).hexdigest()
NEWS = {"action": "news", "focus": "ai_only"}
BOOKS = {"action": "create", "text": "a book list with title and author"}
SPACES = Path(policy.__file__).parent


def no(code):
    return {"ok": False, "code": code}


def when(at):
    return datetime.fromtimestamp(at, timezone.utc)


class World:
    def __init__(self, data: Path):
        self.data, self.now, self.n = data, NOW, 0

    def ctx(self, actor="web", caller=None):
        self.n += 1
        caller = caller or (WEB if actor == "web" else "owner")
        return Context(self.data, actor, caller, "one-login", f"event-{self.n}", lambda: self.now)

    def call(self, op, actor="web", caller=None, **fields):
        return service.handle(self.ctx(actor, caller), {"op": op, **fields})

    def ok(self, op, actor="web", **fields):
        out = self.call(op, actor, **fields)
        assert out["ok"] is True, out
        return out

    # ---- outstanding work

    def ticket(self, intent=BOOKS):
        return handoff.propose(self.data, intent, self.now)

    def review(self, actor="web", intent=BOOKS):
        return self.ok("assistant", actor, ticket=self.ticket(intent))["result"]["review"]["token"]

    def space(self, intent=BOOKS):
        return self.ok("confirm", token=self.review(intent=intent))["id"]

    def feed(self, sid, action="read", **fields):
        if action != "read":
            fields["version"] = self.feed(sid)["version"]
        if action == "settings":
            review = self.ok("news", id=sid, action="settings_preview", **fields)["result"]
            return self.ok("news", id=sid, action="settings_confirm", token=review["token"])["result"]
        return self.ok("news", id=sid, action=action, **fields)["result"]

    # ---- pause and resume

    def hold(self, seconds=None):
        assert phone.write_phone_hold(self.data, command="pause", now=when(self.now), source={},
                                      expires_at=seconds and when(self.now + seconds))

    def lift(self):
        with hold_lock.locked(self.data) as owner, owner.publish():
            review_epoch.advance(self.data, self.now)
            (self.data / "HOLD").unlink()

    def cycle(self):
        self.hold()
        self.lift()

    # ---- what is kept

    def rows(self, sql, name="state.sqlite3"):
        with closing(sqlite3.connect(self.data / "spaces" / name)) as conn:
            return conn.execute(sql).fetchall()

    def write(self, sql, *args):
        with closing(sqlite3.connect(self.data / "spaces" / "state.sqlite3")) as conn, conn:
            conn.execute(sql, args)

    def waiting(self):
        """``(reviews, links)``"""
        folder = self.data / "spaces" / "handoff"
        return self.rows("SELECT count(*) FROM pending")[0][0], len(os.listdir(folder)) if folder.exists() else 0

    def files(self):
        return {name for name in os.listdir(self.data / "spaces") if not name.startswith("state.")} - {"handoff", "news"}


@pytest.fixture
def w(tmp_path):
    data = Path(os.path.realpath(tmp_path)) / "workspace"
    data.mkdir(mode=0o700)
    world = World(data)
    world.ok("enable", "operator")
    world.ok("owner", "operator", identity=IDENTITY)
    return world


@pytest.fixture
def no_cleanup(monkeypatch):
    monkeypatch.setattr(service, "_forget_held", lambda *args: None)
    monkeypatch.setattr(handoff, "_end", lambda *args: None)


# ---------- across a pause ----------

@pytest.mark.parametrize("actor", ["web", "desktop"])
@pytest.mark.parametrize("op", ["confirm", "cancel"])
def test_a_pause_nobody_saw_ends_reviews_and_links(w, actor, op):
    tokens, tickets = [w.review(actor), w.review(actor)], [w.ticket(), w.ticket()]
    w.cycle()
    for token in tokens:
        assert w.call(op, actor, token=token) == no("unknown_token")
    for ticket in tickets:
        assert w.call("assistant", actor, ticket=ticket) == no("unknown_ticket")
    assert w.ok("list", actor)["spaces"] == []
    fresh = w.review(actor)
    assert w.ok("confirm", actor, token=fresh) and w.call("confirm", actor, token=fresh) == no("already_applied")
    assert len(w.ok("list", actor)["spaces"]) == 1


def test_the_binding_ends_them_without_any_cleanup(w, no_cleanup):
    token, ticket = w.review(), w.ticket()
    w.hold()
    assert w.call("confirm", token=token) == w.call("assistant", ticket=ticket) == no("held")
    assert w.waiting() == (1, 1)                             # still there, so only the binding can refuse them
    w.lift()
    assert w.call("confirm", token=token) == no("unknown_token")
    assert w.call("assistant", ticket=ticket) == no("unknown_ticket")


def test_the_operators_own_review_ends_too(w):
    change = {"kind": "describe", "text": "a book list with title"}
    old = w.ok("preview", "operator", change=change)["token"]
    w.cycle()
    assert w.call("confirm", "operator", token=old) == no("unknown_token")
    assert w.ok("confirm", "operator", token=w.ok("preview", "operator", change=change)["token"])


def test_two_pauses_in_the_same_second_are_different(w):
    first = w.review()
    w.cycle()
    second = w.review()
    w.cycle()
    assert [w.call("confirm", token=token) for token in (first, second)] == [no("unknown_token")] * 2


@pytest.mark.parametrize("cleaned", [False, True])
def test_a_pause_that_ran_out_ends_old_work_and_keeps_newer_work(w, cleaned):
    old, link = w.review(), w.ticket()
    w.hold(60)
    w.now += 60                                              # over, with the file still there until the next tick
    new, newer = w.review(), w.ticket(NEWS)
    if cleaned:
        w.lift()
    assert w.call("confirm", token=old) == no("unknown_token")
    assert w.call("assistant", ticket=link) == no("unknown_ticket")
    assert w.ok("confirm", token=new) and w.ok("assistant", ticket=newer)


def test_a_stop_kept_under_a_pause_that_ran_out_still_holds(w):
    sid = w.space(NEWS)
    token, ticket = w.review(), w.ticket()
    w.feed(sid, "refresh")
    w.hold()
    assert controls.write_ui_hold(w.data, command="pause", now=when(w.now), expires_at=when(w.now + 60))
    w.now += 60
    assert w.call("confirm", token=token) == w.call("assistant", ticket=ticket) == no("held")
    assert w.call("preview", change={"kind": "describe", "text": "a book list"}) == no("held")
    with pytest.raises(ValueError, match="^unavailable$"):
        w.ticket()
    assert w.waiting() == (0, 0)
    assert w.call("news", id=sid, action="read") == no("held")


@pytest.mark.parametrize("op", ["list", "show", "export", "owner", "grant", "links", "worker"])
def test_longer_hold_protects_spaces_before_cleanup(w, op, monkeypatch):
    sid = w.space(NEWS)
    w.feed(sid, "refresh")
    w.hold(600)
    assert controls.write_ui_hold(w.data, command="pause", now=when(w.now), expires_at=when(w.now + 60))
    w.now += 61
    if op == "worker":
        calls = []
        news.run_due(w.data, w.now, collect=lambda *args: calls.append(args) or [])
        assert not calls
    elif op == "grant":
        assert w.call(op, "operator", id=sid, rev=1, source="goals") == no("held")
    elif op == "links":
        from ruby.spaces import links
        monkeypatch.setattr(links, "time", SimpleNamespace(time=lambda: w.now))
        with pytest.raises(links.Refused, match="held"):
            links._set(w.data, "https://news.example.org", False)
        assert links.destination(w.data) == ("", "")
    elif op == "owner":
        assert w.call(op, "operator", identity=IDENTITY) == no("held")
    else:
        assert w.call(op, **({} if op == "list" else {"id": sid})) == no("held")
    w.now += 600
    assert w.ok("list")


def test_a_finished_review_still_answers_what_became_of_it(w):
    done, dropped = w.review(), w.review()
    w.ok("confirm", token=done)
    w.ok("cancel", token=dropped)
    w.cycle()
    assert w.call("confirm", token=done) == no("already_applied")
    assert w.call("confirm", token=dropped) == no("cancelled")


# ---------- work from before this version, and a missing or damaged marker ----------

@pytest.mark.parametrize("armed", [False, True])
@pytest.mark.parametrize("stop", ["", "s" + "0" * 16])
def test_work_bound_the_old_way_is_refused_before_any_pause(w, armed, stop):
    if stop:
        (w.data / "STOP").write_text(json.dumps({"v": 1, "stop_id": stop, "at": "2027-01-15T08:00:00+00:00"}))
    token, ticket = w.review(), w.ticket()
    w.write("UPDATE pending SET stop = ?", stop)
    store_id, generation = w.rows("SELECT store_id, generation FROM store")[0]
    path = w.data / "spaces" / "handoff" / f"{ticket}.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), "bound": policy.digest([store_id, generation, stop])}))
    if not armed:
        for name in w.files():
            (w.data / "spaces" / name).unlink()
    assert w.call("confirm", token=token) == no("unknown_token")
    assert w.call("assistant", ticket=ticket) == no("unknown_ticket")


def test_only_a_review_or_a_link_creates_the_marker(w):
    def quiet():
        w.ok("list")
        w.ok("tick", "tick")
        assert w.call("confirm", token="a" * 43) == no("unknown_token")
        assert w.call("assistant", ticket="0" * 32) == no("unknown_ticket")
        assert w.call("show", id="spc_0123456789ab") == no("not_found")
        news.run_due(w.data, w.now)
        w.cycle()
        return w.files()
    assert quiet() == set()
    w.ticket()
    assert len(w.files()) == 1


def test_without_its_marker_nothing_old_is_valid(w):
    token, ticket = w.review(), w.ticket()
    [marker] = w.files()
    (w.data / "spaces" / marker).unlink()
    assert w.call("assistant", ticket=ticket) == no("unknown_ticket") and w.files() == set()
    assert w.call("confirm", token=token) == no("unknown_token") and w.files() == set()
    assert w.ok("confirm", token=w.review())


def test_a_damaged_marker_refuses_reviews_and_drops_nothing(w):
    sid = w.space(NEWS)
    token, ticket = w.review(), w.ticket()
    w.feed(sid, "refresh")
    [marker] = w.files()
    path = w.data / "spaces" / marker
    good = path.read_bytes()
    path.write_bytes(b"damaged")
    for op, fields in (("confirm", {"token": token}), ("cancel", {"token": token}), ("assistant", {"ticket": ticket}),
                       ("preview", {"change": {"kind": "describe", "text": "a book list"}})):
        assert w.call(op, **fields) == no("unsafe_storage")
    with pytest.raises(ValueError, match="^unavailable$"):
        w.ticket()
    assert path.read_bytes() == b"damaged" and w.waiting() == (1, 1)
    assert len(w.ok("list")["spaces"]) == 1 and w.feed(sid)["pending"] is True
    path.write_bytes(good)
    assert w.ok("confirm", token=token) and w.ok("assistant", ticket=ticket)


# ---------- a HOLD that was seen ----------

def test_a_seen_hold_drops_waiting_work_and_nothing_else(w):
    sid = w.space(NEWS)
    w.feed(sid, "settings", focus="ai_only", daily=True, brief=True, zone="Europe/Paris", interests=["Robotics"])
    done = w.review()
    w.ok("confirm", token=done)
    w.review()
    w.ticket()
    w.feed(sid, "refresh")
    kept = ("SELECT * FROM store", "SELECT * FROM spaces", "SELECT * FROM grants", "SELECT * FROM receipts")
    before, feed = [w.rows(sql) for sql in kept], w.feed(sid)
    w.hold()
    assert w.call("list") == no("held")
    assert w.waiting() == (0, 0) and [w.rows(sql) for sql in kept] == before
    store = (w.data / "spaces" / "state.sqlite3").read_bytes()
    assert w.call("list") == no("held")
    assert (w.data / "spaces" / "state.sqlite3").read_bytes() == store      # a page that keeps asking writes nothing
    w.lift()
    after = w.feed(sid)
    assert (feed.pop("pending"), feed.pop("error"), feed.pop("version")) == (True, "", after["version"] - 1)
    assert (after.pop("pending"), after.pop("error")) == (False, "refresh_cancelled")
    assert {key: after[key] for key in feed} == feed and after["daily"] and after["brief"]
    assert w.call("confirm", token=done) == no("already_applied")


def test_news_review_unseen_pause(w):
    sid = w.space(NEWS)
    review = w.ok("news", id=sid, action="settings_preview", version=1, focus="ai_only", daily=True,
                  brief=False, zone="UTC")["result"]
    w.cycle()
    assert w.call("news", id=sid, action="settings_confirm", token=review["token"]) == no("unknown_token")
    assert not w.feed(sid)["daily"]


def test_a_pause_nobody_saw_leaves_news_alone(w):
    sid = w.space(NEWS)
    w.feed(sid, "settings", focus="ai_only", daily=True, brief=True, zone="UTC")
    w.feed(sid, "refresh")
    before = w.feed(sid)
    w.cycle()
    assert w.feed(sid) == before and before["pending"] is True


@pytest.mark.parametrize("actor,caller,code", [("web", "f" * 64, "held"), ("operator", "owner", "held"),
                                               ("session", "owner", "session_unverified")])
def test_others_drop_nothing_under_hold(w, actor, caller, code):
    sid = w.space(NEWS)
    w.review()
    w.ticket()
    w.feed(sid, "refresh")
    w.hold()
    assert w.call("list", actor, caller) == no(code)
    assert w.waiting() == (1, 1) and w.rows("SELECT doc FROM feeds", "news/news.sqlite3")[0][0].count('"queued":0') == 0


@pytest.mark.parametrize("broken", ["reviews", "links", "news"])
def test_one_failed_cleanup_does_not_stop_the_others_or_the_refusal(w, monkeypatch, broken):
    sid = w.space(NEWS)
    w.review()
    w.ticket()
    w.feed(sid, "refresh")
    w.hold()

    def fail(*args, **kw):
        raise sqlite3.OperationalError("private detail")
    monkeypatch.setattr(*{"reviews": (service, "_forget_reviews"), "links": (handoff, "_end"),
                          "news": (news, "_cancel")}[broken], fail)
    assert w.call("list") == no("held")
    assert w.waiting() == (int(broken == "reviews"), int(broken == "links"))
    w.lift()
    # A failed deletion can leave the row intact, never the right to fetch it.
    raw = json.loads(w.rows("SELECT doc FROM feeds", "news/news.sqlite3")[0][0])
    assert bool(raw["queued"]) is (broken == "news")
    feed = w.feed(sid)
    assert feed["pending"] is False and feed["error"] == "refresh_cancelled"


# ---------- a cleanup that comes late ----------

def resume(w):
    w.lift()


def run_out(w):
    w.now += 60


def late(w, monkeypatch, module, name, end):
    """The next ``module.name`` runs only after the pause has ended by ``end`` and new work has been made."""
    real, made = getattr(module, name), SimpleNamespace()

    def delayed(*args, **kw):
        monkeypatch.setattr(module, name, real)
        end(w)
        made.token, made.ticket = w.review(), w.ticket()
        if w.sid:
            w.feed(w.sid, "refresh")
        return real(*args, **kw)
    monkeypatch.setattr(module, name, delayed)
    return made


def survived(w, made):
    assert w.sid is None or w.feed(w.sid)["pending"] is True
    assert w.ok("confirm", token=made.token) and w.ok("assistant", ticket=made.ticket)


@pytest.mark.parametrize("end", [resume, run_out])
@pytest.mark.parametrize("op", ["list", "confirm", "assistant", "news"])
def test_work_made_after_the_pause_survives_the_cleanup_of_a_refusal(w, monkeypatch, end, op):
    w.sid = w.space(NEWS)
    fields = {"list": {}, "confirm": {"token": w.review()}, "assistant": {"ticket": w.ticket()},
              "news": {"id": w.sid, "action": "read"}}[op]
    w.hold(60)
    made = late(w, monkeypatch, service, "_forget_held", end)
    assert w.call(op, **fields) == no("held")
    survived(w, made)


@pytest.mark.parametrize("step", ["_forget_reviews", "_end", "_cancel"])
def test_each_step_asks_about_hold_again(w, monkeypatch, step):
    w.sid = w.space(NEWS)
    w.hold()
    module = {"_forget_reviews": service, "_end": handoff, "_cancel": news}[step]
    made = late(w, monkeypatch, module, step, resume)
    assert w.call("list") == no("held")
    survived(w, made)


@pytest.mark.parametrize("side", ["take", "propose"])
@pytest.mark.parametrize("end", [resume, run_out])
def test_a_late_sweep_of_either_side_leaves_new_links(w, monkeypatch, side, end):
    w.sid = None
    old = w.ticket()
    w.hold(60)
    made = late(w, monkeypatch, handoff, "_end", end)
    started = handoff.time.monotonic()
    if end is run_out:                                       # chat gives one fixed time; the wait counts as well
        monkeypatch.setattr(handoff, "time", SimpleNamespace(monotonic=lambda: started + w.now - NOW))
    with pytest.raises(ValueError, match="^held$" if side == "take" else "^unavailable$"):
        handoff.take(w.ctx(), old) if side == "take" else w.ticket()
    survived(w, made)


def test_a_late_sweep_after_spaces_came_back_on_leaves_new_links(w, monkeypatch):
    w.sid = None
    old = w.ticket()
    w.ok("disable", "operator")
    made = late(w, monkeypatch, handoff, "_end", lambda w: w.ok("enable", "operator"))
    with pytest.raises(ValueError, match="^disabled$"):
        handoff.take(w.ctx(), old)
    survived(w, made)


def test_the_news_workers_late_cleanup_leaves_new_work(w, monkeypatch):
    w.sid = w.space(NEWS)
    w.hold()
    made = late(w, monkeypatch, news, "_cancel", resume)
    assert not any(news.run_due(w.data, w.now).values())
    survived(w, made)


@pytest.mark.parametrize("end", ["another_owner", "disable"])
def test_access_that_ended_before_the_cleanup_ends_its_right_to_clean(w, monkeypatch, end):
    sid = w.space(NEWS)
    w.feed(sid, "refresh")
    w.hold()
    real = service._forget_held

    def delayed(*args):
        w.ok("owner", "operator", identity=None) if end == "another_owner" else w.ok("disable", "operator")
        w.write("INSERT INTO pending VALUES ('t', 'h', 'e', 1, 's', '{}', 1, 2)")
        (w.data / "spaces" / "handoff" / ("0" * 32 + ".json")).write_text("{}")
        real(*args)
    monkeypatch.setattr(service, "_forget_held", delayed)
    assert w.call("list") == no("held")
    assert w.waiting() == (1, 1)
    assert json.loads(w.rows("SELECT doc FROM feeds", "news/news.sqlite3")[0][0])["queued"] == w.now


# ---------- a pause in the middle of one request ----------

@pytest.mark.parametrize("pause", ["cycle", "run_out"])
@pytest.mark.parametrize("intent", [BOOKS, {"action": "list"}])
def test_a_used_up_link_makes_no_review_after_a_pause(w, monkeypatch, pause, intent):
    ticket, real, reached = w.ticket(intent), conversation.resolve, []

    def paused(ctx, intent):
        if pause == "cycle":
            w.cycle()
        else:
            w.hold(60)
            w.now += 60
        try:
            return real(ctx, intent)
        finally:
            reached.append(w.waiting())
    monkeypatch.setattr(conversation, "resolve", paused)
    assert w.call("assistant", ticket=ticket) == no("unknown_ticket")
    assert reached == [(0, 0)]                               # refused before the review was kept, not after
    monkeypatch.setattr(conversation, "resolve", real)
    assert w.ok("confirm", token=w.review())


def test_a_used_up_link_does_not_make_a_new_marker(w, monkeypatch):
    ticket, real = w.ticket(), conversation.resolve

    def lost(ctx, intent):
        for name in w.files():
            (w.data / "spaces" / name).unlink()
        return real(ctx, intent)
    monkeypatch.setattr(conversation, "resolve", lost)
    assert w.call("assistant", ticket=ticket) == no("unknown_ticket")
    assert w.files() == set() and w.waiting() == (0, 0)


def test_a_pause_after_the_review_was_made_withholds_it(w, monkeypatch):
    ticket, real, out = w.ticket(), conversation.resolve, []

    def paused(ctx, intent):
        out.append(real(ctx, intent))
        w.cycle()
        return out[0]
    monkeypatch.setattr(conversation, "resolve", paused)
    assert w.call("assistant", ticket=ticket) == no("unknown_ticket")
    assert w.call("confirm", token=out[0]["review"]["token"]) == no("unknown_token")


def test_a_hold_inside_the_request_cleans_up_once_it_is_seen(w, monkeypatch):
    ticket, other, real = w.ticket(), w.ticket(), conversation.resolve
    monkeypatch.setattr(conversation, "resolve", lambda ctx, intent: (w.hold(), real(ctx, intent))[1])
    assert w.call("assistant", ticket=ticket) == no("held")
    assert w.waiting() == (0, 0)
    w.lift()
    assert w.call("assistant", ticket=other) == no("unknown_ticket")


def test_a_link_without_a_pause_still_works_through_a_slow_answer(w, monkeypatch):
    ticket, real = w.ticket(), conversation.resolve

    def slow(ctx, intent):
        w.now += 30
        w.ticket()                                           # other work meanwhile does not count as a pause
        return real(ctx, intent)
    monkeypatch.setattr(conversation, "resolve", slow)
    assert w.ok("confirm", token=w.ok("assistant", ticket=ticket)["result"]["review"]["token"])


@pytest.mark.parametrize("op", ["confirm", "assistant"])
def test_a_request_that_waits_for_a_resume_is_refused(w, op):
    fields = {"token": w.review()} if op == "confirm" else {"ticket": w.ticket()}
    w.hold()
    started, out = threading.Event(), []

    def ask():
        started.set()
        out.append(w.call(op, **fields))
    asking = threading.Thread(target=ask, daemon=True)
    with hold_lock.locked(w.data) as owner:                  # the resume has the lock; the request can only wait
        asking.start()
        assert started.wait(10)
        with owner.publish():
            review_epoch.advance(w.data, w.now)
            (w.data / "HOLD").unlink()
    asking.join(30)
    # A look at HOLD before the lock may still have seen it; nothing is ever saved or shown.
    assert out and out[0] in (no("unknown_token" if op == "confirm" else "unknown_ticket"), no("held"))
    assert w.ok("list")["spaces"] == []
    assert w.call(op, **fields)["ok"] is False


# ---------- where the binding comes from ----------

def test_no_answer_or_printed_context_carries_the_binding(w):
    ticket = w.ticket()
    answer = json.dumps(w.ok("assistant", ticket=ticket))
    [(bound,)] = w.rows("SELECT stop FROM pending")
    assert bound not in answer and bound not in repr(replace(w.ctx(), admitted=bound))


def test_only_policy_reads_the_stop_or_the_pause_marker():
    users = set()
    for path in SPACES.glob("*.py"):
        names = {getattr(node, "attr", None) or getattr(node, "name", None) or getattr(node, "id", None)
                 for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))}
        users |= {(path.name, name) for name in ("read_stop", "review_epoch") if name in names}
    assert users == {("policy.py", "read_stop"), ("policy.py", "review_epoch")}

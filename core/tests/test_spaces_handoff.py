"""The chat-to-browser proposal queue: who may take a proposal, how often, for how long, and what never gets in.

The Spaces service, its store, HOLD and STOP are the real ones. ``ruby.spaces.conversation`` is a separate module with
its own suite; here it is a test-only stand-in written from the contract. All data is invented.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import textwrap
import threading
import types
from pathlib import Path

import pytest

from ruby import hold_lock
from ruby.spaces import handoff, service, storage
from ruby.spaces.contract import Context

CORE = Path(__file__).resolve().parents[1]
NOW = 1_800_000_000
IDENTITY = ["basic", "https://login.example.org", "org-1", "user-1"]
WEB = hashlib.sha256(json.dumps(["session", *IDENTITY]).encode()).hexdigest()
ADD = {"action": "add", "target": "Subscriptions", "values": {"Name": "Netflix", "Monthly cost": "24.99"}}
ASK = {"action": "ask", "text": "Add Netflix at $24.99 a month to Subscriptions"}
DEFINITION = {"schema": "ruby-spaces/v1", "title": "Subscriptions",
              "fields": [{"key": "name", "label": "Name", "type": "text"}],
              "widgets": [{"type": "table", "title": "All"}]}

# The contract's intent shape (also run in the child processes).
FAKE = textwrap.dedent("""
    ACTIONS = "ask list open create redesign add update remove undo news chart".split()
    KEYS = {"action": str, "target": str, "row": str, "values": dict, "text": str, "focus": str}
    def validate(intent):
        if not set(intent) <= set(KEYS) or intent.get("action") not in ACTIONS:
            raise ValueError("invalid_intent")
        if not all(type(value) is KEYS[key] for key, value in intent.items()):
            raise ValueError("invalid_intent")
        return dict(intent)
""")


def stand_in():
    module = types.ModuleType("ruby.spaces.conversation")
    exec(FAKE, vars(module))
    return module


class World:
    def __init__(self, data: Path):
        self.data, self.now, self.n = data, NOW, 0

    def ctx(self, actor="desktop", caller="owner", now=None):
        self.n += 1
        return Context(self.data, actor, caller, "s1", f"event-{self.n}", lambda: self.now if now is None else now)

    def ok(self, op, actor="operator", **fields):
        out = service.handle(self.ctx(actor), {"op": op, **fields})
        assert out["ok"] is True, out
        return out

    def propose(self, intent=ADD, now=None):
        return handoff.propose(self.data, intent, self.now if now is None else now)

    def take(self, ticket, **kw):
        return handoff.take(self.ctx(**kw), ticket)

    @property
    def folder(self):
        return self.data / "spaces" / "handoff"

    def queued(self):
        return sorted(p.name for p in self.folder.iterdir()) if self.folder.exists() else []


@pytest.fixture
def conversation(monkeypatch):
    module = stand_in()
    monkeypatch.setitem(sys.modules, module.__name__, module)
    return module


@pytest.fixture
def off(tmp_path, conversation):
    data = Path(os.path.realpath(tmp_path)) / "workspace"
    data.mkdir(mode=0o700)
    return World(data)


@pytest.fixture
def w(off):
    off.ok("enable")
    return off


def refused(code, call, *args, **kw):
    with pytest.raises(ValueError) as caught:
        call(*args, **kw)
    assert caught.value.args == (code,)
    assert caught.value.__context__ is None or caught.value.__suppress_context__      # no traceback of the reason


def stop(w, digit="0"):
    (w.data / "STOP").write_text(json.dumps({"v": 1, "stop_id": "s" + digit * 16, "at": "2027-01-15T08:00:00+00:00"}))


# ---------- one proposal, once ----------

def test_a_proposal_reaches_the_browser_exactly_once(w):
    ticket = w.propose()
    assert re.fullmatch(r"[0-9a-f]{32}", ticket)
    assert w.take(ticket) == ADD
    refused("unknown_ticket", w.take, ticket)
    assert w.queued() == []


def test_the_enrolled_web_login_can_take_one(w):
    w.ok("owner", identity=IDENTITY)
    assert w.take(w.propose(ASK), actor="web", caller=WEB) == ASK


def test_tickets_are_random_and_say_nothing_about_the_proposal(w):
    tickets = {w.propose() for _ in range(5)}
    assert len(tickets) == 5 and len(w.queued()) == 5


def test_files_are_private_and_the_spaces_store_is_untouched(w):
    db = w.data / "spaces" / storage.DB_NAME
    before = db.read_bytes()
    ticket = w.propose()
    if os.name == "nt":
        from ruby.missions import permissions
        permissions.check_dir(w.folder)
        assert [permissions.check_file(p) for p in w.folder.iterdir()] == [True]
    else:
        assert w.folder.stat().st_mode & 0o777 == 0o700
        assert [p.stat().st_mode & 0o777 for p in w.folder.iterdir()] == [0o600]
    w.take(ticket)
    assert db.read_bytes() == before
    assert w.ok("list")["spaces"] == []                      # nothing was created or confirmed


def test_the_waiting_file_holds_no_store_id_or_stop_id(w):
    stop(w, "7")
    ticket = w.propose()
    raw = (w.folder / f"{ticket}.json").read_text()
    with storage.reading(w.data) as conn:
        assert conn.execute("SELECT store_id FROM store").fetchone()[0] not in raw
    assert "s7777" not in raw


def test_only_one_of_many_threads_gets_it(w):
    ticket, got, barrier = w.propose(), [], threading.Barrier(8)

    def run():
        ctx = w.ctx()
        barrier.wait()
        try:
            got.append(handoff.take(ctx, ticket))
        except ValueError as exc:
            got.append(str(exc))
    threads = [threading.Thread(target=run) for _ in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(got) == 8 and got.count(ADD) == 1 and got.count("unknown_ticket") == 7


CHILD = """
import json, sys, time, types
from pathlib import Path
module = types.ModuleType("ruby.spaces.conversation")
exec(sys.argv[4], vars(module))
sys.modules[module.__name__] = module
from ruby.spaces import handoff
from ruby.spaces.contract import Context
data, now = Path(sys.argv[1]), int(sys.argv[3])
print("ready", flush=True)
sys.stdin.readline()
try:
    if sys.argv[2] == "propose":
        out = [handoff.propose(data, {"action": "list"}, now) for _ in range(5)]
    else:
        out = handoff.take(Context(data, "desktop", "owner", "s1", "e1", lambda: now), sys.argv[2])
except ValueError as exc:
    out = str(exc)
print(json.dumps(out))
"""


def race(w, what, count):
    env = {**os.environ, "PYTHONPATH": str(CORE)}
    children = [subprocess.Popen([sys.executable, "-B", "-c", CHILD, str(w.data), what, str(NOW), FAKE], env=env,
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) for _ in range(count)]
    assert [c.stdout.readline() for c in children] == ["ready\n"] * count
    for c in children:
        c.stdin.write("go\n")
        c.stdin.flush()
    return [json.loads(c.communicate(timeout=60)[0]) for c in children]


def test_only_one_of_many_processes_gets_it(w):
    got = race(w, w.propose(), 5)
    assert got.count(ADD) == 1 and got.count("unknown_ticket") == 4


def test_processes_that_propose_together_all_succeed(w):
    tickets = sum(race(w, "propose", 4), [])
    assert len(set(tickets)) == 20 and w.queued() == sorted(t + ".json" for t in tickets)


# ---------- access comes first ----------

@pytest.mark.parametrize("actor,caller,code", [
    ("web", WEB, "not_enrolled"), ("session", "owner", "session_unverified"), ("tick", "owner", "forbidden"),
    ("operator", "owner", "forbidden"), ("root", "owner", "invalid_context"), ("web", "", "invalid_context")])
def test_nobody_else_can_take_it_or_learn_whether_it_exists(w, actor, caller, code):
    ticket = w.propose()
    for tried in (ticket, "0" * 32, "not a ticket", None):
        refused(code, w.take, tried, actor=actor, caller=caller)
    assert w.take(ticket) == ADD                             # and a refused caller does not use it up


def test_another_web_login_is_refused_and_does_not_use_it_up(w):
    w.ok("owner", identity=IDENTITY)
    ticket = w.propose()
    refused("not_enrolled", w.take, ticket, actor="web", caller="f" * 64)
    assert w.take(ticket, actor="web", caller=WEB) == ADD


@pytest.mark.parametrize("ticket", [None, 7, "", "0" * 31, "0" * 33, "A" * 32, "../" + "0" * 29, "0" * 32 + "\n",
                                    "٠" * 32, ["0" * 32]])
def test_a_malformed_ticket_is_refused(w, ticket):
    refused("invalid_request", w.take, ticket)


def test_an_unknown_ticket_creates_nothing(w):
    refused("unknown_ticket", w.take, "0" * 32)
    assert not w.folder.exists()


# ---------- what ends a waiting proposal ----------

@pytest.mark.parametrize("age,fits", [(0, True), (899, True), (900, False), (-1, False)])
def test_it_lasts_fifteen_minutes(w, age, fits):
    ticket = w.propose()
    if fits:
        assert w.take(ticket, now=NOW + age) == ADD
    else:
        refused("expired", w.take, ticket, now=NOW + age)
        refused("unknown_ticket", w.take, ticket)


def test_disable_and_enable_again_ends_it(w):
    ticket = w.propose()
    w.ok("disable")
    w.ok("enable")
    refused("unknown_ticket", w.take, ticket)
    assert w.queued() == []


def test_while_disabled_it_is_refused_and_removed(w):
    ticket = w.propose()
    w.ok("disable")
    refused("disabled", w.take, ticket)
    assert w.queued() == []


def test_a_new_owner_or_a_withdrawn_one_ends_it(w):
    w.ok("owner", identity=IDENTITY)
    first = w.propose()
    w.ok("owner", identity=None)
    refused("not_enrolled", w.take, first, actor="web", caller=WEB)
    w.ok("owner", identity=IDENTITY)
    refused("unknown_ticket", w.take, first, actor="web", caller=WEB)


def test_a_stop_ends_it(w):
    first = w.propose()
    stop(w)
    refused("unknown_ticket", w.take, first)
    second = w.propose()
    stop(w, "1")
    refused("unknown_ticket", w.take, second)
    assert w.take(w.propose()) == ADD


@pytest.mark.parametrize("seen_by", ["take", "propose"])
def test_a_hold_refuses_and_empties_the_queue(w, seen_by):
    ticket = w.propose()
    (w.data / "HOLD").write_text("{}")
    if seen_by == "take":
        refused("held", w.take, ticket)
    else:
        refused("unavailable", w.propose)
    assert w.queued() == []
    (w.data / "HOLD").unlink()
    refused("unknown_ticket", w.take, ticket)


def test_a_stranger_cannot_empty_the_queue_under_hold(w):
    w.ok("owner", identity=IDENTITY)
    w.propose()
    (w.data / "HOLD").write_text("{}")
    refused("not_enrolled", w.take, "0" * 32, actor="web", caller="f" * 64)
    assert len(w.queued()) == 1


@pytest.mark.parametrize("side", ["propose", "take"])
def test_a_hold_that_lands_at_the_last_moment_wins(w, monkeypatch, side):
    ticket, real = w.propose(), hold_lock.locked

    def late(data):
        (w.data / "HOLD").write_text("{}")
        return real(data)
    monkeypatch.setattr(hold_lock, "locked", late)
    if side == "take":
        refused("held", w.take, ticket)
    else:
        refused("unavailable", w.propose)
    assert w.queued() == []


def test_a_copied_workspace_does_not_bring_proposals_along(w):
    ticket = w.propose()
    moved = w.data.with_name("moved")
    w.data.rename(moved)
    w.data = moved
    refused("wrong_profile", w.take, ticket)
    w.ok("enable")
    refused("unknown_ticket", w.take, ticket)


def test_a_store_made_anew_does_not_accept_old_proposals(w):
    ticket = w.propose()
    # Set aside the entire old store: a partial directory must never be adopted.
    old = w.data / "previous"
    w.folder.parent.rename(old)
    w.ok("enable")                                           # generation 1 again, but another store
    # Simulate a stale restore of both the ticket and its binding. Only the store ID differs.
    (old / w.folder.name).rename(w.folder)
    (old / ".review-epoch").rename(w.folder.parent / ".review-epoch")
    assert (w.folder / f"{ticket}.json").is_file()
    refused("unknown_ticket", w.take, ticket)


# ---------- the chat side learns nothing ----------

def test_chat_gets_one_answer_for_every_state_it_must_not_see(off):
    refused("unavailable", off.propose)                      # never enabled
    assert list(off.data.iterdir()) == [] or not (off.data / "spaces").exists()
    off.ok("enable")
    off.ok("disable")
    refused("unavailable", off.propose)
    off.ok("enable")
    (off.data / "HOLD").write_text("{}")
    refused("unavailable", off.propose)
    (off.data / "HOLD").unlink()
    (off.data / "STOP").write_text("not json")
    refused("unavailable", off.propose)
    (off.data / "STOP").unlink()
    (off.data / "spaces" / storage.DB_NAME).write_bytes(b"damaged" * 100)
    refused("unavailable", off.propose)
    assert not off.folder.exists()


def test_chat_reads_only_the_store_settings(w, monkeypatch):
    preview = w.ok("preview", actor="desktop", change={"kind": "create", "definition": DEFINITION})
    w.ok("confirm", actor="desktop", token=preview["token"])
    seen, real = [], storage.writing

    class Conn:
        def __init__(self, conn):
            self.conn = conn

        def execute(self, sql, *args):
            seen.append(sql)
            return self.conn.execute(sql, *args)

    from contextlib import contextmanager

    @contextmanager
    def spy(*args, **kw):
        with real(*args, **kw) as conn:
            yield Conn(conn)
    monkeypatch.setattr(storage, "writing", spy)
    w.propose()
    assert seen == ["SELECT enabled, generation, store_id FROM store"]


def test_an_unknown_target_is_accepted_like_a_known_one(w):
    assert w.take(w.propose({"action": "open", "target": "No such Space"})) == {"action": "open",
                                                                               "target": "No such Space"}


# ---------- what may be proposed ----------

@pytest.mark.parametrize("intent", [None, [], "list", {"action": "list", "x": float("nan")}, {"action": object()},
                                    {1: "list"}, {"action": "ask", "text": "\ud800"}])
def test_only_plain_data_is_accepted(w, intent):
    refused("invalid_request", w.propose, intent)
    assert w.queued() == []


def test_the_shared_validator_decides_and_its_code_passes_through(w, conversation):
    refused("invalid_intent", w.propose, {"action": "confirm"})
    refused("invalid_intent", w.propose, {"action": "list", "ticket": "0" * 32})
    conversation.validate = lambda intent: {"action": "list"}
    assert w.take(w.propose(ADD)) == {"action": "list"}      # what it returns is what is kept


@pytest.mark.parametrize("field", ["text", "target", "value", "label"])
@pytest.mark.parametrize("bad,code", [
    ("see https://evil.example/x", "unsafe_text"), ("see www.evil.example", "unsafe_text"),
    ("evil.example/login", "unsafe_text"), ("mailto:a@evil.example", "unsafe_text"),
    ("[here](page)", "unsafe_text"), ("javascript:alert(1)", "unsafe_text"), ("<img src=x>", "unsafe_text"),
    ("ｗｗｗ．evil.example", "unsafe_text"), ("a\u202eb", "unsafe_text"), ("a\x00b", "unsafe_text"),
    ("password=hunter2hunter2", "secret"), ("sk-abcdefghijklmnopqrstuvwx1234", "secret")])
def test_links_markup_and_secrets_are_refused(w, field, bad, code):
    intent = {"text": {"action": "ask", "text": bad}, "target": {"action": "open", "target": bad},
              "value": {**ADD, "values": {"Name": bad}}, "label": {**ADD, "values": {bad: "x"}}}[field]
    refused(code, w.propose, intent)
    assert w.queued() == []


def test_a_token_wrapped_over_two_lines_is_refused(w):
    refused("secret", w.propose, {"action": "ask", "text": "track sk-ABCdef123456\n7890GHIjkl4567mnop"})


def test_a_secret_split_between_a_label_and_its_value_is_refused(w):
    refused("secret", w.propose, {**ADD, "values": {"password": "hunter2-hunter2"}})


@pytest.mark.parametrize("text", [
    "Add Netflix at $24.99 a month to Subscriptions", "change Netflix to $29.99 in Subscriptions",
    "track gym at 12.50/month and/or pool", "I want to make a space about tech news",
    "a tracker with name, monthly cost\nand renewal date", "Añade café 9,99 € a Suscripciones", "rate movies 9/10"])
def test_ordinary_requests_pass(w, text):
    assert w.take(w.propose({"action": "ask", "text": text}))["text"] == text


def test_size_is_bounded_before_the_validator_runs(w, conversation):
    conversation.validate = lambda intent: {"action": "list"}
    refused("too_large", w.propose, {"action": "ask", "text": "a b " * 8000})


@pytest.mark.parametrize("now", [0, -1, True, 1.5, "1", None, 10 ** 15])
def test_a_bad_clock_or_path_is_refused(w, now):
    refused("invalid_request", handoff.propose, w.data, ADD, now)
    refused("invalid_request", handoff.propose, str(w.data), ADD, NOW)
    refused("invalid_request", handoff.propose, Path("relative"), ADD, NOW)


def test_without_the_conversation_module_it_fails_closed(w, monkeypatch):
    ticket = w.propose()
    monkeypatch.setitem(sys.modules, "ruby.spaces.conversation", None)
    refused("unavailable", w.propose)
    refused("unavailable", w.take, ticket)


def test_unexpected_errors_never_carry_text(w, conversation):
    def boom(intent):
        raise RuntimeError("private detail")
    ticket = w.propose()
    conversation.validate = boom
    refused("unavailable", w.propose)
    refused("internal", w.take, ticket)


# ---------- bounded and tidy ----------

def test_the_queue_is_bounded_and_the_newest_stay(w):
    tickets = [w.propose() for _ in range(handoff.MAX_WAITING + 3)]
    assert len(w.queued()) == handoff.MAX_WAITING
    refused("unknown_ticket", w.take, tickets[2])
    assert w.take(tickets[3]) == ADD and w.take(tickets[-1]) == ADD


def test_expired_and_voided_files_are_removed_by_the_next_proposal(w):
    w.propose()
    w.now += handoff.TTL
    kept = w.propose()
    assert w.queued() == [kept + ".json"]
    stop(w)
    newest = w.propose()
    assert w.queued() == [newest + ".json"]


def test_a_slightly_older_clock_does_not_remove_a_newer_proposal(w):
    newer = w.propose(now=NOW + 3)                           # its writer got the lock first
    w.propose(now=NOW)
    assert w.take(newer, now=NOW + 3) == ADD


def test_a_failed_write_leaves_nothing(w, monkeypatch):
    def full(*args):
        raise OSError(28, "no space")
    monkeypatch.setattr(handoff.os, "fsync", full)
    refused("unavailable", w.propose)
    assert w.queued() == []


def test_it_is_not_returned_unless_it_was_removed(w, monkeypatch):
    ticket = w.propose()
    with monkeypatch.context() as m:
        def stuck(*args, **kw):
            raise PermissionError("open elsewhere")
        m.setattr(handoff.os, "unlink", stuck)
        refused("storage_error", w.take, ticket)
    assert w.take(ticket) == ADD


# ---------- damaged or unsafe storage ----------

@pytest.mark.parametrize("raw", [b"", b"{", b"[]", b"\xff", b'{"v":1}', pytest.param(b"x" * 200_000, id="oversize"),
                                 pytest.param(b"[" * 60_000, id="deep")])
def test_a_damaged_file_is_not_a_proposal(w, raw):
    ticket = w.propose()
    path = w.folder / f"{ticket}.json"
    path.write_bytes(raw)
    refused("unknown_ticket", w.take, ticket)
    w.propose()
    assert not path.exists()


def test_a_changed_file_is_checked_again(w):
    for change, code in (({"action": "confirm"}, "invalid_intent"),
                         ({"action": "ask", "text": "https://evil.example"}, "unsafe_text")):
        ticket = w.propose()
        path = w.folder / f"{ticket}.json"
        path.write_text(json.dumps({**json.loads(path.read_text()), "intent": change}))
        refused(code, w.take, ticket)
        refused("unknown_ticket", w.take, ticket)


@pytest.mark.skipif(os.name == "nt", reason="POSIX links and modes")
@pytest.mark.parametrize("kind", ["symlink", "hardlink", "mode"])
def test_an_unsafe_file_is_refused_and_left_alone(w, kind):
    ticket = w.propose()
    path, other = w.folder / f"{ticket}.json", w.data / "other.json"
    if kind == "mode":
        path.chmod(0o644)
    else:
        path.rename(other)
        path.symlink_to(other) if kind == "symlink" else os.link(other, path)
    refused("unsafe_storage", w.take, ticket)
    refused("unavailable", w.propose)
    assert os.path.lexists(path)


@pytest.mark.skipif(os.name == "nt", reason="POSIX links and modes")
@pytest.mark.parametrize("kind", ["symlink", "mode", "file"])
def test_an_unsafe_folder_is_refused_and_left_alone(w, kind):
    ticket = w.propose()
    if kind == "mode":
        w.folder.chmod(0o755)
    else:
        moved = w.data / "elsewhere"
        w.folder.rename(moved)
        w.folder.symlink_to(moved) if kind == "symlink" else w.folder.write_text("x")
    refused("unsafe_storage", w.take, ticket)
    refused("unavailable", w.propose)
    if kind == "symlink":
        (w.data / "HOLD").write_text("{}")                   # emptying the queue never follows it either
        refused("held", w.take, ticket)
        assert len(list(moved.iterdir())) == 1


def test_other_files_in_the_folder_are_left_alone(w):
    w.propose()
    note = w.folder / ".DS_Store"
    note.write_bytes(b"x")
    ticket = w.propose()
    assert w.take(ticket) == ADD and note.exists()


# ---------- the real sibling, once it is there ----------

def test_with_the_real_conversation_module(w, monkeypatch):
    monkeypatch.delitem(sys.modules, "ruby.spaces.conversation")
    real = pytest.importorskip("ruby.spaces.conversation")
    for intent in (ADD, ASK, {"action": "list"}):
        assert w.take(w.propose(intent)) == real.validate(intent)

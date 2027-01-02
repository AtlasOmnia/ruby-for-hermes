"""A pause ends every Spaces review and chat link made before it, whoever lifts it and whether or not anybody looked.

Black box: the real CLI, phone commands, Ruby Controls, expiry, STOP and Spaces service on an invented profile. Nothing
here imports the pause record itself; where a test needs its file, it is whatever first appears when a review is made.
The Spaces clock stays inside both lifetimes (120 s for a review, 15 min for a link), so "expired" cannot hide a miss.
"""
from __future__ import annotations

import errno
import hashlib
import json
import multiprocessing
import os
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import ruby
import rubyctl
from ruby import controls, phone, safety, store, win_io
from ruby.missions import permissions
from ruby.spaces import conversation, handoff, news, refresh, service, storage, worker
from ruby.spaces.contract import Context

CORE = Path(__file__).resolve().parents[1]
NOW = 1_800_000_000                                     # 2027-01-15 08:00 UTC
IDENTITY = ["basic", "", "", "reader"]
OWNER = hashlib.sha256(json.dumps(["session", *IDENTITY]).encode()).hexdigest()
NEWS = {"action": "news", "focus": "ai_only"}
IDENT = {"home_chat_id": "1", "allowed_users": ["1"]}
HELD, NO_TOKEN, NO_TICKET = ({"ok": False, "code": code} for code in ("held", "unknown_token", "unknown_ticket"))
SHORT = 30                                              # seconds; the phone and Controls offer no pause this short
STORY = {"id": "a" * 64, "title": "Invented headline", "summary": "Invented summary", "category": "ai",
         "source": "TechCrunch", "url": "https://techcrunch.com/2027/01/15/invented/", "published": NOW - 60}


def definition(title):
    return {"schema": "ruby-spaces/v1", "title": title, "fields": [{"key": "name", "label": "Name", "type": "text"}],
            "widgets": [{"type": "table", "title": "All"}]}


class World:
    def __init__(self, root: Path):
        self.root, self.now, self.n, self.said = root, NOW, 0, []
        self.profile = root / "profiles" / "ruby"
        self.data = self.profile / "workspace"
        self.profile.mkdir(parents=True)
        assert permissions.make_private_dir(self.data)

    @property
    def when(self):
        return datetime.fromtimestamp(self.now, timezone.utc)

    @property
    def hold_file(self):
        return self.data / "HOLD"

    # ---------- Spaces ----------

    def ctx(self, actor="web", *, caller=None, session="one-login", clock=None):
        self.n += 1
        return Context(self.data, actor, caller or (OWNER if actor == "web" else "local"), session, f"turn-{self.n}",
                       clock or (lambda: self.now))

    def ask(self, op, actor="web", *, caller=None, session="one-login", clock=None, **fields):
        return service.handle(self.ctx(actor, caller=caller, session=session, clock=clock), {"op": op, **fields})

    def ok(self, op, actor="web", **fields):
        reply = self.ask(op, actor, **fields)
        assert reply["ok"] is True, reply
        return reply

    def review(self, actor="web", title="Tools", **kw):
        return self.ok("preview", actor, change={"kind": "create", "definition": definition(title)}, **kw)["token"]

    def link(self, intent=NEWS):
        return handoff.propose(self.data, intent, self.now)

    def enroll(self):
        self.ok("enable", "operator")
        self.ok("owner", "operator", identity=IDENTITY)
        return self

    def titles(self):
        return [space["title"] for space in self.ok("list", "operator")["spaces"]]

    def outstanding(self):
        """One of everything that could still change something later, as the request that would use it."""
        return {"confirm": ("confirm", "web", {"token": self.review()}),
                "cancel": ("cancel", "web", {"token": self.review()}),
                "desktop": ("confirm", "desktop", {"token": self.review("desktop")}),
                "operator": ("confirm", "operator", {"token": self.review("operator")}),
                "link": ("assistant", "web", {"ticket": self.link()}),
                "desktop link": ("assistant", "desktop", {"ticket": self.link()})}

    def use(self, work):
        return {name: self.ask(op, actor, **fields) for name, (op, actor, fields) in work.items()}

    def fresh_work_succeeds_once(self):
        before = len(self.titles())
        token = self.ok("assistant", ticket=self.link({"action": "create", "text": "a reading list"}))
        token = token["result"]["review"]["token"]
        self.ok("confirm", token=token)
        assert self.ask("confirm", token=token) == {"ok": False, "code": "already_applied"}
        self.ok("confirm", token=self.review(title="Fresh"))
        assert len(self.titles()) == before + 2

    # ---------- HOLD ----------

    def cli(self, command, check=True):
        argv = [sys.executable, "-B", str(CORE / "rubyctl.py"), command, "--hermes-home", str(self.root)]
        done = subprocess.run(argv, capture_output=True, text=True, timeout=60,
                              env={**os.environ, "HERMES_HOME": str(self.profile), "RUBY_NO_NETWORK": "1"})
        self.said.append(done.stdout + done.stderr)
        assert not check or done.returncode == 0, self.said[-1]
        return done

    def say(self, text):
        reply = phone.handle(self.profile, None, ident=IDENT, chat_id="1", user_id="1", from_bot=False, message_id="1",
                             text=text, now=self.when)
        return reply["outcome"]

    def hold(self, how):
        end = self.when + timedelta(seconds=SHORT)
        if how == "cli":
            self.cli("hold")
        elif how == "auto":
            with closing(store.open_store(self.data)) as conn:
                safety.stop(conn, self.data, "duplicate_send", self.when)
        elif how == "phone short":
            assert phone.write_phone_hold(self.data, command="pause", now=self.when, expires_at=end, source={})
        elif how == "ui short":
            assert controls.write_ui_hold(self.data, command="pause", now=self.when, expires_at=end)
        elif how.startswith("phone "):
            assert self.say(how[6:]) == "hold_set"
        else:
            assert controls.control(self.data, how, now=self.when)["outcome"] == "hold_set"
        assert self.hold_file.exists()

    def lift(self, how):
        if how == "cli":
            self.cli("unhold")
        elif how == "phone":
            assert self.say("resume") == "lifted"
        elif how == "ui":
            assert controls.control(self.data, "resume", now=self.when)["outcome"] == "lifted"
        else:
            self.now += SHORT
            assert phone.expire_hold(self.data, self.when) is True
        assert not self.hold_file.exists()

    def cycle(self):
        self.hold("pause_1h")
        self.lift("ui")

    # ---------- files ----------

    def files(self):
        """Every entry below ``spaces``: its bytes, or None for anything that is not a plain file."""
        top = self.data / "spaces"
        return {path.relative_to(top).as_posix(): path.read_bytes() if stat.S_ISREG(os.lstat(path).st_mode) else None
                for path in sorted(top.rglob("*"))}

    def rows(self, table, file="state.sqlite3"):
        with closing(sqlite3.connect(f"{(self.data / 'spaces' / file).as_uri()}?mode=ro", uri=True)) as conn:
            return conn.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall()

    def sql(self, statement, *values):
        with closing(sqlite3.connect(self.data / "spaces" / "state.sqlite3")) as conn, conn:
            assert conn.execute(statement, values).rowcount

    def record(self):
        """The file that the first review created."""
        before = set(self.files())
        self.review()
        new = sorted(set(self.files()) - before)
        assert len(new) == 1, f"the first review must leave exactly one pause record, not {new}"
        return self.data / "spaces" / new[0]


@pytest.fixture
def blank(tmp_path, monkeypatch):
    for name in ("RUBY_DATA", "RUBY_NOW", "RUBY_MODE", "HERMES_HOME", "RUBY_PACKAGE_DIR"):
        monkeypatch.delenv(name, raising=False)
    return World(Path(os.path.realpath(tmp_path)) / "isolated")


@pytest.fixture
def w(blank):
    return blank.enroll()


def stale(work):
    return {name: NO_TICKET if "ticket" in fields else NO_TOKEN for name, (_, _, fields) in work.items()}


# ---------- every supported way in and out ----------

ROUTES = [("cli", "cli"), ("auto", "cli"), ("phone pause 1h", "cli"), ("pause_1h", "ui"), ("phone pause 1h", "phone"),
          ("pause_1h", "phone"), ("phone pause 1h", "ui"), ("phone stop", "phone"), ("stop_today", "ui"),
          ("phone short", "expiry"), ("ui short", "expiry")]


@pytest.mark.parametrize("seen", [False, True], ids=["unseen", "seen"])
@pytest.mark.parametrize("on, off", ROUTES, ids=[f"{on}-{off}".replace(" ", "_") for on, off in ROUTES])
def test_nothing_from_before_a_pause_works_after_it(w, on, off, seen):
    work = w.outstanding()
    w.hold(on)
    if seen:
        assert w.ask("list") == w.ask("list", "desktop") == HELD
        assert w.use(work) == dict.fromkeys(work, HELD)
    w.lift(off)
    assert w.use(work) == stale(work)
    assert w.titles() == []
    w.fresh_work_succeeds_once()


def test_two_identical_pauses_in_one_second_are_two_pauses(w):
    work, holds = [], []
    for _ in range(3):
        work.append(w.outstanding())
        w.hold("pause_1h")
        holds.append(w.hold_file.read_bytes())
        w.lift("ui")
    assert holds[0] == holds[1] == holds[2]             # nothing but the pause itself tells them apart
    assert [w.use(each) for each in work] == [stale(each) for each in work]
    w.fresh_work_succeeds_once()


CHILD = """
import json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from ruby.spaces import handoff, service
from ruby.spaces.contract import Context
data, now, ask = Path(sys.argv[2]), int(sys.argv[3]), json.loads(sys.argv[4])
if "intent" in ask:
    print(json.dumps(handoff.propose(data, ask["intent"], now)))
else:
    print(json.dumps(service.handle(Context(data, *ask["who"], lambda: now), ask["request"])))
"""


def elsewhere(w, op=None, **fields):
    """The same request from a process of its own, which must answer in time."""
    w.n += 1
    ask = {"who": ["web", OWNER, "one-login", f"turn-{w.n}"], "request": {"op": op, **fields}} if op else fields
    done = subprocess.run([sys.executable, "-B", "-c", CHILD, str(CORE), str(w.data), str(w.now), json.dumps(ask)],
                          capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    w.said.append(done.stderr)
    return json.loads(done.stdout)


def test_no_process_has_to_live_through_the_pause(w):
    change = {"kind": "create", "definition": definition("Tools")}
    old = elsewhere(w, "preview", change=change)["token"], elsewhere(w, intent=NEWS)
    w.cli("hold")
    w.cli("unhold")
    fresh = elsewhere(w, "preview", change=change)["token"], elsewhere(w, intent=NEWS)
    assert elsewhere(w, "confirm", token=old[0]) == NO_TOKEN
    assert elsewhere(w, "assistant", ticket=old[1]) == NO_TICKET
    assert elsewhere(w, "confirm", token=fresh[0])["ok"] and elsewhere(w, "assistant", ticket=fresh[1])["ok"]
    assert w.titles() == ["Tools"]


def test_a_pause_of_one_profile_leaves_another_alone(w, tmp_path):
    other = World(Path(os.path.realpath(tmp_path)) / "other").enroll()
    token, ticket = w.review(), w.link()
    other.review()
    other.cycle()
    assert w.ask("confirm", token=token)["ok"] and w.ask("assistant", ticket=ticket)["ok"]


# ---------- a pause that runs out ----------

@pytest.mark.parametrize("armed", [True, False], ids=["old_work", "no_old_work"])
@pytest.mark.parametrize("how", ["phone short", "ui short"])
def test_an_expired_pause_counts_before_the_tick_and_only_once(w, how, armed):
    old, second = (w.outstanding(), w.outstanding()) if armed else ({}, {})
    w.hold(how)
    w.now += SHORT - 1
    assert w.ask("preview", change={"kind": "create", "definition": definition("Early")}) == HELD
    w.now += 1                                          # exactly the expiry; no tick has run
    assert w.use(old) == stale(old)
    now_ok, later, ticket = w.review(title="At once"), w.review(title="Later"), w.link()
    w.ok("confirm", token=now_ok)
    assert w.hold_file.exists()
    assert phone.expire_hold(w.data, w.when) is True and not w.hold_file.exists()
    w.ok("confirm", token=later)                        # the cleanup is not a second pause
    w.ok("assistant", ticket=ticket)
    assert w.use(second) == stale(second)
    assert sorted(w.titles()) == ["At once", "Later"]


@pytest.mark.parametrize("off", ["ui", "expiry"])
def test_a_second_pause_over_an_expired_one_is_a_pause_of_its_own(w, off):
    first = w.outstanding()
    w.hold("ui short")
    w.now += SHORT
    between = w.outstanding()
    w.hold("phone short")                               # replaces the expired file the tick never removed
    w.lift(off)
    assert (w.use(first), w.use(between)) == (stale(first), stale(between))
    w.fresh_work_succeeds_once()


@pytest.mark.parametrize("stronger, off", [("phone pause 24h", "phone"), ("phone stop", "ui"), ("stop_today", "cli")])
def test_a_short_pause_over_a_stronger_one_opens_nothing_when_it_ends(w, stronger, off):
    old = w.outstanding()
    w.hold(stronger)
    w.hold("ui short")
    w.now += SHORT                                      # over, but what it replaced is still in force
    assert w.use(old) == dict.fromkeys(old, HELD)
    assert w.ask("preview", change={"kind": "create", "definition": definition("Gap")}) == HELD
    with pytest.raises(ValueError, match="^unavailable$"):
        w.link()
    assert phone.expire_hold(w.data, w.when) is True and w.hold_file.exists()
    assert w.ask("list") == HELD
    w.lift(off)
    assert w.use(old) == stale(old)
    w.fresh_work_succeeds_once()


# ---------- what a pause must not cost ----------

@pytest.fixture
def furnished(w, monkeypatch):
    """A profile in use: a Tech News page with settings, a saved story and a brief, an entry, a grant and receipts."""
    monkeypatch.setattr(refresh, "project", lambda data, source, now: {"source": source, "as_of": now, "items": []})
    monkeypatch.setattr(worker, "_clock", lambda: w.now)
    w.used, w.dropped = w.ok("assistant", intent=NEWS)["result"]["review"]["token"], w.review()
    w.sid = w.ok("confirm", token=w.used)["id"]
    w.ok("cancel", token=w.dropped)
    w.feed = lambda action="read", **kw: w.ok("news", id=w.sid, action=action, **kw)["result"]
    review = w.feed("settings_preview", version=w.feed()["version"], focus="ai_only", daily=True, brief=True,
                    zone="UTC", interests=["Robotics"])
    w.feed("settings_confirm", token=review["token"])
    w.feed("refresh", version=w.feed()["version"])
    counts = news.run_due(w.data, w.now, collect=lambda focus, now: [STORY], deliver=worker.inbox(w.data))
    assert (counts["fetched"], counts["briefs"]) == (1, 1)
    w.feed("save", version=w.feed()["version"], story=STORY["id"])
    tools = w.ok("confirm", token=w.review())
    row = w.ok("preview", change={"kind": "add", "id": tools["id"], "rev": tools["rev"], "values": {"name": "Saw"}})
    tools = w.ok("confirm", token=row["token"])
    w.ok("grant", "operator", id=tools["id"], rev=tools["rev"], source="goals")
    return w


def holdings(w):
    feed = {key: value for key, value in w.feed().items() if key not in ("version", "pending", "error")}
    assert feed["daily"] and feed["brief"] and feed["saved"] and feed["inbox"] and feed["interests"] == ["Robotics"]
    tables = {name: w.rows(name) for name in ("store", "spaces", "records", "undo", "grants", "receipts")}
    assert all(tables.values())
    return tables, feed


@pytest.mark.parametrize("seen", [False, True], ids=["unseen", "seen"])
def test_a_pause_costs_reviews_and_links_and_nothing_else(furnished, seen):
    w = furnished
    before, work = holdings(w), w.outstanding()
    w.hold("pause_1h")
    if seen:
        assert w.ask("list") == HELD
    w.lift("ui")
    assert w.use(work) == stale(work)
    assert holdings(w) == before
    assert w.ask("confirm", token=w.used) == {"ok": False, "code": "already_applied"}
    assert w.ask("cancel", token=w.dropped) == {"ok": False, "code": "cancelled"}
    assert w.ok("status")["enabled"] and w.ok("disable", "operator")["enabled"] is False


@pytest.mark.parametrize("seen", [False, True], ids=["unseen", "seen"])
def test_a_queued_headline_refresh_ends_only_with_a_pause_somebody_saw(furnished, seen):
    w = furnished
    w.feed("refresh", version=w.feed()["version"])
    w.hold("pause_1h")
    if seen:
        assert w.ask("list") == HELD
    w.lift("ui")
    assert w.feed()["pending"] is not seen
    assert news.run_due(w.data, w.now, collect=lambda focus, now: [STORY])["fetched"] == (0 if seen else 1)


def test_a_headline_fetch_that_outlives_a_pause_is_kept(furnished):
    w = furnished
    w.feed("refresh", version=w.feed()["version"])

    def collect(focus, now):
        w.cycle()
        return [STORY]
    assert news.run_due(w.data, w.now, collect=collect)["fetched"] == 1


def test_asking_for_a_resume_that_does_not_happen_ends_nothing(w):
    token, ticket, before = w.review(), w.link(), w.files()
    w.cli("unhold")
    assert w.say("resume") == "none"
    assert controls.control(w.data, "resume", now=w.when)["outcome"] == "none"
    assert phone.expire_hold(w.data, w.when) is False
    assert w.files() == before
    assert w.ask("confirm", token=token)["ok"] and w.ask("assistant", ticket=ticket)["ok"]


def test_starting_or_keeping_a_pause_writes_nothing_for_spaces(w):
    w.review()
    w.link()
    before = w.files()
    for how in ("phone pause 1h", "pause_1h", "phone stop", "ui short"):
        w.hold(how)
        assert w.files() == before
    w.now += SHORT
    assert phone.expire_hold(w.data, w.when) is True    # puts the stop back; not a lift
    assert w.hold_file.exists() and w.files() == before
    w.cli("hold")
    assert w.say("resume") == "refused"
    assert controls.control(w.data, "resume", now=w.when)["outcome"] == "refused"
    assert w.files() == before


def test_only_a_new_review_or_link_starts_the_record(blank):
    w = blank
    w.cli("hold")
    w.cli("unhold")
    assert not (w.data / "spaces").exists()             # a profile without Spaces is left without it
    w.enroll()
    before = set(w.files())
    w.ok("list")
    w.ok("status")
    assert w.ask("show", id="spc_" + "0" * 12)["code"] == "not_found"
    assert w.ask("confirm", token="A" * 43) == w.ask("cancel", token="A" * 43) == NO_TOKEN
    assert w.ask("assistant", ticket="0" * 32) == NO_TICKET
    w.ok("tick", "tick")
    w.hold("pause_1h")
    assert w.ask("preview", change={"kind": "create", "definition": definition("Held")}) == HELD
    with pytest.raises(ValueError, match="^unavailable$"):
        w.link()
    w.lift("ui")
    w.cli("hold")
    w.cli("unhold")
    assert set(w.files()) == before
    w.record()


# ---------- what was made without the record ----------

@pytest.mark.parametrize("stopped", [False, True], ids=["never_stopped", "stopped"])
@pytest.mark.parametrize("armed", [False, True], ids=["no_record", "record"])
def test_reviews_and_links_of_an_older_ruby_are_refused(w, stopped, armed):
    stop = ""
    if stopped:
        w.hold("phone stop")
        w.lift("phone")
        stop = json.loads((w.data / "STOP").read_text())["stop_id"]
    path = w.record()
    work = w.outstanding()
    # Exactly what Ruby stored before: the plain STOP id, and the link's digest over it.
    w.sql("UPDATE pending SET stop = ?", stop)
    made_under = hashlib.sha256(json.dumps([w.rows("store")[0][3], w.rows("store")[0][2], stop]).encode()).hexdigest()
    for file in (w.data / "spaces" / "handoff").iterdir():
        file.write_text(json.dumps({**json.loads(file.read_text()), "bound": made_under}))
    if not armed:
        path.unlink()
    assert w.use(work) == stale(work)
    assert w.titles() == []
    w.fresh_work_succeeds_once()


def test_a_lost_record_ends_old_work_and_never_revives_it(w):
    path = w.record()
    first, second = w.outstanding(), w.outstanding()
    path.unlink()
    assert w.use(first) == stale(first)
    assert not path.exists()                            # using a token is no reason to start a new one
    w.fresh_work_succeeds_once()
    assert path.exists()
    assert w.use(second) == stale(second)


# ---------- a record that cannot be trusted ----------

def spoil(path, kind):
    good = path.read_bytes()
    aside = path.parents[2] / "aside"
    if kind in ("symlink", "directory", "fifo"):
        path.unlink()
    if kind == "symlink":
        aside.write_bytes(good)
        aside.chmod(0o600)
        path.symlink_to(aside)
    elif kind == "directory":
        permissions.make_private_dir(path)
    elif kind == "fifo":
        os.mkfifo(path, 0o600)
    elif kind == "hard link":
        os.link(path, aside)
    elif kind == "readable by others":
        path.chmod(0o644)
    elif kind == "shared by an access list":
        subprocess.run(["/bin/chmod", "+a", "everyone allow read", str(path)], check=True)
    else:
        path.write_bytes({"empty": b"", "short": good[:-1], "noise": b"\xff" * len(good),
                          "oversized": good + b" " * 100_000}[kind])


POSIX_ONLY = pytest.mark.skipif(os.name == "nt", reason="POSIX file types and modes")
MAC_ONLY = pytest.mark.skipif(sys.platform != "darwin", reason="macOS access lists")
UNSAFE = {"directory": (), "hard link": (), "symlink": POSIX_ONLY, "fifo": POSIX_ONLY, "readable by others": POSIX_ONLY,
          "shared by an access list": MAC_ONLY}
CORRUPT = ("empty", "short", "noise", "oversized")


@pytest.mark.parametrize("kind", [*(pytest.param(kind, marks=mark) for kind, mark in UNSAFE.items()), *CORRUPT])
def test_an_unsafe_record_opens_nothing_and_keeps_the_hold(w, kind):
    path = w.record()
    good, work, again = path.read_bytes(), w.outstanding(), w.outstanding()
    spoil(path, kind)
    found = os.lstat(path)
    try:
        refused = {"ok": False, "code": "unsafe_storage"}
        assert elsewhere(w, "confirm", token=work["confirm"][2]["token"]) == refused      # and without blocking
        assert w.use(work) == dict.fromkeys(work, refused)
        assert w.ask("preview", change={"kind": "create", "definition": definition("No")}) == refused
        with pytest.raises(ValueError, match="^unavailable$"):
            w.link()
        assert w.titles() == []                         # reading is not affected
        w.cli("hold")                                   # nor is pausing
        done = w.cli("unhold", check=False)
        assert w.hold_file.exists() is (done.returncode != 0) is ("HOLD off" not in done.stdout)
        if kind in UNSAFE:                              # a merely damaged one may also be replaced by the resume
            assert w.hold_file.exists() and "HOLD changed" not in done.stdout
            assert (os.lstat(path).st_ino, os.lstat(path).st_mode) == (found.st_ino, found.st_mode)     # left as found
    finally:
        if kind == "shared by an access list":
            subprocess.run(["/bin/chmod", "-N", str(path)], check=True)
    if w.hold_file.exists():                            # put right by hand, then resumed
        shutil.rmtree(path) if path.is_dir() and not path.is_symlink() else path.unlink()
        fd = win_io.open_file(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(good)
        w.lift("cli")
    assert w.use(again) == stale(again)
    w.fresh_work_succeeds_once()


@POSIX_ONLY
@pytest.mark.parametrize("kind", ["open to others", "symlink"])
def test_an_unsafe_folder_keeps_the_hold(w, kind):
    work, folder, aside = w.outstanding(), w.data / "spaces", w.data / "aside"
    w.hold("cli")
    if kind == "symlink":
        folder.rename(aside)
        folder.symlink_to(aside, target_is_directory=True)
    else:
        folder.chmod(0o755)
    done = w.cli("unhold", check=False)
    assert done.returncode != 0 and "HOLD off" not in done.stdout and w.hold_file.exists()
    if kind == "symlink":
        folder.unlink()
        aside.rename(folder)
    else:
        folder.chmod(0o700)
    w.lift("cli")
    assert w.use(work) == stale(work)


# ---------- a lift that cannot be recorded ----------

def break_step(mp, w, step, hits):
    def fail(*_, **__):
        hits.append(step)
        raise OSError(errno.ENOSPC, "injected")

    def opens(real):
        def opened(path, flags, *args, **kw):
            if flags & os.O_CREAT and os.path.basename(os.fsdecode(path)) != ".HOLD.lock":
                fail()
            return real(path, flags, *args, **kw)
        return opened

    def syncs(wanted):
        real = os.fsync

        def fsync(fd):
            return fail() if wanted(os.fstat(fd).st_mode) else real(fd)
        return fsync

    def unlinks(path, *args, real=os.unlink, **kw):
        return fail() if Path(path) == w.hold_file else real(path, *args, **kw)

    if step == "create":
        module, name = (win_io, "open_file") if win_io.IS_WINDOWS else (os, "open")
        mp.setattr(module, name, opens(getattr(module, name)))
    elif step == "flush":
        mp.setattr(os, "fsync", syncs(stat.S_ISREG))
    elif step == "replace":
        mp.setattr(win_io if win_io.IS_WINDOWS else os, "replace", fail)
    elif step == "folder":
        mp.setattr(*((win_io, "sync_dir", fail) if win_io.IS_WINDOWS else (os, "fsync", syncs(stat.S_ISDIR))))
    else:
        mp.setattr(os, "unlink", unlinks)


def attempt(w, off, mp, capsys):
    """Try to lift, in this process. True when it says it did, and no wrong explanation when it did not."""
    if off == "cli":
        mp.setattr(sys, "argv", ["rubyctl", "unhold", "--hermes-home", str(w.root)])
        code = rubyctl.main()
        said = capsys.readouterr().out
        assert ("HOLD off" in said) is (code == 0)
        assert "HOLD changed" not in said
        return code == 0
    if off == "ui":
        try:
            return controls.control(w.data, "resume", now=w.when)["outcome"] in ("lifted", "none")
        except controls.ControlsError as error:
            assert error.code == "resume_failed" and w.hold_file.exists()
            return False
    if off == "expiry":
        return phone.expire_hold(w.data, w.when)
    said = []
    mp.setattr(phone, "confirm", lambda conn, home, text, *args, **kw: said.append(text) or "offline")
    outcome = w.say("resume")
    assert said and not {phone.CONFIRM[key] for key in ("resume_refused", "resume_none")} & set(said)
    assert (phone.CONFIRM["resume"] in said) is (outcome == "lifted")
    return outcome in ("lifted", "none")


@pytest.mark.parametrize("step", ["create", "flush", "replace", "folder", "unlink"])
@pytest.mark.parametrize("on, off", [("cli", "cli"), ("pause_1h", "ui"), ("phone pause 1h", "phone"),
                                     ("phone short", "expiry")], ids=["cli", "ui", "phone", "expiry"])
def test_a_lift_that_fails_keeps_the_hold_and_says_so(w, monkeypatch, capsys, on, off, step):
    work, again, hits = w.outstanding(), w.outstanding(), []
    w.hold(on)
    held, names = w.hold_file.read_bytes(), set(w.files())
    if off == "expiry":
        w.now += SHORT
    with monkeypatch.context() as mp:
        break_step(mp, w, step, hits)
        try:
            lifted = attempt(w, off, mp, capsys)
        except OSError:
            if step != "unlink":                        # only the old failure, removing HOLD itself, may surface as is
                raise
            lifted = False
    assert hits and not lifted
    assert w.hold_file.read_bytes() == held
    assert set(w.files()) == names                      # no half-written file
    if off == "expiry":                                 # over all the same: old work is dead, new work is not
        assert w.use(work) == stale(work)
        w.fresh_work_succeeds_once()
    else:
        assert w.use(work) == dict.fromkeys(work, HELD)
    with monkeypatch.context() as mp:
        assert attempt(w, off, mp, capsys)
    assert not w.hold_file.exists()
    assert w.use(again) == stale(again)
    w.fresh_work_succeeds_once()


@pytest.mark.parametrize("off", ["cli", "ui", "phone"])
@pytest.mark.parametrize("how", ["phone stop today", "phone stop", "phone pause 2h", "stop_today", "pause_1h"])
def test_pausing_does_not_need_the_record_and_resuming_does(w, monkeypatch, capsys, off, how):
    work = w.outstanding()
    with monkeypatch.context() as mp:
        mp.setitem(sys.modules, "ruby.review_epoch", None)                   # missing from a damaged install
        mp.delattr(ruby, "review_epoch", raising=False)
        # Independent workspaces: no earlier stop masks the setter under test.
        w.hold(how)
        if off == "cli":
            mp.setattr(sys, "argv", ["rubyctl", "hold", "--hermes-home", str(w.root)])
            assert rubyctl.main() == 0
            capsys.readouterr()
        assert not attempt(w, off, mp, capsys)
        assert w.hold_file.exists()
    w.lift(off)
    assert w.use(work) == stale(work)
    w.fresh_work_succeeds_once()


def test_an_install_without_the_new_module_can_still_be_paused(w, tmp_path):
    work, core = w.outstanding(), tmp_path / "damaged"
    shutil.copytree(CORE / "ruby", core / "ruby", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy(CORE / "rubyctl.py", core)
    (core / "ruby" / "review_epoch.py").unlink(missing_ok=True)

    def cli(command):
        return subprocess.run([sys.executable, "-B", str(core / "rubyctl.py"), command, "--hermes-home", str(w.root)],
                              capture_output=True, text=True, timeout=60,
                              env={**os.environ, "HERMES_HOME": str(w.profile), "RUBY_NO_NETWORK": "1"})
    done = cli("hold")
    assert done.returncode == 0 and w.hold_file.exists(), done.stderr
    done = cli("unhold")
    assert done.returncode != 0 and w.hold_file.exists() and "HOLD off" not in done.stdout
    w.lift("cli")
    assert w.use(work) == stale(work)


def test_a_busy_spaces_store_does_not_block_a_resume(w):
    work = w.outstanding()
    w.hold("pause_1h")
    with closing(sqlite3.connect(w.data / "spaces" / "state.sqlite3", isolation_level=None)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        w.lift("cli")
        conn.execute("ROLLBACK")
    assert w.use(work) == stale(work)


# ---------- at the same moment ----------

def contender(data, job, pipe):
    """In a process of its own: report when HOLD's lock makes it wait, then the outcome."""
    lock = win_io.lock

    def observe(fd, *, exclusive, blocking):
        try:
            lock(fd, exclusive=exclusive, blocking=False)
        except BlockingIOError:
            pipe.send("waiting")
            lock(fd, exclusive=exclusive, blocking=blocking)
    win_io.lock = observe
    if job == "pause":
        pipe.send(controls.control(data, "pause_1h", now=datetime.fromtimestamp(NOW, timezone.utc))["outcome"])
    else:
        ctx = Context(data, "web", OWNER, "one-login", "turn-contender", lambda: NOW)
        pipe.send(service.handle(ctx, {"op": "confirm", "token": job}))


class Contender:
    def __init__(self, data, job):
        spawn = multiprocessing.get_context("spawn")
        self.pipe, send = spawn.Pipe(duplex=False)
        self.child = spawn.Process(target=contender, args=(data, job, send))
        self.started = False

    def wait_in_line(self):
        if not self.started:
            self.started = True
            self.child.start()
            assert self.hear() == "waiting"

    def hear(self):
        assert self.pipe.poll(30)
        return self.pipe.recv()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        if self.started:
            self.child.join(30)
            if self.child.is_alive():
                self.child.terminate()
                self.child.join(5)
        self.pipe.close()


@pytest.mark.parametrize("on, off", [("pause_1h", "ui"), ("phone pause 1h", "phone"), ("pause_1h", "cli")])
def test_a_confirm_waiting_for_the_resume_saves_nothing(w, monkeypatch, capsys, on, off):
    token, unlink = w.review(), os.unlink
    w.hold(on)
    with Contender(w.data, token) as confirm, monkeypatch.context() as mp:
        def at_the_boundary(path, *args, **kw):
            if Path(path) == w.hold_file:
                confirm.wait_in_line()
            return unlink(path, *args, **kw)
        mp.setattr(os, "unlink", at_the_boundary)
        assert attempt(w, off, mp, capsys)
        assert confirm.started and confirm.hear() == NO_TOKEN
    assert w.titles() == []


def test_a_confirm_that_was_first_stands_once(w):
    token = w.review()
    with Contender(w.data, "pause") as pause:
        def clock():                                    # read inside the change, with HOLD's lock taken
            pause.wait_in_line()
            return w.now
        assert w.ask("confirm", token=token, clock=clock)["ok"]
        assert pause.hear() == "hold_set"
    w.lift("ui")
    assert w.ask("confirm", token=token) == {"ok": False, "code": "already_applied"}
    assert w.titles() == ["Tools"]


def hold_is_free(w):
    fd = win_io.open_file(w.data / ".HOLD.lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        win_io.lock(fd, exclusive=True, blocking=False)
        win_io.unlock(fd)
        return True
    except BlockingIOError:
        return False
    finally:
        os.close(fd)


def test_a_pause_at_any_moment_while_a_link_opens_leaves_no_usable_review(w):
    usable, moment = [], 0
    while True:
        moment += 1
        assert moment < 200
        ticket, seen, done = w.link(), 0, []

        def clock():
            nonlocal seen
            seen += 1
            if seen >= moment and not done and hold_is_free(w):
                done.append(seen)
                w.cycle()
            return w.now
        reply = w.ask("assistant", ticket=ticket, clock=clock)
        if not done:
            break
        review = reply["ok"] and reply["result"].get("review")
        if review and w.ask("confirm", token=review["token"])["ok"]:
            usable.append(moment)
    assert moment > 4 and reply["ok"]                   # several moments were tried; without a pause it opens
    assert usable == [] and w.titles() == []


@pytest.mark.parametrize("when", ["before", "after"])
def test_a_pause_between_a_link_and_its_review_leaves_neither(w, monkeypatch, when):
    resolve = conversation.resolve

    def paused(*args, **kw):
        if when == "before":
            w.cycle()
        out = resolve(*args, **kw)
        if when == "after":
            w.cycle()
        return out
    ticket = w.link()
    with monkeypatch.context() as mp:
        mp.setattr(conversation, "resolve", paused)
        assert w.ask("assistant", ticket=ticket)["ok"] is False
    assert w.ask("assistant", ticket=ticket) == NO_TICKET
    w.fresh_work_succeeds_once()


@pytest.mark.parametrize("trigger", ["page", "link", "chat"])
@pytest.mark.parametrize("module, name", [(service, "_forget_held"), (handoff, "_end"), (news, "_cancel")],
                         ids=["all", "links", "news"])
def test_a_late_cleanup_spares_what_came_after_the_resume(furnished, monkeypatch, module, name, trigger):
    w, clean, fresh = furnished, getattr(module, name), []
    old, ticket = w.outstanding(), w.link()
    w.hold("pause_1h")

    def late(*args, **kw):
        # A cleanup that runs inside the store's own change cannot be overtaken, so there is nothing to interleave.
        if not fresh and not storage._GUARD.locked():
            fresh.append(None)
            w.lift("ui")
            fresh[0] = w.review(title="After", session="second"), w.link()
            w.feed("refresh", version=w.feed()["version"])
        return clean(*args, **kw)
    with monkeypatch.context() as mp:
        mp.setattr(module, name, late)
        if trigger == "chat":
            with pytest.raises(ValueError, match="^unavailable$"):
                w.link()
        else:
            assert (w.ask("list") if trigger == "page" else w.ask("assistant", ticket=ticket)) == HELD
    if not fresh:                                       # this request never gets to that step on its own
        w.lift("ui")
        return
    assert w.feed()["pending"]
    w.ok("assistant", ticket=fresh[0][1])
    w.ok("confirm", token=fresh[0][0], session="second")
    assert w.use(old) == stale(old)


# ---------- who may clean up, and what anybody is told ----------

@pytest.mark.parametrize("actor", ["web", "desktop"])
def test_an_owner_who_meets_the_pause_has_nothing_left_waiting(w, actor):
    w.outstanding()
    w.hold("pause_1h")
    assert w.ask("list", actor) == HELD
    assert w.rows("pending") == [] and list((w.data / "spaces" / "handoff").iterdir()) == []


def test_nobody_else_may_throw_work_away(w):
    w.outstanding()
    before = w.files()
    w.hold("pause_1h")
    assert w.ask("list", caller="f" * 64) == HELD       # signed in, but not the owner
    assert w.ask("list", "operator") == w.ask("tick", "tick") == HELD
    assert w.files() == before
    with pytest.raises(ValueError, match="^unavailable$"):
        w.link()
    assert len(w.rows("pending")) == 4                  # chat never touches reviews


def test_no_output_holds_the_record_a_token_or_a_link(w, capfd):
    path = w.record()
    work, secrets, replies = w.outstanding(), [path.read_bytes()], []
    w.cli("hold")
    replies.append(w.use(work))
    w.cli("unhold")
    secrets.append(path.read_bytes())
    replies.append(w.use(work))
    w.cli("hold")
    spoil(path, "noise")
    replies.append(w.use(work))
    w.cli("unhold", check=False)
    out = capfd.readouterr()
    text = json.dumps(replies) + "".join(w.said) + out.out + out.err
    hidden = [value for _, _, fields in work.values() for value in fields.values()]
    for secret in secrets:
        hidden += [found.decode() for found in re.findall(rb"[A-Za-z0-9_-]{16,}", secret)] + [secret.hex()]
    assert [value for value in hidden if value in text] == []

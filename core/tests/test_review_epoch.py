"""The pause epoch on its own: what it stores, when it changes, and what it refuses. Issuance uses enabled synthetic stores.

HOLD files come from Ruby's real writers. Nothing sleeps; times are synthetic."""
from __future__ import annotations

import ast
import errno
import json
import os
import re
import subprocess
import sys
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from ruby import controls, hold_lock, phone, review_epoch as epoch, win_io
from ruby.hands import authority
from ruby.missions import permissions
from test_spaces_pause_cycle import World as SpacesWorld, stale

NOW = 1_800_000_000
T0 = datetime.fromtimestamp(NOW, timezone.utc)
STOP = "s" + "1" * 16
SOURCE = {"chat_id": "1", "message_id": "2", "user_id": "3"}
posix = pytest.mark.skipif(os.name != "posix", reason="POSIX files")


class World:
    def __init__(self, data: Path):
        self.data, self.hold, self.folder = data, data / "HOLD", data / "spaces"
        self.file = self.folder / ".review-epoch"

    def issue(self, at=NOW, stop=""):
        with hold_lock.locked(self.data):
            return epoch.binding(self.data, at, stop, issue=True)

    def read(self, at=NOW, stop=""):
        return epoch.binding(self.data, at, stop)

    def advance(self, at=NOW):
        with hold_lock.locked(self.data) as owner, owner.publish():
            epoch.advance(self.data, at)

    def lift(self, at=NOW):
        self.advance(at)
        self.hold.unlink()

    def pause(self, seconds, at=NOW):
        now = datetime.fromtimestamp(at, timezone.utc)
        assert phone.write_phone_hold(self.data, command="pause", now=now, source=SOURCE,
                                      expires_at=now + timedelta(seconds=seconds))

    def names(self):
        return sorted(p.name for p in self.folder.iterdir())


@pytest.fixture
def bare(tmp_path):
    data = Path(os.path.realpath(tmp_path)) / "workspace"
    assert permissions.make_private_dir(data)
    return World(data)


@pytest.fixture
def w(tmp_path):
    spaces = SpacesWorld(tmp_path)
    assert spaces.ok("enable", "operator")["enabled"] is True
    world = World(spaces.data)
    assert world.names() == ["state.sqlite3"]
    return world


def within(seconds, work):
    """The result of ``work``, or a failure instead of a hang."""
    out = []

    def run():
        try:
            out.append(work())
        except Exception as exc:  # noqa: BLE001 -- handed to the test
            out.append(exc)
    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(seconds)
    assert out, "it blocked"
    return out[0]


def refused(work):
    with pytest.raises(epoch.UnsafeEpoch) as caught:
        work()
    assert not str(caught.value) and caught.value.__cause__ is None and (
        caught.value.__context__ is None or caught.value.__suppress_context__)


# ---------- what is stored, and when ----------

def test_only_issuing_stores_a_private_epoch(w):
    db = w.folder / "state.sqlite3"
    original = db.read_bytes()
    assert w.read() is None and w.names() == ["state.sqlite3"]
    first = w.issue()
    raw = w.file.read_bytes()
    assert re.fullmatch(rb"ruby-review-epoch/1 [0-9a-f]{64} 0{64}\n", raw)
    assert permissions.check_file(w.file) and w.names() == [".review-epoch", "state.sqlite3"]
    assert w.read() == w.issue() == first and w.file.read_bytes() == raw
    assert db.read_bytes() == original


def test_a_binding_is_opaque_and_never_an_older_format(w):
    plain, stopped = w.issue(), w.issue(stop=STOP)
    assert plain != stopped and all(re.fullmatch("review1-[0-9a-f]{64}", b) for b in (plain, stopped))
    secret = w.file.read_text().split()[1]
    assert not any(part in b for b in (plain, stopped) for part in (secret, STOP))


def test_without_spaces_nothing_is_read_written_or_needed(bare, monkeypatch):
    bare.pause(3600)
    before = sorted(bare.data.iterdir())
    monkeypatch.setattr(epoch.permissions, "check_dir", lambda *a, **k: pytest.fail("not this workspace's concern"))
    bare.advance()
    assert bare.read(NOW + 3600) is None
    refused(lambda: bare.issue(NOW + 3600))
    assert sorted(p for p in bare.data.iterdir() if p.name != ".HOLD.lock") == [
        p for p in before if p.name != ".HOLD.lock"]


def test_without_an_issued_review_a_lift_writes_nothing(w, monkeypatch):
    w.pause(3600)
    monkeypatch.setattr(win_io, "replace", lambda *a: pytest.fail("nothing to end"))
    w.lift()
    assert w.names() == ["state.sqlite3"] and w.read() is None


def test_advance_without_a_hold_changes_nothing(w):
    bound, raw = w.issue(), w.file.read_bytes()
    w.advance()
    assert w.file.read_bytes() == raw and w.read() == bound


def test_a_lost_epoch_is_never_replaced_by_an_equal_one(w):
    first = w.issue()
    w.file.unlink()
    assert w.read() is None and w.issue() != first


# ---------- a HOLD in force ----------

def text_hold(w):
    w.hold.write_text("2027-01-01T00:00:00+00:00")


def long_hold(w):
    w.hold.write_text(json.dumps({"v": 1, "by": "phone", "expires_at": "2001-01-01T00:00:00+00:00", "x": "y" * 4096}))


def linked_hold(w):
    other = w.data / "expired"
    other.write_text(json.dumps({"v": 1, "by": "phone", "expires_at": "2001-01-01T00:00:00+00:00"}))
    try:
        w.hold.symlink_to(other)
    except OSError:
        pytest.skip("no symlinks here")


def fifo_hold(w):
    if not hasattr(os, "mkfifo"):
        pytest.skip("no FIFOs here")
    os.mkfifo(w.hold)


IN_FORCE = {
    "pause": lambda w: w.pause(3600),
    "stop": lambda w: phone.write_phone_hold(w.data, command="stop", now=T0, expires_at=None, source=SOURCE),
    "ui": lambda w: controls.write_ui_hold(w.data, command="pause_1h", now=T0, expires_at=T0 + timedelta(hours=1)),
    "cli": text_hold,
    "empty": lambda w: w.hold.touch(),
    "not utf-8": lambda w: w.hold.write_bytes(b"\xff"),
    "deep": lambda w: w.hold.write_text("[" * 4000),
    "no expiry zone": lambda w: w.hold.write_text('{"v": 1, "by": "phone", "expires_at": "2001-01-01T00:00:00"}'),
    "unknown writer": lambda w: w.hold.write_text('{"v": 1, "by": "x", "expires_at": "2001-01-01T00:00:00Z"}'),
    "too long": long_hold, "link": linked_hold, "fifo": fifo_hold, "folder": lambda w: w.hold.mkdir()}


@pytest.mark.parametrize("kind", IN_FORCE)
def test_a_hold_in_force_refuses_and_its_removal_ends_earlier_work(w, kind):
    before, raw = w.issue(), w.file.read_bytes()
    IN_FORCE[kind](w)
    for work in (w.read, w.issue):
        assert type(within(10, work)) is epoch.ActiveHold
    assert w.file.read_bytes() == raw                     # a HOLD, and looking at one, writes nothing
    assert within(10, w.advance) is None
    assert w.file.read_bytes() != raw and w.names() == [".review-epoch", "state.sqlite3"]
    with pytest.raises(epoch.ActiveHold):                 # changed, but not lifted yet
        w.read()
    w.hold.rmdir() if kind == "folder" else w.hold.unlink()
    assert w.read() not in (None, before)


def test_equal_holds_in_one_second_each_count(w):
    seen = [w.issue()]
    for _ in range(4):
        w.pause(3600)
        w.lift()
        seen.append(w.read())
    assert len(set(seen)) == 5


def test_an_unreadable_stop_or_workspace_counts_as_held(w):
    w.issue()
    (w.data / "STOP").write_text("{}")
    with pytest.raises(epoch.ActiveHold):
        w.read()
    with pytest.raises(epoch.ActiveHold):
        epoch.binding(w.data / "missing", NOW, "")


# ---------- an expired HOLD ----------

def test_expiry_ends_earlier_work_once_and_its_removal_ends_nothing_more(w):
    before = w.issue()
    w.pause(60)
    with pytest.raises(epoch.ActiveHold):
        w.read(NOW + 59)
    after = w.read(NOW + 60)                              # nobody removed it yet
    assert after not in (None, before) and w.issue(NOW + 61) == after
    w.advance(NOW + 70)
    assert w.read(NOW + 70) == after                      # a crash here, or an unlink that failed
    w.lift(NOW + 80)
    assert w.read(NOW + 80) == after == w.issue(NOW + 81)


def test_the_first_review_may_come_after_an_expiry(w):
    w.pause(60)
    bound = w.issue(NOW + 60)
    w.lift(NOW + 61)
    assert w.read(NOW + 61) == bound


def test_an_expired_hold_says_nothing_without_the_stored_epoch(w):
    w.pause(60)
    bound = w.issue(NOW + 60)
    w.file.unlink()
    assert w.issue(NOW + 60) != bound


def test_each_expired_hold_counts_even_with_equal_content(w):
    seen = [w.issue()]
    w.pause(60)
    content = w.hold.read_bytes()
    for n in range(1, 4):
        if n > 1:                                         # the same text in another file
            other = w.data / "next"
            other.write_bytes(content)
            os.utime(other, ns=(n, n))
            win_io.replace(other, w.hold)
        seen.append(w.read(NOW + 60))
    assert len(set(seen)) == 4
    w.lift(NOW + 61)
    w.pause(60, NOW + 100)
    seen.append(w.read(NOW + 160))
    assert len(set(seen)) == 5


def test_an_expired_hold_is_known_by_its_content_too(w):
    w.issue()
    w.pause(60)
    first, st = w.read(NOW + 60), w.hold.stat()
    w.hold.write_bytes(w.hold.read_bytes() + b" ")        # the same file and time
    os.utime(w.hold, ns=(st.st_atime_ns, st.st_mtime_ns))
    assert w.hold.stat().st_ino == st.st_ino and w.read(NOW + 60) != first


def test_a_new_pause_over_an_expired_one_ends_the_work_between_them(w):
    w.issue()
    w.pause(60)
    between = w.issue(NOW + 60)
    w.pause(60, NOW + 100)                                # replaces the expired file, writes no epoch
    assert w.read(NOW + 160) != between
    w.lift(NOW + 161)
    assert w.read(NOW + 161) != between


def test_removing_a_pause_before_it_expired_is_an_ordinary_lift(w):
    w.issue()
    w.pause(60)
    derived = w.read(NOW + 60)
    w.lift(NOW + 59)
    assert w.read(NOW + 60) != derived


# ---------- a pause that replaced a stronger stop ----------

KEPT = {"stop": None, "longer": NOW + 7200, "ended": NOW + 30}


@pytest.mark.parametrize("ends", KEPT)
def test_a_kept_stop_still_in_force_refuses_as_the_lift_would(w, ends):
    before = w.issue()
    expires = KEPT[ends] and datetime.fromtimestamp(KEPT[ends], timezone.utc)
    # Match phone.handle: stop is indefinite; only stop_today and pause carry deadlines.
    command = "stop_today" if expires is not None else "stop"
    assert phone.write_phone_hold(w.data, command=command, now=T0, expires_at=expires, source=SOURCE)
    controls.write_ui_hold(w.data, command="pause", now=T0, expires_at=T0 + timedelta(seconds=60))
    late = T0 + timedelta(seconds=60)
    assert "keeps" in phone.read_hold(w.data)
    if phone.kept_hold(phone.read_hold(w.data), late) is None:
        after = w.read(NOW + 60)
        assert ends == "ended" and after != before
        w.lift(NOW + 60)
        assert w.read(NOW + 60) == after
        return
    with pytest.raises(epoch.ActiveHold):
        w.read(NOW + 60)
    w.advance(NOW + 60)                                   # someone resumes now: as any HOLD in force
    assert w.file.read_bytes().endswith(b" " + b"0" * 64 + b"\n")
    w.hold.unlink()
    assert w.read(NOW + 60) != before


@pytest.mark.parametrize("kept", [{}, [], "stop", 0, {"by": "phone", "expires_at": "soon"},
                                  {"by": "other", "expires_at": "2001-01-01T00:00:00Z"}])
def test_an_unclear_kept_stop_counts_as_held(w, kept):
    w.issue()
    w.hold.write_text(json.dumps({"v": 1, "by": "ui", "command": "pause", "expires_at": "2001-01-01T00:00:00Z",
                                  "keeps": kept}))
    with pytest.raises(epoch.ActiveHold):
        w.read()


# ---------- failures ----------

def broken(*_args, **_kwargs):
    raise OSError(errno.ENOSPC, "full /private/name")


def swapped(src, dst):
    os.unlink(src)                                        # reports success, and is not what was written


FAULTS = {"create": (win_io, "open_file", broken), "check": (permissions, "check_fd", broken),
          "flush": (os, "fsync", broken), "replace": (win_io, "replace", broken),
          "lost": (win_io, "replace", swapped), "folder": (win_io, "sync_dir", broken)}


@pytest.mark.parametrize("expired", [False, True])
@pytest.mark.parametrize("fault", FAULTS)
def test_a_failed_save_keeps_the_hold_and_the_next_try_works(w, monkeypatch, fault, expired):
    before = w.issue()
    w.pause(60)
    at = NOW + 60 if expired else NOW
    after = w.read(at) if expired else None
    old, held = w.file.read_bytes(), w.hold.read_bytes()
    module, name, fake = FAULTS[fault]
    real = getattr(module, name)

    def only_when_saving(*args, **kwargs):
        if (name == "open_file" and not args[1] & os.O_CREAT or
                name == "check_fd" and not any(n.endswith(".tmp") for n in w.names())):
            return real(*args, **kwargs)
        return fake(*args, **kwargs)
    with hold_lock.locked(w.data), monkeypatch.context() as m:
        m.setattr(module, name, only_when_saving)
        refused(lambda: epoch.advance(w.data, at))
    assert w.names() == [".review-epoch", "state.sqlite3"] and w.hold.read_bytes() == held
    assert (w.file.read_bytes() == old) == (fault != "folder")
    w.lift(at)
    assert w.read(at) != before and (not expired or w.read(at) == after)


@pytest.mark.parametrize("fault", FAULTS)
def test_a_failed_first_save_issues_nothing(w, monkeypatch, fault):
    module, name, fake = FAULTS[fault]
    real = getattr(module, name)
    with hold_lock.locked(w.data), monkeypatch.context() as m:
        m.setattr(module, name, lambda *a, **k: real(*a, **k) if name == "open_file" and not a[1] & os.O_CREAT
                  else fake(*a, **k))
        refused(lambda: epoch.binding(w.data, NOW, "", issue=True))
    assert not [n for n in w.names() if n.endswith(".tmp")]
    assert w.issue() == w.read()


def test_a_kill_at_any_step_never_brings_earlier_work_back(w):
    """A real process dies without cleanup before the flush, before the replace, after it, and after the lift's save."""
    before = w.issue()
    for step in ("fsync", "replace", "sync_dir", "unlink"):
        w.pause(3600)
        code = ("import os, sys\nfrom pathlib import Path\nfrom ruby import hold_lock, review_epoch, win_io\n"
                "data, at, step = Path(sys.argv[1]), int(sys.argv[2]), sys.argv[3]\n"
                "if step != 'unlink':\n"
                "    setattr(os if step == 'fsync' else win_io, step, lambda *a, **k: os._exit(7))\n"
                "with hold_lock.locked(data):\n    review_epoch.advance(data, at)\n    os._exit(7)\n")
        assert child(code, w.data, NOW, step).returncode == 7
        with pytest.raises(epoch.ActiveHold):
            w.read()
        w.lift()
        assert w.read() != before


# ---------- unsafe files and folders ----------

def replaced_by(make):
    def spoil(w):
        w.file.rename(w.data / "moved")
        make(w)
    return spoil


def symlink(w):
    w.file.symlink_to(w.data / "moved")


def second_name(w):
    os.link(w.file, w.data / "second")


def linked_folder(w):
    w.folder.rename(w.data / "elsewhere")
    w.folder.symlink_to(w.data / "elsewhere", target_is_directory=True)


@pytest.mark.parametrize("kind", ["empty directory", "foreign directory", "file as folder"])
def test_unrelated_spaces_path_is_not_adopted_or_a_barrier_to_lift(bare, kind):
    w = bare
    if kind == "file as folder":
        spaces = SpacesWorld(w.data.parent / "profile")
        assert spaces.ok("enable", "operator")["enabled"] is True
        w = World(spaces.data)
        w.issue()
        w.folder.rename(w.data / "elsewhere")
        w.folder.write_bytes(b"not Ruby")
    else:
        assert permissions.make_private_dir(w.folder)
        if kind == "foreign directory":
            (w.folder / "personal").write_bytes(b"not Ruby")
    w.pause(60)
    found = tree(w)
    assert w.read(NOW + 60) is None
    refused(lambda: w.issue(NOW + 60))
    w.advance()
    w.advance(NOW + 60)
    assert tree(w) == found
    assert phone.lift_phone_hold(w.data, now=T0) == "lifted"
    assert not w.hold.exists() and w.read() is None
    if kind == "file as folder":
        assert w.folder.read_bytes() == b"not Ruby"
    elif kind == "foreign directory":
        assert w.names() == ["personal"] and (w.folder / "personal").read_bytes() == b"not Ruby"
    else:
        assert w.names() == []


def test_orphan_blocks_lift_until_matched_restore_and_revocation(tmp_path):
    spaces = SpacesWorld(tmp_path).enroll()
    w = World(spaces.data)
    pending = spaces.outstanding()
    before = w.read()
    assert before is not None
    w.pause(60)
    held, raw = w.hold.read_bytes(), w.file.read_bytes()
    # All service calls have returned and no consumers run during recovery.
    db = w.folder / "state.sqlite3"
    saved = db.rename(tmp_path / "saved.sqlite3")
    refused(lambda: w.read(NOW + 60))
    refused(lambda: w.issue(NOW + 60))
    refused(lambda: phone.lift_phone_hold(w.data, now=T0))
    assert not phone.expire_hold(w.data, T0 + timedelta(seconds=60))
    assert not db.exists() and w.hold.read_bytes() == held and w.file.read_bytes() == raw
    saved.rename(db)
    assert spaces.ok("disable", "operator")["enabled"] is False
    assert spaces.ok("owner", "operator", identity=None)["enrolled"] is False
    assert spaces.ok("status", "operator")["enabled"] is False
    (w.folder / "handoff").rename(tmp_path / "retired-handoff")
    assert w.hold.read_bytes() == held and w.file.read_bytes() == raw
    assert phone.lift_phone_hold(w.data, now=T0) == "lifted"
    assert not w.hold.exists() and w.file.read_bytes() != raw and w.read() not in (None, before)
    spaces.enroll()
    assert spaces.use(pending) == stale(pending)
    assert spaces.titles() == []
    spaces.fresh_work_succeeds_once()


def text(change):
    return lambda w: w.file.write_bytes(change(w.file.read_bytes()))


SPOILED = {
    "empty": text(lambda raw: b""), "cut": text(lambda raw: raw[:-1]), "longer": text(lambda raw: raw + b"\n"),
    "huge": text(lambda raw: raw * 9999), "other version": text(lambda raw: raw.replace(b"/1 ", b"/2 ")),
    "capitals": text(lambda raw: raw[:20] + b"A" * 64 + raw[84:]), "older": text(lambda raw: b"s" + b"1" * 16),
    "folder": replaced_by(lambda w: w.file.mkdir()), "second name": second_name,
    "link": pytest.param(replaced_by(symlink), marks=posix),
    "dangling": pytest.param(replaced_by(lambda w: w.file.symlink_to(w.data / "nothing")), marks=posix),
    "fifo": pytest.param(replaced_by(lambda w: os.mkfifo(w.file, 0o600)), marks=posix),
    "readable": pytest.param(lambda w: w.file.chmod(0o640), marks=posix),
    "linked folder": pytest.param(linked_folder, marks=posix),
    "open folder": pytest.param(lambda w: w.folder.chmod(0o750), marks=posix),
    "open workspace": pytest.param(lambda w: w.data.chmod(0o770), marks=posix),
    "closed folder": pytest.param(lambda w: w.folder.chmod(0), marks=pytest.mark.skipif(
        os.name != "posix" or os.geteuid() == 0, reason="needs a user that permissions stop"))}


def tree(w):
    return sorted((str(p), os.lstat(p).st_mode, os.lstat(p).st_ino, os.lstat(p).st_mtime_ns)
                  for p in w.data.rglob("*"))


@pytest.mark.parametrize("spoil", [pytest.param(v.values[0], marks=v.marks, id=k) if hasattr(v, "values")
                                   else pytest.param(v, id=k) for k, v in SPOILED.items()])
def test_anything_unsafe_is_refused_and_left_as_it_is(w, spoil):
    w.issue()
    w.pause(60)
    spoil(w)
    found = tree(w)
    try:
        for work in (lambda: w.read(NOW + 60), lambda: w.issue(NOW + 60), w.advance, lambda: w.advance(NOW + 60)):
            result = within(10, work)
            assert type(result) is epoch.UnsafeEpoch and not str(result)
        assert tree(w) == found
    finally:
        if os.name == "posix" and not w.folder.is_symlink() and w.folder.is_dir():
            w.folder.chmod(0o700)


@posix
def test_someone_elses_file_is_refused(w, monkeypatch):
    w.issue()
    w.pause(3600)
    me = os.getuid()
    monkeypatch.setattr(os, "getuid", lambda: me + 1)
    refused(lambda: epoch.advance(w.data, NOW))


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS access lists")
@pytest.mark.parametrize("where", ["file", "folder"])
def test_an_access_list_for_others_is_refused(w, where):
    w.issue()
    w.pause(3600)
    path = getattr(w, where)
    subprocess.run(["/bin/chmod", "+a", "everyone allow read", str(path)], check=True)
    try:
        refused(w.advance)
        refused(lambda: w.read(NOW + 3600))
    finally:
        subprocess.run(["/bin/chmod", "-N", str(path)], check=True)
    w.lift()


@pytest.mark.parametrize("where", ["read", "save"])
def test_a_file_swapped_while_it_is_used_is_refused(w, monkeypatch, where):
    w.issue()
    w.pause(3600)
    same, sync = win_io.same_file, win_io.sync_dir

    def swap():
        other = w.folder / "other"
        other.write_bytes(w.file.read_bytes()[:85] + b"f" * 64 + b"\n")
        other.chmod(0o600)
        win_io.replace(other, w.file)
    with hold_lock.locked(w.data), monkeypatch.context() as m:
        if where == "read":
            m.setattr(win_io, "same_file", lambda f, path: (swap() if path == w.file else None, same(f, path))[1])
        else:
            m.setattr(win_io, "sync_dir", lambda path, nofollow: (sync(path, nofollow=nofollow), swap())[0])
        refused(lambda: epoch.advance(w.data, NOW))


@posix
def test_refusals_leave_no_open_files(w):
    w.issue()
    w.hold.mkdir()
    count = len(os.listdir("/dev/fd"))
    for _ in range(20):
        with pytest.raises(epoch.ActiveHold):
            w.read()
        w.advance()
    assert len(os.listdir("/dev/fd")) == count


@posix
def test_a_workspace_reached_through_a_link_can_still_be_resumed(w):
    """The phone may name the same workspace by another path than the one Spaces checked when it issued the review."""
    before = w.issue()
    w.pause(3600)
    other = w.data.parent / "other"
    other.symlink_to(w.data, target_is_directory=True)
    epoch.advance(other, NOW)
    w.hold.unlink()
    assert w.read() != before


# ---------- other processes and races ----------

def child(code, *args):
    return subprocess.run([sys.executable, "-B", "-c", code, *map(str, args)], capture_output=True, text=True,
                          timeout=60, cwd=Path(__file__).resolve().parents[1])


ISSUE = ("import sys\nfrom pathlib import Path\nfrom ruby import hold_lock, review_epoch\ndata = Path(sys.argv[1])\n"
         "print('ready', flush=True)\nsys.stdin.readline()\n"
         "with hold_lock.locked(data):\n    print(review_epoch.binding(data, int(sys.argv[2]), '', issue=True))\n")


def test_processes_issuing_first_at_once_agree_and_a_new_process_reads_the_same(w):
    run = [subprocess.Popen([sys.executable, "-B", "-c", ISSUE, str(w.data), str(NOW)], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, text=True, cwd=Path(__file__).resolve().parents[1])
           for _ in range(6)]
    assert all(p.stdout.readline() == "ready\n" for p in run)
    for p in run:
        p.stdin.write("\n")
        p.stdin.flush()
    bound = {p.communicate(timeout=60)[0].strip() for p in run}
    assert bound == {w.read()} and w.names() == [".review-epoch", "state.sqlite3"]


@pytest.mark.parametrize("expired", [False, True])
def test_a_whole_pause_during_an_unlocked_read_never_returns_the_earlier_value(w, monkeypatch, expired):
    """The HOLD is looked at before the epoch, so a pause between the two looks is seen in the epoch."""
    before = w.issue()
    real, calls = epoch._read, []

    def read(path, *args, **kwargs):
        found = real(path, *args, **kwargs)
        if not calls:
            calls.append(path)
            w.pause(60)
            w.lift(NOW + 60 if expired else NOW)
        return found
    monkeypatch.setattr(epoch, "_read", read)
    assert w.read(NOW + 60) != before and calls


def test_reading_works_beside_the_lock_and_saving_never_takes_it(w, monkeypatch):
    w.issue()
    w.pause(3600)
    with hold_lock.locked(w.data) as owner, owner.publish():
        monkeypatch.setattr(win_io, "lock", lambda *a, **k: pytest.fail("the caller holds the lock"))
        epoch.advance(w.data, NOW)
        assert epoch.binding(w.data, NOW + 3600, "") is not None


def test_the_helper_depends_on_file_checks_only():
    source = Path(epoch.__file__).read_text(encoding="utf-8")
    names = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            names |= {f"{'.' * node.level}{node.module or ''}:{a.name}" for a in node.names if node.level}
    assert {n for n in names if n.startswith(".")} == {".:win_io", ".hands:authority", ".missions:permissions"}
    assert "sqlite3" not in names and not {"read_stop", "STOP"} & {
        n.attr for n in ast.walk(ast.parse(source)) if isinstance(n, ast.Attribute)}
    done = child("import sys, ruby.review_epoch\nprint(*sorted(m for m in sys.modules if m.startswith('ruby')))")
    assert done.stdout.split() == ["ruby", "ruby.hands", "ruby.hands.authority", "ruby.missions",
                                   "ruby.missions.permissions", "ruby.review_epoch", "ruby.win_io"]


def test_the_limits_match_the_reader_every_executor_uses(w):
    """A HOLD this module calls expired is one ``authority`` lets pass, and the other way round without ``keeps``."""
    doc = {"v": 1, "by": "phone", "expires_at": "2001-01-01T00:00:00Z", "x": ""}
    size = len(json.dumps(doc))
    for length, held in ((4096, False), (4097, True)):
        w.hold.write_text(json.dumps({**doc, "x": "y" * (length - size)}))
        assert w.hold.stat().st_size == length and authority.hold_state(w.data, T0)[0] is held
        if held:
            with pytest.raises(epoch.ActiveHold):
                w.issue()
        else:
            assert w.issue()
        w.advance()
        assert w.file.read_bytes().endswith(b"0" * 64 + b"\n") is held      # no expired HOLD counted


@posix
def test_a_fifo_offering_an_expired_hold_is_not_one(w):
    w.issue()
    os.mkfifo(w.hold)
    fd = os.open(w.hold, os.O_RDWR | os.O_NONBLOCK)
    try:
        os.write(fd, b'{"v": 1, "by": "phone", "expires_at": "2001-01-01T00:00:00Z"}')
        w.advance()
    finally:
        os.close(fd)
    assert w.file.read_bytes().endswith(b"0" * 64 + b"\n")

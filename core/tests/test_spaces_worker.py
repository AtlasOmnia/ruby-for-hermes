"""``news-run`` (``ruby.spaces.worker``): the scheduled Tech News run and the local brief inbox, on the real Spaces
service, news state and story validation. All headlines are invented; nothing is fetched, sent or scheduled."""
from __future__ import annotations

import hashlib
import json
import os
import plistlib
import re
import shlex
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

from ruby.spaces import cli, feeds, news, service, worker
from ruby.spaces.contract import Context

CORE = Path(__file__).resolve().parents[1]
DOC = (CORE.parent / "docs" / "NEWS-WORKER.md").read_text(encoding="utf-8")
NOW = int(datetime(2027, 1, 15, 8, 0, tzinfo=timezone.utc).timestamp())       # 08:00 in the default zone
DAY = 86400
A, B = ["basic", "", "", "user-a"], ["basic", "", "", "user-b"]
TECH_NEWS = {"schema": "ruby-spaces/v1", "title": "Tech News",
             "fields": [{"key": "tech_news_top", "label": "Coverage", "type": "text"}],
             "widgets": [{"type": "table", "title": "Headlines"}]}
posix = pytest.mark.skipif(os.name != "posix", reason="modes, links and shells")


def digest(identity):
    return hashlib.sha256(json.dumps(["session", *identity]).encode()).hexdigest()


class World:
    def __init__(self, home, capsys):
        self.home, self.data, self.capsys = home, home / "workspace", capsys
        self.now, self.n, self.fetches, self.word = NOW, 0, 0, "Invented"

    def ctx(self, actor="desktop", caller="owner"):
        self.n += 1
        return Context(self.data, actor, caller, "s1", f"event-{self.n}", lambda: self.now)

    def ok(self, op, actor="desktop", **fields):
        out = service.handle(self.ctx(actor), {"op": op, **fields})
        assert out["ok"] is True, out
        return out

    def op(self, op, **fields):
        return self.ok(op, actor="operator", **fields)

    def do(self, kind, sid=None, **fields):
        if sid:
            fields |= {"id": sid, "rev": self.ok("show", id=sid)["space"]["rev"]}
        return self.ok("confirm", token=self.ok("preview", change={"kind": kind, **fields})["token"])["id"]

    def news(self, sid, action="read", **fields):
        if action != "read":
            fields["version"] = self.news(sid)["version"]
        return news.handle(self.ctx(), {"op": "news", "id": sid, "action": action, **fields})

    def settings(self, sid, **kw):
        settings = {"focus": "top", "daily": True, "brief": True, "zone": "UTC", **kw}
        review = self.news(sid, "settings_preview", **settings)
        return news.handle(self.ctx(), dict(op="news", id=sid, action="settings_confirm", token=review["token"]))

    def collect(self, focus, now):
        self.fetches += 1
        return [{"id": hashlib.sha256(b"1").hexdigest(), "title": f"{self.word} headline", "summary": "",
                 "category": "tech", "source": "TechCrunch", "url": "https://techcrunch.com/invented/",
                 "published": now}]

    def raw(self, *argv):
        code = worker.main(list(argv))
        out, err = self.capsys.readouterr()
        assert err == "" and out.isascii()
        return code, out

    def run(self, *argv):
        """The counters that are not zero."""
        code, out = self.raw(*argv)
        assert code == 0, out
        return {key: value for key, value in json.loads(out).items() if value and key != "ok"}

    def read(self, sid):
        code, out = self.raw("read", "--id", sid)
        assert code == 0, out
        return json.loads(out)["brief"]

    @property
    def folder(self):
        return self.data / "spaces" / "briefs"


@pytest.fixture
def w(tmp_path, monkeypatch, capsys):
    home = Path(os.path.realpath(tmp_path)) / "profiles" / "ruby"
    (home / "workspace").mkdir(parents=True, mode=0o700)
    monkeypatch.setenv("HERMES_HOME", str(home))
    world = World(home, capsys)
    monkeypatch.setattr(worker, "_clock", lambda: world.now)
    monkeypatch.setattr(feeds, "collect_with_thumbnails", lambda focus, now: (world.collect(focus, now), {}))
    return world


@pytest.fixture
def sid(w):
    w.op("enable")
    return w.do("create", definition=TECH_NEWS)


@pytest.fixture
def kept(w, sid):
    w.settings(sid)
    assert w.run("--inbox") == {"fetched": 1, "briefs": 1}
    return sid


# ---------- the command ----------

@pytest.mark.parametrize("argv", [["--Inbox"], ["--inbox", "--inbox"], ["read"], ["read", "--id"], ["--id", "x"],
                                  ["read", "--id", "x", "y"], ["--deliver", "telegram"], ["--url", "https://x.test"]])
def test_anything_else_is_a_usage_error_and_runs_nothing(w, sid, argv):
    w.settings(sid)
    code, out = w.raw(*argv)
    assert code == 2 and json.loads(out) == {"ok": False, "code": "usage"} and w.fetches == 0


def test_only_the_ruby_profile_named_by_hermes_home_is_used(w, monkeypatch):
    monkeypatch.setenv("RUBY_DATA", str(w.data))
    for home, code in ((w.home.parent / "other", "wrong_profile"), (w.home.parent / "x" / "profiles" / "ruby",
                                                                   "no_workspace"), ("", "wrong_profile")):
        monkeypatch.setenv("HERMES_HOME", str(home))
        for argv in ([], ["--inbox"], ["read", "--id", "spc_0123456789ab"]):
            assert w.raw(*argv) == (1, json.dumps({"ok": False, "code": code}, indent=1) + "\n")


def test_nothing_happens_before_the_owner_opts_in(w):
    assert w.run("--inbox") == {} and list(w.data.iterdir()) == []            # Spaces was never enabled
    w.op("enable")
    sid = w.do("create", definition=TECH_NEWS)
    assert w.run("--inbox") == {}                                             # a new Space asks for nothing
    w.settings(sid, daily=False, brief=False)
    assert w.run("--inbox") == {} and w.fetches == 0 and not w.folder.exists()
    w.settings(sid, daily=False, brief=True)
    assert w.run("--inbox") == {"fetched": 1, "briefs": 1}
    assert w.run("--inbox") == {} and w.fetches == 1
    view = w.ok("news", id=sid, action="read")["result"]
    assert "Invented headline" in view["inbox"]["text"]
    w.settings(sid, daily=False, brief=False)
    assert "inbox" not in w.ok("news", id=sid, action="read")["result"]


def test_a_run_does_queued_and_daily_updates_once(w, sid):
    w.news(sid, "refresh")
    assert w.run() == {"fetched": 1} and w.run() == {}
    w.settings(sid, brief=False)
    w.now += DAY
    assert w.run() == {"fetched": 1} and w.run() == {} and w.fetches == 2
    assert w.news(sid)["stories"][0]["title"] == "Invented headline"


def test_hold_and_disable_stop_the_run(w, sid):
    w.settings(sid)
    (w.data / "HOLD").write_text("x")
    assert w.run("--inbox") == {}
    (w.data / "HOLD").unlink()
    w.op("disable")
    assert w.run("--inbox") == {} and w.fetches == 0 and not w.folder.exists()


# ---------- the inbox ----------

def test_intervening_refresh_retries_with_current_headlines(w, sid):
    w.settings(sid, interests=[".NET"])
    assert w.news(sid)["interests"] == [".NET"]

    def overlap(*args):
        w.now += 5
        w.word = "Later"
        w.news(sid, "refresh")
        news.run_due(w.data, w.now)
        return worker.inbox(w.data)(*args)

    assert news.run_due(w.data, w.now, deliver=overlap)["briefs_failed"] == 1
    w.now += 60
    assert w.run("--inbox") == {"briefs": 1}
    assert "Later headline" in w.read(sid)["text"]


def test_delayed_old_brief_cannot_replace_new_coverage(w, kept):
    old = w.read(kept)
    w.settings(kept, focus="ai_only")
    assert w.read(kept) is None
    w.word = "Different"
    assert w.run("--inbox") == {"fetched": 1, "briefs": 1}
    new = w.read(kept)
    assert new["text"] != old["text"]
    assert not worker.inbox(w.data)(kept, old["day"], old["text"])
    assert w.read(kept) == new


def test_a_brief_is_kept_only_with_the_inbox_flag_and_once_a_day(w, sid):
    w.settings(sid)
    assert w.run() == {"fetched": 1, "briefs_unconfigured": 1}
    assert not w.folder.exists() and w.read(sid) is None
    assert w.run("--inbox") == {"briefs": 1} and w.run("--inbox") == {}
    first = {"day": "2027-01-15", "kept": NOW, "text": "Tech News, 2027-01-15\n- Invented headline (TechCrunch)\n"
                                                       "Open Tech News in Ruby Spaces to read more."}
    assert w.read(sid) == first
    w.now, w.word = NOW + DAY, "Newer"
    assert w.run("--inbox") == {"fetched": 1, "briefs": 1}
    assert w.read(sid)["day"] == "2027-01-16" and "Newer headline" in w.read(sid)["text"]
    assert [p.name for p in w.folder.iterdir()] == [f"{sid}.json"]


def test_a_run_prints_counters_only(w, sid):
    w.settings(sid)
    code, out = w.raw("--inbox")
    assert code == 0 and set(json.loads(out)) == {"ok", *news._COUNTERS}
    assert "headline" not in out and sid not in out and str(w.data) not in out


def test_the_spaces_store_is_untouched(w, sid):
    store = w.data / "spaces" / "state.sqlite3"
    before = store.read_bytes()
    w.settings(sid)
    w.run("--inbox")
    w.read(sid)
    assert store.read_bytes() == before


ENDINGS = {
    "disabled": lambda w, sid: w.op("disable"),
    "disabled and enabled again": lambda w, sid: (w.op("disable"), w.op("enable")),
    "another account": lambda w, sid: w.op("owner", identity=B),
    "held": lambda w, sid: (w.data / "HOLD").write_text("x"),
    "archived": lambda w, sid: w.do("archive", sid),
    "brief turned off": lambda w, sid: w.settings(sid, brief=False),
    "no longer a news Space": lambda w, sid: w.do("revise", sid, definition={**TECH_NEWS, "title": "Mine"}),
}


@pytest.mark.parametrize("how", ENDINGS)
def test_nothing_is_kept_when_access_or_the_choice_ends_after_the_claim(w, sid, monkeypatch, how):
    w.settings(sid)
    real = worker.inbox

    def late(data):
        deliver = real(data)
        return lambda *brief: (ENDINGS[how](w, sid), deliver(*brief))[1]
    monkeypatch.setattr(worker, "inbox", late)
    counts = w.run("--inbox")
    assert counts["briefs_failed"] == 1 and "briefs" not in counts and not w.folder.exists()


@pytest.mark.parametrize("how", ["disabled and enabled again", "another account"])
def test_a_kept_brief_is_not_shown_after_access_changed(w, kept, how):
    assert w.read(kept)
    ENDINGS[how](w, kept)
    assert w.read(kept) is None


@pytest.mark.parametrize("how, code", [("disabled", "disabled"), ("held", "held"),
                                       ("no longer a news Space", "not_news")])
def test_a_kept_brief_is_refused_like_the_space_itself(w, kept, how, code):
    ENDINGS[how](w, kept)
    assert w.raw("read", "--id", kept) == (1, json.dumps({"ok": False, "code": code}, indent=1) + "\n")


@pytest.mark.parametrize("sid_, code", [("../state", "invalid_request"), ("spc_0123456789ab", "not_found")])
def test_only_a_space_id_can_be_read(w, kept, sid_, code):
    assert json.loads(w.raw("read", "--id", sid_)[1]) == {"ok": False, "code": code}


def test_reading_needs_the_same_access_as_the_space(w, sid):
    w.op("owner", identity=A)
    w.settings(sid)
    w.run("--inbox")
    brief = w.read(sid)
    assert brief and worker.read_brief(w.ctx("web", digest(A)), sid) == worker.read_brief(w.ctx(), sid) == brief
    (w.folder / f"{sid}.json").write_text("[]")                   # access is decided before the file is looked at
    for actor, caller, code in (("web", digest(B), "not_enrolled"), ("session", "owner", "session_unverified"),
                                ("tick", "owner", "forbidden")):
        with pytest.raises(ValueError) as caught:
            worker.read_brief(w.ctx(actor, caller), sid)
        assert caught.value.args == (code,)


@pytest.mark.parametrize("module, name", [(worker, "_get"), (service, "_read")])      # during and just after the read
def test_access_lost_while_reading_withholds_the_brief(w, kept, monkeypatch, module, name):
    real = getattr(module, name)

    def lose(*args):
        out = real(*args)
        if type(out) is dict and "text" in out:
            (w.data / "HOLD").write_text("x")
        return out
    monkeypatch.setattr(module, name, lose)
    assert json.loads(w.raw("read", "--id", kept)[1]) == {"ok": False, "code": "held"}


def test_a_failed_write_keeps_the_last_brief_and_is_tried_again(w, kept, monkeypatch):
    before = w.read(kept)
    w.now += DAY
    with monkeypatch.context() as m:
        # Fail only the brief publication. The shared replace helper also publishes
        # the earlier HOLD check, covered separately by test_news_observation_recovery.
        replace = worker.win_io.replace
        failures = []

        def full(src, dst):
            if dst == w.folder / f"{kept}.json":
                failures.append(dst)
                raise OSError("disk full at /private/path")
            return replace(src, dst)

        m.setattr(worker.win_io, "replace", full)
        assert w.run("--inbox") == {"fetched": 1, "briefs_failed": 1}
        assert failures == [w.folder / f"{kept}.json"]
    assert w.read(kept) == before and [p.name for p in w.folder.iterdir()] == [f"{kept}.json"]
    assert w.run("--inbox") == {"briefs": 1} and w.read(kept)["day"] == "2027-01-16"


@posix
def test_files_are_private_and_unsafe_ones_are_refused(w, kept, tmp_path):
    path = w.folder / f"{kept}.json"
    assert w.folder.stat().st_mode & 0o777 == 0o700 and path.stat().st_mode & 0o777 == 0o600
    good = path.read_bytes()
    os.chmod(path, 0o644)
    assert json.loads(w.raw("read", "--id", kept)[1])["code"] == "unsafe_storage"
    away = tmp_path / "elsewhere"
    away.write_bytes(good)
    os.chmod(away, 0o600)
    path.unlink()
    path.symlink_to(away)
    assert json.loads(w.raw("read", "--id", kept)[1])["code"] == "unsafe_storage"
    path.unlink()
    path.write_text("[]")
    os.chmod(path, 0o600)
    assert json.loads(w.raw("read", "--id", kept)[1])["code"] == "store_corrupt"


@posix
def test_links_are_never_written_through(w, kept, tmp_path):
    away = tmp_path / "elsewhere"
    away.write_text("mine")
    (w.folder / f"{kept}.part").symlink_to(away)                 # also what a killed writer's leftover looks like
    w.now += DAY
    assert w.run("--inbox") == {"fetched": 1, "briefs": 1} and away.read_text() == "mine"
    outside = tmp_path / "outside"
    outside.mkdir(mode=0o700)
    w.folder.rename(tmp_path / "moved")
    w.folder.symlink_to(outside)
    w.now += DAY
    assert w.run("--inbox") == {"fetched": 1, "briefs_failed": 1} and list(outside.iterdir()) == []


def test_the_worker_loads_no_messaging_code(w, kept):
    code = ("import sys; from ruby.spaces import worker; assert worker.main(['--inbox']) == 0; "
            "print(sorted(m for m in sys.modules if m.startswith('ruby.')))")
    out = subprocess.run([sys.executable, "-B", "-c", code], cwd=CORE, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    for name in ("sender", "work_channels", "hermes_channels", "channel_adapter", "imsgcore", "host_relay"):
        assert f"'ruby.{name}" not in out.stdout


# ---------- the documented schedule ----------

def entry(tmp_path):
    """The real ``ruby_spaces.py`` once ``cli.main`` has the ``news-run`` branch; until then the same file with exactly
    that branch in front."""
    if "news-run" in Path(cli.__file__).read_text(encoding="utf-8"):
        return CORE / "ruby_spaces.py"
    path = tmp_path / "ruby_spaces.py"
    path.write_text(f"import sys\nsys.dont_write_bytecode = True\nsys.path.insert(0, {str(CORE)!r})\n"
                    "from ruby.spaces import cli, worker\nargv = sys.argv[1:]\n"
                    "sys.exit(worker.main(argv[1:]) if argv[:1] == ['news-run'] else cli.main(argv))\n")
    return path


def due_now(w, sid):
    """Real time, in a zone where it is mid-morning, with this morning's headlines already on the page."""
    w.now = int(time.time())
    ahead = 9 - datetime.fromtimestamp(w.now, timezone.utc).hour
    ahead += 24 if ahead < -12 else 0
    w.settings(sid, zone="UTC" if ahead == 0 else f"Etc/GMT{-ahead:+d}")      # POSIX sign: GMT-5 is five ahead
    assert w.run() == {"fetched": 1, "briefs_unconfigured": 1}


def check(w, sid, out):
    assert out.returncode == 0 and out.stderr == "", out
    brief = w.read(sid)
    assert "- Invented headline (TechCrunch)" in brief["text"] and brief["kept"] >= w.now


@posix
def test_the_launchd_example_runs_as_written(w, sid, tmp_path):
    due_now(w, sid)
    job = plistlib.loads(re.search(r"```xml\n(.*?)```", DOC, re.S)[1].encode())
    root = "/Users/YOU/.hermes/"
    here = {root + "hermes-agent/venv/bin/python": sys.executable, root + "profiles/ruby": str(w.home),
            root + "profiles/ruby/scripts/ruby_spaces.py": str(entry(tmp_path))}
    assert set(job) == {"Label", "ProgramArguments", "EnvironmentVariables", "StartInterval", "ProcessType"}
    argv = [here.get(arg, arg) for arg in job["ProgramArguments"]]
    env = {key: here[value] for key, value in job["EnvironmentVariables"].items()}
    assert job["StartInterval"] == 300 and argv[2:] == ["news-run", "--inbox"] and set(env) == {"HERMES_HOME"}
    out = subprocess.run(argv, env={**env, "RUBY_NO_NETWORK": "1"}, cwd="/", capture_output=True, text=True, timeout=60)
    check(w, sid, out)
    assert json.loads(out.stdout)["briefs"] == 1


@posix
def test_the_crontab_example_runs_as_written(w, sid, tmp_path):
    due_now(w, sid)
    line, = re.findall(r"^\*/5 \* \* \* \* (.*)$", DOC, re.M)
    root = "/home/YOU/.hermes/"
    for name, path in ((root + "hermes-agent/venv/bin/python", sys.executable),
                       (root + "profiles/ruby/scripts/ruby_spaces.py", entry(tmp_path)),
                       (root + "profiles/ruby", w.home)):
        assert name in line
        line = line.replace(name, shlex.quote(str(path)))
    assert "YOU" not in line and "%" not in line                 # cron turns a bare % into a newline
    out = subprocess.run(["/bin/sh", "-c", line], env={"PATH": "/usr/bin:/bin", "RUBY_NO_NETWORK": "1"}, cwd="/",
                         capture_output=True, text=True, timeout=60)
    check(w, sid, out)
    assert out.stdout == ""

"""T1 remediation: the Ideas engine works against BOTH supported Hermes ``cron.jobs`` call shapes.

``parse_schedule(schedule)`` (legacy) and ``parse_schedule(schedule, *, timezone=None)`` (zoned); both versions take
``compute_next_run(schedule, last_run_at=None, *, timezone=None)``. A practice routine is previewed, created, paused
and resumed through Ruby's Controls bridge (``ruby_controls_goals.run``, in-process) with the REAL installed cron API
in a disposable profile store. Ruby's zone is pinned on the job and next runs fall on Ruby's wall clock even when the
Hermes profile zone differs. Any other signature is an actionable refusal before any job mutation, and a TypeError
raised inside a supported signature is never turned into ``scheduler_unavailable``. Synthetic data only; offline."""
from __future__ import annotations

import inspect
import json
import os
import shutil
import sys
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from conftest import REPO
from ruby import goals, ideas, store

AGENT = Path(os.environ.get("HERMES_AGENT_DIR") or Path(sys.prefix).parent)
pytestmark = pytest.mark.skipif(not (AGENT / "cron" / "jobs.py").exists(), reason="installed Hermes agent not present")
RUBY_TZ = ZoneInfo(ideas.tz_name())
PROFILE_TZ = "Asia/Tokyo"   # deliberately not Ruby's zone: a dropped timezone argument shows up as a wrong slot


def make_home(tmp_path: Path) -> Path:
    home = tmp_path / "profiles" / "ruby"
    ws = home / "workspace"
    (ws / "controls").mkdir(parents=True)
    conn = store.open_store(ws)
    conn.executescript(goals.DDL)
    conn.close()
    (ws / "controls" / "goals.json").write_text('{"schema": "ruby-goals/v1", "mode": "on"}')
    sd = home / "scripts"
    sd.mkdir()
    shutil.copy2(REPO / "ruby_ideas_run.py", sd / "ruby_ideas_run.py")
    shutil.copytree(REPO / "ruby", sd / "ruby", ignore=shutil.ignore_patterns("__pycache__"))
    return home


@pytest.fixture
def home(tmp_path):
    return make_home(tmp_path)


@pytest.fixture
def cj(home, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setenv("HERMES_AGENT_DIR", str(AGENT))
    monkeypatch.setenv("HERMES_TIMEZONE", PROFILE_TZ)
    monkeypatch.delenv("RUBY_NOW", raising=False)
    import hermes_time
    hermes_time.reset_cache()
    try:
        mod = ideas.cron_api(home)
    except ideas.IdeasError as exc:   # the installed signature itself must be supported
        pytest.fail(f"installed Hermes refused: {exc.code}")
    with mod.use_cron_store(home):
        yield mod
    hermes_time.reset_cache()


def _installed_is_zoned(fn) -> bool:
    return "timezone" in inspect.signature(fn).parameters


@pytest.fixture(params=["installed", "legacy", "zoned"])
def shape(request, cj, monkeypatch):
    """The installed signature as is, or the same real function behind the other supported shape."""
    real = cj.parse_schedule
    seen: list = []
    if request.param == "legacy":
        # Ruby sees the legacy signature and gets the legacy TypeError for a timezone; Hermes' own internal calls
        # (through the module global) still reach the real function.
        def parse_schedule(schedule, **internal):
            if internal and sys._getframe(1).f_globals.get("__name__") == ideas.__name__:
                raise TypeError("parse_schedule() got an unexpected keyword argument 'timezone'")
            seen.append(internal.get("timezone", "legacy"))
            return real(schedule, **internal)
        parse_schedule.__signature__ = inspect.Signature(
            [inspect.Parameter("schedule", inspect.Parameter.POSITIONAL_OR_KEYWORD)])
        monkeypatch.setattr(cj, "parse_schedule", parse_schedule)
    elif request.param == "zoned":
        def parse_schedule(schedule, *, timezone=None):
            seen.append(timezone)
            return real(schedule, timezone=timezone) if _installed_is_zoned(real) else real(schedule)
        monkeypatch.setattr(cj, "parse_schedule", parse_schedule)
    return request.param, seen


def bridge(home, cmd, payload=None):
    """The Controls bridge entry in-process (its ``main`` minus stdio): refusals become ``{ok: false, code}``."""
    import ruby_controls_goals as rcg
    try:
        return rcg.run(cmd, payload or {})
    except rcg.Refusal as exc:
        return {"ok": False, "code": exc.code, **exc.detail}


def base(home):
    return bridge(home, "status")["ideas"]["revision"]


def approve(home, op):
    rev = base(home)
    pv = bridge(home, "ideas_preview", {"op": op, "base_revision": rev})
    assert pv["ok"], pv
    res = bridge(home, "ideas_save", {"op": op, "base_revision": rev, "digest": pv["digest"]})
    assert res["ok"] and res["saved"], res
    return pv


def next_slot(hhmm: str) -> datetime:
    hh, mm = map(int, hhmm.split(":"))
    now = datetime.now(RUBY_TZ)
    slot = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    return slot if slot > now else (slot + timedelta(days=1)).replace(hour=hh, minute=mm)


def practice_op(hhmm: str) -> dict:
    return {"action": "create", "recipe": "custom", "title": "Practice scales", "description": "Ten minutes of scales.",
            "time": hhmm, "days": "daily"}


def safe_time() -> str:
    """A wall time three hours ahead on Ruby's clock: never on the slot boundary while the test runs."""
    return (datetime.now(RUBY_TZ) + timedelta(hours=3)).strftime("%H:%M")


def words(dt: datetime) -> str:
    return dt.astimezone(RUBY_TZ).strftime("%A %Y-%m-%d at %H:%M")


def store_bytes(home):
    p = home / "cron" / "jobs.json"
    reg = home / "workspace" / "ideas" / "routines.json"
    return (p.read_bytes() if p.exists() else None, reg.read_bytes() if reg.exists() else None)


# ---------------------------------------------------------------- capability interface (recorded for T5)

def test_capability_interface_names_the_installed_shape(cj):
    cap = ideas.cron_capability(cj)
    assert cap == {"ok": True, "parse_schedule": "zoned" if _installed_is_zoned(cj.parse_schedule) else "legacy",
                   "missing": [], "incompatible": [], "code": None, "message": None}
    assert set(ideas.CRON_INTERFACE) >= {"parse_schedule", "compute_next_run", "create_job", "update_job",
                                         "pause_job", "remove_job", "is_job_runnable", "use_cron_store"}


@pytest.mark.parametrize("form", ["legacy", "zoned"])
def test_capability_accepts_both_parse_schedule_shapes(cj, monkeypatch, form):
    fn = (lambda schedule: None) if form == "legacy" else (lambda schedule, *, timezone=None: None)
    monkeypatch.setattr(cj, "parse_schedule", fn)
    assert ideas.cron_capability(cj)["parse_schedule"] == form and ideas.cron_api(Path(os.environ["HERMES_HOME"]))


# ---------------------------------------------------------------- create + resume through Controls, both shapes

def test_preview_create_pause_resume_through_controls(home, cj, shape):
    form, seen = shape
    hhmm = safe_time()
    want = next_slot(hhmm)
    pv = approve(home, practice_op(hhmm))
    assert f"every day at {hhmm} ({ideas.tz_name()})" in pv["effects"][0]
    assert f"(currently {words(want)})" in pv["effects"][0], pv["effects"]
    row = ideas.load_registry(home / "workspace")["routines"][0]
    job = ideas.snapshot(home)[row["job_id"]]
    assert job["timezone"] == ideas.tz_name() and job["enabled"] is True
    assert datetime.fromisoformat(job["next_run_at"]) == want            # Ruby's wall clock, not the profile zone
    assert ideas.ownership(row, ideas.snapshot(home))[0] == "ok"

    approve(home, {"action": "pause", "id": row["id"]})
    assert ideas.snapshot(home)[row["job_id"]]["enabled"] is False
    pv = approve(home, {"action": "resume", "id": row["id"]})
    assert f"next run {words(want)}." in pv["effects"][0], pv["effects"]
    job = ideas.snapshot(home)[row["job_id"]]
    assert job["enabled"] is True and job["state"] == "scheduled" and job["timezone"] == ideas.tz_name()
    assert datetime.fromisoformat(job["next_run_at"]) == want
    view = bridge(home, "status")["ideas"]
    assert [r["enabled"] for r in view["routines"]] == [True] and view["capabilities"]
    if form == "zoned":                                                   # Ruby's zone reaches parse_schedule
        assert ideas.tz_name() in seen and set(seen) <= {ideas.tz_name(), None}   # None: legacy Hermes internals
    elif form == "legacy":                                                # and is never forced on the old shape
        assert "legacy" in seen and set(seen) <= {"legacy", ideas.tz_name()}      # tz: zoned Hermes internals


# ---------------------------------------------------------------- incompatible shapes: refusal, no mutation

def _bad(name):
    return {
        "parse_schedule": lambda schedule, zone: None,                    # a required extra positional
        "compute_next_run": lambda schedule, last_run_at=None: None,      # cannot pin Ruby's zone
        "create_job": lambda prompt, schedule, name=None: None,           # Ruby's fixed job fields not accepted
        "update_job": lambda job_id: None,
        "pause_job": lambda job_id: None,
    }[name]


@pytest.mark.parametrize("name", ["parse_schedule", "compute_next_run", "create_job", "update_job", "pause_job"])
def test_incompatible_signature_is_actionable_and_mutates_nothing(home, cj, monkeypatch, name):
    hhmm = safe_time()
    pv = approve(home, practice_op(hhmm))
    row = ideas.load_registry(home / "workspace")["routines"][0]
    approve(home, {"action": "pause", "id": row["id"]})
    rev = base(home)
    resume = {"action": "resume", "id": row["id"]}
    ok = bridge(home, "ideas_preview", {"op": resume, "base_revision": rev})
    assert ok["ok"], ok
    create = practice_op(hhmm)
    create_ok = ideas.preview(home, create, rev)
    assert create_ok["ok"], create_ok
    before = store_bytes(home)

    monkeypatch.setattr(cj, name, _bad(name))
    code = f"scheduler_incompatible:{name}"
    cap = ideas.cron_capability(cj)
    assert cap["ok"] is False and cap["code"] == code and cap["incompatible"] == [name]
    assert name in cap["message"] and "Nothing was changed" in cap["message"]
    assert ideas.preview(home, resume, rev) == {"ok": False, "code": code}
    assert ideas.commit(home, resume, rev, ok["digest"]) == {"ok": False, "code": code}
    assert ideas.commit(home, create, rev, create_ok["digest"]) == {"ok": False, "code": code}
    assert bridge(home, "ideas_preview", {"op": resume, "base_revision": rev}) == {"ok": False, "code": code}
    assert bridge(home, "ideas_save", {"op": resume, "base_revision": rev, "digest": ok["digest"]}) == \
        {"ok": False, "code": code}
    assert store_bytes(home) == before                                    # no job, no registry change
    assert ideas.view(home)["capabilities"] == {}                         # nothing is offered on this Hermes
    assert pv["ok"]


def test_missing_function_stays_scheduler_unavailable(home, cj, monkeypatch):
    monkeypatch.delattr(cj, "pause_job")
    assert ideas.cron_capability(cj)["missing"] == ["pause_job"]
    with pytest.raises(ideas.IdeasError) as exc:
        ideas.cron_api(home)
    assert exc.value.code == "scheduler_unavailable"


def test_type_error_inside_supported_signature_is_not_swallowed(home, cj, monkeypatch):
    def parse_schedule(schedule, *, timezone=None):
        raise TypeError("internal drift")

    monkeypatch.setattr(cj, "parse_schedule", parse_schedule)
    rev = base(home)
    before = store_bytes(home)
    res = ideas.preview(home, practice_op(safe_time()), rev)
    assert res == {"ok": False, "code": "internal:TypeError"}, res      # surfaced, never "scheduler_unavailable"
    assert store_bytes(home) == before


def test_capability_code_fits_the_bridge_code_rule(cj):
    import ruby_controls_goals as rcg
    for name in ideas.CRON_INTERFACE:
        assert rcg.CODE_RE.match(f"scheduler_incompatible:{name}"), name
    assert json.dumps(ideas.CRON_INTERFACE)                               # plain data T5 can print or pin
    keys = set(ideas.CRON_INTERFACE["create_job"]["call"][1])
    assert keys == {"schedule", "name", "timezone", *ideas._FIXED}         # exactly the fields Ruby passes

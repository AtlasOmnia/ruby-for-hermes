"""W3 Missions: what actually runs, and how not-set-up / HOLD / STOP are handled, through the real host app.

* The trust manifest ``dashboard/mission_trust.json`` pins Ruby's adapter and its whole import closure; it matches the
  candidate core (drift test, ``scripts/pin_missions.py --check``) and covers every module the REAL adapter loads.
* The adapter runs only from a private snapshot of verified bytes: an edited, missing, linked or hard-linked pinned
  module, or a writable checkout dir, is refused before anything runs; a planted package directory, ``__pycache__``
  or unlisted module in the checkout is never copied and never runs.
* Enabling is Ruby's fresh consent after a STOP, so it is refused while a HOLD is on record, explained while a STOP is
  on record, and a STOP / HOLD that appears after the review voids the confirmation.
* The Windows owner / DACL policy (pure parser + evaluation; only two system calls are Windows-only).
Invented data only; nothing is scheduled and nothing leaves the machine.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import ROOT, RUBY_HOME
from test_backend_missions import (BASE, CALLS, MANIFEST, MODE, OFF, ON, STATE, WS, _calls, _clean, _commit, _intent,
                                   _ops, _plugin, _seed, _setup, _state, core)  # noqa: F401 (fixture)

SRC = Path(__file__).resolve().parents[1]
PKG = RUBY_HOME / "plugins" / "ruby-controls"
CAND = Path(os.environ.get("RC_RUBY_CORE", "/nonexistent"))
PY = sys.executable


def _needs_core():
    if not (CAND / "scripts" / "ruby_mission_control.py").is_file():
        pytest.fail("RC_RUBY_CORE must name the candidate core checkout (scripts/run_backend_tests.sh sets it)")


# ---------- the trust manifest ----------

def test_shipped_trust_manifest_is_valid_bounded_and_loaded():
    doc = json.loads((PKG / "dashboard" / "mission_trust.json").read_text())
    files = _plugin()._trust_files(doc)
    assert files is not None and files == _plugin()._load_trust()
    assert "scripts/ruby_mission_control.py" in files and 1 < len(files) <= 400
    assert all(r == "scripts/ruby_mission_control.py" or r.startswith("ruby/") for r in files)
    assert all(r.endswith(".py") and "__pycache__" not in r for r in files)
    assert doc["total_bytes"] <= 16 * 1024 * 1024
    assert (PKG / "dashboard" / "mission_trust.json").read_bytes() == \
        (SRC / "dashboard" / "mission_trust.json").read_bytes()


def test_trust_manifest_matches_the_candidate_core():
    _needs_core()
    p = subprocess.run([PY, "-I", "-B", str(SRC / "scripts" / "pin_missions.py"), str(CAND), "--check"],
                       capture_output=True, text=True, timeout=120)
    assert p.returncode == 0, p.stdout + p.stderr
    assert "mission trust manifest current" in p.stdout


@pytest.mark.parametrize("case", ["digest", "count", "schema", "entry_missing", "dotdot", "pycache", "outside",
                                  "native", "upper_hex", "hidden", "too_many"])
def test_trust_manifest_validation_fails_closed(case):
    api = _plugin()
    files = {"scripts/ruby_mission_control.py": "a" * 64, "ruby/__init__.py": "b" * 64}

    def doc(fs, **over):
        listing = "".join(f"{fs[r]}  {r}\n" for r in sorted(fs)).encode()
        return {"schema": "ruby-controls/mission-trust/1", "entry": "scripts/ruby_mission_control.py",
                "count": len(fs), "digest": hashlib.sha256(listing).hexdigest(), "files": fs, **over}
    assert api._trust_files(doc(files)) == files
    bad = {"digest": doc(files, digest="0" * 64), "count": doc(files, count=3),
           "schema": doc(files, schema="ruby-controls/mission-trust/2"),
           "entry_missing": doc({"ruby/__init__.py": "b" * 64}),
           "dotdot": doc({**files, "ruby/../x.py": "c" * 64}),
           "pycache": doc({**files, "ruby/__pycache__/x.py": "c" * 64}),
           "outside": doc({**files, "other/x.py": "c" * 64}),
           "native": doc({**files, "ruby/x.so": "c" * 64}),
           "upper_hex": doc({**files, "ruby/x.py": "C" * 64}),
           "hidden": doc({**files, "ruby/.x.py": "c" * 64}),
           "too_many": doc({**files, **{f"ruby/m{i}.py": "c" * 64 for i in range(400)}})}[case]
    assert api._trust_files(bad) is None


_TRACE = r"""
import json, os, sys
from datetime import datetime, timezone
from pathlib import Path
core, data = Path(sys.argv[1]).resolve(), Path(sys.argv[2])
sys.path.insert(0, str(core))
from ruby.missions import configuration as C, service
now = datetime(2026, 12, 15, 15, 0, tzinfo=timezone.utc)
out = []
caps = {"local_brief": "auto", "local_drafts": "off", "deadline_check": "auto", "public_research": "off"}
out.append(service.command(data, "summary", {}, now=now))
out.append(service.command(data, "configure", {"revision": 1, "enabled": True, "capabilities": caps}, now=now))
C.setup(data, {"lanes": ["business"], "cleanup_consent": False}, revision=0, now=now)
for op, payload in (("configure", {"revision": 1, "enabled": True, "capabilities": caps}),
                    ("summary", {}),
                    ("cancel", {"revision": 2, "id": "m-" + "0" * 24}),
                    ("undo", {"revision": 2, "id": "m-" + "0" * 24}),
                    ("feedback", {"revision": 2, "id": "m-" + "0" * 24, "label": "useful"}),
                    ("decide", {"revision": 2, "id": "p-" + "0" * 16, "accept": True}),
                    ("reset", {"revision": 2}),
                    ("configure", {"revision": 3, "enabled": False, "capabilities": caps})):
    out.append(service.command(data, op, payload, now=now))
mods = sorted({Path(m.__file__).resolve().relative_to(core).as_posix() for m in list(sys.modules.values())
               if getattr(m, "__file__", None) and Path(m.__file__).resolve().is_relative_to(core)})
print(json.dumps({"replies": out, "modules": mods}))
"""


def test_trust_covers_every_module_the_real_adapter_loads(tmp_path):
    """Every op of the REAL service (set up and enabled, so the live gate imports controls / Hands authority) loads
    only modules the manifest pins: nothing Missions need is missing from the snapshot."""
    _needs_core()
    data = tmp_path / "profiles" / "ruby" / "workspace"
    data.mkdir(mode=0o700, parents=True)
    (data / "collectors.json").write_text(json.dumps({"firewall": {"environment": "synthetic", "strict": True,
                                                                   "sources": {}}}))
    p = subprocess.run([PY, "-I", "-B", "-c", _TRACE, str(CAND), str(data)], capture_output=True, text=True,
                       timeout=120, env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "HERMES_HOME": str(data.parent)})
    assert p.returncode == 0, p.stderr[-2000:]
    got = json.loads(p.stdout)
    codes = [r.get("code") for r in got["replies"]]
    assert codes[0] is None and codes[1] == "not_set_up", codes
    assert got["replies"][2] == {"ok": True}, got["replies"][2]         # configure ran its real gates
    assert not any(str(c).startswith(("internal_", "gate_error")) for c in codes), codes
    missing = sorted(set(got["modules"]) - set(_plugin().MISSION_TRUST))
    assert missing == [], missing
    assert "ruby/missions/service.py" in got["modules"] and "ruby/hands/authority.py" in got["modules"]


# ---------- what runs: a private snapshot of verified bytes ----------

def test_adapter_runs_from_a_private_snapshot_that_is_removed(host, core):
    client, auth = host
    _state(client, auth)
    [call] = _calls()
    ran = Path(call["file"])
    assert core not in ran.parents and RUBY_HOME not in ran.parents
    assert ran.parent.parent.name.startswith("rc-missions-") and not ran.parent.parent.exists()


@pytest.fixture
def real_core(tmp_path_factory, monkeypatch):
    """A copy of exactly the pinned files of the candidate core (owner-only modes), named by the install manifest;
    the plugin's real trust manifest is used unchanged."""
    _needs_core()
    _clean()
    root = Path(tmp_path_factory.mktemp("real-core", numbered=True))
    for rel in _plugin().MISSION_TRUST:
        dst = root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(CAND / rel, dst)
        dst.chmod(0o644)
    for d in [root, *[p for p in root.rglob("*") if p.is_dir()]]:
        d.chmod(0o755)
    MANIFEST.write_text(json.dumps({"repo": str(root), "commit": "0" * 40, "profile": "ruby",
                                    "hermes_home": str(ROOT), "files": {}}))
    yield root
    _clean()
    shutil.rmtree(WS / "missions", ignore_errors=True)


def test_real_adapter_not_set_up_renders_off_and_refuses_writes(host, real_core):
    client, auth = host
    ms = _state(client, auth)["missions"]
    assert ms == {"ok": True, "revision": 0, "enabled": False, "capabilities": OFF, "missions": [], "proposals": [],
                  "hold": False, "stop": False, "held": False, "gate": "not_set_up"}
    for op, payload in (("configure", {"revision": 0, "enabled": True, "capabilities": ON}), ("reset", {"revision": 0}),
                        ("cancel", {"revision": 0, "id": "m-" + "0" * 24})):
        r = _intent(client, auth, op, payload)
        assert r.status_code == 409 and r.json() == {"ok": False, "code": "not_set_up"}, (op, r.text)
    assert not (WS / "missions").exists()   # looking and refusing created nothing


def test_planted_shadows_in_the_checkout_never_run(host, real_core):
    client, auth = host
    canary = ROOT / "tmp" / "PLANTED-RAN"
    shadow = real_core / "ruby" / "missions" / "service"          # a package dir shadows service.py on import
    shadow.mkdir()
    (shadow / "__init__.py").write_text(f"open({str(canary)!r}, 'w').write('x')\n"
                                        "def command(*a, **k):\n    return {'ok': True, 'revision': 99}\n")
    cache = real_core / "ruby" / "missions" / "__pycache__"
    cache.mkdir()
    (cache / f"service.{sys.implementation.cache_tag}.pyc").write_bytes(b"\0" * 64)
    (real_core / "ruby" / "sitecustomize.py").write_text(f"open({str(canary)!r}, 'w').write('x')\n")
    ms = _state(client, auth)["missions"]
    assert ms["ok"] is True and ms["revision"] == 0
    assert not canary.exists()


@pytest.mark.parametrize("case,code", [("edited", "contract_mismatch"), ("missing", "contract_mismatch"),
                                       ("linked", "unsafe_path"), ("hardlinked", "unsafe_path"),
                                       ("group_writable_dir", "checkout_group_writable"),
                                       ("group_writable_file", "checkout_group_writable"),
                                       ("linked_dir", "unsafe_path")])
def test_every_pinned_module_is_checked_before_anything_runs(host, real_core, tmp_path, case, code):
    client, auth = host
    target = real_core / "ruby" / "missions" / "policy.py"
    if case == "edited":
        target.write_text(target.read_text() + "\n# edited after the pin\n")
    elif case == "missing":
        target.unlink()
    elif case == "linked":
        keep = tmp_path / "policy.py"
        shutil.copyfile(target, keep)
        target.unlink()
        target.symlink_to(keep)
    elif case == "hardlinked":
        os.link(target, tmp_path / "second-name.py")
    elif case == "group_writable_dir":
        (real_core / "ruby" / "hands").chmod(0o775)
    elif case == "group_writable_file":
        target.chmod(0o664)
    elif case == "linked_dir":
        moved = tmp_path / "hands"
        shutil.move(str(real_core / "ruby" / "hands"), moved)
        (real_core / "ruby" / "hands").symlink_to(moved)
    assert _state(client, auth)["missions"] == {"ok": False, "code": code}


# ---------- HOLD / STOP: enabling is consent, never given silently ----------

def _marker(name: str, body: str = '{"v": 1, "stop_id": "s0123456789abcdef", "at": "2026-12-15T08:00:00+00:00"}'):
    (WS / name).write_text(body)


@pytest.fixture
def markers():
    yield
    for name in ("HOLD", "STOP"):
        p = WS / name
        if p.is_dir() and not p.is_symlink():
            p.rmdir()
        elif p.exists() or p.is_symlink():
            p.unlink()


def test_hold_refuses_enabling_but_not_turning_off_or_cancel(host, core, markers):
    client, auth = host
    _seed()
    _marker("HOLD", '{"v": 1, "by": "ui", "command": "pause_1h"}')
    ms = _state(client, auth)["missions"]
    assert ms["hold"] is True and ms["stop"] is False
    r = _intent(client, auth, "configure", {"revision": 3, "enabled": True, "capabilities": OFF})
    assert r.status_code == 409 and r.json() == {"ok": False, "code": "missions_held"}
    it = _intent(client, auth, "configure", {"revision": 3, "enabled": False, "capabilities": ON})
    assert it.status_code == 200 and it.json()["effects"][0].startswith("Turn Missions off")
    assert _commit(client, auth, it.json()).json() == {"ok": True, "op": "configure"}
    it = _intent(client, auth, "cancel", {"revision": 4, "id": "m-1"})
    assert it.status_code == 200 and _commit(client, auth, it.json()).status_code == 200
    assert [o for o in _ops() if o != "summary"] == ["configure", "cancel"]
    assert json.loads(STATE.read_text())["enabled"] is False


def test_hold_after_the_review_voids_the_confirmation(host, core, markers):
    client, auth = host
    _seed(enabled=False)
    it = _intent(client, auth, "configure", {"revision": 3, "enabled": True, "capabilities": ON}).json()
    _marker("HOLD", '{"v": 1, "by": "phone", "command": "stop"}')
    r = _commit(client, auth, it)
    assert r.status_code == 409 and r.json() == {"ok": False, "code": "missions_held"}
    (WS / "HOLD").unlink()
    r = _commit(client, auth, it)
    assert r.status_code == 409 and r.json()["code"] == "intent_invalid"   # the nonce was consumed
    assert "configure" not in _ops()


def test_stop_on_record_is_explained_in_the_review_and_never_shown(host, core, markers):
    client, auth = host
    _seed(enabled=False)   # W4: only Off -> On gives consent, so that is where the STOP is named
    _marker("STOP", '{"v": 1, "stop_id": "s0123456789abcdef", "at": "2026-12-15T08:00:00+00:00", '
                    '"source": {"handle": "SECRET-HANDLE +15550100"}}')
    st = _state(client, auth)
    assert st["missions"]["stop"] is True and st["missions"]["hold"] is False
    it = _intent(client, auth, "configure", {"revision": 3, "enabled": True, "capabilities": {**ON, "local_drafts": "off"}})
    assert it.status_code == 200
    assert any("A STOP is on record" in x and "fresh consent" in x for x in it.json()["effects"])
    off = _intent(client, auth, "configure", {"revision": 3, "enabled": False,
                                              "capabilities": {**ON, "local_brief": "off"}}).json()
    assert not any("STOP" in x for x in off["effects"])   # a change with Missions off needs no consent
    assert "SECRET" not in json.dumps(st) + it.text and "s0123456789abcdef" not in json.dumps(st) + it.text


def test_stop_sent_after_the_review_voids_the_confirmation(host, core, markers):
    client, auth = host
    _seed(enabled=False)   # W4: the enabling review (Off -> On)
    it = _intent(client, auth, "configure", {"revision": 3, "enabled": True, "capabilities": {**ON, "local_drafts": "off"}}).json()
    assert not any("STOP" in x for x in it["effects"])
    _marker("STOP")
    r = _commit(client, auth, it)
    assert r.status_code == 409 and r.json()["code"] == "intent_invalid"
    assert "configure" not in _ops()
    again = _intent(client, auth, "configure", {"revision": 3, "enabled": True,
                                                "capabilities": {**ON, "local_drafts": "off"}}).json()
    assert any("A STOP is on record" in x for x in again["effects"])
    assert _commit(client, auth, again).json() == {"ok": True, "op": "configure"}


def test_unreadable_stop_counts_as_held(host, core, markers):
    client, auth = host
    _seed(enabled=False)
    (WS / "STOP").mkdir()
    assert _state(client, auth)["missions"]["hold"] is True
    r = _intent(client, auth, "configure", {"revision": 3, "enabled": True, "capabilities": ON})
    assert r.status_code == 409 and r.json()["code"] == "missions_held"


def test_ruby_gate_report_stopped_makes_resume_explicit(host, core, markers):
    """W4 contract: while Ruby's gate is ``stopped`` no save with Missions on is accepted (a mode save never resumes);
    the resume is Off (saved), then On (saved) with the STOP named in that second review."""
    client, auth = host
    _seed()
    MODE.write_text("gate_stopped")
    _marker("STOP")
    ms = _state(client, auth)["missions"]
    assert ms["gate"] == "stopped" and ms["enabled"] is True
    for caps in (ON, {**ON, "local_drafts": "off"}):
        r = _intent(client, auth, "configure", {"revision": 3, "enabled": True, "capabilities": caps})
        assert r.status_code == 409 and r.json() == {"ok": False, "code": "missions_stopped"}, r.text
    it = _intent(client, auth, "configure", {"revision": 3, "enabled": False, "capabilities": ON}).json()
    assert it["effects"][0].startswith("Turn Missions off")
    assert _commit(client, auth, it).json() == {"ok": True, "op": "configure"}
    MODE.write_text("gate_disabled")
    it = _intent(client, auth, "configure", {"revision": 4, "enabled": True, "capabilities": ON})
    assert it.status_code == 200, it.text
    fx = it.json()["effects"]
    assert fx[0] == "Turn Missions on." and any(x.startswith("A STOP is on record. Turning Missions on is your "
                                                                 "fresh consent") for x in fx)
    assert _commit(client, auth, it.json()).json() == {"ok": True, "op": "configure"}
    assert [c["req"]["payload"]["enabled"] for c in _calls() if c["req"]["op"] == "configure"] == [False, True]


@pytest.mark.parametrize("mode,code", [("gate_held", "missions_held"), ("gate_stop_invalid", "missions_held"),
                                       ("gate_control_unavailable", "missions_held")])
def test_ruby_gate_report_held_refuses_enabling(host, core, mode, code):
    client, auth = host
    _seed(enabled=False)
    MODE.write_text(mode)
    r = _intent(client, auth, "configure", {"revision": 3, "enabled": True, "capabilities": ON})
    assert r.status_code == 409 and r.json()["code"] == code
    assert _ops() == ["summary"]   # the intent read the summary only; nothing was minted or run


def test_gate_report_is_codes_only(host, core):
    client, auth = host
    _seed()
    MODE.write_text("gate_text")
    assert _state(client, auth)["missions"] == {"ok": False, "code": "mission_bad_reply"}
    MODE.write_text("gate_open")
    assert _state(client, auth)["missions"]["gate"] is None


def test_not_set_up_refuses_every_write_at_intent(host, core):
    client, auth = host
    _seed(revision=0, enabled=False, capabilities=dict(OFF))
    for op, payload in (("configure", {"revision": 0, "enabled": True, "capabilities": ON}), ("reset", {"revision": 0}),
                        ("cancel", {"revision": 0, "id": "m-1"}), ("feedback", {"revision": 0, "id": "m-2",
                                                                               "label": "useful"})):
        r = _intent(client, auth, op, payload)
        assert r.status_code == 409 and r.json() == {"ok": False, "code": "not_set_up"}, op
    assert set(_ops()) == {"summary"}


# ---------- Windows owner / DACL policy (pure) ----------

USER, OTHER = "S-1-5-21-1-2-3-1001", "S-1-5-21-1-2-3-1002"
EVERYONE, AUTH_USERS = "S-1-1-0", "S-1-5-11"
FULL, READ, MODIFY = 0x001F01FF, 0x001200A9, 0x001301BF


def _sid(text):
    parts = text.split("-")
    subs = [int(p) for p in parts[3:]]
    return bytes([1, len(subs)]) + int(parts[2]).to_bytes(6, "big") + struct.pack(f"<{len(subs)}I", *subs)


def _sd(owner, aces, dacl=True):
    body = b""
    for typ, flags, mask, sid in aces:
        s = _sid(sid)
        body += struct.pack("<BBHI", typ, flags, 8 + len(s), mask) + s
    acl = struct.pack("<BBHHH", 2, 0, 8 + len(body), len(aces), 0) + body
    o = _sid(owner) if owner else b""
    control = 0x8000 | (0x0004 if dacl else 0)
    return struct.pack("<BBHIIII", 1, 0, control, 20 if owner else 0, 0, 0, (20 + len(o)) if dacl else 0) + o + \
        (acl if dacl else b"")


@pytest.mark.parametrize("owner,aces,dacl,ok", [
    (USER, [(0, 0, FULL, USER), (0, 0, FULL, "S-1-5-18"), (0, 0, FULL, "S-1-5-32-544")], True, True),
    (USER, [(0, 0, FULL, USER), (0, 0, READ, EVERYONE), (0, 0, READ, AUTH_USERS)], True, True),
    (OTHER, [(0, 0, FULL, USER)], True, False),                          # someone else owns it
    (None, [(0, 0, FULL, USER)], True, False),
    (USER, [], False, False),                                            # NULL DACL: full access for everyone
    (USER, [(0, 0, FULL, USER), (0, 0, MODIFY, AUTH_USERS)], True, False),   # the classic D:\ root inheritance
    (USER, [(0, 0, 0x2, EVERYONE)], True, False),                        # FILE_WRITE_DATA
    (USER, [(0, 0, 0x40000, OTHER)], True, False),                       # WRITE_DAC
    (USER, [(0, 0, 0x40000000, EVERYONE)], True, False),                 # GENERIC_WRITE
    (USER, [(0, 0x8 | 0x3, FULL, EVERYONE)], True, True),                # inherit-only: not this object
    (USER, [(1, 0, FULL, EVERYONE), (0, 0, FULL, USER)], True, True),    # deny entries never widen
    (USER, [(0x5, 0, FULL, EVERYONE)], True, False),                     # object allow entry: not evaluated
])
def test_windows_owner_and_dacl_policy(owner, aces, dacl, ok):
    api = _plugin()
    got = api.win_parse_descriptor(_sd(owner, aces, dacl))
    assert api.win_evaluate(*got, {USER}) is ok


def test_windows_descriptor_parser_rejects_malformed_input():
    api = _plugin()
    good = _sd(USER, [(0, 0, FULL, USER)])
    assert api.win_parse_descriptor(good) == (USER, [(0, 0, FULL, USER)])
    for bad in (good[:12], b"\2" + good[1:], good[:2] + b"\0\0" + good[4:], good[:-3],
                good[:4] + struct.pack("<I", 4000) + good[8:]):
        with pytest.raises(ValueError):
            api.win_parse_descriptor(bad)

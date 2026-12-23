"""Native notices choice (W2 choices lane) through the real host route, auth guard and plugin mount.

``GET /notices`` and ``POST /notices`` reach Ruby's ``ruby.native_jobs`` API (``status`` / ``select`` /
``disconnect``) only through the pinned notices driver: a private snapshot of the files pinned in ``NOTICES_TRUST``,
read from the trusted checkout the install manifest names, run as a child with ``HERMES_HOME`` = the scoped Ruby
profile and the Hermes checkout that runs this dashboard. ``ruby/native_jobs.py`` belongs to the lifecycle lane; until
it lands this suite pins a contract snapshot of it (``FIXTURE``) together with Ruby's real package files it imports
(``REAL_FILES``: the same closure ``proof-choices/repin_notices.py`` computes) from the candidate core. Invented data
only: platform keys and deliver tokens are synthetic and nothing is sent.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

from conftest import ROOT, RUBY_HOME

BASE = "/api/plugins/ruby-controls"
WS = RUBY_HOME / "workspace"
MANIFEST = WS / "manifest.json"
CORE = Path(os.environ.get("RC_RUBY_CORE", "/nonexistent"))
REAL_FILES = ("ruby/__init__.py", "ruby/hours.py", "ruby/paths.py", "ruby/schedule.py", "ruby/win_io.py")
ENTRY = "ruby/native_jobs.py"
# What native_targets.eligible() would answer (parent wrapper); the tokens must never leave the child.
ELIGIBLE = {"telegram": "telegram:-1001234567890", "discord": "discord:998877665544332211"}
SECRETS = ("-1001234567890", "998877665544332211", "telegram:", "discord:")
WORKSPACE_FILES = ("manifest.json", "native-notices.json", "native-notices.lock", "fixture-eligible.json",
                   "fixture-mode.json", "fixture-sentinel")
STATUS_KEYS = {"state", "selected", "options", "revision"}

# Contract snapshot of the lifecycle lane's ruby/native_jobs.py (W2 shared contract): opaque codes bound to profile,
# platform, target and revision; a fresh generation on select; disconnect = held; ValueError(lower_snake) on refusal.
FIXTURE = r'''"""Contract snapshot of ruby.native_jobs for the Controls notices suite (synthetic; not Ruby's module)."""
import hashlib
import json
import os
from pathlib import Path

import hermes_constants

from . import paths

STATE = "native-notices.json"
_ENV = {"HERMES_HOME", "PATH", "LANG", "HOME", "HERMES_DISABLE_LAZY_INSTALLS", "LC_CTYPE", "__CF_USER_TEXT_ENCODING"}


def _read(path):
    try:
        return json.loads(Path(path).read_text())
    except FileNotFoundError:
        return None


def _check(data):
    home = Path(hermes_constants.get_hermes_home())
    if Path(data) != paths.data_dir() or Path(data) != home / "workspace":
        raise ValueError("wrong_data")
    if set(os.environ) - _ENV:
        raise ValueError("env_leak")
    mode = _read(Path(data) / "fixture-mode.json") or {}
    if mode.get("refuse"):
        raise ValueError(mode["refuse"])
    if mode.get("crash"):
        raise RuntimeError("telegram:-1001234567890 secret detail")
    return home, mode


def _load(data):
    return _read(Path(data) / STATE) or {"generation": 0, "selected": "", "token": "", "held": False}


def _digest(*parts):
    return hashlib.sha256("\0".join(str(p) for p in parts).encode()).hexdigest()


def _view(data):
    home, mode = _check(data)
    st, elig = _load(data), _read(Path(data) / "fixture-eligible.json") or {}
    rev = _digest(home, json.dumps(st, sort_keys=True), json.dumps(elig, sort_keys=True))
    opts = [{"platform": p, "code": _digest(home, p, elig[p], rev)} for p in sorted(elig)]
    if st["selected"]:
        state = "active" if elig.get(st["selected"]) == st["token"] else "changed"
    else:
        state = "held" if st["held"] else "off"
    out = {"state": state, "selected": st["selected"], "options": opts, "revision": rev}
    if mode.get("extra_key"):
        out["token"] = elig.get("telegram", "")
    if mode.get("raw_option"):
        out["options"] = [{"platform": elig["telegram"], "code": opts[0]["code"]}]
    return out, st, elig


def _write(data, st):
    tmp = Path(data) / ".native-notices.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(json.dumps(st))
    os.replace(tmp, Path(data) / STATE)


def status(data):
    return _view(data)[0]


def select(data, platform, code):
    view, st, elig = _view(data)
    if {"platform": platform, "code": code} not in view["options"]:
        raise ValueError("stale_choice")
    _write(data, {"generation": st["generation"] + 1, "selected": platform, "token": elig[platform], "held": False})


def disconnect(data, revision):
    view, st, _ = _view(data)
    if revision != view["revision"]:
        raise ValueError("stale_revision")
    if not st["selected"]:
        raise ValueError("not_selected")
    _write(data, {"generation": st["generation"] + 1, "selected": "", "token": "", "held": True})


def resume(data, revision):
    view, st, _ = _view(data)
    if revision != view["revision"]:
        raise ValueError("stale_revision")
    if view["state"] != "held":
        raise ValueError("nothing_to_change")
    os.unlink(Path(data) / STATE)
'''


def _plugin():
    for m in list(sys.modules.values()):
        if getattr(m, "PLUGIN", None) == "ruby-controls" and hasattr(m, "_intents"):
            return m
    raise AssertionError("plugin module not loaded by the host")


def _clean():
    for name in WORKSPACE_FILES:
        p = WS / name
        if p.exists() or p.is_symlink():
            p.unlink()
    for p in WS.glob(".native-notices.*"):
        p.unlink()


def _listing() -> list[str]:
    return sorted(p.relative_to(WS).as_posix() for p in WS.rglob("*"))


def _snapshots() -> list[str]:
    return sorted(p.name for p in Path(tempfile.gettempdir()).glob("rc-notices-*"))


def _mode(**mode):
    (WS / "fixture-mode.json").write_text(json.dumps(mode))


@pytest.fixture
def checkout(tmp_path_factory, monkeypatch):
    """A synthetic trusted checkout: Ruby's real package files plus the native_jobs contract snapshot, pinned."""
    _clean()
    api = _plugin()
    root = Path(tmp_path_factory.mktemp("notices-core", numbered=True))
    assert root.resolve() == root and RUBY_HOME not in root.parents
    (root / "ruby").mkdir()
    for rel in REAL_FILES:
        shutil.copyfile(CORE / rel, root / rel)
    (root / ENTRY).write_text(FIXTURE)
    pins = {}
    for rel in (*REAL_FILES, ENTRY):
        (root / rel).chmod(0o644)
        pins[rel] = hashlib.sha256((root / rel).read_bytes()).hexdigest()
    for d in (root, root / "ruby"):
        d.chmod(0o755)
    monkeypatch.setattr(api, "NOTICES_TRUST", pins)
    MANIFEST.write_text(json.dumps({"repo": str(root), "commit": "0" * 40, "profile": "ruby",
                                    "hermes_home": str(ROOT), "files": {}}))
    (WS / "fixture-eligible.json").write_text(json.dumps(ELIGIBLE))
    yield root
    _clean()


@pytest.fixture
def spawns(monkeypatch):
    """Every notices child the backend starts: (argv, env keys)."""
    api, seen = _plugin(), []
    real = api.subprocess.run

    def spy(argv, *a, **kw):
        if any(str(x).endswith(api.NOTICES_DRIVER) for x in argv):
            seen.append((list(argv), sorted((kw.get("env") or {}).keys())))
        return real(argv, *a, **kw)
    monkeypatch.setattr(api.subprocess, "run", spy)
    return seen


def _get(client, auth):
    return client.get(f"{BASE}/notices", headers=auth)


def _post(client, auth, **body):
    return client.post(f"{BASE}/notices", headers=auth, json={"target_profile": "ruby", **body})


def _status(client, auth) -> dict:
    r = _get(client, auth)
    assert r.status_code == 200, r.text
    return r.json()


def _clear_of_secrets(text: str):
    assert not any(s in text for s in SECRETS), text
    assert str(ROOT) not in text and "Traceback" not in text and "secret detail" not in text


def test_unauthenticated_requests_never_start_ruby(host, checkout, spawns):
    client, _ = host
    assert client.get(f"{BASE}/notices").status_code == 401
    assert client.get(f"{BASE}/notices", headers={"X-Hermes-Session-Token": "forged"}).status_code == 401
    assert client.post(f"{BASE}/notices", json={"target_profile": "ruby", "op": "disconnect",
                                                "revision": "a" * 64}).status_code == 401
    assert spawns == [] and not (WS / "native-notices.json").exists()


def test_status_is_the_exact_contract_shape_read_only_and_token_free(host, checkout, spawns):
    client, auth = host
    before, snaps = _listing(), _snapshots()
    r = _get(client, auth)
    assert r.status_code == 200, r.text
    st = r.json()
    assert set(st) == STATUS_KEYS and st["state"] == "off" and st["selected"] == ""
    assert [o["platform"] for o in st["options"]] == ["discord", "telegram"]
    assert all(set(o) == {"platform", "code"} and len(o["code"]) == 64 for o in st["options"])
    assert isinstance(st["revision"], str) and st["revision"]
    _clear_of_secrets(r.text)
    assert _listing() == before and _snapshots() == snaps          # no writes on status, no snapshot left behind
    assert len(spawns) == 1
    argv, env = spawns[0]
    assert env == ["HERMES_DISABLE_LAZY_INSTALLS", "HERMES_HOME", "HOME", "LANG", "PATH"]
    assert argv[1:3] == ["-I", "-B"] and str(CORE) not in " ".join(argv)   # never the candidate tree itself


def test_select_activates_only_the_reviewed_option_and_old_codes_go_stale(host, checkout):
    client, auth = host
    first = _status(client, auth)
    code = {o["platform"]: o["code"] for o in first["options"]}
    r = _post(client, auth, op="select", platform="telegram", code=code["telegram"])
    assert r.status_code == 200, r.text
    st = r.json()
    assert set(st) == STATUS_KEYS and st["state"] == "active" and st["selected"] == "telegram"
    assert st["revision"] != first["revision"]
    _clear_of_secrets(r.text)
    saved = json.loads((WS / "native-notices.json").read_text())
    assert saved["selected"] == "telegram" and saved["generation"] == 1
    # An offer reviewed before the change never moves the choice: the old code is stale now.
    r = _post(client, auth, op="select", platform="discord", code=code["discord"])
    assert r.status_code == 409 and r.json() == {"ok": False, "code": "stale_choice"}
    assert json.loads((WS / "native-notices.json").read_text()) == saved
    assert _status(client, auth) == st


def test_disconnect_holds_and_a_replayed_revision_is_refused(host, checkout):
    client, auth = host
    first = _status(client, auth)
    tg = next(o for o in first["options"] if o["platform"] == "telegram")
    active = _post(client, auth, op="select", platform="telegram", code=tg["code"]).json()
    r = _post(client, auth, op="disconnect", revision=first["revision"])       # reviewed before the select
    assert r.status_code == 409 and r.json()["code"] == "stale_revision"
    r = _post(client, auth, op="disconnect", revision=active["revision"])
    assert r.status_code == 200, r.text
    held = r.json()
    assert set(held) == STATUS_KEYS and held["state"] == "held" and held["selected"] == ""
    r = _post(client, auth, op="disconnect", revision=active["revision"])      # replay
    assert r.status_code == 409 and r.json()["code"] == "stale_revision"
    assert _status(client, auth) == held


def test_resume_ends_only_the_reviewed_hold(host, checkout):
    client, auth = host
    first = _status(client, auth)
    r = _post(client, auth, op="resume", revision=first["revision"])           # nothing is on hold
    assert r.json() == {"ok": False, "code": "nothing_to_change"}
    tg = next(o for o in first["options"] if o["platform"] == "telegram")
    active = _post(client, auth, op="select", platform="telegram", code=tg["code"]).json()
    held = _post(client, auth, op="disconnect", revision=active["revision"]).json()
    r = _post(client, auth, op="resume", revision=active["revision"])
    assert r.status_code == 409 and r.json()["code"] == "stale_revision"
    r = _post(client, auth, op="resume", revision=held["revision"])
    assert r.status_code == 200 and set(r.json()) == STATUS_KEYS and r.json()["state"] == "off"


def test_a_forged_code_is_refused_without_a_write(host, checkout):
    client, auth = host
    before = _listing()
    r = _post(client, auth, op="select", platform="telegram", code="0" * 64)
    assert r.status_code == 409 and r.json()["code"] == "stale_choice"
    r = _post(client, auth, op="select", platform="slack", code=_status(client, auth)["options"][0]["code"])
    assert r.status_code == 409 and r.json()["code"] == "stale_choice"
    assert _listing() == before


@pytest.mark.parametrize("body,status,code", [
    ({"target_profile": None, "op": "disconnect", "revision": "a" * 64}, 403, "wrong_profile"),
    ({"target_profile": "assistant", "op": "disconnect", "revision": "a" * 64}, 403, "wrong_profile"),
    ({"op": "status"}, 400, "invalid:op"),
    ({"op": "uninstall"}, 400, "invalid:op"),
    ({"op": "select", "platform": "telegram", "code": "a" * 64, "token": "telegram:1"}, 400, "invalid:payload"),
    ({"op": "select", "platform": "telegram"}, 400, "invalid:payload"),
    ({"op": "disconnect", "revision": "a" * 64, "platform": "telegram"}, 400, "invalid:payload"),
    ({"op": "resume", "revision": "a" * 64, "platform": "telegram"}, 400, "invalid:payload"),
    ({"op": "resume", "revision": "../" * 10}, 400, "invalid:revision"),
    ({"op": "select", "platform": "telegram:-1001234567890", "code": "a" * 64}, 400, "invalid:platform"),
    ({"op": "select", "platform": "Telegram", "code": "a" * 64}, 400, "invalid:platform"),
    ({"op": "select", "platform": "@someone", "code": "a" * 64}, 400, "invalid:platform"),
    ({"op": "select", "platform": "telegram", "code": "x"}, 400, "invalid:code"),
    ({"op": "select", "platform": "telegram", "code": ["a" * 64]}, 400, "invalid:code"),
    ({"op": "disconnect", "revision": 5}, 400, "invalid:revision"),
    ({"op": "disconnect", "revision": "../" * 10}, 400, "invalid:revision"),
])
def test_malformed_or_forged_bodies_never_start_ruby(host, checkout, spawns, body, status, code):
    client, auth = host
    r = _post(client, auth, **body)
    assert r.status_code == status and r.json() == {"ok": False, "code": code}
    assert spawns == [] and not (WS / "native-notices.json").exists()


def test_body_limits(host, checkout, spawns):
    client, auth = host
    h = {**auth, "content-type": "application/json"}
    assert client.post(f"{BASE}/notices", headers=h, content=b"{" + b" " * 20000 + b"}").status_code == 413
    r = client.post(f"{BASE}/notices", headers=h, content=b'{"op": NaN}')
    assert r.status_code == 400 and r.json()["code"] == "bad_json"
    assert spawns == []


@pytest.mark.parametrize("refuse,code", [
    ("private_channel_selected", "private_channel_selected"),
    ("no_job", "no_job"),
    ("Refused telegram:-1001234567890", "notices_refused"),     # never text: only a plain lower_snake code
])
def test_ruby_refusals_pass_as_fixed_codes_only(host, checkout, refuse, code):
    client, auth = host
    tg = next(o for o in _status(client, auth)["options"] if o["platform"] == "telegram")
    _mode(refuse=refuse)
    r = _post(client, auth, op="select", platform="telegram", code=tg["code"])
    assert r.status_code == 409 and r.json() == {"ok": False, "code": code}
    _clear_of_secrets(r.text)
    r = _get(client, auth)                                       # status refuses the same way: no fallback view
    assert r.status_code == 409 and r.json() == {"ok": False, "code": code}
    assert not (WS / "native-notices.json").exists()


def test_a_failing_ruby_is_an_error_never_a_fallback_status(host, checkout):
    client, auth = host
    tg = next(o for o in _status(client, auth)["options"] if o["platform"] == "telegram")
    _mode(crash=True)
    for r in (_get(client, auth), _post(client, auth, op="select", platform="telegram", code=tg["code"])):
        assert r.status_code == 503 and r.json() == {"ok": False, "code": "notices_failed"}
        _clear_of_secrets(r.text)
    assert not (WS / "native-notices.json").exists()


@pytest.mark.parametrize("mode", ["extra_key", "raw_option"])
def test_a_reply_outside_the_contract_shape_is_refused(host, checkout, mode):
    client, auth = host
    _mode(**{mode: True})
    r = _get(client, auth)
    assert r.status_code == 503 and r.json() == {"ok": False, "code": "notices_bad_reply"}
    _clear_of_secrets(r.text)


def test_view_validator_allowlist():
    api = _plugin()
    ok = {"state": "active", "selected": "telegram", "revision": "r" * 64,
          "options": [{"platform": "telegram", "code": "a" * 64}, {"platform": "discord", "code": "b" * 64}]}
    assert api._notices_view(ok) == ok
    assert api._notices_view({**ok, "state": "off", "selected": "", "options": []})["state"] == "off"
    for bad in ({**ok, "state": "on"}, {**ok, "extra": 1}, {k: v for k, v in ok.items() if k != "revision"},
                {**ok, "state": "off"}, {**ok, "selected": ""}, {**ok, "selected": "telegram:-100123"},
                {**ok, "revision": "r"}, {**ok, "revision": 7}, {**ok, "options": "telegram"},
                {**ok, "options": [{"platform": "telegram", "code": "a" * 64, "token": "telegram:1"}]},
                {**ok, "options": [{"platform": "telegram:-1001", "code": "a" * 64}]},
                {**ok, "options": [{"platform": "telegram", "code": "a" * 64}] * 2},
                {**ok, "options": [{"platform": "x", "code": "c" * 64}, {"platform": "y", "code": "c" * 64}]},
                {**ok, "options": [{"platform": f"p{i}", "code": f"{i:064d}"} for i in range(33)]},
                [ok], None):
        assert api._notices_view(bad) is None, bad


@pytest.mark.parametrize("damage,code,status", [
    ("tampered", "contract_mismatch", 409),
    ("crlf", "crlf_checkout", 409),
    ("group_writable", "checkout_group_writable", 409),
    ("missing_dependency", "contract_mismatch", 409),
    ("symlinked_entry", "unsafe_path", 409),
])
def test_unreviewed_checkout_code_is_never_run(host, checkout, spawns, damage, code, status):
    client, auth = host
    entry = checkout / ENTRY
    body = entry.read_bytes()
    if damage == "tampered":    # would claim every platform and leave a sentinel behind when imported
        entry.write_bytes(body + b"\nPath(paths.data_dir(), 'fixture-sentinel').write_text('ran')\n")
    elif damage == "crlf":
        entry.write_bytes(body.replace(b"\n", b"\r\n"))
    elif damage == "group_writable":
        entry.chmod(0o664)
    elif damage == "missing_dependency":
        (checkout / "ruby" / "paths.py").unlink()
    else:
        elsewhere = checkout.parent / f"{checkout.name}-elsewhere.py"
        elsewhere.write_bytes(body)
        entry.unlink()
        entry.symlink_to(elsewhere)
    for r in (_get(client, auth), _post(client, auth, op="disconnect", revision="a" * 64)):
        assert r.status_code == status and r.json() == {"ok": False, "code": code}, r.text
    assert spawns == [] and not (WS / "fixture-sentinel").exists() and not (WS / "native-notices.json").exists()


def test_unpinned_or_older_ruby_offers_nothing(host, checkout, spawns, monkeypatch):
    client, auth = host
    api = _plugin()
    (checkout / ENTRY).unlink()                                  # an older Ruby without the native notices module
    r = _get(client, auth)
    assert r.status_code == 501 and r.json() == {"ok": False, "code": "needs_notices"}
    MANIFEST.unlink()
    assert _get(client, auth).json() == {"ok": False, "code": "needs_notices"}
    monkeypatch.setattr(api, "NOTICES_TRUST", {})
    r = _get(client, auth)
    assert r.status_code == 503 and r.json() == {"ok": False, "code": "notices_unpinned"}
    assert spawns == []


def test_other_profile_scope_is_refused(host, checkout, spawns, monkeypatch):
    client, auth = host
    api = _plugin()
    other = {"state": "not_ruby_profile", "profile": "assistant", "target": "ruby", "home": ROOT / "profiles" / "assistant"}
    monkeypatch.setattr(api, "_scope", lambda: dict(other))     # what _scope answers for a non-Ruby request home
    r = _get(client, auth)
    assert r.status_code == 403 and r.json() == {"ok": False, "code": "not_ruby_profile"}, r.text
    r = _post(client, auth, op="disconnect", revision="a" * 64)
    assert r.status_code == 403 and r.json()["code"] == "not_ruby_profile"
    assert spawns == []


@pytest.mark.parametrize("name", ["native-notices.json", "native-notices.lock"])
def test_a_linked_notices_state_file_is_unsafe(host, checkout, spawns, tmp_path, name):
    client, auth = host
    other = tmp_path / "other-profile-state.json"
    other.write_text("{}")
    (WS / name).symlink_to(other)
    for r in (_get(client, auth), _post(client, auth, op="disconnect", revision="a" * 64)):
        assert r.status_code == 409 and r.json() == {"ok": False, "code": "unsafe_path"}
    assert spawns == [] and other.read_text() == "{}"


def test_child_gets_no_secrets_or_data_override(host, checkout, spawns, monkeypatch):
    client, auth = host
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "synthetic-placeholder")
    monkeypatch.setenv("RUBY_DATA", str(ROOT / "elsewhere"))
    monkeypatch.setenv("PYTHONPATH", str(ROOT / "elsewhere"))
    st = _status(client, auth)                       # the fixture raises env_leak / wrong_data if any reached it
    assert st["state"] == "off" and spawns[-1][1] == ["HERMES_DISABLE_LAZY_INSTALLS", "HERMES_HOME", "HOME",
                                                      "LANG", "PATH"]


def test_notices_pins_are_the_candidate_cores_files(host):
    pins = _plugin().NOTICES_TRUST
    if not pins:
        assert not (CORE / ENTRY).exists(), \
            "ruby/native_jobs.py is in the candidate core: pin NOTICES_TRUST in dashboard/plugin_api.py"
        return
    assert ENTRY in pins and "ruby/paths.py" in pins
    got = {rel: hashlib.sha256((CORE / rel).read_bytes()).hexdigest() for rel in pins}
    assert got == pins, "Ruby's notices files changed: re-pin NOTICES_TRUST in dashboard/plugin_api.py"

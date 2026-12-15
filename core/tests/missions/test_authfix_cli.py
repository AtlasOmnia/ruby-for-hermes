"""authfix: ``ruby_mission_offer.py propose --input FILE`` (owner-only plan file, local review, real tty challenge).

The stdin plan path shared the terminal with the challenge (the challenge consumed stdin before the JSON read).
``--input`` reads the plan from an absolute, owner-only, single-link regular file opened without following links,
bounded and strictly parsed, validates it, prints the exact plan for local review on the terminal (escaped, with
its sha256) and only then asks the unchanged local tty challenge. Nothing here approves: approval still only comes
from the enrolled user's authenticated Telegram reply. Offline, synthetic, disposable roots only.
"""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys

import pytest

from test_engine_support import CORE
from test_reply_support import T0, ReplyWorld

from ruby import mission_bridge as mb, mission_issuer as mi

POSIX = os.name != "nt"


def _load_cli():
    import importlib.util
    spec = importlib.util.spec_from_file_location("ruby_mission_offer_cli_af", CORE / "scripts" / "ruby_mission_offer.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


cli = _load_cli()


class NoStdin(io.StringIO):
    def read(self, *a):
        raise AssertionError("stdin must not be read with --input")


@pytest.fixture
def w(tmp_path, monkeypatch):
    world = ReplyWorld(tmp_path, monkeypatch)
    world.enroll()
    world.mid = world.mission()
    return world


def _plan(w, **over) -> dict:
    return {"action_type": "todoist.reschedule", "tasks": w.plan(("t1", "t2")), "evidence_sources": ["todoist"],
            **over}


def _write(path, text, mode=0o600):
    path.write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))
    os.chmod(path, mode)
    return path


def _run(w, path, *, challenge=None, now=T0):
    calls, review = [], io.StringIO()

    def ch(action):
        calls.append(action)
        return True if challenge is None else challenge(action)

    out = io.StringIO()
    import contextlib
    with contextlib.redirect_stdout(out):
        code = cli.main(["--data-dir", str(w.data), "propose", "--mission", w.mid, "--input", str(path)],
                        challenge=ch, now=now, stdin=NoStdin(), stderr=review)
    return code, json.loads(out.getvalue()), calls, review.getvalue()


def _offers(w) -> int:
    led = mi.open_ledger(w.data / mb.STATE)
    try:
        return led.execute("SELECT count(*) FROM offers").fetchone()[0]
    finally:
        led.close()


def test_input_file_is_reviewed_then_challenged_then_offered(w, tmp_path):
    plan = _plan(w)
    f = _write(tmp_path / "plan.json", json.dumps(plan))
    code, out, calls, review = _run(w, f)
    assert code == 0 and out["ok"] and out["offer"]["state"] == "offered"
    assert out["offer"]["tasks"] == plan["tasks"] and out["offer"]["action_type"] == "todoist.reschedule"
    digest = cli.plan_digest(plan)
    assert calls == [f"propose {digest[:12]}"]                       # the challenge names the exact plan
    for needle in ("todoist.reschedule", '"t1"', '"t2"', '"2026-12-16"', digest, w.mid, "nothing is approved"):
        assert needle in review
    assert w.grants() == [] and w.incoming() == []                   # the CLI never approves or publishes


def test_failed_challenge_registers_nothing(w, tmp_path):
    f = _write(tmp_path / "plan.json", json.dumps(_plan(w)))
    code, out, calls, review = _run(w, f, challenge=lambda action: False)
    assert (code, out["code"]) == (1, "local_challenge_failed") and len(calls) == 1 and _offers(w) == 0


def _unsafe_cases(w, tmp_path):
    good = json.dumps(_plan(w))
    yield "relative", "relative/plan.json", "input_unsafe"
    real = _write(tmp_path / "real.json", good)
    link = tmp_path / "link.json"
    link.symlink_to(real)
    yield "symlink", link, "input_unsafe"
    loose = _write(tmp_path / "loose.json", good, 0o640)
    if os.name == "nt":
        from test_winjoin_support import add_foreign_ace
        add_foreign_ace(loose)  # chmod does not grant another Windows user read access
    yield "group_readable", loose, "input_unsafe"
    hard = _write(tmp_path / "hard.json", good)
    os.link(hard, tmp_path / "hard-second-name.json")
    yield "hard_link", hard, "input_unsafe"
    (tmp_path / "adir").mkdir(mode=0o700)
    yield "directory", tmp_path / "adir", "input_unsafe"
    if POSIX:
        fifo = tmp_path / "fifo.json"
        os.mkfifo(fifo, 0o600)
        yield "fifo", fifo, "input_unsafe"                          # refused, never blocks on open
    yield "missing", tmp_path / "absent.json", "input_unsafe"
    yield "oversized", _write(tmp_path / "big.json", " " * (cli.MAX_STDIN + 1) + good), "input_too_large"
    yield "not_json", _write(tmp_path / "bad.json", "{not json"), "input_invalid"
    yield "not_utf8", _write(tmp_path / "latin.json", b'{"action_type": "\xff"}'), "input_invalid"
    yield "duplicate_key", _write(tmp_path / "dup.json", good[:-1] + ', "action_type": "todoist.set_priority"}'), \
        "input_invalid"
    yield "extra_key", _write(tmp_path / "extra.json", json.dumps({**_plan(w), "approve": True})), "input_invalid"
    yield "nan", _write(tmp_path / "nan.json", good[:-1] + ', "x": NaN}'), "input_invalid"
    yield "array", _write(tmp_path / "arr.json", "[]"), "input_invalid"
    esc = _plan(w)
    esc["tasks"][0]["id"] = "t1\x1b[2K\x1b[1Ahidden"
    yield "terminal_escape", _write(tmp_path / "esc.json", json.dumps(esc)), "input_invalid"
    yield "unknown_action", _write(tmp_path / "act.json", json.dumps(_plan(w, action_type="todoist.delete"))), \
        "input_invalid"


def test_unsafe_or_malformed_input_is_refused_before_review_or_challenge(w, tmp_path):
    seen = set()
    for name, path, want in _unsafe_cases(w, tmp_path):
        code, out, calls, review = _run(w, path)
        assert (code, out["ok"], out["code"]) == (2, False, want), name
        assert calls == [] and review == "" and "\x1b" not in review, name
        seen.add(name)
    assert _offers(w) == 0 and w.grants() == []
    assert {"symlink", "group_readable", "hard_link", "duplicate_key", "terminal_escape"} <= seen


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS extended ACLs")
def test_macos_extended_acl_on_the_plan_file_is_refused(w, tmp_path):
    f = _write(tmp_path / "acl.json", json.dumps(_plan(w)))
    subprocess.run(["/bin/chmod", "+a", "everyone allow read", str(f)], check=True)
    try:
        code, out, calls, _ = _run(w, f)
        assert (code, out["code"]) == (2, "input_unsafe") and calls == []
    finally:
        subprocess.run(["/bin/chmod", "-N", str(f)], check=False)


DRIVER = r"""
import importlib.util, sys
from datetime import datetime
core, now = sys.argv[1], sys.argv[2]
sys.path.insert(0, core)
spec = importlib.util.spec_from_file_location("cli", core + "/scripts/ruby_mission_offer.py")
cli = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cli)
sys.exit(cli.main(sys.argv[3:], now=datetime.fromisoformat(now)))
"""


@pytest.mark.skipif(not POSIX, reason="pseudo-terminal")
def test_real_tty_challenge_with_input_file_reads_only_the_typed_code(w, tmp_path):
    import re
    import select
    import time
    f = _write(tmp_path / "plan.json", json.dumps(_plan(w)))
    master, slave = os.openpty()
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    proc = subprocess.Popen([sys.executable, "-B", "-c", DRIVER, str(CORE), T0.isoformat(), "--data-dir",
                             str(w.data), "propose", "--mission", w.mid, "--input", str(f)],
                            stdin=slave, stderr=slave, stdout=subprocess.PIPE, env=env, cwd=str(tmp_path))
    os.close(slave)
    seen, deadline = b"", time.monotonic() + 60
    try:
        while time.monotonic() < deadline and not re.search(rb"type ([0-9A-F]{6}) and press Enter", seen):
            ready, _, _ = select.select([master], [], [], 1)
            if ready:
                seen += os.read(master, 4096)
        code = re.search(rb"type ([0-9A-F]{6}) and press Enter", seen).group(1)
        assert b"todoist.reschedule" in seen and b"nothing is approved" in seen      # reviewed on the terminal
        os.write(master, code + b"\n")
        out, _ = proc.communicate(timeout=60)
    finally:
        if proc.poll() is None:
            proc.kill()
        os.close(master)
    assert proc.returncode == 0, seen
    doc = json.loads(out)
    assert doc["ok"] and doc["offer"]["state"] == "offered" and w.grants() == []

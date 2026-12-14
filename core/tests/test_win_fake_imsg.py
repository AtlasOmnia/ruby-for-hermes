"""The synthetic fake ``imsg`` (``imsg_helpers.FakeImsg``) is a real native executable on every platform and is driven
through the product's own subprocess boundary (``imsgcore.rpc.RpcSession``): no shell, arguments verbatim, a killed
session leaves no fake child behind. Synthetic only: no real iMessage, Messages, chat.db or send."""
from __future__ import annotations

import os
import queue
import stat

import pytest

from imsg_helpers import FakeImsg
from ruby.imsgcore.rpc import RpcSession, RpcTimeout

# cmd.exe / sh metacharacters; a shell anywhere between the product and the fake would split or run this
NASTY = 'x" & echo INJECTED > pwned.txt & "y %PATH% ^ ! $(echo z) `echo w`; (q)'


def _fake(tmp_path, monkeypatch, sub="imsg"):
    monkeypatch.chdir(tmp_path)  # anything a shell injection wrote would land here
    return FakeImsg(tmp_path / sub, monkeypatch)


def test_fake_binary_is_native_for_this_platform(tmp_path, monkeypatch):
    fake = _fake(tmp_path, monkeypatch)
    head = fake.bin.read_bytes()[:2]
    if os.name == "nt":
        assert fake.bin.suffix == ".exe" and head == b"MZ"  # a PE launcher, not a #! script
        assert not list(fake.bin.parent.glob("*.cmd")) and not list(fake.bin.parent.glob("*.bat"))
    else:
        assert head == b"#!" and fake.bin.stat().st_mode & stat.S_IXUSR


def test_send_round_trip_through_the_product_rpc_session(tmp_path, monkeypatch):
    fake = _fake(tmp_path, monkeypatch)
    fake.set({"send": {"ok": "GUID-WIN-1"}})
    with RpcSession(str(fake.bin)) as rpc:
        res = rpc.call("send", {"chat_guid": "iMessage;-;synthetic.user@example.invalid", "text": "hi"}, timeout=30)
        st = rpc.call("message.send_status", {"guid": "GUID-WIN-1"}, timeout=30)
    assert res["guid"] == "GUID-WIN-1" and st["send_state"] == "delivered"
    assert fake.texts() == ["hi"]
    assert [c["argv"] for c in fake.calls()] == [["rpc"], ["rpc"]]


def test_arguments_reach_the_fake_verbatim_without_a_shell(tmp_path, monkeypatch):
    fake = _fake(tmp_path, monkeypatch, sub="a b&c^d%PATH%!e(f)")
    with RpcSession(str(fake.bin), db=NASTY) as rpc:
        rpc.call("messages.history", {}, timeout=30)
    assert [c["argv"] for c in fake.calls()] == [["rpc", "--db", NASTY]]
    assert not list(tmp_path.rglob("pwned.txt"))


def test_killed_session_leaves_no_fake_child(tmp_path, monkeypatch):
    fake = _fake(tmp_path, monkeypatch)
    fake.set({"send": {"hang": 60}})
    rpc = RpcSession(str(fake.bin))
    with pytest.raises(RpcTimeout):
        rpc.call("send", {"text": "slow"}, timeout=2)
    rpc.close(grace=0.5)
    assert rpc.proc.returncode is not None
    # stdout reaches EOF only when every holder of the pipe (on Windows: launcher AND its python child) has exited
    while True:
        try:
            line = rpc._lines.get(timeout=15)
        except queue.Empty:
            pytest.fail("fake imsg child still holds stdout after the session was killed")
        if line is None:
            break
    assert fake.texts() == ["slow"]

"""The suite's own network guard (``conftest._no_real_network``)."""
from __future__ import annotations

import errno
import os
import socket
import subprocess
import sys

import pytest

import conftest
from conftest import REPO


@pytest.mark.parametrize("family,address", [(socket.AF_INET, ("192.0.2.1", 9)), (socket.AF_INET6, ("2001:db8::1", 9)),
                                            (socket.AF_INET, ("host.invalid", 9))])
def test_a_connection_to_another_machine_is_refused_before_it_is_tried(family, address):
    with socket.socket(family, socket.SOCK_STREAM) as s, pytest.raises(OSError, match="another machine") as info:
        s.connect(address)
    assert info.value.errno == errno.ENETUNREACH


def _server():
    try:
        return socket.create_server(("127.0.0.1", 0))
    except PermissionError:
        pytest.skip("this sandbox does not allow opening a port")


def test_connect_ex_reports_another_machine_as_unreachable():
    with socket.socket() as s:
        s.settimeout(1)
        assert s.connect_ex(("192.0.2.1", 9)) == errno.ENETUNREACH


@pytest.mark.parametrize("flags", [(), (0,)])
def test_a_datagram_to_another_machine_is_refused(flags):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s, pytest.raises(OSError, match="another machine"):
        s.sendto(b"x", *flags, ("192.0.2.1", 9))


def test_this_computer_is_still_reachable():
    with _server() as server:
        port = server.getsockname()[1]
        for host in ("127.0.0.1", "localhost"):
            with socket.socket() as s:
                s.connect((host, port))
            with socket.socket() as s:
                assert s.connect_ex((host, port)) == 0


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost"])
def test_the_usual_model_port_is_refused(host):
    """A model server, or a tunnel to one, may really be listening there."""
    with socket.socket() as s:
        s.settimeout(1)
        with pytest.raises(ConnectionRefusedError, match="port 18080"):
            s.connect((host, 18080))
        assert s.connect_ex((host, 18080)) == errno.ECONNREFUSED
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s, pytest.raises(ConnectionRefusedError, match="port 18080"):
        s.sendto(b"x", (host, 18080))


def test_the_usual_model_port_works_when_the_test_opened_it(monkeypatch):
    with _server() as server:
        port = server.getsockname()[1]
        monkeypatch.setattr(conftest, "MODEL_PORT", port)   # 18080 itself may be in use on this computer
        with socket.socket() as s:
            s.connect(("127.0.0.1", port))
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s, pytest.raises(ConnectionRefusedError):
            s.sendto(b"x", ("127.0.0.1", port))              # only the TCP port was opened


def _child_sees(**kw):
    r = subprocess.run([sys.executable, "-c", "import os; print(os.environ.get('RUBY_NO_NETWORK'))"],
                       capture_output=True, text=True, timeout=60, **kw)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def test_programs_a_test_starts_get_the_switch(monkeypatch):
    env = dict(os.environ)
    assert _child_sees() == "1"
    assert _child_sees(env=env) == "1"
    assert "RUBY_NO_NETWORK" not in env and "RUBY_NO_NETWORK" not in os.environ
    assert _child_sees(env={**env, "RUBY_NO_NETWORK": "0"}) == "0"
    monkeypatch.setenv("RUBY_NO_NETWORK", "0")
    assert _child_sees() == "0"


def test_the_documented_command_does_not_reach_the_tests_themselves(tmp_path):
    """``RUBY_NO_NETWORK=1`` is lifted inside the test process; it stays set for the run around it."""
    assert "RUBY_NO_NETWORK" not in os.environ
    probe = tmp_path / "test_probe.py"
    probe.write_text("import os\ndef test_lifted():\n    assert 'RUBY_NO_NETWORK' not in os.environ\n", encoding="utf-8")
    env = {**os.environ, "RUBY_NO_NETWORK": "1", "PYTHONPATH": os.pathsep.join([str(REPO / "tests"), str(REPO)])}
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", "conftest", str(probe)],
                       capture_output=True, text=True, env=env, cwd=str(tmp_path), timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr

"""Shared fixtures. Every test runs against a temporary data dir; nothing touches a real HERMES_HOME."""
from __future__ import annotations

import errno
import ipaddress
import os
import socket
import subprocess
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

REPO = Path(__file__).resolve().parents[1]  # pyproject puts the repo root on pythonpath
ET = ZoneInfo("America/New_York")


def et(y: int, m: int, d: int, hh: int = 0, mm: int = 0) -> datetime:
    """Aware wall-clock time in America/New_York."""
    return datetime(y, m, d, hh, mm, tzinfo=ET)


MODEL_PORT = 18080  # the port in Ruby's examples: a model server, or a tunnel to one, may really be listening there


@pytest.fixture(autouse=True)
def _no_real_network(monkeypatch):
    """The documented command sets ``RUBY_NO_NETWORK=1``. Ruby's model routes read it and refuse before the stand-in a
    test injects is reached, so it is lifted here and connections to any other machine, or to a model port the test did
    not open, are refused instead. Programs started through ``subprocess`` don't have this guard, so they get the
    variable back unless the test sets it. A test of the refusal itself sets the variable again."""
    monkeypatch.delenv("RUBY_NO_NETWORK", raising=False)
    inet, opened = (socket.AF_INET, socket.AF_INET6), set()
    bind, connect, connect_ex, sendto = (getattr(socket.socket, n) for n in ("bind", "connect", "connect_ex", "sendto"))
    popen = subprocess.Popen.__init__

    def refusal(sock, address):
        if sock.family not in inet:
            return None
        try:
            local = ipaddress.ip_address(str(address[0]).split("%")[0]).is_loopback
        except ValueError:
            local = address[0] == "localhost"
        if not local:
            return OSError(errno.ENETUNREACH, "a test tried to reach another machine")
        if address[1] == MODEL_PORT and (sock.type, MODEL_PORT) not in opened:
            return OSError(errno.ECONNREFUSED, f"a test tried to reach port {MODEL_PORT} without opening it")
        return None

    def guarded_bind(self, address):
        bind(self, address)
        if self.family in inet:
            opened.add((self.type, self.getsockname()[1]))

    def guarded_connect(self, address):
        if error := refusal(self, address):
            raise error
        return connect(self, address)

    def guarded_connect_ex(self, address):
        error = refusal(self, address)
        return error.errno if error else connect_ex(self, address)

    def guarded_sendto(self, data, *flags_and_address):
        if error := refusal(self, flags_and_address[-1]):
            raise error
        return sendto(self, data, *flags_and_address)

    def guarded_popen(self, *args, env=None, **kwargs):
        env = dict(os.environ if env is None else env)
        env.setdefault("RUBY_NO_NETWORK", "1")
        popen(self, *args, env=env, **kwargs)

    monkeypatch.setattr(socket.socket, "bind", guarded_bind)
    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    monkeypatch.setattr(socket.socket, "connect_ex", guarded_connect_ex)
    monkeypatch.setattr(socket.socket, "sendto", guarded_sendto)
    monkeypatch.setattr(subprocess.Popen, "__init__", guarded_popen)


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    d = tmp_path / "workspace"
    d.mkdir()
    monkeypatch.setenv("RUBY_DATA", str(d))
    monkeypatch.delenv("RUBY_MODE", raising=False)
    monkeypatch.delenv("RUBY_GPU_LEASE", raising=False)
    monkeypatch.delenv("RUBY_NOW", raising=False)
    monkeypatch.delenv("HERMES_HOME", raising=False)  # never resolve a real profile home (.env) from a test
    monkeypatch.delenv("RUBY_PACKAGE_DIR", raising=False)
    return d


@pytest.fixture
def relay_data(data_dir, monkeypatch):
    """Create a fresh private directory, including inheritable Windows protection."""
    from ruby.missions import permissions
    d = data_dir / "relay"
    assert permissions.make_private_dir(d)
    monkeypatch.setenv("RUBY_DATA", str(d))
    return d

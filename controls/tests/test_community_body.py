"""Offline body contract using the shipped source loader."""
import asyncio
from pathlib import Path

import pytest


@pytest.fixture
def api(monkeypatch):
    controls = Path(__file__).resolve().parents[1]
    monkeypatch.syspath_prepend(str(controls / "scripts"))
    from rc_plugin_loader import load_plugin_api
    return load_plugin_api(controls / "dashboard/plugin_api.py")


@pytest.mark.parametrize("streamed", [True, False])
def test_no_crossing_append(api, monkeypatch, streamed):
    class Guard(bytearray):
        def __iadd__(self, chunk):
            assert len(chunk) <= api.MAX_BODY - len(self)
            return super().__iadd__(chunk)

        def extend(self, chunk):
            assert len(chunk) <= api.MAX_BODY - len(self)
            super().extend(chunk)

    monkeypatch.setattr(api, "bytearray", Guard, raising=False)

    class Stream:
        async def stream(self):
            yield b"{}"
            yield b" " * (api.MAX_BODY - 1)
            pytest.fail("continued after limit")

    class Body:
        async def body(self):
            return b" " * (api.MAX_BODY + 1)

    assert asyncio.run(api._body(Stream() if streamed else Body())) == (None, "too_large")


def test_boundary_and_declared_size(api):
    class Stream:
        headers = {}

        async def stream(self):
            assert not self.headers
            yield b"{}"
            yield b" " * (api.MAX_BODY - 2)
            yield b""

    request = Stream()
    assert asyncio.run(api._body(request)) == ({}, None)
    request.headers = {"content-length": str(api.MAX_BODY + 1)}
    assert asyncio.run(api._body(request)) == (None, "too_large")

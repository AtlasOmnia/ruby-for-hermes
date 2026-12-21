"""Every ``router.json`` example in docs/LOCAL-INFERENCE.md goes through the real loader.

Each JSON block is written as ``router.json`` into a temporary data dir and read back with ``router.load_config``,
then a ``Router`` is built from it and polled once through an injected loopback transport that lists the example's
model id (``GET /v1/models``, the only availability call the opt-in client makes). The guide must keep a recipe for
Ollama and for LM Studio. Synthetic only: no socket is opened and no real server was involved.
"""
from __future__ import annotations

import json
import re

import pytest

from conftest import REPO
from ruby import router

GUIDE = REPO.parent / "docs" / "LOCAL-INFERENCE.md"
pytestmark = pytest.mark.skipif(not GUIDE.is_file(), reason="docs/LOCAL-INFERENCE.md is not part of this checkout")
RUNTIMES = {"Ollama": 11434, "LM Studio": 1234}   # each server's default local port


def examples() -> list[tuple[str, dict]]:
    """``(nearest heading, parsed JSON)`` for every fenced ``json`` block in the guide."""
    out, heading, block = [], "", None
    for line in GUIDE.read_text(encoding="utf-8").splitlines():
        if block is None and line.startswith("#"):
            heading = line.lstrip("#").strip()
        elif block is None and line.strip() == "```json":
            block = []
        elif block is not None and line.strip() == "```":
            out.append((heading, json.loads("\n".join(block))))
            block = None
        elif block is not None:
            block.append(line)
    return out


class Models:
    """The loopback transport contract, answering only ``GET /v1/models`` with the given ids."""

    def __init__(self, ids):
        self.ids, self.calls = ids, []

    def __call__(self, method, port, path, body, connect_timeout, total_timeout):
        self.calls.append((method, port, path))
        if (method, path) != ("GET", "/v1/models"):
            return 404, b""
        return 200, json.dumps({"object": "list", "data": [{"id": i, "object": "model"} for i in self.ids]}).encode()


def load(tmp_path, doc) -> dict:
    (tmp_path / router.FILE_NAME).write_text(json.dumps(doc))
    return router.load_config(tmp_path)


def test_the_guide_has_examples():
    assert examples()


@pytest.mark.parametrize("index", range(len(examples()) if GUIDE.is_file() else 0))
def test_every_example_loads_and_polls_through_the_real_router(tmp_path, index):
    _, doc = examples()[index]
    cfg = load(tmp_path, doc)
    assert cfg["client"] == router.LOCAL_CLIENT
    port = router.local_port(cfg["base_url"])
    models = Models([cfg["model"]])
    r = router.Router(cfg, local_transport=models, gpu_lease=lambda: False)
    assert r.status() == {"state": "available"}
    assert models.calls == [("GET", port, "/v1/models")]
    # the same example with another host is refused by the same loader
    with pytest.raises(router.ConfigError):
        load(tmp_path, {**doc, "base_url": doc["base_url"].replace("127.0.0.1", "localhost")})


@pytest.mark.parametrize("runtime, port", sorted(RUNTIMES.items()))
def test_each_runtime_has_a_recipe_on_its_default_port(runtime, port):
    found = [doc for heading, doc in examples() if runtime in heading]
    assert found, f"no example under a heading naming {runtime}"
    assert all(router.local_port(doc["base_url"]) == port for doc in found)


def test_an_ollama_style_tagged_model_id_is_accepted():
    ids = [doc["model"] for heading, doc in examples() if "Ollama" in heading]
    assert ids and all(re.fullmatch(r"[a-z0-9.-]+:[a-z0-9.-]+", i) for i in ids)

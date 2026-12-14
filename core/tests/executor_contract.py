"""Load the optional assistant's calendar executor's request validator (contract v1) read-only for Ruby's tests.

Default: the vendored, unmodified copy in ``tests/fixtures/calendar_executor/protocol.py`` (executor v0.1.1).
``RUBY_CAL_EXECUTOR_PROTOCOL`` may point at another ``protocol.py`` (e.g. the executor checkout); it is loaded from
source without writing bytecode, so the other repository is never modified."""
from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path

VENDORED = Path(__file__).resolve().parent / "fixtures" / "calendar_executor" / "protocol.py"
_cache: dict = {}


def executor_protocol():
    path = Path(os.environ.get("RUBY_CAL_EXECUTOR_PROTOCOL") or VENDORED).resolve()
    if path in _cache:
        return _cache[path]
    spec = importlib.util.spec_from_file_location(f"_ruby_cal_executor_protocol_{len(_cache)}", path)
    mod = importlib.util.module_from_spec(spec)
    old = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.dont_write_bytecode = old
    _cache[path] = mod
    return mod

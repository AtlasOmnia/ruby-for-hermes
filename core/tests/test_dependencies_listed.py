"""Issue #2 (docs vs behaviour): every module Ruby's runtime code imports from outside the standard library and this
repository is named in DEPENDENCIES.md -- a Hermes module in the Hermes Agent row, a Python package in section 2.
Reads source files only (``ast``); imports nothing it scans."""
from __future__ import annotations

import ast
import re
import sys

from conftest import REPO

DOC = (REPO.parent / "DEPENDENCIES.md").read_text(encoding="utf-8")
PACKAGE_NAMES = {"yaml": "PyYAML", "ruamel": "ruamel.yaml", "PIL": "Pillow"}   # import name -> distribution name in the table


def _runtime_files():
    for path in sorted(REPO.rglob("*.py")):
        rel = path.relative_to(REPO).parts
        if rel[0] in ("tests", "examples", "scripts") or "__pycache__" in rel:
            continue
        yield path


def _external_imports() -> dict[str, set[str]]:
    local = {p.stem for p in REPO.glob("*.py")} | {p.name for p in REPO.iterdir() if p.is_dir()}
    found: dict[str, set[str]] = {}
    for path in _runtime_files():
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                names = [a.name.split(".")[0] for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names = [node.module.split(".")[0]]
            else:
                continue
            for name in names:
                if name not in sys.stdlib_module_names and name not in local and name != "__future__":
                    found.setdefault(name, set()).add(path.relative_to(REPO).as_posix())
    return found


def _hermes_row() -> str:
    return next(line for line in DOC.splitlines() if line.startswith("| Hermes Agent |"))


def _package_rows() -> set[str]:
    section = DOC.split("## 2.", 1)[1].split("\n## ", 1)[0]
    return {m.group(1) for m in re.finditer(r"^\| ([A-Za-z0-9_.\-]+) \|", section, re.M)}


def test_every_runtime_import_outside_the_standard_library_is_listed():
    hermes, packages = _hermes_row(), _package_rows()
    missing = {name: sorted(where) for name, where in _external_imports().items()
               if f"`{name}`" not in hermes and PACKAGE_NAMES.get(name, name) not in packages}
    assert missing == {}


def test_the_scan_sees_the_known_imports():
    found = _external_imports()
    assert {"yaml", "cron", "hermes_constants"} <= set(found)          # the scan itself is not vacuous

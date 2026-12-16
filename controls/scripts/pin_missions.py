#!/usr/bin/env python3
"""Generate (or check) Ruby Controls' digest manifest of Ruby's mission adapter and everything it can import.

  python scripts/pin_missions.py <ruby-core-checkout>            # rewrite dashboard/mission_trust.json
  python scripts/pin_missions.py <ruby-core-checkout> --check    # exit 1 and print the drift; write nothing

The dashboard runs Ruby's mission adapter (``scripts/ruby_mission_control.py``) only from a private snapshot of the
files listed in ``dashboard/mission_trust.json``, and only when every listed file of the trusted checkout matches its
sha256. The list is the adapter plus the static import closure of every module it can reach inside the checkout
(``import`` / ``from`` at any depth, relative imports, and any string constant naming a module of the checkout, which
covers ``importlib.import_module(CONSTANT)``). Only ``.py`` files are listed; a module outside the snapshot cannot be
imported by the adapter, so a missed one fails closed. The manifest is bounded (``MAX_FILES``, ``MAX_FILE_BYTES``,
``MAX_TOTAL_BYTES``, the same limits the dashboard enforces). Stdlib only; reads the checkout, writes one file.
"""
from __future__ import annotations

import ast
import hashlib
import json
import re
import sys
from pathlib import Path

SCHEMA = "ruby-controls/mission-trust/1"
ENTRY = "scripts/ruby_mission_control.py"
MAX_FILES = 400
MAX_FILE_BYTES = 1024 * 1024
MAX_TOTAL_BYTES = 16 * 1024 * 1024
HERE = Path(__file__).resolve().parents[1]
OUT = HERE / "dashboard" / "mission_trust.json"
_MODNAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*")


def _exact(path: Path) -> bool:
    """The name exists with exactly this case (macOS and Windows file systems are case-insensitive)."""
    try:
        return path.name in {p.name for p in path.parent.iterdir()}
    except OSError:
        return False


def _module_file(core: Path, name: str) -> Path | None:
    parts = name.split(".")
    base = core.joinpath(*parts)
    if not all(_exact(core.joinpath(*parts[:i])) for i in range(1, len(parts))):
        return None
    for cand in (base / "__init__.py", base.with_name(parts[-1] + ".py")):
        if cand.is_file() and _exact(cand) and (cand.name != "__init__.py" or _exact(base)):
            return cand
    return None


def _package_of(core: Path, path: Path) -> list[str]:
    rel = path.relative_to(core).with_suffix("").parts
    if rel and rel[0] == "scripts":   # the entry is a script, not a package member
        return []
    return list(rel[:-1])   # a module's package, or the package an __init__ belongs to


def _names(core: Path, path: Path, tree: ast.AST) -> set[str]:
    pkg = _package_of(core, path)
    out: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                keep = len(pkg) - (node.level - 1)
                if keep < 0:
                    continue
                base = ".".join(pkg[:keep] + ([node.module] if node.module else []))
            else:
                base = node.module or ""
            if base:
                out.add(base)
            out.update(f"{base}.{a.name}" if base else a.name for a in node.names if a.name != "*")
        # Runner filenames are data, not dynamic imports of a module named py.
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and "." in node.value \
                and node.value not in {"ruby_ideas_run.py", "ruby_notice.py", "ruby_tick.py"} and _MODNAME.fullmatch(node.value):   # a dotted module name, e.g. importlib.import_module(CONST)
            out.add(node.value)
    return out


def closure(core: Path) -> dict[str, Path]:
    """``{relative posix path: file}`` of the entry and every checkout module it can reach."""
    core = core.resolve()
    entry = core / ENTRY
    if not entry.is_file():
        raise SystemExit(f"pin_missions: no {ENTRY} in {core}")
    seen: dict[str, Path] = {ENTRY: entry}
    todo = [entry]
    while todo:
        path = todo.pop()
        tree = ast.parse(path.read_bytes(), filename=str(path))
        for name in sorted(_names(core, path, tree)):
            parts = name.split(".")
            for i in range(1, len(parts) + 1):   # every parent package runs its __init__ first
                f = _module_file(core, ".".join(parts[:i]))
                if f is None:
                    break
                rel = f.relative_to(core).as_posix()
                if rel not in seen:
                    seen[rel] = f
                    todo.append(f)
    return dict(sorted(seen.items()))


def build(core: Path) -> dict:
    files, total = {}, 0
    for rel, path in closure(core).items():
        body = path.read_bytes()
        if len(body) > MAX_FILE_BYTES:
            raise SystemExit(f"pin_missions: {rel} is larger than {MAX_FILE_BYTES} bytes")
        total += len(body)
        files[rel] = hashlib.sha256(body).hexdigest()
    if len(files) > MAX_FILES or total > MAX_TOTAL_BYTES:
        raise SystemExit(f"pin_missions: {len(files)} files / {total} bytes exceed the manifest bounds")
    listing = "".join(f"{h}  {r}\n" for r, h in files.items()).encode("utf-8")
    return {"schema": SCHEMA, "entry": ENTRY, "count": len(files), "total_bytes": total,
            "digest": hashlib.sha256(listing).hexdigest(), "files": files}


def render(doc: dict) -> str:
    return json.dumps(doc, indent=1, sort_keys=True) + "\n"


def main(argv: list[str]) -> int:
    if len(argv) not in (1, 2) or (len(argv) == 2 and argv[1] != "--check"):
        print(__doc__.strip().splitlines()[2], file=sys.stderr)
        return 2
    doc = build(Path(argv[0]))
    text = render(doc)
    if len(argv) == 2:
        try:
            old = json.loads(OUT.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            old = {}
        if OUT.exists() and OUT.read_text(encoding="utf-8") == text:
            print(f"mission trust manifest current: {doc['count']} files, digest {doc['digest']}")
            return 0
        a, b = old.get("files") or {}, doc["files"]
        for rel in sorted(set(a) | set(b)):
            if a.get(rel) != b.get(rel):
                print(f"drift {rel}: pinned {a.get(rel)} now {b.get(rel)}")
        print("mission trust manifest is stale; regenerate with: python controls/scripts/pin_missions.py <core>")
        return 1
    OUT.write_text(text, encoding="utf-8")
    print(f"wrote {OUT.relative_to(HERE)}: {doc['count']} files, {doc['total_bytes']} bytes, digest {doc['digest']}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

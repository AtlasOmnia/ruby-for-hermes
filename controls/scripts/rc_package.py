"""Shared, stdlib-only helpers for the cross-platform installer and offline check (source-only, never shipped).

The install package is exactly ``scripts/package_files.txt`` under ``ruby-controls/``. Contract texts are pinned by
SHA-256 in ``dashboard/plugin_api.py``; a checkout whose line endings were converted (for example Git's
``core.autocrlf`` on Windows) no longer matches and is refused before anything is installed.
"""
from __future__ import annotations

import ast
import hashlib
import os
import stat
import tarfile
from pathlib import Path, PurePosixPath

PLUGIN = "ruby-controls"
HERE = Path(__file__).resolve().parent
SOURCE = HERE.parent                      # the controls/ source tree
ALLOWLIST = HERE / "package_files.txt"
REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
CONTRACT_PINS = {   # shipped contract text -> the plugin_api.py constant that pins it
    "contract/controls-contract-v1.md": "CONTRACT_SHA256",
    "contract/controls-contract-v2.md": "CONTRACT_V2_SHA256",
    "contract/controls-contract-v3.md": "CONTRACT_V3_SHA256",
    "contract/controls-contract-v4.md": "CONTRACT_V4_SHA256",
    "contract/controls-contract-v5.md": "CONTRACT_V5_SHA256",
    "contract/controls-contract-v5-ideas.md": "IDEAS_CONTRACT_SHA256",
    "contract/controls-contract-v5-prep.md": "PREP_CONTRACT_SHA256",
    "contract/controls-contract-v5-prep-offers.md": "PREP_OFFERS_CONTRACT_SHA256",
}


class Refused(Exception):
    def __init__(self, code: str, **detail):
        super().__init__(code)
        self.code, self.detail = code, detail


def sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def linkish(st) -> bool:
    """A symlink or, on Windows, any reparse point (junction, mount point ...)."""
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & REPARSE_POINT)


def real_dir(path: Path) -> bool:
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISDIR(st.st_mode) and not linkish(st)


def single_file(path: Path) -> bool:
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and not linkish(st)


def chain_ok(path: Path) -> bool:
    """Every component from the root to ``path`` is a real directory (no link, junction or reparse point)."""
    path = Path(path)
    if not path.is_absolute() or ".." in path.parts:
        return False
    return all(real_dir(p) for p in (*reversed(path.parents), path))


def allowlist(path: Path = ALLOWLIST) -> list[str]:
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        rel = line.strip()
        if not rel:
            continue
        pp = PurePosixPath(rel)
        if pp.is_absolute() or ".." in pp.parts or "\\" in rel or ":" in rel or rel in out:
            raise Refused("bad_allowlist", entry=rel)
        out.append(rel)
    if not out:
        raise Refused("bad_allowlist")
    return out


def pins(plugin_api_src: bytes) -> dict[str, str]:
    """The pinned contract hashes, read from the plugin source with ``ast`` (nothing imported)."""
    want = set(CONTRACT_PINS.values())
    got = {}
    for node in ast.parse(plugin_api_src.decode("utf-8")).body:
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
            for t in node.targets:
                if isinstance(t, ast.Name) and t.id in want:
                    got[t.id] = node.value.value
    if set(got) != want:
        raise Refused("pins_missing")
    return got


def check_contracts(files: dict[str, bytes]) -> dict[str, str]:
    """``{rel: sha256}`` of the contract texts; ``Refused("contract_mismatch")`` unless each equals its pin."""
    pinned = pins(files["dashboard/plugin_api.py"])
    out = {}
    for rel, const in CONTRACT_PINS.items():
        if rel not in files:
            continue
        got = sha256(files[rel])
        if got != pinned[const]:
            hint = "line endings were converted (CRLF); check out with LF, e.g. git core.autocrlf=false" \
                if b"\r\n" in files[rel] else "the text differs from the pinned contract"
            raise Refused("contract_mismatch", file=rel, hint=hint)
        out[rel] = got
    return out


def read_tree(root: Path, names: list[str]) -> dict[str, bytes]:
    """The allowlisted files of a source tree, each a plain single-link file reached through real directories."""
    root = Path(root).resolve()
    out = {}
    for rel in names:
        p = root.joinpath(*PurePosixPath(rel).parts)
        if not chain_ok(p.parent) or not single_file(p):
            raise Refused("source_unsafe" if p.exists() or os.path.lexists(p) else "source_missing", file=rel)
        out[rel] = p.read_bytes()
    return out


def read_package(tar_path: Path, names: list[str]) -> dict[str, bytes]:
    """An install package from ``make_package.sh``: exactly ``ruby-controls/<allowlisted>`` regular files (plus
    their directories); links, devices, absolute or ``..`` members and anything extra are refused. Read in memory,
    never extracted by ``tarfile``."""
    want = set(names)
    dirs = {PLUGIN} | {f"{PLUGIN}/{'/'.join(PurePosixPath(n).parts[:i])}" for n in names
                       for i in range(1, len(PurePosixPath(n).parts))}
    out: dict[str, bytes] = {}
    with tarfile.open(tar_path, "r:*") as tf:
        for m in tf.getmembers():
            name = m.name.rstrip("/")
            pp = PurePosixPath(name)
            if pp.is_absolute() or ".." in pp.parts or "\\" in name:
                raise Refused("package_unsafe", member=name)
            if m.isdir() and name in dirs:
                continue
            if name in ("pax_global_header",) and m.type in (tarfile.XGLTYPE, tarfile.XHDTYPE):
                continue
            rel = name[len(PLUGIN) + 1:] if name.startswith(PLUGIN + "/") else None
            if rel not in want or not m.isreg() or rel in out:
                raise Refused("package_unexpected", member=name)
            f = tf.extractfile(m)
            out[rel] = f.read() if f else b""
    if set(out) != want:
        raise Refused("package_incomplete", missing=sorted(want - set(out)))
    return out


def installed_files(target: Path) -> list[str]:
    """Every entry below an installed plugin dir, as POSIX relative paths (``__pycache__`` ignored)."""
    out = []
    for dirpath, dirnames, filenames in os.walk(target):
        dirnames[:] = [d for d in dirnames if d != "__pycache__"]
        for f in filenames:
            out.append(Path(dirpath, f).relative_to(target).as_posix())
    return sorted(out)

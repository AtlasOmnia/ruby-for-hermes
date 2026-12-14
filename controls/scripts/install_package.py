#!/usr/bin/env python3
"""Install the Ruby Controls package into one Hermes profile, on Windows, macOS or Linux (stdlib only).

    python scripts/install_package.py --profile-home <HERMES_HOME>/profiles/ruby [--package out.tar.gz] [--dry-run]

Copies exactly the files of ``scripts/package_files.txt`` (from this source tree, or from an install package built
by ``scripts/make_package.sh``) to ``<profile-home>/plugins/ruby-controls``, byte for byte (binary: no line-ending
conversion). Before anything is written it refuses: a profile home that is not ``.../profiles/<name>`` or that is
reached through a symlink, junction or other reparse point; an existing ``plugins/ruby-controls`` (remove or rename it
first; nothing is overwritten); a source or package with anything but the allowlist; and contract texts whose
SHA-256 differs from the pins in ``dashboard/plugin_api.py`` (for example a CRLF checkout). The copy is staged in
the profile home, every staged file is re-read and hash-checked, then the staged directory is renamed into place.

Nothing else is changed: enabling the plugin (``plugins.enabled`` in the profile's ``config.yaml``), rescanning in
Desktop and restarting the process serving the profile stay manual steps, printed at the end. No network access.
Output: one JSON object on stdout; exit 0 only on success.
"""
from __future__ import annotations

import argparse
import json
import os
import secrets
import shutil
import sys
from pathlib import Path, PurePosixPath

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import rc_package as P  # noqa: E402


def _target_home(raw: str) -> Path:
    home = Path(raw)
    if not home.is_absolute() or ".." in home.parts:
        raise P.Refused("profile_home_not_absolute")
    if home.parent.name != "profiles" or not home.name:
        raise P.Refused("not_a_profile_home")
    if not P.chain_ok(home):
        raise P.Refused("profile_home_unsafe")
    return home


def install(profile_home: str, package: str | None = None, dry_run: bool = False) -> dict:
    names = P.allowlist()
    files = P.read_package(Path(package), names) if package else P.read_tree(P.SOURCE, names)
    contracts = P.check_contracts(files)
    home = _target_home(profile_home)
    plugins = home / "plugins"
    if os.path.lexists(plugins) and not P.real_dir(plugins):
        raise P.Refused("plugins_dir_unsafe")
    target = plugins / P.PLUGIN
    if os.path.lexists(target):
        raise P.Refused("target_exists")
    out = {"ok": True, "plugin": P.PLUGIN, "profile": home.name, "dry_run": dry_run,
           "files": {rel: P.sha256(raw) for rel, raw in sorted(files.items())}, "contracts": contracts,
           "source": "package" if package else "tree"}
    if dry_run:
        return out
    stage = home / f".{P.PLUGIN}-install-{secrets.token_hex(6)}"
    os.mkdir(stage, 0o700)
    try:
        for rel, raw in files.items():
            dst = stage.joinpath(*PurePosixPath(rel).parts)
            dst.parent.mkdir(parents=True, exist_ok=True)
            with open(dst, "xb") as fh:
                fh.write(raw)
        for rel, raw in files.items():   # re-read what landed on disk
            if P.sha256(stage.joinpath(*PurePosixPath(rel).parts).read_bytes()) != P.sha256(raw):
                raise P.Refused("verify_failed", file=rel)
        if sorted(P.installed_files(stage)) != sorted(files):
            raise P.Refused("verify_failed")
        if not os.path.lexists(plugins):
            os.mkdir(plugins)
        if not P.real_dir(plugins) or os.path.lexists(target):
            raise P.Refused("target_changed")
        os.rename(stage, target)
    finally:
        if os.path.lexists(stage):
            shutil.rmtree(stage, ignore_errors=True)
    out["installed"] = True
    out["next"] = [f"add '{P.PLUGIN}' to plugins.enabled in this profile's config.yaml",
                   "Desktop: Capabilities -> Plugins -> Rescan, enable Ruby Controls",
                   "restart the process serving this profile's plugin routes",
                   "run scripts/offline_check.py --profile-home <the same path>"]
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Install the Ruby Controls package into one profile.")
    ap.add_argument("--profile-home", required=True, help="<HERMES_HOME>/profiles/<name> (Ruby: profiles/ruby)")
    ap.add_argument("--package", help="an install package (.tar.gz) from scripts/make_package.sh")
    ap.add_argument("--dry-run", action="store_true", help="check everything, write nothing")
    a = ap.parse_args(argv)
    try:
        doc = install(a.profile_home, a.package, a.dry_run)
    except P.Refused as exc:
        doc = {"ok": False, "code": exc.code, **exc.detail}
    except OSError as exc:
        doc = {"ok": False, "code": f"os_error:{type(exc).__name__}"}
    sys.stdout.write(json.dumps(doc, indent=1, sort_keys=True) + "\n")
    return 0 if doc.get("ok") else 2


if __name__ == "__main__":
    sys.exit(main())

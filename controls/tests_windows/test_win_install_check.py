"""The cross-platform installer (``scripts/install_package.py``) and offline check (``scripts/offline_check.py``),
run as real child processes against invented profiles. Nothing outside ``tmp_path`` is written."""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

import rc_package as P
from conftest import CONTROLS, SCRIPTS, install_ruby, make_dir_link

ENABLED = "plugins:\n  enabled:\n  - ruby-controls\n"


def _run(script: str, *args, timeout=180):
    p = subprocess.run([sys.executable, "-B", str(SCRIPTS / script), *args], capture_output=True, text=True,
                       timeout=timeout, encoding="utf-8")
    assert p.stderr == "", p.stderr[-2000:]
    return p.returncode, json.loads(p.stdout)


def _home(tmp_path: Path, name="ruby", ruby=True) -> Path:
    home = tmp_path / "profiles" / name
    (home / "workspace").mkdir(parents=True)
    if ruby:
        install_ruby(home)
    return home


def _package(path: Path, *, crlf: str | None = None, extra: tarfile.TarInfo | None = None, drop: str | None = None):
    with tarfile.open(path, "w:gz") as tf:
        for rel in P.allowlist():
            if rel == drop:
                continue
            raw = (CONTROLS / rel).read_bytes()
            if rel == crlf:
                raw = raw.replace(b"\n", b"\r\n")
            ti = tarfile.TarInfo(f"ruby-controls/{rel}")
            ti.size = len(raw)
            tf.addfile(ti, io.BytesIO(raw))
        if extra is not None:
            tf.addfile(extra, io.BytesIO(b"x" * extra.size) if extra.isreg() else None)
    return path


def test_install_from_tree_is_exact_and_refuses_a_second_install(tmp_path):
    home = _home(tmp_path, ruby=False)
    rc, out = _run("install_package.py", "--profile-home", str(home))
    assert rc == 0 and out["installed"] and out["source"] == "tree", out
    target = home / "plugins" / "ruby-controls"
    assert P.installed_files(target) == sorted(P.allowlist())
    for rel in P.allowlist():
        assert (target / rel).read_bytes() == (CONTROLS / rel).read_bytes(), rel     # byte for byte (no CRLF)
        assert out["files"][rel] == P.sha256((CONTROLS / rel).read_bytes())
    assert sorted(p.name for p in home.iterdir()) == ["plugins", "workspace"]    # no staging dir left behind
    rc, again = _run("install_package.py", "--profile-home", str(home))
    assert rc == 2 and again["code"] == "target_exists"


def test_install_dry_run_writes_nothing(tmp_path):
    home = _home(tmp_path, ruby=False)
    rc, out = _run("install_package.py", "--profile-home", str(home), "--dry-run")
    assert rc == 0 and out["dry_run"] and "installed" not in out
    assert sorted(p.name for p in home.iterdir()) == ["workspace"]


def test_install_refuses_unsafe_targets(tmp_path):
    rc, out = _run("install_package.py", "--profile-home", str(tmp_path / "not-a-profile"))
    assert rc == 2 and out["code"] == "not_a_profile_home"
    rc, out = _run("install_package.py", "--profile-home", "relative/profiles/ruby")
    assert rc == 2 and out["code"] == "profile_home_not_absolute"
    real = tmp_path / "real-profiles"
    (real / "ruby").mkdir(parents=True)
    (tmp_path / "linked").mkdir()
    make_dir_link(real, tmp_path / "linked" / "profiles")
    rc, out = _run("install_package.py", "--profile-home", str(tmp_path / "linked" / "profiles" / "ruby"))
    assert rc == 2 and out["code"] == "profile_home_unsafe"
    assert list((real / "ruby").iterdir()) == []


def test_install_from_package_and_package_refusals(tmp_path):
    home = _home(tmp_path, ruby=False)
    good = _package(tmp_path / "good.tar.gz")
    rc, out = _run("install_package.py", "--profile-home", str(home), "--package", str(good))
    assert rc == 0 and out["source"] == "package", out
    assert P.installed_files(home / "plugins" / "ruby-controls") == sorted(P.allowlist())
    cases = {
        "crlf": (_package(tmp_path / "crlf.tar.gz", crlf="contract/controls-contract-v2.md"), "contract_mismatch"),
        "missing": (_package(tmp_path / "missing.tar.gz", drop="LICENSE"), "package_incomplete"),
    }
    extra = tarfile.TarInfo("ruby-controls/extra.py")
    extra.size = 1
    cases["extra"] = (_package(tmp_path / "extra.tar.gz", extra=extra), "package_unexpected")
    link = tarfile.TarInfo("ruby-controls/evil")
    link.type, link.linkname = tarfile.SYMTYPE, "../../outside"
    cases["symlink"] = (_package(tmp_path / "link.tar.gz", extra=link), "package_unexpected")
    named = tarfile.TarInfo("ruby-controls/LICENSE")           # an allowlisted name, but a link member
    named.type, named.linkname = tarfile.SYMTYPE, "../../outside"
    cases["symlink_named"] = (_package(tmp_path / "named.tar.gz", extra=named, drop="LICENSE"), "package_unexpected")
    up = tarfile.TarInfo("ruby-controls/../escape.txt")
    up.size = 1
    cases["dotdot"] = (_package(tmp_path / "up.tar.gz", extra=up), "package_unsafe")
    for name, (pkg, code) in cases.items():
        h = _home(tmp_path / name, ruby=False)
        rc, out = _run("install_package.py", "--profile-home", str(h), "--package", str(pkg))
        assert rc == 2 and out["code"] == code, (name, out)
        assert sorted(p.name for p in h.iterdir()) == ["workspace"], name
        if name == "crlf":
            assert "CRLF" in out["hint"]
    assert not (tmp_path / "escape.txt").exists()


def test_offline_check_reports_what_is_missing_without_writing(tmp_path):
    home = _home(tmp_path, ruby=False)
    rc, out = _run("install_package.py", "--profile-home", str(home))
    assert rc == 0
    rc, chk = _run("offline_check.py", "--profile-home", str(home))
    c = chk["checks"]
    assert rc == 2 and not chk["ok"]
    assert c["package_files"]["ok"] and c["contracts"]["ok"] and c["read_only"]["ok"]
    assert c["plugin_enabled"] == {"ok": False, "code": "no_config"}
    assert c["scope"]["state"] == "ruby_not_installed"
    assert c["ruby"]["ok"] is False


def test_offline_check_passes_on_a_complete_install(tmp_path, need_ruby):
    home = _home(tmp_path)
    rc, out = _run("install_package.py", "--profile-home", str(home))
    assert rc == 0
    (home / "config.yaml").write_text(ENABLED, encoding="utf-8")
    rc, chk = _run("offline_check.py", "--profile-home", str(home))
    c = chk["checks"]
    assert rc == 0 and chk["ok"], json.dumps(c, indent=1)
    assert c["scope"]["state"] == "ruby" and c["ruby"]["contract"] == "ruby-controls/v4"
    assert c["interpreter"]["isolated"] == 1 and c["v5"]["ok"] and c["v5"]["ideas_engine"] == "none"
    if os.name == "nt":
        assert c["interpreter"]["utf8"] == 1
        assert set(c["interpreter"]["env_keys"]) == {"HERMES_HOME", "SYSTEMROOT", "WINDIR", "PATH", "TEMP", "TMP"}
    assert c["read_only"] == {"ok": True}


def test_offline_check_ignores_sqlite_sidecars_a_reader_left_behind(tmp_path, need_ruby):
    """R2: after any `rubyctl status` the WAL store keeps ruby.db-wal / -shm; the check's own Ruby children close the
    last connection, so SQLite removes them. That is not a write by the check: ruby.db must be byte-identical."""
    home = _home(tmp_path)
    rc, _ = _run("install_package.py", "--profile-home", str(home))
    assert rc == 0
    (home / "config.yaml").write_text(ENABLED, encoding="utf-8")
    ws = home / "workspace"
    make = ("import os, sqlite3, sys; from pathlib import Path; sys.path.insert(0, sys.argv[1]); from ruby import store; "
            "store.open_store(Path(sys.argv[2])).close(); r = sqlite3.connect(os.path.join(sys.argv[2], 'ruby.db')); "
            "r.execute('SELECT count(*) FROM sqlite_master').fetchone(); os._exit(0)")
    subprocess.run([sys.executable, "-B", "-c", make, str(home / "scripts"), str(ws)], check=True, timeout=120)
    assert (ws / "ruby.db-wal").exists() and (ws / "ruby.db-shm").exists()
    main_before = (ws / "ruby.db").read_bytes()
    rc, chk = _run("offline_check.py", "--profile-home", str(home))
    assert chk["checks"]["read_only"] == {"ok": True}, chk["checks"]["read_only"]
    assert rc == 0 and chk["ok"], json.dumps(chk["checks"], indent=1)
    assert (ws / "ruby.db").read_bytes() == main_before


def test_offline_check_flags_a_tampered_contract(tmp_path):
    home = _home(tmp_path, ruby=False)
    assert _run("install_package.py", "--profile-home", str(home))[0] == 0
    p = home / "plugins" / "ruby-controls" / "contract" / "controls-contract-v3.md"
    p.write_bytes(p.read_bytes().replace(b"\n", b"\r\n"))
    rc, chk = _run("offline_check.py", "--profile-home", str(home))
    assert rc == 2 and chk["checks"]["contracts"]["code"] == "contract_mismatch"
    assert "CRLF" in chk["checks"]["contracts"]["hint"]

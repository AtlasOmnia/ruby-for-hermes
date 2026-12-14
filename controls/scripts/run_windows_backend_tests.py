#!/usr/bin/env python3
"""Run the isolated backend tests (``tests_windows/``) in a disposable root, on native Windows or POSIX.

    python scripts/run_windows_backend_tests.py <new-root> [pytest args]

``<new-root>`` must not exist and must not be under ``~/.hermes``. HOME, USERPROFILE, HERMES_HOME, TEMP / TMP /
TMPDIR and pytest's basetemp all live inside it; RUBY_NO_NETWORK=1. The environment is built from scratch (Windows:
plus SYSTEMROOT / WINDIR and the system PATH; APPDATA only when pytest itself lives in the user site-packages).
No Hermes host, FastAPI or network is needed: the plugin backend is loaded with stand-ins
(``scripts/rc_plugin_loader.py``) and Ruby's entries run as real child processes. Interpreter: this one
(``sys.executable``); it needs pytest (Windows: plus ``tzdata`` for the end-to-end tests).
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
TESTS = HERE.parent / "tests_windows"


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__.strip().splitlines()[2].strip(), file=sys.stderr)
        return 2
    root = Path(argv[0]).absolute()
    real_hermes = Path.home().resolve() / ".hermes"
    if root.exists() or os.path.lexists(root):
        print("refusing an existing root", file=sys.stderr)
        return 2
    scratch = Path(tempfile.gettempdir()).resolve()   # this session's own temp dir is always acceptable
    under_scratch = root.parent.resolve() == scratch or scratch in root.parent.resolve().parents
    if str(root.parent.resolve()).startswith(str(real_hermes)) and not under_scratch:
        print("refusing a root under ~/.hermes (outside this process's temp dir)", file=sys.stderr)
        return 2
    for d in ("home", "hermes", "tmp", "basetemp"):
        (root / d).mkdir(parents=True)
    env = {"HOME": str(root / "home"), "HERMES_HOME": str(root / "hermes"), "RUBY_NO_NETWORK": "1",
           "RC_WIN_ROOT": str(root), "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1",
           "TMPDIR": str(root / "tmp"), "TEMP": str(root / "tmp"), "TMP": str(root / "tmp")}
    if os.name == "nt":
        sysroot = os.environ.get("SYSTEMROOT") or os.environ.get("WINDIR") or r"C:\Windows"
        env.update(SYSTEMROOT=sysroot, WINDIR=sysroot, PATH=os.path.join(sysroot, "System32") + ";" + sysroot,
                   USERPROFILE=str(root / "home"), LOCALAPPDATA=str(root / "home" / "AppData" / "Local"))
        try:
            import site
            import pytest  # noqa: F401
            if Path(pytest.__file__).resolve().is_relative_to(Path(site.getusersitepackages()).resolve()):
                env["APPDATA"] = os.environ.get("APPDATA", "")   # read only: where the user site-packages live
        except Exception:  # noqa: BLE001
            pass
    else:
        env.update(PATH="/usr/bin:/bin", LANG="en_US.UTF-8")
    for k in ("RC_RUBY_CORE",):   # optional: the Ruby core checkout (default: ../core beside controls/)
        if os.environ.get(k):
            env[k] = os.environ[k]
    cmd = [sys.executable, "-B", "-m", "pytest", "-p", "no:cacheprovider", f"--basetemp={root / 'basetemp'}",
           f"--rootdir={TESTS}", f"--confcutdir={TESTS}", "-q", "-rs", str(TESTS), *argv[1:]]
    print(f"python: {sys.executable} {sys.version.split()[0]}  root: {root}", flush=True)
    return subprocess.run(cmd, env=env, cwd=str(TESTS)).returncode


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

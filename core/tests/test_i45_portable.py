"""Portable entry points refuse Windows without importing POSIX locking or touching a profile."""
import os
from pathlib import Path
import subprocess
import sys


def test_windows_refusal_is_plain_before_any_state_or_credentials(tmp_path):
    cp = subprocess.run([sys.executable, '-B', '-c', '''
import io, sys
from types import SimpleNamespace
sys.modules['fcntl'] = None
import calendarctl
from ruby.calendar import worker
worker.os = SimpleNamespace(name='nt')
out = io.StringIO()
assert worker.main([], err=out) == 2
assert out.getvalue().strip() == worker.WINDOWS_MESSAGE
calendarctl.os = SimpleNamespace(name='nt')
assert calendarctl.main(['--home', sys.argv[1], 'status']) == 2
''', str(tmp_path / 'never-created')], text=True, capture_output=True,
        env={**os.environ, 'HOME': str(tmp_path)}, timeout=20)
    assert cp.returncode == 0, cp.stderr
    assert cp.stderr.strip() == 'Ruby calendar writes are not supported on Windows; use macOS or Linux.'
    assert not (tmp_path / 'never-created').exists()

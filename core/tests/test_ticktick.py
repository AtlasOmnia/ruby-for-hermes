"""Fictional backup rows only."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

HEADER = 'Folder Name,List Name,Title,Kind,Content,Due Date,Priority,Status\r\n'
OPEN = 'Home,Inbox,"Tea, café",TEXT,"private\nbody",2027-02-01,5,0\r\n'


def run(path, *args):
    return subprocess.run([sys.executable, '-B', '-S', '-m', 'ruby.ticktick', *args, str(path)],
                          cwd=Path(__file__).resolve().parents[1], env={'HOME': str(path.parent)},
                          text=True, capture_output=True, timeout=10)


def test_review(tmp_path):
    path = tmp_path / 'backup.csv'
    path.write_bytes(('Date: 2027-01-01\r\n"Status:\n0 Normal\n1 Completed"\r\n\r\n' + HEADER + OPEN +
                      ',Lab,Parts,CHECKLIST,secret,,,0\n,Lab,Diary,NOTE,,,,0\n' +
                      ''.join(f',Lab,Closed,TEXT,,,,{s}\n' for s in ('1','2','-1'))).encode('utf-8-sig'))
    before = path.read_bytes()
    summary = run(path)
    assert summary.returncode == 0, summary.stderr
    assert json.loads(summary.stdout) == {'open': 2, 'excluded': 4}
    detail = run(path, '--show-tasks')
    assert not detail.stderr
    assert json.loads(detail.stdout)['tasks'] == [
        {'title': 'Tea, café', 'list': 'Inbox', 'due': '2027-02-01', 'priority': '5'},
        {'title': 'Parts', 'list': 'Lab', 'due': '', 'priority': ''}]
    assert path.read_bytes() == before and list(tmp_path.iterdir()) == [path]


def test_legacy_and_escaped_output(tmp_path):
    path = tmp_path / 'old.csv'
    path.write_bytes(b'List Name,Title,Status,Is Check list\nWork,\x1b[31mTest,0,N\n')
    result = run(path, '--show-tasks')
    assert '\x1b' not in result.stdout
    assert json.loads(result.stdout)['tasks'][0]['title'] == '\x1b[31mTest'


@pytest.mark.parametrize('bad', [b'', b'\xff', b'Title,Status\nx,0', b'List Name,Title,Status,Title\na,b,0,c',
                                 b'List Name,Title,Status\na,b,0\na,c', b'List Name,Title,Status\na,"x,0',
                                 b'List Name,Title,Status\na, ,0', b'List Name,Title,Status\na,b,unknown',
                                 b'List Name,Title,Status\na,b,0\na,b,0,extra'])
def test_invalid_no_partial_output(tmp_path, bad):
    path = tmp_path / 'private-name.csv'
    path.write_bytes(bad)
    result = run(path, '--show-tasks')
    assert result.returncode == 2 and not result.stdout
    assert 'private-name' not in result.stderr and 'Traceback' not in result.stderr


def test_limits_and_paths(tmp_path):
    path = tmp_path / 'large.csv'
    path.write_bytes(b'List Name,Title,Status\n' + b'a,b,0\n' * 50001)
    assert run(path).returncode == 2
    path.write_bytes(b'List Name,Title,Status\na,b,0\n' + b'\n' * (8 * 1024 * 1024))
    assert run(path).returncode == 2
    assert run(tmp_path).returncode == 2
    path.unlink()
    assert run(path).returncode == 2
    if os.name == 'posix':
        os.mkfifo(path)
        assert run(path).returncode == 2
        path.unlink()
        target = tmp_path / 'target.csv'
        target.write_bytes(b'List Name,Title,Status\na,b,0\n')
        path.symlink_to(target)
        assert run(path).returncode == 2

"""Hands must refuse redirected control and incoming directories, not just linked files."""
from datetime import datetime, timezone
import os
import stat
from types import SimpleNamespace
import pytest
from ruby.hands import authority, queue


@pytest.mark.parametrize('real_dir', [authority._real_dir, queue._real_dir])
def test_directory_reparse_attribute_refused(real_dir):
    entry = SimpleNamespace(st_mode=stat.S_IFDIR | 0o700, st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
    assert not real_dir(SimpleNamespace(lstat=lambda: entry))


def test_redirected_control_and_incoming(tmp_path):
    def redirect(link):
        if os.name == 'nt':
            from test_win_nofollow import _junction
            _junction(target, link)
        else:
            link.symlink_to(target, target_is_directory=True)

    target = tmp_path / 'elsewhere'
    target.mkdir()
    control = tmp_path / 'control'
    redirect(control)
    assert authority.hold_state(control, datetime.now(timezone.utc)) == (True, 'control_unavailable')
    root = tmp_path / 'queue'
    queue.ensure(root)
    (root / 'incoming').rmdir()
    redirect(root / 'incoming')
    sentinel = target / 'untouched.json'
    sentinel.write_bytes(b'{}')
    with pytest.raises(queue.QueueUnavailable):
        queue.claim(root)
    with pytest.raises(queue.QueueUnavailable):
        queue.ensure(root)
    assert sentinel.read_bytes() == b'{}'
    assert not list((root / 'processing').iterdir())

"""Reproduce overlapping provider confirmations and cross-source rating corrections."""
from datetime import timedelta
import os
from pathlib import Path
import subprocess
import sys

import pytest

from ruby import learn, output_feedback, provider_setup, store
from ruby.collectors import config
from test_integrations import MAIL, TASK, preview, profile, run
from test_native_dispatch import T0, deliver, offer, take, w


def test_later_rating_wins_even_with_identical_second(w):
    oid = offer(w)
    deliver(w, oid)
    take(w)
    t = T0 + timedelta(minutes=10)
    store.set_feedback(w.conn, oid, 'useful', t, source='reply')
    original = w.conn.execute('SELECT id FROM feedback WHERE offer_id=?', (oid,)).fetchone()[0]
    def rating():
        ctx = output_feedback._context(w.conn, w.data)
        return output_feedback._item(ctx, w.conn.execute(output_feedback.INDEX).fetchone())['rating']
    for micros in (950000, 950000, 999999, 999999):
        at = t + timedelta(microseconds=micros)
        store.set_feedback(w.conn, oid, 'not_useful', at, source='native_owner')
        assert rating()=='not_useful'
        store.set_feedback(w.conn, oid, 'useful', at, source='reply')
        assert rating()=='useful'
        assert w.conn.execute(f'SELECT {learn.RATING_SQL} FROM offers o WHERE id=?',(oid,)).fetchone()[0]=='useful'
        assert w.conn.execute("SELECT id FROM feedback WHERE source='reply'").fetchone()[0]==original
        assert w.conn.execute('SELECT count(*) FROM feedback').fetchone()[0]==2


def test_overlapping_confirmations_cannot_revive_gmail(profile, capsys, monkeypatch):
    assert run(*MAIL, '--confirm', preview(capsys, *MAIL)) == 0
    tasks = preview(capsys, *TASK)
    off = ('disable','gmail')
    disable = preview(capsys, *off)
    write = provider_setup._write_bytes
    # While disabling, a second process tries a still-valid preview. Windows
    # refuses contention; POSIX waits for the first writer, then rejects stale state.
    children = []
    def overlap(*args):
        child = subprocess.Popen([sys.executable, '-B', '-m', 'ruby.integrations', *TASK, '--confirm', tasks],
                                 cwd=Path(__file__).resolve().parents[1], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        children.append(child)
        if os.name == 'nt':
            child.wait(timeout=20)
        write(*args)
    monkeypatch.setattr(provider_setup, '_write_bytes', overlap)
    assert run(*off, '--confirm', disable) == 0
    child, = children
    stdout,stderr = child.communicate(timeout=20)
    assert child.returncode==2 and not stderr, (stdout,stderr)
    cfg=config.load(profile)
    assert not config.enabled(cfg, 'mail') and not config.enabled(cfg, 'todoist')
    monkeypatch.setattr(provider_setup, '_write_bytes', write)
    assert run(*TASK, '--confirm', preview(capsys,*TASK)) == 0
    assert not config.enabled(config.load(profile), 'mail')

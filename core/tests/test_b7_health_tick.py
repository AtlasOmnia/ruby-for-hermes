from datetime import timedelta
from contextlib import closing

from ruby import store, tick
from test_b7_detect import NOW, ITEM, feed, setup


def test_loss_and_recovery(data_dir):
    setup(data_dir)
    s = feed()
    tick.run(now=NOW, practice_feed=s)
    def unavailable():
        raise OSError("do not leak booking ABC999")
    s.read = unavailable
    tick.run(now=NOW+timedelta(minutes=30), practice_feed=s)
    assert s.result is None and s.health.warning
    assert s.health.last_verified == int(NOW.timestamp())
    assert "ABC999" not in repr(s.health)
    tick.run(now=NOW+timedelta(hours=1), practice_feed=s)
    assert not s.health.warning and s.health.status == "lost"
    s.read = lambda: (ITEM,)
    s.verified_at = int(NOW.timestamp())
    tick.run(now=NOW+timedelta(minutes=90), practice_feed=s)
    assert s.result is None and s.health.status == "lost"
    s.verified_at = int((NOW+timedelta(hours=2)).timestamp())
    tick.run(now=NOW+timedelta(hours=2), practice_feed=s)
    assert s.health.status == "ok" and s.result.due == 1


def test_explicit_revocation_never_calls_reader_again(data_dir):
    setup(data_dir)
    s = feed()
    tick.run(now=NOW, practice_feed=s)
    s.revoke = True
    s.consent = lambda: False
    calls = []
    s.read = lambda: calls.append(1)
    tick.run(now=NOW+timedelta(minutes=30), practice_feed=s)
    assert s.health.status == "revoked"
    s.revoke = False
    s.consent = lambda: True
    tick.run(now=NOW+timedelta(hours=1), practice_feed=s)
    assert not calls and s.result is None
    with closing(store.open_store(data_dir)) as db:
        assert not db.execute("SELECT 1 FROM responsibilities WHERE evidence IS NOT NULL").fetchone()

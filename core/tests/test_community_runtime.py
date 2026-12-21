"""Beta 11 through synthetic tick and real PreviewCycle, without personal advice."""
from dataclasses import replace

from test_preview_cycle import G, STAY, db, fire, install


def test_renewal_without_price_does_not_claim_a_difference(db):
    sample = install(db, 'subscription')
    grant = replace(G, sources=('billing',))
    fact = dict(sample['facts'][0], cents=None, previous=100, evidence=['active','renewal','increase'])
    row = replace(STAY, fact=fact, hotels=())
    item, = fire(db, [row], grant=grant).result['ready']
    assert item['routine'] and item['cents'] is None
    assert item['evidence'] == ['active', 'renewal']
    assert 'Verified difference' not in item['preparation']
    assert not fire(db, [row], grant=grant, step=1).result['ready']
    assert db.execute('SELECT status FROM responsibilities').fetchall() == [('watching',)]

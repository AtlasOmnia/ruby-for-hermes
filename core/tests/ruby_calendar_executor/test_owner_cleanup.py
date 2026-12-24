"""Owner cleanup's extra choice never relaxes proof of ownership or automatic-run caps."""
from ruby.calendar import setup, journal, protocol as p
from .calendar_fakes import NOW, RUBY_CAL, bid, create_block, request


def test_uncertain_create_is_listed_then_removed_only_after_second_choice(env):
    assert env.process(request(p.CREATE, [create_block(1)]), NOW)['status'] == 'executed'
    env.conn.execute("UPDATE blocks SET etag=NULL")
    env.conn.execute("UPDATE actions SET status='interrupted' WHERE action_type=?", (p.CREATE,))
    env.conn.commit()
    assert setup.cleanup_preview(env.conn, env.ctx)['changed'] == [bid(1)]
    assert setup.remove_all(env.conn, env.ctx, now=NOW)['refused'] == 1
    assert setup.remove_all(env.conn, env.ctx, now=NOW, include_changed=True)['removed'] == 1


def test_final_read_and_google_conditional_delete_refuse_a_racing_edit(env):
    assert env.process(request(p.CREATE, [create_block(1)]), NOW)['status'] == 'executed'
    row = journal.get_block(env.conn, bid(1))
    def edit(op, kw):
        if op == 'delete':
            env.svc.external_edit(RUBY_CAL, row['event_id'], summary='Owner changed this during cleanup')
    env.svc.hooks.append(edit)
    result = setup.remove_all(env.conn, env.ctx, now=NOW)
    assert result == {'removed': 0, 'refused': 0, 'unconfirmed': 1}
    assert row['event_id'] in env.svc.live()
    assert journal.get_block(env.conn, bid(1))['state'] == 'active'


def test_stale_review_and_missing_creation_journal_never_delete(env):
    assert env.process(request(p.CREATE, [create_block(1)]), NOW)['status'] == 'executed'
    view = setup.cleanup_preview(env.conn, env.ctx)
    row = journal.get_block(env.conn, bid(1))
    env.svc.external_edit(RUBY_CAL, row['event_id'], summary='Owner edit')
    import pytest
    with pytest.raises(ValueError, match='cleanup_changed_review_again'):
        setup.remove_all(env.conn, env.ctx, now=NOW, include_changed=True, expected=view['revision'])
    env.conn.execute("UPDATE blocks SET created_request='unrecorded-create'")
    env.conn.commit()
    assert setup.remove_all(env.conn, env.ctx, now=NOW, include_changed=True)['refused'] == 1
    assert row['event_id'] in env.svc.live()


def test_unconfirmed_delete_reconciles_absence_after_restart_without_a_second_delete(env):
    assert env.process(request(p.CREATE, [create_block(1)]), NOW)['status'] == 'executed'
    # cleanup preview, final pre-write GET, then the separate readback fails.
    env.svc.fail[('get', env.svc.op_counts['get'] + 3)] = 503
    assert setup.remove_all(env.conn, env.ctx, now=NOW)['unconfirmed'] == 1
    deletes = len([op for op, _ in env.svc.writes() if op == 'delete'])
    assert not env.svc.live()
    assert setup.remove_all(env.conn, env.ctx, now=NOW)['unconfirmed'] == 0
    assert len([op for op, _ in env.svc.writes() if op == 'delete']) == deletes
    assert journal.get_block(env.conn, bid(1))['state'] == 'removed'

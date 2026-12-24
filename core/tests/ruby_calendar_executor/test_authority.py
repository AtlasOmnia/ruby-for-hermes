"""v0.2.0 Phase 1: the executor is the authority (grants, HOLD, STOP, standing policy, taint ceiling).

Driven through ``apply.process`` (the per-request dispatch boundary) with the fake Calendar service; grants are
written exactly as the agent-free issuer would write them (tests/fakes.py computes the shared hash independently).
"""
import json
import os
import threading
from datetime import timedelta

import pytest

from ruby.calendar import apply, journal
from ruby.calendar import protocol as p
from .calendar_fakes import (HOME_CHAT, HOME_USER, NOW, RUBY_CAL, SOURCE, bid, contract_params_sha256, create_block,
                   grant_doc, grant_for, request, t, write_grant)


def _create(env, n=1, *, start_h=1, now=NOW):
    resp = env.process(request(p.CREATE, [create_block(n, start_h=start_h)], now=now), now)
    assert resp["status"] == "executed", resp
    return resp


def _grants(env, area=""):
    directory = env.qroot / "grants" / area if area else env.qroot / "grants"
    return sorted(x.name for x in directory.glob("*.json")) if directory.is_dir() else []


# --- the shared canonical hash -------------------------------------------------------------------------------------

def test_params_sha256_is_the_exact_shared_contract():
    from ruby.calendar import authority

    params = {"calendar_id": RUBY_CAL, "blocks": [create_block(1)]}
    reordered = {"blocks": [dict(reversed(list(create_block(1).items())))], "calendar_id": RUBY_CAL}
    assert authority.params_sha256(params) == contract_params_sha256(params)
    assert authority.params_sha256(reordered) == authority.params_sha256(params)  # key order never matters
    non_ascii = {"x": "caf\u00e9 \u2713"}
    assert authority.params_sha256(non_ascii) == contract_params_sha256(non_ascii)  # ensure_ascii=False, UTF-8
    assert authority.params_sha256({"x": 1}) != authority.params_sha256({"x": 1.0})
    with pytest.raises(ValueError):
        authority.params_sha256({"x": float("nan")})  # allow_nan=False


# --- level is ignored; a grant (or the one standing policy) is required -------------------------------------------

def test_no_grant_refused_and_nothing_written(env):
    resp = env.process(request(p.CREATE, [create_block(1)]), NOW, grant=False)
    assert (resp["status"], resp["code"], resp["undo_token"]) == ("refused", "no_grant", None)
    assert env.svc.calls == []


def test_forged_level_act_without_grant_refused(env):
    for action, blocks in ((p.CREATE, [create_block(1)]),):
        resp = env.process(request(action, blocks, level="act"), NOW, grant=False)
        assert (resp["status"], resp["code"]) == ("refused", "no_grant")
    _create(env, 2)
    for action, block in ((p.MOVE, {"block_id": bid(2), "start": t(3), "end": t(3, 30)}),
                          (p.REMOVE, {"block_id": bid(2)}), (p.MARK_DONE, {"block_id": bid(2)})):
        resp = env.process(request(action, [block], level="act", taint="none", evidence_sources=[]), NOW,
                           grant=False)
        assert (resp["status"], resp["code"]) == ("refused", "no_grant"), action
    assert [op for op, _ in env.svc.writes()] == ["insert"]


def test_level_value_does_not_matter_when_grant_is_valid(env):
    assert env.process(request(p.CREATE, [create_block(1)], level="ask"), NOW)["status"] == "executed"
    assert env.process(request(p.CREATE, [create_block(2, start_h=3)], level="act"), NOW)["status"] == "executed"


def test_grant_is_consumed_by_atomic_move_to_used(env):
    doc = request(p.CREATE, [create_block(1)])
    path = grant_for(env.qroot, doc)
    assert env.process(doc, NOW, grant=False)["status"] == "executed"
    assert not path.exists() and _grants(env, "used") == [path.name]
    row = env.conn.execute("SELECT * FROM grants WHERE grant_id=?", (path.stem,)).fetchone()
    assert row["request_id"] == doc["request_id"]
    assert env.conn.execute("SELECT auth FROM actions WHERE request_id=?", (doc["request_id"],)).fetchone()[0] \
        == "grant"


# --- expiry / ttl / clock ------------------------------------------------------------------------------------------

def test_expired_grant_refused(env):
    doc = request(p.CREATE, [create_block(1)])
    grant_for(env.qroot, doc, issued=NOW - timedelta(hours=1), ttl=timedelta(minutes=59))
    resp = env.process(doc, NOW, grant=False)
    assert (resp["status"], resp["code"]) == ("refused", "grant:expired")
    doc = request(p.CREATE, [create_block(2)])
    grant_for(env.qroot, doc, issued=NOW - timedelta(hours=1), ttl=timedelta(hours=1))  # expires exactly now
    assert env.process(doc, NOW, grant=False)["code"] == "grant:expired"
    assert env.svc.calls == []


def test_grant_issued_in_future_refused(env):
    doc = request(p.CREATE, [create_block(1)])
    grant_for(env.qroot, doc, issued=NOW + timedelta(minutes=6))
    assert env.process(doc, NOW, grant=False)["code"] == "grant:not_yet"


@pytest.mark.parametrize("issued_h,expires_h,ok", [
    (0, 2, True),            # 09:00 -> 11:00, 2 h
    (0, 2.01, True),         # plan grant: past 2 h but before local midnight
    (0, 14.99, True),        # 09:00 -> 23:59 local, end of day
    (0, 15.01, False),       # past local midnight and > 2 h
    (14, 15.5, True),        # 23:00 -> 00:30 next day: within 2 h
    (14, 16.5, False),       # 23:00 -> 01:30: > 2 h and past midnight
    (0, 0, False),           # expires == issued
    (0, -0.5, False),        # expires before issued
])
def test_grant_ttl_bounds(env, issued_h, expires_h, ok):
    issued = NOW + timedelta(hours=issued_h)
    doc = request(p.CREATE, [create_block(1, start_h=issued_h + 1)], now=issued)
    grant_for(env.qroot, doc, issued=issued, expires=NOW + timedelta(hours=expires_h))
    resp = env.process(doc, issued, grant=False)
    if ok:
        assert resp["status"] == "executed", resp
    else:
        assert (resp["status"], resp["code"]) == ("refused", "grant:ttl"), resp


# --- mismatch ------------------------------------------------------------------------------------------------------

def test_params_mismatch_refused(env):
    doc = request(p.CREATE, [create_block(1)])
    other = json.loads(json.dumps(doc["params"]))
    other["blocks"][0]["end"] = t(1, 31)  # one minute different
    grant_for(env.qroot, doc, params=other)
    resp = env.process(doc, NOW, grant=False)
    assert (resp["status"], resp["code"]) == ("refused", "grant:params_mismatch")
    assert env.svc.calls == []


def test_action_mismatch_refused(env):
    _create(env)
    doc = request(p.REMOVE, [{"block_id": bid(1)}])
    grant_for(env.qroot, doc, action_type=p.MARK_DONE)
    assert env.process(doc, NOW, grant=False)["code"] == "grant:action_mismatch"
    assert [op for op, _ in env.svc.writes()] == ["insert"]


def test_grant_for_other_request_is_no_grant(env):
    doc = request(p.CREATE, [create_block(1)])
    other = request(p.CREATE, [create_block(1)])
    grant_for(env.qroot, other)  # same params, different request id
    assert env.process(doc, NOW, grant=False)["code"] == "no_grant"


@pytest.mark.parametrize("source,code", [
    ({"chat_id": HOME_CHAT, "message_id": 1, "user_id": 7}, "grant:source"),           # other user
    ({"chat_id": -100123, "message_id": 1, "user_id": HOME_USER}, "grant:source"),     # other chat
    ({"chat_id": HOME_CHAT, "message_id": 0, "user_id": HOME_USER}, "grant:malformed"),
    ({"chat_id": HOME_CHAT, "message_id": True, "user_id": HOME_USER}, "grant:malformed"),
    ({"chat_id": HOME_CHAT, "message_id": 1.5, "user_id": HOME_USER}, "grant:malformed"),
    ({"chat_id": True, "message_id": 1, "user_id": HOME_USER}, "grant:malformed"),
    ({"chat_id": HOME_CHAT, "message_id": 1}, "grant:malformed"),
    ({"chat_id": HOME_CHAT, "message_id": 1, "user_id": HOME_USER, "bot": True}, "grant:malformed"),
    ({"chat_id": " 424242", "message_id": 1, "user_id": HOME_USER}, "grant:malformed"),
])
def test_grant_source_must_be_the_configured_home_identity(env, source, code):
    doc = request(p.CREATE, [create_block(1)])
    grant_for(env.qroot, doc, source=source)
    assert env.process(doc, NOW, grant=False)["code"] == code
    assert env.svc.calls == []


def test_grant_source_ids_may_be_decimal_strings(env):
    doc = request(p.CREATE, [create_block(1)])
    grant_for(env.qroot, doc, source={"chat_id": str(HOME_CHAT), "message_id": "55", "user_id": str(HOME_USER)})
    assert env.process(doc, NOW, grant=False)["status"] == "executed"


@pytest.mark.parametrize("mutate", [
    lambda g: g.pop("source"),
    lambda g: g.update(extra="x"),
    lambda g: g.update(params_sha256=g["params_sha256"].upper()),
    lambda g: g.update(params_sha256=g["params_sha256"][:-1]),
    lambda g: g.update(issued_at="yesterday"),
    lambda g: g.update(expires_at="2026-12-01T12:00:00"),  # naive
    lambda g: g.update(grant_id="../../x"),
    lambda g: g.update(action_type=["calendar.block.create"]),
])
def test_malformed_grant_fails_closed(env, mutate):
    doc = request(p.CREATE, [create_block(1)])
    grant = grant_doc(doc, grant_id="grant-malformed-01")
    mutate(grant)
    write_grant(env.qroot, grant, name="grant-malformed-01")
    resp = env.process(doc, NOW, grant=False)
    assert (resp["status"], resp["code"]) == ("refused", "grant:malformed"), resp
    assert env.svc.calls == []


def test_grant_filename_must_equal_grant_id(env):
    doc = request(p.CREATE, [create_block(1)])
    write_grant(env.qroot, grant_doc(doc, grant_id="grant-aaaaaaaa"), name="grant-bbbbbbbb")
    assert env.process(doc, NOW, grant=False)["code"] == "grant:malformed"


def test_unparseable_grant_is_never_used(env):
    doc = request(p.CREATE, [create_block(1)])
    write_grant(env.qroot, None, name="grant-garbage-01", raw=b"{not json")
    write_grant(env.qroot, None, name="grant-garbage-02", raw=b"\xff\xfe")
    assert env.process(doc, NOW, grant=False)["code"] == "no_grant"


# --- unsafe files ----------------------------------------------------------------------------------------------

def test_group_or_world_readable_grant_refused(env):
    doc = request(p.CREATE, [create_block(1)])
    write_grant(env.qroot, grant_doc(doc), mode=0o644)
    assert env.process(doc, NOW, grant=False)["code"] == "grant:unsafe_file"


def test_hard_linked_grant_refused(env, tmp_path):
    doc = request(p.CREATE, [create_block(1)])
    path = grant_for(env.qroot, doc)
    os.link(path, tmp_path / "copy.json")
    assert env.process(doc, NOW, grant=False)["code"] == "grant:unsafe_file"


def test_symlinked_grant_never_used(env, tmp_path):
    doc = request(p.CREATE, [create_block(1)])
    target = tmp_path / "elsewhere"
    target.mkdir()
    real = write_grant(target, grant_doc(doc, grant_id="grant-symlink-01"))
    (env.qroot / "grants").mkdir(mode=0o700, exist_ok=True)
    os.symlink(real, env.qroot / "grants" / "grant-symlink-01.json")
    assert env.process(doc, NOW, grant=False)["code"] == "no_grant"
    assert env.svc.calls == []


def test_symlinked_or_shared_grants_dir_refused(env, tmp_path):
    doc = request(p.CREATE, [create_block(1)])
    outside = tmp_path / "outside"
    outside.mkdir()
    write_grant(outside, grant_doc(doc))
    if (env.qroot / "grants").is_dir():
        os.rmdir(env.qroot / "grants")
    os.symlink(outside / "grants", env.qroot / "grants")
    assert env.process(doc, NOW, grant=False)["code"] == "grant:unsafe_dir"
    os.unlink(env.qroot / "grants")
    doc2 = request(p.CREATE, [create_block(2)])
    grant_for(env.qroot, doc2)
    os.chmod(env.qroot / "grants", 0o777)
    try:
        assert env.process(doc2, NOW, grant=False)["code"] == "grant:unsafe_dir"
    finally:
        os.chmod(env.qroot / "grants", 0o700)
    assert env.svc.calls == []


# --- duplicate / reuse / concurrency -----------------------------------------------------------------------------

def test_duplicate_grants_for_one_request_refused(env):
    doc = request(p.CREATE, [create_block(1)])
    grant_for(env.qroot, doc)
    grant_for(env.qroot, doc)
    resp = env.process(doc, NOW, grant=False)
    assert (resp["status"], resp["code"]) == ("refused", "grant:duplicate")
    assert env.svc.calls == []


def test_restored_grant_file_is_a_replay(env):
    from ruby.calendar import authority

    doc = request(p.CREATE, [create_block(1)])
    path = grant_for(env.qroot, doc)
    content = path.read_bytes()
    assert env.process(doc, NOW, grant=False)["status"] == "executed"
    # Put the consumed grant back (same grant_id) and drop the used/ copy: the journal still fences it.
    os.unlink(env.qroot / "grants" / "used" / path.name)
    write_grant(env.qroot, None, name=path.stem, raw=content)
    check = authority.find_grant(env.authority, env.conn, doc, NOW)
    assert check.code == "grant:reused"
    # With the used/ copy present but no journal row (a second executor journal), the file fence holds.
    other = journal.open_journal(env.data.parent / "other-data")
    try:
        os.link(path, env.qroot / "grants" / "used" / path.name)
        os.unlink(path)
        write_grant(env.qroot, None, name=path.stem, raw=content)
        assert authority.find_grant(env.authority, other, doc, NOW).code == "grant:reused"
    finally:
        other.close()


def test_reprocessing_same_request_never_reuses_consent(env):
    doc = request(p.CREATE, [create_block(1)])
    first = env.process(doc, NOW)
    grant_for(env.qroot, doc)  # a second (fresh) grant for the same request id
    assert env.process(doc, NOW + timedelta(minutes=1), grant=False) == first
    assert [op for op, _ in env.svc.writes()] == ["insert"]


def test_concurrent_consumption_exactly_one_wins(env):
    from ruby.calendar import authority

    doc = request(p.CREATE, [create_block(1)])
    grant_for(env.qroot, doc)
    racers = 8
    barrier = threading.Barrier(racers)
    found = [None] * racers
    results = [None] * racers
    errors = []

    def racer(i):
        # independent executor journals (sqlite connections are per thread): only the file fence can arbitrate
        conn = journal.open_journal(env.data.parent / f"racer-{i}")
        try:
            found[i] = authority.find_grant(env.authority, conn, doc, NOW)
            barrier.wait()
            results[i] = authority.consume_grant(env.authority, conn, found[i], NOW)
        except Exception as exc:  # surfaced below; never swallowed
            errors.append(repr(exc))
            barrier.abort()
        finally:
            conn.close()

    threads = [threading.Thread(target=racer, args=(i,)) for i in range(racers)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert errors == []
    assert all(f.code == "ok" for f in found)
    assert results.count("ok") == 1, results
    assert all(r in ("ok", "grant:reused") for r in results), results


def test_grant_swapped_after_validation_is_refused(env):
    from ruby.calendar import authority

    doc = request(p.CREATE, [create_block(1)])
    path = grant_for(env.qroot, doc)
    found = authority.find_grant(env.authority, env.conn, doc, NOW)
    assert found.code == "ok"
    forged = grant_doc(doc, grant_id=path.stem, ttl=timedelta(hours=2))
    swap = env.qroot / "grants" / ".swap.tmp"
    swap.write_text(json.dumps(forged))
    os.chmod(swap, 0o600)
    os.replace(swap, path)  # new inode under the same name between validation and consumption
    assert authority.consume_grant(env.authority, env.conn, found, NOW) == "grant:swapped"


# --- HOLD ----------------------------------------------------------------------------------------------------------

def test_hold_refuses_before_validation_and_keeps_grant(env):
    doc = request(p.CREATE, [create_block(1)])
    path = grant_for(env.qroot, doc)
    env.hold.write_text("{}")
    resp = env.process(doc, NOW, grant=False)
    assert (resp["status"], resp["code"]) == ("refused", "held")
    assert env.svc.calls == [] and path.exists()
    malformed = env.process({"request_id": "junk-0001", "action_type": "calendar.block.create"}, NOW, grant=False)
    assert malformed["code"] == "held"


def test_held_request_does_not_revive_after_resume(env):
    doc = request(p.CREATE, [create_block(1)])
    env.hold.write_text("")
    assert env.process(doc, NOW)["code"] == "held"
    env.hold.unlink()
    assert env.process(doc, NOW + timedelta(minutes=5))["code"] == "held"
    assert env.svc.calls == []


def test_hold_state_unknown_is_held(env):
    import shutil

    shutil.rmtree(env.ruby_ws)  # HOLD's directory is gone: state unknown -> held
    assert env.authority.hold_active() is True
    assert env.process(request(p.CREATE, [create_block(1)]), NOW)["code"] == "held"


def test_hold_symlink_or_directory_counts_as_hold(env, tmp_path):
    os.symlink(tmp_path / "nowhere", env.hold)
    assert env.authority.hold_active() is True
    os.unlink(env.hold)
    env.hold.mkdir()
    assert env.authority.hold_active() is True


def test_hold_appearing_during_preflight_read_blocks_the_write(env):
    _create(env)
    env.svc.read_hooks.append(lambda op, kw: env.hold.write_text(""))
    doc = request(p.MOVE, [{"block_id": bid(1), "start": t(3), "end": t(3, 30)}])
    path = grant_for(env.qroot, doc)
    resp = env.process(doc, NOW, grant=False)
    assert (resp["status"], resp["code"], resp["undo_token"]) == ("refused", "held", None)
    assert [op for op, _ in env.svc.writes()] == ["insert"]
    assert path.exists()  # consent not burned by a refusal that happened before consumption


def test_hold_appearing_mid_batch_stops_and_rolls_back(env):
    calls = []

    def hook(op, kw):
        calls.append(op)
        if op == "insert":
            env.hold.write_text("")

    env.svc.hooks.append(hook)
    resp = env.process(request(p.CREATE, [create_block(1), create_block(2, start_h=3)]), NOW)
    assert (resp["status"], resp["code"], resp["undo_token"]) == ("refused", "held", None)
    assert calls == ["insert", "delete"]  # 2nd insert never attempted; 1st rolled back (own write)
    assert env.svc.live() == {}
    assert journal.budget_used(env.conn, p.CREATE, NOW - timedelta(days=1)) == 0


def test_hold_recheck_is_immediately_before_each_external_write(env, monkeypatch):
    _create(env)
    seen = []
    real = env.authority.hold_active

    def spy():
        seen.append(("hold", len(env.svc.writes())))
        return real()

    monkeypatch.setattr(env.authority, "hold_active", spy)
    env.svc.hooks.append(lambda op, kw: seen.append((op, len(env.svc.writes()))))
    env.process(request(p.MOVE, [{"block_id": bid(1), "start": t(3), "end": t(3, 30)}]), NOW)
    # the last HOLD check before the patch happens after every read and with no write in between
    idx = [i for i, s in enumerate(seen) if s[0] == "patch"][0]
    assert seen[idx - 1][0] == "hold"


def test_undo_allowed_during_hold(env):
    resp = _create(env)
    env.hold.write_text("")
    out = apply.undo(env.conn, env.ctx, resp["undo_token"], rid="cli-undo-hold1", now=NOW + timedelta(minutes=1))
    assert out["status"] == "undone"
    assert env.process(request(p.CREATE, [create_block(2, start_h=3)]), NOW)["code"] == "held"
    assert [op for op, _ in env.svc.writes()] == ["insert", "delete"]


def test_queued_undo_allowed_during_hold_but_bounded_to_real_records(env):
    resp = _create(env)
    env.hold.write_text("")
    assert env.process(p.build_undo("Q" * 32, request_id="undo-hold-bad", now=NOW), NOW)["code"] == "undo_unknown"
    out = env.process(p.build_undo(resp["undo_token"], request_id="undo-hold-ok1", now=NOW), NOW)
    assert out["status"] == "undone"
    again = env.process(p.build_undo(resp["undo_token"], request_id="undo-hold-ok2", now=NOW), NOW)
    assert again["code"] == "undo_done"
    assert [op for op, _ in env.svc.writes()] == ["insert", "delete"]


# --- STOP --------------------------------------------------------------------------------------------------------

def test_stop_fences_requests_and_grants_created_before_it(env):
    before = request(p.CREATE, [create_block(1)], now=NOW - timedelta(minutes=10))
    grant_for(env.qroot, before, issued=NOW - timedelta(minutes=10))
    env.stop.write_text("")
    resp = env.process(before, NOW, grant=False)
    assert (resp["status"], resp["code"]) == ("refused", "stopped")
    # A request created after STOP but carrying an old grant is refused too.
    later = NOW + timedelta(minutes=30)
    doc = request(p.CREATE, [create_block(2)], now=later)
    grant_for(env.qroot, doc, issued=NOW - timedelta(minutes=1))
    assert env.process(doc, later, grant=False)["code"] == "grant:stopped"
    # Fresh request + fresh grant after the STOP epoch work again (resume lifted HOLD; STOP marker persists).
    fresh = request(p.CREATE, [create_block(3)], now=later)
    assert env.process(fresh, later)["status"] == "executed"
    assert env.svc.writes() and len(env.svc.writes()) == 1


def test_undo_is_not_fenced_by_stop(env):
    resp = _create(env)
    env.stop.write_text("")
    out = env.process(p.build_undo(resp["undo_token"], request_id="undo-stop-ok1", now=NOW), NOW)
    assert out["status"] == "undone"


def test_new_stop_marker_moves_the_fence(env):
    env.stop.write_text("1")
    epoch, new = env.authority.observe_stop(env.conn, NOW)
    assert (epoch, new) == (NOW, True)
    assert env.authority.observe_stop(env.conn, NOW + timedelta(minutes=1)) == (NOW, False)  # once per marker
    t1 = NOW + timedelta(minutes=10)
    assert env.process(request(p.CREATE, [create_block(1)], now=t1), t1)["status"] == "executed"
    env.stop.unlink()
    env.stop.write_text("22")
    t2 = NOW + timedelta(minutes=20)
    old = request(p.CREATE, [create_block(2)], now=NOW + timedelta(minutes=15))
    assert env.process(old, t2, issued=NOW + timedelta(minutes=15))["code"] == "stopped"


# --- missing authority fails closed -------------------------------------------------------------------------------

def test_context_without_authority_refuses_writes_but_allows_undo(env):
    resp = _create(env)
    bare = apply.Context(adapter=env.ctx.adapter, calendar_id=RUBY_CAL, resolver=env.resolver)
    doc = request(p.CREATE, [create_block(2, start_h=3)])
    grant_for(env.qroot, doc)
    out = apply.process(env.conn, bare, doc, now=NOW)
    assert (out["status"], out["code"]) == ("refused", "no_authority")
    undo = apply.process(env.conn, bare, p.build_undo(resp["undo_token"], request_id="undo-bare-01", now=NOW),
                         now=NOW)
    assert undo["status"] == "undone"


# --- standing policy: same-day Ruby-owned move on no reply --------------------------------------------------------

CLEAN = {"taint": "none", "evidence_sources": ["calendar", "todoist"]}


def _policy_move(env, block_id, start, end, *, now=NOW, **kw):
    fields = {**CLEAN, **kw}
    return env.process(request(p.MOVE, [{"block_id": block_id, "start": start, "end": end}], now=now, **fields),
                       now, grant=False)


def test_policy_disabled_by_default(env):
    _create(env)
    assert _policy_move(env, bid(1), t(3), t(3, 30))["code"] == "no_grant"


def test_policy_allows_same_day_move_of_ruby_block(penv):
    _create(penv)
    resp = _policy_move(penv, bid(1), t(3), t(3, 30))
    assert resp["status"] == "executed" and resp["undo_token"]
    assert penv.conn.execute("SELECT auth FROM actions WHERE request_id=?",
                             (resp["request_id"],)).fetchone()[0] == "policy"


@pytest.mark.parametrize("start,end", [
    (t(15), t(15, 30)),          # 00:00-00:30 tomorrow
    (t(14, 45), t(15, 15)),      # 23:45 -> 00:15: end crosses local midnight
    (t(24 + 1), t(24 + 1, 30)),  # tomorrow
])
def test_policy_refuses_cross_day_moves(penv, start, end):
    _create(penv)
    assert _policy_move(penv, bid(1), start, end)["code"] == "no_grant"
    assert [op for op, _ in penv.svc.writes()] == ["insert"]


def test_policy_refuses_block_not_on_today(penv):
    _create(penv, start_h=24 + 2)  # block lives tomorrow
    assert _policy_move(penv, bid(1), t(24 + 3), t(24 + 3, 30))["code"] == "no_grant"


def test_policy_uses_immutable_original_day(penv):
    _create(penv, start_h=16)  # NOW 09:00 + 16 h = 01:00 tomorrow (local)
    # A granted move puts it onto today; the standing policy must still not move it (origin day is tomorrow).
    moved = penv.process(request(p.MOVE, [{"block_id": bid(1), "start": t(4), "end": t(4, 30)}]), NOW)
    assert moved["status"] == "executed"
    assert _policy_move(penv, bid(1), t(5), t(5, 30))["code"] == "no_grant"


def test_origin_day_survives_later_registry_updates(penv):
    _create(penv)  # today 10:00
    assert penv.process(request(p.MOVE, [{"block_id": bid(1), "start": t(2), "end": t(2, 30)}]), NOW)["ok"]
    removed = penv.process(request(p.REMOVE, [{"block_id": bid(1)}]), NOW)
    assert apply.undo(penv.conn, penv.ctx, removed["undo_token"], rid="cli-undo-orig1", now=NOW)["ok"]
    assert journal.get_block(penv.conn, bid(1))["origin_day"] == "2026-12-01"
    assert _policy_move(penv, bid(1), t(4), t(4, 30))["status"] == "executed"


def test_policy_refuses_block_currently_on_another_day(penv):
    _create(penv)  # today 10:00
    moved = penv.process(request(p.MOVE, [{"block_id": bid(1), "start": t(25), "end": t(25, 30)}]), NOW)
    assert moved["status"] == "executed"  # granted move to tomorrow
    assert _policy_move(penv, bid(1), t(4), t(4, 30))["code"] == "no_grant"  # live start is not today
    assert [op for op, _ in penv.svc.writes()] == ["insert", "patch"]


def test_policy_refuses_unknown_and_foreign_blocks(penv):
    assert _policy_move(penv, bid(9), t(3), t(3, 30))["code"] == "no_grant"
    penv.svc.seed(RUBY_CAL, {"id": "manual1", "summary": "Mine", "start": {"dateTime": t(2)},
                             "end": {"dateTime": t(3)}, "extendedProperties": {"private": {"ruby_block_id": bid(8)}}})
    assert _policy_move(penv, bid(8), t(3), t(3, 30))["code"] == "no_grant"
    assert penv.svc.writes() == []


def test_policy_refuses_live_event_not_ruby_owned_anymore(penv):
    _create(penv)
    eid = journal.get_block(penv.conn, bid(1))["event_id"]
    penv.svc.external_edit(RUBY_CAL, eid, extendedProperties={"private": {}})
    resp = _policy_move(penv, bid(1), t(3), t(3, 30))
    assert resp["status"] == "refused" and resp["code"] in ("no_grant", "never:not_ruby_event")
    assert [op for op, _ in penv.svc.writes()] == ["insert"]


@pytest.mark.parametrize("action,block", [
    (p.CREATE, create_block(5, start_h=3)),
    (p.REMOVE, {"block_id": bid(1)}),
    (p.MARK_DONE, {"block_id": bid(1)}),
])
def test_policy_covers_moves_only(penv, action, block):
    _create(penv)
    resp = penv.process(request(action, [block], **CLEAN), NOW, grant=False)
    assert resp["code"] == "no_grant"


@pytest.mark.parametrize("fields", [
    {"taint": "external", "evidence_sources": ["calendar"]},
    {"taint": "none", "evidence_sources": ["mail"]},
    {"taint": "none", "evidence_sources": ["calendar", "web"]},
    {"taint": "none", "evidence_sources": ["notes"]},
    {"evidence_sources": ["calendar"]},  # taint missing: unknown is tainted
    {},                                  # nothing declared: tainted
])
def test_taint_ceiling_forbids_standing_policy(penv, fields):
    _create(penv)
    resp = penv.process(request(p.MOVE, [{"block_id": bid(1), "start": t(3), "end": t(3, 30)}], **fields), NOW,
                        grant=False)
    assert (resp["status"], resp["code"]) == ("refused", "no_grant")
    assert [op for op, _ in penv.svc.writes()] == ["insert"]


def test_tainted_request_with_exact_grant_is_allowed(penv):
    _create(penv)
    doc = request(p.MOVE, [{"block_id": bid(1), "start": t(3), "end": t(3, 30)}], taint="external",
                  evidence_sources=["mail"], level="act")
    assert penv.process(doc, NOW)["status"] == "executed"


def test_policy_respects_hold_and_stop(penv):
    _create(penv)
    penv.hold.write_text("")
    assert _policy_move(penv, bid(1), t(3), t(3, 30))["code"] == "held"
    penv.hold.unlink()
    penv.stop.write_text("")
    assert _policy_move(penv, bid(1), t(3), t(3, 30), now=NOW - timedelta(minutes=1))["code"] == "stopped"


# --- request schema additions --------------------------------------------------------------------------------------

@pytest.mark.parametrize("fields,code", [
    ({"taint": "maybe"}, "schema:taint"),
    ({"taint": None}, "schema:taint"),
    ({"evidence_sources": "mail"}, "schema:evidence_sources"),
    ({"evidence_sources": ["Mail"]}, "schema:evidence_sources"),
    ({"evidence_sources": ["mail", "mail"]}, "schema:evidence_sources"),
    ({"evidence_sources": ["x"] * 9}, "schema:evidence_sources"),
    ({"evidence_sources": ["a" * 25]}, "schema:evidence_sources"),
])
def test_taint_fields_validated(fields, code):
    doc = request(p.CREATE, [create_block(1)], **fields)
    assert p.validate_request(doc, NOW, RUBY_CAL) == (False, code)


def test_taint_fields_optional_and_closed():
    assert p.validate_request(request(p.CREATE, [create_block(1)], **CLEAN), NOW, RUBY_CAL) == (True, "ok")
    doc = request(p.CREATE, [create_block(1)], **CLEAN)
    doc["grant"] = {"level": "act"}
    assert p.validate_request(doc, NOW, RUBY_CAL) == (False, "schema:keys")
    assert SOURCE["chat_id"] == HOME_CHAT

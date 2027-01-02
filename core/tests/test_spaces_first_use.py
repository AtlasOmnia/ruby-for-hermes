"""Desktop first-use reviews: real bridge, local policy, SQLite and supported pause/lift paths."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timezone
import json
import os
import sqlite3
import sys
import time

import pytest

from ruby import phone
from ruby.spaces import cli, service, storage
from ruby.spaces.contract import Context

MAC = pytest.mark.skipif(sys.platform != "darwin", reason="first creation needs macOS write generations")
OFF = {"ok": True, "enabled": False, "contract": "ruby-spaces/v1"}
BOOKS = {"kind": "describe", "text": "a book list with title and author"}
CREATE = {"kind": "create", "definition": {"schema": "ruby-spaces/v1", "title": "  Books  ",
          "fields": [{"key": "title", "label": "Title", "type": "text"}],
          "widgets": [{"type": "table", "title": "List"}]}}


@pytest.fixture
def data(tmp_path):
    root = tmp_path.resolve() / "profiles/ruby/workspace"
    root.mkdir(parents=True, mode=0o700)
    return root


def no(code):
    return {"ok": False, "code": code}


def call(data, op, *, actor="desktop", caller="owner", session="login", event="approve", review=None, **kw):
    box = dict(actor=actor, caller=caller, session=session, event=event, request={"op": op, **kw})
    if review is not None:
        box["first_review"] = review
    return cli.bridge(data, box)


def propose(data, change=BOOKS):
    got = call(data, "first_preview", change=change, event="proposal")
    assert got["ok"], got
    return {"event": "proposal", **{key: got[key] for key in ("binding", "expires", "change")}}, got["token"]


def operator(data, op):
    return service.handle(Context(data, "operator", "local", "session", "event", lambda: int(time.time())), {"op": op})


@MAC
@pytest.mark.parametrize("change", [BOOKS, CREATE])
def test_first_review_and_creation(data, change):
    assert call(data, "status") == {**OFF, "first_use": True}
    assert not list(data.iterdir())
    assert operator(data, "status") == OFF
    assert call(data, "preview", change=change) == no("disabled")
    review, token = propose(data, change)
    assert review["change"]["kind"] == "create"
    assert not (data / "spaces").exists()
    if change is CREATE:
        assert review["change"]["definition"]["title"] == "Books"
    saved = call(data, "first_confirm", review=review, token=token)
    assert saved == {"ok": True, "id": saved["id"], "rev": 1}
    detail = call(data, "show", id=saved["id"])["space"]
    assert detail["definition"] == review["change"]["definition"] and detail["rows"] == []
    assert call(data, "status") == {**OFF, "enabled": True}
    assert call(data, "first_confirm", review=review, token=token) == no("disabled")
    assert call(data, "status", actor="web") == no("not_enrolled")
    assert os.listdir(data / "spaces") == ["state.sqlite3"]
    with closing(sqlite3.connect(data / "spaces/state.sqlite3")) as db:
        assert db.execute("SELECT enabled, generation, owner FROM store").fetchall() == [(1, 1, None)]
        for table in ("grants", "pending", "receipts", "records"):
            assert not db.execute("SELECT 1 FROM " + table).fetchall()


@MAC
def test_only_exact_owner_review_can_be_used(data, tmp_path, monkeypatch):
    review, token = propose(data)
    assert call(data, "first_confirm", token=token) == no("unknown_token")
    assert call(data, "first_confirm", token=token, review=review, change=CREATE) == no("invalid_request")
    for extra in ({"caller": "other"}, {"session": "new"}, {"review": {**review, "change": CREATE}},
                  {"review": {**review, "expires": review["expires"] + 1}}, {"token": "x" * 43}):
        assert call(data, "first_confirm", **{"token": token, "review": review, **extra}) == no("unknown_token")
    assert call(data, "first_confirm", event="proposal", token=token, review=review) == no("new_event_required")
    other = tmp_path.resolve() / "other/profiles/ruby/workspace"
    other.mkdir(parents=True, mode=0o700)
    assert call(other, "first_confirm", token=token, review=review) == no("unknown_token")
    assert not (other / "spaces").exists()
    monkeypatch.setattr(time, "time", lambda: review["expires"])
    assert call(data, "first_confirm", token=token, review=review) == no("expired")
    assert not (data / "spaces").exists()


@MAC
@pytest.mark.parametrize("lift", ["held", "resume", "expired", "tick"])
def test_pause_with_no_observing_request(data, lift):
    review, token = propose(data)
    now = datetime.now(timezone.utc)
    ends = now if lift in ("expired", "tick") else None
    assert phone.write_phone_hold(data, command="pause", now=now, source={}, expires_at=ends)
    if lift == "resume":
        assert phone.lift_phone_hold(data, now=now) == "lifted"
    if lift == "tick":
        assert phone.expire_hold(data, now)
    if lift == "held":
        assert call(data, "status") == OFF
        assert call(data, "first_preview", change=BOOKS) == no("held")
    assert call(data, "first_confirm", token=token, review=review) == no("held" if lift == "held" else "unknown_token")
    assert not (data / "spaces").exists()
    if lift != "held":
        fresh, key = propose(data)
        assert call(data, "first_confirm", token=key, review=fresh)["ok"]


@MAC
def test_disabled_even_when_another_writer_won(data):
    review, token = propose(data)
    assert operator(data, "enable")["ok"] and operator(data, "disable") == OFF
    db = data / "spaces/state.sqlite3"
    before = db.read_bytes()
    assert call(data, "status") == OFF
    assert call(data, "first_preview", change=BOOKS) == no("disabled")
    assert call(data, "first_confirm", review=review, token=token) == no("disabled")
    assert db.read_bytes() == before


@MAC
def test_one_winner(data):
    reviews = [propose(data, change) for change in (BOOKS, CREATE)]

    def save(item):
        review, token = item
        return call(data, "first_confirm", token=token, review=review)

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(save, reviews))
    winner, = [r for r in results if r["ok"]]
    assert no("disabled") in results
    assert [s["id"] for s in call(data, "list")["spaces"]] == [winner["id"]]


@MAC
def test_commit_failure_does_not_publish_an_enabled_empty_store(data, monkeypatch):
    review, token = propose(data)

    def fail(conn):
        assert not (data / "spaces").exists()
        assert conn.execute("SELECT count(*) FROM spaces").fetchone()[0] == 1
        raise sqlite3.OperationalError("private detail")

    monkeypatch.setattr(storage, "_commit", fail)
    assert call(data, "first_confirm", token=token, review=review) == no("storage_error")
    assert not (data / "spaces").exists() and call(data, "status")["first_use"]


@MAC
@pytest.mark.parametrize("kind", ["empty", "corrupt", "symlink", "chat", "moved", "orphan"])
def test_preexisting_or_foreign_state_is_not_first_use(data, kind, tmp_path):
    folder = data / "spaces"
    if kind == "chat":
        (data / "controls").mkdir(mode=0o700)
        (data / "controls/spaces_chat.json").touch(mode=0o600)
    elif kind == "symlink":
        folder.symlink_to(tmp_path / "missing")
    elif kind == "moved":
        source = tmp_path.resolve() / "old"
        source.mkdir(mode=0o700)
        assert operator(source, "enable")["ok"]
        (source / "spaces").rename(folder)
    else:
        folder.mkdir(mode=0o700)
        if kind in ("orphan", "corrupt"):
            path = folder / (".review-epoch" if kind == "orphan" else "state.sqlite3")
            path.touch(mode=0o600)
            path.write_bytes(b"damaged")
    assert "first_use" not in call(data, "status")
    assert call(data, "first_preview", change=BOOKS) == no("disabled")


@MAC
def test_late_competing_directory_is_never_replaced(data, monkeypatch):
    review, token = propose(data)
    publish = storage._publish

    def compete(folder, target):
        target.mkdir(mode=0o700)  # even an empty directory must defeat publication
        publish(folder, target)

    monkeypatch.setattr(storage, "_publish", compete)
    assert call(data, "first_confirm", token=token, review=review) == no("storage_error")
    assert not list((data / "spaces").iterdir())


@MAC
def test_late_hold_before_publication_drops_the_staged_store(data, monkeypatch):
    review, token = propose(data)
    commit = storage._commit

    def pause(conn):
        commit(conn)
        (data / "HOLD").write_text("pause")

    monkeypatch.setattr(storage, "_commit", pause)
    assert call(data, "first_confirm", token=token, review=review) == no("held")
    assert not (data / "spaces").exists() and not list(data.parent.glob(".ruby-first-*"))


def test_no_first_use_for_web_or_other_platforms(data, monkeypatch):
    for op in ("first_preview", "first_confirm", "first_cancel"):
        assert call(data, op, actor="web") == no("op_not_allowed")
    assert call(data, "enable") == no("op_not_allowed")
    monkeypatch.setattr(sys, "platform", "linux")
    assert call(data, "status") == OFF
    assert call(data, "first_preview", change=BOOKS) == no("forbidden")
    assert not list(data.iterdir())


@MAC
def test_only_local_create_is_reviewable(data):
    for change in ({"kind": "undo", "id": "spc_0123456789ab", "rev": 1}, {**BOOKS, "grant": "goals"}):
        assert call(data, "first_preview", change=change) == no("invalid_request")
    news = {"schema": "ruby-spaces/v1", "title": "Tech News",
            "fields": [{"key": "tech_news_top", "label": "Coverage", "type": "text"}],
            "widgets": [{"type": "table", "title": "Headlines"}]}
    assert call(data, "first_preview", change={"kind": "create", "definition": news}) == no("invalid_change")
    assert not (data / "spaces").exists()

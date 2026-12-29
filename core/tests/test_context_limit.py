"""The context store's item limit (``judge.json`` ``context_max_items``, 500 to 2000, default 500).

Drives the real standalone CLI ``ruby_context.py`` as a subprocess; large synthetic stores are built in-process
through :mod:`ruby.context_store`. Synthetic payloads only: no network, no Hermes state, no real data.
"""
from __future__ import annotations

import json
import sys
from datetime import timedelta
from pathlib import Path

import pytest

from test_storage4 import T0, _doc, _raw, cli, ok, refused, ws  # noqa: F401  (ws is a fixture)

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from ruby import context_store as cs  # noqa: E402
from ruby import judge  # noqa: E402

LATER = T0 + timedelta(days=1)


def _setting(ws, value):
    (ws / "judge.json").write_text(json.dumps({"schema": "ruby-judge/v1", "context_max_items": value}))


def _store(ws, n, *, source="notes"):
    """A store holding ``n`` live synthetic items from ``source`` (plus a second allowed source, ``chat``)."""
    st = cs.empty_state()
    st["enabled"] = True
    cs.allow(st, source)
    cs.allow(st, "chat")
    item = {"kind": "commitment", "text": "synthetic item", "observed_at": T0.isoformat(),
            "expires_at": (T0 + timedelta(days=9)).isoformat(), "imported_at": T0.isoformat(), "digest": "0" * 64}
    for i in range(n):
        st["items"][f"{source}/i{i}"] = dict(item)
    with cs.Store(ws, create=True, write=True) as store:
        store.state = st
        store.save()


def _imp(ws, ident, source="chat", **kw):
    return cli(ws, "import", "--source", source, stdin=_raw(_doc(ident=ident, source=source)), **kw)


def test_the_default_is_unchanged_at_500(ws):
    assert cs.MAX_ITEMS == 500 and cs.ITEMS_CEILING == 2000 and cs.MAX_TOMBSTONES == 2000
    assert judge.parse_config({})["context_max_items"] == 500
    _store(ws, 499)
    assert ok(ws, "status")["limit"] == 500
    assert _imp(ws, "new1")[0]["result"] == "stored"                    # the 500th
    refused(ws, "store_full", "import", "--source", "chat", stdin=_raw(_doc(ident="new2", source="chat")))
    assert ok(ws, "status")["items"] == 500


def test_a_raised_limit_takes_more_items_up_to_the_ceiling(ws):
    _store(ws, 500)
    _setting(ws, 1000)
    assert ok(ws, "status")["limit"] == 1000
    assert _imp(ws, "new1")[0]["result"] == "stored"
    assert ok(ws, "status")["items"] == 501
    _store(ws, 1999)
    _setting(ws, 2000)
    assert _imp(ws, "last")[0]["result"] == "stored"
    refused(ws, "store_full", "import", "--source", "chat", stdin=_raw(_doc(ident="over", source="chat")))
    assert ok(ws, "status")["items"] == 2000


def test_a_conversation_summary_follows_the_same_limit(ws):
    _store(ws, 500)
    export = {"schema": "ruby-conversation-summary/v1", "source": "chat", "conversation_id": "c1",
              "summary": "Synthetic summary.", "started_at": T0.isoformat(), "ended_at": T0.isoformat(),
              "turns": 2, "expires_at": (T0 + timedelta(days=1)).isoformat()}
    refused(ws, "store_full", "import-conversation", "--source", "chat", stdin=_raw(export))
    _setting(ws, 600)
    assert cli(ws, "import-conversation", "--source", "chat", stdin=_raw(export))[0]["result"] == "stored"


def test_lowering_the_limit_keeps_a_fuller_store_readable_and_refuses_only_new_items(ws):
    _store(ws, 800)
    _setting(ws, 500)                                                     # back to the lowest allowed value
    status = ok(ws, "status")
    assert status["items"] == 800 and status["limit"] == 500
    assert len(ok(ws, "list")["items"]) == 800
    refused(ws, "store_full", "import", "--source", "chat", stdin=_raw(_doc(ident="new", source="chat")))
    # an item already stored can still be refreshed, and deleting makes room only below the limit
    again = _doc(ident="i0", source="notes", observed=LATER, expires=T0 + timedelta(days=9))
    assert cli(ws, "import", "--source", "notes", stdin=_raw(again), now=LATER)[0]["result"] == "replaced"
    for i in range(1, 301):
        ok(ws, "delete", "--source", "notes", "--id", f"i{i}")
    refused(ws, "store_full", "import", "--source", "chat", stdin=_raw(_doc(ident="new", source="chat")))
    ok(ws, "delete", "--source", "notes", "--id", "i301")                 # 499 left
    assert _imp(ws, "new")[0]["result"] == "stored"


@pytest.mark.parametrize("bad", [499, 0, -1, 2001, 100000, "1000", 1000.5, True, None, [1000]])
def test_an_invalid_value_is_refused_not_guessed(ws, bad):
    with pytest.raises(judge.ConfigError):
        judge.parse_config({"context_max_items": bad})
    _store(ws, 3)
    _setting(ws, bad)
    refused(ws, "invalid_settings", "status")
    refused(ws, "invalid_settings", "import", "--source", "chat", stdin=_raw(_doc(ident="x", source="chat")))
    assert json.loads((ws / "context" / "state.json").read_bytes())["items"].keys() == {f"notes/i{i}" for i in range(3)}


@pytest.mark.parametrize("good", [500, 501, 1000, 2000])
def test_the_range_edges_are_accepted(good):
    assert judge.parse_config({"context_max_items": good})["context_max_items"] == good


def test_a_store_above_the_ceiling_is_still_corrupt_whatever_the_setting(ws):
    _store(ws, cs.ITEMS_CEILING)
    _setting(ws, 2000)
    assert ok(ws, "status")["items"] == 2000
    _store(ws, cs.ITEMS_CEILING + 1)
    refused(ws, "store_corrupt", "status")
    refused(ws, "store_corrupt", "list")
    assert (ws / "context" / "state.json").stat().st_size < cs.MAX_STATE_BYTES


def test_tombstones_still_hold_two_thousand_per_source_with_a_full_store(ws):
    _store(ws, 2000)
    st_path = ws / "context" / "state.json"
    assert len(json.loads(st_path.read_bytes())["items"]) == cs.ITEMS_CEILING <= cs.MAX_TOMBSTONES

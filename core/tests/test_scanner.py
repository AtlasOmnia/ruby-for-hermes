"""S3 session scanner: read-only stores, source allowlist, Ruby-ask exclusion, caps, lookback, lanes (spec §4, §7b)."""
from __future__ import annotations

import hashlib
import sqlite3
from datetime import timedelta

import pytest

from conftest import et
from session_fixtures import db_for, make_root
from ruby import scanner

NOW = et(2026, 11, 23, 9, 0)
H = timedelta(hours=1)


def scfg(root, **over):
    doc = {"schema": "ruby-scan/v1", "hermes_root": str(root)}
    doc.update(over)
    return scanner.parse_config(doc)


def store(cfg, profile):
    return next(s for s in cfg["stores"] if s["profile"] == profile)


def read(cfg, profile, watermark=None):
    return scanner.read_store(store(cfg, profile), watermark, NOW, cfg)


def texts(ex):
    return [m["text"] for m in ex["messages"]]


@pytest.fixture
def root(tmp_path):
    return make_root(tmp_path)


# ---------- config ----------

def test_default_stores_and_lanes(root):
    cfg = scfg(root)
    got = {s["profile"]: (s["lane"], s["local_only"], s["path"]) for s in cfg["stores"]}
    assert got == {"default": ("personal", False, root / "state.db"),
                   "business": ("business", False, root / "profiles" / "business" / "state.db"),
                   "work": ("work", True, root / "profiles" / "work" / "state.db"),
                   "work-email": ("work", True, root / "profiles" / "work-email" / "state.db")}
    assert cfg["lookback_days"] == 7 and cfg["enabled"] is True


def test_default_lane_may_be_remapped_but_work_is_fixed(root):
    cfg = scfg(root, stores=[{"profile": "default", "lane": "business"}])
    assert store(cfg, "default")["lane"] == "business"
    for p in ("work", "work-email"):
        with pytest.raises(scanner.ConfigError):
            scfg(root, stores=[{"profile": p, "lane": "personal"}])


@pytest.mark.parametrize("bad", [[{"profile": "ruby"}], [{"profile": "default", "path": "{root}/profiles/ruby/state.db"}],
                                 [{"profile": "default", "lane": "nope"}], [{"profile": "unknown-profile"}]])
def test_refuses_ruby_own_store_and_bad_entries(root, bad):
    bad = [{k: v.replace("{root}", str(root)) if isinstance(v, str) else v for k, v in e.items()} for e in bad]
    with pytest.raises(scanner.ConfigError):
        scfg(root, stores=bad)


def test_bad_schema_rejected(root):
    with pytest.raises(scanner.ConfigError):
        scanner.parse_config({"schema": "other/v9"})
    with pytest.raises(scanner.ConfigError):
        scfg(root, times=["25:00"])


# ---------- read-only open ----------

def test_store_opened_read_only_not_immutable(root, monkeypatch):
    db = db_for(root, "default")
    s = db.session(source="tui", started=NOW - 3 * H)
    db.msg(s, "user", "invented ask alpha", NOW - 3 * H)
    db.close()
    before = hashlib.sha256((root / "state.db").read_bytes()).hexdigest()
    seen = []
    real = sqlite3.connect

    def spy(database, *a, **kw):
        seen.append((database, kw.get("uri"), kw.get("timeout")))
        return real(database, *a, **kw)

    monkeypatch.setattr(scanner.sqlite3, "connect", spy)
    cfg = scfg(root)
    ex = read(cfg, "default")
    assert texts(ex) == ["invented ask alpha"]
    (uri, is_uri, timeout), = seen
    assert is_uri and uri.startswith("file:") and "mode=ro" in uri and "immutable" not in uri
    assert timeout is not None and timeout <= 5
    conn = scanner.connect_ro(root / "state.db", cfg["busy_timeout_ms"])
    with pytest.raises(sqlite3.OperationalError):
        conn.execute("INSERT INTO sessions(id, source, started_at) VALUES ('x', 'tui', 0)")
    conn.close()
    assert hashlib.sha256((root / "state.db").read_bytes()).hexdigest() == before


def test_missing_store_and_schema_mismatch_are_store_errors(root):
    cfg = scfg(root)
    assert read(cfg, "business")["error"] == "missing"
    bad = root / "profiles" / "work" / "state.db"
    bad.parent.mkdir(parents=True)
    c = sqlite3.connect(str(bad))
    c.execute("CREATE TABLE sessions (id TEXT)")
    c.execute("CREATE TABLE messages (id INTEGER)")
    c.close()
    ex = read(cfg, "work")
    assert ex["error"] == "schema_mismatch" and ex["messages"] == [] and ex["high_water"] is None


# ---------- source selection ----------

@pytest.mark.parametrize('metadata', ['{"data_use":["no_training"]}', '{"data_use":["zero_retention"]}', '{bad'])
def test_restricted_session_never_scanned_or_mined(root, monkeypatch, metadata):
    from ruby import learn
    db = db_for(root, 'default')
    db.conn.execute('ALTER TABLE messages ADD COLUMN display_metadata TEXT')
    t = NOW - 2 * H
    blocked, clean = db.session(started=t), db.session(started=t)
    db.msg(blocked, 'user', 'restricted request', t)
    db.msg(blocked, 'tool', 'restricted source', t, active=0, display_metadata=metadata)
    db.msg(blocked, 'assistant', 'restricted paraphrase', t)
    db.msg(clean, 'user', 'visible', t, display_metadata='{}')
    db.close()
    assert texts(read(scfg(root), 'default')) == ['visible']
    monkeypatch.setattr(scanner, 'load', lambda _: {'stores':[{'profile':'default', 'path':db.path}]})
    assert [row['text'] for row in learn.default_sessions(root)(t-H, NOW)] == ['visible']


def test_source_include_exclude(root):
    db = db_for(root, "default")
    t = NOW - 2 * H
    keep = {}
    for src in ("local", "tui", "gui", "desktop", "api_server"):
        keep[src] = db.session(source=src, started=t)
    keep["telegram"] = db.session(source="telegram", started=t, chat_type="dm")
    drop = {
        "cron": db.session(source="cron", started=t),
        "subagent": db.session(source="subagent", started=t),
        "kanban": db.session(source="kanban", started=t),
        "oneshot": db.session(source="oneshot", started=t),
        "tg_group": db.session(source="telegram", started=t, chat_type="group"),
        "created_cron": db.session(source="tui", started=t, created_source="cron"),
        "created_subagent": db.session(source="tui", started=t, created_source="subagent"),
        "synthetic": db.session(source="tui", started=t, created_source="async_delegation_complete"),
        "delegated": db.session(source="tui", started=t, model_config={"_delegate_from": "parent"}),
        "ruby_profile": db.session(source="tui", started=t, profile_name="ruby"),
        "other_profile": db.session(source="tui", started=t, profile_name="business"),
    }
    for name, sid in {**keep, **drop}.items():
        db.msg(sid, "user", f"msg-{name}", t)
    s = keep["tui"]
    db.msg(s, "tool", "tool output", t)
    db.msg(s, "assistant", "", t)
    db.msg(s, "assistant", "hidden", t, active=0)
    db.msg(s, "assistant", "summary", t, _compressed_summary=1)
    db.msg(s, "assistant", "status", t, display_kind="status")
    db.msg(s, "assistant", "steered reply", t, display_kind="steer")
    db.close()
    ex = read(scfg(root), "default")
    assert sorted(texts(ex)) == sorted([f"msg-{k}" for k in keep] + ["steered reply"])
    assert ex["counts"]["included"] == len(keep) + 1
    # configurable allowlist
    ex = read(scfg(root, sources=["tui"]), "default")
    assert sorted(texts(ex)) == ["msg-tui", "steered reply"]


def test_null_profile_name_rows_are_accepted(root):
    db = db_for(root, "business")
    s = db.session(source="gui", started=NOW - 2 * H, profile_name=None)
    db.msg(s, "user", "legacy row", NOW - 2 * H)
    db.close()
    assert texts(read(scfg(root), "business")) == ["legacy row"]


def test_ruby_ask_sessions_and_turns_excluded(root):
    db = db_for(root, "work")
    t = NOW - 2 * H
    a = db.session(source="tui", started=t, title="[ruby-ask] clarify item")
    b = db.session(source="tui", started=t, model_config={"ruby_origin": "ask"})
    c = db.session(source="tui", started=t, title="normal")
    db.msg(a, "user", "q-a", t)
    db.msg(b, "user", "q-b", t)
    db.msg(c, "user", "before", t)
    db.msg(c, "user", "[ruby-ask] is the thing still wanted?", t)
    db.msg(c, "assistant", "answer to ruby", t)
    db.msg(c, "user", "after", t)
    db.msg(c, "assistant", "reply after", t)
    db.close()
    ex = read(scfg(root), "work")
    assert texts(ex) == ["before", "after", "reply after"]
    assert ex["counts"]["ruby_ask_excluded"] == 2
    assert all(m["lane"] == "work" and m["local_only"] for m in ex["messages"])
    assert ex["high_water"] == max(m["msg_id"] for m in ex["messages"])


def test_ruby_ask_tag_contract_constant():
    assert scanner.RUBY_ASK_TAG == "[ruby-ask]"
    assert scanner.is_ruby_ask_title("[RUBY-ASK] anything") and not scanner.is_ruby_ask_title("ruby ask")


# ---------- lookback, min age, watermark ----------

def test_first_run_lookback_and_min_age(root):
    db = db_for(root, "default")
    s = db.session(source="tui", started=NOW - 10 * 24 * H)
    db.msg(s, "user", "too old", NOW - 8 * 24 * H)
    db.msg(s, "user", "within lookback", NOW - 6 * 24 * H)
    db.msg(s, "user", "recent", NOW - H)
    db.msg(s, "user", "too young", NOW - timedelta(minutes=10))
    db.close()
    ex = read(scfg(root), "default")
    assert texts(ex) == ["within lookback", "recent"]
    ex3 = read(scfg(root, lookback_days=3), "default")
    assert texts(ex3) == ["recent"]


def test_watermark_resumes_and_lookback_still_bounds(root):
    db = db_for(root, "default")
    s = db.session(source="tui", started=NOW - 30 * 24 * H)
    old = db.msg(s, "user", "ancient but above watermark", NOW - 20 * 24 * H)
    a = db.msg(s, "user", "one", NOW - 3 * H)
    db.msg(s, "user", "two", NOW - 2 * H)
    db.close()
    cfg = scfg(root)
    assert texts(read(cfg, "default", watermark=old - 1)) == ["one", "two"]   # never a full-history dump
    assert texts(read(cfg, "default", watermark=a)) == ["two"]


def test_young_message_bounds_high_water(root):
    db = db_for(root, "default")
    s = db.session(source="tui", started=NOW - 3 * H)
    db.msg(s, "user", "settled", NOW - 2 * H)
    young = db.msg(s, "user", "young", NOW - timedelta(minutes=5))
    # an older-timestamped row inserted after the young one must not be skipped past later
    db.msg(s, "assistant", "late old row", NOW - 2 * H)
    db.close()
    ex = read(scfg(root), "default")
    assert texts(ex) == ["settled"] and ex["high_water"] < young


# ---------- caps ----------

def test_per_message_caps_and_sanitizing(root):
    db = db_for(root, "default")
    s = db.session(source="tui", started=NOW - 2 * H)
    db.msg(s, "user", "u" * 5000, NOW - 2 * H)
    db.msg(s, "assistant", "a" * 5000, NOW - 2 * H)
    db.msg(s, "user", "keep <memory-context>secret recalled block</memory-context> this", NOW - 2 * H)
    db.close()
    ex = read(scfg(root), "default")
    lens = [len(t) for t in texts(ex)]
    assert lens[0] == 1500 and lens[1] == 600
    assert "secret recalled block" not in texts(ex)[2] and "keep" in texts(ex)[2]


def test_session_cap_drops_rest_of_that_session_only(root):
    db = db_for(root, "default")
    t = NOW - 2 * H
    big = db.session(source="tui", started=t)
    small = db.session(source="gui", started=t)
    for n in range(5):
        db.msg(big, "user", f"big{n}-" + "x" * 900, t)
    db.msg(small, "user", "small one", t)
    db.close()
    cfg = scfg(root, caps={"session_chars": 2000})
    ex = read(cfg, "default")
    assert [x[:4] for x in texts(ex)] == ["big0", "big1", "smal"]
    assert ex["counts"]["session_capped"] == 3
    assert ex["high_water"] == max(m["msg_id"] for m in ex["messages"])


def test_store_cap_defers_remainder_with_high_water_at_last_included(root):
    db = db_for(root, "default")
    t = NOW - 2 * H
    ids = []
    for n in range(6):
        s = db.session(source="tui", started=t)
        ids.append(db.msg(s, "user", f"m{n}-" + "y" * 400, t))
    db.close()
    cfg = scfg(root, caps={"store_chars": 1300, "session_chars": 1000, "batch_chars": 1000})
    ex = read(cfg, "default")
    assert len(ex["messages"]) == 3 and ex["high_water"] == ids[2] and ex["counts"]["deferred"] >= 1
    ex2 = read(cfg, "default", watermark=ex["high_water"])
    assert texts(ex2)[0].startswith("m3-")


def test_scan_cap_limits_across_stores(root):
    for p in ("default", "business"):
        db = db_for(root, p)
        s = db.session(source="tui", started=NOW - 2 * H)
        for n in range(3):
            db.msg(s, "user", f"{p}{n}-" + "z" * 400, NOW - 2 * H)
        db.close()
    cfg = scfg(root, caps={"scan_chars": 1000, "store_chars": 5000})
    budget = scanner.Budget(cfg["caps"]["scan_chars"])
    a = scanner.read_store(store(cfg, "default"), None, NOW, cfg, budget=budget)
    b = scanner.read_store(store(cfg, "business"), None, NOW, cfg, budget=budget)
    assert len(a["messages"]) == 2 and len(b["messages"]) == 0 and b["high_water"] is None


def test_batches_are_contiguous_id_ranges(root):
    db = db_for(root, "default")
    t = NOW - 2 * H
    s1, s2 = db.session(source="tui", started=t), db.session(source="gui", started=t)
    for n in range(6):
        db.msg(s1 if n % 2 else s2, "user", f"b{n}-" + "w" * 300, t)
    db.close()
    cfg = scfg(root, caps={"batch_chars": 700})
    ex = read(cfg, "default")
    batches = scanner.batches(ex, cfg["caps"]["batch_chars"])
    assert len(batches) == 3
    flat = [m["msg_id"] for b in batches for m in b["messages"]]
    assert flat == sorted(flat) == [m["msg_id"] for m in ex["messages"]]
    assert [b["high_water"] for b in batches] == [b["messages"][-1]["msg_id"] for b in batches]
    assert batches[-1]["high_water"] == ex["high_water"]

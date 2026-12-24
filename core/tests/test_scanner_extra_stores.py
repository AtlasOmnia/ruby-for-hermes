"""S8: configurable extra read-only stores (``scan.json`` ``extra_stores``) incl. per-store source allowlists that may
admit ``cron`` (assistant-authored briefings). Built-in stores keep their rules (never cron). Synthetic data only."""
from __future__ import annotations

import json
import sqlite3
from datetime import timedelta

import pytest

from conftest import et
from session_fixtures import db_for, make_root
from ruby import extract, learned, router, scan_tick, scanner, store

NOW = et(2026, 11, 23, 9, 0)
H = timedelta(hours=1)
EXTRA = "briefing-bot"  # invented profile name
DECL = {"profile": EXTRA, "lane": "personal", "sources": ["cron", "bot_room", "telegram"]}


def scfg(root, extra=None, **over):
    doc = {"schema": "ruby-scan/v1", "hermes_root": str(root), "memory": {"enabled": False}}
    if extra is not None:
        doc["extra_stores"] = extra
    doc.update(over)
    return scanner.parse_config(doc)


def st(cfg, profile):
    return next(s for s in cfg["stores"] if s["profile"] == profile)


def read(cfg, profile, watermark=None, budget=None):
    return scanner.read_store(st(cfg, profile), watermark, NOW, cfg, budget=budget)


def texts(ex):
    return [m["text"] for m in ex["messages"]]


@pytest.fixture
def root(tmp_path):
    r = make_root(tmp_path)
    (r / "profiles" / EXTRA).mkdir()
    return r


def cron_session(db, *, title=None, sid=None, prompt="Run the scheduled inbox briefing.", reply="Briefing one",
                 created_source="cron", model_config=None, profile_name="__same__"):
    if sid is None:
        sid = db.session(source="cron", started=NOW - 3 * H, title=title, chat_type=None,
                         created_source=created_source, model_config=model_config, profile_name=profile_name)
    else:
        db.conn.execute("INSERT INTO sessions(id, source, started_at, title, profile_name, created_source) "
                        "VALUES (?,?,?,?,?,?)", (sid, "cron", (NOW - 3 * H).timestamp(), title, db.profile,
                                                 created_source))
    db.msg(sid, "user", prompt, NOW - 2 * H)
    db.msg(sid, "tool", "tool output never read", NOW - 2 * H)
    db.msg(sid, "assistant", reply, NOW - 2 * H)
    return sid


# ---------- config ----------

def test_extra_store_parsed_with_lane_sources_and_paths(root):
    cfg = scfg(root, [DECL])
    s = st(cfg, EXTRA)
    assert s["lane"] == "personal" and s["local_only"] is False
    assert s["path"] == root / "profiles" / EXTRA / "state.db"
    assert s["memories_dir"] == root / "profiles" / EXTRA / "memories"
    assert s["sources"] == ["cron", "bot_room", "telegram"] and s["extra"] is True
    assert [x["profile"] for x in cfg["stores"]] == list(scanner.PROFILES) + [EXTRA]
    for b in scanner.PROFILES:
        assert st(cfg, b)["sources"] is None and st(cfg, b)["extra"] is False


def test_no_extra_stores_keeps_builtins_unchanged(root):
    assert [s["profile"] for s in scfg(root)["stores"]] == list(scanner.PROFILES)


@pytest.mark.parametrize("bad", [
    {**DECL, "lane": "work"},                                   # lane work refused for added stores
    {**DECL, "profile": "ruby"},                               # Ruby's own profile refused
    {**DECL, "profile": "missing-profile"},                    # profile must exist
    {**DECL, "profile": "default"},                            # built-ins are not re-declared here
    {**DECL, "profile": "../ruby"},                            # not a profile name
    {**DECL, "sources": ["subagent"]},                         # sources from a known set only
    {**DECL, "sources": ["kanban", "cron"]},
    {**DECL, "sources": []},
    {**DECL, "sources": "cron"},
    {**DECL, "lane": "nope"},
    {k: v for k, v in DECL.items() if k != "lane"},           # lane required
    {k: v for k, v in DECL.items() if k != "sources"},        # sources required
    {**DECL, "surprise": 1},                                   # unknown keys
    {**DECL, "path": "{root}/profiles/ruby/state.db"},         # path into Ruby's own profile
    {**DECL, "memories_dir": "{root}/profiles/ruby/memories"},
])
def test_extra_store_validation(root, bad):
    bad = {k: v.replace("{root}", str(root)) if isinstance(v, str) else v for k, v in bad.items()}
    with pytest.raises(scanner.ConfigError):
        scfg(root, [bad])


def test_duplicate_extra_store_refused_and_list_required(root):
    with pytest.raises(scanner.ConfigError):
        scfg(root, [DECL, DECL])
    with pytest.raises(scanner.ConfigError):
        scfg(root, DECL)


def test_builtin_global_sources_cannot_admit_cron(root):
    with pytest.raises(scanner.ConfigError):
        scfg(root, sources=["tui", "cron"])


def test_extra_store_disabled_is_skipped(root):
    cfg = scfg(root, [{**DECL, "enabled": False}])
    assert EXTRA not in [s["profile"] for s in cfg["stores"]]


# ---------- selection ----------

def test_cron_read_only_where_declared(root):
    for p in ("default", EXTRA):
        db = db_for(root, p)
        cron_session(db, reply=f"{p} cron briefing")
        tui = db.session(source="tui", started=NOW - 3 * H)
        db.msg(tui, "user", f"{p} tui ask", NOW - 2 * H)
        room = db.session(source="bot_room", started=NOW - 3 * H, created_source="bot_room")
        db.msg(room, "user", f"{p} room ask", NOW - 2 * H)
        db.close()
    cfg = scfg(root, [DECL])
    assert texts(read(cfg, "default")) == ["default tui ask"]                    # built-in: no cron, no bot_room
    ex = read(cfg, EXTRA)
    assert texts(ex) == ["briefing-bot cron briefing", "briefing-bot room ask"]   # tui not declared for this store
    assert ex["counts"]["cron_prompt_skipped"] == 1
    cron_msg = ex["messages"][0]
    assert cron_msg["role"] == "assistant" and cron_msg["source"] == "cron"
    assert cron_msg["lane"] == "personal" and cron_msg["profile"] == EXTRA and cron_msg["local_only"] is False


def test_extra_store_without_cron_keeps_cron_out(root):
    db = db_for(root, EXTRA)
    cron_session(db)
    db.close()
    cfg = scfg(root, [{**DECL, "sources": ["bot_room"]}])
    assert texts(read(cfg, EXTRA)) == []


def test_other_excluded_created_sources_still_excluded_with_cron(root):
    db = db_for(root, EXTRA)
    cron_session(db, created_source="subagent", reply="subagent text")
    cron_session(db, model_config={"_delegate_from": "parent"}, reply="delegated text")
    cron_session(db, reply="kept briefing")
    db.close()
    assert texts(read(scfg(root, [DECL]), EXTRA)) == ["kept briefing"]


def test_self_ingestion_excluded_in_extra_store(root):
    db = db_for(root, EXTRA)
    cron_session(db, title="[ruby-ask] invented", reply="ask title text")
    cron_session(db, sid="spec-ro-ruby-abc", reply="ask session text")
    cron_session(db, model_config={"ruby_origin": "ask"}, reply="origin text")
    cron_session(db, profile_name="ruby", reply="ruby own text")
    cron_session(db, prompt="[ruby-ask] Look-up only, from Ruby", reply="tagged answer text")
    cron_session(db, reply="kept briefing")
    db.close()
    ex = read(scfg(root, [DECL]), EXTRA)
    assert texts(ex) == ["kept briefing"]
    assert ex["counts"]["ruby_ask_sessions"] == 3 and ex["counts"]["ruby_ask_excluded"] >= 2


def test_extra_store_telegram_respects_dm_only(root):
    db = db_for(root, EXTRA)
    g = db.session(source="telegram", started=NOW - 3 * H, chat_type="group")
    db.msg(g, "user", "group text", NOW - 2 * H)
    d = db.session(source="telegram", started=NOW - 3 * H, chat_type="dm")
    db.msg(d, "user", "dm text", NOW - 2 * H)
    db.close()
    assert texts(read(scfg(root, [DECL]), EXTRA)) == ["dm text"]


# ---------- caps ----------

def test_cron_assistant_cap_and_session_cap(root):
    db = db_for(root, EXTRA)
    cron_session(db, reply="b" * 5000)
    db.close()
    cfg = scfg(root, [DECL])
    assert cfg["caps"]["cron_assistant_chars"] == 1500 > cfg["caps"]["assistant_chars"]
    assert texts(read(cfg, EXTRA)) == ["b" * 1500]
    cfg = scfg(root, [DECL], caps={"cron_assistant_chars": 3000, "batch_chars": 2000})
    assert texts(read(cfg, EXTRA)) == ["b" * 2000]                                  # never above batch_chars
    db = db_for(root, "business")
    s = db.session(source="tui", started=NOW - 3 * H)
    db.msg(s, "assistant", "a" * 5000, NOW - 2 * H)
    db.close()
    assert texts(read(scfg(root, [DECL]), "business")) == ["a" * 600]                  # non-cron cap unchanged


def test_cron_session_and_store_caps(root):
    db = db_for(root, EXTRA)
    sid = db.session(source="cron", started=NOW - 3 * H, chat_type=None, created_source="cron")
    for k in range(5):
        db.msg(sid, "assistant", f"{k}" * 1500, NOW - 2 * H)
    db.close()
    ex = read(scfg(root, [DECL], caps={"session_chars": 3000}), EXTRA)
    assert len(ex["messages"]) == 2 and ex["counts"]["session_capped"] == 3
    ex = read(scfg(root, [DECL], caps={"store_chars": 3000}), EXTRA)
    assert len(ex["messages"]) == 2 and ex["counts"]["deferred"] == 3
    budget = scanner.Budget(1500)
    ex = read(scfg(root, [DECL]), EXTRA, budget=budget)
    assert len(ex["messages"]) == 1 and budget.remaining == 0


# ---------- memory ----------

def test_extra_store_memory_files_and_mnemosyne(root, tmp_path):
    d = root / "profiles" / EXTRA / "memories"
    d.mkdir()
    (d / "USER.md").write_text("invented renewal habit\n§\ninvented second entry", encoding="utf-8")
    mdb = tmp_path / "mn.db"
    c = sqlite3.connect(str(mdb))
    c.execute("CREATE TABLE working_memory (id TEXT PRIMARY KEY, content TEXT NOT NULL, importance REAL)")
    c.execute("INSERT INTO working_memory VALUES ('m1', 'invented durable fact', 0.9)")
    c.commit()
    c.close()
    cfg = scanner.parse_config({"schema": "ruby-scan/v1", "hermes_root": str(root), "extra_stores": [DECL],
                                "memory": {"enabled": True, "mnemosyne": {EXTRA: str(mdb)}}})
    entries = [e for e in learned.collect_entries(cfg, NOW) if e["profile"] == EXTRA]
    assert sorted(e["text"] for e in entries) == ["invented durable fact", "invented renewal habit",
                                                  "invented second entry"]
    assert all(e["lane"] == "personal" for e in entries)
    with pytest.raises(scanner.ConfigError):  # Mnemosyne only for a declared store
        scanner.parse_config({"schema": "ruby-scan/v1", "hermes_root": str(root),
                              "memory": {"mnemosyne": {EXTRA: str(mdb)}}})


# ---------- end to end: extraction + verbatim guard + no excerpt persisted ----------

class FakeRouter:
    def __init__(self, fn):
        self.fn = fn
        self.payloads = []

    def complete(self, messages, schema, schema_name="", deadline_s=0.0):
        payload = json.loads(messages[-1]["content"])
        self.payloads.append(payload)
        return self.fn(payload)


def ok(items):
    return router.RouterResult(outcome="ok", data={"items": items}, model="daily/test-model", tokens_in=10,
                               tokens_out=5, latency_ms=5, wait_ms=0)


def test_extra_store_scan_end_to_end(root, data_dir):
    marker = "ZQXBRIEFMARK invented subscription renews on the first of next month for a small fee"
    db = db_for(root, EXTRA)
    cron_session(db, reply=marker)
    db.close()

    def fn(payload):
        refs = [m["ref"] for m in payload["messages"] if m["source"] == "cron"]
        if "instruction" in payload:   # restate retry: still copies -> dropped
            return ok([{"kind": "deadline", "text": marker, "due": None, "message_ref": refs[0], "confidence": 0.8}])
        return ok([{"kind": "deadline", "text": "A paid plan is due for its next renewal shortly.", "due": "2026-12-01",
                    "message_ref": refs[0], "confidence": 0.8},
                   {"kind": "want", "text": marker, "due": None, "message_ref": refs[0], "confidence": 0.8}])

    conn = store.open_store(data_dir)
    try:
        fr = FakeRouter(fn)
        out = scan_tick.run_scan(conn, scfg(root, [DECL]), fr, NOW)
        assert out["outcome"] == "ok"
        s = out["stores"][EXTRA]
        assert s["candidates_added"] == 1 and s["verbatim_rejected"] == 1 and s["cron_prompt_skipped"] == 1
        rows = conn.execute("SELECT * FROM candidates").fetchall()
        assert len(rows) == 1
        r = rows[0]
        assert r["source_profile"] == EXTRA and r["lane"] == "personal" and r["local_only"] == 0
        assert r["message_ref"].startswith(f"{EXTRA}:") and r["due"] == "2026-12-01"
        assert store.get_watermark(conn, EXTRA) is not None
        sent = [m for p in fr.payloads for m in p["messages"]]
        assert all(m["role"] == "assistant" for m in sent)            # cron prompt never sent
        assert "Run the scheduled" not in json.dumps(fr.payloads)
        conn.commit()
    finally:
        conn.close()
    blob = b"".join(p.read_bytes() for p in data_dir.rglob("*") if p.is_file())
    assert b"ZQXBRIEFMARK" not in blob                                  # excerpt never persisted


def test_extract_prompt_explains_cron_briefings():
    assert "cron" in extract.SYSTEM and extract.PROMPT_VERSION == "extract-v5"  # S14: + kind energy; #33: item limit; #36

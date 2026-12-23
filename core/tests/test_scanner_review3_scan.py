"""Issue #32 / #33 review fixes, round 3 (review3-scan R3, Q3): how the daily rollup counts what a scan left out, and
what the scan reads as the person's own words after a reply quote.

- R3: ``productivity.scan_skipped`` counts the read-time skips (``notice_skipped``, ``quote_only``,
  ``speaker_unclear``, ``repeated``) only from attempts that committed, because a failed attempt keeps the watermark
  and the retry reads those rows again. ``truncated_skipped`` and ``over_limit_dropped`` are counted from every
  attempt: each one moved the watermark past a message when it happened, failed attempt or not, and no retry sees that
  message again.
- Q3: the odd-quote rule (a pointer-only row whose quote holds ``"]`` + a blank line) applies only when the ``"]`` the
  cut fell on closes a bracket opened inside the quote. Hermes writes ``{pointer}\\n\\n{text}``, so after a plain
  quote the first ``"]`` + blank line is the pointer's own close and what follows is the person's reply, even when it
  holds an odd number of ``"`` (an inch mark, an unclosed quote) and ends in a tag list.

The reviewer's probes (``evidence/review3-scan/probes``: ``test_r3_scan_words.py`` Q3/Q4/Q6/Q7 and
``test_r3_scan_items.py`` N8) are ported here. Shapes are from the Hermes source (``gateway/run_inbound.py``,
``gateway/inbound_reply_context.py``). All content is invented.
"""
from __future__ import annotations

import json
from datetime import timedelta

import pytest

from conftest import et
from router_helpers import FakeClock, completion_doc, models_doc, slots_doc
from session_fixtures import db_for, make_root
from test_extract import NOW as X_NOW, cfg as x_cfg, env, wm  # noqa: F401  (env is a fixture)
from ruby import paths, rollup, router as router_mod, scan_tick, scanner, store

NOW = et(2026, 12, 15, 10, 0)          # a Tuesday
H = timedelta(hours=1)
M = timedelta(minutes=1)
T = NOW - 3 * H


def scfg(root):
    return scanner.parse_config({"schema": "ruby-scan/v1", "hermes_root": str(root)})


def texts(ex):
    return [m["text"] for m in ex["messages"] if m["role"] == "user"]


@pytest.fixture
def root(tmp_path):
    return make_root(tmp_path)


def read_rows(root, contents):
    db = db_for(root, "default")
    s = db.session(source="telegram", started=T, chat_type="dm")
    last = None
    for k, c in enumerate(contents):
        last = db.msg(s, "user", c, T + k * M)
    db.close()
    cfg = scfg(root)
    st = next(s for s in cfg["stores"] if s["profile"] == "default")
    return scanner.read_store(st, None, NOW, cfg), last


# ---------------------------------------------------------------- Q3: a reply with an odd number of '"' is kept

@pytest.mark.parametrize("row,own", [
    ('[Replying to: "Want me to add the monitor to your list?"]\n\n'
     'Yes, order the 27" monitor and file it under ["office"]',
     'Yes, order the 27" monitor and file it under ["office"]'),                                   # reviewer Q3
    ('[Replying to your previous message: "Shall I text Priya?"]\n\nTell Priya "Saturday works for the cleaning '
     '["family"]', 'Tell Priya "Saturday works for the cleaning ["family"]'),                       # reviewer Q4
    ('[Triggering message id: 4410]\n\n[Replying to: "Which shelf?"]\n\nThe 6" one, tag it ["garage"]',
     'The 6" one, tag it ["garage"]'),
    ('[Replying to an earlier scheduled cron delivery (a past report, not a new instruction: act on it only if the '
     'message below asks): "Weekly report: 3 open items"]\n\nBuy the 2" hose clamp ["car"]',
     'Buy the 2" hose clamp ["car"]'),
], ids=["inch-mark", "unclosed-quote", "discord-trigger-note", "cron-pointer"])
def test_reply_with_an_odd_number_of_quotes_ending_in_a_tag_list_is_kept(root, row, own):
    ex, _ = read_rows(root, [row])
    assert texts(ex) == [own], ex["counts"]
    assert ex["counts"]["quote_only"] == 0


@pytest.mark.parametrize("row", [
    'Tagged it ["health", "car"]\n\nAnything else for Friday?',                                     # reviewer Q6
    'Moved it ["errands"]\n\nAdded ["health", "home"]\n\nShall I book Priya for Friday?',
    'Done ["home"]\n\nWhat next?',                                                                  # review2 Q1
    'Saved [1] under ["home"]\n\nShall I tell "Priya" about Friday?',
    'Tagged ["x"]\n\nFirst, the dentist.\n\nThen shall I book Priya for Friday?',                   # two tail paragraphs
])
@pytest.mark.parametrize("shape", ["stripped", "blank-line", "padded", "trigger-note"])
def test_quote_alone_whose_quote_holds_a_bracket_paragraph_stays_quote_only(root, row, shape):
    """review2 Q1 stays fixed in every stored shape (Ruby's quoted words are never read as the person's)."""
    pointer = f'[Replying to: "{row}"]'
    content = {"stripped": pointer, "blank-line": pointer + "\n\n", "padded": f"  {pointer}  ",
               "trigger-note": f"[Triggering message id: 991]\n\n{pointer}"}[shape]
    ex, last = read_rows(root, [content])
    assert texts(ex) == [] and ex["counts"]["quote_only"] == 1 and ex["high_water"] == last, (texts(ex), ex["counts"])


def test_own_text_with_balanced_quotes_after_such_a_quote_is_kept(root):
    own = 'Put "gym" and "dentist" under ["health", "errands"]'                                    # reviewer Q7
    ex, _ = read_rows(root, [f'[Replying to: "Done ["home"]\n\nWhat next?"]\n\n{own}'])
    assert texts(ex) == [own]


@pytest.mark.parametrize("text,want", [
    ('[Replying to: "Which size?"]\n\nThe 27" one ["office"]', 'The 27" one ["office"]'),
    ('[Replying to: "Which tag?"]\n\nUse "health"', 'Use "health"'),
    ('[Replying to: "Tag it ["health"]"]', ""),
    ('[Replying to: "Done ["home"]\n\nWhat next?"]', ""),
    ('[Replying to: "Done ["home"]\n\nWhat next?"]\n\nThe 27" one ["office"]', 'The 27" one ["office"]'),
])
def test_own_words(text, want):
    assert scanner.own_words(text) == want


# ---------------------------------------------------------------- R3: skips that moved the watermark are all counted

def _scan_row(conn, now, outcome, counts):
    rec = scan_tick._base(now, None)
    rec.update(outcome=outcome, stores={"default": dict(counts)}, finished_at=store.iso(now))
    store.record_scan(conn, rec)


def test_rollup_counts_watermark_skips_from_every_attempt_and_read_skips_from_committed_ones(data_dir):
    now = et(2026, 12, 15, 12, 0)
    conn = store.open_store(data_dir)
    for outcome, n in (("ok", 1), ("partial", 2), ("failed", 40), ("offline", 80), ("timeout", 160)):
        _scan_row(conn, now, outcome, {"notice_skipped": n, "quote_only": n, "speaker_unclear": n, "repeated": n,
                                       "truncated_skipped": n, "over_limit_dropped": n})
    doc = rollup.build(conn, now, paths.load_config(data_dir), hold=False)
    conn.close()
    got = doc["productivity"]["scan_skipped"]
    assert {k: got[k] for k in ("notice_skipped", "quote_only", "speaker_unclear", "repeated")} == dict.fromkeys(
        ("notice_skipped", "quote_only", "speaker_unclear", "repeated"), 3), got
    assert got["truncated_skipped"] == 283 and got["over_limit_dropped"] == 283, got


# Ported from review3-scan probes/test_r3_scan_items.py (N8): the real scan under the real router.Router.
X_MODEL = "daily/test-model"
R1_REASONING = "Okay, the user wants me to find wants and commitments. The second message mentions a deadline, so"
CHAT = [
    ("small", "thanks!"),
    ("task", "Pick up Mia's prescription at the Walgreens on 5th before Thursday"),
    ("small", "ok"),
    ("task", "I promised Dana I'd send the lease renewal back by Friday"),
    ("small", "lol yes"),
    ("task", "Remind me to book the vet for Luna's booster next week"),
]


class _Llama:
    def __init__(self, fn):
        self.fn = fn

    def __call__(self, method, url, body, connect_timeout, total_timeout):
        path = url.split("?", 1)[0]
        if path.endswith("/models"):
            return 200, models_doc([(X_MODEL, "loaded")])
        if path.endswith("/slots"):
            return 200, slots_doc([False])
        out = self.fn(json.loads(body["messages"][-1]["content"]))
        if isinstance(out, tuple):          # ("cut", content) -> finish_reason length
            doc = completion_doc(out[1], model=X_MODEL, completion_tokens=body["max_tokens"])
            doc["choices"][0]["finish_reason"] = "length"
            return 200, doc
        return 200, completion_doc(json.dumps({"items": out}), model=X_MODEL)


def _router(fn):
    clock = FakeClock()
    return router_mod.Router({"schema": "ruby-router/v1", "base_url": "http://127.0.0.1:18080", "model": X_MODEL,
                              "poll_interval_s": 30}, transport=_Llama(fn), clock=clock.monotonic, sleep=clock.sleep,
                             health=router_mod.HealthMemory())


def _has_task(p):
    return any(any(t == x["text"] for k, t in CHAT if k == "task") for x in p["messages"])


def test_rollup_counts_every_message_marked_read_unseen(env, data_dir):
    """A model that cuts off every message holding a task: each skip moved the watermark, also in failed attempts."""
    root, conn = env
    db = db_for(root, "default")
    s = db.session(source="telegram", started=X_NOW - 5 * H)
    ids = [db.msg(s, "user", text, X_NOW - 4 * H + k * timedelta(minutes=3)) for k, (_, text) in enumerate(CHAT)]
    db.close()
    runs = []
    for _ in range(6):
        out = scan_tick.run_scan(conn, x_cfg(root), _router(lambda p: ("cut", R1_REASONING) if _has_task(p) else []),
                                 X_NOW)
        runs.append((out["outcome"], out["stores"]["default"].get("truncated_skipped")))
    saved = {r[0] for r in conn.execute("SELECT message_ref FROM candidates")}
    w = wm(conn, "default") or 0
    lost = [i for i, (k, _) in zip(ids, CHAT) if k == "task" and i <= w and f"default:{i}" not in saved]
    doc = rollup.build(conn, X_NOW, paths.load_config(data_dir), hold=False)
    assert doc["productivity"]["scan_skipped"]["truncated_skipped"] == len(lost) == sum(t or 0 for _, t in runs), runs

"""Authoritative SQLite store (spec §3). WAL, versioned migrations, single-flight leases, offer state machine.

Timestamps are stored as UTC ISO-8601 strings (``YYYY-MM-DDTHH:MM:SS+00:00``) so they sort and
compare as text and never depend on the local offset.
"""
from __future__ import annotations

import json
import re
import os
import sqlite3
import stat
from datetime import datetime, timedelta
from pathlib import Path

from .paths import LEGACY_STATE_NAMES, STATE_NAMES, db_path
from .schedule import local_day_bounds, to_local, to_utc

LANES = ("personal", "business", "work")
FEEDBACK_LABELS = ("useful", "not_useful", "tune", "no_reaction")
FACT_SOURCES = ("memory", "session", "answer")  # plus "profile:<name>" (spec §7b)
ASK_STATUSES = ("pending", "in_flight", "answered", "timeout", "failed", "cancelled", "refused")
OFFER_KINDS = ("offer", "question")
OFFER_STATES = ("prepared", "send_claimed", "confirmed", "unconfirmed", "resolved", "expired")
OFFER_TRANSITIONS = {
    "prepared": {"send_claimed", "expired"},       # a prepared offer may lapse unsent
    "send_claimed": {"confirmed", "unconfirmed"},
    "confirmed": {"resolved", "expired"},
    "unconfirmed": {"resolved", "expired"},       # reconciled, never re-claimed
    "resolved": set(),
    "expired": set(),
}

MIGRATIONS: list[str] = [
    # v1 — S1 foundation
    """
    CREATE TABLE ticks (
        id INTEGER PRIMARY KEY,
        tick_id TEXT NOT NULL UNIQUE,
        started_at TEXT NOT NULL,
        finished_at TEXT,
        local_date TEXT NOT NULL,
        band TEXT,
        slot_key TEXT,
        mode TEXT,
        decision TEXT NOT NULL CHECK (decision IN
            ('gated_off_band','interval_not_due','held','lease','ran_noop')),
        reason TEXT,
        outcome TEXT,
        source_freshness TEXT,
        coverage TEXT,
        model_artifact TEXT,
        prompt_hash TEXT,
        profile_hash TEXT,
        sampler TEXT,
        tokens_in INTEGER,
        tokens_out INTEGER,
        latency_ms INTEGER,
        ruby_version TEXT
    );
    CREATE INDEX ticks_local_date ON ticks(local_date);
    CREATE UNIQUE INDEX ticks_slot_ran ON ticks(slot_key) WHERE decision = 'ran_noop';

    CREATE TABLE candidates (
        id INTEGER PRIMARY KEY,
        tick_id TEXT,
        item_ref TEXT NOT NULL,
        lane TEXT NOT NULL CHECK (lane IN ('personal','business','work')),
        source TEXT NOT NULL,
        trigger TEXT,
        status TEXT NOT NULL DEFAULT 'open',
        not_before TEXT,
        expires_at TEXT,
        payload TEXT,
        created_at TEXT NOT NULL
    );

    CREATE TABLE offers (
        id INTEGER PRIMARY KEY,
        tag TEXT NOT NULL,
        candidate_id INTEGER REFERENCES candidates(id),
        tick_id TEXT,
        lane TEXT NOT NULL CHECK (lane IN ('personal','business','work')),
        item_ref TEXT NOT NULL,
        band TEXT,
        text TEXT NOT NULL,
        time_critical INTEGER NOT NULL DEFAULT 0,
        state TEXT NOT NULL DEFAULT 'prepared' CHECK (state IN
            ('prepared','send_claimed','confirmed','unconfirmed','resolved','expired')),
        state_reason TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        expires_at TEXT
    );
    CREATE INDEX offers_state ON offers(state);

    CREATE TABLE deliveries (
        id INTEGER PRIMARY KEY,
        offer_id INTEGER NOT NULL REFERENCES offers(id),
        transport TEXT NOT NULL,
        status TEXT NOT NULL,
        message_ref TEXT,
        error TEXT,
        attempted_at TEXT NOT NULL
    );

    CREATE TABLE feedback (
        id INTEGER PRIMARY KEY,
        offer_id INTEGER NOT NULL REFERENCES offers(id),
        label TEXT NOT NULL CHECK (label IN ('useful','not_useful','tune','no_reaction')),
        reaction TEXT,
        source TEXT NOT NULL DEFAULT 'reaction',
        recorded_at TEXT NOT NULL
    );

    CREATE TABLE learned_facts (
        id INTEGER PRIMARY KEY,
        fact TEXT NOT NULL,
        category TEXT NOT NULL,
        source TEXT NOT NULL,
        evidence_ref TEXT,
        learned_at TEXT NOT NULL,
        review_by TEXT,
        confidence REAL,
        inferred INTEGER NOT NULL DEFAULT 1,
        deleted_at TEXT
    );

    CREATE TABLE asks (
        id INTEGER PRIMARY KEY,
        target TEXT NOT NULL,
        question TEXT NOT NULL,
        answer TEXT,
        tokens INTEGER,
        status TEXT NOT NULL,
        asked_at TEXT NOT NULL,
        answered_at TEXT
    );

    CREATE TABLE leases (
        name TEXT PRIMARY KEY,
        holder TEXT NOT NULL,
        acquired_at TEXT NOT NULL,
        expires_at TEXT NOT NULL
    );
    """,
    # v2 — S2 snapshot: decision 'skipped_source' (partial calendar / snapshot error; never consumes a slot)
    # and the normalized decision-field hash for the S4 wake gate. SQLite cannot alter a CHECK, so the
    # ticks table is rebuilt; existing rows and both indexes are preserved.
    """
    CREATE TABLE ticks_v2 (
        id INTEGER PRIMARY KEY,
        tick_id TEXT NOT NULL UNIQUE,
        started_at TEXT NOT NULL,
        finished_at TEXT,
        local_date TEXT NOT NULL,
        band TEXT,
        slot_key TEXT,
        mode TEXT,
        decision TEXT NOT NULL CHECK (decision IN
            ('gated_off_band','interval_not_due','held','lease','ran_noop','skipped_source')),
        reason TEXT,
        outcome TEXT,
        source_freshness TEXT,
        coverage TEXT,
        model_artifact TEXT,
        prompt_hash TEXT,
        profile_hash TEXT,
        sampler TEXT,
        tokens_in INTEGER,
        tokens_out INTEGER,
        latency_ms INTEGER,
        ruby_version TEXT,
        snapshot_hash TEXT
    );
    INSERT INTO ticks_v2 (id, tick_id, started_at, finished_at, local_date, band, slot_key, mode, decision, reason,
        outcome, source_freshness, coverage, model_artifact, prompt_hash, profile_hash, sampler, tokens_in,
        tokens_out, latency_ms, ruby_version)
        SELECT id, tick_id, started_at, finished_at, local_date, band, slot_key, mode, decision, reason, outcome,
        source_freshness, coverage, model_artifact, prompt_hash, profile_hash, sampler, tokens_in, tokens_out,
        latency_ms, ruby_version FROM ticks;
    DROP TABLE ticks;
    ALTER TABLE ticks_v2 RENAME TO ticks;
    CREATE INDEX ticks_local_date ON ticks(local_date);
    CREATE UNIQUE INDEX ticks_slot_ran ON ticks(slot_key) WHERE decision = 'ran_noop'
    """,
    # v3 — S3 session scan + learned profile. Candidates carry refs + extracted text only (never excerpt text);
    # per-store message-id watermarks; memory entries tracked by content-hash ref only; one row per scan run.
    """
    ALTER TABLE candidates ADD COLUMN kind TEXT;
    ALTER TABLE candidates ADD COLUMN text TEXT;
    ALTER TABLE candidates ADD COLUMN due TEXT;
    ALTER TABLE candidates ADD COLUMN source_profile TEXT;
    ALTER TABLE candidates ADD COLUMN session_ref TEXT;
    ALTER TABLE candidates ADD COLUMN message_ref TEXT;
    ALTER TABLE candidates ADD COLUMN confidence REAL;
    ALTER TABLE candidates ADD COLUMN local_only INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE candidates ADD COLUMN scan_id TEXT;
    CREATE UNIQUE INDEX candidates_scan_ref ON candidates(item_ref) WHERE source = 'session_scan';

    ALTER TABLE learned_facts ADD COLUMN topic TEXT;
    ALTER TABLE learned_facts ADD COLUMN fact_key TEXT;
    ALTER TABLE learned_facts ADD COLUMN lane TEXT;
    ALTER TABLE learned_facts ADD COLUMN local_only INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE learned_facts ADD COLUMN updated_at TEXT;
    ALTER TABLE learned_facts ADD COLUMN superseded_by INTEGER;
    ALTER TABLE learned_facts ADD COLUMN evidence_count INTEGER NOT NULL DEFAULT 1;
    CREATE INDEX learned_facts_key ON learned_facts(fact_key);

    CREATE TABLE scan_state (
        profile TEXT PRIMARY KEY,
        watermark INTEGER,
        updated_at TEXT NOT NULL
    );

    CREATE TABLE memory_entries (
        ref TEXT PRIMARY KEY,
        profile TEXT NOT NULL,
        origin TEXT NOT NULL,
        ingested_at TEXT NOT NULL,
        facts INTEGER NOT NULL DEFAULT 0
    );

    CREATE TABLE scans (
        id INTEGER PRIMARY KEY,
        scan_id TEXT NOT NULL UNIQUE,
        started_at TEXT NOT NULL,
        finished_at TEXT,
        local_date TEXT NOT NULL,
        slot_key TEXT,
        outcome TEXT NOT NULL,
        error TEXT,
        stores TEXT,
        memory TEXT,
        candidates_added INTEGER NOT NULL DEFAULT 0,
        facts_added INTEGER NOT NULL DEFAULT 0,
        failures INTEGER NOT NULL DEFAULT 0,
        invalid_outputs INTEGER NOT NULL DEFAULT 0,
        tokens_in INTEGER NOT NULL DEFAULT 0,
        tokens_out INTEGER NOT NULL DEFAULT 0,
        latency_ms INTEGER NOT NULL DEFAULT 0,
        wait_ms INTEGER NOT NULL DEFAULT 0,
        model TEXT,
        sampler TEXT,
        ruby_version TEXT
    );
    CREATE INDEX scans_local_date ON scans(local_date);
    CREATE INDEX scans_slot ON scans(slot_key)
    """,
    # v4 — S4 judgment (shadow). New tick decisions (wake gate, model verdicts, failures, §8 skips) and run-record
    # columns; the slot-consumed unique index now covers every decision that evaluated the slot. Offers gain kind
    # (offer|question), shadow flag, trigger and prompt hash. ``wake_state`` holds the last *successfully* judged
    # gate state (``last_evaluated_hash`` and friends), one row.
    """
    CREATE TABLE ticks_v4 (
        id INTEGER PRIMARY KEY,
        tick_id TEXT NOT NULL UNIQUE,
        started_at TEXT NOT NULL,
        finished_at TEXT,
        local_date TEXT NOT NULL,
        band TEXT,
        slot_key TEXT,
        mode TEXT,
        decision TEXT NOT NULL CHECK (decision IN
            ('gated_off_band','interval_not_due','held','lease','ran_noop','skipped_source',
             'gated_silent','model_silent','offer','question','failed','skipped_busy','skipped_offline')),
        reason TEXT,
        outcome TEXT,
        source_freshness TEXT,
        coverage TEXT,
        model_artifact TEXT,
        prompt_hash TEXT,
        profile_hash TEXT,
        sampler TEXT,
        tokens_in INTEGER,
        tokens_out INTEGER,
        latency_ms INTEGER,
        ruby_version TEXT,
        snapshot_hash TEXT,
        gate TEXT,
        gate_reason TEXT,
        request_hash TEXT,
        judge_outcome TEXT,
        validator_rule TEXT,
        item_ref TEXT,
        offer_id INTEGER,
        wait_ms INTEGER,
        polls INTEGER,
        rejudged INTEGER
    );
    INSERT INTO ticks_v4 (id, tick_id, started_at, finished_at, local_date, band, slot_key, mode, decision, reason,
        outcome, source_freshness, coverage, model_artifact, prompt_hash, profile_hash, sampler, tokens_in,
        tokens_out, latency_ms, ruby_version, snapshot_hash)
        SELECT id, tick_id, started_at, finished_at, local_date, band, slot_key, mode, decision, reason, outcome,
        source_freshness, coverage, model_artifact, prompt_hash, profile_hash, sampler, tokens_in, tokens_out,
        latency_ms, ruby_version, snapshot_hash FROM ticks;
    DROP TABLE ticks;
    ALTER TABLE ticks_v4 RENAME TO ticks;
    CREATE INDEX ticks_local_date ON ticks(local_date);
    CREATE UNIQUE INDEX ticks_slot_ran ON ticks(slot_key)
        WHERE decision IN ('ran_noop','gated_silent','model_silent','offer','question');

    ALTER TABLE offers ADD COLUMN kind TEXT NOT NULL DEFAULT 'offer';
    ALTER TABLE offers ADD COLUMN shadow INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE offers ADD COLUMN trigger TEXT;
    ALTER TABLE offers ADD COLUMN prompt_hash TEXT;
    CREATE INDEX offers_created ON offers(created_at);

    CREATE TABLE wake_state (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        state TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    # v5 — S5 delivery + feedback. Deliveries carry the chat id (reaction lookup is chat + message id); one current
    # label per offer and source (a changed reaction updates it); send alerts (tag + reason only, never a body);
    # bench snapshots (records without mail bodies, 14-day retention); shadow digest items and runs.
    """
    ALTER TABLE deliveries ADD COLUMN chat_id TEXT;
    CREATE INDEX deliveries_message ON deliveries(chat_id, message_ref);
    CREATE INDEX deliveries_offer ON deliveries(offer_id);
    DELETE FROM feedback WHERE id NOT IN (SELECT max(id) FROM feedback GROUP BY offer_id, source);
    CREATE UNIQUE INDEX feedback_offer_source ON feedback(offer_id, source);

    CREATE TABLE send_alerts (
        id INTEGER PRIMARY KEY,
        tag TEXT NOT NULL,
        reason TEXT NOT NULL,
        at TEXT NOT NULL
    );
    CREATE INDEX send_alerts_at ON send_alerts(at);

    CREATE TABLE tick_snapshots (
        tick_id TEXT PRIMARY KEY,
        captured_at TEXT NOT NULL,
        band TEXT,
        records TEXT NOT NULL,
        facts TEXT NOT NULL DEFAULT '[]'
    );
    CREATE INDEX tick_snapshots_at ON tick_snapshots(captured_at);

    CREATE TABLE digest_items (
        id INTEGER PRIMARY KEY,
        local_date TEXT NOT NULL,
        kind TEXT NOT NULL CHECK (kind IN ('offer','question','model_silent','gated_silent','overflow')),
        offer_id INTEGER REFERENCES offers(id),
        tick_id TEXT,
        text TEXT NOT NULL,
        state TEXT NOT NULL CHECK (state IN ('send_claimed','confirmed','unconfirmed')),
        state_reason TEXT,
        chat_id TEXT,
        message_id TEXT,
        label TEXT CHECK (label IS NULL OR label IN ('useful','not_useful','tune','no_reaction')),
        reaction TEXT,
        labelled_at TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    CREATE UNIQUE INDEX digest_items_offer ON digest_items(offer_id) WHERE offer_id IS NOT NULL;
    CREATE UNIQUE INDEX digest_items_tick ON digest_items(tick_id) WHERE offer_id IS NULL AND tick_id IS NOT NULL;
    CREATE INDEX digest_items_message ON digest_items(chat_id, message_id);
    CREATE INDEX digest_items_created ON digest_items(created_at);

    CREATE TABLE digest_runs (
        id INTEGER PRIMARY KEY,
        local_date TEXT NOT NULL,
        trigger TEXT NOT NULL,
        started_at TEXT NOT NULL,
        finished_at TEXT,
        outcome TEXT NOT NULL,
        posted INTEGER NOT NULL DEFAULT 0,
        unconfirmed INTEGER NOT NULL DEFAULT 0,
        skipped_validator INTEGER NOT NULL DEFAULT 0,
        not_shown INTEGER NOT NULL DEFAULT 0
    );
    CREATE INDEX digest_runs_date ON digest_runs(local_date)
    """,
    # v6 — S6 clarification. ``questions``: one row per question offer (spec §11) with its normalized key, the
    # learned-profile slot it would settle (category/topic) and the asked -> answered | expired state; the answer is
    # the learned fact it produced. ``asks`` (spec §7b) gains the routing, locality and accounting columns; the
    # target's raw answer is never stored (``answer`` stays NULL).
    """
    CREATE TABLE questions (
        id INTEGER PRIMARY KEY,
        offer_id INTEGER NOT NULL UNIQUE REFERENCES offers(id),
        qkey TEXT NOT NULL,
        item_ref TEXT NOT NULL,
        lane TEXT NOT NULL CHECK (lane IN ('personal','business','work')),
        category TEXT,
        topic TEXT,
        state TEXT NOT NULL CHECK (state IN ('asked','answered','expired')),
        shadow INTEGER NOT NULL DEFAULT 0,
        asked_at TEXT NOT NULL,
        expires_at TEXT NOT NULL,
        answered_at TEXT,
        answer_fact_id INTEGER REFERENCES learned_facts(id),
        answer_via TEXT,
        updated_at TEXT NOT NULL
    );
    CREATE INDEX questions_key ON questions(qkey, asked_at);
    CREATE INDEX questions_item ON questions(item_ref, asked_at);
    CREATE INDEX questions_state ON questions(state);

    ALTER TABLE asks ADD COLUMN candidate_ref TEXT;
    ALTER TABLE asks ADD COLUMN lane TEXT;
    ALTER TABLE asks ADD COLUMN origin TEXT;
    ALTER TABLE asks ADD COLUMN mode TEXT;
    ALTER TABLE asks ADD COLUMN reason TEXT;
    ALTER TABLE asks ADD COLUMN trigger TEXT;
    ALTER TABLE asks ADD COLUMN session_id TEXT;
    ALTER TABLE asks ADD COLUMN tokens_in INTEGER;
    ALTER TABLE asks ADD COLUMN tokens_out INTEGER;
    ALTER TABLE asks ADD COLUMN cloud INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE asks ADD COLUMN seconds REAL;
    ALTER TABLE asks ADD COLUMN facts_added INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE asks ADD COLUMN verbatim_rejected INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE asks ADD COLUMN finished_at TEXT;
    CREATE INDEX asks_asked ON asks(asked_at);
    CREATE INDEX asks_candidate ON asks(candidate_ref)
    """,
    # v7 — external sidecar intake metadata, source-scoped feedback mutes, and versioned read-only exports.
    """
    ALTER TABLE candidates ADD COLUMN intake_id TEXT;
    ALTER TABLE candidates ADD COLUMN intake_source TEXT;
    ALTER TABLE candidates ADD COLUMN intake_item_ref TEXT;
    ALTER TABLE candidates ADD COLUMN intake_deadline INTEGER;
    ALTER TABLE candidates ADD COLUMN intake_live TEXT;
    ALTER TABLE candidates ADD COLUMN counts_toward_precision INTEGER NOT NULL DEFAULT 1;
    ALTER TABLE candidates ADD COLUMN mute_namespace TEXT;
    ALTER TABLE candidates ADD COLUMN detail_ref TEXT;
    CREATE UNIQUE INDEX candidates_intake_id ON candidates(intake_source, intake_id) WHERE intake_id IS NOT NULL;

    CREATE TABLE mutes (
        id INTEGER PRIMARY KEY,
        namespace TEXT NOT NULL,
        item_ref TEXT NOT NULL,
        source TEXT NOT NULL,
        muted_at TEXT NOT NULL,
        offer_id INTEGER REFERENCES offers(id),
        UNIQUE(namespace, item_ref)
    );
    CREATE INDEX mutes_namespace ON mutes(namespace);

    CREATE VIEW export_v1_candidates AS
        SELECT c.id AS candidate_id, c.source, coalesce(c.intake_item_ref, c.item_ref) AS item_ref,
               c.lane, c.kind, c.due, c.expires_at, c.status, c.created_at, c.intake_deadline AS deadline,
               c.detail_ref
        FROM candidates c
        WHERE c.lane != 'work' AND coalesce(c.local_only, 0) = 0;

    CREATE VIEW export_v1_offers AS
        SELECT o.id AS offer_id, c.source AS source, coalesce(c.intake_item_ref, o.item_ref) AS item_ref,
               coalesce(c.lane, o.lane) AS lane, o.kind, o.band, o.time_critical, o.state, o.shadow,
               o.created_at, o.updated_at, o.expires_at
        FROM offers o LEFT JOIN candidates c ON c.id = o.candidate_id
        WHERE coalesce(c.lane, '') != 'work' AND o.lane != 'work' AND coalesce(c.local_only, 0) = 0;

    CREATE VIEW export_v1_feedback AS
        SELECT c.source AS source, coalesce(c.intake_item_ref, o.item_ref) AS item_ref,
               f.label, f.reaction, f.recorded_at AS labelled_at
        FROM feedback f JOIN offers o ON o.id = f.offer_id
        JOIN candidates c ON c.id = o.candidate_id
        WHERE c.lane != 'work' AND o.lane != 'work' AND coalesce(c.local_only, 0) = 0
        UNION ALL
        SELECT c.source AS source, coalesce(c.intake_item_ref, o.item_ref) AS item_ref,
               d.label, d.reaction, d.labelled_at
        FROM digest_items d JOIN offers o ON o.id = d.offer_id
        JOIN candidates c ON c.id = o.candidate_id
        WHERE d.label IS NOT NULL AND c.lane != 'work' AND o.lane != 'work' AND coalesce(c.local_only, 0) = 0;

    CREATE VIEW export_v1_facts AS
        SELECT f.id AS fact_id, f.fact, f.category, f.topic, f.source, f.lane, f.learned_at, f.review_by,
               f.confidence, f.inferred
        FROM learned_facts f
        WHERE coalesce(f.lane, '') != 'work' AND coalesce(f.local_only, 0) = 0
    """,
    # v8 — S12 overnight dream cycle. One ``dream_runs`` row per night (window-start local date) and one
    # ``dream_stages`` row per (night, stage) — the unique pair is what makes stages resumable without double-applying
    # and caps every external stage at one run per night. ``dream_queue`` is the ranked candidate queue Prepare builds
    # for the next local day. Learned facts gain ``last_seen_at`` (set on insert / re-seen merge; consolidation never
    # moves it) and a retirement stamp + reason (decayed | contradicted | thumbs_down | secret); retired facts are not
    # active. Counts only: no stage row holds text or external stdout.
    """
    CREATE TABLE dream_runs (
        id INTEGER PRIMARY KEY,
        night TEXT NOT NULL UNIQUE,
        status TEXT NOT NULL CHECK (status IN ('waiting','running','held','done','partial','skipped')),
        reason TEXT,
        started_at TEXT,
        updated_at TEXT NOT NULL,
        finished_at TEXT,
        attempts INTEGER NOT NULL DEFAULT 0,
        wait_ms INTEGER NOT NULL DEFAULT 0,
        ruby_version TEXT
    );

    CREATE TABLE dream_stages (
        id INTEGER PRIMARY KEY,
        night TEXT NOT NULL,
        stage TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('running','done','skipped','failed','timeout','interrupted')),
        reason TEXT,
        counts TEXT,
        started_at TEXT NOT NULL,
        finished_at TEXT,
        duration_ms INTEGER,
        tokens INTEGER,
        exit_code INTEGER,
        UNIQUE(night, stage)
    );

    CREATE TABLE dream_queue (
        for_date TEXT NOT NULL,
        candidate_id INTEGER NOT NULL REFERENCES candidates(id),
        rank INTEGER NOT NULL,
        score REAL NOT NULL,
        night TEXT NOT NULL,
        PRIMARY KEY (for_date, candidate_id)
    );
    CREATE INDEX dream_queue_rank ON dream_queue(for_date, rank);

    CREATE UNIQUE INDEX candidates_dream_ref ON candidates(item_ref) WHERE source = 'dream_connect';

    ALTER TABLE learned_facts ADD COLUMN last_seen_at TEXT;
    ALTER TABLE learned_facts ADD COLUMN retired_at TEXT;
    ALTER TABLE learned_facts ADD COLUMN retired_reason TEXT;
    UPDATE learned_facts SET last_seen_at = coalesce(updated_at, learned_at)
    """,
    # v9 — v0.11 live-mode safety. ``safety_events``: every automatic stop (HOLD + shadow) and step-down (shadow)
    # with a fixed condition code and a counts-only ``detail`` JSON (never message text). ``deliveries.onboarding``:
    # 1 = this live text carried the one-time onboarding line, 0 = it did not (new rows always set it explicitly),
    # 2 = delivery history from before v0.11 (the column default, so existing live users are never onboarded again).
    """
    CREATE TABLE safety_events (
        id INTEGER PRIMARY KEY,
        at TEXT NOT NULL,
        kind TEXT NOT NULL CHECK (kind IN ('stop','step_down')),
        condition TEXT NOT NULL,
        ref TEXT,
        detail TEXT
    );
    CREATE INDEX safety_events_at ON safety_events(at);

    ALTER TABLE deliveries ADD COLUMN onboarding INTEGER NOT NULL DEFAULT 2
    """,
    # v10 — S10 acting. ``action_levels``: the current level per allowlisted action type (no row = ``practice``);
    # every change (rubyctl, automatic level-down, violation) is one ``level_history`` row with who/when/why and the
    # eligibility stats behind it. ``proposals``: one row per thing Ruby proposed to do, with the level it ran at,
    # the hands request id / undo token, and a ``plan`` of task ids, fingerprints and dates only (never task text).
    # Counts only elsewhere. (0.12.0 also carried two columns for a behaviour-specific path; v11 drops them.)
    """
    CREATE TABLE action_levels (
        action_type TEXT PRIMARY KEY,
        level TEXT NOT NULL CHECK (level IN ('practice','ask','act')),
        set_by TEXT NOT NULL,
        set_at TEXT NOT NULL,
        reason TEXT
    );

    CREATE TABLE level_history (
        id INTEGER PRIMARY KEY,
        action_type TEXT NOT NULL,
        from_level TEXT NOT NULL,
        to_level TEXT NOT NULL,
        by TEXT NOT NULL,
        at TEXT NOT NULL,
        reason TEXT,
        override INTEGER NOT NULL DEFAULT 0,
        stats TEXT
    );
    CREATE INDEX level_history_type ON level_history(action_type, at);

    CREATE TABLE proposals (
        id INTEGER PRIMARY KEY,
        kind TEXT NOT NULL,
        action_type TEXT NOT NULL,
        level TEXT NOT NULL CHECK (level IN ('practice','ask','act')),
        local_date TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('practiced','offered','declined','requested','blocked','executed',
            'rejected','refused','failed','undo_requested','undone','undo_refused','expired','violation')),
        code TEXT,
        origin_lane TEXT NOT NULL,
        task_count INTEGER NOT NULL DEFAULT 0,
        work_count INTEGER NOT NULL DEFAULT 0,
        kept_count INTEGER NOT NULL DEFAULT 0,
        plan TEXT NOT NULL,
        offer_id INTEGER REFERENCES offers(id),
        report_offer_id INTEGER REFERENCES offers(id),
        request_id TEXT UNIQUE,
        undo_token TEXT,
        undo_expires_at TEXT,
        undo_request_id TEXT,
        report_due INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        executed_at TEXT,
        undone_at TEXT
    );
    CREATE INDEX proposals_kind_date ON proposals(kind, local_date);
    CREATE INDEX proposals_offer ON proposals(offer_id);
    CREATE INDEX proposals_report ON proposals(report_offer_id);
    CREATE INDEX proposals_status ON proposals(status)
    """,
    # v11 — S10 repair (0.12.1): proposals are generic. They come only from a judged offer's ``proposed_action``
    # (``kind = 'judge'``) or a dream-connect candidate's stored one (``kind = 'dream_connect'``, ``candidate_id``);
    # ``reason_ref`` is the record ref that motivated it. Forward-only data migration: the behaviour-specific
    # ``work_count`` / ``kept_count`` columns and the per-kind-per-day index are dropped; rows from 0.12.0 keep their
    # level / status / plan / undo fields and get ``kind = 'legacy'`` (still counted in levels, eligibility and
    # metrics). ``ticks.action_outcome``: what happened to a judged offer's proposed action (practice | ask |
    # act:<outcome> | rejected:<code>), codes only.
    """
    DROP INDEX proposals_kind_date;
    ALTER TABLE proposals DROP COLUMN work_count;
    ALTER TABLE proposals DROP COLUMN kept_count;
    ALTER TABLE proposals ADD COLUMN reason_ref TEXT;
    ALTER TABLE proposals ADD COLUMN candidate_id INTEGER;
    UPDATE proposals SET kind = 'legacy' WHERE kind NOT IN ('judge', 'dream_connect');
    CREATE INDEX proposals_type_created ON proposals(action_type, created_at);
    ALTER TABLE ticks ADD COLUMN action_outcome TEXT
    """,
    # v12 — S13 (0.13.0) learned need-patterns (``ruby.patterns``): generic, content-free pattern library + idempotent
    # evidence log + which patterns an offer used; shipped packs imported once by sha256. Offers also record the item's
    # source and native, content-free key (harness seam ``export_v1_offer_items``).
    """
    CREATE TABLE patterns (
        id TEXT PRIMARY KEY,
        signals TEXT NOT NULL,
        need_type TEXT NOT NULL,
        offer_shape TEXT NOT NULL,
        action_type TEXT,
        lane_scope TEXT NOT NULL,
        origin TEXT NOT NULL CHECK (origin IN ('gym','live')),
        status TEXT NOT NULL CHECK (status IN ('candidate','active','retired')),
        confidence REAL NOT NULL,
        useful INTEGER NOT NULL DEFAULT 0,
        not_useful INTEGER NOT NULL DEFAULT 0,
        ignored INTEGER NOT NULL DEFAULT 0,
        missed INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        retired_reason TEXT
    );
    CREATE INDEX patterns_status ON patterns(status);
    CREATE TABLE pattern_events (
        id INTEGER PRIMARY KEY,
        pattern_id TEXT NOT NULL REFERENCES patterns(id),
        evidence_key TEXT NOT NULL,
        label TEXT NOT NULL CHECK (label IN ('useful','not_useful','ignored','missed')),
        at TEXT NOT NULL,
        UNIQUE (pattern_id, evidence_key)
    );
    CREATE TABLE offer_patterns (
        offer_id INTEGER NOT NULL REFERENCES offers(id),
        pattern_id TEXT NOT NULL REFERENCES patterns(id),
        PRIMARY KEY (offer_id, pattern_id)
    );
    CREATE TABLE pattern_packs (
        sha256 TEXT PRIMARY KEY,
        name TEXT,
        imported_at TEXT NOT NULL,
        n INTEGER NOT NULL DEFAULT 0
    );
    ALTER TABLE offers ADD COLUMN item_source TEXT;
    ALTER TABLE offers ADD COLUMN item_key TEXT;
    CREATE VIEW export_v1_offer_items AS
        SELECT o.id AS offer_id, o.item_ref, o.item_source, o.item_key,
               (SELECT group_concat(p.pattern_id, ',') FROM offer_patterns p WHERE p.offer_id = o.id) AS pattern_ids
        FROM offers o
    """,
    # v13 — S13.1 (0.13.1) per-topic cooldown (spec §7, ``ruby.cooldown``): one row per (offering tick, cited topic
    # ref) for every offer that reached the user (live: a claimed / confirmed / unconfirmed send; shadow: a prepared
    # shadow offer; act: a requested hands action). ``state`` is text-free JSON ``{"h": <16-hex decision hash>,
    # "b": [deadline buckets]}`` of the cited record at offer time; feedback mutes are derived from ``feedback``.
    """
    CREATE TABLE offer_topics (
        id INTEGER PRIMARY KEY,
        tick_id TEXT NOT NULL,
        offer_id INTEGER REFERENCES offers(id),
        topic TEXT NOT NULL,
        state TEXT NOT NULL DEFAULT '{}',
        shadow INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL,
        UNIQUE (tick_id, topic)
    );
    CREATE INDEX offer_topics_topic ON offer_topics(topic, created_at)
    """,
    # v14 — S14 (0.14.0) change observation (spec §17, ``ruby.changes``): per-item due / priority / project history of
    # tracked (non-recurring personal / business Todoist) items with a deferral counter; the observe watermark; daily
    # self-change counts (read by a later weekly audit). Text-free: refs, dates, counts, enums, one 12-hex hash. A
    # feedback mute is not stored here; it is always read from the generic cooldown tables (``ruby.cooldown``).
    """
    CREATE TABLE item_history (
        ref TEXT PRIMARY KEY,
        source TEXT NOT NULL CHECK (source IN ('todoist')),
        lane TEXT NOT NULL CHECK (lane IN ('personal','business')),
        first_seen TEXT NOT NULL,
        last_seen TEXT NOT NULL,
        last_due TEXT,
        last_priority TEXT,
        last_group TEXT,
        deferrals INTEGER NOT NULL DEFAULT 0,
        last_deferred_at TEXT,
        ruby_moves INTEGER NOT NULL DEFAULT 0
    );
    CREATE INDEX item_history_deferrals ON item_history(deferrals);
    CREATE TABLE change_state (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        watermark TEXT,
        updated_at TEXT NOT NULL
    );
    CREATE TABLE self_changes (
        local_date TEXT NOT NULL,
        change_kind TEXT NOT NULL,
        detail TEXT NOT NULL DEFAULT '',
        lane TEXT NOT NULL CHECK (lane IN ('personal','business','work')),
        actor TEXT NOT NULL CHECK (actor IN ('outside','ruby')),
        events INTEGER NOT NULL DEFAULT 0,
        items INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (local_date, change_kind, detail, lane, actor)
    )
    """,
    # v15 — S14.1 (0.14.1) prompt budget telemetry on ticks, counts only: records offered to the prompt / rendered /
    # omitted (+ a per-source omitted-count JSON object keyed by source name) and the learned-profile facts total /
    # shown and rendered profile characters.
    """
    ALTER TABLE ticks ADD COLUMN records_total INTEGER;
    ALTER TABLE ticks ADD COLUMN records_shown INTEGER;
    ALTER TABLE ticks ADD COLUMN prompt_dropped INTEGER;
    ALTER TABLE ticks ADD COLUMN dropped_by_source TEXT;
    ALTER TABLE ticks ADD COLUMN profile_facts_total INTEGER;
    ALTER TABLE ticks ADD COLUMN profile_facts_shown INTEGER;
    ALTER TABLE ticks ADD COLUMN profile_chars INTEGER
    """,
    # v16 — S14.3 (0.14.3) transient-offline telemetry on ticks, counts only: offline polls re-tried before the
    # outcome and completions re-sent once after a transport error before any response.
    """
    ALTER TABLE ticks ADD COLUMN offline_retries INTEGER;
    ALTER TABLE ticks ADD COLUMN transport_retries INTEGER
    """,
    # v17 — S14.4 (0.14.4) follow-through (spec §7, ``ruby.threads`` / ``ruby.commitments``). ``commitments``: one row
    # per offer that asked "when will you get to it?" (``asked``) and the user's answer — a parsed local time
    # (``open``, ``due_at``), ``done``, or an ``unparsed`` reply — then ``kept`` (the item closed before ``due_at``),
    # ``missed`` (the one check-in was sent, ``checkin_offer_id``), ``done``, or ``expired`` (asked / unparsed with no
    # usable answer within 72 h); ``reply`` is the user's own short reply
    # (never stored for a WORK-lane item). ``thread_items``: when a cited item left / came back to its source (reopen
    # lifts an acknowledgement). Ticks gain counts only: thread items / chars in the prompt and whether the offer was a
    # follow-up on an earlier one.
    """
    CREATE TABLE commitments (
        id INTEGER PRIMARY KEY,
        offer_id INTEGER NOT NULL REFERENCES offers(id),
        item_ref TEXT NOT NULL,
        lane TEXT NOT NULL CHECK (lane IN ('personal','business','work')),
        shadow INTEGER NOT NULL DEFAULT 0,
        state TEXT NOT NULL CHECK (state IN ('asked','open','unparsed','kept','missed','done','expired')),
        reply TEXT,
        due_at TEXT,
        candidate_id INTEGER,
        checkin_offer_id INTEGER,
        rescheduled INTEGER NOT NULL DEFAULT 0,
        asked_at TEXT NOT NULL,
        replied_at TEXT,
        closed_at TEXT,
        updated_at TEXT NOT NULL
    );
    CREATE INDEX commitments_item ON commitments(item_ref, state);
    CREATE TABLE thread_items (
        ref TEXT PRIMARY KEY,
        last_seen TEXT,
        gone_at TEXT,
        reopened_at TEXT
    );
    ALTER TABLE ticks ADD COLUMN thread_items_shown INTEGER;
    ALTER TABLE ticks ADD COLUMN thread_chars INTEGER;
    ALTER TABLE ticks ADD COLUMN followup INTEGER
    """,
    # v18 — S15a (0.15.0) Daily Rhythm (``ruby.rhythm``, contract docs/design/s15-rhythm-contract.md). ``rhythm_runs``:
    # one row per evaluated slot run (brief / midday / wrap) with outcome, silent reason, counts, a text-free brief
    # baseline (``ref -> {n: clock-free decision hash, b: escalation buckets}``), live delivery state, the per-slot
    # label, and the rendered text / body (like ``offers.text``). ``rhythm_items``: one row per shown item (refs,
    # lane, done / slid / item, native source key). ``rhythm_mutes``: auto-mute per slot (cleared by unmute).
    # Ticks gain the run's slot / outcome / item count / silent reason. ``digest_items`` is rebuilt (SQLite cannot
    # alter a CHECK) to admit kind ``rhythm`` with ``rhythm_run_id``; rows and indexes are kept and
    # ``export_v1_feedback`` (which reads it) is recreated unchanged. Two read-only harness views (seam #8).
    """
    CREATE TABLE rhythm_runs (
        id INTEGER PRIMARY KEY,
        run_id TEXT NOT NULL UNIQUE,
        tick_id TEXT,
        local_date TEXT NOT NULL,
        slot TEXT NOT NULL CHECK (slot IN ('brief','midday','wrap')),
        day_type TEXT NOT NULL CHECK (day_type IN ('weekday','weekend')),
        scheduled_for TEXT,
        mode TEXT NOT NULL CHECK (mode IN ('shadow','live')),
        outcome TEXT NOT NULL CHECK (outcome IN
            ('running','sent','unconfirmed','shadow','silent','failed','refused')),
        silent_reason TEXT,
        reason TEXT,
        consumed INTEGER NOT NULL DEFAULT 0,
        items_proposed INTEGER NOT NULL DEFAULT 0,
        items_shown INTEGER NOT NULL DEFAULT 0,
        items TEXT NOT NULL DEFAULT '[]',
        dropped TEXT NOT NULL DEFAULT '{}',
        clear_day INTEGER NOT NULL DEFAULT 0,
        suggestion INTEGER NOT NULL DEFAULT 0,
        records_shown INTEGER,
        changed_records INTEGER,
        baseline TEXT,
        prompt_version TEXT,
        prompt_hash TEXT,
        request_hash TEXT,
        model TEXT,
        tokens_in INTEGER,
        tokens_out INTEGER,
        latency_ms INTEGER,
        state TEXT CHECK (state IS NULL OR state IN ('send_claimed','confirmed','unconfirmed')),
        chat_id TEXT,
        message_id TEXT,
        label TEXT CHECK (label IS NULL OR label IN ('useful','not_useful','tune','no_reaction')),
        reaction TEXT,
        labelled_at TEXT,
        text TEXT,
        body TEXT,
        created_at TEXT NOT NULL,
        finished_at TEXT,
        ruby_version TEXT
    );
    CREATE INDEX rhythm_runs_day ON rhythm_runs(local_date, slot);
    CREATE INDEX rhythm_runs_message ON rhythm_runs(chat_id, message_id);
    CREATE TABLE rhythm_items (
        id INTEGER PRIMARY KEY,
        run_id TEXT NOT NULL,
        pos INTEGER NOT NULL,
        item_ref TEXT NOT NULL,
        lane TEXT NOT NULL CHECK (lane IN ('personal','business','work')),
        status TEXT NOT NULL CHECK (status IN ('item','done','slid')),
        item_source TEXT,
        item_key TEXT,
        local_only INTEGER NOT NULL DEFAULT 0,
        UNIQUE (run_id, pos)
    );
    CREATE TABLE rhythm_mutes (
        id INTEGER PRIMARY KEY,
        slot TEXT NOT NULL CHECK (slot IN ('brief','midday','wrap')),
        muted_at TEXT NOT NULL,
        notified_at TEXT,
        cleared_at TEXT,
        detail TEXT
    );
    CREATE INDEX rhythm_mutes_slot ON rhythm_mutes(slot, cleared_at);
    ALTER TABLE ticks ADD COLUMN rhythm_slot TEXT;
    ALTER TABLE ticks ADD COLUMN rhythm_outcome TEXT;
    ALTER TABLE ticks ADD COLUMN rhythm_items INTEGER;
    ALTER TABLE ticks ADD COLUMN rhythm_silent_reason TEXT;

    DROP VIEW export_v1_feedback;
    CREATE TABLE digest_items_v18 (
        id INTEGER PRIMARY KEY,
        local_date TEXT NOT NULL,
        kind TEXT NOT NULL CHECK (kind IN ('offer','question','model_silent','gated_silent','overflow','rhythm')),
        offer_id INTEGER REFERENCES offers(id),
        tick_id TEXT,
        text TEXT NOT NULL,
        state TEXT NOT NULL CHECK (state IN ('send_claimed','confirmed','unconfirmed')),
        state_reason TEXT,
        chat_id TEXT,
        message_id TEXT,
        label TEXT CHECK (label IS NULL OR label IN ('useful','not_useful','tune','no_reaction')),
        reaction TEXT,
        labelled_at TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        rhythm_run_id INTEGER REFERENCES rhythm_runs(id)
    );
    INSERT INTO digest_items_v18 (id, local_date, kind, offer_id, tick_id, text, state, state_reason, chat_id,
        message_id, label, reaction, labelled_at, created_at, updated_at)
        SELECT id, local_date, kind, offer_id, tick_id, text, state, state_reason, chat_id, message_id, label,
        reaction, labelled_at, created_at, updated_at FROM digest_items;
    DROP TABLE digest_items;
    ALTER TABLE digest_items_v18 RENAME TO digest_items;
    CREATE UNIQUE INDEX digest_items_offer ON digest_items(offer_id) WHERE offer_id IS NOT NULL;
    CREATE UNIQUE INDEX digest_items_tick ON digest_items(tick_id) WHERE offer_id IS NULL AND tick_id IS NOT NULL;
    CREATE UNIQUE INDEX digest_items_rhythm ON digest_items(rhythm_run_id) WHERE rhythm_run_id IS NOT NULL;
    CREATE INDEX digest_items_message ON digest_items(chat_id, message_id);
    CREATE INDEX digest_items_created ON digest_items(created_at);
    CREATE VIEW export_v1_feedback AS
        SELECT c.source AS source, coalesce(c.intake_item_ref, o.item_ref) AS item_ref,
               f.label, f.reaction, f.recorded_at AS labelled_at
        FROM feedback f JOIN offers o ON o.id = f.offer_id
        JOIN candidates c ON c.id = o.candidate_id
        WHERE c.lane != 'work' AND o.lane != 'work' AND coalesce(c.local_only, 0) = 0
        UNION ALL
        SELECT c.source AS source, coalesce(c.intake_item_ref, o.item_ref) AS item_ref,
               d.label, d.reaction, d.labelled_at
        FROM digest_items d JOIN offers o ON o.id = d.offer_id
        JOIN candidates c ON c.id = o.candidate_id
        WHERE d.label IS NOT NULL AND c.lane != 'work' AND o.lane != 'work' AND coalesce(c.local_only, 0) = 0;

    CREATE VIEW export_v1_rhythm_runs AS
        SELECT r.run_id, r.local_date, r.slot, r.day_type, r.mode, r.outcome, r.silent_reason, r.items_shown,
               r.clear_day, r.suggestion, r.label, r.created_at
        FROM rhythm_runs r;
    CREATE VIEW export_v1_rhythm_items AS
        SELECT i.run_id, r.local_date, r.slot, i.pos, i.item_ref, i.item_source, i.item_key, i.status, i.lane
        FROM rhythm_items i JOIN rhythm_runs r ON r.run_id = i.run_id
        WHERE i.lane != 'work' AND i.local_only = 0
    """,
    # v19 — S16b (0.16.0) Day Driver in SHADOW (``ruby.dayplan``, contract docs/design/s16-dayplan-contract.md).
    # ``day_plans``: one row per plan attempt at the brief slot (outcome, counts, rejects / unplaced, model telemetry,
    # back-off state). ``day_blocks``: one row per placed block (ref, lane, pointer flag, title — NULL when
    # pointer-only — current / planned times, state, slips, pending question). ``day_events``: the shadow action log
    # (plan / would-ping / would-request rows; suppressed pings keep their cap reason). Ticks gain counts only.
    # ``digest_items`` is rebuilt again (CHECK) to admit kind ``dayplan`` with ``day_plan_id``; rows and indexes are
    # kept and ``export_v1_feedback`` is recreated unchanged.
    """
    CREATE TABLE day_plans (
        id INTEGER PRIMARY KEY,
        plan_id TEXT NOT NULL UNIQUE,
        local_date TEXT NOT NULL,
        day_type TEXT NOT NULL CHECK (day_type IN ('weekday','weekend')),
        mode TEXT NOT NULL CHECK (mode IN ('shadow')),
        outcome TEXT NOT NULL CHECK (outcome IN ('running','planned','empty','failed')),
        reason TEXT,
        tick_id TEXT,
        items_proposed INTEGER NOT NULL DEFAULT 0,
        items_valid INTEGER NOT NULL DEFAULT 0,
        rejects TEXT NOT NULL DEFAULT '[]',
        unplaced TEXT NOT NULL DEFAULT '[]',
        blocks_planned INTEGER NOT NULL DEFAULT 0,
        records_shown INTEGER,
        prompt_version TEXT,
        prompt_hash TEXT,
        request_hash TEXT,
        model TEXT,
        tokens_in INTEGER,
        tokens_out INTEGER,
        latency_ms INTEGER,
        backoff_at TEXT,
        backoff_budget INTEGER,
        busy TEXT,
        created_at TEXT NOT NULL,
        finished_at TEXT,
        ruby_version TEXT
    );
    CREATE INDEX day_plans_day ON day_plans(local_date, outcome);
    CREATE TABLE day_blocks (
        id INTEGER PRIMARY KEY,
        block_id TEXT NOT NULL UNIQUE,
        plan_id TEXT NOT NULL REFERENCES day_plans(plan_id),
        local_date TEXT NOT NULL,
        ref TEXT NOT NULL,
        lane TEXT NOT NULL CHECK (lane IN ('personal','business','work')),
        pointer_only INTEGER NOT NULL DEFAULT 0,
        title TEXT,
        why TEXT,
        part INTEGER NOT NULL DEFAULT 1,
        parts INTEGER NOT NULL DEFAULT 1,
        est_minutes INTEGER,
        energy TEXT,
        must_today INTEGER NOT NULL DEFAULT 0,
        planned_start TEXT NOT NULL,
        planned_end TEXT NOT NULL,
        start TEXT NOT NULL,
        end TEXT NOT NULL,
        state TEXT NOT NULL CHECK (state IN ('planned','done','dropped','pushed','left','escalated')),
        slips INTEGER NOT NULL DEFAULT 0,
        moves INTEGER NOT NULL DEFAULT 0,
        nudged_at TEXT,
        checked_at TEXT,
        check_event_id INTEGER,
        check_kind TEXT CHECK (check_kind IS NULL OR check_kind IN ('end_check','ask_shape')),
        done_at TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        CHECK (pointer_only = 0 OR (title IS NULL AND why IS NULL))
    );
    CREATE INDEX day_blocks_plan ON day_blocks(plan_id, state, start);
    CREATE TABLE day_events (
        id INTEGER PRIMARY KEY,
        local_date TEXT NOT NULL,
        plan_id TEXT NOT NULL,
        block_id TEXT,
        kind TEXT NOT NULL CHECK (kind IN ('plan','ping','request')),
        ping_kind TEXT CHECK (ping_kind IS NULL OR ping_kind IN ('start_nudge','end_check','ask_shape')),
        outcome TEXT NOT NULL CHECK (outcome IN ('would','suppressed','logged')),
        reason TEXT,
        action TEXT CHECK (action IS NULL OR action IN ('calendar.block.move','calendar.block.complete',
            'calendar.block.remove','todoist.reschedule')),
        ref TEXT,
        start TEXT,
        end TEXT,
        due TEXT,
        calendar TEXT,
        target TEXT,
        title_policy TEXT,
        title TEXT,
        text TEXT,
        blocks TEXT,
        unplaced TEXT,
        shadow INTEGER NOT NULL DEFAULT 1 CHECK (shadow = 1),
        mode TEXT NOT NULL,
        reply TEXT,
        replied_at TEXT,
        ignored_at TEXT,
        at TEXT NOT NULL
    );
    CREATE INDEX day_events_day ON day_events(local_date, kind, outcome);
    CREATE INDEX day_events_plan ON day_events(plan_id);
    CREATE INDEX day_events_ref ON day_events(ref, kind);
    ALTER TABLE ticks ADD COLUMN dayplan_plan TEXT;
    ALTER TABLE ticks ADD COLUMN dayplan_pings INTEGER;
    ALTER TABLE ticks ADD COLUMN dayplan_suppressed INTEGER;
    ALTER TABLE ticks ADD COLUMN dayplan_moves INTEGER;

    DROP VIEW export_v1_feedback;
    CREATE TABLE digest_items_v19 (
        id INTEGER PRIMARY KEY,
        local_date TEXT NOT NULL,
        kind TEXT NOT NULL CHECK (kind IN ('offer','question','model_silent','gated_silent','overflow','rhythm',
            'dayplan')),
        offer_id INTEGER REFERENCES offers(id),
        tick_id TEXT,
        text TEXT NOT NULL,
        state TEXT NOT NULL CHECK (state IN ('send_claimed','confirmed','unconfirmed')),
        state_reason TEXT,
        chat_id TEXT,
        message_id TEXT,
        label TEXT CHECK (label IS NULL OR label IN ('useful','not_useful','tune','no_reaction')),
        reaction TEXT,
        labelled_at TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        rhythm_run_id INTEGER REFERENCES rhythm_runs(id),
        day_plan_id INTEGER REFERENCES day_plans(id)
    );
    INSERT INTO digest_items_v19 (id, local_date, kind, offer_id, tick_id, text, state, state_reason, chat_id,
        message_id, label, reaction, labelled_at, created_at, updated_at, rhythm_run_id)
        SELECT id, local_date, kind, offer_id, tick_id, text, state, state_reason, chat_id, message_id, label,
        reaction, labelled_at, created_at, updated_at, rhythm_run_id FROM digest_items;
    DROP TABLE digest_items;
    ALTER TABLE digest_items_v19 RENAME TO digest_items;
    CREATE UNIQUE INDEX digest_items_offer ON digest_items(offer_id) WHERE offer_id IS NOT NULL;
    CREATE UNIQUE INDEX digest_items_tick ON digest_items(tick_id) WHERE offer_id IS NULL AND tick_id IS NOT NULL;
    CREATE UNIQUE INDEX digest_items_rhythm ON digest_items(rhythm_run_id) WHERE rhythm_run_id IS NOT NULL;
    CREATE UNIQUE INDEX digest_items_dayplan ON digest_items(day_plan_id) WHERE day_plan_id IS NOT NULL;
    CREATE INDEX digest_items_message ON digest_items(chat_id, message_id);
    CREATE INDEX digest_items_created ON digest_items(created_at);
    CREATE VIEW export_v1_feedback AS
        SELECT c.source AS source, coalesce(c.intake_item_ref, o.item_ref) AS item_ref,
               f.label, f.reaction, f.recorded_at AS labelled_at
        FROM feedback f JOIN offers o ON o.id = f.offer_id
        JOIN candidates c ON c.id = o.candidate_id
        WHERE c.lane != 'work' AND o.lane != 'work' AND coalesce(c.local_only, 0) = 0
        UNION ALL
        SELECT c.source AS source, coalesce(c.intake_item_ref, o.item_ref) AS item_ref,
               d.label, d.reaction, d.labelled_at
        FROM digest_items d JOIN offers o ON o.id = d.offer_id
        JOIN candidates c ON c.id = o.candidate_id
        WHERE d.label IS NOT NULL AND c.lane != 'work' AND o.lane != 'work' AND coalesce(c.local_only, 0) = 0
    """,
    # v20 — S16c (0.17.0) Day Driver LIVE at level ask. ``day_plans`` admits mode ``live`` and records the 👍 / 👎 on
    # the plan message; ``day_events`` admits live outcomes (sent / unconfirmed / send_claimed / refused for pings;
    # requested / blocked / skipped for requests), the ``plan_offer`` ping, the executor's ``create`` / ``mark_done``
    # actions, the Telegram message id, the queue request id and its text-free response (status, code, undo token),
    # and the hands proposal id. ``day_blocks`` gains the calendar state of the block and the Todoist drift
    # fingerprint last seen. Both tables are rebuilt (CHECK constraints); every row is kept.
    """
    CREATE TABLE day_plans_v20 (
        id INTEGER PRIMARY KEY,
        plan_id TEXT NOT NULL UNIQUE,
        local_date TEXT NOT NULL,
        day_type TEXT NOT NULL CHECK (day_type IN ('weekday','weekend')),
        mode TEXT NOT NULL CHECK (mode IN ('shadow','live')),
        outcome TEXT NOT NULL CHECK (outcome IN ('running','planned','empty','failed')),
        reason TEXT,
        tick_id TEXT,
        items_proposed INTEGER NOT NULL DEFAULT 0,
        items_valid INTEGER NOT NULL DEFAULT 0,
        rejects TEXT NOT NULL DEFAULT '[]',
        unplaced TEXT NOT NULL DEFAULT '[]',
        blocks_planned INTEGER NOT NULL DEFAULT 0,
        records_shown INTEGER,
        prompt_version TEXT,
        prompt_hash TEXT,
        request_hash TEXT,
        model TEXT,
        tokens_in INTEGER,
        tokens_out INTEGER,
        latency_ms INTEGER,
        backoff_at TEXT,
        backoff_budget INTEGER,
        busy TEXT,
        created_at TEXT NOT NULL,
        finished_at TEXT,
        ruby_version TEXT,
        accepted_at TEXT,
        declined_at TEXT
    );
    INSERT INTO day_plans_v20 (id, plan_id, local_date, day_type, mode, outcome, reason, tick_id, items_proposed,
        items_valid, rejects, unplaced, blocks_planned, records_shown, prompt_version, prompt_hash, request_hash, model,
        tokens_in, tokens_out, latency_ms, backoff_at, backoff_budget, busy, created_at, finished_at, ruby_version)
        SELECT id, plan_id, local_date, day_type, mode, outcome, reason, tick_id, items_proposed, items_valid, rejects,
        unplaced, blocks_planned, records_shown, prompt_version, prompt_hash, request_hash, model, tokens_in,
        tokens_out, latency_ms, backoff_at, backoff_budget, busy, created_at, finished_at, ruby_version
        FROM day_plans;
    DROP TABLE day_plans;
    ALTER TABLE day_plans_v20 RENAME TO day_plans;
    CREATE INDEX day_plans_day ON day_plans(local_date, outcome);
    CREATE TABLE day_events_v20 (
        id INTEGER PRIMARY KEY,
        local_date TEXT NOT NULL,
        plan_id TEXT NOT NULL,
        block_id TEXT,
        kind TEXT NOT NULL CHECK (kind IN ('plan','ping','request')),
        ping_kind TEXT CHECK (ping_kind IS NULL OR ping_kind IN ('plan_offer','start_nudge','end_check','ask_shape')),
        outcome TEXT NOT NULL CHECK (outcome IN ('would','suppressed','logged','send_claimed','sent','unconfirmed',
            'refused','requested','blocked','skipped')),
        reason TEXT,
        action TEXT CHECK (action IS NULL OR action IN ('calendar.block.create','calendar.block.move',
            'calendar.block.complete','calendar.block.remove','todoist.reschedule')),
        ref TEXT,
        start TEXT,
        end TEXT,
        due TEXT,
        calendar TEXT,
        target TEXT,
        title_policy TEXT,
        title TEXT,
        text TEXT,
        blocks TEXT,
        unplaced TEXT,
        shadow INTEGER NOT NULL DEFAULT 1 CHECK (shadow IN (0, 1)),
        mode TEXT NOT NULL,
        reply TEXT,
        replied_at TEXT,
        ignored_at TEXT,
        at TEXT NOT NULL,
        chat_id TEXT,
        message_id TEXT,
        request_id TEXT,
        status TEXT CHECK (status IS NULL OR status IN ('executed','undone','rejected','refused','failed')),
        code TEXT,
        undo_token TEXT,
        undo_expires_at TEXT,
        proposal_id INTEGER
    );
    INSERT INTO day_events_v20 (id, local_date, plan_id, block_id, kind, ping_kind, outcome, reason, action, ref, start,
        end, due, calendar, target, title_policy, title, text, blocks, unplaced, shadow, mode, reply, replied_at,
        ignored_at, at)
        SELECT id, local_date, plan_id, block_id, kind, ping_kind, outcome, reason, action, ref, start, end, due,
        calendar, target, title_policy, title, text, blocks, unplaced, shadow, mode, reply, replied_at, ignored_at, at
        FROM day_events;
    DROP TABLE day_events;
    ALTER TABLE day_events_v20 RENAME TO day_events;
    CREATE INDEX day_events_day ON day_events(local_date, kind, outcome);
    CREATE INDEX day_events_plan ON day_events(plan_id);
    CREATE INDEX day_events_ref ON day_events(ref, kind);
    CREATE INDEX day_events_message ON day_events(chat_id, message_id);
    CREATE INDEX day_events_request ON day_events(request_id);
    ALTER TABLE day_blocks ADD COLUMN cal TEXT CHECK (cal IS NULL OR cal IN ('requested','on','failed','removed'));
    ALTER TABLE day_blocks ADD COLUMN fp TEXT
    """,
    # v21 — S17 (0.18.0) executor authority + phone control. ``proposals`` record their provenance
    # (``evidence_sources`` JSON list, ``taint`` none|external; NULL on older rows reads as external). ``send_ledger``:
    # one row per real outbound text on any surface (counts only, never text) for the global budget; reserved kinds
    # (brief / plan / digest, one each per local day) and command confirmations carry ``counted = 0``.
    # ``control_events``: phone stop / stop today / pause / resume (ids only). ``grants_issued``: every grant Ruby's
    # agent-free issuer wrote (ids only). ``day_events.plan_sha``: the exact block set the plan message showed.
    """
    ALTER TABLE proposals ADD COLUMN evidence_sources TEXT;
    ALTER TABLE proposals ADD COLUMN taint TEXT CHECK (taint IS NULL OR taint IN ('none','external'));
    CREATE TABLE send_ledger (
        id INTEGER PRIMARY KEY,
        at TEXT NOT NULL,
        local_date TEXT NOT NULL,
        surface TEXT NOT NULL,
        kind TEXT NOT NULL,
        counted INTEGER NOT NULL CHECK (counted IN (0, 1)),
        ref TEXT
    );
    CREATE INDEX send_ledger_day ON send_ledger(local_date, kind);
    CREATE INDEX send_ledger_at ON send_ledger(at);
    CREATE TABLE control_events (
        id INTEGER PRIMARY KEY,
        at TEXT NOT NULL,
        command TEXT NOT NULL,
        outcome TEXT NOT NULL,
        chat_id TEXT,
        message_id TEXT,
        user_id TEXT,
        stop_id TEXT,
        expires_at TEXT
    );
    CREATE TABLE grants_issued (
        id INTEGER PRIMARY KEY,
        grant_id TEXT NOT NULL UNIQUE,
        request_id TEXT NOT NULL,
        action_type TEXT NOT NULL,
        queue TEXT NOT NULL CHECK (queue IN ('hands','calendar')),
        issued_at TEXT NOT NULL,
        expires_at TEXT NOT NULL,
        chat_id TEXT NOT NULL,
        message_id TEXT NOT NULL,
        user_id TEXT NOT NULL
    );
    CREATE INDEX grants_issued_request ON grants_issued(request_id);
    ALTER TABLE day_events ADD COLUMN plan_sha TEXT
    """,
    # v22 — S17 R6 (0.18.1): each day block keeps the provenance of the task record it was planned from
    # (``evidence_sources`` JSON list from the collector; NULL / malformed reads as ``unknown`` = taint external).
    """
    ALTER TABLE day_blocks ADD COLUMN evidence_sources TEXT
    """,
    # v23 — S17 R7 (0.18.2): the Day Driver's conflict question (``conflict_ask``: a busy meeting landed on Ruby
    # blocks with no allowed slot left today; the exact reply ``remove`` to it is the only way they are removed).
    # SQLite cannot widen a CHECK in place: ``day_events`` is rebuilt with every v22 column and row unchanged.
    """
    CREATE TABLE day_events_v23 (
        id INTEGER PRIMARY KEY,
        local_date TEXT NOT NULL,
        plan_id TEXT NOT NULL,
        block_id TEXT,
        kind TEXT NOT NULL CHECK (kind IN ('plan','ping','request')),
        ping_kind TEXT CHECK (ping_kind IS NULL OR ping_kind IN ('plan_offer','start_nudge','end_check','ask_shape',
            'conflict_ask')),
        outcome TEXT NOT NULL CHECK (outcome IN ('would','suppressed','logged','send_claimed','sent','unconfirmed',
            'refused','requested','blocked','skipped')),
        reason TEXT,
        action TEXT CHECK (action IS NULL OR action IN ('calendar.block.create','calendar.block.move',
            'calendar.block.complete','calendar.block.remove','todoist.reschedule')),
        ref TEXT,
        start TEXT,
        end TEXT,
        due TEXT,
        calendar TEXT,
        target TEXT,
        title_policy TEXT,
        title TEXT,
        text TEXT,
        blocks TEXT,
        unplaced TEXT,
        shadow INTEGER NOT NULL DEFAULT 1 CHECK (shadow IN (0, 1)),
        mode TEXT NOT NULL,
        reply TEXT,
        replied_at TEXT,
        ignored_at TEXT,
        at TEXT NOT NULL,
        chat_id TEXT,
        message_id TEXT,
        request_id TEXT,
        status TEXT CHECK (status IS NULL OR status IN ('executed','undone','rejected','refused','failed')),
        code TEXT,
        undo_token TEXT,
        undo_expires_at TEXT,
        proposal_id INTEGER,
        plan_sha TEXT
    );
    INSERT INTO day_events_v23 (id, local_date, plan_id, block_id, kind, ping_kind, outcome, reason, action, ref, start,
        end, due, calendar, target, title_policy, title, text, blocks, unplaced, shadow, mode, reply, replied_at,
        ignored_at, at, chat_id, message_id, request_id, status, code, undo_token, undo_expires_at, proposal_id,
        plan_sha)
        SELECT id, local_date, plan_id, block_id, kind, ping_kind, outcome, reason, action, ref, start, end, due,
        calendar, target, title_policy, title, text, blocks, unplaced, shadow, mode, reply, replied_at, ignored_at, at,
        chat_id, message_id, request_id, status, code, undo_token, undo_expires_at, proposal_id, plan_sha
        FROM day_events;
    DROP TABLE day_events;
    ALTER TABLE day_events_v23 RENAME TO day_events;
    CREATE INDEX day_events_day ON day_events(local_date, kind, outcome);
    CREATE INDEX day_events_plan ON day_events(plan_id);
    CREATE INDEX day_events_ref ON day_events(ref, kind);
    CREATE INDEX day_events_message ON day_events(chat_id, message_id);
    CREATE INDEX day_events_request ON day_events(request_id)
    """,
    # v24 — S18 Max support (FR03-FR07). ``support_resets``: at most one consolidated reset/help message per local
    # day, its frozen exact options (``ruby.reschedule`` option JSON, ids / times / hashes only), the confirmed
    # message it was sent as, the one bound reply and per-option request / verdict. ``followups``: every agreed or
    # promised check-back (seeded from open ``commitments`` or agreed on a reset) with its delivery state machine
    # (agreed -> sent -> reminded -> done / deferred / blocked / dismissed / unanswered / stopped / expired /
    # unconfirmed / closed); at most one reminder each. ``support_events``: fixed-code suppression / deferral log
    # (never text). ``support_state``: small JSON values the honest next-tick bound needs (today's busy spans).
    """
    CREATE TABLE support_resets (
        id INTEGER PRIMARY KEY,
        local_date TEXT NOT NULL,
        created_at TEXT NOT NULL,
        state TEXT NOT NULL CHECK (state IN ('send_claimed','sent','unconfirmed','refused','answered','expired')),
        reason TEXT,
        assessment TEXT NOT NULL,
        options TEXT NOT NULL,
        choice_sha TEXT,
        focus_ref TEXT,
        focus_lane TEXT,
        focus_title TEXT,
        chat_id TEXT,
        message_id TEXT,
        sent_at TEXT,
        expires_at TEXT,
        reply TEXT,
        replied_at TEXT,
        reply_user TEXT,
        reply_message_id TEXT,
        used TEXT,
        requests TEXT,
        outcomes TEXT,
        observed TEXT,
        observed_at TEXT
    );
    CREATE INDEX support_resets_day ON support_resets(local_date);
    CREATE INDEX support_resets_message ON support_resets(chat_id, message_id);
    CREATE TABLE followups (
        id INTEGER PRIMARY KEY,
        kind TEXT NOT NULL CHECK (kind IN ('commitment','reset')),
        commitment_id INTEGER UNIQUE,
        reset_id INTEGER,
        ref TEXT,
        lane TEXT,
        title TEXT,
        state TEXT NOT NULL CHECK (state IN ('agreed','sent','reminded','done','deferred','blocked','dismissed',
            'unanswered','stopped','expired','unconfirmed','closed')),
        due_at TEXT NOT NULL,
        expires_at TEXT NOT NULL,
        agreed_at TEXT NOT NULL,
        rescheduled INTEGER NOT NULL DEFAULT 0,
        chat_id TEXT,
        message_id TEXT,
        sent_at TEXT,
        reminder_message_id TEXT,
        reminded_at TEXT,
        reply TEXT,
        replied_at TEXT,
        last_reason TEXT,
        last_reason_at TEXT,
        closed_at TEXT,
        updated_at TEXT NOT NULL
    );
    CREATE INDEX followups_state ON followups(state, due_at);
    CREATE INDEX followups_message ON followups(chat_id, message_id);
    CREATE INDEX followups_reminder ON followups(chat_id, reminder_message_id);
    CREATE TABLE support_events (
        id INTEGER PRIMARY KEY,
        at TEXT NOT NULL,
        kind TEXT NOT NULL,
        target TEXT,
        reason TEXT NOT NULL
    );
    CREATE INDEX support_events_at ON support_events(at);
    CREATE TABLE support_state (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL,
        at TEXT NOT NULL
    )
    """,
]
SNAPSHOT_RETENTION_DAYS = 14  # spec §3
SNAPSHOT_DROP_FIELDS = ("body", "find")  # spec §4: mail bodies are never persisted; nor (issue #28) a find's details
# spec §4 notes rule: note text (title, folder, body) is never persisted; only the pointer ref + title hash stay.
SNAPSHOT_DROP_BY_SOURCE = {"notes_obsidian": ("body", "title", "folder"), "notes_apple": ("body", "title", "folder")}
# issue #40: every notes source (``notes_<kind>``, ``collectors.notes_contract``) keeps the same rule
NOTE_SOURCE = re.compile(r"notes_[a-z][a-z0-9]{1,23}", re.ASCII)
# Decisions that evaluated (consumed) a slot; failed / skipped / held / leased ticks never consume eligibility.
CONSUMED_DECISIONS = ("ran_noop", "gated_silent", "model_silent", "offer", "question")
SCHEMA_VERSION = len(MIGRATIONS)
FK_CHECK = {20: ("day_blocks",)}  # child tables re-checked after a migration that rebuilt their parent


class SchemaError(RuntimeError):
    pass


class InvalidTransition(ValueError):
    pass


def iso(dt: datetime) -> str:
    if dt.tzinfo is None:
        raise ValueError("naive datetime")
    return to_utc(dt).isoformat(timespec="seconds")


def parse_iso(text: str) -> datetime:
    return datetime.fromisoformat(text)


# Local dates across a time zone change. A row keeps the local date it was written with. A daily limit counts a row for
# today when it was written under today's date or happened since today began in the zone in force; without a zone change
# the two are the same rows. Callers run inside the user's zone scope.

def on_day(now: datetime, at: str = "at") -> tuple[str, tuple]:
    """SQL condition and parameters for "counts for the local day of ``now``", for a table with ``local_date``."""
    lo, hi = local_day_bounds(now)
    return f"(local_date = ? OR ({at} >= ? AND {at} < ?))", (to_local(now).date().isoformat(), iso(lo), iso(hi))


def counted_day(conn: sqlite3.Connection, now: datetime) -> tuple[datetime, datetime]:
    """[start, end) of the local day of ``now`` for limits on rows that store only an instant: from local midnight, or
    from Ruby's first check under today's date when that was earlier (the date began in another zone)."""
    lo, hi = local_day_bounds(now)
    first = conn.execute("SELECT min(started_at) FROM ticks WHERE local_date = ?",
                         (to_local(now).date().isoformat(),)).fetchone()[0]
    if first is not None and parse_iso(first) < to_utc(lo):
        lo = to_local(parse_iso(first))
    return lo, hi


def connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path), timeout=10, isolation_level=None)  # autocommit; explicit BEGINs
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 10000")
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def schema_version(conn: sqlite3.Connection) -> int:
    return conn.execute("PRAGMA user_version").fetchone()[0]


def migrate(conn: sqlite3.Connection) -> int:
    """Apply pending migrations in order; idempotent. Refuses a store newer than this code."""
    current = schema_version(conn)
    if current > SCHEMA_VERSION:
        raise SchemaError(f"store schema v{current} is newer than code v{SCHEMA_VERSION}")
    for version in range(current + 1, SCHEMA_VERSION + 1):
        # S16c: table rebuilds drop a parent table (``day_plans``), which SQLite only allows with foreign keys off
        # (the documented ALTER TABLE procedure); integrity is re-checked with ``foreign_key_check`` before COMMIT.
        fk = conn.execute("PRAGMA foreign_keys").fetchone()[0]
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute("BEGIN IMMEDIATE")
        try:
            if schema_version(conn) >= version:  # another process got there first
                conn.execute("ROLLBACK")
                continue
            for statement in MIGRATIONS[version - 1].split(";"):
                if statement.strip():
                    conn.execute(statement)
            if any(conn.execute(f"PRAGMA foreign_key_check({t})").fetchone() is not None
                   for t in FK_CHECK.get(version, ())):
                raise SchemaError(f"migration v{version} left a foreign-key violation")
            conn.execute(f"PRAGMA user_version = {version}")
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.execute(f"PRAGMA foreign_keys = {'ON' if fk else 'OFF'}")
    return schema_version(conn)


def _private(data_dir: Path) -> None:
    """Owner-only workspace (0700) and ``ruby.db``/``-wal``/``-shm`` (0600) whatever the umask (POSIX).

    Only group/other (and file execute) bits are ever removed, and only on what is Ruby's own:

    - The directory is tightened only when it is a real directory (not a symlink) owned by this user whose entries
      are all Ruby state names (``paths.STATE_NAMES`` and its legacy names), as in a fresh or Hermes-pre-created
      (empty) workspace. A pre-existing user directory holding anything else keeps its mode. The chmod goes through a
      descriptor checked against ``lstat`` (same device and inode), so a symlink swapped in for the path is never
      followed.
    - The DB files are tightened only when the directory is writable by its owner alone (nobody else can swap the
      entries), and each is a regular file owned by this user with a single hard link. The chmod is relative to the
      directory descriptor and does not follow symlinks; where that is unsupported the file is left alone.

    The DB files are never opened here: closing any descriptor on them would drop this process's SQLite POSIX locks.
    SQLite creates the WAL and SHM with the database file's mode, so a private DB keeps them private."""
    if os.name != "posix":
        return
    try:
        fd = os.open(data_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    except OSError:
        return
    try:
        dst = os.fstat(fd)
        if dst.st_uid != os.getuid():
            return
        try:
            lst = os.lstat(data_dir)
        except OSError:
            lst = None
        if (lst is not None and stat.S_ISDIR(lst.st_mode) and (lst.st_dev, lst.st_ino) == (dst.st_dev, dst.st_ino)
                and set(os.listdir(fd)) <= set(STATE_NAMES) | set(LEGACY_STATE_NAMES)):
            current = stat.S_IMODE(dst.st_mode)
            if current & ~0o700:
                os.fchmod(fd, current & 0o700)
            dst = os.fstat(fd)
        if dst.st_mode & 0o022:  # others could replace an entry between the check and the chmod
            return
        name = db_path(data_dir).name
        for entry in (name, f"{name}-wal", f"{name}-shm"):
            try:
                st = os.stat(entry, dir_fd=fd, follow_symlinks=False)
            except FileNotFoundError:
                continue
            if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_nlink != 1:
                continue
            current = stat.S_IMODE(st.st_mode)
            if current & ~0o600:
                try:
                    os.chmod(entry, current & 0o600, dir_fd=fd, follow_symlinks=False)
                except (NotImplementedError, OSError, ValueError):
                    # Some Linux builds reject dir_fd + no-follow on a link swap. Never retry by path.
                    continue
    finally:
        os.close(fd)


def open_store(data_dir: Path) -> sqlite3.Connection:
    data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = db_path(data_dir)
    if os.name == "posix":
        try:  # create the DB 0600 before SQLite does (SQLite would use 0644 under umask 022)
            os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
        except FileExistsError:
            pass
    _private(data_dir)
    conn = connect(path)
    conn.execute("PRAGMA journal_mode = WAL")
    migrate(conn)
    _private(data_dir)
    return conn


def open_existing(data_dir: Path) -> sqlite3.Connection | None:
    """Open the store only if it exists at the current schema; never creates or migrates (HOLD path)."""
    path = db_path(data_dir)
    if not path.exists():
        return None
    _private(data_dir)
    conn = connect(path)
    if schema_version(conn) != SCHEMA_VERSION:
        conn.close()
        return None
    return conn


# ---------- leases ----------

def acquire_lease(conn: sqlite3.Connection, name: str, holder: str, ttl_s: int, now: datetime) -> bool:
    """Single-flight lease. A lease past its expiry is stale and is taken over.

    Expiry is ``now + ttl`` in real (UTC) time; adding a timedelta to a local datetime adds
    wall-clock time and is wrong across DST.
    """
    now = to_utc(now)
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute("SELECT holder, expires_at FROM leases WHERE name = ?", (name,)).fetchone()
        if row is not None and to_utc(parse_iso(row["expires_at"])) > now and row["holder"] != holder:
            conn.execute("ROLLBACK")
            return False
        conn.execute("INSERT OR REPLACE INTO leases(name, holder, acquired_at, expires_at) VALUES (?,?,?,?)",
                     (name, holder, iso(now), iso(now + timedelta(seconds=ttl_s))))
        conn.execute("COMMIT")
        return True
    except Exception:
        conn.execute("ROLLBACK")
        raise


def release_lease(conn: sqlite3.Connection, name: str, holder: str) -> None:
    conn.execute("DELETE FROM leases WHERE name = ? AND holder = ?", (name, holder))


# ---------- ticks ----------

TICK_COLUMNS = ("tick_id", "started_at", "finished_at", "local_date", "band", "slot_key", "mode", "decision",
                "reason", "outcome", "source_freshness", "coverage", "model_artifact", "prompt_hash",
                "profile_hash", "sampler", "tokens_in", "tokens_out", "latency_ms", "ruby_version", "snapshot_hash",
                "gate", "gate_reason", "request_hash", "judge_outcome", "validator_rule", "item_ref", "offer_id",
                "wait_ms", "polls", "rejudged", "action_outcome", "records_total", "records_shown", "prompt_dropped",
                "dropped_by_source", "profile_facts_total", "profile_facts_shown", "profile_chars", "offline_retries",
                "transport_retries", "thread_items_shown", "thread_chars", "followup", "rhythm_slot", "rhythm_outcome",
                "rhythm_items", "rhythm_silent_reason", "dayplan_plan", "dayplan_pings", "dayplan_suppressed",
                "dayplan_moves")


def record_tick(conn: sqlite3.Connection, record: dict) -> int:
    values = []
    for col in TICK_COLUMNS:
        v = record.get(col)
        values.append(json.dumps(v, sort_keys=True) if isinstance(v, (dict, list)) else v)
    cur = conn.execute(f"INSERT INTO ticks({','.join(TICK_COLUMNS)}) VALUES ({','.join('?' * len(TICK_COLUMNS))})",
                       values)
    return cur.lastrowid


def slot_ran(conn: sqlite3.Connection, slot_key: str) -> bool:
    marks = ",".join("?" * len(CONSUMED_DECISIONS))
    return conn.execute(f"SELECT 1 FROM ticks WHERE slot_key = ? AND decision IN ({marks})",
                        (slot_key, *CONSUMED_DECISIONS)).fetchone() is not None


# ---------- wake state (spec §5: last_evaluated_hash advances only after a successful judgment) ----------

def get_wake_state(conn: sqlite3.Connection) -> dict | None:
    row = conn.execute("SELECT state FROM wake_state WHERE id = 1").fetchone()
    return None if row is None else json.loads(row["state"])


def set_wake_state(conn: sqlite3.Connection, state: dict, now: datetime) -> None:
    conn.execute("INSERT OR REPLACE INTO wake_state(id, state, updated_at) VALUES (1, ?, ?)",
                 (json.dumps(state, sort_keys=True), iso(now)))


def restore_wake_state(conn: sqlite3.Connection, prev: dict | None, now: datetime) -> None:
    """R6 r3: put back the wake state from before a judgment whose text was KNOWN not sent (``sender.HELD_WORK``), so the
    next tick's gate wakes on the same changes again. ``None`` (no judged state before) removes the state."""
    if prev is None:
        conn.execute("DELETE FROM wake_state WHERE id = 1")
    else:
        set_wake_state(conn, prev, now)


# ---------- offers ----------

def _lane(lane: str) -> str:
    if lane not in LANES:
        raise ValueError(f"unknown lane {lane!r}")
    return lane


def create_offer(conn: sqlite3.Connection, *, tag: str, lane: str, item_ref: str, text: str, now: datetime,
                 band: str | None = None, candidate_id: int | None = None, tick_id: str | None = None,
                 time_critical: bool = False, expires_at: datetime | None = None, kind: str = "offer",
                 shadow: bool = False, trigger: str | None = None, prompt_hash: str | None = None,
                 item_source: str | None = None, item_key: str | None = None) -> int:
    if kind not in OFFER_KINDS:
        raise ValueError(f"unknown offer kind {kind!r}")
    cur = conn.execute(
        "INSERT INTO offers(tag, candidate_id, tick_id, lane, item_ref, band, text, time_critical, state, "
        "created_at, updated_at, expires_at, kind, shadow, trigger, prompt_hash, item_source, item_key) "
        "VALUES (?,?,?,?,?,?,?,?,'prepared',?,?,?,?,?,?,?,?,?)",
        (tag, candidate_id, tick_id, _lane(lane), item_ref, band, text, int(time_critical), iso(now), iso(now),
         iso(expires_at) if expires_at else None, kind, int(shadow), trigger, prompt_hash,
         str(item_source)[:40] if item_source else None, str(item_key)[:200] if item_key else None))
    return cur.lastrowid


def next_offer_tag(conn: sqlite3.Connection) -> str:
    """``H<n>`` (spec §7 tag), n = next offer id; unique because offers are only inserted under the tick lease."""
    return f"H{conn.execute('SELECT coalesce(max(id), 0) + 1 FROM offers').fetchone()[0]}"


def offer_state(conn: sqlite3.Connection, offer_id: int) -> str:
    row = conn.execute("SELECT state FROM offers WHERE id = ?", (offer_id,)).fetchone()
    if row is None:
        raise KeyError(offer_id)
    return row["state"]


def transition_offer(conn: sqlite3.Connection, offer_id: int, new_state: str, now: datetime,
                     reason: str | None = None) -> None:
    """Move an offer along the lifecycle; invalid transitions raise and change nothing."""
    if new_state not in OFFER_STATES:
        raise InvalidTransition(f"unknown state {new_state!r}")
    conn.execute("BEGIN IMMEDIATE")
    try:
        current = offer_state(conn, offer_id)
        if new_state not in OFFER_TRANSITIONS[current]:
            raise InvalidTransition(f"offer {offer_id}: {current} -> {new_state} not allowed")
        conn.execute("UPDATE offers SET state = ?, state_reason = ?, updated_at = ? WHERE id = ? AND state = ?",
                     (new_state, reason, iso(now), offer_id, current))
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise


# ---------- feedback / learned facts / asks ----------

def claim_send(conn: sqlite3.Connection, offer_id: int, now: datetime, *, transport: str, chat_id: str,
               onboarding: bool = False) -> int:
    """Write the send intent (spec §3) *before* any network call: ``prepared -> send_claimed`` plus a ``claimed``
    delivery row, in one committed transaction. Raises (and changes nothing) if the offer is not ``prepared`` or
    the write fails; the caller must then not send. ``onboarding`` marks the text that carries the one-time
    onboarding line (v0.11)."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        current = offer_state(conn, offer_id)
        if current != "prepared":
            raise InvalidTransition(f"offer {offer_id}: {current} -> send_claimed not allowed")
        conn.execute("UPDATE offers SET state = 'send_claimed', state_reason = NULL, updated_at = ? "
                     "WHERE id = ? AND state = 'prepared'", (iso(now), offer_id))
        cur = conn.execute("INSERT INTO deliveries(offer_id, transport, status, chat_id, attempted_at, onboarding) "
                           "VALUES (?,?,'claimed',?,?,?)", (offer_id, transport, chat_id, iso(now), int(onboarding)))
        conn.execute("COMMIT")
        return cur.lastrowid
    except Exception:
        conn.execute("ROLLBACK")
        raise


def finish_send(conn: sqlite3.Connection, offer_id: int, delivery_id: int, now: datetime, *, confirmed: bool,
                message_id: str | None = None, reason: str | None = None) -> None:
    """``send_claimed -> confirmed`` (message id stored) or ``-> unconfirmed`` (reason only; never retried)."""
    state = "confirmed" if confirmed else "unconfirmed"
    conn.execute("BEGIN IMMEDIATE")
    try:
        current = offer_state(conn, offer_id)
        if state not in OFFER_TRANSITIONS[current]:
            raise InvalidTransition(f"offer {offer_id}: {current} -> {state} not allowed")
        conn.execute("UPDATE offers SET state = ?, state_reason = ?, updated_at = ? WHERE id = ?",
                     (state, reason, iso(now), offer_id))
        conn.execute("UPDATE deliveries SET status = ?, message_ref = ?, error = ? WHERE id = ?",
                     (state, message_id, reason, delivery_id))
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise


def finish_unsent(conn: sqlite3.Connection, offer_id: int, delivery_id: int, now: datetime, *, reason: str) -> None:
    """R6 r2: ``send_claimed -> expired`` for a send KNOWN not to have happened (a WORK-derived text iMessage could not
    take, with the Telegram fallback barred: ``sender.HELD_WORK``). The delivery row becomes ``not_sent`` (not a
    possible delivery: no duplicate, no reply binding). The only path out of ``send_claimed`` besides
    :func:`finish_send`; any other current state is refused."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        current = offer_state(conn, offer_id)
        if current != "send_claimed":
            raise InvalidTransition(f"offer {offer_id}: {current} -> expired (unsent) not allowed")
        conn.execute("UPDATE offers SET state = 'expired', state_reason = ?, updated_at = ? WHERE id = ?",
                     (reason, iso(now), offer_id))
        # R6 r3 (finding 7): a text known not sent did not carry the one-time onboarding line either
        conn.execute("UPDATE deliveries SET status = 'not_sent', error = ?, onboarding = 0 WHERE id = ?",
                     (reason, delivery_id))
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise


def add_alert(conn: sqlite3.Connection, tag: str, reason: str, now: datetime) -> int:
    """A send-failure alert record: tag + reason only, never the message body (spec §7)."""
    return conn.execute("INSERT INTO send_alerts(tag, reason, at) VALUES (?,?,?)",
                        (str(tag)[:40], str(reason)[:80], iso(now))).lastrowid


def _source_drop(source) -> tuple:
    if source in SNAPSHOT_DROP_BY_SOURCE:
        return SNAPSHOT_DROP_BY_SOURCE[source]
    return SNAPSHOT_DROP_BY_SOURCE["notes_obsidian"] if isinstance(source, str) and NOTE_SOURCE.fullmatch(source) else ()


def save_snapshot(conn: sqlite3.Connection, tick_id: str, now: datetime, band: str | None, records: list,
                  facts: list) -> None:
    """Persist a judged/gated tick's records for the judgment bench (mail bodies and note text dropped) and prune
    past 14 days."""
    clean = [{k: v for k, v in r.items()
              if k not in SNAPSHOT_DROP_FIELDS and k not in _source_drop(r.get("source"))}
             for r in records]
    conn.execute("INSERT OR REPLACE INTO tick_snapshots(tick_id, captured_at, band, records, facts) VALUES (?,?,?,?,?)",
                 (tick_id, iso(now), band, json.dumps(clean, sort_keys=True, ensure_ascii=False),
                  json.dumps(list(facts or []), sort_keys=True, ensure_ascii=False)))
    cutoff = iso(to_utc(now) - timedelta(days=SNAPSHOT_RETENTION_DAYS))
    conn.execute("DELETE FROM tick_snapshots WHERE captured_at < ?", (cutoff,))


def get_snapshot(conn: sqlite3.Connection, tick_id: str | None) -> dict | None:
    if not tick_id:
        return None
    row = conn.execute("SELECT * FROM tick_snapshots WHERE tick_id = ?", (tick_id,)).fetchone()
    if row is None:
        return None
    return {"tick_id": row["tick_id"], "now": parse_iso(row["captured_at"]), "band": row["band"],
            "records": json.loads(row["records"]), "facts": json.loads(row["facts"])}


def set_feedback(conn: sqlite3.Connection, offer_id: int, label: str, now: datetime, reaction: str | None = None,
                 source: str = "reaction") -> None:
    """The current label for an offer from one source; a changed reaction replaces it (spec §7a)."""
    if label not in FEEDBACK_LABELS:
        raise ValueError(f"unknown feedback label {label!r}")
    # Keep stable feedback IDs (outcome evidence points to them). A corrected
    # source can have a smaller ID than another rating in the same UTC second.
    # Allocate the fractional tie-breaker in the same SQLite write statement,
    # preserving second-level comparisons with existing UTC window boundaries.
    second = iso(now)[:19]
    conn.execute("""
        INSERT INTO feedback(offer_id, label, reaction, source, recorded_at)
        SELECT :oid, :label, :reaction, :source, :sec || printf('.%09d+00:00',
               max(:ns, coalesce(max(CASE WHEN substr(recorded_at,20,1)='.'
                 THEN CAST(substr(recorded_at,21,9) AS INTEGER) ELSE 0 END)+1,0)))
        FROM feedback WHERE offer_id=:oid AND substr(recorded_at,1,19)=:sec
        ON CONFLICT(offer_id, source) DO UPDATE SET label = excluded.label, reaction = excluded.reaction,
            recorded_at = excluded.recorded_at
        """, dict(oid=offer_id, label=label, reaction=reaction, source=source,
                  sec=second, ns=now.microsecond * 1000))


def add_feedback(conn: sqlite3.Connection, offer_id: int, label: str, now: datetime,
                 reaction: str | None = None, source: str = "reaction") -> int:
    if label not in FEEDBACK_LABELS:
        raise ValueError(f"unknown feedback label {label!r}")
    cur = conn.execute("INSERT INTO feedback(offer_id, label, reaction, source, recorded_at) VALUES (?,?,?,?,?)",
                       (offer_id, label, reaction, source, iso(now)))
    return cur.lastrowid


def _fact_source(source: str) -> str:
    if source in FACT_SOURCES or (source.startswith("profile:") and len(source) > len("profile:")):
        return source
    raise ValueError(f"unknown fact source {source!r}")


def add_learned_fact(conn: sqlite3.Connection, *, fact: str, category: str, source: str, evidence_ref: str | None,
                     now: datetime, review_by: datetime | None = None, confidence: float | None = None,
                     inferred: bool = True) -> int:
    cur = conn.execute(
        "INSERT INTO learned_facts(fact, category, source, evidence_ref, learned_at, review_by, confidence, inferred) "
        "VALUES (?,?,?,?,?,?,?,?)",
        (fact, category, _fact_source(source), evidence_ref, iso(now), iso(review_by) if review_by else None,
         confidence, int(inferred)))
    return cur.lastrowid


def get_watermark(conn: sqlite3.Connection, profile: str) -> int | None:
    row = conn.execute("SELECT watermark FROM scan_state WHERE profile = ?", (profile,)).fetchone()
    return None if row is None else row["watermark"]


def set_watermark(conn: sqlite3.Connection, profile: str, watermark: int | None, now: datetime) -> None:
    conn.execute("INSERT OR REPLACE INTO scan_state(profile, watermark, updated_at) VALUES (?,?,?)",
                 (profile, watermark, iso(now)))


SCAN_COLUMNS = ("scan_id", "started_at", "finished_at", "local_date", "slot_key", "outcome", "error", "stores",
                "memory", "candidates_added", "facts_added", "failures", "invalid_outputs", "tokens_in", "tokens_out",
                "latency_ms", "wait_ms", "model", "sampler", "ruby_version")


def record_scan(conn: sqlite3.Connection, record: dict) -> int:
    values = []
    for col in SCAN_COLUMNS:
        v = record.get(col)
        values.append(json.dumps(v, sort_keys=True) if isinstance(v, (dict, list)) else v)
    cur = conn.execute(f"INSERT INTO scans({','.join(SCAN_COLUMNS)}) VALUES ({','.join('?' * len(SCAN_COLUMNS))})",
                       values)
    return cur.lastrowid


def add_ask(conn: sqlite3.Connection, *, target: str, question: str, now: datetime, status: str = "pending") -> int:
    if status not in ASK_STATUSES:
        raise ValueError(f"unknown ask status {status!r}")
    cur = conn.execute("INSERT INTO asks(target, question, status, asked_at) VALUES (?,?,?,?)",
                       (target, question, status, iso(now)))
    return cur.lastrowid

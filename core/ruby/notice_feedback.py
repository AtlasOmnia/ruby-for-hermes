"""Local owner labels only. Never manufacture a reply, reaction or delivery receipt."""
from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Callable

from . import controls, native_offers, paths, sender, store

LABELS = {"helpful": "useful", "not-helpful": "not_useful"}


def _check(conn, data, row, route, clock):
    if not native_offers.is_current(route):
        raise ValueError("route_changed")
    now = clock()
    # An unconsumed handoff lapses after NOTICE_TTL. Once taken, only the offer expires.
    if (row["transport"] != route.transport
            or row["chat_id"] != route.chat_ref or row["message_ref"] is not None
            or row["status"] != "unconfirmed" or row["error"] not in (native_offers.PENDING, native_offers.TAKEN)
            or store.parse_iso(row["attempted_at"]) > now
            or (row["error"] == native_offers.PENDING and now >= native_offers._deadline(row))
            or (row["expires_at"] is not None and now >= store.parse_iso(row["expires_at"]))
            or native_offers.eligibility(conn, row["id"]) is not None):
        raise ValueError("not_reviewable")
    # Use review as the authority, not a tag extracted from free text or a list position.
    if f"[{row['tag']}] {row['text']}" not in native_offers.review(conn, data=data, now=now):
        raise ValueError("not_reviewable")
    creds = sender.Credentials(token="", chat_id=route.chat_ref, channel=route.transport)
    if (paths.load_config(data)["mode"] != "pilot" or sender._service_stop_dir(creds, data) is not None
            or native_offers._stopped_since(data, row["attempted_at"])
            or paths.hold_path(data).exists() or controls.held_for_conn(conn, now)):
        raise ValueError("held")
    return now


def record(data: Path, tag: str, choice: str, *, route, clock: Callable[[], datetime]) -> None:
    """Replace this owner's label only, with the offer and delivery locked throughout."""
    if not re.fullmatch(r"H[1-9][0-9]{0,18}", tag) or choice not in LABELS or route is None:
        raise ValueError("not_reviewable")
    conn = store.open_existing(data)
    if conn is None:
        raise ValueError("no_store")
    try:
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            rows = conn.execute(
                "SELECT o.id, o.tag, o.text, o.expires_at, d.transport, d.chat_id, d.message_ref, d.status, "
                "d.error, d.attempted_at FROM offers o LEFT JOIN deliveries d ON d.offer_id=o.id "
                "WHERE o.tag=? LIMIT 2", (tag,)).fetchall()
            if len(rows) != 1:
                raise ValueError("not_reviewable")
            row = rows[0]
            now = _check(conn, data, row, route, clock)
            store.set_feedback(conn, row["id"], LABELS[choice], now, source="native_owner")
            _check(conn, data, row, route, clock)
    finally:
        conn.close()

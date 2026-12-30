"""Tests for verified-channel preview -> confirm chat commands (settings & goals)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from ruby import autonomy_mode, chat_controls, checkin_mode, feedback, research_mode, store, triage_mode

NOW = datetime(2026, 12, 30, 14, 0, tzinfo=timezone.utc)


def test_unverified_sender_is_refused(tmp_path):
    r = chat_controls.handle_message(tmp_path, "set checkins max_chars 600", verified_owner=False, now=NOW)
    assert r["ok"] is False and r["code"] == "unverified_sender"
    assert checkin_mode.load(tmp_path)["max_chars"] == 320


def test_setting_preview_confirm_cancel_and_expiry(tmp_path):
    # Step 1: preview does NOT mutate yet
    p = chat_controls.handle_message(tmp_path, "set checkins max_chars 600", verified_owner=True, channel="telegram", now=NOW)
    assert p["ok"] is True and p["action"] == "preview"
    assert checkin_mode.load(tmp_path)["max_chars"] == 320

    # Step 2: confirm applies atomically
    c = chat_controls.handle_message(tmp_path, f"confirm {p['preview_id']}", verified_owner=True, channel="telegram", now=NOW)
    assert c["ok"] is True and c["action"] == "applied"
    assert checkin_mode.load(tmp_path)["max_chars"] == 600

    # Re-confirming an already applied preview is refused
    c2 = chat_controls.handle_message(tmp_path, f"confirm {p['preview_id']}", verified_owner=True, channel="telegram", now=NOW)
    assert c2["ok"] is False and c2["code"] == "preview_applied"

    # Cancel flow
    p2 = chat_controls.handle_message(tmp_path, "set triage threshold 0.25", verified_owner=True, channel="ios", now=NOW)
    canc = chat_controls.handle_message(tmp_path, f"cancel {p2['preview_id']}", verified_owner=True, channel="ios", now=NOW)
    assert canc["ok"] is True and canc["action"] == "cancelled"
    assert triage_mode.load(tmp_path)["threshold"] == 0.20

    # Expiry flow (> 10 minutes)
    p3 = chat_controls.handle_message(tmp_path, "set research mode offer_only", verified_owner=True, channel="ios", now=NOW)
    exp = chat_controls.handle_message(tmp_path, f"confirm {p3['preview_id']}", verified_owner=True, channel="ios",
                                       now=NOW + timedelta(minutes=11))
    assert exp["ok"] is False and exp["code"] == "preview_expired"
    assert research_mode.load(tmp_path)["mode"] == "off"

    # Invalid / forbidden values are refused cleanly
    bad = chat_controls.handle_message(tmp_path, "set autonomy drafts auto_send", verified_owner=True, now=NOW)
    assert bad["ok"] is False and bad["code"] == "invalid_value"
    assert autonomy_mode.load(tmp_path)["drafts"] == "off"


def test_goal_add_list_remove_and_feedback_hook(tmp_path):
    import json
    from ruby import goals as ruby_goals
    sp = ruby_goals.switch_path(tmp_path)
    sp.parent.mkdir(parents=True, exist_ok=True)
    sp.write_text(json.dumps({"schema": ruby_goals.SCHEMA_ID, "mode": "on"}), encoding="utf-8")
    conn = store.open_store(tmp_path)
    p = feedback.record_text_feedback(
        conn, home_chat_id="1", chat_id="1", chat_type="private", from_bot=False,
        reply_to_message_id="10", text="add goal Walk 30 minutes 4x/week", now=NOW,
    )
    assert p is not None and p["action"] == "preview"

    applied = feedback.record_text_feedback(
        conn, home_chat_id="1", chat_id="1", chat_type="private", from_bot=False,
        reply_to_message_id="11", text="confirm", now=NOW,
    )
    assert applied is not None and applied["action"] == "applied"

    listed = feedback.record_text_feedback(
        conn, home_chat_id="1", chat_id="1", chat_type="private", from_bot=False,
        reply_to_message_id="12", text="list goals", now=NOW,
    )
    assert listed["action"] == "list_goals" and len(listed["goals"]) == 1
    gid = listed["goals"][0]["id"]

    p_del = chat_controls.handle_message(tmp_path, f"remove goal {gid}", verified_owner=True, now=NOW)
    assert chat_controls.handle_message(tmp_path, f"confirm {p_del['preview_id']}", verified_owner=True, now=NOW)["action"] == "applied"
    assert chat_controls.handle_message(tmp_path, "list goals", verified_owner=True, now=NOW)["goals"] == []
    conn.close()

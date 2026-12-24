"""Public channel identity spelling, exact configured sender, never mixed kinds."""
from ruby.calendar import authority, protocol as p
from .calendar_fakes import NOW, create_block, request


def test_imessage_reply_grant_matches_only_the_exact_configured_sender(env):
    chat, user, message = "imsg:testchat-0001", "imsg:testuser-0001", "imsg:testmessage-0001"
    env.authority.sources = authority.parse_sources([{"chat_id": chat, "user_id": user}])
    source = {"chat_id": chat, "user_id": user, "message_id": message}
    assert env.process(request(p.CREATE, [create_block(1)]), NOW, source=source)["status"] == "executed"
    source["user_id"] = "imsg:otheruser-0001"
    assert env.process(request(p.CREATE, [create_block(2)]), NOW, source=source)["code"] == "grant:source"


def test_mixed_channel_kinds_never_grant_authority(env):
    source = {"chat_id": "imsg:testchat-0001", "user_id": "42", "message_id": "42"}
    assert env.process(request(p.CREATE, [create_block(1)]), NOW, source=source)["code"] == "grant:malformed"
    assert not env.svc.writes()

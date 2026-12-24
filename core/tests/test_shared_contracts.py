"""Unwired task/channel contracts: invented data only; no provider or transport I/O."""
from dataclasses import replace
from datetime import datetime, timezone
import importlib
import importlib.util

import pytest


def module(name):
    # An additive contract has no old behavior to break: report absence as a test failure,
    # not an unrelated collection/import failure on the unchanged base.
    assert importlib.util.find_spec("ruby." + name) is not None, "shared contract is not defined"
    return importlib.import_module("ruby." + name)


def task_caps(**extra):
    tc = module("task_contract")
    return tc.TaskCapabilities(read_open=True, stable_ids=True, titles=True, privacy=True,
                               read_outcome=True, **extra)


def binding(platform="invented", **changes):
    cc = module("channel_contract")
    fields = dict(platform=platform, profile="test-profile", account="test-account", owner="test-owner",
                  destination="test-destination", scope=None, generation=1)
    return cc.ChannelIdentity(**{**fields, **changes})


def channel(platform="invented", **extra):
    cc = module("channel_contract")
    return cc.Channel(binding(platform), cc.ChannelCapabilities(private_chat=True, fixed_destination=True,
                      confirmed_destination=True, full_text=True, delivery_outcome=True, **extra), current=True)


@pytest.mark.parametrize("name,due,priority,complete,finished,change", [
    ("todoist_rest", True, True, False, False, True),
    ("todoist_hosted", True, True, False, False, False),
    ("reminders", True, False, False, False, False),
    ("ticktick", True, True, False, True, False),
    ("hermes_kanban", False, False, True, True, False),
    ("invented_minimum", False, False, False, False, False),
])
def test_existing_task_shapes_are_describable(name, due, priority, complete, finished, change):
    tc = module("task_contract")
    caps = task_caps(due_dates=due, priorities=priority, complete_open_set=complete, finished_status=finished,
                     reread=change, change_day_only=change, verify_change=change, undo_24h=change,
                     deadline_state=change)
    assert tc.task_reason(caps) is None
    assert caps.due_dates is due
    assert caps.priorities is priority
    assert caps.complete_open_set is complete
    assert caps.finished_status is finished
    assert tc.change_reason(caps, permitted=True, user_replied=True) == (None if change else "task:change_unsupported")
    assert tc.change_reason(caps, permitted=False, user_replied=True) == "task:change_not_permitted"
    assert tc.change_reason(caps, permitted=True, user_replied=False) == "task:reply_required"


@pytest.mark.parametrize("field", ["read_open", "stable_ids", "titles", "privacy", "read_outcome"])
def test_task_minimum_each_capability_is_required(field):
    tc = module("task_contract")
    assert tc.task_reason(replace(task_caps(), **{field: False})) == "task:" + field + "_required"


@pytest.mark.parametrize("field", ["reread", "change_day_only", "verify_change", "undo_24h", "deadline_state"])
def test_date_changes_need_every_extra(field):
    tc = module("task_contract")
    caps = task_caps(reread=True, change_day_only=True, verify_change=True, undo_24h=True, deadline_state=True)
    assert tc.change_reason(replace(caps, **{field: False}), permitted=True, user_replied=True) == "task:change_unsupported"


@pytest.mark.parametrize("state", ["complete", "partial", "failed"])
@pytest.mark.parametrize("all_open", [False, True])
@pytest.mark.parametrize("windowed", [False, True])
def test_only_complete_unwindowed_matching_source_can_vouch_for_absence(state, all_open, windowed):
    tc = module("task_contract")
    result = tc.TaskRead("test-list", state, (), windowed=windowed)
    caps = task_caps(complete_open_set=all_open)
    assert result.can_infer_absence(caps, source="test-list") is (state == "complete" and all_open and not windowed)
    assert result.can_infer_absence(caps, source="another-list") is False
    assert result.can_infer_absence(replace(caps, read_outcome=False), source="test-list") is False


def test_minimum_reader_needs_no_due_priority_or_writer():
    tc = module("task_contract")
    class Reader:
        source = "invented-list"
        capabilities = task_caps()
        def read_open(self, *, now):
            return tc.TaskRead(self.source, "complete", (tc.Task("item-1", "Invented task", "personal"),))
    reader = Reader()
    result = reader.read_open(now=datetime(2027, 1, 4, tzinfo=timezone.utc))
    assert isinstance(reader, tc.TaskReader)
    assert not isinstance(reader, tc.TaskChanger)
    assert result.items[0].due is None and result.items[0].priority is None
    assert not result.can_infer_absence(reader.capabilities, source=reader.source)
    assert tc.TaskRead(reader.source, "complete", ()).state != tc.TaskRead(reader.source, "failed", ()).state


@pytest.mark.parametrize("kwargs", [
    {"state": "unknown"}, {"state": "failed", "items": ("bad",)},
    {"items": ("bad",)}, {"windowed": "false"}, {"source": ""},
])
def test_bad_read_shapes_fail(kwargs):
    tc = module("task_contract")
    with pytest.raises(ValueError):
        tc.TaskRead(**{**dict(source="test-list", state="complete", items=()), **kwargs})


def test_duplicate_ids_and_failed_items_refused():
    tc = module("task_contract")
    item = tc.Task("one", "Invented task", "personal")
    for state, items in [("complete", (item, item)), ("failed", (item,))]:
        with pytest.raises(ValueError):
            tc.TaskRead("test-list", state, items)
    assert tc.TaskRead("test-list", "partial", (item,)).items == (item,)


@pytest.mark.parametrize("kwargs", [{"id": ""}, {"title": ""}, {"lane": "unknown"}, {"local_only": "false"},
                                   {"due": datetime(2027, 1, 4)}, {"priority": "urgent"},
                                   {"deadline_state": "date"}, {"finished": "yes"}])
def test_bad_task_shapes_refused(kwargs):
    tc = module("task_contract")
    with pytest.raises(ValueError):
        tc.Task(**{**dict(id="one", title="Invented task", lane="personal"), **kwargs})


@pytest.mark.parametrize("name,full,outcome,replies,reactions,local,legacy_work", [
    ("telegram", True, True, True, True, False, False),
    ("imessage", True, True, True, True, True, True),
    ("discord", True, True, True, False, False, False),
    ("matrix", True, True, True, False, False, False),
    ("signal", True, False, False, False, False, False),
    ("native_notice", False, False, False, False, False, False),
    ("host_relay", True, True, False, False, False, False),
    ("invented_minimum", True, True, False, False, False, False),
])
def test_existing_channel_shapes_and_legacy_policy(name, full, outcome, replies, reactions, local, legacy_work):
    cc = module("channel_contract")
    ch = channel(name, verified_replies=replies, reactions=reactions, local_only=local)
    ch = replace(ch, capabilities=replace(ch.capabilities, full_text=full, delivery_outcome=outcome))
    # Existing iMessage authority is explicitly carried over by the future adapter, not granted by a platform name.
    perm = cc.WorkPermission(ch.identity, enabled=legacy_work)
    assert cc.may_send(ch, cc.TextPolicy(), permission=perm).allowed is (full and outcome)
    assert cc.may_send(ch, cc.TextPolicy(work=True), permission=perm).allowed is legacy_work
    assert cc.may_send(ch, cc.TextPolicy(local_only=True), permission=perm).allowed is local
    assert cc.may_send(ch, cc.TextPolicy(), require_reply=True).allowed is (full and outcome and replies)
    assert ch.capabilities.reactions is reactions


def test_new_channels_including_imessage_have_no_implicit_work_permission():
    cc = module("channel_contract")
    for name in ("invented", "telegram", "imessage", "discord", "matrix"):
        ch = channel(name)
        assert cc.may_send(ch, cc.TextPolicy(work=True)).reason == "channel:work_permission_required"
        assert cc.may_send(ch, cc.TextPolicy(work=True), permission=cc.WorkPermission(ch.identity)).reason == "channel:work_not_permitted"
        assert cc.may_send(ch, cc.TextPolicy(work=True), permission=cc.WorkPermission(ch.identity, True)).allowed


@pytest.mark.parametrize("field,value", [("platform", "elsewhere"), ("profile", "other-profile"),
    ("account", "other-account"), ("owner", "other-owner"), ("destination", "other-destination"),
    ("scope", "other-scope"), ("generation", 2)])
def test_permission_is_bound_to_every_destination_identity_field(field, value):
    cc = module("channel_contract")
    ch = channel()
    perm = cc.WorkPermission(ch.identity, True)
    changed = replace(ch, identity=replace(ch.identity, **{field: value}))
    assert cc.may_send(changed, cc.TextPolicy(work=True), permission=perm).reason == "channel:work_destination_changed"


@pytest.mark.parametrize("field,reason", [("private_chat", "not_private"), ("fixed_destination", "destination_unfixed"),
    ("confirmed_destination", "destination_unconfirmed"), ("full_text", "full_text_required"),
    ("delivery_outcome", "delivery_outcome_required")])
def test_channel_minimum_cannot_be_overridden_by_work_permission(field, reason):
    cc = module("channel_contract")
    ch = channel()
    ch = replace(ch, capabilities=replace(ch.capabilities, **{field: False}))
    assert cc.may_send(ch, cc.TextPolicy(work=True), permission=cc.WorkPermission(ch.identity, True)).reason == "channel:" + reason


def test_revocation_local_only_and_personal_messages():
    cc = module("channel_contract")
    ch = channel()
    allowed = cc.WorkPermission(ch.identity, True)
    assert cc.may_send(ch, cc.TextPolicy(work=True), permission=allowed).allowed
    assert not cc.may_send(ch, cc.TextPolicy(work=True), permission=replace(allowed, enabled=False)).allowed
    assert cc.may_send(replace(ch, current=False), cc.TextPolicy(), permission=allowed).reason == "channel:not_current"
    assert cc.may_send(ch, cc.TextPolicy(local_only=True), permission=allowed).reason == "channel:local_only"
    assert cc.may_send(ch, cc.TextPolicy(work=True, local_only=True), permission=allowed).reason == "channel:local_only"
    assert cc.may_send(ch, cc.TextPolicy()).allowed  # Caller filters work before composing personal-only text.


def test_capability_flags_are_real_booleans():
    tc, cc = module("task_contract"), module("channel_contract")
    with pytest.raises(ValueError):
        tc.TaskCapabilities(read_open="true")
    with pytest.raises(ValueError):
        cc.ChannelCapabilities(private_chat="true")
    with pytest.raises(ValueError):
        cc.TextPolicy(work="false")
    with pytest.raises(ValueError):
        cc.WorkPermission(binding(), enabled=1)


@pytest.mark.parametrize("kwargs", [{"generation": 0}, {"generation": True}, {"scope": ""},
                                   {"destination": ""}, {"owner": "bad\nowner"}])
def test_invalid_channel_identity_refused(kwargs):
    with pytest.raises(ValueError):
        binding(**kwargs)


def test_only_verified_changes_have_a_claim_with_undo():
    tc = module("task_contract")
    with pytest.raises(ValueError):
        tc.ChangeResult("verified")
    until = datetime(2027, 1, 5, tzinfo=timezone.utc)
    result = tc.ChangeResult("verified", "invented-undo", until)
    assert result.undo_until == until
    for state in ("refused", "failed", "unknown"):
        assert tc.ChangeResult(state).state != "verified"


def test_minimum_channel_without_replies_can_send_information_only():
    cc = module("channel_contract")
    ch = channel()
    assert cc.may_send(ch, cc.TextPolicy()).allowed
    assert cc.may_send(ch, cc.TextPolicy(), require_reply=True).reason == "channel:verified_replies_required"

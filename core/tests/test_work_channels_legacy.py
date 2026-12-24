"""An exact legacy wire-copy canary, runnable unchanged on the older base and the candidate."""
from ruby import sender, store
from imsg_helpers import write_binding
from send_helpers import Boom
from test_imsg_channel import T0, world  # noqa: F401


def test_default_imessage_wire_copy_is_unchanged(world):
    write_binding(world.home, world.fake, fallback="telegram")
    world.fake.set({"send": {"ok": "G-BASELINE"}})
    conn = store.open_store(world.data)
    telegram = Boom()
    try:
        creds = sender.load_credentials(world.home)
        result = sender.send_text(creds, "[H001] Review the invented staffing sheet.", telegram,
                                  data=world.data, now=T0, conn=conn, ref="delivery:legacy", imessage_only=True)
        assert result.confirmed and result.transport == "imessage"
        assert world.fake.texts() == ["RUBY [H001] Review the invented staffing sheet."]
        assert telegram.calls == []
    finally:
        conn.close()

"""Exercise notice selection only, never send or install a plugin."""
import pytest

from ruby import native_targets as nt
from test_native_discovery import DC, TG, TOKENS_ENV, _config, _profile, _py, pytestmark as hosted

pytestmark = hosted


@pytest.mark.parametrize("room,allowed", [
    ("!AbC123:matrix.example.org", True),
    ("!" + "a" * 42 + "Q", True), ("!abc:bad..example", False),
    ("!missing-server", False), ("!room:example.org:thread", False),
    ("123456", False), ("@user:example.org", False), ("#alias:example.org", False),
])
def test_real_notice_homes(tmp_path, room, allowed):
    config = _config(telegram=f'{{platform: telegram, chat_id: "{TG}", name: Home}}')
    env = (TOKENS_ENV + "MATRIX_HOMESERVER=https://matrix.example.org\n"
           "MATRIX_ACCESS_TOKEN=synthetic\n" + f"MATRIX_HOME_ROOM='{room}'\n")
    profile = _profile(tmp_path, config=config, env=env)
    result = _py(tmp_path, profile, """
        from cron import scheduler as sch, scheduler_delivery as sd
        from ruby import native_targets
        with sch._fire_secret_scope():
            stock = [t['id'] for t in sd.cron_delivery_targets() if t['home_target_set']]
            home, error = sd.resolve_cron_destination({'id': 'probe'}, 'matrix')
        print(json.dumps([stock, home, error, native_targets.eligible()]))
    """)
    stock, home, error, eligible = result
    assert {"telegram", "discord", "matrix"} <= set(stock)
    assert error is None and home["chat_id"] == room
    expected = {"telegram": f"telegram:{TG}", "discord": f"discord:{DC}"}
    if allowed:
        expected["matrix"] = f"matrix:{room}"
    assert eligible == expected


def test_mobile_push_is_fanout_even_with_an_explicit_numeric_home(monkeypatch):
    # Official Mobile ignores chat_id. Even a perfect parser/resolver round trip is insufficient.
    class PushResolver:
        def resolve_cron_destination(self, job, token):
            return dict(platform="push", chat_id="123", thread_id=None,
                        _resolved_from="explicit" if ":" in token else "home"), None

    monkeypatch.setattr(nt, "_explicit", lambda *args: ("123", None))
    assert nt._token(PushResolver(), None, {}, "push", notices=True) is None

@pytest.mark.parametrize("home,allowed", [
    ("15550100199@s.whatsapp.net", True), ("120363001234567890@g.us", True),
    ("15550100199", True), ("+" + "15550100199", True), ("123456789012345@lid", True),
    ("status@broadcast", False), ("123456789@newsletter", False),
    ("friend@s.whatsapp.net", False), ("-12345678", False), ("15550100199,all", False),
])
def test_whatsapp_notice_audience(tmp_path, home, allowed):
    from test_native_discovery import _expect
    env = (f"WHATSAPP_ENABLED=true\nWHATSAPP_HOME_CHANNEL='{home}'\n"
           "WHATSAPP_CLOUD_PHONE_NUMBER_ID=111222333444\nWHATSAPP_CLOUD_ACCESS_TOKEN=synthetic\n"
           "WHATSAPP_CLOUD_HOME_CHANNEL=15550100188\n")
    profile = _profile(tmp_path, config="platforms: {}\n", env=env)
    result = _py(tmp_path, profile, """
        from gateway.config import Platform
        from ruby import native_targets
        options = native_targets.eligible()
        runs = {}
        for name, token in options.items():
            w = world()
            w[2][Platform(name)] = type(w[2][Platform('telegram')])(name)
            runs[name] = fire(notice_job(token), w)
        print(json.dumps([options, runs]))
    """)
    options, runs = result
    wanted = {"whatsapp_cloud": "15550100188"}
    if allowed:
        wanted["whatsapp"] = home
    assert options == {key: f"{key}:{value}" for key, value in wanted.items()}
    for name, chat in wanted.items():
        assert runs[name]["sent"] == _expect(name, chat)
        assert not runs[name]["fallback"] and not runs[name]["delivery_error"]

def test_whatsapp_cloud_cannot_target_a_negative_number(tmp_path):
    profile = _profile(tmp_path, config="platforms: {}\n", env=(
        "WHATSAPP_CLOUD_PHONE_NUMBER_ID=111222333444\nWHATSAPP_CLOUD_ACCESS_TOKEN=synthetic\n"
        "WHATSAPP_CLOUD_HOME_CHANNEL=-15550100188\n"))
    assert _py(tmp_path, profile, """
        from ruby import native_targets
        print(json.dumps(native_targets.eligible()))
    """) == {}

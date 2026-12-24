"""Review revA3 P2 (combine): a firewall declaration is offered only if the same checks accept a copy with it. A weather
test address (a harness seam) in a production block can never be declared production, so nothing is offered, nothing
is written, and the save stays refused. Invented settings only."""
import json

import pytest

from ruby import collectors_local_setup as cls

FW = {"schema": "ruby-firewall/v1", "environment": "production", "strict": True}


@pytest.fixture
def data(tmp_path):
    d = tmp_path / "workspace"
    d.mkdir(mode=0o700)
    return d


def seed(data, doc):
    from ruby import provider_setup
    provider_setup._write_bytes(data, "collectors.json", (json.dumps(doc) + "\n").encode())
    return data / "collectors.json"


def test_no_production_declaration_is_offered_for_a_weather_test_address(data):
    p = seed(data, {"firewall": FW, "weather": {"base_url": "http://127.0.0.1:9/x", "enabled": False}})
    before = p.read_bytes()
    with pytest.raises(ValueError) as refused:
        cls.save_weather(data, lat=1, lon=2, city="Invented", temperature_unit="celsius", enabled=True,
                         revision=cls.status(data)["revision"])
    assert getattr(refused.value, "declare", None) is None
    assert p.read_bytes() == before
    # the declaration a page might still send is refused too, and changes nothing
    with pytest.raises(ValueError):
        cls.save_weather(data, lat=1, lon=2, city="Invented", temperature_unit="celsius", enabled=True,
                         revision=cls.status(data)["revision"], declare={"source": "weather", "environment": "production"})
    assert p.read_bytes() == before


def test_the_offer_is_unchanged_where_the_declaration_can_be_accepted(data):
    p = seed(data, {"firewall": {**FW, "environment": "demo"}, "weather": {"base_url": "http://127.0.0.1:9/x",
                                                                           "enabled": False}})
    with pytest.raises(ValueError) as refused:
        cls.save_weather(data, lat=1, lon=2, city="Invented", temperature_unit="celsius", enabled=True,
                         revision=cls.status(data)["revision"])
    assert refused.value.declare == {"source": "weather", "environment": "demo"}
    cls.save_weather(data, lat=1, lon=2, city="Invented", temperature_unit="celsius", enabled=True,
                     revision=cls.status(data)["revision"], declare=refused.value.declare)
    assert json.loads(p.read_text())["firewall"]["sources"] == {"weather": "demo"}

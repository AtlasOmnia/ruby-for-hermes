"""Weather units and explicit city search; bills selection before save."""
import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from collector_helpers import NOW, FIX, FakeHTTP, load
from ruby.collectors import weather, config, bills
from ruby import collectors_setup as settings


def test_celsius_output_preserves_alerts_and_buckets():
    http = FakeHTTP({weather.URL: (200, load('open_meteo_hourly.json'))})
    cfg = {'lat': 10, 'lon': 20}
    old = weather.collect(cfg, NOW, http=http)
    new = weather.collect({**cfg, 'temperature_unit': 'celsius'}, NOW, http=http)
    assert new.coverage == old.coverage
    for f, c in zip(old.records, new.records):
        assert 'temp_max_f' not in c and 'temp_min_f' not in c
        assert c['temperature_unit'] == 'celsius'
        assert abs(c['temp_max_c'] - (f['temp_max_f'] - 32) * 5 / 9) <= 1
        assert c['alerts'] == f['alerts'] and c['temp_bucket'] == f['temp_bucket']
    assert weather.collect({**cfg, 'temperature_unit': 'fahrenheit'}, NOW, http=http) == old


def test_bad_unit_refused():
    with pytest.raises(config.ConfigError):
        config.parse({'weather': {'temperature_unit': 'kelvin'}})


def test_explicit_city_search_same_names():
    assert hasattr(weather, 'search_cities'), 'no explicit city search'
    calls = []
    def http(url, headers, timeout):
        calls.append(url)
        return 200, {'results': [
            {'id': 1, 'name': 'Exampleton', 'admin1': 'North', 'country': 'AA', 'latitude': 10, 'longitude': 20},
            {'id': 2, 'name': 'Exampleton', 'admin1': 'South', 'country': 'BB', 'latitude': 30, 'longitude': 40}]}
    choices = weather.search_cities('Exampleton', http=http)
    assert len(choices) == 2 and choices[0]['label'] != choices[1]['label']
    assert urlsplit(calls[0]).hostname == 'geocoding-api.open-meteo.com'
    assert parse_qs(urlsplit(calls[0]).query)['name'] == ['Exampleton']
    assert weather.search_cities('No such place', http=lambda *a: (200, {})) == []
    with pytest.raises(ValueError):
        weather.search_cities('x', http=http)
    with pytest.raises(ValueError):
        weather.search_cities('Exampleton', http=lambda *a: (503, {}))


def test_setup_bills_checked_before_save(tmp_path):
    assert hasattr(bills, 'validate_file'), 'bills selection not checked'
    tmp_path.chmod(0o700)
    from ruby import collectors_local_setup as setup
    view = setup.status(tmp_path)
    for path in (tmp_path / 'missing.md', tmp_path):
        with pytest.raises(ValueError):
            setup.save_bills(tmp_path, str(path), True, view['revision'])
    bad = tmp_path / 'bad.md'
    bad.write_text('not a register')
    with pytest.raises(ValueError):
        setup.save_bills(tmp_path, str(bad), True, view['revision'])
    assert not (tmp_path / 'collectors.json').exists()
    good = tmp_path / 'bills.md'
    good.write_bytes((FIX / 'bills_register.md').read_bytes())
    setup.save_bills(tmp_path, str(good), True, view['revision'])
    assert config.load(tmp_path)['bills']['path'] == str(good)
    assert setup.status(tmp_path)['bills']['enabled'] is True


def test_handwritten_settings_same_result_after_other_source_save(tmp_path):
    tmp_path.chmod(0o700)
    p = tmp_path / 'collectors.json'
    p.write_text('{"weather":{"lat":10,"lon":20,"hours":12},"_comment":"keep","bills":{"enabled":false}}')
    p.chmod(0o600)
    before = config.load(tmp_path)
    http = FakeHTTP({weather.URL: (200, load('open_meteo_hourly.json'))})
    result = weather.collect(before['weather'], NOW, http=http)
    settings.update(tmp_path, 'bills', {'enabled': False}, expected_revision=settings.revision(tmp_path))
    assert config.load(tmp_path) == before
    assert weather.collect(config.load(tmp_path)['weather'], NOW, http=http) == result

def test_celsius_reaches_model_and_contract_copies():
    import hashlib
    from ruby import prompt, collectors_local_setup as setup
    http = FakeHTTP({weather.URL: (200, load('open_meteo_hourly.json'))})
    result = weather.collect({'lat': 10, 'lon': 20, 'temperature_unit': 'celsius'}, NOW, http=http)
    text = prompt.render_record(result.records[0], None, False)
    assert 'temp_max_c' in text and 'celsius' in text and 'temp_max_f' not in text
    repo = Path(__file__).resolve().parents[2]
    core_copy = (repo / 'core/docs/design/controls-collectors-setup-v1.md').read_bytes()
    assert (repo / 'controls/contract/controls-collectors-setup-v1.md').read_bytes() == core_copy
    assert hashlib.sha256(core_copy).hexdigest() == setup.CONTRACT_SHA256


def test_weather_save_is_explicit_and_keeps_register(tmp_path):
    from ruby import collectors_local_setup as setup
    tmp_path.chmod(0o700)
    status = setup.status(tmp_path)
    assert status['weather']['enabled'] is False and status['bills']['enabled'] is False
    assert list(tmp_path.iterdir()) == []
    saved = setup.save_weather(tmp_path, lat=10, lon=20, city='Exampleton', temperature_unit='celsius', enabled=True, revision=status['revision'])
    assert saved['weather']['temperature_unit'] == 'celsius'
    assert 'bills' not in json.loads((tmp_path / 'collectors.json').read_bytes())
    with pytest.raises(ValueError):
        setup.save_weather(tmp_path, lat=91, lon=20, city='Exampleton', temperature_unit='celsius', enabled=True, revision=saved['revision'])

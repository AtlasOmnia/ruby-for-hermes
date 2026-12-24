"""Controls' optional local bills and Open-Meteo setup. Nothing enabled implicitly."""
from __future__ import annotations

import math
from pathlib import Path

from . import collectors_setup as settings
from .collectors import bills

CONTRACT = 'ruby-collectors-setup/v1'
CONTRACT_SHA256 = '87f91287e5cc02a9fb0144d4fbd4f96075b89c80b3dcc024be9815a4a2dbaf58'


def status(data):
    raw, doc = settings._read(Path(data))
    weather = doc.get('weather', {})
    register = doc.get('bills', {})
    return {'contract': CONTRACT, 'contract_sha256': CONTRACT_SHA256, 'revision': settings._revision(raw),
            'weather': {'enabled': weather.get('enabled', bool(weather)) is not False,
                        'lat': weather.get('lat'), 'lon': weather.get('lon'),
                        'city': weather.get('city', ''),
                        'temperature_unit': weather.get('temperature_unit', 'fahrenheit')},
            'bills': {'enabled': register.get('enabled', bool(register)) is not False,
                      'path': register.get('path') or ''}}


def save_weather(data, *, lat, lon, city, temperature_unit, enabled, revision, declare=None):
    if (type(enabled) is not bool or temperature_unit not in ('fahrenheit', 'celsius')
            or not isinstance(city, str) or len(city) > 300
            or any(ord(c) < 32 for c in city)
            or type(lat) not in (int, float) or type(lon) not in (int, float)
            or not math.isfinite(lat) or not math.isfinite(lon)
            or not -90 <= lat <= 90 or not -180 <= lon <= 180):
        raise ValueError('Choose a city and Celsius or Fahrenheit before saving.')
    settings.update(data, 'weather', {'lat': lat, 'lon': lon, 'city': city,
                    'temperature_unit': temperature_unit, 'enabled': enabled}, expected_revision=revision,
                    declare=declare)
    return status(data)


def save_bills(data, path, enabled, revision, declare=None):
    if type(enabled) is not bool:
        raise ValueError('Choose whether bills are enabled.')
    if enabled:
        path = bills.validate_file(path)
    elif not isinstance(path, str):
        raise ValueError('Bills file path must be text.')
    settings.update(data, 'bills', {'path': path, 'enabled': enabled}, expected_revision=revision, declare=declare)
    return status(data)

"""Coarse clocks must not leave stale place filters in memory."""
import os
from datetime import datetime, timezone
from ruby import validate


def test_same_timestamp_same_size_rewrite_and_corrupt_snapshot(tmp_path):
    path = tmp_path / validate.PLACES_FILE
    validate.save_calendar_places(tmp_path, ['Room A'], datetime.now(timezone.utc), ok=True)
    saved = path.stat()
    assert validate.place_denylist(tmp_path) == ['Room A']
    raw = path.read_bytes()
    for content, expected in [(raw.replace(b'Room A', b'Room B'), ['Room B']), (b'{' * len(raw), []), (raw, ['Room A'])]:
        path.write_bytes(content)
        os.utime(path, ns=(saved.st_atime_ns, saved.st_mtime_ns))
        assert path.stat().st_mtime_ns == saved.st_mtime_ns
        assert validate.place_denylist(tmp_path) == expected
    path.unlink()
    assert validate.place_denylist(tmp_path) == []

def test_legacy_windows_place_list_survives_utf8_conversion(tmp_path, monkeypatch):
    import json
    monkeypatch.setattr(validate, '_WINDOWS_PLACE_CODEC', 'cp1252', raising=False)
    path = tmp_path / validate.PLACES_FILE
    now = datetime.now(timezone.utc)
    doc = {'schema': validate.PLACES_SCHEMA, 'calendar': {'places': ['Joe’s Café'], 'fetched_at': now.isoformat()},
           'body': [{'place': 'Théâtre Nord'}]}
    path.write_bytes(json.dumps(doc, ensure_ascii=False).encode('cp1252'))
    assert validate.place_denylist(tmp_path) == ['Joe’s Café', 'Théâtre Nord']
    assert validate.place_list_health(tmp_path, now)['state'] == 'ok'
    validate.save_calendar_places(tmp_path, ['東京'], now, ok=True)
    assert json.loads(path.read_bytes().decode('utf-8'))['body'] == doc['body']
    assert validate.place_denylist(tmp_path) == ['東京', 'Théâtre Nord']
    monkeypatch.setattr(validate, '_WINDOWS_PLACE_CODEC', None)
    validate._PLACES_CACHE.clear()
    assert validate.place_denylist(tmp_path) == ['東京', 'Théâtre Nord']

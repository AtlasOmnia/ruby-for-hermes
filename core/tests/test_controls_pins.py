"""Cross-tree byte and closure checks. Do not load the dashboard or start Hermes."""
import ast
import hashlib
import importlib.util
from pathlib import Path
import subprocess
import sys

CORE = Path(__file__).resolve().parents[1]
CONTROLS = CORE.parent / 'controls'
SCRIPTS = CONTROLS / 'scripts'


def table(name):
    tree = ast.parse((CONTROLS / 'dashboard/plugin_api.py').read_bytes())
    matches = []
    for statement in tree.body:
        if isinstance(statement, ast.AnnAssign):
            targets = [statement.target]
        elif isinstance(statement, ast.Assign):
            targets = statement.targets
        else:
            continue
        if any(getattr(t, 'id', None) == name for t in targets):
            matches.append(ast.literal_eval(statement.value))
    value, = matches
    assert value
    return value


def check_bytes(pins):
    changed = {rel: hashlib.sha256((CORE / rel).read_bytes()).hexdigest() for rel in pins}
    assert not {k: (pins[k], v) for k, v in changed.items() if v != pins[k]}


def closure(*entries):
    spec = importlib.util.spec_from_file_location('pin_missions', SCRIPTS / 'pin_missions.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    files = set()
    for entry in entries:
        module.ENTRY = entry
        files.update(module.closure(CORE))
    return files


def check_script(script):
    result = subprocess.run([sys.executable, '-IBS', str(SCRIPTS / script), str(CORE), '--check'],
                            capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


def test_mission_manifest_matches_core():
    check_script('pin_missions.py')


def test_notices_trust_matches_core_bytes():
    check_bytes(table('NOTICES_TRUST'))


def test_notices_trust_keys_are_the_import_closure():
    assert set(table('NOTICES_TRUST')) == closure('ruby/native_jobs.py', 'ruby/paths.py')


def test_preview_pins_match_core():
    assert set(check_script('pin_preview.py').splitlines()) == {
        'PERSONAL_PREVIEW_TRUST current', 'COMMUNITY_PREVIEW_TRUST current'}


def test_personal_module_stays_inside_preview_snapshot():
    assert closure('ruby/personal.py') <= set(table('PERSONAL_PREVIEW_TRUST'))


def test_assignments_trust_is_the_exact_import_closure():
    pins = table('ASSIGNMENTS_TRUST')
    check_bytes(pins)
    # The entry's own packages run first; closure() lists them only when something names them.
    assert set(pins) == closure('ruby/__init__.py', 'ruby/assignments/__init__.py', 'ruby/assignments/lifecycle.py')


def test_other_trust_tables_match_core():
    for name in ('PROVIDER_TRUST', 'HOST_TRUST', 'COMMUNITY_PREVIEW_TRUST', 'WATCH_TRUST'):
        check_bytes(table(name))
    check_bytes({table('_OUTPUT_ENTRY'): table('_OUTPUT_PIN')})

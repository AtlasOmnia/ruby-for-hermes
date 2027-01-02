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
    for name in ('PROVIDER_TRUST', 'HOST_TRUST', 'COMMUNITY_PREVIEW_TRUST', 'WATCH_TRUST', 'TICKTICK_TRUST'):
        check_bytes(table(name))
    check_bytes({table('_OUTPUT_ENTRY'): table('_OUTPUT_PIN')})


def test_snapshot_children_cannot_load_unlisted_spaces_modules(tmp_path):
    """Run the shipped entry points; make unlisted modules available on a fallback path."""
    import json
    probe = r"""
import importlib, runpy, sys
from pathlib import Path
entry = Path(sys.argv.pop(1))
root = Path(sys.argv.pop(1))
ambient = Path(sys.argv.pop(1))
sys.path.append(str(ambient))
try:
    runpy.run_path(str(entry), run_name='__main__')
except SystemExit:
    pass
assert 'ruby' in sys.modules
import ruby.spaces.service
assert Path(ruby.spaces.service.__file__).resolve() == root / 'ruby/spaces/service.py'
for part in ('worker', 'conversation', 'feeds', 'relevance'):
    name = 'ruby.spaces.' + part
    assert (ambient / 'ruby/spaces' / (part + '.py')).is_file()
    try:
        importlib.import_module(name)
    except ModuleNotFoundError as exc:
        assert exc.name == name
    else:
        raise AssertionError(name)
print('isolated')
"""
    home = tmp_path / 'home'
    home.mkdir()
    for kind in ('notices', 'missions'):
        root = tmp_path / kind
        root.mkdir()
        if kind == 'notices':
            files = table('NOTICES_TRUST')
            entry = root / table('NOTICES_DRIVER')
            entry.write_text(table('NOTICES_DRIVER_SOURCE'), encoding='utf-8')
            agent = tmp_path / 'host'
            agent.mkdir()
            (agent / 'hermes_constants.py').write_text("def get_hermes_home(): return ''\n", encoding='utf-8')
            args = ['--home', str(home), '--agent', str(agent)]
        else:
            doc = json.loads((CONTROLS / 'dashboard/mission_trust.json').read_bytes())
            files = doc['files']
            entry = root / doc['entry']
            args = ['--data-dir', str(home / 'workspace')]
        for rel, digest in files.items():
            body = (CORE / rel).read_bytes()
            assert hashlib.sha256(body).hexdigest() == digest
            target = root / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(body)
        result = subprocess.run([sys.executable, '-IB', '-c', probe, str(entry), str(root), str(CORE), *args],
                                cwd=home, input='{"op":"unknown","payload":{}}', text=True,
                                capture_output=True, timeout=30)
        assert result.returncode == 0 and result.stdout.endswith('isolated\n'), result.stderr

"""A new file after preflight must not be archived or reported as a clean refusal."""
from test_rubyctl import ctl, pytestmark
from test_spaces_pause_cycle import World


def test_uninstall_reports_late_workspace_drift(tmp_path):
    w = World(tmp_path)
    assert ctl(tmp_path, "install").returncode == 0
    w.enroll()
    w.hold("cli")
    sentinel = w.data / "spaces" / "other.txt"
    package = w.profile / "scripts" / "ruby"
    assert package.is_dir()
    # Model an outside writer at the real filesystem boundary, after removal has begun.
    hook = tmp_path / "hooks"
    hook.mkdir()
    (hook / "sitecustomize.py").write_text(
        "import sys, os\n"
        "def drift(event, args):\n"
        f"    if event == 'os.rmdir' and os.fsdecode(args[0]) == {str(package)!r}:\n"
        f"        with open({str(sentinel)!r}, 'xb') as f: f.write(b'foreign')\n"
        "sys.addaudithook(drift)\n", encoding="utf-8")
    done = ctl(tmp_path, "uninstall", extra_env={"PYTHONPATH": str(hook)})
    assert not package.exists() and sentinel.read_bytes() == b"foreign", done.stdout + done.stderr
    assert (w.data / "HOLD").exists()
    assert "UNINSTALL INCOMPLETE" in done.stdout and "UNINSTALL OK" not in done.stdout, done.stdout
    assert done.returncode == 1

# Contributing

Thanks for helping. This is a pre-release beta, so please open an issue to discuss a change before sending a large
pull request. Security problems go through [SECURITY.md](SECURITY.md), not public issues.

## Ground rules

- **Synthetic data only.** Tests, fixtures, examples, screenshots and bug reports use invented records: made-up
  titles, `example.org` / `example.com` domains, invented tokens that are obviously fake. Never commit real messages,
  calendar entries, mail, contacts, addresses, tokens, database files, logs or machine-specific paths.
- **No network in tests.** Every model, chat and HTTP call goes through an injected fake transport. A test must not
  depend on, or reach, a real model server, Telegram, a source API or a real Hermes home.
- **Safety stays at least as strict.** Do not loosen a validator rule, a cap, a lane rule, HOLD, the service stop or
  the practice-mode default to make a test pass. If a safety test fails, fix the code or explain in the pull request
  why the test itself was wrong.
- **Never weaken a test to hide a failure.** Skips need a stated reason (for example "Hermes agent not present").
- **Standard library only** at runtime in `core/` (`requires-python >= 3.11`), with the exceptions listed under
  "Dependencies" in [core/README.md](core/README.md). They all come from Hermes' own Python: `rubyctl.py` needs the
  cron store API and a YAML reader (PyYAML or `ruamel.yaml`), look-up-only questions (`ruby/asks.py`) need that YAML
  reader, and the Ideas engine needs Hermes' cron module. Don't add another third-party import.
- **Lane names.** The protected work lane is `work` in code, settings and protocol, and `WORK` in labels. Keep the
  two components consistent.

## Running the tests

Run the suites from a disposable environment, so nothing can read or write your real home, Hermes profiles or temp
directory. From the repository root:

```
ROOT="$(cd "$(mktemp -d "${TMPDIR:-/tmp}/ruby-tests.XXXXXX")" && pwd -P)"
mkdir -p "$ROOT"/home "$ROOT"/tmp "$ROOT"/hermes "$ROOT"/kanban "$ROOT"/gwlock "$ROOT"/runtime
AGENT="$HOME/.hermes/hermes-agent"            # your Hermes checkout (it has venv/ and cron/)
(cd core && env -i PATH="$AGENT/venv/bin:/usr/bin:/bin" LANG=C.UTF-8 \
  HOME="$ROOT/home" TMPDIR="$ROOT/tmp" HERMES_HOME="$ROOT/hermes" HERMES_KANBAN_HOME="$ROOT/kanban" \
  HERMES_GATEWAY_LOCK_DIR="$ROOT/gwlock" HERMES_RUNTIME_DIR="$ROOT/runtime" RUBY_NO_NETWORK=1 \
  HERMES_AGENT_DIR="$AGENT" \
  python3 -m pytest -q --ignore=tests/test_rubyctl_plugin_cli.py)
rm -rf "$ROOT"
```

Notes:

- Keep `ROOT` outside `~/.hermes`. The practice travel tool refuses any folder inside a Hermes home, so with a temp
  directory in there the `tests/test_b9_*.py` tests fail with `sim:unsafe_dir`.
- `RUBY_NO_NETWORK=1` makes Ruby's Hermes, local-model and TickTick routes refuse before anything is opened. While a test
  runs, `tests/conftest.py` lifts it inside the test process, because the tests inject their own transports. Instead it
  refuses `connect`, `connect_ex` and `sendto` to any other machine, and to port 18080 on this one (the port in Ruby's
  examples, where a real model server may be listening) unless the test opened that port itself.
- Programs a test starts with `subprocess` get `RUBY_NO_NETWORK=1` unless the test sets the variable itself. They don't
  have the connection guard, and neither do `multiprocessing` children, which don't get the variable either.
- The guard is a safety net, not a sandbox. It doesn't stop name lookups, other ports on this computer, or module-wide
  and session-wide fixtures, which run before it.
- The checkout's `venv/` needs `pytest` and PyYAML. A current Hermes keeps its own environment outside the checkout and
  installs neither, so make a separate clone for testing and give it one:
  `UV_PROJECT_ENVIRONMENT=venv uv sync --frozen --group dev --group test --python 3.14`, then
  `uv pip install --python venv/bin/python pyyaml` (`venv\Scripts\python.exe` on Windows).
- Two tests in `tests/test_loop_journey.py` and a few others compare with an older commit. They skip in a source
  archive or a shallow clone.
- Tests that drive `rubyctl.py` need Hermes' cron store API and skip without `HERMES_AGENT_DIR` (with `HOME` pointing
  at the disposable directory, the default location is not found). They use a fake `hermes` CLI.
- `tests/test_rubyctl_plugin_cli.py` runs the real `hermes plugins enable|disable` CLI against a temporary home. It is
  left out above; drop the `--ignore` to include it.
- `tests/test_imsg_loader.py` needs the separate iMessage platform plugin and skips without it.
- Use `umask 022` or stricter (`077`). Mission storage refuses folders that the group can write, so with a
  group-writable umask such as `002` many `tests/missions` tests fail. That refusal is intended.
- On Linux, see also [docs/LINUX.md](docs/LINUX.md#running-the-offline-test-suite).

The demo is also a quick end-to-end check of the tick and Daily Rhythm path. The `diff` prints nothing and exits 0
when the output matches `demo/expected-output.txt`:

```
"$HOME/.hermes/hermes-agent/venv/bin/python" demo/sample_briefing.py \
  --workdir "$(mktemp -d "${TMPDIR:-/tmp}/ruby-demo.XXXXXX")" | diff demo/expected-output.txt -
```

Ruby Controls has its own suites (backend against the real Hermes host app in a synthetic root, and UI tests with
node). Their commands and requirements are in [controls/README.md](controls/README.md#tests). The backend suite's
Ruby candidate is the `core/` directory, not the repository root, and its synthetic root must be a physical path
(resolve it with `pwd -P`: on macOS `/tmp` and `/var` are symbolic links, and a root reached through one is refused
as `unsafe_path`).

## Controls contracts

Keep the wire contracts in `controls/contract/` byte-identical to their counterparts in `core/docs/design/`.
Update both copies and any applicable pins in the same pull request. The package compares only the texts listed in
`controls/scripts/rc_package.py`’s `CONTRACT_PINS` with their SHA-256 constants in `controls/dashboard/plugin_api.py`
(`contract_mismatch` on drift). Spaces shares the schema name `ruby-spaces/v1` and Controls checks Ruby code against
`controls/dashboard/spaces_trust.json`, not a digest of `controls-spaces-v1.md`. Check all mirrored copies with:

```
(for f in controls/contract/*.md; do cmp "$f" "core/docs/design/$(basename "$f")" || exit 1; done)
```

## Pull requests

- Keep a change focused, and say what you ran (the commands above) and what you observed.
- Update `CHANGELOG.md` and, for a component change, that component's version and changelog.

## License

Ruby for Hermes is released under the [MIT License](LICENSE). By sending a contribution you agree that it is licensed
under those same terms, and you confirm you have the right to contribute it.

- The root [LICENSE](LICENSE) covers first-party files; new files need no license header.
- Do not add code, data or images you did not write unless their license is MIT-compatible. Say in the pull request
  where they come from and under which license, and keep any upstream copyright or license notice they carry.
- Code from a separate project that is copied in for tests only (such as
  `core/tests/fixtures/calendar_executor/protocol.py`) keeps its upstream terms; state its origin in a README next to
  it.

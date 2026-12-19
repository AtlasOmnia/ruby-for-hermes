# Hermes-compat campaign (fix/hermes-compat-gates)

Goal: make Ruby's Hermes-integration layer fail *loudly and early* on a Hermes
update instead of silently going quiet. All changes stay inside this repo — no
stock Hermes code is touched.

## Baseline (pristine main @ 6f87baa, this box, Hermes v1.0.4 canary 20261214)

`RUBY_NO_NETWORK=1 PYTHONPATH=~/.hermes/hermes-agent ~/.hermes/hermes-agent/venv/bin/python -m pytest -q`
over tests/test_channel7.py tests/test_group_admin.py tests/test_rubyctl_plugin_cli.py:
**5 failed, 19 passed, 16 skipped.**

Pre-existing failures (all in test_rubyctl_plugin_cli.py):
- test_real_cli_uninstall_disables_plugin_and_removes_files
- test_real_cli_double_uninstall_is_clean
- test_real_cli_uninstall_after_manual_plugin_dir_deletion
- test_real_cli_uninstall_cleans_stale_enabled_entry_without_manifest
- test_real_cli_reinstall_and_upgrade_keep_plugin_enabled

Hypothesis (not chased in this campaign): the tests mkdir a temp
`profiles/ruby` without registering it live, and this Hermes'
`profile_exists`/`named_profile_is_live` then rejects it →
`verify_profile` raises `profile_unverified` → "native notices status
unreadable". Exactly the drift class this campaign gates against, but the
fix belongs to the uninstall-path owner, not here.

## Fixes

- F1 `core/ruby/compat.py`: hard probes (registered hooks ⊆ Hermes
  `VALID_HOOKS`; Hermes version within `TESTED_HERMES_SPEC` via Hermes' own
  `requires_hermes_error`) + soft probes (private `cron.scheduler` symbols
  `native_targets` borrows). Wired into `rubyctl.hermes_incompatibility`
  (gates all 5 write paths + status/verify) and status/verify warnings.
- F2 manifests: `requires_hermes` on ruby_feedback / ruby_model /
  ruby-controls; add missing `post_gateway_admission` to ruby_feedback
  `provides_hooks`; flip test_channel7's "needs one manifest line" pin.
- F3 CI matrix: weekly GitHub Action running the Hermes-facing tests against
  Hermes v1.0.4 tag + main.

## Gate evidence

Red loops (all observed failing before the implementation):
- tests/test_compat.py: collection error (no ruby.compat) -> 18 passed after.
- scripts/check_compat_workflow.py: "missing workflow" exit 1 -> CHECKER-GREEN after.
- Round 2 (after omp review): checker red on fetch-depth / pip-install /
  HERMES_AGENT_DIR pins -> green after workflow fix; native_targets pin test
  red on the un-pinned 4th borrowed symbol -> green after DELIVERY_FUNCS grew
  `resolve_cron_destination` (a real gap the review's finding #7 exposed).

Mutation checks (each sabotage -> named test fails):
- hook probe neutered (`missing = []`) -> test_renamed_hook fails
- version probe neutered (`err = None`) -> test_version_above fails
- soft probe blind to SCHEDULER_ATTRS -> test_missing_private_scheduler_symbol fails
- rubyctl hard wiring removed (`probs = []`) -> test_rubyctl_blocks_writes fails
- manifest spec loosened -> test_every_manifest_pins_the_tested_hermes_range fails
- provides_hooks line dropped -> declaration test AND channel7 flip test fail
- version probe dropped from hard_problems composition -> composes test fails (round 2)
- status/verify soft-warning loop deleted -> status_branch source-pin test fails (round 2)
- SCHEDULER_ATTRS / DELIVERY_FUNCS shrunk -> tuples_match pin test fails (round 2)

Independent review (omp -p, fresh context, full diff): 7 findings — 3 CI
blockers (setup.py blocks `pip install ./hermes-agent`; HERMES_AGENT_DIR unset
so channel7 skipped in CI; shallow main clone makes the version gate vacuous)
and 4 surviving mutations. All verified against the real tree and all fixed;
the CI trio are now pinned by the checker itself.

Hermeticity: without Hermes on sys.path the suite is 12 passed / 6 skipped
(Hermes-only probes skip, they do not fail).

Full Hermes-facing subset with HERMES_AGENT_DIR set (un-skips channel7):
`5 failed, 53 passed` — the 5 are the pre-existing profile_unverified failures
above, unchanged; baseline with the same env was 5F/35P, so +18 new tests
green, zero new failures.

CI matrix note: hermes-compat.yml is structurally checked by
scripts/check_compat_workflow.py (matrix, fail-fast, permissions, fetch-depth,
no-pip-install, env vars) but has not executed on a runner yet (fork not
pushed); omp verified the corrected pytest command passes 33/16-skipped and
16/16 channel7 in a clean venv with only pytest+pyyaml+ruamel.

Scope note: `hermes_incompatibility` gates 4 write paths (install :719,
missions :1047, reschedule :1103, upgrade :1157) plus status/verify :3053.
Uninstall is deliberately ungated — removal must work on a broken Hermes.

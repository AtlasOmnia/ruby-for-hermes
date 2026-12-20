# Hermes compatibility checks

`rubyctl` checks the actual `cron.jobs` call signatures and the hooks Ruby
registers before install, upgrade, reschedule and mission writes. Missing
capabilities, an unavailable version gate or a version below `>=1.0` block
these operations. The three plugin manifests enforce the same minimum through
Hermes' own loader. Uninstall remains available on a broken host.

`>=1.0,<1.1` is the tested range, not a loader ceiling. A newer Hermes that
passes the hard checks can proceed. `status` and `verify` warn about untested
versions and about missing private scheduler helpers. When those helpers are missing,
native discovery returns no targets; Ruby does not substitute a configured destination. Hermes' version comparison
is permissive for unknown versions; capability checks still apply.

## Weekly and manual matrix

The `hermes-compat` workflow checks out v1.0.4 and main with tags. It uses
Python 3.14 and the host's locked runtime dependencies without building the
Hermes package. A direct gateway import exposes dependency failures before
pytest. From `core/` in the prepared environment, with `HERMES_AGENT_DIR` and
`PYTHONPATH` pointing at the checkout, `HERMES_DISABLE_LAZY_INSTALLS=1` and
`RUBY_NO_NETWORK=1`, run:

```sh
python -c 'import sys; from ruby.compat import scheduler_problems; sys.exit("\n".join(scheduler_problems()) or 0)'
python -m pytest -q -rs --junitxml=compat.xml tests/test_compat.py tests/test_channel7.py tests/test_group_admin.py
python scripts/check_compat_workflow.py compat.xml
```

The scheduler probe checks the actual checkout without doubles, independently
of tested-version warnings. The checker requires every expected `test_channel7`
case exactly once, including both platform variants, with no skips, failures,
errors or unexpected cases. Without a report it
checks workflow structure only. A local run without gateway dependencies may
skip those cases; that is not evidence of gateway compatibility. Advance the
tested ceiling only after exercising the hosted paths and `rubyctl verify`.

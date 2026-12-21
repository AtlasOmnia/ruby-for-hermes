"""PLAN-R3 T6: the prep lookup (``ruby-prep`` profile), Ruby's side.

Ruby-side modules: :mod:`.protocol` (request / response shapes, limits, origin rule, code-built texts; stdlib only,
shared with the worker), :mod:`.health` (the one frozen health term list), :mod:`.store` (the package's own
tables), :mod:`.collect` (issue from an authenticated acceptance, per-tick collection, expiry, delivery, the
content-free ready record). Worker-only network code (T7) lives in ``worker.py`` / ``adapters.py`` and is never
imported from here.

API for the ``event_lookup`` suggestion (T6b), all in code:
- ``protocol.check_lookup(item, params, categories=(), prep_city=None)`` -> refusal code or None;
- ``protocol.render_offer(params)`` -> the shown-is-sent sentence; ``protocol.params_hash(params)``;
- ``collect.installed(data)`` (read once per tick; any doubt = False), ``collect.load_city(data)``;
- ``collect.issue_request(conn, data, item=, params=, source=, now=, shown_sha256=)`` -> request id, only from the
  authenticated reply; ``collect.ready(conn, now)`` -> ``[{kind, age_min, request_id}]``.

Wired in T6b: ``judge_tick`` reads ``collect.installed`` once per tick (the installer's manifest marker and the
queue), checks the judge's ``event_lookup`` with ``collect.check_suggestion``, appends ``render_offer`` and stores the
shown parameters with ``collect.bind_offer``; ``feedback`` passes a reply ``go`` to ``collect.accept_by_message``
(the only caller of ``issue_request``); the judge sees ``collect.prompt_section`` (ready records only).
"""

"""Bounded local missions (Ruby Beta 5).

A mission turns one user-configured local event record into verified local preparation (a brief, drafts, a
checklist or a comparison) before its decision deadline. The package is transport-independent: research and
rendering are injected by the caller (``prepare``), the caller owns the fresh composite ``gate``, and nothing here
reaches the network, a model, Hands, a queue, a provider credential or a legacy Ruby store.

Modules:

* :mod:`ruby.missions.policy`    settings schema, capability decisions, event admission schema, recipes.
* :mod:`ruby.missions.store`     private SQLite ledger at ``<data>/missions/ledger.db``: leases, fences, budgets.
* :mod:`ruby.missions.artifacts` inert output validation, exclusive no-clobber files, verified readback.
* :mod:`ruby.missions.feedback`  structured feedback, bounded counters, reviewable ranking proposals.
* :mod:`ruby.missions.engine`    ``run_once`` orchestrator and the inspect / cancel / approve / undo API.
"""

"""Scheduled mission worker: ``main() -> int`` is the zero-argument entry the optional job reaches.

``ruby_missions.py`` (lifecycle lane) calls :func:`main` only for an on-time fire of the registered job. Registration
is not permission: this worker decides from the runtime configuration alone.

One fire = one :func:`run`:

1. Load ``<data>/missions/runtime/config.json``; absent -> nothing happens and nothing is created. A local
   revocation fence (a restrictive change whose invalidation failed) is reconciled first; while it stays, the fire
   is gated (``revocations_pending``) and no work runs. Disabled -> nothing else happens.
2. Fresh composite gate (:func:`ruby.missions.configuration.gate_state`): what the work depends on unchanged since
   the fire began (:func:`~ruby.missions.configuration.work_key`; learning feedback, decisions or cancelling
   another mission never withhold this one) and enabled, no fence, no HOLD / unreadable STOP / STOP since consent,
   firewall environment and profile as enrolled, inside hours. The engine rechecks it before claim, around ``prepare``, before staging, listing, retention and
   notification; research rechecks it before every source read and before release.
3. ``engine.run_once`` with the derived settings, the complete authoritative event list and the user's trusted
   local zone (Controls v4 hours, else Ruby's legacy runtime zone) for the local-day cap (refused
   ``invalid:hours_timezone`` for an invalid setting, ``timezone_unavailable`` when the zone cannot be loaded).
   ``prepare`` is the research adapter: the enrolled catalog only, the latest-start rule (15 minutes before the
   decision deadline)
   added to the gate, public reads only when ``public_research`` is effective and only through
   :class:`ruby.missions.budget.BoundedFetch` (persisted cap across retries). A retryable research refusal becomes
   a transient error (bounded engine retry on a later fire); anything else fails the attempt.
4. stdout: nothing, or one content-free line when packets became ready. Exit 0 for ran / disabled / gated / busy,
   1 for a refusal or ledger problem.

After that, whatever came of it, the same fire does at most one step of a quote comparison the person started in
Controls (:mod:`ruby.assignments.worker`). The two share only the fire: neither needs or grants the other's consent.
"""
from __future__ import annotations

import os
import time as _time
from datetime import datetime, timedelta
from pathlib import Path

from ruby.missions import budget, configuration as C, engine, policy, research

OK_STATUSES = ("ran", "disabled", "gated", "busy")
PROACTIVE_LINE = "ruby missions: {n} proactive preparation preview(s) ready; open them with the local mission CLI: proactive show"


class PrepareRefused(Exception):
    """Content-free research refusal; ``transient`` marks a safe retryable read failure for the engine."""

    def __init__(self, code: str, *, transient: bool):
        super().__init__(code)
        self.code = code
        self.transient = transient


def _now() -> datetime:
    from ruby import ideas            # Ruby's scheduler clock (the same one the job lifecycle checks fires with)
    return ideas._now()


def _zone(data=None, now: datetime | None = None):
    """The local-day zone: the user's trusted Controls v4 hours zone for ``data`` (``ideas.tz_name``), the legacy
    runtime zone without ``data``. ``ideas.IdeasError`` for an invalid zone setting."""
    from zoneinfo import ZoneInfo
    from ruby import ideas
    return ZoneInfo(ideas.tz_name(data, now)) if data is not None else ideas._tz()


def _production_fetch(allowed_hosts):
    from ruby.missions import transport
    return transport.production_fetch(allowed_hosts)


def make_prepare(data: Path, doc: dict, cfg: policy.Settings, *, clock, fetch_factory=None):
    """The engine's ``prepare(event, *, gate, now)`` bound to the enrolled catalogs of ``doc``."""
    factory = fetch_factory or _production_fetch

    def prepare(event, *, gate, now):
        cat = doc["catalogs"].get(event.get("catalog_id"))
        deadline = C._aware(event.get("deadline"))
        if cat is None or deadline is None or cat["kind"] != event.get("kind"):
            raise PrepareRefused("catalog_unavailable", transient=False)

        def mission_gate() -> bool:
            try:
                return gate() is True and clock() < deadline - policy.LATEST_START
            except Exception:  # noqa: BLE001
                return False

        def engine_gate_open() -> bool:
            try:
                return gate() is True
            except Exception:  # noqa: BLE001
                return False

        fetch = None
        if any("url" in s for s in cat["sources"]):
            if policy.decide(cfg, "public_research", event["lane"], now=now).mode == "off":
                raise PrepareRefused("public_research_off", transient=False)
            fetch = budget.BoundedFetch(factory(cat["allowed_hosts"]), data, budget.key_for(event),
                                        cap=cfg.caps["public_reads_per_mission"], expires=deadline, clock=clock)
        try:
            return research.prepare(event, cat, fetch=fetch, gate=mission_gate, now=now)
        except research.ResearchRefused as exc:
            if exc.code == "gate_closed":
                if not engine_gate_open():
                    return {}         # the engine sees its closed gate and withholds (no output, attempt counted)
                raise PrepareRefused("latest_start_passed", transient=False) from None
            raise PrepareRefused(exc.code, transient=bool(exc.retryable)) from None
    return prepare


def run(data, *, now: datetime, fetch_factory=None, monotonic=None, prep_model=None,
        prep: bool = True) -> dict:
    """One fire for workspace ``data``. Content-free summary (the engine's, or disabled / gated / refused). Beta 8:
    with its own recorded consent only, the summary also carries ``proactive`` (:func:`ruby.missions.proactive.step`,
    content-free counts; ``prep_model`` is a test seam). ``prep=False`` (``run-once``) never
    runs that step and reports it as skipped. A failing proactive hook never costs the engine summary."""
    mono = monotonic or _time.monotonic
    t0 = mono()

    def clock() -> datetime:
        return now + timedelta(seconds=max(0.0, mono() - t0))

    try:
        doc = C.load(data)
    except C.ConfigError as exc:
        return {"status": "refused", "reason": exc.code}
    if doc is None:
        return {"status": "disabled"}
    try:
        fenced = not C.reconcile(data, now=now)
    except C.ConfigError as exc:
        return {"status": "refused", "reason": exc.code}
    if not doc["enabled"]:
        return {"status": "disabled"}
    if fenced:
        return {"status": "gated", "reason": "revocations_pending"}
    try:
        doc = C.load(data)
    except C.ConfigError as exc:
        return {"status": "refused", "reason": exc.code}
    if doc is None or not doc["enabled"]:
        return {"status": "disabled"}
    pin = C.work_key(doc)
    code = C.gate_state(data, revision=None, now=now, pin=pin)
    if code is not None:
        return {"status": "gated", "reason": code}
    from ruby import ideas
    try:
        zone = _zone(data, now)
    except ideas.IdeasError as exc:  # an invalid zone setting: refuse, never fall back to another day
        return {"status": "refused", "reason": exc.code}
    except Exception:  # noqa: BLE001 — no zone data: the local-day cap cannot be applied
        return {"status": "refused", "reason": "timezone_unavailable"}
    settings = C.engine_settings(doc)
    cfg = policy.load_settings(settings)
    gate = C.make_gate(data, pin=pin, clock=clock)
    prepare = make_prepare(Path(data), doc, cfg, clock=clock, fetch_factory=fetch_factory)
    summary = engine.run_once(Path(data), settings, C.event_list(doc), now=now, gate=gate, prepare=prepare,
                              day_zone=zone)
    try:
        from ruby.missions import proactive
        if proactive.wanted(data):            # Beta 8 proactive preparation: only with its own recorded consent
            summary["proactive"] = proactive.step(Path(data), now=clock().astimezone(zone), gate=gate,
                                                  model=prep_model, clock=clock, monotonic=mono) \
                if prep else {"state": "skipped", "code": "run_once"}
    except Exception as exc:  # noqa: BLE001 — the engine's result is kept; the step reports a content-free refusal
        summary["proactive"] = {"state": "refused", "code": "internal_" + type(exc).__name__.lower()[:30]}
    return summary


def _home() -> Path | None:
    """The Ruby profile home this file is installed in (``<home>/scripts/ruby/missions/worker.py``)."""
    here = Path(__file__).absolute()
    parts = here.parents
    if (parts[0].name != "missions" or parts[1].name != "ruby" or parts[2].name != "scripts"
            or parts[3].name != "ruby" or parts[4].name != "profiles" or here.is_symlink()):
        return None
    home = parts[3]
    env = os.environ.get("HERMES_HOME")
    if env and Path(env) != home:
        return None
    return home


def main() -> int:
    home = _home()
    if home is None:
        print("ruby missions: not run (layout)")
        return 1
    rc = _prep(home)
    return _comparison(home) or rc


def _comparison(home: Path) -> int:
    try:
        from ruby.assignments import worker as comparisons
        comparisons.step(home / "workspace", _now)
        return 0
    except Exception as exc:  # noqa: BLE001 — never print data; prep has already run
        print(f"ruby missions: comparison check failed (internal:{type(exc).__name__})")
        return 1


def _prep(home: Path) -> int:
    try:
        summary = run(home / "workspace", now=_now())
    except Exception as exc:  # noqa: BLE001 — never print data
        print(f"ruby missions: not run (internal:{type(exc).__name__})")
        return 1
    status = summary.get("status")
    for line in report_lines(summary):
        print(line)
    if status in OK_STATUSES:
        return 0
    print(f"ruby missions: not run ({summary.get('reason') or status})")
    return 1


def report_lines(summary: dict) -> list:
    """The job's stdout for one fire: content-free fixed lines only (never a title or preview text)."""
    lines = []
    ready = len(summary.get("notify") or [])
    if ready:
        lines.append(f"ruby missions: {ready} packet(s) ready; open them with the local mission CLI")
    prepared = (summary.get("proactive") or {}).get("prepared")
    if isinstance(prepared, int) and prepared > 0:
        lines.append(PROACTIVE_LINE.format(n=prepared))
    return lines

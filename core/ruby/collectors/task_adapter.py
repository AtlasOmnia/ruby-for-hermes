"""Provider-neutral read-only task collector over a reviewed host adapter (``ruby-task-sources/v1``).

``collect(cfg, now, *, inventory, mapping, read) -> base.Result``

* ``inventory``: ``provider_choices.discover(...)`` for the current profile. The collector itself calls
  ``provider_choices.resolve(inventory, role="tasks", key=cfg["adapter"], feature="read")``; an alias that is not
  available (tool gone, never reviewed, wrong role / feature) is never read and nothing falls back to another one.
* ``mapping``: the host's reviewed :class:`ruby.task_sources.TaskMapping` for that adapter. Its ``binding`` must be the
  resolved adapter's binding exactly; a dict or any other object is refused (configuration never describes a tool).
* ``read(binding, arguments, *, account, timeout) -> dict``: injected by the host (it owns provider access). It is
  called once with the mapping's fixed reviewed arguments; the exact profile account travels only as ``account``.
* ``cfg``: ``{"adapter": <alias>, "account": <exact profile account>, "timeout_s": <seconds>}`` (a planning firewall
  stamp, when present, must admit it first).

One read, no paging: the answer must carry the mapping's completeness flag. Every failure is a coverage entry with a
short code (never a message, account or item text) and no records. Records and coverage use the per-(alias, account)
source :func:`ruby.task_sources.source_label`; feed the result to :func:`ruby.task_sources.sync` for planning.
"""
from __future__ import annotations

import math
import re
import time
from datetime import datetime

from .. import planning_firewall as firewall, provider_choices, task_sources
from . import base

SOURCE = "tasks"           # coverage source only when the (alias, account) pair itself is unusable
ROLE, FEATURE = "tasks", "read"
_CODE = re.compile(r"^[a-z][a-z0-9_.:-]{0,39}$")
_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,39}$")
_clock = time.monotonic


def _settings(cfg) -> tuple[str, str, float]:
    if not isinstance(cfg, dict) or set(cfg) - {"adapter", "account", "timeout_s", firewall.KEY}:
        raise base.CollectorError("bad_config")
    key, account, timeout = cfg.get("adapter"), cfg.get("account"), cfg.get("timeout_s")
    if not isinstance(key, str) or not key:
        raise base.CollectorError("bad_adapter")
    if not isinstance(account, str) or not account.strip() or len(account) > 200:
        raise base.CollectorError("bad_account")
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) \
            or not 0 < timeout <= 120:
        raise base.CollectorError("bad_timeout")
    return key, account, float(timeout)


def _label(cfg) -> str:
    try:
        return task_sources.source_label(cfg["adapter"], cfg["account"])
    except Exception:  # noqa: BLE001 — an unusable pair reports under the generic name
        return SOURCE


def collect(cfg: dict, now: datetime, *, inventory, mapping, read) -> base.Result:
    label = _label(cfg) if isinstance(cfg, dict) else SOURCE

    def body() -> base.Result:
        base.admit(cfg)
        key, account, timeout = _settings(cfg)
        try:
            adapter = provider_choices.resolve(inventory, role=ROLE, key=key, feature=FEATURE)
        except ValueError:
            raise base.CollectorError("capability_unavailable") from None
        if not isinstance(mapping, task_sources.TaskMapping) or mapping.binding != adapter.binding:
            raise base.CollectorError("mapping_mismatch")
        if not callable(read):
            raise base.CollectorError("no_reader")
        start = _clock()
        try:
            doc = read(adapter.binding, dict(mapping.arguments), account=account, timeout=timeout)
        except base.CollectorError as exc:
            code = exc.code if isinstance(exc.code, str) and _CODE.fullmatch(exc.code) else "read_failed"
            raise base.CollectorError(code) from None
        except Exception as exc:  # noqa: BLE001 — reduced to a class name, never a message
            name = type(exc).__name__
            raise base.CollectorError(name if _NAME.fullmatch(name) else "read_failed") from None
        if _clock() - start > timeout:
            raise base.CollectorError("timeout")
        try:
            records = task_sources.normalize(doc, mapping, key=key, account=account, now=now)
        except task_sources.SourceError as exc:
            raise base.CollectorError(exc.code) from None
        except (ValueError, TypeError, OverflowError, RecursionError):
            raise base.CollectorError("bad_result") from None
        cov = task_sources.coverage(label, True, None, len(records))
        if mapping.windowed:
            cov.update(complete=False, windowed=True)
        return base.Result(records, cov)

    res = base.guarded(label, body)
    if res.coverage.get("ok"):
        return res
    return base.Result([], task_sources.coverage(label, False, res.coverage.get("error"), 0))

"""Check-in style: how a Day Driver completion check reads (Ruby Controls ``follow_through.check_in_style``).

Design decision: three styles, chosen in Ruby Controls (Today > Advanced > Follow-through style,
beside Tone), saved through the normal preview -> confirm (digest-bound) path:

``adaptive``
    an everyday question ("How did <title> go? All done?"); a short reply hint is added only when it is useful --
    on the first completion check of the local day, and again only right after a check that went unanswered and
    carried no hint. Never on two checks in a row.
``conversational``
    the same everyday question; the reply menu is never appended (not even in a privacy fallback wording).
``quick_replies``
    the exact legacy text, byte for byte, including the soft-plan difference (a soft plan never offers
    ``tomorrow``; an accepted plan does). Also the fail-safe (:data:`FALLBACK`) when the settings cannot be used.

Wording only. A style never changes what is sent when (intensity, caps, quiet / hours, HOLD / STOP, approvals,
grants, scope), what a reply does, or which replies are understood: every explicit reply word (done, +30, later,
tomorrow, skip, ...) keeps working in every style. Plan offers (``Reply go``) and conflict questions (``Reply remove /
keep``) are approvals and keep their explicit wording in every style; start nudges and shape questions carry no menu
and are unchanged.

The field is optional and backwards compatible: settings files without it validate, digest and round-trip exactly
as before (the key is never filled in). A readable settings file without the key, or no Controls settings file at
all, resolves to :data:`DEFAULT` = ``adaptive`` (the approved default). Settings that exist but cannot be used
(unreadable / invalid / wrong profile), or any lookup problem, resolve to :data:`FALLBACK` = ``quick_replies``, the
legacy wording (Controls rule: unusable settings fail to installed behaviour). Never raises.
"""
from __future__ import annotations

FIELD = "check_in_style"
ADAPTIVE, CONVERSATIONAL, QUICK_REPLIES = "adaptive", "conversational", "quick_replies"
STYLES = (ADAPTIVE, CONVERSATIONAL, QUICK_REPLIES)
DEFAULT = ADAPTIVE        # the key is absent (or Controls never saved): the approved default
FALLBACK = QUICK_REPLIES  # settings unusable / any doubt: the legacy wording, byte for byte
_USABLE_STATES = ("ok", "absent")   # ``controls.read_settings`` states whose follow_through is the user's own

# Only fixed reply vocabulary that works for soft and accepted plans alike (``tomorrow`` is deliberately absent: a
# soft plan's reply never changes Todoist, and the hint is the same text for both).
HINT = "You can reply done, +30, later or skip."
# Day-event outcomes that mean the check reached (or, in shadow, would have reached) the user.
_DELIVERED = ("would", "sent", "unconfirmed", "send_claimed")


def valid(value) -> bool:
    return isinstance(value, str) and value in STYLES


def resolve(follow_through) -> str:
    """The style in force for a validated ``follow_through`` block: the stored value, :data:`DEFAULT` when the key
    is absent, :data:`FALLBACK` for anything that is not a block or not a known style (cannot come from a validated
    file; defensive)."""
    if not isinstance(follow_through, dict):
        return FALLBACK
    if FIELD not in follow_through:
        return DEFAULT
    v = follow_through.get(FIELD)
    return v if valid(v) else FALLBACK


def of_effective(eff) -> str:
    """The style for a ``controls.Effective``: usable settings (``ok``, or ``absent`` = never saved) -> :func:`resolve`;
    unreadable / invalid / wrong-profile settings or no effective at all -> :data:`FALLBACK`."""
    if eff is None or getattr(eff, "source_state", None) not in _USABLE_STATES:
        return FALLBACK
    return resolve(getattr(eff, "follow_through", None))


def for_conn(conn, now) -> str:
    """The style for the data dir that owns ``conn`` (Ruby Controls effective settings). Never raises: any doubt
    (no data dir, unreadable / invalid / wrong-profile settings, a lookup error) is :data:`FALLBACK`."""
    try:
        from . import controls
        eff, _ = controls.for_conn(conn, now)
        return of_effective(eff)
    except Exception:  # noqa: BLE001 — wording preference only; never blocks or alters a send decision
        return FALLBACK


def hint_due(conn, local_date: str) -> bool:
    """Adaptive only: add the reply hint to the next completion check of ``local_date``?

    Yes for the first delivered check of the day that carried no hint yet; afterwards only when the latest delivered
    check went unanswered (no reply, ignored by the no-reply timer) and itself had no hint. Deterministic, from the
    stored day events; any read problem = no hint (the plain question is always a valid check)."""
    try:
        marks = ",".join("?" * len(_DELIVERED))
        rows = conn.execute(f"SELECT text, reply, ignored_at FROM day_events WHERE local_date = ? AND kind = 'ping' "
                            f"AND ping_kind = 'end_check' AND outcome IN ({marks}) ORDER BY id",
                            (local_date, *_DELIVERED)).fetchall()
    except Exception:  # noqa: BLE001
        return False
    hinted = [HINT in str(r["text"] or "") for r in rows]
    if not any(hinted):
        return True
    last = rows[-1]
    return not hinted[-1] and last["reply"] is None and last["ignored_at"] is not None


def end_question(title: str) -> str:
    """The everyday completion question (adaptive / conversational)."""
    return f"How did {title} go? All done?"


def end_text(title: str, *, style: str, hint: bool, legacy: str) -> str:
    """The completion-check text for ``style``; ``legacy`` is the exact quick-replies text (kept for that style)."""
    if style == QUICK_REPLIES:
        return legacy
    q = end_question(title)
    return f"{q} {HINT}" if style == ADAPTIVE and hint else q

"""Dev GPU lease file check, shared by the tick (S1) and the router client (S3/S4 wait-for-busy)."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from .schedule import to_utc


def held(path: Path, now: datetime | None = None) -> bool:
    """Lease file present => held, unless it is JSON with an ``expires_at`` already in the past."""
    if not path.exists():
        return False
    try:
        data = json.loads(path.read_text())
        expires = datetime.fromisoformat(data["expires_at"]) if isinstance(data, dict) else None
    except (OSError, ValueError, KeyError, TypeError):
        return True
    if expires is None or expires.tzinfo is None:
        return True
    return to_utc(expires) > to_utc(now or datetime.now(timezone.utc))

"""The one place Bogolang reads the time, so that a test can set it.

Set the environment variable BOGO_NOW to an ISO time with its offset, for example
2026-11-16T03:00:00+01:00, and every part of Bogolang believes it is that moment.
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone, tzinfo

# Short zone names that have no summer time. A quoted name such as "America/Lima" goes
# through Python's zone database instead.
ZONES: dict[str, int] = {"UTC": 0, "GMT": 0, "WAT": 1, "CET": 1, "CAT": 2, "SAST": 2, "EAT": 3}


def now_utc() -> datetime:
    fixed = os.environ.get("BOGO_NOW")
    if fixed:
        return datetime.fromisoformat(fixed).astimezone(timezone.utc)
    return datetime.now(timezone.utc)


def zone(name: str) -> tzinfo:
    """A tzinfo for a zone name. 'local' is the zone of this machine."""
    if name == "local":
        return datetime.now().astimezone().tzinfo or timezone.utc
    if name in ZONES:
        return timezone(timedelta(hours=ZONES[name]), name)
    try:
        from zoneinfo import ZoneInfo

        return ZoneInfo(name)
    except Exception:
        known = ", ".join(sorted(ZONES))
        raise ValueError(f'"{name}" is not a known time zone. Short names: {known}. '
                         'Or a full name of the zone database such as "America/Lima".') from None

"""Date parsing shared by search and inspection."""

import re
from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime


def normalized_date(value: str | None, today: date) -> date | None:
    if not value:
        return None
    try:
        if re.fullmatch(r"[A-Za-z]{3}, \d{1,2} [A-Za-z]{3} \d{4} \d{2}:\d{2}:\d{2} (?:GMT|UTC|[+-]\d{4})", value):
            stamp = parsedate_to_datetime(value)
        else:
            stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if stamp.tzinfo:
            stamp = stamp.astimezone(timezone.utc)
        return stamp.date() if stamp.date() <= today else None
    except (ValueError, OverflowError):
        return None


def parse_iso_date(raw: str | None) -> str | None:
    """Return a UTC calendar date or None for missing, ambiguous or future dates."""
    stamp = normalized_date(raw.strip() if raw else None, datetime.now(timezone.utc).date())
    return stamp.isoformat() if stamp else None

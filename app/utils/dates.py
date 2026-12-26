"""Date parsing helpers."""

from datetime import date, datetime


def parse_iso_date(raw: str | None) -> str | None:
    """Parse a reliable date string into YYYY-MM-DD, or return None if unknown/ambiguous."""
    if not raw:
        return None
    value = raw.strip()
    try:
        if len(value) == 10:
            return date.fromisoformat(value).isoformat()
        normalized = value[:-1] + "+00:00" if value.endswith(("Z", "z")) else value
        return datetime.fromisoformat(normalized).date().isoformat()
    except ValueError:
        return None

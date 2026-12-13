"""UTC timestamps stored as sortable ISO-8601 strings."""

from datetime import datetime, timezone


def require_aware(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timestamp must be timezone-aware")
    return value


def as_utc(value: datetime) -> datetime:
    return require_aware(value).astimezone(timezone.utc)


def format_utc(value: datetime) -> str:
    return as_utc(value).strftime("%Y-%m-%dT%H:%M:%SZ")

"""UTC timestamps. Naive values are rejected so a window can't silently shift."""

from datetime import UTC, datetime

from change_advisory_ledger.errors import ValidationError


def ensure_utc(value: object, field: str) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise ValidationError(f"{field} must include a timezone")
    if value.tzinfo.utcoffset(value) is None:
        raise ValidationError(f"{field} must include a timezone")
    return value.astimezone(UTC)


def stamp(value: datetime) -> str:
    """Second resolution, Zulu. This is the string that gets hashed."""
    return ensure_utc(value, "timestamp").strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_time(value: object, field: str) -> datetime:
    if isinstance(value, datetime):
        return ensure_utc(value, field)
    if isinstance(value, str):
        text = value.strip()
        if text.endswith(("Z", "z")):
            text = text[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError as exc:
            raise ValidationError(f"{field} is not a timestamp") from exc
        return ensure_utc(parsed, field)
    raise ValidationError(f"{field} is not a timestamp")

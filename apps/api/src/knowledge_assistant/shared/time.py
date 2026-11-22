"""Time helpers: UTC now, ISO 8601 output, and the Asia/Jakarta day used by daily caps."""

from datetime import UTC, datetime, timedelta, timezone

JAKARTA = timezone(timedelta(hours=7))


def now() -> datetime:
    # Millisecond precision, the same as MongoDB stores, so returned and re-read values match.
    current = datetime.now(UTC)
    return current.replace(microsecond=current.microsecond // 1000 * 1000)


def iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    # Millisecond width keeps the text order of timestamps equal to their time order.
    return value.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def jakarta_day_start(at: datetime | None = None) -> datetime:
    local = (at or now()).astimezone(JAKARTA)
    return local.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(UTC)


def jakarta_next_midnight(at: datetime | None = None) -> datetime:
    return jakarta_day_start(at) + timedelta(days=1)

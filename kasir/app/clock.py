"""The one place for time. Store timestamptz, show WIB. Business days are WIB days."""
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

WIB = ZoneInfo("Asia/Jakarta")


def now_wib() -> datetime:
    return datetime.now(WIB)


def today_wib() -> date:
    return now_wib().date()


def to_wib(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:  # naive values are treated as UTC
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(WIB)

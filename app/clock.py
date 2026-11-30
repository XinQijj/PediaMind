"""The app's clock. By default it is simply the computer's local time.

Set APP_UTC_OFFSET (hours from UTC, e.g. -8, 8) when the server runs in a different time zone from the
families who use the site; otherwise "today" for a parent's journal entry, the reminder dates and the
8 o'clock reminder job would be off by the difference. Returns naive datetimes, like the values stored
in SQLite.
"""
from datetime import date, datetime, timedelta, timezone

from .config import settings

TZ = timezone(timedelta(hours=float(settings.utc_offset_hours))) if settings.utc_offset_hours else None


def now() -> datetime:
    return datetime.now(TZ).replace(tzinfo=None) if TZ else datetime.now()


def today() -> date:
    return now().date()

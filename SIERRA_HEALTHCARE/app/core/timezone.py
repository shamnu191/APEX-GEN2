from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from flask import current_app


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def to_business_tz(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(ZoneInfo(current_app.config["APP_TIMEZONE"]))


def format_business_datetime(value: datetime | None) -> str:
    local = to_business_tz(value)
    return local.strftime("%d %b %Y, %I:%M %p") if local else "—"


def format_business_date(value: date | datetime | None) -> str:
    """Format a normal operational UI date without discarding stored timestamp precision."""
    if value is None:
        return "—"
    if isinstance(value, datetime):
        local = to_business_tz(value)
        return local.strftime("%d %b %Y") if local else "—"
    return value.strftime("%d %b %Y")


def business_now() -> datetime:
    """Return the current timezone-aware business datetime."""
    return datetime.now(ZoneInfo(current_app.config["APP_TIMEZONE"]))


def business_today() -> date:
    """Return the current business date in the configured application timezone."""
    return business_now().date()


def business_date_bounds() -> tuple[date, date, date]:
    """Return (today, yesterday, tomorrow) in the configured business timezone."""
    today = business_today()
    return today, today - timedelta(days=1), today + timedelta(days=1)

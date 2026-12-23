"""Date-only input and Excel presentation shared by both workspaces.

Day-first text is explicit, never inferred from server locale. Two-digit text
years are 2000..2099; native Excel dates retain their actual stored year.
Internal payloads and database dates continue to use ISO serialization.
"""
from datetime import date, datetime
import re

EXCEL_DATE_FORMAT = "dd-mm-yyyy"
EXCEL_DATETIME_FORMAT = "dd-mm-yyyy hh:mm"
DATE_INPUT_HELP = (
    "Use DD-MM-YYYY or DD-MM-YY, for example 30-11-2026 or 30-11-26. "
    "Two-digit text years mean 2000-2099. Real Excel dates and existing ISO dates are also accepted."
)
_DAY_FIRST = re.compile(r"([0-9]{1,2})-([0-9]{1,2})-([0-9]{4}|[0-9]{2})")


def parse_date(value, label="Date", *, optional=False):
    if value is None or isinstance(value, str) and not value.strip():
        if optional:
            return None
        raise ValueError(f"{label} is required.")
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        raw = value.strip()
        match = _DAY_FIRST.fullmatch(raw)
        try:
            if match:
                day, month, year = match.groups()
                return date(int(year) + (2000 if len(year) == 2 else 0), int(month), int(day))
            # Preserve the existing ISO contract for forms, saved previews and
            # integrations. No locale-dependent or month-first fallback.
            return date.fromisoformat(raw)
        except ValueError:
            pass
    raise ValueError(f"{label} must be a valid Excel date or DD-MM-YYYY date (DD-MM-YY is also supported).")


def display_date(value):
    """Upload preview display only; preserve invalid text for row-level review."""
    try:
        parsed = parse_date(value, optional=True)
    except ValueError:
        return str(value)
    return parsed.strftime("%d-%m-%Y") if parsed else "—"


def ui_date(value, to_business_tz, *, with_time=False):
    """Format a UI date after applying the workspace's existing clock policy."""
    if value is None:
        return '—'
    local = to_business_tz(value) if isinstance(value, datetime) else value
    return local.strftime('%d-%m-%Y, %I:%M %p' if with_time else '%d-%m-%Y')

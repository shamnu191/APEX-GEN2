from datetime import date, datetime
import re
from zoneinfo import ZoneInfo

from flask import current_app
from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert

from SIERRA_HEALTHCARE.app.core.models import ReferenceCounter
from SIERRA_HEALTHCARE.app.extensions import db

_PREFIX = re.compile(r"^[A-Z][A-Z0-9-]{0,14}[A-Z0-9]$|^[A-Z]$")
_GLOBAL_SCOPE_DATE = date(1970, 1, 1)


def _clean_prefix(prefix: str) -> str:
    clean_prefix = prefix.strip().upper()
    if not _PREFIX.fullmatch(clean_prefix):
        raise ValueError("Reference prefix must be 1-16 uppercase letters/digits/hyphens.")
    return clean_prefix


def next_reference(prefix: str, business_date: date | None = None, *, date_format: str = "%d%m%y") -> str:
    """Return a concurrency-safe dated reference inside the caller transaction."""
    clean_prefix = _clean_prefix(prefix)
    business_date = business_date or datetime.now(ZoneInfo(current_app.config["APP_TIMEZONE"])).date()
    stmt = insert(ReferenceCounter).values(
        prefix=clean_prefix,
        business_date=business_date,
        last_value=1,
    )
    stmt = stmt.on_conflict_do_update(
        constraint="uq_reference_counter_prefix_date",
        set_={"last_value": ReferenceCounter.last_value + 1, "updated_at": func.now()},
    ).returning(ReferenceCounter.last_value)
    sequence_value = db.session.execute(stmt).scalar_one()
    pad = current_app.config.get("REFERENCE_PAD", 3)
    return f"{clean_prefix}-{business_date.strftime(date_format)}-{sequence_value:0{pad}d}"



def reserve_references(prefix: str, count: int, business_date: date | None = None, *, date_format: str = "%d%m%y") -> list[str]:
    """Atomically reserve dated references using the same counter as next_reference.

    Useful for validated Excel imports so one workbook does not execute one
    counter statement per row. References keep the existing PREFIX-DDMMYY-NNN
    format and remain rollback-safe inside the caller transaction.
    """
    clean_prefix = _clean_prefix(prefix)
    count = int(count)
    if count < 1:
        return []
    business_date = business_date or datetime.now(ZoneInfo(current_app.config["APP_TIMEZONE"])).date()
    stmt = insert(ReferenceCounter).values(
        prefix=clean_prefix,
        business_date=business_date,
        last_value=count,
    )
    stmt = stmt.on_conflict_do_update(
        constraint="uq_reference_counter_prefix_date",
        set_={"last_value": ReferenceCounter.last_value + count, "updated_at": func.now()},
    ).returning(ReferenceCounter.last_value)
    final_value = db.session.execute(stmt).scalar_one()
    first_value = final_value - count + 1
    pad = current_app.config.get("REFERENCE_PAD", 3)
    date_token = business_date.strftime(date_format)
    return [f"{clean_prefix}-{date_token}-{value:0{pad}d}" for value in range(first_value, final_value + 1)]

def reserve_serial_references(prefix: str, count: int, pad: int = 6) -> list[str]:
    """Atomically reserve a contiguous global serial range.

    This is designed for Excel imports: one PostgreSQL counter statement can reserve
    many LOC/INV/ITM references without using MAX()+1 and without one counter query
    per imported row. The owning service still controls commit/rollback.
    """
    clean_prefix = _clean_prefix(prefix)
    count = int(count)
    if count < 1:
        return []
    pad = max(1, int(pad))

    stmt = insert(ReferenceCounter).values(
        prefix=clean_prefix,
        business_date=_GLOBAL_SCOPE_DATE,
        last_value=count,
    )
    stmt = stmt.on_conflict_do_update(
        constraint="uq_reference_counter_prefix_date",
        set_={"last_value": ReferenceCounter.last_value + count, "updated_at": func.now()},
    ).returning(ReferenceCounter.last_value)
    final_value = db.session.execute(stmt).scalar_one()
    first_value = final_value - count + 1
    return [f"{clean_prefix}-{value:0{pad}d}" for value in range(first_value, final_value + 1)]


def next_serial_reference(prefix: str, pad: int = 6) -> str:
    """Return a concurrency-safe global serial reference such as ITM-000001."""
    return reserve_serial_references(prefix, 1, pad=pad)[0]


def reserve_reference_span(prefix: str, count: int, business_date: date | None = None, *, date_format: str = "%d%m%y") -> tuple[str, int, int]:
    """Reserve a dated range for INSERT ... SELECT without building N strings.

    Uses the SAME ReferenceCounter, unique constraint and transaction as
    next_reference/reserve_references. Returns (formatted_prefix, first, pad).
    No MAX(id), row-count reference generator, new engine or internal commit.
    """
    clean_prefix = _clean_prefix(prefix)
    count = int(count)
    if count < 1:
        raise ValueError('A positive reference count is required.')
    business_date = business_date or datetime.now(ZoneInfo(current_app.config['APP_TIMEZONE'])).date()
    stmt = insert(ReferenceCounter).values(prefix=clean_prefix, business_date=business_date, last_value=count)
    stmt = stmt.on_conflict_do_update(constraint='uq_reference_counter_prefix_date',
        set_={'last_value': ReferenceCounter.last_value + count, 'updated_at': func.now()})
    final_value = db.session.execute(stmt.returning(ReferenceCounter.last_value)).scalar_one()
    return (f'{clean_prefix}-{business_date.strftime(date_format)}-', int(final_value) - count + 1,
            int(current_app.config.get('REFERENCE_PAD', 3)))

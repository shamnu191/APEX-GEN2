"""Business date rules shared by both isolated workspaces; no database access."""
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from .date_formats import parse_date
RIYADH = ZoneInfo("Asia/Riyadh")

def today(now=None):
    instant = now or datetime.now(timezone.utc)
    if instant.tzinfo is None: instant = instant.replace(tzinfo=timezone.utc)
    return instant.astimezone(RIYADH).date()

def parse(value, label="Date", optional=False):
    return parse_date(value, label, optional=optional)

def planned(value, label="Delivery Date", *, future=False, optional=True, now=None):
    result = parse(value, label, optional)
    current = today(now)
    if result is not None and (result <= current if future else result < current):
        raise ValueError(f"{label} must be {'later than today' if future else 'today or later'} (Saudi time).")
    return result

def actual(value, label="Event Date", *, optional=False, now=None):
    result = parse(value, label, optional)
    if result is not None and result > today(now): raise ValueError(f"{label} cannot be in the future (Saudi time).")
    return result

def batch_dates(mfg, exp, *, old_mfg=None, old_exp=None, now=None, released_production=False):
    mfg, exp = parse(mfg, "MFG Date"), parse(exp, "EXP Date")
    current = today(now)
    # Only a released, traceable production lot can be dispatched and received
    # on its actual manufacture date. Ordinary stock entry keeps the APEX rule.
    if mfg != old_mfg and mfg >= current and not (released_production and mfg == current):
        raise ValueError("MFG Date cannot be in the future (Saudi time)." if released_production
                         else "MFG Date must be earlier than today (Saudi time).")
    if exp != old_exp and exp <= current: raise ValueError("EXP Date must be later than today (Saudi time).")
    if exp <= mfg: raise ValueError("EXP Date must be later than MFG Date.")
    return mfg, exp

def seconds_to_midnight(now=None):
    instant = now or datetime.now(timezone.utc)
    if instant.tzinfo is None: instant = instant.replace(tzinfo=timezone.utc)
    local = instant.astimezone(RIYADH)
    midnight = datetime.combine(local.date()+timedelta(days=1), datetime.min.time(), RIYADH)
    return max(0.05, (midnight-local).total_seconds()+0.05)

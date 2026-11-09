"""Inclusive business DATE ranges. No timestamp-to-date cast, no writes."""
from datetime import date
class DateRangeError(ValueError):
    pass

def date_window(state,prefix,label):
    values=[]
    for suffix in ("from","to"):
        raw=str(state.get(f"{prefix}_{suffix}") or "").strip()
        if not raw:values.append(None);continue
        try:
            value=date.fromisoformat(raw)
            if value.isoformat()!=raw:raise ValueError()
        except (ValueError,TypeError):raise DateRangeError(f"{label}: enter a valid {suffix.title()} Date in YYYY-MM-DD format.") from None
        values.append(value)
    if all(values) and values[0]>values[1]:raise DateRangeError(f"{label}: From Date must not be after To Date.")
    return tuple(values)

def normalize_ranges(state,*,booking=False):
    state=dict(state)
    for prefix,column in (("schedule","schedule_date"),("delivery","delivery_date")):
        legacy=state.get("cf_"+column,"")
        if legacy and not(state.get(prefix+"_from") or state.get(prefix+"_to")):
            state[prefix+"_from"]=legacy;state[prefix+"_to"]=legacy
        state["cf_"+column]=""
        date_window(state,prefix,column.replace("_"," ").title())
    for prefix in (("created",) if booking else ("update",)):
        date_window(state,prefix,prefix.title()+" Date")
    return state

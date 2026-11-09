from __future__ import annotations

SFDA_CLEARED = "CLEARED"
SFDA_PENDING = "PENDING"
SFDA_STATUSES = (SFDA_CLEARED, SFDA_PENDING)
SFDA_STATUS_LABELS = {
    SFDA_CLEARED: "SFDA Cleared",
    SFDA_PENDING: "SFDA Pending",
}


def normalize_sfda_status(value, *, allow_none: bool = False) -> str | None:
    raw = str(value or "").strip().upper().replace(" ", "_")
    aliases = {
        "SFDA_CLEARED": SFDA_CLEARED,
        "CLEARED": SFDA_CLEARED,
        "SFDA_PENDING": SFDA_PENDING,
        "PENDING": SFDA_PENDING,
    }
    if not raw and allow_none:
        return None
    status = aliases.get(raw)
    if status is None:
        raise ValueError("SFDA Status must be SFDA Cleared or SFDA Pending.")
    return status


def sfda_status_label(value) -> str:
    return SFDA_STATUS_LABELS.get(str(value or "").strip().upper(), "Not Specified")

from __future__ import annotations

MAX_REASON_LENGTH = 1000


class ChangeReasonError(ValueError):
    pass


def normalize_reason(value, *, label: str = "Reason") -> str:
    reason = str(value or "").strip()
    if not reason:
        if label.lower().startswith("reason for edit"):
            raise ChangeReasonError("Please enter a reason for this change.")
        if label.lower().startswith("reason for removal"):
            raise ChangeReasonError("Reason for removal is required.")
        raise ChangeReasonError(f"{label} is required.")
    if len(reason) > MAX_REASON_LENGTH:
        raise ChangeReasonError(f"{label} must be {MAX_REASON_LENGTH} characters or fewer.")
    return reason

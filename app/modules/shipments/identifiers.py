from __future__ import annotations

BL_NUMBER_MAX_LENGTH = 100
CONTAINER_NUMBER_MAX_LENGTH = 80


class ShippingIdentifierError(ValueError):
    pass


def _normalize_one_line(value, *, label: str, max_length: int, required: bool) -> str | None:
    text = str(value or "").strip()
    if not text:
        if required:
            raise ShippingIdentifierError(f"{label} is required.")
        return None
    if len(text) > max_length:
        raise ShippingIdentifierError(f"{label} must be {max_length} characters or fewer.")
    if any(ch in text for ch in ("\r", "\n", "\t", "\x00")):
        raise ShippingIdentifierError(f"{label} must be entered on one line.")
    return text


def normalize_bl_number(value, *, required: bool = True) -> str | None:
    """Normalize a shipping BL reference without imposing an artificial format.

    BL references can contain letters, numbers and common separators.  The ERP
    only enforces presence for new Shipments, trimming, one-line safety and a
    sensible maximum length; BL is intentionally not globally unique.
    """
    return _normalize_one_line(
        value,
        label="BL No",
        max_length=BL_NUMBER_MAX_LENGTH,
        required=required,
    )


def normalize_container_number(value) -> str | None:
    """Normalize an optional Container Number; blank values persist as NULL."""
    return _normalize_one_line(
        value,
        label="Container Number",
        max_length=CONTAINER_NUMBER_MAX_LENGTH,
        required=False,
    )

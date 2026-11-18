"""Presentation terminology and the explicit previous Excel heading alias.

Only the complete label word Qty is expanded. Database/JSON names such as
requested_qty, item codes and numeric cell values are not passed through here.
"""
from __future__ import annotations

import re

_QUANTITY_WORD = re.compile(r"\bqty\b", re.IGNORECASE)


def quantity_label(value: str) -> str:
    """Expand a display label, retaining all-uppercase heading conventions."""
    return _QUANTITY_WORD.sub(lambda match: "QUANTITY" if match.group().isupper() else "Quantity", value)


def quantity_header_key(value) -> str:
    """Accept old Qty and current Quantity headings as one canonical field.

    This is an exact, explicit abbreviation alias, not a fuzzy match. When
    both forms occur in one upload the existing duplicate-field check fires.
    """
    normalized = " ".join(str(value if value is not None else "").strip().split()).casefold()
    return _QUANTITY_WORD.sub("quantity", normalized)

"""Strict request validation for the existing physical relocation service.

No stock ledger, database connection or transaction is created here.
"""
from __future__ import annotations

import hashlib
import json
import re
from uuid import UUID

MAX_BIGINT = (1 << 63) - 1


def positive_quantity(value) -> int:
    """Reject floats, booleans, signs, decimals and oversized strings."""
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise ValueError("Relocation Quantity must be a positive whole number.")
    text = str(value).strip()
    if len(text) > 19 or not re.fullmatch(r"[0-9]+", text):
        raise ValueError("Relocation Quantity must be a positive whole number.")
    qty = int(text)
    if not 0 < qty <= MAX_BIGINT:
        raise ValueError("Relocation Quantity must be a positive whole number within the supported range.")
    return qty


def request_identity(value) -> str:
    """Each explicit confirmation carries a stable UUID across network retries."""
    if not isinstance(value, str) or len(value) not in (32, 36):
        raise ValueError("Relocation confirmation is missing or invalid. Refresh and try again.")
    try:
        result = UUID(value)
    except (ValueError, TypeError, AttributeError):
        raise ValueError("Relocation confirmation is missing or invalid. Refresh and try again.") from None
    if result.int == 0:
        raise ValueError("Relocation confirmation is missing or invalid. Refresh and try again.")
    return str(result)


def request_fingerprint(*, allocation_id, destination_id, quantity, source_location_id, warehouse_id, reason) -> str:
    """Bind retries to the exact original intent, not to a new stock movement."""
    payload = {"allocation_id": int(allocation_id), "destination_id": int(destination_id),
               "quantity": int(quantity), "source_location_id": int(source_location_id) if source_location_id is not None else None,
               "warehouse_id": int(warehouse_id) if warehouse_id is not None else None,
               "reason": str(reason)}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()).hexdigest()

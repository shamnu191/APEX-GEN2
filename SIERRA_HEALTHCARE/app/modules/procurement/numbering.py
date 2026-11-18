"""Procurement-only allocation using the established global PO counter.

All callers hold the same transaction advisory lock until their PO and lines
commit. Manual references never touch ReferenceCounter. The existing database
unique constraint remains the final guard; no visible number is a primary key.
"""
from __future__ import annotations

import hashlib
import json
import re

from sqlalchemy import select, text

from SIERRA_HEALTHCARE.app.core.references import next_serial_reference
from SIERRA_HEALTHCARE.app.extensions import db

MANUAL = "MANUAL"
AUTOMATIC = "AUTOMATIC"
MISSING_MODE = "Please select how the Purchase Order Number should be assigned."
DUPLICATE_NUMBER = "This Purchase Order Number already exists. Please enter another number or select System Generated."
_MANUAL_REFERENCE = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9 ._/-]{0,30}[A-Za-z0-9])?\Z", re.ASCII)
_REQUEST_KEY = re.compile(r"[A-Za-z0-9_-]{16,80}\Z", re.ASCII)


def validate_numbering(mode, manual_number=None) -> tuple[str, str | None]:
    if not isinstance(mode, str) or mode not in {MANUAL, AUTOMATIC}:
        raise ValueError(MISSING_MODE)
    if mode == AUTOMATIC:
        return mode, None
    if not isinstance(manual_number, str) or not manual_number:
        raise ValueError("Enter the Purchase Order Number.")
    if not 1 <= len(manual_number) <= 32:
        raise ValueError("PO Number must contain between 1 and 32 characters.")
    if not _MANUAL_REFERENCE.fullmatch(manual_number):
        raise ValueError("PO Number must start and end with a letter or number. Use letters, numbers, spaces, hyphens, slashes, periods or underscores; no leading or trailing spaces.")
    # Intentionally do not trim, uppercase, parse as an integer or reformat.
    return mode, manual_number


def validate_creation_key(value) -> str:
    if not isinstance(value, str) or not _REQUEST_KEY.fullmatch(value):
        raise ValueError("The Purchase Order creation request is missing its retry reference. Reload Create PO before submitting.")
    return value


def creation_fingerprint(*, actor_id, requester_id, supplier_id, lines, planned_etd, mode, manual_number) -> str:
    payload = {
        "actor_id": str(actor_id), "requester_id": str(requester_id),
        "supplier_id": str(supplier_id),
        "lines": [{"item_id": str(item.id), "ordered_qty": str(qty)} for item, qty in lines],
        "planned_etd": planned_etd.isoformat() if planned_etd else None,
        "po_numbering_mode": mode, "manual_po_number": manual_number,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def lock_creation_request(request_key: str) -> None:
    # Two int32 keys separate retry serialization from the number allocation lock.
    db.session.execute(text("SELECT pg_advisory_xact_lock(hashtext(:namespace), hashtext(:request_key))"),
                       {"namespace": "healthcare:procurement:create", "request_key": request_key})


def assign_po_number(mode: str, manual_number: str | None = None) -> str:
    from SIERRA_HEALTHCARE.app.independent.database import target
    from SIERRA_HEALTHCARE.app.modules.procurement.models import PurchaseOrder
    if target() != "healthcare":
        raise ValueError("Purchase Order numbering is available only in the Sierra Healthcare workspace.")
    mode, manual_number = validate_numbering(mode, manual_number)
    db.session.execute(text("SELECT pg_advisory_xact_lock(hashtext(:namespace))"),
                       {"namespace": "healthcare:procurement:po-number"})
    if mode == MANUAL:
        if db.session.scalar(select(PurchaseOrder.id).where(PurchaseOrder.po_ref == manual_number).limit(1)) is not None:
            raise ValueError(DUPLICATE_NUMBER)
        return manual_number
    # Reuse the original global prefix, padding and PostgreSQL UPSERT counter.
    # An occupied future manual number is skipped without resetting the counter.
    while True:
        candidate = next_serial_reference("PO", pad=6)
        if db.session.scalar(select(PurchaseOrder.id).where(PurchaseOrder.po_ref == candidate).limit(1)) is None:
            return candidate

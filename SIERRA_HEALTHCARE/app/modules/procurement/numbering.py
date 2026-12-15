"""Procurement-only allocation using the established global PO counter.

All callers hold the same transaction advisory lock until their PO and lines
commit. Historical references retain their original values. The existing database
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
DUPLICATE_NUMBER = "The generated PO number was occupied. Retry with the same request."
_REQUEST_KEY = re.compile(r"[A-Za-z0-9_-]{16,80}\Z", re.ASCII)


def validate_numbering(mode=None, manual_number=None) -> tuple[str, None]:
    """Creation has one canonical fingerprint, including clients omitting mode."""
    if mode not in (None, "", AUTOMATIC) or manual_number not in (None, ""):
        raise ValueError("New Healthcare PO numbers are system generated. Remove the manual number and reload Create PO.")
    return AUTOMATIC, None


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


def assign_po_number(mode: str = AUTOMATIC, manual_number: str | None = None) -> str:
    from SIERRA_HEALTHCARE.app.independent.database import target
    from SIERRA_HEALTHCARE.app.modules.procurement.models import PurchaseOrder
    if target() != "healthcare":
        raise ValueError("Purchase Order numbering is available only in the Sierra Healthcare workspace.")
    mode, manual_number = validate_numbering(mode, manual_number)
    db.session.execute(text("SELECT pg_advisory_xact_lock(hashtext(:namespace))"),
                       {"namespace": "healthcare:procurement:po-number"})
    # Reuse the original global prefix, padding and PostgreSQL UPSERT counter.
    # An occupied future manual number is skipped without resetting the counter.
    while True:
        candidate = next_serial_reference("PO", pad=6)
        if db.session.scalar(select(PurchaseOrder.id).where(PurchaseOrder.po_ref == candidate).limit(1)) is None:
            return candidate

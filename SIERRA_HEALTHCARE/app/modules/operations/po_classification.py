"""Validated commercial PO classification and reviewed invoice routing changes.

Multiple is an editor mode and a derived summary, never a master-data identity.
Every mutation remains in the caller's existing transaction.
"""
from __future__ import annotations

from sqlalchemy import select
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.po_types.models import POType
from SIERRA_HEALTHCARE.app.modules.po_types.presentation import parse_type_id


class ClassificationConfirmationRequired(ValueError):
    def __init__(self, impact):
        super().__init__("Review and confirm the affected PO Lines and invoice workflows before saving.")
        self.impact = impact


def entry_mode(payload):
    value = str(payload.get("po_type_mode") or "single").strip().lower()
    if value not in {"single", "multiple"}:
        raise ValueError("PO Type mode must be Single or Multiple.")
    return value


def flag_value(value):
    if not isinstance(value, bool):
        raise ValueError("ASN PO must be checked or unchecked.")
    return value


def is_marketplace_type(po_type):
    from SIERRA_HEALTHCARE.app.modules.invoices.operations_services import operation_key
    return po_type is not None and operation_key(po_type.name) == "marketplace"


def type_records(values, *, lock=True):
    """Resolve every submitted/current identity with one shared master lookup."""
    ids = set()
    for value in values:
        try:
            ids.add(parse_type_id(value))
        except ValueError:
            # Row validation below attaches the exact human PO Line label.
            continue
    ids.discard(None)
    if not ids:
        return {}
    statement = select(POType).where(POType.id.in_(sorted(ids))).order_by(POType.id)
    if lock:
        statement = statement.with_for_update(read=True)
    return {int(row.id): row for row in db.session.scalars(statement)}


def assigned_type(value, records, *, current_id=None, required=False, label="PO Line"):
    try:
        identity = parse_type_id(value)
    except ValueError as exc:
        raise ValueError(f"{label}: {exc}") from None
    if identity is None:
        if required:
            raise ValueError(f"{label}: select a PO Type for this product line.")
        return None
    row = records.get(identity)
    if row is None:
        raise ValueError(f"{label}: selected PO Type no longer exists. Reload the choices.")
    if not row.is_active and identity != current_id:
        raise ValueError(f"{label}: inactive PO Types cannot be newly assigned.")
    return row


def applicable(line):
    return (getattr(line, "line_type", "NORMAL") == "NORMAL"
            and getattr(line, "item_id", None) is not None)


def header_classification(lines, *, marketplace_asn_po=False):
    product_lines = [line for line in lines if applicable(line)]
    types = {int(line.po_type_id): line.po_type for line in product_lines if line.po_type_id is not None}
    multiple = len(types) > 1
    po_type = next(iter(types.values())) if len(types) == 1 else None
    name = "Multiple" if multiple else po_type.name if po_type is not None else "Not Assigned"
    has_marketplace = any(is_marketplace_type(row) for row in types.values())
    if marketplace_asn_po and po_type is not None and is_marketplace_type(po_type):
        name += " (ASN PO)"
    return {"po_type_mode": "multiple" if multiple else "single",
        "po_type_id": str(po_type.id) if po_type is not None else None,
        "po_type_label": name, "marketplace_asn_po": bool(marketplace_asn_po and has_marketplace),
        "has_marketplace_lines": has_marketplace}


def prepare_existing_classification(order, lines, payload, *, actor):
    """Build a complete proposed source map without changing a stored field."""
    from .services import OperationsEditConflict
    from .line_change_services import can_review
    from .sales_scope import can_access_operations_line

    mode = entry_mode(payload)
    by_id = {int(line.id): line for line in lines}
    existing = payload.get("existing_lines") or []
    raw_new = payload.get("new_lines") or payload.get("lines") or []
    header_change = payload.get("po_type_change")
    if header_change is not None and not isinstance(header_change, dict):
        raise ValueError("Invalid PO Type change.")
    if header_change is not None and mode == "multiple":
        raise ValueError("Choose each product line's actual PO Type in Multiple mode.")
    proposed = {int(line.id): line.po_type_id for line in lines}
    submitted = {}
    for index, row in enumerate(existing, 1):
        if not isinstance(row, dict) or not isinstance(row.get("changes") or {}, dict):
            raise ValueError(f"Existing Line {index}: invalid Product row.")
        try:
            identity = int(row.get("operations_entry_id"))
        except (ValueError, TypeError):
            raise ValueError(f"Existing Line {index}: invalid PO Line identity.") from None
        if identity not in by_id or identity in submitted:
            raise OperationsEditConflict("PO Lines changed or a line was submitted twice. Reload the PO.")
        submitted[identity] = row
        if "po_type_id" in (row.get("changes") or {}):
            proposed[identity] = row["changes"]["po_type_id"]
    if header_change is not None:
        versions = header_change.get("versions")
        if not isinstance(versions, dict) or set(versions) != {str(line.id) for line in lines}:
            raise OperationsEditConflict("PO Lines changed. Reload before changing their PO Type.")
        for line in lines:
            if str(versions[str(line.id)]) != (line.updated_at.isoformat() if line.updated_at else ""):
                raise OperationsEditConflict("Another user updated this PO. Reload before changing PO Type.")
            if applicable(line):
                proposed[int(line.id)] = header_change.get("value")
    new_values = []
    for index, row in enumerate(raw_new, 1):
        if not isinstance(row, dict):
            raise ValueError(f"New Line {index}: invalid Product row.")
        new_values.append(row.get("po_type_id") if mode == "multiple" else payload.get("po_type_id"))
    identities_unchanged = True
    for identity, value in proposed.items():
        try:
            if parse_type_id(value) != by_id[identity].po_type_id:
                identities_unchanged = False
        except ValueError as exc:
            raise ValueError(f"PO Line {by_id[identity].line_number}: {exc}") from None
    # Unrelated edits preserve historical assignments and need no second master
    # query. Real new assignments take one shared lock over the complete set.
    records = ({int(line.po_type_id): line.po_type for line in lines if line.po_type_id is not None}
        if identities_unchanged and not raw_new else type_records(
            [*proposed.values(), *new_values, *[line.po_type_id for line in lines]]))
    for identity, value in proposed.items():
        line = by_id[identity]
        # Legacy unassigned rows remain unchanged during unrelated edits. A
        # real reassignment/header overwrite must supply an actual master ID;
        # new Multiple product rows are validated separately below.
        needs_assignment = header_change is not None or parse_type_id(value) != line.po_type_id
        row = assigned_type(value, records, current_id=line.po_type_id,
            required=needs_assignment and applicable(line), label=f"PO Line {line.line_number}")
        proposed[identity] = row.id if row else None
    new_types = []
    for index, (row, value) in enumerate(zip(raw_new, new_values), 1):
        new_types.append(assigned_type(value, records,
            required=mode == "multiple" and str(row.get("line_type") or "NORMAL").upper() == "NORMAL",
            label=f"New Line {row.get('line_number') or index}"))
    has_marketplace = any(applicable(by_id[identity]) and is_marketplace_type(records.get(type_id))
        for identity, type_id in proposed.items()) or any(
        str(row.get("line_type") or "NORMAL").upper() == "NORMAL" and is_marketplace_type(master)
        for row, master in zip(raw_new, new_types))
    flag = flag_value(payload["marketplace_asn_po"]) if "marketplace_asn_po" in payload else bool(order.marketplace_asn_po)
    # Clearing the last Marketplace line clears obsolete workflow intent, so a
    # later unrelated edit cannot silently re-enable ASN for a new line.
    flag = flag and has_marketplace
    changed = {identity for identity, type_id in proposed.items() if type_id != by_id[identity].po_type_id}
    flag_changed = flag != bool(order.marketplace_asn_po)
    reason = str(payload.get("classification_reason") or (header_change or {}).get("reason") or "").strip()
    if not reason:
        reason = next((str(submitted[identity].get("reason") or "").strip()
            for identity in sorted(changed) if identity in submitted and str(submitted[identity].get("reason") or "").strip()), "")
    if not reason:
        reason = str(payload.get("remarks") or "").strip()
    if changed or flag_changed:
        if actor is None or not can_review(actor):
            raise PermissionError("PO Type and ASN PO changes require authorized Staff access.")
        checked = lines if flag_changed or header_change is not None else [by_id[identity] for identity in changed]
        if any(not can_access_operations_line(actor, line) for line in checked):
            raise PermissionError("Changing this classification requires access to every affected PO Line.")
        if flag_changed:
            if str(payload.get("order_updated_at") or "") != (order.updated_at.isoformat() if order.updated_at else ""):
                raise OperationsEditConflict("The PO changed. Reload before changing ASN PO.")
        for identity in changed:
            if header_change is None:
                row = submitted[identity]
                if str(row.get("updated_at") or "") != (by_id[identity].updated_at.isoformat() if by_id[identity].updated_at else ""):
                    raise OperationsEditConflict(f"PO Line {by_id[identity].line_number} changed. Reload before saving.")
        if not reason or len(reason) > 1000:
            raise ValueError("Enter an update reason of at most 1,000 characters for PO Type or ASN PO changes.")
    previous_ids = {line.po_type_id for line in lines if applicable(line) and line.po_type_id is not None}
    resulting_ids = {proposed[int(line.id)] for line in lines if applicable(line) and proposed[int(line.id)] is not None}
    return dict(order=order, lines=lines, proposed_types=proposed, marketplace_asn_po=flag,
        changed_ids=changed, flag_changed=flag_changed, reason=reason, type_records=records,
        new_types=new_types, new_type_ids=[row.id for source, row in zip(raw_new, new_types)
            if row is not None and str(source.get("line_type") or "NORMAL").upper() == "NORMAL"],
        requires_line_confirmation=bool(header_change is not None and len(previous_ids) > 1 and len(resulting_ids) <= 1))


def preview_classification(plan, *, actor):
    from SIERRA_HEALTHCARE.app.modules.invoices.po_routing import preview_po_routing_change
    impact = preview_po_routing_change(plan["order"], proposed_types=plan["proposed_types"],
        marketplace_asn_po=plan["marketplace_asn_po"], actor=actor, new_type_ids=plan["new_type_ids"])
    impact["confirmation_required"] = bool(impact.get("confirmation_required") or plan["requires_line_confirmation"])
    return impact


def apply_classification(plan, payload, *, actor):
    from SIERRA_HEALTHCARE.app.modules.invoices.po_routing import apply_po_routing_change
    if not plan["changed_ids"] and not plan["flag_changed"]:
        return None
    impact = preview_classification(plan, actor=actor)
    token = str(payload.get("classification_confirmation_token") or "")
    if impact["confirmation_required"] and not token:
        raise ClassificationConfirmationRequired(impact)
    from SIERRA_HEALTHCARE.app.modules.invoices.services import InvoiceValidationError
    try:
        apply_po_routing_change(plan["order"], proposed_types=plan["proposed_types"],
            marketplace_asn_po=plan["marketplace_asn_po"], actor=actor,
            reason=plan["reason"], confirmation_token=token, new_type_ids=plan["new_type_ids"])
    except InvoiceValidationError:
        if impact["confirmation_required"]:
            raise ClassificationConfirmationRequired(impact) from None
        raise
    return impact

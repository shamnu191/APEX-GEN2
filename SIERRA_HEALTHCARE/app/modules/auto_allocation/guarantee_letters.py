"""Healthcare-only Guarantee Letter data boundary. Every path is read-only.

Proposals are rebuilt and compared with the signed reviewed allocation. Final
letters follow the draft's canonical booking FK, never a typed reference or
browser supplied final flag, batch metadata, quantity or Area.
"""
from __future__ import annotations
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.timezone import business_today
from SIERRA_HEALTHCARE.app.modules.operations.booking_queries import booking_by_id_statement
from . import queries, rules, services, planning
from .guarantee_pdf import GuaranteeLetterError, letter_data


def _line(user, line_id):
    line_id = rules.identity(line_id, "PO Line")
    rows = queries.authorized_lines(user, [line_id])
    if len(rows) != 1:
        raise GuaranteeLetterError("PO line not found or no longer authorized for your account.")
    line = rows[0]
    if line.item is None or line.item_id is None:
        raise GuaranteeLetterError("The PO line has no canonical Item Master mapping.")
    return line


def _identity(line):
    return {"po_number": line.order.external_po_number,
            "line_number": line.line_number, "item_name": line.item.item_name,
            # OperationsOrder has no approved area fallback. Missing means stop.
            "area": line.area}


def proposal_letter(user, line_id, payload):
    ids = rules.selected_ids(payload.get("ids", []))
    line_id = rules.identity(line_id, "PO Line")
    if line_id not in ids:
        raise GuaranteeLetterError("The requested PO line is not part of this reviewed selection.")
    context = planning.context(payload.get("filters", {}), payload.get("manual_quantities"))
    entries = rules.references(payload.get("entries", {}), ids)
    result = services.preview(user, ids, payload.get("session_token"), context=context, entries=entries)
    review = services._token(payload.get("review_token"), user, "review", 3600)
    services.validate_review_context(review, context, entries, ids)
    if review["key"] != services.selection_key(payload.get("session_token"), user) or review["digest"] != result["digest"]:
        raise services.ProposalChanged("The allocation changed. Recheck & Recalculate before downloading its Guarantee Letter.")
    matches = [r for r in result["rows"] if str(r["id"]) == str(line_id)]
    if len(matches) != 1 or not matches[0].get("eligible"):
        raise GuaranteeLetterError("This PO line does not have a valid reviewed allocation.")
    line = _line(user, line_id)
    row = dict(matches[0], **_identity(line))
    return letter_data(row, issue_date=business_today(), provisional=True)


def canonical_booking_row(booking, line):
    """Validate exact FK/quantity lineage. Kept pure for focused safety tests."""
    if (int(booking.operations_entry_id) != int(line.id) or
            int(booking.item_id) != int(line.item_id) or
            booking.fulfillment_mode != "NORMAL" or
            booking.status not in {"AWAITING_DELIVERY", "DELIVERED"}):
        raise GuaranteeLetterError("The linked booking is cancelled, incompatible or belongs to another PO line.")
    batches = []
    for allocation in booking.batch_allocations:
        if allocation.status not in {"ACTIVE", "CONSUMED"}:
            continue
        if (int(allocation.operations_booking_id) != int(booking.id) or
                int(allocation.operations_entry_id) != int(line.id) or
                int(allocation.item_id) != int(line.item_id)):
            raise GuaranteeLetterError("The committed allocation does not match this booking and PO line.")
        subtotal = 0
        for entry in allocation.lines:
            receipt = entry.inventory_receipt
            if (receipt is None or int(receipt.id) != int(entry.inventory_receipt_id)
                    or entry.allocation_id != allocation.id or not entry.inventory_allocation_id):
                raise GuaranteeLetterError("The committed batch has an inconsistent canonical Item relationship.")
            subtotal += int(entry.allocated_qty)
            batches.append({"inventory_id": str(receipt.id), "batch": receipt.batch,
                            "exp_date": receipt.exp_date, "qty": int(entry.allocated_qty)})
        if subtotal != int(allocation.allocated_qty):
            raise GuaranteeLetterError("The committed allocation total does not match its batch rows.")
    return dict(_identity(line), qty=int(booking.booked_qty), batches=batches)


def committed_letter(user, draft_id, line_id):
    line_id = rules.identity(line_id, "PO Line")
    draft = services.get_draft(user, draft_id)
    if draft.status != "BOOKED":
        raise GuaranteeLetterError("A finalized Guarantee Letter requires a successfully booked allocation.")
    links = [r for r in draft.lines if int(r.operations_entry_id) == line_id]
    if len(links) != 1 or links[0].booking_id is None:
        raise GuaranteeLetterError("This PO line has no unique canonical booking link in the selected allocation.")
    line = _line(user, line_id)
    booking = db.session.execute(booking_by_id_statement(links[0].booking_id, user=user)).unique().scalar_one_or_none()
    if booking is None:
        raise GuaranteeLetterError("The committed booking was not found or is outside your access.")
    # Never use draft.snapshot qty/batches for final issuance. A later valid
    # canonical correction must be reflected in the final document.
    row = canonical_booking_row(booking, line)
    return letter_data(row, issue_date=business_today(), provisional=False,
                       booking_reference=booking.booking_ref)

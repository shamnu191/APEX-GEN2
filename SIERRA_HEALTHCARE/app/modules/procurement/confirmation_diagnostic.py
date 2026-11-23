"""Read-only evidence for historical supplier-confirmation queue classification.

No repair writes are needed for the reported defect: both queues now derive
membership from canonical lines. Ambiguous historical movements are reported,
never used to fabricate a supplier response or silently repair business data.
"""
from sqlalchemy import func, select

from SIERRA_HEALTHCARE.app.extensions import db
from .confirmation_models import SupplierConfirmationEvent, SupplierConfirmationEventLine
from .confirmation_queries import confirmation_stage_lines_statement, confirmation_summary_map, STAGE_LABELS
from .models import PurchaseOrder, SupplierResponse
from .queries import purchase_orders_statement, pending_purchase_orders_statement, open_purchase_orders_statement
from .services import po_line_progress


def diagnostic_orders(search="", supplier=""):
    return purchase_orders_statement(search, supplier=supplier).order_by(None).order_by(PurchaseOrder.id)


def diagnostic_rows(orders):
    """A bounded page of parents, with exact PO/line IDs and current evidence."""
    orders = list(orders)
    ids = tuple(po.id for po in orders)
    if not ids:
        return []
    with db.session.no_autoflush:
        summaries = confirmation_summary_map(ids)
        stages = {int(row["line_id"]): row for row in db.session.execute(
            confirmation_stage_lines_statement(ids)).mappings()}
        pending_ids = set(db.session.scalars(pending_purchase_orders_statement()
            .where(PurchaseOrder.id.in_(ids)).with_only_columns(PurchaseOrder.id).order_by(None)))
        open_ids = set(db.session.scalars(open_purchase_orders_statement()
            .where(PurchaseOrder.id.in_(ids)).with_only_columns(PurchaseOrder.id).order_by(None)))
        events = {int(row.line_id): row for row in db.session.execute(select(
            SupplierConfirmationEventLine.purchase_order_line_id.label("line_id"),
            func.count(SupplierConfirmationEventLine.id).label("event_count"),
            func.max(SupplierConfirmationEvent.created_at).label("latest_at"))
            .join(SupplierConfirmationEvent, SupplierConfirmationEvent.id == SupplierConfirmationEventLine.event_id)
            .where(SupplierConfirmationEvent.purchase_order_id.in_(ids))
            .group_by(SupplierConfirmationEventLine.purchase_order_line_id))}
        result = []
        for po in orders:
            summary = summaries.get(int(po.id), {})
            response = po.supplier_response
            response_rows = {row.purchase_order_line_id: row for row in response.lines} if response else {}
            old_pending = (not any(row.response_recorded for row in response_rows.values()) and
                po.status in ("DRAFT", "EMAIL_FAILED", "OPEN", "WAITING_SUPPLIER_REVIEW", "CANCELLATION_REQUESTED"))
            pending = po.id in pending_ids
            reopened = pending and not old_pending
            for progress in po_line_progress(po.id):
                line = progress["line"]
                stage = stages[int(line.id)]
                answer = response_rows.get(line.id)
                history = events.get(int(line.id))
                ambiguous = bool(progress.get("confirmation_ambiguous"))
                evidence = ("Explicit canonical line response" if progress["responded"] else
                    "Historical downstream/balance exists without an explicit line response" if ambiguous else
                    "No supplier response recorded for this line")
                action = ("Review the exact historical line through the authorized correction process; no confirmation was invented."
                    if ambiguous else "Restored automatically in Pending Orders by the corrected read projection; no data rewrite."
                    if reopened else "No historical data change required.")
                result.append({
                    "po_id": str(po.id), "po_number": po.po_ref, "po_line_id": str(line.id),
                    "po_line": str(line.line_number or ""), "item": f"{line.item.item_name} - {line.item.item_code}",
                    "stored_parent_status": po.status, "effective_confirmation_status": summary.get("status_label", "Review Required"),
                    "line_confirmation_state": "Historical Confirmation Review Required" if ambiguous else STAGE_LABELS[stage["stage_status"]],
                    "ordered_quantity": int(line.ordered_qty), "active_ordered_quantity": int(progress["remaining_ordered"]),
                    "confirmed_quantity": int(progress["recorded_approved"]) if progress["responded"] else None,
                    "dispatched_quantity": int(progress["dispatched"]), "received_quantity": int(progress.get("physical_received", 0)),
                    "response_recorded": bool(progress["responded"]), "supplier_reference": response.supplier_reference if response else "",
                    "response_updated_at": answer.updated_at.isoformat() if answer and answer.updated_at else None,
                    "confirmation_event_count": int(history.event_count) if history else 0,
                    "latest_confirmation_event_at": history.latest_at.isoformat() if history and history.latest_at else None,
                    "current_proposal_status": stage["proposal_status"], "awaiting_purchaser_decision": bool(stage["awaiting_requester"]),
                    "unresolved": bool(stage["unresolved"]), "historical_ambiguity": ambiguous,
                    "pending_in_previous_build": old_pending, "pending_now": pending, "open_now": po.id in open_ids,
                    "incorrect_previous_queue_classification": reopened,
                    "evidence": evidence, "proposed_action": action,
                })
    return result


DIAGNOSTIC_COLUMNS = (
    ("po_number", "PO Number"), ("po_line", "PO Line"), ("item", "Item"),
    ("stored_parent_status", "Stored Parent Status"), ("line_confirmation_state", "Actual Line Confirmation State"),
    ("effective_confirmation_status", "Corrected Effective Confirmation State"),
    ("ordered_quantity", "Original Ordered Quantity"), ("active_ordered_quantity", "Active Ordered Quantity"),
    ("confirmed_quantity", "Supplier Confirmed Quantity"), ("dispatched_quantity", "Actual Dispatched Quantity"),
    ("received_quantity", "Actual Received Quantity"), ("response_recorded", "Explicit Response Recorded"),
    ("supplier_reference", "Supplier Reference"), ("response_updated_at", "Response Updated At"),
    ("confirmation_event_count", "Confirmation History Count"), ("latest_confirmation_event_at", "Latest Confirmation Event At"),
    ("current_proposal_status", "Current Purchaser Proposal Status"), ("awaiting_purchaser_decision", "Awaiting Purchaser Decision"),
    ("pending_in_previous_build", "Pending In Previous Build"), ("pending_now", "Pending Now"), ("open_now", "Open Now"),
    ("incorrect_previous_queue_classification", "Previous Queue Misclassification"), ("historical_ambiguity", "Historical Review Required"),
    ("evidence", "Evidence"), ("proposed_action", "Action / Reconciliation"), ("po_id", "Canonical PO ID"), ("po_line_id", "Canonical PO Line ID"),
)


def diagnostic_export_rows(search="", supplier=""):
    """Keyset paging is bounded; no writes, record replacement or startup hook."""
    last = 0
    while True:
        orders = list(db.session.scalars(diagnostic_orders(search, supplier)
            .where(PurchaseOrder.id > last).limit(50)))
        if not orders:
            return
        for row in diagnostic_rows(orders):
            yield tuple(row.get(key) for key, _ in DIAGNOSTIC_COLUMNS)
        last = orders[-1].id

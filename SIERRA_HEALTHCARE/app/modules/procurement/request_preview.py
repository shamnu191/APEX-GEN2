"""Small read-only Order Request preview using the existing canonical services.

The complete status/history endpoint remains unchanged. No persistence, quantity
calculation, permission decision or workflow transition is implemented here.
"""
from SIERRA_HEALTHCARE.app.core.timezone import format_business_date
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.factory.current_status import current_po_statuses
from SIERRA_HEALTHCARE.app.modules.factory.proposals import current_proposals_for_lines
from sqlalchemy import select
from .confirmation_rules import line_confirmation
from .local_routing import is_sierra_supplier
from .models import SupplierResponseLine
from .planned_etd import resolve_order_planned_etd
from .services import _legacy_downstream_exists
from .supplier_order import current_po_line_quantities


def order_request_preview(po):
    # This preview displays confirmation, not dispatch/receipt/stock authority.
    # Reuse the same cancellation quantity and confirmation helpers as the full
    # status endpoint without loading its unused fulfillment/history graph.
    po_lines = sorted(po.lines, key=lambda line: line.id)
    quantities = {row.purchase_order_line_id: row for row in
        current_po_line_quantities(po.id, purchase_order_lines=po_lines)}
    response = po.supplier_response
    answers = ({row.purchase_order_line_id: row for row in db.session.execute(
        select(SupplierResponseLine).where(
            SupplierResponseLine.supplier_response_id == response.id,
            SupplierResponseLine.purchase_order_line_id.in_(quantities))).scalars()}
        if response is not None else {})
    legacy = response is None and _legacy_downstream_exists(po.id)
    proposals = current_proposals_for_lines(quantities) if is_sierra_supplier(po.supplier) else {}
    lines = []
    for line in po_lines:
        item = line.item
        remaining = quantities[line.id].remaining_qty
        answer = answers.get(line.id)
        responded = bool(answer is not None and answer.response_recorded) or legacy
        approved = int(answer.approved_qty) if answer is not None else (remaining if legacy else 0)
        confirmation = line_confirmation(remaining, approved, responded=responded)
        pair = proposals.get(int(line.id))
        awaiting = bool(pair and pair[1].status == 'PENDING')
        lines.append({
            'id': str(line.id), 'po_line': line.line_number,
            'item_code': item.item_code, 'item_name': item.item_name,
            'nupco_code': item.nupco_code,
            'ordered_qty_exact': str(line.ordered_qty),
            'confirmed_qty_exact': str(approved) if responded else None,
            'waiting_qty_exact': '0' if awaiting else str(confirmation['waiting']),
            'confirmation_status_label': 'Awaiting Requester Confirmation' if awaiting else confirmation['status_label'],
        })
    status = current_po_statuses((po.id,)).get(int(po.id), {})
    etd, _source = resolve_order_planned_etd(po)
    return {'po_id': str(po.id), 'po_ref': po.po_ref, 'lines': lines,
            'status': status.get('status_label', po.status_label),
            'request_date': format_business_date(po.created_at),
            'order_etd_display': format_business_date(etd)}

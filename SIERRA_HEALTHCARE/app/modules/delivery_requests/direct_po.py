"""Canonical Sales PO shortcut and shared, read-only request-line projection."""
from flask import abort, url_for
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.delivery_cost_access import operations_cost_visibility_predicate
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrderLine
from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import apply_operations_scope
from .celiac import celiac_line_predicate
from .po_context import context_for_entries
from .services import delivery_line_availability, active_request_links_by_entry
from .stock_visibility import can_view_request_stock


def resolve_sales_po(po_id, user):
    if not 0 < int(po_id) <= 9223372036854775807:
        abort(404)
    stmt = apply_operations_scope(select(OperationsOrderLine).where(
        OperationsOrderLine.operations_order_id == int(po_id), OperationsOrderLine.is_active.is_(True),
        OperationsOrderLine.line_type == 'NORMAL', OperationsOrderLine.item_id.is_not(None),
        operations_cost_visibility_predicate(user)), user)
    is_celiac = db.session.scalar(select(OperationsOrderLine.id).where(
        OperationsOrderLine.operations_order_id == int(po_id), OperationsOrderLine.is_active.is_(True),
        celiac_line_predicate()).limit(1)) is not None
    if is_celiac:
        stmt = stmt.where(celiac_line_predicate())
    lines = list(db.session.scalars(stmt.options(selectinload(OperationsOrderLine.order),
        selectinload(OperationsOrderLine.item), selectinload(OperationsOrderLine.sales_area),
        selectinload(OperationsOrderLine.po_type)).order_by(OperationsOrderLine.line_number, OperationsOrderLine.id)))
    if not lines:
        abort(404, description='This Sales PO has no eligible item lines within your authorized scope.')
    return lines[0].order, lines, is_celiac


def request_line_projection(lines, user, *, snapshots=None):
    if not lines:
        return []
    from SIERRA_HEALTHCARE.app.modules.inventory.availability import available_by_item_statement
    show_stock = can_view_request_stock(user)
    items = {line.item_id for line in lines if line.item_id}
    stock = {int(row.item_id):int(row.available_qty or 0) for row in db.session.execute(
        available_by_item_statement(items))} if show_stock and items else {}
    states = {row.operations_entry_id:row for row in delivery_line_availability(lines,snapshots=snapshots)}
    links = active_request_links_by_entry([line.id for line in lines], user)
    results = []
    for line in lines:
        state = states.get(line.id)
        if state is None:
            continue
        selectable = state.selectable and line.item is not None and line.item.is_active
        results.append(dict(operations_entry_id=str(line.id), item_id=str(line.item_id),
            po_number=line.order.external_po_number, line_number=line.line_number,
            item_name=line.item.item_name if line.item else line.product_description,
            item_code=line.item.item_code if line.item else '',
            nupco_code=(line.item.nupco_code or '') if line.item else '',
            area_id=str(line.area_id or ''), area=line.area or '',
            **({'eligible_available_qty': str(stock.get(line.item_id, 0))} if show_stock else {}),
            remaining_qty=str(state.remaining_qty),
            active_requested_qty=str(state.active_requested_qty), requestable_qty=str(state.requestable_qty),
            selectable=selectable, request_state=state.request_state if line.item and line.item.is_active else 'Inactive Item',
            active_requests=[dict(link, url=url_for('delivery_requests.operations_request_details',request_id=int(link['id'])))
                             for link in links.get(line.id, [])]))
    return results


def direct_po_context(po_id, user):
    order, lines, celiac = resolve_sales_po(po_id, user)
    if order.is_closed or order.po_status != 'Active':
        from SIERRA_HEALTHCARE.app.modules.operations.closure import CLOSED_MESSAGE
        abort(409, description=CLOSED_MESSAGE)
    areas = {str(line.area_id):line.sales_area.name for line in lines if line.area_id and line.sales_area}
    hospitals = {line.hospital for line in lines if line.hospital}
    return dict(po_id=str(order.id), po_number=order.external_po_number, request_type='CELIAC' if celiac else 'PO_DELIVERY',
        po_summary=context_for_entries(line.id for line in lines), results=request_line_projection(lines,user),
        areas=[{'id':key,'name':value} for key,value in sorted(areas.items())],
        hospital_name=next(iter(hospitals)) if len(hospitals)==1 else '')

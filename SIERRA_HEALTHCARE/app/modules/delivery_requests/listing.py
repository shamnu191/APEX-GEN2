"""Current-page request summaries without item, allocation or response graphs."""
from dataclasses import dataclass

from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.dialects.postgresql import aggregate_order_by

from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBooking, OperationsOrder, OperationsOrderLine
from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import scope_for_user
from SIERRA_HEALTHCARE.app.modules.operations.sales_assignment_policy import assignment_ids_for_scope
from SIERRA_HEALTHCARE.app.core.delivery_cost_access import operations_cost_visibility_predicate
from .models import DeliveryRequest, DeliveryRequestLine, REQUEST_TYPE_PO_DELIVERY
from . import facilities


@dataclass
class RequestCard:
    request: object
    values: dict

    def __getattr__(self, name):
        if name in self.values:
            return self.values[name]
        return getattr(self.request, name)


def request_card_rows(user, parents, *, warehouse=False, projected=False):
    """Same authorized line scope as the selected request view, batched by ID."""
    parents = list(parents)
    ids = [int(row.id) for row in parents]
    if not ids:
        return []
    include_name = DeliveryRequest.request_type == REQUEST_TYPE_PO_DELIVERY
    if not warehouse:
        include_name = and_(include_name, facilities.requester_line_access(user))
    stmt = (select(DeliveryRequestLine.delivery_request_id.label('request_id'),
        DeliveryRequestLine.id.label('line_id'), DeliveryRequestLine.requested_qty,
        OperationsOrder.external_po_number.label('po_number'),
        OperationsOrderLine.med_rep, OperationsOrderLine.supervisor,
        case((include_name, facilities.line_name_sql())).label('facility'))
        .select_from(DeliveryRequestLine)
        .join(DeliveryRequest, DeliveryRequest.id == DeliveryRequestLine.delivery_request_id)
        .outerjoin(OperationsOrderLine, OperationsOrderLine.id == DeliveryRequestLine.operations_entry_id)
        .outerjoin(OperationsOrder, OperationsOrder.id == OperationsOrderLine.operations_order_id)
        .where(DeliveryRequestLine.delivery_request_id.in_(ids)))
    if not warehouse:
        scope = scope_for_user(user)
        visible = OperationsOrderLine.id.is_not(None)
        if scope.restricted:
            assignment = OperationsOrderLine.salesman_user_id.in_(assignment_ids_for_scope(scope))
            if scope.sales_role == 'SUPERVISOR':
                assignment = or_(assignment, and_(OperationsOrderLine.salesman_user_id.is_(None),
                    OperationsOrderLine.supervisor_user_id == scope.user_id))
            visible = and_(visible, assignment, operations_cost_visibility_predicate(user))
        stmt = stmt.where(or_(DeliveryRequest.request_type == 'PRIVATE', visible))
    # Materialize the authorized lines once for quantities and all label sets.
    lines = stmt.cte('request_page_visible_lines').prefix_with('MATERIALIZED')
    counts = (select(
        lines.c.request_id, func.count().label('product_count'),
        func.coalesce(func.sum(func.greatest(0, lines.c.requested_qty)), 0).label('total_requested_qty'))
        .group_by(lines.c.request_id).subquery('page_quantities'))
    summary = select(counts)
    # Aggregate distinct labels in their original first-line order. SQL returns
    # one compact row per parent rather than thousands of ORM child records.
    label_maps = {}
    for key, column in (('po_references', lines.c.po_number), ('salesmen', lines.c.med_rep),
                        ('supervisors', lines.c.supervisor), ('facility_names', lines.c.facility)):
        clean = func.btrim(func.coalesce(column, 'None') if not warehouse and key in ('salesmen', 'supervisors') else column)
        labels = (select(lines.c.request_id, clean.label('value'),
            func.min(lines.c.line_id).label('first_id')).where(clean.is_not(None), clean != '')
            .group_by(lines.c.request_id, clean).subquery('request_page_'+key))
        group = (select(labels.c.request_id,
            func.array_agg(aggregate_order_by(labels.c.value, labels.c.first_id)).label(key))
            .group_by(labels.c.request_id).subquery('page_group_'+key))
        summary = summary.outerjoin(group, counts.c.request_id == group.c.request_id).add_columns(group.c[key])
        label_maps[key] = {}
    numbers = {}
    for row in db.session.execute(summary).mappings():
        pk = int(row['request_id'])
        numbers[pk] = {name: row[name] for name in ('product_count','total_requested_qty')}
        for key, mapping in label_maps.items():
            mapping[pk] = row[key] or []

    # Only these two queues project their effective state with the page.
    # The schedule is a separate caller and retains its own batched lookup.
    if not projected:
        from sqlalchemy.orm.attributes import set_committed_value
        from .lifecycle import lifecycle_status_expression
        final = [row.id for row in parents if row.status in ('ACCEPTED', 'COMPLETED')]
        statuses = dict(db.session.execute(select(DeliveryRequest.id, lifecycle_status_expression())
            .where(DeliveryRequest.id.in_(final))).all()) if final else {}
        for row in parents:
            set_committed_value(row, 'lifecycle_status', statuses.get(row.id, row.status))

    legacy_ids = [] if warehouse and projected else [
        row.id for row in parents if row.status == 'CANCELLED' and row.booking_header is None]
    legacy = set(db.session.scalars(select(DeliveryRequestLine.delivery_request_id)
        .join(OperationsBooking, OperationsBooking.source_delivery_request_line_id == DeliveryRequestLine.id)
        .where(DeliveryRequestLine.delivery_request_id.in_(legacy_ids)).distinct())) if legacy_ids else set()
    result = []
    for parent in parents:
        values = dict(numbers.get(parent.id, {'product_count': 0, 'total_requested_qty': 0}))
        references = list(label_maps['po_references'].get(parent.id, []))
        if warehouse and not references:
            fallback = parent.operations_order.external_po_number if parent.operations_order else (
                parent.source_order.po_ref if parent.source_order else '')
            if str(fallback or '').strip():
                references = [str(fallback).strip()]
        salesmen = label_maps['salesmen'].get(parent.id, [])
        supervisors = label_maps['supervisors'].get(parent.id, [])
        salesman = ', '.join(salesmen) or '—'
        if parent.is_private or (not warehouse and parent.is_celiac and not values['product_count']):
            salesman = parent.requested_by.username or '—'
        values['facility'] = facilities.display(parent, page_names=label_maps['facility_names'].get(parent.id, ()))
        values.update(po_references=references, po_count=len(references),
            order_reference=references[0] if len(references) == 1 else f'{len(references)} POs' if references else '—',
            salesman_display=salesman,
            supervisor_display='—' if parent.is_private and not warehouse else ', '.join(supervisors) or '—')
        parent._apex_has_converted_booking = bool(parent.booking_header is not None or parent.id in legacy)
        result.append(RequestCard(parent, values))
    return result

"""Facilities of actual queue members. No expansion via an order header."""
from sqlalchemy import func, select, union_all

from SIERRA_HEALTHCARE.app.core.register_choices import choice_response, selections
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrderLine as Line
from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import operations_line_scope_predicate
from .models import DeliveryRequest as Request, DeliveryRequestLine as Requested, REQUEST_TYPE_PO_DELIVERY


def _sources(user, *, requester=False):
    po = (select(Request.id.label('request_id'), func.btrim(Line.facility_name).label('facility'))
          .select_from(Request)
          .join(Requested, Requested.delivery_request_id == Request.id)
          .join(Line, Line.id == Requested.operations_entry_id)
          .where(Request.request_type == REQUEST_TYPE_PO_DELIVERY))
    # Approval and Warehouse each require visibility of the entire request.
    # My Delivery Requests can instead expose a subset of a mixed request.
    if requester:
        po = po.where(Line.is_active.is_(True))
        scope = operations_line_scope_predicate(user)
        if scope is not None:
            po = po.where(scope)
    # The only recorded non-PO name on this schema is the header hospital.
    # A Celiac preparation must never change it to the selected PO's name.
    other = select(Request.id.label('request_id'), func.btrim(Request.hospital_name).label('facility')).where(
        Request.request_type != REQUEST_TYPE_PO_DELIVERY)
    return union_all(po, other).subquery()


def filter_requests(stmt, user, filters, *, requester=False):
    names = selections(filters, 'facility_name')
    if not names:
        return stmt
    source = _sources(user, requester=requester)
    matched = select(source.c.request_id).where(source.c.facility.in_(names))
    return stmt.where(Request.id.in_(matched))


def choices(stmt, user, args, *, requester=False):
    # The caller supplies the complete queue query except for this dimension.
    eligible = stmt.order_by(None).with_only_columns(Request.id, maintain_column_froms=True)
    source = _sources(user, requester=requester)
    names = select(source).where(source.c.request_id.in_(eligible))
    return choice_response(names, source.c.facility, 'facility_name', args)


def retained_request(stmt, page):
    """Validate one open preview outside page 1 against this exact authorized list."""
    from flask import request
    from SIERRA_HEALTHCARE.app.extensions import db
    raw = request.headers.get('X-APEX-Selected-Request', '')
    if not (page.total and raw.isascii() and raw.isdigit() and len(raw) <= 19):
        return ''
    identity = int(raw)
    if not 0 < identity <= 9223372036854775807:
        return ''
    if any(row.id == identity for row in page.items):
        return raw
    if page.total <= len(page.items):
        return ''
    match = stmt.order_by(None).with_only_columns(Request.id, maintain_column_froms=True)
    return raw if db.session.scalar(match.where(Request.id == identity).limit(1)) else ''

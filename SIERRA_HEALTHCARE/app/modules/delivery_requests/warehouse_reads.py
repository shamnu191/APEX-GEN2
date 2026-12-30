"""Personal receipt of a successfully opened Warehouse preview, separate from workflow."""
from flask import abort, jsonify
from sqlalchemy import BigInteger, and_, case, column, exists, func, literal, select, table
from sqlalchemy.dialects.postgresql import insert

from ...extensions import db
from ..operations.sales_scope import scope_for_user
from .approval_models import DeliveryRequestApproval as Approval, DeliveryRequestApprovalEvent as Event
from .approval_services import full_request_scope_predicate, warehouse_approved_predicate
from .models import DeliveryRequest as DR

reads = table('hc_warehouse_reads', column('id', BigInteger), column('user_id', BigInteger),
              column('request_id', BigInteger), column('opened_at'))
epoch = table('hc_warehouse_read_epoch', column('started_at'))


def _unread(user, ids):
    # The first recorded approval, not the latest update or resubmission, admits
    # a request to Warehouse. Reopening an old approval cannot make it new.
    first = (select(func.min(Event.created_at)).where(
        Event.approval_id == Approval.id, Event.action == 'APPROVED')
        .correlate(Approval).scalar_subquery())
    cutoff = select(epoch.c.started_at).scalar_subquery()
    arrival = case((DR.approval_required.is_(False), DR.created_at),
                   else_=func.coalesce(first, Approval.reviewed_at))
    return (select(DR.id).outerjoin(Approval, and_(Approval.delivery_request_id == DR.id,
                    Approval.status == 'APPROVED'))
            .where(DR.id.in_(ids), arrival >= cutoff,
                   # Do not promote pre-approval legacy Warehouse history when
                   # the original request subsequently goes through reopening.
                   (DR.created_at >= cutoff) | (DR.workflow_cycle == 1) | first.is_not(None),
                   ~exists(select(reads.c.id).where(reads.c.request_id == DR.id,
                           reads.c.user_id == user.id)).correlate(DR)))


def visible_unread(user, parents):
    # Only IDs already authorized by the paginated queue.
    if not parents or scope_for_user(user).restricted:
        return set()
    return set(db.session.scalars(_unread(user, [row.id for row in parents])))


def mark_open(user, request_id):
    if not 0 < request_id <= 9223372036854775807 or scope_for_user(user).restricted:
        abort(404)
    scope = (DR.id == request_id, warehouse_approved_predicate(),
             ~DR.asn_task.has(source='REQUEST'), full_request_scope_predicate(user))
    if not db.session.scalar(select(DR.id).where(*scope)):
        abort(404)
    source = (_unread(user, [request_id]).where(*scope)
              .add_columns(literal(user.id, type_=BigInteger), func.clock_timestamp()))
    db.session.execute(insert(reads).from_select(['request_id','user_id','opened_at'], source)
                       .on_conflict_do_nothing(index_elements=['request_id','user_id']))
    db.session.commit()
    return jsonify(ok=True, id=str(request_id))


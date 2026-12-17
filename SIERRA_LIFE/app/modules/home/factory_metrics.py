"""Selectable, permission-checked Factory KPIs on the existing Life Home.

Only a requested, authorized widget executes an aggregate. Work, lot and load
scopes are those of their corresponding queues, including mixed-line batches.
"""
from flask import has_request_context, request
from flask_login import current_user
from sqlalchemy import func, or_, select

from ...extensions import db


# key -> role, launcher endpoint, English, Arabic, icon, queue filters
METRICS = {
    'factory_requests': ('orders', 'factory.order_requests', 'Factory order lines to review',
                         'بنود طلبات المصنع للمراجعة', 'procurement', {}),
    'factory_setup': ('orders', 'factory.order_requests', 'Product setup required',
                      'يلزم إعداد المنتج', 'warning', {'status': 'SETUP'}),
    'factory_confirmed': ('confirmed', 'factory.confirmed_orders', 'Confirmed factory lines',
                          'بنود المصنع المؤكدة', 'procurement', {}),
    'factory_shortages': ('materials', 'flow.materials', 'Material shortages',
                          'عجز المواد', 'inventory', {'state': 'short'}),
    'factory_proposals': ('planner', 'flow.production_schedule_history', 'Historical proposed slots',
                          'مواعيد الإنتاج المقترحة', 'calendar', {'status': 'PROPOSED'}),
    'factory_upcoming': ('production', 'flow.production', 'Upcoming production',
                         'الإنتاج القادم', 'building', {'state': 'UPCOMING'}),
    'factory_running': ('production', 'flow.production', 'Production in progress',
                        'الإنتاج الجاري', 'building', {'state': 'RUNNING'}),
    'factory_quarantine': ('quality', 'flow.quality', 'Batches in quarantine',
                           'دفعات في الحجر', 'tasks', {'state': 'QUARANTINE'}),
    'factory_held': ('quality', 'flow.quality', 'Quality holds',
                     'دفعات قيد الحجز', 'warning', {'state': 'HELD'}),
    'factory_tests': ('quality', 'flow.quality', 'Batches awaiting tests',
                      'دفعات بانتظار الفحص', 'tasks', {'state': 'PENDING'}),
    'factory_released': ('finished', 'flow.finished', 'Batches with released output',
                         'دفعات مفرج عنها', 'package', {'state': 'RELEASED'}),
    'factory_staged': ('shipping', 'flow.shipping', 'Prepared shipments',
                       'الشحنات المجهزة', 'truck', {'stage': 'prepared'}),
    'factory_approvals': ('shipping', 'flow.shipping', 'Pending shipment decisions',
                          'قرارات الشحن المعلقة', 'clock-file', {'stage': 'review'}),
}


def allowed(user, key):
    from ..flow.common import can
    return bool(has_request_context() and key in METRICS and current_user.is_authenticated
                and current_user.id == user.id and can(METRICS[key][0]))


def authorized_read(key):
    """The ORM permits this read only for the named, authorized Home metric."""
    return bool(has_request_context() and request.endpoint in {
        'home.widget_data', 'home.widget_preview', 'home.widget_configure',
        'home.analytics_excel', 'home.widget_excel'
    } and current_user.is_authenticated and current_user.is_active
        and current_user.access_status == 'ACTIVE' and not current_user.must_change_password
        and allowed(current_user, key))


def count_metric(user, key):
    from ..flow.common import work_scope, warehouse_work_scope
    from ..flow.models import Work
    from ..flow.orders import CLOSED
    from ..flow.material_models import Requirement
    from ..flow.planning_models import Slot
    from ..flow.production import visible_batches
    from ..flow.production_models import Batch, QualityCheck
    from ..flow.shipping_models import Load, LoadLine

    if not allowed(user, key) or not authorized_read(key):
        raise PermissionError('This Factory metric is not available.')
    role, endpoint, _, _, _, filters = METRICS[key]
    count = select(func.count())
    if role in ('orders', 'confirmed'):
        stmt = count.select_from(Work).where(work_scope())
        if role == 'orders':
            stmt = stmt.where(Work.status.not_in(CLOSED),
                              or_(Work.confirmed < Work.ordered, Work.status == 'PROPOSED'))
            if key == 'factory_setup':
                stmt = stmt.where(Work.status == 'SETUP')
        else:
            stmt = stmt.where(Work.confirmed > 0)
    elif role == 'materials':
        stmt = count.select_from(Requirement).join(Work, Work.id == Requirement.work_id).where(
            work_scope(), Requirement.required > 0, Requirement.shortage > 0)
    elif key in ('factory_proposals', 'factory_upcoming'):
        stmt = count.select_from(Slot).join(Work, Work.id == Slot.work_id).where(
            work_scope(), Slot.status == ('PROPOSED' if role == 'planner' else 'CONFIRMED'))
    elif role == 'shipping':
        visible = select(Work.id).where(warehouse_work_scope()).correlate(None)
        stmt = count.select_from(Load).where(Load.work_id.in_(visible),
                                             ~Load.lines.any(~LoadLine.work_id.in_(visible)))
        if key == 'factory_staged':
            stmt = stmt.where(Load.dispatch_id.is_(None), Load.approval != 'CANCELLED')
        else:
            stmt = stmt.where(or_(Load.approval == 'PENDING', Load.settlement == 'PENDING'))
    else:
        stmt = count.select_from(Batch).where(visible_batches(role), ~Batch.is_run)
        if role != 'production':
            stmt = stmt.where(Batch.status == 'COMPLETED', Batch.produced_qty > 0)
        stmt = stmt.where({
            'factory_running': Batch.status == 'RUNNING',
            'factory_quarantine': Batch.produced_qty > Batch.released_qty + Batch.rejected_qty,
            'factory_held': Batch.held,
            'factory_tests': Batch.checks.any(QualityCheck.status == 'PENDING'),
            'factory_released': Batch.released_qty > 0,
        }[key])
    value = db.session.scalar(stmt.execution_options(apex_factory_home_metric=key))
    return int(value or 0), endpoint, filters

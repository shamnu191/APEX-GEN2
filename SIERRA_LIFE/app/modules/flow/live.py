"""Small signed-in view clocks. The display is always re-read by the owning route."""
from hashlib import sha256
from sqlalchemy.orm import defer
from flask import abort, g, jsonify, request
from flask_login import current_user
from sqlalchemy import func, select
from apex_runtime.business_cache import _source_versions
from ...core.timezone import business_today
from ...extensions import db
from . import bp
from .common import require
from .material_inventory import CACHE_COMMITMENT_SOURCES, CACHE_SUPPLY_SOURCES
from .models import Document
from .orders import READ
from .production_models import Batch, BatchAllocation

_VIEWS = {
    'finished_products': ('masters','bom'),
    'orders': READ, 'production': 'production',
    'quality': ('quality', 'release'), 'finished': 'finished',
    'shipping': 'shipping', 'dispatched': 'dispatched', 'dispatch_requests': 'dispatch_requests',
    'materials': ('materials','quality','release','planner','orders','production','reports','procurement'),
    'shortages': ('materials','planner','orders','reports','procurement'),
    'supply': ('procurement','materials','reports'),
    'usage': ('materials','planner','production','quality','reports'),
}
# These clocks already advance on committed writes. Do not touch the product,
# supplier or inventory datasets on every tick or expose order data to a client.
_SHARED = ('flow_team_access', 'flow_profile', 'flow_customer_access', 'flow_line',
           'flow_work', 'flow_batch', 'flow_batch_allocation', 'flow_document',
           'flow_load', 'flow_load_line', 'flow_load_pick', 'flow_load_pick_position', 'flow_delivery_request', 'flow_delivery_fulfillment',
           'purchase_order_dispatches', 'purchase_order_dispatch_lines', 'life_receipt_acknowledgements', 'items')
_ORDER = ('flow_schedule_amendment','flow_schedule_line','flow_schedule_reconciliation','item_measurement_units', 'flow_change', 'flow_schedule', 'flow_child',
          'flow_requirement','flow_sales_link','flow_production_order','flow_production_booking',
          'life_customers','life_customer_orders','operations_order_lines','operations_orders',
          'flow_raw_lot','inventory_receipts','inventory_receipt_locations','stock_activities',
          'inventory_stock_removals','locations','warehouses','flow_bom','flow_bom_entry',
          'flow_raw_request','flow_supply_coverage','flow_material_usage')
_ORDER += tuple(sorted(CACHE_COMMITMENT_SOURCES | CACHE_SUPPLY_SOURCES))
_FLOOR = ('flow_completion_material', 'flow_production_order', 'flow_production_booking', 'flow_production_completion', 'flow_production_consumption', 'flow_slot', 'flow_slot_part', 'flow_quality_check', 'flow_quality_decision',
          'flow_production_event', 'flow_check_definition', 'flow_material_usage',
          'item_measurement_units', 'locations', 'warehouses')

# A physical placement, hold, removal or source reservation can change Ready
# without changing a production Work row. The information screens and the
# warehouse lists follow those authoritative commits through the same clocks.
_WAREHOUSE = ('inventory_receipts', 'inventory_receipt_locations', 'stock_activities',
              'inventory_stock_removals', 'inbound_receipts', 'inbound_receipt_lines',
              'inbound_receipt_batches', 'ready_to_ship', 'ready_to_ship_lines',
              'ready_to_ship_releases', 'ready_dispatch_allocations',
              'flow_dispatch_confirmation', 'flow_prepared_pick_transfer',
              'flow_prepared_position_release', 'life_customer_orders', 'life_customers',
              'purchase_orders', 'purchase_order_lines', 'suppliers', 'supplier_responses',
              'supplier_response_lines', 'purchase_order_cancellation_actions')


_ENDPOINTS = {
    'flow.finished_products':'finished_products',
    'flow.orders': 'orders', 'flow.order_detail': 'orders',
    'operations.order_tracking':'orders', 'factory.order_requests': 'orders', 'factory.confirmed_orders': 'orders',
    'flow.shipping': 'shipping', 'flow.dispatched':'dispatched', 'flow.dispatch_requests': 'dispatch_requests',
    'flow.production': 'production', 'flow.production_order': 'production', 'flow.quality': 'quality', 'flow.finished': 'finished',
    'flow.materials':'materials','flow.shortage_report':'shortages','flow.raw_supply':'supply','flow.raw_po':'supply',
    'flow.raw_usage':'usage',
}


@bp.app_template_global()
def ff_version(view):
    versions = g.setdefault('flow_view_versions', {})
    if view not in versions:
        dependencies = _ORDER if view in ('orders','materials','shortages','supply','usage') else _FLOOR
        if view == 'quality':
            dependencies += ('flow_quality_approval','flow_quality_approval_part','flow_quality_approval_use',
                             'inventory_receipts','inventory_receipt_locations','inventory_stock_removals')
        if view == 'production':
            dependencies += ('flow_raw_lot','inventory_receipts','inventory_receipt_locations',
                             'stock_activities','inventory_stock_removals') + tuple(sorted(CACHE_COMMITMENT_SOURCES))
        if view in ('finished', 'shipping', 'dispatch_requests', 'dispatched'):
            dependencies += _WAREHOUSE + tuple(sorted(CACHE_COMMITMENT_SOURCES))
        # Product master data has a separate scope from production tracking.
        # Include catalog repairs and BOM edits even if no order has moved.
        sources = (('items','flow_catalog_state','flow_item','flow_bom','flow_bom_entry',
                    'item_measurement_units','flow_line','flow_team_access','flow_profile',
                    'flow_customer_access','user_submodule_grants','user_module_permissions')
                   if view == 'finished_products' else _SHARED + dependencies)
        revision = _source_versions(db, sources)
        value = (str(current_user.id), str(business_today()), view, sorted(revision.items()))
        versions[view] = sha256(repr(value).encode()).hexdigest()[:32]
    return versions[view]


@bp.before_app_request
def begin_snapshot():
    # Capture before the page's SELECTs. A commit during rendering must still be
    # seen on the next tick, even if the page itself returned an older row.
    view = _ENDPOINTS.get(request.endpoint)
    if view and request.method == 'GET' and current_user.is_authenticated:
        ff_version(view)


@bp.get('/live/<view>')
def live_revision(view):
    if view not in _VIEWS:
        abort(404)
    require(_VIEWS[view])
    stamp = ff_version(view)
    response = jsonify(version=stamp, actor=str(current_user.id))
    response.headers['Cache-Control'] = 'private, no-store'
    return response


@bp.app_template_global()
def ff_prepare_documents(kind, page):
    """Prefetch only metadata belonging to the already authorized page."""
    if not page.items:
        return ''
    ids = [item.id for item in page.items]
    cache = g.setdefault('flow_prefetched_docs', {})
    for pk in ids:
        cache[kind, pk] = []
    for doc in db.session.scalars(select(Document).options(defer(Document.body)).where(
            Document.kind == kind, Document.record_id.in_(ids)).order_by(Document.id.desc())):
        cache[kind, doc.record_id].append(doc)
    return ''


@bp.app_template_global()
def ff_running(work):
    # Issued quantities belong to running/paused batches. Counting them as
    # shortages (or as additional available stock) gives a false readiness warning.
    ids = [row.id for row in work if row.confirmed > row.produced]
    if not ids:
        return {}
    a = BatchAllocation
    statement = (select(a.work_id, func.sum(a.planned_qty)).join(Batch, Batch.id == a.batch_id)
                 .where(a.work_id.in_(ids), Batch.status.in_(('RUNNING', 'PAUSED')))
                 .group_by(a.work_id))
    result={key: int(qty) for key, qty in db.session.execute(statement)}
    from .production_orders import Order
    for wid,qty in db.session.execute(select(Order.work_id,func.sum(Order.qty-Order.produced_qty-Order.loss_qty)).where(Order.work_id.in_(ids),Order.status=='RUNNING').group_by(Order.work_id)):
        result[wid]=result.get(wid,0)+int(qty)
    return result

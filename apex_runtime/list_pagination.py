"""Shared presentation-only list sizing, independently bound to each workspace.

Only registered list routes participate. Detail tables, stock pickers, exports,
and business processing batch sizes are intentionally not list preferences.
"""
import importlib
import os
import re

from flask import Blueprint, abort, current_app, has_request_context, jsonify, request, url_for
from flask_login import current_user, login_required

LISTS = {name: 'page' for name in (
    'procurement.purchase_orders', 'procurement.pending_orders', 'procurement.open_orders',
    'procurement.my_orders', 'procurement.procurement_analytics', 'ready_to_ship.list_ready', 'shipments.upcoming_shipments',
    'warehouse_receipts.list_receipts', 'inventory.list_inventory', 'inventory.pending_allocation',
    'historical_openings.batch_preview', 'inventory_entry_list.index', 'inventory.upload_preview', 'locations.upload_preview', 'inventory.movement_history', 'inventory.inventory_summary', 'inventory.item_analysis',
    'delivery_requests.operations_requests', 'delivery_requests.list_requests',
    'delivery_requests.approval_list', 'transfer_out.list_transfers',
    'warehouse_stock_holdings.list_holdings', 'operations_stock_holdings.list_holdings',
    'damage_reports.list_reports', 'shortage_reports.list_reports', 'tasks.list_tasks',
    'factory.order_requests', 'factory.confirmed_orders', 'operations.booked_qty',
    'operations.sales_approvals', 'operations.full_view', 'asn_booking.index', 'expired_return.index', 'hospital_return.index',
    'expired_stock.index', 'item_commitments.index', 'auto_allocation.drafts', 'auto_allocation.create',
    'auto_allocation.direct_list', 'items.list_items', 'suppliers.list_suppliers',
    'warehouses.list_warehouses', 'locations.list_locations', 'item_types.list_item_types',
    'po_types.list_types', 'facility_types.list_types', 'hospital_list.list_hospitals',
    'hospital_codes.list_codes', 'minimum_stock.list_levels', 'admin.users',
    'notifications.list_notifications', 'home.attention_queue',
    'guarantee_letters.index', 'flow.dispatched',
)}
LISTS.update({'operations.order_tracking': 'po_page', 'invoices.list_invoices': 'invoice_page'})
ALIASES = {'auto_allocation.draft_list': 'auto_allocation.drafts',
           'auto_allocation.lines': 'auto_allocation.create',
           'auto_allocation.search_workspace': 'auto_allocation.create'}


class ListPagination:
    def __init__(self, namespace):
        self.namespace = namespace

    def module(self, name):
        return importlib.import_module(f'{self.namespace}.app.{name}')

    def maximum(self):
        raw = current_app.config.get('LIST_PAGE_SIZE_MAX', os.getenv('APEX_LIST_PAGE_SIZE_MAX', '200'))
        try:
            return max(200, min(1000, int(raw)))
        except (TypeError, ValueError):
            return 200

    def validate(self, value):
        raw = str(value)
        if not re.fullmatch(r'[1-9][0-9]{0,3}', raw) or int(raw) > self.maximum():
            raise ValueError(f'Enter a whole number from 1 to {self.maximum()} for records per page.')
        return int(raw)

    def identity(self, page_param='page'):
        if not has_request_context() or not current_user.is_authenticated:
            return None
        endpoint = ALIASES.get(request.endpoint, request.endpoint)
        if LISTS.get(endpoint) != page_param:
            return None
        # These views reuse a route for a full-width export-like table/preview.
        if request.headers.get('X-APEX-Preview') or request.args.get('_facets') == '1':
            return None
        if endpoint == 'invoices.list_invoices' and request.args.get('full_view') == '1':
            return None
        return endpoint

    def size(self, page_param='page', default=10):
        identity = self.identity(page_param)
        if not identity:
            return default
        if 'per_page' in request.args:
            try:
                return self.validate(request.args['per_page'])
            except ValueError as exc:
                abort(400, description=str(exc))
        value = self.module('core.presentation_preferences').read(current_user, 'list_size', identity)
        try:
            return self.validate(value.get('per_page', 10))
        except ValueError:
            # A lower configured maximum must not strand a saved list view.
            return 10

    def settings(self, page_param='page'):
        identity = self.identity(page_param)
        if not identity:
            return None
        value = self.module('core.presentation_preferences').read(current_user, 'list_size', identity)
        return dict(identity=identity, page_param=page_param, size=self.size(page_param),
                    maximum=self.maximum(), version=value.get('version', 0),
                    url=url_for('list_pagination.save_preference'))

    def page(self, page, total, page_param='page'):
        return self.module('core.pagination').Page([], page, self.size(page_param), total)

    def install(self, app):
        bp = Blueprint('list_pagination', __name__, url_prefix='/preferences/list-size')

        @bp.post('')
        @login_required
        def save_preference():
            data = request.get_json(silent=True)
            if not isinstance(data, dict):
                return jsonify(ok=False, message='Submit valid list settings.'), 400
            identity = data.get('identity')
            if identity not in LISTS or identity not in current_app.view_functions:
                return jsonify(ok=False, message='Choose a valid list.'), 400
            preferences = self.module('core.presentation_preferences')
            db = self.module('extensions').db
            try:
                size = self.validate(data.get('per_page'))
                saved = preferences.save(current_user, 'list_size', identity, {'per_page': size}, data.get('version'))
                db.session.commit()
            except preferences.PreferenceConflict as exc:
                db.session.rollback()
                return jsonify(ok=False, message=str(exc)), 409
            except ValueError as exc:
                db.session.rollback()
                return jsonify(ok=False, message=str(exc)), 400
            return jsonify(ok=True, per_page=size, version=saved['version'])

        app.register_blueprint(bp)
        app.jinja_env.globals.update(list_pagination_settings=self.settings, list_pagination_page=self.page)

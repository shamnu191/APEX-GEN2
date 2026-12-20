"""User-owned register heading visibility, bound to each workspace's existing store."""
import importlib

from flask import Blueprint, abort, current_app, g, jsonify, request, url_for
from flask_login import current_user, login_required

from .list_pagination import LISTS


class PageInfo:
    # Individual workflow steps and standalone tables without collapsible page information.
    EXCLUDED = frozenset({
        'historical_openings.batch_preview', 'inventory.upload_preview',
        'locations.upload_preview', 'auto_allocation.create',
        'factory.dispatch', 'factory.dispatches', 'operations.full_view',
    })
    EXTRA = frozenset({
        'procurement.shortfall_orders', 'inventory.full_view',
        'delivery_notes.list_notes', 'request_report.index',
        'local_factory_receiving.local_orders', 'hospitals.list_hospitals',
        'celiac_denominations.index',
    })

    def __init__(self, namespace):
        self.namespace = namespace

    def module(self, name):
        return importlib.import_module(f'{self.namespace}.app.{name}')

    def pages(self):
        return (set(LISTS) | set(self.module('core.side_cards').CATALOG) | self.EXTRA) - self.EXCLUDED

    def allowed(self, identity):
        if identity not in self.pages() or identity not in current_app.view_functions:
            return False
        rules = self.module('core.permissions').endpoint_policy(identity, 'GET')
        return bool(rules and self.module('core.security').has_any_permission(current_user, rules))

    def configuration(self, identity):
        preferences = self.module('core.presentation_preferences')
        saved = preferences.read(current_user, 'page_info', identity)
        return {
            'identity': identity, 'user_id': str(current_user.id),
            'workspace': self.module('core.workspaces').current_workspace(),
            'visible': saved.get('visible') is not False,
            'version': int(saved.get('version', 0)),
            'save_url': url_for('page_info.save_preference'), 'schema': 1,
        }

    def install(self, app):
        bp = Blueprint('page_info', __name__, url_prefix='/preferences/page-info')

        @bp.post('')
        @login_required
        def save_preference():
            if current_user.must_change_password:
                abort(403)
            data = request.get_json(silent=True)
            if not isinstance(data, dict) or set(data) - {'identity', 'visible', 'version'}:
                return jsonify(ok=False, message='Submit valid Page Info settings.'), 400
            identity = data.get('identity')
            if not isinstance(identity, str) or not self.allowed(identity):
                abort(403)
            if type(data.get('visible')) is not bool:
                return jsonify(ok=False, message='Choose whether Page Info is visible.'), 400
            preferences = self.module('core.presentation_preferences')
            db = self.module('extensions').db
            try:
                preferences.save(current_user, 'page_info', identity,
                                 {'visible': data['visible']}, data.get('version'))
                db.session.commit()
            except preferences.PreferenceConflict as exc:
                db.session.rollback()
                g.pop(f'presentation_preferences_{current_user.id}', None)
                return jsonify(ok=False, message=str(exc), configuration=self.configuration(identity)), 409
            except ValueError as exc:
                db.session.rollback()
                return jsonify(ok=False, message=str(exc)), 400
            return jsonify(ok=True, configuration=self.configuration(identity))

        app.register_blueprint(bp)

        @app.context_processor
        def context():
            # Full View can return to the register in the same document. Prepare
            # its register preference without applying it to the detail page.
            detail = request.endpoint == 'invoices.invoice_full_detail'
            identity = 'invoices.list_invoices' if detail else request.endpoint
            if identity and identity.startswith('delivery_requests.'):
                name = identity.split('.')[-1]
                for register, steps in (
                    ('operations_requests', ('request_page','po_request_page','celiac_request_page',
                      'operations_request_details','private_request_page','requester_edit','request_from_sales_po')),
                    ('approval_list', ('approval_details','approval_edit')),
                    ('list_requests', ('request_details','prepare_offer','edit_stock_response','select_celiac_po'))):
                    if name in steps:
                        identity='delivery_requests.'+register
                        break
            enabled = (current_user.is_authenticated and not current_user.must_change_password
                       and request.method == 'GET' and not request.headers.get('X-APEX-Preview')
                       and self.allowed(identity))
            configuration = self.configuration(identity) if enabled else None
            if configuration and detail:
                configuration['initial_enabled'] = False
            return {'page_info_configuration': configuration}

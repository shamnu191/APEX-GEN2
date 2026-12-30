"""Single filter contract for Healthcare Warehouse requests and their read-only report."""
from datetime import date

from flask import abort, current_app, request, url_for

from .lifecycle import request_status_options, warehouse_status_group
from .models import REQUEST_TYPE_LABELS
from .queries import delivery_request_statement
from .facilities import filter_requests, selections

_TEXT = ('q', 'request_ref', 'order_ref', 'requester', 'salesman', 'supervisor')
_REPORT = 'pending_celiac'


def queue_filters(args):
    start = str(args.get('requested_date') or args.get('requested_date_to') or '').strip()
    end = str(args.get('requested_date_to') or start).strip()
    try:
        if any(date.fromisoformat(raw) in (date.min, date.max) for raw in (start, end) if raw):
            raise ValueError
    except ValueError:
        abort(400, description='Choose a valid requested date range.')
    return {**{key: str(args.get(key) or '').strip() for key in _TEXT},
            'facility_name': selections(args, 'facility_name'),
            'requested_date': start, 'requested_date_to': end,
            'status': warehouse_status_group(args.get('status')),
            'request_type': str(args.get('request_type') or '').strip().upper(),
            'attention': args.get('attention') or ''}


def queue_statement(user, filters, *, candidates_only=False):
    stmt = delivery_request_statement(user=user, include_details=False,
        status='' if candidates_only else filters['status'],
        **{k: filters[k] for k in (*_TEXT, 'request_type')},
        requested_date=date.fromisoformat(filters['requested_date']) if filters['requested_date'] else None,
        requested_date_to=date.fromisoformat(filters['requested_date_to']) if filters['requested_date_to'] else None,
        timezone_name=current_app.config['APP_TIMEZONE'])
    if filters['attention'] == 'warehouse':
        from .attention import actionable_predicate
        stmt = stmt.where(actionable_predicate(user, 'warehouse'))
    from .stages import staged
    return filter_requests(stmt if candidates_only else staged(stmt), user, filters)


def queue_facets(user):
    from SIERRA_HEALTHCARE.app.core.facets import Facet, choices, render_facets
    from .register_page import status_choices
    statuses = (Facet(values=choices(request_status_options(warehouse=True).items()))
                if request.args.get('_smart') == '1' else
                Facet(query=lambda args: status_choices(
                    queue_statement(user, queue_filters(args), candidates_only=True), warehouse=True)))
    return render_facets(lambda args: queue_statement(user, queue_filters(args)), {
        'status': statuses,
        'request_type': Facet(values=choices(REQUEST_TYPE_LABELS.items())),
    }, disable_jit=True)


def download_url(filters):
    if filters['request_type'] == 'CELIAC' and filters['status'] == 'PENDING':
        params = {k: v for k, v in filters.items() if v}
        for key in ('queue_order', 'action_required'):
            if request.args.get(key):
                params[key] = request.args[key]
        return url_for('delivery_requests.list_requests', download=_REPORT, **params)


def pending_download(user):
    # The authenticated warehouse route enforces module grants before entering
    # here. Require explicit unambiguous criteria, even for direct requests.
    args = request.args
    from apex_runtime.report_filters import validate
    validate(repeated=('facility_name',), fields=(*_TEXT, 'facility_name', 'attention', 'requested_date', 'requested_date_to',
                     'action_required', 'download', 'request_type', 'status', 'origin_workspace', 'sort'))
    if (args.get('download') != _REPORT or args.get('request_type') != 'CELIAC'
            or args.get('status') != 'PENDING' or '_facets' in args):
        abort(400, description='Select Celiac Delivery Request and Pending before downloading.')
    from .pending_celiac_excel import workbook_response
    return workbook_response(queue_statement(user, queue_filters(args)), user)

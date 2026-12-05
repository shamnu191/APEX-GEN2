"""Per-view invoice presentation settings in the existing user preference owner.

Selections and business data are never stored here. Existing card and table
profiles keep their own identities and version guards.
"""
from SIERRA_HEALTHCARE.app.core.presentation_preferences import read, save


FILTERS = frozenset((
    'q', 'operation_type', 'po_number', 'area', 'facility', 'date_from', 'date_to',
    'cancelled_from', 'cancelled_to', 'cancelled_by',
    'gr_status', 'workflow_status', 'payment_status', 'cancellation_status', 'delivery_status', 'sort',
))
PANELS = frozenset(('invoiceSummaryPanel', 'invoiceFiltersPanel', 'invoiceCardsPanel'))


def _values(value, sublist):
    from .operations_services import view_family, QUEUE_SETS
    if not isinstance(value, dict) or set(value) - {'filters', 'page', 'per_page', 'queue', 'full', 'open_panels', 'version'}:
        raise ValueError('Invalid invoice view preferences.')
    filters = value.get('filters', {})
    if not isinstance(filters, dict) or set(filters) - FILTERS:
        raise ValueError('Choose valid invoice filters.')
    if any(not isinstance(v, str) or len(v) > 500 for v in filters.values()):
        raise ValueError('Invoice filter values must be text of at most 500 characters.')
    page, per_page = value.get('page', 1), value.get('per_page', 10)
    if type(page) is not int or not 1 <= page <= 2147483647:
        raise ValueError('Choose a valid invoice page.')
    if type(per_page) is not int or not 1 <= per_page <= 500:
        raise ValueError('Page size must be between 1 and 500 invoices.')
    family = view_family(sublist)
    queue = value.get('queue', 'all')
    # Preserve the rest of an older saved view when its former cancelled queue
    # has moved into the dedicated internal view. This does not write settings.
    if queue=='cancelled':queue='all'
    if queue not in QUEUE_SETS[family]:
        raise ValueError('Choose a valid invoice summary filter.')
    full = value.get('full', False)
    if type(full) is not bool:
        raise ValueError('Invalid invoice display mode.')
    panels = value.get('open_panels', [])
    if not isinstance(panels, list) or len(panels) > 3 or any(not isinstance(p, str) or p not in PANELS for p in panels):
        raise ValueError('Invalid invoice tool panel preferences.')
    return dict(filters={k: v for k, v in filters.items() if v}, page=page, per_page=per_page,
                queue=queue, full=full, open_panels=list(dict.fromkeys(panels)))


def configuration(user, sublist, payload=None):
    from .operations_services import normalize_sublist, require_permission
    require_permission(user, 'view')
    sublist = normalize_sublist(sublist)
    identity = 'invoices.' + sublist
    if payload is not None:
        value = _values(payload, sublist)
        stored = save(user, 'invoice_views', identity, value, payload.get('version'))
    else:
        stored = read(user, 'invoice_views', identity)
        try:
            value = _values({k: v for k, v in stored.items() if k != 'schema_version'}, sublist)
        except (ValueError, TypeError):
            value = _values({}, sublist)
    version = stored.get('version', 0)
    return dict(value, version=version if type(version) is int and version >= 0 else 0)

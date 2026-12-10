"""Per-view invoice presentation settings in the existing user preference owner.

Selections and business data are never stored here. Existing card and table
profiles keep their own identities and version guards.
"""
from SIERRA_HEALTHCARE.app.core.presentation_preferences import PreferenceConflict, preference_key, read, save


FILTERS = frozenset((
    'q', 'operation_type', 'po_number', 'area', 'facility', 'date_from', 'date_to',
    'cancelled_from', 'cancelled_to', 'cancelled_by',
    'gr_status', 'workflow_status', 'payment_status', 'cancellation_status', 'delivery_status', 'sort',
))
PANELS = frozenset(('invoiceSummaryPanel', 'invoiceFiltersPanel', 'invoiceCardsPanel'))


def _semantic(value):
    """Compare effective settings without changing their saved representation."""
    result = dict(value)
    filters = dict(result.get('filters') or {})
    filters.setdefault('sort', 'newest')
    result['filters'] = filters
    result['open_panels'] = frozenset(result.get('open_panels') or ())
    return result


def _save_changed(user, identity, sublist, value, expected_version):
    """An identical retry is a read; real changes retain the existing writer.

    Use the same User-before-layout lock order as all preference writers. A
    concurrent change must still return the ordinary version conflict, even
    when the submitted settings happen to equal an older client snapshot.
    """
    from sqlalchemy import select
    from SIERRA_HEALTHCARE.app.extensions import db
    from SIERRA_HEALTHCARE.app.core.models import User
    from SIERRA_HEALTHCARE.app.modules.home.models import UserDashboardLayout
    if type(expected_version) is not int or expected_version < 0:
        raise ValueError('A valid preference version is required. Reload this page.')
    db.session.execute(select(User.id).where(User.id == user.id).with_for_update())
    owner = db.session.execute(select(UserDashboardLayout).where(
        UserDashboardLayout.user_id == user.id).with_for_update().execution_options(populate_existing=True)).scalar_one_or_none()
    previous = ((owner.ui_preferences or {}).get(preference_key('invoice_views', identity)) or {}) if owner else {}
    if int(previous.get('version', 0)) != expected_version:
        raise PreferenceConflict('These preferences changed in another tab or device. Reload to use the latest settings.')
    try:
        prior_value = _values({key: item for key, item in previous.items() if key != 'schema_version'}, sublist)
    except (ValueError, TypeError):
        prior_value = _values({}, sublist)
    if _semantic(prior_value) == _semantic(value):
        return previous
    return save(user, 'invoice_views', identity, value, expected_version)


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
        stored = _save_changed(user, identity, sublist, value, payload.get('version'))
    else:
        stored = read(user, 'invoice_views', identity)
        try:
            value = _values({k: v for k, v in stored.items() if k != 'schema_version'}, sublist)
        except (ValueError, TypeError):
            value = _values({}, sublist)
    version = stored.get('version', 0)
    return dict(value, version=version if type(version) is int and version >= 0 else 0)

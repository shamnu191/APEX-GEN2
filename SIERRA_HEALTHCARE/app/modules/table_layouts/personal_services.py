"""Central, user-scoped presentation preferences with optimistic concurrency.

No business rows or private preview data are read. The only queries beyond
authorization are bounded preference queries; ordinary tables keep their own
existing PostgreSQL data source, export rules and transaction services.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib
import logging

from flask import g, has_request_context

from sqlalchemy import select, text
from sqlalchemy.orm import selectinload

from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.security import module_permissions
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.core.workspaces import current_workspace, workspace_entitled
from SIERRA_HEALTHCARE.app.extensions import db

from .models import TableLayout, UserTableLayout, UserTableLayoutColumn
from .personal_policy import SCHEMA_VERSION, COLUMN_FIELDS, expected_version, validate_personal_configuration, validated_formatting
from .policy import DefinitionUnavailable, LayoutConflict, LayoutError
from .registry import TABLE_REGISTRY, _normalize, display_metadata
from .sales_preview_preferences import needs_reconciliation, reconcile_columns, saved_formatting
from .services import can_read, serialize as serialize_global
from .workspace_scope import SHARED_TABLE_KEYS, table_workspace_keys
from .invoice_preferences import INVOICE_TABLE_KEYS, invoice_view_options, table_invoice_view, scoped_storage_key, validated_invoice_view

DEFAULT_APPEARANCE = {'borders': None, 'density': None, 'wrap_text': None}
_LOG = logging.getLogger(__name__)
_METADATA_ERRORS = (ValueError, TypeError, KeyError, AttributeError, ImportError)


def _definition_issue(table_key, raw):
    """Keep per-request, authorized diagnostics separate from private tracebacks."""
    label = raw.get('label') if isinstance(raw.get('label'), str) else table_key
    module = raw.get('module') if isinstance(raw.get('module'), str) else ''
    issue = {'table_key': table_key, 'label': label or table_key, 'module': module,
             'reason': 'The current column or preview definition could not be loaded. Other tables remain available.'}
    if has_request_context():
        issues = getattr(g, 'table_layout_definition_issues', None)
        if issues is None:
            issues = []
            g.table_layout_definition_issues = issues
        if any(value['table_key'] == table_key for value in issues):
            return
        issues.append(issue)
    _LOG.warning('Current table definition could not be projected: %s', table_key, exc_info=True)


def personal_storage_key(table_key, workspace=None, invoice_view=None):
    """Code-owned workspace/table identity; no client-chosen owner or prefix.

    Owned tables already have one canonical workspace. Existing Healthcare
    identities remain unchanged. Shared Life preferences use an explicit scope
    so changing Tasks there cannot alter the same user's Healthcare design.
    """
    workspace = workspace or current_workspace()
    if workspace == 'healthcare' and table_key in INVOICE_TABLE_KEYS:
        return scoped_storage_key(table_key, invoice_view)
    shared = table_key in SHARED_TABLE_KEYS or len(table_workspace_keys(table_key)) > 1
    return 'life:' + table_key if workspace == 'life' and shared else table_key


def _restricted_financial_scope(user):
    """Resolve Sales scope once per request, including a supervisor's team.

    This cache never survives the authenticated request. Permission changes on
    the next request are resolved from the canonical PostgreSQL relationships.
    """
    cache_key = f'personal_layout_financial_scope_{int(user.id)}'
    if has_request_context() and hasattr(g, cache_key):
        return getattr(g, cache_key)
    from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import scope_for_user
    restricted = bool(scope_for_user(user).restricted)
    if has_request_context():
        setattr(g, cache_key, restricted)
    return restricted


def require_active_user(user):
    if not (getattr(user, 'is_authenticated', False) and getattr(user, 'is_active', False)
            and getattr(user, 'access_status', 'ACTIVE') == 'ACTIVE'):
        raise PermissionError('An active ERP account is required.')
    if not workspace_entitled(user, current_workspace()):
        raise PermissionError('This workspace is not available to your account.')


def permitted_definition(table_key, user):
    from apex_runtime.submodule_access import table_source_endpoint, endpoint_context
    endpoint = table_source_endpoint(table_key, user, current_workspace())
    if endpoint:
        with endpoint_context(current_workspace(), endpoint):
            return _permitted_definition(table_key, user)
    return _permitted_definition(table_key, user)


def _permitted_definition(table_key, user):
    require_active_user(user)
    raw = TABLE_REGISTRY.get(table_key)
    if raw is None:
        raise LayoutError('Unknown table identity.')
    if not can_read(user, raw):
        raise PermissionError('You do not have access to this ERP table.')
    try:
        return _project_definition(table_key, user, raw)
    except _METADATA_ERRORS as exc:
        # Authentication, entitlement and table authorization occur above.
        # SQLAlchemy/database exceptions are deliberately not caught here.
        _definition_issue(table_key, raw)
        raise DefinitionUnavailable('This table definition is temporarily unavailable. Retry after its configuration is corrected.') from exc


def _project_definition(table_key, user, raw):
    definition = display_metadata(deepcopy(raw))
    # Source filenames are build metadata, not part of a user's profile API.
    definition.pop('source', None)
    if definition.get('render_context'):
        from .preview_context import public_context
        definition['render_context'] = public_context(definition['render_context'])
    definition['schema_version'] = SCHEMA_VERSION
    definition['workspace'] = current_workspace()
    if current_workspace() == 'healthcare' and table_key in INVOICE_TABLE_KEYS:
        definition['invoice_views'] = invoice_view_options()
    if (table_key.startswith(('operations.order_tracking', 'invoices.'))
            or table_key in {'operations.doe_history', 'operations.doe_entries', 'operations.order_entry_lines'}):
        restricted = _restricted_financial_scope(user)
    else:
        restricted = False
    hidden = set()
    if table_key.startswith('operations.order_tracking') and restricted:
        from SIERRA_HEALTHCARE.app.modules.operations.routes import SALES_HIDDEN_OPERATION_KEYS
        hidden.update(SALES_HIDDEN_OPERATION_KEYS)
        hidden.update({'unit_price_w_o_vat', 'vat', 'calculated_unit_price_w_vat', 'price_w_o_vat'})
    if table_key.startswith('invoices.') and restricted:
        # The same monetary boundary as Invoice UI/serializers. Validation Issue
        # 'value' means submitted text, but conservatively omit that metadata too.
        hidden.update({'value', 'unit_price', 'line_value','pre_cancellation_value','issued_value','vat_rate'})
    if table_key in {'operations.doe_history', 'operations.doe_entries'} and restricted:
        # Match the owning DOE workflow's explicit financial capability.
        if not (module_permissions(user, 'sales_doe_post').edit
                or module_permissions(user, 'sales_doe_reverse').edit):
            hidden.update({'unit_price_difference', 'doe_value', 'value'})
    if table_key == 'operations.approval_lines' and not user.is_admin:
        hidden.update({'unit_price_w_o_vat', 'vat'})
    if table_key == 'operations.order_entry_lines' and restricted:
        hidden.update({'price_w_o_vat', 'vat', 'historical_opening', 'price_w_vat'})
    if table_key == 'operations.order_tracking' and not module_permissions(user, 'operations_order_tracking').edit:
        hidden.add('edit_line')
    if table_key in ('factory.order_lines', 'factory.confirmed_lines'):
        permission = 'factory_confirmed_orders' if table_key.endswith('confirmed_lines') else 'factory_order_requests'
        if not module_permissions(user, permission).edit:
            hidden.add('select')
    if table_key == 'factory.dispatch' and not module_permissions(user, 'factory_confirmed_orders').edit:
        hidden.add('dispatch_qty')
    if table_key == 'procurement.ready_lines' and not (module_permissions(user, 'procurement_ready_release').edit
            and module_permissions(user, 'procurement_open_orders').edit):
        hidden.update({'select', 'quantity'})
    if table_key == 'warehouse.local_factory_lines' and not module_permissions(user, 'warehouse_receipt').edit:
        hidden.update({'dispatch', 'batch', 'mfg', 'exp', 'good_qty', 'damage', 'allocation', 'action'})
    definition['columns'] = [column for column in definition['columns'] if column['key'] not in hidden]

    # Pull current typed column metadata, including future additions, from the
    # actual operational components. Never infer permissions from browser input.
    if table_key == 'operations.order_tracking':
        from SIERRA_HEALTHCARE.app.modules.operations.columns import TABLE_COLUMNS, EDIT_LINE_COLUMN
        from SIERRA_HEALTHCARE.app.modules.operations.routes import SALES_DEFAULT_OPERATION_KEYS
        previous = {column['key']: column for column in definition['columns']}
        current = []
        typed_columns = list(TABLE_COLUMNS)
        if module_permissions(user, 'operations_order_tracking').edit:
            typed_columns.append(EDIT_LINE_COLUMN)
        for typed in typed_columns:
            if typed.key in hidden:
                continue
            column = previous.get(typed.key, {'key': typed.key})
            column.update(label=typed.label, min_width=max(72, int(column.get('min_width', 72))),
                          default_width=typed.width_px, default_alignment=typed.alignment,
                          default_visible=bool(typed.always_visible or typed.default_visible),
                          required=bool(typed.always_visible or typed.key == 'edit_line'),
                          fixed_position=bool(typed.key == 'edit_line'), wrap_allowed=bool(typed.long_text))
            if restricted:
                column['default_visible'] = bool(typed.always_visible or typed.key in SALES_DEFAULT_OPERATION_KEYS or typed.key == 'edit_line')
            current.append(column)
        definition['columns'] = current
    elif table_key == 'operations.booked_qty.opsbookingtable':
        from SIERRA_HEALTHCARE.app.modules.operations.booking_columns import BOOKING_TABLE_COLUMNS
        previous = {column['key']: column for column in definition['columns']}
        current = []
        for typed in BOOKING_TABLE_COLUMNS:
            column = previous.get(typed.key, {'key': typed.key})
            column.update(label=typed.label, min_width=max(72, int(column.get('min_width', 72))),
                          default_width=typed.width_px, default_visible=bool(typed.default_visible),
                          required=bool(typed.always_visible), fixed_position=bool(typed.always_visible),
                          wrap_allowed=typed.key in {'product_name', 'remarks'},
                          default_alignment='right' if typed.numeric else 'left')
            current.append(column)
        definition['columns'] = current
    # Current component metadata may protect any future column using the same
    # canonical capability checks as the owning workflow. No client-supplied
    # declaration can relax these restrictions.
    def column_allowed(column):
        if column.get('permissions') and not any(module_permissions(user, key).view for key in column['permissions']):
            return False
        if column.get('access_rules') and not any(getattr(module_permissions(user, key), capability, False)
                                                  for key, capability in column['access_rules']):
            return False
        return True
    definition['columns'] = [column for column in definition['columns'] if column_allowed(column)]
    definition['restricted_columns'] = [column['key'] for column in raw['columns']
                                        if column['key'] not in {c['key'] for c in definition['columns']}]
    definition['filter_row'] = table_key in {'operations.order_tracking','invoices.invoice_list','operations.booked_qty.opsbookingtable'}
    for index, column in enumerate(definition['columns']):
        column['position'] = index
        column.setdefault('required', False)
        column.setdefault('fixed_position', False)
        column.setdefault('default_visible', True)
        column.setdefault('wrap_allowed', False)
        column.setdefault('default_alignment', None)
        column['sticky_right'] = column['key'] in {'action','actions','edit_line'}
    # Dynamic providers and permission-specific projections run after source
    # compilation. Validate their result before exposing it to the renderer.
    if definition['columns']:
        definition = _normalize(definition, raw.get('source', ''))
        definition.pop('source', None)
    return definition


def personal_catalog(user):
    require_active_user(user)
    if not TABLE_REGISTRY and TABLE_REGISTRY.issues:
        raise LayoutError('Current table definitions could not be loaded. Contact an administrator and retry.')
    catalog = []
    for key, value in TABLE_REGISTRY.items():
        if not can_read(user, value):
            continue
        try:
            definition = permitted_definition(key, user)
        except DefinitionUnavailable:
            continue
        if definition['columns']:
            catalog.append(definition)
    if not catalog and catalog_status()['issues']:
        raise LayoutError('Current table definitions could not be loaded. Contact an administrator and retry.')
    return sorted(catalog, key=lambda value: (value['module'].casefold(), value['label'].casefold(), value['key']))


def catalog_status():
    issues = deepcopy(getattr(g, 'table_layout_definition_issues', [])) if has_request_context() else []
    # A compiler failure may not have verifiable authorization metadata. Its
    # identity/source is logged server-side, never disclosed through this API.
    unavailable = len(issues) + len(TABLE_REGISTRY.issues)
    return {'complete': not unavailable, 'unavailable_count': unavailable, 'issues': issues,
            'message': (f'{unavailable} table definition' + ('s need' if unavailable != 1 else ' needs') +
                        ' administrator attention. Available tables can still be customized.') if unavailable else ''}


def serialize_personal(row, table_key, definition=None):
    permitted = {column['key'] for column in definition['columns']} if definition else None
    columns = {}
    if row is not None:
        for column in row.columns:
            if permitted is not None and column.column_key not in permitted:
                continue
            values = {field: getattr(column, field) for field in COLUMN_FIELDS if field != 'formatting'}
            formatting = validated_formatting(column.formatting, column=True, strict=False)
            if formatting:
                values['formatting'] = formatting
            # Null is inheritance; sparse output allows the renderer to preserve
            # existing page-specific defaults when a setting was never touched.
            values = {key: value for key, value in values.items() if value is not None}
            if values:
                columns[column.column_key] = values
    columns = reconcile_columns(row, table_key, definition, columns)
    appearance = {field: getattr(row, field) if row is not None else None for field in DEFAULT_APPEARANCE}
    formatting = validated_formatting(row.formatting if row is not None else None, strict=False)
    if formatting:
        appearance['formatting'] = formatting
    return {'table_key': table_key, 'version': int(row.version) if row is not None else 0,
            'workspace': current_workspace(),
            'schema_version': SCHEMA_VERSION, 'columns': columns, 'appearance': appearance,
            'has_personal': bool(columns or any(value is not None for value in appearance.values())),
            'updated_at': row.updated_at.isoformat() if row is not None and row.updated_at else None}


def effective_layout(definition, global_layout, personal):
    global_columns = (global_layout or {}).get('columns', {})
    personal_columns = deepcopy(personal['columns'])
    columns = {}
    for definition_column in definition['columns']:
        key = definition_column['key']
        spec = {'width': None, 'body_alignment': None, 'header_alignment': None,
                'visible': bool(definition_column.get('default_visible', True)),
                'position': definition_column['position']}
        for source in (global_columns.get(key, {}), personal_columns.get(key, {})):
            for field, value in source.items():
                if field in COLUMN_FIELDS and value is not None:
                    spec[field] = value
        # Preferences survive compatible updates, but retired references and new
        # control restrictions never override today's canonical table definition.
        if spec['width'] is not None:
            spec['width'] = max(int(definition_column.get('min_width', 48)), min(900, int(spec['width'])))
        if definition_column.get('required'):
            spec['visible'] = True
        if definition_column.get('fixed_position'):
            spec['position'] = definition_column['position']
        columns[key] = spec
    # Retain saved relative order for existing columns; new fields append before
    # fixed controls. Renumber to keep a contiguous order after retired columns.
    movable = [column for column in definition['columns'] if not column.get('fixed_position')]
    movable.sort(key=lambda column: (0 if column['key'] in personal_columns and 'position' in personal_columns[column['key']] else 1,
                                    columns[column['key']]['position'], column['position']))
    iterator = iter(movable)
    for position, column in enumerate(definition['columns']):
        target = column if column.get('fixed_position') else next(iterator)
        columns[target['key']]['position'] = position
    return {**personal, 'columns': columns, 'personal_columns': personal_columns,
            'registry_revision': definition.get('registry_revision'),
            'global_version': int((global_layout or {}).get('version', 0))}


def read_personal_layouts(keys, user, invoice_view=None):
    require_active_user(user)
    invoice_view = validated_invoice_view(invoice_view)
    definitions, denied, unavailable = {}, [], []
    for key in dict.fromkeys(keys):
        if key not in TABLE_REGISTRY:
            continue
        if not can_read(user, TABLE_REGISTRY[key]):
            denied.append(key)
            continue
        try:
            definitions[key] = permitted_definition(key, user)
        except DefinitionUnavailable:
            unavailable.append(key)
    if not definitions:
        return {'layouts': {}, 'personal_layouts': {}, 'defaults': {}, 'definitions': {}, 'denied_keys': denied,
                'unavailable_keys': unavailable, 'catalog_status': catalog_status(),
                'schema_version': SCHEMA_VERSION, 'registry_revision': TABLE_REGISTRY.revision, 'can_edit': False}
    global_keys = set(definitions)
    global_keys.update(value.get('global_fallback') for value in definitions.values() if value.get('global_fallback'))
    global_rows = db.session.execute(select(TableLayout).options(selectinload(TableLayout.columns))
                                    .where(TableLayout.table_key.in_(global_keys))).scalars().all()
    global_by_key = {row.table_key: row for row in global_rows}
    storage_keys = {key: personal_storage_key(key, invoice_view=invoice_view) for key in definitions}
    shared_keys = {key: personal_storage_key(key) for key in definitions}
    personal_rows = db.session.execute(select(UserTableLayout).options(selectinload(UserTableLayout.columns))
        .where(UserTableLayout.user_id == int(user.id), UserTableLayout.table_key.in_(set(storage_keys.values()) | set(shared_keys.values())))).scalars().all()
    personal_by_key = {row.table_key: row for row in personal_rows}
    effective, own, defaults = {}, {}, {}
    for key, definition in definitions.items():
        global_row = global_by_key.get(key) or global_by_key.get(definition.get('global_fallback'))
        global_config = serialize_global(global_row, key)
        row = personal_by_key.get(storage_keys[key])
        scope = table_invoice_view(key, invoice_view)
        shared_row = personal_by_key.get(shared_keys[key])
        own[key] = serialize_personal(row if row is not None or not scope else shared_row, key, definition)
        if scope:
            # A first view-specific save gets its own identity/version while the
            # editor starts from the user's intact pre-existing shared design.
            own[key].update(invoice_view=scope, inherited_shared=row is None,
                            shared_version=int(shared_row.version) if shared_row is not None else 0)
            if row is None:
                own[key]['version'] = 0
        defaults[key] = effective_layout(definition, global_config, serialize_personal(None, key, definition))
        effective[key] = effective_layout(definition, global_config, own[key])
    return {'layouts': effective, 'personal_layouts': own, 'defaults': defaults, 'definitions': definitions,
            'denied_keys': denied, 'unavailable_keys': unavailable, 'catalog_status': catalog_status(),
            'schema_version': SCHEMA_VERSION, 'registry_revision': TABLE_REGISTRY.revision, 'can_edit': False}


def save_personal_layout(table_key, payload, actor, *, reset=False, invoice_view=None):
    definition = permitted_definition(table_key, actor)
    scope = table_invoice_view(table_key, invoice_view)
    shared_expected = None
    if scope and isinstance(payload, dict):
        payload = dict(payload)
        shared_expected = payload.pop('shared_version', None)
        if shared_expected is not None and (type(shared_expected) is not int or not 0 <= shared_expected <= 2147483646):
            raise LayoutError('Reload the current shared invoice table design before saving.')
    if reset:
        expected, columns, appearance = expected_version(payload, reset=True), {}, dict(DEFAULT_APPEARANCE)
    else:
        expected, columns, appearance = validate_personal_configuration(definition, payload)
    storage_key = personal_storage_key(table_key, invoice_view=scope)
    shared_key = personal_storage_key(table_key)
    for locked_key in sorted({storage_key, shared_key}):
        lock_key = int.from_bytes(hashlib.sha256(f'apex.personal-table:{int(actor.id)}:{locked_key}'.encode()).digest()[:8], 'big', signed=True)
        db.session.execute(text('SELECT pg_advisory_xact_lock(:key)'), {'key': lock_key})
    row = db.session.execute(select(UserTableLayout).options(selectinload(UserTableLayout.columns))
        .where(UserTableLayout.user_id == int(actor.id), UserTableLayout.table_key == storage_key)
        .with_for_update(of=UserTableLayout).execution_options(populate_existing=True)).scalar_one_or_none()
    shared_row = None
    if scope and row is None:
        shared_row = db.session.execute(select(UserTableLayout).options(selectinload(UserTableLayout.columns))
            .where(UserTableLayout.user_id == int(actor.id), UserTableLayout.table_key == shared_key)
            .with_for_update(of=UserTableLayout).execution_options(populate_existing=True)).scalar_one_or_none()
        shared_version = int(shared_row.version) if shared_row is not None else 0
        if type(shared_expected) is not int or shared_expected != shared_version:
            raise LayoutConflict('The shared invoice table design changed or was not loaded. Reload before saving this view.')
    before = serialize_personal(row if row is not None or not scope else shared_row, table_key, definition)
    if scope and row is None:
        before['version'] = 0
    if before['version'] != expected:
        raise LayoutConflict('Your personal layout changed in another tab or device. Reload before saving; this preview has not been saved.')
    if not reset:
        # Older compatible clients do not know the additive formatting field.
        # Omission preserves it; the new designer sends {} for an intentional
        # clear. Retired/unauthorized columns still cannot be returned or saved.
        if 'formatting' not in payload.get('appearance', {}) and before['appearance'].get('formatting'):
            appearance['formatting'] = deepcopy(before['appearance']['formatting'])
        for key, values in payload.get('columns', {}).items():
            previous = before['columns'].get(key, {}).get('formatting')
            if 'formatting' not in values and previous:
                columns.setdefault(key, {field: None for field in COLUMN_FIELDS if field != 'formatting'})['formatting'] = deepcopy(previous)
    comparable = {key: {field: value for field, value in values.items() if value is not None} for key, values in columns.items()}
    # A reset removes every saved override, including retired or now-restricted
    # columns omitted from the permission-filtered response. Otherwise those
    # hidden preferences could reappear after a later permission/schema change.
    reset_has_saved_columns = reset and row is not None and bool(row.columns or row.formatting)
    if (not (scope and row is None) and before['columns'] == comparable and before['appearance'] == appearance and not reset_has_saved_columns
            and not (not reset and needs_reconciliation(row, table_key))):
        return read_personal_layouts([table_key], actor, invoice_view=scope)
    fork_shared_hidden_columns = bool(scope and row is None and shared_row is not None and not reset)
    if row is None:
        row = UserTableLayout(user_id=int(actor.id), table_key=storage_key, version=1)
        db.session.add(row)
        db.session.flush()
    else:
        row.version += 1
    for field, value in appearance.items():
        setattr(row, field, value)
    row.formatting = saved_formatting(table_key, appearance.get('formatting'), reset=reset)
    row.updated_at = utcnow()
    existing = {column.column_key: column for column in row.columns}
    current_keys = {column['key'] for column in TABLE_REGISTRY[table_key]['columns']}
    permitted_keys = {column['key'] for column in definition['columns']}
    if fork_shared_hidden_columns:
        # A temporarily restricted financial column remains hidden, but its
        # existing saved presentation must survive a view-specific first save.
        # Never accept such settings from the client or expose them in responses.
        for column in shared_row.columns:
            if column.column_key in current_keys and column.column_key not in permitted_keys:
                row.columns.append(UserTableLayoutColumn(column_key=column.column_key,
                    **{field: deepcopy(getattr(column, field)) for field in COLUMN_FIELDS}))
    for key, column in list(existing.items()):
        if key not in columns and (reset or key in permitted_keys or key not in current_keys):
            row.columns.remove(column)
    for key, values in columns.items():
        child = existing.get(key)
        if child is None:
            child = UserTableLayoutColumn(column_key=key, **values)
            row.columns.append(child)
        else:
            for field, value in values.items():
                setattr(child, field, value)
            child.formatting = values.get('formatting')
            child.updated_at = utcnow()
    db.session.flush()
    after = serialize_personal(row, table_key, definition)
    add_audit_event(module='table_layouts', action='PERSONAL_TABLE_LAYOUT_RESET' if reset else 'PERSONAL_TABLE_LAYOUT_SAVED',
        entity_type='UserTableLayout', entity_id=row.id, reference=str(row.id), actor_id=int(actor.id),
        summary=f"Personal table appearance updated for {definition['module']} — {definition['label']}.",
        metadata={'table_key': table_key, 'workspace': current_workspace(), 'invoice_view': scope,
                  'storage_key': storage_key, 'before': before, 'after': after})
    # Caller commits the preferences and audit together. No movement is emitted.
    return read_personal_layouts([table_key], actor, invoice_view=scope)

"""Presentation scope for the three canonical invoice tables, without table copies."""
from SIERRA_HEALTHCARE.app.core.workspaces import current_workspace
from .policy import LayoutError

INVOICE_TABLE_KEYS = frozenset({
    'invoices.invoice_list', 'invoices.operations_items', 'invoices.cancellation_lines',
    'invoices.cancelled_register', 'invoices.cancelled_items', 'invoices.cancelled_revised_items',
})


def invoice_view_options():
    from SIERRA_HEALTHCARE.app.modules.invoices.operations_services import OPERATIONS
    return [{'id': '', 'label': 'Shared settings'}, {'id': 'all', 'label': 'All Invoices'},
            *[{'id': key, 'label': label} for key, label, _family in OPERATIONS],
            {'id':'cancelled','label':'Cancelled Invoices'}]


def validated_invoice_view(value):
    if value is None or value == '':
        return None
    if (not isinstance(value, str) or current_workspace() != 'healthcare'
            or value not in {row['id'] for row in invoice_view_options() if row['id']}):
        raise LayoutError('Choose a valid Invoicing view for this table design.')
    return value


def table_invoice_view(table_key, value):
    value = validated_invoice_view(value)
    return value if table_key in INVOICE_TABLE_KEYS else None


def scoped_storage_key(table_key, value):
    scope = table_invoice_view(table_key, value)
    return f'invoice_view:{scope}:{table_key}' if scope else table_key

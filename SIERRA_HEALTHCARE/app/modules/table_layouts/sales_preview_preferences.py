"""Reconcile compatible Sales PO preview column changes without a schema change.

Reads project the corrected order while leaving saved IDs and settings intact.
The next explicit save records a server-owned revision in the existing JSON
preference, so subsequent user column ordering is not repeatedly corrected.
"""
from SIERRA_HEALTHCARE.app.core.workspaces import current_workspace


TABLE_KEY = 'operations.po_side_items'
QUANTITY_ORDER = ('ordered', 'invoiced', 'requested', 'on_hold', 'booked', 'remaining')
_REVISION_KEY = '_sales_po_quantity_order'
_REVISION = 1
_LINE_REVISION_KEY = '_sales_po_line_column'
_LINE_REVISION = 2


def needs_reconciliation(row, table_key):
    if row is None or table_key != TABLE_KEY or current_workspace() != 'healthcare':
        return False
    formatting = row.formatting if isinstance(row.formatting, dict) else {}
    return (formatting.get(_REVISION_KEY) != _REVISION
            or formatting.get(_LINE_REVISION_KEY) != _LINE_REVISION)


def reconcile_columns(row, table_key, definition, columns):
    if not definition or not needs_reconciliation(row, table_key):
        return columns
    # Width/format-only preferences already inherit the new source order.
    if not any('position' in values for values in columns.values()):
        return columns
    definitions = definition['columns']
    movable = [column for column in definitions if not column.get('fixed_position')]
    movable.sort(key=lambda column: (
        0 if 'position' in columns.get(column['key'], {}) else 1,
        columns.get(column['key'], {}).get('position', column['position']),
        column['position'],
    ))
    iterator = iter(movable)
    order = [(column if column.get('fixed_position') else next(iterator))['key'] for column in definitions]
    formatting = row.formatting if isinstance(row.formatting, dict) else {}
    if formatting.get(_REVISION_KEY) != _REVISION:
        quantity_slots = [position for position, key in enumerate(order) if key in QUANTITY_ORDER]
        quantities = [key for key in QUANTITY_ORDER if key in order]
        for position, key in zip(quantity_slots, quantities):
            order[position] = key
    # Replace the old PO Type slot in existing layouts without discarding
    # personal ordering. After the next save the user's own positions apply.
    if formatting.get(_LINE_REVISION_KEY) != _LINE_REVISION and 'schedule_date' in order and 'item' in order:
        order.remove('schedule_date')
        order.insert(order.index('item') + 1, 'schedule_date')
    # The new required PO Line occupies its own fixed slot before Item. Existing
    # item widths/formatting and all other relative positions survive the split;
    # a previously reconciled user's quantity order is never reset again.
    for position, key in enumerate(order):
        columns.setdefault(key, {})['position'] = position
    return columns


def saved_formatting(table_key, formatting, *, reset=False):
    if reset or table_key != TABLE_KEY or current_workspace() != 'healthcare':
        return formatting
    # validated_formatting omits this internal key from the public API. Clients
    # cannot submit or clear the revision independently of an authorized save.
    return {**(formatting or {}), _REVISION_KEY: _REVISION,
            _LINE_REVISION_KEY: _LINE_REVISION}

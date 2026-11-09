"""Pure reversal policy: explicit action families, never a generic row restorer."""
from __future__ import annotations
from dataclasses import dataclass, field
from datetime import date
import hashlib
import json
from uuid import UUID

HANDLER_VERSION = 1
SUPPORTED = {
    ('po_types', 'po_type_updated', 'po_type'): 'PO_TYPE_EDIT',
    ('procurement', 'purchase_order_planned_etd_updated', 'purchase_order'): 'ORDER_ETD_EDIT',
    ('warehouse_stock_holdings', 'create', 'WarehouseStockHolding'): 'UNUSED_HOLDING_CREATE',
}
LABELS = {'name': 'PO Type name', 'background_color': 'Row background color', 'is_active': 'Active',
          'planned_etd': 'Order-level Planned ETD'}
STATES = {
    'can_revert': 'Can Revert', 'blocked': 'Blocked by Later Activity',
    'already_reverted': 'Already Reverted', 'history_unavailable': 'History Unavailable',
    'correction_workflow': 'Requires Existing Correction Workflow', 'not_reversible': 'Not Reversible',
    'preview_required': 'Preview Required',
}
# Navigation targets only, never used to join business records.
CORRECTION_PATHS = {
    'inventory': ('inventory.list_inventory', 'Use Inventory correction or a new authorized relocation. No historical stock balance is restored by this tool.'),
    'transfer_out': ('transfer_out.list_transfers', 'Use the established Transfer Return/correction workflow and physical-return evidence. A posting reversal cannot claim that shipped goods have returned.'),
    'transfer_return': ('transfer_out.list_transfers', 'Use the existing Transfer Return review/correction workflow. Returning the same goods twice is prohibited.'),
    'warehouse_receipts': ('warehouse_receipts.list_receipts', 'Review Receipt/Inventory lineage, physical placement, reservations, damage and transfers in the existing receipt correction workflow.'),
    'shipments': ('shipments.upcoming_shipments', 'Use the existing Shipment correction controls. Received Inventory cannot be undone by moving a status backward.'),
    'procurement': ('procurement.purchase_orders', 'Use the existing PO/cancellation or Planned ETD correction workflow; downstream dispatch/receipt activity must be handled first.'),
    'operations': ('operations.order_tracking', 'Use the existing Booking/Hold/Invoice correction controls. Effective Remaining is recalculated by the canonical services, not restored from snapshots.'),
    'invoices': ('invoices.list_invoices', 'Use the established invoice cancellation/correction workflow. Invoice identity, payment evidence and fulfilled quantities must remain intact.'),
    'delivery_requests': ('delivery_requests.operations_requests', 'Use Delivery Request cancellation/correction with its canonical original/replacement commitments. No generic commitment reversal is enabled.'),
    'warehouse_stock_holdings': ('warehouse_stock_holdings.list_holdings', 'Use Holding View and its existing Release/Cancel/Transfer controls. Re-reserving a released quantity requires a new validated Holding; old reservations are never recreated blindly.'),
    'tasks': ('tasks.list_tasks', 'Use the existing Task edit/reassign/status workflow. Historical message and assignment effects do not have a reviewed reversal handler in this release.'),
    'po_types': ('po_types.list_types', 'Use PO Type editing or deactivation. Referenced master records are not deleted to imitate an earlier state.'),
    'items': ('items.list_items', 'Use Item Master editing with its current validation and audit. No generic Item snapshot restoration is enabled.'),
    'locations': ('locations.list_locations', 'Use Location Master/Layout Designer storage controls. Location references, stock and active commitments must remain valid.'),
    'warehouse_map': ('warehouse_map.warehouse_map', 'Use Layout Designer/Location Master controls. Restoring old layout snapshots could invalidate active storage and is not enabled.'),
}
# Actual audit module identifiers are not always the blueprint identifiers.
CORRECTION_PATHS.update({
    'warehouse_receipt': CORRECTION_PATHS['warehouse_receipts'],
    'INVOICES': CORRECTION_PATHS['invoices'],
    'suppliers': ('suppliers.list_suppliers','Use the existing Supplier edit workflow; contacts and downstream procurement history are preserved.'),
    'warehouses': ('warehouses.list_warehouses','Use Warehouse Master with current location and inventory safeguards.'),
    'item_types': ('item_types.list_item_types','Use Item Type Master editing; historical item relationships are not rewritten.'),
    'hospital_list': ('hospitals.list_hospitals','Use Hospital Master editing with its existing validation and audit.'),
    'hospital_codes': ('hospitals.list_codes','Use Hospital Codes correction/import review; no historical mapping is guessed.'),
    'damage_reports': ('damage_reports.list_reports','Review the recorded damage and its Receipt/Inventory evidence in the existing report workflow; this tool does not restore damaged stock.'),
    'shortage_reports': ('shortage_reports.list_reports','Review shortage and Receipt evidence in the existing workflow; missing goods are not created by reversal.'),
})
SECURITY_MODULES = frozenset({'auth', 'security', 'email_connections', 'notifications', 'admin', 'admin_users'})
READ_ONLY_ACTIONS = frozenset({'view','viewed','search','list','export','exported','download','downloaded',
    'item_exported','location_exported','warehouse_receipt_report_exported','operations_booking_exported',
    'transfer_out_exported','transfer_out_pdf_downloaded','damage_report_exported','shortage_report_exported'})

class ReversalError(ValueError):
    """Public-safe validation error (must never include a password or SQL URL)."""

class ReversalConflict(ReversalError):
    pass


def canonical_hash(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False, default=str).encode()).hexdigest()


def positive_id(value, label='Action') -> int:
    if isinstance(value, bool):
        raise ReversalError(f'{label} ID is invalid.')
    text = str(value)
    if not text.isascii() or not text.isdecimal() or not 0 < int(text) <= 9223372036854775807:
        raise ReversalError(f'{label} ID is invalid.')
    return int(text)


def request_key(value) -> str:
    try:
        parsed = UUID(str(value))
    except (ValueError, TypeError, AttributeError):
        raise ReversalError('Invalid confirmation identity. Generate a new preview.') from None
    return str(parsed)


def confirmation_reason(value, confirmed) -> str:
    if confirmed is not True:
        raise ReversalError('Explicitly confirm the displayed reversal operation.')
    if not isinstance(value, str) or not value.strip():
        raise ReversalError('A reversal reason is required.')
    result = value.strip()
    if len(result) > 1000:
        raise ReversalError('The reversal reason must be at most 1,000 characters.')
    return result


def event_handler(event):
    return SUPPORTED.get((event.module, event.action, event.entity_type))


def recorded_changes(event) -> dict:
    """Read allowlisted verified history only. Never infer missing old values."""
    data = event.event_metadata
    if not isinstance(data, dict):
        raise ReversalError('History unavailable for safe reversal: no structured change evidence.')
    kind = event_handler(event)
    if kind == 'PO_TYPE_EDIT':
        changes = data.get('changes')
        if not isinstance(changes, dict) or not changes or not set(changes) <= {'name', 'background_color', 'is_active'}:
            raise ReversalError('History unavailable for safe reversal: unsupported or missing PO Type fields.')
        from SIERRA_HEALTHCARE.app.modules.po_types.presentation import normalize_name, normalize_color
        for key, pair in changes.items():
            if not isinstance(pair, dict) or set(pair) != {'old', 'new'} or pair['old'] == pair['new']:
                raise ReversalError('History unavailable for safe reversal: incomplete before/after values.')
            for value in pair.values():
                if key == 'is_active' and not isinstance(value, bool):
                    raise ReversalError('History unavailable for safe reversal: invalid historical status.')
                if key == 'name' and (not isinstance(value, str) or normalize_name(value) != value):
                    raise ReversalError('History unavailable for safe reversal: invalid historical name.')
                if key == 'background_color' and (not isinstance(value, str) or normalize_color(value) != value):
                    raise ReversalError('History unavailable for safe reversal: invalid historical color.')
        return changes
    if kind == 'ORDER_ETD_EDIT':
        if not {'previous_planned_etd','planned_etd','purchase_order_id'} <= data.keys():
            raise ReversalError('History unavailable for safe reversal: missing Planned ETD evidence.')
        if positive_id(data['purchase_order_id'], 'Order') != positive_id(event.entity_id, 'Order'):
            raise ReversalError('History unavailable for safe reversal: order identity does not match.')
        values = (data['previous_planned_etd'], data['planned_etd'])
        for value in values:
            if value is not None:
                if not isinstance(value, str) or len(value) != 10 or date.fromisoformat(value).isoformat() != value:
                    raise ReversalError('History unavailable for safe reversal: invalid stored date.')
        if values[0] == values[1]:
            raise ReversalError('History unavailable for safe reversal: no recorded date change.')
        return {'planned_etd': {'old': values[0], 'new': values[1]}}
    return {}


def field_plan(changes: dict, current: dict) -> tuple[dict, list[dict]]:
    """Compare only explicitly recorded changed fields; keep all other fields."""
    proposed = dict(current)
    rows = []
    for key, pair in changes.items():
        if key not in current or current[key] != pair['new']:
            raise ReversalConflict(f'{LABELS.get(key, key)} no longer matches the recorded result. Refresh the history; no values were overwritten.')
        proposed[key] = pair['old']
        rows.append({'label': LABELS[key], 'before': pair['old'], 'after': pair['new'],
                     'current': current[key], 'proposed': pair['old']})
    return proposed, rows


@dataclass
class Assessment:
    state: str
    message: str
    handler: str | None = None
    changes: list[dict] = field(default_factory=list)
    dependencies: list[dict] = field(default_factory=list)
    effects: list[str] = field(default_factory=list)
    correction_endpoint: str | None = None
    guard: dict = field(default_factory=dict, repr=False)
    target: object = field(default=None, repr=False)
    proposed: dict = field(default_factory=dict, repr=False)

    def public(self):
        return {'state': self.state, 'state_label': STATES[self.state], 'message': self.message,
                'handler': self.handler, 'changes': self.changes, 'dependencies': self.dependencies,
                'effects': self.effects, 'correction_endpoint': self.correction_endpoint}


def unsupported(event):
    if str(getattr(event,'action','')).lower() in READ_ONLY_ACTIONS:
        return Assessment('not_reversible','Viewing, searching, downloading or exporting is not a reversible business mutation. Existing audit evidence remains intact.')
    if event.module in SECURITY_MODULES or event.module == 'admin_reversals':
        return Assessment('not_reversible', 'Security credentials, sessions, OAuth connections, sent messages and reversal audit records are never restored or replayed here.',
                          correction_endpoint='auth.my_profile')
    endpoint, reason = CORRECTION_PATHS.get(event.module, (None,
        'No reviewed business-specific reversal handler is registered for this action. Use its existing authorized correction workflow; historical values will not be invented.'))
    return Assessment('correction_workflow', reason, correction_endpoint=endpoint)

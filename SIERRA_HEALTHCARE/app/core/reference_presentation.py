"""Read-only Healthcare reference presentation. Never generate or persist IDs.

References are labels, not unique lookup keys after legacy-prefix formatting.
Callers retain canonical IDs and return every authorized search match. Do not
use these helpers in idempotency keys, signed snapshots, FK lookup or audits.
"""
from __future__ import annotations
import re
from sqlalchemy import String, and_, case, cast, exists, func, or_, select


def reference_text(value, *, record_type, origin=None):
    if value is None:
        return None
    value = str(value)
    old, new = ('INV-', 'INT-') if record_type == 'inventory' else (
        ('WHH-', 'OH-') if record_type == 'holding' and origin == 'operations' else ('', ''))
    return new + value[len(old):] if old and value.startswith(old) else value


def inventory_expression(column):
    return case((column.startswith('INV-'), 'INT-' + func.substr(column, 5)), else_=column)


def operations_origin_condition(holding):
    from SIERRA_HEALTHCARE.app.modules.operations_stock_holdings.models import OperationsStockHoldingOrigin as Origin
    from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.models import WarehouseHoldingAction as Action
    from SIERRA_HEALTHCARE.app.modules.inventory.models import StockActivity as Activity
    marker = exists(select(1).select_from(Origin).where(Origin.holding_id == holding.id).correlate(holding))
    # An exact, committed Operations reconciliation action + its movement is
    # authoritative historical workflow evidence if an origin marker is absent.
    # Creator role, prefix, free-text remarks and viewing module are not evidence.
    movement = exists(select(1).select_from(Activity).join(Action,
        Activity.activity_metadata['holding_action_id'].as_string() == cast(Action.id, String))
        .where(Action.holding_id == holding.id, Action.kind == 'RECONCILE',
            Activity.activity_metadata['holding_id'].as_string() == cast(holding.id, String),
            Activity.activity_metadata['movement_type'].as_string() == 'OPERATIONS_HOLDING_RECONCILE')
        .correlate(holding))
    return or_(marker, movement)


def holding_expression(holding):
    return case((and_(holding.holding_ref.startswith('WHH-'), operations_origin_condition(holding)),
                 'OH-' + func.substr(holding.holding_ref, 5)), else_=holding.holding_ref)


def holding_reference(holding):
    if not str(holding.holding_ref or "").startswith("WHH-"):
        return holding.holding_ref
    from sqlalchemy.orm import object_session
    from SIERRA_HEALTHCARE.app.extensions import db
    session = object_session(holding) or db.session
    with session.no_autoflush:
        evidence = session.scalar(select(operations_origin_condition(type(holding))).where(type(holding).id == holding.id)) if holding.id else False
    return reference_text(holding.holding_ref, record_type='holding', origin='operations' if evidence else None)


def reference_search(stored, displayed, pattern, *, record_type, escape=None):
    """Return ALL matches, including alias collisions; no first-match resolver."""
    old, new = ('INV-', 'INT-') if record_type == 'inventory' else ('WHH-', 'OH-')
    alias = re.sub(re.escape(old), new, pattern, flags=re.IGNORECASE)
    return or_(stored.ilike(pattern, escape=escape), displayed.ilike(pattern, escape=escape),
               displayed.ilike(alias, escape=escape))


def inventory_search(column, pattern, *, escape=None):
    return reference_search(column, inventory_expression(column), pattern, record_type='inventory', escape=escape)


def holding_search(holding, pattern, *, escape=None):
    return reference_search(holding.holding_ref, holding_expression(holding), pattern, record_type='holding', escape=escape)


def replace_reference(text, stored, visible):
    """Replace only a known record's complete label, never arbitrary INV text."""
    if text is None or not stored or stored == visible:
        return text
    return re.sub(r'(?<![\w-])' + re.escape(stored) + r'(?![\w-])', lambda _: visible, str(text))


def linked_records(record):
    """Resolve explicit typed event/notification/movement lineage, never text."""
    from SIERRA_HEALTHCARE.app.extensions import db
    from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt
    from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.models import WarehouseStockHolding
    from sqlalchemy.orm import object_session
    from sqlalchemy import inspect
    session = (object_session(record) if inspect(record, raiseerr=False) is not None else None) or db.session
    meta = getattr(record, 'event_metadata', None) or getattr(record, 'activity_metadata', None) or {}
    inventory_id = meta.get('inventory_receipt_id')
    holding_id = meta.get('holding_id')
    if getattr(record, 'entity_type', None) == 'inventory_receipt': inventory_id = record.entity_id
    if getattr(record, 'entity_type', None) in ('warehouse_stock_holding', 'WarehouseStockHolding'): holding_id = record.entity_id
    if getattr(record, 'source_type', None) == 'INVENTORY': inventory_id = record.source_id
    if hasattr(record, 'inventory_receipt_id'): inventory_id = record.inventory_receipt_id
    result = []
    with session.no_autoflush:
        for model, value, attr in ((InventoryReceipt, inventory_id, 'inventory_ref'), (WarehouseStockHolding, holding_id, 'holding_ref')):
            # Malformed historical metadata is not a lookup or permission grant.
            if isinstance(value, bool) or not str(value or '').isdigit() or not 0 < int(value) <= 9223372036854775807: continue
            entity = session.get(model, int(value))
            if entity is not None: result.append((getattr(entity, attr), entity.display_reference))
    return result


def linked_text(record, text):
    for stored, visible in linked_records(record):
        text = replace_reference(text, stored, visible)
    return text


def audit_reference_expression(event):
    from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.models import WarehouseStockHolding as Holding
    held = select(Holding.display_reference).where(Holding.id == event.entity_id, Holding.holding_ref == event.reference).correlate(event).scalar_subquery()
    return case((event.entity_type == 'inventory_receipt', inventory_expression(event.reference)),
        (event.entity_type.in_(('warehouse_stock_holding', 'WarehouseStockHolding')), func.coalesce(held, event.reference)),
        else_=event.reference)


def audit_summary_expression(event):
    visible = audit_reference_expression(event)
    # Only the canonical reference of a typed audit event is replaced. Unrelated
    # audit families (invoices included) retain their original content.
    return case((and_(event.reference.is_not(None), event.reference != '', visible != event.reference),
        func.replace(event.summary, event.reference, visible)), else_=event.summary)


def metadata_presentation(value, *, holding_id=None):
    """Copy typed reference fields for history JSON; original metadata is immutable."""
    if isinstance(value, list):
        return [metadata_presentation(row, holding_id=holding_id) for row in value]
    if not isinstance(value, dict):
        return value
    owner = value.get('holding_id', holding_id)
    result = {key: metadata_presentation(item, holding_id=owner) for key, item in value.items()}
    if isinstance(result.get('inventory_ref'), str):
        result['inventory_ref'] = reference_text(result['inventory_ref'], record_type='inventory')
    if isinstance(result.get('holding_ref'), str) and str(owner or '').isdigit() and 0 < int(owner) <= 9223372036854775807:
        from SIERRA_HEALTHCARE.app.extensions import db
        from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.models import WarehouseStockHolding
        with db.session.no_autoflush:
            holding = db.session.get(WarehouseStockHolding, int(owner))
            if holding is not None:
                result['holding_ref'] = replace_reference(result['holding_ref'], holding.holding_ref, holding.display_reference)
    return result

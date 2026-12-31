"""Reviewed, atomic expired customer returns using canonical Inventory services."""
import hashlib
import json
from flask import current_app
from itsdangerous import URLSafeTimedSerializer, BadSignature
from sqlalchemy import select
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.workflow_actions import authorize, begin_action
from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.references import next_serial_reference
from SIERRA_HEALTHCARE.app.modules.operations.models import SalesArea, OperationsOrder
from SIERRA_HEALTHCARE.app.modules.inventory.services import (
    normalize_expired_return_values, normalize_allocations, _get_item,
    create_expired_return_receipt_in_transaction, record_stock_activity,
)
from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceiptLocation
from .models import ExpiredReturn, ExpiredReturnLine
from ..items import flavours
from ...core.delivery_cost_access import item_cost_visibility_predicate


def _text(value, label, maximum, required=False):
    value = str(value or '').strip()
    if (required and not value) or len(value) > maximum or any(ord(c) < 32 and c not in '\n\r\t' for c in value):
        raise ValueError(f'{label} is required and must be at most {maximum} characters.' if required else f'{label} must be at most {maximum} characters without control characters.')
    return value


def normalize(payload, user=None, lock=False):
    try:
        area_id = int(str(payload.get('area_id') or ''))
    except ValueError:
        raise ValueError('Select an Area from Area Master.') from None
    area = db.session.get(SalesArea, area_id)
    if area is None:
        raise ValueError('Select an Area from Area Master.')
    customer = _text(payload.get('customer_name'), 'Customer Name', 200, True)
    po = _text(payload.get('po_number'), 'PO Number', 120)
    order_ids = list(db.session.scalars(select(OperationsOrder.id).where(OperationsOrder.external_po_number == po).limit(2))) if po else []
    rows = payload.get('lines')
    if not isinstance(rows, list) or not 1 <= len(rows) <= 100:
        raise ValueError('Add between 1 and 100 item/batch lines.')
    lines = []
    if any(not isinstance(row,dict) or not str(row.get('item_id','')).isdigit() for row in rows):
        raise ValueError('Choose an item for every batch.')
    ids = {int(row['item_id']) for row in rows}
    if min(ids) < 1 or max(ids)>=2**63:
        raise ValueError('Invalid item choice.')
    I=flavours.Item
    stmt = select(I).where(I.id.in_(ids),I.is_active).order_by(I.id)
    if user is not None:
        stmt = stmt.where(item_cost_visibility_predicate(user))
    if lock:
        stmt = stmt.with_for_update(read=True).execution_options(populate_existing=True)
    items = {p.id:p for p in db.session.scalars(stmt)}
    options = flavours.choices_for(items,active_only=False)
    for raw in rows:
        item = items.get(int(raw['item_id']))
        if not item:
            raise ValueError('Select an active, accessible item for this batch.')
        child=flavours.resolve_choice(options.get(item.id,()),raw.get('flavour_id'))
        values = normalize_expired_return_values(**{key: raw.get(key) for key in ('batch', 'received_qty', 'mfg_date', 'exp_date')})
        allocs = raw.get('allocations')
        if not isinstance(allocs, list) or not 1 <= len(allocs) <= 100 or any(not isinstance(a, dict) for a in allocs):
            raise ValueError('Each batch needs between 1 and 100 physical location allocations.')
        normalized = normalize_allocations(allocs, received_qty=values['received_qty'])
        for allocation in normalized:
            loc = allocation.location
            if loc.location_kind in ('UNALLOCATED', 'WAREHOUSE_HOLDING') or not loc.warehouse or not loc.warehouse.is_active:
                raise ValueError('Choose an active Warehouse storage location. Pending Allocation and Holding Areas cannot receive expired returns.')
        lines.append({**values, 'mfg_date': values['mfg_date'].isoformat(), 'exp_date': values['exp_date'].isoformat(),
            'item_id': str(item.id), 'item_label': f'{flavours.stock_name(item,child)} · {flavours.stock_code(item,child)}',
            'flavour_id':str(child.id) if child else '',
            'allocations': [{'location_id': str(a.location.id), 'quantity': a.quantity,
                'warehouse': a.location.warehouse.warehouse_code, 'location': a.location.display_name} for a in normalized]})
    result = {'area_id': str(area.id), 'area': area.name, 'customer_name': customer, 'po_number': po,
        'operations_order_id': str(order_ids[0]) if len(order_ids) == 1 else None,
        'remarks': _text(payload.get('remarks'), 'Remarks', 2000), 'lines': lines}
    return (result,options) if lock else result


def _signer():
    return URLSafeTimedSerializer(current_app.config['SECRET_KEY'], salt='healthcare-expired-return-0222')


def _digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def preview(user, payload):
    authorize(user, 'inventory_expired_return')
    authorize(user, 'inventory_expired_return_create', True)
    data = normalize(payload,user)
    return {'review': data, 'review_token': _signer().dumps({'actor': str(user.id), 'digest': _digest(data)})}


def confirm(user, payload):
    authorize(user, 'inventory_expired_return')
    authorize(user, 'inventory_expired_return_create', True)
    authorize(user, 'inventory_expired_return_confirm', True)
    action, replay = begin_action(user, 'expired_return_receive', payload)
    if replay:
        return action.result
    if payload.get('confirmed') is not True:
        raise ValueError('Review all batches and physical allocations before confirmation.')
    try:
        signed = _signer().loads(str(payload.get('review_token') or ''), max_age=3600)
    except BadSignature:
        raise ValueError('This review expired or is invalid. Review the return again.') from None
    data,options = normalize(payload,user,lock=True)
    if signed != {'actor': str(user.id), 'digest': _digest(data)}:
        raise ValueError('The return or its master data changed. Review again before confirmation.')
    parent = ExpiredReturn(return_ref=next_serial_reference('EXR', pad=6), area_id=int(data['area_id']),
        customer_name=data['customer_name'], po_number=data['po_number'] or None,
        operations_order_id=int(data['operations_order_id']) if data['operations_order_id'] else None,
        remarks=data['remarks'] or None, received_by=user.id)
    db.session.add(parent); db.session.flush()
    receipt_ids = []
    for row in data['lines']:
        receipt, allocations = create_expired_return_receipt_in_transaction(actor_id=user.id,flavour_id=row["flavour_id"],_flavour_choices=options,
            **{key: row[key] for key in ('item_id', 'batch', 'received_qty', 'mfg_date', 'exp_date', 'allocations')})
        positions = {str(a.location_id): a.id for a in db.session.scalars(select(InventoryReceiptLocation).where(InventoryReceiptLocation.receipt_id == receipt.id))}
        original = [{**a, 'allocation_id': str(positions[a['location_id']])} for a in row['allocations']]
        db.session.add(ExpiredReturnLine(return_id=parent.id, inventory_receipt_id=receipt.id, original_allocations=original))
        receipt_ids.append(str(receipt.id))
        for allocation in allocations:
            record_stock_activity(receipt=receipt, activity_type='RECEIVED', reason='Expired customer return received',
                actor_id=user.id, old_quantity=0, new_quantity=allocation.quantity, quantity_in=allocation.quantity,
                to_location_id=allocation.location.id, metadata={'return_ref': parent.return_ref,
                    'expired_return_id': parent.id, 'source_type': 'EXPIRED_RETURN',
                    'inventory_allocation_id': positions[str(allocation.location.id)], 'quantity': allocation.quantity})
    db.session.flush()
    action.result = {'id': str(parent.id), 'return_ref': parent.return_ref, 'receipt_ids': receipt_ids}
    add_audit_event(module='inventory', action='expired_return_received', summary=f'Expired Return {parent.return_ref} received and fully allocated.',
        entity_type='expired_return', entity_id=parent.id, reference=parent.return_ref, actor_id=user.id,
        metadata={'before': None, 'after': data, 'inventory_receipt_ids': receipt_ids, 'action_id': action.id})
    return action.result

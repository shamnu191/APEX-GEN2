"""Verified Life shipment handovers inside existing Healthcare receiving.

Only the signed shipment exchange calls command handlers. All writes belong to
the current Healthcare transaction; there is no Life engine or session here.
"""
from __future__ import annotations

from . import flavours as receipt_flavours
from datetime import date
from hashlib import sha256
import json
import re
import unicodedata

from apex_runtime import receipt_splits
from sqlalchemy import and_, exists, func, or_, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import joinedload, selectinload

from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.models import User
from SIERRA_HEALTHCARE.app.core.references import next_serial_reference
from SIERRA_HEALTHCARE.app.core.security import module_permissions
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.independent.database import local_status
from SIERRA_HEALTHCARE.app.independent.models import IntercompanyMapping, IntercompanyOutbox
from SIERRA_HEALTHCARE.app.modules.item_types.models import ItemType
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.suppliers.models import Supplier
from SIERRA_HEALTHCARE.app.modules.warehouses.models import Warehouse
from .intercompany_models import (ReceivingUnit, ItemReceivingUnit, ShipmentItemMapping,
    ShipmentItemMappingRevision, IncomingShipment, IncomingShipmentLine,
    IncomingShipmentBatch, IncomingReceiptOperation, ReceiptBatchRevision)

MAX_ITEMS = 5000
MAX_LINES = 10000
ARRIVAL_MAPPING_ERROR = "Warehouse arrival cannot be confirmed because one or more shipment items are not correctly mapped to Sierra Healthcare Item Master. Resolve the listed items before continuing."


class IntercompanyReceivingError(ValueError):
    pass


def _id(value, label='record identity', *, optional=False):
    if optional and value in (None, ''):
        return None
    raw = str(value) if not isinstance(value, bool) else ''
    if not re.fullmatch(r'[1-9][0-9]{0,18}', raw) or int(raw) > 9223372036854775807:
        raise IntercompanyReceivingError(f'Invalid {label}.')
    return int(raw)


def _qty(value, label='quantity', *, zero=False):
    if zero and value in (None, ''):
        return 0
    raw = str(value) if not isinstance(value, bool) else ''
    if not re.fullmatch(r'[0-9]{1,19}', raw) or int(raw) > 9223372036854775807 or (not zero and int(raw) == 0):
        raise IntercompanyReceivingError(f'Invalid {label}; enter a whole quantity within the supported range.')
    return int(raw)


def _clean(value):
    return ' '.join(unicodedata.normalize('NFC', str(value or '')).split())


def _digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()).hexdigest()


def _date(value, label, *, optional=False):
    if optional and value in (None, ''):
        return None
    try:
        return value if type(value) is date else date.fromisoformat(str(value))
    except (ValueError, TypeError):
        raise IntercompanyReceivingError(f'Enter a valid {label}.') from None


def _reason(value):
    value = _clean(value)
    if not value or len(value) > 2000:
        raise IntercompanyReceivingError('A descriptive confirmation or correction reason is required (maximum 2,000 characters).')
    return value


def _actor(actor_id, *, permission=None, edit=False):
    actor = db.session.get(User, _id(actor_id, 'Healthcare login identity'))
    if actor is None or not actor.is_active or actor.access_status != 'ACTIVE':
        raise PermissionError('The Healthcare login identity is unavailable or inactive.')
    if permission and not getattr(module_permissions(actor, permission), 'edit' if edit else 'view'):
        raise PermissionError(f'Sierra Healthcare {"Item Master" if permission == "items" else "Warehouse Receipt" if permission == "warehouse_receipt" else "Supplier Master"} {"Edit" if edit else "View"} permission is required.')
    return actor


def _unit(value):
    if not isinstance(value, dict):
        return None
    if value.get('is_active') is False:
        return None
    kind = str(value.get('kind') or '').upper()
    name = _clean(value.get('name'))
    if kind not in {'STANDARD', 'CUSTOM'} or not name or len(name) > 600:
        return None
    if kind == 'STANDARD':
        source = str(value.get('source_standard') or '')
        code = str(value.get('code') or '')
        if source not in {'UNECE_REC20', 'UNECE_REC21'} or not re.fullmatch(r'[A-Z0-9]{1,16}', code):
            return None
        key = source + ':' + code
    else:
        source, code = None, None
        key = 'CUSTOM:' + name.casefold()
    if len(key) > 300:
        return None
    return {'identity_key': key, 'kind': kind, 'code': code, 'name': name,
        'symbol': str(value.get('symbol') or '')[:160] or None,
        'source_standard': source,
        'source_revision': str(value.get('source_revision') or '')[:64] or None}


def _items(payload):
    raw = payload.get('items')
    if not isinstance(raw, list) or not raw or len(raw) > MAX_ITEMS:
        raise IntercompanyReceivingError('A bounded shipment manifest with distinct source items is required.')
    result = {}; total = 0
    for item in raw:
        if not isinstance(item, dict):
            raise IntercompanyReceivingError('Invalid shipment item manifest.')
        key = _id(item.get('id'), 'source Item ID')
        if key in result:
            raise IntercompanyReceivingError('Shipment verification must contain each distinct source Item ID once.')
        if not _clean(item.get('code')) or not _clean(item.get('name')):
            raise IntercompanyReceivingError('Source Item Code and Item Name are required.')
        quantity = _qty(item.get('quantity'), 'shipment item quantity')
        total += quantity
        if total > 9223372036854775807:
            raise IntercompanyReceivingError('Shipment quantity exceeds the supported range.')
        result[key] = {**item, 'id': str(key), 'quantity': str(quantity)}
    return result


def _destination_snapshot(item):
    return {'id': str(item.id), 'code': item.item_code, 'nupco_code': item.nupco_code,
            'supplier_id': str(item.supplier_id), 'item_type_id': str(item.item_type_id)}


def _source_fingerprint(item):
    return {key: item.get(key) for key in ('code', 'nupco_code', 'item_type')}


def _supplier_candidates(items, source_instance):
    values = [item.get('supplier') or {} for item in items.values()]
    source_ids = {_id(v.get('id'), 'source Supplier ID') for v in values if v.get('id')}
    mappings = {r.external_id: r.local_id for r in db.session.scalars(select(IntercompanyMapping).where(
        IntercompanyMapping.origin_instance == source_instance, IntercompanyMapping.table_name == 'suppliers',
        IntercompanyMapping.external_id.in_(source_ids)))} if source_ids else {}
    here = local_status()['instance']
    explicit = set(mappings.values())
    for value in values:
        canonical = value.get('canonical_identity') or {}
        if canonical.get('origin_instance') == here and canonical.get('table') == 'suppliers':
            explicit.add(_id(canonical.get('external_id'), 'canonical Supplier ID'))
    keys = {str(v.get('identity_key') or '') for v in values if v.get('identity_key')}
    rows = list(db.session.scalars(select(Supplier).where(or_(Supplier.id.in_(explicit), Supplier.identity_key.in_(keys)))))
    by_id = {row.id: row for row in rows}; by_key = {}
    for row in rows:
        by_key.setdefault(row.identity_key, []).append(row)
    result = {}
    for value in values:
        if not value.get('id'):
            continue
        sid = _id(value['id'])
        destination = mappings.get(sid)
        canonical = value.get('canonical_identity') or {}
        canonical_id = (_id(canonical.get('external_id'))
            if canonical.get('origin_instance') == here and canonical.get('table') == 'suppliers' else None)
        if destination is not None and canonical_id is not None and destination != canonical_id:
            result[sid] = None
            continue
        if destination is None and canonical_id is not None:
            destination = canonical_id
        if destination is not None:
            result[sid] = by_id.get(destination)
        else:
            matches = by_key.get(str(value.get('identity_key') or ''), [])
            result[sid] = matches[0] if len(matches) == 1 else None
    return result


def _master_problem(source, item, profile, supplier_candidate, *, mapping=None):
    if source.get('is_active') is False:
        return 'ITEM_INACTIVE', 'The source Sierra Life Item is inactive.'
    if (source.get('supplier') or {}).get('is_active') is False:
        return 'MASTER_DATA_CORRECTION_REQUIRED', 'The source Sierra Life Supplier is inactive.'
    if source.get('uom_correction_required'):
        return 'MASTER_DATA_CORRECTION_REQUIRED', 'The source Item measurement unit requires authorized correction.'
    if not item.is_active:
        return 'ITEM_INACTIVE', 'The Healthcare Item is inactive.'
    if item.supplier is None or not item.supplier.is_active or item.item_type_master is None or not item.item_type_master.is_active:
        return 'MASTER_DATA_CORRECTION_REQUIRED', 'The Healthcare Supplier or Item Type is missing or inactive.'
    raw_nupco = _clean(source.get('nupco_code'))
    if raw_nupco and raw_nupco != item.nupco_code:
        return 'MASTER_DATA_CORRECTION_REQUIRED', 'Source and Healthcare NUPCO identities conflict; correct the master data before mapping.'
    source_type = _clean(source.get('item_type'))
    if source_type and source_type != item.item_type:
        return 'MASTER_DATA_CORRECTION_REQUIRED', 'Source and Healthcare Item Type classifications conflict.'
    if supplier_candidate is None or not supplier_candidate.is_active or supplier_candidate.id != item.supplier_id:
        return 'MASTER_DATA_CORRECTION_REQUIRED', 'The source Supplier requires a verified active Healthcare Supplier relationship.'
    unit = _unit(source.get('uom'))
    if unit is None:
        return 'MASTER_DATA_CORRECTION_REQUIRED', 'Select and verify the source Item Unit of Measurement before receiving.'
    if profile is None:
        return 'MASTER_DATA_CORRECTION_REQUIRED', 'Healthcare has no verified receiving unit for this Item. An authorized Item Master editor must confirm its measurement unit.'
    if profile.unit.identity_key != unit['identity_key']:
        return 'UOM_MISMATCH', f'The source unit ({unit["name"]}) differs from the verified Healthcare unit ({profile.unit.name}). No automatic conversion is permitted.'
    if mapping is not None:
        if mapping.source_uom_key != unit['identity_key']:
            return 'UOM_MISMATCH', 'The source measurement unit changed after the permanent item mapping was verified.'
        previous = mapping.source_item_snapshot or {}
        if previous.get('_source_identity') != _source_fingerprint(source):
            return 'MASTER_DATA_CORRECTION_REQUIRED', 'The source Item identity or classification changed after mapping. An authorized mapping correction is required.'
        if previous.get('_destination') != _destination_snapshot(item):
            return 'MASTER_DATA_CORRECTION_REQUIRED', 'The Healthcare Item identity or master relationships changed after mapping. Review the permanent mapping.'
    return None


def _mapping_save(source_instance, source, item, profile, actor_id, reason, *, existing=None):
    source_id = _id(source['id'])
    mapping = existing or db.session.scalar(select(ShipmentItemMapping).where(
        ShipmentItemMapping.source_instance == source_instance, ShipmentItemMapping.source_item_id == source_id).with_for_update())
    old_id = mapping.destination_item_id if mapping else None
    snapshot = {**source, '_source_identity': _source_fingerprint(source), '_destination': _destination_snapshot(item)}
    if mapping and mapping.destination_item_id == item.id and mapping.source_item_snapshot == snapshot and mapping.receiving_unit_id == profile.unit_id:
        return mapping
    if mapping is None:
        mapping = ShipmentItemMapping(source_instance=source_instance, source_item_id=source_id,
            destination_item_id=item.id, receiving_unit_id=profile.unit_id,
            source_uom_key=profile.unit.identity_key, source_item_snapshot=snapshot, version=1, verified_by=actor_id)
        db.session.add(mapping)
    else:
        mapping.destination_item_id = item.id; mapping.receiving_unit_id = profile.unit_id
        mapping.source_uom_key = profile.unit.identity_key; mapping.source_item_snapshot = snapshot
        mapping.version += 1; mapping.verified_by = actor_id; mapping.updated_at = utcnow()
    db.session.flush()
    db.session.add(ShipmentItemMappingRevision(mapping_id=mapping.id, version=mapping.version,
        previous_item_id=old_id, destination_item_id=item.id, receiving_unit_id=profile.unit_id,
        reason=reason, actor_id=actor_id))
    add_audit_event(module='items', action='shipment_item_mapped', summary='A verified Life Item was linked to its Healthcare Item identity.',
        entity_type='shipment_item_mapping', entity_id=mapping.id, reference=item.item_ref, actor_id=actor_id,
        metadata={'source_workspace': 'life', 'source_instance': source_instance, 'source_item_id': source_id,
            'previous_item_id': old_id, 'destination_item_id': item.id, 'receiving_unit_id': profile.unit_id,
            'version': mapping.version, 'reason': reason})
    return mapping


def verify_manifest(payload, source_instance, *, persist=True):
    sources = _items(payload)
    actor = _actor(payload.get('actor_id'))
    mappings = {r.source_item_id: r for r in db.session.scalars(select(ShipmentItemMapping).where(
        ShipmentItemMapping.source_instance == source_instance, ShipmentItemMapping.source_item_id.in_(sources)))}
    generic = {r.external_id: r.local_id for r in db.session.scalars(select(IntercompanyMapping).where(
        IntercompanyMapping.origin_instance == source_instance, IntercompanyMapping.table_name == 'items',
        IntercompanyMapping.external_id.in_(sources)))}
    ids = {r.destination_item_id for r in mappings.values()} | set(generic.values())
    here = local_status()['instance']
    canonical = {}
    for sid, source in sources.items():
        identity = source.get('canonical_identity') or {}
        if identity.get('origin_instance') == here and identity.get('table') == 'items':
            canonical[sid] = _id(identity.get('external_id'), 'canonical Healthcare Item ID'); ids.add(canonical[sid])
    codes = {_clean(source['code']) for source in sources.values()}
    rows = list(db.session.scalars(select(Item).options(joinedload(Item.supplier), joinedload(Item.item_type_master)).where(
        or_(Item.id.in_(ids), Item.item_code.in_(codes)))))
    by_id = {item.id: item for item in rows}; by_code = {}
    for item in rows:
        by_code.setdefault(item.item_code, []).append(item)
    profiles = {r.item_id: r for r in db.session.scalars(select(ItemReceivingUnit).options(joinedload(ItemReceivingUnit.unit))
        .where(ItemReceivingUnit.item_id.in_(by_id)))} if by_id else {}
    suppliers = _supplier_candidates(sources, source_instance)
    results = []; automatic = {}
    for sid, source in sources.items():
        mapping = mappings.get(sid)
        target_id = mapping.destination_item_id if mapping else canonical.get(sid, generic.get(sid))
        matches = [by_id[target_id]] if target_id in by_id else [] if target_id is not None else by_code.get(_clean(source['code']), [])
        result = {'source_item_id': str(sid), 'code': source['code'], 'name': source['name'], 'quantity': source['quantity'],
            'source_uom': source.get('uom'), 'supplier': source.get('supplier'), 'source_supplier_name': (source.get('supplier') or {}).get('name'),
            'destination_item_id': None, 'mapping_id': str(mapping.id) if mapping else None,
            'mapping_version': str(mapping.version) if mapping else None}
        if len(matches) > 1:
            result.update(status='MULTIPLE_MATCHES', message='Multiple authoritative Healthcare candidates require an authorized selection.')
        elif not matches:
            result.update(status='ITEM_NOT_FOUND' if target_id is None else 'MAPPING_REQUIRED',
                message='Item was not found in Healthcare Item Master.' if target_id is None else 'The previously linked Healthcare Item is unavailable.')
        else:
            item = matches[0]; profile = profiles.get(item.id)
            supplier = source.get('supplier') or {}
            identity_conflict = sid in canonical and (canonical[sid] != item.id or (sid in generic and generic[sid] != canonical[sid]))
            issue = (('MASTER_DATA_CORRECTION_REQUIRED', 'The permanent Item mapping conflicts with the source canonical Healthcare identity. Review the master relationship before receiving.')
                if identity_conflict else _master_problem(source, item, profile, suppliers.get(_id(supplier['id'])) if supplier.get('id') else None, mapping=mapping))
            result.update(destination_item_id=str(item.id), destination_code=item.item_code, destination_name=item.item_name,
                supplier_id=str(item.supplier_id), supplier_name=item.supplier.name if item.supplier else '',
                destination_unit={'id': str(profile.unit_id), 'name': profile.unit.name, 'key': profile.unit.identity_key} if profile else None)
            if issue:
                result.update(status=issue[0], message=issue[1])
            else:
                if mapping is None and persist:
                    automatic[sid] = (source, item, profile)
                result.update(status='MATCHED', message='Verified Healthcare Item and measurement unit.',
                    mapping_id=str(mapping.id) if mapping else None, mapping_version=str(mapping.version) if mapping else None)
        results.append(result)
    if automatic:
        now = utcnow(); new_ids = set(); values = []
        for sid, (source, item, profile) in automatic.items():
            values.append({'source_instance': source_instance, 'source_item_id': sid, 'destination_item_id': item.id,
                'receiving_unit_id': profile.unit_id, 'source_uom_key': profile.unit.identity_key,
                'source_item_snapshot': {**source, '_source_identity': _source_fingerprint(source), '_destination': _destination_snapshot(item)},
                'version': 1, 'verified_by': actor.id, 'created_at': now, 'updated_at': now})
        for start in range(0, len(values), 250):
            new_ids.update(db.session.scalars(insert(ShipmentItemMapping).values(values[start:start+250])
                .on_conflict_do_nothing(constraint='uq_shipment_item_mapping_source').returning(ShipmentItemMapping.id)))
        saved = {r.source_item_id: r for r in db.session.scalars(select(ShipmentItemMapping).where(
            ShipmentItemMapping.source_instance == source_instance, ShipmentItemMapping.source_item_id.in_(automatic)))}
        for result in results:
            sid = int(result['source_item_id'])
            if sid not in automatic:
                continue
            source, item, profile = automatic[sid]; mapping = saved[sid]
            if mapping.destination_item_id != item.id or mapping.receiving_unit_id != profile.unit_id or mapping.source_item_snapshot.get('_source_identity') != _source_fingerprint(source):
                result.update(status='MAPPING_REQUIRED', message='A concurrent permanent mapping differs. Refresh and review the current mapping.')
                continue
            result.update(mapping_id=str(mapping.id), mapping_version=str(mapping.version))
            if mapping.id in new_ids:
                reason = 'Verified permanent identity or unique exact Item Code with matching Supplier, classification and unit.'
                db.session.add(ShipmentItemMappingRevision(mapping_id=mapping.id, version=1, previous_item_id=None,
                    destination_item_id=item.id, receiving_unit_id=profile.unit_id, reason=reason, actor_id=actor.id))
                add_audit_event(module='items', action='shipment_item_mapped', summary='Verified source and Healthcare Item identities linked.',
                    entity_type='shipment_item_mapping', entity_id=mapping.id, reference=item.item_ref, actor_id=actor.id,
                    metadata={'source_instance': source_instance, 'source_item_id': sid, 'destination_item_id': item.id,
                        'receiving_unit_id': profile.unit_id, 'reason': reason})
    matched = sum(r['status'] == 'MATCHED' for r in results)
    return {'items': results, 'total_items': len(results), 'matched_items': matched, 'missing_items': len(results) - matched,
        'ready': matched == len(results), 'status': 'ALL_ITEMS_VERIFIED' if matched == len(results) else 'PENDING_ITEM_MAPPING',
        'can_map': module_permissions(actor, 'items').edit, 'can_create': module_permissions(actor, 'items').edit}


def _confirm_supplier(source, destination, source_instance, actor, payload):
    supplier = source.get('supplier') or {}
    sid = _id(supplier.get('id'), 'source Supplier ID')
    canonical = supplier.get('canonical_identity') or {}
    if canonical.get('origin_instance') == local_status()['instance'] and canonical.get('table') == 'suppliers' and _id(canonical.get('external_id')) != destination.id:
        raise IntercompanyReceivingError('The selected Supplier conflicts with the source canonical Healthcare Supplier identity.')
    existing = db.session.scalar(select(IntercompanyMapping).where(IntercompanyMapping.origin_instance == source_instance,
        IntercompanyMapping.table_name == 'suppliers', IntercompanyMapping.external_id == sid).with_for_update())
    candidate = _supplier_candidates({_id(source['id']): source}, source_instance).get(sid)
    if existing is not None and existing.local_id != destination.id:
        raise IntercompanyReceivingError('The source Supplier already has a different verified Healthcare relationship. Correct that Supplier mapping through authorized master-data correction first.')
    if candidate is not None and candidate.id == destination.id:
        return
    if payload.get('confirm_supplier') is not True:
        raise IntercompanyReceivingError('The source Supplier has no verified Healthcare relationship. Confirm the correct existing Healthcare Supplier explicitly.')
    _actor(actor.id, permission='suppliers', edit=True)
    local_owner = db.session.scalar(select(IntercompanyMapping).where(IntercompanyMapping.table_name == 'suppliers', IntercompanyMapping.local_id == destination.id))
    if local_owner is not None and (local_owner.origin_instance != source_instance or local_owner.external_id != sid):
        raise IntercompanyReceivingError('The selected Healthcare Supplier has another canonical source identity. Resolve the Supplier mapping conflict before continuing.')
    if existing is None:
        db.session.add(IntercompanyMapping(origin_instance=source_instance, table_name='suppliers', external_id=sid, local_id=destination.id))
        db.session.flush()
        add_audit_event(module='suppliers', action='shipment_supplier_mapped', summary='Authorized Supplier identity verified for an incoming Life shipment.',
            entity_type='supplier', entity_id=destination.id, reference=destination.supplier_ref, actor_id=actor.id,
            metadata={'source_instance': source_instance, 'source_supplier_id': sid, 'reason': _reason(payload.get('reason'))})


def map_item(payload, source_instance, *, create=False):
    actor = _actor(payload.get('actor_id'), permission='items', edit=True)
    sources = _items(payload); sid = _id(payload.get('source_item_id'), 'source Item ID')
    if sid not in sources:
        raise IntercompanyReceivingError('The selected source Item does not belong to this shipment.')
    source = sources[sid]; reason = _reason(payload.get('reason'))
    if payload.get('confirm_identity') is not True or payload.get('confirm_uom') is not True:
        raise IntercompanyReceivingError('Confirm that this is the same product and the displayed measurement unit represents the same physical quantity in Healthcare.')
    unit_value = _unit(source.get('uom'))
    if unit_value is None:
        raise IntercompanyReceivingError('The source Item requires an unambiguous Unit of Measurement correction before it can be linked.')
    _lock_pending_verification(payload, source_instance)
    db.session.execute(text('select pg_advisory_xact_lock(hashtext(:key))'), {'key': f'shipment-item:{source_instance}:{sid}'})
    old = db.session.scalar(select(ShipmentItemMapping).where(ShipmentItemMapping.source_instance == source_instance,
        ShipmentItemMapping.source_item_id == sid).with_for_update())
    if old and payload.get('expected_mapping_version') is not None and _id(payload.get('expected_mapping_version'), 'mapping version') != old.version:
        raise IntercompanyReceivingError('The permanent item mapping changed. Refresh the verification before correcting it.')
    if create:
        values = payload.get('item_values')
        if not isinstance(values, dict):
            raise IntercompanyReceivingError('Complete the required Healthcare Item Master fields.')
        from SIERRA_HEALTHCARE.app.modules.items.services import create_item, normalize_item_values, _supplier, _item_type
        normalized = normalize_item_values(item_code=values.get('item_code'), nupco_code=values.get('nupco_code'),
            item_name=values.get('item_name'), allow_blank=True,
            **({'nupco_shared_code':values['nupco_shared_code']} if 'nupco_shared_code' in values else {}))
        destination_supplier = _supplier(values.get('supplier_id')); destination_type = _item_type(values.get('item_type_id'))
        _confirm_supplier(source, destination_supplier, source_instance, actor, payload)
        keys = [f'item-code:{normalized["item_code"]}']
        selectors = [Item.item_code == normalized['item_code']]
        if normalized['nupco_code']:
            keys.append(f'item-nupco:{normalized["nupco_code"]}')
            selectors.append(Item.nupco_code == normalized['nupco_code'])
        for key in sorted(keys):
            db.session.execute(text('select pg_advisory_xact_lock(hashtext(:key))'), {'key': key})
        possible = list(db.session.scalars(select(Item).where(or_(*selectors)).with_for_update()))
        if possible:
            if len(possible) != 1 or any(getattr(possible[0], key) != value for key, value in normalized.items()) or possible[0].supplier_id != destination_supplier.id or possible[0].item_type_id != destination_type.id:
                raise IntercompanyReceivingError('An Item with this code or NUPCO identity already exists. Review and map the existing Item instead of creating a duplicate.')
            item = possible[0]
        else:
            item = create_item(actor_id=actor.id, supplier_id=destination_supplier.id, item_type_id=destination_type.id, stock_uom=values.get('stock_uom'), commit=False, **normalized)
    else:
        item = db.session.scalar(select(Item).where(Item.id == _id(payload.get('destination_item_id'), 'Healthcare Item ID')).with_for_update())
        if item is None:
            raise IntercompanyReceivingError('The selected Healthcare Item no longer exists.')
        destination_supplier = db.session.get(Supplier, item.supplier_id)
        if destination_supplier is None or not destination_supplier.is_active:
            raise IntercompanyReceivingError('Select an Item with an active Healthcare Supplier relationship.')
        _confirm_supplier(source, destination_supplier, source_instance, actor, payload)
    canonical = source.get('canonical_identity') or {}
    if canonical.get('origin_instance') == local_status()['instance'] and canonical.get('table') == 'items' and _id(canonical.get('external_id')) != item.id:
        raise IntercompanyReceivingError('The selected Item conflicts with the source canonical Healthcare Item identity.')
    if old and old.destination_item_id != item.id and payload.get('expected_mapping_version') is None:
        raise IntercompanyReceivingError('This source Item already has a permanent mapping. Refresh and explicitly confirm a versioned mapping correction with a reason.')
    profile = db.session.scalar(select(ItemReceivingUnit).options(joinedload(ItemReceivingUnit.unit)).where(ItemReceivingUnit.item_id == item.id).with_for_update(of=ItemReceivingUnit))
    if profile is None:
        uid = db.session.scalar(insert(ReceivingUnit).values(**unit_value, created_by=actor.id, created_at=utcnow())
            .on_conflict_do_nothing(index_elements=['identity_key']).returning(ReceivingUnit.id))
        unit_row = db.session.get(ReceivingUnit, uid) if uid else db.session.scalar(select(ReceivingUnit).where(ReceivingUnit.identity_key == unit_value['identity_key']))
        profile = ItemReceivingUnit(item_id=item.id, unit_id=unit_row.id, unit=unit_row, verified_by=actor.id, verification_reason=reason)
        db.session.add(profile); db.session.flush()
        add_audit_event(module='items', action='receiving_unit_verified', summary='The Healthcare Item receiving unit was explicitly verified without converting quantities.',
            entity_type='item', entity_id=item.id, reference=item.item_ref, actor_id=actor.id,
            metadata={'receiving_unit_id': unit_row.id, 'unit_key': unit_row.identity_key, 'reason': reason, 'source_instance': source_instance, 'source_item_id': sid})
    issue = _master_problem(source, item, profile, destination_supplier)
    if issue:
        raise IntercompanyReceivingError(issue[1])
    _mapping_save(source_instance, source, item, profile, actor.id, reason, existing=old)
    result = verify_manifest(payload, source_instance)
    _refresh_pending_handovers(source_instance, payload, result)
    return {'verification': result, 'item_id': str(item.id), 'reused_existing': bool(create and possible)}


def _lock_pending_verification(payload, source_instance):
    """Use the same handover → mapping → master lock order as arrival."""
    if payload.get('destination_preview') or payload.get('destination') != 'healthcare':
        return
    shipment = payload.get('shipment') or {}
    if not shipment.get('id') or not payload.get('route_id') or not int(payload.get('route_version') or 0):
        return
    list(db.session.scalars(select(IncomingShipment.id).where(
        IncomingShipment.source_instance == source_instance, IncomingShipment.source_shipment_id == _id(shipment['id']),
        IncomingShipment.source_route_id == _id(payload['route_id']), IncomingShipment.route_version == _id(payload['route_version']),
        IncomingShipment.status == 'ACTIVE', IncomingShipment.physical_status == 'CLEARED_FROM_PORT').with_for_update()))


def _refresh_pending_handovers(source_instance, payload, verification):
    if payload.get('destination_preview') or payload.get('destination') != 'healthcare':
        return
    shipment = payload.get('shipment') or {}
    if not shipment.get('id') or not payload.get('route_id') or not int(payload.get('route_version') or 0):
        return
    rows = list(db.session.scalars(select(IncomingShipment).where(IncomingShipment.source_instance == source_instance,
        IncomingShipment.source_shipment_id == _id(shipment['id']),
        IncomingShipment.source_route_id == _id(payload['route_id']), IncomingShipment.route_version == _id(payload['route_version']),
        IncomingShipment.status == 'ACTIVE',
        IncomingShipment.physical_status == 'CLEARED_FROM_PORT').with_for_update()))
    for row in rows:
        if row.manifest.get('lines') != payload.get('lines'):
            raise IntercompanyReceivingError('Source Shipment lines or quantities changed. Review the authoritative routing before arrival.')
        # Preserve the signed original handover snapshot and its hash. Only
        # pre-arrival master-data evidence can refresh; physical source lines
        # and batches remain unchanged and are revalidated by Life's grant.
        row.manifest = {**row.manifest, 'verified_items': payload.get('items')}
        row.verification = verification; row.updated_at = utcnow()


def handle_read(operation, payload, *, source_instance):
    actor = _actor(payload.get('actor_id'), permission='items', edit=True)
    q = _clean(payload.get('q'))[:120]
    pattern = '%' + q.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'
    if operation == 'shipment.search/items':
        if not q:
            return {'items': [], 'more': False}
        rows = list(db.session.scalars(select(Item).options(joinedload(Item.supplier), joinedload(Item.item_type_master))
            .where(or_(Item.item_code.ilike(pattern, escape='\\'), Item.item_name.ilike(pattern, escape='\\'), (Item.nupco_code.ilike(pattern, escape='\\') | Item.nupco_shared_code.ilike(pattern, escape='\\'))))
            .order_by(Item.item_code, Item.id).limit(31)))
        profiles = {r.item_id: r for r in db.session.scalars(select(ItemReceivingUnit).options(joinedload(ItemReceivingUnit.unit)).where(ItemReceivingUnit.item_id.in_([x.id for x in rows])))} if rows else {}
        return {'items': [{'id': str(r.id), 'code': r.item_code, 'name': r.item_name, 'nupco_code': r.nupco_code or '', 'nupco_shared_code':r.nupco_shared_code or '',
            'active': bool(r.is_active), 'supplier_id': str(r.supplier_id), 'supplier_name': r.supplier.name if r.supplier else '',
            'item_type_id': str(r.item_type_id), 'item_type': r.item_type,
            'unit': {'id': str(profiles[r.id].unit_id), 'name': profiles[r.id].unit.name, 'key': profiles[r.id].unit.identity_key} if r.id in profiles else None} for r in rows[:30]], 'more': len(rows) > 30}
    if operation == 'shipment.search/suppliers':
        stmt = select(Supplier).where(Supplier.is_active.is_(True))
        if q:
            stmt = stmt.where(or_(Supplier.name.ilike(pattern, escape='\\'), Supplier.supplier_ref.ilike(pattern, escape='\\')))
        rows = list(db.session.scalars(stmt.order_by(Supplier.name, Supplier.id).limit(31)))
        return {'items': [{'id': str(r.id), 'text': r.name, 'name': r.name, 'reference': r.supplier_ref} for r in rows[:30]], 'more': len(rows) > 30}
    if operation == 'shipment.options':
        stmt = select(ItemType).where(ItemType.is_active.is_(True))
        if q:
            stmt = stmt.where(or_(ItemType.name.ilike(pattern, escape='\\'), ItemType.code.ilike(pattern, escape='\\')))
        rows = list(db.session.scalars(stmt.order_by(ItemType.name, ItemType.id).limit(101)))
        return {'items': [{'id': str(r.id), 'text': r.name, 'name': r.name, 'code': r.code} for r in rows[:100]], 'more': len(rows) > 100,
                'can_map_supplier': module_permissions(actor, 'suppliers').edit}
    raise IntercompanyReceivingError('Unsupported shipment master-data lookup.')


def apply_handover(payload, source_instance):
    actor = _actor(payload.get('actor_id'))
    source = payload.get('shipment') or {}; shipment_id = _id(source.get('id'), 'source Shipment ID')
    route_id = _id(payload.get('route_id'), 'source routing identity'); version = _id(payload.get('route_version'), 'routing version')
    destination = payload.get('destination')
    if destination not in {'healthcare', 'life'}:
        raise IntercompanyReceivingError('Select a recognized receiving destination.')
    db.session.execute(text('select pg_advisory_xact_lock(hashtext(:key))'), {'key': f'incoming-shipment:{source_instance}:{shipment_id}'})
    previous = list(db.session.scalars(select(IncomingShipment).where(IncomingShipment.source_instance == source_instance,
        IncomingShipment.source_shipment_id == shipment_id).order_by(IncomingShipment.route_version).with_for_update()))
    if any(row.route_version > version for row in previous):
        return {'stale': True, 'route_version': str(max(row.route_version for row in previous))}
    for row in previous:
        if row.route_version < version and row.status == 'ACTIVE':
            if row.arrival_authorization or row.physical_status != 'CLEARED_FROM_PORT':
                raise IntercompanyReceivingError('Arrival Location cannot be changed because warehouse arrival has already been confirmed.')
            row.status = 'WITHDRAWN'; row.updated_at = utcnow()
            add_audit_event(module='warehouse_receipt', action='incoming_handover_withdrawn', summary='The previous Life shipment receiving authorization was withdrawn.',
                entity_type='incoming_shipment', entity_id=row.id, reference=row.source_reference, actor_id=actor.id,
                metadata={'source_instance': source_instance, 'source_shipment_id': shipment_id, 'route_version': row.route_version, 'replacement_route_version': version})
    db.session.flush()
    if destination == 'life':
        for row in previous:
            if row.route_version == version and row.status == 'ACTIVE':
                if row.arrival_authorization or row.physical_status != 'CLEARED_FROM_PORT':
                    raise IntercompanyReceivingError('Arrival Location cannot be changed because warehouse arrival has already been confirmed.')
                row.status = 'WITHDRAWN'
        return {'route_version': str(version), 'destination': 'life', 'withdrawn': True}
    manifest = {key: payload.get(key) for key in ('shipment', 'items', 'lines')}
    digest = _digest(manifest)
    existing = next((row for row in previous if row.route_version == version), None)
    if existing is not None:
        if existing.manifest_sha256 != digest or existing.source_route_id != route_id or existing.status != 'ACTIVE':
            raise IntercompanyReceivingError('The handover routing version already exists with different shipment information.')
        result = verify_manifest(payload, source_instance)
        if existing.physical_status == 'CLEARED_FROM_PORT':
            existing.verification = result
        return {'handover_id': str(existing.id), 'route_version': str(version), 'destination': 'healthcare', 'verification': existing.verification}
    sources = _items(payload)
    raw_lines = payload.get('lines')
    if not isinstance(raw_lines, list) or not raw_lines or len(raw_lines) > MAX_LINES:
        raise IntercompanyReceivingError('The source shipment lines are incomplete or exceed the supported handover size.')
    row = IncomingShipment(source_instance=source_instance, source_shipment_id=shipment_id, source_route_id=route_id,
        route_version=version, source_reference=_clean(source.get('reference'))[:120], dispatch_reference=_clean(source.get('dispatch_reference'))[:120],
        bl_number=_clean(source.get('bl_number'))[:100] or None, container_number=_clean(source.get('container_number'))[:80] or None,
        cleared_from_port_date=_date(source.get('cleared_from_port_date'), 'Cleared from Port Date'),
        expected_arrival_date=_date(source.get('expected_arrival_date'), 'ETA', optional=True), sfda_status=source.get('sfda_status'),
        manifest=manifest, manifest_sha256=digest, status='ACTIVE', physical_status='CLEARED_FROM_PORT')
    if row.sfda_status not in (None, '', 'PENDING', 'CLEARED'):
        raise IntercompanyReceivingError('Invalid source SFDA status.')
    row.sfda_status = row.sfda_status or None
    db.session.add(row); db.session.flush()
    totals = {}; seen = set()
    for value in raw_lines:
        if not isinstance(value, dict):
            raise IntercompanyReceivingError('Invalid source shipment line.')
        source_line = _id(value.get('id'), 'source Shipment Line ID')
        if source_line in seen:
            raise IntercompanyReceivingError('Duplicate source Shipment Line identity.')
        seen.add(source_line)
        sid = _id(value.get('item_id'), 'source Item ID')
        if sid not in sources:
            raise IntercompanyReceivingError('A source Shipment Line has no matching Item identity.')
        quantity = _qty(value.get('quantity'))
        line = IncomingShipmentLine(handover_id=row.id, source_line_id=source_line,
            source_purchase_order_id=_id(value.get('purchase_order_id'), 'source Purchase Order ID'),
            source_purchase_order_line_id=_id(value.get('purchase_order_line_id'), 'source PO Line ID'),
            source_item_id=sid, source_po_reference=_clean(value.get('purchase_order_ref'))[:120],
            source_po_line=_clean(value.get('po_line'))[:100], quantity=quantity, source_snapshot=sources[sid])
        db.session.add(line)
        batches = value.get('batches') or []
        if not isinstance(batches, list):
            raise IntercompanyReceivingError('Invalid source Shipment Batch list.')
        batch_total = 0; batch_ids = set()
        for batch in batches:
            bid = _id(batch.get('id'), 'source Shipment Batch ID')
            if bid in batch_ids:
                raise IntercompanyReceivingError('Duplicate source Shipment Batch identity.')
            batch_ids.add(bid); qty = _qty(batch.get('quantity')); batch_total += qty
            mfg = _date(batch.get('mfg_date'), 'MFG Date'); exp = _date(batch.get('exp_date'), 'EXP Date')
            if exp <= mfg:
                raise IntercompanyReceivingError('The source Batch EXP must follow its MFG date.')
            name = _clean(batch.get('batch_number'))
            if not name or len(name) > 128:
                raise IntercompanyReceivingError('A valid source Batch Number is required.')
            db.session.add(IncomingShipmentBatch(line=line, source_batch_id=bid, source_batch_snapshot=batch,
                batch_number=name, mfg_date=mfg, exp_date=exp, quantity=qty, created_by=actor.id))
        if batches and batch_total != quantity:
            raise IntercompanyReceivingError('Source Batch quantities must equal their exact Shipment Line quantity.')
        totals[sid] = totals.get(sid, 0) + quantity
    if any(totals.get(sid, 0) != int(value['quantity']) for sid, value in sources.items()):
        raise IntercompanyReceivingError('Distinct Item totals do not match the source Shipment Lines.')
    db.session.flush()
    row.verification = verify_manifest(payload, source_instance)
    add_audit_event(module='warehouse_receipt', action='incoming_handover_received', summary='Life shipment handover received without creating physical stock.',
        entity_type='incoming_shipment', entity_id=row.id, reference=row.source_reference, actor_id=actor.id,
        metadata={'source_instance': source_instance, 'source_shipment_id': shipment_id, 'route_id': route_id, 'route_version': version,
                  'verification': row.verification['status'], 'distinct_items': len(sources)})
    return {'handover_id': str(row.id), 'route_version': str(version), 'destination': 'healthcare', 'verification': row.verification}


def handle_command(operation, payload, *, source_instance, event_id, session):
    if session is not db.session():
        raise RuntimeError('Shipment commands require the current destination transaction.')
    if operation == 'shipment.verify':
        _actor(payload.get('actor_id'))
        _lock_pending_verification(payload, source_instance)
        result = verify_manifest(payload, source_instance)
        _refresh_pending_handovers(source_instance, payload, result)
        actor = _actor(payload.get('actor_id'))
        add_audit_event(module='warehouse_receipt', action='shipment_items_verified', summary='Incoming Life shipment Item Master verification completed.',
            entity_type='intercompany_operation', entity_id=None, actor_id=actor.id,
            metadata={'event_id': event_id, 'source_instance': source_instance, 'source_shipment_id': (payload.get('shipment') or {}).get('id'),
                'total_items': result['total_items'], 'matched_items': result['matched_items'], 'statuses': {r['source_item_id']: r['status'] for r in result['items']}})
        return {'verification': result}
    if operation in {'shipment.map', 'shipment.create'}:
        return map_item(payload, source_instance, create=operation == 'shipment.create')
    if operation == 'shipment.route':
        return apply_handover(payload, source_instance)
    raise IntercompanyReceivingError('Unsupported Healthcare shipment command.')


def _load(handover_id, *, lock=False):
    stmt = select(IncomingShipment).where(IncomingShipment.id == _id(handover_id, 'incoming Shipment ID'))
    if lock:
        stmt = stmt.with_for_update(of=IncomingShipment).execution_options(populate_existing=True)
    row = db.session.scalar(stmt.options(selectinload(IncomingShipment.lines).selectinload(IncomingShipmentLine.batches),
        selectinload(IncomingShipment.lines).joinedload(IncomingShipmentLine.item), joinedload(IncomingShipment.warehouse)))
    if row is None:
        raise IntercompanyReceivingError('Incoming Sierra Life Shipment was not found.')
    return row


def _current_route(row, expected):
    if row.status != 'ACTIVE':
        raise IntercompanyReceivingError('This receiving handover was withdrawn. Refresh the Warehouse Receipt queue.')
    if _id(expected, 'current routing version') != row.route_version:
        raise IntercompanyReceivingError('The receiving destination changed. Refresh the current routing authorization before continuing.')


def _revalidate_arrival(row, actor_id):
    source_ids = sorted({line.source_item_id for line in row.lines})
    mappings = list(db.session.scalars(select(ShipmentItemMapping).where(
        ShipmentItemMapping.source_instance == row.source_instance, ShipmentItemMapping.source_item_id.in_(source_ids))
        .order_by(ShipmentItemMapping.id).with_for_update().execution_options(populate_existing=True)))
    item_ids = sorted({mapping.destination_item_id for mapping in mappings})
    if item_ids:
        items = list(db.session.scalars(select(Item).where(Item.id.in_(item_ids)).order_by(Item.id).with_for_update().execution_options(populate_existing=True)))
        list(db.session.scalars(select(Supplier).where(Supplier.id.in_(sorted({item.supplier_id for item in items}))).order_by(Supplier.id).with_for_update().execution_options(populate_existing=True)))
        list(db.session.scalars(select(ItemType).where(ItemType.id.in_(sorted({item.item_type_id for item in items}))).order_by(ItemType.id).with_for_update().execution_options(populate_existing=True)))
        list(db.session.scalars(select(ItemReceivingUnit).where(ItemReceivingUnit.item_id.in_(item_ids)).order_by(ItemReceivingUnit.id).with_for_update().execution_options(populate_existing=True)))
    source_items = row.manifest.get('verified_items') or row.manifest['items']
    result = verify_manifest({**row.manifest, 'items': source_items, 'actor_id': str(actor_id)}, row.source_instance)
    if not result['ready']:
        affected = '; '.join(f'{item["code"]}: {item["message"]}' for item in result['items'] if item['status'] != 'MATCHED')
        raise IntercompanyReceivingError(ARRIVAL_MAPPING_ERROR + ' ' + affected[:1400])
    by_source = {int(item['source_item_id']): item for item in result['items']}
    source_details = {int(item['id']): item for item in source_items}
    for line in row.lines:
        item = by_source[line.source_item_id]
        if not item.get('mapping_id'):
            raise IntercompanyReceivingError(ARRIVAL_MAPPING_ERROR)
        line.destination_item_id = int(item['destination_item_id'])
        line.mapping_id = int(item['mapping_id']); line.mapping_version = int(item['mapping_version'])
        line.source_snapshot = source_details[line.source_item_id]
    row.verification = result
    return result


def _authorization_payload(row, actor_id):
    return {'shipment_id': str(row.source_shipment_id), 'route_id': str(row.source_route_id),
        'route_version': str(row.route_version), 'handover_id': str(row.id),
        'warehouse_id': str(row.warehouse_id), 'arrival_date': row.arrival_date.isoformat(),
        'authorization_key': row.arrival_authorization, 'actor_id': str(actor_id)}


def request_arrival(*, handover_id, actor_id, warehouse_arrival_date, warehouse_id, expected_route_version, operation_id):
    from apex_runtime.shipment_exchange import enqueue, deliver_event
    from .services import _parse_business_date
    actor = _actor(actor_id, permission='warehouse_receipt', edit=True)
    arrived = _parse_business_date(warehouse_arrival_date, 'Warehouse Arrival Date')
    key = str(operation_id or '')
    if not re.fullmatch(r'[A-Za-z0-9_.:-]{8,64}', key):
        raise IntercompanyReceivingError('A stable arrival operation identity is required. Refresh the Shipment details.')
    try:
        row = _load(handover_id, lock=True); _current_route(row, expected_route_version)
        warehouse = db.session.scalar(select(Warehouse).where(Warehouse.id == _id(warehouse_id, 'Healthcare receiving Warehouse'),
            Warehouse.is_active.is_(True)).with_for_update())
        if warehouse is None:
            raise IntercompanyReceivingError('Select an active receiving Healthcare Warehouse.')
        if arrived < row.cleared_from_port_date:
            raise IntercompanyReceivingError('Warehouse Arrival Date cannot precede Cleared from Port Date.')
        if row.physical_status != 'CLEARED_FROM_PORT':
            if row.warehouse_id == warehouse.id and row.arrival_date == arrived:
                db.session.commit()
                return {'pending': False, 'already_arrived': True}
            raise IntercompanyReceivingError('Warehouse arrival has already been confirmed; its destination and date are locked.')
        payload = {'shipment_id': str(row.source_shipment_id), 'route_id': str(row.source_route_id), 'route_version': str(row.route_version),
            'handover_id': str(row.id), 'warehouse_id': str(warehouse.id), 'arrival_date': arrived.isoformat(),
            'authorization_key': key, 'actor_id': str(actor.id)}
        _revalidate_arrival(row, actor.id)
        if row.arrival_request_event_id:
            if row.arrival_request_payload != payload:
                raise IntercompanyReceivingError('An arrival authorization is already pending. Retry its original date, Warehouse and operation identity.')
            event_id = row.arrival_request_event_id
        else:
            event_id = enqueue(db.session(), 'shipment.authorize_arrival', payload, aggregate=f'incoming:{row.source_instance}:{row.source_shipment_id}',
                operation_id=f'arrival:{row.id}:{key}')
            row.arrival_operation_id = key; row.arrival_request_event_id = event_id
            row.arrival_request_payload = payload; row.arrival_error = None; row.updated_at = utcnow()
            add_audit_event(module='warehouse_receipt', action='incoming_arrival_requested', summary='Authoritative Life routing authorization requested before Healthcare arrival.',
                entity_type='incoming_shipment', entity_id=row.id, reference=row.source_reference, actor_id=actor.id,
                metadata={'event_id': event_id, 'route_version': row.route_version, 'warehouse_id': warehouse.id, 'arrival_date': arrived.isoformat()})
        db.session.commit()
    except Exception:
        db.session.rollback(); raise
    result = deliver_event(event_id)
    db.session.expire_all()
    # An arrival acknowledgement is queued by apply_ack in the same local
    # commit. Deliver it explicitly without polling or recreating the request.
    saved = db.session.get(IncomingShipment, int(handover_id))
    followup = saved.last_sync_event_id if saved else None
    db.session.commit()
    if followup:
        deliver_event(followup)
        db.session.expire_all()
    return result


def apply_ack(session, envelope, result):
    if session is not db.session():
        raise RuntimeError('Shipment acknowledgements require the current Healthcare transaction.')
    operation = envelope.get('operation'); payload = envelope.get('payload') or {}
    if operation == 'shipment.authorize_arrival':
        row = _load(payload.get('handover_id'), lock=True)
        if row.arrival_request_event_id != envelope['event_id'] or row.arrival_request_payload != payload:
            raise IntercompanyReceivingError('The arrival acknowledgement does not match its immutable pending request.')
        if not result.get('ok', True):
            row.arrival_error = str(result.get('error') or 'Arrival authorization was rejected.')[:2000]
            row.arrival_request_event_id = None; row.arrival_operation_id = None; row.arrival_request_payload = None
            return
        for key in ('shipment_id', 'route_id', 'route_version', 'warehouse_id', 'authorization_key'):
            if str(result.get(key)) != str(payload.get(key)):
                raise IntercompanyReceivingError('The authoritative arrival grant has mismatched routing evidence.')
        for key in ('arrival_date', 'handover_id'):
            if result.get(key) is not None and str(result[key]) != str(payload[key]):
                raise IntercompanyReceivingError('The authoritative arrival grant differs from the requested date or handover.')
        if result.get('destination') != 'healthcare':
            raise IntercompanyReceivingError('The authoritative arrival grant belongs to another destination.')
        _current_route(row, payload['route_version'])
        actor = _actor(payload['actor_id'], permission='warehouse_receipt', edit=True)
        if row.physical_status != 'CLEARED_FROM_PORT':
            if row.arrival_authorization == payload['authorization_key']:
                return
            raise IntercompanyReceivingError('Another arrival authorization already completed this handover.')
        warehouse = db.session.scalar(select(Warehouse).where(Warehouse.id == int(payload['warehouse_id']), Warehouse.is_active.is_(True)).with_for_update())
        if warehouse is None:
            raise IntercompanyReceivingError('The selected receiving Warehouse became inactive. Resolve its master status and retry the original authorization.')
        _revalidate_arrival(row, actor.id)
        row.warehouse_id = warehouse.id; row.arrival_date = _date(payload['arrival_date'], 'Warehouse Arrival Date')
        row.arrival_authorization = payload['authorization_key']; row.arrived_by = actor.id
        row.physical_status = 'ARRIVED_AT_WAREHOUSE'; row.arrival_error = None; row.updated_at = utcnow()
        from apex_runtime.shipment_exchange import enqueue
        row.last_sync_event_id = enqueue(session, 'shipment.arrival_confirmed', payload,
            aggregate=envelope['aggregate'], operation_id=f'arrived:{row.id}:{row.arrival_authorization}')
        add_audit_event(module='warehouse_receipt', action='incoming_arrival_confirmed', summary='Life shipment physically arrived in its authorized Healthcare Warehouse; destination is locked.',
            entity_type='incoming_shipment', entity_id=row.id, reference=row.source_reference, actor_id=actor.id,
            metadata={'source_instance': row.source_instance, 'source_shipment_id': row.source_shipment_id,
                'route_version': row.route_version, 'warehouse_id': warehouse.id, 'authorization_key': row.arrival_authorization,
                'arrival_date': row.arrival_date.isoformat(), 'event_id': envelope['event_id']})
    elif operation in {'shipment.arrival_confirmed', 'shipment.receiving_progress'}:
        if not result.get('ok', True):
            # Source rejection is material evidence, not successful sync. Keep
            # the exact event retryable; no receipt or stock writer runs here.
            raise IntercompanyReceivingError(str(result.get('error') or 'Life receiving synchronization requires review.'))


def _batch_totals(batch_ids):
    from SIERRA_HEALTHCARE.app.modules.shipments.models import WarehouseReceipt
    if not batch_ids:
        return {}
    rows = db.session.execute(select(WarehouseReceipt.incoming_batch_id,
        func.coalesce(func.sum(WarehouseReceipt.received_qty), 0).label('accounted'),
        func.coalesce(func.sum(WarehouseReceipt.accepted_qty), 0).label('good'),
        func.coalesce(func.sum(WarehouseReceipt.missing_qty), 0).label('missing'))
        .where(WarehouseReceipt.incoming_batch_id.in_(batch_ids)).group_by(WarehouseReceipt.incoming_batch_id)).mappings()
    return {r['incoming_batch_id']: {'accounted': int(r['accounted']), 'good': int(r['good']), 'missing': int(r['missing']),
        'damage': int(r['accounted']) - int(r['good']) - int(r['missing'])} for r in rows}


def _active_receiving(row, actor_id, expected_version):
    _actor(actor_id, permission='warehouse_receipt', edit=True); _current_route(row, expected_version)
    if row.physical_status not in {'ARRIVED_AT_WAREHOUSE', 'RECEIVED_IN_WAREHOUSE'} or not row.arrival_authorization or row.warehouse_id is None:
        raise IntercompanyReceivingError('Confirm authorized Warehouse Arrival before recording physical receipt or Batch details.')


def define_batches(*, handover_id, line_id, actor_id, batches, expected_route_version):
    try:
        row = _load(handover_id, lock=True); _active_receiving(row, actor_id, expected_route_version)
        line = next((line for line in row.lines if line.id == _id(line_id, 'incoming line identity')), None)
        if line is None or line.batches:
            raise IntercompanyReceivingError('Batch capture is available only for a source line with no existing Batch identities.')
        if not isinstance(batches, list) or not batches or len(batches) > 500:
            raise IntercompanyReceivingError('Enter between 1 and 500 Batch rows.')
        from SIERRA_HEALTHCARE.app.modules.inventory.services import normalize_receipt_values
        total = 0; keys = set(); created = []
        for value in batches:
            quantity = _qty(value.get('qty', value.get('quantity')), 'Batch quantity')
            normalized = normalize_receipt_values(batch=value.get('batch_number', value.get('batch')), received_qty=quantity,
                mfg_date=value.get('mfg_date'), exp_date=value.get('exp_date'))
            key = (normalized['batch'], normalized['mfg_date'], normalized['exp_date'])
            if key in keys:
                raise IntercompanyReceivingError('Combine duplicate Batch rows before saving.')
            keys.add(key); total += quantity
            batch = IncomingShipmentBatch(line_id=line.id, source_batch_id=None, batch_number=normalized['batch'],
                mfg_date=normalized['mfg_date'], exp_date=normalized['exp_date'], quantity=quantity, created_by=actor_id)
            db.session.add(batch); created.append(batch)
        if total != line.quantity:
            raise IntercompanyReceivingError('Captured Batch quantities must equal the exact unreceived source Shipment Line quantity.')
        db.session.flush()
        add_audit_event(module='warehouse_receipt', action='incoming_batches_captured', summary='Actual Batch details captured for a Life shipment line without inventing source Batch IDs.',
            entity_type='incoming_shipment_line', entity_id=line.id, reference=row.source_reference, actor_id=actor_id,
            metadata={'source_line_id': line.source_line_id, 'batches': [{'id': b.id, 'batch': b.batch_number, 'mfg_date': b.mfg_date.isoformat(), 'exp_date': b.exp_date.isoformat(), 'quantity': b.quantity} for b in created]})
        db.session.commit()
    except Exception:
        db.session.rollback(); raise


def _batch_state(row):
    batches = {b.id: b for line in row.lines for b in line.batches}
    revisions = receipt_splits.history(db.session, ReceiptBatchRevision, batches.values())
    version = receipt_splits.version(row, row.lines, batches.values(), revisions, incoming=True)
    sources = {}
    for batch in batches.values():
        root = batches.get(revisions[batch.id].root_id) if batch.id in revisions else batch
        if root is None or root.line_id != batch.line_id:
            raise IntercompanyReceivingError('The incoming batch history does not match its originating shipment line.')
        sources[batch.id] = root.source_batch_id
    return revisions, version, sources


def correct_batch(*, handover_id, batch_id, actor_id, values, expected_route_version):
    from ..shipments.batch_corrections import authorized_actor
    try:
        row = _load(handover_id, lock=True)
        _active_receiving(row, actor_id, expected_route_version)
        if row.physical_status != 'ARRIVED_AT_WAREHOUSE':
            raise IntercompanyReceivingError('Batch correction is available only before physical receipt.')
        batch = db.session.scalar(select(IncomingShipmentBatch)
            .join(IncomingShipmentLine).where(IncomingShipmentLine.handover_id == row.id,
                    IncomingShipmentBatch.id == _id(batch_id, 'incoming Batch identity'))
            .with_for_update(of=IncomingShipmentBatch).execution_options(populate_existing=True))
        if batch is None:
            raise IntercompanyReceivingError('This batch does not belong to the selected incoming shipment.')
        authorized_actor(actor_id, 'warehouse_receipt')
        revisions, version, sources = _batch_state(row)
        receipt_splits.check(values.get('batch_version'), version)
        if batch.id in _batch_totals([batch.id]):
            raise IntercompanyReceivingError('Received or partially received batches are locked.')
        line = next(line for line in row.lines if line.id == batch.line_id)
        if sum(b.quantity for b in line.batches) != line.quantity:
            raise IntercompanyReceivingError('Review the source shipment and batch totals before correcting this batch.')
        split = receipt_splits.validate(values.get('batches'), batch, limit=500, preserve_dates=False)
        metadata = receipt_splits.save_rows(db.session, ReceiptBatchRevision, batch, split, revisions,
            actor_id=actor_id, at=utcnow(), reason=values.get('reason'), incoming=True)
        metadata.update(source_batch_id=sources[batch.id], source_line_id=line.source_line_id,
                        source_instance=str(row.source_instance), source_shipment_id=row.source_shipment_id,
                        incoming_line_id=line.id, handover_id=row.id, before_version=version)
        add_audit_event(module='warehouse_receipt', action='incoming_batch_corrected',
            summary='Corrected incoming batch details before receipt. Original source evidence retained.',
            entity_type='incoming_shipment_batch', entity_id=batch.id, reference=row.source_reference,
            actor_id=actor_id, metadata=metadata)
        db.session.commit()
        db.session.expire_all()
    except Exception:
        db.session.rollback()
        raise


def _receipt_rows(handover_id):
    from SIERRA_HEALTHCARE.app.modules.shipments.models import WarehouseReceipt
    from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt, InventoryReceiptLocation
    return list(db.session.scalars(select(WarehouseReceipt).join(IncomingShipmentBatch,
        IncomingShipmentBatch.id == WarehouseReceipt.incoming_batch_id).join(IncomingShipmentLine,
        IncomingShipmentLine.id == IncomingShipmentBatch.line_id).where(IncomingShipmentLine.handover_id == handover_id)
        .options(joinedload(WarehouseReceipt.incoming_batch).joinedload(IncomingShipmentBatch.line).joinedload(IncomingShipmentLine.item),
            joinedload(WarehouseReceipt.damage_report), joinedload(WarehouseReceipt.shortage_report), joinedload(WarehouseReceipt.actor),
            joinedload(WarehouseReceipt.inventory_receipt).selectinload(InventoryReceipt.allocations).joinedload(InventoryReceiptLocation.location))
        .order_by(WarehouseReceipt.id)))


def _receipt_sync(row, receipt, batch, line, source_id):
    return {'id': str(receipt.id), 'reference': receipt.receipt_ref, 'source_shipment_line_id': str(line.source_line_id),
        'source_shipment_batch_id': str(source_id) if source_id else None,
        'destination_batch_id': str(batch.id), 'destination_inventory_receipt_id': str(receipt.inventory_receipt_id) if receipt.inventory_receipt_id else None,
        'item_id': str(line.destination_item_id), 'warehouse_id': str(row.warehouse_id),
        'good_qty': str(receipt.accepted_qty), 'damage_qty': str(receipt.damage_qty), 'missing_qty': str(receipt.missing_qty or 0),
        'batch_number': batch.batch_number, 'mfg_date': batch.mfg_date.isoformat(), 'exp_date': batch.exp_date.isoformat(),
        'occurred_at': receipt.created_at.isoformat()}


def receive(*, handover_id, actor_id, lines, warehouse_id, sfda_status, expected_route_version, operation_id, evidence_id=None, batch_version=None):
    from apex_runtime.shipment_exchange import enqueue, deliver_event
    from SIERRA_HEALTHCARE.app.modules.shipments.models import WarehouseReceipt
    from SIERRA_HEALTHCARE.app.modules.inventory.models import InboundReceipt, InboundReceiptLine, InboundReceiptBatch
    from SIERRA_HEALTHCARE.app.modules.inventory.services import create_receipt_in_transaction, record_stock_activity, _place_purchase_batches_from_unallocated, _refresh_inbound_allocation_status
    from SIERRA_HEALTHCARE.app.modules.inventory.sfda import normalize_sfda_status
    from SIERRA_HEALTHCARE.app.modules.locations.services import ensure_unallocated_location
    from SIERRA_HEALTHCARE.app.modules.damage_reports.models import WarehouseDamageReport
    from SIERRA_HEALTHCARE.app.modules.shortage_reports.models import WarehouseShortageReport
    key = str(operation_id or '')
    if not re.fullmatch(r'[A-Za-z0-9_.:-]{8,80}', key):
        raise IntercompanyReceivingError('A stable receiving operation identity is required. Refresh the Shipment details.')
    if not isinstance(lines, list) or not lines or len(lines) > 1000:
        raise IntercompanyReceivingError('Enter between 1 and 1,000 source Batch outcome rows.')
    normalized = []; seen = set()
    for value in lines:
        if not isinstance(value, dict):
            raise IntercompanyReceivingError('Invalid Batch receipt row.')
        bid = _id(value.get('shipment_line_batch_id'), 'incoming Batch ID')
        if bid in seen:
            raise IntercompanyReceivingError('The same incoming Batch cannot be submitted twice.')
        seen.add(bid)
        good = _qty(value.get('good_qty'), 'Good Quantity', zero=True)
        damage = _qty(value.get('damage_qty'), 'Damaged Quantity', zero=True)
        missing = _qty(value.get('missing_qty'), 'Missing Quantity', zero=True)
        allocations = value.get('allocations') or []
        if not isinstance(allocations, list) or len(allocations) > 500:
            raise IntercompanyReceivingError('Invalid destination Location allocation rows.')
        allocation_ids = set(); placements = []; total = 0
        for allocation in allocations:
            lid = _id(allocation.get('location_id'), 'Healthcare Location ID')
            quantity = _qty(allocation.get('quantity'), 'Placement Quantity')
            if lid in allocation_ids:
                raise IntercompanyReceivingError('A Location may be selected once within each received Batch.')
            allocation_ids.add(lid); total += quantity; placements.append({'location_id': lid, 'quantity': quantity})
        if total > good:
            raise IntercompanyReceivingError('Allocated Quantity cannot exceed the received Good Quantity.')
        if not good + damage + missing:
            continue
        if good + damage + missing > 9223372036854775807:
            raise IntercompanyReceivingError('Accounted quantity exceeds the supported range.')
        reason = _clean(value.get('damage_remarks')) or None
        if damage and not reason:
            raise IntercompanyReceivingError('Enter a damage reason for every Damaged Quantity.')
        if reason and len(reason) > 2000:
            raise IntercompanyReceivingError('Damage reason must contain at most 2,000 characters.')
        normalized.append({**receipt_flavours.selected(value, good, IntercompanyReceivingError),
            'batch_id': bid, 'good': good, 'damage': damage, 'missing': missing,
            'reason': reason, 'allocations': sorted(placements, key=lambda entry: entry['location_id'])})
    if not normalized:
        raise IntercompanyReceivingError('Enter at least one positive Good, Damaged or Missing quantity.')
    normalized.sort(key=lambda value: value['batch_id'])
    digest = _digest({'handover_id': str(handover_id), 'actor_id': str(actor_id), 'warehouse_id': str(warehouse_id),
        'sfda_status': sfda_status or None, 'route_version': str(expected_route_version), 'rows': normalized})
    try:
        row = _load(handover_id, lock=True); _active_receiving(row, actor_id, expected_route_version)
        replay = db.session.scalar(select(IncomingReceiptOperation).where(IncomingReceiptOperation.handover_id == row.id,
            IncomingReceiptOperation.operation_id == key))
        if replay:
            if replay.payload_sha256 != digest or replay.actor_id != actor_id:
                raise IntercompanyReceivingError('This receiving operation was already saved with different values. Refresh before starting another receipt.')
            event_id = row.last_sync_event_id
            result = {'receipt_ids': replay.receipt_ids, 'inbound_receipt_id': str(replay.inbound_receipt_id), 'replayed': True}
            db.session.commit()
        else:
            revisions, current_version, source_ids = _batch_state(row)
            if revisions or batch_version is not None:
                receipt_splits.check(batch_version, current_version)
            from . import evidence
            proof = evidence.claim('incoming',handover_id,actor_id,evidence_id,
                dict(lines=lines,warehouse_id=warehouse_id,sfda_status=sfda_status,
                     expected_route_version=expected_route_version,operation_id=operation_id,batch_version=batch_version),
                any(r['damage']>0 for r in normalized))
            if row.warehouse_id != _id(warehouse_id, 'receiving Warehouse ID'):
                raise IntercompanyReceivingError('Receiving must remain in the Warehouse locked at Arrival Confirmation.')
            warehouse = db.session.scalar(select(Warehouse).where(Warehouse.id == row.warehouse_id, Warehouse.is_active.is_(True)).with_for_update())
            if warehouse is None:
                raise IntercompanyReceivingError('The receiving Warehouse is inactive.')
            selected_ids = [value['batch_id'] for value in normalized]
            batches = {batch.id: batch for batch in db.session.scalars(select(IncomingShipmentBatch)
                .join(IncomingShipmentLine).where(IncomingShipmentLine.handover_id == row.id, IncomingShipmentBatch.id.in_(selected_ids))
                .order_by(IncomingShipmentBatch.id).with_for_update(of=IncomingShipmentBatch))}
            if set(batches) != set(selected_ids):
                raise IntercompanyReceivingError('A selected Batch does not belong to this active incoming shipment.')
            by_line = {line.id: line for line in row.lines}
            total_before = _batch_totals([batch.id for line in row.lines for batch in line.batches])
            item_ids = {line.destination_item_id for line in row.lines}
            if None in item_ids:
                raise IntercompanyReceivingError(ARRIVAL_MAPPING_ERROR)
            locked_items = {item.id: item for item in db.session.scalars(select(Item).options(joinedload(Item.supplier), joinedload(Item.item_type_master))
                .where(Item.id.in_(item_ids)).order_by(Item.id).with_for_update(of=Item).execution_options(populate_existing=True))}
            profiles = {profile.item_id: profile for profile in db.session.scalars(select(ItemReceivingUnit).options(joinedload(ItemReceivingUnit.unit))
                .where(ItemReceivingUnit.item_id.in_(item_ids)))}
            choices = receipt_flavours.locked_choices(item_ids)
            for line in row.lines:
                item = locked_items.get(line.destination_item_id)
                if item is None:
                    raise IntercompanyReceivingError(ARRIVAL_MAPPING_ERROR)
                issue = _master_problem(line.source_snapshot, item, profiles.get(item.id), item.supplier)
                if issue:
                    raise IntercompanyReceivingError(f'{line.source_snapshot.get("code")}: {issue[1]}')
            for value in normalized:
                batch = batches[value['batch_id']]
                remaining = batch.quantity - total_before.get(batch.id, {}).get('accounted', 0)
                if value['good'] + value['damage'] + value['missing'] > remaining:
                    raise IntercompanyReceivingError(f'Batch {batch.batch_number} has only {remaining:,} unreceived units. Refresh the physical receipt quantities.')
            effective_sfda = normalize_sfda_status(row.sfda_status if row.sfda_status in {'CLEARED', 'PENDING'} else sfda_status)
            unallocated = ensure_unallocated_location(warehouse_id=warehouse.id, actor_id=actor_id, lock=True)
            inbound = InboundReceipt(receipt_ref=next_serial_reference('INB', pad=6), source_type='PURCHASE', incoming_handover_id=row.id,
                status='AWAITING_ALLOCATION' if any(value['good'] for value in normalized) else 'ALLOCATED', created_by=actor_id)
            db.session.add(inbound); db.session.flush()
            created = []; sync = []; placement_rows = []
            for value in normalized:
                batch = batches[value['batch_id']]; line = by_line[batch.line_id]
                good, damage, missing = value['good'], value['damage'], value['missing']
                accounted = good + damage + missing
                receipt = WarehouseReceipt(receipt_ref=next_serial_reference('RCV', pad=6), purchase_order_id=None,
                    incoming_batch_id=batch.id, received_qty=accounted, accepted_qty=good, missing_qty=missing,
                    batch=batch.batch_number, mfg_date=batch.mfg_date, exp_date=batch.exp_date,
                    sfda_status=effective_sfda, created_by=actor_id, created_at=utcnow())
                db.session.add(receipt); db.session.flush()
                inbound_line = InboundReceiptLine(inbound_receipt_id=inbound.id, item_id=line.destination_item_id,
                    warehouse_receipt_id=receipt.id, received_qty=accounted, good_qty=good, damage_qty=damage,
                    missing_qty=missing, damage_remarks=value['reason'])
                db.session.add(inbound_line); db.session.flush()
                if good:
                    inventory, _ = create_receipt_in_transaction(actor_id=actor_id, item_id=line.destination_item_id,
                        flavour_id=value.get("flavour_id"), _flavour_choices=choices,
                        allocations=[{'location_id': unallocated.id, 'quantity': good}], batch=batch.batch_number,
                        received_qty=good, mfg_date=batch.mfg_date, exp_date=batch.exp_date, sfda_status=effective_sfda)
                    inventory.warehouse_receipt_id = receipt.id; receipt.inventory_receipt_id = inventory.id
                    inbound_batch = InboundReceiptBatch(inbound_receipt_line_id=inbound_line.id, batch=batch.batch_number,
                        quantity=good, mfg_date=batch.mfg_date, exp_date=batch.exp_date, warehouse_receipt_id=receipt.id, inventory_receipt_id=inventory.id)
                    db.session.add(inbound_batch); db.session.flush()
                    if value['allocations']:
                        placement_rows.append((inbound_line, inbound_batch, value['allocations']))
                    record_stock_activity(receipt=inventory, activity_type='WAREHOUSE_RECEIPT',
                        reason=f'Life Shipment {row.source_reference} / {receipt.receipt_ref} → {warehouse.warehouse_code} - Unallocated',
                        actor_id=actor_id, old_quantity=0, new_quantity=good, quantity_in=good, to_location_id=unallocated.id,
                        metadata={'source_workspace': 'life', 'source_instance': row.source_instance,
                            'source_shipment_id': row.source_shipment_id, 'source_shipment_line_id': line.source_line_id,
                            'source_batch_id': source_ids[batch.id], 'incoming_handover_id': row.id, 'incoming_batch_id': batch.id,
                            'route_version': row.route_version, 'warehouse_receipt_id': receipt.id, 'flavour_id':inventory.flavour_id,
                            'inbound_receipt_id': inbound.id, 'inbound_batch_id': inbound_batch.id, 'warehouse_id': warehouse.id})
                if damage:
                    report = WarehouseDamageReport(damage_ref=next_serial_reference('DMG', pad=6), warehouse_receipt_id=receipt.id,
                        inbound_receipt_line_id=inbound_line.id, item_id=line.destination_item_id, damage_qty=damage,
                        remarks=value['reason'], reported_by=actor_id)
                    db.session.add(report); db.session.flush()
                    add_audit_event(module='damage_reports', action='incoming_shipment_damage', summary='Damaged quantity recorded against the exact incoming Life shipment Batch.',
                        entity_type='warehouse_damage_report', entity_id=report.id, reference=report.damage_ref, actor_id=actor_id,
                        metadata={'incoming_batch_id': batch.id, 'warehouse_receipt_id': receipt.id, 'quantity': damage, 'reason': value['reason']})
                if missing:
                    report = WarehouseShortageReport(shortage_ref=next_serial_reference('SHR', pad=6), source_type='PURCHASE',
                        incoming_batch_id=batch.id, warehouse_receipt_id=receipt.id, inbound_receipt_id=inbound.id,
                        inbound_receipt_line_id=inbound_line.id, item_id=line.destination_item_id, expected_qty=accounted,
                        good_qty=good, damage_qty=damage, missing_qty=missing, recorded_by=actor_id)
                    db.session.add(report); db.session.flush()
                    add_audit_event(module='shortage_reports', action='incoming_shipment_shortage', summary='Missing quantity recorded against the exact incoming Life shipment Batch.',
                        entity_type='warehouse_shortage_report', entity_id=report.id, reference=report.shortage_ref, actor_id=actor_id,
                        metadata={'incoming_batch_id': batch.id, 'warehouse_receipt_id': receipt.id, 'quantity': missing})
                created.append(receipt)
                sync.append(_receipt_sync(row, receipt, batch, line, source_ids[batch.id]))
            db.session.flush()
            for inbound_line, inbound_batch, allocations in placement_rows:
                _place_purchase_batches_from_unallocated(inbound=inbound, line=inbound_line, actor_id=actor_id,
                    raw_rows=[{'batch_id': inbound_batch.id, 'allocations': allocations}], commit=False)
            _refresh_inbound_allocation_status(inbound)
            row.receiving_version += 1; row.updated_at = utcnow()
            accounted_total = sum(value.get('accounted', 0) for value in total_before.values()) + sum(r.received_qty for r in created)
            if accounted_total == sum(line.quantity for line in row.lines):
                row.physical_status = 'RECEIVED_IN_WAREHOUSE'
            elif accounted_total > sum(line.quantity for line in row.lines):
                raise IntercompanyReceivingError('Shipment receiving quantity exceeded its authoritative source total. Nothing was committed.')
            payload = {**_authorization_payload(row, actor_id), 'receiving_version': str(row.receiving_version), 'receipts': sync}
            event_id = enqueue(db.session(), 'shipment.receiving_progress', payload,
                aggregate=f'incoming:{row.source_instance}:{row.source_shipment_id}', operation_id=f'receipt:{row.id}:{key}')
            row.last_sync_event_id = event_id
            receipt_ids = [str(receipt.id) for receipt in created]
            db.session.add(IncomingReceiptOperation(handover_id=row.id, operation_id=key, payload_sha256=digest,
                receipt_ids=receipt_ids, inbound_receipt_id=inbound.id, actor_id=actor_id))
            add_audit_event(module='warehouse_receipt', action='incoming_shipment_received', summary='Life shipment quantities received exclusively into Healthcare through the canonical receiving ledger.',
                entity_type='inbound_receipt', entity_id=inbound.id, reference=inbound.receipt_ref, actor_id=actor_id,
                metadata={'incoming_handover_id': row.id, 'source_instance': row.source_instance,
                    'source_shipment_id': row.source_shipment_id, 'route_version': row.route_version,
                    'receiving_version': row.receiving_version, 'warehouse_id': warehouse.id,
                    'receipt_ids': receipt_ids, 'outcomes': sync, 'synchronization_event': event_id})
            result = {'receipt_ids': receipt_ids, 'inbound_receipt_id': str(inbound.id), 'replayed': False}
            evidence.link(proof,inbound=inbound.id)
            db.session.commit()
    except Exception:
        db.session.rollback(); raise
    # The receipt and its signed outbox command committed together. A failure
    # in immediate delivery can only defer that command, never undo receipt.
    try:
        delivery = deliver_event(event_id) if event_id else {'pending': False}
    except Exception:
        from flask import current_app
        current_app.logger.exception('Committed receipt awaiting signed delivery for handover %s', handover_id)
        delivery = {'pending': True}
    db.session.expire_all()
    return {**result, 'synchronization_pending': delivery.get('pending', False)}


def validate_incoming_inventory_line(inbound, line):
    """Authoritative PURCHASE placement guard for exact external source lineage."""
    from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt
    from SIERRA_HEALTHCARE.app.modules.shipments.models import WarehouseReceipt
    found = db.session.scalar(select(WarehouseReceipt.id).join(IncomingShipmentBatch,
        IncomingShipmentBatch.id == WarehouseReceipt.incoming_batch_id).join(IncomingShipmentLine,
        IncomingShipmentLine.id == IncomingShipmentBatch.line_id).join(IncomingShipment,
        IncomingShipment.id == IncomingShipmentLine.handover_id).join(InventoryReceipt,
        InventoryReceipt.id == WarehouseReceipt.inventory_receipt_id).where(
            WarehouseReceipt.id == line.warehouse_receipt_id, IncomingShipment.id == inbound.incoming_handover_id,
            IncomingShipment.status == 'ACTIVE', IncomingShipment.arrival_authorization.is_not(None),
            IncomingShipment.physical_status.in_(('ARRIVED_AT_WAREHOUSE', 'RECEIVED_IN_WAREHOUSE')),
            IncomingShipmentLine.destination_item_id == line.item_id, InventoryReceipt.item_id == line.item_id,
            InventoryReceipt.warehouse_receipt_id == WarehouseReceipt.id,
            WarehouseReceipt.purchase_order_id.is_(None), WarehouseReceipt.shipment_id.is_(None),
            InventoryReceipt.purchase_order_id.is_(None), InventoryReceipt.shipment_id.is_(None)))
    if found is None:
        raise IntercompanyReceivingError('Incoming receipt lineage does not authorize physical placement. No stock was recreated.')


def incoming_payload(handover_id, *, actor_id):
    from SIERRA_HEALTHCARE.app.modules.shipments.models import SHIPMENT_STATUS_LABELS
    from SIERRA_HEALTHCARE.app.modules.inventory.sfda import sfda_status_label
    from .services import current_unallocated_by_inventory
    from .routes import _receipt_history
    from ..items.excel_units import display
    actor = _actor(actor_id, permission='warehouse_receipt')
    row = _load(handover_id); receipts = _receipt_rows(row.id)
    _, batch_version, source_ids = _batch_state(row)
    by_batch = _batch_totals([batch.id for line in row.lines for batch in line.batches])
    by_line = {}; by_batch_receipts = {}
    for receipt in receipts:
        by_batch_receipts.setdefault(receipt.incoming_batch_id, []).append(receipt)
        by_line.setdefault(receipt.incoming_batch.line_id, []).append(receipt)
    verification = row.verification or {'items': [], 'ready': False, 'status': 'VERIFICATION_PENDING'}
    queued = db.session.scalar(select(IntercompanyOutbox).where(IntercompanyOutbox.event_id == row.arrival_request_event_id)) if row.arrival_request_event_id else None
    sync = db.session.scalar(select(IntercompanyOutbox).where(IntercompanyOutbox.event_id == row.last_sync_event_id)) if row.last_sync_event_id else None
    pending_arrival = row.status == 'ACTIVE' and row.physical_status == 'CLEARED_FROM_PORT'
    can_edit = module_permissions(actor, 'warehouse_receipt').edit
    pending_live = current_unallocated_by_inventory(receipts)
    total = sum(line.quantity for line in row.lines); accounted = sum(receipt.received_qty for receipt in receipts)
    good = sum(receipt.accepted_qty for receipt in receipts); missing = sum(receipt.missing_qty or 0 for receipt in receipts)
    damage = accounted - good - missing; unallocated = sum(pending_live.values())
    status = 'AWAITING_WAREHOUSE_ARRIVAL' if pending_arrival else 'AWAITING_RECEIPT' if accounted < total else 'AWAITING_ALLOCATION' if unallocated else 'ALLOCATED'
    label = {'AWAITING_WAREHOUSE_ARRIVAL': 'Awaiting Warehouse Arrival', 'AWAITING_RECEIPT': 'Awaiting Receipt', 'AWAITING_ALLOCATION': 'Awaiting Allocation', 'ALLOCATED': 'Allocated'}[status]
    error = ('This receiving handover was withdrawn. The Shipment is routed to another destination; refresh the Warehouse Receipt queue.'
        if row.status != 'ACTIVE' else row.arrival_error or (queued.last_error if queued and not queued.acknowledged_at else None))
    if row.status != 'ACTIVE':
        status, label = 'WITHDRAWN', 'Receiving handover withdrawn'
    line_rows = []
    choices = receipt_flavours.line_choices(line.destination_item_id for line in row.lines) if can_edit else {}
    for line in row.lines:
        local_receipts = by_line.get(line.id, []); line_accounted = sum(receipt.received_qty for receipt in local_receipts)
        snapshot = line.source_snapshot or {}
        unit = _unit(snapshot.get('uom'))
        receipt_unit = (display(unit['code']) if unit and unit['kind'] == 'STANDARD' else
                        (unit['symbol'] or unit['name']) if unit else 'units')
        line_rows.append({'id': str(line.id), 'purchase_order_id': None, 'purchase_order_line_id': None,
            'source_purchase_order_id': str(line.source_purchase_order_id), 'source_purchase_order_line_id': str(line.source_purchase_order_line_id),
            'po_ref': line.source_po_reference, 'po_line': line.source_po_line,
            'item_id': str(line.destination_item_id) if line.destination_item_id else None,
            'flavours': choices.get(line.destination_item_id),
            'source_item_id': str(line.source_item_id), 'item_code': line.item.item_code if line.item else snapshot.get('code', ''),
            'item_name': line.item.item_name if line.item else snapshot.get('name', ''),
            'nupco_code': line.item.nupco_code if line.item else snapshot.get('nupco_code', ''),
            'source_uom': snapshot.get('uom'), 'receipt_uom': receipt_unit,
            'shipment_qty': str(line.quantity), 'accounted_qty': str(line_accounted),
            'good_received_qty': str(sum(receipt.accepted_qty for receipt in local_receipts)),
            'damage_qty': str(sum(receipt.damage_qty for receipt in local_receipts)),
            'missing_qty': str(sum(receipt.missing_qty or 0 for receipt in local_receipts)),
            'remaining_qty': str(max(0, line.quantity - line_accounted)),
            'can_receive': bool(can_edit and row.status == 'ACTIVE' and row.physical_status == 'ARRIVED_AT_WAREHOUSE' and line_accounted < line.quantity),
            'batches': [{'id': str(batch.id), 'batch_ref': f'ICB-{batch.id}', 'batch_number': batch.batch_number,
                'mfg_date': batch.mfg_date.isoformat(), 'exp_date': batch.exp_date.isoformat(),
                'qty': str(max(0, batch.quantity - by_batch.get(batch.id, {}).get('accounted', 0))),
                'original_qty': str(batch.quantity), 'received_qty': str(by_batch.get(batch.id, {}).get('accounted', 0)),
                'received': by_batch.get(batch.id, {}).get('accounted', 0) >= batch.quantity,
                'source_batch_id': str(source_ids[batch.id]) if source_ids[batch.id] else None,
                'correct_url': f'/warehouse-receipts/intercompany/{row.id}/batches/{batch.id}/correct' if not by_batch.get(batch.id, {}).get('accounted', 0) else None}
                for batch in line.batches],
            'batch_add_url': f'/warehouse-receipts/intercompany/{row.id}/lines/{line.id}/batches',
            'receipts': _receipt_history(local_receipts, live_unallocated=pending_live)})
    return {'kind': 'intercompany', 'incoming_id': str(row.id), 'id': str(row.id), 'shipment_ref': row.source_reference,
        'dispatch_ref': row.dispatch_reference, 'po_ref': ' · '.join(dict.fromkeys(line.source_po_reference for line in row.lines)),
        'po_refs': list(dict.fromkeys(line.source_po_reference for line in row.lines)),
        'supplier_name': ' · '.join(dict.fromkeys(str((line.source_snapshot.get('supplier') or {}).get('name') or '') for line in row.lines)),
        'bl_number': row.bl_number, 'container_number': row.container_number, 'status': row.physical_status,
        'status_label': SHIPMENT_STATUS_LABELS.get(row.physical_status, row.physical_status),
        'shipment_status_label': SHIPMENT_STATUS_LABELS.get(row.physical_status, row.physical_status),
        'shipped_qty': str(total), 'shipment_qty': str(total), 'accounted_qty': str(accounted), 'good_received_qty': str(good),
        'damage_qty': str(damage), 'missing_qty': str(missing), 'remaining_qty': str(max(0, total - accounted)),
        'pending_allocation_qty': str(unallocated), 'actual_warehouse_arrival_date': row.arrival_date.isoformat() if row.arrival_date else '',
        'warehouse_arrival_date': row.arrival_date.isoformat() if row.arrival_date else None,
        'cleared_from_port_date': row.cleared_from_port_date.isoformat(), 'sfda_status': row.sfda_status,
        'sfda_status_label': sfda_status_label(row.sfda_status), 'receipt_sfda_status': receipts[-1].sfda_status if receipts else None,
        'receipt_sfda_status_label': sfda_status_label(receipts[-1].sfda_status) if receipts else 'Not Recorded',
        'port_sfda_status': row.sfda_status, 'port_sfda_status_label': sfda_status_label(row.sfda_status),
        'fully_accounted': accounted == total,
        'sfda_selection_required': bool(accounted < total and row.sfda_status not in {'CLEARED', 'PENDING'} and any(line['can_receive'] for line in line_rows)),
        'can_confirm_arrival': bool(can_edit and pending_arrival and verification.get('ready')),
        'can_retry_arrival': bool(can_edit and pending_arrival and queued and not queued.acknowledged_at),
        'arrival_operation_id': row.arrival_operation_id, 'arrival_request': row.arrival_request_payload,
        'arrival_pending': pending_arrival, 'arrival_block_reason': error or (ARRIVAL_MAPPING_ERROR if not verification.get('ready') else ''),
        'can_receive': any(line['can_receive'] for line in line_rows), 'next_action': 'CONFIRM_ARRIVAL' if pending_arrival else 'RECEIVE' if row.status == 'ACTIVE' and accounted < total and can_edit else 'VIEW',
        'allow_partial': True, 'batch_version': batch_version, 'routing_version': str(row.route_version), 'manifest_version': str(row.receiving_version),
        'verification': verification, 'receiving_status': status, 'receiving_status_label': label,
        'warehouse_id': str(row.warehouse_id) if row.warehouse_id else None,
        'synchronization_pending': bool(sync and not sync.acknowledged_at),
        'arrival_url': f'/warehouse-receipts/intercompany/{row.id}/arrival', 'receive_url': f'/warehouse-receipts/intercompany/{row.id}/receive',
        'details_url': f'/warehouse-receipts/intercompany/{row.id}/details', 'lines': line_rows,
        'receipts': _receipt_history(receipts, live_unallocated=pending_live),
        'steps': [{'key': 'PORT', 'label': 'Cleared from Port', 'done': True, 'date': row.cleared_from_port_date.isoformat()},
            {'key': 'ARRIVAL', 'label': 'Arrived in Warehouse', 'done': row.arrival_date is not None, 'date': row.arrival_date.isoformat() if row.arrival_date else ''},
            {'key': 'RECEIVED', 'label': 'Received in Warehouse', 'done': row.physical_status == 'RECEIVED_IN_WAREHOUSE', 'date': ''}],
        'warehouses': [{'id': str(warehouse.id), 'code': warehouse.warehouse_code, 'name': warehouse.warehouse_name}
            for warehouse in db.session.scalars(select(Warehouse).where(Warehouse.is_active.is_(True)).order_by(Warehouse.warehouse_code, Warehouse.id))]}

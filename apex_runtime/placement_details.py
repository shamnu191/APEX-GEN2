"""Page-scoped read model for the two independent Pending Allocation queues.

Resolve only local keys carried by a received line. Never expand an order into
its other items or use a remote numeric ID to look up a local record.
"""
from importlib import import_module

from sqlalchemy import select, text, tuple_


def _labels(values):
    return ' · '.join(dict.fromkeys(str(v).strip() for v in values if v and str(v).strip()))


def _rows(session, model, ids, *fields):
    keys = set(ids) - {None}
    if not keys:
        return {}
    return {row.id: row for row in session.execute(select(model.id, *fields).where(model.id.in_(keys)))}


def issued_units(keys):
    """Lookup a frozen selling unit only when the original order was amended."""
    if not keys:
        return {}
    from SIERRA_HEALTHCARE.app.extensions import db
    from SIERRA_HEALTHCARE.app.modules.procurement.models import FactoryIssuedUnit as Unit
    return {(po, item): unit for po, item, unit in db.session.execute(
        select(Unit.po_id, Unit.item_id, Unit.unit)
        .where(tuple_(Unit.po_id, Unit.item_id).in_(keys)))}


def unit_label(unit):
    return {'KGM':'KG','GRM':'Grams','MLT':'ML','H87': 'PCS', 'XCT': 'Carton', 'XPK': 'Pack', 'XBX': 'Box'}.get(unit, unit or '')


def placement_details(lines, *, life=False, factory_refs=None, factory_units=None, life_placement_ids=()):
    if not lines:
        return {}
    app = ('SIERRA_LIFE' if life else 'SIERRA_HEALTHCARE') + '.app.'
    session = import_module(app + 'extensions').db.session
    procurement = import_module(app + 'modules.procurement.models')
    shipments = import_module(app + 'modules.shipments.models')
    supplier = import_module(app + 'modules.suppliers.models').Supplier
    po, response = procurement.PurchaseOrder, procurement.SupplierResponse
    dispatch = procurement.PurchaseOrderDispatch
    wr, shipment = shipments.WarehouseReceipt, shipments.Shipment

    # A shipment may cover several POs and several receipts per inbound line.
    # Prefer its specific line and linked lots over the optional header PO.
    receipt_ids = {line.id: tuple(dict.fromkeys(x for x in (
        line.warehouse_receipt_id, *(b.warehouse_receipt_id for b in line.batches)) if x))
        for line in lines}
    receipts = _rows(session, wr, (i for ids in receipt_ids.values() for i in ids),
                     wr.receipt_ref, wr.purchase_order_id, wr.purchase_order_line_id,
                     wr.dispatch_id, wr.shipment_id)
    keys = {}
    for line in lines:
        inbound, sl = line.receipt, line.shipment_line
        rows = [receipts[i] for i in receipt_ids[line.id] if i in receipts]
        def first(field):
            return next((getattr(row, field) for row in rows if getattr(row, field)), None)
        keys[line.id] = (
            (sl and sl.purchase_order_id) or first('purchase_order_id') or inbound.purchase_order_id,
            (sl and sl.purchase_order_line_id) or line.purchase_order_line_id or first('purchase_order_line_id'),
            (sl and sl.shipment_id) or first('shipment_id') or inbound.shipment_id,
            first('dispatch_id') or inbound.dispatch_id,
            _labels(row.receipt_ref for row in rows))
    orders = {}
    po_ids = {key[0] for key in keys.values()} - {None}
    if po_ids:
        orders = {row.id: row for row in session.execute(
            select(po.id, po.po_ref, po.supplier_name_snapshot, supplier.name, response.supplier_reference)
            .select_from(po).outerjoin(supplier, supplier.id == po.supplier_id)
            .outerjoin(response, response.purchase_order_id == po.id).where(po.id.in_(po_ids)))}
    shipped = _rows(session, shipment, (key[2] for key in keys.values()),
                    shipment.shipment_ref, shipment.dispatch_id)
    dispatches = _rows(session, dispatch, {key[3] for key in keys.values()} |
                        {row.dispatch_id for row in shipped.values()}, dispatch.dispatch_ref)
    raw, signed, frozen = {}, {}, {}
    if life:
        ids = [line.id for line in lines if line.receipt.source_type == 'RAW_TRANSFER']
        if ids:
            raw = {row.inbound_line_id: row for row in session.execute(text("""
                SELECT p.inbound_line_id, d.reference AS dispatch_ref, r.reference AS request_ref,
                       rc.reference AS receipt_ref
                  FROM raw_parts p JOIN raw_receipts rc ON rc.id = p.receipt_id
                  JOIN raw_dispatches d ON d.id = rc.dispatch_id JOIN raw_requests r ON r.id = d.request_id
                 WHERE p.inbound_line_id = ANY(:ids)
            """), {'ids': ids})}
    else:
        from SIERRA_HEALTHCARE.app.modules.procurement.factory_progress import life_line_references
        frozen = issued_units({(keys[line.id][0], line.item_id) for line in lines if keys[line.id][0]})
        signed = life_line_references({key[1] for key in keys.values() if key[1]})

    details = {}
    for line in lines:
        po_id, po_line_id, shipment_id, dispatch_id, receipt_ref = keys[line.id]
        order, ship = orders.get(po_id), shipped.get(shipment_id)
        dsp = dispatches.get(dispatch_id or (ship and ship.dispatch_id))
        source = line.receipt.source_type
        supplier_name = (order and (order.supplier_name_snapshot or order.name)) or ''
        label = {'DIRECT': 'Direct Stock', 'RAW_TRANSFER': 'Healthcare Raw Material Transfer',
                 'FACTORY': 'Factory QA Release'}.get(source, 'International Purchase' if ship else 'Purchase Receipt')
        if line.id in life_placement_ids or po_line_id in signed:
            label = 'Sierra Life'
            supplier_name = supplier_name or 'Sierra Life'
        unit = ((factory_units or {}).get(line.id) or line.item.uom_display) if life else (
            line.stock_uom or line.item.stock_uom or 'UOM pending')
        info = dict(source=label, supplier=supplier_name,
                    supplier_ref=(order and order.supplier_reference) or '',
                    po_ref=(order and order.po_ref) or '', shipment_ref=(ship and ship.shipment_ref) or '',
                    dispatch_ref=(dsp and dsp.dispatch_ref) or '', receipt_ref=receipt_ref, request_ref='',
                    life_ref=signed.get(po_line_id) or _labels((factory_refs or {}).get(line.id, ())),
                    unit=unit_label(unit))
        if line.id in raw:
            transfer = raw[line.id]
            info.update(supplier='Sierra Healthcare', request_ref=transfer.request_ref,
                        dispatch_ref=transfer.dispatch_ref, receipt_ref=transfer.receipt_ref)
        if not life and line.receipt.incoming_handover_id:
            handover = line.receipt.incoming_handover
            batch = line.warehouse_receipt and line.warehouse_receipt.incoming_batch
            if handover:
                info.update(shipment_ref=handover.source_reference or '', dispatch_ref=handover.dispatch_reference or '')
            if batch and batch.line:
                info.update(po_ref=batch.line.source_po_reference or '')
        details[line.id] = info
    return details

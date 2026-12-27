from flask import abort
from sqlalchemy import select
from apex_runtime.documents.registry import Field, Module, Owner
from ...core.security import module_permissions
from ...extensions import db


def shipment(user, pk):
    from .queries import warehouse_shipment_by_id_statement
    p=module_permissions(user, 'warehouse_receipt')
    if not p.view:
        abort(403)
    obj=db.session.execute(warehouse_shipment_by_id_statement(pk)).scalar_one_or_none() or abort(404)
    return Owner(obj.shipment_ref, p.edit, obj.created_at)


DOCUMENTS = (Module('receipts', 'Warehouse Receipt', 'shipments', shipment, (
    Field('evidence', 'Receipt'), Field('attachments', 'Attachments', generic=True))),)

def physical(user, pk):
    from .evidence import owner
    return owner(user, pk)


DOCUMENTS += (Module('physical', 'Receipt and Damage Evidence', 'physical_evidence', physical,
    (Field('receipt','Receipt attachment'), Field('damage','Receipt damage attachment'),
     Field('issue_damage','Inventory damage attachment')),
    action='Verify during posting', blueprints=('damage_samples','damage_reports','local_factory_receiving')),)


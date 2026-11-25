"""Separate initial supplier issuance from internally recorded PO additions.

Read projections recover documented historical additions without mutating a GET.
Only authorized, parent-locked save/confirmation services append readiness audit.
No email state or issued-version history is fabricated by these helpers.
"""
from sqlalchemy import and_, or_, case, select, exists, func
from SIERRA_HEALTHCARE.app.extensions import db
from .models import PurchaseOrder, PurchaseOrderLine


def effective_issued_version(po):
    return int(po.issued_version or (1 if po.email_status == 'SENT' else 0))


def line_is_issued(po, line):
    return int(line.added_version or 1) <= effective_issued_version(po)


def recorded_addition_condition(po=PurchaseOrder, line=PurchaseOrderLine):
    from .amendment_models import PurchaseOrderAmendment, PurchaseOrderAmendmentLine
    from SIERRA_HEALTHCARE.app.core.models import AuditEvent
    from SIERRA_HEALTHCARE.app.modules.suppliers.models import Supplier
    amendment = exists(select(1).select_from(PurchaseOrderAmendmentLine)
        .join(PurchaseOrderAmendment,PurchaseOrderAmendment.id==PurchaseOrderAmendmentLine.amendment_id)
        .where(PurchaseOrderAmendmentLine.purchase_order_line_id==line.id,
            PurchaseOrderAmendmentLine.item_id==line.item_id,
            PurchaseOrderAmendment.purchase_order_id==po.id,
            PurchaseOrderAmendment.document_version==line.added_version).correlate(po,line))
    update = exists(select(1).select_from(AuditEvent).where(
        AuditEvent.module=='procurement',AuditEvent.action=='purchase_order_updated',
        AuditEvent.entity_type=='purchase_order',AuditEvent.entity_id==po.id,
        AuditEvent.event_metadata['document_version'].as_integer()==line.added_version,
        AuditEvent.event_metadata.contains(func.jsonb_build_object('changes',func.jsonb_build_array(
            func.jsonb_build_object('line_id',line.id,'item_id',line.item_id,'action','ADD'))))).correlate(po,line))
    external = exists(select(1).select_from(Supplier).where(Supplier.id==po.supplier_id,~Supplier.name.ilike('%sierra%')).correlate(po))
    return and_(or_(po.issued_version>0,po.email_status=='SENT'),external,
        line.purchase_order_id==po.id,line.added_version>1,line.added_version<=po.document_version,
        line.procurement_route=='INTERNATIONAL',or_(amendment,update))


def confirmation_ready_condition(po=PurchaseOrder,line=PurchaseOrderLine):
    issued = case((po.issued_version>0,po.issued_version),(po.email_status=='SENT',1),else_=0)
    return or_(line.added_version<=issued,recorded_addition_condition(po,line))


def ready_line_ids(po):
    return set(db.session.scalars(select(PurchaseOrderLine.id).join(PurchaseOrder)
        .where(PurchaseOrder.id==po.id,confirmation_ready_condition())))


def record_internal_additions(po,actor_id,line_ids,*,source):
    """Caller authorizes and holds the canonical PO lock; caller owns commit."""
    from SIERRA_HEALTHCARE.app.core.models import AuditEvent
    from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
    ids=set(int(i) for i in line_ids)
    if not ids:return
    eligible=set(db.session.scalars(select(PurchaseOrderLine.id).join(PurchaseOrder)
        .where(PurchaseOrder.id==po.id,PurchaseOrderLine.id.in_(ids),recorded_addition_condition())))
    for line_id in sorted(eligible):
        prior=db.session.scalar(select(AuditEvent.id).where(AuditEvent.module=='procurement',
            AuditEvent.action=='po_addition_internally_recorded',AuditEvent.entity_type=='purchase_order_line',
            AuditEvent.entity_id==line_id).limit(1))
        if prior is not None:continue
        add_audit_event(module='procurement',action='po_addition_internally_recorded',
            entity_type='purchase_order_line',entity_id=line_id,reference=po.po_ref,actor_id=actor_id,
            summary=f'{po.po_ref}: added line recorded for normal supplier quantity confirmation; no email required.',
            metadata={'purchase_order_id':po.id,'purchase_order_line_id':line_id,'document_version':po.document_version,
                'source':source,'email_changed':False,'supplier_confirmation_created':False})
    db.session.flush()

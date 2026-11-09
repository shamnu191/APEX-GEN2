"""Read-only, allowlisted display of a committed reversal and its original action.
Never exposes arbitrary audit metadata and never grants reversal eligibility.
"""
from sqlalchemy import or_,select
from sqlalchemy.orm import lazyload
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.models import AuditEvent,User
from .models import AdminActionReversal as Reversal
from .policy import LABELS,recorded_changes,ReversalError


def committed_review(event):
    row=db.session.scalar(select(Reversal).where(or_(
        Reversal.original_event_id==event.id,Reversal.reversal_event_id==event.id,
        Reversal.compensation_event_id==event.id)))
    if row is None:
        return None
    actor=db.session.scalar(select(User.username).where(User.id==row.actor_id))
    original=db.session.scalar(select(AuditEvent).options(lazyload('*')).where(AuditEvent.id==row.original_event_id))
    current={}
    if row.handler_key=='PO_TYPE_EDIT':
        from SIERRA_HEALTHCARE.app.modules.po_types.models import POType
        target=db.session.scalar(select(POType).where(POType.id==row.po_type_id))
        if target:current={'name':target.name,'background_color':target.background_color,'is_active':target.is_active}
        labels={key:LABELS[key] for key in ('name','background_color','is_active')}
    elif row.handler_key=='ORDER_ETD_EDIT':
        from SIERRA_HEALTHCARE.app.modules.procurement.models import PurchaseOrder
        target=db.session.scalar(select(PurchaseOrder).options(lazyload('*')).where(PurchaseOrder.id==row.purchase_order_id))
        if target:current={'planned_etd':target.planned_etd.isoformat() if target.planned_etd else None}
        labels={'planned_etd':LABELS['planned_etd']}
    elif row.handler_key=='UNUSED_HOLDING_CREATE':
        from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.models import WarehouseStockHolding
        from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.queries import current_line_balances
        target=db.session.scalar(select(WarehouseStockHolding).options(lazyload('*')).where(WarehouseStockHolding.id==row.holding_id))
        if target:current={'status':target.status,'warehouse_held':sum(int(v['remaining']) for v in current_line_balances(target.id).values())}
        labels={'status':'Holding status','warehouse_held':'Warehouse Held quantity'}
    else:
        labels={}
    before=row.before_values if isinstance(row.before_values,dict) else {}
    after=row.after_values if isinstance(row.after_values,dict) else {}
    # Only explicit handler fields; credentials/unknown snapshot keys are ignored.
    changes=[{'label':label,'before':before.get(key),'after':after.get(key),'current':current.get(key)}
             for key,label in labels.items() if key in before or key in after]
    original_changes=[]
    if original and row.handler_key in {'PO_TYPE_EDIT','ORDER_ETD_EDIT'}:
        try:
            original_changes=[{'label':labels[key],'before':pair['old'],'after':pair['new'],
                'current':current.get(key),'proposed':'— (already reversed)'}
                for key,pair in recorded_changes(original).items() if key in labels]
        except (ReversalError,ValueError,TypeError,KeyError):
            pass  # incomplete historical evidence is never reconstructed
    return {'id':row.id,'actor':actor or 'Historical Admin','created_at':row.created_at,
        'reason':row.reason,'original_event_id':row.original_event_id,
        'reversal_event_id':row.reversal_event_id,'compensation_event_id':row.compensation_event_id,
        'changes':changes,'original_changes':original_changes}

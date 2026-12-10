"""Sales-only submissions; approval is the only path into effective orders."""
from apex_runtime.action_registry import destination as action_destination
import hashlib,json,re
from sqlalchemy import select,func
from sqlalchemy.orm import selectinload,joinedload
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.models import User
from SIERRA_HEALTHCARE.app.core.security import administrator_user_condition, module_permissions
from SIERRA_HEALTHCARE.app.core.references import next_reference
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.delivery_cost_access import delivery_cost_allowed, delivery_cost_item_predicate, item_cost_visibility_predicate
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrder
from SIERRA_HEALTHCARE.app.modules.operations.approval_models import SalesOrderApproval,SalesOrderApprovalLine
from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import scope_for_user,resolve_assignment,sales_profile_for_user
from SIERRA_HEALTHCARE.app.modules.operations.services import OperationsValidationError,required_text,clean_text,parse_quantity,parse_date,parse_price,parse_vat_rate,save_operations_order_add_or_edit
from SIERRA_HEALTHCARE.app.modules.notifications.services import emit_event


def approval_statement(user):
    stmt=select(SalesOrderApproval).options(joinedload(SalesOrderApproval.requester),joinedload(SalesOrderApproval.salesman),
        joinedload(SalesOrderApproval.reviewer),selectinload(SalesOrderApproval.lines).joinedload(SalesOrderApprovalLine.item),
        selectinload(SalesOrderApproval.lines).joinedload(SalesOrderApprovalLine.po_type))
    if not getattr(user,'is_admin',False):
        stmt=stmt.where(SalesOrderApproval.requester_id==user.id)
    if not delivery_cost_allowed(user):
        stmt=stmt.where(~SalesOrderApproval.lines.any(SalesOrderApprovalLine.item.has(delivery_cost_item_predicate())))
    return action_destination((stmt), 'sales_approval', SalesOrderApproval.id, user=user)


def submit_sales_order(payload, actor):
    if not isinstance(payload,dict):raise OperationsValidationError('Invalid Sales Order submission.')
    scope=scope_for_user(actor)
    from SIERRA_HEALTHCARE.app.federation import WORKSPACE
    from apex_runtime.submodule_access import endpoint_access
    if (not scope.restricted or scope.sales_role not in {'SALESMAN','SUPERVISOR'}
            or not module_permissions(actor,'operations_order_tracking').view
            or not endpoint_access(actor, WORKSPACE, 'operations.create_order_tracking_entry', method='POST')):
        raise OperationsValidationError('Your account cannot submit a Sales Order approval request.')
    if sales_profile_for_user(actor) is None:
        raise OperationsValidationError('Your account has no active Sales Profile. Ask an Admin to link your Sales Profile before submitting.')
    # Serialize the authenticated requester’s submissions; repeated clicks cannot race the token lookup.
    db.session.execute(select(User.id).where(User.id==actor.id).with_for_update().execution_options(populate_existing=True)).scalar_one()
    token=str(payload.get('submission_token') or '')
    if not re.fullmatch(r'[A-Za-z0-9_-]{16,64}',token):
        raise OperationsValidationError('A valid submission token is required. Reload the entry page.')
    digest=hashlib.sha256(json.dumps(payload,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    prior=db.session.execute(select(SalesOrderApproval).where(SalesOrderApproval.requester_id==actor.id,SalesOrderApproval.submission_token==token)).scalar_one_or_none()
    if prior:
        if prior.payload_digest!=digest:raise OperationsValidationError('This submission token already belongs to a different request. Reload before submitting new changes.')
        return prior
    if payload.get('existing_lines'):
        raise OperationsValidationError('Save existing-line edits separately before submitting new lines for approval.')
    raw=payload.get('new_lines') or payload.get('lines') or []
    if not isinstance(raw,list) or not 1 <= len(raw) <= 200:
        raise OperationsValidationError('Submit between 1 and 200 item lines.')
    po=required_text(payload.get('po_number'),'PO Number',max_length=120)
    supervisor,salesman,_,_=resolve_assignment({'salesman_user_id':actor.id},actor_user=actor)
    if salesman != actor.id:
        raise OperationsValidationError('Your Sales Profile cannot be resolved to your authenticated account.')
    po_date=parse_date(payload.get('po_date'),'PO Date')
    from .po_classification import entry_mode, type_records, assigned_type, flag_value, is_marketplace_type
    mode = entry_mode(payload)
    masters = type_records([payload.get('po_type_id'), *[
        row.get('po_type_id') for row in raw if isinstance(row,dict) and mode == 'multiple']])
    main_type = assigned_type(payload.get('po_type_id'), masters) if mode == 'single' else None
    po_type_id = main_type.id if main_type else None
    prepared=[]
    requested_numbers=set()
    for n,line in enumerate(raw,1):
        if not isinstance(line,dict):raise OperationsValidationError(f'Line {n} is invalid.')
        try:iid=int(str(line.get('item_id')))
        except (ValueError,TypeError):raise OperationsValidationError(f'Line {n}: select an Item.') from None
        if not 0 < iid <= 9223372036854775807:raise OperationsValidationError('Invalid Item ID.')
        qty=parse_quantity(line.get('quantity'),f'Line {n} Quantity',required=True,positive=True)
        if qty>9223372036854775807:raise OperationsValidationError('Quantity exceeds the supported whole-number range.')
        number=required_text(line.get('line_number') or f'{n*10:05d}',f'Line {n} PO Line',max_length=80)
        if number in requested_numbers:raise OperationsValidationError(f'PO Line {number} appears more than once.')
        requested_numbers.add(number)
        selected_type = assigned_type(line.get('po_type_id') if mode == 'multiple' else po_type_id,
            masters,required=mode == 'multiple',label=f'PO Line {number}')
        from .services import _classification_values
        prepared.append({**_classification_values({**payload, **line}), 'area':clean_text(line.get('area',payload.get('area')),max_length=180), 'item_id':iid,'quantity':qty,'requested_line_number':number,
            'po_type_id': selected_type.id if selected_type else None,
            'schedule_date':parse_date(line.get('schedule_date'),f'Line {n} Schedule Date')})
    ids={r['item_id'] for r in prepared}
    active=set(db.session.execute(select(Item.id).where(Item.id.in_(ids),Item.is_active.is_(True),item_cost_visibility_predicate(actor))).scalars())
    if active!=ids:raise OperationsValidationError('One or more Items are missing, inactive or unavailable to your account.')
    # Existing POs may receive additional lines only after scope validation.
    target=db.session.execute(select(OperationsOrder).where(OperationsOrder.external_po_number==po)).scalar_one_or_none()
    if target:
        if 'marketplace_asn_po' in payload and flag_value(payload['marketplace_asn_po']) != target.marketplace_asn_po:
            raise OperationsValidationError('Changing ASN PO on an existing PO requires authorized Staff access through Edit PO.')
        from SIERRA_HEALTHCARE.app.modules.operations.queries import operations_line_statement
        from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrderLine
        visible=db.session.execute(operations_line_statement({},user=actor).where(OperationsOrderLine.operations_order_id==target.id).limit(1)).scalar_one_or_none()
        if visible is None:raise OperationsValidationError('PO not found or not available to your account.')
        existing_numbers=set(db.session.execute(select(OperationsOrderLine.line_number).where(OperationsOrderLine.operations_order_id==target.id,OperationsOrderLine.line_number.in_(requested_numbers))).scalars())
        if existing_numbers:raise OperationsValidationError('PO line already exists: '+', '.join(sorted(existing_numbers)))
        if po_date and target.po_date and po_date != target.po_date:
            raise OperationsValidationError('PO Date differs from the existing PO. Correct the date before submitting.')
    common={key:clean_text(payload.get(key),max_length=limit) for key,limit in {'area':180,'hospital':300,'delivery_location':300,'hospital_internal_po':180,'tender':180,'moh_code':160,'hospital_code':160,'remarks':4000}.items()}
    req=SalesOrderApproval(request_ref=next_reference('SOR'),requester_id=actor.id,submission_token=token,payload_digest=digest,
        po_number=po,po_date=po_date,operations_order_id=target.id if target else None,supervisor_user_id=supervisor,salesman_user_id=salesman,po_type_id=po_type_id,
        po_type_mode=mode,marketplace_asn_po=bool(target.marketplace_asn_po) if target else (
            flag_value(payload.get('marketplace_asn_po',False)) and any(is_marketplace_type(masters.get(row['po_type_id'])) for row in prepared)),**common)
    db.session.add(req);db.session.flush()
    for n,row in enumerate(prepared,1):
        db.session.add(SalesOrderApprovalLine(approval_id=req.id,position=n,**row))
    admins=list(db.session.execute(select(User.id).where(administrator_user_condition(),User.is_active.is_(True),User.access_status=='ACTIVE')).scalars())
    emit_event(event_code='SALES_ORDER_SUBMITTED',user_ids=admins,message=f'{req.request_ref}: {po} submitted for approval.',source_type='OPERATIONS',
        source_id=req.id,target_action='SALES_ORDER_APPROVAL',event_key=f'sales-order-submitted:{req.id}',reference=req.request_ref,actor_user_id=actor.id)
    add_audit_event(module='operations',action='sales_order_submitted',summary=f'{req.request_ref} submitted; no effective order or commitment created.',
        entity_type='sales_order_approval',entity_id=req.id,actor_id=actor.id,reference=req.request_ref)
    return req


def review_sales_order(request_id,payload,actor):
    if not isinstance(payload,dict):raise OperationsValidationError('Invalid review.')
    if not actor.is_admin or not actor.is_active:raise OperationsValidationError('Only an active Admin may review this request.')
    req=db.session.execute(select(SalesOrderApproval).where(SalesOrderApproval.id==request_id).with_for_update().execution_options(populate_existing=True)).scalar_one_or_none()
    if req is None:raise OperationsValidationError('Approval request not found.')
    action=str(payload.get('action') or '').upper()
    if action not in {'APPROVE','REJECT'}:raise OperationsValidationError('Choose Approve or Reject.')
    # Repeated approval is harmless and returns the original canonical records.
    if req.status=='APPROVED' and action=='APPROVE':return req
    if req.status!='PENDING':raise OperationsValidationError('This request has already been reviewed.')
    if str(payload.get('version'))!=str(req.version):raise OperationsValidationError('The approval request changed. Reload it before reviewing.')
    reason=str(payload.get('remarks') or '').strip()
    if len(reason)>4000 or (action=='REJECT' and not reason):raise OperationsValidationError('Rejection requires remarks (up to 4,000 characters).')
    if action=='APPROVE':
        requester=db.session.get(User,req.requester_id)
        if requester is None or not requester.is_active or requester.access_status!='ACTIVE' or not module_permissions(requester,'operations_order_tracking').view:
            raise OperationsValidationError('Requester access is no longer valid.')
        if sales_profile_for_user(requester) is None or req.salesman_user_id != requester.id:
            raise OperationsValidationError('Requester Sales Profile or ownership is no longer valid.')
        supervisor,salesman,_,_=resolve_assignment({'salesman_user_id':requester.id},actor_user=requester)
        if salesman != req.salesman_user_id or supervisor != req.supervisor_user_id:
            raise OperationsValidationError('Sales assignment changed. Reject and resubmit with the current assignment.')
        # Serialize competing pending requests for this natural PO key before uniqueness revalidation.
        db.session.execute(select(func.pg_advisory_xact_lock(func.hashtextextended('apex:sales-po:'+req.po_number,0))))
        existing=db.session.execute(select(OperationsOrder).where(OperationsOrder.external_po_number==req.po_number)).scalar_one_or_none()
        if (req.operations_order_id is None and existing is not None) or (req.operations_order_id is not None and (existing is None or existing.id!=req.operations_order_id)):
            raise OperationsValidationError('PO identity changed or the PO number already exists. Reject this request and submit corrected lines.')
        if existing is not None:
            from SIERRA_HEALTHCARE.app.modules.operations.queries import operations_line_statement
            from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrderLine
            visible=db.session.execute(operations_line_statement({},user=requester).where(OperationsOrderLine.operations_order_id==existing.id).limit(1)).scalar_one_or_none()
            if visible is None:
                raise OperationsValidationError('The requester no longer has access to this PO. Reject the request and review the current assignment.')
        prices=payload.get('prices') or {}
        if not isinstance(prices,dict) or any(not isinstance(v,dict) for v in prices.values()):raise OperationsValidationError('Invalid price review.')
        new_lines=[]
        for line in req.lines:
            value=prices.get(str(line.id),{})
            price=parse_price(value.get('price_wo_vat'),'Unit Price')
            if price is None:raise OperationsValidationError(f'Line {line.position}: Admin must enter the required unit price.')
            vat=parse_vat_rate(value.get('vat_rate'))
            new_lines.append({'area':line.area,'delivery_mode':line.delivery_mode,'facility_name':line.facility_name,'facility_type_id':line.facility_type_id,'line_number':line.requested_line_number,'item_id':line.item_id,'quantity':line.quantity,'schedule_date':line.schedule_date.isoformat() if line.schedule_date else '',
                'po_type_id':line.po_type_id if line.po_type_id is not None else req.po_type_id,
                'price_wo_vat':str(price),'vat_rate':vat})
            line.price_wo_vat=price;line.vat_rate=vat
        data={k:getattr(req,k) for k in ('po_type_id','supervisor_user_id','salesman_user_id','area','hospital','delivery_location','hospital_internal_po','tender','moh_code','hospital_code','remarks')}
        proposed = {**data,'po_number':req.po_number,'po_date':req.po_date,'new_lines':new_lines,
            'po_type_mode':req.po_type_mode,'marketplace_asn_po':req.marketplace_asn_po}
        # An existing PO's current approved workflow setting remains authoritative
        # if Staff changed it while these additional lines awaited approval.
        if existing is not None:
            proposed.pop('marketplace_asn_po',None)
        result=save_operations_order_add_or_edit(proposed,actor_id=actor.id,actor_user=requester)
        if len(result['created'])!=len(req.lines):raise OperationsValidationError('All proposed lines must be created atomically.')
        for pending,created in zip(req.lines,result['created']):pending.operations_order_line_id=created.id
        req.operations_order_id=result['created'][0].operations_order_id
    req.status='APPROVED' if action=='APPROVE' else 'REJECTED';req.version+=1
    req.reviewed_by_user_id=actor.id;req.reviewed_at=utcnow();req.review_remarks=reason or None
    emit_event(event_code='SALES_ORDER_APPROVED' if action=='APPROVE' else 'SALES_ORDER_REJECTED',user_ids=(req.requester_id,),
        message=f'{req.request_ref}: {req.po_number} {req.status.lower()}.',source_type='OPERATIONS',source_id=req.id,target_action='SALES_ORDER_APPROVAL',
        event_key=f'sales-order-review:{req.id}',reference=req.request_ref,actor_user_id=actor.id)
    add_audit_event(module='operations',action='sales_order_'+req.status.lower(),summary=f'{req.request_ref} {req.status.lower()}.',entity_type='sales_order_approval',
        entity_id=req.id,actor_id=actor.id,reference=req.request_ref,metadata={'operations_order_id':req.operations_order_id,'remarks':reason})
    db.session.flush()
    return req

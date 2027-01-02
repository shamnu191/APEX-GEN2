"""Normalized, append-only proposal snapshots; no business commitments here."""
from sqlalchemy import select
from sqlalchemy.orm import joinedload,selectinload,with_loader_criteria
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.delivery_requests.revision_models import DeliveryOfferRevision,DeliveryOfferRevisionLine,DeliveryOfferRevisionAllocation,DeliveryReplacementGroup,DeliveryReplacementItem,DeliveryReplacementMapping


def record_revision(offer, event, actor_id, remarks=None, *, original_sources=None, asn_header_id=None):
    existing=db.session.execute(select(DeliveryOfferRevision.id).where(DeliveryOfferRevision.offer_id==offer.id,DeliveryOfferRevision.version==offer.version)).scalar_one_or_none()
    if existing is not None:
        return
    from .snapshot_allocations import attribute_snapshot_sources
    live_lines = list(offer.lines)
    by_id = {int(row.id): row for row in live_lines}
    previous_by_request = {}
    if original_sources is None:
        previous = db.session.execute(select(DeliveryOfferRevision)
            .where(DeliveryOfferRevision.offer_id==offer.id,DeliveryOfferRevision.version < offer.version)
            .options(selectinload(DeliveryOfferRevision.lines).selectinload(DeliveryOfferRevisionLine.allocations))
            .order_by(DeliveryOfferRevision.version.desc()).limit(1)).scalar_one_or_none()
        if previous:
            previous_by_request = {int(line.request_line_id): line for line in previous.lines}
    attributed = attribute_snapshot_sources(live_lines, original_sources or {})
    if asn_header_id is not None:
        # Immutable history only. ASN reservations live exclusively on the
        # canonical Booking, including when this reply replaces a Direct offer.
        from ..operations.models import OperationsBooking as B, OperationsBatchAllocation as A, OperationsBatchAllocationLine as L
        for rid, source in db.session.execute(select(B.source_delivery_request_line_id, L)
                .select_from(B).join(A, A.operations_booking_id == B.id).join(L, L.allocation_id == A.id)
                .where(B.booking_header_id == asn_header_id, B.source_workflow_cycle == offer.workflow_cycle,
                       B.source_delivery_request_line_id.in_(attributed), A.status == 'ACTIVE')
                .options(joinedload(L.inventory_receipt)).order_by(L.id)):
            attributed[rid].append((source, int(source.allocated_qty)))
    rev=DeliveryOfferRevision(offer_id=offer.id,version=offer.version,event=event,status=offer.status,actor_id=actor_id,
        remarks=remarks,warehouse_remarks=offer.warehouse_reply_remarks)
    from .delivery_timing import offer_timing_snapshot
    rev.delivery_timing_snapshot = offer_timing_snapshot(offer)
    if event == 'ASN_SHARED':
        rev.delivery_timing_snapshot = {**(rev.delivery_timing_snapshot or {}), 'shared_asn':offer.shared_asn}
    db.session.add(rev);db.session.flush()
    for row in live_lines:
        owner = by_id.get(int(row.fulfillment_owner_line_id)) if row.fulfillment_owner_line_id else None
        previous = previous_by_request.get(int(row.delivery_request_line_id))
        reuse = bool(event != "ASN_SHARED" and asn_header_id is None and previous and previous.disposition == row.disposition and int(previous.original_qty) == int(row.original_qty_consumed)
            and previous.replacement_group_id == row.replacement_group_id)
        sources = list(previous.allocations) if reuse else None
        physical = int(previous.physical_qty) if reuse else sum(amount for _source, amount in attributed[int(row.delivery_request_line_id)])
        line=DeliveryOfferRevisionLine(request_line_id=row.delivery_request_line_id,disposition=row.disposition,
            original_qty=row.original_qty_consumed,physical_qty=physical,unable_remark=row.unable_remark,
            preparation_method=row.preparation_method, replacement_group_id=row.replacement_group_id,
            fulfillment_owner_request_line_id=owner.delivery_request_line_id if owner else None)
        rev.lines.append(line)
        if sources is not None:
            for allocation in sources:
                line.allocations.append(DeliveryOfferRevisionAllocation(item_id=allocation.item_id,
                    inventory_receipt_id=allocation.inventory_receipt_id,inventory_allocation_id=allocation.inventory_allocation_id,
                    location_id=allocation.location_id,quantity=allocation.quantity))
        else:
            for allocation, amount in attributed[int(row.delivery_request_line_id)]:
                line.allocations.append(DeliveryOfferRevisionAllocation(item_id=allocation.inventory_receipt.item_id,
                    inventory_receipt_id=allocation.inventory_receipt_id,inventory_allocation_id=allocation.inventory_allocation_id,
                    location_id=allocation.location_id,quantity=amount))
    db.session.flush()
    return rev


def revision_history(offer,request_line_ids=None, *, public_only=False, request_id=None):
    if offer is None and request_id is None:return []
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.models import DeliveryRequestLine
    from .suggestion_models import DeliveryOfferSuggestion
    scope_options=[] if request_line_ids is None else [with_loader_criteria(DeliveryOfferRevisionLine,DeliveryOfferRevisionLine.request_line_id.in_(request_line_ids))]
    if request_line_ids is not None:
        scope_options.append(with_loader_criteria(DeliveryOfferSuggestion,DeliveryOfferSuggestion.request_line_id.in_(request_line_ids)))
    from .models import DeliveryRequestOffer
    identity = (DeliveryOfferRevision.offer_id.in_(select(DeliveryRequestOffer.id).where(
        DeliveryRequestOffer.delivery_request_id == request_id)) if request_id is not None
        else DeliveryOfferRevision.offer_id==offer.id)
    statement = select(DeliveryOfferRevision).where(identity)
    if public_only:
        from .presentation import PUBLIC_RESPONSE_STATUSES
        statement = statement.where(DeliveryOfferRevision.status.in_(PUBLIC_RESPONSE_STATUSES))
    return list(db.session.execute(statement
        .execution_options(populate_existing=True)
        .options(*scope_options,joinedload(DeliveryOfferRevision.actor),joinedload(DeliveryOfferRevision.offer),
            selectinload(DeliveryOfferRevision.suggestions).options(joinedload(DeliveryOfferSuggestion.original_item),joinedload(DeliveryOfferSuggestion.replacement_item)),
            selectinload(DeliveryOfferRevision.lines).joinedload(DeliveryOfferRevisionLine.request_line).joinedload(DeliveryRequestLine.item),
            selectinload(DeliveryOfferRevision.lines)
            .selectinload(DeliveryOfferRevisionLine.allocations).options(joinedload(DeliveryOfferRevisionAllocation.item),joinedload(DeliveryOfferRevisionAllocation.receipt),joinedload(DeliveryOfferRevisionAllocation.location)))
        .order_by(DeliveryOfferRevision.offer_id, DeliveryOfferRevision.version)).scalars())


def editor_payload(request_row):
    offer=request_row.offer
    from .delivery_timing import delivery_timing_payload
    if offer is None:return {'version':0,'lines':[],'groups':[],'warehouse_reply_remarks':'','delivery_timing':delivery_timing_payload(request_row),'stock_response':{'original_stock':[],'groups':[],'unable':[],'warnings':[]}}
    from .models import current_cycle_offer
    if current_cycle_offer(request_row) is None:
        return {'version':offer.version,'lines':[],'groups':[],'warehouse_reply_remarks':'',
            'delivery_timing':delivery_timing_payload(request_row),
            'stock_response':{'original_stock':[],'groups':[],'unable':[],'warnings':[]}}
    lines=[]
    for row in offer.lines:
        fulfillments=[]
        for group in row.fulfillment_groups:
            item=group['item']
            fulfillments.append({'item_id':str(group['item_id']),'physical_qty':str(group['quantity']),
                'item':{'id':str(group['item_id']),'item_code':item.item_code,'nupco_code':item.nupco_code,'item_name':item.item_name},
                'allocations':[{'allocation_id':str(a.inventory_allocation_id),'quantity':str(a.allocated_qty),'inventory_id':str(a.inventory_receipt_id),'location_id':str(a.location_id),'expiry':str(a.inventory_receipt.exp_date or ''),'mfg_date':str(a.inventory_receipt.mfg_date or ''),'batch':a.inventory_receipt.batch,
                    'source_item_id':str(a.inventory_receipt.item_id),'item_id':str(a.inventory_receipt.item_id),
                    'eligible_item_ids':[str(group['item_id'])], 'item_code':a.inventory_receipt.stock_code,
                    'uom':"PCS" if a.inventory_receipt.item.stock_uom == "H87" else a.inventory_receipt.item.stock_uom, 'location':a.location.display_name} for a in group['allocations']]})
        lines.append({'request_line_id':str(row.delivery_request_line_id),'disposition':row.disposition,'preparation_method':row.preparation_method,'original_qty_consumed':str(row.original_qty_consumed),
            'fulfillments':fulfillments,'unable_remark':row.unable_remark, 'replacement_group_id':str(row.replacement_group_id) if row.replacement_group_id else None, 'fulfillment_owner_line_id':str(row.fulfillment_owner_line_id) if row.fulfillment_owner_line_id else None})
    # Request-changes increments the version but leaves the last proposal intact.
    version=db.session.execute(select(DeliveryOfferRevision.version).where(DeliveryOfferRevision.offer_id==offer.id,
        DeliveryOfferRevision.event.in_(('WAREHOUSE_REPLIED','WAREHOUSE_REVISED')))
        .order_by(DeliveryOfferRevision.version.desc()).limit(1)).scalar_one_or_none()
    groups=[]
    if version is not None:
        stored=db.session.execute(select(DeliveryReplacementGroup).where(DeliveryReplacementGroup.offer_id==offer.id,DeliveryReplacementGroup.version==version)
            .options(selectinload(DeliveryReplacementGroup.originals),selectinload(DeliveryReplacementGroup.items).options(joinedload(DeliveryReplacementItem.item),selectinload(DeliveryReplacementItem.mappings).joinedload(DeliveryReplacementMapping.original)))
            .order_by(DeliveryReplacementGroup.position)).scalars()
        for group in stored:
            groups.append({'mapping_mode':group.mapping_mode,'allocation_owner_request_line_id':str(group.allocation_owner_request_line_id) if group.allocation_owner_request_line_id else None,
                'originals':[{'request_line_id':str(o.request_line_id),'qty_to_satisfy':str(o.qty_to_satisfy)} for o in group.originals],
                'items':[{'item_id':str(i.item_id),'quantity':str(i.quantity),'item':{'id':str(i.item_id),'item_code':i.item.item_code,'nupco_code':i.item.nupco_code,'item_name':i.item.item_name},
                    'mappings':[{'request_line_id':str(m.original.request_line_id),'physical_qty':str(m.physical_qty),'satisfied_qty':str(m.satisfied_qty)} for m in i.mappings]} for i in group.items]})
    source_map = {}
    if version is not None:
        snapshot = db.session.execute(select(DeliveryOfferRevision).where(
            DeliveryOfferRevision.offer_id==offer.id,DeliveryOfferRevision.version==version)
            .options(selectinload(DeliveryOfferRevision.lines).selectinload(DeliveryOfferRevisionLine.allocations))).scalar_one_or_none()
        request_by_id = {str(line.id): line for line in request_row.lines}
        exact_by_line = {}
        for group in groups:
            if group.get('mapping_mode') != 'COLLECTIVE':
                continue
            for item in group['items']:
                for mapping in item.get('mappings',[]):
                    rid = str(mapping['request_line_id'])
                    if (rid in request_by_id and str(item['item_id']) == str(request_by_id[rid].item_id)
                            and int(mapping['physical_qty']) == int(mapping['satisfied_qty'])):
                        exact_by_line[rid] = exact_by_line.get(rid,0) + int(mapping['physical_qty'])
        if snapshot:
            from ..items.stock_match import resolve
            members = resolve(request_by_id[rid].item_id for rid in exact_by_line)
            for line in snapshot.lines:
                rid = str(line.request_line_id)
                if rid not in exact_by_line:
                    continue
                left = exact_by_line[rid]
                selections = []
                for allocation in line.allocations:
                    if int(allocation.item_id) not in members[request_by_id[rid].item_id]:
                        continue
                    amount = min(left,int(allocation.quantity))
                    if amount:
                        selections.append({'allocation_id':str(allocation.inventory_allocation_id),'quantity':str(amount)})
                        left -= amount
                if left == 0:
                    source_map[rid] = selections
    result = {'version':offer.version,'lines':lines,'groups':groups,'original_stock_sources':source_map,'warehouse_reply_remarks':offer.warehouse_reply_remarks or ''}
    from .suggestions import suggestion_editor_rows
    result['suggestions'] = suggestion_editor_rows(offer)
    from .stock_response_rules import editor_stock_response
    result['stock_response'] = editor_stock_response(result, request_row.lines)
    if offer.inventory_removal_run_id is not None:
        # First decode the saved, fully attributed historical proposal. Only
        # then remove retired physical choices from the editable copy; decoding
        # an incomplete collective basket would invent or lose original-line
        # attribution. Immutable revision/history rows are left intact.
        retired = {str(a.inventory_allocation_id) for line in offer.lines
                   for a in line.allocation_lines if a.inventory_removal_run_id is not None}
        def current_choices(choices):
            return [choice for choice in choices if str(choice.get('allocation_id')) not in retired]
        current_originals = []
        for original in result['stock_response']['original_stock']:
            choices = current_choices(original.get('allocations', []))
            if choices:
                current_originals.append({**original, 'allocations': choices,
                    'quantity': str(sum(int(choice['quantity']) for choice in choices))})
        result['stock_response']['original_stock'] = current_originals
        for group in result['stock_response']['groups']:
            current_items = []
            for item in group.get('items', []):
                choices = current_choices(item.get('allocations', []))
                if choices:
                    current_items.append({**item, 'allocations': choices,
                        'quantity': str(sum(int(choice['quantity']) for choice in choices))})
            group['items'] = current_items
        # Legacy editor consumers receive the same filtered physical state.
        for line in result['lines']:
            current_fulfillments = []
            for child in line.get('fulfillments', []):
                choices = current_choices(child.get('allocations', []))
                if choices:
                    current_fulfillments.append({**child, 'allocations': choices,
                        'physical_qty': str(sum(int(choice['quantity']) for choice in choices))})
            line['fulfillments'] = current_fulfillments
        result['original_stock_sources'] = {rid: current_choices(choices)
            for rid, choices in result['original_stock_sources'].items() if current_choices(choices)}
        if retired:
            result['stock_response']['warnings'].append(
                'Admin removed selected Inventory Items. Their previous stock selections were cleared; select fresh stock or record the permitted shortage. Other Items remain selected.')
            result['stock_response']['requires_stock_reselection'] = True
    result['delivery_timing'] = delivery_timing_payload(request_row)
    return result

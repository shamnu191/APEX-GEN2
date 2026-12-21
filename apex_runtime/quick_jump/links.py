"""Directional document relationships, restricted to the active workspace."""
def expand(q):
    V,U,H,A=q.via,q.combine,q.hit.get,q.add
    def root(k):
        return q.allow(k,H(q.targets[k].node))
    def exact(k,src):
        if src:
            q.direct[k]=U(q.direct.get(k),src)
            A(k,src)
    def include(keys,src):
        for k in keys.split():
            A(k,src)
    pos='po own opened pending'
    po=U(*(root(k) for k in pos.split()))
    stage=V(H('dispatch_batch'),'ready_dispatch_allocations','batch_id','dispatch_line_id')
    dispatch=U(H('dispatch'),V(stage,'purchase_order_dispatch_lines','id','dispatch_id'))
    shipment=root('shipment')
    inbound=root('inbound')
    receipt=root('receipt')
    stock=root('stock')
    movement=root('movement')
    # The source reference labels the movement. It is not evidence of a
    # relationship to another document beyond that movement's own keys.
    A('movement',H('movement_origin'))
    transfer=root('transfer')
    adjustment=root('adjust')
    holding=U(root('hold'),None if q.life else root('ohold'))
    shortfall=root('shortfall')
    ready=U(root('ready'),V(V(H('dispatch_batch'),'ready_dispatch_allocations','batch_id','ready_line_id'),'ready_to_ship_lines','id','ready_id'))
    exact('ready',ready)
    ship='shipments'
    rec='warehouse_receipts'
    inv='inventory_receipts'
    mov='stock_activities'
    ib='inbound_receipts'
    stockout='transfer_out_lines'
    lines='operations_order_lines'
    book='operations_bookings'
    hdr='operations_booking_headers'
    fact='invoice_lines'
    alloc='operations_batch_allocations'
    split='operations_batch_allocation_lines'
    holds='warehouse_stock_holding_lines'
    corr='stock_adjustment_lines'
    out='transfer_outs'
    no_void='t.revoked_correction_id IS NULL'
    # Never broaden a particular position/receipt into all of the item's stock.
    A('place',V(root('warehouse'),'locations','warehouse_id'))
    A('warehouse',V(root('place'),'locations','id','warehouse_id'))
    if not q.life:
        hand=root('handover')
        inbound=U(inbound,V(hand,ib,'incoming_handover_id'))
        A('handover',V(inbound,ib,'id','incoming_handover_id'))
        sample=root('damage_sample')
        A('damage_sample',V(stock,'damage_sample_lines','receipt_id','request_id'),
            V(movement,'damage_sample_lines','stock_activity_id','request_id'))
        A('movement',V(sample,'damage_sample_lines','request_id','stock_activity_id'))
        A('stock',V(sample,'damage_sample_lines','request_id','receipt_id'))
    A('adjust',V(stock,'stock_adjustment_requests','receipt_id'),V(movement,corr,'stock_activity_id','adjustment_id'))
    A('movement',V(adjustment,corr,'adjustment_id','stock_activity_id'),V(stock,mov,'inventory_receipt_id'))
    A('stock',V(adjustment,'stock_adjustment_requests','id','receipt_id'),V(movement,mov,'id','inventory_receipt_id'),
        V(holding,holds,'holding_id','inventory_receipt_id'))
    include('hold' if q.life else 'hold ohold',V(stock,holds,'inventory_receipt_id','holding_id'))
    transfer=U(transfer,V(movement,mov,'id','transfer_out_id'),V(stock,stockout,'inventory_receipt_id','transfer_out_id'))
    shipment=U(shipment,V(po,ship,'purchase_order_id'),V(po,'shipment_lines','purchase_order_id','shipment_id'),
        V(dispatch,ship,'dispatch_id'))
    receipt=U(receipt,V(inbound,'inbound_receipt_lines','inbound_receipt_id','warehouse_receipt_id'),
        V(shipment,rec,'shipment_id'),V(dispatch,rec,'dispatch_id'),V(po,rec,'purchase_order_id'),
        V(root('damage'),'warehouse_damage_reports','id','warehouse_receipt_id'),
        V(root('shortage'),'warehouse_shortage_reports','id','warehouse_receipt_id'))
    inbound=U(inbound,V(receipt,'inbound_receipt_lines','warehouse_receipt_id','inbound_receipt_id'),
        V(shipment,ib,'shipment_id'),V(dispatch,ib,'dispatch_id'),V(po,ib,'purchase_order_id'))
    A('receipt',receipt,V(stock,inv,'id','warehouse_receipt_id'))
    A('inbound',inbound)
    A('damage',V(receipt,'warehouse_damage_reports','warehouse_receipt_id'))
    A('shortage',V(receipt,'warehouse_shortage_reports','warehouse_receipt_id'))
    A('shipment',shipment,V(receipt,rec,'id','shipment_id'),V(stock,inv,'id','shipment_id'))
    A('stock',V(receipt,rec,'id','inventory_receipt_id'),V(receipt,inv,'warehouse_receipt_id'),
        V(shipment,inv,'shipment_id'),V(po,inv,'purchase_order_id'))
    A('ready',V(po,'ready_to_ship','purchase_order_id'))
    A('shortfall',V(po,'purchase_order_shortfalls','purchase_order_id'))
    parent=U(V(shipment,ship,'id','purchase_order_id'),V(shipment,'shipment_lines','shipment_id','purchase_order_id'),
        V(dispatch,'purchase_order_dispatches','id','purchase_order_id'),V(dispatch,'purchase_order_dispatch_lines','dispatch_id','purchase_order_id'),
        V(receipt,rec,'id','purchase_order_id'),V(inbound,ib,'id','purchase_order_id'),
        V(shortfall,'purchase_order_shortfalls','id','purchase_order_id'),V(ready,'ready_to_ship','id','purchase_order_id'),
        V(stock,inv,'id','purchase_order_id'))
    include(pos,parent)

    # Start at authorized parents and keep the original line identities.
    invoice=U(H('invoice'),V(H('iline'),fact,'id','invoice_id'))
    exact('invoice',invoice)
    invoice=q.allow('invoice',invoice)
    il=V(invoice,fact,'invoice_id')
    if q.life and il:
        with_lines=q.scope.module('invoices.queries').invoice_line_list_statement(q.scope.user,{})
        sql=q.scope.ids(with_lines.with_only_columns(q.scope.tables[fact].c.id,maintain_column_froms=True))
        il=q.cte(f'SELECT id FROM {il} WHERE id IN ({sql})')
    include(pos,V(il,fact,'id','purchase_order_id'))
    A('invoice',V(po,fact,'purchase_order_id','invoice_id'))
    sales=U(H('sales'),V(root('sales_approval'),'sales_order_approvals','id','operations_order_id'))
    if not q.life:
        sales=q.allow('sales',sales)
        A('sales_approval',V(sales,'sales_order_approvals','operations_order_id'))
    line=U(H('line'),V(sales,lines,'operations_order_id'))
    if q.life and line:
        # Keep commercial links anchored to an authorized confirmed Work.
        work_lines=V(q.allow('work',V(line,'flow_work','sales_line_id')),'flow_work','id','sales_line_id')
        line=work_lines
    line=q.lines(line)
    booking=H('booking')
    header=U(H('header'),V(booking,book,'id','booking_header_id'))
    exact('child_booking',booking)
    if not q.life:
        exact('header',header)
    else:
        booking=U(booking,V(header,book,'booking_header_id'))
        exact('child_booking',booking)
    if q.life:
        work,batches=life(q,po,dispatch,ready,stock,line,sales)
        line=U(line,V(q.allow('work',work),'flow_work','id','sales_line_id'))
    else:
        exact('sales',V(q.lines(H('line')),lines,'id','operations_order_id'))
        asn=q.allow('asn',H('asn'))
        booking=U(q.allow('child_booking',booking),V(q.allow('header',header),book,'booking_header_id'),
                  V(q.allow('asn',V(header,'asn_booking_headers','id')),book,'booking_header_id'))
        transfer=U(transfer,V(invoice,out,'source_record_id','id',
            "t.source_type='Invoice' AND t.status='Confirmed' AND NOT EXISTS (SELECT 1 FROM customer_delivery_shipments ds WHERE ds.transfer_out_id=t.id)"))
        A('invoice',V(transfer,out,'id','source_record_id',
            "t.source_type='Invoice' AND t.status='Confirmed' AND NOT EXISTS (SELECT 1 FROM customer_delivery_shipments ds WHERE ds.transfer_out_id=t.id)"))
        header=U(q.allow('header',header),asn)
        dr=U(root('dr'),root('approval'),root('mine'))
        note=root('note')
        celiac=root('celiac')
        gl=root('gl')
        docs='customer_delivery_shipments'
        physical='customer_delivery_physical'
        covers='customer_delivery_coverages'
        post='customer_delivery_reconciliation_coverages'
        reconciled='customer_delivery_reconciliation_physical'
        bookings='customer_booking_invoice_allocations'
        letters='healthcare_guarantee_letter_asns'
        dns='delivery_notes'
        requests='delivery_requests'
        drlines='delivery_request_lines'
        cn='celiac_note_invoices'
        workflow='invoice_workflows'
        lineflow='invoice_line_workflows'
        A('celiac',V(sales,'celiac_notes','order_id'),V(invoice,cn,'invoice_id','note_id','t.active'),
          V(dr,requests,'id','celiac_note_id'),V(transfer,'celiac_note_events','transfer_id','note_id'))
        A('invoice',V(celiac,cn,'note_id','invoice_id','t.active'))
        A('expiry',V(sales,'expired_returns','operations_order_id'))
        A('sales',V(celiac,'celiac_notes','id','order_id'),V(root('expiry'),'expired_returns','id','operations_order_id'),
          V(gl,'healthcare_guarantee_letters','id','operations_order_id'),V(note,dns,'id','operations_order_id'),
          V(note,'delivery_note_po_links','delivery_note_id','operations_order_id',no_void))
        A('gl',V(stock,'healthcare_guarantee_letter_lines','anchor_receipt_id','letter_id'))
        A('stock',V(gl,'healthcare_guarantee_letter_lines','letter_id','anchor_receipt_id'))
        offers='delivery_request_offers'
        offered='delivery_request_offer_lines'
        private=V(V(il,bookings,'invoice_line_id','delivery_request_offer_line_id',no_void),
                  offered,'id','offer_id')
        dr=U(dr,V(private,offers,'id','delivery_request_id'),V(celiac,requests,'celiac_note_id'),V(transfer,out,'id','delivery_request_id'),
            V(line,drlines,'operations_entry_id','delivery_request_id'),
            V(line,'celiac_request_po_lines','operations_entry_id','delivery_request_id'))
        header=U(header,V(invoice,workflow,'invoice_id','asn_booking_id'),
            V(il,lineflow,'invoice_line_id','asn_booking_id'),V(note,dns,'id','source_booking_header_id'),
            V(gl,letters,'letter_id','asn_id'),V(dr,hdr,'source_delivery_request_id'))
        def reconcile(src):
            return V(src,'customer_delivery_reconciliations','id','id',no_void)
        recon=reconcile(V(il,post,'invoice_line_id','reconciliation_id'))
        shipments=U(V(il,covers,'invoice_line_id','shipment_id',no_void),
            V(V(recon,reconciled,'reconciliation_id','delivery_physical_id'),physical,'id','shipment_id'),
            V(note,physical,'delivery_note_id','shipment_id'),V(transfer,docs,'transfer_out_id'),
            V(dr,docs,'delivery_request_id'))
        booking=U(booking,V(il,bookings,'invoice_line_id','booking_id',no_void),
            V(shipments,docs,'id','operations_booking_id'),
            V(V(dr,drlines,'delivery_request_id'),book,'source_delivery_request_line_id'),
            V(holding,holds,'holding_id','operations_booking_id'))
        transfer=U(transfer,V(shipments,docs,'id','transfer_out_id'),V(dr,out,'delivery_request_id'),
            V(celiac,'celiac_note_events','note_id','transfer_id','t.voided_at IS NULL'))
        booking=U(booking,V(transfer,'transfer_out_replacement_original_lines','transfer_out_id','operations_booking_id'))
        A('auto',V(line,'auto_allocation_draft_lines','operations_entry_id','draft_id'))
    # A Sales PO fans out to its own lines only. Looking up an invoice
    # never fans back out from its PO to bookings on sibling lines.
    direct_lines=line
    booking=U(booking,V(header,book,'booking_header_id'),V(line,book,'operations_entry_id'),
        V(transfer,book,'transfer_out_id'),V(transfer,stockout,'transfer_out_id','operations_booking_id'),
        V(transfer,alloc,'consumed_transfer_out_id','operations_booking_id'),
        V(V(stock,split,'inventory_receipt_id','allocation_id'),alloc,'id','operations_booking_id'))
    A('invoice',V(line,fact,'operations_order_line_id','invoice_id'))
    header=U(header,V(booking,book,'id','booking_header_id'))
    if not q.life:
        A('header',header)
    A('child_booking',booking)
    order_lines=U(line,V(booking,book,'id','operations_entry_id'),V(il,fact,'id','operations_order_line_id'))
    allocated=V(booking,alloc,'operations_booking_id')
    transfer=U(transfer,V(booking,book,'id','transfer_out_id'),V(booking,stockout,'operations_booking_id','transfer_out_id'),
        V(allocated,alloc,'id','consumed_transfer_out_id'))
    A('stock',V(allocated,split,'allocation_id','inventory_receipt_id'))
    if not q.life:
        transfer=U(transfer,V(booking,'transfer_out_replacement_original_lines','operations_booking_id','transfer_out_id'))
        owners=V(booking,book,'id','fulfillment_owner_booking_id')
        transfer=U(transfer,V(owners,book,'id','transfer_out_id'),V(owners,stockout,'operations_booking_id','transfer_out_id'),
           V(owners,alloc,'operations_booking_id','consumed_transfer_out_id'),
           V(owners,'transfer_out_replacement_original_lines','operations_booking_id','transfer_out_id'))
        shipments=U(shipments,V(owners,docs,'operations_booking_id'),V(booking,docs,'operations_booking_id'),V(transfer,docs,'transfer_out_id'))
        transfer=U(transfer,V(shipments,docs,'id','transfer_out_id'))
        dr=U(dr,V(header,hdr,'id','source_delivery_request_id'),
            V(transfer,out,'id','delivery_request_id'),V(shipments,docs,'id','delivery_request_id'),
            V(V(booking,book,'id','source_delivery_request_line_id'),drlines,'id','delivery_request_id'))
        include('dr mine approval',dr)
        A('celiac',V(dr,requests,'id','celiac_note_id'))
        if dr and q.scope.allowed('operations.booked_qty'):
            service=q.scope.module('operations.schedule_queries')
            from apex_runtime.submodule_access import endpoint_context
            with endpoint_context(q.w,'operations.booked_qty'):
                allowed=service._private_schedule_statement(state={},user=q.scope.user)
                sql=q.scope.ids(allowed.with_only_columns(allowed.selected_columns.identity,maintain_column_froms=True))
                A('schedule_dr',q.cte(f'SELECT id FROM {dr} WHERE id IN ({sql})'))
        if booking:
            schedule=q.cte(f'''SELECT DISTINCT coalesce(h.source_delivery_request_id,l.delivery_request_id) id
                FROM operations_bookings b JOIN {booking} s ON s.id=b.id
                LEFT JOIN operations_booking_headers h ON h.id=b.booking_header_id
                LEFT JOIN delivery_request_lines l ON l.id=b.source_delivery_request_line_id
                WHERE NOT EXISTS (SELECT 1 FROM asn_booking_headers a WHERE a.id=b.booking_header_id)
                  AND coalesce(h.source_delivery_request_id,l.delivery_request_id) IS NOT NULL''')
            A('schedule_dr',schedule)
        include('ohold hold',V(booking,holds,'operations_booking_id','holding_id'))
        note=U(note,V(sales,dns,'operations_order_id'),V(direct_lines,'delivery_note_lines','operations_order_line_id','delivery_note_id'),
            V(header,dns,'source_booking_header_id'),V(shipments,physical,'shipment_id','delivery_note_id'))
        A('note',note)
        A('asn',V(header,'asn_booking_headers','id'))
        A('gl',V(header,letters,'asn_id','letter_id'),V(sales,'healthcare_guarantee_letters','operations_order_id'))
        covered=reconcile(V(V(shipments,physical,'shipment_id'),reconciled,'delivery_physical_id','reconciliation_id'))
        invlines=U(V(booking,bookings,'booking_id','invoice_line_id',no_void),
            V(shipments,covers,'shipment_id','invoice_line_id',no_void),
            V(covered,post,'reconciliation_id','invoice_line_id'),V(header,lineflow,'asn_booking_id','invoice_line_id'))
        offer_ids=V(V(dr,offers,'delivery_request_id'),offered,'offer_id')
        invlines=U(invlines,V(offer_ids,bookings,'delivery_request_offer_line_id','invoice_line_id',no_void))
        A('invoice',V(header,workflow,'asn_booking_id','invoice_id'),V(invlines,fact,'id','invoice_id'))
        order_lines=U(order_lines,V(dr,drlines,'delivery_request_id','operations_entry_id'),
            V(note,'delivery_note_lines','delivery_note_id','operations_order_line_id'),
            V(invlines,fact,'id','operations_order_line_id'))
        A('sales',V(q.lines(order_lines),lines,'id','operations_order_id'))
    else:
        A('work',V(order_lines,'flow_work','sales_line_id'))
    A('transfer',transfer)
    A('stock',V(transfer,stockout,'transfer_out_id','inventory_receipt_id'))
    A('movement',V(transfer,mov,'transfer_out_id'))

def life(q,po,dispatch,ready,stock,line,sales):
    V,U,H,A=q.via,q.combine,q.hit.get,q.add
    orders='flow_work'
    batch='flow_batch'
    split='flow_batch_allocation'
    direct='flow_direct_output'
    req='flow_delivery_request'
    load='flow_load'
    member='flow_load_line'
    pick='flow_load_pick'
    position='inventory_receipt_locations'
    source_po=U(po,H('po'),V(sales,'flow_sales_link','sales_order_id','po_id'))
    work=U(H('work'),V(source_po,orders,'po_id'),V(line,orders,'sales_line_id'))
    q.direct['work']=U(H('work'),V(H('po'),orders,'po_id'),V(V(H('sales'),'flow_sales_link','sales_order_id','po_id'),orders,'po_id'))
    q.direct['review']=q.direct['work']
    request=q.allow('dispatch_req',H('dispatch_req'))
    loaded=U(V(dispatch,load,'dispatch_id'),V(ready,load,'ready_id'),V(request,load,'delivery_request_id'))
    if dispatch:
        q.direct['loaded']=V(dispatch,load,'dispatch_id')
    assigned=V(V(V(loaded,member,'load_id'),pick,'load_line_id','allocation_id'),split,'id','batch_id')
    work=U(work,V(loaded,load,'id','work_id'),V(loaded,member,'load_id','work_id'),V(request,req,'id','work_id'))
    prod=U(q.allow('prod',H('prod')),V(work,'flow_production_order','work_id'))
    original=q.allow('direct',H('direct'))
    placements=V(stock,position,'receipt_id')
    batch_root=U(q.allow('qa',H('batch')),q.allow('finished',H('batch')),q.allow('shipping',H('batch')))
    if H('batch') and q.scope.allowed('flow.production'):
        # Production operators may have no QA, Finished Products or shipping
        # grant. Check line and every customer allocation in production scope.
        from apex_runtime.submodule_access import endpoint_context
        with endpoint_context(q.w,'flow.production'):
            legal=q.scope.predicate('production_batch',batch)
        batch_root=U(batch_root,q.cte(f"SELECT id FROM {H('batch')} WHERE id IN ({legal})"))
    batches=U(batch_root,assigned,V(prod,batch,'production_order_id'),V(original,direct,'order_id','batch_id'),
        V(original,'flow_direct_order','id','run_batch_id'),V(work,split,'work_id','batch_id'),
        V(request,req,'id','batch_id'),V(placements,batch,'inventory_position_id'),V(placements,batch,'released_position_id'))
    A('qa',batches)
    A('finished',batches)
    A('shipping',batches)
    A('prod',prod,V(batches,batch,'id','production_order_id'))
    A('direct',V(batches,direct,'batch_id','order_id'),V(batches,'flow_direct_order','run_batch_id'))
    device=V(V(V(batches,split,'batch_id'),pick,'allocation_id','load_line_id'),member,'id','load_id')
    loaded=U(loaded,device,V(work,load,'work_id'),V(work,member,'work_id','load_id'))
    A('loaded',loaded)
    A('dispatch_req',V(work,req,'work_id'),V(batches,req,'batch_id'),V(loaded,load,'id','delivery_request_id'))
    A('ready',V(loaded,load,'id','ready_id'))
    work=U(work,V(batches,split,'batch_id','work_id'),V(prod,'flow_production_order','id','work_id'))
    A('work',work)
    A('review',work)
    legal=U(q.allow('qa',batches),q.allow('finished',batches))
    A('stock',V(V(legal,batch,'id','inventory_position_id'),position,'id','receipt_id'),
        V(V(legal,batch,'id','released_position_id'),position,'id','receipt_id'))

    return work,batches


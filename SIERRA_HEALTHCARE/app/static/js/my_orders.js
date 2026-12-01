(() => {
  const panel=document.getElementById('myOrdersPanel'), modal=document.getElementById('myOrderStatusModal');
  if(!panel||!modal||!window.erpPhase4)return;
  const {fetchJson,setModal,setText,escapeHtml,money,timelineHtml,dateOnly,toast,cancellationConversationCardHtml}=window.erpPhase4;
  const loading=document.getElementById('myOrderLoading'),content=document.getElementById('myOrderContent'),error=document.getElementById('myOrderError');
  const shipments=document.getElementById('myOrderShipments'),history=document.getElementById('myOrderCancellationHistory'),historySection=document.getElementById('myOrderCancellationHistorySection'),action=document.getElementById('myOrderCancelAction'),requestLink=document.getElementById('myOrderRequestCancellation');
  const factoryStatus=document.getElementById('myOrderFactoryStatus'),shipmentSection=document.getElementById('myOrderShipmentSection');
  const returnedActions=document.getElementById('myOrderReturnedActions'),proposalReview=document.getElementById('myOrderProposalReview');
  const fullRecord=!!panel.dataset.detailId;
  let initial=fullRecord?JSON.parse(document.getElementById('orderRequestInitial').textContent):null;
  let requestSerial=0,requestController=null;
  const close=()=>{requestSerial+=1;requestController?.abort();setModal(modal,false);window.apexLocalFactoryStatus?.clear(factoryStatus);content.hidden=true;error.hidden=true;loading.hidden=true;};
  modal.querySelectorAll('[data-my-order-close]').forEach(b=>b.addEventListener('click',close));
  const conversationHtml=(c)=>`<article class="cancellation-conversation-card cancellation-consolidated-card">${cancellationConversationCardHtml(c)}</article>`;
  const receivingHtml=r=>{if(!r)return '';const receipts=r.receipts||[],usable=Number(r.good_received_qty||0),damaged=Number(r.damage_qty||0),missing=Number(r.missing_qty||0),received=Number(r.received_qty||0),remaining=Number(r.remaining_qty||0);const allocationPending=receipts.some(x=>Number(x.good_qty||0)>0&&!x.inventory_ref);let nextProcess='Physical Receipt Pending';if(received>0&&remaining>0)nextProcess='Complete Physical Receipt';else if(remaining<=0&&allocationPending)nextProcess='Warehouse Allocation Pending';else if(remaining<=0&&usable>0)nextProcess='Warehouse Allocation Completed';else if(remaining<=0&&received>0)nextProcess='No Usable Stock for Allocation';return `<div class="warehouse-readonly-progress warehouse-receiving-summary"><div class="warehouse-receiving-summary-head"><span>Warehouse Receiving</span></div><div class="warehouse-receiving-summary-grid"><div class="warehouse-receiving-metric"><span>Received Quantity</span><strong>${money(received)} pcs</strong></div><div class="warehouse-receiving-metric damage-metric"><span>Damaged Quantity</span><strong>${money(damaged)} pcs</strong></div><div class="warehouse-receiving-metric"><span>Missing Quantity</span><strong>${money(missing)} pcs</strong></div><div class="warehouse-receiving-metric"><span>Usable Quantity</span><strong>${money(usable)} pcs</strong></div><div class="warehouse-receiving-metric status-metric"><span>Status</span><strong>${escapeHtml(r.status_label)}</strong></div></div><div class="warehouse-receiving-next"><span>Next Process</span><strong>${escapeHtml(nextProcess)}</strong></div></div>`;};
  const shipmentHtml=(s)=>`<article class="my-order-shipment-card"><div class="cancellation-event-head"><div><strong class="mono">${escapeHtml(s.shipment_ref)}</strong><span class="mono">${escapeHtml(s.dispatch_ref)}</span></div><span class="status-badge">${escapeHtml(s.status)}</span></div><div class="phase4-mini-grid"><span>Products <b>${money(s.product_count||1)}</b></span><span>Dispatch Quantity <b>${money(s.quantity)}</b></span><span>Mode <b>${escapeHtml(s.mode)}</b></span><span>BL No <b class="mono">${escapeHtml(s.bl_number||'Not Recorded')}</b></span><span>Container <b class="mono">${escapeHtml(s.container_number||'—')}</b></span><span>Dispatch Date <b>${escapeHtml(dateOnly(s.dispatch_date))}</b></span><span title="Saved Shipment ETD">ETD <b>${escapeHtml(s.etd_display || (s.etd ? dateOnly(s.etd) : '—'))}</b></span><span>ETA <b>${escapeHtml(dateOnly(s.eta))}</b></span></div><div class="my-order-shipment-lines">${(s.lines||[]).map(l=>`<div><strong>${escapeHtml(l.item_name)}</strong><small>${l.po_ref?`${escapeHtml(l.po_ref)} · `:''}${escapeHtml(l.item_code)}</small><b>${money(l.quantity)}</b></div>`).join('')}</div>${timelineHtml(s.steps||[])}${receivingHtml(s.warehouse_receiving)}${s.next_process&&!s.warehouse_receiving?`<div class="stock-empty-note">Next Process: <strong>${escapeHtml(s.next_process)}</strong></div>`:''}</article>`;
  const exactPoId=value=>{
    const raw=String(value??'');
    if(!/^[1-9]\d{0,18}$/.test(raw))return null;
    try{return BigInt(raw)<=9223372036854775807n?raw:null;}catch(_){return null;}
  };
  const statusUrl=id=>{
    const exact=exactPoId(id),template=panel.dataset.statusUrlTemplate;
    return exact&&template&&/\/0\/status$/.test(template)?template.replace(/\/0\/status$/,`/${exact}/status`):null;
  };
  const quantity=value=>escapeHtml(window.apexLocalFactoryStatus?.formatQuantity(value)??money(value));
  const lineHtml=line=>{
    const answered=line.response_recorded!==false&&line.confirmed_qty!==null;
    const accepted=answered?quantity(line.confirmed_qty_exact??line.confirmed_qty??line.supplier_approved_qty_exact??line.supplier_approved_qty):`<span class="muted-text">${line.awaiting_requester_approval?'Not Yet Accepted':'Awaiting Response'}</span>`;
    const confirmed=accepted+(line.awaiting_requester_approval?`<small>Factory proposed: ${quantity(line.factory_proposed_qty_exact??line.factory_proposed_qty)}<br>Proposed ETA: ${escapeHtml(dateOnly(line.factory_proposed_eta))}</small>`:'');
    /* apex-table-row: procurement.my_order_lines */ return `<tr><td class="mono">${escapeHtml(line.po_line||'—')}</td><td class="my-order-canonical-item"><strong>${escapeHtml(line.item_name)}</strong><small class="mono">${escapeHtml([line.item_code,line.nupco_code].filter(Boolean).join(' · '))}</small>${line.remarks?`<small>Factory / Supplier Remarks: ${escapeHtml(line.remarks)}</small>`:''}</td><td class="quantity-cell">${quantity(line.ordered_qty_exact??line.ordered_qty)}</td><td class="quantity-cell">${confirmed}</td><td class="quantity-cell">${quantity(line.supplier_shortfall_qty_exact??line.supplier_shortfall_qty)}</td><td class="quantity-cell">${quantity(line.waiting_qty_exact??line.waiting_qty)}</td><td>${escapeHtml(dateOnly(line.eta))}</td><td><span class="status-badge">${escapeHtml(line.confirmation_status_label||'Awaiting Response')}</span></td><td class="quantity-cell">${quantity(line.dispatched_qty_exact??line.dispatched_qty)}</td><td class="quantity-cell">${quantity(line.remaining_dispatch_exact??line.remaining_dispatch)}</td><td class="quantity-cell">${quantity(line.cancelled_qty_exact??line.cancelled_qty)}</td></tr>`;
  };
  const renderLines=lines=>{
    document.getElementById('myOrderLines').innerHTML=lines.length?`<div class="table-wrap my-order-canonical-lines-wrap" tabindex="0" role="region" aria-label="Purchase Order line quantities"><table class="erp-table my-order-canonical-lines" data-layout-key="procurement.my_order_lines" data-layout-defaults="source" data-layout-module="Procurement" data-layout-label="Order Requests · Purchase Order Lines" data-layout-permissions="procurement_my_orders" data-layout-workspaces="healthcare" data-layout-context="{&quot;kind&quot;:&quot;modal&quot;,&quot;template&quot;:&quot;procurement/_order_request_view.html&quot;,&quot;blueprint&quot;:&quot;procurement&quot;,&quot;endpoint&quot;:&quot;procurement.my_orders&quot;,&quot;label&quot;:&quot;Operational table&quot;,&quot;mount&quot;:&quot;#myOrderLines&quot;,&quot;values&quot;:{&quot;full_record&quot;:false},&quot;templates&quot;:[&quot;procurement/my_orders.html&quot;],&quot;alternates&quot;:[{&quot;kind&quot;:&quot;full-page&quot;,&quot;template&quot;:&quot;procurement/_order_request_view.html&quot;,&quot;blueprint&quot;:&quot;procurement&quot;,&quot;endpoint&quot;:&quot;procurement.my_order_details&quot;,&quot;label&quot;:&quot;Order Request full record&quot;,&quot;mount&quot;:&quot;#myOrderLines&quot;,&quot;values&quot;:{&quot;full_record&quot;:true},&quot;templates&quot;:[&quot;procurement/order_request_details.html&quot;],&quot;id&quot;:&quot;full-record&quot;}],&quot;row_template&quot;:&quot;procurement.my_order_lines&quot;}"><thead><tr><th data-layout-column="po_line" data-layout-label="PO Line" data-layout-required="false" data-layout-fixed="false">PO Line</th><th data-layout-column="item" data-layout-label="Item" data-layout-required="false" data-layout-fixed="false">Item</th><th data-layout-column="ordered_qty" data-layout-label="Ordered Quantity" data-layout-required="false" data-layout-fixed="false">Ordered Quantity</th><th data-layout-column="confirmed_qty" data-layout-label="Confirmed Quantity" data-layout-required="false" data-layout-fixed="false">Confirmed Quantity</th><th data-layout-column="shortfall_qty" data-layout-label="Shortfall Quantity" data-layout-required="false" data-layout-fixed="false">Shortfall Quantity</th><th data-layout-column="waiting_qty" data-layout-label="Waiting Quantity" data-layout-required="false" data-layout-fixed="false">Waiting Quantity</th><th data-layout-column="eta" data-layout-label="ETA" data-layout-required="false" data-layout-fixed="false">ETA</th><th data-layout-column="confirmation_status" data-layout-label="Confirmation Status" data-layout-required="false" data-layout-fixed="false">Confirmation Status</th><th data-layout-column="dispatched_qty" data-layout-label="Dispatched Quantity" data-layout-required="false" data-layout-fixed="false">Dispatched Quantity</th><th data-layout-column="remaining_to_dispatch" data-layout-label="Remaining to Dispatch" data-layout-required="false" data-layout-fixed="false">Remaining to Dispatch</th><th data-layout-column="cancelled_qty" data-layout-label="Cancelled Quantity" data-layout-required="false" data-layout-fixed="false">Cancelled Quantity</th></tr></thead><tbody>${lines.map(lineHtml).join('')}</tbody></table></div>`:'<div class="stock-empty-note">No Purchase Order lines are available.</div>';
  };
  async function open(id){
    const serial=++requestSerial;
    requestController?.abort();requestController=new AbortController();
    if(!fullRecord)setModal(modal,true);loading.hidden=false;content.hidden=true;error.hidden=true;setText('myOrderRef','—');
    window.apexLocalFactoryStatus?.clear(factoryStatus);
    try{
      const url=statusUrl(id);
      if(!url)throw new Error('The Purchase Order link is invalid.');
      const data=initial||await fetchJson(url,{signal:requestController.signal});initial=null;
      if(serial!==requestSerial)return;
      const s=data.status;
      if(!s)throw new Error('The Purchase Order status could not be loaded.');
      setText('myOrderRef',s.po_ref);setText('myOrderPo',s.po_ref);setText('myOrderSupplier',s.supplier_name||s.manufacturer);
      setText('myOrderStatus',s.status);setText('myOrderDate',dateOnly(s.request_date));
      setText('myOrderPlannedEtd',s.order_etd_display||s.planned_etd_display||(s.planned_etd?dateOnly(s.planned_etd):'—'));
      document.getElementById('myOrderPlannedEtd')?.setAttribute('title',s.order_etd_source_label||'Order-level Planned ETD');
      window.ApexOrderEtd?.bind(s,'myOrderPlannedEtd');renderLines(s.lines||[]);
      window.apexLocalFactoryStatus?.render(s,factoryStatus,{showReview:false});
      returnedActions.hidden=!s.can_edit_returned_order;
      if(s.can_edit_returned_order){
        setText('myOrderFactoryRemarks',s.factory_review?.remarks||'');
        document.getElementById('myOrderEditReturned').href=s.returned_order_edit_url;
      }
      window.apexFactoryProposalReview?.render(s,proposalReview);
      const shipmentRows=s.shipments||[];
      shipmentSection.hidden=Boolean(s.internal_factory&&!shipmentRows.length);
      setText('myOrderShipmentHeading',s.internal_factory?'Historical Shipment Progress':'Shipment Progress');
      shipments.innerHTML=shipmentRows.length?shipmentRows.map(shipmentHtml).join(''):'<div class="stock-empty-note">No Shipment has been created yet.</div>';
      const conversations=s.cancellation_conversations||[];
      historySection.hidden=!conversations.length;history.innerHTML=conversations.map(conversationHtml).join('');
      action.hidden=!s.can_update_po;
      if(s.can_update_po)requestLink.href=s.update_po_url;
      content.hidden=false;
    }catch(e){
      if(e.name==='AbortError'||serial!==requestSerial)return;
      error.textContent=/HTTP 404/.test(e.message)?'Purchase Order not found.':/HTTP 403/.test(e.message)?'You do not have access to this Purchase Order.':e.message;
      error.hidden=false;
      const retry=document.createElement('button');retry.type='button';retry.className='btn btn-secondary';retry.textContent='Retry';retry.onclick=()=>open(id);error.append(' ',retry);
    }finally{if(serial===requestSerial)loading.hidden=true;}
  }
  document.querySelectorAll('.my-order-status-trigger').forEach(button=>button.addEventListener('click',()=>open(button.dataset.poId)));
  const openId=new URLSearchParams(location.search).get('open');
  if(fullRecord)open(panel.dataset.detailId);else if(openId!==null)open(openId);
  const message=window.ApexWorkspaceStorage.session.getItem('myOrdersToast');if(message){window.ApexWorkspaceStorage.session.removeItem('myOrdersToast');toast(message);}
})();

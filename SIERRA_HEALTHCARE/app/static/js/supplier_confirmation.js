/* Supplier responses remain attached to explicitly selected canonical PO lines. */
(() => {
  'use strict';
  const esc = value => String(value ?? '').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const quantity = value => {const raw=String(value??'0').trim();if(!/^\d+$/.test(raw)||BigInt(raw)>9223372036854775807n)throw Error('Enter a nonnegative whole quantity.');return BigInt(raw);};
  const fmt = value => quantity(value).toLocaleString();
  const signedFmt=value=>{const raw=String(value??'0');if(!/^-?\d+$/.test(raw))throw Error('Invalid recorded quantity change.');return BigInt(raw).toLocaleString();};
  const balance = line => ({ordered:quantity(line.current_qty_exact??line.current_qty??0),confirmed:quantity(line.confirmed_qty_exact??line.approved_qty??0),responded:line.response_recorded===true});
  const label=(ordered,confirmed,responded)=>ordered===0n?'No Active Requirement':!responded?'Pending Confirmation':confirmed===0n?'Unable to Supply':confirmed<ordered?'Confirmed — Shortfall':confirmed>ordered?'Confirmed — Above Ordered Quantity':'Confirmed';
  const lineStatus=line=>{const b=balance(line);return line.confirmation_status_label||(line.awaiting_requester_approval?'Awaiting Purchaser Decision':label(b.ordered,b.confirmed,b.responded));};
  const tone=text=>/Partially Confirmed/i.test(text)?'partial':/Awaiting.*(Purchaser|Buyer|Requester)/i.test(text)?'decision':/Unable|Reject/i.test(text)?'danger':/Cancel|No Active/i.test(text)?'neutral':/^Confirmed|^Fully Confirmed/i.test(text)?'success':/Pending|Waiting|Shortfall/i.test(text)?'warning':'neutral';
  const badge=text=>`<span class="status-badge supplier-confirmation-${tone(text)}">${esc(text)}</span>`;
  const itemText=line=>[line.item_name,line.item_code,line.stock_unit].filter(Boolean).join(' - ');
  const additional=(ordered,confirmed,responded)=>responded&&confirmed>ordered?`<small class="supplier-additional-info">Additional: ${fmt(confirmed-ordered)}</small>`:'';
  const canSelect=(line,review,correction)=>{
    const {ordered,responded}=balance(line);
    if(review.read_only||(line.confirmation_ready??line.is_issued)===false||ordered===0n||line.awaiting_requester_approval)return false;
    if(correction)return review.can_correct!==false&&responded;
    return review.can_confirm!==false&&(line.can_confirm??!responded);
  };
  const selectedInputs=host=>[...host.querySelectorAll('[data-sr-approved]')].filter(input=>input.closest('tr').querySelector('[data-sr-select]')?.checked&&!input.disabled);
  function refreshSelection(host,onChange){
    const choices=[...host.querySelectorAll('[data-sr-select]:not(:disabled)')],selected=choices.filter(input=>input.checked);
    for(const check of host.querySelectorAll('[data-sr-select]')){
      const row=check.closest('tr');row.classList.toggle('is-selected',check.checked&&!check.disabled);
      row.querySelectorAll('[data-sr-approved],[data-sr-eta],[data-sr-remarks]').forEach(input=>{input.disabled=check.disabled||!check.checked;});
    }
    const all=host.querySelector('[data-sr-select-all]');
    if(all){all.disabled=!choices.length;all.checked=!!choices.length&&selected.length===choices.length;all.indeterminate=selected.length>0&&selected.length<choices.length;}
    const count=host.querySelector('[data-sr-selected-count]');if(count)count.textContent=`${selected.length} line${selected.length===1?'':'s'} selected`;
    onChange();
  }
  function selectLine(host,id){
    const check=[...host.querySelectorAll('[data-sr-select]')].find(input=>input.dataset.lineId===String(id));
    if(!check||check.disabled)return false;
    check.checked=true;check.dispatchEvent(new Event('change',{bubbles:true}));
    const input=check.closest('tr').querySelector('[data-sr-approved]');input?.scrollIntoView?.({block:'nearest'});input?.focus();return true;
  }
  function entry(host,review,{correction=false,onChange=()=>{}}={}) {
    host.innerHTML=`<div class="supplier-selection-summary"><strong data-sr-selected-count>0 lines selected</strong><span>Select only the lines answered by the supplier.</span></div><div class="table-wrap"><table data-layout-key="procurement.supplier_response" data-layout-context="{&quot;kind&quot;:&quot;modal&quot;,&quot;label&quot;:&quot;Supplier response dialog&quot;,&quot;template&quot;:&quot;procurement/purchase_orders.html&quot;,&quot;blueprint&quot;:&quot;procurement&quot;,&quot;endpoint&quot;:&quot;procurement.purchase_orders&quot;,&quot;mount&quot;:&quot;#supplierResponseLineApprovals&quot;,&quot;values&quot;:{&quot;page_mode&quot;:&quot;all&quot;},&quot;renderer&quot;:&quot;supplier-response&quot;,&quot;scripts&quot;:[&quot;js/supplier_confirmation.js&quot;]}" class="erp-table compact-table supplier-confirmation-table supplier-response-entry" data-layout-module="Procurement" data-layout-label="Supplier Confirmation · Response Lines" data-layout-permissions="procurement_pending_orders,procurement_open_orders,procurement_purchase_orders" data-layout-workspaces="healthcare"><thead><tr><th class="supplier-select-cell" data-layout-column="select"><input type="checkbox" data-sr-select-all aria-label="Select all eligible supplier response lines"></th><th data-layout-column="po_line">PO Line</th><th data-layout-column="item">Item</th><th class="number-cell" data-layout-column="ordered_qty">Ordered</th><th class="number-cell" data-layout-column="recorded_qty">Recorded Response</th><th class="number-cell" data-layout-column="response_qty" data-layout-label="Supplier Confirmed Quantity" data-layout-required="true">${correction?'Corrected Total':'Supplier Confirmed Quantity'}</th><th data-layout-column="eta">ETA</th><th data-layout-column="status">Status</th></tr></thead><tbody></tbody></table></div>`;
    for(const line of review.lines||[]) {
      const {ordered,confirmed,responded}=balance(line),eligible=canSelect(line,review,correction);
      const id=String(line.purchase_order_line_id),local=line.procurement_route==='LOCAL_FACTORY';
      const tr=document.createElement('tr');tr.className='supplier-response-line';tr.dataset.confirmationLine=id;
      const responseNote=(line.confirmation_ready??line.is_issued)===false?'Place this PO version before recording a response.':local?'ETA required for a positive local confirmation.':'';
      const eta=local?`<input type="date" data-sr-eta data-previous="${esc(line.eta||'')}" value="${esc(line.eta||'')}" aria-label="ETA for ${esc(itemText(line))}" disabled>`:esc(line.eta||'Uses response ETD');
      tr.innerHTML=`<td class="supplier-select-cell"><input type="checkbox" data-sr-select data-line-id="${esc(id)}" aria-label="Select PO line ${esc(line.po_line||id)} — ${esc(itemText(line))}" ${eligible?'':'disabled'}></td><td class="mono">${esc(line.po_line||id)}</td><td><strong class="supplier-item-inline">${esc(itemText(line))}</strong><details class="supplier-line-remarks"><summary>Line remarks</summary>${line.remarks?`<p>${esc(line.remarks)}</p>`:''}<textarea data-sr-remarks maxlength="2000" rows="2" aria-label="Supplier remarks for ${esc(itemText(line))}" disabled>${correction?esc(line.remarks||''):''}</textarea></details></td><td class="number-cell">${fmt(ordered)}</td><td class="number-cell">${responded?fmt(confirmed):'—'}${additional(ordered,confirmed,responded)}</td><td class="number-cell"><input type="text" inputmode="numeric" pattern="[0-9]*" maxlength="19" class="quantity-manual" data-sr-approved data-line-id="${esc(id)}" data-current="${ordered}" data-confirmed="${confirmed}" data-responded="${responded}" value="${correction&&responded?confirmed:''}" placeholder="Enter quantity" aria-label="${correction?'Corrected Total':'Supplier Confirmed Quantity'} for ${esc(itemText(line))}" disabled>${responseNote?`<small>${esc(responseNote)}</small>`:''}<small class="quantity-overage-message" data-sr-overage hidden></small></td><td>${eta}</td><td data-sr-status>${badge(lineStatus(line))}</td>`;
      tr.dataset.originalStatus=lineStatus(line);host.querySelector('tbody').append(tr);
      tr.querySelector('[data-sr-select]').addEventListener('change',()=>refreshSelection(host,onChange));
      tr.querySelectorAll('[data-sr-approved],[data-sr-eta],[data-sr-remarks]').forEach(input=>input.addEventListener('input',onChange));
    }
    host.querySelector('[data-sr-select-all]').addEventListener('change',event=>{
      host.querySelectorAll('[data-sr-select]:not(:disabled)').forEach(check=>{check.checked=event.target.checked;});refreshSelection(host,onChange);
    });
    refreshSelection(host,()=>{});
  }
  function recalc(host,output,{correction=false}={}) {
    let invalid=false,positive=0,changed=0;
    for(const input of host.querySelectorAll('[data-sr-approved]')) {
      const tr=input.closest('tr'),error=tr.querySelector('[data-sr-overage]'),eta=tr.querySelector('[data-sr-eta]');let message='',warning='';
      try {
        const ordered=quantity(input.dataset.current),before=quantity(input.dataset.confirmed),existing=input.dataset.responded==='true';
        const selected=tr.querySelector('[data-sr-select]').checked&&!input.disabled;
        if(selected&&input.value.trim()==='')throw Error('Enter the supplier quantity for this selected line, or clear its selection.');
        const after=selected?quantity(input.value):before;
        if(selected&&eta&&after>0n&&(!eta.value||!eta.checkValidity()))throw Error('Enter a valid ETA for this positive local confirmation.');
        if(selected&&after>ordered)warning=`Confirmed quantity exceeds ordered quantity by ${fmt(after-ordered)} PCS. Ordered Quantity stays unchanged.`;
        if(selected)positive++;
        if(selected&&(after!==before||(eta&&eta.value!==eta.dataset.previous)))changed++;
        tr.querySelector('[data-sr-status]').innerHTML=badge(selected?label(ordered,after,true):tr.dataset.originalStatus);
      } catch(e){invalid=true;message=e.message;}
      tr.classList.toggle('invalid',Boolean(message));input.setAttribute('aria-invalid',String(Boolean(message)));error.hidden=!(message||warning);error.textContent=message||warning;
      error.classList.toggle('supplier-additional-info',!message&&Boolean(warning));
    }
    output.textContent=correction?`${positive} selected · ${changed} changed. Corrections require a reason.`:`${positive} selected line${positive===1?'':'s'} ready to save. Unselected lines stay unchanged. Zero records Unable to Supply; lower responses retain the existing shortfall workflow.`;
    return {valid:!invalid&&(correction?changed>0:positive>0),invalid,positive,changed};
  }
  function summaryMarkup(review){
    const s=review?.confirmation_summary;if(!s)return '';
    const awaiting=s.awaiting_purchaser_lines??s.awaiting_requester_lines??0;
    return `<div class="supplier-confirmation-summary" data-supplier-summary>${review.hide_status_badge?'':badge(s.status_label)}<strong>${esc(s.accepted_lines??s.confirmed_lines??0)} of ${esc(s.active_lines??s.total_lines??review.lines?.length??0)} Lines Confirmed</strong><span>${esc(s.waiting_lines??0)} Awaiting Confirmation${awaiting?` · ${esc(awaiting)} Awaiting Purchaser Decision`:''}${s.shortfall_lines?` · ${esc(s.shortfall_lines)} Shortfall`:''}${(s.zero_response_lines??s.unavailable_lines)?` · ${esc(s.zero_response_lines??s.unavailable_lines)} Unable to Supply`:''}</span></div>`;
  }
  function lineTable(host,review,operational=[],{onConfirm=null}={}){
    const byId=new Map(operational.map(line=>[String(line.id_exact??line.id),line]));
    host.innerHTML='<div class="table-wrap"><table class="erp-table supplier-confirmation-table supplier-line-status-table" data-layout-key="procurement.supplier_review" data-layout-context="{&quot;kind&quot;:&quot;right-panel&quot;,&quot;label&quot;:&quot;Record preview&quot;,&quot;host&quot;:&quot;aurora&quot;,&quot;record_kind&quot;:&quot;procurement&quot;,&quot;template&quot;:&quot;procurement/purchase_orders.html&quot;,&quot;blueprint&quot;:&quot;procurement&quot;,&quot;endpoint&quot;:&quot;procurement.purchase_orders&quot;,&quot;values&quot;:{&quot;page_mode&quot;:&quot;all&quot;},&quot;scripts&quot;:[&quot;js/aurora_records.js&quot;,&quot;js/supplier_confirmation.js&quot;],&quot;alternates&quot;:[{&quot;kind&quot;:&quot;modal&quot;,&quot;label&quot;:&quot;Pending Orders supplier review dialog&quot;,&quot;template&quot;:&quot;procurement/purchase_orders.html&quot;,&quot;blueprint&quot;:&quot;procurement&quot;,&quot;endpoint&quot;:&quot;procurement.pending_orders&quot;,&quot;mount&quot;:&quot;#poOrderItems&quot;,&quot;values&quot;:{&quot;page_mode&quot;:&quot;pending&quot;},&quot;id&quot;:&quot;review-dialog&quot;,&quot;host&quot;:null,&quot;scripts&quot;:[&quot;js/supplier_confirmation.js&quot;],&quot;renderer&quot;:&quot;supplier-review&quot;,&quot;enhancer&quot;:&quot;supplier-order-modal&quot;},{&quot;kind&quot;:&quot;modal&quot;,&quot;label&quot;:&quot;Purchase Orders supplier review dialog&quot;,&quot;template&quot;:&quot;procurement/purchase_orders.html&quot;,&quot;blueprint&quot;:&quot;procurement&quot;,&quot;endpoint&quot;:&quot;procurement.purchase_orders&quot;,&quot;mount&quot;:&quot;#poOrderItems&quot;,&quot;values&quot;:{&quot;page_mode&quot;:&quot;all&quot;},&quot;id&quot;:&quot;purchase-orders-dialog&quot;,&quot;host&quot;:null,&quot;scripts&quot;:[&quot;js/supplier_confirmation.js&quot;],&quot;renderer&quot;:&quot;supplier-review&quot;,&quot;enhancer&quot;:&quot;supplier-order-modal&quot;}],&quot;renderer&quot;:&quot;supplier-review&quot;}" data-layout-module="Procurement" data-layout-label="Purchase Orders · Order Lines" data-layout-permissions="procurement_pending_orders,procurement_open_orders,procurement_purchase_orders" data-layout-workspaces="healthcare"><thead><tr><th data-layout-column="po_line">PO Line</th><th data-layout-column="item" data-layout-width="260" data-layout-wrap="true">Item</th><th data-layout-column="ordered_qty" class="number-cell">Ordered Quantity</th><th data-layout-column="responded_qty" class="number-cell">Confirmed Quantity</th><th data-layout-column="waiting_qty" class="number-cell">Pending Quantity</th><th data-layout-column="status">Confirmation Status</th><th data-layout-column="action">Action</th></tr></thead><tbody></tbody></table></div>';
    for(const line of review.lines||[]){
      const id=String(line.purchase_order_line_id),saved=byId.get(id)||{},b=balance(line),row=document.createElement('tr');row.dataset.confirmationLine=id;
      const remarks=line.remarks||saved.comments_text||'';
      row.innerHTML=`<td class="mono">${esc(line.po_line||id)}</td><td><strong class="supplier-item-inline">${esc(itemText(line))}</strong><details data-sr-line-details><summary>Details</summary><div class="supplier-line-detail"><span>ETA: ${esc(line.eta||'—')}</span><span>${line.procurement_route==='LOCAL_FACTORY'?'Received':'Dispatched'}: ${fmt(line.procurement_route==='LOCAL_FACTORY'?(line.local_received_qty??0):(line.dispatched_qty??saved.dispatched_qty??0))}</span>${line.cancelled_qty?`<span>Cancelled: ${fmt(line.cancelled_qty)}</span>`:''}${remarks?`<p class="proc-po-comment-text">${esc(remarks)}</p>`:''}${line.awaiting_requester_approval?`<span>Proposed: ${fmt(line.factory_proposed_qty_exact??0)}${line.factory_proposed_eta?' · ETA '+esc(line.factory_proposed_eta):''}</span>`:''}</div></details></td><td class="number-cell">${fmt(saved.ordered_qty_exact??line.ordered_qty_exact??line.ordered_qty??b.ordered)}</td><td class="number-cell">${b.responded?fmt(b.confirmed):'—'}${additional(b.ordered,b.confirmed,b.responded)}</td><td class="number-cell">${fmt(b.responded?0n:b.ordered)}</td><td>${badge(lineStatus(line))}${line.confirmation_blocker?`<small class="cell-secondary">${esc(line.confirmation_blocker)}</small>`:''}</td><td></td>`;
      const button=document.createElement('button');button.type='button';button.className='btn btn-row-action';
      if(onConfirm&&canSelect(line,review,false)){button.textContent='Confirm Quantity';button.dataset.confirmSupplierLine=id;button.addEventListener('click',()=>onConfirm(id));}
      else{button.textContent='View';button.addEventListener('click',()=>{const detail=row.querySelector('[data-sr-line-details]');detail.open=!detail.open;});}
      if(line.issue_amendment_url){
        const target=new URL(line.issue_amendment_url,location.href);
        if(target.origin===location.origin){const issue=document.createElement('a');issue.href=target.href;issue.className='btn btn-row-action';issue.textContent='Issue / Place Amendment';row.lastElementChild.append(issue);}
      }else row.lastElementChild.append(button);
      host.querySelector('tbody').append(row);
    }
  }
  function decorateReview(host,operational=[],{pageMode='',canQtyAdjust=false,onAdjust=null}={}){
    for(const line of operational){const id=String(line.id_exact??line.id);const tr=[...host.querySelectorAll('[data-confirmation-line]')].find(row=>row.dataset.confirmationLine===id);
      const itemCell=tr?.children[1];if(!itemCell)continue;
      if(pageMode==='all'){
        const action=document.createElement('button');action.type='button';action.className='btn btn-ghost btn-small';action.dataset.procLineComment=id;action.textContent='Line Comment';itemCell.append(action);
        if(canQtyAdjust){const adjust=document.createElement('button');adjust.type='button';adjust.className='btn btn-secondary btn-small apex-po-qty-action-btn';adjust.dataset.apexPoLineQty='';adjust.textContent='Update Quantity';if(onAdjust)adjust.addEventListener('click',()=>onAdjust(line));const cell=tr.lastElementChild,actions=document.createElement('div');actions.className='supplier-review-actions';actions.append(...cell.childNodes,adjust);cell.append(actions);}
      }
      else if(line.comments_text){const note=document.createElement('details');const label=document.createElement('summary');label.textContent='Product comments';const text=document.createElement('p');text.className='proc-po-comment-text';text.textContent=line.comments_text;note.append(label,text);itemCell.append(note);}
    }
  }
  function breakdown(host,review,operational=[]){lineTable(host,review,operational);}
  function summary(host,review,fetchJson) {
    if(!host)return;const summary=review.confirmation_summary;if(!summary){host.replaceChildren();return;}
    host.innerHTML=summaryMarkup(review);
    if(!review.history_url||!fetchJson)return;
    const details=document.createElement('details');details.className='supplier-confirmation-history';details.innerHTML='<summary>Supplier Response History</summary><div data-confirmation-events></div><div class="form-actions"><button type="button" class="btn btn-ghost btn-small" data-history-prev>Previous</button><span data-history-page></span><button type="button" class="btn btn-ghost btn-small" data-history-next>Next</button></div>';
    host.append(details);let page=1,loading=false,loaded=false;const names=new Map((review.lines||[]).map(row=>[String(row.purchase_order_line_id),row.item_name]));
    async function load(){if(loading)return;loading=true;const output=details.querySelector('[data-confirmation-events]');output.replaceChildren(window.ApexModuleLoading?.localCard('Supplier Responses',true) || 'Loading supplier response history…');
      try {const url=new URL(review.history_url,location.origin);url.searchParams.set('page',page);const data=await fetchJson(url.toString());
        output.innerHTML=(data.events||[]).map(event=>`<article><strong>${esc(event.actor)}</strong> · ${esc(event.timestamp)} · ${esc(event.status.replaceAll('_',' '))}${event.response_mode?.startsWith('FACTORY_')?' · Factory response':event.response_mode==='LINE_RESPONSE'?'':' · Historical incremental confirmation'}<p>${esc(event.remarks||'')}</p><div class="table-wrap"><table class="erp-table compact-table" data-layout-key="procurement.supplier_response_history" data-layout-defaults="source" data-layout-module="Procurement" data-layout-label="Supplier Confirmation · Historical Line Changes" data-layout-permissions="procurement_pending_orders,procurement_open_orders,procurement_purchase_orders" data-layout-workspaces="healthcare" data-layout-context="{&quot;kind&quot;:&quot;modal&quot;,&quot;template&quot;:&quot;procurement/purchase_orders.html&quot;,&quot;blueprint&quot;:&quot;procurement&quot;,&quot;endpoint&quot;:&quot;procurement.purchase_orders&quot;,&quot;label&quot;:&quot;Operational table&quot;,&quot;mount&quot;:&quot;#poConfirmationSummary&quot;,&quot;values&quot;:{&quot;page_mode&quot;:&quot;all&quot;}}"><thead><tr><th data-layout-column="item_line" data-layout-label="Item / PO Line ID" data-layout-required="false" data-layout-fixed="false">Item / PO Line ID</th><th data-layout-column="previous_qty" data-layout-label="Previous" data-layout-required="false" data-layout-fixed="false">Previous</th><th data-layout-column="response_qty" data-layout-label="Response Qty" data-layout-required="false" data-layout-fixed="false">${event.response_mode==='LINE_RESPONSE'?'Response recorded':'Added'}</th><th data-layout-column="recorded_qty" data-layout-label="Recorded Total" data-layout-required="false" data-layout-fixed="false">Recorded Total</th><th data-layout-column="shortfall_qty" data-layout-label="Shortfall" data-layout-required="false" data-layout-fixed="false">Shortfall</th><th data-layout-column="waiting_qty" data-layout-label="Waiting at Event" data-layout-required="false" data-layout-fixed="false">Waiting at Event</th><th data-layout-column="eta_before" data-layout-label="ETA Before" data-layout-required="false" data-layout-fixed="false">ETA Before</th><th data-layout-column="eta_after" data-layout-label="ETA After" data-layout-required="false" data-layout-fixed="false">ETA After</th></tr></thead><tbody>${event.lines.map(row=>`<tr><td>${esc(names.get(String(row.purchase_order_line_id))||row.purchase_order_line_id)}</td><td>${fmt(row.previous_qty)}</td><td>${signedFmt(row.added_qty)}</td><td>${fmt(row.current_qty)}</td><td>${fmt(row.shortfall_qty||0)}</td><td>${fmt(row.waiting_qty)}</td><td>${esc(row.previous_eta||'—')}</td><td>${esc(row.current_eta||'—')}</td></tr>`).join('')}</tbody></table></div></article>`).join('')||'No response events recorded. Earlier Supplier Response audit history remains unchanged.';
        details.querySelector('[data-history-prev]').disabled=!data.has_prev;details.querySelector('[data-history-next]').disabled=!data.has_next;details.querySelector('[data-history-page]').textContent=`Page ${page}`;page=Number(data.page||1);loaded=true;
        window.ApexPagination.enhance(details.querySelector('.form-actions'),{page,pages:data.pages,total:data.total,recordLabel:'responses',onPageChange:target=>{if(!loading){page=target;load();}}});
      }catch(e){output.textContent=e.message;}finally{loading=false;}}
    details.addEventListener('toggle',()=>{if(details.open&&!loaded)load();});details.querySelector('[data-history-prev]').onclick=()=>{if(!loading){page=Math.max(1,page-1);load();}};details.querySelector('[data-history-next]').onclick=()=>{if(!loading){page++;load();}};
  }
  window.ApexSupplierConfirmation={entry,recalc,breakdown,lineTable,decorateReview,summary,summaryMarkup,lineStatus,badge,selectLine,selectedInputs,quantity,fmt};
})();

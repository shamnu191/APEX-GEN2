/* Supplier line responses: blank is unanswered; explicit zero is a Shortfall. */
(() => {
  'use strict';
  const esc = value => String(value ?? '').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const quantity = value => {const raw=String(value??'0').trim();if(!/^\d+$/.test(raw)||BigInt(raw)>9223372036854775807n)throw Error('Enter a nonnegative whole quantity.');return BigInt(raw);};
  const fmt = value => quantity(value).toLocaleString();
  const signedFmt=value=>{const raw=String(value??'0');if(!/^-?\d+$/.test(raw))throw Error('Invalid recorded quantity change.');return BigInt(raw).toLocaleString();};
  const balance = line => ({ordered:quantity(line.current_qty_exact??line.current_qty??0),confirmed:quantity(line.confirmed_qty_exact??line.approved_qty??0),responded:line.response_recorded===true});
  const label=(ordered,confirmed,responded)=>ordered===0n?'No Active Requirement':!responded?'Waiting for Confirmation':confirmed<ordered?'Shortfall':confirmed>ordered?'Confirmed — Above Ordered Quantity':'Confirmed';
  const tone=text=>text.startsWith('Confirmed')?'success':text==='Shortfall'?'danger':text==='Partially Confirmed'?'warning':'neutral';
  const additional=(ordered,confirmed,responded)=>responded&&confirmed>ordered?`<small class="supplier-additional-info">Additional: ${fmt(confirmed-ordered)}</small>`:'';
  const badge=text=>`<span class="status-badge supplier-confirmation-${tone(text)}">${esc(text)}</span>`;
  function entry(host,review,{correction=false,onChange=()=>{}}={}) {
    host.innerHTML='<div class="table-wrap"><table data-layout-key="procurement.supplier_response" class="erp-table compact-table supplier-confirmation-table"><thead><tr><th data-layout-column="po_line">PO Line</th><th data-layout-column="item">Item</th><th data-layout-column="ordered_qty">Ordered Quantity</th><th data-layout-column="recorded_qty">Recorded Response</th><th data-layout-column="response_qty">'+(correction?'Corrected Total':'Supplier Responded Quantity')+'</th><th data-layout-column="shortfall_qty">Shortfall Quantity</th><th data-layout-column="waiting_qty">Waiting for Confirmation</th><th data-layout-column="status">Status</th><th data-layout-column="eta">ETA</th></tr></thead><tbody></tbody></table></div>';
    for(const [index,line] of (review.lines||[]).entries()) {
      const {ordered,confirmed,responded}=balance(line),waiting=responded?0n:ordered,shortfall=responded&&ordered>confirmed?ordered-confirmed:0n;
      const tr=document.createElement('tr');tr.className='supplier-response-line';
      const local=line.procurement_route==='LOCAL_FACTORY',unissued=line.is_issued===false;
      const responseNote=unissued?'Place the PO before recording a response.':local?'ETA is required for a positive local confirmation.':'';
      const disabled=unissued||ordered===0n||(!correction&&responded);
      const eta=local?`<input type="date" data-sr-eta data-previous="${esc(line.eta||'')}" value="${esc(line.eta||'')}" aria-label="ETA for ${esc(line.item_name)}" ${disabled?'disabled':''}>`:esc(line.eta||'—');
      tr.innerHTML=`<td class="mono">${esc(line.po_line||index+1)}</td><td><strong>${esc(line.item_name)}</strong><small>${esc(line.item_code)} · ${esc(line.nupco_code||'')}</small></td><td>${fmt(ordered)}</td><td>${responded?fmt(confirmed):'Not Yet Responded'}${additional(ordered,confirmed,responded)}</td><td><input type="text" inputmode="numeric" pattern="[0-9]*" maxlength="19" class="quantity-manual" data-sr-approved data-line-id="${esc(line.purchase_order_line_id)}" data-current="${ordered}" data-confirmed="${confirmed}" data-responded="${responded}" value="${correction&&responded?confirmed:''}" placeholder="Unanswered" aria-label="${correction?'Corrected Total':'Supplier Responded Quantity'} for ${esc(line.item_name)}" ${disabled?'disabled':''}>${responseNote?`<small>${esc(responseNote)}</small>`:''}<small class="quantity-overage-message" data-sr-overage hidden></small></td><td><strong data-sr-shortfall>${fmt(shortfall)}</strong></td><td><strong data-sr-waiting>${fmt(waiting)}</strong><small data-sr-waiting-label>${waiting?'Waiting for Confirmation':''}</small></td><td data-sr-status>${badge(label(ordered,confirmed,responded))}</td><td>${eta}</td>`;
      host.querySelector('tbody').append(tr);
      tr.querySelectorAll('input').forEach(input=>{input.addEventListener('input',onChange);input.addEventListener('wheel',event=>event.currentTarget.blur(),{passive:true});});
    }
  }
  function recalc(host,output,{correction=false}={}) {
    let invalid=false,positive=0,changed=0;
    for(const input of host.querySelectorAll('[data-sr-approved]')) {
      const tr=input.closest('tr'),error=tr.querySelector('[data-sr-overage]'),eta=tr.querySelector('[data-sr-eta]');let message='',warning='';
      try {
        const ordered=quantity(input.dataset.current),before=quantity(input.dataset.confirmed),existing=input.dataset.responded==='true';
        const typed=!input.disabled&&input.value.trim()!=='';
        const after=typed?quantity(input.value):before,responded=existing||typed;
        if(typed&&eta&&after>0n&&(!eta.value||!eta.checkValidity()))throw Error('Enter a valid ETA for this positive local confirmation.');
        if(typed&&after>ordered)warning=`Confirmed quantity exceeds ordered quantity by ${fmt(after-ordered)} PCS. Ordered Quantity stays unchanged.`;
        if(typed)positive++;if(typed&&(after!==before||(eta&&eta.value!==eta.dataset.previous)))changed++;
        const shortfall=responded&&ordered>after?ordered-after:0n,waiting=responded?0n:ordered;
        tr.querySelector('[data-sr-shortfall]').textContent=fmt(shortfall);tr.querySelector('[data-sr-waiting]').textContent=fmt(waiting);
        tr.querySelector('[data-sr-waiting-label]').textContent=waiting?'Waiting for Confirmation':'';
        tr.querySelector('[data-sr-status]').innerHTML=badge(label(ordered,after,responded));
      } catch(e){invalid=true;message=e.message;}
      tr.classList.toggle('invalid',Boolean(message));error.hidden=!(message||warning);error.textContent=message||warning;
      error.classList.toggle('supplier-additional-info',!message&&Boolean(warning));
    }
    output.textContent=correction?`${changed} line(s) changed. Corrections require a reason.`:`${positive} line(s) answered. Blank stays Waiting; 0 records Unable to Supply. A lower response creates Shortfall.`;
    return {valid:!invalid&&(correction?changed>0:positive>0),invalid,positive,changed};
  }
  function breakdown(host,review,operational=[]) {
    const byId=new Map(operational.map(row=>[String(row.id),row]));
    host.innerHTML='<div class="table-wrap"><table data-layout-key="procurement.supplier_review" class="erp-table compact-table supplier-confirmation-table"><thead><tr><th data-layout-column="po_line">PO Line</th><th data-layout-column="item">Item</th><th data-layout-column="ordered_qty">Ordered Quantity</th><th data-layout-column="responded_qty">Supplier Responded Quantity</th><th data-layout-column="shortfall_qty">Shortfall Quantity</th><th data-layout-column="waiting_qty">Waiting for Confirmation</th><th data-layout-column="status">Line Confirmation Status</th><th data-layout-column="eta">ETA</th><th data-layout-column="movement_qty">Received / Dispatched Quantity</th></tr></thead><tbody></tbody></table></div>';
    for(const [index,line] of (review.lines||[]).entries()) {
      const {ordered,confirmed,responded}=balance(line),waiting=(responded||line.awaiting_requester_approval)?0n:ordered,shortfall=responded&&ordered>confirmed?ordered-confirmed:0n;
      const tr=document.createElement('tr');tr.dataset.confirmationLine=String(line.purchase_order_line_id);
      tr.innerHTML=`<td class="mono">${esc(line.po_line||index+1)}</td><td><strong>${esc(line.item_name)}</strong><small>${esc(line.item_code)} · ${esc(line.nupco_code||'')}</small></td><td>${fmt(ordered)}</td><td>${responded?fmt(confirmed):(review.read_only?'Not Yet Accepted':'—')}${additional(ordered,confirmed,responded)}${line.awaiting_requester_approval?`<small class="supplier-additional-info">Proposed: ${fmt(line.factory_proposed_qty_exact)}${line.factory_proposed_eta?' · ETA '+esc(line.factory_proposed_eta):''}</small>`:''}</td><td>${fmt(shortfall)}</td><td><strong>${fmt(waiting)}</strong>${waiting?'<small>Waiting for Confirmation</small>':''}</td><td>${badge(line.awaiting_requester_approval?'Awaiting Requester Confirmation':label(ordered,confirmed,responded))}</td><td>${esc(line.eta||'—')}</td><td>${line.procurement_route==='LOCAL_FACTORY'?fmt(line.local_received_qty||0):fmt(line.dispatched_qty??byId.get(String(line.purchase_order_line_id))?.dispatched_qty??0)}<small>${line.procurement_route==='LOCAL_FACTORY'?'Local received':'Dispatched'}</small></td>`;
      host.querySelector('tbody').append(tr);
    }
  }
  function summary(host,review,fetchJson) {
    if(!host)return;const summary=review.confirmation_summary;if(!summary){host.replaceChildren();return;}
    host.innerHTML=`<div class="supplier-confirmation-summary">${review.hide_status_badge?'':badge(summary.status_label)}<span>${esc(summary.confirmed_lines)} confirmed lines · ${esc(summary.shortfall_lines)} shortfall · ${esc(summary.waiting_lines)} waiting${summary.awaiting_requester_lines?` · ${esc(summary.awaiting_requester_lines)} awaiting requester`:""}</span></div>`;
    if(!review.history_url||!fetchJson)return;
    const details=document.createElement('details');details.className='supplier-confirmation-history';details.innerHTML='<summary>Supplier Response History</summary><div data-confirmation-events></div><div class="form-actions"><button type="button" class="btn btn-ghost btn-small" data-history-prev>Previous</button><span data-history-page></span><button type="button" class="btn btn-ghost btn-small" data-history-next>Next</button></div>';
    host.append(details);let page=1,loading=false,loaded=false;const names=new Map((review.lines||[]).map(row=>[String(row.purchase_order_line_id),row.item_name]));
    async function load(){if(loading)return;loading=true;const output=details.querySelector('[data-confirmation-events]');output.textContent='Loading supplier response history…';
      try {const url=new URL(review.history_url,location.origin);url.searchParams.set('page',page);const data=await fetchJson(url.toString());
        output.innerHTML=(data.events||[]).map(event=>`<article><strong>${esc(event.actor)}</strong> · ${esc(event.timestamp)} · ${esc(event.status.replaceAll('_',' '))}${event.response_mode?.startsWith('FACTORY_')?' · Factory response':event.response_mode==='LINE_RESPONSE'?'':' · Historical incremental confirmation'}<p>${esc(event.remarks||'')}</p><div class="table-wrap"><table class="erp-table compact-table"><thead><tr><th>Item / PO Line ID</th><th>Previous</th><th>${event.response_mode==='LINE_RESPONSE'?'Response recorded':'Added'}</th><th>Recorded Total</th><th>Shortfall</th><th>Waiting at Event</th><th>ETA Before</th><th>ETA After</th></tr></thead><tbody>${event.lines.map(row=>`<tr><td>${esc(names.get(String(row.purchase_order_line_id))||row.purchase_order_line_id)}</td><td>${fmt(row.previous_qty)}</td><td>${signedFmt(row.added_qty)}</td><td>${fmt(row.current_qty)}</td><td>${fmt(row.shortfall_qty||0)}</td><td>${fmt(row.waiting_qty)}</td><td>${esc(row.previous_eta||'—')}</td><td>${esc(row.current_eta||'—')}</td></tr>`).join('')}</tbody></table></div></article>`).join('')||'No response events recorded. Earlier Supplier Response audit history remains unchanged.';
        details.querySelector('[data-history-prev]').disabled=!data.has_prev;details.querySelector('[data-history-next]').disabled=!data.has_next;details.querySelector('[data-history-page]').textContent=`Page ${page}`;page=Number(data.page||1);loaded=true;
        window.ApexPagination.enhance(details.querySelector('.form-actions'),{page,pages:data.pages,total:data.total,recordLabel:'responses',onPageChange:target=>{if(!loading){page=target;load();}}});
      }catch(e){output.textContent=e.message;}finally{loading=false;}}
    details.addEventListener('toggle',()=>{if(details.open&&!loaded)load();});details.querySelector('[data-history-prev]').onclick=()=>{if(!loading){page=Math.max(1,page-1);load();}};details.querySelector('[data-history-next]').onclick=()=>{if(!loading){page++;load();}};
  }
  window.ApexSupplierConfirmation={entry,recalc,breakdown,summary,quantity,fmt};
})();

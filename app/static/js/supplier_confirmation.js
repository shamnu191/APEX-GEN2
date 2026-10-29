/* Supplier line responses: blank is unanswered; explicit zero is a Shortfall. */
(() => {
  'use strict';
  const esc = value => String(value ?? '').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const quantity = value => {const raw=String(value??'0').trim();if(!/^\d+$/.test(raw)||BigInt(raw)>9223372036854775807n)throw Error('Enter a nonnegative whole quantity.');return BigInt(raw);};
  const fmt = value => quantity(value).toLocaleString();
  const balance = line => ({ordered:quantity(line.current_qty_exact??line.current_qty??0),confirmed:quantity(line.confirmed_qty_exact??line.approved_qty??0),responded:line.response_recorded===true});
  const label=(ordered,confirmed,responded)=>ordered===0n?'No Active Requirement':!responded?'Waiting for Confirmation':confirmed<ordered?'Shortfall':'Confirmed';
  const tone=text=>text==='Confirmed'?'success':text==='Shortfall'?'danger':text==='Partially Confirmed'?'warning':'neutral';
  const badge=text=>`<span class="status-badge supplier-confirmation-${tone(text)}">${esc(text)}</span>`;
  function entry(host,review,{correction=false,onChange=()=>{}}={}) {
    host.innerHTML='<div class="table-wrap"><table class="erp-table compact-table supplier-confirmation-table"><thead><tr><th>PO Line</th><th>Item</th><th>Ordered Qty</th><th>Recorded Response</th><th>'+(correction?'Corrected Total':'Supplier Responded Qty')+'</th><th>Shortfall Qty</th><th>Waiting for Confirmation</th><th>Status</th></tr></thead><tbody></tbody></table></div>';
    for(const [index,line] of (review.lines||[]).entries()) {
      const {ordered,confirmed,responded}=balance(line),waiting=responded?0n:ordered,shortfall=responded&&ordered>confirmed?ordered-confirmed:0n;
      const tr=document.createElement('tr');tr.className='supplier-response-line';
      tr.innerHTML=`<td class="mono">${esc(line.po_line||index+1)}</td><td><strong>${esc(line.item_name)}</strong><small>${esc(line.item_code)} · ${esc(line.nupco_code||'')}</small></td><td>${fmt(ordered)}</td><td>${responded?fmt(confirmed):'Not Yet Responded'}</td><td><input type="text" inputmode="numeric" pattern="[0-9]*" maxlength="19" class="quantity-manual" data-sr-approved data-line-id="${esc(line.purchase_order_line_id)}" data-current="${ordered}" data-confirmed="${confirmed}" data-responded="${responded}" value="${correction&&responded?confirmed:''}" placeholder="Unanswered" aria-label="${correction?'Corrected Total':'Supplier Responded Qty'} for ${esc(line.item_name)}" ${ordered===0n||(!correction&&responded)?'disabled':''}><small class="quantity-overage-message" data-sr-overage hidden></small></td><td><strong data-sr-shortfall>${fmt(shortfall)}</strong></td><td><strong data-sr-waiting>${fmt(waiting)}</strong><small data-sr-waiting-label>${waiting?'Waiting for Confirmation':''}</small></td><td data-sr-status>${badge(label(ordered,confirmed,responded))}</td>`;
      host.querySelector('tbody').append(tr);tr.querySelector('input').addEventListener('input',onChange);
      tr.querySelector('input').addEventListener('wheel',event=>event.currentTarget.blur(),{passive:true});
    }
  }
  function recalc(host,output,{correction=false}={}) {
    let invalid=false,positive=0,changed=0;
    for(const input of host.querySelectorAll('[data-sr-approved]')) {
      const tr=input.closest('tr'),error=tr.querySelector('[data-sr-overage]');let message='';
      try {
        const ordered=quantity(input.dataset.current),before=quantity(input.dataset.confirmed),existing=input.dataset.responded==='true';
        const typed=!input.disabled&&input.value.trim()!=='';
        const after=typed?quantity(input.value):before,responded=existing||typed;
        if(typed&&after>ordered)throw Error('Supplier response exceeds Effective Ordered Qty.');
        if(typed)positive++;if(typed&&after!==before)changed++;
        const shortfall=responded&&ordered>after?ordered-after:0n,waiting=responded?0n:ordered;
        tr.querySelector('[data-sr-shortfall]').textContent=fmt(shortfall);tr.querySelector('[data-sr-waiting]').textContent=fmt(waiting);
        tr.querySelector('[data-sr-waiting-label]').textContent=waiting?'Waiting for Confirmation':'';
        tr.querySelector('[data-sr-status]').innerHTML=badge(label(ordered,after,responded));
      } catch(e){invalid=true;message=e.message;}
      tr.classList.toggle('invalid',Boolean(message));error.hidden=!message;error.textContent=message;
    }
    output.textContent=correction?`${changed} line(s) changed. Corrections require a reason.`:`${positive} line(s) answered. Blank stays Waiting; 0 records Unable to Supply. A lower response creates Shortfall.`;
    return {valid:!invalid&&(correction?changed>0:positive>0),invalid,positive,changed};
  }
  function breakdown(host,review,operational=[]) {
    const byId=new Map(operational.map(row=>[String(row.id),row]));
    host.innerHTML='<div class="table-wrap"><table class="erp-table compact-table supplier-confirmation-table"><thead><tr><th>PO Line</th><th>Item</th><th>Ordered Qty</th><th>Supplier Responded Qty</th><th>Shortfall Qty</th><th>Waiting for Confirmation</th><th>Line Confirmation Status</th><th>Dispatched Qty</th></tr></thead><tbody></tbody></table></div>';
    for(const [index,line] of (review.lines||[]).entries()) {
      const {ordered,confirmed,responded}=balance(line),waiting=responded?0n:ordered,shortfall=responded&&ordered>confirmed?ordered-confirmed:0n;
      const tr=document.createElement('tr');tr.dataset.confirmationLine=String(line.purchase_order_line_id);
      tr.innerHTML=`<td class="mono">${esc(line.po_line||index+1)}</td><td><strong>${esc(line.item_name)}</strong><small>${esc(line.item_code)} · ${esc(line.nupco_code||'')}</small></td><td>${fmt(ordered)}</td><td>${responded?fmt(confirmed):'—'}</td><td>${fmt(shortfall)}</td><td><strong>${fmt(waiting)}</strong>${waiting?'<small>Waiting for Confirmation</small>':''}</td><td>${badge(label(ordered,confirmed,responded))}</td><td>${fmt(line.dispatched_qty??byId.get(String(line.purchase_order_line_id))?.dispatched_qty??0)}</td>`;
      host.querySelector('tbody').append(tr);
    }
  }
  function summary(host,review,fetchJson) {
    if(!host)return;const summary=review.confirmation_summary;if(!summary){host.replaceChildren();return;}
    host.innerHTML=`<div class="supplier-confirmation-summary">${badge(summary.status_label)}<span>${esc(summary.confirmed_lines)} confirmed lines · ${esc(summary.shortfall_lines)} shortfall · ${esc(summary.waiting_lines)} waiting</span></div>`;
    if(!review.history_url||!fetchJson)return;
    const details=document.createElement('details');details.className='supplier-confirmation-history';details.innerHTML='<summary>Supplier Response History</summary><div data-confirmation-events></div><div class="form-actions"><button type="button" class="btn btn-ghost btn-small" data-history-prev>Previous</button><span data-history-page></span><button type="button" class="btn btn-ghost btn-small" data-history-next>Next</button></div>';
    host.append(details);let page=1,loading=false,loaded=false;const names=new Map((review.lines||[]).map(row=>[String(row.purchase_order_line_id),row.item_name]));
    async function load(){if(loading)return;loading=true;const output=details.querySelector('[data-confirmation-events]');output.textContent='Loading supplier response history…';
      try {const url=new URL(review.history_url,location.origin);url.searchParams.set('page',page);const data=await fetchJson(url.toString());
        output.innerHTML=(data.events||[]).map(event=>`<article><strong>${esc(event.actor)}</strong> · ${esc(event.timestamp)} · ${esc(event.status.replaceAll('_',' '))}${event.response_mode==='LINE_RESPONSE'?'':' · Historical incremental confirmation'}<p>${esc(event.remarks||'')}</p><div class="table-wrap"><table class="erp-table compact-table"><thead><tr><th>Item / PO Line ID</th><th>Previous</th><th>${event.response_mode==='LINE_RESPONSE'?'Response recorded':'Added'}</th><th>Recorded Total</th><th>Shortfall</th><th>Waiting at Event</th></tr></thead><tbody>${event.lines.map(row=>`<tr><td>${esc(names.get(String(row.purchase_order_line_id))||row.purchase_order_line_id)}</td><td>${fmt(row.previous_qty)}</td><td>${fmt(row.added_qty)}</td><td>${fmt(row.current_qty)}</td><td>${fmt(row.shortfall_qty||0)}</td><td>${fmt(row.waiting_qty)}</td></tr>`).join('')}</tbody></table></div></article>`).join('')||'No response events recorded. Earlier Supplier Response audit history remains unchanged.';
        details.querySelector('[data-history-prev]').disabled=!data.has_prev;details.querySelector('[data-history-next]').disabled=!data.has_next;details.querySelector('[data-history-page]').textContent=`Page ${page}`;loaded=true;
      }catch(e){output.textContent=e.message;}finally{loading=false;}}
    details.addEventListener('toggle',()=>{if(details.open&&!loaded)load();});details.querySelector('[data-history-prev]').onclick=()=>{if(!loading){page=Math.max(1,page-1);load();}};details.querySelector('[data-history-next]').onclick=()=>{if(!loading){page++;load();}};
  }
  window.ApexSupplierConfirmation={entry,recalc,breakdown,summary,quantity,fmt};
})();

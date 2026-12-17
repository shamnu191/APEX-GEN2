(()=>{
  // Column preferences remain available on the split page and apply in Full View.
  if(!document.getElementById('invoiceWorkspace'))return;
  const labels={po:'PO',line:'Line',po_type:'PO Type',invoice_number:'Invoice Number',item:'Item',invoice_qty:'Invoice Quantity',receipt:'Receipt',asn:'ASN',gr:'GR',sus:'SUS',value:'Value',paid:'Paid',payment_date:'Payment Date',tender:'Tender',hospital:'Hospital / NUPCO Store',sales_rep:'Sales Rep',created:'Created',remarks:'Remarks',status:'Status'};
  const keys=Object.keys(labels),storageKey='apex.invoice.visibleColumns.v1';
  const panel=document.getElementById('invoiceColumnsPanel'),list=document.getElementById('invoiceColumnList'),button=document.getElementById('invoiceColumnsButton');
  const read=()=>{try{const v=JSON.parse(window.ApexWorkspaceStorage.local.getItem(storageKey)||'null');if(Array.isArray(v))return v.filter(k=>keys.includes(k));}catch(_){}return [...keys];};
  let visible=new Set(read().length?read():keys);
  const apply=()=>document.querySelectorAll('[data-invoice-column]').forEach(el=>{const k=el.dataset.invoiceColumn;if(k==='action'||el.dataset.invoiceAlwaysVisible==='true')return;el.classList.toggle('invoice-column-hidden',!visible.has(k));});
  if(list) list.innerHTML=keys.map(k=>`<label><input type="checkbox" value="${k}" ${visible.has(k)||k==='po_type'?'checked':''} ${k==='po_type'?'disabled':''}><span>${labels[k]}</span></label>`).join('');
  apply();
  document.addEventListener('apex:invoice-results-updated',apply);
  button?.addEventListener('click',e=>{e.stopPropagation();panel.hidden=!panel.hidden;});
  document.getElementById('invoiceColumnsShowAll')?.addEventListener('click',()=>list.querySelectorAll('input').forEach(x=>x.checked=true));
  document.getElementById('invoiceColumnsReset')?.addEventListener('click',()=>list.querySelectorAll('input').forEach(x=>x.checked=true));
  document.getElementById('invoiceColumnsApply')?.addEventListener('click',()=>{visible=new Set([...list.querySelectorAll('input:checked')].map(x=>x.value));if(!visible.size)visible=new Set(['po','line','invoice_number','item']);try{window.ApexWorkspaceStorage.local.setItem(storageKey,JSON.stringify([...visible]));}catch(_){}apply();panel.hidden=true;});
  document.addEventListener('click',e=>{if(panel&&!panel.hidden&&!panel.contains(e.target)&&e.target!==button)panel.hidden=true;});


})();

// Premium read-only Invoice quick-view drawer. Full edit workflow remains on the canonical details page.
(()=>{
  const drawer=document.getElementById('invoiceQuickDrawer'),backdrop=document.getElementById('invoiceQuickDrawerBackdrop'),body=document.getElementById('invoiceQuickDrawerBody'),full=document.getElementById('invoiceQuickDrawerFullPage');
  if(!drawer||!backdrop||!body||!full)return;
  let opener=null;
  const close=()=>{drawer.classList.remove('open');drawer.setAttribute('aria-hidden','true');backdrop.hidden=true;document.body.classList.remove('apex-drawer-open');opener?.focus?.();};
  const bindTabs=()=>{const tabs=[...body.querySelectorAll('[data-invoice-drawer-tab]')];tabs.forEach(tab=>tab.addEventListener('click',()=>{tabs.forEach(x=>x.classList.toggle('is-active',x===tab));body.querySelectorAll('[data-invoice-drawer-panel]').forEach(panel=>panel.hidden=panel.dataset.invoiceDrawerPanel!==tab.dataset.invoiceDrawerTab);}));};
  document.addEventListener('click',async event=>{const btn=event.target.closest('[data-invoice-quick-view]');if(!btn)return;opener=btn;body.innerHTML=window.ApexModuleLoading?.localCard('Invoice',true).outerHTML || '<div class="drawer-loading">Loading Invoice…</div>';full.href=btn.dataset.fullUrl||'#';backdrop.hidden=false;drawer.classList.add('open');drawer.setAttribute('aria-hidden','false');document.body.classList.add('apex-drawer-open');try{const r=await fetch(btn.dataset.url,{credentials:'same-origin',headers:{'X-Requested-With':'XMLHttpRequest'}});const html=await r.text();if(!r.ok)throw new Error(html||'Unable to load Invoice.');body.innerHTML=html;bindTabs();}catch(e){body.innerHTML=`<div class="modal-error">${String(e.message||e).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))}</div>`;}});
  drawer.querySelectorAll('[data-invoice-drawer-close]').forEach(x=>x.addEventListener('click',close));backdrop.addEventListener('click',close);document.addEventListener('keydown',e=>{if(e.key==='Escape'&&drawer.classList.contains('open'))close();});
})();

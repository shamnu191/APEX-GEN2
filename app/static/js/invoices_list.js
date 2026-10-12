(()=>{
  const table=document.querySelector('.invoice-list-table'); if(!table)return;
  const labels={po:'PO',line:'Line',invoice_number:'Invoice Number',item:'Item',invoice_qty:'Invoice Qty',receipt:'Receipt',asn:'ASN',gr:'GR',sus:'SUS',value:'Value',paid:'Paid',payment_date:'Payment Date',tender:'Tender',hospital:'Hospital / NUPCO Store',sales_rep:'Sales Rep',created:'Created'};
  const keys=Object.keys(labels),storageKey='apex.invoice.visibleColumns.v1';
  const panel=document.getElementById('invoiceColumnsPanel'),list=document.getElementById('invoiceColumnList'),button=document.getElementById('invoiceColumnsButton');
  const read=()=>{try{const v=JSON.parse(localStorage.getItem(storageKey)||'null');if(Array.isArray(v))return v.filter(k=>keys.includes(k));}catch(_){}return [...keys];};
  let visible=new Set(read().length?read():keys);
  const apply=()=>document.querySelectorAll('[data-invoice-column]').forEach(el=>{const k=el.dataset.invoiceColumn;if(k==='action'||el.dataset.invoiceAlwaysVisible==='true')return;el.classList.toggle('invoice-column-hidden',!visible.has(k));});
  if(list) list.innerHTML=keys.map(k=>`<label><input type="checkbox" value="${k}" ${visible.has(k)?'checked':''}><span>${labels[k]}</span></label>`).join('');
  apply();
  button?.addEventListener('click',e=>{e.stopPropagation();panel.hidden=!panel.hidden;});
  document.getElementById('invoiceColumnsShowAll')?.addEventListener('click',()=>list.querySelectorAll('input').forEach(x=>x.checked=true));
  document.getElementById('invoiceColumnsReset')?.addEventListener('click',()=>list.querySelectorAll('input').forEach(x=>x.checked=true));
  document.getElementById('invoiceColumnsApply')?.addEventListener('click',()=>{visible=new Set([...list.querySelectorAll('input:checked')].map(x=>x.value));if(!visible.size)visible=new Set(['po','line','invoice_number','item']);try{localStorage.setItem(storageKey,JSON.stringify([...visible]));}catch(_){}apply();panel.hidden=true;});
  document.addEventListener('click',e=>{if(panel&&!panel.hidden&&!panel.contains(e.target)&&e.target!==button)panel.hidden=true;});

  const modal=document.getElementById('invoiceExcelModal'); if(!modal)return;
  const open=()=>{modal.classList.add('open');modal.setAttribute('aria-hidden','false');document.body.classList.add('modal-open');};
  const close=()=>{modal.classList.remove('open');modal.setAttribute('aria-hidden','true');document.body.classList.remove('modal-open');};
  document.getElementById('invoiceExcelUploadButton')?.addEventListener('click',open);modal.querySelectorAll('[data-invoice-excel-close]').forEach(x=>x.addEventListener('click',close));
  const file=document.getElementById('invoiceExcelFile'),validate=document.getElementById('invoiceExcelValidate'),save=document.getElementById('invoiceExcelSave'),err=document.getElementById('invoiceExcelError'),wrap=document.getElementById('invoiceExcelPreviewWrap'),body=document.getElementById('invoiceExcelPreviewBody'),summary=document.getElementById('invoiceExcelSummary');
  const cfg=window.INVOICE_LIST_CONFIG||{},csrf=document.querySelector('meta[name="csrf-token"]')?.content||'';let rawRows=[];
  const esc=v=>String(v??'').replace(/[&<>'"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;',"'":'&#39;','"':'&quot;'}[c]));
  const showError=m=>{err.textContent=m||'';err.hidden=!m;};
  const render=data=>{const byRow=new Map((data.rows||[]).map(r=>[Number(r.row),r]));const errors=new Map();(data.errors||[]).forEach(e=>{const n=Number(e.row);errors.set(n,[...(errors.get(n)||[]),e.message]);});body.innerHTML=rawRows.map((r,i)=>{const n=i+1,x=byRow.get(n)||{},msgs=errors.get(n)||x.errors||[];return `<tr><td>${n}</td><td class="mono">${esc(r.po_number)}</td><td class="mono">${esc(r.line_number)}</td><td>${esc(x.item_name||'—')}</td><td class="quantity-cell">${Number(x.remaining_qty||0).toLocaleString()}</td><td class="quantity-cell">${esc(r.invoice_qty)}</td><td class="mono">${esc(r.invoice_number)}</td><td>${msgs.length?`<span class="status-badge warning">${esc(msgs.join(' · '))}</span>`:'<span class="status-badge active">Valid</span>'}</td></tr>`;}).join('');wrap.hidden=false;summary.textContent=`${rawRows.length} row(s) · ${data.ok?'Ready to save':'Fix all errors before saving'}`;save.disabled=!data.ok;};
  validate?.addEventListener('click',async()=>{showError('');save.disabled=true;if(!file.files?.[0])return showError('Choose an .xlsx file.');const fd=new FormData();fd.append('file',file.files[0]);validate.disabled=true;validate.textContent='Validating…';try{const r=await fetch(cfg.excelPreviewUrl,{method:'POST',credentials:'same-origin',headers:csrf?{'X-CSRFToken':csrf}:{},body:fd});const d=await r.json().catch(()=>({}));rawRows=d.raw_rows||[];render(d);if(!r.ok)showError(d.error||'Excel validation failed.');}catch(e){showError(e.message||'Unable to validate Excel.');}finally{validate.disabled=false;validate.textContent='Validate Upload';}});
  save?.addEventListener('click',async()=>{if(save.disabled||!rawRows.length)return;showError('');save.disabled=true;save.textContent='Saving All…';try{const r=await fetch(cfg.excelSaveUrl,{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json',Accept:'application/json',...(csrf?{'X-CSRFToken':csrf}:{})},body:JSON.stringify({rows:rawRows})});const d=await r.json().catch(()=>({}));if(!r.ok||!d.ok)throw Object.assign(new Error(d.error||'Excel save failed.'),{data:d});location.href=d.redirect||'/invoices';}catch(e){showError(e.message);save.textContent='Save All';save.disabled=false;}});
})();

// Premium read-only Invoice quick-view drawer. Full edit workflow remains on the canonical details page.
(()=>{
  const drawer=document.getElementById('invoiceQuickDrawer'),backdrop=document.getElementById('invoiceQuickDrawerBackdrop'),body=document.getElementById('invoiceQuickDrawerBody'),full=document.getElementById('invoiceQuickDrawerFullPage');
  if(!drawer||!backdrop||!body||!full)return;
  let opener=null;
  const close=()=>{drawer.classList.remove('open');drawer.setAttribute('aria-hidden','true');backdrop.hidden=true;document.body.classList.remove('apex-drawer-open');opener?.focus?.();};
  const bindTabs=()=>{const tabs=[...body.querySelectorAll('[data-invoice-drawer-tab]')];tabs.forEach(tab=>tab.addEventListener('click',()=>{tabs.forEach(x=>x.classList.toggle('is-active',x===tab));body.querySelectorAll('[data-invoice-drawer-panel]').forEach(panel=>panel.hidden=panel.dataset.invoiceDrawerPanel!==tab.dataset.invoiceDrawerTab);}));};
  document.querySelectorAll('[data-invoice-quick-view]').forEach(btn=>btn.addEventListener('click',async()=>{opener=btn;body.innerHTML='<div class="drawer-loading">Loading Invoice…</div>';full.href=btn.dataset.fullUrl||'#';backdrop.hidden=false;drawer.classList.add('open');drawer.setAttribute('aria-hidden','false');document.body.classList.add('apex-drawer-open');try{const r=await fetch(btn.dataset.url,{credentials:'same-origin',headers:{'X-Requested-With':'XMLHttpRequest'}});const html=await r.text();if(!r.ok)throw new Error(html||'Unable to load Invoice.');body.innerHTML=html;bindTabs();}catch(e){body.innerHTML=`<div class="modal-error">${String(e.message||e).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))}</div>`;}}));
  drawer.querySelectorAll('[data-invoice-drawer-close]').forEach(x=>x.addEventListener('click',close));backdrop.addEventListener('click',close);document.addEventListener('keydown',e=>{if(e.key==='Escape'&&drawer.classList.contains('open'))close();});
})();

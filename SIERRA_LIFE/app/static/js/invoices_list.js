(()=>{
  // The shared header exists in split view too. Only Full View has a table.
  const header=document.querySelector('#invoiceWorkspace .invoice-workspace-head');
  if(!header || header.dataset.invoiceActionsReady)return;
  header.dataset.invoiceActionsReady='1';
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

  const modal=document.getElementById('invoiceExcelModal'); if(!modal)return;
  const open=()=>{modal.classList.add('open');modal.setAttribute('aria-hidden','false');document.body.classList.add('modal-open');};
  const close=()=>{modal.classList.remove('open');modal.setAttribute('aria-hidden','true');document.body.classList.remove('modal-open');};
  document.getElementById('invoiceExcelUploadButton')?.addEventListener('click',open);modal.querySelectorAll('[data-invoice-excel-close]').forEach(x=>x.addEventListener('click',close));
  const file=document.getElementById('invoiceExcelFile'),validate=document.getElementById('invoiceExcelValidate'),save=document.getElementById('invoiceExcelSave'),err=document.getElementById('invoiceExcelError'),wrap=document.getElementById('invoiceExcelPreviewWrap'),body=document.getElementById('invoiceExcelPreviewBody'),summary=document.getElementById('invoiceExcelSummary');
  const cfg=window.INVOICE_LIST_CONFIG||{},csrf=document.querySelector('meta[name="csrf-token"]')?.content||'';
  const errorsWrap=document.getElementById('invoiceExcelErrors'),errorBody=document.getElementById('invoiceExcelErrorBody');
  const errorDownload=document.getElementById('invoiceExcelErrorDownload');
  let token='',validatedFile=null,busy=false,requestVersion=0;
  const showError=m=>{err.textContent=m||'';err.hidden=!m;};
  const reset=()=>{token='';validatedFile=null;save.disabled=true;wrap.hidden=true;if(errorsWrap)errorsWrap.hidden=true;showError('');};
  const row=(values)=>{const tr=document.createElement('tr');values.forEach(value=>{const td=document.createElement('td');td.textContent=value??'—';tr.append(td);});return tr;};
  const render=data=>{
    body.replaceChildren();(data.rows||[]).forEach(r=>body.append(row([r.excel_row||r.row,r.po_number,r.line_number,r.nupco_code,r.item_code,r.item_name,r.remaining_qty,r.invoice_qty,r.invoice_number,r.line_value,(r.errors||[]).join(' · ')||'Valid'])));
    if(errorBody){errorBody.replaceChildren();(data.errors||[]).forEach(e=>errorBody.append(row([e.row,e.column||e.field||'Workbook',e.value,e.reason||e.message,e.expected||''])));}
    if(errorsWrap)errorsWrap.hidden=!(data.errors||[]).length;
    if(errorDownload)errorDownload.hidden=!!data.ok;
    wrap.hidden=false;
    summary.textContent=`${data.line_count??0} row(s) · ${data.invoice_count??0} invoice(s) · ${data.valid_rows??0} valid / ${data.invalid_rows??0} invalid · ${data.error_count??0} error(s). ${data.preview_truncated?'Showing the first 100 preview rows. ':''}${data.errors_truncated?'Showing the first 200 errors. ':''}${data.message||data.error||''}`;
    save.disabled=!data.ok||!data.preview_token;
  };
  const formData=()=>{const f=file.files?.[0];if(!f)throw new Error('Choose an .xlsx file.');const fd=new FormData();fd.append('file',f,f.name);return fd;};
  file?.addEventListener('change',()=>{requestVersion++;reset();});
  validate?.addEventListener('click',async()=>{
    if(busy)return;reset();let fd;try{fd=formData();}catch(e){showError(e.message);return;}
    const selected=file.files[0],version=++requestVersion;busy=true;validate.disabled=true;file.disabled=true;validate.textContent='Validating…';
    try{const r=await fetch(cfg.excelPreviewUrl,{method:'POST',credentials:'same-origin',headers:{Accept:'application/json',...(csrf?{'X-CSRFToken':csrf}:{})},body:fd});const d=await r.json().catch(()=>({}));if(version!==requestVersion)return;render(d);if(!r.ok||!d.ok)showError(d.error||'Correct every error before saving. Nothing has been imported.');else{token=d.preview_token||'';validatedFile=selected;}}
    catch(e){showError(e.message||'Unable to validate Excel.');}finally{busy=false;validate.disabled=false;file.disabled=false;validate.textContent='Validate Upload';}
  });
  save?.addEventListener('click',async()=>{
    if(busy||save.disabled)return;if(!token||validatedFile!==file.files?.[0]){reset();showError('Validate the selected workbook before saving.');return;}
    const fd=formData();fd.append('preview_token',token);showError('');busy=true;save.disabled=true;validate.disabled=true;file.disabled=true;save.textContent='Saving All…';
    try{const r=await fetch(cfg.excelSaveUrl,{method:'POST',credentials:'same-origin',headers:{Accept:'application/json',...(csrf?{'X-CSRFToken':csrf}:{})},body:fd});const d=await r.json().catch(()=>({}));if(!r.ok||!d.ok){if(d.errors)render(d);throw new Error(d.error||'Excel save failed. Revalidate this workbook.');}summary.textContent=d.message||`${d.invoice_count} Invoice(s) imported successfully.`;location.href=d.redirect||'/life/invoices';}
    catch(e){showError(e.message||'Connection interrupted. Retry this same confirmation to check the recorded result; do not create another upload.');save.disabled=!token;}
    finally{busy=false;validate.disabled=false;file.disabled=false;save.textContent='Save All';}
  });
  errorDownload?.addEventListener('click',async()=>{
    if(busy)return;busy=true;errorDownload.disabled=true;showError('');
    try{const r=await fetch(cfg.excelErrorsUrl,{method:'POST',credentials:'same-origin',headers:csrf?{'X-CSRFToken':csrf}:{},body:formData()});if(!r.ok)throw new Error('Unable to create the validation error workbook.');const url=URL.createObjectURL(await r.blob());const link=document.createElement('a');link.href=url;link.download='APEX_Invoice_Upload_Errors.xlsx';link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);}
    catch(e){showError(e.message);}finally{busy=false;errorDownload.disabled=false;}
  });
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

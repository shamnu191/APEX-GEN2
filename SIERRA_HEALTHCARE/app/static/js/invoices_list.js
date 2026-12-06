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

  const modal=document.getElementById('invoiceExcelModal'); if(!modal)return;
  const $=id=>document.getElementById(id),file=$('invoiceExcelFile'),classification=$('invoiceExcelClassification'),validate=$('invoiceExcelValidate'),save=$('invoiceExcelSave');
  const err=$('invoiceExcelError'),wrap=$('invoiceExcelPreviewWrap'),body=$('invoiceExcelPreviewBody'),summary=$('invoiceExcelSummary');
  const cfg=window.INVOICE_LIST_CONFIG||{},csrf=document.querySelector('meta[name="csrf-token"]')?.content||'';
  const errorsWrap=$('invoiceExcelErrors'),errorBody=$('invoiceExcelErrorBody'),errorDownload=$('invoiceExcelErrorDownload');
  let token='',validatedFile=null,busy=false,requestVersion=0,preview=null,options={invoice_classification:'',opening_modes:{}},opener=null;
  const showError=message=>{err.textContent=message||'';err.hidden=!message;};
  const invalidate=()=>{token='';validatedFile=null;save.disabled=true;};
  const reset=()=>{invalidate();preview=null;wrap.hidden=true;errorsWrap.hidden=true;showError('');};
  const open=()=>{opener=document.activeElement;modal.classList.add('open');modal.setAttribute('aria-hidden','false');document.body.classList.add('modal-open');file.focus();};
  const close=()=>{if(busy)return;modal.classList.remove('open');modal.setAttribute('aria-hidden','true');document.body.classList.remove('modal-open');opener?.focus?.();};
  $('invoiceExcelUploadButton')?.addEventListener('click',open);
  modal.querySelectorAll('[data-invoice-excel-close]').forEach(button=>button.addEventListener('click',close));
  modal.addEventListener('keydown',event=>{if(event.key==='Escape'){event.preventDefault();close();}});
  const amount=value=>{
    if(value==null||value==='')return '—';const parts=String(value).split('.');
    try{return BigInt(parts[0]).toLocaleString('en-US')+(parts.length>1?'.'+parts[1]:'');}catch(_){return String(value);}
  };
  const date=value=>{if(!value)return '—';const match=String(value).match(/^(\d{4})-(\d{2})-(\d{2})/);return match?`${match[3]}-${match[2]}-${match[1]}`:String(value);};
  const cell=(value,cls='')=>{
    const td=document.createElement('td'),text=value==null||value===''?'—':String(value);td.title=text;
    if(cls==='invoice-excel-wrap'&&text.includes('\n'))text.split('\n').forEach(part=>{const line=document.createElement('div');line.textContent=part;td.append(line);});
    else td.textContent=text;
    if(cls)td.className=cls;return td;
  };
  const row=values=>{const tr=document.createElement('tr');values.forEach((value,index)=>{const td=cell(value);td.dataset.layoutColumn=['row','field','value','error','expected'][index];tr.append(td);});return tr;};
  const previewKeys=['row','po','line','invoice_number','item','po_type','invoice_qty','remaining_qty','unit_price','vat_rate','value','currency','gr_received','references','workflow_status','payment_status','invoice_date','asn_delivery_date','sales_rep','facility','import_action','status_error'];
  const referenceText=values=>[
    ['ASN','asn_number'],['Proforma','proforma_number'],['Marketplace','marketplace_reference'],['RGR','rgr_number'],
    ['Hospital Upload','hospital_portal_reference'],['NUPCO GR','gr_number'],['NUPCO GR','nupco_gr_number'],['NUPCO Invoice','nupco_invoice_number'],
    ['Hospital Approval','hospital_approval_status'],
  ].filter(([,key])=>values[key]&&(key!=='hospital_approval_status'||values.hospital_portal_reference)).map(([label,key])=>`${label}: ${key==='hospital_approval_status'&&values[key]==='PENDING'?'Submitted':values[key]}`).join('\n');
  function setBusy(value){
    busy=value;validate.disabled=value;file.disabled=value;classification.disabled=value;errorDownload.disabled=value;save.disabled=value||!token||!classification.value;
    modal.querySelectorAll('#invoiceExcelOpening input,#invoiceExcelOpening select,#invoiceExcelOpening button,[data-invoice-excel-close]').forEach(el=>el.disabled=value);
    $('invoiceExcelPrev').disabled=value||!(preview?.preview_offset>0);$('invoiceExcelNext').disabled=value||!preview?.preview_truncated;
    modal.setAttribute('aria-busy',String(value));
  }
  function renderOpening(data){
    const requirements=data.opening_requirements||[],host=$('invoiceExcelOpeningRows');host.replaceChildren();$('invoiceExcelOpening').hidden=!requirements.length;
    const displayed=new Set((data.rows||[]).map(r=>r.excel_row));
    requirements.filter(r=>displayed.has(r.excel_row)).forEach(entry=>{
      const div=document.createElement('div');div.className='invoice-excel-opening-row';div.id=`invoiceExcelOpeningRow-${entry.excel_row}`;
      const label=document.createElement('label');label.textContent=`Row ${entry.excel_row} · ${entry.po_number} / ${entry.line_number} · ${amount(entry.unmatched_qty)} unmatched`;
      const select=document.createElement('select');select.id=`invoiceExcelOpeningMode-${entry.excel_row}`;select.setAttribute('aria-label',`Opening balance treatment for Excel row ${entry.excel_row}`);
      [['','Choose opening treatment'],['NEW','NEW — additional quantity'],['HISTORICAL','HISTORICAL — reconcile opening']].forEach(([key,text])=>select.append(new Option(text,key)));
      const reason=document.createElement('input');reason.id=`invoiceExcelOpeningReason-${entry.excel_row}`;reason.maxLength=2000;reason.placeholder='Historical reconciliation reason';reason.setAttribute('aria-label',`Reconciliation reason for Excel row ${entry.excel_row}`);
      const saved=options.opening_modes[String(entry.excel_row)]||entry;select.value=saved.mode||'';reason.value=saved.reason||'';
      const change=()=>{options.opening_modes[String(entry.excel_row)]={mode:select.value,reason:reason.value.trim()};invalidate();showError('Opening balance treatment changed. Validate again before confirming.');};
      select.addEventListener('change',change);reason.addEventListener('input',change);label.append(select);div.append(label,reason);host.append(div);
    });
  }
  function render(data){
    preview=data;body.replaceChildren();
    (data.rows||[]).forEach(r=>{
      const refs=r.references||{},tr=document.createElement('tr');tr.id=`invoiceExcelPreviewRow-${r.excel_row}`;tr.dataset.importAction=r.action_key||'conflict';
      const values=[r.excel_row,r.po_number,r.line_number,[r.invoice_number,r.invoice_classification_label].filter(Boolean).join('\n'),
        [r.item_name,r.item_code?'Item: '+r.item_code:'',r.nupco_code?'NUPCO: '+r.nupco_code:''].filter(Boolean).join('\n'),r.po_type,
        amount(r.invoice_qty),amount(r.remaining_qty),data.money_hidden?'Restricted':amount(r.net_unit_price),data.money_hidden?'Restricted':amount(r.vat_rate),
        data.money_hidden?'Restricted':amount(r.total_value),r.currency,r.gr_status==='NO'?'No':r.gr_status,
        referenceText(refs),[r.reference_status_label,r.workflow_label].filter((value,index,all)=>value&&all.indexOf(value)===index).join('\n'),
        [(r.payment_status==='PAID'?'Yes':r.payment_status==='PARTIAL'?'Partial':'No'),refs.payment_date?date(refs.payment_date):''].filter(Boolean).join('\n'),
        date(r.invoice_date),date(refs.asn_delivery_date||r.asn_delivery_date),r.sales_rep,
        [r.facility_name,r.facility_type,r.area,r.delivery_mode].filter(Boolean).join('\n'),r.action,
        (r.errors?.length?r.errors:(r.warnings?.length?['Valid',...r.warnings]:['Valid'])).join('\n')];
      values.forEach((value,index)=>{const td=cell(value,[3,4,5,13,14,15,18,19,20,21].includes(index)?'invoice-excel-wrap':[6,7,8,9,10].includes(index)?'invoice-excel-number':'');td.dataset.layoutColumn=previewKeys[index];tr.append(td);});
      body.append(tr);
    });
    errorBody.replaceChildren();(data.errors||[]).forEach(e=>errorBody.append(row([e.row,e.column||e.field||'Workbook',e.value,e.reason||e.message,e.expected||''])));
    errorsWrap.hidden=!(data.errors||[]).length;errorDownload.hidden=!!data.ok;wrap.hidden=false;
    summary.textContent=`${data.invoice_classification_label?'Invoice Classification: '+data.invoice_classification_label+' · ':''}${data.line_count??0} uploaded rows · ${data.valid_rows??0} valid / ${data.invalid_rows??0} invalid · ${data.error_count??0} issue(s). ${data.message||data.error||''}${data.errors_truncated?' Showing the first 200 issues; download for all issues.':''}`;
    const stats=data.summary||{},metrics=$('invoiceExcelMetrics');metrics.replaceChildren();
    [['New invoices','new_invoices'],['Existing invoices','existing_invoices'],['New lines','new_lines'],['Proposed updates','proposed_updates'],['Duplicate rows','duplicate_rows'],['Unchanged lines','unchanged_rows'],['Applicable qty','total_effective_quantity'],['New quantity','new_quantity']].forEach(([label,key])=>{
      const box=document.createElement('div'),title=document.createElement('span'),value=document.createElement('strong');title.textContent=label;value.textContent=amount(stats[key]??0);box.append(title,value);metrics.append(box);
    });
    const totals=$('invoiceExcelTotals');totals.replaceChildren();Object.entries(stats.totals_by_currency||{}).forEach(([currency,total])=>{
      const item=document.createElement('p');item.textContent=total.breakdown_complete===false
        ?`${currency} · ${amount(total.total)} recorded gross · Net/VAT breakdown needs review for ${total.unknown_breakdown_lines} historical line(s).`
        :`${currency} · Net ${amount(total.net)} + VAT ${amount(total.vat)} = ${amount(total.total)} incl. VAT`;totals.append(item);
    });
    if(stats.missing_currency_lines){const note=document.createElement('p');note.textContent=`${stats.missing_currency_lines} historical line(s) have no recorded currency; their values are excluded from currency totals.`;totals.append(note);}
    if(data.money_hidden)totals.textContent='Financial values are restricted by your existing Sales scope.';
    const start=(data.preview_offset||0)+1,end=Math.min(data.line_count||0,(data.preview_offset||0)+(data.rows||[]).length);
    $('invoiceExcelPageLabel').textContent=data.line_count?`Rows ${start}–${end} of ${data.line_count}. Summary and validation include every uploaded row.`:'No rows to display.';
    renderOpening(data);document.dispatchEvent(new Event('apex:results-updated'));
  }
  const formData=()=>{const selected=file.files?.[0];if(!selected)throw new Error('Choose an .xlsx file.');if(!['HISTORICAL','NEW'].includes(classification.value)){classification.focus();throw new Error('Choose Invoice Classification: Historical Invoices (Old) or New Invoices.');}options.invoice_classification=classification.value;const fd=new FormData();fd.append('file',selected,selected.name);fd.append('options',JSON.stringify(options));return fd;};
  file.addEventListener('change',()=>{requestVersion++;options={invoice_classification:classification.value,opening_modes:{}};reset();});
  classification.addEventListener('change',()=>{requestVersion++;options.invoice_classification=classification.value;invalidate();if(preview)showError('Invoice Classification changed. Validate again before confirming.');});
  async function validatePage(offset=0){
    if(busy)return;invalidate();showError('');let fd;try{fd=formData();fd.append('preview_offset',String(offset));}catch(error){showError(error.message);return;}
    const selected=file.files[0],version=++requestVersion;setBusy(true);validate.textContent='Validating…';
    try{
      const response=await fetch(cfg.excelPreviewUrl,{method:'POST',credentials:'same-origin',headers:{Accept:'application/json',...(csrf?{'X-CSRFToken':csrf}:{})},body:fd});
      const data=await response.json().catch(()=>{throw new Error('Your session or the invoice service is unavailable. Refresh and sign in if needed.');});if(version!==requestVersion)return;
      render(data);if(!response.ok||!data.ok)showError(data.error||'Resolve the validation issues and validate again. Nothing has been imported.');
      else{token=data.preview_token||'';validatedFile=selected;}
    }catch(error){showError(error.message||'Unable to validate the workbook.');}
    finally{setBusy(false);validate.textContent='Validate Upload';}
  }
  validate.addEventListener('click',()=>validatePage(0));
  $('invoiceExcelPrev').addEventListener('click',()=>validatePage(Math.max(0,(preview?.preview_offset||0)-(preview?.preview_limit||100))));
  $('invoiceExcelNext').addEventListener('click',()=>validatePage((preview?.preview_offset||0)+(preview?.preview_limit||100)));
  $('invoiceExcelOpeningApply').addEventListener('click',()=>{
    const mode=$('invoiceExcelOpeningMode').value,reason=$('invoiceExcelOpeningReason').value.trim();
    if(!mode){showError('Choose NEW or HISTORICAL opening treatment before applying.');return;}
    (preview?.opening_requirements||[]).forEach(entry=>options.opening_modes[String(entry.excel_row)]={mode,reason});
    invalidate();renderOpening(preview);showError('Opening treatments applied. Validate again to review the resulting quantities.');
  });
  save.addEventListener('click',async()=>{
    if(busy||save.disabled)return;if(!token||validatedFile!==file.files?.[0]){invalidate();showError('Validate the selected workbook before confirming.');return;}
    let fd;try{fd=formData();}catch(error){invalidate();showError(error.message);return;}fd.append('preview_token',token);showError('');setBusy(true);save.textContent='Importing…';
    try{
      const response=await fetch(cfg.excelSaveUrl,{method:'POST',credentials:'same-origin',headers:{Accept:'application/json',...(csrf?{'X-CSRFToken':csrf}:{})},body:fd});
      const data=await response.json().catch(()=>{throw new Error('Confirmation response was interrupted. Retry this same confirmation to check its recorded result.');});
      if(!response.ok||!data.ok){invalidate();if(data.rows||data.errors)render(data);throw new Error(data.error||data.message||'Import did not complete. Validate this workbook again.');}
      summary.textContent=data.message||'Invoice import completed.';invalidate();classification.value='';file.value='';options={invoice_classification:'',opening_modes:{}};setBusy(false);close();
      document.dispatchEvent(new CustomEvent('apex:invoice-imported',{detail:data}));
    }catch(error){showError(error.message||'Connection interrupted. Retry this confirmation to check the recorded result.');}
    finally{setBusy(false);save.textContent='Confirm Import';}
  });
  errorDownload.addEventListener('click',async()=>{
    if(busy)return;setBusy(true);showError('');
    try{const response=await fetch(cfg.excelErrorsUrl,{method:'POST',credentials:'same-origin',headers:csrf?{'X-CSRFToken':csrf}:{},body:formData()});if(!response.ok)throw new Error('Unable to create the validation error workbook.');const url=URL.createObjectURL(await response.blob());const link=document.createElement('a');link.href=url;link.download='APEX_Invoice_Upload_Errors.xlsx';link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);}
    catch(error){showError(error.message);}finally{setBusy(false);}
  });
})();

// Premium read-only Invoice quick-view drawer. Full edit workflow remains on the canonical details page.
(()=>{
  const drawer=document.getElementById('invoiceQuickDrawer'),backdrop=document.getElementById('invoiceQuickDrawerBackdrop'),body=document.getElementById('invoiceQuickDrawerBody'),full=document.getElementById('invoiceQuickDrawerFullPage');
  if(!drawer||!backdrop||!body||!full)return;
  let opener=null;
  const close=()=>{drawer.classList.remove('open');drawer.setAttribute('aria-hidden','true');backdrop.hidden=true;document.body.classList.remove('apex-drawer-open');opener?.focus?.();};
  const bindTabs=()=>{const tabs=[...body.querySelectorAll('[data-invoice-drawer-tab]')];tabs.forEach(tab=>tab.addEventListener('click',()=>{tabs.forEach(x=>x.classList.toggle('is-active',x===tab));body.querySelectorAll('[data-invoice-drawer-panel]').forEach(panel=>panel.hidden=panel.dataset.invoiceDrawerPanel!==tab.dataset.invoiceDrawerTab);}));};
  document.addEventListener('click',async event=>{const btn=event.target.closest('[data-invoice-quick-view]');if(!btn)return;opener=btn;body.innerHTML='<div class="drawer-loading">Loading Invoice…</div>';full.href=btn.dataset.fullUrl||'#';backdrop.hidden=false;drawer.classList.add('open');drawer.setAttribute('aria-hidden','false');document.body.classList.add('apex-drawer-open');try{const r=await fetch(btn.dataset.url,{credentials:'same-origin',headers:{'X-Requested-With':'XMLHttpRequest'}});const html=await r.text();if(!r.ok)throw new Error(html||'Unable to load Invoice.');body.innerHTML=html;bindTabs();}catch(e){body.innerHTML=`<div class="modal-error">${String(e.message||e).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))}</div>`;}});
  drawer.querySelectorAll('[data-invoice-drawer-close]').forEach(x=>x.addEventListener('click',close));backdrop.addEventListener('click',close);document.addEventListener('keydown',e=>{if(e.key==='Escape'&&drawer.classList.contains('open'))close();});
})();

/* Request-driven import: no queue/history restore, polling executor or worker.
 * Tokens exist only in this interaction's memory. A reload always opens blank.
 * Each POST validates one saved checkpoint; only explicit Confirm writes business.
 */
(() => {
  'use strict';
  const root=document.getElementById('openingWorkspace'); if(!root)return;
  const $=id=>document.getElementById(id),admin=root.dataset.admin==='1';
  const base=root.dataset.root.replace(/\/$/,''),csrf=document.querySelector('meta[name="csrf-token"]')?.content||'';
  const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const qty=v=>v===null||v===undefined?'—':Number(v).toLocaleString();
  const labels={DRAFT:'Validating current workbook',VALIDATING:'Validating current workbook',VALID:'VALIDATION SUCCESSFUL',INVALID:'VALIDATION FAILED',COMMITTED:'IMPORT SUCCESSFUL',FAILED:'Upload closed'};
  const validating=new Set(['DRAFT','VALIDATING']);
  let batch=null,token=null,uploadKey=null,epoch=0,busy=false,confirming=false,uncertain=false;
  let page=1,pages=1,shown=[],searchPage=1,searchPages=1,review=null,invoicePage=1,invoicePages=1,invoiceDirty=false;
  const controllers=new Set(),dialog=$('openingReviewDialog');
  const freshKey=()=>crypto.randomUUID?.()||([1e7]+-1e3+-4e3+-8e3+-1e11).replace(/[018]/g,c=>(Number(c)^crypto.getRandomValues(new Uint8Array(1))[0]&15>>Number(c)/4).toString(16));
  const stale=()=>Object.assign(new Error('Previous workbook response ignored.'),{code:'STALE'});
  // Delete only obsolete browser hints. No previous attempt is read or restored.
  try {for(const suffix of ['.batch','.request','.pending']){window.ApexWorkspaceStorage.local.removeItem(`apex.ops.import.${root.dataset.user||'session'}${suffix}`);window.ApexWorkspaceStorage.session.removeItem(`apex.ops.import.${root.dataset.user||'session'}${suffix}`);}}catch(_){}
  function message(text,failure=false,local=false){const el=$(local?'openingReviewMessage':'openingMessage');if(!el)return;el.textContent=text||'';el.hidden=!text;el.className=`opening-message ${failure?'is-error':'is-success'}`;}
  async function api(path,options={}){
    const generation=epoch,controller=new AbortController();controllers.add(controller);
    const timer=setTimeout(()=>controller.abort(),35000);
    const headers={Accept:'application/json',...(options.headers||{})};
    if(token)headers['X-Import-Token']=token;
    if(options.body&&!(options.body instanceof FormData))headers['Content-Type']='application/json';
    if((options.method||'GET')!=='GET')headers['X-CSRFToken']=csrf;
    try {
      const response=await fetch(base+path,{credentials:'same-origin',cache:'no-store',...options,headers,signal:controller.signal});
      const data=await response.json().catch(()=>null);
      if(generation!==epoch)throw stale();
      if(!data||typeof data.ok!=='boolean')throw Object.assign(new Error('The response did not confirm the current request. Check this upload; no rollback or success has been assumed.'),{code:'OUTCOME_UNKNOWN'});
      if(!response.ok||data.ok===false)throw Object.assign(new Error(data.error||'The current request failed.'),{code:data.code||'REQUEST',status:response.status});
      return data;
    } catch(e){
      if(generation!==epoch)throw stale();
      if(e.code)throw e;
      throw Object.assign(new Error('Connection interrupted. Check this upload before retrying confirmation; the database outcome has not been assumed.'),{code:'NETWORK'});
    } finally {clearTimeout(timer);controllers.delete(controller);}
  }
  const post=(path,data)=>api(path,{method:'POST',body:JSON.stringify(data||{})});
  async function task(fn,local=false){
    if(busy)return;const generation=epoch;busy=true;root.setAttribute('aria-busy','true');syncControls();
    try {await fn();}
    catch(e){if(generation!==epoch||e.code==='STALE')return;if(['NETWORK','OUTCOME_UNKNOWN','IN_FLIGHT'].includes(e.code))uncertain=true;message(e.message,true,local);}
    finally {if(generation===epoch){busy=false;confirming=false;root.removeAttribute('aria-busy');syncControls();}}
  }
  function resetAttempt({keepFile=false}={}){
    epoch++;controllers.forEach(c=>c.abort());controllers.clear();
    batch=null;token=null;uploadKey=null;page=1;pages=1;shown=[];busy=false;confirming=false;uncertain=false;
    root.removeAttribute('aria-busy');message('');message('',false,true);
    if(!keepFile)$('openingFile').value='';$('openingPreview').hidden=true;
    for(const id of ['openingRows','openingSummary','openingReference','openingFilename','openingBatchState','openingJobPhase','openingJobDetail','openingJobError','openingCommitHelp','openingPageState'])$(id).replaceChildren();
    $('openingSearch').value='';$('openingStatus').value='';submittedFilters={q:'',status:''};$('openingErrors').removeAttribute('href');
    $('openingProgressBar').hidden=true;$('openingProgressBar').removeAttribute('value');$('openingProgressBar').removeAttribute('max');$('openingJobError').hidden=true;
    if(admin){$('openingGlobalMode').value='UNCLASSIFIED';$('openingGlobalAck').checked=false;$('openingGlobalReason').value='';$('openingRowReason').value='';$('openingInvoiceRows').replaceChildren();if(dialog.open)dialog.close();review=null;invoiceDirty=false;}
    syncControls();
  }
  function syncControls(){
    const running=validating.has(batch?.state),committed=batch?.state==='COMMITTED';
    // A user may replace a validation file immediately. Only an unresolved real
    // confirmation is protected from a conflicting client action.
    $('openingFile').disabled=confirming||(uncertain&&!!batch&&batch._confirmationUncertain);
    $('openingUpload').querySelector('button[type="submit"]').disabled=busy||confirming||!!batch?._confirmationUncertain;
    $('openingConfirm').hidden=!batch||batch.state!=='VALID'||batch.closed||uncertain;
    $('openingConfirm').disabled=busy||confirming||uncertain;
    $('openingRevalidate').hidden=!batch||running||committed;
    $('openingRevalidate').disabled=busy||confirming||uncertain;
    $('openingDone').hidden=!batch;$('openingDone').disabled=confirming||!!batch?._confirmationUncertain;
    $('openingDone').textContent=committed?'Done':'Cancel';
    $('openingCheckCurrent').hidden=!(uncertain||batch&&running);
    $('openingCheckCurrent').disabled=busy||confirming;
    $('openingPrev').disabled=busy||page<=1;$('openingNext').disabled=busy||page>=pages;
    $('openingApplyFilter').disabled=busy||running;
    $('openingFilterBar').hidden=!batch||running;$('openingPager').hidden=!batch||running;
    root.querySelector('.opening-table').hidden=!batch||running;
    root.querySelectorAll('[data-review]').forEach(el=>el.disabled=busy||committed||running);
    if(admin){root.querySelector('.opening-policy').hidden=!batch||committed||running;
      $('openingApplyPolicy').disabled=busy||!batch||committed||running;
      $('openingSaveRow').disabled=busy||committed||running;
      $('openingFindPrev').disabled=busy||searchPage<=1;$('openingFindNext').disabled=busy||searchPage>=searchPages;
      $('openingInvoicePrev').disabled=busy||invoicePage<=1;$('openingInvoiceNext').disabled=busy||invoicePage>=invoicePages;}
  }
  function renderBatch(value){
    batch=value;$('openingPreview').hidden=false;$('openingReference').textContent='Current workbook';
    $('openingFilename').textContent=value.filename;$('openingBatchState').textContent=labels[value.state]||'Current upload';
    const fields={total_rows:'Total rows',valid_rows:'Valid rows',invalid_rows:'Invalid rows',reconciliation_rows:'Needs reconciliation',new_lines:'New order lines',unchanged_lines:'Unchanged / duplicate',total_historical_invoiced_qty:'Historical invoiced quantity'};
    if(value.state==='COMMITTED'){fields.imported_lines='Rows imported';fields.openings_created='Openings created';}
    $('openingSummary').innerHTML=Object.entries(fields).map(([key,label])=>`<div><span>${esc(label)}</span><strong>${qty(value.summary?.[key]??0)}</strong></div>`).join('');
    $('openingErrors').href='#';
    $('openingCommitHelp').textContent=value.state==='COMMITTED'?'Import completed successfully. Done clears this display.':value.state==='VALID'?'Confirm Import rechecks current records and saves the entire workbook in one transaction.':'Resolve the current workbook’s blocking errors before confirmation.';
    $('openingJobPhase').textContent=labels[value.state]||'Current upload';
    $('openingJobDetail').textContent=value.state==='COMMITTED'?`Rows Imported: ${qty(value.summary?.imported_lines??0)}. No partial import.`:`${qty(value.processed_rows??0)} / ${qty(value.total_rows??0)} rows validated.`;
    $('openingJobError').textContent=value.error||'';$('openingJobError').hidden=!value.error;
    const bar=$('openingProgressBar');bar.hidden=!validating.has(value.state)||!value.total_rows;
    if(!bar.hidden){bar.max=Number(value.total_rows);bar.value=Number(value.processed_rows||0);}
    if(admin){$('openingGlobalMode').value=value.existing_invoice_mode||'UNCLASSIFIED';$('openingGlobalAck').checked=!!value.acknowledge_commitments;$('openingGlobalReason').value=value.reconciliation_reason||'';}
    syncControls();
  }
  let submittedFilters = {q:'',status:''};
  async function loadPreview(){
    if(!batch)return;
    const params=new URLSearchParams({page:String(page),per_page:'50',...submittedFilters});
    const data=await api(`/batches/${encodeURIComponent(batch.id)}?${params}`);
    renderBatch(data.batch);shown=data.rows;page=data.page;pages=data.pages;
    $('openingRows').innerHTML=data.rows.map(r=>`<tr><td>${qty(r.excel_row)}</td><td><strong>${esc(r.po_number)}</strong><small>Line ${esc(r.line_number)}</small></td><td>${esc(r.nupco_code)}<small>${esc(r.item_name)}</small></td><td>${qty(r.po_qty)}</td><td>${qty(r.imported_remaining_qty)}</td><td>${qty(r.historical_invoiced_qty)}</td><td>${qty(r.existing_effective_qty)}</td><td>${qty(r.projected_effective_qty)}</td><td>${qty(r.booked_qty)} / ${qty(r.on_hold_qty)}</td><td>${qty(r.current_remaining_qty)} / <strong>${qty(r.projected_remaining_qty)}</strong></td><td>${esc(r.line_type||'NORMAL')}<small>${esc(r.value??'—')}</small><small>${esc(r.indicator||'')}</small></td><td><strong>${esc(r.status)}</strong>${(r.errors||[]).map(e=>`<small>Row ${esc(e.row??r.excel_row)} · ${esc(e.column)} · ${esc(e.value)}: ${esc(e.reason)}</small>`).join('')}</td>${admin?`<td><button class="btn btn-row-action" data-review="${esc(r.id)}" type="button">Review</button></td>`:''}</tr>`).join('')||'<tr><td colspan="13">No rows match this filter.</td></tr>';
    $('openingPageState').textContent=`Page ${page} of ${pages} · ${qty(data.total)} matching rows`;syncControls();
  }
  async function validateCurrent(){
    const generation=epoch;
    while(batch&&validating.has(batch.state)&&generation===epoch){
      const data=await post(`/batches/${batch.id}/step`,{version:batch.version,cursor:batch.cursor||0});
      renderBatch(data.batch);uncertain=false;
    }
    if(generation!==epoch)throw stale();
    if(batch)await loadPreview();
    message(batch?.state==='VALID'?'Validation successful. Review the current workbook and choose Confirm Import.':'Validation failed. Correct the errors for this workbook; no business records were imported.',batch?.state!=='VALID');
  }
  $('openingFile').addEventListener('change',()=>{if(confirming||batch?._confirmationUncertain)return;resetAttempt({keepFile:true});uploadKey=freshKey();});
  $('openingUpload').addEventListener('submit',e=>{e.preventDefault();const file=$('openingFile').files[0];if(!file)return;task(async()=>{
    if(file.size>50*1024*1024)throw new Error('Maximum workbook size is 50 MB.');
    if(!uploadKey)uploadKey=freshKey();message('Uploading and reading the selected workbook. No business records are being imported.');
    const form=new FormData();form.append('file',file);
    const data=await api('/preview',{method:'POST',body:form,headers:{'Idempotency-Key':uploadKey}});
    token=data.token;uncertain=false;renderBatch(data.batch);page=1;
    if(batch.state==='COMMITTED'){await loadPreview();message('Import completed successfully.');}
    else await validateCurrent();
  });});
  $('openingCheckCurrent').addEventListener('click',()=>task(async()=>{
    if(!batch&&uploadKey){const data=await api('/current?request_key='+encodeURIComponent(uploadKey));if(data.acceptance_pending){message('The current upload request is still executing. Check again; no old work is being resumed.');return;}if(!data.batch){uncertain=false;message('This upload was not accepted. Upload the selected workbook again.');return;}token=data.token;renderBatch(data.batch);}
    if(!batch)return;
    const data=await api(`/batches/${batch.id}/status`);
    const wasConfirmation=batch._confirmationUncertain;
    renderBatch(data.batch);
    if(data.confirmation_in_progress){batch._confirmationUncertain=true;uncertain=true;message('Confirmation is still executing. Its database outcome must be resolved before another conflicting request.');return;}
    uncertain=false;batch._confirmationUncertain=false;
    if(batch.state==='COMMITTED'){await loadPreview();message('Import completed successfully.');}
    else if(validating.has(batch.state))await validateCurrent();
    else{await loadPreview();message(wasConfirmation?'The transaction is no longer running and no committed receipt exists for this attempt. Revalidate before confirming again.':'Current workbook result refreshed.');if(wasConfirmation){const fresh=await post(`/batches/${batch.id}/refresh`);renderBatch(fresh.batch);await validateCurrent();}}
  }));
  $('openingDone').addEventListener('click',()=>{
    if(confirming||batch?._confirmationUncertain)return;
    const id=batch?.id,oldToken=token;
    // Close is an explicit request; UI reset does not depend on its response.
    resetAttempt();
    if(id&&oldToken)fetch(`${base}/batches/${encodeURIComponent(id)}/dismiss`,{method:'POST',credentials:'same-origin',cache:'no-store',headers:{Accept:'application/json','X-CSRFToken':csrf,'X-Import-Token':oldToken}}).catch(()=>{});
  });
  $('openingApplyFilter').hidden=true;
  for(const input of [$('openingSearch'),$('openingStatus')])ApexEnter.bind(input,()=>task(async()=>{
    submittedFilters={q:$('openingSearch').value.trim(),status:$('openingStatus').value};
    page=1;await loadPreview();
  }));
  $('openingPrev').addEventListener('click',()=>task(async()=>{page--;await loadPreview();}));
  $('openingNext').addEventListener('click',()=>task(async()=>{page++;await loadPreview();}));
  $('openingRevalidate').addEventListener('click',()=>task(async()=>{const data=await post(`/batches/${batch.id}/refresh`);renderBatch(data.batch);await validateCurrent();}));
  $('openingConfirm').addEventListener('click',()=>{
    if(!batch||batch.state!=='VALID'||busy||uncertain)return;
    task(async()=>{
      confirming=true;syncControls();message('Confirming the complete workbook in one transaction.');
      try{const data=await post(`/batches/${batch.id}/confirm`,{version:batch.version});uncertain=false;renderBatch(data.batch);await loadPreview();message('Import completed successfully.');}
      catch(e){if(['NETWORK','OUTCOME_UNKNOWN','IN_FLIGHT'].includes(e.code)){batch._confirmationUncertain=true;uncertain=true;}else{batch.state='INVALID';try{await loadPreview();}catch(_){};}throw e;}
      finally{confirming=false;syncControls();}
    });
  });
  $('openingErrors').addEventListener('click',e=>{e.preventDefault();if(!batch)return;task(async()=>{
    const generation=epoch;
    const response=await fetch(`${base}/batches/${batch.id}/errors.csv`,{credentials:'same-origin',cache:'no-store',headers:{'X-Import-Token':token}});
    if(!response.ok)throw new Error('Unable to download this workbook’s validation errors.');
    const blob=await response.blob();if(generation!==epoch)throw stale();
    const url=URL.createObjectURL(blob),a=document.createElement('a');a.href=url;a.download=`${batch.reference}_validation_errors.csv`;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
  });});
  if (admin) {
    $('openingBusinessReviewToggle').addEventListener('click',()=>{ $('openingBusinessReview').hidden=!$('openingBusinessReview').hidden; });
    $('openingApplyPolicy').addEventListener('click', () => task(async () => {
      await post(`/batches/${batch.id}/policy`,{existing_invoice_mode:$('openingGlobalMode').value,acknowledge_commitments:$('openingGlobalAck').checked,reason:$('openingGlobalReason').value});
      await loadPreview(); await validateCurrent(); message('Admin classification saved and current workbook revalidated.');
    }));
    $('openingRows').addEventListener('click', e => {
      const button = e.target.closest('[data-review]'); if (!button) return;
      const row = shown.find(r => r.id === button.dataset.review); if (!row) return;
      task(() => openReview('row',row));
    });
    async function openReview(kind, row) {
      review={kind,row}; invoicePage=1; invoiceDirty=false;
      $('openingReviewTitle').textContent = kind === 'row' ? `${row.po_number} / ${row.line_number} · Excel row ${row.excel_row}` : `${row.po} / ${row.line} · Existing opening`;
      $('openingRowPolicy').hidden = kind !== 'row'; $('openingCorrectionFields').hidden = kind === 'row'; $('openingSaveRow').hidden = kind !== 'row';
      $('openingRowReason').value = row.reconciliation_reason || '';
      if (kind === 'row') { $('openingRowMode').value = row.existing_invoice_mode || batch.existing_invoice_mode; $('openingRowAck').checked = row.acknowledge_commitments ?? batch.acknowledge_commitments; }
      else $('openingCorrectedRemaining').value = row.imported_remaining_qty;
      message('',false,true); dialog.showModal(); await loadInvoices();
    }
    async function loadInvoices() {
      const path = review.kind === 'row' ? `/batches/${batch.id}/rows/${review.row.id}/invoices` : `/openings/${review.row.id}/invoices`;
      const data = await api(`${path}?page=${invoicePage}&per_page=50`); invoicePages=data.pages; invoiceDirty=false;
      $('openingInvoiceRows').innerHTML = data.rows.map(r => {
        const disabled = r.status !== 'ACTIVE' || Number(r.matched_qty || 0) > 0;
        return `<tr><td>${esc(r.invoice_number)}</td><td>${esc(r.status)}</td><td>${qty(r.invoice_qty)}</td><td>${qty(r.matched_qty || 0)}</td><td><input data-match="${esc(r.id)}" inputmode="numeric" type="text" value="${esc(review.kind === 'row' ? r.selected_qty : '')}" placeholder="Matched Quantity" ${disabled ? 'disabled' : ''}></td><td>${review.kind === 'opening' ? `<button data-reconcile="${esc(r.id)}" class="btn btn-row-action" type="button" ${disabled ? 'disabled' : ''}>Reconcile</button>` : ''}</td></tr>`;
      }).join('') || '<tr><td colspan="6">No real Invoice Lines for this PO Line.</td></tr>';
      $('openingInvoicePage').textContent=`Invoice page ${invoicePage} of ${invoicePages} · ${qty(data.total)} real lines`;
      syncControls();
    }
    $('openingInvoiceRows').addEventListener('input', () => {invoiceDirty=true;});
    for (const [id, delta] of [['openingInvoicePrev',-1],['openingInvoiceNext',1]]) $(id).addEventListener('click', () => task(async () => {
      if (invoiceDirty && review.kind === 'row') throw new Error('Save row reconciliation before moving to another invoice page.');
      invoicePage+=delta; await loadInvoices();
    },true));
    $('openingSaveRow').addEventListener('click', () => task(async () => {
      const selections = [...$('openingInvoiceRows').querySelectorAll('input[data-match]:not(:disabled)')].map(el => ({invoice_line_id:el.dataset.match,matched_qty:el.value.trim() || '0'}));
      await post(`/batches/${batch.id}/rows/${review.row.id}/policy`,{existing_invoice_mode:$('openingRowMode').value,acknowledge_commitments:$('openingRowAck').checked,reason:$('openingRowReason').value,selections});
      invoiceDirty=false; await loadPreview(); await validateCurrent(); message('Row policy saved and current workbook revalidated.',false,true);
    },true));
    let openingCriteria=null;
    async function findOpenings() {
      if(!openingCriteria)return;
      const params = new URLSearchParams({...openingCriteria,page:String(searchPage),per_page:'50'});
      const data = await api('/openings?'+params); searchPages=data.pages || 1;
      $('openingExistingRows').replaceChildren();
      for (const r of data.rows) {
        const tr=document.createElement('tr'); tr.innerHTML=`<td>${esc(r.po)} / ${esc(r.line)}</td><td>${qty(r.original_po_qty)}</td><td>${qty(r.imported_remaining_qty)}</td><td>${qty(r.historical_invoiced_qty)}</td><td>${qty(r.unmatched_qty)}</td><td>${qty(r.effective_invoiced_qty)}</td><td>${qty(r.live_remaining_qty)}</td><td><button class="btn btn-row-action" type="button">Review / Correct</button></td>`;
        tr.querySelector('button').addEventListener('click',()=>task(()=>openReview('opening',r))); $('openingExistingRows').append(tr);
        if (review?.kind === 'opening' && review.row.id === r.id) review.row=r;
      }
      if (!data.rows.length) $('openingExistingRows').innerHTML='<tr><td colspan="8">No historical openings match this exact PO / line.</td></tr>';
      $('openingFindPage').textContent=`Page ${searchPage} of ${searchPages}`; syncControls();
    }
    $('openingFind').addEventListener('submit',e=>{e.preventDefault();openingCriteria={po:$('openingFindPo').value.trim(),line:$('openingFindLine').value.trim()};searchPage=1;task(findOpenings);});
    $('openingFindPrev').addEventListener('click',()=>task(async()=>{searchPage--;await findOpenings();}));
    $('openingFindNext').addEventListener('click',()=>task(async()=>{searchPage++;await findOpenings();}));
    $('openingCorrect').addEventListener('click',async ()=>{
      if (!(await window.erpConfirm({title:"Apply Correction",message:'Apply an audited correction to this opening snapshot? Existing Invoice Lines will not be edited.',confirmText:"Apply Correction"}))) return;
      task(async()=>{await post(`/openings/${review.row.id}/correct`,{expected_version:review.row.version,remaining_qty:$('openingCorrectedRemaining').value,reason:$('openingRowReason').value,acknowledge_commitments:$('openingCorrectionAck').checked});await findOpenings();await loadInvoices();message('Opening corrected after dependency validation.',false,true);},true);
    });
    $('openingInvoiceRows').addEventListener('click',async e=>{
      const button=e.target.closest('[data-reconcile]'); if(!button)return;
      const input=button.closest('tr').querySelector('input[data-match]');
      if(!(await window.erpConfirm({title:"Confirm Inclusion",message:'Confirm this real invoice quantity was already included in the historical opening?',confirmText:"Confirm Inclusion"})))return;
      task(async()=>{await post(`/invoice-lines/${button.dataset.reconcile}/reconcile`,{matched_qty:input.value,reason:$('openingRowReason').value});await findOpenings();await loadInvoices();message('Real invoice overlap reconciled. No Invoice Lines were modified.',false,true);},true);
    });
  }
  // There is deliberately no startup API request or saved-attempt restore.
  syncControls();
  window.addEventListener('pageshow',e=>{if(e.persisted)resetAttempt();});
})();

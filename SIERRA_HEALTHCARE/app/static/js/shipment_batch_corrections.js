/* The existing Shipment Batch Details view: explicit, reasoned corrections. */
(() => {
  'use strict';
  let modal, context, editing=false, nextClientId=0, draft=[], saving=false;
  const api=()=>window.erpPhase4;
  const esc=value=>api().escapeHtml(value);
  const money=value=>Number(value||0).toLocaleString('en-US');
  const date=value=>/^\d{4}-\d{2}-\d{2}$/.test(String(value||''))?String(value).split('-').reverse().join('-'):String(value||'');
  const copy=rows=>(rows||[]).map(row=>({id:row.id?String(row.id):null,
    client_id:row.id?`batch-${row.id}`:(row.client_id||`new-${++nextClientId}`),
    batch_number:String(row.batch_number||''),mfg_date:date(row.mfg_date),exp_date:date(row.exp_date),qty:String(row.qty||'')}));
  const el=key=>modal.querySelector(`[data-sbc-${key}]`);
  const error=message=>{el('error').textContent=message||'';el('error').hidden=!message;};
  function createModal(){
    let existing=document.getElementById('shipmentBatchEditorModal');
    if(existing&&!existing.hasAttribute('data-correction-view')){existing.remove();existing=null;}
    if(existing)return existing;
    const node=document.createElement('div');node.id='shipmentBatchEditorModal';
    node.className='erp-modal shipment-batch-modal shipment-correction-modal';
    node.setAttribute('data-correction-view','');node.setAttribute('role','dialog');node.setAttribute('aria-modal','true');
    node.setAttribute('aria-hidden','true');node.setAttribute('aria-labelledby','shipmentBatchDetailsTitle');
    node.innerHTML=`<div class="erp-modal-backdrop" data-sbc-close></div><div class="erp-modal-card">
      <header class="erp-modal-header"><div><p class="eyebrow">Shipment Batch Details</p><h2 id="shipmentBatchDetailsTitle" data-sbc-title>View Batch Details</h2></div><button id="shipmentBatchClose" class="modal-close-button" type="button" data-sbc-close aria-label="Close Batch Details">×</button></header>
      <div class="erp-modal-body item-modal-scroll"><div class="modal-error" data-sbc-error role="alert" hidden></div>
        <div class="sbc-item"><strong data-sbc-item></strong><small class="mono" data-sbc-ref></small></div>
        <div class="shipment-batch-modal-summary sbc-totals"><div><span>Total Shipment Qty</span><strong data-sbc-shipment></strong></div><div><span>Already Received</span><strong data-sbc-received></strong></div><div><span>Total Batch Qty</span><strong data-sbc-total></strong></div><div><span>Remaining Qty to Assign</span><strong data-sbc-remaining></strong></div></div>
        <p class="cell-secondary" data-sbc-note></p><div class="table-wrap sbc-table-wrap"><table class="erp-table commercial-table sbc-table" data-sbc-table><thead><tr><th data-column-id="batch-number">Batch Number</th><th data-column-id="mfg-date">MFG Date</th><th data-column-id="exp-date">EXP Date</th><th data-column-id="quantity" class="quantity-cell">Qty</th><th data-column-id="action">Action</th></tr></thead><tbody data-sbc-rows></tbody></table></div>
        <button id="shipmentBatchAdd" class="btn btn-secondary btn-small" type="button" data-sbc-add hidden>＋ Add Batch</button>
        <label class="form-field sbc-reason" data-sbc-reason-wrap hidden><span>Correction Reason *</span><textarea id="shipmentBatchCorrectionReason" data-sbc-reason maxlength="1000" rows="2" placeholder="Explain the supplier correction or updated packing list"></textarea></label>
        <button id="shipmentBatchReload" class="btn btn-secondary btn-small" type="button" data-sbc-reload hidden>Reload Latest Batch Details</button>
      </div><footer class="erp-modal-footer"><span class="modal-save-state" data-sbc-state></span><div class="modal-footer-actions"><button id="shipmentBatchBack" class="btn btn-ghost" type="button" data-sbc-back>Back</button><button id="shipmentBatchEdit" class="btn btn-secondary" type="button" data-sbc-edit>Edit Batch Details</button><button id="shipmentBatchSave" class="btn btn-primary" type="button" data-sbc-save hidden>Save Batch Details</button></div></footer></div>`;
    document.body.append(node);return node;
  }
  function collect(){
    return [...el('rows').querySelectorAll('[data-sbc-row]')].map(row=>({
      id:row.dataset.batchId||null,client_id:row.dataset.clientId,
      ...Object.fromEntries([...row.querySelectorAll('[data-sbc-field]')].map(input=>[input.dataset.sbcField,input.value.trim()]))
    }));
  }
  function totals(){
    const state=context.line.batch_correction;
    const total=collect().reduce((sum,row)=>sum+(/^\d+$/.test(row.qty)?Number(row.qty):0),0);
    const remaining=Number(state.remaining_qty)-total;
    el('total').textContent=money(total+Number(state.received_qty));el('remaining').textContent=money(remaining);
    el('remaining').classList.toggle('sbc-overage',remaining!==0);
    el('state').textContent=editing?(remaining===0?'Outstanding quantities reconcile.':`Assign exactly ${money(state.remaining_qty)} unreceived units.`):'';
    return {total,remaining};
  }
  function rowHtml(row){
    const key=`shipment-${context.shipment.id}-line-${context.line.id}-${row.client_id}`;
    const reference=(context.line.batch_correction.batches||[]).find(batch=>String(batch.id)===row.id)?.batch_ref||'New Batch';
    const field=(name,label,extra='')=>`<input id="${esc(key+'-'+name)}" data-sbc-field="${name}" aria-label="${esc(label)}" value="${esc(row[name]||'')}" ${editing?'':'readonly'} ${extra}>`;
    return `<tr id="${esc(key)}" data-sbc-row data-batch-id="${esc(row.id||'')}" data-client-id="${esc(row.client_id)}"><td>${field('batch_number','Batch Number','type="text" maxlength="128"')}<small class="mono">${esc(reference)}</small></td><td>${field('mfg_date','MFG Date','type="text" inputmode="numeric" maxlength="10" placeholder="DD-MM-YYYY"')}</td><td>${field('exp_date','EXP Date','type="text" inputmode="numeric" maxlength="10" placeholder="DD-MM-YYYY"')}</td><td class="quantity-cell">${field('qty','Batch Quantity','type="text" inputmode="numeric" maxlength="19" class="numeric-input"')}</td><td>${editing?`<button id="${esc(key+'-remove')}" class="btn btn-row-action" data-sbc-remove type="button">Remove</button>`:'<span class="cell-secondary">Unreceived</span>'}</td></tr>`;
  }
  function render(){
    const state=context.line.batch_correction;
    el('rows').innerHTML=(state.protected_receipts||[]).map(receipt=>`<tr id="shipment-batch-receipt-${esc(receipt.id)}" class="sbc-protected" data-receipt-id="${esc(receipt.id)}"><td><strong>${esc(receipt.batch_number||'Historical receipt')}</strong><small class="mono">${esc(receipt.receipt_ref)}</small></td><td>${esc(date(receipt.mfg_date))}</td><td>${esc(date(receipt.exp_date))}</td><td class="quantity-cell">${money(receipt.qty)}</td><td><span class="status-badge">Received · Locked</span></td></tr>`).join('')+draft.map(rowHtml).join('');
    if(!draft.length&&!(state.protected_receipts||[]).length)el('rows').innerHTML='<tr><td colspan="5" class="cell-secondary">No Batch Details recorded yet.</td></tr>';
    el('table').id=`shipment-batch-table-${context.line.id}`;
    el('title').textContent=editing?'Edit Batch Details':'View Batch Details';
    el('edit').hidden=editing||!state.can_correct;el('save').hidden=!editing;el('add').hidden=!editing;el('reason-wrap').hidden=!editing;
    el('back').textContent=editing?'Cancel':'Back';
    el('note').textContent=state.blocked_reason|| (state.received_qty?'Received rows are protected. Assign the complete outstanding quantity below.':'Batch corrections preserve Shipment Quantity and the original Ready source. Dates accept DD-MM-YYYY or DD-MM-YY.');
    el('rows').querySelectorAll('[data-sbc-remove]').forEach(button=>button.onclick=()=>{button.closest('[data-sbc-row]').remove();draft=collect();render();});
    el('rows').querySelectorAll('input').forEach(input=>input.addEventListener('input',totals));totals();
  }
  function setContext(shipment,line){
    context.shipment=shipment;context.line=line;draft=copy(line.batch_correction.batches);
    el('item').textContent=line.item_name||line.item_code||'Shipment Item';
    el('ref').textContent=`${shipment.shipment_ref} · ${line.po_ref||''} · ${line.item_code||''}`;
    el('shipment').textContent=money(line.batch_correction.shipment_qty);el('received').textContent=money(line.batch_correction.received_qty);
    editing=false;el('reason').value='';el('reload').hidden=true;error('');render();
  }
  async function refreshLatest(){
    const data=await api().fetchJson(`/shipments/${context.shipment.id}/details`);
    const line=data.shipment.lines.find(row=>String(row.id)===String(context.line.id));
    if(!line)throw new Error('Shipment Line is no longer available.');
    context.onSaved?.(data.shipment,line.id);setContext(data.shipment,line);
  }
  function open(shipment,line,onSaved){
    modal=createModal();context={shipment,line,onSaved};saving=false;setContext(shipment,line);
    const close=()=>{if(!saving)api().setModal(modal,false);};
    modal.querySelectorAll('[data-sbc-close]').forEach(button=>button.onclick=close);
    el('back').onclick=()=>{if(saving)return;if(editing){editing=false;draft=copy(context.line.batch_correction.batches);el('reason').value='';error('');render();}else close();};
    el('edit').onclick=()=>{editing=true;error('');render();el('rows').querySelector('input')?.focus();};
    el('add').onclick=()=>{draft=collect();draft.push(copy([{}])[0]);render();el('rows').querySelector('[data-sbc-row]:last-child input')?.focus();};
    el('reload').onclick=async()=>{try{await refreshLatest();}catch(err){error(err.message);}};
    el('save').onclick=async()=>{
      if(saving)return;error('');const rows=collect();const reason=el('reason').value.trim();
      if(!reason){error('Correction Reason is required.');el('reason').focus();return;}
      if(!rows.length||rows.some(row=>!row.batch_number||!row.mfg_date||!row.exp_date||!/^\d+$/.test(row.qty)||Number(row.qty)<=0)){error('Each Batch needs a Batch Number, MFG, EXP and positive whole Quantity.');return;}
      if(totals().remaining!==0){error('Total Batch Qty must account for the complete outstanding Shipment Quantity.');return;}
      saving=true;el('save').disabled=true;el('save').textContent='Saving…';el('add').disabled=true;el('back').disabled=true;
      el('rows').querySelectorAll('input,button').forEach(control=>control.disabled=true);
      try{
        const result=await api().fetchJson(context.line.batch_correction.save_url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({batches:rows,reason,manifest_version:context.shipment.manifest_version})});
        api().toast(result.message||'Batch Details saved.');
        if(result.shipment){const freshLine=result.shipment.lines.find(row=>String(row.id)===String(context.line.id));context.onSaved?.(result.shipment,context.line.id);setContext(result.shipment,freshLine);el('state').textContent=`Saved · ${result.correction_ref}`;}
        else{editing=false;el('save').hidden=true;el('edit').hidden=true;el('reload').hidden=false;el('state').textContent=`Saved · ${result.correction_ref}. Reload Batch Details to view the committed correction.`;}
      }catch(err){error(err.message||'Unable to save Batch Details.');if(err.status===409)el('reload').hidden=false;}
      finally{saving=false;el('save').disabled=false;el('save').textContent='Save Batch Details';el('add').disabled=false;el('back').disabled=false;el('rows').querySelectorAll('input,button').forEach(control=>control.disabled=false);}
    };
    api().setModal(modal,true);
  }
  function historyHtml(change){
    if(!change)return '';
    const rows=(label,batches)=>(batches||[]).map(batch=>`<tr id="shipment-correction-${esc(change.correction_id)}-${label.toLowerCase()}-${esc(batch.id)}" data-batch-id="${esc(batch.id)}"><td>${label}</td><td><strong>${esc(batch.batch_number)}</strong><small class="mono">${esc(batch.batch_ref||batch.id)}</small></td><td>${esc(date(batch.mfg_date))}</td><td>${esc(date(batch.exp_date))}</td><td class="quantity-cell">${money(batch.qty)}</td></tr>`).join('');
    return `<details class="sbc-history" id="shipment-correction-${esc(change.correction_id)}"><summary>View batch correction · ${esc(change.correction_ref)}</summary><small>Shipment Line ${esc(change.shipment_line_id)} · ${money(change.outstanding_qty)} outstanding · ${money(change.received_qty)} received and protected</small><div class="table-wrap"><table id="shipment-correction-table-${esc(change.correction_id)}" class="erp-table sbc-table"><thead><tr><th data-column-id="version">Version</th><th data-column-id="batch">Batch / ID</th><th data-column-id="mfg">MFG</th><th data-column-id="exp">EXP</th><th data-column-id="quantity" class="quantity-cell">Qty</th></tr></thead><tbody>${rows('Before',change.before)}${rows('After',change.after)}</tbody></table></div></details>`;
  }
  window.ApexShipmentBatches={open,historyHtml};
})();

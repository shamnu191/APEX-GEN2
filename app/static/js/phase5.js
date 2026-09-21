(() => {
  const panel = document.getElementById('warehouseReceiptPanel');
  const modal = document.getElementById('warehouseReceiptModal');
  if (!panel || !modal || !window.erpPhase4) return;
  const { fetchJson, setModal, escapeHtml, dateOnly, toast, timelineHtml } = window.erpPhase4;
  const loading = document.getElementById('wrModalLoading');
  const content = document.getElementById('wrModalContent');
  const error = document.getElementById('wrModalError');
  const linesBox = document.getElementById('wrReceiptLines');
  const historyBox = document.getElementById('wrReceiptHistory');
  const confirm = document.getElementById('wrConfirmReceipt');
  const confirmArrival = document.getElementById('wrConfirmArrival');
  const arrivalSection = document.getElementById('wrArrivalSection');
  const arrivalSummary = document.getElementById('wrArrivalSummary');
  const receiptSummary = document.getElementById('wrReceiptSummary');
  const arrivalManifest = document.getElementById('wrArrivalManifest');
  const closeButton = document.getElementById('wrCloseButton');
  const physicalSection = document.getElementById('wrPhysicalSection');
  const historySection = document.getElementById('wrHistorySection');
  const arrivalDate = document.getElementById('wrArrivalDate');
  const clearedPortDate = document.getElementById('wrClearedPortDate');
  const timeline = document.getElementById('wrShipmentTimeline');
  let current = null;
  const money = v => Number(v || 0).toLocaleString('en-US');
  const whole = value => /^\d+$/.test(String(value ?? '').trim()) ? Number(value) : NaN;
  const showError = msg => { error.textContent = msg || ''; error.hidden = !msg; };
  const setText = (id, text) => { const el=document.getElementById(id); if(el) el.textContent=text ?? '—'; };

  function renderArrivalManifest(lines=[]) {
    if (!arrivalManifest) return;
    arrivalManifest.innerHTML = lines.length ? lines.map(line => `<tr><td><strong class="mono table-clamp" title="${escapeHtml(line.po_ref||'—')}">${escapeHtml(line.po_ref||'—')}</strong></td><td><strong class="table-clamp" title="${escapeHtml(line.item_name||'—')}">${escapeHtml(line.item_name||'—')}</strong></td><td><span class="mono table-clamp" title="${escapeHtml(line.item_code||'—')}">${escapeHtml(line.item_code||'—')}</span></td><td class="quantity-cell"><strong>${money(line.shipment_qty)}</strong></td></tr>`).join('') : '<tr><td colspan="4"><div class="stock-empty-note">No Shipment Product lines were found.</div></td></tr>';
  }

  function historyHtml(rows=[]) {
    if (!rows.length) return '<div class="stock-empty-note">No receipt has been confirmed yet.</div>';
    return rows.map(r => `<article class="warehouse-history-card"><div><span>Receipt</span><strong class="mono">${escapeHtml(r.receipt_ref)}</strong></div><div><span>PO</span><strong class="mono">${escapeHtml(r.po_ref||'—')}</strong></div><div><span>Item</span><strong>${escapeHtml(r.item_name||'—')}</strong>${r.item_code?`<small class="cell-secondary mono">${escapeHtml(r.item_code)}</small>`:''}</div><div><span>Shipment Qty</span><strong>${money(r.shipment_qty)}</strong></div><div><span>Good</span><strong>${money(r.good_qty)}</strong></div><div><span>Damage</span><strong>${money(r.damage_qty)}</strong></div><div><span>Missing</span><strong>${money(r.missing_qty)}</strong></div><div><span>Received</span><strong>${escapeHtml(dateOnly(r.received_at))}</strong></div>${r.damage_ref?`<div><span>Damage Ref</span><strong class="mono">${escapeHtml(r.damage_ref)}</strong></div>`:''}${r.shortage_ref?`<div><span>Shortage Ref</span><strong class="mono">${escapeHtml(r.shortage_ref)}</strong></div>`:''}<div><span>SFDA at Receipt</span><strong>${escapeHtml(r.sfda_status_label||'Not Specified')}</strong></div></article>`).join('');
  }
  function refresh() {
    let totalGood=0,totalDamage=0,totalMissing=0,totalAccounted=0, receivableCount=0, allComplete=true, invalid=false;
    linesBox.querySelectorAll('.wr-physical-line').forEach(row => {
      const canReceive=row.dataset.canReceive==='1';
      const remaining=Number(row.dataset.remaining || 0);
      const goodInput=row.querySelector('.wr-line-good'); const damageInput=row.querySelector('.wr-line-damage'); const missingInput=row.querySelector('.wr-line-missing');
      const reasonRow=row.nextElementSibling?.classList.contains('wr-damage-reason-row') ? row.nextElementSibling : null;
      const reason=reasonRow?.querySelector('.wr-line-reason');
      let good=whole(goodInput.value); let damage=whole(damageInput.value); let missing=whole(missingInput.value);
      if (!Number.isFinite(good)) { if (goodInput.value.trim()) invalid=true; good=0; }
      if (!Number.isFinite(damage)) { if (damageInput.value.trim()) invalid=true; damage=0; }
      if (!Number.isFinite(missing)) { if (missingInput.value.trim()) invalid=true; missing=0; }
      const after=remaining-good-damage-missing;
      const afterEl=row.querySelector('.wr-line-remaining'); afterEl.textContent=money(after); afterEl.classList.toggle('quantity-negative-text', after<0);
      row.classList.toggle('has-overage', after<0);
      if (reasonRow) reasonRow.hidden=damage<=0;
      if (reason) {
        reason.disabled=damage<=0 || goodInput.disabled;
        reason.classList.toggle('readonly-input',damage<=0 || goodInput.disabled);
        if (damage<=0) reason.value='';
      }
      if (canReceive) {
        receivableCount+=1;
        if (after!==0) allComplete=false;
        if (after<0 || good<0 || damage<0 || missing<0 || (damage>0 && (!reason || !reason.value.trim()))) invalid=true;
      }
      totalGood+=good; totalDamage+=damage; totalMissing+=missing; totalAccounted+=good+damage+missing;
    });
    setText('wrTotalGoodNow',money(totalGood)); setText('wrTotalDamageNow',money(totalDamage)); setText('wrTotalMissingNow',money(totalMissing)); setText('wrTotalAccountedNow',money(totalAccounted));
    confirm.disabled=receivableCount===0 || !allComplete || invalid;
  }

  function renderLines(lines=[]) {
    linesBox.innerHTML='';
    lines.forEach(line => {
      const row=document.createElement('tr'); row.className='wr-physical-line'; row.dataset.lineId=line.id || ''; row.dataset.remaining=line.remaining_qty || 0;
      const disabled=!line.can_receive || !line.id;
      row.dataset.canReceive=disabled?'0':'1';
      const previous=Number(line.accounted_qty||0);
      row.innerHTML=`<td class="readonly-cell"><strong class="mono">${escapeHtml(line.po_ref||'—')}</strong></td><td class="readonly-cell"><strong>${escapeHtml(line.item_name||'—')}</strong><small class="cell-secondary table-subline mono">${escapeHtml(line.item_code||'')}</small></td><td class="readonly-cell numeric-cell"><strong>${money(line.shipment_qty)}</strong>${previous>0?`<small class="cell-secondary table-subline">${money(previous)} previously accounted</small>`:''}</td><td><input class="wr-line-good numeric-input" type="text" inputmode="numeric" pattern="[0-9]+" maxlength="19" value="0" ${disabled?'disabled':''}></td><td><input class="wr-line-damage numeric-input" type="text" inputmode="numeric" pattern="[0-9]+" maxlength="19" value="0" ${disabled?'disabled':''}></td><td><input class="wr-line-missing numeric-input" type="text" inputmode="numeric" pattern="[0-9]+" maxlength="19" value="0" ${disabled?'disabled':''}></td><td class="readonly-cell numeric-cell"><strong class="wr-line-remaining">${money(line.remaining_qty)}</strong></td>`;
      const reasonRow=document.createElement('tr');
      reasonRow.className='wr-damage-reason-row';
      reasonRow.hidden=true;
      reasonRow.innerHTML=`<td colspan="7"><label class="wr-damage-reason-field"><span>Damage Reason <b>*</b></span><input class="wr-line-reason" type="text" maxlength="2000" placeholder="Describe the physical damage for this item" disabled></label></td>`;
      row.querySelectorAll('input').forEach(input => input.addEventListener('input',refresh));
      reasonRow.querySelector('.wr-line-reason')?.addEventListener('input',refresh);
      linesBox.append(row,reasonRow);
    });
    refresh();
  }

  function payload() {
    return [...linesBox.querySelectorAll('.wr-physical-line')].filter(row => row.dataset.canReceive==='1').map(row => ({
      shipment_line_id: row.dataset.lineId,
      good_qty: row.querySelector('.wr-line-good').value || '0',
      damage_qty: row.querySelector('.wr-line-damage').value || '0',
      missing_qty: row.querySelector('.wr-line-missing').value || '0',
      damage_remarks: row.nextElementSibling?.querySelector('.wr-line-reason')?.value || '',
    })).filter(row => row.shipment_line_id);
  }
  function fill(data){
    current=data;
    const arrivalOnly=Boolean(current.can_confirm_arrival);
    const poRefs=(current.po_refs||[]).join(' · ')||current.po_ref||'—';
    const statusLabel=current.shipment_status_label||current.receiving_status_label;
    const sfdaBadge=document.getElementById('wrSfdaStatusBadge');
    const receiptSfdaBadge=document.getElementById('wrReceiptSfdaStatusBadge');
    const sfdaSelection=document.getElementById('wrSfdaSelection');
    document.querySelectorAll('input[name="wrSfdaStatus"]').forEach(r=>{r.checked=false;});
    if(sfdaBadge){sfdaBadge.textContent=current.port_sfda_status_label||current.sfda_status_label||'Not Specified';sfdaBadge.classList.toggle('active',current.port_sfda_status==='CLEARED');sfdaBadge.classList.toggle('warning',current.port_sfda_status==='PENDING');}
    if(receiptSfdaBadge){receiptSfdaBadge.textContent=current.receipt_sfda_status_label||'Not Recorded';receiptSfdaBadge.classList.toggle('active',current.receipt_sfda_status==='CLEARED');receiptSfdaBadge.classList.toggle('warning',current.receipt_sfda_status==='PENDING');}
    if(sfdaSelection)sfdaSelection.hidden=!current.sfda_selection_required;
    setText('wrModalShipmentRef',current.shipment_ref);
    setText('wrShipmentRef',current.shipment_ref); setText('wrDispatchRef',current.dispatch_ref); setText('wrPoRefs',poRefs); setText('wrSupplier',current.supplier||'—'); setText('wrBlNumber',current.bl_number||'Not Recorded'); setText('wrContainerNumber',current.container_number||'—'); setText('wrShipmentQty',money(current.shipment_qty)); setText('wrWarehouseArrival',dateOnly(current.warehouse_arrival_date)); setText('wrShipmentStatus',statusLabel);
    setText('wrArrivalShipmentRef',current.shipment_ref); setText('wrArrivalDispatchRef',current.dispatch_ref); setText('wrArrivalPoRefs',poRefs); setText('wrArrivalSupplier',current.supplier||'—'); setText('wrArrivalBlNumber',current.bl_number||'Not Recorded'); setText('wrArrivalContainerNumber',current.container_number||'—'); setText('wrArrivalShipmentQty',money(current.shipment_qty)); setText('wrArrivalShipmentStatus',statusLabel); setText('wrArrivalClearedPort',dateOnly(current.cleared_from_port_date));
    setText('warehouseReceiptModalTitle',arrivalOnly?'Confirm Warehouse Arrival':(current.can_receive?'Receive Shipment':'Warehouse Receipt Details'));
    setText('wrModalEyebrow',arrivalOnly?'Warehouse · Arrival Confirmation':(current.fully_accounted?'Warehouse · Receipt History':'Warehouse · Physical Receipt'));
    if(arrivalSummary) arrivalSummary.hidden=!arrivalOnly;
    if(receiptSummary) receiptSummary.hidden=arrivalOnly;
    if(closeButton) closeButton.textContent=arrivalOnly?'Close / Back':'Close';
    if(timeline) timeline.innerHTML=timelineHtml(current.steps||[]);
    clearedPortDate.value=current.cleared_from_port_date||'';
    arrivalDate.min=current.cleared_from_port_date||'';
    if(!arrivalDate.value) arrivalDate.value=current.cleared_from_port_date||'';
    arrivalSection.hidden=!current.can_confirm_arrival;
    confirmArrival.hidden=!current.can_confirm_arrival;
    renderArrivalManifest(current.lines||[]);
    const outstandingLines=(current.lines||[]).filter(line=>line.can_receive && Number(line.remaining_qty||0)>0);
    if(physicalSection) physicalSection.hidden=arrivalOnly || current.fully_accounted || outstandingLines.length===0;
    if(historySection) historySection.hidden=arrivalOnly;
    if(arrivalOnly){linesBox.innerHTML='';confirm.hidden=true;}
    else if(current.fully_accounted || outstandingLines.length===0){linesBox.innerHTML='';confirm.hidden=true;}
    else{renderLines(outstandingLines);confirm.hidden=!current.can_receive;}
    historyBox.innerHTML=historyHtml(current.receipts||[]);
  }
  async function open(button) {
    setModal(modal,true); loading.hidden=false; content.hidden=true; showError(''); confirm.hidden=true; confirmArrival.hidden=true; confirm.disabled=true; arrivalSection.hidden=true;
    try { const data=await fetchJson(button.dataset.detailsUrl); fill(data.shipment); content.hidden=false; }
    catch(err) { showError(err.message||'Unable to load Shipment.'); } finally { loading.hidden=true; }
  }
  document.querySelectorAll('.warehouse-receipt-trigger').forEach(button => button.addEventListener('click',()=>open(button)));
  const autoOpenShipment = new URLSearchParams(window.location.search).get('open_shipment');
  if (autoOpenShipment) {
    const row = document.querySelector(`[data-warehouse-shipment-row="${CSS.escape(String(autoOpenShipment))}"]`);
    const button = row?.querySelector('.warehouse-receipt-trigger');
    if (button) window.setTimeout(() => open(button), 80);
  }
  modal.querySelectorAll('[data-wr-modal-close]').forEach(button => button.addEventListener('click',()=>{setModal(modal,false); current=null;arrivalDate.value='';}));
  confirmArrival.addEventListener('click',async()=>{
    showError('');
    if(!arrivalDate.value){showError('Warehouse Arrival Date is required.');return;}
    confirmArrival.disabled=true;
    try{
      const data=await fetchJson(current.arrival_url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({warehouse_arrival_date:arrivalDate.value})});
      toast(data.message||'Warehouse arrival confirmed.');
      setModal(modal,false);
      current=null;
      arrivalDate.value='';
      window.location.reload();
      return;
    }catch(err){showError(err.message||'Unable to confirm Warehouse arrival.');}
    finally{confirmArrival.disabled=false;}
  });
  confirm.addEventListener('click',async()=>{
    showError(''); const rows=payload(); if(!rows.length){showError('No remaining Shipment line is available for receipt.');return;}
    if(confirm.disabled){showError('Every remaining Shipment line must be fully accounted before Confirm Receipt.');return;}
    const sfdaStatus=current.sfda_selection_required?(document.querySelector('input[name="wrSfdaStatus"]:checked')?.value||''):(current.sfda_status||'');
    if(current.sfda_selection_required&&!sfdaStatus){showError('SFDA Status is required before final Warehouse Receipt. Select SFDA Cleared or SFDA Pending.');return;}
    confirm.disabled=true;
    try {
      const data=await fetchJson(current.receive_url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({lines:rows,sfda_status:sfdaStatus})});
      toast(data.message||'Warehouse Receipt confirmed.'); window.location.reload();
    } catch(err) { showError(err.message||'Unable to confirm receipt.'); confirm.disabled=false; }
  });
})();


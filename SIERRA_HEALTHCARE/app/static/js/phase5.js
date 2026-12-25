(() => {
  const panel = document.getElementById('warehouseReceiptPanel');
  const modal = document.getElementById('warehouseReceiptModal');
  if (!panel || !modal || !window.erpPhase4 || panel.dataset.receiptBound) return;
  panel.dataset.receiptBound='1';
  const { fetchJson, setModal, escapeHtml, dateOnly, toast, timelineHtml, openShipmentBatchEditor } = window.erpPhase4;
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
  const receivingWarehouse = document.getElementById('wrReceivingWarehouse');
  const warehouseSection = document.getElementById('wrWarehouseSection');
  let current = null, evidence=null, quantitiesValid=false, posting=false, damaged=false;
  const proofBox=document.getElementById('wrEvidence');
  let incomingArrivalOperation = null, incomingReceiptOperation = null;
  const operationID=()=>crypto.randomUUID ? crypto.randomUUID() : Array.from(crypto.getRandomValues(new Uint8Array(16)),b=>b.toString(16).padStart(2,'0')).join('');
  const isFactory=()=>current?.kind==='local_factory';
  const isIncoming=()=>current?.kind==='intercompany';
  const incomingUnit=line=>{const unit=line?.source_uom || line?.uom || (current?.verification?.items||[]).find(item=>String(item.source_item_id)===String(line?.source_item_id))?.source_uom;return typeof unit==='object'&&unit ? unit.display||unit.symbol||unit.name||unit.code||'units' : String(unit||'units');};
  const receivingReadiness=document.getElementById('wrIntercompanyReadiness0293');
  const receiptPlacementDrafts = new Map();
  const money = v => (isFactory() ? BigInt(v || 0) : Number(v || 0)).toLocaleString('en-US');
  const whole = value => /^\d+$/.test(String(value ?? '').trim()) ? (isFactory()?BigInt(value):Number(value)) : NaN;
  const validWhole = value => typeof value==='bigint' ? value<=9223372036854775807n : Number.isSafeInteger(value);
  const zero = ()=> isFactory()?0n:0;
  const showError = msg => { error.textContent = msg || ''; error.hidden = !msg; };
  const setText = (id, text) => { const el=document.getElementById(id); if(el) el.textContent=text ?? '—'; };

  function showManifestReload(){
    let reload=document.getElementById('wrReloadManifest');
    if(!reload){reload=document.createElement('button');reload.id='wrReloadManifest';reload.type='button';reload.className='btn btn-secondary btn-small';reload.textContent='Review Latest Batch Details';error.after(reload);}
    reload.hidden=false;reload.onclick=async()=>{reload.disabled=true;try{const result=await fetchJson(current.details_url);fill(result.shipment);showError('Latest Batch Details loaded. Review quantities and allocation before confirming receipt.');reload.hidden=true;}catch(err){showError(err.message);}finally{reload.disabled=false;}};
  }

  function renderIncomingReadiness() {
    if(!receivingReadiness)return;
    receivingReadiness.hidden=!isIncoming();
    if(!isIncoming()){receivingReadiness.replaceChildren();return;}
    const verification=current.verification||{}, items=verification.items||[], counts=verification.counts||{};
    const matched=counts.matched??verification.matched_items??items.filter(item=>item.status==='MATCHED').length,total=counts.total??verification.total_items??items.length;
    const unresolved=items.filter(item=>item.status!=='MATCHED');
    receivingReadiness.innerHTML='<div class="sa-panel"><div class="sa-heading"><h3>Sierra Life Shipment · Sierra Healthcare Warehouse</h3></div><div class="sa-counts"><span>Matched Items<strong>'+escapeHtml(matched)+' / '+escapeHtml(total)+'</strong></span><span>Receiving Readiness<strong>'+escapeHtml(verification.status_label||String(verification.status||'Verification Pending').replaceAll('_',' '))+'</strong></span></div>'+(current.arrival_block_reason||current.can_retry_arrival?'<div class="sa-warning">'+escapeHtml(current.arrival_block_reason||'Arrival authorization is pending. Retry the saved confirmation to complete synchronization.')+'</div>':'')+(unresolved.length?'<div class="sa-table-scroll"><table class="sa-verification" id="wrIncomingVerificationTable0293"><thead><tr><th class="sa-code">Item Code</th><th class="sa-item">Item Name</th><th class="sa-qty">Shipment Qty</th><th class="sa-state">Verification</th></tr></thead><tbody>'+unresolved.map(item=>'<tr id="wrIncomingVerification0293-'+escapeHtml(item.source_item_id)+'"><td>'+escapeHtml(item.item_code||item.code||'')+'</td><td>'+escapeHtml(item.item_name||item.name||'')+'</td><td class="sa-qty">'+money(item.quantity||item.shipment_qty)+'</td><td>'+escapeHtml(item.status_label||String(item.status||'Verification Pending').replaceAll('_',' '))+(item.message?'<small class="cell-secondary">'+escapeHtml(item.message)+'</small>':'')+'</td></tr>').join('')+'</tbody></table></div><p class="sa-muted">An authorized Item Master user can resolve these items from the original Sierra Life Shipment page.</p>':'')+'<div class="sa-actions"><button id="wrIncomingRefresh0293" type="button" class="btn btn-secondary sa-small">Refresh Readiness</button></div></div>';
    receivingReadiness.querySelector('#wrIncomingRefresh0293').onclick=async event=>{event.target.disabled=true;try{const result=await fetchJson(current.details_url);fill(result.shipment);document.dispatchEvent(new CustomEvent('apex:incoming-shipment-updated',{detail:{shipment:result.shipment}}));}catch(err){showError(err.message);}finally{event.target.disabled=false;}};
  }

  function renderArrivalManifest(lines=[]) {
    if (!arrivalManifest) return;
    arrivalManifest.innerHTML = lines.length ? lines.map(line => `<tr><td><strong class="mono table-clamp" title="${escapeHtml(line.po_ref||'—')}">${escapeHtml(line.po_ref||'—')}</strong></td><td><strong class="table-clamp" title="${escapeHtml(line.item_name||'—')}">${escapeHtml(line.item_name||'—')}</strong></td><td><span class="mono table-clamp" title="${escapeHtml(line.item_code||'—')}">${escapeHtml(line.item_code||'—')}</span></td><td class="quantity-cell"><strong>${money(line.shipment_qty)}</strong></td></tr>`).join('') : '<tr><td colspan="4"><div class="stock-empty-note">No Shipment Product lines were found.</div></td></tr>';
  }

  function historyHtml(rows=[]) {
    if (!rows.length) return '<div class="stock-empty-note">No receipt has been confirmed yet.</div>';
    return rows.map(r => `<article class="warehouse-history-card"><div><span>Receipt</span><strong class="mono">${escapeHtml(r.receipt_ref)}</strong></div><div><span>PO</span><strong class="mono">${escapeHtml(r.po_ref||'—')}</strong></div><div><span>Item</span><strong>${escapeHtml(r.item_name||'—')}</strong>${r.item_code?`<small class="cell-secondary mono">${escapeHtml(r.item_code)}</small>`:''}</div><div><span>Shipment Quantity</span><strong>${money(r.shipment_qty)}</strong></div>${r.batch?`<div><span>Batch</span><strong class="mono">${escapeHtml(r.batch)}</strong></div><div><span>MFG</span><strong>${escapeHtml(dateOnly(r.mfg_date))}</strong></div><div><span>EXP</span><strong>${escapeHtml(dateOnly(r.exp_date))}</strong></div>`:''}<div><span>Good</span><strong>${money(r.good_qty)}</strong></div><div><span>Damage</span><strong>${money(r.damage_qty)}</strong></div><div><span>Missing</span><strong>${money(r.missing_qty)}</strong></div><div><span>Received</span><strong>${escapeHtml(dateOnly(r.received_at))}</strong></div>${r.damage_ref?`<div><span>Damage Ref</span><strong class="mono">${escapeHtml(r.damage_ref)}</strong></div>`:''}${r.shortage_ref?`<div><span>Shortage Ref</span><strong class="mono">${escapeHtml(r.shortage_ref)}</strong></div>`:''}<div><span>SFDA at Receipt</span><strong>${escapeHtml(r.sfda_status_label||'Not Specified')}</strong></div></article>`).join('');
  }
  function batchCorrectionModal(line,batch){
    if(isIncoming()&&!batch.correct_url){showError('Batch correction is not currently available for this handover. Refresh its details.');return;}
    let batchModal=document.getElementById('warehouseBatchCorrectionModal');
    if(!batchModal){batchModal=document.createElement('div');batchModal.id='warehouseBatchCorrectionModal';batchModal.className='erp-modal';batchModal.setAttribute('aria-hidden','true');batchModal.innerHTML=`<div class="erp-modal-backdrop" data-wbc-close></div><div class="erp-modal-card"><header class="erp-modal-header"><div><p class="eyebrow">Warehouse Receiving</p><h2>Correct Batch Details</h2></div><button class="modal-close-button" type="button" data-wbc-close>×</button></header><div class="erp-modal-body"><div class="modal-error" data-wbc-error hidden></div><div class="readonly-summary-grid"><div class="readonly-value"><span>Item</span><strong data-wbc-item></strong></div><div class="readonly-value"><span>Expected Quantity</span><strong data-wbc-qty></strong></div></div><div class="detail-grid"><label class="detail-field"><span>Batch Number *</span><input data-wbc-batch type="text" maxlength="128"></label><label class="detail-field"><span>MFG Date *</span><input data-wbc-mfg type="date"></label><label class="detail-field"><span>EXP Date *</span><input data-wbc-exp type="date"></label><label class="detail-field"><span>Batch Quantity</span><input data-wbc-expected readonly class="readonly-faded"></label></div><label class="form-field"><span>Reason for Correction *</span><textarea data-wbc-reason maxlength="1000"></textarea></label></div><footer class="erp-modal-footer"><div></div><div class="modal-footer-actions"><button class="btn btn-secondary" type="button" data-wbc-close>Cancel</button><button class="btn btn-primary" type="button" data-wbc-save>Save Correction</button></div></footer></div>`;document.body.append(batchModal);}
    batchModal.querySelector('[data-wbc-item]').textContent=line.item_name||line.item_code||'Shipment Item';batchModal.querySelector('[data-wbc-qty]').textContent=`${money(batch.qty)} ${isIncoming()?incomingUnit(line):'pcs'}`;batchModal.querySelector('[data-wbc-expected]').value=money(batch.qty);batchModal.querySelector('[data-wbc-batch]').value=batch.batch_number||'';batchModal.querySelector('[data-wbc-mfg]').value=batch.mfg_date||'';batchModal.querySelector('[data-wbc-exp]').value=batch.exp_date||'';batchModal.querySelector('[data-wbc-reason]').value='';const err=batchModal.querySelector('[data-wbc-error]');err.hidden=true;err.textContent='';batchModal.querySelectorAll('[data-wbc-close]').forEach(btn=>btn.onclick=()=>setModal(batchModal,false));batchModal.querySelector('[data-wbc-save]').onclick=async()=>{err.hidden=true;const payload={manifest_version:current.manifest_version,...(isIncoming()?{expected_route_version:current.routing_version}:{}),batch_number:batchModal.querySelector('[data-wbc-batch]').value.trim(),mfg_date:batchModal.querySelector('[data-wbc-mfg]').value,exp_date:batchModal.querySelector('[data-wbc-exp]').value,reason:batchModal.querySelector('[data-wbc-reason]').value.trim()};if(!payload.batch_number||!payload.mfg_date||!payload.exp_date||!payload.reason){err.textContent='Batch Number, MFG, EXP and Reason are required.';err.hidden=false;return;}const btn=batchModal.querySelector('[data-wbc-save]');btn.disabled=true;try{const data=await fetchJson(batch.correct_url||`/warehouse-receipts/${current.id}/batches/${batch.id}/correct`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});setModal(batchModal,false);toast(data.message||'Batch correction saved.');fill(data.shipment);}catch(e){err.textContent=e.message||'Unable to save Batch correction.';err.hidden=false;}finally{btn.disabled=false;}};setModal(batchModal,true);
  }
  function addWarehouseBatches(line){
    openShipmentBatchEditor({title:'Add Batch Details',itemName:line.item_name,shipmentQty:Number(line.shipment_qty||0),unit:isIncoming()?incomingUnit(line):'pcs',batches:[],editable:true,onSave:async rows=>{try{const data=await fetchJson(line.batch_add_url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({batches:rows,manifest_version:current.manifest_version,...(isIncoming()?{expected_route_version:current.routing_version}:{})})});toast(data.message||'Batch Details saved.');fill(data.shipment);}catch(e){showError(e.message||'Unable to save Batch Details.');}}});
  }
  function editReceiptPlacement(line, batch, row) {
    const warehouseId = receivingWarehouse?.value;
    if (!warehouseId) { showError('Select the receiving Warehouse before physical allocation.'); return; }
    const good = whole(row.querySelector('.wr-line-good')?.value);
    if (!validWhole(good) || good < 1) { showError('Enter a positive Good Quantity before selecting physical locations.'); return; }
    const key=String(batch.id);
    const existing=receiptPlacementDrafts.get(key)||[];
    let popup=document.getElementById('wrImmediatePlacementModal');
    if(!popup){
      popup=document.createElement('div');popup.id='wrImmediatePlacementModal';popup.className='erp-modal wrp-immediate-placement-modal';popup.setAttribute('aria-hidden','true');
      popup.innerHTML=`<div class="erp-modal-backdrop" data-wrp-close></div><div class="erp-modal-card"><header class="erp-modal-header"><div><p class="eyebrow">Warehouse Receiving</p><h2>Allocate Stock</h2></div><button type="button" class="modal-close-button" data-wrp-close>×</button></header><div class="erp-modal-body"><div class="readonly-summary-grid"><div class="readonly-value"><span>Item / Batch</span><strong data-wrp-item></strong></div><div class="readonly-value"><span>Good Quantity</span><strong data-wrp-good></strong></div><div class="readonly-value"><span>Warehouse</span><strong data-wrp-warehouse></strong></div></div><div class="modal-error" data-wrp-error hidden></div><p data-wrp-help>Choose from the first physical locations below, or use committed Search and Clear. Allocation will be applied when the receipt is confirmed.</p><div data-wrp-rows></div><button class="btn btn-secondary" type="button" data-wrp-add>＋ Add Location</button><div class="warehouse-receipt-action-summary"><span>Allocated <strong data-wrp-total>0</strong></span><span>Remaining <strong data-wrp-remaining>0</strong></span></div></div><footer class="erp-modal-footer"><button class="btn btn-ghost" type="button" data-wrp-clear>Clear Allocation</button><button class="btn btn-secondary" type="button" data-wrp-close>Cancel</button><button class="btn btn-primary" type="button" data-wrp-save>Save Allocation</button></footer></div>`;
      document.body.append(popup);
    }
    const lifeReceipt=isFactory()||isIncoming();
    for(const extra of popup.querySelectorAll('.warehouse-receipt-action-summary,[data-wrp-help]')){
      extra.hidden=lifeReceipt;
      if(lifeReceipt)extra.style.setProperty('display','none','important');else extra.style.removeProperty('display');
    }
    const rowsBox=popup.querySelector('[data-wrp-rows]');rowsBox.innerHTML='';
    const err=popup.querySelector('[data-wrp-error]');err.hidden=true;err.textContent='';
    const fail=message=>{err.textContent=message;err.hidden=false;};
    const total=()=>[...rowsBox.querySelectorAll('[data-wrp-location]')].reduce((sum,r)=>sum+(whole(r.querySelector('[data-wrp-qty]').value)||zero()),zero());
    const update=()=>{
      const allocated=total();
      popup.querySelector('[data-wrp-total]').textContent=money(allocated);
      popup.querySelector('[data-wrp-remaining]').textContent=money(good-allocated);
      if(lifeReceipt){
        if(allocated>good){fail('Allocation exceeds the available good quantity of '+money(good)+'.');err.dataset.overage='true';}
        else if(err.dataset.overage){delete err.dataset.overage;err.hidden=true;err.textContent='';}
      }
    };
    popup.querySelector('[data-wrp-item]').textContent=`${line.item_name||line.item_code} / ${batch.batch_number||''}`;
    if(lifeReceipt)popup.querySelector('[data-wrp-item]').textContent+=' · MFG '+batch.mfg_date+' · EXP '+batch.exp_date;
    popup.querySelector('[data-wrp-good]').textContent=money(good);
    popup.querySelector('[data-wrp-warehouse]').textContent=receivingWarehouse.selectedOptions[0]?.textContent||'';
    function addLocation(initial=null){
      const r=document.createElement('div');r.dataset.wrpLocation='1';r.className='wrp-physical-location-row';
      r.innerHTML=`<div class="wrp-location-picker"><div class="wrp-location-searchbar"><input type="search" data-wrp-search placeholder="Location name or rack / level" autocomplete="off" aria-label="Search physical Locations"><button type="button" class="btn btn-secondary" data-wrp-find hidden data-enter-action>Search</button><small data-enter-hint>Press Enter to search</small><button type="button" class="btn btn-ghost" data-wrp-reset>Clear</button></div><div class="wrp-location-selected" data-wrp-selected hidden></div><div class="wrp-location-results" data-wrp-results aria-label="Warehouse physical Locations" hidden></div><div class="wrp-location-pager" data-wrp-pager hidden></div></div><input class="wrp-location-qty" type="text" inputmode="numeric" pattern="[0-9]+" maxlength="19" data-wrp-qty placeholder="Quantity" aria-label="Location allocation Quantity" value=""><button type="button" class="btn btn-ghost" data-wrp-remove aria-label="Remove location allocation">×</button>`;
      r.dataset.locationId=initial?.location_id||'';
      r.dataset.locationLabel=initial?.label||'';
      const search=r.querySelector('[data-wrp-search]');
      const results=r.querySelector('[data-wrp-results]');
      const pager=r.querySelector('[data-wrp-pager]');
      const selected=r.querySelector('[data-wrp-selected]');
      search.value=initial?.label||'';
      r.querySelector('[data-wrp-qty]').value=initial?.quantity||'';
      r.querySelector('[data-wrp-qty]').addEventListener('input',update);
      r.querySelector('[data-wrp-remove]').onclick=()=>{r.remove();update();};
      let requestId=0;
      const showSelected=()=>{
        selected.textContent=r.dataset.locationId ? `Selected: ${r.dataset.locationLabel}` : '';
        selected.hidden=!r.dataset.locationId;
      };
      const showMessage=(message)=>{results.replaceChildren();const info=document.createElement('div');info.className='wrp-location-message';info.textContent=message;results.append(info);results.hidden=false;pager.hidden=true;};
      const loadLocations=async(page=1,q='')=>{
        const serial=++requestId;
        showMessage('Loading physical Locations…');
        if(window.ApexModuleLoading) results.replaceChildren(window.ApexModuleLoading.localCard('Locations',true));
        try{
          // Warehouse/Location Master lookup; never depends on Receipt confirmation,
          // Pending Allocation, or the creation of an Inventory stock position.
          const params=new URLSearchParams({warehouse_id:warehouseId,q,page:String(page)});
          const live=()=>fetchJson(`/warehouse-receipts/lookup/locations?${params}`);
          const data=window.ApexBrowserCache?await window.ApexBrowserCache.lookup('receipt_locations',{warehouse_id:warehouseId,q,page:String(page)},{fallback:live}):await live();
          if(serial!==requestId || !r.isConnected)return;
          const locations=Array.isArray(data.results)?data.results:[];
          results.replaceChildren();
          locations.forEach(loc=>{
            const b=document.createElement('button');b.type='button';b.className='wrp-location-option';
            b.textContent=loc.label;
            b.dataset.locationId=String(loc.id);
            b.onclick=()=>{
              r.dataset.locationId=String(loc.id);r.dataset.locationLabel=loc.label;
              search.value=loc.label;showSelected();results.hidden=true;pager.hidden=true;
              err.hidden=true;err.textContent='';
              r.querySelector('[data-wrp-qty]').focus();
            };
            results.append(b);
          });
          if(!locations.length)showMessage(data.message||'No active physical Locations found for this Warehouse.');
          else results.hidden=false;
          pager.replaceChildren();
          const pages=Number(data.pages||1),currentPage=Number(data.page||1);
          if(pages>1){
            window.ApexPagination.mount(pager,{page:currentPage,pages,label:false,onPageChange:target=>loadLocations(target,q)});
            pager.hidden=false;
          }else pager.hidden=true;
        }catch(e){
          if(serial!==requestId || !r.isConnected)return;
          showMessage(e.message||'Unable to load Warehouse physical Locations.');
        }
      };
      search.addEventListener('input',()=>{
        requestId++; // Discard an in-flight page after the committed query changes.
        // No DB lookup on a keystroke. A changed label must be reselected.
        r.dataset.locationId='';r.dataset.locationLabel='';showSelected();
        results.hidden=true;pager.hidden=true;
      });
      window.ApexEnter.bind(search,()=>loadLocations(1,search.value.trim()));
      r.querySelector('[data-wrp-reset]').onclick=()=>{
        ++requestId;
        search.value='';r.dataset.locationId='';r.dataset.locationLabel='';showSelected();
        results.replaceChildren();pager.replaceChildren();results.hidden=pager.hidden=true;
        search.focus();
      };
      rowsBox.append(r);showSelected();update();
    }
    existing.forEach(addLocation);if(!existing.length)addLocation();
    popup.querySelector('[data-wrp-add]').onclick=()=>addLocation();
    popup.querySelectorAll('[data-wrp-close]').forEach(b=>b.onclick=()=>setModal(popup,false));
    popup.querySelector('[data-wrp-clear]').onclick=()=>{
      receiptPlacementDrafts.delete(key);
      row.querySelector('[data-wr-placement-summary]').textContent='';
      setModal(popup,false); refresh();
    };
    popup.querySelector('[data-wrp-save]').onclick=()=>{
      const drafted=[],seen=new Set();
      for(const r of rowsBox.querySelectorAll('[data-wrp-location]')){
        const id=r.dataset.locationId,qty=whole(r.querySelector('[data-wrp-qty]').value);
        if(!/^[1-9][0-9]*$/.test(id)||BigInt(id)>9223372036854775807n){fail('Choose a physical Location from Search results.');return;}
        if(!validWhole(qty)||qty<=0){fail('Each allocation Quantity must be a positive whole number.');return;}
        if(seen.has(id)){fail('A Location cannot be entered twice for the same Batch.');return;}
        seen.add(id);drafted.push({location_id:id,quantity:qty,label:r.dataset.locationLabel||r.querySelector('[data-wrp-search]').value});
      }
      if(total()>good){fail('Allocated Quantity exceeds Good Quantity. Please update the allocation.');return;}
      receiptPlacementDrafts.set(key,drafted);
      row.querySelector('[data-wr-placement-summary]').textContent=`${money(total())} / ${money(good)}`;
      setModal(popup,false);refresh();
    };
    setModal(popup,true);
  }

  function refresh() {
    let totalGood=zero(),totalDamage=zero(),totalMissing=zero(),totalAccounted=zero(), receivableCount=0, allComplete=true, invalid=false;
    linesBox.querySelectorAll('.wr-physical-line').forEach(row => {
      const canReceive=row.dataset.canReceive==='1';
      const expected=whole(row.dataset.expected || 0);
      const goodInput=row.querySelector('.wr-line-good'); const damageInput=row.querySelector('.wr-line-damage'); const missingInput=row.querySelector('.wr-line-missing');
      const reasonRow=row.nextElementSibling?.classList.contains('wr-damage-reason-row') ? row.nextElementSibling : null;
      const reason=reasonRow?.querySelector('.wr-line-reason');
      let good=whole(goodInput?.value); let damage=whole(damageInput?.value); let missing=whole(missingInput?.value);
      if (!validWhole(good)) { if (goodInput?.value.trim()) invalid=true; good=zero(); }
      if (!validWhole(damage)) { if (damageInput?.value.trim()) invalid=true; damage=zero(); }
      if (!validWhole(missing)) { if (missingInput?.value.trim()) invalid=true; missing=zero(); }
      const placementTotal=(receiptPlacementDrafts.get(String(row.dataset.batchId))||[]).reduce((sum,item)=>sum+item.quantity,zero());
      if(placementTotal>good)invalid=true;
      const placementSummary=row.querySelector('[data-wr-placement-summary]');
      if(placementSummary && (isFactory()||isIncoming())){
        placementSummary.textContent=placementTotal>good?'Allocation exceeds Good Quantity':placementTotal?money(placementTotal)+' allocated':'';
      }else if(placementSummary) placementSummary.textContent=`${money(placementTotal)} allocated · ${money(placementTotal>good?zero():good-placementTotal)} pending${placementTotal>good?' · Exceeds Good Quantity':''}`;
      const after=expected-good-damage-missing;
      row.classList.toggle('has-overage', after<0);
      if (reasonRow) reasonRow.hidden=damage<=0;
      if (reason) { reason.disabled=damage<=0 || goodInput.disabled; reason.classList.toggle('readonly-input',damage<=0 || goodInput.disabled); if (damage<=0) reason.value=''; }
      if (canReceive) { receivableCount+=1; if (after!==zero()) allComplete=false; if (after<0 || good<0 || damage<0 || missing<0 || (damage>0 && (!reason || !reason.value.trim()))) invalid=true; }
      totalGood+=good; totalDamage+=damage; totalMissing+=missing; totalAccounted+=good+damage+missing;
    });
    if(!current?.allow_partial && linesBox.querySelector('.wr-no-batch-line')) invalid=true;
    setText('wrTotalGoodNow',money(totalGood)); setText('wrTotalDamageNow',money(totalDamage)); setText('wrTotalMissingNow',money(totalMissing)); setText('wrTotalAccountedNow',money(totalAccounted));
    if(isFactory() && totalAccounted>BigInt(current.remaining_qty))invalid=true;
    quantitiesValid=!(receivableCount===0 || (current?.allow_partial ? totalAccounted<=0 : !allComplete) || invalid);
    damaged=totalDamage>0;
    confirm.disabled=true;
    evidence?.sync();
  }

  function renderLines(lines=[]) {
    linesBox.innerHTML='';
    lines.forEach(line => {
      const batches=Array.isArray(line.batches)?line.batches:[];
      if(!batches.length){
        const row=document.createElement('tr');row.className='wr-no-batch-line';row.innerHTML=`<td><strong class="mono">${escapeHtml(line.po_ref||'—')}</strong></td><td><strong>${escapeHtml(line.item_name||'—')}</strong><small class="cell-secondary table-subline mono">${escapeHtml(line.item_code||'')}</small></td><td colspan="7"><div class="stock-empty-note compact-stock-empty">No Shipment Batch exists. Add Batch Details once; Warehouse Receipt will then use those same canonical records.</div></td><td class="action-cell"><button class="btn btn-row-action" type="button" data-wr-add-batch>＋ Add Batch</button></td>`;if(isIncoming()){row.id='wrIncomingUnbatchedLine0293-'+line.id;row.querySelector('[data-wr-add-batch]').id='wrIncomingAddBatch0293-'+line.id;}row.querySelector('[data-wr-add-batch]')?.addEventListener('click',()=>addWarehouseBatches(line));linesBox.append(row);return;
      }
      batches.forEach(batch=>{
        const receipt=(current?.allow_partial&&!batch.received)?null:(line.receipts||[]).find(r=>String(r.shipment_line_batch_id||'')===String(batch.id));
        const disabled=!line.can_receive || Boolean(batch.received);
        const row=document.createElement('tr');row.className='wr-physical-line';row.dataset.lineId=line.id||'';row.dataset.batchId=batch.id||'';row.dataset.expected=(current?.allow_partial?batch.remaining_qty??batch.qty:batch.qty)||0;row.dataset.canReceive=disabled?'0':'1';
        row.innerHTML=`<td class="readonly-cell"><strong class="mono">${escapeHtml(line.po_ref||'—')}</strong></td><td class="readonly-cell warehouse-receipt-item-cell"><strong class="table-clamp" title="${escapeHtml(line.item_name||'—')}">${escapeHtml(line.item_name||'—')}</strong><small class="cell-secondary table-subline mono">${escapeHtml(line.item_code||'')}</small></td><td class="readonly-cell"><strong class="mono">${escapeHtml(batch.batch_number||'—')}</strong></td><td class="readonly-cell">${escapeHtml(dateOnly(batch.mfg_date)||'—')}</td><td class="readonly-cell">${escapeHtml(dateOnly(batch.exp_date)||'—')}</td><td class="readonly-cell numeric-cell"><strong>${money(batch.qty)}</strong></td><td><input class="wr-line-good numeric-input" type="text" inputmode="numeric" pattern="[0-9]+" maxlength="19" value="${receipt?receipt.good_qty:0}" ${disabled?'disabled':''}></td><td><input class="wr-line-damage numeric-input" type="text" inputmode="numeric" pattern="[0-9]+" maxlength="19" value="${receipt?receipt.damage_qty:0}" ${disabled?'disabled':''}></td><td><input class="wr-line-missing numeric-input" type="text" inputmode="numeric" pattern="[0-9]+" maxlength="19" value="${receipt?receipt.missing_qty:0}" ${disabled?'disabled':''}></td><td class="action-cell wr-sticky-actions">${disabled?'<span class="cell-secondary">Locked</span>':'<div class="wr-action-buttons"><button class="btn btn-row-action" type="button" data-wr-edit-batch>Edit Batch</button><button class="btn btn-row-action" type="button" data-wr-allocate>Allocate Stock</button></div><small class="cell-secondary table-subline" data-wr-placement-summary></small>'}</td>`;
        const reasonRow=document.createElement('tr');reasonRow.className='wr-damage-reason-row';reasonRow.hidden=true;reasonRow.innerHTML=`<td colspan="10"><label class="wr-damage-reason-field"><span>Damage Reason <b>*</b></span><input class="wr-line-reason" type="text" maxlength="2000" placeholder="Describe the physical damage for this Batch" ${disabled?'disabled':''}></label></td>`;
        if(isFactory()||isIncoming()){
          row.querySelector('.numeric-cell strong').textContent=money(batch.qty)+' '+incomingUnit(line);
        }
        if(isFactory()){
          row.id='wrLocalBatch-'+batch.id;
          row.querySelector('[data-wr-edit-batch]')?.remove();
          row.querySelector('.wr-line-missing').closest('td').hidden=true;
          for (const [selector,name] of [['.wr-line-good','Good'],['.wr-line-damage','Damage'],['[data-wr-allocate]','Allocate']]){
            const field=row.querySelector(selector);
            if(field){field.id=row.id+'-'+name;field.setAttribute('aria-label',name+' for batch '+batch.batch_number);}
          }
          reasonRow.querySelector('.wr-line-reason').id=row.id+'-reason';
        }
        if(isIncoming()){row.id='wrIncomingBatchRow0293-'+batch.id;reasonRow.id='wrIncomingBatchReasonRow0293-'+batch.id;for(const [selector,suffix] of [['.wr-line-good','good'],['.wr-line-damage','damage'],['.wr-line-missing','missing'],['[data-wr-edit-batch]','edit'],['[data-wr-allocate]','allocate']]){const control=row.querySelector(selector);if(control){control.id='wrIncomingBatch0293-'+batch.id+'-'+suffix;if(suffix==='edit'&&!batch.correct_url){control.disabled=true;control.title='Batch details are locked after receiving has started.';}control.setAttribute('aria-label',suffix+' for '+(line.item_name||line.item_code)+' batch '+batch.batch_number);}}const reasonInput=reasonRow.querySelector('.wr-line-reason');if(reasonInput)reasonInput.id='wrIncomingBatch0293-'+batch.id+'-reason';}
        row.querySelectorAll('input').forEach(input=>input.addEventListener('input',refresh));reasonRow.querySelector('.wr-line-reason')?.addEventListener('input',refresh);row.querySelector('[data-wr-edit-batch]')?.addEventListener('click',()=>batchCorrectionModal(line,batch));row.querySelector('[data-wr-allocate]')?.addEventListener('click',()=>editReceiptPlacement(line,batch,row));linesBox.append(row,reasonRow);
      });
    });
    refresh();
  }

  function payload() {
    return [...linesBox.querySelectorAll('.wr-physical-line')].filter(row => row.dataset.canReceive==='1').map(row => ({
      shipment_line_batch_id: row.dataset.batchId,
      good_qty: row.querySelector('.wr-line-good').value || '0',
      damage_qty: row.querySelector('.wr-line-damage').value || '0',
      missing_qty: row.querySelector('.wr-line-missing').value || '0',
      damage_remarks: row.nextElementSibling?.querySelector('.wr-line-reason')?.value || '',
      allocations: (receiptPlacementDrafts.get(String(row.dataset.batchId))||[]).map(({location_id,quantity})=>({location_id,quantity:isFactory()?String(quantity):quantity})),
    })).filter(row => row.shipment_line_batch_id && (!current?.allow_partial || BigInt(row.good_qty||0)+BigInt(row.damage_qty||0)+BigInt(row.missing_qty||0)>0n));
  }
  function fill(data){
    const staleReload=document.getElementById('wrReloadManifest');if(staleReload)staleReload.hidden=true;
    const previousShipmentId=[current?.kind||'shipment',current?.id].join(':');
    evidence=null;posting=false;proofBox.hidden=true;proofBox.replaceChildren();
    current=data;
    modal.querySelectorAll('[data-international-only],[data-layout-column="missing_qty"]').forEach(el=>el.hidden=isFactory());
    modal.querySelectorAll('[data-life-only]').forEach(el=>el.hidden=!isFactory());
    setText('wrSupplierReference',current.supplier_reference||'—');
    setText('wrArrivalSupplierReference',current.supplier_reference||'—');
    if(isFactory()){
      setText('wrLifeLineRef',current.life_line_reference||'—');
      // Keep the outstanding dispatch balance for validation only.
      document.getElementById('wrLifeHistory').href=current.history_url;
    }
    if(previousShipmentId!==[data?.kind||'shipment',data?.id].join(':')){receiptPlacementDrafts.clear();incomingArrivalOperation=null;incomingReceiptOperation=null;}
    if(isIncoming()&&!current.arrival_request)incomingArrivalOperation=null;
    const arrivalOnly=Boolean(current.can_confirm_arrival || isIncoming()&&current.arrival_pending);
    renderIncomingReadiness();
    const poRefs=(current.po_refs||[]).join(' · ')||current.po_ref||'—';
    const statusLabel=current.shipment_status_label||current.status_label||current.receiving_status_label;
    const sfdaBadge=document.getElementById('wrSfdaStatusBadge');
    const receiptSfdaBadge=document.getElementById('wrReceiptSfdaStatusBadge');
    const sfdaSelection=document.getElementById('wrSfdaSelection');
    document.querySelectorAll('input[name="wrSfdaStatus"]').forEach(r=>{r.checked=false;});
    if(sfdaBadge){sfdaBadge.textContent=current.port_sfda_status_label||current.sfda_status_label||'Not Specified';sfdaBadge.classList.toggle('active',current.port_sfda_status==='CLEARED');sfdaBadge.classList.toggle('warning',current.port_sfda_status==='PENDING');}
    if(receiptSfdaBadge){receiptSfdaBadge.textContent=current.receipt_sfda_status_label||'Not Recorded';receiptSfdaBadge.classList.toggle('active',current.receipt_sfda_status==='CLEARED');receiptSfdaBadge.classList.toggle('warning',current.receipt_sfda_status==='PENDING');}
    if(sfdaSelection)sfdaSelection.hidden=!current.sfda_selection_required;
    setText('wrModalShipmentRef',current.shipment_ref);
    setText('wrShipmentRef',current.shipment_ref); setText('wrDispatchRef',current.dispatch_ref); setText('wrPoRefs',poRefs); setText('wrSupplier',current.supplier||current.supplier_name||'—'); setText('wrBlNumber',current.bl_number||'Not Recorded'); setText('wrContainerNumber',current.container_number||'—'); setText('wrShipmentQty',money(current.shipment_qty)); setText('wrWarehouseArrival',dateOnly(current.warehouse_arrival_date||current.actual_warehouse_arrival_date)); setText('wrShipmentStatus',statusLabel);
    setText('wrArrivalShipmentRef',current.shipment_ref); setText('wrArrivalDispatchRef',current.dispatch_ref); setText('wrArrivalPoRefs',poRefs); setText('wrArrivalSupplier',current.supplier||current.supplier_name||'—'); setText('wrArrivalBlNumber',current.bl_number||'Not Recorded'); setText('wrArrivalContainerNumber',current.container_number||'—'); setText('wrArrivalShipmentQty',money(current.shipment_qty)); setText('wrArrivalShipmentStatus',statusLabel); setText('wrArrivalClearedPort',dateOnly(current.cleared_from_port_date));
    setText('warehouseReceiptModalTitle',arrivalOnly?'Confirm Warehouse Arrival':(current.can_receive?'Receive Shipment':'Warehouse Receipt Details'));
    setText('wrModalEyebrow',arrivalOnly?'Warehouse · Arrival Confirmation':(current.fully_accounted?'Warehouse · Receipt History':'Warehouse · Physical Receipt'));
    if(receivingWarehouse){
      const selected=isFactory()?current.warehouse_id:receivingWarehouse.value;
      receivingWarehouse.innerHTML='<option value="">Select Warehouse</option>'+((current.warehouses||[]).map(w=>`<option value="${w.id}">${escapeHtml(w.code)} — ${escapeHtml(w.name)}</option>`).join(''));
      if((current.warehouses||[]).some(w=>String(w.id)===String(selected))) receivingWarehouse.value=selected;
      else if((current.warehouses||[]).length===1) receivingWarehouse.value=String(current.warehouses[0].id);
    }
    if(receivingWarehouse) receivingWarehouse.onchange=()=>{receiptPlacementDrafts.clear();linesBox.querySelectorAll('[data-wr-placement-summary]').forEach(el=>el.textContent='');refresh();};
    if(warehouseSection) warehouseSection.hidden=(arrivalOnly&&!isIncoming()) || current.fully_accounted || (isFactory()&&!current.can_receive);
    if(receivingWarehouse&&isIncoming()&&current.warehouse_id){receivingWarehouse.value=String(current.warehouse_id);receivingWarehouse.disabled=Boolean(current.arrival_locked||!current.arrival_pending);}else if(receivingWarehouse)receivingWarehouse.disabled=false;
    if(arrivalSummary) arrivalSummary.hidden=!arrivalOnly;
    if(receiptSummary) receiptSummary.hidden=arrivalOnly;
    if(closeButton) closeButton.textContent=arrivalOnly?'Close / Back':'Close';
    if(timeline) timeline.innerHTML=timelineHtml(current.steps||[]);
    clearedPortDate.value=current.cleared_from_port_date||window.ApexBusinessDates.today();
    arrivalDate.min=current.cleared_from_port_date||'';
    if(!arrivalDate.value) arrivalDate.value=current.cleared_from_port_date||'';
    arrivalSection.hidden=!arrivalOnly;
    confirmArrival.hidden=!arrivalOnly;
    confirmArrival.disabled=!(current.can_confirm_arrival || isIncoming()&&current.can_retry_arrival);
    confirmArrival.textContent=isIncoming()&&current.can_retry_arrival?'Retry Arrival Confirmation':'Confirm Arrival';
    arrivalDate.disabled=false;
    if(isIncoming()){
      arrivalDate.value=current.warehouse_arrival_date||current.actual_warehouse_arrival_date||arrivalDate.value;
      if(current.can_retry_arrival && current.arrival_request){
        incomingArrivalOperation=current.arrival_operation_id;
        arrivalDate.value=current.arrival_request.arrival_date||arrivalDate.value;arrivalDate.disabled=true;
        receivingWarehouse.value=String(current.arrival_request.warehouse_id||'');receivingWarehouse.disabled=true;
      }
    }
    renderArrivalManifest(current.lines||[]);
    const outstandingLines=(current.lines||[]).filter(line=>line.can_receive && Number(line.remaining_qty||0)>0);
    if(physicalSection) physicalSection.hidden=arrivalOnly || current.fully_accounted || outstandingLines.length===0;
    if(historySection) historySection.hidden=arrivalOnly;
    if(arrivalOnly){linesBox.innerHTML='';confirm.hidden=true;}
    else if(current.fully_accounted || outstandingLines.length===0){linesBox.innerHTML='';confirm.hidden=true;}
    else{renderLines(outstandingLines);confirm.hidden=!current.can_receive;}
    historyBox.innerHTML=historyHtml(current.receipts||[]);
    historyBox.querySelectorAll('.warehouse-history-card').forEach((card,index)=>{
      const info=current.receipts[index]?.evidence;if(!info)return;
      const box=document.createElement('div');card.append(box);
      window.ApexEvidence.saved(box,'physical',info.id,'',info);
    });
    if(!confirm.hidden){
      evidence=window.ApexEvidence.workflow(proofBox,confirm,isFactory()?'local':isIncoming()?'incoming':'shipment',
        isFactory()?current.po_id:current.id,receiptData,()=>quantitiesValid&&!posting,()=>damaged,showError);
      proofBox.parentElement.append(proofBox);
    }
  }
  async function open(button) {
    setModal(modal,true); loading.hidden=false; content.hidden=true; showError(''); confirm.hidden=true; confirmArrival.hidden=true; confirm.disabled=true; arrivalSection.hidden=true;
    try { const data=await fetchJson(button.dataset.detailsUrl); if(data.legacy_url){window.location.assign(data.legacy_url);return;} fill(data.shipment);content.querySelectorAll('.apex-workflow').forEach(n=>n.remove());window.ApexWorkflow?.mount(content,data.workflow); content.hidden=false; }
    catch(err) { showError(err.message||'Unable to load Shipment.'); } finally { loading.hidden=true; }
  }
  document.addEventListener('click',event=>{const button=event.target.closest('.warehouse-receipt-trigger');if(button){event.preventDefault();open(button);}});
  const localTrigger=panel.querySelector('[data-wr-local-open]');
  if(localTrigger&&!location.hash)setTimeout(()=>open(localTrigger),80);
  const autoOpenShipment = new URLSearchParams(window.location.search).get('open_shipment');
  if (autoOpenShipment) {
    const row = document.querySelector(`[data-warehouse-shipment-row="${CSS.escape(String(autoOpenShipment))}"]`);
    const button = row?.querySelector('.warehouse-receipt-trigger');
    if (button) window.setTimeout(() => open(button), 80);
  }
  const autoOpenIncoming=new URLSearchParams(window.location.search).get('open_incoming');
  if(/^[1-9][0-9]*$/.test(autoOpenIncoming||'')){
    const row=document.querySelector('[data-intercompany-handover-row="'+CSS.escape(autoOpenIncoming)+'"]');
    const trigger=row?.querySelector('.warehouse-receipt-trigger');
    if(trigger)window.setTimeout(()=>open(trigger),80);
  }
  modal.querySelectorAll('[data-wr-modal-close]').forEach(button => button.addEventListener('click',()=>{if(isFactory()&&window.ApexFactoryReceipt.busy())return;setModal(modal,false); current=null;arrivalDate.value='';}));
  confirmArrival.addEventListener('click',async()=>{
    showError('');
    if(!(current?.can_confirm_arrival || isIncoming()&&current?.can_retry_arrival)){showError(current?.arrival_block_reason||'Warehouse arrival is not currently authorized. Refresh readiness.');return;}
    if(!arrivalDate.value){showError('Warehouse Arrival Date is required.');return;}
    if(isIncoming()&&!receivingWarehouse?.value){showError('Select the actual receiving Warehouse before confirming arrival.');return;}
    const incoming=isIncoming();
    confirmArrival.disabled=true;
    try{
      const values={warehouse_arrival_date:arrivalDate.value};
      if(incoming)Object.assign(values,{warehouse_id:receivingWarehouse.value,expected_route_version:current.routing_version,operation_id:incomingArrivalOperation||(incomingArrivalOperation=operationID())});
      const data=await fetchJson(current.arrival_url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(values)});
      if(incoming){
        const updated=data.shipment?data:await fetchJson(current.details_url);
        if(updated.shipment){fill(updated.shipment);document.dispatchEvent(new CustomEvent('apex:incoming-shipment-updated',{detail:{shipment:updated.shipment}}));}
        toast(data.message||(data.pending?'Arrival authorization is pending. Refresh Readiness to check its acknowledgment.':'Warehouse arrival confirmed.'));
        return;
      }
      toast(data.message||'Warehouse arrival confirmed.');
      setModal(modal,false);current=null;arrivalDate.value='';window.location.reload();
    }catch(err){if(isIncoming()&&err.status>=400&&err.status<500){try{const latest=err.data?.shipment?err.data:await fetchJson(current.details_url);if(latest.shipment)fill(latest.shipment);}catch(_){/* Retain the original operation until authoritative readiness is available. */}}showError(err.message||'Unable to confirm Warehouse arrival.');}
    finally{confirmArrival.disabled=!(current?.can_confirm_arrival || isIncoming()&&current?.can_retry_arrival);}
  });
  modal.querySelectorAll('input[name="wrSfdaStatus"]').forEach(n=>n.addEventListener('change',()=>evidence?.sync()));
  function receiptData(){
    const rows=payload();
    const sfdaStatus=current.sfda_selection_required?(document.querySelector('input[name="wrSfdaStatus"]:checked')?.value||''):(current.sfda_status||'');
    if(current.sfda_selection_required&&!sfdaStatus){throw Error('SFDA Status is required before final Warehouse Receipt. Select SFDA Cleared or SFDA Pending.');}
    const warehouseId=receivingWarehouse?.value||''; if(!warehouseId){throw Error('Receiving Warehouse is required.');}
    if(isFactory()){
        const lines=rows.map(row=>{
          const line=current.lines.find(item=>item.batches.some(batch=>String(batch.id)===row.shipment_line_batch_id));
          if(!line)throw new Error('Refresh this dispatch and review the selected batch.');
          const batch=line.batches.find(b=>String(b.id)===row.shipment_line_batch_id);
          return {purchase_order_line_id:line.id,dispatch_line_id:line.selected_dispatch_id||current.id,
            batch:batch.batch_number,mfg_date:batch.mfg_date,exp_date:batch.exp_date,
            good_qty:row.good_qty,damage_qty:row.damage_qty,damage_remarks:row.damage_remarks,allocations:row.allocations};
        });
        return {warehouse_id:warehouseId,sfda_status:sfdaStatus,lines,request_key:current.request_key};
    }
    return {lines:rows,sfda_status:sfdaStatus,warehouse_id:warehouseId,manifest_version:current.manifest_version,
      ...(isIncoming()?{expected_route_version:current.routing_version,operation_id:incomingReceiptOperation||(incomingReceiptOperation=operationID())}:{})};
  }
  confirm.addEventListener('click',async()=>{
    if(!evidence||posting||confirm.disabled||(isFactory()&&window.ApexFactoryReceipt.busy()))return;
    showError('');
    try {
      const values=evidence.submit();
      posting=true;confirm.disabled=true;
      if(isFactory()){
        await window.ApexFactoryReceipt.save(current.po_id,current.receive_url,values);
        return;
      }
      const incoming=isIncoming();
      const data=await window.ApexWarehouseSave.post(current.receive_url,values);
      if(incoming && data.shipment){
        receiptPlacementDrafts.clear();
        incomingReceiptOperation=null;
        try{
          fill(data.shipment);
          document.dispatchEvent(new CustomEvent('apex:incoming-shipment-updated',{detail:{shipment:data.shipment}}));
          toast(data.message);
          return;
        }catch(_){ /* The save succeeded. Fall through to the receipt register. */ }
      }
      window.ApexWarehouseSave.saved(data,data.next_url);
    } catch(err) { showError(err.message||'Unable to confirm receipt.'); posting=false;evidence?.sync(); if(!isFactory()&&err.status===409)showManifestReload(); }
  });
})();


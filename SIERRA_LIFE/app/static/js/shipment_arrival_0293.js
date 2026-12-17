/* Life Shipment arrival routing. All business writes go through source-scoped,
 * authorized signed-intercompany services; this file never changes stock. */
(() => {
  'use strict';
  const csrf = document.querySelector('meta[name="csrf-token"]')?.content || '';
  const labels = { MATCHED:'Matched', ITEM_NOT_FOUND:'Item Not Found', MULTIPLE_MATCHES:'Multiple Matches', MAPPING_REQUIRED:'Mapping Required', ITEM_INACTIVE:'Item Inactive', UOM_MISMATCH:'UOM Mismatch', MASTER_DATA_CORRECTION_REQUIRED:'Master Data Correction Required', VERIFICATION_PENDING:'Verification Pending', VERIFICATION_UNAVAILABLE:'Verification Unavailable', PENDING_ITEM_MAPPING:'Pending Item Mapping', ALL_ITEMS_VERIFIED:'All Items Verified', ROUTING_PENDING:'Routing Pending', ROUTING_FAILED:'Routing Failed', ACTIVE:'Ready for Arrival', PENDING:'Pending', WITHDRAWN:'Withdrawn', ARRIVAL_PENDING:'Arrival Authorization Pending', ARRIVAL_AUTHORIZED:'Arrival Authorized', ARRIVED:'Arrived in Warehouse', RECEIVED:'Received in Warehouse', NOT_REQUIRED:'Not Required', DESTINATION_REQUIRED:'Arrival Location Required' };
  const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const text = value => value == null ? '' : String(value);
  const label = value => labels[text(value).toUpperCase()] || text(value).replaceAll('_',' ').replace(/\b\w/g,c=>c.toUpperCase());
  const quantity = value => { try { return BigInt(value || 0).toLocaleString('en-US'); } catch (_) { return text(value); } };
  const uid = () => crypto.randomUUID ? crypto.randomUUID() : Array.from(crypto.getRandomValues(new Uint8Array(16)), b=>b.toString(16).padStart(2,'0')).join('');
  const unitLabel = unit => typeof unit === 'object' && unit ? unit.display || unit.label || unit.name || unit.code || '' : text(unit);
  const destinationLabel = value => value === 'healthcare' ? 'Sierra Healthcare Warehouse' : value === 'life' ? 'Sierra Life Warehouse' : 'Not selected';
  const arrival = shipment => shipment?.arrival || shipment?.arrival_routing || {};
  const shipmentId = shipment => text(shipment?.id_exact ?? shipment?.id);
  const sourceId = item => text(item?.source_item_id ?? item?.item_id);
  const sourceUnit = item => item.source_uom || item.uom || item.unit || item.unit_of_measurement;
  const sourceCode = item => item.item_code || item.source_item_code || item.code || '';
  const sourceName = item => item.item_name || item.source_item_name || item.name || '';
  const urls = shipment => arrival(shipment).urls || {};
  const endpoint = (shipment, kind) => urls(shipment)[kind] || arrival(shipment)[kind + '_url'] || shipment?.['arrival_' + kind + '_url'];
  const routeVersion = shipment => text(arrival(shipment).routing_version ?? arrival(shipment).route_version ?? 0);
  function safeURL(value) { const url = new URL(value, location.href); if (url.origin !== location.origin) throw Error('The shipment action is not available in this workspace.'); return url.href; }
  async function request(url, values, method='POST') {
    if (!url) throw Error('This shipment action is not currently available. Refresh its details or retry verification.');
    const controller = new AbortController(); const timeout = setTimeout(()=>controller.abort(),30000);
    try {
      let address = safeURL(url);
      if (method === 'GET' && values) { const parsed = new URL(address); Object.entries(values).forEach(([key,value])=>parsed.searchParams.set(key,text(value))); address=parsed.href; }
      const response = await fetch(address,{method,credentials:'same-origin',cache:'no-store',erpSkipLoading:true,signal:controller.signal,headers:{Accept:'application/json',...(method==='GET'?{}:{'Content-Type':'application/json','X-CSRFToken':csrf})},...(method==='GET'?{}:{body:JSON.stringify(values || {})})});
      const data = await response.json().catch(()=>({}));
      if (!response.ok || data.ok === false) { const error = Error(data.message || `Shipment action failed (HTTP ${response.status}).`); error.data=data; error.status=response.status; throw error; }
      return data;
    } catch (error) { if (error.name === 'AbortError') throw Error('The destination did not acknowledge this operation in time. Its durable request can be retried without recreating records.'); throw error; }
    finally { clearTimeout(timeout); }
  }
  function showModal(modal, open) { modal.classList.toggle('open',open); modal.setAttribute('aria-hidden',String(!open)); document.body.classList.toggle('modal-open',Boolean(document.querySelector('.erp-modal.open'))); }
  function normalizeVerification(shipment, value) {
    const a=arrival(shipment), raw=value?.verification || value?.item_verification || value || a.verification || {};
    const items=Array.isArray(raw.items)?raw.items:Array.isArray(a.items)?a.items:[];
    const counts=raw.counts || a.counts || {};
    return { ...raw, items, status:raw.status || raw.readiness || a.status_label || a.readiness || a.verification_status || 'VERIFICATION_PENDING', total:counts.total ?? raw.total_items ?? items.length, matched:counts.matched ?? raw.matched_items ?? items.filter(item=>text(item.status).toUpperCase()==='MATCHED').length, can_map:raw.can_map ?? a.can_map ?? false, can_create:raw.can_create ?? a.can_create ?? false };
  }
  function updateShipment(data) {
    const shipment=data?.shipment;
    if (!shipment) return;
    document.dispatchEvent(new CustomEvent('apex:shipment-arrival-updated',{detail:{shipment}}));
  }
  function button(id, title, action, className='btn btn-secondary sa-small') { const b=document.createElement('button'); b.id=id; b.type='button'; b.className=className; b.textContent=title; b.onclick=action; return b; }
  function errorBox(host, message) { const box=host.querySelector('[data-sa-error]'); if (box) { box.textContent=message || ''; box.hidden=!message; } }

  function verificationView(host, initialShipment, {prefix, initial=null, onShipment=()=>{}, clearance=false}={}) {
    let shipment=initialShipment, current=normalizeVerification(shipment,initial), alive=true, inFlight=false, serial=0, editor=null;
    host.classList.add('shipment-arrival-0293');
    host.innerHTML=`<div class="sa-heading"><h3>Healthcare Item Master Verification</h3><button type="button" class="btn btn-secondary sa-small" id="${esc(prefix)}-retry">Retry Verification</button></div><div class="sa-counts" id="${esc(prefix)}-counts" aria-live="polite"></div><div class="sa-error" data-sa-error role="alert" hidden></div><div class="sa-table-scroll" data-sa-table hidden><table class="sa-verification" id="${esc(prefix)}-table"><thead><tr><th class="sa-code" scope="col">Item Code</th><th class="sa-item" scope="col">Item Name</th><th class="sa-qty" scope="col">Shipment Qty</th><th class="sa-state" scope="col">Verification</th><th class="sa-action" scope="col">Action</th></tr></thead><tbody></tbody></table></div><p class="sa-muted" data-sa-empty></p><div class="sa-warning" data-sa-warning></div><div data-sa-editor></div>`;
    const retry=host.querySelector('button'), counts=host.querySelector('[id$="-counts"]'), body=host.querySelector('tbody'), table=host.querySelector('[data-sa-table]'), empty=host.querySelector('[data-sa-empty]'), warning=host.querySelector('[data-sa-warning]'), editorHost=host.querySelector('[data-sa-editor]');
    host.insertBefore(warning,table);
    function accept(result) {
      if (result?.shipment || result?.arrival) { shipment=result.shipment || {...shipment,arrival:result.arrival}; updateShipment({shipment}); onShipment(shipment); }
      current=normalizeVerification(shipment,result?.verification || result?.arrival?.verification || (result?.items?result:null));
      render();
    }
    function render() {
      const matched=Number(current.matched || 0), total=Number(current.total || 0), unresolved=Math.max(0,total-matched);
      counts.innerHTML=`<span>Total Items<strong>${quantity(total)}</strong></span><span>Matched Items<strong>${quantity(matched)}</strong></span><span>Unresolved Items<strong>${quantity(unresolved)}</strong></span>`;
      table.hidden=!current.items.length; empty.hidden=!!current.items.length;
      empty.textContent=inFlight?'Verifying shipment items…':current.message || label(current.status) || 'Verification Pending';
      body.replaceChildren();
      current.items.forEach(item=>{
        const id=sourceId(item), state=text(item.status || 'VERIFICATION_PENDING').toUpperCase(), row=document.createElement('tr'); row.id=`${prefix}-item-${id}`; row.dataset.sourceItemId=id;
        row.innerHTML=`<td class="sa-code mono">${esc(sourceCode(item))}</td><td class="sa-item"><strong>${esc(sourceName(item))}</strong>${sourceUnit(item)?`<small class="cell-secondary">${esc(unitLabel(sourceUnit(item)))}</small>`:''}</td><td class="sa-qty">${quantity(item.quantity ?? item.shipment_qty ?? item.shipped_qty)}</td><td class="sa-state"><span class="sa-status" data-status="${esc(state)}">${esc(item.status_label || label(state))}</span>${item.message?`<small class="cell-secondary">${esc(item.message)}</small>`:''}${(item.destination_item_code || item.destination_code)?`<small class="cell-secondary mono">${esc(item.destination_item_code || item.destination_code)}</small>`:''}</td><td class="sa-action"><div class="sa-table-actions"></div></td>`;
        const actions=row.querySelector('.sa-table-actions');
        if (state!=='MATCHED' && id) {
          if (current.can_map) actions.append(button(`${prefix}-map-${id}`,'Map Existing Item',()=>openEditor(item,'map'),'btn btn-secondary'));
          if (current.can_create) actions.append(button(`${prefix}-create-${id}`,'Create & Link Item',()=>openEditor(item,'create'),'btn btn-secondary'));
          if (!actions.children.length) { const note=document.createElement('span');note.className='sa-muted';note.textContent='Pending authorized item mapping';actions.append(note); }
        } else if (state==='MATCHED') { const note=document.createElement('span');note.className='sa-muted';note.textContent='Verified';actions.append(note); }
        body.append(row);
      });
      const verified=total>0 && matched===total && !['VERIFICATION_UNAVAILABLE','VERIFICATION_PENDING'].includes(text(current.status).toUpperCase());
      warning.hidden=verified;
      warning.textContent=clearance ? `${unresolved?quantity(unresolved)+' shipment item'+(unresolved===1?' requires':'s require'):'Shipment items require'} Healthcare Item Master verification. Port clearance can be confirmed, but Warehouse Arrival Confirmation will remain unavailable until all items are resolved.` : 'Warehouse arrival cannot be confirmed because one or more shipment items are not correctly mapped to Sierra Healthcare Item Master. Resolve the listed items before continuing.';
      retry.disabled=inFlight;
    }
    async function verify() {
      if (!alive || inFlight) return;
      const ticket=++serial; inFlight=true; errorBox(host,''); retry.disabled=true; empty.textContent='Verifying shipment items…';
      try { const result=await request(endpoint(shipment,'verify'),{operation_id:uid(),expected_route_version:routeVersion(shipment),arrival_workspace:'healthcare'}); if (!alive || ticket!==serial) return; accept(result); }
      catch (error) { if (!alive || ticket!==serial) return; current={...current,status:'VERIFICATION_UNAVAILABLE'}; errorBox(host,error.message); }
      finally { if (alive && ticket===serial) { inFlight=false;render(); } }
    }
    async function lookup(kind,q) {
      const result=await request(endpoint(shipment,kind==='items'?'search':'options'),{q,...(kind==='items'?{}:{kind})},'GET');
      return {items:result.items || result.results || [],more:Boolean(result.more || result.has_more)};
    }
    function openEditor(item, mode) {
      if (!alive) return;
      const id=sourceId(item), p=`${prefix}-${mode}-${id}`, operation=uid();
      editor={item,mode,operation,selected:null,supplier:null,itemType:null,busy:false,sent:null,rejected:false};
      editorHost.className='sa-editor';
      editorHost.innerHTML=`<div class="sa-heading"><h3>${mode==='create'?'Create & Link Healthcare Item':'Map Existing Healthcare Item'}</h3><button type="button" class="btn btn-ghost sa-small" id="${p}-cancel">Cancel</button></div><p class="sa-muted">${esc(sourceCode(item))} — ${esc(sourceName(item))}</p><div class="sa-error" data-sa-error role="alert" hidden></div><form id="${p}-form"><div class="sa-form-grid">${mode==='create'?`<label class="sa-field"><span>Item Code *</span><input id="${p}-code" name="item_code" required maxlength="64" value="${esc(sourceCode(item))}"></label><label class="sa-field"><span>NUPCO Code *</span><input id="${p}-nupco" name="nupco_code" required inputmode="numeric" pattern="[0-9]+" maxlength="64" value="${esc(item.nupco_code || '')}"></label><label class="sa-field sa-field-wide"><span>Item Name *</span><input id="${p}-name" name="item_name" required maxlength="255" value="${esc(sourceName(item))}"></label><div class="sa-field" data-sa-supplier><label for="${p}-supplier">Healthcare Supplier *</label><div class="sa-search-row"><input id="${p}-supplier" type="search" autocomplete="off" placeholder="Search Healthcare Supplier"><button id="${p}-supplier-search" type="button" class="btn btn-secondary sa-small">Search</button></div><div class="sa-result-list" data-sa-supplier-results hidden></div><small class="sa-muted" data-sa-supplier-selected>Select the applicable Healthcare Supplier.</small></div><div class="sa-field" data-sa-type><label for="${p}-type">Healthcare Item Type *</label><div class="sa-search-row"><input id="${p}-type" type="search" autocomplete="off" placeholder="Search Healthcare Item Type"><button id="${p}-type-search" type="button" class="btn btn-secondary sa-small">Search</button></div><div class="sa-result-list" data-sa-type-results hidden></div><small class="sa-muted" data-sa-type-selected>Select the applicable Healthcare Item Type.</small></div>`:`<div class="sa-field sa-field-wide"><label for="${p}-search">Search Healthcare Item Master</label><div class="sa-search-row"><input id="${p}-search" type="search" autocomplete="off" placeholder="Item Code, Item Name or NUPCO Code"><button id="${p}-search-button" type="button" class="btn btn-secondary sa-small">Search</button></div><div class="sa-result-list" data-sa-results hidden></div><div class="sa-muted" data-sa-selected>No Healthcare item selected.</div></div>`}<label class="sa-field sa-field-wide"><span>Source Unit of Measurement</span><input id="${p}-unit" readonly value="${esc(unitLabel(sourceUnit(item)) || 'Not assigned — correct the source Item Master first')}"></label><label class="sa-field sa-field-wide"><span>Mapping / Creation Reason *</span><textarea id="${p}-reason" name="reason" required rows="2" maxlength="1000"></textarea></label></div><label class="sa-check"><input id="${p}-identity" type="checkbox" required><span>I confirm that this is the same product and that its classification and supplier are correct.</span></label><label class="sa-check"><input id="${p}-supplier-confirm" type="checkbox" required><span>I confirm that the selected Healthcare Supplier represents the shipment’s source supplier: <strong>${esc(item.source_supplier_name || item.supplier?.name || 'review the source shipment supplier')}</strong>.</span></label><label class="sa-check"><input id="${p}-uom" type="checkbox" required><span>I confirm that the Healthcare item uses the displayed Unit of Measurement. Quantities will not be converted.</span></label><div class="sa-actions"><button id="${p}-save" class="btn btn-primary sa-small" type="submit">${mode==='create'?'Create & Link Item':'Confirm Mapping'}</button></div></form>`;
      const active=editor, form=editorHost.querySelector('form'), save=editorHost.querySelector('[id$="-save"]');
      editorHost.querySelector('[id$="-cancel"]').onclick=()=>{if(active.busy)return;editor=null;editorHost.replaceChildren();editorHost.className='';};
      async function runLookup(kind,input,results,selected) {
        if (active.busy || editor!==active) return;
        errorBox(editorHost,'');results.hidden=false;results.replaceChildren(window.ApexModuleLoading?.localCard(kind==='suppliers' ? 'Suppliers' : kind==='items' ? 'Items' : 'Item Types',true) || 'Searching…');
        try {
          const query=input.value.trim(),data=await lookup(kind,query); if (!alive || editor!==active || input.value.trim()!==query) return;
          results.replaceChildren();
          data.items.forEach(choice=>{
            const choiceId=text(choice.id), option=button(`${p}-${kind}-option-${choiceId}`,'',()=>{
              if(kind==='items')active.selected=choice;else if(kind==='suppliers')active.supplier=choice;else active.itemType=choice;
              const title=choice.text || [choice.code || choice.item_code,choice.name || choice.item_name].filter(Boolean).join(' — '); input.value=title; selected.textContent='Selected: '+title; results.hidden=true;
            },'sa-result');
            const title=choice.text || [choice.code || choice.item_code,choice.name || choice.item_name].filter(Boolean).join(' — ');
            option.innerHTML=`<strong>${esc(title)}</strong>${kind==='items'?`<small class="sa-muted">${esc([choice.nupco_code&&'NUPCO '+choice.nupco_code,choice.supplier_name,choice.item_type,unitLabel(choice.unit)].filter(Boolean).join(' · '))}</small>`:''}`;
            results.append(option);
          });
          if(!data.items.length)results.textContent='No matching active records. Refine the search or resolve the required Healthcare master data.';
          if(data.more){const note=document.createElement('small');note.className='sa-muted';note.textContent='More results are available. Refine the search.';results.append(note);}
        } catch(error){if(editor===active){results.hidden=true;errorBox(editorHost,error.message);}}
      }
      function connectLookup(kind,selector,buttonSelector,resultsSelector,selectedSelector) {
        const input=editorHost.querySelector(selector), results=editorHost.querySelector(resultsSelector), selected=editorHost.querySelector(selectedSelector), action=editorHost.querySelector(buttonSelector);
        const search=async()=>{if(action.disabled)return;action.disabled=true;try{await runLookup(kind,input,results,selected);}finally{action.disabled=false;}};
        action.onclick=search;
        input.addEventListener('keydown',event=>{if(event.key==='Enter'){event.preventDefault();void search();}});
        input.addEventListener('input',()=>{if(kind==='items')active.selected=null;else if(kind==='suppliers')active.supplier=null;else active.itemType=null;selected.textContent='Select a result to confirm its permanent identity.';results.hidden=true;});
      }
      if(mode==='map')connectLookup('items','[id$="-search"]','[id$="-search-button"]','[data-sa-results]','[data-sa-selected]');
      else {connectLookup('suppliers','[id$="-supplier"]','[id$="-supplier-search"]','[data-sa-supplier-results]','[data-sa-supplier-selected]');connectLookup('item_types','[id$="-type"]','[id$="-type-search"]','[data-sa-type-results]','[data-sa-type-selected]');}
      form.onsubmit=async event=>{
        event.preventDefault(); if (active.busy || editor!==active || !form.reportValidity())return;
        errorBox(editorHost,'');
        if(mode==='map'&&!active.selected)return errorBox(editorHost,'Select the correct Healthcare item from the search results.');
        if(mode==='create'&&(!active.supplier||!active.itemType))return errorBox(editorHost,'Select a Healthcare Supplier and Item Type from the search results.');
        const values={operation_id:active.operation,expected_route_version:routeVersion(shipment),arrival_workspace:'healthcare',source_item_id:id,reason:form.elements.reason.value.trim(),confirm_identity:true,confirm_uom:true,confirm_supplier:true};
        if(item.mapping_version!=null)values.expected_mapping_version=text(item.mapping_version);
        if(mode==='map')values.destination_item_id=text(active.selected.id);
        else values.item_values={item_code:form.elements.item_code.value.trim(),item_name:form.elements.item_name.value.trim(),nupco_code:form.elements.nupco_code.value.trim(),supplier_id:text(active.supplier.id),item_type_id:text(active.itemType.id)};
        const fingerprint=JSON.stringify({...values,operation_id:undefined});
        if(active.sent && active.sent!==fingerprint){
          if(!active.rejected)return errorBox(editorHost,'The previous operation is still pending. Retry its unchanged values or refresh verification before making a different change.');
          active.operation=uid();values.operation_id=active.operation;
        }
        active.sent=fingerprint;active.rejected=false;active.busy=true;save.disabled=true;
        try {
          const result=await request(endpoint(shipment,mode),values);if(!alive)return;accept(result);
          const resolved=current.items.find(row=>sourceId(row)===id);
          if(text(resolved?.status).toUpperCase()==='MATCHED'){editor=null;editorHost.replaceChildren();editorHost.className='';}
          else errorBox(editorHost,result.message || 'The request is queued. Retry verification after the destination acknowledges it.');
        } catch(error){active.rejected=Boolean(error.status>=400 && error.status<500 && !error.data?.pending);if(alive){if(error.data?.arrival)accept(error.data);errorBox(editorHost,error.message);}}
        finally{active.busy=false;save.disabled=false;}
      };
      editorHost.scrollIntoView({block:'nearest',behavior:'smooth'});
      editorHost.querySelector('input:not([readonly])')?.focus({preventScroll:true});
    }
    retry.onclick=verify;render();
    return {verify,accept,get shipment(){return shipment;},get verification(){return current;},destroy(){alive=false;serial++;editor=null;},focus(){host.scrollIntoView({block:'nearest',behavior:'smooth'});retry.focus({preventScroll:true});}};
  }

  function mountClearance(modal, shipment) {
    modal.querySelector('#shipmentClearanceArrival0293')?.remove(); modal.classList.toggle('sa-clearance',Boolean(shipment));
    if(!shipment)return null;
    const id=shipmentId(shipment), host=document.createElement('section');host.id='shipmentClearanceArrival0293';host.className='shipment-arrival-0293';
    host.innerHTML=`<div class="sa-panel"><div class="sa-heading"><h3>Arrival Location *</h3></div><div class="sa-options" role="radiogroup" aria-label="Arrival Location"><label class="sa-option"><input id="sa-clearance-${id}-life" type="radio" name="shipmentArrivalWorkspace0293" value="life"><span>Sierra Life Warehouse</span></label><label class="sa-option"><input id="sa-clearance-${id}-healthcare" type="radio" name="shipmentArrivalWorkspace0293" value="healthcare"><span>Sierra Healthcare Warehouse</span></label></div><p class="sa-muted">Port clearance records the shipment event. Warehouse arrival and physical receiving are confirmed separately.</p><div data-sa-clearance-verification hidden></div></div>`;
    const inner=modal.querySelector('.status-confirm-inner') || modal.querySelector('.erp-modal-body');inner.append(host);
    const verificationHost=host.querySelector('[data-sa-clearance-verification]');let controller=null, selected='', activeShipment=shipment;
    const resolve=document.createElement('button');resolve.id=`sa-clearance-${id}-resolve`;resolve.type='button';resolve.className='btn btn-secondary';resolve.textContent='Resolve Items';resolve.hidden=true;
    modal.querySelector('.modal-footer-actions')?.prepend(resolve);resolve.onclick=()=>controller?.focus();
    const submit=modal.querySelector('#statusConfirmSubmit');if(submit)submit.textContent='Confirm Cleared from Port';
    host.querySelectorAll('input[type=radio]').forEach(radio=>radio.onchange=()=>{
      selected=radio.value;const error=modal.querySelector('#statusConfirmError');if(error){error.hidden=true;error.textContent='';}verificationHost.hidden=selected!=='healthcare';resolve.hidden=selected!=='healthcare';
      if(selected==='healthcare'&&!controller){controller=verificationView(verificationHost,activeShipment,{prefix:`sa-clearance-${id}`,clearance:true,onShipment:value=>{activeShipment=value;}});void controller.verify();}
    });
    return {value(){if(!selected)throw Error('Select Arrival Location: Sierra Life Warehouse or Sierra Healthcare Warehouse.');return {arrival_workspace:selected,expected_route_version:routeVersion(activeShipment)};},destroy(){controller?.destroy();resolve.remove();}};
  }
  function modalShell(id,title) {
    document.getElementById(id)?.remove();const modal=document.createElement('div');modal.id=id;modal.className='erp-modal sa-modal shipment-arrival-0293';modal.setAttribute('role','dialog');modal.setAttribute('aria-modal','true');modal.setAttribute('aria-labelledby',id+'-title');
    modal.innerHTML=`<div class="erp-modal-backdrop" data-sa-close></div><div class="erp-modal-card"><header class="erp-modal-header"><div><p class="eyebrow">Shipment Arrival</p><h2 id="${id}-title">${esc(title)}</h2></div><button type="button" class="modal-close-button" id="${id}-close" data-sa-close aria-label="Close">×</button></header><div class="erp-modal-body"></div><footer class="erp-modal-footer"><div class="sa-actions"><button type="button" class="btn btn-ghost" id="${id}-cancel" data-sa-close>Close</button></div></footer></div>`;document.body.append(modal);return modal;
  }
  function openResolve(shipment) {
    const id=shipmentId(shipment), modal=modalShell('shipmentResolveArrival0293','Resolve Healthcare Item Mapping'), body=modal.querySelector('.erp-modal-body');
    const controller=verificationView(body,shipment,{prefix:`sa-resolve-${id}`});
    modal.querySelectorAll('[data-sa-close]').forEach(b=>b.onclick=()=>{controller.destroy();showModal(modal,false);modal.remove();});showModal(modal,true);
    if(!controller.verification.items.length)void controller.verify();
  }
  function openChange(shipment) {
    const a=arrival(shipment), id=shipmentId(shipment), modal=modalShell('shipmentChangeArrival0293','Change Arrival Location'), body=modal.querySelector('.erp-modal-body'), operation=uid();let activeShipment=shipment, controller=null, selected='', busy=false;
    body.innerHTML=`<div class="sa-error" data-sa-error role="alert" hidden></div><div class="sa-facts"><div class="sa-fact"><span>Shipment</span><strong class="mono">${esc(shipment.shipment_ref)}</strong></div><div class="sa-fact"><span>Current Arrival Location</span><strong>${esc(a.destination_label || destinationLabel(a.arrival_workspace || a.destination))}</strong></div></div><div class="sa-panel"><div class="sa-heading"><h3>New Arrival Location *</h3></div><div class="sa-options" role="radiogroup" aria-label="New Arrival Location"><label class="sa-option"><input id="sa-change-${id}-life" type="radio" name="shipmentChangeWorkspace0293" value="life"><span>Sierra Life Warehouse</span></label><label class="sa-option"><input id="sa-change-${id}-healthcare" type="radio" name="shipmentChangeWorkspace0293" value="healthcare"><span>Sierra Healthcare Warehouse</span></label></div></div><label class="sa-field"><span>Change Reason *</span><textarea id="sa-change-${id}-reason" maxlength="1000" rows="2" required></textarea></label><div data-sa-change-verification hidden></div>`;
    const verifyHost=body.querySelector('[data-sa-change-verification]'),reason=body.querySelector('textarea');
    body.querySelectorAll('input[type=radio]').forEach(radio=>radio.onchange=()=>{selected=radio.value;verifyHost.hidden=selected!=='healthcare';if(selected==='healthcare'&&!controller){controller=verificationView(verifyHost,activeShipment,{prefix:`sa-change-${id}`,clearance:true,onShipment:value=>{activeShipment=value;}});void controller.verify();}});
    const save=button(`sa-change-${id}-save`,'Save Changes',async()=>{
      if(busy)return;errorBox(body,'');
      if(!selected)return errorBox(body,'Select a new Arrival Location.');
      if(selected===(a.arrival_workspace || a.destination))return errorBox(body,'Choose a different Arrival Location.');
      if(!reason.value.trim())return errorBox(body,'A change reason is required.');
      busy=true;save.disabled=true;
      try{const result=await request(endpoint(activeShipment,'change'),{arrival_workspace:selected,expected_route_version:routeVersion(shipment),reason:reason.value.trim(),operation_id:operation});updateShipment(result.shipment?result:{shipment:{...activeShipment,arrival:result.arrival || arrival(activeShipment)}});controller?.destroy();showModal(modal,false);modal.remove();window.erpPhase4?.toast(result.message || 'Arrival Location updated.');}
      catch(error){errorBox(body,error.message);}finally{busy=false;save.disabled=false;}
    },'btn btn-primary');modal.querySelector('.sa-actions').append(save);
    modal.querySelectorAll('[data-sa-close]').forEach(b=>b.onclick=()=>{if(busy)return;controller?.destroy();showModal(modal,false);modal.remove();});showModal(modal,true);
  }
  function mountDetails(host, shipment, prefix) {
    const a=arrival(shipment);if(!a || !Object.keys(a).length){host.hidden=true;return;}
    host.classList.add('shipment-arrival-0293');host.hidden=false;
    const id=shipmentId(shipment), destination=a.arrival_workspace || a.destination, verification=normalizeVerification(shipment), locked=Boolean(a.locked || a.arrival_locked), matched=Number(verification.matched||0),total=Number(verification.total||0), readiness=a.readiness_label || a.status_label || label(a.readiness || verification.status);
    host.innerHTML=`<section class="sa-panel" id="${prefix}-${id}-summary"><div class="sa-heading"><h3>Warehouse Arrival</h3><div class="sa-actions" data-sa-summary-actions></div></div><div class="sa-facts"><div class="sa-fact"><span>Arrival Location</span><strong>${esc(a.destination_label || destinationLabel(destination))}</strong>${locked?'<span class="sa-muted">Locked</span>':''}</div><div class="sa-fact"><span>Arrival Status</span><strong>${esc(a.arrival_status_label || (shipment.actual_warehouse_arrival_date?'Arrival confirmed':locked?'Arrival Authorization Pending':'Awaiting Warehouse Arrival'))}</strong></div>${destination==='healthcare'?`<div class="sa-fact"><span>Item Verification</span><strong>${total?quantity(matched)+' of '+quantity(total)+' items matched':esc(label(verification.status))}</strong></div><div class="sa-fact"><span>Receiving Readiness</span><strong>${esc(readiness)}</strong></div>`:''}${a.sync_status || a.routing_status || a.routing_status_label?`<div class="sa-fact"><span>Routing</span><strong>${esc(a.routing_status_label || label(a.sync_status || a.routing_status))}</strong></div>`:''}${a.destination_receipt_refs?.length?`<div class="sa-fact"><span>Destination Receipts</span><strong>${esc(a.destination_receipt_refs.join(' · '))}</strong></div>`:''}</div></section>`;
    if(a.progress){
      const progress=document.createElement('div');progress.className='sa-counts';progress.id=prefix+'-'+id+'-progress';
      for(const [key,title] of [['accounted_qty','Accounted'],['good_qty','Good Received'],['damage_qty','Damaged'],['missing_qty','Missing']]){const cell=document.createElement('span'),value=document.createElement('strong');cell.textContent=title;value.textContent=quantity(a.progress[key]);cell.append(value);progress.append(cell);}
      host.querySelector('.sa-panel').append(progress);
      if(a.progress.receipt_references?.length){const receipts=document.createElement('details');receipts.id=prefix+'-'+id+'-receipts';const title=document.createElement('summary');title.textContent='Healthcare Warehouse Receipts';receipts.append(title);const references=document.createElement('p');references.className='sa-muted mono';references.textContent=a.progress.receipt_references.join(' · ');receipts.append(references);host.querySelector('.sa-panel').append(receipts);}
    }
    if(a.error){const message=document.createElement('p');message.className='sa-warning';message.textContent=a.error;host.querySelector('.sa-panel').append(message);}
    const physicallyArrived=Boolean(shipment.actual_warehouse_arrival_date || ['ARRIVED_AT_WAREHOUSE','RECEIVED_IN_WAREHOUSE'].includes(shipment.status));
    const actions=host.querySelector('[data-sa-summary-actions]');
    if(a.can_change&&!locked)actions.append(button(`${prefix}-${id}-change`,'Change',()=>openChange(shipment)));
    if(destination==='healthcare'&&!physicallyArrived)actions.append(button(`${prefix}-${id}-resolve`,matched===total&&total?'View Item Verification':'Resolve Item Mapping',()=>openResolve(shipment)));
    if(a.can_retry){const retry=button(`${prefix}-${id}-retry`,'Retry Synchronization',async()=>{retry.disabled=true;try{const result=await request(endpoint(shipment,'retry'),{operation_id:uid(),expected_route_version:routeVersion(shipment)});updateShipment(result.shipment?result:{shipment:{...shipment,arrival:result.arrival || a}});window.erpPhase4?.toast(result.message || 'Synchronization retry requested.');}catch(error){window.erpPhase4?.toast(error.message);}finally{retry.disabled=false;}});actions.append(retry);}
  }
  function mountPreview(host, shipment) { let section=host.querySelector('[data-arrival-preview]');if(!section){section=document.createElement('div');section.dataset.arrivalPreview='';host.prepend(section);}mountDetails(section,shipment,'sa-preview'); }
  document.addEventListener('apex:shipment-details',event=>{const host=document.getElementById('shipmentArrivalDetails0293');if(host)mountDetails(host,event.detail,'sa-details');});
  window.ApexShipmentArrival=Object.freeze({mountClearance,mountPreview,mountDetails,openResolve,openChange});
})();

// Shared live quantity counter used across warehouse/procurement/stock workflows.
// It is presentation-only: backend PostgreSQL validation remains authoritative.
(() => {
  const toBigInt = (value) => {
    try {
      if (typeof value === 'bigint') return value;
      if (typeof value === 'number') return BigInt(Math.trunc(Number.isFinite(value) ? value : 0));
      const raw = String(value ?? '0').replace(/,/g, '').trim();
      return /^-?\d+$/.test(raw) ? BigInt(raw) : 0n;
    } catch (_) { return 0n; }
  };
  const format = (value) => new Intl.NumberFormat('en-US', { maximumFractionDigits: 0 }).format(toBigInt(value));
  const paint = ({ remaining, counter, container = null, inputs = [], message = null, overageLabel = 'Entered quantity exceeds permitted quantity by' } = {}) => {
    const amount = toBigInt(remaining);
    const host = container || counter?.parentElement || null;
    if (counter) {
      counter.textContent = format(amount);
      counter.classList.toggle('qty-counter-negative', amount < 0n);
      counter.classList.toggle('qty-counter-zero', amount === 0n);
      counter.classList.toggle('qty-counter-positive', amount > 0n);
    }
    if (host) {
      host.classList.toggle('qty-counter-overage', amount < 0n);
      host.classList.toggle('qty-counter-complete', amount === 0n);
    }
    (Array.isArray(inputs) ? inputs : [inputs]).filter(Boolean).forEach((input) => input.classList.toggle('qty-input-overage', amount < 0n));
    if (message) {
      message.hidden = amount >= 0n;
      message.textContent = amount < 0n ? `${overageLabel} ${format(-amount)}.` : '';
    }
    return amount >= 0n;
  };
  window.erpQuantityCounter = Object.freeze({ toBigInt, format, paint });
})();

(() => {
  const sidebar = document.getElementById('sidebar');
  const toggle = document.getElementById('sidebarToggle');
  const sidebarNav = sidebar?.querySelector('.nav-list');
  if (sidebar && toggle) {
    const scrollKey = `company-erp-sidebar-scroll-${document.body.dataset.sidebarUser || 'anonymous'}`;
    if (sidebarNav) {
      try { sidebarNav.scrollTop = Number(window.ApexWorkspaceStorage.session.getItem(scrollKey)) || 0; } catch (_) {}
      const saveScroll = () => { try { window.ApexWorkspaceStorage.session.setItem(scrollKey, String(sidebarNav.scrollTop)); } catch (_) {} };
      sidebarNav.addEventListener('scroll', saveScroll, {passive:true});
      window.addEventListener('pagehide', saveScroll);
    }
  }

  const modal = document.getElementById('itemDetailsModal');
  if (!modal) return;

  const form = document.getElementById('itemModalForm');
  const loading = document.getElementById('itemModalLoading');
  const errorBox = document.getElementById('itemModalError');
  const editControls = document.getElementById('itemEditControls');
  const enableEdit = document.getElementById('enableItemEdit');
  const editBadge = document.getElementById('editModeBadge');
  const activeEditControl = document.getElementById('activeEditControl');
  const saveButton = document.getElementById('saveItemChanges');
  const cancelButton = document.getElementById('cancelItemEdit');
  const saveState = document.getElementById('modalSaveState');
  const statusBadge = document.getElementById('modalStatusBadge');
  const editReasonSection = document.getElementById('itemEditReasonSection');
  const editReason = document.getElementById('modalItemEditReason');
  const dangerZone = document.getElementById('itemDangerZone');
  const removeButton = document.getElementById('removeItemButton');
  const removalConfirm = document.getElementById('itemRemovalConfirm');
  const removalReason = document.getElementById('itemRemovalReason');
  const removalPassword = document.getElementById('itemRemovalPassword');
  const confirmRemove = document.getElementById('confirmRemoveItem');
  const cancelRemove = document.getElementById('cancelRemoveItem');
  const itemTypeSelect = document.getElementById('modalItemType');
  const itemTypeSearch = document.getElementById('modalItemTypeSearch');
  const itemTypeSearchButton = document.getElementById('modalItemTypeSearchButton');
  const itemTypeStatus = document.getElementById('modalItemTypeStatus');
  const itemTypeSearchTools = document.getElementById('modalItemTypeSearchTools');
  const itemTypeLookupUrl = document.getElementById('itemListPanel')?.dataset.itemTypeLookupUrl;
  let itemTypeController = null, itemTypesLoadedFor = null;

  const supplierIdInput = document.getElementById('modalSupplierId');
  const orderUnit = document.getElementById('modalFactoryOrderUom');
  function showOrderUnit(visible) {
    if (!orderUnit) return;
    const field = orderUnit.closest('label');
    field.hidden = !visible;
    field.style.display = visible ? '' : 'none';
    orderUnit.disabled = !visible || !enableEdit?.checked;
  }
  const supplierSearch = document.getElementById('modalSupplierSearch');
  const supplierSearchButton = document.getElementById('modalSupplierSearchButton');
  const supplierResults = document.getElementById('modalSupplierResults');
  const supplierLookupUrl = document.getElementById('itemListPanel')?.dataset.supplierLookupUrl || '/items/lookup/suppliers';
  const activeInput = document.getElementById('modalIsActive');
  const productImage = document.getElementById('modalProductImage');
  const productImagePlaceholder = document.getElementById('modalProductImagePlaceholder');
  const productImageEditTools = document.getElementById('modalProductImageEditTools');
  const productImageInput = document.getElementById('modalProductImageInput');
  const removeProductImage = document.getElementById('modalRemoveProductImage');
  const csrfToken = document.querySelector('meta[name="csrf-token"]')?.content || '';
  const editableInputs = form ? Array.from(form.querySelectorAll('input[name="item_code"], input[name="nupco_code"], input[name="item_name"],input[data-item-detail]')) : [];

  let currentItemId = null, currentDetailsUrl = null, currentUpdateUrl = null, currentRemoveUrl = null;
  let originalItem = null, detailsController = null, saveController = null, removeController = null, supplierController = null;
  let productImageObjectUrl = null, dirty = false, selectedSupplierName = '';
  const byId = (id) => document.getElementById(id);
  const cloneItem = (item) => ({ ...item });
  const escapeHtml = (v) => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));

  function showError(message) { if (errorBox) { errorBox.textContent = message || 'Something went wrong.'; errorBox.hidden = false; } }
  function clearMessages() { if (errorBox) { errorBox.hidden = true; errorBox.textContent = ''; } if (saveState) { saveState.textContent = ''; saveState.className = 'modal-save-state'; } }
  function setStatus(active) { if (statusBadge) { statusBadge.textContent = active ? 'Active' : 'Inactive'; statusBadge.classList.toggle('active', active); statusBadge.classList.toggle('inactive', !active); } if (activeInput) activeInput.checked = Boolean(active); }
  function setText(id, value) { const el=byId(id); if(el) el.textContent=value || '—'; }
  function hideSupplierResults(){ if(supplierResults){ supplierResults.hidden=true; supplierResults.innerHTML=''; } }
  function fillSupplier(item){
    if(supplierIdInput) supplierIdInput.value = item.supplier_id ? String(item.supplier_id) : '';
    if(supplierSearch) supplierSearch.value = item.supplier_name || '';
    selectedSupplierName = item.supplier_name || '';
    if (orderUnit) orderUnit.value = item.factory_order_uom || 'H87';
    showOrderUnit(item.catalog_product);
    setText('modalSupplierEmail', item.supplier_email);
    setText('modalSupplierRep', item.supplier_rep_name);
    setText('modalSupplierContact', item.supplier_contact_number);
    setText('modalSupplierAddress', item.supplier_address);
    hideSupplierResults();
  }
  function clearProductImageObjectUrl(){ if(productImageObjectUrl) URL.revokeObjectURL(productImageObjectUrl); productImageObjectUrl=null; }
  function paintProductImage(url, placeholderText='No Product Image'){ if(!productImage||!productImagePlaceholder)return; if(url){productImage.src=url;productImage.hidden=false;productImagePlaceholder.hidden=true;}else{productImage.removeAttribute('src');productImage.hidden=true;productImagePlaceholder.hidden=false;productImagePlaceholder.textContent=placeholderText;} }
  function resetProductImageEditor(item=originalItem){ clearProductImageObjectUrl(); if(productImageInput)productImageInput.value=''; if(removeProductImage)removeProductImage.checked=false; paintProductImage(item?.product_image_url||null); }
  productImage?.addEventListener('error',()=>{if(!productImageObjectUrl)paintProductImage(null,'Product Image unavailable');});

  function ensureItemTypeOption(item){
    if(!itemTypeSelect || !item?.item_type_id) return;
    const value=String(item.item_type_id);
    if(!Array.from(itemTypeSelect.options).some(o=>o.value===value)){
      const opt=document.createElement('option'); opt.value=value; opt.textContent=`${item.item_type || ''} — ${item.item_type_name || item.item_type || 'Inactive'}`; opt.dataset.inactive='true'; itemTypeSelect.append(opt);
    }
  }
  const flavours = byId('itemFlavourRows'), addFlavour = byId('itemAddFlavour');
  let flavourSequence = 0;
  function appendFlavour(row = {}) {
    const block=document.createElement('div');
    const id='itemFlavour-'+(row.id || 'draft-'+(++flavourSequence));
    block.id=id;
    block.dataset.flavour=row.id || '';
    block.className='detail-grid';
    block.innerHTML='<label class="detail-field"><span>Flavour Name</span><input type="text" required maxlength="150" data-name></label>'+
        '<label class="detail-field"><span>Flavour Code</span><input type="text" required maxlength="100" data-code></label>'+
        '<label class="detail-field"><span>Status</span><select><option value="active">Active</option><option value="inactive">Inactive</option></select></label>';
    const name=block.querySelector('[data-name]'), code=block.querySelector('[data-code]'), state=block.querySelector('select');
    name.id=id+'-name'; code.id=id+'-code'; state.id=id+'-active';
    name.value=row.name||''; code.value=row.code||''; state.value=row.is_active===false?'inactive':'active';
    if(!row.id){
      const remove=document.createElement('button');
      remove.id=id+'-remove';remove.type='button';remove.className='btn btn-ghost';remove.textContent='Remove row';
      remove.onclick=()=>{block.remove();dirty=true;reasonVisibility()};
      block.appendChild(remove);
    }
    flavours.appendChild(block);
    if(!row.id)name.focus();
  }
  function readFlavours(){
    return [...(flavours?.children || [])].map(el=>({id:el.dataset.flavour,
      name:el.querySelector('[data-name]').value.trim(),code:el.querySelector('[data-code]').value.trim(),
      is_active:el.querySelector('select').value==='active'}));
  }
  function flavoursChanged(){
    const saved=originalItem?.flavours||[], draft=readFlavours();
    return draft.length!==saved.length || draft.some((row,index)=>Object.keys(row).some(k=>row[k]!==saved[index][k]));
  }
  flavours?.addEventListener('input',()=>dirty=true);
  flavours?.addEventListener('change',()=>dirty=true);
  addFlavour?.addEventListener('click',()=>{if(enableEdit?.checked){appendFlavour();dirty=true;reasonVisibility()}});
  function fillItem(item){
    if(flavours){flavours.replaceChildren();(item.flavours||[]).forEach(appendFlavour);}
    byId('modalItemRef').textContent=item.item_ref||'—'; byId('modalItemCode').value=item.item_code||''; byId('modalNupcoCode').value=item.nupco_code||''; byId('modalItemName').value=item.item_name||'';
    form.querySelectorAll('[data-item-detail]').forEach(node=>node.value=item[node.name]??'');
    const docs=byId('itemProductDocuments');
    if(docs&&window.ApexEvidence){
      docs.replaceChildren();
      window.ApexEvidence.saved(docs,'products',String(item.id));
    }
    byId('stockUnit')?.restore?.(item); ensureItemTypeOption(item); if(itemTypeSelect)itemTypeSelect.value=String(item.item_type_id||''); fillSupplier(item);
    setText('modalCreated',item.created_at); setText('modalUpdated',item.updated_at); setStatus(Boolean(item.is_active));
    if(dangerZone)dangerZone.hidden=!(item.can_remove&&item.is_active); const removeChoice=removeProductImage?.closest('label'); if(removeChoice)removeChoice.hidden=!item.has_product_image; resetProductImageEditor(item); dirty=false;
  }
  function hideRemovalConfirm(){if(removalConfirm)removalConfirm.hidden=true;if(removalReason)removalReason.value='';if(removalPassword)removalPassword.value='';}
  function setEditMode(enabled){
    const editing=Boolean(originalItem?.can_edit&&enabled); if(enableEdit)enableEdit.checked=editing;
    if(flavours){
      byId('itemFlavours').hidden=!editing&&!flavours.children.length;
      if(addFlavour)addFlavour.hidden=!editing;
      flavours.querySelectorAll('input,select,button').forEach(el=>{el.disabled=!editing;el.classList.toggle('is-editable',editing)});
    }
    editableInputs.forEach(input=>{input.readOnly=!editing;input.classList.toggle('is-editable',editing);});
    if(itemTypeSelect){itemTypeSelect.disabled=!editing;itemTypeSelect.classList.toggle('is-editable',editing);}
    if(byId('stockUnit'))byId('stockUnit').disabled=!editing;
    if(orderUnit)orderUnit.disabled=!editing||orderUnit.closest("label").hidden;
    if(itemTypeSearchTools)itemTypeSearchTools.hidden=!editing;
    if(editing && itemTypesLoadedFor !== currentItemId && itemTypeStatus)itemTypeStatus.textContent='Search';
    if(!editing){itemTypeController?.abort();itemTypeController=null;if(itemTypeSearchButton)itemTypeSearchButton.disabled=false;}
    if(supplierSearch){supplierSearch.readOnly=!editing;supplierSearch.classList.toggle('is-editable',editing);} if(supplierSearchButton)supplierSearchButton.hidden=!editing;
    if(activeEditControl)activeEditControl.hidden=!editing;if(editBadge)editBadge.hidden=!editing;if(saveButton)saveButton.hidden=!editing;if(cancelButton)cancelButton.hidden=!editing;if(editReasonSection)editReasonSection.hidden=!editing;
    if(editReason&&!editing)editReason.value='';if(productImageEditTools)productImageEditTools.hidden=!editing;if(productImageInput)productImageInput.disabled=!editing;if(removeProductImage)removeProductImage.disabled=!editing;
    if(!editing){resetProductImageEditor(originalItem);hideSupplierResults();} if(dangerZone)dangerZone.hidden=editing||!(originalItem?.can_remove&&originalItem?.is_active);if(editing)hideRemovalConfirm();if(form)form.classList.toggle('editing',editing);
  }
  function openShell(){clearMessages();hideRemovalConfirm();modal.classList.add('open');modal.setAttribute('aria-hidden','false');document.body.classList.add('modal-open');if(form)form.hidden=true;if(loading)loading.hidden=false;if(editControls)editControls.hidden=true;if(dangerZone)dangerZone.hidden=true;setEditMode(false);dirty=false;}
  function forceClose(){
    itemTypeController?.abort();itemTypeController=null;itemTypesLoadedFor=null;if(itemTypeSearch)itemTypeSearch.value='';if(itemTypeStatus)itemTypeStatus.textContent='';if(itemTypeSearchButton)itemTypeSearchButton.disabled=false;
    detailsController?.abort();saveController?.abort();removeController?.abort();supplierController?.abort();detailsController=null;saveController=null;removeController=null;supplierController=null;
    modal.classList.remove('open');modal.setAttribute('aria-hidden','true');document.body.classList.remove('modal-open');if(loading)loading.hidden=true;if(form)form.hidden=true;if(editControls)editControls.hidden=true;if(dangerZone)dangerZone.hidden=true;
    setEditMode(false);hideRemovalConfirm();hideSupplierResults();clearMessages();clearProductImageObjectUrl();currentItemId=null;currentDetailsUrl=null;currentUpdateUrl=null;currentRemoveUrl=null;originalItem=null;dirty=false;
  }
  async function requestClose(){
    if(dirty && enableEdit?.checked && window.erpConfirm){const ok=await window.erpConfirm({title:'Discard Item Changes?',message:'Unsaved Item changes will be discarded.',confirmText:'Discard Changes',cancelText:'Keep Editing',danger:true});if(!ok)return;}
    forceClose();
  }
  async function searchSuppliers(){
    if(!enableEdit?.checked||!supplierSearch||!supplierResults)return;const q=supplierSearch.value.trim();if(!q){hideSupplierResults();return showError('Enter a Supplier name to search.');}
    clearMessages();supplierController?.abort();supplierController=new AbortController();const controller=supplierController;
    if(supplierSearchButton){supplierSearchButton.disabled=true;supplierSearchButton.textContent='Searching…';}
    try{const r=await fetch(`${supplierLookupUrl}?q=${encodeURIComponent(q)}`,{credentials:'same-origin',cache:'no-store',headers:{Accept:'application/json'},signal:controller.signal});const data=await r.json().catch(()=>({}));if(!r.ok)throw new Error(data.message||'Unable to search Suppliers.');supplierResults.innerHTML='';const rows=data.results||[];
      if(!rows.length)supplierResults.innerHTML='<div class="lookup-empty">No matching active Suppliers</div>';else rows.forEach(row=>{const b=document.createElement('button');b.type='button';b.className='lookup-option supplier-option-card';b.innerHTML=`<span><strong>${escapeHtml(row.supplier_name)}</strong><small>${escapeHtml(row.supplier_email||'')}${row.rep_name?' · '+escapeHtml(row.rep_name):''}</small></span><span>Select</span>`;b.addEventListener('click',()=>{if(supplierIdInput)supplierIdInput.value=String(row.supplier_id);supplierSearch.value=row.supplier_name||'';selectedSupplierName=supplierSearch.value;showOrderUnit(row.catalog_product);setText('modalSupplierEmail',row.supplier_email);setText('modalSupplierRep',row.rep_name);setText('modalSupplierContact',row.contact_number);setText('modalSupplierAddress',row.address);dirty=true;hideSupplierResults();});supplierResults.append(b);});supplierResults.hidden=false;
    }catch(e){if(e?.name!=='AbortError')showError(e.message||'Unable to search Suppliers.');}finally{if(supplierController===controller)supplierController=null;if(supplierSearchButton){supplierSearchButton.disabled=false;supplierSearchButton.textContent='Search';}}
  }
  async function searchItemTypes(){
    if(!enableEdit?.checked || !itemTypeLookupUrl || !itemTypeSelect)return;
    itemTypeController?.abort();const controller=new AbortController();itemTypeController=controller;
    const itemId=currentItemId,q=itemTypeSearch?.value.trim() || '';
    if(itemTypeStatus)itemTypeStatus.textContent='Loading Item Types…';
    if(itemTypeSearchButton)itemTypeSearchButton.disabled=true;
    try{
      const response=await fetch(`${itemTypeLookupUrl}?q=${encodeURIComponent(q)}`,{credentials:'same-origin',cache:'no-store',headers:{Accept:'application/json'},signal:controller.signal});
      const data=await response.json();if(!response.ok || data.ok===false)throw new Error(data.error || 'Unable to load Item Types. Search again to retry.');
      if(itemTypeController!==controller || currentItemId!==itemId || !enableEdit?.checked)return;
      const selected=itemTypeSelect.value,keep=itemTypeSelect.selectedOptions[0]?.cloneNode(true);
      itemTypeSelect.replaceChildren();
      for(const row of data.results || []){const option=document.createElement('option');option.value=String(row.id);option.textContent=row.label;itemTypeSelect.append(option);}
      if(keep && !Array.from(itemTypeSelect.options).some(option=>option.value===selected))itemTypeSelect.prepend(keep);
      itemTypeSelect.value=selected;itemTypesLoadedFor=itemId;
      if(itemTypeStatus)itemTypeStatus.textContent=data.more?'Showing 50 matches. Search by code or name to find any Item Type.':'';
    }catch(error){if(error.name!=='AbortError' && itemTypeController===controller && itemTypeStatus)itemTypeStatus.textContent=error.message;}
    finally{if(itemTypeController===controller){itemTypeController=null;if(itemTypeSearchButton)itemTypeSearchButton.disabled=false;}}
  }
  itemTypeSearchButton?.addEventListener('click',searchItemTypes);
  itemTypeSearch?.addEventListener('keydown',event=>{if(event.key==='Enter'){event.preventDefault();searchItemTypes();}});

  async function openItem({itemId,detailsUrl,updateUrl,removeUrl}){currentItemId=itemId;currentDetailsUrl=detailsUrl;currentUpdateUrl=updateUrl;currentRemoveUrl=removeUrl||`/items/${itemId}/remove`;openShell();detailsController?.abort();detailsController=new AbortController();const controller=detailsController;const timeoutId=window.setTimeout(()=>controller.abort(),12000);try{const response=await fetch(detailsUrl,{headers:{Accept:'application/json'},credentials:'same-origin',cache:'no-store',signal:controller.signal});const contentType=response.headers.get('content-type')||'';if(!response.ok){if(response.status===403)throw new Error('You do not have permission to view this Item.');if(response.status===404)throw new Error('This Item no longer exists.');throw new Error(`Unable to load Item details (HTTP ${response.status}).`);}if(!contentType.includes('application/json'))throw new Error('Item details returned an invalid response.');const payload=await response.json();if(!payload?.ok||!payload?.item)throw new Error(payload?.message||'Unable to load Item details.');originalItem=cloneItem(payload.item);fillItem(originalItem);if(editControls)editControls.hidden=!originalItem.can_edit;if(form)form.hidden=false;setEditMode(false);}catch(error){if(error?.name==='AbortError'){if(modal.classList.contains('open'))showError('Item details took too long to load. Close this popup and try again.');}else showError(error?.message||'Unable to load Item details.');if(form)form.hidden=true;}finally{window.clearTimeout(timeoutId);if(detailsController===controller)detailsController=null;if(loading)loading.hidden=true;}}
  function updateVisibleRow(item){const row=document.querySelector(`[data-item-row="${CSS.escape(String(item.id))}"]`);if(!row)return;const values={item_ref:item.item_ref,item_code:item.item_code,nupco_shared_code:item.nupco_shared_code,nupco_code:item.nupco_code,item_name:item.item_name,item_type:item.item_type,pack_size:item.pack_size,pallet_capacity:item.pallet_capacity,stock_label:item.stock_label,supplier_name:item.supplier_name};Object.entries(values).forEach(([key,value])=>{const cell=row.querySelector(`[data-row-field="${key}"]`);if(cell){cell.textContent=value||'';cell.title=value||'';}});row.classList.toggle('row-inactive',!item.is_active);const missing=row.querySelector('[data-review-required]');if(missing){missing.hidden=!item.review_missing?.length;missing.textContent=missing.hidden?'':'Review Required · '+item.review_missing.join(', ');}const badge=row.querySelector('[data-row-status]');if(badge){badge.textContent=item.is_active?'Active':'Inactive';badge.classList.toggle('active',!!item.is_active);badge.classList.toggle('inactive',!item.is_active);}}
  const proposedUnit = () => byId('stockSelected')?.value || '';
  const correctingUnit = () => Boolean(proposedUnit() && proposedUnit() !== originalItem?.stock_uom);
  function otherChanges() {
    return flavoursChanged() || editableInputs.some(el => el.value.trim() !== String(originalItem[el.name] ?? '')) ||
      String(itemTypeSelect.value) !== String(originalItem.item_type_id) ||
      String(supplierIdInput.value) !== String(originalItem.supplier_id) ||
      Boolean(activeInput && activeInput.checked !== Boolean(originalItem.is_active)) ||
      Boolean(orderUnit && !orderUnit.disabled && orderUnit.value !== originalItem.factory_order_uom) ||
      Boolean(removeProductImage?.checked || productImageInput?.files?.length);
  }
  function reasonVisibility(){
    if (editReasonSection && originalItem && enableEdit?.checked) {
      editReasonSection.hidden = correctingUnit() && !otherChanges();
    }
  }
  form?.addEventListener('input',reasonVisibility);
  form?.addEventListener('change',reasonVisibility);
  async function saveChanges(){
    if(saveController) return;
    clearMessages();
    if(!originalItem?.can_edit||!enableEdit?.checked)return showError('Enable Edit before saving changes.');
    if(!form?.reportValidity())return;
    if(!supplierIdInput?.value)return showError('Select a Supplier from the Supplier Master search results.');

    const correcting=correctingUnit();
    if((!correcting || otherChanges()) && !editReason?.value.trim()) {
      reasonVisibility();
      editReason?.focus();
      return showError('Enter a reason for the item changes.');
    }
    const payload=new FormData();
    editableInputs.forEach(input=>payload.set(input.name,input.value));
    if(flavoursChanged()) payload.set('flavours',JSON.stringify(readFlavours()));
    payload.set('item_type_id',itemTypeSelect.value);
    payload.set('supplier_id',supplierIdInput.value);
    payload.set('is_active',String(activeInput?activeInput.checked:Boolean(originalItem.is_active)));
    payload.set('edit_reason',editReason?.value.trim()||'');
    payload.set('edit_enabled','true');
    if(originalItem.item_version)payload.set('item_version',originalItem.item_version);
    if(removeProductImage?.checked)payload.set('remove_product_image','true');
    const image=productImageInput?.files?.[0];
    if(image)payload.set('product_image',image,image.name);
    if(correcting)payload.set('stock_uom',proposedUnit());
    if(orderUnit && !orderUnit.disabled && orderUnit.value !== originalItem.factory_order_uom) {
      payload.set('factory_order_uom',orderUnit.value);
    }
    const controller=new AbortController(), target=currentUpdateUrl, owner=currentItemId;
    saveController=controller;
    const active=()=>saveController===controller && owner===currentItemId && !controller.signal.aborted;
    const post = async body => {
      const timer=window.setTimeout(()=>controller.abort(),20000);
      try {
        const res=await fetch(target,{method:'POST',credentials:'same-origin',cache:'no-store',
          headers:{Accept:'application/json','X-CSRFToken':csrfToken},body,signal:controller.signal});
        const result=await res.json().catch(()=>({}));
        if(res.status===403)throw new Error('You do not have Edit permission for this Item.');
        if(!res.ok || !result?.ok)throw new Error(result?.message||'Unable to save item changes.');
        return result;
      } finally {window.clearTimeout(timer);}
    };
    saveButton.disabled=true;
    modal.inert=true;
    try {
      if(correcting) {
        saveButton.textContent='Checking…';
        const draft=new FormData();
        draft.set('stock_action','review_label');
        for(const key of ['edit_enabled','stock_uom','item_version'])draft.set(key,payload.get(key)||'');
        const {unit_review: review}=await post(draft);
        if(!active())return;
        if(!review?.token || !window.erpConfirm)throw new Error('Reopen Item Master to review this correction.');
        const confirmed=await window.erpConfirm({
          title:'Correct Stock UOM?',
          message:review.item+'\n\n'+review.before+' → '+review.after+'\n'+review.summary,
          detail:'Confirm that the quantities were recorded in '+review.after+' and only the unit label was wrong. All quantities and values will stay the same.',
          confirmText:'Confirm & Save',cancelText:'Cancel'
        });
        if(!confirmed || !active())return;
        payload.set('review_token',review.token);
        payload.set('stock_action','correct_label');
      }
      saveButton.textContent='Saving…';
      const result=await post(payload);
      if(!active())return;
      if(!result.item)throw new Error('Unable to update the item.');
      originalItem=cloneItem(result.item);
      fillItem(originalItem);
      updateVisibleRow(originalItem);
      void window.ApexBrowserCache?.invalidate(['sales_items','inventory_items']);
      dirty=false;
      forceClose();
      window.erpPhase4?.toast?.(result.message||'Item updated successfully.');
    } catch(error) {
      if(saveController===controller)showError(error?.name==='AbortError'?'Request timed out. Reopen the item to check the current values.':error?.message||'Unable to save item changes.');
    } finally {
      if(saveController===controller)saveController=null;
      if(!saveController) {
        modal.inert=false;
        saveButton.disabled=false;
        saveButton.textContent='Save Changes';
      }
    }
  }
  function showRemoveConfirm(){clearMessages();if(!originalItem?.can_remove||!originalItem?.is_active)return showError('This Item cannot be removed.');setEditMode(false);if(removalConfirm)removalConfirm.hidden=false;removalReason?.focus();}
  async function confirmRemoval(){clearMessages();const reason=removalReason?.value.trim()||'',password=removalPassword?.value||'';if(!reason)return showError('Reason for removal is required.');if(!password)return showError('Current Password is required.');if(confirmRemove){confirmRemove.disabled=true;confirmRemove.textContent='Removing…';}removeController?.abort();removeController=new AbortController();const controller=removeController;const timeoutId=window.setTimeout(()=>controller.abort(),12000);try{const response=await fetch(currentRemoveUrl,{method:'POST',credentials:'same-origin',cache:'no-store',headers:{Accept:'application/json','Content-Type':'application/json','X-CSRFToken':csrfToken},body:JSON.stringify({reason,password}),signal:controller.signal});const result=await response.json().catch(()=>({}));if(!response.ok)throw new Error(result.message||`Unable to remove Item (HTTP ${response.status}).`);if(!result?.ok||!result?.item)throw new Error(result?.message||'Unable to remove Item.');updateVisibleRow(result.item);void window.ApexBrowserCache?.invalidate(['sales_items','inventory_items']);forceClose();window.erpPhase4?.toast?.(result.message||'Item removed from future use.');}catch(error){if(error?.name==='AbortError')showError('Removal took too long. Please try again.');else showError(error?.message||'Unable to remove Item.');}finally{window.clearTimeout(timeoutId);if(removeController===controller)removeController=null;if(confirmRemove){confirmRemove.disabled=false;confirmRemove.textContent='Confirm Remove Item';}if(removalPassword)removalPassword.value='';}}

  document.addEventListener('click',event=>{const button=event.target.closest('.item-details-trigger');if(!button)return;event.preventDefault();openItem({itemId:button.dataset.itemId,detailsUrl:button.dataset.detailsUrl,updateUrl:button.dataset.updateUrl,removeUrl:button.dataset.removeUrl});});
  modal.querySelectorAll('[data-modal-close]').forEach(button=>button.addEventListener('click',requestClose));
  enableEdit?.addEventListener('change',()=>{clearMessages();if(enableEdit.checked)setEditMode(true);else{if(originalItem)fillItem(originalItem);setEditMode(false);dirty=false;}});
  byId('stockUnit')?.addEventListener('change',()=>dirty=true);
  orderUnit?.addEventListener('change',()=>dirty=true);
  editableInputs.forEach(el=>el.addEventListener('input',()=>{if(enableEdit?.checked)dirty=true;})); itemTypeSelect?.addEventListener('change',()=>dirty=true); activeInput?.addEventListener('change',()=>dirty=true); editReason?.addEventListener('input',()=>dirty=true);
  supplierSearch?.addEventListener('input',()=>{if(!enableEdit?.checked)return;if(supplierSearch.value!==selectedSupplierName){if(supplierIdInput)supplierIdInput.value='';showOrderUnit(false);dirty=true;}hideSupplierResults();}); supplierSearch?.addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();searchSuppliers();}});supplierSearchButton?.addEventListener('click',searchSuppliers);
  cancelButton?.addEventListener('click',requestClose);saveButton?.addEventListener('click',saveChanges);
  productImageInput?.addEventListener('change',()=>{dirty=true;clearProductImageObjectUrl();const file=productImageInput.files?.[0];if(!file)return resetProductImageEditor(originalItem);if(!/^image\/(jpeg|png|webp)$/i.test(file.type||'')){productImageInput.value='';paintProductImage(originalItem?.product_image_url||null);return showError('Choose a JPG, JPEG, PNG or WEBP Product Image.');}if(removeProductImage)removeProductImage.checked=false;productImageObjectUrl=URL.createObjectURL(file);paintProductImage(productImageObjectUrl,'New Product Image selected');});
  removeProductImage?.addEventListener('change',()=>{dirty=true;if(!removeProductImage.checked)return resetProductImageEditor(originalItem);clearProductImageObjectUrl();if(productImageInput)productImageInput.value='';paintProductImage(null,'Product Image will be removed after Save Changes');});
  removeButton?.addEventListener('click',showRemoveConfirm);cancelRemove?.addEventListener('click',hideRemovalConfirm);confirmRemove?.addEventListener('click',confirmRemoval);document.addEventListener('keydown',event=>{if(event.key==='Escape'&&!saveController&&modal.classList.contains('open'))requestClose();});
  const autoOpenId=document.getElementById('itemListPanel')?.dataset.autoOpenItem;if(/^[1-9][0-9]{0,18}$/.test(autoOpenId)){const existingButton=document.querySelector(`.item-details-trigger[data-item-id="${CSS.escape(String(autoOpenId))}"]`);if(existingButton)existingButton.click();else openItem({itemId:autoOpenId,detailsUrl:`/items/${autoOpenId}/details`,updateUrl:`/items/${autoOpenId}/update`,removeUrl:`/items/${autoOpenId}/remove`});}
})();

// Warehouse-based Location Master permission-aware popup.
(() => {
  const modal = document.getElementById('locationDetailsModal');
  if (!modal) return;
  const form=document.getElementById('locationModalForm'),loading=document.getElementById('locationModalLoading'),errorBox=document.getElementById('locationModalError');
  const editControls=document.getElementById('locationEditControls'),enableEdit=document.getElementById('enableLocationEdit'),editBadge=document.getElementById('locationEditModeBadge');
  const activeControl=document.getElementById('locationActiveEditControl'),activeInput=document.getElementById('modalLocationIsActive'),saveButton=document.getElementById('saveLocationChanges'),cancelButton=document.getElementById('cancelLocationEdit');
  const statusBadge=document.getElementById('modalLocationStatusBadge'),editReasonSection=document.getElementById('locationEditReasonSection'),editReason=document.getElementById('modalLocationEditReason');
  const dangerZone=document.getElementById('locationDangerZone'),removeButton=document.getElementById('removeLocationButton'),removalConfirm=document.getElementById('locationRemovalConfirm'),removalReason=document.getElementById('locationRemovalReason'),removalPassword=document.getElementById('locationRemovalPassword'),confirmRemove=document.getElementById('confirmRemoveLocation'),cancelRemove=document.getElementById('cancelRemoveLocation');
  const warehouseSelect=document.getElementById('modalWarehouseId'),rackInput=document.getElementById('modalRack'),levelInput=document.getElementById('modalLevel'),rackWrap=document.getElementById('modalRackWrap'),levelWrap=document.getElementById('modalLevelWrap');
  const storageUse=document.getElementById('modalLocationStorageUse'),locationName=document.getElementById('modalLocationName'),nameWrap=document.getElementById('modalLocationNameWrap'),aisleHelp=document.getElementById('modalAisleStorageHelp');
  const isAisle=()=>original?.location_kind==='AISLE';
  const csrfToken=document.querySelector('meta[name="csrf-token"]')?.content||'';
  let original=null,warehouses=[],updateUrl=null,removeUrl=null,locationDirty=false;
  const clearError=()=>{if(errorBox){errorBox.hidden=true;errorBox.textContent='';}};
  const showError=m=>{if(errorBox){errorBox.textContent=m||'Unable to complete this action.';errorBox.hidden=false;}};
  const setStatus=active=>{if(statusBadge){statusBadge.textContent=active?'Active':'Inactive';statusBadge.classList.toggle('active',active);statusBadge.classList.toggle('inactive',!active);}if(activeInput)activeInput.checked=Boolean(active);};
  const selectedWarehouse=()=>warehouses.find(row=>String(row.id)===String(warehouseSelect?.value));
  function syncWarehouseRules(){const wh=selectedWarehouse();const rackBased=!isAisle()&&(wh?Boolean(wh.is_rack_based):Boolean(original?.warehouse_rack_based));if(rackWrap)rackWrap.hidden=!rackBased;if(levelWrap)levelWrap.hidden=!rackBased;if(rackInput){rackInput.required=rackBased;if(!rackBased)rackInput.value='';}if(levelInput){levelInput.required=rackBased;if(!rackBased)levelInput.value='';}}
  function fill(location){if(locationName)locationName.value=location.aisle_name||location.display_location||'';if(nameWrap)nameWrap.hidden=location.location_kind!=='AISLE';if(aisleHelp)aisleHelp.hidden=location.location_kind!=='AISLE';document.getElementById('modalLocationType').textContent=location.location_type_label||'—';if(storageUse){storageUse.value=location.storage_use||'ACCESS_ONLY';const option=storageUse.querySelector('[value=STORAGE_ALLOWED]');if(option)option.disabled=location.location_kind==='AISLE'&&(!location.is_active||String(location.aisle_purpose||'').trim().toUpperCase()==='EMERGENCY_ACCESS');}document.getElementById('modalLocationRef').textContent=location.location_ref||'—';if(warehouseSelect)warehouseSelect.value=location.warehouse_id?String(location.warehouse_id):'';rackInput.value=location.rack||'';levelInput.value=location.level||'';document.getElementById('modalLocationCreated').textContent=location.created_at||'—';document.getElementById('modalLocationUpdated').textContent=location.updated_at||'—';setStatus(Boolean(location.is_active));syncWarehouseRules();if(dangerZone)dangerZone.hidden=!(location.can_remove&&location.is_active);}
  function loadWarehouseOptions(){if(!warehouseSelect)return;warehouseSelect.innerHTML='';warehouses.forEach(wh=>{const o=document.createElement('option');o.value=wh.id;o.textContent=`${wh.code} — ${wh.name}`;warehouseSelect.append(o);});if(original?.warehouse_id&&!warehouses.some(wh=>String(wh.id)===String(original.warehouse_id))){const o=document.createElement('option');o.value=original.warehouse_id;o.textContent=`${original.warehouse_code} — ${original.warehouse_name} (Inactive)`;warehouseSelect.append(o);}}
  function hideRemovalConfirm(){if(removalConfirm)removalConfirm.hidden=true;if(removalReason)removalReason.value='';if(removalPassword)removalPassword.value='';}
  function setEditMode(enabled){const editing=Boolean(original?.can_edit&&enabled);if(enableEdit)enableEdit.checked=editing;if(warehouseSelect)warehouseSelect.disabled=!editing||isAisle();if(storageUse)storageUse.disabled=!(editing&&isAisle());[rackInput,levelInput].forEach(input=>{if(input){input.readOnly=!editing;input.classList.toggle('is-editable',editing);}});if(activeControl)activeControl.hidden=!editing||isAisle();if(editBadge)editBadge.hidden=!editing;if(saveButton)saveButton.hidden=!editing;if(cancelButton)cancelButton.hidden=!editing;if(editReasonSection)editReasonSection.hidden=!editing;if(editReason&&!editing)editReason.value='';if(dangerZone)dangerZone.hidden=editing||!(original?.can_remove&&original?.is_active);if(editing)hideRemovalConfirm();if(form)form.classList.toggle('editing',editing);syncWarehouseRules();}
  function forceClose(){modal.classList.remove('open');modal.setAttribute('aria-hidden','true');document.body.classList.remove('modal-open');if(loading)loading.hidden=true;if(form)form.hidden=true;if(editControls)editControls.hidden=true;if(dangerZone)dangerZone.hidden=true;setEditMode(false);hideRemovalConfirm();clearError();original=null;warehouses=[];updateUrl=null;removeUrl=null;locationDirty=false;}
  async function closeModal(){if(locationDirty&&enableEdit?.checked&&window.erpConfirm){const ok=await window.erpConfirm({title:'Discard Location Changes?',message:'Unsaved Location changes will be discarded.',confirmText:'Discard Changes',cancelText:'Keep Editing',danger:true});if(!ok)return;}forceClose();}
  async function openLocation(button){updateUrl=button.dataset.updateUrl;removeUrl=button.dataset.removeUrl||`/locations/${button.dataset.locationId}/remove`;modal.classList.add('open');modal.setAttribute('aria-hidden','false');document.body.classList.add('modal-open');clearError();hideRemovalConfirm();if(form)form.hidden=true;if(loading)loading.hidden=false;if(editControls)editControls.hidden=true;try{const response=await fetch(button.dataset.detailsUrl,{credentials:'same-origin',cache:'no-store',headers:{Accept:'application/json'}});const data=await response.json().catch(()=>({}));if(!response.ok||!data?.ok||!data?.location)throw new Error(data.message||'Unable to load Location details.');original={...data.location};warehouses=data.warehouses||[];loadWarehouseOptions();fill(original);if(editControls)editControls.hidden=!original.can_edit;if(form)form.hidden=false;setEditMode(false);}catch(error){showError(error?.message||'Unable to load Location details.');}finally{if(loading)loading.hidden=true;}}
  function updateRow(location){const row=document.querySelector(`[data-location-row="${CSS.escape(String(location.id))}"]`);if(!row)return;const map={location_ref:location.location_ref,warehouse:location.warehouse_code,rack:location.rack||'—',level:location.level||'—',display_location:location.display_location,location_type_label:location.location_type_label,storage_use_label:location.storage_use_label,status:location.status};Object.entries(map).forEach(([key,value])=>{const el=row.querySelector(`[data-location-field="${key}"]`);if(el)el.textContent=value||'';});const status=row.querySelector('[data-location-field="status"]');if(status){status.classList.toggle('active',location.is_active);status.classList.toggle('inactive',!location.is_active);}}
  async function saveLocation(){clearError();if(!original?.can_edit||!enableEdit?.checked)return showError('Enable Edit before saving changes.');if(!form?.reportValidity())return;const payload={warehouse_id:warehouseSelect?.value,rack:rackInput?.value,level:levelInput?.value,is_active:activeInput?activeInput.checked:original.is_active,edit_reason:editReason?.value.trim()||'',edit_enabled:true};if(isAisle()){payload.storage_use=storageUse?.value;payload.storage_edit_version=original.storage_edit_version;delete payload.warehouse_id;delete payload.rack;delete payload.level;delete payload.is_active;}if(saveButton){saveButton.disabled=true;saveButton.textContent='Saving…';}try{const response=await fetch(updateUrl,{method:'POST',credentials:'same-origin',cache:'no-store',headers:{Accept:'application/json','Content-Type':'application/json','X-CSRFToken':csrfToken},body:JSON.stringify(payload)});const data=await response.json().catch(()=>({}));if(!response.ok||!data?.ok||!data?.location)throw new Error(data.message||'Unable to save Location changes.');updateRow(data.location);void window.ApexBrowserCache?.invalidate(['receipt_locations']);locationDirty=false;forceClose();window.erpPhase4?.toast?.(data.message||'Location updated successfully.');}catch(error){showError(error?.message||'Unable to save Location changes.');}finally{if(saveButton){saveButton.disabled=false;saveButton.textContent='Save Changes';}}}
  function showRemoveConfirm(){clearError();if(!original?.can_remove||!original?.is_active)return showError('This Location cannot be removed.');setEditMode(false);if(removalConfirm)removalConfirm.hidden=false;removalReason?.focus();}
  async function confirmRemoval(){const reason=removalReason?.value.trim()||'',password=removalPassword?.value||'';if(!reason)return showError('Reason for removal is required.');if(!password)return showError('Current Password is required.');if(confirmRemove)confirmRemove.disabled=true;try{const response=await fetch(removeUrl,{method:'POST',credentials:'same-origin',headers:{Accept:'application/json','Content-Type':'application/json','X-CSRFToken':csrfToken},body:JSON.stringify({reason,password})});const data=await response.json().catch(()=>({}));if(!response.ok||!data?.ok)throw new Error(data.message||'Unable to remove Location.');updateRow(data.location);void window.ApexBrowserCache?.invalidate(['receipt_locations']);locationDirty=false;forceClose();window.erpPhase4?.toast?.(data.message||'Location removed.');}catch(error){showError(error?.message||'Unable to remove Location.');}finally{if(confirmRemove)confirmRemove.disabled=false;if(removalPassword)removalPassword.value='';}}
  document.addEventListener('click',event=>{const button=event.target.closest('.location-details-trigger');if(button){event.preventDefault();openLocation(button);}});
  modal.querySelectorAll('[data-location-modal-close]').forEach(button=>button.addEventListener('click',closeModal));
  enableEdit?.addEventListener('change',()=>{clearError();if(enableEdit.checked)setEditMode(true);else{if(original)fill(original);setEditMode(false);locationDirty=false;}});
  [warehouseSelect,rackInput,levelInput,activeInput,editReason,storageUse].filter(Boolean).forEach(input=>input.addEventListener((input===warehouseSelect||input===storageUse)?'change':'input',()=>{if(enableEdit?.checked){locationDirty=true;if(input===warehouseSelect)syncWarehouseRules();}}));
  form?.addEventListener('submit',event=>{event.preventDefault();saveLocation();});
  cancelButton?.addEventListener('click',closeModal);saveButton?.addEventListener('click',saveLocation);removeButton?.addEventListener('click',showRemoveConfirm);cancelRemove?.addEventListener('click',hideRemovalConfirm);confirmRemove?.addEventListener('click',confirmRemoval);document.addEventListener('keydown',e=>{if(e.key==='Escape'&&modal.classList.contains('open'))closeModal();});
})();

// Phase 3 Inventory multi-location form, integer quantities, secure edits/removal.
(() => {
  const csrfToken = document.querySelector('meta[name="csrf-token"]')?.content || '';

  function escapeHtml(value) {
    return String(value ?? '').replace(/[&<>'"]/g, (char) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', "'": '&#39;', '"': '&quot;' }[char]));
  }

  function attachLookup({ input, hidden, results, endpoint, type, companion, enabled = () => true, onSelected = () => {} }) {
    if (!input || !hidden || !results || !endpoint) return { hide: () => {}, setSelected: () => {} };
    if (type === 'location') {
      return window.ApexLocationPicker.attach({input, hidden, results, endpoint, enabled,
        warehouseId: () => document.querySelector('[data-warehouse-filter-select]')?.value || '',
        warehouseElement: document.querySelector('[data-warehouse-filter-select]'), onSelected});
    }
    let timer = null;
    let controller = null;
    let selectedLabel = input.value || '', serial = 0, refreshPending = false;
    const hide = () => { serial += 1; controller?.abort(); results.hidden = true; results.innerHTML = ''; };
    const clearSelectionIfChanged = () => {
      if (input.value !== selectedLabel) {
        hidden.value = '';
        if (type === 'item' && companion) companion.value = '';
      }
    };
    const selectResult = (entry) => {
      hidden.value = String(entry.id || '');
      if (type === 'item') {
        input.value = entry.item_code || '';
        selectedLabel = input.value;
        if (companion) companion.value = entry.item_name || '';
      } else {
        input.value = entry.label || '';
        selectedLabel = input.value;
      }
      hide();
      onSelected(entry);
      input.dispatchEvent(new CustomEvent('lookup-selected', { detail: entry }));
    };
    const renderMatches = (data, refreshing = false) => {
      results.replaceChildren();
      if (refreshing) {const info=document.createElement('div');info.className='lookup-empty';info.textContent='Refreshing saved lookup…';results.append(info);}
      const entries = data.results || [];
      if (!entries.length) {const info=document.createElement('div');info.className='lookup-empty';info.textContent='No active matches';results.append(info);}
      for (const entry of entries) {
        const button=document.createElement('button');button.type='button';button.className='lookup-option';button.disabled=refreshing;
        if(type==='item') button.innerHTML=`<strong>${escapeHtml(entry.item_code)}</strong><span>${escapeHtml(entry.item_name||'')}${'nupco_shared_code' in entry?` · NUPCO ${escapeHtml(entry.nupco_shared_code||'—')} · Trade ${escapeHtml(entry.nupco_code||'—')}`:''}</span>`;
        else button.innerHTML=`<strong>${escapeHtml(entry.label||'')}</strong>`;
        button.addEventListener('mousedown',ev=>{ev.preventDefault();if(!button.disabled)selectResult(entry);});results.append(button);
      }
      results.hidden=false;
    };
    const search = async () => {
      if (!enabled()) return hide();
      clearSelectionIfChanged();
      const q=input.value.trim();if(!q)return hide();
      controller?.abort();controller=new AbortController();
      const currentController=controller,token=++serial;
      const current=()=>token===serial && input.isConnected && q===input.value.trim() && enabled();
      try {
        const params=new URLSearchParams({q}),separator=endpoint.includes('?')?'&':'?';
        const live=async()=>{
          const response=await fetch(`${endpoint}${separator}${params.toString()}`,{credentials:'same-origin',cache:'no-store',headers:{Accept:'application/json'},signal:currentController.signal});
          const value=await response.json().catch(()=>({}));if(!response.ok||!value?.ok)throw Error(value?.message||'Lookup failed.');return value;
        };
        const eligible=type==='item' && new URL(endpoint,location.href).pathname.endsWith('/inventory/lookup/items');
        const data=eligible && window.ApexBrowserCache ? await window.ApexBrowserCache.lookup('inventory_items',{q},{signal:currentController.signal,fallback:live,
          onCached:saved=>{if(current())renderMatches(saved,true);}}) : await live();
        if(current())renderMatches(data);
      } catch(error) {
        if(current() && error?.name!=='AbortError'){results.innerHTML='<div class="lookup-empty">Unable to load current matches. Try again online.</div>';results.hidden=false;}
      }
    };
    window.addEventListener('apex:lookup-cache-revalidating',()=>{refreshPending=!results.hidden && input.isConnected;hide();});
    window.addEventListener('apex:lookup-cache-refresh',()=>{refreshPending=false;hide();});
    window.addEventListener('apex:lookup-cache-invalidated',event=>{if(event.detail?.datasets && !event.detail.datasets.includes('inventory_items'))return;refreshPending=false;hide();});
    input.addEventListener('input', () => {
      if (!enabled()) return;
      clearSelectionIfChanged(); onSelected(null);
      window.clearTimeout(timer);controller?.abort();serial++;hide();
    });
    input.addEventListener('keydown',event=>{if(event.key==='Enter'){event.preventDefault();void search();}});
    window.ApexResults?.lookupButton(input,search);
    input.addEventListener('blur', () => window.setTimeout(hide, 120));
    return {
      hide,
      setSelected(entry) {
        if (!entry) { hidden.value = ''; input.value = ''; selectedLabel = ''; if (companion) companion.value = ''; return; }
        hidden.value = String(entry.id || '');
        if (type === 'item') { input.value = entry.item_code || ''; selectedLabel = input.value; if (companion) companion.value = entry.item_name || ''; }
        else { input.value = entry.label || ''; selectedLabel = input.value; }
        hide();
      },
    };
  }

  function integerValue(input) {
    const raw = String(input?.value ?? '').trim();
    if (!/^[0-9]+$/.test(raw)) return null;
    try {
      const value = BigInt(raw);
      return value > 0n && value <= 9223372036854775807n ? value : null;
    } catch (_) { return null; }
  }
  function formatQty(value) {
    // Quantity values arrive as BigInt during editable allocation validation and as
    // ordinary integer Number/string values in read-only Inventory snapshots.
    // Normalize all of them safely so View mode never turns valid PostgreSQL
    // balances such as 3,000 into 0 merely because the caller used Number.
    try {
      if (typeof value === 'bigint') {
        return new Intl.NumberFormat(undefined, { maximumFractionDigits: 0 }).format(value);
      }
      const raw = String(value ?? '').replace(/,/g, '').trim();
      if (!/^-?[0-9]+$/.test(raw)) return '0';
      return new Intl.NumberFormat(undefined, { maximumFractionDigits: 0 }).format(BigInt(raw));
    } catch (_) {
      return '0';
    }
  }
  function bindManualQuantity(input, onChange = () => {}) {
    if (!input) return;
    input.addEventListener('input', onChange);
    // If a number input is ever reintroduced, blur it before wheel processing so
    // scrolling continues normally without incrementing/decrementing the value.
    input.addEventListener('wheel', () => input.blur(), { passive: true });
  }

  function allocationState(container, receivedInput) {
    const rows = [...container.querySelectorAll('[data-allocation-row]')];
    const received = integerValue(receivedInput);
    let allocated = 0n;
    const ids = [];
    let invalidQuantity = received === null;
    let complete = rows.length > 0 && received !== null;
    rows.forEach((row) => {
      const id = row.querySelector('.allocation-location-id')?.value || '';
      const qty = integerValue(row.querySelector('.allocation-quantity'));
      if (!id || qty === null) complete = false;
      if (qty === null) invalidQuantity = true;
      if (id) ids.push(id);
      allocated += qty ?? 0n;
    });
    const duplicate = new Set(ids).size !== ids.length;
    const remaining = (received ?? 0n) - allocated;
    const exact = complete && !duplicate && !invalidQuantity && remaining === 0n;
    return { rows, received: received ?? 0n, allocated, remaining, duplicate, invalidQuantity, exact };
  }

  function paintSummary(container, receivedInput, ids, submitButton = null) {
    const state = allocationState(container, receivedInput);
    const receivedEl = document.getElementById(ids.received);
    const allocatedEl = document.getElementById(ids.allocated);
    const remainingEl = document.getElementById(ids.remaining);
    const messageEl = document.getElementById(ids.message);
    if (receivedEl) receivedEl.textContent = formatQty(state.received);
    if (allocatedEl) allocatedEl.textContent = formatQty(state.allocated);
    if (remainingEl) {
      remainingEl.textContent = formatQty(state.remaining);
      window.erpQuantityCounter?.paint({
        remaining: state.remaining,
        counter: remainingEl,
        container: remainingEl.parentElement,
        inputs: state.rows.map((row) => row.querySelector('.allocation-quantity')).filter(Boolean),
      });
    }
    if (messageEl) {
      messageEl.classList.toggle('is-valid', state.exact);
      messageEl.classList.toggle('is-invalid', !state.exact);
      if (!state.rows.length) messageEl.textContent = 'At least one storage location is required.';
      else if (state.duplicate) messageEl.textContent = 'The same storage location cannot be selected twice.';
      else if (state.invalidQuantity) messageEl.textContent = 'Received and allocation quantities must be whole numbers greater than zero.';
      else if (state.remaining > 0n) messageEl.textContent = `${formatQty(state.remaining)} quantity is still unallocated.`;
      else if (state.remaining < 0n) messageEl.textContent = `Allocated quantity exceeds received quantity by ${formatQty(-state.remaining)}.`;
      else if (!state.exact) messageEl.textContent = 'Select a Location and enter a positive whole-number quantity for every row.';
      else messageEl.textContent = 'Allocation complete — received and allocated quantities match.';
    }
    if (submitButton) submitButton.disabled = !state.exact;
    return state;
  }

  function buildAllocationRow({ container, endpoint, data = {}, editable = true, names = false, onChange = () => {} }) {
    const row = document.createElement('div'); row.className = 'allocation-grid allocation-row'; row.dataset.allocationRow = '';
    row.innerHTML = `
      <div class="remote-field allocation-location">
        <input type="hidden" class="allocation-location-id" ${names ? 'name="allocation_location_id"' : ''}>
        <input type="search" class="allocation-location-search" autocomplete="off" placeholder="Search Location">
        <div class="lookup-results allocation-location-results" hidden></div>
      </div>
      <input type="text" class="allocation-quantity quantity-manual" ${names ? 'name="allocation_quantity"' : ''} inputmode="numeric" pattern="[0-9]+" maxlength="19" placeholder="1000" data-no-wheel="1" required>
      <button class="btn btn-danger-soft allocation-remove" type="button">Remove</button>`;
    container.appendChild(row);
    const hidden = row.querySelector('.allocation-location-id');
    const search = row.querySelector('.allocation-location-search');
    const results = row.querySelector('.allocation-location-results');
    const quantity = row.querySelector('.allocation-quantity');
    const remove = row.querySelector('.allocation-remove');
    search.readOnly = !editable;
    const lookup = attachLookup({ input: search, hidden, results, endpoint, type: 'location', enabled: () => !search.readOnly, onSelected: onChange });
    lookup.setSelected(data.location_id ? { id: data.location_id, label: data.location_label || '', main_location: data.main_location, rack: data.rack, level: data.level } : null);
    quantity.value = data.quantity ?? '';
    quantity.readOnly = !editable; remove.hidden = !editable;
    bindManualQuantity(quantity, onChange);
    remove.addEventListener('click', () => { row.remove(); onChange(); });
    row._allocationLookup = lookup;
    return row;
  }

  function initializeExistingAllocationRow(row, endpoint, onChange) {
    const hidden = row.querySelector('.allocation-location-id');
    const input = row.querySelector('.allocation-location-search');
    const results = row.querySelector('.allocation-location-results');
    const quantity = row.querySelector('.allocation-quantity');
    const remove = row.querySelector('.allocation-remove');
    attachLookup({ input, hidden, results, endpoint, type: 'location', onSelected: onChange });
    bindManualQuantity(quantity, onChange);
    remove?.addEventListener('click', () => { row.remove(); onChange(); });
  }

  // Add-receipt page.
  const addForm = document.getElementById('inventoryReceiptForm');
  if (addForm) {
    attachLookup({
      input: document.getElementById('inventoryItemSearch'), hidden: document.getElementById('inventoryItemId'), results: document.getElementById('inventoryItemResults'),
      endpoint: addForm.dataset.itemLookupUrl, type: 'item', companion: document.getElementById('inventoryItemName'),
    });
    const allocationContainer = document.getElementById('inventoryAllocationRows');
    const receivedInput = document.getElementById('inventoryReceivedQty');
    const addAllocation = document.getElementById('addInventoryAllocation');
    const submit = document.getElementById('inventoryReceiptSubmit');
    const repaint = () => paintSummary(allocationContainer, receivedInput, {
      received: 'allocationReceived', allocated: 'allocationAllocated', remaining: 'allocationRemaining', message: 'inventoryAllocationMessage',
    }, submit);
    allocationContainer?.querySelectorAll('[data-allocation-row]').forEach((row) => initializeExistingAllocationRow(row, addForm.dataset.locationLookupUrl, repaint));
    addAllocation?.addEventListener('click', () => buildAllocationRow({ container: allocationContainer, endpoint: addForm.dataset.locationLookupUrl, editable: true, names: true, onChange: repaint }));
    bindManualQuantity(receivedInput, repaint);
    addForm.addEventListener('submit', (event) => { if (!repaint().exact) event.preventDefault(); });
    repaint();
  }

  // Inventory View/Edit popup.
  const modal = document.getElementById('inventoryDetailsModal');
  if (!modal) return;
  const form = document.getElementById('inventoryModalForm');
  const loading = document.getElementById('inventoryModalLoading');
  const errorBox = document.getElementById('inventoryModalError');
  const editControls = document.getElementById('inventoryEditControls');
  const enableEdit = document.getElementById('enableInventoryEdit');
  const editBadge = document.getElementById('inventoryEditModeBadge');
  const saveButton = document.getElementById('saveInventoryChanges');
  const cancelButton = document.getElementById('cancelInventoryEdit');
  const movementHistoryButton = document.getElementById('viewInventoryMovementHistory');
  const inventoryRelocationModal = document.getElementById('inventoryRelocationModal');
  const inventoryRelocationError = document.getElementById('inventoryRelocationError');
  const inventoryRelocationItem = document.getElementById('inventoryRelocationItem');
  const inventoryRelocationBatch = document.getElementById('inventoryRelocationBatch');
  const inventoryRelocationQty = document.getElementById('inventoryRelocationQty');
  const inventoryRelocationQuantity = window.ApexRelocationQuantity?.bind({
    input: inventoryRelocationQty,
    physical: document.getElementById('inventoryRelocationPhysicalQty'),
    remaining: document.getElementById('inventoryRelocationRemainingQty'),
  });
  const inventoryRelocationFrom = document.getElementById('inventoryRelocationFrom');
  const inventoryRelocationLocationInput = document.getElementById('inventoryRelocationLocationInput');
  const inventoryRelocationLocationFind = document.getElementById('inventoryRelocationLocationFind');
  const inventoryRelocationLocationResults = document.getElementById('inventoryRelocationLocationResults');
  const inventoryRelocationSelected = document.getElementById('inventoryRelocationSelected');
  const inventoryRelocationTo = document.getElementById('inventoryRelocationTo');
  const inventoryRelocationReason = document.getElementById('inventoryRelocationReason');
  const confirmInventoryRelocation = document.getElementById('confirmInventoryRelocation');
  const addModalAllocation = document.getElementById('modalAddInventoryAllocation');
  const allocationContainer = document.getElementById('modalInventoryAllocationRows');
  const itemId = document.getElementById('modalInventoryItemId');
  const itemCode = document.getElementById('modalInventoryItemCode');
  const itemName = document.getElementById('modalInventoryItemName');
  const itemResults = document.getElementById('modalInventoryItemResults');
  const batch = document.getElementById('modalInventoryBatch');
  const qty = document.getElementById('modalInventoryQty');
  const transferredQty = document.getElementById('modalInventoryTransferredQty');
  const returnedQty = document.getElementById('modalInventoryReturnedQty');
  const remainingQty = document.getElementById('modalInventoryRemainingQty');
  const allocatedQty = document.getElementById('modalInventoryAllocatedQty');
  const availableQty = document.getElementById('modalInventoryAvailableQty');
  const allocationQtyHeader = document.getElementById('modalInventoryAllocationQtyHeader');
  const allocationSecondLabel = document.getElementById('modalAllocationSecondLabel');
  const allocationThirdLabel = document.getElementById('modalAllocationThirdLabel');
  const allocationMessage = document.getElementById('modalInventoryAllocationMessage');
  const storageHelp = document.getElementById('modalInventoryStorageHelp');
  const mfg = document.getElementById('modalInventoryMfg');
  const exp = document.getElementById('modalInventoryExp');
  const editReasonSection = document.getElementById('inventoryEditReasonSection');
  const editReason = document.getElementById('modalInventoryEditReason');
  const stockStatus = document.getElementById('modalInventoryStockStatus');
  const sfdaStatus = document.getElementById('modalInventorySfdaStatus');
  const sfdaClearSection = document.getElementById('inventorySfdaClearSection');
  const sfdaClearButton = document.getElementById('markInventorySfdaCleared');
  const sfdaClearModal = document.getElementById('inventorySfdaClearModal');
  const sfdaClearRemark = document.getElementById('inventorySfdaClearRemark');
  const sfdaClearError = document.getElementById('inventorySfdaClearError');
  const sfdaClearConfirm = document.getElementById('confirmInventorySfdaClear');
  const bookingAllocatedQty = document.getElementById('modalInventoryBookingAllocatedQty');
  const onHoldQty = document.getElementById('modalInventoryOnHoldQty');
  const viewAllocatedButton = document.getElementById('viewInventoryAllocated');
  const viewOnHoldButton = document.getElementById('viewInventoryOnHold');
  const breakdownModal = document.getElementById('inventoryBreakdownModal');
  const breakdownTitle = document.getElementById('inventoryBreakdownTitle');
  const breakdownSubtitle = document.getElementById('inventoryBreakdownSubtitle');
  const breakdownRows = document.getElementById('inventoryBreakdownRows');
  const breakdownLoading = document.getElementById('inventoryBreakdownLoading');
  const breakdownError = document.getElementById('inventoryBreakdownError');
  const issueStatus = document.getElementById('modalInventoryIssueStatus');
  const issueReason = document.getElementById('modalInventoryIssueReason');
  const issueSection = document.getElementById('inventoryStockIssueSection');
  const issueAction = document.getElementById('inventoryStockIssueAction');
  const issueActionLabel = document.getElementById('inventoryStockIssueActionLabel');
  const issueActionHelp = document.getElementById('inventoryStockIssueActionHelp');
  const issueModal = document.getElementById('inventoryStockIssueModal');
  const issueModalTitle = document.getElementById('inventoryStockIssueTitle');
  const issueRemark = document.getElementById('inventoryIssueRemark');
  const issueRemarkLabel = document.getElementById('inventoryIssueRemarkLabel');
  const issueError = document.getElementById('inventoryStockIssueError');
  const issueConfirm = document.getElementById('confirmInventoryIssueAction');
  const issueRemarkField = document.getElementById('inventoryIssueRemarkField');
  const issueCancelButton = document.getElementById('inventoryIssueCancelButton');
  const flagBlockedPanel = document.getElementById('inventoryFlagBlockedPanel');
  const flagBlockedMessage = document.getElementById('inventoryFlagBlockedMessage');
  const flagBlockedAllocated = document.getElementById('inventoryFlagBlockedAllocated');
  const flagBlockedOnHold = document.getElementById('inventoryFlagBlockedOnHold');
  const flagViewAllocated = document.getElementById('inventoryFlagViewAllocated');
  const flagViewOnHold = document.getElementById('inventoryFlagViewOnHold');
  const removalInfo = document.getElementById('inventoryRemovalInfo');
  const editableTop = [batch, mfg, exp].filter(Boolean);
  let original = null;
  let updateUrl = null;
  let detailsController = null;
  let saveController = null;
  let sfdaClearController = null;
  let issueController = null;
  let breakdownController = null;
  let inventoryRelocationBusy = false;
  let inventoryRelocationSource = null;
  let inventoryRelocationDestination = null;
  let inventoryRelocationSearchController = null;
  let inventoryRelocationController = null;

  function setAuxModalOpen(target, open) {
    if (!target) return;
    target.classList.toggle('open', Boolean(open));
    target.setAttribute('aria-hidden', open ? 'false' : 'true');
    document.body.classList.toggle('modal-open', Boolean(document.querySelector('.erp-modal.open')));
  }
  function closeBreakdownModal() {
    breakdownController?.abort(); breakdownController = null;
    setAuxModalOpen(breakdownModal, false);
  }
  async function openBreakdown(kind) {
    const url = kind === 'allocated' ? original?.allocated_breakdown_url : original?.on_hold_breakdown_url;
    if (!url || !breakdownModal) return;
    if (breakdownTitle) breakdownTitle.textContent = kind === 'allocated' ? 'BOOKED STOCK' : 'ON HOLD STOCK';
    if (breakdownSubtitle) breakdownSubtitle.textContent = `${original.inventory_ref || ''} · ${original.item_name || ''} · Batch ${original.batch || '—'}`;
    if (breakdownRows) breakdownRows.innerHTML = '';
    if (breakdownError) { breakdownError.hidden = true; breakdownError.textContent = ''; }
    if (breakdownLoading) breakdownLoading.hidden = false;
    setAuxModalOpen(breakdownModal, true);
    breakdownController?.abort(); breakdownController = new AbortController(); const controller = breakdownController;
    const timeout = window.setTimeout(() => controller.abort(), 12000);
    try {
      const response = await fetch(url, { credentials:'same-origin', cache:'no-store', headers:{Accept:'application/json'}, signal:controller.signal });
      const data = await response.json().catch(() => ({}));
      if (!response.ok || !data?.ok) throw new Error(data?.message || `Unable to load breakdown (HTTP ${response.status}).`);
      const rows = data.rows || [];
      if (breakdownRows) breakdownRows.innerHTML = rows.length ? rows.map((row) => `<tr><td>${escapeHtml(row.source || '—')}</td><td><span class="mono">${escapeHtml(row.reference || '—')}</span></td><td><strong>${escapeHtml(row.item || '—')}</strong><span class="cell-secondary mono">${escapeHtml(row.batch || '—')}</span></td><td>${escapeHtml(row.location || '—')}</td><td class="numeric-cell"><strong>${formatQty(Number(row.qty || 0))}</strong></td><td>${escapeHtml(row.status || '—')}</td><td>${escapeHtml(row.created_date || '—')}</td></tr>`).join('') : '<tr><td colspan="7"><div class="empty-state"><strong>No active records</strong><span>This quantity no longer has active contributing records.</span></div></td></tr>';
    } catch (error) {
      if (breakdownError) { breakdownError.textContent = error?.name === 'AbortError' ? 'Breakdown loading took too long. Please try again.' : (error?.message || 'Unable to load breakdown.'); breakdownError.hidden = false; }
    } finally { window.clearTimeout(timeout); if (breakdownController === controller) breakdownController = null; if (breakdownLoading) breakdownLoading.hidden = true; }
  }
  function closeIssueModal() {
    issueController?.abort(); issueController = null;
    setAuxModalOpen(issueModal, false);
    if (issueRemark) issueRemark.value = '';
    if (issueError) { issueError.hidden = true; issueError.textContent = ''; }
  }
  function openIssueModal() {
    if (!original || !issueModal) return;
    const mode = original.can_resolve_stock_issue ? 'resolve' : 'flag';
    const blockedAllocated = Number(original.flag_blocked_allocated_qty || 0);
    const blockedOnHold = Number(original.flag_blocked_on_hold_qty || 0);
    const blocked = mode === 'flag' && (blockedAllocated > 0 || blockedOnHold > 0);
    document.getElementById('inventoryIssueItem').textContent = `${original.item_name || '—'}${original.item_code ? ` · ${original.item_code}` : ''}`;
    document.getElementById('inventoryIssueBatch').textContent = original.batch || '—';
    document.getElementById('inventoryIssueOnHand').textContent = formatQty(Number(original.remaining_qty || 0));
    document.getElementById('inventoryIssueCurrentStatus').textContent = original.stock_issue_label || 'No Issue';
    if (issueError) { issueError.hidden = true; issueError.textContent = ''; }
    if (flagBlockedPanel) flagBlockedPanel.hidden = !blocked;
    if (issueRemarkField) issueRemarkField.hidden = blocked;
    if (issueConfirm) issueConfirm.hidden = blocked;
    if (issueCancelButton) issueCancelButton.textContent = blocked ? 'Close' : 'Cancel';
    if (blocked) {
      if (issueModalTitle) issueModalTitle.textContent = 'CANNOT FLAG THIS STOCK';
      if (flagBlockedAllocated) { flagBlockedAllocated.hidden = blockedAllocated <= 0; flagBlockedAllocated.querySelector('strong').textContent = formatQty(blockedAllocated); }
      if (flagBlockedOnHold) { flagBlockedOnHold.hidden = blockedOnHold <= 0; flagBlockedOnHold.querySelector('strong').textContent = formatQty(blockedOnHold); }
      if (flagBlockedMessage) {
        flagBlockedMessage.textContent = blockedAllocated > 0 && blockedOnHold > 0
          ? `This Batch currently has ${formatQty(blockedAllocated)} pcs booked and ${formatQty(blockedOnHold)} pcs on hold. Cancel or release these quantities before flagging this stock.`
          : blockedAllocated > 0
            ? `This Batch currently has ${formatQty(blockedAllocated)} pcs booked. Cancel or release the active booking before flagging this stock.`
            : `This Batch currently has ${formatQty(blockedOnHold)} pcs on hold. Cancel or release the active hold before flagging this stock.`;
      }
      if (flagViewAllocated) flagViewAllocated.hidden = !(blockedAllocated > 0 && original.allocated_breakdown_url);
      if (flagViewOnHold) flagViewOnHold.hidden = !(blockedOnHold > 0 && original.on_hold_breakdown_url);
      setAuxModalOpen(issueModal, true);
      return;
    }
    if (mode === 'flag' && !original.can_flag_stock_issue) return showError('This stock lot cannot be flagged.');
    if (issueModalTitle) issueModalTitle.textContent = mode === 'resolve' ? 'RESOLVE STOCK ISSUE?' : 'FLAG STOCK AS ISSUE?';
    if (issueRemarkLabel) issueRemarkLabel.textContent = mode === 'resolve' ? 'Resolution Remark *' : 'Issue Reason *';
    if (issueConfirm) { issueConfirm.hidden = false; issueConfirm.textContent = mode === 'resolve' ? 'Resolve Issue' : 'Flag Stock'; issueConfirm.classList.toggle('btn-danger', mode === 'flag'); issueConfirm.classList.toggle('btn-primary', mode === 'resolve'); issueConfirm.dataset.issueMode = mode; }
    if (issueRemark) issueRemark.value = '';
    setAuxModalOpen(issueModal, true); issueRemark?.focus();
  }
  async function confirmIssueAction() {
    const mode = issueConfirm?.dataset.issueMode || 'flag';
    const remark = issueRemark?.value.trim() || '';
    if (!remark) { if (issueError) { issueError.textContent = mode === 'resolve' ? 'Resolution Remark is required.' : 'Issue Reason is required.'; issueError.hidden = false; } return; }
    const endpoint = mode === 'resolve' ? original?.stock_issue_resolve_url : original?.stock_issue_flag_url;
    if (!endpoint) return;
    if (issueConfirm) { issueConfirm.disabled = true; issueConfirm.textContent = mode === 'resolve' ? 'Resolving…' : 'Flagging…'; }
    issueController?.abort(); issueController = new AbortController(); const controller = issueController; const timeout = window.setTimeout(() => controller.abort(), 12000);
    try {
      const response = await fetch(endpoint, { method:'POST', credentials:'same-origin', cache:'no-store', headers:{Accept:'application/json','Content-Type':'application/json','X-CSRFToken':csrfToken}, body:JSON.stringify(mode === 'resolve' ? {remark} : {reason:remark}), signal:controller.signal });
      const data = await response.json().catch(() => ({}));
      if (!response.ok || !data?.ok || !data?.inventory) throw new Error(data?.message || `Unable to ${mode === 'resolve' ? 'resolve' : 'flag'} stock (HTTP ${response.status}).`);
      original = structuredClone(data.inventory); fill(original); updateRow(data.inventory); closeIssueModal();
      window.erpPhase4?.toast?.(data.message || (mode === 'resolve' ? 'Stock issue resolved.' : 'Stock flagged as issue.'));
    } catch (error) {
      if (issueError) { issueError.textContent = error?.name === 'AbortError' ? 'Stock issue update took too long. Please try again.' : (error?.message || 'Unable to update stock issue.'); issueError.hidden = false; }
    } finally { window.clearTimeout(timeout); if (issueController === controller) issueController = null; if (issueConfirm) { issueConfirm.disabled = false; issueConfirm.textContent = mode === 'resolve' ? 'Resolve Issue' : 'Flag Stock'; } }
  }


  const modalItemLookup = attachLookup({ input: itemCode, hidden: itemId, results: itemResults, endpoint: modal.dataset.itemLookupUrl, type: 'item', companion: itemName, enabled: () => false });
  const modalRepaint = () => {
    if (allocationQtyHeader) allocationQtyHeader.textContent = 'On Hand Quantity';
    if (allocationSecondLabel) allocationSecondLabel.textContent = 'Transfer Out';
    if (allocationThirdLabel) allocationThirdLabel.textContent = 'Location Total';
    const fourthLabel = document.getElementById('modalAllocationFourthLabel');
    const fourthValue = document.getElementById('modalAllocationCurrentRemaining');
    if (fourthLabel) fourthLabel.textContent = 'On Hand';
    if (storageHelp) storageHelp.textContent = 'Storage Locations and all stock quantities are read-only. Inventory Edit corrects Batch, MFG Date and EXP Date only.';
    if (allocationMessage) { allocationMessage.hidden = true; allocationMessage.textContent = ''; allocationMessage.classList.remove('is-valid', 'is-invalid'); }

    const received = Number(original?.received_qty || 0);
    const transferred = Number(original?.transferred_out_qty || 0);
    const returned = Number(original?.returned_qty || 0);
    const remaining = Number(original?.remaining_qty || 0);
    const allocated = Number(original?.allocated_qty || 0);
    const available = Number(original?.available_qty || 0);
    const locationTotal = (original?.allocations || []).reduce((sum, row) => sum + Number(String(row.quantity || 0).replace(/,/g, '')), 0);
    const receivedEl = document.getElementById('modalAllocationReceived');
    const transferredEl = document.getElementById('modalAllocationAllocated');
    const locationTotalEl = document.getElementById('modalAllocationRemaining');
    if (receivedEl) receivedEl.textContent = formatQty(received);
    if (transferredEl) transferredEl.textContent = formatQty(transferred);
    const returnedEl = document.getElementById('modalAllocationReturned');
    if (returnedEl) returnedEl.textContent = formatQty(returned);
    if (locationTotalEl) locationTotalEl.textContent = formatQty(locationTotal);
    if (fourthValue) fourthValue.textContent = formatQty(remaining);
    if (transferredQty) transferredQty.value = formatQty(transferred);
    if (returnedQty) returnedQty.value = formatQty(returned);
    if (remainingQty) remainingQty.value = formatQty(remaining);
    if (allocatedQty) allocatedQty.value = formatQty(Number(original?.booking_allocated_qty || 0));
    const onHoldField = document.getElementById('modalInventoryOnHoldFieldQty');
    if (onHoldField) onHoldField.value = formatQty(Number(original?.on_hold_qty || 0));
    const warehouseHeldField = document.getElementById('modalInventoryWarehouseHeldQty');
    if (warehouseHeldField) warehouseHeldField.value = formatQty(original?.held_stock_qty || 0);
    if (availableQty) availableQty.value = formatQty(available);

    const reconciled = locationTotal === remaining && Math.max(0, received - transferred + returned) === remaining;
    if (!reconciled && allocationMessage) {
      allocationMessage.textContent = 'Inventory balance reconciliation requires review. Current locations, Transfer Out and receipt totals do not match.';
      allocationMessage.classList.add('is-invalid');
      allocationMessage.hidden = false;
    }
    return { exact: reconciled, received: BigInt(received || 0), allocated: BigInt(locationTotal || 0), remaining: BigInt(remaining || 0) };
  };

  function clearError() { if (errorBox) { errorBox.hidden = true; errorBox.textContent = ''; } }
  function showError(message) { if (errorBox) { errorBox.textContent = message || 'Unable to complete this action.'; errorBox.hidden = false; } }
  function setStockStatus(removed, label = '') {
    if (!stockStatus) return;
    stockStatus.textContent = removed ? 'Stock Removed' : (label || 'Available');
    stockStatus.classList.toggle('active', !removed);
    stockStatus.classList.toggle('inactive', removed);
  }
  function fillRemovalInfo(data) {
    setStockStatus(Boolean(data.stock_removed), data.stock_status || 'Available');
    if (!removalInfo) return;
    removalInfo.hidden = !data.removal;
    if (!data.removal) return;
    document.getElementById('modalInventoryRemovalRef').textContent = data.removal.removal_ref || '—';
    document.getElementById('modalInventoryRemovedQty').textContent = formatQty(Number(data.removal.quantity_removed || 0));
    document.getElementById('modalInventoryRemovedBy').textContent = data.removal.removed_by || '—';
    document.getElementById('modalInventoryRemovedAt').textContent = data.removal.removed_at || '—';
    document.getElementById('modalInventoryRemovalReason').textContent = data.removal.reason || '—';
  }
  function renderModalAllocations(rows, editable = false) {
    allocationContainer.innerHTML = '';
    (rows || []).forEach((allocation) => {
      const row = buildAllocationRow({ container: allocationContainer, endpoint: modal.dataset.locationLookupUrl, data: allocation, editable, names: false, onChange: modalRepaint });
      const existingAction = row.querySelector('.allocation-remove');
      if (existingAction && original?.can_edit) {
        const relocate = document.createElement('button');
        relocate.type = 'button';
        relocate.className = 'btn btn-secondary inventory-relocate-allocation';
        relocate.textContent = 'Relocate';
        relocate.disabled = !allocation.can_relocate;
        relocate.title = allocation.can_relocate ? 'Relocate this exact physical stock to another active location' : (allocation.relocation_blocked_message || 'This stock cannot be relocated.');
        relocate.addEventListener('click', () => openInventoryRelocation(allocation));
        existingAction.replaceWith(relocate);
      }
    });
    modalRepaint();
  }
  function fill(data) {
    document.getElementById('modalInventoryRef').textContent = data.inventory_ref || '—';
    modalItemLookup.setSelected({ id: data.item_id, item_code: data.item_code, item_name: data.item_name });
    batch.value = data.batch || ''; qty.value = data.received_qty ?? ''; mfg.value = data.mfg_date || ''; exp.value = data.exp_date || '';
    if (transferredQty) transferredQty.value = formatQty(Number(data.transferred_out_qty || 0));
    if (returnedQty) returnedQty.value = formatQty(Number(data.returned_qty || 0));
    if (remainingQty) remainingQty.value = formatQty(Number(data.remaining_qty || 0));
    if (allocatedQty) allocatedQty.value = formatQty(Number(data.booking_allocated_qty || 0));
    const onHoldField = document.getElementById('modalInventoryOnHoldFieldQty');
    if (onHoldField) onHoldField.value = formatQty(Number(data.on_hold_qty || 0));
    const warehouseHeldField = document.getElementById('modalInventoryWarehouseHeldQty');
    if (warehouseHeldField) warehouseHeldField.value = formatQty(data.held_stock_qty || 0);
    if (availableQty) availableQty.value = formatQty(Number(data.available_qty || 0));
    renderModalAllocations(data.allocations || [], false);
    document.getElementById('modalInventoryCreated').textContent = data.created_at || '—';
    document.getElementById('modalInventoryUpdated').textContent = data.updated_at || '—';
    document.getElementById('modalInventoryCreatedBy').textContent = data.created_by || '—';
    document.getElementById('modalInventoryPoRef').textContent = data.po_ref || '';
    if (movementHistoryButton) { movementHistoryButton.href = data.movement_history_url || '#'; movementHistoryButton.hidden = !data.movement_history_url; }
    document.getElementById('modalInventoryShipmentRef').textContent = data.shipment_ref || '—';
    document.getElementById('modalInventoryDispatchRef').textContent = data.dispatch_ref || '—';
    const warehouseRef = document.getElementById('modalInventoryWarehouseReceiptRef'); if (warehouseRef) warehouseRef.textContent = data.warehouse_receipt_ref || '—';
    const damageRecorded = document.getElementById('modalInventoryDamageRecorded'); if (damageRecorded) damageRecorded.textContent = data.damage_report_ref ? `YES · ${Number(data.damage_qty || 0).toLocaleString()} damaged` : 'NO';
    const damageRef = document.getElementById('modalInventoryDamageRef'); if (damageRef) damageRef.textContent = data.damage_report_ref || '—';
    if (sfdaStatus) { sfdaStatus.textContent = data.sfda_status_label || 'Not Specified'; sfdaStatus.classList.toggle('active', data.sfda_status === 'CLEARED'); sfdaStatus.classList.toggle('warning', data.sfda_status === 'PENDING'); }
    if (bookingAllocatedQty) bookingAllocatedQty.textContent = formatQty(Number(data.booking_allocated_qty || 0));
    if (onHoldQty) onHoldQty.textContent = formatQty(Number(data.held_stock_qty || 0));
    if (viewAllocatedButton) viewAllocatedButton.hidden = !(Number(data.booking_allocated_qty || 0) > 0 && data.allocated_breakdown_url);
    if (viewOnHoldButton) viewOnHoldButton.hidden = !(Number(data.on_hold_qty || 0) > 0 && data.on_hold_breakdown_url);
    if (issueStatus) {
      issueStatus.textContent = data.stock_issue_label || 'No Issue';
      issueStatus.classList.toggle('warning', data.stock_issue_status === 'ACTIVE');
      issueStatus.classList.toggle('active', data.stock_issue_status === 'RESOLVED' || data.stock_issue_status === 'CLEAR');
    }
    if (issueReason) issueReason.textContent = data.stock_issue_reason || '—';
    if (issueSection) issueSection.hidden = !(data.can_flag_stock_issue || data.can_resolve_stock_issue);
    if (issueAction) {
      const resolving = Boolean(data.can_resolve_stock_issue);
      issueAction.textContent = resolving ? 'Resolve Issue' : 'Flag Batch / Stock';
      issueAction.classList.toggle('btn-danger', !resolving);
      issueAction.classList.toggle('btn-secondary', resolving);
      issueAction.dataset.issueMode = resolving ? 'resolve' : 'flag';
    }
    if (issueActionLabel) issueActionLabel.textContent = data.can_resolve_stock_issue ? 'Active stock issue' : 'No active issue';
    if (issueActionHelp) issueActionHelp.textContent = data.can_resolve_stock_issue ? 'Resolving the issue does not change SFDA status. Availability still follows all remaining stock restrictions.' : 'Flagging applies to every location split of this exact Inventory receipt only.';
    if (sfdaClearSection) sfdaClearSection.hidden = !data.can_mark_sfda_cleared;
    fillRemovalInfo(data);
    
  }
  function clearInventoryRelocationError() {
    if (inventoryRelocationError) { inventoryRelocationError.hidden = true; inventoryRelocationError.textContent = ''; }
  }
  function showInventoryRelocationError(message) {
    if (inventoryRelocationError) { inventoryRelocationError.textContent = message || 'Unable to relocate Inventory.'; inventoryRelocationError.hidden = false; }
  }
  function clearInventoryRelocationResults() {
    if (!inventoryRelocationLocationResults) return;
    inventoryRelocationLocationResults.innerHTML = '';
    inventoryRelocationLocationResults.hidden = true;
  }
  function clearInventoryRelocationDestination() {
    inventoryRelocationDestination = null;
    if (inventoryRelocationSelected) inventoryRelocationSelected.hidden = true;
    if (inventoryRelocationTo) inventoryRelocationTo.textContent = '—';
    if (confirmInventoryRelocation) confirmInventoryRelocation.disabled = true;
  }
  function closeInventoryRelocation() {
    if (inventoryRelocationBusy) return;
    inventoryRelocationSearchController?.abort(); inventoryRelocationSearchController = null;
    inventoryRelocationController?.abort(); inventoryRelocationController = null;
    setAuxModalOpen(inventoryRelocationModal, false);
    inventoryRelocationSource = null;
    clearInventoryRelocationDestination();
    clearInventoryRelocationResults();
    clearInventoryRelocationError();
    if (inventoryRelocationLocationInput) inventoryRelocationLocationInput.value = '';
    if (inventoryRelocationReason) inventoryRelocationReason.value = '';
    if (inventoryRelocationLocationFind) { inventoryRelocationLocationFind.disabled = false; inventoryRelocationLocationFind.textContent = 'Find'; }
  }
  function selectInventoryRelocationDestination(entry) {
    if (!inventoryRelocationSource || !entry?.id) return;
    if (String(entry.id) === String(inventoryRelocationSource.location_id)) {
      clearInventoryRelocationDestination();
      showInventoryRelocationError('Select a different destination location.');
      return;
    }
    inventoryRelocationDestination = entry;
    clearInventoryRelocationResults();
    clearInventoryRelocationError();
    if (inventoryRelocationLocationInput) inventoryRelocationLocationInput.value = entry.label || '';
    if (inventoryRelocationTo) inventoryRelocationTo.textContent = entry.label || '—';
    if (inventoryRelocationSelected) inventoryRelocationSelected.hidden = false;
    if (confirmInventoryRelocation) confirmInventoryRelocation.disabled = false;
  }
  function renderInventoryRelocationResults(rows) {
    if (!inventoryRelocationLocationResults) return;
    inventoryRelocationLocationResults.innerHTML = '';
    (rows || []).forEach((entry) => {
      const button = document.createElement('button');
      button.type = 'button';
      const label = document.createElement('strong'); label.textContent = entry.label || 'Location';
      const meta = document.createElement('small'); meta.textContent = `${formatQty(entry.current_qty || 0)} pcs currently`;
      button.append(label, meta);
      button.addEventListener('click', () => selectInventoryRelocationDestination(entry));
      inventoryRelocationLocationResults.appendChild(button);
    });
    inventoryRelocationLocationResults.hidden = !(rows || []).length;
  }
  async function searchInventoryRelocationLocations(page, query) {
    if (!inventoryRelocationSource || !inventoryRelocationLocationInput) return;
    const endpoint = modal.dataset.locationLookupUrl || '';
    if (!endpoint) return showInventoryRelocationError('Location search is unavailable.');
    clearInventoryRelocationError();
    clearInventoryRelocationResults();
    inventoryRelocationSearchController?.abort();
    inventoryRelocationSearchController = new AbortController();
    const controller = inventoryRelocationSearchController;
    if (inventoryRelocationLocationFind) { inventoryRelocationLocationFind.disabled = true; inventoryRelocationLocationFind.textContent = 'Finding…'; }
    try {
      const params = new URLSearchParams({
        q: query, page: String(page),
        warehouse_id: String(inventoryRelocationSource.warehouse_id || ''),
        source_location_id: String(inventoryRelocationSource.location_id || ''),
        relocation: '1',
        // Occupied active shelves are valid relocation destinations.
      });
      const separator = endpoint.includes('?') ? '&' : '?';
      const response = await fetch(`${endpoint}${separator}${params.toString()}`, {credentials:'same-origin', cache:'no-store', headers:{Accept:'application/json'}, signal:controller.signal});
      const data = await response.json().catch(() => ({}));
      if (!response.ok || !data?.ok) throw new Error(data?.message || `Location search failed (HTTP ${response.status}).`);
      if (controller !== inventoryRelocationSearchController || !inventoryRelocationSource || query !== inventoryRelocationLocationInput.value.trim()) return;
      const rows = Array.isArray(data.results) ? data.results : [];
      if (!rows.length) return showInventoryRelocationError(data.message || 'Location not found.');
      const exact = data.exact_match_id ? rows.find((row) => String(row.id) === String(data.exact_match_id)) : null;
      if (exact) return selectInventoryRelocationDestination(exact);
      renderInventoryRelocationResults(rows);
      window.ApexLocationPicker.pages(inventoryRelocationLocationResults, data, target => searchInventoryRelocationLocations(target, query));
    } catch (error) {
      if (controller === inventoryRelocationSearchController && error?.name !== 'AbortError') showInventoryRelocationError(error?.message || 'Unable to search active locations.');
    } finally {
      if (inventoryRelocationSearchController === controller) inventoryRelocationSearchController = null;
      if (inventoryRelocationLocationFind) { inventoryRelocationLocationFind.disabled = false; inventoryRelocationLocationFind.textContent = 'Find'; }
    }
  }
  function openInventoryRelocation(allocation) {
    clearError();
    if (!original?.can_edit || !inventoryRelocationModal) return showError('Inventory Edit permission is required to relocate stock.');
    if (!allocation?.can_relocate) return showError(allocation?.relocation_blocked_message || 'This stock cannot be relocated.');
    inventoryRelocationSource = {...allocation};
    clearInventoryRelocationDestination();
    clearInventoryRelocationResults();
    clearInventoryRelocationError();
    if (inventoryRelocationItem) inventoryRelocationItem.textContent = `${original.item_code || ''}${original.item_name ? ` — ${original.item_name}` : ''}`;
    if (inventoryRelocationBatch) inventoryRelocationBatch.textContent = original.batch || '—';
    if (!inventoryRelocationQuantity) return showInventoryRelocationError('Relocation controls need a refresh. Reload the page.');
    try { inventoryRelocationQuantity.setSource(allocation.quantity || 0); }
    catch (error) { return showInventoryRelocationError(error.message); }
    if (inventoryRelocationFrom) inventoryRelocationFrom.textContent = allocation.location_label || '—';
    if (inventoryRelocationLocationInput) inventoryRelocationLocationInput.value = '';
    if (inventoryRelocationReason) inventoryRelocationReason.value = '';
    setAuxModalOpen(inventoryRelocationModal, true);
    inventoryRelocationLocationInput?.focus();
  }
  async function submitInventoryRelocation() {
    if (inventoryRelocationBusy || !inventoryRelocationSource || !inventoryRelocationDestination || !original?.relocate_url) return;
    const reason = inventoryRelocationReason?.value.trim() || '';
    if (!reason) { showInventoryRelocationError('Relocation Reason is required.'); inventoryRelocationReason?.focus(); return; }
    let quantityRequest;
    try {
      if (!inventoryRelocationQuantity) throw new Error('Relocation controls need a refresh.');
      quantityRequest = inventoryRelocationQuantity.request({
        allocation: String(inventoryRelocationSource.id), destination: String(inventoryRelocationDestination.id),
        source: String(inventoryRelocationSource.location_id), warehouse: String(inventoryRelocationSource.warehouse_id), reason,
      });
    } catch (error) { showInventoryRelocationError(error.message); inventoryRelocationQty?.focus(); return; }
    inventoryRelocationBusy = true;
    if (confirmInventoryRelocation) { confirmInventoryRelocation.disabled = true; confirmInventoryRelocation.textContent = 'Relocating…'; }
    inventoryRelocationController?.abort();
    inventoryRelocationController = new AbortController();
    const controller = inventoryRelocationController;
    let committed = false;
    try {
      const response = await fetch(original.relocate_url, {
        method:'POST', credentials:'same-origin', cache:'no-store',
        headers:{Accept:'application/json','Content-Type':'application/json','X-CSRFToken':csrfToken},
        body:JSON.stringify({
          inventory_allocation_id:String(inventoryRelocationSource.id),
          source_location_id:String(inventoryRelocationSource.location_id),
          destination_location_id:String(inventoryRelocationDestination.id),
          warehouse_id:String(inventoryRelocationSource.warehouse_id),
          ...quantityRequest,
          reason,
        }),
        signal:controller.signal,
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok || !data?.ok) throw new Error(data?.message || `Unable to relocate Inventory (HTTP ${response.status}).`);
      committed = true;
      inventoryRelocationBusy = false;
      closeInventoryRelocation();
      if (data.refresh_required) window.erpPhase4?.toast?.('Relocation saved. Refresh Inventory to update its displayed quantities.');
      if (data.inventory) { original = structuredClone(data.inventory); fill(original); updateRow(original); }
      window.erpPhase4?.toast?.(data.message || 'Inventory relocated successfully.');
    } catch (error) {
      if (committed) {
        window.erpPhase4?.toast?.('Relocation saved. Refresh Inventory to update its displayed quantities.');
      } else if (error?.name !== 'AbortError') {
        showInventoryRelocationError(error?.message || 'The relocation result could not be confirmed. Retry this same confirmation to safely check its result.');
      }
    } finally {
      inventoryRelocationBusy = false;
      if (inventoryRelocationController === controller) inventoryRelocationController = null;
      if (confirmInventoryRelocation) { confirmInventoryRelocation.disabled = !inventoryRelocationDestination; confirmInventoryRelocation.textContent = 'Confirm Relocation'; }
    }
  }

  function setEditMode(enabled) {
    const editing = Boolean(original?.can_edit && enabled);
    if (enableEdit) enableEdit.checked = editing;
    editableTop.forEach((input) => { input.readOnly = !editing; input.classList.toggle('is-editable', editing); });
    // Item, Received Quantity, Location and allocation quantities always remain read-only.
    if (itemCode) itemCode.readOnly = true;
    if (qty) qty.readOnly = true;
    allocationContainer.querySelectorAll('[data-allocation-row]').forEach((row) => {
      row.querySelector('.allocation-location-search').readOnly = true;
      row.querySelector('.allocation-quantity').readOnly = true;
      const removeAction = row.querySelector('.allocation-remove');
      if (removeAction) removeAction.hidden = true;
    });
    if (addModalAllocation) addModalAllocation.hidden = true;
    if (editBadge) editBadge.hidden = !editing;
    if (saveButton) saveButton.hidden = !editing;
    if (cancelButton) cancelButton.hidden = !editing;
    if (editReasonSection) editReasonSection.hidden = !editing;
    if (editReason && !editing) editReason.value = '';
    
    if (form) form.classList.toggle('editing', editing);
    modalRepaint();
  }
  function closeModal() {
    detailsController?.abort(); saveController?.abort();  issueController?.abort(); breakdownController?.abort();
    if (inventoryRelocationModal?.classList.contains('open')) closeInventoryRelocation();
    detailsController = null; saveController = null;  issueController = null; breakdownController = null;
    modal.classList.remove('open'); modal.setAttribute('aria-hidden', 'true'); document.body.classList.remove('modal-open');
    if (loading) loading.hidden = true; if (form) form.hidden = true; if (editControls) editControls.hidden = true;  if (sfdaClearSection) sfdaClearSection.hidden = true; if (issueSection) issueSection.hidden = true;
    setEditMode(false);  clearError(); original = null; updateUrl = null;  allocationContainer.innerHTML = ''; if (movementHistoryButton) { movementHistoryButton.hidden = true; movementHistoryButton.href = '#'; }
  }
  // Reuse the same live modal even when this exact receipt is on another page.
  document.addEventListener('apex:inspect-receipt',event=>{
    const key=String(event.detail?.id||'');
    const control=document.querySelector('.inventory-details-trigger[data-inventory-id]');
    if(!control||!/^\d{1,19}$/.test(key))return;
    const dataset={inventoryId:key};
    for(const field of ['detailsUrl','updateUrl']){
      const endpoint=new URL(control.dataset[field],location.href);
      endpoint.pathname=endpoint.pathname.replace('/'+control.dataset.inventoryId+'/', '/'+key+'/');
      dataset[field]=endpoint.href;
    }
    openInventory({dataset});
  });
  async function openInventory(button) {
    updateUrl = button.dataset.updateUrl; 
    modal.classList.add('open'); modal.setAttribute('aria-hidden', 'false'); document.body.classList.add('modal-open');
    clearError();  if (form) form.hidden = true; if (loading) loading.hidden = false; if (editControls) editControls.hidden = true;  if (sfdaClearSection) sfdaClearSection.hidden = true; if (issueSection) issueSection.hidden = true; setEditMode(false);
    detailsController?.abort(); detailsController = new AbortController(); const controller = detailsController; const timeout = window.setTimeout(() => controller.abort(), 12000);
    try {
      const response = await fetch(button.dataset.detailsUrl, { credentials: 'same-origin', cache: 'no-store', headers: { Accept: 'application/json' }, signal: controller.signal });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.message || `Unable to load Inventory details (HTTP ${response.status}).`);
      if (!data?.ok || !data?.inventory) throw new Error(data?.message || 'Unable to load Inventory details.');
      original = structuredClone(data.inventory); fill(original);
      modal.querySelectorAll('.apex-workflow').forEach(el=>el.remove());window.ApexWorkflow?.mount(form,data.workflow);
      if (editControls) {
        editControls.hidden = !original.can_edit;
        editControls.title = original.can_edit ? '' : (original.edit_unavailable_reason || '');
      }
      const rowButton = document.querySelector(`.inventory-details-trigger[data-inventory-id="${CSS.escape(String(original.id))}"]`);
      if (rowButton && original.edit_unavailable_reason) rowButton.title = `View only — ${original.edit_unavailable_reason}`;
      if (form) form.hidden = false;
      setEditMode(false);
    } catch (error) {
      if (error?.name === 'AbortError') showError('Inventory details took too long to load. Close this popup and try again.');
      else showError(error?.message || 'Unable to load Inventory details.');
    } finally { window.clearTimeout(timeout); if (detailsController === controller) detailsController = null; if (loading) loading.hidden = true; }
  }
  function updateRow(data) {
    const row = document.querySelector(`[data-inventory-row="${CSS.escape(String(data.id))}"]`); if (!row) return;
    const values = { inventory_ref: data.inventory_ref, item_code: data.item_code, item_name: data.item_name, batch: data.batch, remaining_qty: data.remaining_qty, booking_allocated_qty: data.booking_allocated_qty, on_hold_qty: data.on_hold_qty, held_stock_qty: data.held_stock_qty, available_qty: data.available_qty, storage_summary: data.storage_summary, mfg_date: data.mfg_date, exp_date: data.exp_date };
    Object.entries(values).forEach(([key, value]) => { const cell = row.querySelector(`[data-inventory-field="${key}"]`); if (cell) { let shown = value ?? ''; if (['remaining_qty','booking_allocated_qty','on_hold_qty','held_stock_qty','available_qty'].includes(key) && value !== null && value !== undefined && value !== '') shown = Number(value).toLocaleString('en-US'); if (key === 'exp_date' && value) shown = window.ApexDates?.format(value) || value; cell.textContent = shown; if (key === 'storage_summary') cell.title = data.storage_tooltip || ''; else if (cell.classList.contains('table-clamp')) cell.title = value ?? ''; } });
    const sfdaCell = row.querySelector('[data-inventory-field="sfda_status_label"]');
    if (sfdaCell) { sfdaCell.textContent = data.sfda_status_label || 'Not Specified'; sfdaCell.classList.toggle('active', data.sfda_status === 'CLEARED'); sfdaCell.classList.toggle('warning', data.sfda_status === 'PENDING'); }
    const flagCell = row.querySelector('[data-inventory-flag-status-cell]');
    if (flagCell) {
      const status = String(data.stock_issue_status || 'CLEAR').toUpperCase();
      flagCell.innerHTML = status === 'ACTIVE'
        ? '<span class="status-badge warning" data-inventory-field="stock_issue_label">ISSUE</span>'
        : status === 'RESOLVED'
          ? '<span class="status-badge neutral" data-inventory-field="stock_issue_label">RESOLVED</span>'
          : '<span class="cell-secondary" data-inventory-field="stock_issue_label">—</span>';
    }
    const status = row.querySelector('[data-inventory-field="stock_status"]');
    if (status) { status.textContent = data.stock_status || 'Available'; status.classList.toggle('active', !data.stock_removed); status.classList.toggle('inactive', Boolean(data.stock_removed)); }
  }
  function collectModalAllocations() {
    return [...allocationContainer.querySelectorAll('[data-allocation-row]')].map((row) => ({ location_id: row.querySelector('.allocation-location-id')?.value || '', quantity: row.querySelector('.allocation-quantity')?.value || '' }));
  }
  async function saveInventory() {
    clearError();
    if (!original?.can_edit || !enableEdit?.checked) return showError('Enable Edit before saving changes.');
    if (!form?.reportValidity()) return;
    const reason = editReason?.value.trim() || '';
    if (!reason) return showError('Reason for Edit is required.');
    const payload = { batch: batch.value, mfg_date: mfg.value, exp_date: exp.value, edit_reason: reason, edit_enabled: true };
    if (saveButton) { saveButton.disabled = true; saveButton.textContent = 'Saving…'; }
    saveController?.abort(); saveController = new AbortController(); const controller = saveController; const timeout = window.setTimeout(() => controller.abort(), 12000);
    try {
      const response = await fetch(updateUrl, { method: 'POST', credentials: 'same-origin', cache: 'no-store', headers: { Accept: 'application/json', 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken }, body: JSON.stringify(payload), signal: controller.signal });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.message || `Unable to save Inventory receipt (HTTP ${response.status}).`);
      if (!data?.ok || !data?.inventory) throw new Error(data?.message || 'Unable to save Inventory receipt.');
      updateRow(data.inventory); closeModal();
      window.erpPhase4?.toast?.(data.message || 'Inventory receipt updated successfully.');
    } catch (error) {
      if (error?.name === 'AbortError') showError('Saving took too long. Please try again.'); else showError(error?.message || 'Unable to save Inventory receipt.');
    } finally { window.clearTimeout(timeout); if (saveController === controller) saveController = null; if (saveButton) { saveButton.disabled = false; saveButton.textContent = 'Save Changes'; } }
  }
  function setSfdaClearModalOpen(open) {
    if (!sfdaClearModal) return;
    sfdaClearModal.classList.toggle('open', Boolean(open));
    sfdaClearModal.setAttribute('aria-hidden', open ? 'false' : 'true');
    document.body.classList.toggle('modal-open', Boolean(document.querySelector('.erp-modal.open')));
  }
  function closeSfdaClearModal() {
    if (!sfdaClearModal) return;
    setSfdaClearModalOpen(false);
    if (sfdaClearRemark) sfdaClearRemark.value = '';
    if (sfdaClearError) { sfdaClearError.hidden = true; sfdaClearError.textContent = ''; }
  }
  function openSfdaClearModal() {
    clearError();
    if (!original?.can_mark_sfda_cleared || !sfdaClearModal) return showError('Only SFDA Pending stock can be marked SFDA Cleared.');
    const itemEl = document.getElementById('sfdaClearItem');
    const batchEl = document.getElementById('sfdaClearBatch');
    if (itemEl) itemEl.textContent = `${original.item_name || '—'}${original.item_code ? ` · ${original.item_code}` : ''}`;
    if (batchEl) batchEl.textContent = original.batch || '—';
    if (sfdaClearRemark) sfdaClearRemark.value = '';
    if (sfdaClearError) { sfdaClearError.hidden = true; sfdaClearError.textContent = ''; }
    setSfdaClearModalOpen(true);
    sfdaClearRemark?.focus();
  }
  async function confirmSfdaClearance() {
    const remark = sfdaClearRemark?.value.trim() || '';
    if (!remark) {
      if (sfdaClearError) { sfdaClearError.textContent = 'SFDA Clearance Remark / Reference is required.'; sfdaClearError.hidden = false; }
      return;
    }
    const endpoint = original?.sfda_clear_url || (original?.id ? `/inventory/${original.id}/sfda/clear` : '');
    if (!endpoint) return;
    if (sfdaClearConfirm) { sfdaClearConfirm.disabled = true; sfdaClearConfirm.textContent = 'Confirming…'; }
    sfdaClearController?.abort();
    sfdaClearController = new AbortController();
    const controller = sfdaClearController;
    const timeout = window.setTimeout(() => controller.abort(), 12000);
    try {
      const response = await fetch(endpoint, {
        method: 'POST', credentials: 'same-origin', cache: 'no-store',
        headers: { Accept: 'application/json', 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken },
        body: JSON.stringify({ remark_reference: remark }), signal: controller.signal,
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok || !data?.ok || !data?.inventory) throw new Error(data?.message || `Unable to mark SFDA Cleared (HTTP ${response.status}).`);
      original = structuredClone(data.inventory);
      fill(original);
      updateRow(data.inventory);
      closeSfdaClearModal();
      window.erpPhase4?.toast?.(data.message || 'SFDA status updated successfully.');
    } catch (error) {
      if (sfdaClearError) {
        sfdaClearError.textContent = error?.name === 'AbortError' ? 'SFDA clearance took too long. Please try again.' : (error?.message || 'Unable to mark SFDA Cleared.');
        sfdaClearError.hidden = false;
      }
    } finally {
      window.clearTimeout(timeout);
      if (sfdaClearController === controller) sfdaClearController = null;
      if (sfdaClearConfirm) { sfdaClearConfirm.disabled = false; sfdaClearConfirm.textContent = 'Confirm'; }
    }
  }
  addModalAllocation?.addEventListener('click', () => buildAllocationRow({ container: allocationContainer, endpoint: modal.dataset.locationLookupUrl, editable: true, names: false, onChange: modalRepaint }));
  document.addEventListener('click', (event) => {
    const button = event.target.closest('.inventory-details-trigger');
    if (!button) return;
    event.preventDefault();
    openInventory(button);
  });
  modal.querySelectorAll('[data-inventory-modal-close]').forEach((button) => button.addEventListener('click', closeModal));
  enableEdit?.addEventListener('change', () => { clearError(); if (enableEdit.checked) setEditMode(true); else { if (original) fill(original); setEditMode(false); } });
  cancelButton?.addEventListener('click', closeModal); saveButton?.addEventListener('click', saveInventory);
  sfdaClearButton?.addEventListener('click', openSfdaClearModal); sfdaClearConfirm?.addEventListener('click', confirmSfdaClearance); sfdaClearModal?.querySelectorAll('[data-sfda-clear-close]').forEach((button)=>button.addEventListener('click', closeSfdaClearModal));
  viewAllocatedButton?.addEventListener('click', () => openBreakdown('allocated')); viewOnHoldButton?.addEventListener('click', () => openBreakdown('on_hold')); breakdownModal?.querySelectorAll('[data-inventory-breakdown-close]').forEach((button)=>button.addEventListener('click', closeBreakdownModal));
  issueAction?.addEventListener('click', openIssueModal); flagViewAllocated?.addEventListener('click',()=>{closeIssueModal();openBreakdown('allocated');}); flagViewOnHold?.addEventListener('click',()=>{closeIssueModal();openBreakdown('on_hold');}); issueConfirm?.addEventListener('click', confirmIssueAction); issueModal?.querySelectorAll('[data-inventory-issue-close]').forEach((button)=>button.addEventListener('click', closeIssueModal));
  window.ApexEnter.bind(inventoryRelocationLocationInput, () => searchInventoryRelocationLocations(1, inventoryRelocationLocationInput.value.trim()));
  inventoryRelocationLocationInput?.addEventListener('input', () => { inventoryRelocationSearchController?.abort(); inventoryRelocationSearchController = null; clearInventoryRelocationResults(); clearInventoryRelocationDestination(); clearInventoryRelocationError(); });
  confirmInventoryRelocation?.addEventListener('click', submitInventoryRelocation);
  inventoryRelocationModal?.querySelectorAll('[data-inventory-relocation-close]').forEach((button) => button.addEventListener('click', closeInventoryRelocation));
  document.addEventListener('keydown', (event) => { if (event.key === 'Escape' && modal.classList.contains('open')) closeModal(); });
  const autoOpen = Number(document.getElementById('inventoryListPanel')?.dataset.autoOpenInventory || 0);
  if (autoOpen > 0) document.querySelector(`.inventory-details-trigger[data-inventory-id="${CSS.escape(String(autoOpen))}"]`)?.click();
})();

(() => {
  // Admin → Stock Activity read-only history popup.
  const modal = document.getElementById('stockActivityModal');
  if (!modal) return;
  const loading = document.getElementById('stockActivityModalLoading');
  const content = document.getElementById('stockActivityModalContent');
  const errorBox = document.getElementById('stockActivityModalError');
  let controller = null;

  const text = (id, value) => { const node = document.getElementById(id); if (node) node.textContent = value ?? '—'; };
  const clearError = () => { if (errorBox) { errorBox.hidden = true; errorBox.textContent = ''; } };
  const showError = (message) => { if (errorBox) { errorBox.hidden = false; errorBox.textContent = message || 'Unable to load Stock Activity.'; } };
  const displayValue = (value) => {
    if (value === null || value === undefined || value === '') return '—';
    if (typeof value === 'object') return JSON.stringify(value);
    return String(value);
  };
  const labelFor = (key) => ({
    item: 'Item', batch: 'Batch', received_qty: 'Received Quantity', mfg_date: 'MFG Date', exp_date: 'EXP Date', allocations: 'Storage Allocations',
  }[key] || String(key || '').replaceAll('_', ' ').replace(/\b\w/g, (c) => c.toUpperCase()));

  function renderChanges(changes) {
    const box = document.getElementById('staChanges');
    if (!box) return;
    box.innerHTML = '';
    const entries = Object.entries(changes || {});
    if (!entries.length) { box.innerHTML = '<div class="stock-empty-note">No field-level change details were recorded for this activity.</div>'; return; }
    entries.forEach(([key, change]) => {
      const row = document.createElement('div'); row.className = 'stock-change-entry';
      const label = document.createElement('span'); label.textContent = labelFor(key);
      const values = document.createElement('div'); values.className = 'stock-change-values';
      const oldStrong = document.createElement('strong'); const arrow = document.createElement('span'); const newStrong = document.createElement('strong');
      arrow.className = 'stock-change-arrow'; arrow.textContent = '→';
      let oldValue = change?.old; let newValue = change?.new;
      if (key === 'item') { oldValue = oldValue?.item_code || oldValue?.id || oldValue; newValue = newValue?.item_code || newValue?.id || newValue; }
      if (key === 'allocations') { oldValue = Array.isArray(oldValue) ? `${oldValue.length} allocation(s)` : oldValue; newValue = Array.isArray(newValue) ? `${newValue.length} allocation(s)` : newValue; }
      oldStrong.textContent = displayValue(oldValue); newStrong.textContent = displayValue(newValue);
      values.append(oldStrong, arrow, newStrong); row.append(label, values); box.append(row);
    });
  }

  function renderAllocations(rows) {
    const box = document.getElementById('staAllocations');
    if (!box) return;
    box.innerHTML = '';
    const allocations = Array.isArray(rows) ? rows : [];
    if (!allocations.length) { box.innerHTML = '<div class="stock-empty-note">No allocation details recorded.</div>'; return; }
    allocations.forEach((allocation) => {
      const row = document.createElement('div'); row.className = 'stock-allocation-entry';
      const label = document.createElement('span'); label.textContent = allocation.location || allocation.location_label || 'Location';
      const qty = document.createElement('strong'); qty.textContent = `Quantity: ${allocation.quantity ?? '—'}`;
      row.append(label, qty); box.append(row);
    });
  }

  function closeModal() {
    controller?.abort(); controller = null;
    modal.classList.remove('open'); modal.setAttribute('aria-hidden', 'true'); document.body.classList.remove('modal-open');
    if (loading) loading.hidden = true; if (content) content.hidden = true; clearError();
  }

  async function openActivity(button) {
    controller?.abort(); controller = new AbortController(); const activeController = controller;
    modal.classList.add('open'); modal.setAttribute('aria-hidden', 'false'); document.body.classList.add('modal-open');
    clearError(); if (content) content.hidden = true; if (loading) loading.hidden = false;
    const timeout = window.setTimeout(() => activeController.abort(), 12000);
    try {
      const response = await fetch(button.dataset.detailsUrl, { credentials: 'same-origin', cache: 'no-store', headers: { Accept: 'application/json' }, signal: activeController.signal });
      const data = await response.json().catch(() => ({}));
      if (!response.ok || !data?.ok || !data?.activity) throw new Error(data?.message || `Unable to load Stock Activity (HTTP ${response.status}).`);
      const a = data.activity;
      text('stockActivityRef', a.activity_ref); text('staInventoryRef', a.inventory_ref); text('staPoRef', a.po_ref); text('staDispatchRef', a.dispatch_ref); text('staShipmentRef', a.shipment_ref); text('staWarehouseReceiptRef', a.warehouse_receipt_ref); text('staDamageReportRef', a.damage_report_ref); text('staDamageQty', Number(a.damage_qty || 0).toLocaleString()); text('staItemCode', a.item_code); text('staItemName', a.item_name); text('staBatch', a.batch);
      text('staType', a.activity_label); text('staCreated', a.created_at); text('staOldQty', a.old_quantity); text('staNewQty', a.new_quantity); text('staActor', a.performed_by); text('staReason', a.reason);
      renderChanges(a.changes); renderAllocations(a.allocations);
      if (content) content.hidden = false;
    } catch (error) {
      if (error?.name === 'AbortError') showError('Stock Activity details took too long to load. Close and try again.'); else showError(error?.message || 'Unable to load Stock Activity.');
    } finally { window.clearTimeout(timeout); if (controller === activeController) controller = null; if (loading) loading.hidden = true; }
  }

  document.addEventListener('click',event=>{const button=event.target.closest('.stock-activity-details-trigger');if(button){event.preventDefault();openActivity(button);}});
  modal.querySelectorAll('[data-stock-activity-close]').forEach((button) => button.addEventListener('click', closeModal));
  document.addEventListener('keydown', (event) => { if (event.key === 'Escape' && modal.classList.contains('open')) closeModal(); });
})();


// Shared ERP UX primitives: professional async confirmation + compact request loader.
(() => {
  'use strict';
  if (window.erpConfirm && window.erpLoading) return;

  const pageHost = () => document.querySelector('.content-wrap') || document.body;
  let activeRequests=0, pageIndicator=null;
  const ensurePageIndicator=()=>{
    if(pageIndicator) return pageIndicator;
    pageIndicator=document.createElement('div'); pageIndicator.className='erp-inline-loader erp-page-request-loader'; pageIndicator.hidden=true;
    pageIndicator.innerHTML='<span class="loading-ring"></span><span>Loading…</span>';
    pageHost().prepend(pageIndicator); return pageIndicator;
  };
  const begin=(host=null,label='Loading…')=>{
    if(window.ApexModuleLoading){
      const text=String(label||'').trim();
      const name=/^(?:loading|preparing|updating)[.…]*$/i.test(text)?undefined:text.replace(/^(?:loading|preparing|updating)\s+/i,'').replace(/[.…]+$/,'').replace(/\s+data$/i,'');
      const task=window.ApexModuleLoading.begin({host,label:name,updating:true});
      return ()=>task.done();
    }
    if(host){let el=host.querySelector(':scope > .erp-inline-loader[data-erp-local-loader]');if(!el){el=document.createElement('div');el.className='erp-inline-loader';el.dataset.erpLocalLoader='1';el.innerHTML='<span class="loading-ring"></span><span></span>';host.prepend(el);}el.querySelector('span:last-child').textContent=label;el.hidden=false;return ()=>{el.hidden=true;};}
    activeRequests++;const el=ensurePageIndicator();el.querySelector('span:last-child').textContent=label;el.hidden=false;return ()=>{activeRequests=Math.max(0,activeRequests-1);if(!activeRequests)el.hidden=true;};
  };
  window.erpLoading=Object.freeze({begin});

  // Every fetch represents real server work. This is a small non-blocking indicator,
  // never an artificial delay and always clears in finally.
  const nativeFetch=window.fetch.bind(window);
  const committedFetch=(input,options)=>nativeFetch(input,options).then(response=>{
    if(response.ok&&response.headers.get('X-APEX-Notifications-Changed')==='1'&&new URL(response.url,location.href).origin===location.origin){
      window.dispatchEvent(new CustomEvent('apex:notifications-changed'));
    }
    return response;
  });
  window.fetch=(input,init)=>{
    const options=init&&typeof init==='object'?{...init}:init;
    const skipLoading=Boolean(options&&options.erpSkipLoading);
    if(options&&Object.prototype.hasOwnProperty.call(options,'erpSkipLoading'))delete options.erpSkipLoading;
    if(skipLoading)return committedFetch(input,options);
    const active=document.activeElement instanceof Element?document.activeElement:null;
    const host=active?.closest('[data-erp-loading-host], .erp-modal-body')||null;
    if(!host)return committedFetch(input,options);
    const stop=begin(host,'Loading…');return committedFetch(input,options).finally(stop);
  };
})();

// Shared attachment download lifecycle. Large files use native browser download
// transport so XLSX bytes are never copied into JavaScript memory. A short-lived
// same-origin completion cookie is set by Flask after generation succeeds/fails.
(() => {
  'use strict';
  if(window.erpFileDownload)return;
  const notifyError=(message)=>{
    const text=message||'Unable to download the Excel file.';
    if(window.erpPhase4?.toast){window.erpPhase4.toast(text);return;}
    let toast=document.getElementById('erpDownloadToast');
    if(!toast){toast=document.createElement('div');toast.id='erpDownloadToast';toast.className='erp-download-toast';toast.setAttribute('role','alert');document.body.appendChild(toast);}
    toast.textContent=text;toast.classList.add('show');
    window.clearTimeout(toast.__hideTimer);toast.__hideTimer=window.setTimeout(()=>toast.classList.remove('show'),4200);
  };
  const setBusy=(trigger,busy,label='Downloading…')=>{
    if(!trigger)return;
    if(busy){
      if(trigger.dataset.erpDownloadBusy==='1')return;
      trigger.dataset.erpDownloadBusy='1';trigger.__erpDownloadHtml=trigger.innerHTML;
      if('disabled' in trigger)trigger.disabled=true;trigger.setAttribute('aria-disabled','true');
      trigger.innerHTML=`<span class="btn-inline-spinner" aria-hidden="true"></span><span>${String(label).replace(/[&<>"']/g,(c)=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))}</span>`;
    }else{
      delete trigger.dataset.erpDownloadBusy;if('disabled' in trigger)trigger.disabled=false;trigger.removeAttribute('aria-disabled');
      if(trigger.__erpDownloadHtml!==undefined){trigger.innerHTML=trigger.__erpDownloadHtml;delete trigger.__erpDownloadHtml;}
    }
  };
  const randomToken=()=>{
    if(window.crypto?.getRandomValues){const bytes=new Uint8Array(18);window.crypto.getRandomValues(bytes);return [...bytes].map(v=>v.toString(16).padStart(2,'0')).join('');}
    return `${Date.now()}_${Math.random().toString(36).slice(2)}_${Math.random().toString(36).slice(2)}`.replace(/[^A-Za-z0-9_-]/g,'');
  };
  const cookieValue=(name)=>document.cookie.split(';').map(v=>v.trim()).find(v=>v.startsWith(`${name}=`))?.slice(name.length+1)||'';
  const clearCookie=(name)=>{document.cookie=`${name}=; Max-Age=0; path=/; SameSite=Lax`;};
  const decodeError=(value)=>{
    if(!value.startsWith('error.'))return '';
    try{let raw=value.slice(6).replace(/-/g,'+').replace(/_/g,'/');while(raw.length%4)raw+='=';return decodeURIComponent(escape(atob(raw)));}catch(_){return 'Excel export failed on the server.';}
  };
  // Each live frame owns its most recently *rendered* list query. A pending
  // search, lazy preview or replacement history entry cannot change that query.
  const paging=new Set(['page','page_size','size','po_page','invoice_page','invoice_item_page','item_page','line_page','per_page','queue_page','offset','cursor','limit']);
  const transient=new Set(['_erp_download_token','_facets','_smart','_facet_fields','_partial','fragment','csv_job','csv_status','_workspace','workspace','origin_workspace','queue_selected','selected','schedule_selected','selected_invoice','open_booking','csrf_token','cache_bust','open_task','preview','_ts','download','export','export_scope','scope','format','dataset','mode']);
  const cleanURL=url=>{const u=new URL(url,location.href);for(const key of paging)u.searchParams.delete(key);return u;};
  let appliedPage=cleanURL(location.href);
  let reportMap=new Map();
  const reportLinks='a[data-apex-list-report]';
  const snapshot=(root,page)=>{
    const next=new Map();
    for(const link of root.querySelectorAll(reportLinks)){
      if(!link.hasAttribute('href')||link.dataset.reportUnavailable)continue;
      const url=cleanURL(new URL(link.getAttribute('href'),page));
      if(url.origin!==location.origin)continue;
      next.set(link.dataset.apexListReport,{url,full:link.getAttribute('data-full-export-url')});
    }
    return next;
  };
  const commit=(url,root=document)=>{
    const page=cleanURL(url);
    if(page.origin!==location.origin||page.pathname!==appliedPage.pathname)return;
    reportMap=snapshot(root,page);appliedPage=page;
  };
  const fail=()=>{notifyError('The export could not be matched to these results. Apply Search again.');return null;};
  const appliedFile=link=>{
    if(!link?.getAttribute('href')||link.dataset.reportUnavailable)return fail();
    const report=link.dataset.apexListReport;
    const current=reportMap.get(report);
    if(report&&!current)return fail();
    const file=cleanURL(current?.url||link.href);
    if(file.origin!==location.origin)return fail();
    if(report){
      // Keep server-owned route switches and defaults. Restore all applied
      // criteria, including repeated values dropped by a template mapping.
      const p=appliedPage.searchParams;
      for(const key of new Set(p.keys())){
        if(paging.has(key)||transient.has(key)||key.startsWith('_'))continue;
        const values=p.getAll(key);
        if(!values.some(Boolean)&&!file.searchParams.has(key))continue;
        if(values.length===1&&file.searchParams.has(key)&&file.searchParams.get(key)!==''
           &&key!=='action_required'&&key!=='queue_order')continue;
        file.searchParams.delete(key);
        for(const v of values)file.searchParams.append(key,v);
      }
      if(file.searchParams.get('scope')==='full'||file.searchParams.get('export_scope')==='full')return fail();
    }
    return file.href;
  };
  window.ApexAppliedReports=Object.freeze({commit,search:()=>new URLSearchParams(appliedPage.search)});
  // Capture before handlers detach toolbar links. Publish replacements only
  // after the matching response passes the workspace and request checks.
  commit(location.href);
  if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',()=>{
    if(!reportMap.size)commit(location.href);
  },{once:true});
  document.addEventListener('click',event=>{
    const link=event.target.closest?.(reportLinks);
    if(!link)return;
    const href=appliedFile(link);
    if(!href){event.preventDefault();event.stopImmediatePropagation();return;}
    link.href=href;
  },true);
  document.addEventListener('click',event=>{
    if(event.target.closest('a[data-report-unavailable]')){
      event.preventDefault();event.stopImmediatePropagation();
      notifyError('The export could not be matched to these results. Apply Search again.');
    }
  },true);
  const download=async(url,{trigger=null,label='Downloading…'}={})=>{
    if(!url)return false;if(trigger?.dataset.erpDownloadBusy==='1')return false;setBusy(trigger,true,label);
    const token=randomToken(), cookieName=`erp_dl_${token}`;
    let iframe=null, timer=null;
    try{
      const target=new URL(url,window.location.href);target.searchParams.set('_erp_download_token',token);
      clearCookie(cookieName);
      iframe=document.createElement('iframe');iframe.hidden=true;iframe.name=`erpDownload_${token}`;iframe.setAttribute('aria-hidden','true');document.body.appendChild(iframe);
      const result=await new Promise((resolve,reject)=>{
        const started=Date.now();
        timer=window.setInterval(()=>{
          const value=cookieValue(cookieName);if(value){clearCookie(cookieName);window.clearInterval(timer);timer=null;if(value==='ok')resolve(true);else reject(new Error(decodeError(value)||'Excel export failed on the server.'));return;}
          if(Date.now()-started>15*60*1000){window.clearInterval(timer);timer=null;reject(new Error('Excel export did not complete within 15 minutes. Please narrow the filters or contact the administrator.'));}
        },250);
        iframe.src=target.toString();
      });
      return Boolean(result);
    }catch(error){notifyError(error?.message||'Unable to download the Excel file.');return false;}
    finally{if(timer)window.clearInterval(timer);clearCookie(cookieName);if(iframe)window.setTimeout(()=>iframe.remove(),1500);setBusy(trigger,false);}
  };
  window.erpFileDownload=Object.freeze({download,appliedFile});
  document.addEventListener('click',(event)=>{
    if(event.defaultPrevented||event.button!==0||event.metaKey||event.ctrlKey||event.shiftKey||event.altKey)return;
    const link=event.target.closest('a[data-excel-download]');if(!link)return;
    event.preventDefault();if(link.dataset.erpDownloadBusy==='1')return;
    download(appliedFile(link),{trigger:link,label:link.dataset.downloadLabel||'Downloading…'});
  });
})();

// Shared Excel export chooser. Existing backend export routes remain authoritative:
// Filtered preserves current query parameters; Full removes row filters while the
// route's existing authorization/role scope continues to apply in PostgreSQL.
(() => {
  'use strict';
  let modal=null, resolver=null, filteredUrl='', fullUrl='', returnFocus=null, generation=0;
  // Keep the file in the native download manager. Only the small progress
  // record crosses fetch, so a large CSV never becomes a JavaScript Blob.
  const trackCsv=file=>{
    const bytes=crypto.getRandomValues(new Uint8Array(16));
    const job=Array.from(bytes,b=>b.toString(16).padStart(2,'0')).join('');
    file.searchParams.set('csv_job',job);
    const status=new URL(file.href);
    status.search='';
    status.searchParams.set('csv_job',job);
    status.searchParams.set('csv_status','1');
    const box=document.createElement('aside');
    box.id='erpCsvJob-'+job;
    box.className='erp-csv-progress';
    const message=document.createElement('span');
    message.setAttribute('role','status');
    message.textContent='Preparing CSV…';
    const meter=document.createElement('progress');
    meter.setAttribute('aria-label','Preparing CSV');
    const action=document.createElement('button');
    action.type='button';action.className='btn btn-ghost';action.textContent='Cancel';
    box.append(meter,message,action);
    let tray=document.getElementById('erpCsvProgressTray');
    if(!tray){
      tray=document.createElement('div');tray.id='erpCsvProgressTray';
      tray.style.cssText='position:fixed;inset-inline-end:1rem;bottom:1rem;z-index:1200;display:grid;gap:.4rem;max-width:calc(100vw - 2rem)';
      document.body.appendChild(tray);
    }
    box.style.cssText='display:flex;gap:.65rem;align-items:center;padding:.65rem .85rem;background:Canvas;color:CanvasText;border:1px solid #9ca9b5;border-radius:.6rem;box-shadow:0 3px 14px #0002';
    meter.style.width='3.25rem';tray.appendChild(box);
    let done=false, timer, failures=0, generation=0;
    const started=Date.now();
    const finish=(text,success=false)=>{
      if(done)return;
      done=true;clearTimeout(timer);meter.remove();message.textContent=text;
      action.disabled=false;action.textContent='Dismiss';action.onclick=()=>box.remove();
      if(success)setTimeout(()=>box.remove(),6000);
    };
    const check=async(cancel=false)=>{
      if(done)return;
      clearTimeout(timer);const attempt=++generation;
      if(cancel){action.disabled=true;message.textContent='Cancelling preparation…';}
      const controller=new AbortController();
      const timeout=setTimeout(()=>controller.abort(),10000);
      try{
        const response=await fetch(status.href,{credentials:'same-origin',cache:'no-store',
          method:cancel?'POST':'GET',signal:controller.signal,headers:{Accept:'application/json',
            'X-CSRFToken':document.querySelector('meta[name="csrf-token"]')?.content||''}});
        if(done||generation!==attempt)return;
        if(response.redirected||response.status===401)return finish('Your session expired. Sign in again.');
        if(response.status===403)return finish('CSV access is no longer available.');
        if(!response.ok)throw new Error();
        const state=await response.json();
        if(done||generation!==attempt)return;
        const count=Number(state.rows||0).toLocaleString();
        if(state.phase==='ready')return finish('CSV ready · '+count+' rows. Check browser downloads.',true);
        if(state.phase==='cancelled')return finish('CSV preparation cancelled.',true);
        if(state.phase==='denied')return finish('Access changed. Reopen this register.');
        if(state.phase==='busy')return finish('Two reports are already being prepared. Try again shortly.');
        if(state.phase==='failed')return finish('CSV preparation failed. Reopen the register and try again.');
        if(state.phase==='starting'&&Date.now()-started>30000)return finish('CSV preparation did not start. Check your filters and session.');
        message.textContent=state.rows?'Preparing CSV · '+count+' rows…':'Preparing CSV…';
        failures=0;
      }catch(_){
        if(done||generation!==attempt)return;
        if(++failures>=3)return finish('Cannot verify CSV preparation. Check browser downloads.');
        message.textContent=cancel?'Cancellation could not be confirmed.':'Checking CSV progress…';
      }finally{clearTimeout(timeout);}
      if(!done&&generation===attempt){
        action.disabled=false;
        if(Date.now()-started>300000)return finish('Progress monitoring timed out. Check browser downloads.');
        timer=setTimeout(check,1000*(1+failures));
      }
    };
    action.onclick=()=>check(true);
    timer=setTimeout(check,600);
  };

  const isOpen=()=>Boolean(modal?.classList.contains('open'));
  const isTopModal=()=>isOpen()&&![...document.querySelectorAll('.erp-modal.open')].some(other=>other!==modal&&Number(other.style.zIndex||0)>Number(modal.style.zIndex||0));
  const initialFocus=()=>modal?.querySelector('input[name="erpExportScope"]:checked')||modal?.querySelector('.erp-export-choice-card');
  const tabStops=()=>[...modal.querySelectorAll('button,input,select,[href],[tabindex]')].filter(el=>
    !el.disabled&&el.tabIndex>=0&&el.getClientRects().length&&
    (!el.matches('input[type="radio"]')||el.checked));
  const close=(value)=>{
    if(!modal)return;
    generation+=1;
    modal.classList.remove('open');modal.setAttribute('aria-hidden','true');
    document.body.classList.toggle('modal-open',Boolean(document.querySelector('.erp-modal.open')));
    window.apexModalSystem?.sync();
    const target=returnFocus;returnFocus=null;
    if(resolver){const resolve=resolver;resolver=null;resolve(value);}
    if(target?.isConnected&&target.getClientRects().length)target.focus({preventScroll:true});
  };
  const ensureModal=()=>{
    if(modal)return modal;
    modal=document.createElement('div');modal.className='erp-modal erp-export-choice-modal';
    modal.setAttribute('aria-hidden','true');modal.dataset.keyboardNavigation='native';
    modal.innerHTML=`<div class="erp-modal-backdrop" data-export-choice-close></div>
      <div class="erp-modal-card erp-export-choice-card" role="dialog" aria-modal="true" aria-labelledby="erpExportChoiceTitle" aria-describedby="erpExportChoiceSubtitle" tabindex="-1">
        <header class="erp-modal-header erp-export-choice-header"><div><h2 id="erpExportChoiceTitle">Export Excel</h2><p class="erp-export-choice-subtitle" id="erpExportChoiceSubtitle">Choose which records you want to export.</p></div><button class="modal-close-button" type="button" data-export-choice-close aria-label="Close Excel Export">×</button></header>
        <label class="erp-export-csv-report" hidden>CSV report<select id="erpCsvDataset"></select></label>
        <div class="erp-modal-body erp-export-choice-body" role="radiogroup" aria-label="Records to export">
          <label class="export-choice-option selected"><input type="radio" name="erpExportScope" value="filtered" checked><span class="export-choice-copy"><strong>Filtered Data</strong><small>Export all authorized records matching the current search and filters.</small></span></label>
          <label class="export-choice-option"><input type="radio" name="erpExportScope" value="full"><span class="export-choice-copy"><strong>Full Data</strong><small>Export all records you are authorized to access.</small></span></label>
        </div>
        <footer class="erp-modal-footer erp-export-choice-footer"><button class="btn btn-ghost" type="button" data-export-choice-close>Cancel</button><button class="btn btn-primary" type="button" id="erpExportChoiceDownload">Export Excel</button></footer>
      </div>`;
    document.body.appendChild(modal);
    modal.querySelectorAll('[data-export-choice-close]').forEach(el=>el.addEventListener('click',()=>close(false)));
    const syncSelection=()=>modal.querySelectorAll('.export-choice-option').forEach(option=>option.classList.toggle('selected',Boolean(option.querySelector('input:checked'))));
    modal.addEventListener('change',event=>{if(event.target.matches('input[name="erpExportScope"]'))syncSelection();});
    document.addEventListener('keydown',event=>{
      if(!isTopModal())return;
      if(event.key==='Escape'){event.preventDefault();event.stopImmediatePropagation();close(false);return;}
      if(event.key!=='Tab'||event.ctrlKey||event.altKey||event.metaKey)return;
      const stops=tabStops(),first=stops[0],last=stops.at(-1),active=document.activeElement;
      if(!first){event.preventDefault();initialFocus()?.focus();return;}
      if(!modal.contains(active)||(event.shiftKey&&active===first)||(!event.shiftKey&&active===last)){
        event.preventDefault();event.stopPropagation();(event.shiftKey?last:first).focus({preventScroll:true});
      }
    },true);
    document.addEventListener('focusin',event=>{
      if(isTopModal()&&!modal.contains(event.target))initialFocus()?.focus({preventScroll:true});
    },true);
    modal.querySelector('#erpExportChoiceDownload').addEventListener('click',async event=>{
      const button=event.currentTarget;
      if(button.dataset.erpDownloadBusy==='1')return;
      const scope=modal.querySelector('input[name="erpExportScope"]:checked')?.value||'filtered';
      const url=scope==='full'?fullUrl:filteredUrl,openedGeneration=generation;
      if(!url)return;
      if(modal.dataset.format==='csv'){
        // Keep the response in the browser's native download manager. Even
        // a multi-million-line result needs no JS Blob, object URL or fetch.
        const file=new URL(url,location.href),dataset=modal.querySelector('#erpCsvDataset').value;
        if(dataset)file.searchParams.set('dataset',dataset);
        trackCsv(file);
        const link=document.createElement('a');
        link.href=file.href;link.download='';link.hidden=true;
        document.body.appendChild(link);link.click();link.remove();close(true);return;
      }
      if(window.erpFileDownload){
        const ok=await window.erpFileDownload.download(url,{trigger:button,label:'Exporting…',fallbackFilename:'ERP_Export.xlsx'});
        // Cancel and reopen must not let an older download close the new chooser.
        if(ok&&openedGeneration===generation&&isOpen())close(true);
      }else{close(true);window.location.assign(url);}
    });
    return modal;
  };
  const stripFilters=url=>{try{const u=new URL(url,location.href);u.search='';return u.toString();}catch(_){return url;}};
  const choose=({filtered,full,filteredDescription,fullDescription,trigger,csv=false,datasets}={})=>{
    if(!filtered)return Promise.resolve(false);
    const focusTarget=trigger instanceof HTMLElement?trigger:document.activeElement;
    const m=ensureModal();if(isOpen())close(false);
    generation+=1;returnFocus=focusTarget;filteredUrl=filtered||'';fullUrl=full||stripFilters(filteredUrl);
    m.dataset.format=csv?'csv':'xlsx';
    const caption=csv?'Download CSV':'Export Excel';
    m.querySelector('#erpExportChoiceTitle').textContent=caption;
    m.querySelector('.modal-close-button').setAttribute('aria-label',csv?'Close CSV download':'Close Excel Export');
    const report=m.querySelector('#erpCsvDataset');
    report.replaceChildren(...Object.entries(csv&&datasets||{}).map(([key,label])=>new Option(label,key)));
    report.parentElement.hidden=!report.length;
    const filteredText=m.querySelector('input[value="filtered"]')?.closest('.export-choice-option')?.querySelector('small');
    const fullText=m.querySelector('input[value="full"]')?.closest('.export-choice-option')?.querySelector('small');
    if(filteredText)filteredText.textContent=filteredDescription||'Export all authorized records matching the current search and filters.';
    if(fullText)fullText.textContent=fullDescription||'Export all records you are authorized to access.';
    const radio=m.querySelector('input[value="filtered"]');if(radio)radio.checked=true;
    m.querySelectorAll('.export-choice-option').forEach(option=>option.classList.toggle('selected',Boolean(option.querySelector('input:checked'))));
    const button=m.querySelector('#erpExportChoiceDownload');
    if(button&&button.dataset.erpDownloadBusy!=='1'){button.disabled=false;button.removeAttribute('aria-disabled');button.textContent=caption;}
    m.classList.add('open');m.setAttribute('aria-hidden','false');document.body.classList.add('modal-open');
    window.apexModalSystem?.discover(m);
    requestAnimationFrame(()=>{if(isTopModal())initialFocus()?.focus({preventScroll:true});});
    return new Promise(resolve=>{resolver=resolve;});
  };
  window.erpCsvDownload=Object.freeze({choose:options=>choose({...options,csv:true})});
  window.erpExcelExport=Object.freeze({choose,stripFilters});
  document.addEventListener('click',event=>{
    if(event.defaultPrevented||event.button!==0||event.metaKey||event.ctrlKey||event.shiftKey||event.altKey)return;
    const link=event.target.closest('a[data-excel-export-choice], a[href*=".xlsx"]');
    if(!link||link.hasAttribute('download')||link.target==='_blank')return;
    const label=(link.textContent||'').trim().toLowerCase();
    if(!link.hasAttribute('data-excel-export-choice')&&!label.includes('export'))return;
    event.preventDefault();const filtered=window.erpFileDownload.appliedFile(link);if(!filtered)return;choose({filtered,full:link.dataset.fullExportUrl||stripFilters(link.href),filteredDescription:link.dataset.exportFilteredDescription,fullDescription:link.dataset.exportFullDescription,trigger:link});
  });
})();

// Final Action presentation is shared with table previews in table_actions.js.

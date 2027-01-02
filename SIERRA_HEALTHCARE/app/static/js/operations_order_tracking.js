(() => {
  const storedSuccess=window.ApexWorkspaceStorage.session.getItem('erpOpsOrderEntrySuccess');if(storedSuccess){window.ApexWorkspaceStorage.session.removeItem('erpOpsOrderEntrySuccess');setTimeout(()=>window.erpPhase4?.toast?.(storedSuccess),80);}
  const csrf=document.querySelector('meta[name="csrf-token"]')?.content||'';
  const jsonHeaders={'Content-Type':'application/json','Accept':'application/json','X-CSRFToken':csrf};
  const defaults=Array.isArray(window.OPS_DEFAULT_COLUMNS)?window.OPS_DEFAULT_COLUMNS:[];
  const storageKey=window.OPS_SALES_VIEW?'erp.operations.orderTracking.sales.columns.v2':'erp.operations.orderTracking.columns.v5';
  const allKeys=[...document.querySelectorAll('#opsColumnList input[type="checkbox"]')].map(el=>el.value);
  const setModal=(modal,open)=>{if(!modal)return;modal.classList.toggle('open',open);modal.setAttribute('aria-hidden',open?'false':'true');document.body.classList.toggle('modal-open',Boolean(document.querySelector('.erp-modal.open')));};
  const closePopovers=(except)=>document.querySelectorAll('.ops-popover').forEach(el=>{if(el!==except)el.hidden=true;});
  const showError=(el,message)=>{if(!el)return;el.textContent=message||'Unable to complete the request.';el.hidden=false;};
  const collect=(root,attr)=>{const result={};root?.querySelectorAll(`[${attr}]`).forEach(el=>{result[el.getAttribute(attr)]=el.value;});return result;};
  const money=(v)=>{const n=Number(v||0);return Number.isFinite(n)?n.toLocaleString('en-US',{minimumFractionDigits:3,maximumFractionDigits:3}):'0.000';};
  const escapeHtml=(value)=>String(value??'').replace(/[&<>"]/g,ch=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[ch]));

  const readColumns=()=>{try{const stored=JSON.parse(window.ApexWorkspaceStorage.local.getItem(storageKey)||'null');if(Array.isArray(stored)){const valid=stored.filter(k=>allKeys.includes(k));if(valid.length)return valid;}}catch(_){}return defaults.filter(k=>allKeys.includes(k));};
  const clearHiddenColumnFilters=(selected)=>{const url=new URL(location.href);let changed=false;document.querySelectorAll('[data-ops-column-filter]').forEach(control=>{const key=control.dataset.opsColumnFilter;const fixed=Boolean(document.querySelector(`[data-ops-column=\"${key}\"][data-ops-always-visible=\"true\"]`));if(fixed||selected.has(key)||!url.searchParams.has(control.dataset.queryParam||`cf_${key}`))return;url.searchParams.delete(control.dataset.queryParam||`cf_${key}`);changed=true;});if(changed){url.searchParams.set('page','1');location.replace(url.toString());return true;}return false;};
  const applyColumns=(keys,persist=true,clearHidden=false)=>{const selected=new Set(keys.length?keys:defaults);document.querySelectorAll('[data-ops-column]').forEach(el=>{const fixed=el.dataset.opsAlwaysVisible==='true';el.classList.toggle('ops-column-hidden',!fixed&&!selected.has(el.dataset.opsColumn));});document.querySelectorAll('#opsColumnList input').forEach(el=>{el.checked=el.disabled||selected.has(el.value);});if(persist){try{window.ApexWorkspaceStorage.local.setItem(storageKey,JSON.stringify([...selected]));}catch(_){}}if(clearHidden)clearHiddenColumnFilters(selected);};
  applyColumns(readColumns(),false,false);

  const columnPanel=document.getElementById('opsColumnsPanel');
  document.getElementById('opsColumnsButton')?.addEventListener('click',(e)=>{e.stopPropagation();const next=columnPanel.hidden;closePopovers(columnPanel);columnPanel.hidden=!next;});
  document.getElementById('opsSelectAllColumns')?.addEventListener('click',()=>document.querySelectorAll('#opsColumnList input').forEach(el=>el.checked=true));
  document.getElementById('opsResetColumns')?.addEventListener('click',()=>document.querySelectorAll('#opsColumnList input').forEach(el=>el.checked=el.disabled||defaults.includes(el.value)));
  document.getElementById('opsApplyColumns')?.addEventListener('click',()=>{const keys=[...document.querySelectorAll('#opsColumnList input:checked')].map(el=>el.value);applyColumns(keys.length?keys:defaults,true,false);columnPanel.hidden=true;});

  // Preserve the displayed sort across both scopes and exclude pagination.
  document.getElementById('opsExportButton')?.addEventListener('click',event=>{
    event.stopPropagation();closePopovers(null);
    const filtered=new URL(window.OPS_EXPORT_URL,location.origin),full=new URL(window.OPS_EXPORT_URL,location.origin);
    (window.ApexAppliedReports?.search()||new URLSearchParams(location.search)).forEach((value,key)=>{
      if(!['page','po_page','item_page','columns','mode','scope'].includes(key))filtered.searchParams.append(key,value);
      if(['sort','dir','queue_order'].includes(key))full.searchParams.set(key,value);
    });
    const view=document.querySelector('.operations-fullscreen-shell')?'full':'split';
    for(const url of [filtered,full])url.searchParams.set('view',view);
    filtered.searchParams.set('scope','filtered');full.searchParams.set('scope','full');
    window.erpCsvDownload.choose({filtered:filtered.href,full:full.href,trigger:event.currentTarget,
      filteredDescription:'All matching order lines across every page.',
      fullDescription:'All Sales Order lines you can access.'});
  });
  document.addEventListener('click',e=>{if(!e.target.closest('.ops-popover-wrap'))closePopovers(null);});

  // A stale UI trigger may still exist in cached navigation. Never send it to
  // the obsolete synchronous validator or re-upload a 50k workbook for errors.
  document.getElementById('opsOpenUpload')?.addEventListener('click',()=>location.assign(window.OPS_IMPORT_URL||'/operations/import/'));

  const filterPanel=document.getElementById('opsFilterPanel');
  const loadFilterOptions=async()=>window.ApexFacets?.refresh();
  document.getElementById('opsFiltersButton')?.addEventListener('click',event=>{
    filterPanel.hidden=!filterPanel.hidden;event.currentTarget.setAttribute('aria-expanded',String(!filterPanel.hidden));
  });
  document.addEventListener('click',event=>{if(filterPanel&&!filterPanel.hidden&&!filterPanel.contains(event.target)&&!event.target.closest('#opsFiltersButton')){filterPanel.hidden=true;document.getElementById('opsFiltersButton')?.setAttribute('aria-expanded','false');}});
  document.addEventListener('keydown',event=>{if(event.key==='Escape'&&filterPanel){filterPanel.hidden=true;document.getElementById('opsFiltersButton')?.setAttribute('aria-expanded','false');}});
  const applyColumnFilters=()=>{
    if(!window.apexDateRanges?.validate(document))return;
    const url=new URL(location.href);
    window.ApexRegisterChoices.columnParams(url.searchParams);
    url.searchParams.delete('open_line');
    url.searchParams.set('page','1');window.ApexResults?.supports()?window.ApexResults.refresh(url):location.assign(url.toString());
  };
  document.querySelectorAll('[data-ops-column-filter]').forEach(control=>{
    control.addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();applyColumnFilters();}});
  });
  document.addEventListener('apex:apply-sales-columns',applyColumnFilters);
  document.querySelectorAll('[data-apply-ops-filters]').forEach(button=>button.addEventListener('click',applyColumnFilters));
  


  // Shared server-side Item Master selector used by Add and Edit.
  const attachItemLookup=(input,results,mode,onSelect)=>{if(!input||!results)return()=>{};let seq=0,selectedText='';const close=()=>{results.hidden=true;results.replaceChildren();};const clearIfChanged=()=>{if(selectedText&&input.value!==selectedText){selectedText='';onSelect(null);}};const selectItem=(item)=>{selectedText=mode==='nupco'?(item.nupco_code||item.nupco_shared_code||''):item.item_name;input.value=selectedText;close();onSelect(item);};const search=async()=>{clearIfChanged();const q=input.value.trim();if(!q){close();return;}const run=++seq;try{const url=new URL(window.OPS_ITEM_LOOKUP_URL,location.origin);url.searchParams.set('q',q);url.searchParams.set('mode',mode);const r=await fetch(url,{headers:{'Accept':'application/json'},credentials:'same-origin'});const data=await r.json();if(run!==seq)return;if(!r.ok||!data.ok)throw new Error(data.error||'Unable to search Item Master.');results.replaceChildren();(data.results||[]).forEach(item=>{const b=document.createElement('button');b.type='button';b.className='lookup-option ops-item-option';b.innerHTML=`<strong>${escapeHtml(item.item_name)} · ${escapeHtml(item.item_code)}</strong><span>NUPCO ${escapeHtml(item.nupco_shared_code||'—')} · Trade ${escapeHtml(item.nupco_code||'—')} · ${escapeHtml(item.item_type)}</span>`;b.addEventListener('click',()=>selectItem(item));results.append(b);});if(!(data.results||[]).length){const empty=document.createElement('div');empty.className='lookup-empty';empty.textContent='No active Item Master match.';results.append(empty);}results.hidden=false;}catch(e){results.innerHTML='<div class="lookup-empty">Unable to search Item Master.</div>';results.hidden=false;console.error(e);}};input.addEventListener('input',()=>{clearIfChanged();close();});input.addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();search();}});input.addEventListener('blur',()=>setTimeout(close,160));return(text)=>{selectedText=text||'';input.value=text||'';};};

  const addModal=document.getElementById('opsAddModal'),addForm=document.getElementById('opsAddForm'),addError=document.getElementById('opsAddError');
  const addItemId=document.getElementById('opsAddItemId'),addNupco=document.getElementById('opsAddNupcoSearch'),addProduct=document.getElementById('opsAddProductSearch'),addItemCode=document.getElementById('opsAddItemCode'),addItemType=document.getElementById('opsAddItemType');
  let setAddNupcoText=()=>{},setAddProductText=()=>{};
  const clearAddItem=()=>{if(addItemId)addItemId.value='';if(addItemCode)addItemCode.value='';if(addItemType)addItemType.value='';};
  const selectAddItem=(item)=>{if(!item){clearAddItem();return;}if(addItemId)addItemId.value=item.id;if(addItemCode)addItemCode.value=item.item_code;if(addItemType)addItemType.value=item.item_type;setAddNupcoText(item.nupco_code||item.nupco_shared_code||'');setAddProductText(item.item_name);};
  setAddNupcoText=attachItemLookup(addNupco,document.getElementById('opsAddNupcoResults'),'nupco',selectAddItem);
  setAddProductText=attachItemLookup(addProduct,document.getElementById('opsAddProductResults'),'name',selectAddItem);
  const addPriceWo=document.getElementById('opsAddPriceWoVat'),addVatRate=document.getElementById('opsAddVatRate'),addPriceW=document.getElementById('opsAddPriceWVat');
  const updateAddPrice=()=>{const price=Number(addPriceWo?.value||0),vat=Number(addVatRate?.value||0);if(addPriceW)addPriceW.value=addPriceWo?.value&&['0','15'].includes(addVatRate?.value)?money(price*(vat===15?1.15:1)):'';};
  document.querySelectorAll('[data-ops-add-vat]').forEach(r=>r.addEventListener('change',()=>{if(addVatRate)addVatRate.value=r.checked?r.value:'';updateAddPrice();}));addPriceWo?.addEventListener('input',updateAddPrice);
  document.getElementById('opsOpenAdd')?.addEventListener('click',()=>{addForm?.reset();clearAddItem();setAddNupcoText('');setAddProductText('');if(addVatRate)addVatRate.value='';if(addPriceW)addPriceW.value='';if(addError)addError.hidden=true;setModal(addModal,true);addModal?.querySelector('[data-ops-add-field="po_number"]')?.focus();});
  addModal?.querySelectorAll('[data-ops-add-close]').forEach(el=>el.addEventListener('click',()=>setModal(addModal,false)));
  document.getElementById('opsCreateButton')?.addEventListener('click',async()=>{const button=document.getElementById('opsCreateButton');if(addError)addError.hidden=true;const payload=collect(addForm,'data-ops-add-field');if(!payload.po_number?.trim()||!payload.line_number?.trim()){showError(addError,'PO Number and Line Number are required.');return;}if(!payload.item_id){showError(addError,'Select a Product using NUPCO Code or Product Name.');return;}if(payload.quantity===''||payload.quantity==null||Number(payload.quantity)<0){showError(addError,'Quantity must be a non-negative whole number.');return;}if(!['0','15'].includes(payload.vat_rate)){showError(addError,'Select VAT 15% or 0%.');return;}button.disabled=true;try{const r=await fetch(button.dataset.url,{method:'POST',headers:jsonHeaders,credentials:'same-origin',body:JSON.stringify(payload)});const data=await r.json();if(!r.ok||!data.ok)throw new Error(data.error||data.message||'Unable to create Operations entry.');window.ApexWorkspaceSwitch?.markClean(addForm);setModal(addModal,false);refreshRegister();}catch(e){showError(addError,e.message);}finally{button.disabled=false;}});

  // Details / Edit Line.
  const detailModal=document.getElementById('opsDetailModal'),detailForm=document.getElementById('opsDetailForm'),detailLoading=document.getElementById('opsDetailLoading'),detailError=document.getElementById('opsDetailError');let currentUrl='',currentLine=null,editing=false;
  const editableKeys=new Set(['po_number','line_number','item_id','area','delivery_mode','facility_name','facility_type_id','hospital','delivery_location','schedule_date','price_wo_vat','vat_rate','quantity','invoiced_qty','moh_code','hospital_code','hospital_internal_po','tender','remarks','supervisor_user_id','salesman_user_id','adjustment_value','adjustment_description']);
  const staffEditableKeys=new Set(editableKeys); let lineCapabilities={},proposalToken='';
  // Send only explicit corrections. An untouched historical unknown price or
  // VAT must not become a new pricing request during a destination edit.
  const detailChanges=(submitted,current)=>{
    const changes={};
    Object.entries(submitted).forEach(([key,value])=>{
      if(editableKeys.has(key)&&String(value??'')!==String(current?.[key]??''))changes[key]=value;
    });
    if('supervisor_user_id' in changes||'salesman_user_id' in changes){
      changes.supervisor_user_id=submitted.supervisor_user_id??'';
      changes.salesman_user_id=submitted.salesman_user_id??'';
    }
    changes.updated_at=current?.updated_at||'';
    if ('quantity' in changes || 'invoiced_qty' in changes) changes.quantity_version=current?.quantity_version||'';
    return changes;
  };
  const detailItemId=document.getElementById('opsDetailItemId'),detailNupco=document.getElementById('opsDetailNupcoSearch'),detailProduct=document.getElementById('opsDetailProductSearch'),detailItemCode=document.getElementById('opsDetailItemCode'),detailItemType=document.getElementById('opsDetailItemType');
  let setDetailNupcoText=()=>{},setDetailProductText=()=>{},detailItemSelectionDirty=false;
  const selectDetailItem=(item)=>{if(!item){detailItemSelectionDirty=true;if(detailItemId)detailItemId.value='';return;}detailItemSelectionDirty=false;if(detailItemId)detailItemId.value=item.id;if(detailItemCode)detailItemCode.value=item.item_code;if(detailItemType)detailItemType.value=item.item_type;setDetailNupcoText(item.nupco_code||item.nupco_shared_code||'');setDetailProductText(item.item_name);};
  setDetailNupcoText=attachItemLookup(detailNupco,document.getElementById('opsDetailNupcoResults'),'nupco',selectDetailItem);
  setDetailProductText=attachItemLookup(detailProduct,document.getElementById('opsDetailProductResults'),'name',selectDetailItem);
  let quantityPreviewTimer=null,quantityPreviewRun=0;
  const quantityMessage=(text,error=false)=>{const node=document.getElementById('opsQuantityPreviewState');if(node){node.textContent=text;node.classList.toggle('is-error',error);}};
  const refreshQuantityPreview=()=>{
    clearTimeout(quantityPreviewTimer);const run=++quantityPreviewRun;
    if(!editing||!lineCapabilities.can_edit||!currentLine?.preview_url)return;
    const values=collect(detailForm,'data-ops-detail-field');
    if(!/^\d+$/.test(values.quantity)||!/^\d+$/.test(values.invoiced_qty))return;
    quantityPreviewTimer=setTimeout(async()=>{
      try{
        const payload={quantity:values.quantity,quantity_version:currentLine.quantity_version};
        if(String(values.invoiced_qty)!==String(currentLine.invoiced_qty))payload.invoiced_qty=values.invoiced_qty;
        const response=await fetch(currentLine.preview_url,{method:'POST',headers:jsonHeaders,credentials:'same-origin',body:JSON.stringify(payload)});
        const data=await response.json();if(run!==quantityPreviewRun)return;
        if(!response.ok||!data.ok)throw new Error(data.error||'Unable to validate quantities.');
        detailForm.querySelector('[data-ops-detail-field="remaining"]').value=data.quantities.remaining;
        if(data.stock_status)popup.stock(data.stock_status);
        quantityMessage(`Proposed Remaining: ${Number(data.quantities.remaining).toLocaleString('en-US')}. Review the correction reason before saving.`);
      }catch(error){if(run===quantityPreviewRun)quantityMessage(error.message,true);}
    },180);
  };
  const recalcTotals=()=>{
    if(!detailForm||!currentLine)return;
    const val=k=>Number(String(detailForm.querySelector(`[data-ops-detail-field="${k}"]`)?.value||0).replaceAll(',',''));
    const basis=currentLine.quantity_basis||{};
    const remaining=!editing&&currentLine.remaining!=null?Number(currentLine.remaining):currentLine.line_status==='Cancelled'?0:currentLine.quantity_basis?val('quantity')-val('invoiced_qty')-val('booked')-val('on_hold')-Number(currentLine.doe_qty||0)+Number(basis.adjustment||0):Number(currentLine.remaining||0)+val('quantity')-Number(currentLine.quantity||0);
    detailForm.querySelector('[data-ops-detail-field="remaining"]').value=remaining;
    const warning=document.getElementById('opsInvoiceOverageWarning');if(warning)warning.hidden=remaining>=0;
    const priceWo=val('price_wo_vat'),vat=String(detailForm.querySelector('[data-ops-detail-field="vat_rate"]')?.value||''),price=vat==='15'?priceWo*1.15:vat==='0'?priceWo:val('price_w_vat');
    const priceEl=detailForm.querySelector('[data-ops-detail-field="price_w_vat"]');if(priceEl&&vat)priceEl.value=money(price);
    [['total_price','quantity'],['total_price_on_hold','on_hold'],['total_price_booked','booked'],['total_price_remaining','remaining']].forEach(([total,qty])=>{const el=detailForm.querySelector(`[data-ops-detail-field="${total}"]`);if(el)el.value=money(total==='total_price'&&currentLine.line_type==='PENALTY'?val('adjustment_value'):price*val(qty));});
    refreshQuantityPreview();
  };
  const renderDoe=details=>{
    const action=document.getElementById('opsDoeAction');
    if(action){
      action.hidden=!details?.post_url;
      const line=details?.summary;
      const reason=line?.doe_post_reason;
      document.getElementById('opsAddDoe').disabled=Boolean(reason||!details?.post_url);
      document.getElementById('opsDoeAvailability').textContent=reason||
        'Eligible balance · '+Number(line?.doe_balance||0).toLocaleString('en-US');
    }
    const data=details||{},rows=data.entries||[],financial=Boolean(data.financial_visible),summary=data.summary||{};
    document.getElementById('opsDoeQty').textContent=Number(summary.doe_qty||0).toLocaleString('en-US');
    document.getElementById('opsDoeRate').textContent=financial?money(summary.doe_unit_price_difference):'';
    document.getElementById('opsDoeValue').textContent=financial?money(summary.doe_value):'';
    document.querySelectorAll('[data-ops-doe-money]').forEach(el=>el.hidden=!financial);
    const host=document.getElementById('opsDoeRows');host.replaceChildren();
    for(const entry of rows){const tr=document.createElement('tr');const day=String(entry.effective_date||'').split('-');
      const values=[entry.doe_reference,day.length===3?`${day[2]}-${day[1]}-${day[0]}`:'—',Number(entry.quantity||0).toLocaleString('en-US')];
      if(financial)values.push(money(entry.unit_price_difference),money(entry.doe_value));
      values.push(entry.status==='REVERSED'?'Reversed':'Posted',entry.remarks+(entry.reversal?.reason?' · Reversal: '+entry.reversal.reason:''));
      values.forEach((value,index)=>{const td=document.createElement('td');td.textContent=value??'—';if(index>=2&&index<(financial?5:3))td.className='numeric-cell';tr.append(td);});host.append(tr);
    }
    document.getElementById('opsDoeEmpty').hidden=rows.length>0;document.getElementById('opsDoeTable').hidden=!rows.length;
  };
  const editToggle=document.getElementById('opsEnableEdit'),editBadge=document.getElementById('opsDetailEditBadge');
  const transferAction=document.getElementById('opsSalesTransferAction'),transferToggle=document.getElementById('opsTransferLineToggle'),transferForm=document.getElementById('opsSalesTransferInlineForm'),transferError=document.getElementById('opsSalesTransferError'),transferSearch=document.getElementById('opsSalesTransferSearch'),transferSearchButton=document.getElementById('opsSalesTransferSearchButton'),transferSearchStatus=document.getElementById('opsSalesTransferSearchStatus'),transferResults=document.getElementById('opsSalesTransferResults'),transferTargetId=document.getElementById('opsSalesTransferTargetId'),transferSelected=document.getElementById('opsSalesTransferSelected'),transferSelectedName=document.getElementById('opsSalesTransferSelectedName'),transferReason=document.getElementById('opsSalesTransferReason'),transferReview=document.getElementById('opsReviewSalesTransfer'),transferConfirmPanel=document.getElementById('opsSalesTransferConfirmPanel'),transferConfirmText=document.getElementById('opsSalesTransferConfirmText'),transferConfirmRemark=document.getElementById('opsSalesTransferConfirmRemark'),transferConfirm=document.getElementById('opsConfirmSalesTransfer');
  let selectedTransferTarget=null;
  // A 0359 tab can finish loading its versioned script during a rolling release.
  const popup=window.OpsLinePopup || {
    reset(){}, documents(){},
    stock(value){ document.getElementById('opsDetailStockStatus').textContent=value||'—'; },
    line(row){
      const quantity = row.eligible_stock_qty != null ?
        ' · ' + BigInt(row.eligible_stock_qty).toLocaleString() + ' ' + (row.stock_unit || '') : '';
      this.stock((row.stock_status || '—') + quantity +
        (row.other_stock_units ? ' · Other units excluded' : ''));
      document.getElementById('opsDetailTitle').textContent=['ID '+row.id,row.po_number,row.line_number].join(' · ');
    }
  };
  const setEditing=(on)=>{editing=Boolean(on&&(lineCapabilities.can_edit||lineCapabilities.can_propose));detailModal?.classList.toggle("opd-editing",editing);detailForm?.querySelectorAll('[data-ops-detail-field]').forEach(el=>{const key=el.dataset.opsDetailField;let allow=editableKeys.has(key);if(key==='invoiced_qty'&&!currentLine?.can_correct_invoiced)allow=false;if(['adjustment_value','adjustment_description'].includes(key)&&currentLine?.line_type!=='PENALTY')allow=false;if(currentLine?.line_type==='PENALTY'&&['quantity','invoiced_qty','vat_rate','price_wo_vat'].includes(key))allow=false;if(el.tagName==='SELECT')el.disabled=!(editing&&allow);else if(el.type!=='hidden')el.readOnly=!(editing&&allow);el.classList.toggle('is-editable',editing&&allow);});if(detailNupco)detailNupco.readOnly=!(editing&&!lineCapabilities.can_propose);if(detailProduct)detailProduct.readOnly=!(editing&&!lineCapabilities.can_propose);if(editToggle)editToggle.checked=editing;if(editBadge)editBadge.hidden=!editing;document.getElementById('opsSaveEdit')?.toggleAttribute('hidden',!editing);document.getElementById('opsEditReasonSection')?.toggleAttribute('hidden',!editing);const label=document.getElementById('opsDetailModeLabel');if(label)label.textContent=editing?'Edit mode':'Read-only details';if(!editing){const reason=document.getElementById('opsEditReason');if(reason)reason.value='';}};
  const populate=(data)=>{detailForm?.querySelectorAll('option[data-historical]').forEach(o=>o.remove());currentLine=data;quantityMessage('');renderDoe(data.doe_details);const penaltySection=document.getElementById('opsPenaltyEntrySection');if(penaltySection)penaltySection.hidden=data.line_type!=='PENALTY';detailItemSelectionDirty=false;document.getElementById('opsDetailRef').textContent=data.operations_ref||'—';popup.line(data);detailForm?.querySelectorAll('[data-ops-detail-field]').forEach(el=>{const key=el.dataset.opsDetailField;let value=data[key]??'';if(key.startsWith('total_price')||key==='price_w_vat')value=value===''?'':money(value);if(el.tagName==='SELECT'&&value!==''&&!Array.from(el.options).some(o=>o.value===String(value))){const opt=document.createElement('option');opt.value=String(value);opt.textContent=key==='po_type_id'?`${data.po_type||'Historical PO Type'} (Inactive)`:key==='facility_type_id'?`${data.facility_type||'Historical Facility Type'} (Inactive)`:key==='delivery_mode'?`${value} (Historical)`:(key==='supervisor_user_id'?data.supervisor:data.med_rep)||`Historical User ${value}`;if(['po_type_id','facility_type_id','delivery_mode'].includes(key))opt.disabled=true;opt.dataset.historical='1';el.appendChild(opt);}el.value=value;if(key==='salesman_user_id'&&el.selectedOptions?.[0])el.selectedOptions[0].dataset.supervisorId=String(data.supervisor_user_id||'');});if(detailItemCode)detailItemCode.value=data.item_code||'';if(detailItemType)detailItemType.value=data.item_type||'';setDetailNupcoText(data.nupco_code||'');setDetailProductText(data.product_name||data.product_description||'');recalcTotals();};
  const resetTransferForm=()=>{selectedTransferTarget=null;if(transferForm)transferForm.hidden=true;if(transferError){transferError.hidden=true;transferError.textContent='';}if(transferSearch)transferSearch.value='';if(transferSearchStatus){transferSearchStatus.hidden=true;transferSearchStatus.textContent='';}if(transferResults){transferResults.hidden=true;transferResults.replaceChildren();}if(transferTargetId)transferTargetId.value='';if(transferSelected)transferSelected.hidden=true;if(transferSelectedName)transferSelectedName.textContent='—';if(transferReason)transferReason.value='';if(transferConfirmPanel)transferConfirmPanel.hidden=true;};
  const renderLineWorkflow=data=>{
    const classification=document.getElementById('opsOpenPoClassification');if(classification){classification.hidden=!data.can_edit||!data.line.po_editor_url;classification.href=data.line.po_editor_url||'#';}
    const history=document.getElementById('opsFulfillmentHistory');if(history){history.hidden=false;history.href=String(window.OPS_FULFILLMENT_URL_TEMPLATE||'').replace(/\/0(?=\/|$)/,`/${encodeURIComponent(String(data.line.id))}`);}
    const delivery=document.getElementById('opsRequestDelivery');if(delivery){delivery.hidden=!data.delivery_url;delivery.href=data.delivery_url||'#';}
    if(editToggle){editToggle.disabled=!(data.can_edit||data.can_propose);editToggle.closest('label').hidden=!(data.can_edit||data.can_propose);}
    const save=document.getElementById('opsSaveEdit');if(save)save.textContent=data.can_propose?'Submit Changes for Approval':'Save Changes';
    const host=document.getElementById('opsChangeHistory'),section=document.getElementById('opsChangeReview'),remarksLabel=document.getElementById('opsChangeRemarksLabel');
    host.replaceChildren();section.hidden=!(data.proposals||[]).length;remarksLabel.hidden=true;document.getElementById('opsChangeRemarks').value='';
    (data.proposals||[]).forEach(proposal=>{
      const card=document.createElement('section'),title=document.createElement('strong');title.textContent=`${proposal.status} · ${proposal.requester}`;card.append(title);
      const table=document.createElement('table');table.className='erp-table compact-table';const body=document.createElement('tbody');
      Object.entries(proposal.changes).forEach(([field,change])=>{const row=document.createElement('tr');[field.replaceAll('_',' '),change.old??'—',change.new??'—'].forEach(value=>{const cell=document.createElement('td');cell.textContent=String(value);row.append(cell);});body.append(row);});table.append(body);card.append(table);
      const note=document.createElement('p');note.textContent=`Reason: ${proposal.reason}${proposal.review_remarks?' · Review: '+proposal.review_remarks:''}`;card.append(note);
      if(proposal.can_review){remarksLabel.hidden=false;[['APPROVE','Approve Changes'],['REJECT','Reject'],['RETURN','Return for Edit']].forEach(([action,label])=>{const button=document.createElement('button');button.type='button';button.className='btn btn-secondary';button.textContent=label;button.addEventListener('click',async()=>{const remarks=document.getElementById('opsChangeRemarks').value.trim();if(action!=='APPROVE'&&!remarks){showError(detailError,'Review remarks are required.');return;}button.disabled=true;try{const response=await fetch(proposal.review_url,{method:'POST',headers:jsonHeaders,credentials:'same-origin',body:JSON.stringify({version:proposal.version,action,remarks})});const result=await response.json();if(!response.ok||!result.ok)throw new Error(result.error||'Review failed.');await openDetails(currentUrl);}catch(e){showError(detailError,e.message);}finally{button.disabled=false;}});card.append(button);});}
      host.append(card);
    });
  };
  const draftFields=()=>[...detailForm.querySelectorAll('[data-ops-detail-field],#opsEditReason,#opsDetailNupcoSearch,#opsDetailProductSearch')].filter(field=>!field.dataset.opsDetailField||editableKeys.has(field.dataset.opsDetailField));
  const fieldValue=field=>field.type==='checkbox'?field.checked:field.value;
  const detailState=()=>new Map(draftFields().map(field=>[field,fieldValue(field)]));
  let savedLine=new Map(), savingLine=false;
  const different=prior=>[...prior].filter(([field,value])=>field.isConnected && fieldValue(field)!==value);
  const rebaseLine=()=>{
    savedLine=detailState();
    for (const field of savedLine.keys()) window.ApexWorkspaceSwitch?.markClean(field);
  };
  const confirmDiscard=async()=>!savingLine && (!different(savedLine).length ||
    await window.erpDiscard('Your changes to this Sales Order line will be lost.'));
  function refreshRegister() {
    // Keep the modal and unrelated drafts alive. Refresh just the affected results.
    if (window.ApexResults?.supports() && window.ApexTabActivity?.active!==false) {
      void window.ApexResults.refresh(location.href,{historyMode:'replace'});
    } else if (!window.ApexWorkspaceSwitch?.hasUnsavedChanges() && window.ApexTabActivity?.active!==false) {
      location.reload();
    }
  }
  let lineLoad=null;
  const cancelLineLoad=()=>{
    popup.cancel?.();
    lineLoad?.abort();
    lineLoad=null;
    clearTimeout(quantityPreviewTimer);
    quantityPreviewRun++;
  };
  document.getElementById('opsAddDoe')?.addEventListener('click',()=>{
    if(savingLine || !currentLine?.doe_details?.post_url)return;
    if(different(savedLine).length){
      showError(detailError,'Save or discard your line changes before recording DOE.');
      return;
    }
    const identity=currentLine;
    detailError.hidden=true;
    window.OpsRecordDoe(identity.doe_details, async result=>{
      if(identity!==currentLine || String(identity.id)!==result.line.id)return;
      // The posting response is the committed history. Preserve it even if
      // a subsequent refresh of the live operational quantities fails.
      identity.doe_details.summary=result.line;
      identity.doe_details.entries=result.doe_entries;
      renderDoe(identity.doe_details);
      popup.line(identity);
      popup.invalidate?.();
      const message=document.getElementById('opsDetailState');
      message.textContent=result.message;
      savingLine=true;
      detailForm.inert=true;
      try{
        const url=new URL(currentUrl,location.href);
        url.searchParams.set('popup','1');
        const response=await fetch(url,{headers:{'Accept':'application/json'},credentials:'same-origin',cache:'no-store'});
        const refreshed=await response.json();
        if(!response.ok||!refreshed.ok||String(refreshed.line?.id)!==result.line.id)throw new Error();
        if(currentLine!==identity)return;
        lineCapabilities=refreshed;
        populate(refreshed.line);
        renderLineWorkflow(refreshed);
        setEditing(editing);
        rebaseLine();
      }catch{
        showError(detailError,'DOE was saved. Reopen the line to refresh the other quantities.');
      }finally{
        detailForm.inert=false;
        savingLine=false;
        if(window.ApexResults?.supports()&&window.ApexTabActivity?.active!==false)refreshRegister();
      }
    });
  });
  document.addEventListener('apex:inspect-line',event=>{
    const id=String(event.detail?.id||'');
    if(!/^\d{1,19}$/.test(id))return;
    const target=window.OPS_LINE_DETAILS_URL_TEMPLATE||document.querySelector('[data-ops-row]')?.dataset.url;
    if(!target)return;
    const u=new URL(target,location.href);
    u.pathname=u.pathname.replace(/\/\d+\/?$/, '/'+id);
    openDetails(u.href);
  });
  const openDetails=async(source,{edit=false}={})=>{
    if(!detailModal || savingLine)return;
    if(currentLine && detailModal.classList.contains('open') && !await confirmDiscard())return;
    cancelLineLoad();
    currentUrl=typeof source==='string'?source:source.dataset.url;
    const url=new URL(currentUrl,location.href);
    if(window.OpsLinePopup)url.searchParams.set(popup.connect?'popup':'history','1');
    const pending=new AbortController();
    lineLoad=pending;
    currentLine=null;
    savedLine=new Map();
    lineCapabilities={};
    resetTransferForm();
    if(transferAction)transferAction.hidden=true;
    detailLoading.hidden=false;
    detailForm.hidden=true;
    detailError.hidden=true;
    setEditing(false);
    popup.reset();
    setModal(detailModal,true);
    try{
      const response=await fetch(url,{headers:{'Accept':'application/json'},credentials:'same-origin',
        signal:pending.signal,cache:'no-store'});
      const data=await response.json();
      if(lineLoad!==pending)return;
      if(!response.ok||!data.ok)throw new Error(data.error||'Unable to load Operations record.');
      if((window.OpsLinePopup && !popup.connect && !data.documents) || String(data.line?.id)!==url.pathname.split('/').filter(Boolean).pop())
        throw new Error('The line could not be verified. Close the window and try again.');
      lineCapabilities=data;
      editableKeys.clear();
      (data.can_propose?data.proposal_fields:[...staffEditableKeys]).forEach(k=>editableKeys.add(k));
      proposalToken=crypto.randomUUID().replaceAll('-','');
      populate(data.line);
      renderLineWorkflow(data);
      if(transferAction)transferAction.hidden=!Boolean(data.can_transfer);
      const docButton=document.getElementById('opsPODocuments');
      if(docButton){docButton.dataset.docId=data.document_order_id||'';docButton.hidden=!data.document_order_id;}
      if (popup.connect) popup.connect(currentUrl, data.line.id);
      else popup.documents(data.documents);
      detailForm.hidden=false;
      document.getElementById('opsDetailState').textContent='';
      rebaseLine();
      if(edit&&(data.can_edit||data.can_propose))setEditing(true);
    }catch(e){
      if(lineLoad===pending && e.name!=='AbortError')showError(detailError,e.message);
    }finally{
      if(lineLoad===pending){detailLoading.hidden=true;lineLoad=null;}
    }
  };
  detailModal?.addEventListener('click',event=>{
    if(savingLine && event.target.closest('.opd-grid a'))event.preventDefault();
  });
  detailForm?.addEventListener('invalid',event=>{
    const section=event.target.closest('.opd-section');
    if(section){ popup.showDetails?.(); section.open=true; }
  },true);
  document.addEventListener('click',e=>{const row=e.target.closest('[data-ops-row]');if(!row||e.defaultPrevented||e.target.closest('a,button,input,select,textarea,label,[data-ops-no-row-open]'))return;openDetails(row);});
  document.addEventListener('keydown',e=>{const row=e.target.closest('[data-ops-row]');if(!row||e.target!==row||!(e.key==='Enter'||e.key===' '))return;e.preventDefault();openDetails(row);});
  document.addEventListener('click',e=>{const button=e.target.closest('[data-ops-edit-line]');if(button){e.stopPropagation();openDetails(button);}});
  const linkedLine=new URLSearchParams(location.search).get('open_line');
  if(linkedLine && /^[1-9][0-9]*$/.test(linkedLine)){
    const row=[...document.querySelectorAll('[data-ops-row]')].find(el=>el.dataset.url?.split('/').pop()===linkedLine);
    if(row)openDetails(row);
    else if(window.OPS_LINE_DETAILS_URL_TEMPLATE){const url=new URL(window.OPS_LINE_DETAILS_URL_TEMPLATE,location.origin);url.pathname=url.pathname.replace(/\/0\/?$/,`/${encodeURIComponent(linkedLine)}`);openDetails(url.toString());}
  }
  detailModal?.querySelectorAll('[data-ops-detail-close]').forEach(el=>el.addEventListener('click',async()=>{if(!await confirmDiscard())return;cancelLineLoad();rebaseLine();setModal(detailModal,false);currentLine=null;}));
  editToggle?.addEventListener('change',async()=>{
    if (!editToggle.checked) {
      if (!await confirmDiscard()) {editToggle.checked=true;return;}
      setEditing(false);
      if (currentLine) populate(currentLine);
      rebaseLine();
    } else setEditing(true);
  });
  document.getElementById('opsOpenPoClassification')?.addEventListener('click',async event=>{const target=event.currentTarget;const changes=detailChanges(collect(detailForm,'data-ops-detail-field'),currentLine);if(!editing||!Object.keys(changes).some(key=>!['updated_at','quantity_version'].includes(key)))return;event.preventDefault();if(await window.erpConfirm({title:'Open PO editor?',message:'Discard unsaved line changes and open the PO Type editor?',confirmText:'Discard & Open PO',cancelText:'Keep Editing'})) {rebaseLine();location.assign(target.href);}});
  detailForm?.querySelectorAll('[data-ops-detail-field="price_wo_vat"],[data-ops-detail-field="vat_rate"],[data-ops-detail-field="quantity"],[data-ops-detail-field="invoiced_qty"],[data-ops-detail-field="adjustment_value"]').forEach(el=>el.addEventListener('input',recalcTotals));
  const detailSupervisor=detailForm?.querySelector('[data-ops-detail-field="supervisor_user_id"]'),detailSalesman=detailForm?.querySelector('[data-ops-detail-field="salesman_user_id"]');
  detailSalesman?.addEventListener('change',()=>{const sid=detailSalesman.selectedOptions?.[0]?.dataset?.supervisorId||'';if(sid&&detailSupervisor)detailSupervisor.value=sid;});
  detailSupervisor?.addEventListener('change',()=>{const opt=detailSalesman?.selectedOptions?.[0];if(opt?.value&&opt.dataset.supervisorId&&opt.dataset.supervisorId!==detailSupervisor.value)detailSalesman.value='';});
  document.getElementById('opsSaveEdit')?.addEventListener('click',async()=>{const button=document.getElementById('opsSaveEdit');detailError.hidden=true;const reason=document.getElementById('opsEditReason')?.value.trim()||'';if(detailItemSelectionDirty&&!detailItemId?.value){showError(detailError,'Select the Product from Item Master before saving.');return;}const payload=detailChanges(collect(detailForm,'data-ops-detail-field'),currentLine);
    if(currentLine?.line_type!=='PENALTY'){delete payload.adjustment_value;delete payload.adjustment_description;}
    if(('quantity' in payload||'invoiced_qty' in payload)&&reason.length<5){showError(detailError,'Enter a correction reason of at least 5 characters.');return;}
    if (savingLine) return;
    const submitted=detailState(), identity=currentLine, endpoint=currentUrl;
    savingLine=true;
    payload.reason=reason;button.disabled=true;try{const r=await fetch(lineCapabilities.can_propose?lineCapabilities.proposal_url:currentUrl,{method:'POST',headers:jsonHeaders,credentials:'same-origin',body:JSON.stringify(lineCapabilities.can_propose?{...payload,submission_token:proposalToken}:payload)});const data=await r.json();if(!r.ok||!data.ok)throw new Error(data.error||'Unable to update Operations entry.');
    if (identity!==currentLine || endpoint!==currentUrl) return;
    const pendingEdits=different(submitted).map(([field])=>[field,fieldValue(field)]);
    if (data.line) {setEditing(false);populate(data.line);}
    else for (const [field,value] of submitted) {
      if (field.type==='checkbox') field.checked=value; else field.value=value;
    }
    popup.invalidate?.();
    setEditing(false);
    rebaseLine();
    if (pendingEdits.length) {
      setEditing(true);
      for (const [field,value] of pendingEdits) {
        if (field.type==='checkbox') field.checked=value; else field.value=value;
        field.dispatchEvent(new Event('input',{bubbles:true}));
      }
    }
    document.getElementById('opsDetailState').textContent=(data.message||'Saved.')+
      (pendingEdits.length?' Later edits are still unsaved.':'');
    proposalToken=crypto.randomUUID().replaceAll('-','');
    refreshRegister();
  }catch(e){showError(detailError,e.message);}finally{savingLine=false;button.disabled=false;}});


  // Sales assignment transfer is a separate workflow action from stored-data Edit mode.
  // It stays inside the Line Details popup and performs committed server-side target search.
  const lineTransferUrl=(template,lineId)=>String(template||'').replace(/\/0\/(transfer-sales|transfer-targets)(?=$|\?)/,`/${lineId}/$1`);
  const selectTransferTarget=(target)=>{selectedTransferTarget=target;if(transferTargetId)transferTargetId.value=String(target.user_id);if(transferSelectedName)transferSelectedName.textContent=target.display_name||target.username||`User ${target.user_id}`;if(transferSelected)transferSelected.hidden=false;if(transferResults)transferResults.querySelectorAll('button').forEach(button=>button.classList.toggle('is-selected',String(button.dataset.userId)===String(target.user_id)));if(transferConfirmPanel)transferConfirmPanel.hidden=true;};
  const runTransferSearch=async()=>{if(!currentLine)return;const q=transferSearch?.value.trim()||'';if(!q){showError(transferError,'Type a Salesman name or username, then press Enter.');transferSearch?.focus();return;}if(transferError)transferError.hidden=true;if(transferSearchButton)transferSearchButton.disabled=true;if(transferSearchStatus){transferSearchStatus.hidden=false;transferSearchStatus.textContent='Searching...';}if(transferResults){transferResults.hidden=true;transferResults.replaceChildren();}try{const base=lineTransferUrl(window.OPS_TRANSFER_TARGETS_URL_TEMPLATE,currentLine.id);const url=new URL(base,location.origin);url.searchParams.set('q',q);const r=await fetch(url,{headers:{'Accept':'application/json'},credentials:'same-origin'});const data=await r.json().catch(()=>({}));if(!r.ok||data.ok===false)throw new Error(data.error||'Unable to search Salesmen.');const rows=Array.isArray(data.results)?data.results:[];if(transferSearchStatus){transferSearchStatus.hidden=false;transferSearchStatus.textContent=rows.length?`${rows.length} matching Salesman${rows.length===1?'':'s'}`:'No matching active Salesmen found.';}if(transferResults){rows.forEach(row=>{const button=document.createElement('button');button.type='button';button.className='ops-transfer-target-option';button.dataset.userId=String(row.user_id);button.innerHTML=`<strong>${escapeHtml(row.display_name||row.username||'Salesman')}</strong><small>${escapeHtml(row.role_label||'MedRep')}</small>${row.username?`<small>${escapeHtml(row.username)}</small>`:''}`;button.addEventListener('click',()=>selectTransferTarget(row));transferResults.append(button);});transferResults.hidden=!rows.length;}}catch(e){showError(transferError,e.message);if(transferSearchStatus)transferSearchStatus.hidden=true;}finally{if(transferSearchButton)transferSearchButton.disabled=false;}};
  transferToggle?.addEventListener('click',()=>{if(!currentLine)return;const opening=Boolean(transferForm?.hidden);resetTransferForm();if(transferForm)transferForm.hidden=!opening;if(opening){const current=document.getElementById('opsSalesTransferCurrent');if(current)current.textContent=currentLine.med_rep||'—';transferSearch?.focus();}});
  transferSearchButton?.addEventListener('click',runTransferSearch);
  transferSearch?.addEventListener('keydown',e=>{if(e.key!=='Enter')return;e.preventDefault();runTransferSearch();});
  document.getElementById('opsCancelSalesTransfer')?.addEventListener('click',resetTransferForm);
  document.getElementById('opsBackSalesTransfer')?.addEventListener('click',()=>{if(transferConfirmPanel)transferConfirmPanel.hidden=true;});
  transferReview?.addEventListener('click',()=>{if(transferError)transferError.hidden=true;const targetId=Number.parseInt(transferTargetId?.value||'',10);const remark=transferReason?.value.trim()||'';if(!Number.isInteger(targetId)||!selectedTransferTarget){showError(transferError,'Select the Salesman to receive this Operations Line.');return;}if(!remark){showError(transferError,'Transfer Remark is required.');transferReason?.focus();return;}if(transferConfirmText)transferConfirmText.textContent=`Transfer Line ${currentLine?.line_number||'—'} from ${currentLine?.med_rep||'Unassigned'} to ${selectedTransferTarget.display_name}?`;if(transferConfirmRemark)transferConfirmRemark.textContent=`Remark: ${remark}`;if(transferConfirmPanel)transferConfirmPanel.hidden=false;transferConfirmPanel?.scrollIntoView({block:'nearest',behavior:'smooth'});});
  transferConfirm?.addEventListener('click',async()=>{if(!currentLine||!selectedTransferTarget)return;const targetId=Number.parseInt(transferTargetId?.value||'',10);const remark=transferReason?.value.trim()||'';if(!Number.isInteger(targetId)||!remark){showError(transferError,'Select a Salesman and enter the mandatory Transfer Remark.');return;}transferConfirm.disabled=true;if(transferError)transferError.hidden=true;try{const url=lineTransferUrl(window.OPS_TRANSFER_URL_TEMPLATE,currentLine.id);const r=await fetch(url,{method:'POST',headers:jsonHeaders,credentials:'same-origin',body:JSON.stringify({target_salesman_user_id:targetId,reason:remark})});const data=await r.json().catch(()=>({}));if(!r.ok||!data.ok)throw new Error(data.error||'Unable to transfer the Sales assignment.');window.erpPhase4?.toast?.(data.message||'Sales assignment transferred successfully.');resetTransferForm();setModal(detailModal,false);refreshRegister();}catch(e){showError(transferError,e.message);if(transferConfirmPanel)transferConfirmPanel.hidden=true;}finally{transferConfirm.disabled=false;}});

  // Password-protected, reason-required soft removal. Password is sent only to this request and never stored client-side.
  const removeModal=document.getElementById('opsRemoveModal'),removeError=document.getElementById('opsRemoveError'),removePassword=document.getElementById('opsRemovePassword'),removeReason=document.getElementById('opsRemoveReason');
  document.getElementById('opsRemoveLineButton')?.addEventListener('click',()=>{if(!currentLine)return;document.getElementById('opsRemoveId').textContent=currentLine.id??'—';document.getElementById('opsRemovePo').textContent=currentLine.po_number||'—';document.getElementById('opsRemoveLine').textContent=currentLine.line_number||'—';document.getElementById('opsRemoveProduct').textContent=currentLine.product_name||currentLine.product_description||'—';if(removePassword)removePassword.value='';if(removeReason)removeReason.value='';if(removeError)removeError.hidden=true;setModal(detailModal,false);setModal(removeModal,true);removePassword?.focus();});
  removeModal?.querySelectorAll('[data-ops-remove-close]').forEach(el=>el.addEventListener('click',()=>setModal(removeModal,false)));
  document.getElementById('opsConfirmRemove')?.addEventListener('click',async()=>{const button=document.getElementById('opsConfirmRemove');if(removeError)removeError.hidden=true;const password=removePassword?.value||'',reason=removeReason?.value.trim()||'';if(!password){showError(removeError,'Current Password is required.');return;}if(!reason){showError(removeError,'Reason is required.');return;}if(!currentUrl){showError(removeError,'Operations record is not available.');return;}button.disabled=true;try{const r=await fetch(`${currentUrl}/remove`,{method:'POST',headers:jsonHeaders,credentials:'same-origin',body:JSON.stringify({password,reason,confirm:true})});const data=await r.json();if(!r.ok||!data.ok)throw new Error(data.error||'Unable to remove Operations line.');if(removePassword)removePassword.value='';window.ApexWorkspaceSwitch?.markClean(removeModal);setModal(removeModal,false);refreshRegister();}catch(e){if(removePassword)removePassword.value='';showError(removeError,e.message);removePassword?.focus();}finally{button.disabled=false;}});
})();

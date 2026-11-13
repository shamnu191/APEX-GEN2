(() => {
  const csrf = document.querySelector('meta[name="csrf-token"]')?.content || '';
  const setModal = (modal, open) => {
    if (!modal) return;
    modal.classList.toggle('open', open);
    modal.setAttribute('aria-hidden', open ? 'false' : 'true');
    document.body.classList.toggle('modal-open', open);
  };
  const fetchJson = async (url, options={}) => {
    const response = await fetch(url, {credentials:'same-origin', cache:'no-store', ...options});
    const data = await response.json().catch(()=>({}));
    if (!response.ok || data.ok === false) throw new Error(data.message || `Request failed (HTTP ${response.status}).`);
    return data;
  };

  // Supplier Master
  const sm = document.getElementById('supplierMasterModal');
  if (sm) {
    const add = document.getElementById('addSupplierButton'), enable = document.getElementById('enableSupplierEdit'), save = document.getElementById('saveSupplierButton');
    const controls = document.getElementById('supplierEditControls'), reasonWrap = document.getElementById('supplierReasonWrap'), activeWrap = document.getElementById('supplierActiveWrap');
    const error = document.getElementById('supplierModalError');
    const fields = {
      company_name: document.getElementById('supplierCompanyName'), email: document.getElementById('supplierEmail'), rep_name: document.getElementById('supplierRepName'),
      contact_number: document.getElementById('supplierContactNumber'), address: document.getElementById('supplierAddress')
    };
    const active = document.getElementById('supplierIsActive'), reason = document.getElementById('supplierEditReason');
    let current=null, updateUrl='', createUrl=add?.dataset.createUrl || '', isNew=false, dirty=false;
    const showError=(m)=>{ if(error){error.textContent=m;error.hidden=false;} };
    const clearError=()=>{ if(error){error.hidden=true;error.textContent='';} };
    const setEditing=(editing)=>{ Object.values(fields).forEach(el=>{if(el)el.readOnly=!editing;}); if(activeWrap)activeWrap.hidden=!editing; if(save)save.hidden=!editing; if(reasonWrap)reasonWrap.hidden=!editing || isNew; if(enable)enable.checked=editing; };
    const fill=(row)=>{ document.getElementById('supplierModalRef').textContent=row?.supplier_ref||'NEW'; fields.company_name.value=row?.company_name||''; fields.email.value=row?.email||''; fields.rep_name.value=row?.rep_name||''; fields.contact_number.value=row?.contact_number||''; fields.address.value=row?.address||''; if(active)active.checked=row?.is_active!==false; document.getElementById('supplierStatusText').textContent=row?.status||'Active'; document.getElementById('supplierCreated').textContent=row?.created_at||'—'; document.getElementById('supplierUpdated').textContent=row?.updated_at||'—'; window.ApexFactoryAccess?.load(row); };
    const openExisting=async(button)=>{ clearError(); isNew=false; dirty=false; updateUrl=button.dataset.updateUrl; setModal(sm,true); if(controls)controls.hidden=true; setEditing(false); try{ const data=await fetchJson(button.dataset.detailsUrl,{headers:{Accept:'application/json'}}); current=data.supplier; fill(current); if(controls)controls.hidden=!current.can_edit; }catch(e){showError(e.message);} };
    const openNew=()=>{ clearError(); isNew=true; dirty=false; current=null; updateUrl=createUrl; setModal(sm,true); fill({is_active:true,status:'Active'}); if(controls)controls.hidden=true; setEditing(true); document.getElementById('supplierModalTitle').textContent='Add Supplier'; fields.company_name.focus(); };
    const close=async()=>{ if(dirty && save && !save.hidden && window.erpConfirm){ const ok=await window.erpConfirm({title:'Discard Supplier Changes?',message:'Unsaved Supplier changes will be discarded.',confirmText:'Discard Changes',cancelText:'Keep Editing',danger:true}); if(!ok)return; } setModal(sm,false); current=null;dirty=false;isNew=false; };
    Object.values(fields).forEach(el=>el?.addEventListener('input',()=>dirty=true)); active?.addEventListener('change',()=>dirty=true); enable?.addEventListener('change',()=>{setEditing(enable.checked); if(!enable.checked && current){fill(current);dirty=false;}});
    add?.addEventListener('click',openNew); document.addEventListener('click',event=>{const b=event.target.closest('.supplier-details-trigger');if(b){event.preventDefault();openExisting(b);}}); sm.querySelectorAll('[data-supplier-modal-close]').forEach(b=>b.addEventListener('click',close));
    save?.addEventListener('click',async()=>{ clearError(); if(!Object.values(fields).every(el=>el?.reportValidity())) return; const payload={company_name:fields.company_name.value,email:fields.email.value,rep_name:fields.rep_name.value,contact_number:fields.contact_number.value,address:fields.address.value,is_active:active?.checked!==false,edit_reason:reason?.value||''}; save.disabled=true; try{const data=await fetchJson(updateUrl,{method:'POST',headers:{'Content-Type':'application/json','X-CSRFToken':csrf,Accept:'application/json'},body:JSON.stringify(payload)});dirty=false;setModal(sm,false);window.location.reload();}catch(e){showError(e.message);}finally{save.disabled=false;}});
    document.addEventListener('keydown',e=>{if(e.key==='Escape'&&sm.classList.contains('open'))close();});
  }

  // Item Type Master
  const tm=document.getElementById('itemTypeMasterModal');
  if(tm){
    const add=document.getElementById('addItemTypeButton'),enable=document.getElementById('enableItemTypeEdit'),save=document.getElementById('saveItemTypeButton'),controls=document.getElementById('itemTypeEditControls');
    const code=document.getElementById('itemTypeCode'),name=document.getElementById('itemTypeName'),active=document.getElementById('itemTypeIsActive'),activeWrap=document.getElementById('itemTypeActiveWrap'),reasonWrap=document.getElementById('itemTypeReasonWrap'),reason=document.getElementById('itemTypeEditReason'),error=document.getElementById('itemTypeModalError');
    let current=null,url='',isNew=false,dirty=false;
    const showError=m=>{error.textContent=m;error.hidden=false;};const clear=()=>{error.hidden=true;error.textContent='';};
    const edit=on=>{code.readOnly=!on;name.readOnly=!on;if(activeWrap)activeWrap.hidden=!on;if(save)save.hidden=!on;if(reasonWrap)reasonWrap.hidden=!on||isNew;if(enable)enable.checked=on;};
    const fill=row=>{code.value=row?.code||'';name.value=row?.name||'';if(active)active.checked=row?.is_active!==false;document.getElementById('itemTypeStatusText').textContent=row?.status||'Active';document.getElementById('itemTypeCreated').textContent=row?.created_at||'—';document.getElementById('itemTypeUpdated').textContent=row?.updated_at||'—';};
    const open=async b=>{clear();isNew=false;dirty=false;url=b.dataset.updateUrl;setModal(tm,true);edit(false);if(controls)controls.hidden=true;try{const d=await fetchJson(b.dataset.detailsUrl,{headers:{Accept:'application/json'}});current=d.item_type;fill(current);if(controls)controls.hidden=!current.can_edit;}catch(e){showError(e.message);}};
    const openNew=()=>{clear();isNew=true;dirty=false;current=null;url=add.dataset.createUrl;fill({is_active:true,status:'Active'});if(controls)controls.hidden=true;setModal(tm,true);edit(true);document.getElementById('itemTypeModalTitle').textContent='Add Item Type';code.focus();};
    const close=async()=>{if(dirty&&!save.hidden&&window.erpConfirm){const ok=await window.erpConfirm({title:'Discard Item Type Changes?',message:'Unsaved Item Type changes will be discarded.',confirmText:'Discard Changes',cancelText:'Keep Editing',danger:true});if(!ok)return;}setModal(tm,false);dirty=false;};
    [code,name].forEach(el=>el.addEventListener('input',()=>dirty=true));active?.addEventListener('change',()=>dirty=true);enable?.addEventListener('change',()=>{edit(enable.checked);if(!enable.checked&&current){fill(current);dirty=false;}});add?.addEventListener('click',openNew);document.addEventListener('click',event=>{const b=event.target.closest('.item-type-details-trigger');if(b){event.preventDefault();open(b);}});tm.querySelectorAll('[data-item-type-modal-close]').forEach(b=>b.addEventListener('click',close));
    save?.addEventListener('click',async()=>{clear();if(!code.reportValidity()||!name.reportValidity())return;save.disabled=true;try{await fetchJson(url,{method:'POST',headers:{'Content-Type':'application/json','X-CSRFToken':csrf,Accept:'application/json'},body:JSON.stringify({code:code.value,name:name.value,is_active:active?.checked!==false,edit_reason:reason?.value||''})});dirty=false;setModal(tm,false);window.location.reload();}catch(e){showError(e.message);}finally{save.disabled=false;}});document.addEventListener('keydown',e=>{if(e.key==='Escape'&&tm.classList.contains('open'))close();});
  }
})();

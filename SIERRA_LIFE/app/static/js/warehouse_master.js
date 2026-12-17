(() => {
  'use strict';
  const modal = document.getElementById('warehouseMasterModal');
  if (!modal) return;
  const csrf = document.querySelector('meta[name="csrf-token"]')?.content || '';
  const addButton = document.getElementById('addWarehouseButton');
  const title = document.getElementById('warehouseModalTitle');
  const error = document.getElementById('warehouseModalError');
  const enableEdit = document.getElementById('enableWarehouseEdit');
  const editControls = document.getElementById('warehouseEditControls');
  const save = document.getElementById('saveWarehouseButton');
  const activeWrap = document.getElementById('warehouseActiveWrap');
  const reasonWrap = document.getElementById('warehouseReasonWrap');
  const fields = {
    code: document.getElementById('warehouseCode'), name: document.getElementById('warehouseName'),
    rack: document.getElementById('warehouseRackBased'), enabled3d: document.getElementById('warehouse3dEnabled'),
    description: document.getElementById('warehouseDescription'), address: document.getElementById('warehouseAddress'),
    active: document.getElementById('warehouseIsActive'), reason: document.getElementById('warehouseEditReason'),
  };
  let original = null, updateUrl = '', createUrl = addButton?.dataset.createUrl || '', creating = false;
  const bool = v => Boolean(v);
  const showError = message => { error.textContent = message || ''; error.hidden = !message; };
  const open = () => { modal.classList.add('open'); modal.setAttribute('aria-hidden', 'false'); };
  const close = () => { modal.classList.remove('open'); modal.setAttribute('aria-hidden', 'true'); showError(''); };
  const setEditable = enabled => {
    fields.code.readOnly = !enabled; fields.name.readOnly = !enabled; fields.description.readOnly = !enabled; fields.address.readOnly = !enabled;
    fields.rack.disabled = !enabled; fields.enabled3d.disabled = !enabled; fields.active.disabled = !enabled;
    if (save) save.hidden = !enabled;
    if (activeWrap) activeWrap.hidden = !enabled;
    if (reasonWrap) reasonWrap.hidden = !enabled || creating;
  };
  const fill = row => {
    fields.code.value = row.warehouse_code || ''; fields.name.value = row.warehouse_name || '';
    fields.rack.checked = bool(row.is_rack_based); fields.enabled3d.checked = bool(row.is_3d_enabled); fields.active.checked = bool(row.is_active);
    fields.description.value = row.description || ''; fields.address.value = row.address || ''; fields.reason.value = '';
    document.getElementById('warehouseStatusText').textContent = row.status || 'Active';
    document.getElementById('warehouseCreated').textContent = row.created_at || '—'; document.getElementById('warehouseUpdated').textContent = row.updated_at || '—';
  };
  const payload = () => ({
    warehouse_code: fields.code.value, warehouse_name: fields.name.value,
    is_rack_based: fields.rack.checked, is_3d_enabled: fields.enabled3d.checked, is_active: fields.active.checked,
    description: fields.description.value, address: fields.address.value, edit_reason: fields.reason.value,
  });
  const post = async (url, body) => {
    const response = await fetch(url, {method:'POST', credentials:'same-origin', headers:{'Content-Type':'application/json','X-CSRFToken':csrf,'Accept':'application/json'}, body:JSON.stringify(body)});
    const data = await response.json().catch(() => ({}));
    if (!response.ok || data.ok === false) throw new Error(data.message || 'Unable to save Warehouse.');
    return data;
  };
  document.querySelectorAll('.warehouse-details-trigger').forEach(button => button.addEventListener('click', async () => {
    creating = false; updateUrl = button.dataset.updateUrl || ''; showError('');
    try {
      const response = await fetch(button.dataset.detailsUrl, {credentials:'same-origin', headers:{Accept:'application/json'}}); const data = await response.json();
      if (!response.ok || !data.ok) throw new Error(data.message || 'Unable to load Warehouse.');
      original = data.warehouse; fill(original); title.textContent = 'Warehouse Details';
      if (editControls) editControls.hidden = !original.can_edit; if (enableEdit) enableEdit.checked = false; setEditable(false); open();
    } catch (err) { window.erpPhase4?.toast?.(err.message || 'Unable to load Warehouse.'); }
  }));
  addButton?.addEventListener('click', () => {
    creating = true; original = null; updateUrl = ''; showError(''); title.textContent = 'Add Warehouse';
    fill({warehouse_code:'', warehouse_name:'', is_rack_based:true, is_3d_enabled:false, is_active:true, status:'Active'});
    if (editControls) editControls.hidden = true; setEditable(true); open();
  });
  enableEdit?.addEventListener('change', () => { if (!creating && original) { fill(original); setEditable(enableEdit.checked); } });
  fields.rack?.addEventListener('change', () => { if (!fields.rack.checked) fields.enabled3d.checked = false; });
  save?.addEventListener('click', async () => {
    showError(''); save.disabled = true;
    try {
      if (!creating && !String(fields.reason.value || '').trim()) throw new Error('Reason for Edit is required.');
      const acknowledge = window.ApexWorkspaceSwitch?.captureSave?.(modal);
      const data = await post(creating ? createUrl : updateUrl, payload());
      acknowledge?.();
      window.erpPhase4?.toast?.(data.message || 'Warehouse saved.');
      if (!window.ApexWorkspaceSwitch?.hasUnsavedChanges()) window.location.reload();
      else save.disabled=false;
    } catch (err) { showError(err.message || 'Unable to save Warehouse.'); save.disabled = false; }
  });
  modal.querySelectorAll('[data-warehouse-modal-close]').forEach(el => el.addEventListener('click', close));
  document.addEventListener('keydown', e => { if (e.key === 'Escape' && modal.classList.contains('open')) close(); });
})();

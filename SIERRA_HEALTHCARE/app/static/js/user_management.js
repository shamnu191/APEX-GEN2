(() => {
  'use strict';
  const csrf = document.querySelector('meta[name="csrf-token"]')?.content || '';
  const headers = () => ({'Content-Type': 'application/json', 'Accept': 'application/json', 'X-CSRFToken': csrf, 'X-APEX-Workspace': document.body.dataset.workspace || 'healthcare'});
  const copyText = async value => {
    if (navigator.clipboard?.writeText) { try { await navigator.clipboard.writeText(value); return true; } catch (_) {} }
    const area = document.createElement('textarea'); area.value = value; area.setAttribute('readonly', ''); area.style.position = 'fixed'; area.style.opacity = '0'; document.body.appendChild(area); area.select();
    let copied = false; try { copied = document.execCommand('copy'); } catch (_) {} area.remove(); return copied;
  };
  const setModal = (modal, open) => { if (!modal) return; modal.classList.toggle('open', open); modal.setAttribute('aria-hidden', open ? 'false' : 'true'); document.body.classList.toggle('modal-open', Boolean(document.querySelector('.erp-modal.open'))); };
  const showError = (element, message) => { if (!element) return; element.textContent = message || ''; element.hidden = !message; };
  const send = async (url, payload, method = 'POST') => {
    let response;
    try { response = await fetch(url, {method, credentials: 'same-origin', headers: headers(), ...(method === 'GET' ? {} : {body: JSON.stringify(payload || {})})}); }
    catch (_) { throw new Error(method === 'GET' ? 'Saved Access could not be loaded. Check the connection and retry.' : 'The save outcome could not be verified. Retry the original request; your selections are preserved.'); }
    let data; try { data = await response.json(); } catch (_) { throw new Error('The save outcome could not be verified. Your selections and original operation are preserved. Retry the same request or reload Saved Access.'); }
    if (!response.ok || data.ok === false) throw new Error(data.message || data.error || 'The save outcome could not be verified. Retry the original operation; your selections are preserved.');
    return data;
  };
  const accessSnapshot = data => data.access_matrix || data;
  const statusText = snapshot => ['healthcare', 'life'].map(workspace => {
    const state = snapshot?.workspaces?.[workspace]; if (!state) return '';
    const name = workspace === 'healthcare' ? 'Sierra Healthcare' : 'Sierra Life';
    return `${name}: ${state.error || state.message || String(state.status || 'Saved').replaceAll('_', ' ')}`;
  }).filter(Boolean).join('\n');
  const busyControls = new WeakMap();
  const lockControls = (container, locked) => {
    if (locked) {
      const records = Array.from(container.querySelectorAll('input,select,textarea,button')).map(element => [element, element.disabled]);
      busyControls.set(container, records); records.forEach(([element]) => { element.disabled = true; });
    } else {
      (busyControls.get(container) || []).forEach(([element, disabled]) => { element.disabled = disabled; }); busyControls.delete(container);
    }
  };
  const bindRefresh = (container, matrix, error, status, onSnapshot) => {
    if (!matrix) return;
    const save = container.querySelector('[data-create-submit],#saveUserChanges');
    const setRefreshBusy = busy => {
      matrix.setBusy(busy);
      if (save) save.disabled = busy || (container.dataset.createUrl && (!matrix.snapshot.review_token || !matrix.editing));
    };
    matrix.root.addEventListener('uam:refresh', async () => {
      if (!container.dataset.accessRefreshUrl) return;
      showError(error, ''); setRefreshBusy(true);
      try { const data = await send(container.dataset.accessRefreshUrl, null, 'GET'); matrix.applySnapshot(accessSnapshot(data)); onSnapshot?.(); if (status) status.textContent = 'Saved permissions reloaded.'; }
      catch (failure) { showError(error, failure.message); }
      finally { setRefreshBusy(false); }
    });
    matrix.root.addEventListener('uam:retry', async event => {
      if (!container.dataset.accessRetryUrl) return;
      showError(error, ''); setRefreshBusy(true);
      try {
        const data = await send(container.dataset.accessRetryUrl, {operation_id: event.detail.operationId || null});
        if (data.access_matrix) matrix.applySnapshot(data.access_matrix, {preserveRejected: true});
        onSnapshot?.(); if (status) status.textContent = data.message || statusText(accessSnapshot(data));
      } catch (failure) { showError(error, failure.message); }
      finally { setRefreshBusy(false); }
    });
  };
  const bindAdministrator = (checkbox, matrix, error) => {
    const sync = () => matrix?.setRoleProtected(!!checkbox?.checked);
    checkbox?.addEventListener('change', () => {
      if (matrix?.state('life').status === 'PENDING' && checkbox.checked !== !!matrix.snapshot.protected_admin) {
        checkbox.checked = !!matrix.snapshot.protected_admin;
        showError(error, 'Retry the pending Sierra Life access update before changing Administrator. Other account fields and Healthcare submodule access can still be saved.');
        sync();
      } else if (checkbox.checked && matrix?.isDirty()) {
        checkbox.checked = false;
        matrix.confirm('Enable Administrator', 'There are unsaved submodule selections. Discard those selections and enable Administrator, or cancel to save them separately first. Existing saved ordinary grants remain preserved.', () => {
          matrix.reset(); checkbox.checked = true; matrix.invalidateOperation(); sync();
        }, 'Discard & Enable Administrator');
      } else sync();
    });
    sync(); return sync;
  };
  const openCreateEditor = async (modal, matrix, error, opener, submit, afterLoad, focus) => {
    const label = opener.textContent;
    opener.disabled = true; opener.textContent = 'Loading User Access…'; submit.disabled = true;
    matrix.setEditing(false); matrix.setBusy(true);
    try {
      const data = await send(modal.dataset.accessRefreshUrl, null, 'GET');
      matrix.applySnapshot(accessSnapshot(data)); matrix.setEditing(true); afterLoad();
      submit.disabled = !matrix.snapshot.review_token;
    } catch (failure) { showError(error, failure.message); }
    finally {
      matrix.setBusy(false); opener.disabled = false; opener.textContent = label;
      setModal(modal, true); focus.focus();
    }
  };
  const passwordModal = document.getElementById('passwordOnceModal');
  let createdDetailsUrl = '';
  const showPasswordResult = data => {
    document.getElementById('createdUsername').textContent = data.username || '—';
    document.getElementById('createdTemporaryPassword').textContent = data.temporary_password || 'Use Reset Password';
    const copy = document.getElementById('copyTemporaryPassword'); if (copy) copy.hidden = !data.temporary_password;
    const status = document.getElementById('createdAccessStatus');
    if (status) { status.textContent = data.message || statusText(data.access_matrix); status.hidden = !status.textContent; }
    createdDetailsUrl = data.details_url || ''; setModal(passwordModal, true);
  };
  document.getElementById('copyTemporaryPassword')?.addEventListener('click', async () => { const button = document.getElementById('copyTemporaryPassword'); button.textContent = await copyText(document.getElementById('createdTemporaryPassword').textContent) ? 'Copied' : 'Select & Copy'; });
  document.getElementById('finishUserCreation')?.addEventListener('click', () => { if (createdDetailsUrl) location.assign(createdDetailsUrl); else location.reload(); });

  const staffModal = document.getElementById('addUserModal'), staffMatrix = window.ApexAccessMatrix?.get('createPermissionMatrix');
  const staffSalesEnabled = document.getElementById('newStaffSalesEnabled'), staffSalesRole = document.getElementById('newStaffSalesRole');
  const syncStaffSales = () => { const fields = document.getElementById('newStaffSalesFields'), supervisor = document.getElementById('newStaffSalesSupervisorField'); if (fields) fields.hidden = !staffSalesEnabled?.checked; if (supervisor) supervisor.hidden = !staffSalesEnabled?.checked || staffSalesRole?.value !== 'SALESMAN'; };
  staffSalesEnabled?.addEventListener('change', syncStaffSales); staffSalesRole?.addEventListener('change', syncStaffSales); syncStaffSales();
  if (staffModal && staffMatrix) {
    const error = document.getElementById('addUserError'), username = document.getElementById('newUsername'), email = document.getElementById('newUserEmail');
    const syncAdministrator = bindAdministrator(document.getElementById('newAdministrator'), staffMatrix, error);
    bindRefresh(staffModal, staffMatrix, error, null, () => { staffMatrix.setEditing(true); syncAdministrator(); });
    staffModal.addEventListener('input', event => { if (!event.target.closest('[data-access-matrix]')) staffMatrix.invalidateOperation(); });
    staffModal.addEventListener('change', event => { if (!event.target.closest('[data-access-matrix]')) staffMatrix.invalidateOperation(); });
    document.getElementById('openAddUser')?.addEventListener('click', async event => {
      showError(error, ''); username.value = ''; email.value = ''; document.getElementById('newAdministrator').checked = false; document.getElementById('newStaffAccess').value = '1';
      staffSalesEnabled.checked = false; document.getElementById('newStaffSalesName').value = ''; staffSalesRole.value = 'SUPERVISOR'; document.getElementById('newStaffSalesSupervisor').value = '';
      syncStaffSales(); staffMatrix.reset(); syncAdministrator();
      await openCreateEditor(staffModal, staffMatrix, error, event.currentTarget, document.getElementById('createUserButton'), syncAdministrator, username);
    });
    staffModal.querySelectorAll('[data-user-modal-close]').forEach(element => element.addEventListener('click', () => setModal(staffModal, false)));
    document.getElementById('createUserButton')?.addEventListener('click', async () => {
      if (!staffMatrix.snapshot.review_token || !staffMatrix.editing) { showError(error, 'Refresh Saved Access before creating the user.'); return; }
      showError(error, ''); const emailValue = email.value.trim(); if (!emailValue) { showError(error, 'Email is required.'); email.focus(); return; }
      const payload = {username: username.value.trim(), email: emailValue, access_matrix: staffMatrix.payload(), enable_sales_account: !!staffSalesEnabled.checked, is_admin: !!document.getElementById('newAdministrator').checked, staff_access: document.getElementById('newStaffAccess').value !== '0', full_name: document.getElementById('newStaffSalesName').value.trim(), sales_role: staffSalesRole.value, supervisor_user_id: staffSalesRole.value === 'SALESMAN' ? document.getElementById('newStaffSalesSupervisor').value || null : null};
      lockControls(staffModal, true); staffMatrix.setBusy(true);
      try { const data = await send(staffModal.dataset.createUrl, payload); setModal(staffModal, false); staffMatrix.invalidateOperation(); showPasswordResult(data); }
      catch (failure) { showError(error, failure.message); }
      finally { lockControls(staffModal, false); staffMatrix.setBusy(false); }
    });
  }
  const salesModal = document.getElementById('addSalesUserModal'), salesMatrix = window.ApexAccessMatrix?.get('salesPermissionMatrix');
  if (salesModal && salesMatrix) {
    const error = document.getElementById('addSalesUserError'), role = document.getElementById('newSalesRole'), supervisorField = document.getElementById('newSalesSupervisorField'), supervisor = document.getElementById('newSalesSupervisor');
    const syncAdministrator = bindAdministrator(document.getElementById('newSalesAdministrator'), salesMatrix, error);
    const syncRole = () => { const salesman = role.value === 'SALESMAN'; supervisorField.hidden = !salesman; if (!salesman) supervisor.value = ''; };
    role.addEventListener('change', syncRole); syncRole(); bindRefresh(salesModal, salesMatrix, error, null, () => { salesMatrix.setEditing(true); syncAdministrator(); });
    salesModal.addEventListener('input', event => { if (!event.target.closest('[data-access-matrix]')) salesMatrix.invalidateOperation(); });
    salesModal.addEventListener('change', event => { if (!event.target.closest('[data-access-matrix]')) salesMatrix.invalidateOperation(); });
    document.getElementById('openAddSalesUser')?.addEventListener('click', async event => {
      showError(error, ''); ['newSalesFullName', 'newSalesUsername', 'newSalesEmail'].forEach(id => { document.getElementById(id).value = ''; });
      role.value = 'SUPERVISOR'; document.getElementById('newSalesStatus').value = 'ACTIVE'; document.getElementById('newSalesAdministrator').checked = false; supervisor.value = ''; syncRole(); salesMatrix.reset(); syncAdministrator();
      await openCreateEditor(salesModal, salesMatrix, error, event.currentTarget, document.getElementById('createSalesUserButton'), syncAdministrator, document.getElementById('newSalesFullName'));
    });
    salesModal.querySelectorAll('[data-sales-modal-close]').forEach(element => element.addEventListener('click', () => setModal(salesModal, false)));
    document.getElementById('createSalesUserButton')?.addEventListener('click', async () => {
      if (!salesMatrix.snapshot.review_token || !salesMatrix.editing) { showError(error, 'Refresh Saved Access before creating the user.'); return; }
      showError(error, ''); const email = document.getElementById('newSalesEmail').value.trim(); if (!email) { showError(error, 'Email is required.'); document.getElementById('newSalesEmail').focus(); return; }
      const payload = {full_name: document.getElementById('newSalesFullName').value.trim(), username: document.getElementById('newSalesUsername').value.trim(), email, sales_role: role.value, status: document.getElementById('newSalesStatus').value, is_admin: !!document.getElementById('newSalesAdministrator').checked, supervisor_user_id: role.value === 'SALESMAN' ? supervisor.value : null, access_matrix: salesMatrix.payload()};
      lockControls(salesModal, true); salesMatrix.setBusy(true);
      try { const data = await send(salesModal.dataset.createUrl, payload); setModal(salesModal, false); salesMatrix.invalidateOperation(); showPasswordResult(data); }
      catch (failure) { showError(error, failure.message); }
      finally { lockControls(salesModal, false); salesMatrix.setBusy(false); }
    });
  }

  const panel = document.getElementById('userDetailPanel');
  if (panel && panel.dataset.protected !== '1') {
    const matrix = window.ApexAccessMatrix?.get('detailPermissionMatrix'), error = document.getElementById('userDetailError'), saveState = document.getElementById('userSaveState'), username = document.getElementById('managedUsername'), email = document.getElementById('managedEmail'), fullName = document.getElementById('managedFullName'), role = document.getElementById('managedSalesRole'), supervisor = document.getElementById('managedSupervisor'), supervisorField = document.getElementById('managedSupervisorField'), actions = document.getElementById('userDetailActions');
    const salesEnabled = document.getElementById('managedSalesEnabled'), administrator = document.getElementById('managedAdministrator'), staffAccess = document.getElementById('managedStaffAccess');
    const syncAdministrator = bindAdministrator(administrator, matrix, error);
    const accountFields = [username, email, fullName, role, supervisor, salesEnabled, administrator, staffAccess].filter(Boolean);
    const capture = () => ({administrator: !!administrator.checked, staffAccess: staffAccess.value, salesEnabled: !!salesEnabled.checked, username: username.value, email: email.value, fullName: fullName.value, role: role.value, supervisor: supervisor.value});
    let initial = capture(), editing = false;
    const syncRole = () => {
      const enabled = !!salesEnabled.checked;
      document.getElementById('managedSalesNameField').hidden = !enabled; document.getElementById('managedSalesRoleField').hidden = !enabled;
      supervisorField.hidden = !enabled || role.value !== 'SALESMAN'; if (enabled && role.value === 'SUPERVISOR' && editing) supervisor.value = '';
    };
    const setEditing = on => {
      editing = !!on; accountFields.forEach(field => { field.disabled = !editing; }); administrator.disabled = !editing || panel.dataset.selfAdmin === '1';
      actions.hidden = !editing; document.getElementById('enableUserEdit').hidden = editing; matrix?.setEditing(editing); syncRole();
    };
    role.addEventListener('change', syncRole); salesEnabled.addEventListener('change', syncRole);
    accountFields.forEach(field => { field.addEventListener('input', () => matrix?.invalidateOperation()); field.addEventListener('change', () => matrix?.invalidateOperation()); });
    bindRefresh(panel, matrix, error, saveState);
    document.getElementById('enableUserEdit')?.addEventListener('click', () => { showError(error, ''); setEditing(true); });
    document.getElementById('cancelUserEdit')?.addEventListener('click', () => {
      username.value = initial.username; email.value = initial.email; administrator.checked = initial.administrator; staffAccess.value = initial.staffAccess; salesEnabled.checked = initial.salesEnabled; fullName.value = initial.fullName; role.value = initial.role; supervisor.value = initial.supervisor;
      matrix?.reset(); syncAdministrator(); setEditing(false); showError(error, ''); saveState.textContent = '';
    });
    document.getElementById('saveUserChanges')?.addEventListener('click', async () => {
      if (!matrix) { showError(error, 'Refresh User Access before saving permissions.'); return; }
      showError(error, '');
      const payload = {username: username.value.trim(), email: email.value.trim() || null, is_admin: !!administrator.checked, staff_access: staffAccess.value !== '0', enable_sales_account: !!salesEnabled.checked, access_matrix: matrix.payload(), full_name: fullName.value.trim(), sales_role: role.value, supervisor_user_id: role.value === 'SALESMAN' ? supervisor.value : null};
      let saved = false; lockControls(panel, true); matrix.setBusy(true);
      try {
        const data = await send(panel.dataset.updateUrl, payload);
        const account = data.account;
        if (account) {
          username.value = account.username; email.value = account.email || ''; administrator.checked = account.is_admin; staffAccess.value = account.staff_access ? '1' : '0';
          salesEnabled.checked = account.sales_enabled; fullName.value = account.display_name; role.value = account.sales_role; supervisor.value = account.supervisor_user_id || '';
          const type = account.is_admin ? 'Administrator' : account.sales_enabled ? (account.staff_access ? 'Staff + Sales' : 'Sales') : 'Staff';
          document.getElementById('managedAccountType').textContent = type;
          document.getElementById('managedRoleSummary').textContent = account.is_admin ? 'Administrator · Full access within authorized workspaces.' : account.has_sales_profile ? `${account.staff_access ? 'Staff + ' : ''}${account.role_label} · Sales ${account.sales_enabled ? 'Enabled' : 'Disabled'}` : 'Staff Login';
        }
        if (data.access_matrix) {
          matrix.applySnapshot(data.access_matrix, {preserveRejected: true});
          syncAdministrator(); initial = capture(); saved = data.save_status !== 'FAILED';
        } else if (data.central_saved) {
          // The account exists/has committed. Keep the exact original operation
          // and draft; never replace it with an unverified empty matrix.
          matrix.markUnverified(data.event_id, data.message);
          initial = capture(); saved = false;
        }
        saveState.textContent = data.message || statusText(data.access_matrix);
        const heading = document.querySelector('.user-admin-hero h2'); if (heading) heading.textContent = salesEnabled.checked ? fullName.value.trim() || username.value : username.value;
        ['resetUserPassword', 'blockUserAccess', 'removeUserAccess', 'unblockUserAccess'].forEach(id => { const control = document.getElementById(id); if (control) control.hidden = administrator.checked; });
      } catch (failure) { showError(error, failure.message); }
      finally { lockControls(panel, false); matrix.setBusy(false); if (saved) setEditing(false); }
    });

    const resetConfirmModal=document.getElementById('confirmResetPasswordModal');
    const resetReason=document.getElementById('resetPasswordReason'),resetAdminPassword=document.getElementById('resetPasswordAdminPassword'),resetConfirmError=document.getElementById('resetPasswordConfirmError');
    const resetConfirmMessage=(text)=>{if(!resetConfirmError)return;resetConfirmError.hidden=!text;resetConfirmError.textContent=text||'';};
    document.getElementById('resetUserPassword')?.addEventListener('click',()=>{showError(error,'');resetConfirmMessage('');if(resetReason)resetReason.value='';if(resetAdminPassword)resetAdminPassword.value='';setModal(resetConfirmModal,true);resetReason?.focus();});
    resetConfirmModal?.querySelectorAll('[data-reset-confirm-close]').forEach(el=>el.addEventListener('click',()=>{if(resetAdminPassword)resetAdminPassword.value='';setModal(resetConfirmModal,false);}));
    document.getElementById('confirmResetUserPassword')?.addEventListener('click',async()=>{const b=document.getElementById('confirmResetUserPassword'),reason=resetReason?.value.trim()||'',adminPassword=resetAdminPassword?.value||'';resetConfirmMessage('');if(!reason){resetConfirmMessage('Reason is required.');resetReason?.focus();return;}if(!adminPassword){resetConfirmMessage('Admin Current Password is required.');resetAdminPassword?.focus();return;}b.disabled=true;showError(error,'');try{const r=await fetch(panel.dataset.resetUrl,{method:'POST',credentials:'same-origin',headers:headers(),body:JSON.stringify({reason,admin_password:adminPassword})});const data=await r.json();if(!r.ok||!data.ok)throw new Error(data.message||'Unable to reset password.');if(resetAdminPassword)resetAdminPassword.value='';setModal(resetConfirmModal,false);document.getElementById('resetUsername').textContent=data.username;document.getElementById('resetTemporaryPassword').textContent=data.temporary_password;setModal(document.getElementById('resetPasswordModal'),true);}catch(e){if(resetAdminPassword)resetAdminPassword.value='';resetConfirmMessage(e.message||'Unable to reset password.');}finally{b.disabled=false;}});
    document.getElementById('copyResetPassword')?.addEventListener('click',async()=>{const b=document.getElementById('copyResetPassword');b.textContent=(await copyText(document.getElementById('resetTemporaryPassword').textContent))?'Copied':'Select & Copy';});document.getElementById('closeResetPassword')?.addEventListener('click',()=>location.reload());

    const actionModal=document.getElementById('userAccessActionModal'),actionError=document.getElementById('userActionError'),actionReason=document.getElementById('userActionReason'),actionPassword=document.getElementById('userActionPassword'),passwordField=document.getElementById('userActionPasswordField');let actionUrl='',actionType='';
    const openAction=(type,url,title,message,needsPassword=false)=>{actionType=type;actionUrl=url;document.getElementById('userActionTitle').textContent=title;document.getElementById('userActionMessage').textContent=message;actionReason.value='';actionPassword.value='';passwordField.hidden=!needsPassword;showError(actionError,'');setModal(actionModal,true);actionReason.focus();};
    actionModal?.querySelectorAll('[data-user-action-close]').forEach(el=>el.addEventListener('click',()=>setModal(actionModal,false)));
    document.getElementById('blockUserAccess')?.addEventListener('click',()=>openAction('block',panel.dataset.blockUrl,'Block Access','The user will be unable to log in and current sessions will be revoked. Historical ERP records remain linked.'));
    document.getElementById('removeUserAccess')?.addEventListener('click',()=>openAction('remove',panel.dataset.removeUrl,'Remove Access','Login access will be removed without deleting historical ERP relationships.',true));
    document.getElementById('unblockUserAccess')?.addEventListener('click',async()=>{const b=document.getElementById('unblockUserAccess');b.disabled=true;try{const r=await fetch(panel.dataset.unblockUrl,{method:'POST',credentials:'same-origin',headers:headers(),body:'{}'});const data=await r.json();if(!r.ok||!data.ok)throw new Error(data.message||'Unable to restore access.');location.reload();}catch(e){showError(error,e.message);b.disabled=false;}});
    document.getElementById('confirmUserAccessAction')?.addEventListener('click',async()=>{const b=document.getElementById('confirmUserAccessAction');const reason=actionReason.value.trim();if(!reason){showError(actionError,'Reason is required.');return;}if(actionType==='remove'&&!actionPassword.value){showError(actionError,'Admin Current Password is required.');return;}b.disabled=true;try{const r=await fetch(actionUrl,{method:'POST',credentials:'same-origin',headers:headers(),body:JSON.stringify({reason,password:actionPassword.value||null})});const data=await r.json();if(!r.ok||!data.ok)throw new Error(data.message||'Unable to update access.');setModal(actionModal,false);location.reload();}catch(e){showError(actionError,e.message);}finally{b.disabled=false;}});
  }
})();

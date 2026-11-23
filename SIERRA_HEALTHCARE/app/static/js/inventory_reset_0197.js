/* Healthcare maintenance: read-only until explicitly confirmed and verified post-execution. */
(function () {
  'use strict';
  const root = document.getElementById('inventoryResetPage');
  const configNode = document.getElementById('inventoryResetConfig');
  if (!root || !configNode) return;
  const config = JSON.parse(configNode.textContent);
  const $ = (id) => document.getElementById(id);
  const state = {mode: null, diagnostic: null, backupId: null, grant: null,
    grantUntil: 0, requestKey: null, busy: false, uncertain: false, generation: 0,
    historyPage: 1, pages: {}, lastRun: null, expiryTimer: null};
  const modes = {
    COMPLETE_OPERATIONS: {title: 'Complete Sierra Healthcare Data Reset',
      warning: 'This will permanently clear all Sierra Healthcare business transactions, including Procurement, Warehouse, Inventory, Sales Orders, Invoices, Operations, Delivery Requests, Delivery Schedule, Tasks and other transactional records. All Master Data and Admin/System Data will remain. An independently restore-verified backup and applicable financial-retention evidence are mandatory.',
      button: 'Confirm Complete Reset', scope: 'Preserve Master Data and Admin/System. Clear all Sierra Healthcare business transactions and transactional history; Sierra Life remains unchanged.'}
  };
  // The action is deliberately chosen by the administrator, never on page load.
  function uuid() {
    if (window.crypto && typeof window.crypto.randomUUID === 'function') return window.crypto.randomUUID();
    if (!window.crypto || !window.crypto.getRandomValues) throw new Error('Secure operation identity is unavailable. Use a secure browser session.');
    const bytes = window.crypto.getRandomValues(new Uint8Array(16));
    bytes[6] = (bytes[6] & 15) | 64; bytes[8] = (bytes[8] & 63) | 128;
    const s = Array.from(bytes, (v) => v.toString(16).padStart(2, '0')).join('');
    return `${s.slice(0,8)}-${s.slice(8,12)}-${s.slice(12,16)}-${s.slice(16,20)}-${s.slice(20)}`;
  }
  const display = (value) => value === null || value === undefined || value === '' ? '—' : String(value);
  function element(tag, text, className) { const node = document.createElement(tag); if (text !== undefined) node.textContent = display(text); if (className) node.className = className; return node; }
  function cell(row, value, numeric) { const node = element('td', value, numeric ? 'ir-numeric' : ''); row.append(node); return node; }
  function pair(row, first, second, numeric) { const td = cell(row, undefined, numeric); td.textContent = ''; td.append(element('span', first, 'ir-primary')); if (second !== undefined && second !== null && second !== '') td.append(element('span', second, 'ir-secondary')); return td; }
  function notice(id, message, kind) { const node = $(id); node.textContent = message || ''; node.dataset.kind = kind || 'info'; node.hidden = !message; }
  function step(number) { root.querySelectorAll('[data-ir-step]').forEach((node) => { if (Number(node.dataset.irStep) === number) node.setAttribute('aria-current', 'step'); else node.removeAttribute('aria-current'); }); }
  function localUrl(url, params) { const value = new URL(url, window.location.href); if (value.origin !== window.location.origin) throw new Error('The maintenance endpoint is not available in this workspace.'); Object.entries(params || {}).forEach(([key,val]) => { if (val !== undefined && val !== null && val !== '') value.searchParams.set(key, String(val)); }); return value.pathname + value.search; }
  async function api(url, options) {
    const headers = {'Accept': 'application/json', ...(options && options.headers)};
    if (options && options.method && options.method !== 'GET') {
      headers['Content-Type'] = 'application/json';
      headers['X-CSRFToken'] = document.querySelector('meta[name="csrf-token"]')?.content || '';
    }
    const response = await fetch(url, {credentials: 'same-origin', cache: 'no-store', ...options, headers});
    const type = response.headers.get('content-type') || '';
    let body;
    if (!type.toLowerCase().includes('application/json')) {
      const error = new Error(`The server returned an unexpected response (HTTP ${response.status}). Sign in again if your session expired, then check reset history. No successful reset has been confirmed.`);
      error.httpStatus = response.status; error.uncertain = true; throw error;
    }
    try { body = await response.json(); }
    catch (_) { const error = new Error(`The server response could not be read (HTTP ${response.status}). Check the recorded result before retrying.`); error.uncertain = true; throw error; }
    if (!response.ok || body.ok !== true) {
      const error = new Error(body.message || `The request failed (HTTP ${response.status}).`);
      error.code = body.code; error.httpStatus = response.status; error.run = body.run;
      error.uncertain = response.status >= 500; throw error;
    }
    return body;
  }
  function isEligible() { return !!state.diagnostic?.eligible && !(state.diagnostic?.pagination?.blockers?.total || state.diagnostic?.blockers?.length); }
  function clearGrant() { state.grant = null; state.grantUntil = 0; if (state.expiryTimer) window.clearTimeout(state.expiryTimer); state.expiryTimer = null; $('irAuthStatus').textContent = 'Fresh authentication is required and expires after five minutes.'; }
  function syncControls() {
    const ready = isEligible();
    $('irSelectFullReset').disabled = state.busy || state.uncertain;
    $('irDiagnose').disabled = !state.mode || state.busy || state.uncertain;
    $('irOpenConfirmation').disabled = !ready || !state.backupId || state.busy || state.uncertain || !!state.lastRun;
    $('irReauthenticate').disabled = !ready || !state.backupId || state.busy || state.uncertain || !$('irPassword').value;
    const fresh = !!state.grant && state.grantUntil > Date.now();
    const reasonLength = $('irReason').value.trim().length;
    $('irExecute').disabled = !ready || !state.backupId || state.busy || state.uncertain || !!state.lastRun || !fresh || reasonLength < 10 || reasonLength > 1000 || !$('irReviewed').checked || $('irTypedConfirmation').value !== config.confirmations[state.mode];
    $('irReason').disabled = state.busy || state.uncertain;
    $('irTypedConfirmation').disabled = state.busy || state.uncertain;
    $('irReviewed').disabled = state.busy || state.uncertain;
    $('irPassword').disabled = state.busy || state.uncertain;
    document.querySelectorAll('[data-ir-close]').forEach((node) => { if (node.tagName === 'BUTTON') node.disabled = state.busy; });
    root.querySelectorAll('[data-page-name]').forEach((node) => { node.disabled = state.busy || node.dataset.available === 'false'; });
    $('irCheckResult').disabled = state.busy;
    $('irConfirmationState').textContent = ready ? (state.backupId ? 'Verified backup selected. Fresh administrator authentication is required.' : 'Select a restore-verified full Healthcare backup before confirmation.') : 'A current eligible diagnostic and a verified full Healthcare backup are required.';
  }
  function working(flag, message, id) { state.busy = flag; $(id || 'irDiagnosticProgress').textContent = message || ''; syncControls(); }
  function invalidate() {
    state.generation += 1; state.diagnostic = null; state.backupId = null;
    state.pages = {}; state.requestKey = null; state.uncertain = false; state.lastRun = null; clearGrant();
    ['irDiagnostics','irBackupSection','irConfirmationSection','irResultSection'].forEach((id) => { $(id).hidden = true; });
    $('irBackupSelect').replaceChildren(new Option('Select a verified backup…','')); $('irBackupStatus').textContent = 'Run diagnostics, then verify a full Healthcare backup.';
    $('irReason').value = ''; $('irPassword').value = ''; $('irTypedConfirmation').value = ''; $('irReviewed').checked = false;
    notice('irNotice', ''); notice('irModalError', ''); closeModal(); step(1);
  }
  function selectMode(mode) {
    if (!modes[mode] || state.busy || state.uncertain) return;
    invalidate(); state.mode = mode;
    $('irScopeWarning').textContent = modes[mode].scope; $('irScopeWarning').hidden = false;
    $('irRequiredPhrase').textContent = config.confirmations[mode]; $('irModalTitle').textContent = modes[mode].title;
    $('irModalWarning').textContent = modes[mode].warning; $('irExecute').textContent = modes[mode].button;
    syncControls();
  }
  function table(id, rows, columns, renderer) { const body = $(id); body.replaceChildren(); if (!rows.length) { const tr = element('tr'); const td = cell(tr, 'No records in this snapshot.'); td.colSpan = columns; td.className = 'ir-empty'; body.append(tr); return; } const fragment = document.createDocumentFragment(); rows.forEach((value) => { const row = element('tr'); renderer(row, value); fragment.append(row); }); body.append(fragment); }
  function pager(name, meta, holder) {
    const box = holder || root.querySelector(`[data-ir-pager="${name}"]`); box.replaceChildren(); if (!meta) return;
    box.append(element('span', `${meta.total} records · Page ${meta.page} of ${meta.pages}`));
    [['Previous',meta.page - 1,meta.has_prev],['Next',meta.page + 1,meta.has_next]].forEach(([label,page,available]) => { const button = element('button', label, 'btn btn-ghost'); button.type = 'button'; button.dataset.pageName = name; button.dataset.page = page; button.dataset.available = String(!!available); button.disabled = !available || state.busy; box.append(button); });
  }
  function renderDiagnostic(data) {
    state.diagnostic = data;
    $('irDiagnostics').hidden = false; $('irBackupSection').hidden = !isEligible(); $('irConfirmationSection').hidden = !isEligible();
    $('irSnapshotLabel').textContent = `${config.modeLabels[state.mode]} · ${display(data.generated_at)} · Database ${display(data.target?.database)}`;
    $('irSnapshotDigest').textContent = data.snapshot_digest;
    $('irPreview').href = localUrl(config.previewUrl, {mode: state.mode, snapshot_digest: data.snapshot_digest});
    const kpis = $('irKpis'); kpis.replaceChildren();
    const labels = [['item_count','Items with current stock'],['batch_count','Current batches'],['location_count','Occupied locations'],['position_count','Physical stock positions'],['pending_count','Pending Allocation records'],['blocker_count','Blocking dependencies']];
    const summary = data.summary || {};
    [['unallocated_position_count','Warehouse Unallocated positions'],['direct_pending_position_count','Direct Entry awaiting placement'],['booked_position_count','Positions with booked quantities'],['held_position_count','Positions with held quantities'],['restricted_position_count','Restricted physical positions']].forEach((entry) => { if (summary[entry[0]] !== undefined) labels.push(entry); });
    labels.forEach(([key,label]) => { const node = element('div',undefined,'ir-kpi'); node.append(element('span',label),element('strong', key === 'blocker_count' ? data.pagination?.blockers?.total ?? data.blockers?.length ?? 0 : summary[key] ?? '—')); kpis.append(node); });
    const count = data.pagination?.blockers?.total ?? data.blockers.length;
    $('irBlockerCount').textContent = count;
    notice('irEligibility', isEligible() ? 'Dependency checks are clear for this snapshot. Review the impact before confirmation. A backup is optional.' : `${count} blocking dependencies. Execution remains disabled until every required precondition is satisfied.`, isEligible() ? 'success' : 'warning');
    table('irBlockersBody',data.blockers || [],6,(tr,p) => {
      pair(tr,p.kind || p.entity_type || p.code,p.reference); pair(tr,p.item || p.item_name,p.batch); cell(tr,p.quantity,true); cell(tr,p.status); cell(tr,p.reason);
      const td = cell(tr,p.resolution || p.workflow); if (p.workflow_url) { try { const a = element('a','Open authorized workflow'); a.href = localUrl(p.workflow_url); td.append(element('br'),a); } catch (_) { /* An external/unresolvable workflow is never linked. */ } }
    });
    table('irPositionsBody',data.positions || [],11,(tr,p) => { pair(tr,p.item_code,p.nupco_code); pair(tr,p.item_name,p.uom); pair(tr,p.warehouse,p.location); pair(tr,p.batch,`MFG ${display(p.mfg || p.mfg_date)} · EXP ${display(p.exp || p.exp_date)}`); pair(tr,p.state,[p.sfda_status ? `SFDA ${p.sfda_status}` : '',p.stock_issue_status ? `Stock issue ${p.stock_issue_status}` : ''].filter(Boolean).join(' · ')); cell(tr,p.current_qty,true); cell(tr,p.available_qty,true); pair(tr,p.booked_qty,`Held ${display(p.held_qty)}`,true); cell(tr,p.pending_qty,true); cell(tr,p.adjustment_qty,true); cell(tr,p.result_qty,true); });
    table('irImpactBody',data.module_impact || [],5,(tr,p) => { cell(tr,p.module); cell(tr,p.entity_type); cell(tr,p.record_count,true); cell(tr,p.action); cell(tr,p.dependency_status); });
    table('irPreservedBody',data.preserved || [],4,(tr,p) => { cell(tr,p.entity_type); cell(tr,p.record_count,true); cell(tr,p.action || 'Preserve'); cell(tr,p.dependency_status); });
    table('irRecordsBody',data.records || [],5,(tr,p) => { pair(tr,p.module,p.entity_type); cell(tr,p.reference); cell(tr,p.parent_reference); cell(tr,p.action); cell(tr,p.dependency_status); });
    table('irAttachmentsBody',data.attachments || [],5,(tr,p) => { cell(tr,p.entity_type); cell(tr,p.reference); pair(tr,p.record_count,`${display(p.byte_count)} bytes`,true); cell(tr,p.action); cell(tr,p.dependency_status); });
    Object.entries(data.pagination || {}).forEach(([name,meta]) => { state.pages[name] = meta.page; pager(name,meta); });
    step(3); syncControls();
  }
  async function loadBackups() {
    if (!isEligible() || state.uncertain) return;
    const digest = state.diagnostic.snapshot_digest;
    $('irBackupStatus').textContent = 'Checking restore-verified Healthcare backups…';
    $('irRefreshBackups').disabled = true;
    try {
      const response = await api(localUrl(config.backupUrl,{mode:state.mode,snapshot_digest:digest}));
      if (state.diagnostic?.snapshot_digest !== digest) return;
      const records = response.backups?.records || [];
      const select = $('irBackupSelect'); select.replaceChildren(new Option('Select a verified backup…',''));
      for (const backup of records) {
        if (!backup.eligible) continue;
        const id = String(backup.id || '');
        if (!/^[1-9][0-9]*$/.test(id)) continue;
        select.add(new Option(`${backup.reference || 'Backup'} · ${backup.verified_at || 'Verified'} · ${backup.database_name || 'Healthcare'}`,id));
      }
      state.backupId = null; clearGrant();
      $('irBackupStatus').textContent = select.options.length > 1
        ? 'Select the full restore-verified backup for the current Healthcare snapshot.'
        : (response.backups?.reason || 'No restore-verified backup matches this snapshot. Use the authorized backup verification procedure. Execution is blocked.');
      syncControls();
    } catch (error) { state.backupId = null; clearGrant(); $('irBackupStatus').textContent = error.message; syncControls(); }
    finally { $('irRefreshBackups').disabled = false; }
  }
  async function diagnose(pageName, pageNumber) {
    if (!state.mode || state.busy || state.uncertain) return;
    const generation = state.generation;
    const oldDigest = state.diagnostic?.snapshot_digest;
    if (!pageName) { clearGrant(); state.backupId = null; state.pages = {}; state.requestKey = uuid(); state.lastRun = null; $('irResultSection').hidden = true; $('irTypedConfirmation').value = ''; $('irReviewed').checked = false; }
    working(true, 'Reading current stock and checking dependencies…'); notice('irNotice',''); step(2);
    const query = {mode:state.mode};
    if (pageName) { query.snapshot_digest = oldDigest; Object.entries(state.pages).forEach(([name,page]) => { query[name + '_page'] = page; }); query[pageName + '_page'] = pageNumber; }
    try {
      const response = await api(localUrl(config.diagnosticUrl,query));
      if (generation !== state.generation) return;
      renderDiagnostic(response.diagnostic);
      if (!pageName && isEligible()) await loadBackups();
    } catch (error) { if (generation === state.generation) { if (error.code === 'stale_preflight') { state.diagnostic = null; clearGrant(); state.backupId = null; } notice('irNotice',error.message,'error'); } }
    finally { if (generation === state.generation) working(false,''); }
  }
  let modalPreviousFocus;
  function openModal() {
    if (!isEligible() || !state.backupId || state.busy || state.uncertain) return;
    modalPreviousFocus = document.activeElement;
    $('irModalScope').textContent = `${config.modeLabels[state.mode]} · Verified backup #${state.backupId} · Snapshot ${state.diagnostic.snapshot_digest}`;
    $('irConfirmationModal').classList.add('is-open'); $('irConfirmationModal').setAttribute('aria-hidden','false');
    notice('irModalError',''); syncControls(); $('irReason').focus(); step(5);
  }
  function closeModal() {
    if (state.busy) return;
    $('irConfirmationModal').classList.remove('is-open'); $('irConfirmationModal').setAttribute('aria-hidden','true');
    $('irPassword').value = ''; if (modalPreviousFocus && modalPreviousFocus.isConnected) modalPreviousFocus.focus();
  }
  async function reauthenticate() {
    if ($('irReauthenticate').disabled) return;
    working(true,'Verifying administrator authentication…','irExecuteProgress'); notice('irModalError','');
    const password = $('irPassword').value;
    try {
      const response = await api(config.reauthUrl,{method:'POST',body:JSON.stringify({mode:state.mode,snapshot_digest:state.diagnostic.snapshot_digest,backup_id:state.backupId,request_key:state.requestKey,password})});
      const authorization = response.authorization;
      if (!authorization || authorization.mode !== state.mode || authorization.request_key !== state.requestKey || !authorization.authorization_grant) throw new Error('The authentication response did not match this reviewed operation.');
      state.grant = authorization.authorization_grant; const duration = Math.min(300,Number(authorization.expires_in) || 0); state.grantUntil = Date.now() + duration * 1000;
      $('irAuthStatus').textContent = 'Administrator verified for this operation. Authorization expires in five minutes; execution will recheck all conditions.';
      if (state.expiryTimer) window.clearTimeout(state.expiryTimer);
      state.expiryTimer = window.setTimeout(() => { clearGrant(); $('irAuthStatus').textContent = 'Authentication expired. Verify your password again before confirming.'; syncControls(); },duration*1000);
    } catch (error) { clearGrant(); notice('irModalError',error.message,'error'); if (error.code === 'stale_preflight') state.diagnostic = null; }
    finally { $('irPassword').value = ''; working(false,'','irExecuteProgress'); }
  }
  function showRun(run) {
    $('irResultSection').hidden = false;
    const completed = run.status === 'COMPLETED' && run.verification?.verified_zero === true;
    $('irResultTitle').textContent = completed ? ('Complete Healthcare Data Reset Finished') : 'Reset result requires review';
    $('irResultMessage').textContent = completed ? 'The server recorded a committed reset after verifying its database backup and final post-reset checks.' : display(run.failure_reason || 'No successful completed reset has been recorded. Review the recorded stage and report.');
    const box = $('irResultDetails'); box.replaceChildren(); const dl = element('dl',undefined,'ir-meta');
    [['Reset reference',run.reset_ref],['Mode',config.modeLabels[run.mode]],['Administrator',run.actor_username],['Time',run.completed_at || run.created_at],['Status / stage',`${display(run.status)} · ${display(run.stage)}`],['Backup',run.backup_reference || 'Not provided']].forEach(([key,value]) => { const div = element('div'); div.append(element('dt',key),element('dd',value)); dl.append(div); }); box.append(dl);
    if (run.verification) { const list = element('dl',undefined,'ir-meta'); Object.entries(run.verification).forEach(([key,value]) => { const div = element('div'); div.append(element('dt',key.replaceAll('_',' ')),element('dd',typeof value === 'object' ? JSON.stringify(value) : value,'ir-break')); list.append(div); }); box.append(list); }
    [['irReportLink',run.report_url],['irResultDetailLink',run.view_url]].forEach(([id,url]) => { $(id).hidden = !url; if (url) $(id).href = localUrl(url); });
    state.lastRun = run; state.uncertain = false; $('irCheckResult').hidden = true; clearGrant(); step(6); syncControls();
  }
  async function execute() {
    syncControls(); if ($('irExecute').disabled) return;
    const payload = {mode:state.mode,snapshot_digest:state.diagnostic.snapshot_digest,backup_id:state.backupId,request_key:state.requestKey,authorization_grant:state.grant,confirmation:$('irTypedConfirmation').value,reason:$('irReason').value.trim()};
    working(true,'Reset in progress. Waiting for transaction and verification…','irExecuteProgress'); notice('irModalError',''); step(6);
    try {
      const response = await api(config.executeUrl,{method:'POST',body:JSON.stringify(payload)});
      if (!response.run || response.run.status !== 'COMPLETED' || response.run.verification?.verified_zero !== true) throw Object.assign(new Error('The server has not confirmed a completed and verified reset. Check the recorded result.'),{uncertain:true});
      showRun(response.run); state.busy = false; closeModal(); notice('irNotice','The selected Healthcare reset completed and was verified. The permanent report is available below.','success'); await loadHistory(1);
    } catch (error) {
      notice('irModalError',error.message,'error');
      if (error.run) showRun(error.run);
      else if (error.uncertain || !error.httpStatus) { state.uncertain = true; $('irResultSection').hidden = false; $('irResultTitle').textContent = 'Check the recorded result'; $('irResultMessage').textContent = 'The browser did not receive a confirmed outcome. This operation identity is retained; check its recorded result before retrying.'; $('irCheckResult').hidden = false; }
      else if (['stale_preflight','blocking_dependencies'].includes(error.code)) { clearGrant(); state.backupId = null; }
      else if (['reauthentication_expired','reauthentication_required','invalid_authorization'].includes(error.code)) clearGrant();
    } finally { working(false,'','irExecuteProgress'); }
  }
  async function checkResult() {
    if (state.busy || !state.requestKey) return;
    working(true,'Checking recorded reset outcome…','irDiagnosticProgress');
    try { const response = await api(localUrl(config.resultUrl,{request_key:state.requestKey})); if (response.found && response.run) { showRun(response.run); state.busy = false; closeModal(); await loadHistory(1); } else { state.uncertain = false; $('irResultMessage').textContent = response.message || 'No committed run was found. Recheck the reviewed conditions before retrying the same operation.'; notice('irModalError','No committed reset run was found for this operation. The same operation identity will be used if you retry.','warning'); } }
    catch (error) { notice('irNotice',error.message,'error'); }
    finally { working(false,''); }
  }
  async function loadHistory(page) {
    $('irHistoryStatus').textContent = 'Reading reset history…';
    try {
      const response = await api(localUrl(config.historyUrl,{page:page || 1})); state.historyPage = response.pagination.page;
      table('irHistoryBody',response.records || [],7,(tr,run) => { const td = cell(tr,undefined); td.textContent = ''; const a = element('a',run.reset_ref); a.href = localUrl(run.view_url); td.append(a); cell(tr,config.modeLabels[run.mode] || run.mode); cell(tr,run.actor_username); cell(tr,run.completed_at || run.created_at); pair(tr,run.status,run.stage); cell(tr,run.backup_reference || run.backup_id); const report = cell(tr,undefined); report.textContent = ''; const link = element('a','Download'); link.href = localUrl(run.report_url); report.append(link); });
      pager('history',response.pagination,$('irHistoryPager')); $('irHistoryStatus').textContent = '';
    } catch (error) { $('irHistoryStatus').textContent = error.message; }
  }
  $('irSelectFullReset').addEventListener('click',() => selectMode('COMPLETE_OPERATIONS'));
  $('irRefreshBackups').addEventListener('click',loadBackups);
  $('irBackupSelect').addEventListener('change',() => { state.backupId = $('irBackupSelect').value || null; clearGrant(); syncControls(); });
  $('irDiagnose').addEventListener('click',() => diagnose());
  $('irOpenConfirmation').addEventListener('click',openModal); $('irReauthenticate').addEventListener('click',reauthenticate); $('irExecute').addEventListener('click',execute);
  $('irCheckResult').addEventListener('click',checkResult); $('irHistoryRefresh').addEventListener('click',() => loadHistory(state.historyPage));
  $('irConfirmationForm').addEventListener('submit',(event) => { event.preventDefault(); });
  ['irReason','irPassword','irTypedConfirmation','irReviewed'].forEach((id) => { $(id).addEventListener('input',syncControls); $(id).addEventListener('change',syncControls); });
  document.querySelectorAll('[data-ir-close]').forEach((node) => node.addEventListener('click',closeModal));
  root.addEventListener('click',(event) => { const button = event.target.closest('[data-page-name]'); if (!button || button.disabled) return; const page = Number(button.dataset.page); if (button.dataset.pageName === 'history') loadHistory(page); else diagnose(button.dataset.pageName,page); });
  $('irConfirmationModal').addEventListener('keydown',(event) => {
    if (event.key === 'Escape') { event.preventDefault(); closeModal(); }
    if (event.key !== 'Tab') return;
    const focusable = [...$('irConfirmationModal').querySelectorAll('button,input,textarea,a[href]')].filter((node) => !node.disabled && !node.hidden);
    const first = focusable[0], last = focusable[focusable.length - 1];
    if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last?.focus(); }
    else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first?.focus(); }
  });
  window.addEventListener('beforeunload',(event) => { if (state.busy || state.uncertain) { event.preventDefault(); event.returnValue = ''; } });
  syncControls(); loadHistory(1);
})();

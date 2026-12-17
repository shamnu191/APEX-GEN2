/* Confirmed workspace navigation. Authorization remains entirely on PostgreSQL.
 * The per-tab handoff stores no business data, tokens, cookies or credentials. */
(() => {
  'use strict';
  if (window.ApexWorkspaceSwitch) return;
  const KEY = 'apex-workspace-transition-v1';
  const REQUEST_LIMIT_MS = 20000;
  const root = document.getElementById('workspaceTransition');
  const dialog = document.getElementById('workspaceSwitchDialog');
  if (!root || !dialog) return;
  const $ = id => document.getElementById(id);
  const names = {life: 'Sierra Life', healthcare: 'Sierra Healthcare'};
  const here = () => document.documentElement.dataset.workspace || '';
  const userId = () => String(document.body.dataset.workspaceUserId || '');
  const card = root.querySelector('.workspace-transition-card');
  const video = $('workspaceDeliveryVideo');
  const factoryImage = $('workspaceFactoryImage');
  const deliveryImage = $('workspaceDeliveryFallback');
  const motion = window.matchMedia('(prefers-reduced-motion: reduce)');
  const timers = new Set();
  let state = {phase: 'idle', target: null};
  let trigger = null, dirtyConsent = false, controller = null, generation = 0, recoveryState = null;
  let previousInert = false, previousAriaHidden = null;
  let mediaCleanup = () => {};

  function emit(name, detail = {}) {
    document.dispatchEvent(new CustomEvent('apex:workspace-transition-' + name, {detail, bubbles: true}));
  }
  function later(fn, ms) {
    const timer = setTimeout(() => { timers.delete(timer); fn(); }, ms);
    timers.add(timer); return timer;
  }
  function clearTimers() { for (const timer of timers) clearTimeout(timer); timers.clear(); }
  function clearHandoff() { try { sessionStorage.removeItem(KEY); } catch (_) {} }
  function safeUrl(value) {
    const url = new URL(value, location.href);
    const allowed = [location.origin, root.dataset.healthcareOrigin, root.dataset.lifeOrigin];
    if (!allowed.includes(url.origin) || !['http:', 'https:'].includes(url.protocol)) throw Error('The destination address could not be verified.');
    return url;
  }
  function failWith(message, status, loginUrl) {
    const error = new Error(message); error.status = status; error.loginUrl = loginUrl; return error;
  }
  function closeDialog(restore = true) {
    if (dialog.open) dialog.close();
    if (restore) trigger?.focus();
  }
  function focusable(host) {
    return [...host.querySelectorAll('button:not([disabled]),a[href],input:not([disabled]),[tabindex="0"]')]
      .filter(node => !node.hidden && node.getClientRects().length);
  }
  function trapFocus(event, host) {
    if (event.key !== 'Tab') return;
    const nodes = focusable(host); if (!nodes.length) return;
    const first = nodes[0], last = nodes[nodes.length - 1];
    if (event.shiftKey && (document.activeElement === first || !host.contains(document.activeElement))) { event.preventDefault(); last.focus(); }
    if (!event.shiftKey && (document.activeElement === last || !host.contains(document.activeElement))) { event.preventDefault(); first.focus(); }
  }
  function setBackgroundBlocked(blocked) {
    const shell = document.querySelector('.app-shell,.login-shell');
    if (shell) {
      if (blocked && !root.dataset.backgroundBlocked) {
        previousInert = shell.inert; previousAriaHidden = shell.getAttribute('aria-hidden');
        shell.inert = true; shell.setAttribute('aria-hidden', 'true');
      } else if (!blocked) {
        shell.inert = previousInert;
        if (previousAriaHidden === null) shell.removeAttribute('aria-hidden'); else shell.setAttribute('aria-hidden', previousAriaHidden);
      }
    }
    if (blocked) root.dataset.backgroundBlocked = '1'; else delete root.dataset.backgroundBlocked;
    document.body.classList.toggle('workspace-transition-open', blocked);
  }
  // The animation is presentation only. Neither loading it nor failing
  // to play it can delay authentication or navigation.
  function stopMedia() {
    try {
      mediaCleanup(); mediaCleanup = () => {};
      video.pause(); video.removeAttribute('src'); video.replaceChildren(); video.load();
      video.hidden = true;
      factoryImage.src = factoryImage.dataset.stillSrc;
      deliveryImage.src = deliveryImage.dataset.stillSrc;
      deliveryImage.hidden = false;
    } catch (_) { /* Media support is optional. */ }
  }
  function startMedia() {
    stopMedia();
    const activeState = state;
    try {
      $('workspaceFactoryArt').hidden = state.target !== 'life';
      $('workspaceDeliveryArt').hidden = state.target !== 'healthcare';
      root.dataset.motion = motion.matches ? 'reduced' : 'full';
      root.dataset.mediaMode = 'still';
      if (motion.matches) return;
      if (state.target === 'life') {
        root.dataset.mediaMode = 'factory-animation';
        factoryImage.src = factoryImage.dataset.motionSrc;
        return;
      }
      // Keep the delivery illustration visible until a video frame plays.
      deliveryImage.src = deliveryImage.dataset.motionSrc;
      root.dataset.mediaMode = 'delivery-fallback';
      const playing = () => {
        if (state !== activeState) return;
        root.dataset.mediaMode = 'delivery-video';
        video.hidden = false; deliveryImage.hidden = true;
      };
      const fallback = () => {
        if (state !== activeState) return;
        root.dataset.mediaMode = 'delivery-fallback';
        video.hidden = true; deliveryImage.hidden = false;
      };
      video.muted = true; video.defaultMuted = true; video.volume = 0; video.loop = true;
      video.setAttribute('muted', ''); video.setAttribute('playsinline', '');
      for (const [url, type] of [[video.dataset.webm, 'video/webm'], [video.dataset.mp4, 'video/mp4']]) {
        const source = document.createElement('source'); source.src = url; source.type = type; video.append(source);
      }
      video.addEventListener('playing', playing, {once: true});
      video.addEventListener('error', fallback, {once: true});
      mediaCleanup = () => {
        video.removeEventListener('playing', playing);
        video.removeEventListener('error', fallback);
      };
      video.load();
      video.play()?.catch(fallback);
    } catch (_) { /* The still illustration remains usable. */ }
  }
  function paintLoading() {
    root.hidden = false; setBackgroundBlocked(true); root.dataset.phase = state.phase;
    $('workspaceTransitionTitle').textContent = state.target === 'life' ? 'Entering Sierra Life' : state.entry ? 'Entering Sierra Healthcare' : 'Returning to Sierra Healthcare';
    $('workspaceTransitionSubtitle').textContent = state.target === 'life' ? 'Preparing Factory Workspace…' : 'Preparing Healthcare Workspace…';
    $('workspaceTransitionStatus').textContent = 'Checking access and preparing the workspace…';
    $('workspaceTransitionProgress').hidden = false; $('workspaceTransitionError').hidden = true;
    $('workspaceTransitionRetry').hidden = true; $('workspaceTransitionLogin').hidden = true;
    card.setAttribute('aria-busy', 'true'); $('workspaceTransitionTitle').focus();
  }
  async function prepare(target) {
    const response = await fetch(root.dataset.prepareUrl, {
      method: 'POST', credentials: 'same-origin', cache: 'no-store', signal: controller.signal, erpSkipLoading: true,
      headers: {'Content-Type': 'application/json', Accept: 'application/json',
        'X-CSRFToken': document.querySelector('meta[name="csrf-token"]')?.content || '',
        'X-APEX-Workspace': here() || state.sourceWorkspace || 'healthcare'},
      body: JSON.stringify({workspace: target, expected_user: state.userId})
    });
    return verifiedReply(response, target);
  }
  async function verifiedReply(response, target) {
    const finalUrl = safeUrl(response.url);
    if (finalUrl.pathname === '/login' || finalUrl.pathname.endsWith('/change-password')) {
      throw failWith('Your session needs attention. Sign in before switching workspaces.', 401, finalUrl.href);
    }
    const data = await response.json().catch(() => ({}));
    if (!response.ok || data.ok !== true) {
      // Missing cookies can fail CSRF validation before the view is reached.
      const status = response.status === 400 && !data.message ? 401 : response.status;
      const message = status === 401 ? 'Your session expired. Sign in before switching workspaces.'
        : status === 403 ? 'Your access to this workspace is not available.'
        : 'The destination could not be reached. Please retry or return to your workspace.';
      throw failWith(data.message || data.error || message, status, data.login_url);
    }
    if (data.workspace !== target || !state.userId || String(data.user_id) !== state.userId) {
      throw failWith('Your account changed. Sign in again before switching.', 401, '/login');
    }
    return {...data, destination_url: safeUrl(data.destination_url).href};
  }
  async function destination(data) {
    const endpoint = safeUrl(data.destination_url);
    // Independently hosted applications establish cookies by top-level SSO.
    // Combined mode authenticates the target cookie without loading Home twice.
    if (endpoint.origin !== location.origin) return endpoint.href;
    if (!data.local) {
      const response = await fetch(endpoint, {
        credentials: 'same-origin', cache: 'no-store', signal: controller.signal, erpSkipLoading: true,
        headers: {Accept: 'application/json', 'X-APEX-Entry-User': state.userId}
      });
      data = await verifiedReply(response, state.target);
    }
    const home = safeUrl(data.destination_url);
    if (home.origin !== location.origin || !home.pathname.endsWith('/home/')) throw Error('The Home address could not be verified.');
    // Narrow the final live request to this same principal, even if a second
    // tab signs into another account just before navigation.
    home.searchParams.set('entry_user', state.userId);
    return home.href;
  }
  function watchdog() {
    later(() => {
      if (['loading', 'navigating', 'resuming'].includes(state.phase)) {
        controller?.abort(); showFailure(Error('Loading took too long. Check your connection, then Retry or Return.'));
      }
    }, REQUEST_LIMIT_MS);
    later(() => { if (['loading', 'resuming'].includes(state.phase)) $('workspaceTransitionStatus').textContent = 'Still preparing the authorized workspace. You can return at any time.'; }, 8000);
  }
  function showFailure(error) {
    if (state.phase === 'idle' || state.phase === 'error') return;
    if (state.phase === 'navigating') window.stop();
    state.recheckSource = error.status === 403;
    if (error.status === 401) {
      state.sourceRevoked = true; state.sourceUrl = error.loginUrl || '/login';
    }
    if (error instanceof TypeError) error = Error('The connection was interrupted. Check your connection, then Retry or Return.');
    generation += 1;
    clearTimers(); controller?.abort(); stopMedia(); clearHandoff();
    state.phase = 'error'; root.dataset.phase = 'error'; root.hidden = false;
    card.setAttribute('aria-busy', 'false');
    $('workspaceTransitionTitle').textContent = 'Unable to switch';
    $('workspaceTransitionSubtitle').textContent = 'The workspace switch was not completed.';
    $('workspaceTransitionProgress').hidden = true;
    const box = $('workspaceTransitionError'); box.textContent = error.message || 'Please retry or return to your previous workspace.'; box.hidden = false;
    $('workspaceTransitionRetry').hidden = false;
    const login = $('workspaceTransitionLogin'); login.hidden = error.status !== 401;
    if (!login.hidden) { try { login.href = safeUrl(error.loginUrl || '/login').href; } catch (_) { login.href = '/login'; } }
    $('workspaceTransitionReturn').focus();
    emit('failed', {workspace: state.target, status: error.status || 0});
  }
  function showAccessFailure(status) {
    // A live permission/session change must hide the already rendered private
    // page as well as clearing caches. This is not a requested workspace switch
    // and therefore does not play a transition.
    generation += 1;
    clearTimers(); controller?.abort(); clearHandoff(); stopMedia(); closeDialog(false);
    const alternative = [...document.querySelectorAll('[data-workspace-switch]')]
      .find(button => names[button.dataset.workspaceSwitch] && button.dataset.workspaceSwitch !== here());
    // A permission-denied destination intentionally has no usable header
    // switch. Retain the original source as a recovery candidate, then require
    // confirmation and a fresh prepare check before it can be opened again.
    const previousWorkspace = state.accessRecovery ? state.alternative :
      (!state.sourceRevoked && state.userId === userId() && names[state.sourceWorkspace] &&
       state.sourceWorkspace !== here() ? state.sourceWorkspace : null);
    state = {phase: 'error', target: here(), sourceWorkspace: here(), userId: userId(),
      sourceUrl: status === 401 ? '/login' : '/', sourceRevoked: true,
      accessRecovery: true, status, alternative: status === 403 ? alternative?.dataset.workspaceSwitch || previousWorkspace : null};
    recoveryState = null;
    document.documentElement.dataset.workspaceTransition = 'pending';
    root.hidden = false; root.dataset.phase = 'error'; setBackgroundBlocked(true);
    $('workspaceFactoryArt').hidden = here() !== 'life'; $('workspaceDeliveryArt').hidden = here() !== 'healthcare';
    card.setAttribute('aria-busy', 'false');
    $('workspaceTransitionTitle').textContent = 'Workspace access changed';
    $('workspaceTransitionSubtitle').textContent = 'This workspace is hidden until your access is verified.';
    $('workspaceTransitionProgress').hidden = true;
    const box = $('workspaceTransitionError'); box.hidden = false;
    box.textContent = status === 401 ? 'Your session or signed-in account changed. Sign in again to continue.' : 'Your access to this workspace was removed. Retry after access is restored, or return to an authorized workspace.';
    $('workspaceTransitionRetry').hidden = false;
    const login = $('workspaceTransitionLogin'); login.hidden = status !== 401; login.href = '/login';
    $('workspaceTransitionReturn').focus();
    emit('failed', {workspace: here(), status});
  }
  async function retryAccess() {
    const previous = {...state};
    controller?.abort(); controller = new AbortController();
    const ticket = ++generation;
    state.phase = 'checking-access'; card.setAttribute('aria-busy', 'true'); $('workspaceTransitionRetry').disabled = true;
    const timeout = later(() => controller?.abort(), REQUEST_LIMIT_MS);
    try {
      await prepare(state.target);
      if (ticket !== generation) return;
      // The route must still authorize the actual reload. Never reveal the
      // old private document just because this read-only check succeeded.
      clearHandoff(); location.reload();
    } catch (error) {
      if (ticket !== generation) return;
      state = previous; showAccessFailure(error.status || previous.status || 403);
    } finally {
      clearTimeout(timeout); timers.delete(timeout); $('workspaceTransitionRetry').disabled = false;
    }
  }
  async function verifyRestoredPage() {
    if (!names[here()] || !userId()) { resetPresentation(); return; }
    clearTimers(); controller?.abort(); stopMedia(); clearHandoff();
    controller = new AbortController(); const ticket = ++generation;
    state = {phase: 'checking-access', target: here(), userId: userId(), sourceWorkspace: here(), sourceUrl: '/', sourceRevoked: true};
    document.documentElement.dataset.workspaceTransition = 'pending';
    root.hidden = false; root.dataset.phase = 'checking-access'; setBackgroundBlocked(true);
    $('workspaceFactoryArt').hidden = here() !== 'life'; $('workspaceDeliveryArt').hidden = here() !== 'healthcare';
    $('workspaceTransitionTitle').textContent = 'Checking workspace access';
    $('workspaceTransitionSubtitle').textContent = 'Verifying this restored page against your current account.';
    $('workspaceTransitionProgress').hidden = true; $('workspaceTransitionError').hidden = true;
    $('workspaceTransitionRetry').hidden = true; $('workspaceTransitionLogin').hidden = true;
    card.setAttribute('aria-busy', 'true');
    const timeout = later(() => controller?.abort(), REQUEST_LIMIT_MS);
    try {
      await prepare(here());
      if (ticket !== generation) return;
      resetPresentation(); emit('return', {workspace: here()});
    } catch (error) { if (ticket === generation) showAccessFailure(error.status || 403); }
    finally { clearTimeout(timeout); timers.delete(timeout); }
  }
  function resetPresentation() {
    generation += 1;
    clearTimers(); controller?.abort(); controller = null; stopMedia(); clearHandoff();
    root.hidden = true; setBackgroundBlocked(false); delete document.documentElement.dataset.workspaceTransition;
    delete root.dataset.phase; state = {phase: 'idle', target: null}; dirtyConsent = false;
  }
  function returnToSource() {
    if (state.phase === 'navigating') window.stop();
    if (state.accessRecovery) {
      generation += 1; clearTimers(); controller?.abort();
      if (state.alternative && state.status === 403) {
        const previous = {...state, phase: 'error'}; state = {phase: 'idle', target: null};
        showConfirmation(previous.alternative, $('workspaceTransitionReturn')); recoveryState = previous;
      } else {
        clearHandoff(); controller?.abort(); stopMedia();
        location.assign(state.status === 401 ? '/login' : '/');
      }
      return;
    }
    const source = state.sourceUrl; const atSource = source && safeUrl(source).pathname === location.pathname && state.sourceWorkspace === here();
    if (atSource && state.recheckSource && !state.sourceRevoked) {
      void verifyRestoredPage(); return;
    }
    if ((!source || atSource) && !state.sourceRevoked) {
      resetPresentation(); trigger?.focus(); emit('return', {workspace: here()});
    } else {
      generation += 1;
      clearTimers(); controller?.abort(); clearHandoff(); stopMedia();
      emit('return', {workspace: state.sourceWorkspace}); location.assign(safeUrl(source).href);
    }
  }
  async function performSwitch(target, previous = null) {
    clearTimers(); controller?.abort(); controller = new AbortController();
    const ticket = ++generation;
    const assertCurrent = () => { if (ticket !== generation || controller?.signal.aborted || state.phase !== 'loading') throw new DOMException('Cancelled', 'AbortError'); };
    state = {phase: 'loading', target, userId: previous?.userId || userId(),
      sourceWorkspace: previous?.sourceWorkspace || here(), sourceUrl: previous?.sourceUrl || location.href,
      sourceRevoked: Boolean(previous?.sourceRevoked), entry: Boolean(previous?.entry),
      startedAt: Date.now()};
    paintLoading(); emit('start', {from: state.sourceWorkspace, workspace: target}); watchdog();
    try {
      startMedia();
      const data = await prepare(target);
      assertCurrent();
      const targetUrl = await destination(data);
      assertCurrent();
      const handoff = {...state, phase: 'navigating', targetUrl, createdAt: Date.now()};
      if (safeUrl(targetUrl).origin !== location.origin) {
        clearHandoff(); state.phase = 'navigating';
        emit('ready-to-navigate', {workspace: target, elapsed: Date.now() - state.startedAt});
        (window.ApexTabs?.leave || (url=>location.assign(url)))(targetUrl); return;
      }
      // Storage only preserves presentation. A storage restriction must
      // never prevent a fresh, server-authorized navigation.
      try { sessionStorage.setItem(KEY, JSON.stringify(handoff)); } catch (_) {}
      state.phase = 'navigating'; root.dataset.phase = 'navigating';
      emit('ready-to-navigate', {workspace: target, elapsed: Date.now() - state.startedAt});
      (window.ApexTabs?.leave || (url=>location.assign(url)))(targetUrl);
    } catch (error) { if (ticket === generation && error.name !== 'AbortError') showFailure(error); }
  }
  // Per-document baselines, never persisted. A list refresh discards its own
  // controls. A business row or model can outlive the control that edited it.
  const fields = 'input,textarea,select,[contenteditable=true]';
  const editors = '[data-workspace-draft],.factory-response-form,form[method=post i],[data-ops-entry-step],#opsPoSaveBar';
  const viewControls = [
    '#opsEnableEdit', '#personalTableDesigner', '#deliveryApprovalEditor', '#asnDeliveryChoice', '#opsMultiPoNumber',
    '[data-workspace-ignore]', '[data-view-only]', '[data-search-only]', '[data-module-section=filters]',
    'header.topbar', '#apexWorkspaceTabs', '.aurora-launcher', '.workspace-transition', '.quick-modules-page',
    '.filter-form', '.filter-bar', '.filters-card', '.aw-filterbar', '.apex-filterbar', '.facet-filter',
    '[data-ops-column-filter]', '#opsColumnsPanel', '.ops-column-filter-row', '#opsFilterPanel',
    '.pagination', '.pagination-row', '.pagination-actions', '[data-pagination]', '[data-list-size]',
    '[data-queue-order]', '.apex-queue-order', '[data-record-select]', '[data-select-all]',
    '[data-card-width]', '[data-card-choice]', '#invoiceShowReference', '[data-invoice-gr-id]',
    '[data-card-customization]', '[data-invoice-card-customization]', '[data-table-customization]',
    '.apex-layout-editor', '.apex-table-layout-toolbar', '.sc-customization', '#smartEditToolbar',
    '#launcherCustomizationForm', '.profile-preferences-form', '.profile-preference-block',
    '.notification-preferences-page', '#activityReminderPreferenceForm'
  ].join(',');
  const displayName = /^(?:q|query|search|selected_ids(?:\[\])?|record_select|sort|sort_by|sort_order|queue_order|direction|dir|per_page|page|page_size|offset|selected|queue_selected|cf_.+|filter_.+)$/i;
  const displayID = /(?:Search(?:Input|Box)?|Filter(?:Form|s|Panel)?|PageSize|PerPage|QueueOrder|SortOrder|RecordSelect|SelectAll)$/i;
  const suppressed = '[hidden],[aria-hidden=true],dialog:not([open]),.is-hidden,.hidden,[style*="display: none" i],[style*="display:none" i]';
  const dormant = new WeakSet();
  const values = new WeakMap();
  const interacted = new WeakSet();
  const rows = new WeakMap();
  const models = new WeakMap();
  const managed = new Set();
  const rowSelector = '[data-workspace-row],[data-draft-row],[data-row-id],[data-ops-multi-line],[data-workspace-draft] tbody > tr';
  let lastEditor = null;

  function editable(node) {
    if (!node.matches?.(fields) || ['submit','image','button','reset','hidden','search'].includes(node.type)) return false;
    if (node.form?.matches('[method=get i]') && !node.form.matches('[data-workspace-draft],.factory-response-form')) return false;
    if (root.contains(node) || dialog.contains(node) || node.closest(viewControls)) return false;
    if (displayName.test(node.name || '') || displayID.test(node.id || '') ||
        /^search\b|^filter\b/i.test(node.placeholder || '')) return false;
    return true;
  }
  function inactive(node) {
    return node.readOnly || node.matches(':disabled') ||
      !!node.closest(suppressed) || node.style.visibility === 'hidden';
  }
  function valueOf(node) {
    if (node.type === 'checkbox' || node.type === 'radio') return node.checked;
    if (node.type === 'select-multiple') return JSON.stringify(Array.from(node.selectedOptions, x=>x.value));
    if (node.type === 'file') return JSON.stringify(Array.from(node.files,x=>[x.name,x.size,x.lastModified]));
    return node.value ?? node.textContent;
  }
  // A synthetic change can precede even the MutationObserver for a new
  // control. Use browser defaults, including the first enabled single option.
  function initialValue(node) {
    if (node.type === 'checkbox' || node.type === 'radio') return node.defaultChecked;
    if (node instanceof HTMLSelectElement) {
      const options = Array.from(node.options);
      const selected = options.filter(option=>option.defaultSelected);
      if (node.multiple) return JSON.stringify(selected.map(option=>option.value));
      return (selected.at(-1) || (node.size <= 1 && options.find(option=>!option.matches(':disabled'))))?.value ?? '';
    }
    if (node.type === 'file') return '[]';
    return node.defaultValue ?? node.textContent;
  }
  function owner(node) {
    return node.closest('[data-workspace-draft],.factory-response-form,[data-ops-entry-step],#opsPoSaveBar') || node.form || node.closest('dialog,.erp-modal') || node;
  }
  function rowKeys(scope) {
    const keys = [];
    for (const row of scope.querySelectorAll(rowSelector)) {
      if (row.closest(editors) !== scope || row.closest(viewControls)) continue;
      const key = row.dataset.workspaceRow || row.dataset.draftRow || row.dataset.rowId || row.id;
      if (key || row.hasAttribute('data-workspace-row') || row.hasAttribute('data-draft-row') ||
          row.querySelector('input:not([type=hidden]),select,textarea')) keys.push(key || '');
    }
    return JSON.stringify(keys.sort());
  }
  function within(scope, node) {
    return scope === document || scope.contains(node) || node.form === scope;
  }
  function each(scope, selector, apply) {
    if (scope.matches?.(selector)) apply(scope);
    scope.querySelectorAll(selector).forEach(apply);
  }
  function initialize(scope, reset) {
    each(scope, fields, node=>{
      if ((reset || !values.has(node) || dormant.has(node)) && editable(node)) {
        if (node.closest(suppressed)) dormant.add(node);
        else dormant.delete(node);
        values.set(node, valueOf(node));
        interacted.delete(node);
      }
    });
    each(scope, editors, editor=>{
      if (reset || !rows.has(editor)) rows.set(editor, rowKeys(editor));
    });
  }
  // Capture the exact submitted state, so edits made while the server is
  // saving still differ from the committed baseline. Never store it outside
  // this document. Invoke the returned callback only on confirmed success.
  function captureSave(scope) {
    const controls=new Map(), structures=new Map(), records=new Map();
    each(scope, fields, node=>{if(editable(node))controls.set(node,valueOf(node));});
    each(scope, editors, editor=>structures.set(editor,rowKeys(editor)));
    for (const editor of managed) if (within(scope, editor)) {
      const model=models.get(editor);
      records.set(model,JSON.stringify(model.read()));
    }
    let acknowledged=false;
    return () => {
      if (acknowledged || !scope.isConnected) return;
      acknowledged=true;
      for (const [node,snapshot] of controls) if (node.isConnected && within(scope,node)) {
        values.set(node,snapshot);
        dormant.delete(node);
        if (valueOf(node)===snapshot) interacted.delete(node); else interacted.add(node);
      }
      for (const [editor,snapshot] of structures) if (editor.isConnected) rows.set(editor,snapshot);
      for (const [model,snapshot] of records) model.saved=snapshot;
    };
  }
  function markClean(scope = document) {
    if (!scope?.querySelectorAll) return;
    initialize(scope, true);
    if (scope instanceof HTMLFormElement) {
      for (const node of scope.elements) if (!scope.contains(node) && editable(node)) values.set(node,valueOf(node));
    }
    for (const editor of managed) {
      if (!editor.isConnected) { managed.delete(editor); continue; }
      const model = models.get(editor);
      if (within(scope,editor)) model.saved = JSON.stringify(model.read());
    }
  }
  // For editors backed by a Map or a staged multi-step model, pass a reader
  // of its business fields, omitting selections, sort and display state.
  function trackDraft(scope, read) {
    const model = {read, saved: JSON.stringify(read())};
    models.set(scope, model);
    managed.add(scope);
    return () => { if (models.get(scope) === model) { managed.delete(scope); models.delete(scope); } };
  }
  function rememberControl(event) {
    const node = event.target;
    if (!editable(node) || inactive(node)) return;
    if (!values.has(node) || dormant.has(node)) {
      dormant.delete(node);
      values.set(node, valueOf(node));
    }
    const editor = node.closest(editors);
    if (editor && !rows.has(editor)) rows.set(editor,rowKeys(editor));
  }
  function changedControl(event) {
    const node = event.target;
    if (!editable(node) || inactive(node)) return;
    if (!values.has(node)) values.set(node, initialValue(node));
    dormant.delete(node);
    interacted.add(node);
    lastEditor = owner(node);
  }
  function changedExcept(submitted) {
    // Explicit module drafts keep their own baseline and may contain no
    // mounted controls at all. Submitting one form cannot clear another.
    const event = new CustomEvent('apex:workspace-before-leave', {cancelable:true,
      detail:{workspace:state.target,submitted}});
    if (!document.dispatchEvent(event)) return true;
    for (const marker of document.querySelectorAll('[data-workspace-dirty=true],[data-unsaved-changes=true]')) {
      if (!submitted || !within(submitted, marker)) return true;
    }
    for (const editor of managed) {
      if (!editor.isConnected) { managed.delete(editor); continue; }
      if (submitted && within(submitted, editor)) continue;
      const model = models.get(editor);
      if (JSON.stringify(model.read()) !== model.saved) return true;
    }
    for (const editor of document.querySelectorAll(editors)) {
      if (submitted && within(submitted,editor)) continue;
      if (rows.has(editor) && (!inactive(editor) || editor.matches('[data-ops-entry-step]')) &&
          rows.get(editor) !== rowKeys(editor)) return true;
    }
    // Re-evaluate live values including direct JavaScript writes, reverted
    // changes, radio siblings and form resets. Detached controls are absent.
    for (const node of document.querySelectorAll(fields)) {
      if (!values.has(node) || (submitted && within(submitted,node))) continue;
      if (!interacted.has(node) && !node.closest(editors) && !node.form?.matches('form[method=post i]')) continue;
      if (values.get(node) === valueOf(node) || !editable(node)) continue;
      // A multi-step PO editor keeps prior steps mounted and editable later.
      if (!inactive(node) || (interacted.has(node) && node.closest('[data-ops-entry-step]') &&
          !node.readOnly && !node.disabled)) return true;
    }
    return false;
  }
  function hasUnsavedChanges() { return changedExcept(null); }

  const submittedValues=new WeakMap();
  document.addEventListener('submit', event=>{
    const form=event.target;
    if (form instanceof HTMLFormElement && form.method==='post') submittedValues.set(form,captureSave(form));
  },true);
  function finishEditor(event) {
    const detail = event.detail || {};
    if (detail.ok === false || detail.success === false) return;
    const target = detail.form || detail.scope || (detail.formId && $(detail.formId)) ||
      (event.target instanceof Element ? event.target : lastEditor);
    const source = typeof target === 'string' ? $(target) : target;
    if (!(source instanceof Element) || !source.isConnected) return;
    const editor=source.matches(fields) ? owner(source) : source;
    const acknowledge=detail.acknowledge || submittedValues.get(editor);
    submittedValues.delete(editor);
    if (event.type==='apex:form-saved' && typeof acknowledge==='function') acknowledge();
    else markClean(editor);
  }
  for (const name of ['apex:form-initialized','apex:form-saved','apex:form-cancelled','apex:form-canceled']) {
    document.addEventListener(name,finishEditor,true);
  }
  document.addEventListener('reset',event=>{
    // Native reset restores markup defaults. Take a new baseline after the
    // reset has run, unless module validation explicitly cancelled it.
    queueMicrotask(()=>{ if (!event.defaultPrevented) markClean(event.target); });
  },true);
  document.addEventListener('close',event=>{
    if (event.target instanceof HTMLDialogElement && !event.target.open) markClean(event.target);
  },true);
  // Observe inserted editors and first disclosure. No polling, synchronous layout reads or
  // scans of the whole form on each keystroke.
  function startTracking() {
    initialize(document, false);
    const observer = new MutationObserver(records=>{
      for (const record of records) {
        if (record.type === 'attributes') {
          const panel = record.target;
          // On first opening, a modal may have just received its saved
          // values. Do not rebase previously active edits on step changes.
          if (panel.isConnected && !panel.matches(suppressed) &&
              (record.attributeName !== 'open' || panel.tagName === 'DIALOG')) {
            each(panel, fields, field=>{
              if (dormant.has(field) && !field.closest(suppressed)) {
                dormant.delete(field);
                values.set(field,valueOf(field));
              }
            });
          }
          continue;
        }
        for (const node of record.addedNodes) {
          if (node.nodeType !== Node.ELEMENT_NODE || !node.isConnected || node.tagName === 'OPTION') continue;
          if (node.childElementCount || node.matches(fields) || node.matches(editors)) initialize(node, false);
        }
      }
    });
    observer.observe(document.body, {childList:true, subtree:true, attributeFilter:['hidden','aria-hidden','open']});
  }
  if (document.readyState === 'loading' || document.readyState === 'interactive') {
    window.addEventListener('DOMContentLoaded',startTracking,{once:true});
  } else startTracking();

  function showConfirmation(target, source) {
    if (state.phase !== 'idle' || !names[target] || target === here()) return;
    state = {phase: 'confirming', target}; trigger = source; dirtyConsent = false;
    $('workspaceSwitchTitle').textContent = `Switch to ${names[target]}?`;
    $('workspaceSwitchDescription').textContent = target === 'life' ? 'You are about to open the Sierra Life Factory ERP.' : 'You are about to return to the Sierra Healthcare ERP.';
    $('workspaceSwitchCancel').textContent = 'Cancel'; $('workspaceSwitchConfirm').textContent = `Switch to ${names[target]}`;
    dialog.showModal(); $('workspaceSwitchCancel').focus();
  }
  function dismissConfirmation() {
    if (state.phase !== 'confirming') return;
    state = recoveryState || {phase: 'idle', target: null}; recoveryState = null; dirtyConsent = false; closeDialog();
  }
  function resume(handoff) {
    // This document is the guarded, no-store Home response. Do not wait for
    // optional requests, the window load event or another prepare operation.
    state = {...handoff, phase: 'resuming'};
    if (userId() !== state.userId || here() !== state.target ||
        document.querySelector('[data-workspace-home]')?.dataset.workspaceHome !== state.target) {
      paintLoading();
      showFailure(failWith('The destination could not verify your account. Sign in again.', 401, '/login'));
      return;
    }
    const target = state.target; const elapsed = Date.now() - state.startedAt;
    resetPresentation(); $('apexMainContent')?.focus();
    if(Number.isFinite(elapsed)&&elapsed>=0&&elapsed<120000){
      try{performance.measure('apex.switch.'+target,{end:performance.now(),duration:elapsed});}catch(_){}
    }
    emit('complete', {workspace: target, elapsed});
  }
  function enterWorkspace(target, source) {
    if (state.phase !== 'idle' || !names[target]) return;
    trigger = source;
    void performSwitch(target, {entry: true, sourceUrl: location.href,
      sourceWorkspace: here(), userId: userId()});
  }
  document.addEventListener('submit', event => {
    const form = event.target;
    if (!(form instanceof HTMLFormElement) || !form.dataset.entryWorkspace) return;
    event.preventDefault();
    enterWorkspace(form.dataset.entryWorkspace, form.querySelector('[data-workspace-entry]'));
  });
  document.addEventListener('click', event => {
    const button = event.target.closest('[data-workspace-switch]'); if (!button) return;
    event.preventDefault(); showConfirmation(button.dataset.workspaceSwitch, button);
  });
  $('workspaceSwitchCancel').addEventListener('click', dismissConfirmation);
  dialog.addEventListener('cancel', event => { event.preventDefault(); dismissConfirmation(); });
  dialog.addEventListener('click', event => { if (event.target === dialog) { const r = dialog.getBoundingClientRect(); if (event.clientX < r.left || event.clientX > r.right || event.clientY < r.top || event.clientY > r.bottom) dismissConfirmation(); } });
  dialog.addEventListener('keydown', event => trapFocus(event, dialog));
  $('workspaceSwitchConfirm').addEventListener('click', () => {
    if (state.phase !== 'confirming') return;
    if (!dirtyConsent && (hasUnsavedChanges() || window.ApexTabs?.otherDrafts())) {
      dirtyConsent = true; $('workspaceSwitchTitle').textContent = 'Unsaved changes';
      $('workspaceSwitchDescription').textContent = 'One or more open tabs have unsaved changes. Stay here to save them first, or discard them and switch workspaces.';
      $('workspaceSwitchCancel').textContent = 'Stay Here'; $('workspaceSwitchConfirm').textContent = 'Discard & Switch'; $('workspaceSwitchCancel').focus(); return;
    }
    const target = state.target, previous = recoveryState; recoveryState = null;
    closeDialog(false); void performSwitch(target, previous);
  });
  root.addEventListener('keydown', event => { if (event.key === 'Escape') { event.preventDefault(); returnToSource(); } else trapFocus(event, root); });
  $('workspaceTransitionReturn').addEventListener('click', returnToSource);
  $('workspaceTransitionRetry').addEventListener('click', () => {
    if (state.phase !== 'error') return;
    if (state.accessRecovery) void retryAccess(); else void performSwitch(state.target, {...state});
  });
  $('workspaceTransitionLogin').addEventListener('click', () => { clearHandoff(); stopMedia(); });
  for (const type of ['focusin', 'pointerdown', 'keydown']) document.addEventListener(type, rememberControl, true);
  for (const type of ['input', 'change']) document.addEventListener(type, changedControl, true);
  window.addEventListener('apex:workspace-access-revoked', event => {
    const detail = event.detail || {}, status = Number(detail.status);
    if (![401, 403].includes(status) || (detail.workspace && detail.workspace !== here())) return;
    if (['idle', 'confirming', 'error', 'checking-access'].includes(state.phase)) showAccessFailure(status);
    else {
      if (status === 401 || state.sourceWorkspace === here()) {
        state.sourceRevoked = true; state.sourceUrl = status === 401 ? '/login' : '/';
      }
      document.documentElement.dataset.workspaceTransition = 'pending';
      showFailure(failWith(status === 401 ? 'Your session expired. Sign in again to continue.' : 'Your workspace access changed. Return before continuing.', status, '/login'));
    }
  });
  motion.addEventListener?.('change', () => { if (!root.hidden && state.phase !== 'error') void startMedia(); });
  window.addEventListener('pagehide', event => {
    // A history restoration must stay masked until its live check succeeds.
    if (event.persisted && userId()) document.documentElement.dataset.workspaceTransition = 'pending';
    clearTimers(); controller?.abort(); stopMedia();
  });
  window.addEventListener('pageshow', event => { if (event.persisted) void verifyRestoredPage(); });
  window.ApexWorkspaceSwitch = Object.freeze({hasUnsavedChanges, changedExcept, markClean, captureSave, trackDraft,
    getState: () => ({phase: state.phase, target: state.target || null, mediaMode: root.dataset.mediaMode || null})});
  const visibleUrl = new URL(location.href);
  if (visibleUrl.searchParams.has('entry_user') && document.querySelector('[data-workspace-home]')) {
    visibleUrl.searchParams.delete('entry_user');
    history.replaceState(history.state, '', visibleUrl.href);
  }
  if (window.__APEX_WORKSPACE_HANDOFF) resume(window.__APEX_WORKSPACE_HANDOFF);
  else {
    delete document.documentElement.dataset.workspaceTransition;
    const automatic = document.body.dataset.workspaceAutoEntry;
    if (names[automatic]) enterWorkspace(automatic, document.querySelector('[data-workspace-entry]'));
  }
})();

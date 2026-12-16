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
  const inputValues = new WeakMap();
  const changedInputs = new Set();
  let rememberedChange = false;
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
  function editableControl(node) {
    if (!(node instanceof HTMLInputElement || node instanceof HTMLTextAreaElement || node instanceof HTMLSelectElement)) return false;
    if (node.disabled || node.readOnly || ['hidden', 'submit', 'button', 'reset'].includes(node.type)) return false;
    if (root.contains(node) || dialog.contains(node) || node.closest('header.topbar,.aurora-launcher,.workspace-transition')) return false;
    const form = node.closest('form');
    if (form && (form.getAttribute('method') || '').toLowerCase() === 'get' && !form.matches('[data-workspace-draft],.factory-response-form')) return false;
    if (node.closest('#apexWorkspaceTabs,.filter-form,.filter-bar,.filters-card,[data-search-only],[data-module-section=filters],.pagination-row,[data-list-size]') || node.type === 'search') return false;
    return true;
  }
  const valueOf = node => ['checkbox', 'radio'].includes(node.type) ? node.checked : node.value;
  function rememberControl(event) { const node = event.target; if (editableControl(node) && !inputValues.has(node)) inputValues.set(node, valueOf(node)); }
  function changedControl(event) {
    const node = event.target; if (!editableControl(node)) return;
    if (!inputValues.has(node)) inputValues.set(node, node.type === 'checkbox' || node.type === 'radio' ? !node.checked : node.defaultValue || '');
    if (valueOf(node) !== inputValues.get(node)) changedInputs.add(node); else changedInputs.delete(node);
    // Removed rows/selected items can still exist in an application's draft Map.
    // Keep that fact until a successful explicit save or the next document.
    rememberedChange = [...changedInputs].some(control => !control.isConnected);
  }
  function hasUnsavedChanges() {
    const event = new CustomEvent('apex:workspace-before-leave', {cancelable: true, detail: {workspace: state.target}});
    const permitted = document.dispatchEvent(event);
    return !permitted || rememberedChange || changedInputs.size > 0 ||
      Boolean(document.querySelector('[data-workspace-dirty="true"],#smartEditToolbar:not([hidden]),.apex-table-resize-editing'));
  }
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
  document.addEventListener('apex:form-saved', () => { changedInputs.clear(); rememberedChange = false; });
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
  window.ApexWorkspaceSwitch = Object.freeze({hasUnsavedChanges,markClean: () => { changedInputs.clear(); rememberedChange = false; },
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

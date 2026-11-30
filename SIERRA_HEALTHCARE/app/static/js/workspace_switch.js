/* Confirmed workspace navigation. Authorization remains entirely on PostgreSQL.
 * The per-tab handoff stores no business data, tokens, cookies or credentials. */
(() => {
  'use strict';
  if (window.ApexWorkspaceSwitch) return;
  const KEY = 'apex-workspace-transition-v1';
  const MINIMUM_MS = 3000;
  const REQUEST_LIMIT_MS = 45000;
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
  function wait(ms) {
    return new Promise((resolve, reject) => {
      const signal = controller?.signal;
      const timer = later(() => { signal?.removeEventListener('abort', abort); resolve(); }, Math.max(0, ms));
      function abort() { clearTimeout(timer); timers.delete(timer); reject(new DOMException('Cancelled', 'AbortError')); }
      if (signal?.aborted) abort(); else signal?.addEventListener('abort', abort, {once: true});
    });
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
  function stopMedia() {
    mediaCleanup(); mediaCleanup = () => {};
    video.pause(); video.removeAttribute('src'); video.replaceChildren(); video.load();
    video.hidden = true;
    factoryImage.src = factoryImage.dataset.stillSrc;
    deliveryImage.src = deliveryImage.dataset.stillSrc;
    deliveryImage.hidden = false;
  }
  function startMedia() {
    stopMedia();
    $('workspaceFactoryArt').hidden = state.target !== 'life';
    $('workspaceDeliveryArt').hidden = state.target !== 'healthcare';
    root.dataset.motion = motion.matches ? 'reduced' : 'full';
    return new Promise(resolve => {
      let settled = false, disposed = false, mediaTimer = null, fallbackStarted = false;
      const activeState = state;
      const cleanups = []; mediaCleanup = () => { disposed = true; for (const clean of cleanups) clean(); if (!settled) { settled = true; resolve(); } };
      const mark = mode => {
        if (settled || state !== activeState || !['loading', 'resuming', 'navigating'].includes(state.phase)) return;
        settled = true; if (mediaTimer) { clearTimeout(mediaTimer); timers.delete(mediaTimer); }
        if (!state.mediaReadyAt) state.mediaReadyAt = Date.now();
        root.dataset.mediaMode = mode;
        emit('media-ready', {workspace: state.target, mode, at: state.mediaReadyAt}); resolve();
      };
      const imageReady = (image, mode) => {
        // Start the minimum only after the scene has had a real paint frame.
        const painted = () => requestAnimationFrame(() => requestAnimationFrame(() => mark(mode)));
        if (image.complete) painted();
        else {
          const done = painted; image.addEventListener('load', done, {once: true}); image.addEventListener('error', done, {once: true});
          cleanups.push(() => { image.removeEventListener('load', done); image.removeEventListener('error', done); });
          mediaTimer = later(done, 1500);
        }
      };
      if (state.target === 'life') {
        factoryImage.src = motion.matches ? factoryImage.dataset.stillSrc : factoryImage.dataset.motionSrc;
        imageReady(factoryImage, motion.matches ? 'still' : 'factory-animation'); return;
      }
      if (motion.matches) { imageReady(deliveryImage, 'still'); return; }
      const fallback = () => {
        if (disposed || state !== activeState || fallbackStarted) return; fallbackStarted = true;
        video.pause(); video.hidden = true; deliveryImage.hidden = false;
        deliveryImage.src = deliveryImage.dataset.motionSrc; imageReady(deliveryImage, 'delivery-fallback');
      };
      const playing = () => {
        if (disposed || state !== activeState) return;
        if ('requestVideoFrameCallback' in video) { const id = video.requestVideoFrameCallback(() => mark('delivery-video')); cleanups.push(() => video.cancelVideoFrameCallback(id)); }
        else mark('delivery-video');
      };
      video.muted = true; video.defaultMuted = true; video.volume = 0; video.loop = true;
      video.setAttribute('muted', ''); video.setAttribute('playsinline', '');
      for (const [url, type] of [[video.dataset.webm, 'video/webm'], [video.dataset.mp4, 'video/mp4']]) {
        const source = document.createElement('source'); source.src = url; source.type = type; video.append(source);
      }
      video.addEventListener('playing', playing, {once: true}); video.addEventListener('error', fallback, {once: true});
      cleanups.push(() => { video.removeEventListener('playing', playing); video.removeEventListener('error', fallback); });
      video.hidden = false; deliveryImage.hidden = true; video.load();
      mediaTimer = later(fallback, 1800);
      const playback = video.play(); playback?.catch(fallback);
    });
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
      body: JSON.stringify({workspace: target})
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok || data.ok !== true) throw failWith(data.message || data.error || 'Workspace access could not be confirmed. Please retry or return.', response.status, data.login_url);
    if (data.workspace !== target || String(data.user_id || '') !== state.userId) throw Error('Your account or workspace changed. Return and sign in again before switching.');
    return {...data, destination_url: safeUrl(data.destination_url).href};
  }
  async function destination(data) {
    // Cross-application readiness is verified by our authenticated server API.
    // Top-level SSO navigation establishes the destination's independent cookie.
    if (safeUrl(data.destination_url).origin !== location.origin) return data.destination_url;
    const response = await fetch(data.destination_url, {credentials: 'same-origin', cache: 'no-store', signal: controller.signal,
      headers: {Accept: 'text/html', 'X-APEX-Workspace': state.target, 'X-APEX-Workspace-Preview': '1'}});
    if (!response.ok) throw failWith('The destination could not be loaded. Your current workspace has not changed.', response.status);
    const finalUrl = safeUrl(response.url);
    if (finalUrl.pathname === '/login') throw failWith('Your session expired. Sign in before switching workspaces.', 401, finalUrl.href);
    if (!(response.headers.get('Content-Type') || '').includes('text/html')) throw Error('The destination did not return a valid workspace page.');
    const doc = new DOMParser().parseFromString(await response.text(), 'text/html');
    if (doc.documentElement.dataset.workspace !== state.target || String(doc.body.dataset.workspaceUserId || '') !== state.userId ||
        doc.querySelector('[data-workspace-home]')?.dataset.workspaceHome !== state.target) {
      throw Error('The destination workspace was not ready or could not be authorized. Please retry or return.');
    }
    return finalUrl.href;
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
    // and therefore does not play a transition or impose a three-second delay.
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
      startedAt: Date.now(), mediaReadyAt: 0};
    paintLoading(); emit('start', {from: state.sourceWorkspace, workspace: target}); watchdog();
    try {
      const mediaReady = startMedia();
      const data = await prepare(target);
      assertCurrent();
      const targetUrl = await destination(data);
      assertCurrent(); await mediaReady; assertCurrent();
      await wait(MINIMUM_MS - (Date.now() - state.mediaReadyAt)); assertCurrent();
      // Entitlement can be revoked while a fast page waits for its minimum
      // animation time. Recheck it immediately before the real navigation.
      await prepare(target);
      assertCurrent();
      const handoff = {...state, phase: 'navigating', targetUrl, createdAt: Date.now()};
      if (safeUrl(targetUrl).origin !== location.origin) {
        clearHandoff(); state.phase = 'navigating';
        emit('ready-to-navigate', {workspace: target, elapsed: Date.now() - state.mediaReadyAt});
        location.assign(targetUrl); return;
      }
      sessionStorage.setItem(KEY, JSON.stringify(handoff));
      if (!sessionStorage.getItem(KEY)) throw Error('This browser could not preserve the workspace transition. Enable session storage and retry.');
      state.phase = 'navigating'; root.dataset.phase = 'navigating';
      emit('ready-to-navigate', {workspace: target, elapsed: Date.now() - state.mediaReadyAt});
      location.assign(targetUrl);
    } catch (error) { if (ticket === generation && error.name !== 'AbortError') showFailure(error); }
  }
  function editableControl(node) {
    if (!(node instanceof HTMLInputElement || node instanceof HTMLTextAreaElement || node instanceof HTMLSelectElement)) return false;
    if (node.disabled || node.readOnly || ['hidden', 'submit', 'button', 'reset'].includes(node.type)) return false;
    if (root.contains(node) || dialog.contains(node) || node.closest('header.topbar,.aurora-launcher,.workspace-transition')) return false;
    const form = node.closest('form');
    if (form && (form.getAttribute('method') || '').toLowerCase() === 'get' && !form.matches('[data-workspace-draft],.factory-response-form')) return false;
    if (node.closest('.filter-form,.filter-bar,.filters-card,[data-search-only]') || node.type === 'search') return false;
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
  async function resume(handoff) {
    state = {...handoff, phase: 'resuming'}; controller = new AbortController();
    paintLoading(); watchdog(); void startMedia();
    try {
      if (userId() !== state.userId) throw failWith(userId() ? 'Your signed-in account changed. Return before switching workspaces.' : 'Your session expired. Sign in to continue.', userId() ? 403 : 401, '/login');
      if (here() !== state.target || document.querySelector('[data-workspace-home]')?.dataset.workspaceHome !== state.target) throw Error('The destination did not finish loading its authorized workspace. Please Retry or Return.');
      if (document.readyState !== 'complete') await new Promise(resolve => window.addEventListener('load', resolve, {once: true}));
      if (state.phase !== 'resuming') return;
      await prepare(state.target);
      await wait(MINIMUM_MS - (Date.now() - state.mediaReadyAt));
      const target = state.target; const elapsed = Date.now() - state.mediaReadyAt;
      resetPresentation(); $('apexMainContent')?.focus();
      emit('complete', {workspace: target, elapsed});
    } catch (error) { if (error.name !== 'AbortError') showFailure(error); }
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
    if (!dirtyConsent && hasUnsavedChanges()) {
      dirtyConsent = true; $('workspaceSwitchTitle').textContent = 'Unsaved changes';
      $('workspaceSwitchDescription').textContent = 'This page has unsaved changes. Stay here to save them first, or explicitly discard them and switch workspaces.';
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
  window.addEventListener('pagehide', () => { clearTimers(); controller?.abort(); stopMedia(); });
  window.addEventListener('pageshow', event => { if (event.persisted) void verifyRestoredPage(); });
  window.ApexWorkspaceSwitch = Object.freeze({markClean: () => { changedInputs.clear(); rememberedChange = false; },
    getState: () => ({phase: state.phase, target: state.target || null, mediaMode: root.dataset.mediaMode || null})});
  if (window.__APEX_WORKSPACE_HANDOFF) void resume(window.__APEX_WORKSPACE_HANDOFF);
  else {
    delete document.documentElement.dataset.workspaceTransition;
    const automatic = document.body.dataset.workspaceAutoEntry;
    if (names[automatic]) enterWorkspace(automatic, document.querySelector('[data-workspace-entry]'));
  }
})();

(() => {
  'use strict';
  const mount = document.getElementById('deliveryRequestAttentionConfig');
  if (!mount || window.ApexDeliveryAttention || document.querySelector('.access-denied-panel')) return;
  let config;
  try { config = JSON.parse(mount.textContent); } catch (_) { return; }
  if (!config.user || config.workspace !== 'healthcare' || !config.url) return;
  window.ApexDeliveryAttention = true;
  const namespace = `apex.drq-attention.healthcare.${config.user}`;
  const owner = window.crypto?.randomUUID?.() || `${Date.now()}-${Math.random()}`;
  const channel = typeof BroadcastChannel === 'function' ? new BroadcastChannel(namespace) : null;
  let timer, heartbeat, refreshTimer, activeRequest, stopped = false, busy = false, dialog = null, unlock = null;
  let refreshing = false;
  let minutes = config.minutes, memoryDue = 0;
  const fieldDefaults = new WeakMap(), changedFields = new Set();
  const interval = () => Number.isInteger(minutes) && minutes >= 1 && minutes <= 10 ? minutes * 60000 : 300000;
  const read = suffix => { try { return JSON.parse(localStorage.getItem(`${namespace}.${suffix}`) || 'null'); } catch (_) { return null; } };
  const write = (suffix, value) => { try { localStorage.setItem(`${namespace}.${suffix}`, JSON.stringify(value)); } catch (_) { /* coordination still uses Web Locks/BroadcastChannel */ } };
  const due = () => Math.max(memoryDue, Number(read('due')?.at) || 0);
  const postpone = () => {
    memoryDue = Date.now() + interval();
    write('due', {at: memoryDue});
    channel?.postMessage({type: 'due', at: memoryDue});
  };
  const priorSettings = read('settings');
  if (!due() || !priorSettings || priorSettings.minutes !== minutes) {
    memoryDue = 0;
    write('due', {at: 0});
    postpone();
  }
  write('settings', {minutes});
  function schedule(delay = 15000) {
    clearTimeout(timer);
    if (!stopped) timer = setTimeout(check, Math.max(1000, delay));
  }
  function visible(node) { return Boolean(node && node.getClientRects().length && getComputedStyle(node).visibility !== 'hidden'); }
  function shouldTrack(field) {
    if (!field.matches('input,select,textarea') || field.disabled || field.readOnly || field.type === 'hidden') return false;
    // Invoice editors publish their saved/unsaved state explicitly. Tracking
    // their controls twice would keep a successfully saved edit blocked.
    if (field.closest('.drq-attention-dialog,#invoiceWorkspace')) return false;
    const form = field.closest('form');
    if (form && String(form.method).toLowerCase() === 'get') return false;
    if (field.closest('[role="search"],.ar-filters,.ar-toolbar,[data-card-customization],.apex-table-designer')) return false;
    if (/^(q|search|sort|page|per_page|page_size|list_size)$/.test(field.name)) return false;
    return true;
  }
  const fieldValue = field => ['checkbox', 'radio'].includes(field.type) ? String(field.checked) : String(field.value);
  function remember(field) { if (shouldTrack(field) && !fieldDefaults.has(field)) fieldDefaults.set(field, fieldValue(field)); }
  document.querySelectorAll('input,select,textarea').forEach(remember);
  document.addEventListener('focusin', event => remember(event.target), true);
  document.addEventListener('input', event => {
    const field = event.target;
    if (!shouldTrack(field)) return;
    if (!fieldDefaults.has(field)) fieldDefaults.set(field, String(field.defaultValue || ''));
    if (fieldValue(field) === fieldDefaults.get(field)) changedFields.delete(field); else changedFields.add(field);
  }, true);
  document.addEventListener('change', event => {
    const field = event.target;
    if (!shouldTrack(field)) return;
    if (!fieldDefaults.has(field)) fieldDefaults.set(field, String(field.defaultValue || ''));
    if (fieldValue(field) === fieldDefaults.get(field)) changedFields.delete(field); else changedFields.add(field);
  }, true);
  document.addEventListener('reset', event => {
    changedFields.forEach(field => { if (event.target.contains(field)) changedFields.delete(field); });
  }, true);
  ['apex:transaction-saved', 'apex:record-saved'].forEach(name => document.addEventListener(name, event => {
    const host = event.detail?.element || event.target;
    changedFields.forEach(field => { if (host === document || host.contains?.(field)) { fieldDefaults.set(field, fieldValue(field)); changedFields.delete(field); } });
  }));
  function blocked() {
    if (stopped || document.hidden || document.querySelector('.access-denied-panel')) return true;
    if (document.querySelector('[data-unsaved-changes="true"],[data-dirty="true"],[data-saving="true"],form[aria-busy="true"]')) return true;
    for (const field of changedFields) {
      if (!field.isConnected || fieldValue(field) === fieldDefaults.get(field)) changedFields.delete(field);
      else if (visible(field)) return true;
    }
    return [...document.querySelectorAll('dialog[open],[role="dialog"][aria-hidden="false"],.modal.open,.modal.is-open,.modal-overlay.open')]
      .some(node => node !== dialog && visible(node));
  }
  function lease() {
    const current = read('lease');
    if (current && current.owner !== owner && Number(current.until) > Date.now()) return false;
    write('lease', {owner, until: Date.now() + 45000});
    const stored = read('lease');
    return !stored || stored.owner === owner;
  }
  function release() {
    clearInterval(heartbeat); heartbeat = null;
    if (read('lease')?.owner === owner) write('lease', {owner, until: 0});
    if (unlock) { unlock(); unlock = null; }
  }
  function dismiss() {
    if (!dialog) return;
    clearTimeout(refreshTimer);
    const previous = dialog; dialog = null;
    if (previous.open) previous.close();
    previous.remove();
    postpone(); release(); schedule();
  }
  function node(tag, className, text) {
    const value = document.createElement(tag);
    if (className) value.className = className;
    if (text !== undefined) value.textContent = text;
    return value;
  }
  function show(data) {
    if (!validReminder(data) || blocked() || dialog) return false;
    const element = node('dialog', 'drq-attention-dialog');
    element.id = 'deliveryRequestAttentionDialog'; element.setAttribute('aria-labelledby', 'deliveryRequestAttentionTitle');
    element.setAttribute('aria-describedby', 'deliveryRequestAttentionCount deliveryRequestAttentionMessage');
    element.dataset.attentionContext = data.context;
    const header = node('header', 'drq-action-dialog-head');
    const title = node('h3', '', 'Delivery Request Attention Required'); title.id = 'deliveryRequestAttentionTitle';
    const close = node('button', 'btn btn-ghost btn-small', '×'); close.id = 'deliveryRequestAttentionClose'; close.type = 'button'; close.setAttribute('aria-label', 'Close Delivery Request attention dialog'); close.addEventListener('click', dismiss);
    header.append(title, close); element.append(header);
    const summary = node('div', 'drq-attention-summary'); summary.id = 'deliveryRequestAttentionSummary';
    const icon = node('span', 'drq-attention-icon', '!'); icon.id = 'deliveryRequestAttentionIcon'; icon.setAttribute('aria-hidden', 'true');
    const count = node('strong', 'drq-attention-total', data.total.toLocaleString()); count.id = 'deliveryRequestAttentionCount';
    const message = node('p', 'drq-attention-message', data.message); message.id = 'deliveryRequestAttentionMessage';
    summary.append(icon, count, message); element.append(summary);
    const footer = node('footer'); footer.id = 'deliveryRequestAttentionActions';
    const link = node('a', 'btn btn-primary btn-small', 'Go to Delivery Requests'); link.id = 'deliveryRequestAttentionQueue'; link.href = data.url; link.addEventListener('click', dismiss);
    footer.append(link); element.append(footer);
    element.addEventListener('cancel', event => { event.preventDefault(); dismiss(); });
    document.body.append(element); dialog = element; element.showModal(); close.focus();
    heartbeat = setInterval(() => {
      if (!dialog || document.hidden) { dismiss(); return; }
      write('lease', {owner, until: Date.now() + 45000});
    }, 15000);
    refreshTimer = setTimeout(refreshOpenDialog, interval());
    return true;
  }
  function validReminder(data) {
    if (!Number.isSafeInteger(data?.total) || data.total < 1 || !['sales', 'approval', 'warehouse'].includes(data.context)
        || typeof data.message !== 'string' || typeof data.url !== 'string') return false;
    try { return new URL(data.url, location.href).origin === location.origin; } catch (_) { return false; }
  }
  async function requestCounts(url) {
    const controller = new AbortController(); activeRequest = controller;
    const timeout = setTimeout(() => controller.abort(), 20000);
    try {
      const response = await fetch(url, {credentials: 'same-origin', cache: 'no-store', signal: controller.signal, headers: {'Accept': 'application/json'}});
      if (response.redirected || response.status === 401 || response.status === 403 || !String(response.headers.get('content-type')).includes('application/json')) {
        stopped = true; if (dialog) dismiss(); return null;
      }
      if (!response.ok || stopped) return null;
      const data = await response.json(); return data.ok ? data : null;
    } finally { clearTimeout(timeout); if (activeRequest === controller) activeRequest = null; }
  }
  async function refreshOpenDialog() {
    if (!dialog || stopped || refreshing) return;
    if (document.hidden) { dismiss(); return; }
    clearTimeout(refreshTimer);
    const current = dialog; refreshing = true;
    try {
      const url = new URL(config.url, location.href);
      url.searchParams.set('context', current.dataset.attentionContext);
      url.searchParams.set('only_context', '1');
      const data = await requestCounts(url);
      if (!data || dialog !== current) return;
      minutes = data.interval_minutes;
      if (minutes === null || data.total === 0) { dismiss(); return; }
      if (validReminder(data)) {
        current.querySelector('#deliveryRequestAttentionCount').textContent = data.total.toLocaleString();
        current.querySelector('#deliveryRequestAttentionMessage').textContent = data.message;
        current.querySelector('#deliveryRequestAttentionQueue').href = data.url;
      }
    } catch (_) { /* Keep the last committed count during a transient failure. */ }
    finally { refreshing = false; if (dialog) refreshTimer = setTimeout(refreshOpenDialog, interval()); }
  }
  async function fetchAndShow() {
    if (blocked() || due() > Date.now() || !lease()) return;
    let opened = false;
    try {
      const data = await requestCounts(config.url); if (!data || stopped) return;
      minutes = data.interval_minutes;
      if (minutes === null || !data.total) { postpone(); return; }
      // Recheck the shared lease after the network wait. In browsers without
      // Web Locks, another visible tab may have claimed it during this fetch.
      if (!blocked() && lease()) opened = show(data);
      // A blocked transaction remains due and will be checked after it ends.
    } catch (_) { /* A transient network failure never changes a request or opens an empty dialog. */ }
    finally { if (!opened) release(); }
  }
  async function check() {
    if (stopped || busy || dialog) { schedule(); return; }
    if (blocked()) { schedule(); return; }
    const remaining = due() - Date.now();
    if (remaining > 0) { schedule(Math.min(remaining, 15000)); return; }
    busy = true;
    try {
      if (navigator.locks?.request) {
        await navigator.locks.request(namespace, {ifAvailable: true}, async lock => {
          if (!lock) return;
          await fetchAndShow();
          if (dialog) await new Promise(resolve => { unlock = resolve; });
        });
      } else {
        await fetchAndShow();
      }
    } finally { busy = false; schedule(); }
  }
  channel?.addEventListener('message', event => {
    if (event.data?.type === 'due' && Number.isFinite(event.data.at)) memoryDue = Math.max(memoryDue, event.data.at);
    if (event.data?.type === 'changed' && dialog) refreshOpenDialog();
  });
  window.addEventListener('storage', event => {
    if (event.key === `${namespace}.due`) memoryDue = Math.max(memoryDue, Number(read('due')?.at) || 0);
    if (event.key === `${namespace}.settings`) {
      const updated = read('settings');
      if (updated && updated.minutes !== minutes) {
        minutes = updated.minutes;
        memoryDue = Number(read('due')?.at) || Date.now() + interval();
        if (dialog) { clearTimeout(refreshTimer); refreshTimer = setTimeout(refreshOpenDialog, 1000); }
      }
    }
  });
  document.addEventListener('visibilitychange', () => { if (document.hidden && dialog) dismiss(); if (!document.hidden) schedule(1000); });
  document.addEventListener('apex:delivery-request-changed', () => { channel?.postMessage({type: 'changed'}); if (dialog) refreshOpenDialog(); });
  window.addEventListener('pagehide', event => { stopped = true; clearTimeout(timer); clearTimeout(refreshTimer); activeRequest?.abort(); if (dialog) dismiss(); release(); if (!event.persisted) channel?.close(); });
  window.addEventListener('pageshow', event => { if (event.persisted) { stopped = false; schedule(1000); } });
  schedule(1000);
})();

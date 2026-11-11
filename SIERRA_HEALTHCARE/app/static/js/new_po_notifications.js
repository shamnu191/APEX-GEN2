/* Healthcare New PO summaries: render first, acknowledge only that user's view. */
(() => {
  'use strict';
  const page = document.getElementById('newPoPage');
  const panel = document.getElementById('newPoListPanel');
  const modal = document.getElementById('newPoSummaryModal');
  const body = document.getElementById('newPoSummaryBody');
  const status = document.getElementById('newPoViewStatus');
  const retry = document.getElementById('newPoRetryViewed');
  if (!page || !panel || !modal || !body || !status || !retry) return;
  const csrf = document.querySelector('meta[name="csrf-token"]')?.content || '';
  let generation = 0, listGeneration = 0, controller = null, listController = null;
  let opener = null, receipt = null, notificationId = '', summaryUrl = '', marking = false, leaving = false;
  const viewed = new Set();
  const isOpen = () => modal.classList.contains('open');
  const focusable = () => [...modal.querySelectorAll('a[href],button:not([disabled]),[tabindex="0"]')].filter(el => el.getClientRects().length);
  const setCount = count => document.querySelectorAll('[data-new-po-count]').forEach(el => { el.textContent = String(Math.max(0, Number(count) || 0)); });
  const requestHeaders = {Accept: 'application/json'};
  const sameOrigin = value => {
    const url = new URL(value, location.href);
    if (url.origin !== location.origin) throw new Error('This purchase order is not available.');
    return url.href;
  };
  async function json(response) {
    if (!(response.headers.get('content-type') || '').includes('application/json')) {
      const error = new Error('Your session could not be verified. Refresh this page and try again.');
      error.status = response.status; error.authenticationRequired = response.redirected || response.status === 401; throw error;
    }
    const data = await response.json();
    if (!response.ok || !data.ok) {
      const error = new Error(data.error || data.message || 'This purchase order is no longer available to your account.');
      error.status = response.status; throw error;
    }
    return data;
  }
  const denied = error => error.authenticationRequired || [401, 403, 404, 410].includes(error.status);
  const errorMessage = (target, text) => { const message = document.createElement('p'); message.className = 'new-po-load-error'; message.setAttribute('role', 'alert'); message.textContent = text; target.replaceChildren(message); };
  function close({restore = true} = {}) {
    generation += 1;
    controller?.abort(); receipt = null; marking = false;
    modal.classList.remove('open'); modal.setAttribute('aria-hidden', 'true');
    body.replaceChildren(); status.textContent = ''; retry.hidden = true;
    window.apexModalSystem?.sync();
    if (restore) {
      const target = opener?.isConnected ? opener : page.querySelector('[data-new-po-view]') || page.querySelector('.new-po-back') || document.querySelector('.page-return-link');
      target?.focus({preventScroll: true});
    }
  }
  async function refreshList() {
    if (leaving) return;
    const version = ++listGeneration;
    listController?.abort(); listController = new AbortController();
    const url = new URL(page.dataset.listUrl, location.href);
    url.searchParams.set('page', page.dataset.page || '1'); url.searchParams.set('_fragment', '1');
    try {
      const data = await json(await fetch(url, {headers: requestHeaders, credentials: 'same-origin', cache: 'no-store', signal: listController.signal, erpSkipLoading: true}));
      if (version !== listGeneration || leaving) return;
      panel.innerHTML = data.html; page.dataset.page = String(data.page || 1); setCount(data.count);
      window.ApexPagination?.refresh(panel);
    } catch (error) {
      if (error.name !== 'AbortError' && version === listGeneration && !leaving) {
        if (denied(error)) {
          close({restore: false}); setCount(0); errorMessage(panel, 'New purchase orders are no longer available to this session. Refresh to check your access.');
          return;
        }
        // The current page remains usable; a successful acknowledgement already
        // removed its individual row and updated its own count below.
        panel.dataset.refreshPending = 'true';
      }
    }
  }
  async function acknowledge(version) {
    if (!receipt || marking || viewed.has(notificationId) || !isOpen() || leaving) return;
    const currentReceipt = receipt, id = notificationId;
    marking = true; retry.hidden = true; status.textContent = 'Updating your viewed status…';
    try {
      const data = await json(await fetch(sameOrigin(currentReceipt.viewed_url), {
        method: 'POST', headers: {...requestHeaders, 'Content-Type': 'application/json', 'X-CSRFToken': csrf},
        credentials: 'same-origin', cache: 'no-store', body: JSON.stringify({receipt_token: currentReceipt.receipt_token}), erpSkipLoading: true,
      }));
      viewed.add(id);
      if (leaving) return;
      panel.querySelectorAll('[data-new-po-notification]').forEach(row => { if (row.dataset.newPoNotification === id) row.remove(); });
      setCount(data.new_po_count);
      window.dispatchEvent(new CustomEvent('apex:notifications-refresh'));
      void refreshList();
      if (version === generation && isOpen()) status.textContent = 'Viewed · Removed from your new PO list';
    } catch (error) {
      if (version === generation && isOpen() && !leaving) {
        if (denied(error)) {
          receipt = null; errorMessage(body, 'This purchase order is no longer available to your account.');
          status.textContent = 'The summary has been cleared.'; retry.hidden = true; void refreshList();
        } else if (error.status === 400) {
          receipt = null; errorMessage(body, 'Reload this summary before updating its viewed status.');
          status.textContent = 'Viewed status was not updated.'; retry.textContent = 'Reload summary'; retry.hidden = false;
        } else {
          status.textContent = 'Summary loaded. Viewed status could not be saved.'; retry.textContent = 'Retry update'; retry.hidden = false;
        }
      }
    } finally { if (version === generation) marking = false; }
  }
  async function loadSummary(url) {
    summaryUrl = url;
    const version = ++generation;
    controller?.abort(); controller = new AbortController(); receipt = null; marking = false;
    retry.hidden = true; status.textContent = ''; body.setAttribute('aria-busy', 'true');
    const loading = document.createElement('p'); loading.className = 'new-po-loading'; loading.textContent = 'Loading purchase order…'; body.replaceChildren(loading);
    try {
      const data = await json(await fetch(sameOrigin(url), {headers: requestHeaders, credentials: 'same-origin', cache: 'no-store', signal: controller.signal, erpSkipLoading: true}));
      if (version !== generation || !isOpen() || leaving) return;
      const fragment = document.createElement('template'); fragment.innerHTML = data.html;
      if (!fragment.content.querySelector('[data-new-po-summary-content]')) throw new Error('The purchase order summary could not be loaded.');
      body.replaceChildren(fragment.content); window.ApexPagination?.refresh(body);
      receipt = {viewed_url: data.viewed_url, receipt_token: data.receipt_token};
      await new Promise(requestAnimationFrame);
      if (version !== generation || !isOpen() || leaving) return;
      if (viewed.has(notificationId)) status.textContent = 'Viewed · Removed from your new PO list';
      else await acknowledge(version);
    } catch (error) {
      if (error.name !== 'AbortError' && version === generation && isOpen() && !leaving) {
        receipt = null; errorMessage(body, error.message);
        status.textContent = 'No notification was marked viewed.';
      }
    } finally { if (version === generation) body.removeAttribute('aria-busy'); }
  }
  page.addEventListener('click', event => {
    const trigger = event.target.closest('[data-new-po-view]'); if (!trigger || leaving) return;
    event.preventDefault(); opener = trigger; notificationId = String(trigger.dataset.notificationId);
    modal.classList.add('open'); modal.setAttribute('aria-hidden', 'false'); window.apexModalSystem?.discover(modal);
    modal.querySelector('[data-new-po-close]')?.focus({preventScroll: true}); void loadSummary(trigger.dataset.summaryUrl);
  });
  body.addEventListener('click', event => {
    const link = event.target.closest('[data-new-po-lines-pagination] a[href]'); if (!link) return;
    event.preventDefault(); void loadSummary(link.href);
  });
  modal.querySelectorAll('[data-new-po-close]').forEach(button => button.addEventListener('click', () => close()));
  modal.addEventListener('click', event => { if (event.target === modal) close(); });
  retry.addEventListener('click', () => receipt ? acknowledge(generation) : loadSummary(summaryUrl));
  document.addEventListener('keydown', event => {
    if (!isOpen()) return;
    if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); close(); }
    if (event.key === 'Tab') {
      const controls = focusable(), first = controls[0], last = controls.at(-1);
      if (event.shiftKey && (document.activeElement === first || !modal.contains(document.activeElement))) { event.preventDefault(); last?.focus(); }
      else if (!event.shiftKey && (document.activeElement === last || !modal.contains(document.activeElement))) { event.preventDefault(); first?.focus(); }
    }
  });
  document.addEventListener('focusin', event => { if (isOpen() && !modal.contains(event.target)) focusable()[0]?.focus({preventScroll: true}); });
  window.addEventListener('pageshow', event => { if (event.persisted) { leaving = false; close({restore: false}); void refreshList(); } });
  window.addEventListener('focus', () => { if (!isOpen() && !document.hidden) void refreshList(); });
  window.setInterval(() => { if (!isOpen() && !document.hidden) void refreshList(); }, 45000);
  const clear = () => { leaving = true; listGeneration += 1; listController?.abort(); close({restore: false}); panel.replaceChildren(); viewed.clear(); };
  window.addEventListener('apex:workspace-transition-start', clear);
  window.addEventListener('apex:workspace-access-revoked', clear);
  window.addEventListener('apex:workspace-transition-return', () => { leaving = false; void refreshList(); });
})();

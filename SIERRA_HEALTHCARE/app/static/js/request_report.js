/* Read-only report navigation. Business data changes only through its source modules. */
(() => {
  'use strict';
  const root = document.getElementById('requestReport');
  if (!root) return;
  const results = document.getElementById('requestReportResults');
  const form = document.getElementById('requestReportFilters');
  const dialog = document.getElementById('requestReportDetailsDialog');
  const content = document.getElementById('requestReportDetailsContent');
  const detailError = document.getElementById('requestReportDetailError');
  let detailRequest = null, detailTicket = 0, opener = null;

  function identifyPager() {
    const pager = document.getElementById('requestReportPagination');
    pager?.querySelectorAll('.pagination-nav').forEach(node => {
      let key = node.dataset.pageBoundary;
      if (!key) {
        // Disabled controls use the same canonical visible word as links but
        // the shared pager does not add an aria-label to those spans.
        const word = (node.querySelector('.pagination-word')?.textContent || '').trim().toLowerCase();
        const label = (node.getAttribute('aria-label') || '').toLowerCase();
        if (word === 'prev' || label.includes('previous')) key = 'previous';
        else if (word === 'next' || label.includes('next')) key = 'next';
      }
      if (key) {
        node.id = 'rrPage-' + key;
        if (!node.hasAttribute('aria-label')) node.setAttribute('aria-label', key[0].toUpperCase() + key.slice(1) + ' page');
      }
    });
    pager?.querySelectorAll('[data-page-number]').forEach(node => { node.id = 'rrPage-' + node.dataset.pageNumber; });
    const size = pager?.querySelector('[data-list-size]');
    if (!size) return;
    size.id = 'requestReportPageSizeControl';
    const input = size.querySelector('input');
    if (input) input.id = 'requestReportPageSize';
    const toggle = size.querySelector('[data-list-size-toggle]');
    if (toggle) toggle.id = 'requestReportPageSizeToggle';
    const menu = size.querySelector('[data-list-size-menu]');
    if (menu) menu.id = 'requestReportPageSizeMenu';
    size.querySelectorAll('[data-list-size-option]').forEach(node => { node.id = 'requestReportPageSize-' + node.dataset.listSizeOption; });
  }

  function registerResults() {
    window.ApexResults?.register({
      active: () => root.isConnected,
      host: results,
      prepare(doc) {
        const fresh = doc.getElementById('requestReportResults');
        if (!fresh?.querySelector('#requestReportTable') || !fresh.querySelector('#requestReportSummary')) {
          throw Error('The Request Report response was incomplete. Your current results are unchanged.');
        }
        const currentScroll = document.getElementById('requestReportTableScroll');
        const left = currentScroll?.scrollLeft || 0;
        return () => {
          results.replaceChildren(...fresh.childNodes);
          const scroll = document.getElementById('requestReportTableScroll');
          if (scroll) scroll.scrollLeft = left;
          const freshOrder = doc.getElementById('requestReportOrder');
          if (freshOrder) {
            document.getElementById('requestReportOrder').value = freshOrder.value;
            document.getElementById('requestReportFilterOrder').value = freshOrder.value;
          }
          const freshSize = doc.getElementById('requestReportFilterPageSize');
          if (freshSize) document.getElementById('requestReportFilterPageSize').value = freshSize.value;
          const freshSummary = doc.getElementById('requestReportFilterToggle');
          if (freshSummary) document.getElementById('requestReportFilterToggle').replaceChildren(...freshSummary.childNodes);
          identifyPager();
        };
      }
    });
  }
  if (window.ApexResults) registerResults();
  else document.addEventListener('DOMContentLoaded', registerResults, {once: true});

  document.getElementById('requestReportClear').addEventListener('click', () => {
    window.ApexResults?.clear(form);
    form.requestSubmit();
  });

  document.getElementById('requestReportOrder').addEventListener('change', async event => {
    const control = event.currentTarget;
    const order = control.value === 'oldest' ? 'oldest' : 'newest';
    const url = new URL(location.href);
    url.searchParams.set('queue_order', order);
    url.searchParams.set('page', '1');
    document.getElementById('requestReportFilterOrder').value = order;
    control.disabled = true;
    try {
      await window.ApexResults?.refresh(url);
      const node = document.getElementById('apexQueueSortConfig');
      const config = node && JSON.parse(node.textContent);
      if (config?.save_url) {
        // This optional UI preference is the only write performed by the sorter.
        const response = await fetch(config.save_url, {method: 'POST', credentials: 'same-origin', cache: 'no-store',
          erpSkipLoading: true, headers: {'Content-Type': 'application/json', 'X-CSRFToken': document.querySelector('meta[name=csrf-token]')?.content || ''},
          body: JSON.stringify({endpoint: config.endpoint, order, version: config.version}), signal: AbortSignal.timeout(8000)});
        if (response.ok) {
          const saved = await response.json();
          config.version = saved.preference?.version ?? config.version;
          config.order = order;
          node.textContent = JSON.stringify(config);
        }
      }
    } catch (_) { /* The applied URL remains authoritative if preference storage is unavailable. */ }
    finally { control.disabled = false; }
  });

  root.addEventListener('apex:list-size', event => {
    if (event.detail.identity !== 'request_report.index') return;
    event.preventDefault();
    const url = new URL(location.href);
    url.searchParams.set('per_page', String(event.detail.per_page));
    url.searchParams.set('page', '1');
    document.getElementById('requestReportFilterPageSize').value = String(event.detail.per_page);
    void window.ApexResults?.refresh(url);
  });

  async function openDetails(button) {
    const url = new URL(button.dataset.requestDetail, location.href);
    if (url.origin !== location.origin || !url.pathname.startsWith(root.dataset.reportEndpoint)) return;
    detailRequest?.abort();
    detailRequest = new AbortController();
    const ownController = detailRequest;
    const ticket = ++detailTicket;
    opener?.setAttribute('aria-expanded', 'false');
    opener = button;
    opener.setAttribute('aria-expanded', 'true');
    detailError.hidden = true;
    content.replaceChildren();
    const loading = document.createElement('p');
    loading.className = 'rr-note';
    loading.replaceChildren(window.ApexModuleLoading?.localCard() || 'Loading request details…');
    content.append(loading);
    content.setAttribute('aria-busy', 'true');
    if (!dialog.open) dialog.showModal();
    const timeout = setTimeout(() => ownController.abort(), 45000);
    try {
      const response = await fetch(url, {credentials: 'same-origin', cache: 'no-store', redirect: 'error',
        signal: ownController.signal, erpSkipLoading: true, headers: {'Accept': 'text/html', 'X-Requested-With': 'XMLHttpRequest'}});
      if (!response.ok) throw Error(response.status === 403 ? 'Your permission to view this request has changed.' : `Request details could not load (HTTP ${response.status}).`);
      const fragment = new DOMParser().parseFromString(await response.text(), 'text/html');
      const detail = fragment.querySelector('.rr-detail');
      if (!detail || detail.dataset.rowKey !== button.dataset.rowKey) throw Error('The returned details did not match the selected request line.');
      if (ticket !== detailTicket) return;
      detail.querySelectorAll('script').forEach(script => script.remove());
      content.replaceChildren(detail);
      content.scrollTop = 0;
    } catch (error) {
      if (ticket !== detailTicket || !dialog.open) return;
      content.replaceChildren();
      detailError.textContent = error.name === 'AbortError' ? 'Request details took too long. Close this panel and try again.' : error.message;
      detailError.hidden = false;
    } finally {
      clearTimeout(timeout);
      if (ticket === detailTicket) content.setAttribute('aria-busy', 'false');
    }
  }
  document.addEventListener('click', event => {
    const button = event.target.closest('[data-request-detail]');
    if (!button || !(root.contains(button) || dialog.contains(button))) return;
    event.preventDefault();
    void openDetails(button);
  });
  document.getElementById('requestReportDetailsClose').addEventListener('click', () => dialog.close());
  dialog.addEventListener('close', () => {
    detailTicket++;
    detailRequest?.abort();
    opener?.setAttribute('aria-expanded', 'false');
    if (opener?.isConnected && !dialog.contains(opener)) opener.focus();
  });
  for (const name of ['pagehide', 'apex:workspace-transition-start', 'apex:workspace-access-revoked']) {
    window.addEventListener(name, () => { detailTicket++; detailRequest?.abort(); });
  }
  identifyPager();
})();

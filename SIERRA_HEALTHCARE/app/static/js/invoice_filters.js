/* Column filters are part of the original Invoice THEAD. Every request uses
 * the existing authorized Flask query, ten-row pagination and Excel export.
 * No browser-side row filtering or operational write is performed here. */
(() => {
  'use strict';
  const root = document.getElementById('invoiceWorkspace');
  const form = document.getElementById('invoiceFiltersForm');
  if (!root || !form || form.dataset.invoiceFiltersBound) return;
  form.dataset.invoiceFiltersBound = '1';
  for(const field of form.querySelectorAll('input[type="search"]')){
    window.ApexEnter.bind(field, () => form.requestSubmit());
  }
  const defaults = {status: 'ACTIVE', sort: 'created', dir: 'desc', qty_op: 'eq'};
  const error = document.getElementById('invoiceFilterError');
  let busy = false, requestNumber = 0, controller = null, pendingURL = null;
  const showError = (message,retry=null) => {
    if (!error) return;error.replaceChildren();error.hidden=!message;
    if(message){const text=document.createElement('span');text.textContent=message;error.append(text);}
    if(retry){const button=document.createElement('button');button.type='button';button.className='btn btn-secondary btn-small';button.textContent='Retry';button.addEventListener('click',retry);error.append(button);}
  };
  const fields = () => [...form.querySelectorAll('input[name],select[name]')];
  const formatDate = value => {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(value || '')) return '';
    const [year,month,day] = value.split('-').map(Number);
    return new Date(year,month-1,day,12).toLocaleDateString('en-GB', {day:'2-digit',month:'short',year:'numeric'});
  };
  const refreshRangeLabel = () => form.querySelectorAll('.apex-date-range').forEach(widget => {
    const from = widget.querySelector('[data-range-bound="from"]')?.value || '';
    const to = widget.querySelector('[data-range-bound="to"]')?.value || '';
    const display = widget.querySelector('[data-range-display]');
    if (display) display.textContent = from && to ? `${formatDate(from)} — ${formatDate(to)}` :
      from ? `From ${formatDate(from)}` : to ? `Until ${formatDate(to)}` : 'Any date';
  });
  const updateFields = () => {
    const params = new URL(location.href).searchParams;
    fields().forEach(field => { field.value = params.get(field.name) || defaults[field.name] || ''; });
    refreshRangeLabel();
  };
  const scopeText = () => {
    const status = (new URL(location.href).searchParams.get('status') || 'ACTIVE').toUpperCase();
    const label = document.getElementById('invoiceScopeLabel');
    if (label) label.textContent = status === 'ALL' ? 'All invoice statuses' :
      status === 'CANCELLED' ? 'Cancelled invoices' : 'Active invoices';
  };
  const sizeTable = () => {
    const wrap = document.getElementById('invoiceTableScroll');
    const pager = root.querySelector('.pagination-row');
    if (wrap && !document.body.classList.contains('invoice-fullscreen-mode'))
      wrap.style.maxHeight = `${Math.max(220, innerHeight - wrap.getBoundingClientRect().top - (pager?.offsetHeight || 50) - 22)}px`;
    window.ApexTableViewport?.refresh();
  };
  const setBusy = value => {
    busy = value;
    root.setAttribute('aria-busy', String(value));
    form.querySelectorAll('button[type="submit"]').forEach(el => { el.disabled = value; });
    document.getElementById('invoiceListResults')?.setAttribute('aria-busy', String(value));
  };
  const updateExportURL = () => {
    const link = root.querySelector('[data-excel-export-choice]');
    if (!link) return;
    const url = new URL(link.href, location.origin);
    url.search = location.search; url.searchParams.delete('page');
    link.href = url.toString();
  };
  async function refreshResults(url, {historyMode = 'push', syncFields = false} = {}) {
    const ownRequest = ++requestNumber;
    pendingURL = url.href;
    const actor=document.body.dataset.workspaceUserId||'',workspace=document.body.dataset.workspace||'healthcare';
    controller?.abort(); controller = new AbortController();
    const loading=window.ApexModuleLoading?.begin({host:document.getElementById('invoiceListResults'),key:'invoice-results',updating:true,label:'Invoice',retry:()=>refreshResults(url)});
    setBusy(true); showError('');
    try {
      const response = await fetch(url, {credentials:'same-origin', cache:'no-store',
        headers:{'X-Invoice-Fragment':'results','X-Requested-With':'XMLHttpRequest',Accept:'text/html'},
        signal:controller.signal,erpSkipLoading:true,redirect:'error'});
      if (!response.ok) throw new Error(`Invoice filters could not be applied (HTTP ${response.status}).`);
      const result = new DOMParser().parseFromString(await response.text(), 'text/html');
      const next = result.getElementById('invoiceListResults');
      const current = document.getElementById('invoiceListResults');
      if (!next || !current) throw new Error('The Invoice session or response changed. Reload the page before continuing.');
      if (ownRequest !== requestNumber) return false;
      if ((document.body.dataset.workspaceUserId||'')!==actor || (document.body.dataset.workspace||'healthcare')!==workspace) throw new Error('The authenticated workspace changed. No invoice results were replaced.');
      const scrollLeft = document.getElementById('invoiceTableScroll')?.scrollLeft || 0;
      // Preserve unsent compact filters during pagination just as Full View does.
      for (const selector of ['[data-invoice-compact-filters]', '#invoiceCompactFilters']) {
        const before=current.querySelector(selector), after=next.querySelector(selector);
        if(before && after) after.replaceWith(before);
      }
      const currentFilters = current.querySelector('.invoice-column-filter-row');
      const nextFilters = next.querySelector('.invoice-column-filter-row');
      const active = document.activeElement;
      const restoreFocus = currentFilters?.contains(active);
      // Keep the actual controls, their unsaved values and existing calendar
      // bindings. This also retains the bounded PO Type options across the
      // existing data-only fragment response without another master-data query.
      if (currentFilters && nextFilters) nextFilters.replaceWith(currentFilters);
      current.replaceWith(next);
      if (historyMode === 'push') history.pushState(null, '', url);
      else if (historyMode === 'replace') history.replaceState(null, '', url);
      if (syncFields) updateFields();
      const params = new URL(location.href).searchParams;
      for (const key of ['sort','dir']) {
        const field = form.querySelector(`input[name="${key}"]`);
        if (field) field.value = params.get(key) || defaults[key];
      }
      updateExportURL(); window.ApexAppliedReports?.commit(url); scopeText(); showError(next.dataset.invoiceFilterError || '');
      document.dispatchEvent(new CustomEvent('apex:invoice-results-updated'));
      requestAnimationFrame(() => {
        if(ownRequest!==requestNumber)return;
        const scroll = document.getElementById('invoiceTableScroll');
        if (scroll) scroll.scrollLeft = scrollLeft;
        if (restoreFocus && active.isConnected) active.focus({preventScroll:true});
        sizeTable();
      });
      return true;
    } catch (exception) {
      if (ownRequest === requestNumber && exception.name !== 'AbortError') showError(exception.message || 'Unable to refresh invoices. Your applied filters were not changed.',()=>refreshResults(url));
      return false;
    } finally {
      loading?.done();if (ownRequest === requestNumber) { controller = null; pendingURL = null; setBusy(false); }
    }
  }
  form.addEventListener('submit', async event => {
    event.preventDefault();
    if (!form.reportValidity() || window.apexDateRanges?.validate(form) === false) return;
    const url = new URL(form.action || location.pathname, location.origin);
    for (const [key,value] of new FormData(form)) {
      const clean = String(value).trim();
      if (clean && clean !== (defaults[key] || '')) url.searchParams.set(key, clean);
    }
    if (!url.searchParams.has('invoice_qty')) url.searchParams.delete('qty_op');
    if (pendingURL !== url.href) await refreshResults(url);
  });
  root.addEventListener('click', async event => {
    const more=event.target.closest('[data-invoice-more-filters]');
    if(more){const panel=document.getElementById('invoiceCompactFilters');if(panel){panel.hidden=!panel.hidden;more.setAttribute('aria-expanded',String(!panel.hidden));}return;}
    const link = event.target.closest('a[href]');
    if (!link || event.defaultPrevented || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey || event.button !== 0) return;
    if (link.id === 'invoiceFiltersClear') {
      event.preventDefault(); if (busy) return;
      window.ApexResults?.clear(form);showError('Filters cleared locally. Press Enter to update results.');
    } else if (link.matches('[data-invoice-sort],#invoiceListResults .pagination-row a[href]')) {
      event.preventDefault(); if (!busy) await refreshResults(new URL(link.href, location.origin));
    }
  });
  window.addEventListener('popstate', async () => {
    await refreshResults(new URL(location.href), {historyMode:'none',syncFields:true});
  });
  window.addEventListener('resize', () => requestAnimationFrame(sizeTable));
  document.addEventListener('apex:invoice-draft-restored', refreshRangeLabel);
  scopeText(); updateExportURL(); requestAnimationFrame(sizeTable);
})();

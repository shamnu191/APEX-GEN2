/* Shared committed Sales lookup. Existing select IDs/payloads remain canonical.
 * No user directory preload, per-keystroke requests, account creation or writes.
 */
(() => {
  'use strict';
  let serial = 0;
  const pickers = new Map();
  const button = (text, cls = 'btn btn-secondary btn-small') => {
    const el = document.createElement('button'); el.type = 'button'; el.className = cls; el.textContent = text; return el;
  };
  const putOption = (select, id, name, supervisorId) => {
    let option = Array.from(select.options).find(o => o.value === String(id));
    if (!option) { option = new Option(name, String(id)); select.add(option); }
    option.textContent = name;
    if (supervisorId != null) option.dataset.supervisorId = String(supervisorId);
    // Keep the blank and only current identity; stale browse pages never become
    // an unbounded native dropdown. Historical IDs are preserved until changed.
    Array.from(select.options).forEach(o => { if (o.value && o !== option) o.remove(); });
    select.value = String(id); return option;
  };
  document.querySelectorAll('select[data-sales-assignment]').forEach(select => {
    if (select.dataset.salesPickerReady) return;
    select.dataset.salesPickerReady = '1';
    const kind = select.dataset.salesAssignment;
    const label = kind === 'supervisor' ? 'Supervisor' : 'MedRep';
    const host = document.createElement('div'); host.className = 'sales-assignment-tools';
    const toggle = button(`Find ${label}`); toggle.setAttribute('aria-expanded', 'false');
    const panel = document.createElement('div'); panel.className = 'sales-assignment-panel'; panel.hidden = true;
    panel.id = `sales-assignment-panel-${++serial}`; toggle.setAttribute('aria-controls', panel.id);
    const searchRow = document.createElement('div'); searchRow.className = 'sales-assignment-search';
    const search = document.createElement('input'); search.type = 'search'; search.autocomplete = 'off'; search.maxLength = 200;
    search.placeholder = 'Name, username or email'; search.setAttribute('aria-label', `Search ${label}`);
    const find = button('Search'); searchRow.append(search, find);
    const status = document.createElement('small'); status.setAttribute('role', 'status'); status.setAttribute('aria-live', 'polite');
    const results = document.createElement('div'); results.className = 'sales-assignment-results';
    const pager = document.createElement('div'); pager.className = 'sales-assignment-pager';
    const previous = button('Previous'), next = button('Next'), close = button('Close', 'btn btn-ghost btn-small');
    const pageText = document.createElement('span'); pager.append(previous, pageText, next);
    panel.append(searchRow, status, results, pager, close); host.append(toggle, panel); select.after(host);
    let page = 1, pages = 1, total = 0, committed = '', requestId = 0, controller = null, busy = false, hasMore = false;
    const peer = () => document.querySelector(select.dataset.salesPeer);
    const syncButtons = () => {
      toggle.disabled = select.disabled; find.disabled = select.disabled || busy;
      search.disabled = select.disabled; previous.disabled = select.disabled || busy || page <= 1;
      next.disabled = select.disabled || busy || !hasMore;
      window.ApexPagination.enhance(pager,{page,pages,total,recordLabel:'accounts',disabled:select.disabled||busy,onPageChange:load});
    };
    const hide = (focus = false) => {
      controller?.abort(); requestId += 1; busy = false;
      panel.hidden = true; toggle.setAttribute('aria-expanded', 'false'); syncButtons();
      if (focus && !toggle.disabled) toggle.focus();
    };
    const load = async requestedPage => {
      if (select.disabled) return;
      controller?.abort(); controller = new AbortController(); const ownId = ++requestId;
      const parentAtSearch = kind === 'medrep' ? (peer()?.value || '') : '';
      busy = true; status.replaceChildren(window.ApexModuleLoading?.localCard('Sales Accounts', true) || 'Searching…'); results.replaceChildren(); syncButtons();
      try {
        const url = new URL(select.dataset.salesSearchUrl, location.origin);
        url.searchParams.set('field', kind); url.searchParams.set('q', committed); url.searchParams.set('page', String(requestedPage));
        if (parentAtSearch) url.searchParams.set('supervisor_user_id', parentAtSearch);
        const response = await fetch(url, {credentials:'same-origin', cache:'no-store', headers:{Accept:'application/json'}, signal:controller.signal});
        const data = await response.json();
        if (ownId !== requestId || select.disabled || (kind === 'medrep' && (peer()?.value || '') !== parentAtSearch)) return;
        if (!response.ok || !data.ok) throw new Error(data.error || 'Unable to search Sales accounts.');
        page = Number(data.page||1); pages = Number(data.pages||1); total=Number(data.total||0); hasMore = Boolean(data.has_more); pageText.textContent = `Page ${page}`;
        const rows = Array.isArray(data.results) ? data.results.slice(0, 10) : [];
        status.textContent = rows.length ? `${rows.length} matching account${rows.length === 1 ? '' : 's'}` : 'No eligible active Sales accounts found.';
        rows.forEach(row => {
          const item = button('', 'sales-assignment-result');
          item.dataset.userId = String(row.user_id); const name = document.createElement('strong'); name.textContent = row.display_name;
          const role = document.createElement('small'); role.textContent = row.role_label;
          item.append(name, role);
          item.addEventListener('click', () => {
            if (select.disabled) return;
            const parent = peer();
            if (kind === 'medrep' && parent && row.assignment_supervisor_user_id) {
              putOption(parent, row.assignment_supervisor_user_id, row.assignment_supervisor_name || row.display_name);
            }
            putOption(select, row.user_id, `${row.display_name} — ${row.role_label}`, row.assignment_supervisor_user_id);
            select.dispatchEvent(new Event('change', {bubbles:true}));
            select.dispatchEvent(new Event('input', {bubbles:true}));
            hide(); select.focus();
          });
          results.append(item);
        });
      } catch (error) {
        if (ownId === requestId && error.name !== 'AbortError') {
          status.textContent = 'Sales lookup failed. Please search again.'; hasMore = false;
        }
      } finally {
        if (ownId === requestId) { busy = false; syncButtons(); }
      }
    };
    toggle.addEventListener('click', () => {
      if (!panel.hidden) { hide(); return; }
      pickers.forEach(p => p.hide()); panel.hidden = false; toggle.setAttribute('aria-expanded','true');
      committed = ''; search.value = ''; page = 1; hasMore = false; pages = 1; total = 0;
      results.replaceChildren();pageText.textContent='';
      status.textContent='Press Enter to search';syncButtons();search.focus();
    });
    const commit = () => { committed = search.value.trim(); load(1); };
    find.addEventListener('click', commit);
    search.addEventListener('keydown', event => {
      if (event.key === 'Enter') { event.preventDefault(); event.stopPropagation(); commit(); }
    });
    panel.addEventListener('keydown', event => {
      if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); hide(true); }
    });
    previous.addEventListener('click', () => load(page - 1)); next.addEventListener('click', () => load(page + 1));
    close.addEventListener('click', () => hide(true));
    select.addEventListener('change', () => { hide(); const other = pickers.get(peer()); other?.hide(); });
    new MutationObserver(() => { if (select.disabled) hide(); syncButtons(); }).observe(select, {attributes:true, attributeFilter:['disabled']});
    pickers.set(select, {hide}); syncButtons();
  });
})();

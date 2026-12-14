/* Shared, bounded Life warehouse/location lookup for an actual Quality release. */
(() => {
  'use strict';
  function mount(host, options = {}) {
    if (!host) return null;
    host._qualityDestination?.destroy();
    const prefix = host.id || 'quality-release-destination';
    const urls = {warehouse: options.warehousesUrl || host.dataset.warehousesUrl,
      location: options.locationsUrl || host.dataset.locationsUrl};
    const state = {warehouse: {page: 1, pages: 1}, location: {page: 1, pages: 1}};
    let disposed = false;
    host.replaceChildren();
    host.classList.add('quality-destination');
    const error = document.createElement('p');
    error.id = prefix + '-error'; error.className = 'error'; error.setAttribute('role', 'alert');
    const control = {};
    for (const kind of ['warehouse', 'location']) {
      const box = document.createElement('div'); box.className = 'quality-destination-field';
      const label = document.createElement('label');
      label.htmlFor = prefix + '-' + kind;
      label.textContent = kind === 'warehouse' ? 'Life warehouse' : 'Storage location';
      const search = document.createElement('input'); search.type = 'search'; search.maxLength = 90;
      search.id = prefix + '-' + kind + '-search'; search.placeholder = 'Search ' + kind;
      search.setAttribute('aria-label', search.placeholder);
      const select = document.createElement('select'); select.id = prefix + '-' + kind;
      select.name = kind === 'warehouse' ? 'warehouse_id' : 'location_id';
      select.add(new Option('Select ' + kind, ''));
      const pager = document.createElement('span'); pager.className = 'quality-destination-pager';
      const prev = document.createElement('button'), next = document.createElement('button'), status = document.createElement('small');
      prev.type = next.type = 'button'; prev.textContent = '‹'; next.textContent = '›';
      prev.id = prefix + '-' + kind + '-prev'; next.id = prefix + '-' + kind + '-next';
      prev.setAttribute('aria-label', 'Previous ' + kind + ' options');
      next.setAttribute('aria-label', 'Next ' + kind + ' options');
      prev.disabled = next.disabled = true;
      pager.append(prev, status, next); box.append(label, search, select, pager); host.append(box);
      control[kind] = {search, select, prev, next, status};
      search.addEventListener('keydown', event => {
        if (event.key === 'Enter') {event.preventDefault(); event.stopPropagation(); load(kind, 1);}
      });
      search.addEventListener('search', () => load(kind, 1));
      prev.addEventListener('click', () => load(kind, state[kind].page - 1));
      next.addEventListener('click', () => load(kind, state[kind].page + 1));
    }
    host.append(error);
    control.location.search.disabled = control.location.select.disabled = true;
    function clearLocation() {
      state.location.abort?.abort(); state.location.serial = (state.location.serial || 0) + 1;
      control.location.select.replaceChildren(new Option('Select location', ''));
      control.location.prev.disabled = control.location.next.disabled = true;
      control.location.search.disabled = control.location.select.disabled = !control.warehouse.select.value;
      control.location.status.textContent = ''; control.location.search.value = '';
    }
    control.warehouse.select.addEventListener('change', () => {clearLocation(); if (control.warehouse.select.value) load('location', 1);});
    async function load(kind, page) {
      if (disposed || !urls[kind] || (kind === 'location' && !control.warehouse.select.value)) return;
      const current = state[kind], fields = control[kind];
      current.abort?.abort(); current.abort = new AbortController();
      const serial = current.serial = (current.serial || 0) + 1;
      const warehouse = control.warehouse.select.value;
      const url = new URL(urls[kind], location.href);
      url.searchParams.set('q', fields.search.value.trim()); url.searchParams.set('page', String(Math.max(1, page)));
      url.searchParams.set('size', '10');
      if (kind === 'location') url.searchParams.set('warehouse_id', warehouse);
      fields.select.disabled = true; fields.prev.disabled = fields.next.disabled = true;
      fields.status.textContent = 'Loading…'; error.textContent = '';
      try {
        const response = await fetch(url, {credentials: 'same-origin', headers: {Accept: 'application/json'}, signal: current.abort.signal});
        const data = await response.json();
        if (!response.ok || response.redirected || !Array.isArray(data.results)) throw Error(data.message || data.error || 'Unable to load ' + kind + ' options. Search again.');
        if (disposed || serial !== current.serial || (kind === 'location' && warehouse !== control.warehouse.select.value)) return;
        // Keep a selected warehouse valid until the user deliberately changes it.
        const selected = fields.select.selectedOptions[0], selectedId = fields.select.value;
        fields.select.replaceChildren(new Option('Select ' + kind, ''));
        if (selectedId && !data.results.some(row => String(row.id) === selectedId)) fields.select.add(new Option(selected.textContent, selectedId));
        for (const row of data.results) {
          if (kind === 'location' && String(row.warehouse_id) !== warehouse) continue;
          fields.select.add(new Option([row.code || row.ref, row.name].filter(Boolean).join(' · '), String(row.id)));
        }
        fields.select.value = selectedId;
        current.page = data.pagination?.page || 1; current.pages = data.pagination?.pages || 1;
        fields.status.textContent = data.results.length ? 'Page ' + current.page + ' of ' + current.pages : 'No matches';
        fields.prev.disabled = current.page <= 1; fields.next.disabled = current.page >= current.pages;
      } catch (err) {
        if (err.name !== 'AbortError' && serial === current.serial && !disposed) {error.textContent = err.message; fields.status.textContent = '';}
      } finally {
        if (!disposed && serial === current.serial) fields.select.disabled = kind === 'location' && !control.warehouse.select.value;
      }
    }
    const api = {value: () => ({warehouse_id: control.warehouse.select.value, location_id: control.location.select.value}),
      destroy: () => {disposed = true; for (const current of Object.values(state)) current.abort?.abort();}};
    host._qualityDestination = api; load('warehouse', 1); return api;
  }
  window.ApexQualityDestination = {mount};
  document.addEventListener('DOMContentLoaded', () => {
    for (const host of document.querySelectorAll('[data-quality-destination]')) mount(host);
  });
})();

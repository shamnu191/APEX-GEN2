/* Existing canonical Location IDs only. No Location/stock mutations.
 * Explicit Find/Enter, ten-row server pages. Receipt destination labels may use
 * the opt-in approved lookup cache; inventory/occupancy lookups remain live.
 */
(() => {
  'use strict';
  const mounted = new Set();
  document.addEventListener('pointerdown', event => {
    for (const picker of mounted) {
      if (!picker.input.isConnected) {picker.destroy(); continue;}
      if (!picker.results.contains(event.target) && event.target !== picker.input && event.target !== picker.button) picker.invalidate();
    }
  });
  const message = (box, text) => {
    box.replaceChildren(); const node = document.createElement('div');
    node.className = 'lookup-empty'; node.setAttribute('role', 'status');
    node.textContent = text; box.append(node); box.hidden = false;
  };
  function pages(box, data, onPage) {
    const page = Number(data.page || 1), total = Number(data.pages || 1);
    if (total <= 1) return;
    const bar = document.createElement('div'); bar.className = 'location-lookup-pager';
    bar.style.cssText = 'display:flex;gap:6px;align-items:center;padding:5px;';
    bar.setAttribute('aria-label', 'Location result pages');
    const button = (text, target, disabled) => {
      const b = document.createElement('button'); b.type = 'button';
      b.className = 'btn btn-ghost'; b.textContent = text; b.disabled = disabled;
      b.addEventListener('mousedown', e => e.preventDefault());
      b.addEventListener('click', () => onPage(target)); return b;
    };
    const status = document.createElement('span'); status.textContent = `${page} / ${total} · ${data.total} Locations`;
    bar.append(button('Previous', page - 1, page <= 1), status, button('Next', page + 1, page >= total)); box.append(bar);
  }
  function render(box, data, select, onPage) {
    box.replaceChildren();
    const refreshing = data.cache?.state === 'refreshing';
    if (refreshing) {const status=document.createElement('div');status.className='lookup-empty';status.setAttribute('role','status');status.textContent='Refreshing saved lookup…';box.append(status);}
    const rows = Array.isArray(data.results) ? data.results : [];
    if (!rows.length) { message(box, data.message || 'No eligible Locations match.'); return; }
    rows.forEach(entry => {
      const b = document.createElement('button'); b.type = 'button'; b.className = 'lookup-option';
      b.disabled = refreshing;
      b.dataset.locationId = String(entry.id); const label = document.createElement('strong');
      label.textContent = entry.label || entry.location_ref || ''; b.append(label);
      if (entry.location_kind === 'AISLE') {
        const note = document.createElement('small'); note.textContent = 'Storage aisle'; b.append(note);
      }
      b.addEventListener('mousedown', e => e.preventDefault());
      b.addEventListener('click', () => select(entry)); box.append(b);
    });
    if (!refreshing) pages(box, data, onPage); box.hidden = false;
  }
  function attach({input, hidden, results, endpoint, warehouseId, warehouseElement,
                   extraParams = () => ({}), findButton, enabled = () => true,
                   onSelected = () => {}}) {
    if (!input || !hidden || !results) throw Error('Location picker fields are required.');
    let serial = 0, controller = null, label = input.value || '', disposed = false;
    const hide = () => {results.hidden = true; results.replaceChildren();};
    const invalidate = () => {serial++; controller?.abort(); controller = null; hide();
      if (findButton) {findButton.disabled = false; findButton.removeAttribute('aria-busy');}};
    const select = entry => {
      invalidate(); hidden.value = String(entry.id); input.value = entry.label || ''; label = input.value;
      onSelected(entry); input.dispatchEvent(new CustomEvent('lookup-selected', {detail: entry}));
    };
    if (!findButton) {
      findButton = document.createElement('button'); findButton.type = 'button';
      findButton.className = 'btn btn-secondary location-picker-find'; findButton.textContent = 'Find';
      findButton.setAttribute('aria-label', 'Find or browse Locations'); input.insertAdjacentElement('afterend', findButton);
    }
    findButton.hidden = input.readOnly || !enabled();
    input.placeholder = 'Location name or code — Find / Enter';
    async function load(page = 1) {
      if (disposed || input.readOnly || !enabled()) return invalidate();
      invalidate(); const token = serial, warehouse = String(warehouseId() || ''), query = input.value.trim();
      const extras = extraParams(); const fingerprint = JSON.stringify(extras);
      if (!warehouse) return message(results, 'Select a Warehouse before choosing Locations.');
      const base = typeof endpoint === 'function' ? endpoint() : endpoint;
      if (!base) return message(results, 'Location lookup is unavailable.');
      controller = new AbortController(); const currentController = controller;
      findButton.disabled = true; findButton.setAttribute('aria-busy', 'true');
      message(results, 'Loading Locations…');
      try {
        const url = new URL(base, window.location.href);
        Object.entries({q: query, warehouse_id: warehouse, page: String(page), ...extras}).forEach(([key,value]) => url.searchParams.set(key,String(value)));
        const live = async () => {
          const response = await fetch(url.href, {credentials:'same-origin', cache:'no-store',
            headers:{Accept:'application/json'}, signal:currentController.signal});
          const value = await response.json();
          if (!response.ok || value.ok === false) throw Error(value.message || 'Location search failed.');
          return value;
        };
        const eligible = url.pathname.endsWith('/warehouse-receipts/lookup/locations') && !Object.keys(extras).length;
        const data = eligible && window.ApexBrowserCache
          ? await window.ApexBrowserCache.lookup('receipt_locations',{q:query,warehouse_id:warehouse,page:String(page)},
            {signal:currentController.signal,fallback:live,onCached:saved=>{
              if (token===serial && input.isConnected && !disposed && query===input.value.trim() && warehouse===String(warehouseId()||'')) render(results,saved,select,load);
            }}) : await live();
        // Never render a stale page from another query, Warehouse or stock filter.
        if (token !== serial || !input.isConnected || disposed || query !== input.value.trim() ||
            warehouse !== String(warehouseId() || '') || fingerprint !== JSON.stringify(extraParams())) return;
        if (data.ok === false) throw Error(data.message || 'Location search failed.');
        if (data.warehouse_id != null && String(data.warehouse_id) !== warehouse) throw Error('Location response belongs to another Warehouse. Search again.');
        render(results, data, select, load);
      } catch (error) {
        if (token === serial && error.name !== 'AbortError') message(results, error.message || 'Unable to load Locations.');
      } finally {
        if (token === serial) {controller = null; findButton.disabled = false; findButton.removeAttribute('aria-busy');}
      }
    }
    input.addEventListener('input', () => {invalidate(); hidden.value = ''; label = ''; onSelected(null);});
    input.addEventListener('keydown', event => {
      if (event.key === 'Enter') {event.preventDefault(); load(1);}
      if (event.key === 'Escape') invalidate();
    });
    findButton.addEventListener('click', () => load(1));
    const reset = () => {invalidate(); hidden.value = ''; input.value = ''; label = ''; onSelected(null);};
    warehouseElement?.addEventListener('change', reset);
    // Dismiss only after a click outside. Blur must not swallow mouse/touch selection.
    const outside = e => {if (!results.contains(e.relatedTarget) && e.relatedTarget !== findButton) invalidate();};
    input.addEventListener('blur', outside);
    const registration = {input, results, button:findButton, invalidate, load, destroy:() => api.destroy()};
    const setSelected = entry => {
      invalidate(); hidden.value = entry?.id == null ? '' : String(entry.id);
      input.value = entry?.label || ''; label = input.value;
    };
    const api = {hide:invalidate, invalidate, reset, load, setSelected,
      destroy(){disposed = true; invalidate();input.removeEventListener('blur', outside);
                warehouseElement?.removeEventListener('change', reset);mounted.delete(registration);}};
    mounted.add(registration);
    return api;
  }
  const refreshPickers = new Set();
  window.addEventListener('apex:lookup-cache-revalidating',()=>{
    for(const picker of mounted) if(!picker.results.hidden && picker.input.isConnected){refreshPickers.add(picker);picker.invalidate();}
  });
  window.addEventListener('apex:lookup-cache-refresh',()=>{for(const picker of refreshPickers)if(picker.input.isConnected)void picker.load();refreshPickers.clear();});
  window.addEventListener('apex:lookup-cache-invalidated',()=>{refreshPickers.clear();for(const picker of mounted)picker.invalidate();});
  window.ApexLocationPicker = Object.freeze({attach, render, pages});
})();

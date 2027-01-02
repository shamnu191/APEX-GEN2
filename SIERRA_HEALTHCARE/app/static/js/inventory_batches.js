/* Batch totals are server grouped. Location pages never determine a batch total. */
(() => {
  'use strict';
  const esc = value => String(value ?? '').replace(/[&<>"']/g, ch => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]));
  const qty = value => value == null ? '—' : String(value).replace(/^(-?\d+)/, whole => BigInt(whole).toLocaleString());
  const safe = value => {const url = new URL(value, location.href); if(url.origin !== location.origin) throw Error('Invalid stock view.'); return url;};
  const definitions = /* apex-table-definitions */ [{"key":"inventory.summary_preview_positions","module":"Inventory","label":"Stock by batch","permissions":["inventory"],"workspaces":["healthcare"],"columns":[{"key":"batch","label":"Batch","default_width":140},{"key":"mfg","label":"MFG","field":"mfg_date","default_width":105},{"key":"exp","label":"EXP","field":"exp_date","default_width":105},{"key":"on_hand_qty","label":"On Hand","format":"number","default_alignment":"right","min_width":72},{"key":"booked_qty","label":"Booked","format":"number","permissions":["operations_order_tracking"]},{"key":"held_stock","label":"Held Stock","format":"number"},{"key":"available_qty","label":"Available","format":"number"},{"key":"location_count","label":"Locations","format":"number"},{"key":"action","label":"Action","required":true,"fixed":true,"default_width":145}],"render_context":{"kind":"right-panel","label":"Record preview","host":"aurora","record_kind":"summary","renderer":"record-table","blueprint":"inventory","endpoint":"inventory.inventory_summary","template":"inventory/summary.html","scripts":["js/aurora_records.js"]},"submodule_id":"inventory.summary","submodule":"Inventory Summary"},{"key":"inventory.summary_positions","module":"Inventory","label":"Stock by batch","permissions":["inventory"],"workspaces":["healthcare"],"columns":[{"key":"batch","label":"Batch","default_width":140},{"key":"mfg","label":"MFG","field":"mfg_date","default_width":105},{"key":"exp","label":"EXP","field":"exp_date","default_width":105},{"key":"on_hand_qty","label":"On Hand","format":"number","default_alignment":"right","min_width":72},{"key":"booked_qty","label":"Booked","format":"number","permissions":["operations_order_tracking"]},{"key":"held_stock","label":"Held Stock","format":"number"},{"key":"available_qty","label":"Available","format":"number"},{"key":"location_count","label":"Locations","format":"number"},{"key":"action","label":"Action","required":true,"fixed":true,"default_width":145}],"render_context":{"kind":"right-panel","label":"Record preview","host":"aurora","record_kind":"summary","renderer":"record-table","blueprint":"inventory","endpoint":"inventory.inventory_summary","template":"inventory/summary.html","scripts":["js/aurora_records.js"]},"submodule_id":"inventory.summary","submodule":"Inventory Summary"},{"key":"inventory.summary_locations","module":"Inventory","label":"Batch locations","permissions":["inventory"],"workspaces":["healthcare"],"columns":[{"key":"warehouse","label":"Warehouse","default_visible":false,"retired":true},{"key":"location","label":"Location","default_width":200,"wrap_allowed":true},{"key":"on_hand_qty","label":"On Hand","format":"number"},{"key":"booked_qty","label":"Booked","format":"number","permissions":["operations_order_tracking"]},{"key":"held_stock","label":"Held Stock","format":"number"},{"key":"available_qty","label":"Available","format":"number"},{"key":"trace","label":"Stock Record","default_width":220,"wrap_allowed":true,"default_visible":false,"retired":true}],"render_context":{"kind":"right-panel","label":"Record preview","host":"aurora","record_kind":"summary","renderer":"record-table","blueprint":"inventory","endpoint":"inventory.inventory_summary","template":"inventory/summary.html","scripts":["js/aurora_records.js"]},"submodule_id":"inventory.summary","submodule":"Inventory Summary"}];
  const schemas = new Map(definitions.map(value => [value.key, value]));
  const contexts = new WeakMap();
  function render(data, itemId, key, locations=false) {
    const schema = schemas.get(key), id = `${itemId}-${data.batch_id || 'batches'}`;
    const columns = schema.columns.filter(column => !column.retired && (!column.permissions || data.metrics?.visible));
    const headers = columns.map(column => `<th data-layout-column="${esc(column.key)}"${column.format==='number'?' class="ar-number"':''}>${esc(column.label)}</th>`).join('');
    const rows = (data.rows || []).map(row => {
      const identity = String(row.id), rowId = `inventory-${locations?'position':'batch'}-${itemId}-${identity}`;
      const cells = columns.map(column => {
        let value = column.key === 'on_hand_qty' ? row.qty : row[column.field || column.key];
        if(column.key === 'action') return `<td data-layout-column="action"><button type="button" class="btn btn-row-action" id="${rowId}-expand" data-batch-expand="${esc(identity)}" data-batch-url="${esc(row.locations_url)}" data-batch-anchor="${esc(row.receipt_id)}" aria-expanded="false" aria-controls="${rowId}-locations">Expand Locations</button></td>`;
        if(column.key === 'batch') value = [row.batch, row.source_code, row.stock_uom, row.reference, row.raw_status].filter(Boolean).join(' · ');
        if(column.key === 'trace') value = row.raw_lot_id ? `Raw lot #${row.raw_lot_id} · ${row.raw_status || ''}` : `Receipt #${row.receipt_id} · Position #${row.id}`;
        return `<td data-layout-column="${esc(column.key)}"${column.format==='number'?' class="ar-number"':''}>${esc(column.format==='number'?qty(value):value || '—')}</td>`;
      }).join('');
      return `<tr id="${rowId}" data-record-id="${esc(identity)}">${cells}</tr>` + (!locations ? `<tr id="${rowId}-locations" data-batch-detail="${esc(identity)}" hidden><td colspan="${columns.length}"><div data-location-host></div></td></tr>` : '');
    }).join('');
    const warning = !locations && data.other_stock_units ? '<p class="ar-note">Same-name stock in other units is excluded.</p>' : '';
    const notes = !locations && data.workspace !== 'life' ? (data.summary_rows || []).map(row => `<p class="ar-note">${esc(row.label)} · Booked ${qty(row.booked_qty)} · Sales PO On Hold ${qty(row.on_hold_qty)}</p>`).join('') : '';
    const page = Number(data.page || 1), pages = Number(data.pages || 1);
    return `<section class="inventory-batch-browser" data-stock-page="${esc(id)}"><div class="ar-table-wrap"><table class="ar-table erp-table" data-layout-key="${esc(key)}" data-layout-module="Inventory" data-layout-label="${esc(schema.label)}"><thead><tr>${headers}</tr></thead><tbody>${rows || `<tr><td colspan="${columns.length}">No matching stock in this view.</td></tr>`}</tbody></table></div>${warning}${notes}<div class="inventory-batch-pagination" id="inventory-page-${esc(id)}"><span>${qty(data.total || 0)} ${locations?'positions':'batches'} · Page ${page} of ${pages}</span><button type="button" class="btn btn-ghost" data-stock-page-url="${esc(data.previous_url || '')}" ${!data.previous_url?'disabled':''}>Previous</button><button type="button" class="btn btn-ghost" data-stock-page-url="${esc(data.next_url || '')}" ${!data.next_url?'disabled':''}>Next</button><label for="inventory-size-${esc(id)}">Rows <input id="inventory-size-${esc(id)}" type="number" min="1" max="100" value="${Number(data.per_page || 10)}" data-stock-page-size aria-label="Rows per page; press Enter" title="Press Enter to apply"></label></div><p class="ar-note" data-stock-error role="status"></p></section>`;
  }
  function mount(host, options) {
    contexts.get(host)?.destroy();
    let currentURL = safe(options.url), requestController, generation = 0, loaded = false, dead = false;
    const children = new Set();
    const active = () => !dead && host.isConnected && !options.signal?.aborted && (!options.current || options.current());
    const cancel = () => {generation++; requestController?.abort(); for(const child of children) child.destroy(); children.clear();};
    async function load(address=currentURL) {
      if(!active()) return;
      cancel(); const turn = generation; requestController = new AbortController();
      const controller = requestController, timer = setTimeout(() => controller.abort('timeout'), 30000);
      host.setAttribute('aria-busy','true');
      if(!loaded) host.replaceChildren(window.ApexModuleLoading?.localCard('Stock') || 'Loading stock…');
      try {
        const url = safe(address);
        const accept = data => {
        if(String(data.item_id) !== String(options.itemId) || (options.batchId && String(data.batch_id) !== String(options.batchId))) throw Error('Stock does not match the selected record.');
        if(!active() || turn !== generation || controller.signal.aborted) return;
        if(data.flavour_groups?.length && window.ApexFlavourGroups){
          loaded=true;window.ApexFlavourGroups(host,data,options.signal);return;
        }
        const locations = data.hierarchy === 'locations';
        if(locations !== Boolean(options.batchId)) throw Error('The stock view changed. Refresh the selected item.');
        currentURL = url; loaded = true;
        for(const child of children) child.destroy();
        children.clear();
        host.innerHTML = render(data, options.itemId, locations?'inventory.summary_locations':(options.layoutKey || 'inventory.summary_preview_positions'), locations);
        const container = host.firstElementChild;
        container.querySelectorAll(':scope > .inventory-batch-pagination [data-stock-page-url]').forEach(button => button.addEventListener('click', () => button.dataset.stockPageUrl && load(button.dataset.stockPageUrl)));
        const size = container.querySelector(':scope > .inventory-batch-pagination [data-stock-page-size]');
        size?.addEventListener('keydown', event => {if(event.key !== 'Enter') return; event.preventDefault(); if(!size.checkValidity()) {size.reportValidity();return;} const target = safe(data.page_url || currentURL);target.searchParams.set('_detail_size',size.value);target.searchParams.set(locations?'_location_page':'_detail_page','1');void load(target);});
        container.querySelectorAll('[data-batch-expand]').forEach(button => button.addEventListener('click', () => {
          const row = container.querySelector(`[data-batch-detail="${CSS.escape(button.dataset.batchExpand)}"]`), target = row.querySelector('[data-location-host]');
          row.hidden = !row.hidden; button.setAttribute('aria-expanded',String(!row.hidden));button.textContent = row.hidden?'Expand Locations':'Collapse Locations';
          const previousChild = contexts.get(target);
          previousChild?.destroy();
          children.delete(previousChild);
          if(!row.hidden) {
            const child = mount(target,{url:button.dataset.batchUrl,itemId:options.itemId,batchId:button.dataset.batchAnchor,signal:options.signal,current:()=>active()&&!row.hidden});children.add(child);
          }
        }));
        document.dispatchEvent(new CustomEvent('apex:content-updated',{detail:{root:host}}));
        };
        const fetchOptions={credentials:'same-origin',redirect:'error',signal:controller.signal,erpSkipLoading:true,headers:{Accept:'application/json','X-APEX-Preview':'record'}};
        if(window.ApexBrowserCache?.read) {
          let settled=false;
          const data=await window.ApexBrowserCache.read(url.href,{...fetchOptions,watch:true,onUpdated:payload=>{if(settled)accept(payload);}});
          settled=true;accept(data);
        } else {
          const response=await fetch(url.href,fetchOptions),data=await response.json();
          if(!response.ok||data.ok===false){const error=Error(data.message||'Stock could not be loaded.');error.status=response.status;throw error;}
          accept(data);
        }
      } catch(error) {
        if(!active() || turn !== generation || controller.signal.aborted && controller.signal.reason !== 'timeout') return;
        if([401,403].includes(error.status)){host.replaceChildren();loaded=false;}
        const message = controller.signal.reason === 'timeout' ? 'Stock took too long to load. Retry this section.' : error.message;
        const status = host.querySelector('[data-stock-error]');
        if(status) status.textContent = message;
        else host.innerHTML = `<p class="ar-error" role="alert">${esc(message)}</p>`;
        const retry = document.createElement('button');retry.type='button';retry.className='btn btn-secondary';retry.textContent='Retry';retry.addEventListener('click',()=>load(address));(status || host).append(retry);
      } finally {clearTimeout(timer); if(turn === generation) host.setAttribute('aria-busy','false');}
    }
    const destroy = () => {dead=true;cancel();options.signal?.removeEventListener('abort',destroy);window.removeEventListener('apex:business-cache-invalidated',invalidate);};
    const invalidate = event => {
      const datasets = event.detail?.datasets;
      if(event.detail?.reason==='remote-change' && window.ApexBrowserCache?.read)return;
      if(['authorization','workspace','logout'].includes(event.detail?.reason)){cancel();loaded=false;host.replaceChildren();return;}
      if(!datasets || datasets.some(name=>/inventory|flow\.(production|quality|materials|shipping)/.test(name))) {loaded=false;if(active())void load();}
    };
    const api = {load:()=>loaded?Promise.resolve():load(),refresh:()=>load(),cancel:()=>{cancel();loaded=false;},destroy};
    contexts.set(host,api);options.signal?.addEventListener('abort',destroy,{once:true});window.addEventListener('apex:business-cache-invalidated',invalidate);
    if(options.autoload !== false) void load();
    return api;
  }
  window.ApexInventoryBatches = {mount};
})();

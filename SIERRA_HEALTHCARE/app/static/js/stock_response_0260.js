/* One temporary Warehouse preparation. Only the final send writes a response.
   IDs remain strings; quantities use exact integer arithmetic throughout. */
(() => {
  'use strict';
  const root = document.getElementById('stockResponsePage');
  const configNode = document.getElementById('stockResponseConfig');
  if (!root || !configNode) return;
  const bootstrap = JSON.parse(configNode.textContent);
  const stage = document.getElementById('srStage');
  const messageNode = document.getElementById('srMessage');
  const MAX = 9223372036854775807n;
  const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const integer = value => {
    const raw = String(value ?? '').trim();
    if (!/^\d+$/.test(raw)) return null;
    const n = BigInt(raw); return n <= MAX ? n : null;
  };
  const num = value => integer(value) ?? 0n;
  const fmt = value => (typeof value === 'bigint' ? value : num(value)).toLocaleString('en-US');
  const sum = values => values.reduce((a, b) => a + num(b), 0n);
  const min = (a, b) => a < b ? a : b;
  const max = (a, b) => a > b ? a : b;
  const isoDate = value => /^\d{4}-\d{2}-\d{2}$/.test(String(value || '')) ? String(value) : '';
  const dateText = value => isoDate(String(value || '').slice(0, 10)) ? String(value).slice(0, 10).split('-').reverse().join('-') : '—';
  const dateLabel = (a, b) => a && b && a !== b ? `${dateText(a)} – ${dateText(b)}` : dateText(a || b);
  const validDate = value => {
    if (!isoDate(value)) return false;
    const d = new Date(value + 'T12:00:00Z');
    return Number.isFinite(d.getTime()) && d.toISOString().slice(0, 10) === value;
  };
  const meta = item => [item.item_code, item.nupco_code ? `NUPCO ${item.nupco_code}` : ''].filter(Boolean).join(' · ');
  const itemName = item => `<strong>${esc(item.item_name || item.item_code || 'Item')}</strong>${meta(item) ? `<small>${esc(meta(item))}</small>` : ''}`;
  const keyAttr = key => esc(String(key));
  const idFor = key => String(key).replace(/[^a-zA-Z0-9_-]/g, '_');
  const methodNames = {original:'Original Item', replacement:'Replacement', unable:'Unable to Deliver'};
  const directMode = ['DIRECT','BOOKING'].includes(String(bootstrap.mode || '').toUpperCase());
  const bookedDelivery = () => directMode && !!(cfg?.booking_header_id || cfg?.request_id || cfg?.mode === 'BOOKING');
  const csrf = document.querySelector('meta[name="csrf-token"]')?.content || '';
  let cfg = null, state = null, generation = 0, stockSequence = 0, poSequence = 0;
  let stockAbort = null, dataAbort = null, poAbort = null, disposed = false;
  // Each delivery method keeps its unsubmitted stock only in this open page.
  const directMethodDrafts=new Map();
  const fixedDeliveryMethod=()=>directMode?String(approvedPlan()?.method||cfg?.delivery_method||'').toLowerCase():'';
  const deliveryMethodLabel=method=>method==='original'?'Original Delivery':method==='replacement'?'Replacement Delivery':methodNames[method];

  // Component definitions are also the source for the shared table layout catalog.
  const definitions = /* apex-table-definitions */ [{"key":"delivery_requests.stock_response.requested_po_original","module":"Warehouse","module_id":"warehouse","submodule_id":"warehouse_delivery_requests","label":"Stock Response \u00b7 Requested Items \u00b7 PO / Celiac \u00b7 Original Only","permissions":["warehouse_delivery_requests","customer_delivery"],"access_rules":[["warehouse_delivery_requests","edit"],["customer_delivery","view"]],"workspaces":["healthcare"],"default_sizing":"source","columns":[{"key":"select","label":"Select","default_width":32,"min_width":32,"required":true,"fixed":true,"wrap_allowed":true},{"key":"po_line","label":"PO Line","default_width":85,"min_width":65,"required":true,"fixed":false,"wrap_allowed":true},{"key":"item","label":"Requested Item","default_width":640,"min_width":230,"required":true,"fixed":false,"wrap_allowed":true},{"key":"requested","label":"Requested Qty","default_width":115,"min_width":90,"required":true,"fixed":false,"wrap_allowed":true,"format":"number","default_alignment":"right"},{"key":"remaining","label":"Remaining Qty","default_width":115,"min_width":90,"required":true,"fixed":false,"wrap_allowed":true,"format":"number","default_alignment":"right"}],"render_context":{"kind":"full-page","label":"Requested Items \u00b7 PO / Celiac \u00b7 Original Only","template":"delivery_requests/stock_response.html","mount":"#srStage","blueprint":"delivery_requests","endpoint":"delivery_requests.edit_stock_response","scripts":["js/stock_response_0260.js"],"alternates":[{"id":"customer-delivery","kind":"full-page","label":"Customer Delivery \u00b7 Shared Stock Preparation","template":"customer_delivery/prepare.html","mount":"#srStage","blueprint":"customer_delivery","endpoint":"customer_delivery.prepare","scripts":["js/customer_delivery_0264.js","js/stock_response_0260.js"]}]}},{"key":"delivery_requests.stock_response.requested_po_replacement","module":"Warehouse","module_id":"warehouse","submodule_id":"warehouse_delivery_requests","label":"Stock Response \u00b7 Requested Items \u00b7 PO / Celiac \u00b7 Replacement Allowed","permissions":["warehouse_delivery_requests","customer_delivery"],"access_rules":[["warehouse_delivery_requests","edit"],["customer_delivery","view"]],"workspaces":["healthcare"],"default_sizing":"source","columns":[{"key":"select","label":"Select","default_width":32,"min_width":32,"required":true,"fixed":true,"wrap_allowed":true},{"key":"po_line","label":"PO Line","default_width":85,"min_width":65,"required":true,"fixed":false,"wrap_allowed":true},{"key":"item","label":"Requested Item","default_width":640,"min_width":230,"required":true,"fixed":false,"wrap_allowed":true},{"key":"requested","label":"Requested Qty","default_width":115,"min_width":90,"required":true,"fixed":false,"wrap_allowed":true,"format":"number","default_alignment":"right"},{"key":"remaining","label":"Remaining Qty","default_width":115,"min_width":90,"required":true,"fixed":false,"wrap_allowed":true,"format":"number","default_alignment":"right"},{"key":"cover","label":"Qty to Cover","default_width":130,"min_width":105,"required":true,"fixed":true,"wrap_allowed":true,"format":"number","default_alignment":"right"}],"render_context":{"kind":"full-page","label":"Requested Items \u00b7 PO / Celiac \u00b7 Replacement Allowed","template":"delivery_requests/stock_response.html","mount":"#srStage","blueprint":"delivery_requests","endpoint":"delivery_requests.edit_stock_response","scripts":["js/stock_response_0260.js"],"alternates":[{"id":"customer-delivery","kind":"full-page","label":"Customer Delivery \u00b7 Shared Stock Preparation","template":"customer_delivery/prepare.html","mount":"#srStage","blueprint":"customer_delivery","endpoint":"customer_delivery.prepare","scripts":["js/customer_delivery_0264.js","js/stock_response_0260.js"]}]}},{"key":"delivery_requests.stock_response.requested_private_original","module":"Warehouse","module_id":"warehouse","submodule_id":"warehouse_delivery_requests","label":"Stock Response \u00b7 Requested Items \u00b7 Private \u00b7 Original Only","permissions":["warehouse_delivery_requests","customer_delivery"],"access_rules":[["warehouse_delivery_requests","edit"],["customer_delivery","view"]],"workspaces":["healthcare"],"default_sizing":"source","columns":[{"key":"select","label":"Select","default_width":32,"min_width":32,"required":true,"fixed":true,"wrap_allowed":true},{"key":"item","label":"Requested Item","default_width":640,"min_width":230,"required":true,"fixed":false,"wrap_allowed":true},{"key":"requested","label":"Requested Qty","default_width":115,"min_width":90,"required":true,"fixed":false,"wrap_allowed":true,"format":"number","default_alignment":"right"},{"key":"remaining","label":"Remaining Qty","default_width":115,"min_width":90,"required":true,"fixed":false,"wrap_allowed":true,"format":"number","default_alignment":"right"}],"render_context":{"kind":"full-page","label":"Requested Items \u00b7 Private \u00b7 Original Only","template":"delivery_requests/stock_response.html","mount":"#srStage","blueprint":"delivery_requests","endpoint":"delivery_requests.edit_stock_response","scripts":["js/stock_response_0260.js"],"alternates":[{"id":"customer-delivery","kind":"full-page","label":"Customer Delivery \u00b7 Shared Stock Preparation","template":"customer_delivery/prepare.html","mount":"#srStage","blueprint":"customer_delivery","endpoint":"customer_delivery.prepare","scripts":["js/customer_delivery_0264.js","js/stock_response_0260.js"]}]}},{"key":"delivery_requests.stock_response.requested_private_replacement","module":"Warehouse","module_id":"warehouse","submodule_id":"warehouse_delivery_requests","label":"Stock Response \u00b7 Requested Items \u00b7 Private \u00b7 Replacement Allowed","permissions":["warehouse_delivery_requests","customer_delivery"],"access_rules":[["warehouse_delivery_requests","edit"],["customer_delivery","view"]],"workspaces":["healthcare"],"default_sizing":"source","columns":[{"key":"select","label":"Select","default_width":32,"min_width":32,"required":true,"fixed":true,"wrap_allowed":true},{"key":"item","label":"Requested Item","default_width":640,"min_width":230,"required":true,"fixed":false,"wrap_allowed":true},{"key":"requested","label":"Requested Qty","default_width":115,"min_width":90,"required":true,"fixed":false,"wrap_allowed":true,"format":"number","default_alignment":"right"},{"key":"remaining","label":"Remaining Qty","default_width":115,"min_width":90,"required":true,"fixed":false,"wrap_allowed":true,"format":"number","default_alignment":"right"},{"key":"cover","label":"Qty to Cover","default_width":130,"min_width":105,"required":true,"fixed":true,"wrap_allowed":true,"format":"number","default_alignment":"right"}],"render_context":{"kind":"full-page","label":"Requested Items \u00b7 Private \u00b7 Replacement Allowed","template":"delivery_requests/stock_response.html","mount":"#srStage","blueprint":"delivery_requests","endpoint":"delivery_requests.edit_stock_response","scripts":["js/stock_response_0260.js"],"alternates":[{"id":"customer-delivery","kind":"full-page","label":"Customer Delivery \u00b7 Shared Stock Preparation","template":"customer_delivery/prepare.html","mount":"#srStage","blueprint":"customer_delivery","endpoint":"customer_delivery.prepare","scripts":["js/customer_delivery_0264.js","js/stock_response_0260.js"]}]}},{"key":"delivery_requests.stock_response.stock","module":"Warehouse","module_id":"warehouse","submodule_id":"warehouse_delivery_requests","label":"Stock Response \u00b7 Eligible Stock","permissions":["warehouse_delivery_requests","customer_delivery"],"access_rules":[["warehouse_delivery_requests","edit"],["customer_delivery","view"]],"workspaces":["healthcare"],"default_sizing":"source","columns":[{"key":"select","label":"Select","default_width":32,"min_width":32,"required":true,"fixed":true,"wrap_allowed":true},{"key":"item","label":"Stock Item","default_width":380,"min_width":220,"required":true,"fixed":false,"wrap_allowed":true},{"key":"batch","label":"Batch","default_width":125,"min_width":85,"required":true,"fixed":false,"wrap_allowed":true},{"key":"mfg","label":"MFG","default_width":105,"min_width":85,"required":true,"fixed":false,"wrap_allowed":true},{"key":"exp","label":"EXP","default_width":105,"min_width":85,"required":true,"fixed":false,"wrap_allowed":true},{"key":"location","label":"Warehouse / Location","default_width":190,"min_width":130,"required":true,"fixed":false,"wrap_allowed":true},{"key":"available","label":"Available Qty","default_width":105,"min_width":90,"required":true,"fixed":false,"wrap_allowed":true,"format":"number","default_alignment":"right"},{"key":"quantity","label":"Delivery Qty","default_width":115,"min_width":100,"required":true,"fixed":true,"wrap_allowed":true,"format":"number","default_alignment":"right"}],"render_context":{"kind":"full-page","label":"Eligible Stock","template":"delivery_requests/stock_response.html","mount":"#srStage","blueprint":"delivery_requests","endpoint":"delivery_requests.edit_stock_response","scripts":["js/stock_response_0260.js"],"alternates":[{"id":"customer-delivery","kind":"full-page","label":"Customer Delivery \u00b7 Shared Stock Preparation","template":"customer_delivery/prepare.html","mount":"#srStage","blueprint":"customer_delivery","endpoint":"customer_delivery.prepare","scripts":["js/customer_delivery_0264.js","js/stock_response_0260.js"]}]}},{"key":"delivery_requests.stock_response.group_items","module":"Warehouse","module_id":"warehouse","submodule_id":"warehouse_delivery_requests","label":"Stock Response \u00b7 Selected Group","permissions":["warehouse_delivery_requests","customer_delivery"],"access_rules":[["warehouse_delivery_requests","edit"],["customer_delivery","view"]],"workspaces":["healthcare"],"default_sizing":"source","columns":[{"key":"po_line","label":"PO Line","default_width":85,"min_width":65,"required":true,"fixed":false,"wrap_allowed":true},{"key":"item","label":"Requested Item","default_width":640,"min_width":230,"required":true,"fixed":false,"wrap_allowed":true},{"key":"requested","label":"Requested Qty","default_width":115,"min_width":90,"required":true,"fixed":false,"wrap_allowed":true,"format":"number","default_alignment":"right"},{"key":"remaining","label":"Remaining Qty","default_width":115,"min_width":90,"required":true,"fixed":false,"wrap_allowed":true,"format":"number","default_alignment":"right"},{"key":"cover","label":"Qty to Cover","default_width":130,"min_width":105,"required":true,"fixed":true,"wrap_allowed":true,"format":"number","default_alignment":"right"}],"render_context":{"kind":"full-page","label":"Selected Group","template":"delivery_requests/stock_response.html","mount":"#srStage","blueprint":"delivery_requests","endpoint":"delivery_requests.edit_stock_response","scripts":["js/stock_response_0260.js"],"alternates":[{"id":"customer-delivery","kind":"full-page","label":"Customer Delivery \u00b7 Shared Stock Preparation","template":"customer_delivery/prepare.html","mount":"#srStage","blueprint":"customer_delivery","endpoint":"customer_delivery.prepare","scripts":["js/customer_delivery_0264.js","js/stock_response_0260.js"]}]}},{"key":"delivery_requests.stock_response.selected_stock","module":"Warehouse","module_id":"warehouse","submodule_id":"warehouse_delivery_requests","label":"Stock Response \u00b7 Selected Products","permissions":["warehouse_delivery_requests","customer_delivery"],"access_rules":[["warehouse_delivery_requests","edit"],["customer_delivery","view"]],"workspaces":["healthcare"],"default_sizing":"source","columns":[{"key":"item","label":"Proposed Item","default_width":650,"min_width":230,"required":true,"fixed":false,"wrap_allowed":true},{"key":"batches","label":"Batch Count","default_width":155,"min_width":130,"required":true,"fixed":false,"wrap_allowed":true,"format":"number","default_alignment":"right"},{"key":"quantity","label":"Actual Delivery Qty","default_width":125,"min_width":100,"required":true,"fixed":false,"wrap_allowed":true,"format":"number","default_alignment":"right"},{"key":"action","label":"Action","default_width":155,"min_width":130,"required":true,"fixed":true,"wrap_allowed":true}],"render_context":{"kind":"full-page","label":"Selected Products","template":"delivery_requests/stock_response.html","mount":"#srStage","blueprint":"delivery_requests","endpoint":"delivery_requests.edit_stock_response","scripts":["js/stock_response_0260.js"],"alternates":[{"id":"customer-delivery","kind":"full-page","label":"Customer Delivery \u00b7 Shared Stock Preparation","template":"customer_delivery/prepare.html","mount":"#srStage","blueprint":"customer_delivery","endpoint":"customer_delivery.prepare","scripts":["js/customer_delivery_0264.js","js/stock_response_0260.js"]}]}},{"key":"delivery_requests.stock_response.coverage","module":"Warehouse","module_id":"warehouse","submodule_id":"warehouse_delivery_requests","label":"Stock Response \u00b7 Per-Item Coverage","permissions":["warehouse_delivery_requests","customer_delivery"],"access_rules":[["warehouse_delivery_requests","edit"],["customer_delivery","view"]],"workspaces":["healthcare"],"default_sizing":"source","columns":[{"key":"item","label":"Requested Item","default_width":640,"min_width":230,"required":true,"fixed":false,"wrap_allowed":true},{"key":"requested","label":"Requested Qty","default_width":115,"min_width":90,"required":true,"fixed":false,"wrap_allowed":true,"format":"number","default_alignment":"right"},{"key":"target","label":"Qty to Cover","default_width":115,"min_width":90,"required":true,"fixed":false,"wrap_allowed":true,"format":"number","default_alignment":"right"},{"key":"original","label":"Original Supplied","default_width":130,"min_width":100,"required":true,"fixed":false,"wrap_allowed":true,"format":"number","default_alignment":"right"},{"key":"covered","label":"Covered Qty","default_width":140,"min_width":110,"required":true,"fixed":true,"wrap_allowed":true,"format":"number","default_alignment":"right"}],"render_context":{"kind":"full-page","label":"Per-Item Coverage","template":"delivery_requests/stock_response.html","mount":"#srStage","blueprint":"delivery_requests","endpoint":"delivery_requests.edit_stock_response","scripts":["js/stock_response_0260.js"],"alternates":[{"id":"customer-delivery","kind":"full-page","label":"Customer Delivery \u00b7 Shared Stock Preparation","template":"customer_delivery/prepare.html","mount":"#srStage","blueprint":"customer_delivery","endpoint":"customer_delivery.prepare","scripts":["js/customer_delivery_0264.js","js/stock_response_0260.js"]}]}},{"key":"delivery_requests.stock_response.history","module":"Warehouse","module_id":"warehouse","submodule_id":"warehouse_delivery_requests","label":"Stock Response \u00b7 Selected History","permissions":["warehouse_delivery_requests","customer_delivery"],"access_rules":[["warehouse_delivery_requests","edit"],["customer_delivery","view"]],"workspaces":["healthcare"],"default_sizing":"source","columns":[{"key":"requested_item","label":"Requested Item","default_width":310,"min_width":220,"required":true,"fixed":false,"wrap_allowed":true},{"key":"requested_qty","label":"Requested Qty","default_width":110,"min_width":90,"required":true,"fixed":false,"wrap_allowed":true,"format":"number","default_alignment":"right"},{"key":"proposed_items","label":"Proposed Items","default_width":350,"min_width":230,"required":true,"fixed":false,"wrap_allowed":true},{"key":"actual_qty","label":"Actual Delivery Qty","default_width":125,"min_width":100,"required":true,"fixed":false,"wrap_allowed":true,"format":"number","default_alignment":"right"},{"key":"covered_qty","label":"Covered Qty","default_width":105,"min_width":90,"required":true,"fixed":false,"wrap_allowed":true,"format":"number","default_alignment":"right"},{"key":"batch_details","label":"Batch Details","default_width":180,"min_width":135,"required":true,"fixed":false,"wrap_allowed":true},{"key":"action","label":"Action","default_width":75,"min_width":60,"required":true,"fixed":true,"wrap_allowed":true}],"render_context":{"kind":"full-page","label":"Selected History","template":"delivery_requests/stock_response.html","mount":"#srStage","blueprint":"delivery_requests","endpoint":"delivery_requests.edit_stock_response","scripts":["js/stock_response_0260.js"],"alternates":[{"id":"customer-delivery","kind":"full-page","label":"Customer Delivery \u00b7 Shared Stock Preparation","template":"customer_delivery/prepare.html","mount":"#srStage","blueprint":"customer_delivery","endpoint":"customer_delivery.prepare","scripts":["js/customer_delivery_0264.js","js/stock_response_0260.js"]}]}},{"key":"delivery_requests.stock_response.review","module":"Warehouse","module_id":"warehouse","submodule_id":"warehouse_delivery_requests","label":"Stock Response \u00b7 Review & Send","permissions":["warehouse_delivery_requests","customer_delivery"],"access_rules":[["warehouse_delivery_requests","edit"],["customer_delivery","view"]],"workspaces":["healthcare"],"default_sizing":"source","columns":[{"key":"requested_item","label":"Requested Item","default_width":310,"min_width":220,"required":true,"fixed":false,"wrap_allowed":true},{"key":"requested_qty","label":"Requested Qty","default_width":110,"min_width":90,"required":true,"fixed":false,"wrap_allowed":true,"format":"number","default_alignment":"right"},{"key":"proposed_items","label":"Proposed Items","default_width":350,"min_width":230,"required":true,"fixed":false,"wrap_allowed":true},{"key":"actual_qty","label":"Actual Delivery Qty","default_width":125,"min_width":100,"required":true,"fixed":false,"wrap_allowed":true,"format":"number","default_alignment":"right"},{"key":"covered_qty","label":"Covered Qty","default_width":105,"min_width":90,"required":true,"fixed":false,"wrap_allowed":true,"format":"number","default_alignment":"right"},{"key":"batch_details","label":"Batch Details","default_width":180,"min_width":135,"required":true,"fixed":false,"wrap_allowed":true},{"key":"action","label":"Action","default_width":75,"min_width":60,"required":true,"fixed":true,"wrap_allowed":true}],"render_context":{"kind":"full-page","label":"Review & Send","template":"delivery_requests/stock_response.html","mount":"#srStage","blueprint":"delivery_requests","endpoint":"delivery_requests.edit_stock_response","scripts":["js/stock_response_0260.js"],"alternates":[{"id":"customer-delivery","kind":"full-page","label":"Customer Delivery \u00b7 Shared Stock Preparation","template":"customer_delivery/prepare.html","mount":"#srStage","blueprint":"customer_delivery","endpoint":"customer_delivery.prepare","scripts":["js/customer_delivery_0264.js","js/stock_response_0260.js"]}]}},{"key":"delivery_requests.stock_response.replacement_item_stock","module":"Warehouse","module_id":"warehouse","submodule_id":"warehouse_delivery_requests","label":"Stock Response \u00b7 Replacement Item Stock","permissions":["warehouse_delivery_requests"],"access_rules":[["warehouse_delivery_requests","edit"]],"workspaces":["healthcare"],"default_sizing":"source","columns":[{"key":"select","label":"Select","default_width":32,"min_width":32,"required":true,"fixed":true,"wrap_allowed":true},{"key":"batch","label":"Batch Number","default_width":90,"min_width":85,"required":true,"fixed":false,"wrap_allowed":true},{"key":"mfg","label":"MFG","default_width":84,"min_width":84,"required":true,"fixed":false,"wrap_allowed":true},{"key":"exp","label":"EXP","default_width":84,"min_width":84,"required":true,"fixed":false,"wrap_allowed":true},{"key":"location","label":"Location","default_width":160,"min_width":130,"required":true,"fixed":false,"wrap_allowed":true},{"key":"available","label":"Available Qty","default_width":90,"min_width":90,"required":true,"fixed":false,"wrap_allowed":true,"format":"number","default_alignment":"right"},{"key":"quantity","label":"Selected Qty","default_width":95,"min_width":95,"required":true,"fixed":true,"wrap_allowed":true,"format":"number","default_alignment":"right"}],"render_context":{"kind":"full-page","label":"Replacement Item Stock","template":"delivery_requests/stock_response.html","mount":"#srStage","blueprint":"delivery_requests","endpoint":"delivery_requests.edit_stock_response","scripts":["js/stock_response_0260.js"]}}];
  const transferPicker = directMode && root.classList.contains('cd264');
  const definition = name => definitions.find(value => value.key === `delivery_requests.stock_response.${name}`);
  function table(name, rows, classes = '', label = '', headerOverrides = {}) {
    const def = definition(name);
    const cols = def.columns.map(c => `<col data-layout-column="${c.key}"${c.key === 'item' ? '' : c.key === 'requested_item' ? ' style="width:24%"' : c.key === 'proposed_items' ? ' style="width:27%"' : c.default_width ? ` style="width:${c.default_width}px"` : ''}>`).join('');
    const headers = def.columns.map(c => `<th id="srHeader-${idFor(def.key)}-${idFor(c.key)}" scope="col" data-layout-column="${c.key}" class="${c.format === 'number' ? 'sr-number' : ''} ${c.key === 'select' ? 'sr-select' : ''}">${headerOverrides[c.key] ?? esc(c.label)}</th>`).join('');
    return `<div class="sr-table-wrap" tabindex="0" aria-label="${esc(label || def.label)}"><table id="srTable-${idFor(def.key)}" class="erp-table sr-table ${classes}" data-no-auto-pagination="true" data-layout-key="${def.key}" data-layout-defaults="source"><colgroup>${cols}</colgroup><thead><tr>${headers}</tr></thead><tbody>${rows || `<tr><td class="sr-empty" colspan="${def.columns.length}">No items to display.</td></tr>`}</tbody></table></div>`;
  }
  const td = (key, content, classes = '', attrs = '') => `<td data-layout-column="${key}" class="${classes}"${attrs}>${content}</td>`;
  const button = (action, label, style = 'secondary', extra = '') => {
    const classes=extra.match(/\bclass="([^"]*)"/);
    const identity=extra.match(/\bid="[^"]*"/)?'':`id="srAction-${idFor(action)}-${idFor([...extra.matchAll(/data-[a-z-]+="([^"]*)"/g)].map(value=>value[1]).join('_')||'current')}"`;
    return `<button ${identity} type="button" class="sr-button sr-button-${style}${classes ? ' '+classes[1] : ''}" data-action="${action}" ${extra.replace(/\bclass="[^"]*"/,'')}>${label}</button>`;
  };
  const foot = (content, showBack = true) => `<footer class="sr-footer">${showBack ? button('back', '← Back', 'quiet', 'id="srBack" aria-label="Back to the previous action; keep this preparation"') : '<span></span>'}<div class="sr-footer-right">${content}</div></footer>`;
  const header = (title, help, right = '') => `<div class="sr-panel-head"><div><h2>${title}</h2>${help ? `<p class="sr-help">${help}</p>` : ''}</div>${right}</div>`;
  function freshState() {
    return {
      step:1, responseMethod:'DIRECT', selected:new Set(), covers:new Map(), planning:'', selectedPo:'',
      dateChoice:'CONFIRM', from:'', to:'', dateReason:'', index:0, method:'',
      picks:new Map(), added:new Map(), summaryMode:false, addedOnce:false, expandedProducts:new Set(),
      declared:new Map(), reason:'', prepared:new Map(), editReturn:null,
      replacementTarget:'', replacementTargetConfirmed:false, replacementItem:null, replacementTargets:new Map(),
      replacementQuery:'', replacementItems:[], replacementItemPage:1, replacementItemPages:1, replacementItemSearched:false, replacementItemLoading:false, replacementItemError:'', replacementStockLoaded:false, replacementStockAvailable:null,
      navigation:[], composers:new Map(), composerKey:'', resumeKey:'', poPickerOpen:false,
      search:'', warehouse:'', showSelected:false, page:1, perPage:10, stockRows:[],
      stockTotal:0, stockPages:1, warehouses:[], stockLoading:false, stockError:'',
      historyOpen:false, warehouseRemarks:'', busy:false, pdfBusy:false, submissionKey:'', lastPayload:'',
      poQuery:'', poRows:[], poPage:1, poPages:1, poLoading:false, poSearched:false, poError:''
    };
  }
  function normalize(data) {
    const request = data.request || {};
    const timing = data.requested_timing || {};
    return {
      ...data, request, urls:{...bootstrap.urls, ...(data.urls || {})},
      allowed:data.allowed === true, group_allowed:data.group_allowed === true,
      requested_timing:{...timing, from:timing.from || timing.start || '', to:timing.to || timing.end || timing.from || timing.start || ''},
      lines:(data.lines || []).map(line => ({...line, key:String(line.key), item_id:String(line.item_id), requested_qty:String(line.requested_qty ?? '0'), remaining_qty:line.remaining_qty == null ? null : String(line.remaining_qty), remaining_eligible_qty:line.remaining_eligible_qty == null ? null : String(line.remaining_eligible_qty), po_line:line.po_line ?? line.line_number ?? ''}))
    };
  }
  function getUrl(name, query = {}) {
    const url = new URL(cfg?.urls?.[name] || bootstrap.urls?.[name], window.location.origin);
    for (const [key, value] of Object.entries(query)) if (value !== '' && value !== null && value !== undefined) url.searchParams.set(key, String(value));
    return url.href;
  }
  async function jsonRequest(url, options = {}) {
    const response = await fetch(url, {credentials:'same-origin', cache:'no-store', ...options, headers:{Accept:'application/json', ...(options.headers || {})}});
    const isJson = (response.headers.get('Content-Type') || '').includes('application/json');
    const data = isJson && !response.redirected ? await response.json() : null;
    if (!response.ok || !data || data.ok === false) {
      let text = data?.message || data?.error || (response.status === 401 || response.redirected ? 'Your session is no longer available. Open this request again after signing in.' : 'The request could not be completed. Please retry.');
      const details=[];
      for(const collection of [data?.errors,data?.line_errors])if(collection&&typeof collection==='object')details.push(...(Array.isArray(collection)?collection:Object.values(collection)).flat());
      const strings=details.map(value=>{
        if(typeof value==='string')return value;
        const problem=value?.message||value?.error;
        if(!problem)return '';
        const identity=value.item_name||(value.request_line_id?`Request line ${value.request_line_id}`:value.po_line_id?`PO line ${value.po_line_id}`:'');
        return identity?`${identity}: ${problem}`:problem;
      }).filter(value=>value&&!text.includes(value));
      if(strings.length)text+='\n'+[...new Set(strings)].join('\n');
      const problem=new Error(String(text));
      problem.status=response.status;
      problem.indeterminate=!response.redirected&&(response.status>=500||response.ok&&!data);
      throw problem;
    }
    return data;
  }
  function message(text = '', focus = false) {
    messageNode.textContent = text; messageNode.hidden = !text;
    if (text && focus) { messageNode.focus({preventScroll:true}); messageNode.scrollIntoView({behavior:'smooth', block:'nearest'}); }
  }
  function closeCalendar() {
    const calendar = document.getElementById('apexRangeCalendar');
    if (calendar?.open) calendar.close();
  }
  function abortReads() { dataAbort?.abort(); stockAbort?.abort(); poAbort?.abort(); }
  async function restart() {
    generation += 1; const current = generation;
    abortReads(); closeCalendar(); disposed = false; cfg = null; state = freshState(); directMethodDrafts.clear();message();
    document.getElementById('srSummary').replaceChildren(); document.getElementById('srSteps').replaceChildren();
    stage.replaceChildren(window.ApexModuleLoading?.localCard('Delivery Request') || 'Loading delivery request…'); root.setAttribute('aria-busy', 'true');
    if (directMode) {
      root.setAttribute('aria-busy','false');
      root.dispatchEvent(new CustomEvent('apex:delivery-source-reset'));
      return;
    }
    const initialRead=window.ApexModuleLoading?.begin({essential:true,key:'delivery-request-data',host:stage,label:'Delivery Request'});
    dataAbort = new AbortController();
    try {
      const data = await jsonRequest(getUrl('data'), {signal:dataAbort.signal});
      if (generation !== current || disposed) return;
      cfg = normalize(data); state.selectedPo = String(cfg.selected_po?.id || '');
      render();
    } catch (error) {
      if (error.name !== 'AbortError' && current === generation && !disposed) {
        stage.innerHTML = `<div class="sr-error-panel"><p>${esc(error.message)}</p>${button('restart', 'Retry')}</div>`;
      }
    } finally { initialRead?.done();if (generation === current && !disposed) root.setAttribute('aria-busy', 'false'); }
  }
  function privateRequest() { return /PRIVATE|CASH/i.test(String(cfg.request.type || cfg.request.request_type || '')); }
  function celiacRequest() { return /CELIAC/i.test(String(cfg.request.type || cfg.request.request_type || '')); }
  // Only the ordinary PO Warehouse response uses this item-first editor.
  function standardPoRequest() { return !directMode && String(cfg.request.type || cfg.request.request_type || '').toUpperCase() === 'PO_DELIVERY'; }
  function itemFirstReplacement() { return standardPoRequest() && state.method === 'replacement'; }
  function itemTotals(stocks) {
    const totals=new Map();
    for(const stock of stocks)totals.set(stock.item_id,(totals.get(stock.item_id)||0n)+num(stock.quantity));
    return totals;
  }
  function pruneReplacementTargets() {
    const totals=itemTotals(state.added.values());
    for(const id of state.replacementTargets.keys())if(!totals.has(id))state.replacementTargets.delete(id);
  }
  function replacementTargetProblem(complete) {
    if (!itemFirstReplacement()) return '';
    const added=itemTotals(state.added.values());
    for(const [id,qty] of added) {
      const limit=integer(state.replacementTargets.get(id));
      if(limit===null || qty>limit)return 'A prepared replacement item exceeds its required quantity. Edit its batch quantities or add a new item selection.';
    }
    if(complete)return '';
    if(!state.replacementItem)return state.picks.size?'Select a replacement item first.':'';
    const required=integer(state.replacementTarget);
    if(required===null || required<1n || !state.replacementTargetConfirmed)return 'Enter and apply a positive required quantity for this item.';
    if(state.stockLoading)return 'Wait for the selected item’s stock to finish loading.';
    if(state.stockError)return 'Retry loading the selected item’s stock before adding it.';
    if([...state.picks.values()].some(stock=>stock.item_id!==state.replacementItem.item_id))return 'The selected stock must belong to the current replacement item.';
    if(sum([...state.picks.values()].map(stock=>stock.quantity))>required)return 'Selected stock exceeds this item’s required quantity.';
    if(max(num(state.replacementTargets.get(state.replacementItem.item_id)),(added.get(state.replacementItem.item_id)||0n)+required)>MAX)return 'The item’s combined required quantity exceeds the supported range.';
    return '';
  }
  function replacementItemResults() {
    if(state.replacementItemLoading)return window.ApexModuleLoading?.localCard().outerHTML || '<p class="sr-help" role="status">Searching eligible items…</p>';
    if(state.replacementItemError)return `<div class="sr-info" role="alert">${esc(state.replacementItemError)} ${button('replacement-search','Retry','secondary')}</div>`;
    if(!state.replacementItemSearched)return '';
    if(!state.replacementItems.length)return '<p class="sr-help">No eligible items match your search.</p>';
    return `<div class="sr-po-results">${state.replacementItems.map(item=>`<button id="srReplacementItem-${idFor(item.item_id)}" type="button" class="sr-po-result" data-action="replacement-item" data-item-id="${esc(item.item_id)}"><span>${itemName(item)}<small>Available Qty: ${fmt(max(0n,num(item.available_qty)-replacementItemDraftUsage(item.item_id)))}</small></span><span>Select →</span></button>`).join('')}</div>${state.replacementItemPages>1?`<div class="sr-pagination"><span>Page ${state.replacementItemPage} of ${state.replacementItemPages}</span><div class="sr-pagination-controls">${button('replacement-prev','Previous','secondary',state.replacementItemPage<=1?'disabled':'')}${button('replacement-next','Next','secondary',state.replacementItemPage>=state.replacementItemPages?'disabled':'')}</div></div>`:''}`;
  }
  function replacementTargetMarkup() {
    if(!itemFirstReplacement() || state.summaryMode || state.methodChooser)return '';
    const item=state.replacementItem, ready=!!item&&state.replacementTargetConfirmed;
    const selector=item?`<div class="sr-replacement-item-value" id="srReplacementSelectedItem"><span><strong>${esc(item.item_name)}</strong>${meta(item)?`<small>${esc(meta(item))}</small>`:''}</span>${button('change-replacement-item','Change Item','secondary','class="sr-button-small"')}</div>`:`<div class="sr-replacement-search"><input id="srReplacementQuery" class="sr-text-input" type="search" placeholder="Search item name, code or NUPCO" aria-label="Search replacement items" autocomplete="off" value="${esc(state.replacementQuery)}">${button('replacement-search','Search','secondary',state.replacementItemLoading?'disabled':'')}</div>`;
    return `<section class="sr-po-selector sr-replacement-container" id="srReplacementPicker" aria-labelledby="srReplacementHeading"><h3 id="srReplacementHeading">Replacement Item Selection</h3><div class="sr-replacement-fields"><div class="sr-field"><span id="srReplacementItemLabel">Select Replacement Item</span>${selector}</div><div class="sr-field" id="srReplacementTargetPanel"><label for="srReplacementTarget">Required Qty</label><div class="sr-replacement-quantity"><input id="srReplacementTarget" class="sr-qty-input" type="text" inputmode="numeric" pattern="[0-9]*" autocomplete="off" value="${esc(state.replacementTarget)}" placeholder="Quantity" aria-describedby="srReplacementQuantityHint"${item?'':' disabled'}>${item?button('apply-replacement-target',state.replacementStockLoaded?'Update':'Show Stock','secondary','id="srApplyReplacementTarget" class="sr-button-small"'):''}</div></div></div>${item?`<p class="sr-inline-note" id="srReplacementQuantityHint">Actual units of the selected item. Original requested coverage remains separate.</p><p class="sr-cell-error" id="srReplacementTargetError" role="alert" hidden></p>${ready?`<h4 id="srReplacementStockHeading">Available Stock — FEFO</h4>${stockToolbar()}<div id="srStockResults"${transferPicker?' data-table-viewport="off"':''}>${stockResults()}</div>`:''}<div class="sr-replacement-bottom"><div id="srReplacementCounter" aria-live="polite"></div>${button('add-response','Add to Response','primary','id="srAddResponse" disabled')}</div>`:`<p class="sr-inline-note" id="srReplacementQuantityHint">Select an item before entering its required quantity.</p><div id="srReplacementItemResults">${replacementItemResults()}</div>`}</section>`;
  }
  function updateReplacementCounter() {
    const host=document.getElementById('srReplacementCounter');if(!host||!state.replacementItem)return;
    const required=num(state.replacementTarget), current=sum([...state.picks.values()].map(stock=>stock.quantity));
    const eligible=state.replacementStockAvailable===null?null:max(0n,num(state.replacementStockAvailable)-replacementItemDraftUsage(state.replacementItem.item_id));
    host.innerHTML=`<dl class="sr-replacement-counts"><div><dt>Required Qty</dt><dd id="srReplacementRequired">${fmt(required)}</dd></div><div><dt>Selected Qty</dt><dd id="srReplacementSelected">${fmt(current)}</dd></div><div><dt>Remaining Qty</dt><dd id="srReplacementRemaining">${fmt(max(0n,required-current))}</dd></div></dl>${current>required?'<p class="sr-coverage-error">Selected quantity exceeds this item’s required quantity.</p>':current<required&&state.replacementTargetConfirmed?`<p class="sr-inline-note">${fmt(required-current)} units still to select. If stock is insufficient, revise the target or explicitly add the partial quantity.</p>`:''}${eligible!==null&&state.replacementTargetConfirmed&&eligible<required?`<p class="sr-coverage-error">Available for this item: ${fmt(eligible)}. Shortage: ${fmt(required-eligible)} units.</p>`:''}`;
  }
  function replacementItemDraftUsage(id) {
    let used=0n;
    for(const key of expectedKeys()){
      const editor=state.composers.get(key);
      const stocks=key===activeKey()?[...state.added.values()]:editor?[...editor.added.values(),...editor.picks.values()]:(state.prepared.get(key)?.stocks||[]);
      for(const stock of stocks)if(stock.item_id===id)used+=num(stock.quantity);
    }
    return used;
  }
  function resetReplacementPicker() {
    stockAbort?.abort();stockSequence+=1;
    state.replacementItem=null;state.replacementTarget='';state.replacementTargetConfirmed=false;state.replacementStockLoaded=false;state.replacementStockAvailable=null;
    state.replacementQuery='';state.replacementItems=[];state.replacementItemPage=1;state.replacementItemPages=1;state.replacementItemSearched=false;state.replacementItemLoading=false;state.replacementItemError='';
    state.search='';state.warehouse='';state.warehouses=[];state.showSelected=false;state.page=1;state.stockRows=[];state.stockTotal=0;state.stockPages=1;state.stockLoading=false;state.stockError='';
  }
  async function searchReplacementItems(page=1, submit=false) {
    if(!itemFirstReplacement()||state.replacementItem||state.methodChooser||state.summaryMode||state.replacementItemLoading)return;
    const query=submit?(document.getElementById('srReplacementQuery')?.value.trim()??state.replacementQuery):state.replacementQuery;
    if(!query){message('Enter an item name, item code or NUPCO code.',true);return;}
    if(query!==state.replacementQuery)page=1;
    state.replacementQuery=query;state.replacementItemPage=page;state.replacementItemLoading=true;state.replacementItemError='';state.replacementItemSearched=true;
    const current=generation,token=++stockSequence;stockAbort?.abort();stockAbort=new AbortController();
    const host=document.getElementById('srReplacementItemResults');if(host)host.innerHTML=replacementItemResults();
    const search=document.querySelector('[data-action="replacement-search"]');if(search)search.disabled=true;
    try {
      const data=await jsonRequest(getUrl('stock',{line_keys:targetLines().map(line=>line.key).join(','),method:'replacement',items_only:1,q:query,page}),{signal:stockAbort.signal});
      if(current!==generation||token!==stockSequence||disposed)return;
      state.replacementItems=(data.items||[]).map(item=>({...item,item_id:String(item.item_id)}));state.replacementItemPage=Math.max(1,Number(data.page)||1);state.replacementItemPages=Math.max(1,Number(data.pages)||1);message();
    }catch(error){if(error.name!=='AbortError'&&current===generation&&token===stockSequence)state.replacementItemError=error.message;}
    finally{if(current===generation&&token===stockSequence&&!disposed){state.replacementItemLoading=false;const next=document.getElementById('srReplacementItemResults');if(next)next.innerHTML=replacementItemResults();const search=document.querySelector('[data-action="replacement-search"]');if(search)search.disabled=false;}}
  }
  function chooseReplacementItem(id) {
    const item=state.replacementItems.find(row=>row.item_id===id);if(!item||!itemFirstReplacement())return;
    resetReplacementPicker();state.replacementItem={...item};const shortage=max(0n,num(state.replacementTargets.get(id))-(itemTotals(state.added.values()).get(id)||0n));state.replacementTarget=shortage>0n?String(shortage):'';message();renderStock();document.getElementById('srReplacementTarget')?.focus();
  }
  function reallocateReplacementPicks() {
    if(!itemFirstReplacement())return;
    let left=num(state.replacementTarget);
    for(const [id,pick] of state.picks){
      const qty=pick.item_id===state.replacementItem?.item_id?min(left,remaining(pick)):0n;
      if(qty>0n){pick.quantity=String(qty);left-=qty;}else state.picks.delete(id);
    }
  }
  function applyReplacementTarget() {
    if(!itemFirstReplacement()||!state.replacementItem||state.summaryMode||state.stockLoading)return;
    const amount=integer(state.replacementTarget);
    if(amount===null||amount<1n){const error=document.getElementById('srReplacementTargetError');if(error){error.hidden=false;error.textContent='Enter a positive whole-number replacement quantity.';}return;}
    state.replacementTargetConfirmed=true;reallocateReplacementPicks();message();renderStock();
    if(!state.replacementStockLoaded||state.stockError)fetchStock(state.page);
  }
  function selectedLines() { return cfg.lines.filter(line => state.selected.has(line.key)); }
  function hasPoLine(line) { return !!line.operations_line_id; }
  function preparationLimit(line) {
    if (directMode) return num(line.outstanding_qty ?? line.remaining_eligible_qty ?? line.requested_qty);
    return hasPoLine(line) ? min(num(line.requested_qty),num(line.remaining_eligible_qty)) : num(line.requested_qty);
  }
  function initialCover(line) { return celiacRequest() ? String(preparationLimit(line)) : line.requested_qty; }
  function signedRemaining(value) {
    const raw=String(value ?? '').trim();
    return /^-?\d+$/.test(raw) ? BigInt(raw) : 0n;
  }
  function remainingLabel(line) { if(directMode)return fmt(line.outstanding_qty ?? line.remaining_eligible_qty);return hasPoLine(line) && line.remaining_qty !== null ? fmt(signedRemaining(line.remaining_qty)) : '—'; }
  function remainingCell(line) {
    const note = hasPoLine(line) && line.remaining_eligible_qty !== null && num(line.remaining_eligible_qty) !== signedRemaining(line.remaining_qty)
      ? `<small>Eligible to prepare: ${fmt(line.remaining_eligible_qty)}</small>` : '';
    return remainingLabel(line)+note;
  }
  function target(line) { return cfg.allowed ? num(state.covers.get(line.key)) : num(line.requested_qty); }
  function stockTarget(line) { return min(target(line),preparationLimit(line)); }
  function planningProblem() {
    if(asnMode()) return '';
    if (directMode && cfg.preparation_groups?.length) return '';
    if(directMode&&(!cfg.delivery_method||!['ORIGINAL','REPLACEMENT'].includes(cfg.delivery_method)))return 'Choose Original Delivery or Replacement Delivery before preparing stock.';
    if(directMode&&(cfg.delivery_method==='ORIGINAL'||selectedLines().length===1))return '';
    if (!cfg.allowed) return '';
    if (state.planning === 'item') return '';
    if (state.planning === 'group' && cfg.group_allowed && selectedLines().length >= 2) return '';
    return cfg.group_allowed && selectedLines().length >= 2 ? 'Choose Group by Group or Item by Item to continue.' : 'Choose Item by Item to continue.';
  }
  function targetLines() {
    if(directMode && cfg.preparation_groups?.length){const keys=cfg.preparation_groups[state.index]?.originals.map(row=>String(row.key))||[];return selectedLines().filter(line=>keys.includes(line.key));}
    const lines = selectedLines(); return state.planning === 'group' ? lines : (lines[state.index] ? [lines[state.index]] : []); }
  function activeKey() { if(directMode && cfg.preparation_groups?.length)return cfg.preparation_groups[state.index]?.key||'';const lines = targetLines(); return state.planning === 'group' ? `group:${lines.map(line => line.key).join('|')}` : (lines[0]?.key || ''); }
  function expectedKeys() {
    if(directMode && cfg.preparation_groups?.length)return cfg.preparation_groups.map(plan=>plan.key);
    const lines = selectedLines();
    return state.planning === 'group' ? (lines.length ? [`group:${lines.map(line=>line.key).join('|')}`] : []) : lines.map(line=>line.key);
  }
  // These maps and action locations exist only for this live page. A location
  // stores where to go, never an old copy of the user's quantities to roll back.
  const composerFields = ['method','methodChooser','picks','added','summaryMode','addedOnce','expandedProducts','replacementTarget','replacementTargetConfirmed','replacementItem','replacementTargets','replacementQuery','replacementItems','replacementItemPage','replacementItemPages','replacementItemSearched','replacementItemError','replacementStockLoaded','replacementStockAvailable',
    'declared','reason','search','warehouse','showSelected','page','stockRows','stockTotal','stockPages','stockError'];
  function composerCopy(source = state) {
    const copy = {};
    for (const name of composerFields) {
      const value = source[name];
      copy[name] = value instanceof Map ? new Map([...value].map(([key,row])=>[key,typeof row==='object'?{...row}:row]))
        : value instanceof Set ? new Set(value) : Array.isArray(value) ? value.map(row=>({...row})) : value && typeof value==='object' ? {...value} : value;
    }
    return copy;
  }
  function viewLocation() {
    return {step:state.step,key:state.composerKey || activeKey(),method:state.method,
      mode:state.methodChooser || !state.method ? 'choices' : state.summaryMode ? 'summary' : state.method==='unable' ? 'unable' : 'stock'};
  }
  function keepComposer() {
    if (state.step !== 3 || !state.composerKey) return;
    state.composers.set(state.composerKey,composerCopy());
    state.resumeKey=state.composerKey;
  }
  function rememberAction() {
    keepComposer();
    const location=viewLocation(), last=state.navigation.at(-1);
    if (!last || JSON.stringify(last)!==JSON.stringify(location)) state.navigation.push(location);
  }
  function loadComposer(key) {
    const saved=state.composers.get(key), plan=state.prepared.get(key);
    clearComposer(); state.composerKey=key;
    if(saved)Object.assign(state,composerCopy(saved));
    else if(plan){
      state.method=plan.method;state.added=new Map(plan.stocks.map(stock=>[currentSourceKey(stock),{...stock}]));
      state.declared=new Map(plan.originals.map(original=>[original.key,original.covered_qty]));
      state.reason=plan.reason;state.summaryMode=true;state.addedOnce=true;
      state.replacementTargets=new Map((plan.replacement_item_targets||[]).map(row=>[String(row.item_id),String(row.required_qty)]));
    }
    state.stockLoading=false;state.replacementItemLoading=false;
  }
  function showLocation(location) {
    if(location.step===3){
      const keys=expectedKeys();
      if(!keys.includes(location.key))return false;
      state.index=state.planning==='group'?0:keys.indexOf(location.key);
      loadComposer(location.key);
      state.methodChooser=!directMode && cfg.allowed && location.mode==='choices';
      state.summaryMode=location.mode==='summary';
      if(location.mode==='stock' && state.method==='unable')state.method=location.method || 'original';
      if(location.mode==='unable')state.method='unable';
    }
    state.step=location.step;message();render();
    if(state.step===3 && state.method && state.method!=='unable' && !state.methodChooser && !state.summaryMode)fetchStock(state.page);
    return true;
  }
  function backAction() {
    if(!cfg || state.busy || state.pdfBusy)return;
    keepComposer();stockAbort?.abort();stockSequence+=1;closeCalendar();
    while(state.navigation.length){if(showLocation(state.navigation.pop()))return;}
    if(state.editReturn){restoreEditor('suspend');return;}
    if(!directMode && state.step===3 && cfg.allowed && state.method && !state.methodChooser){
      state.methodChooser=true;state.summaryMode=false;message();render();return;
    }
    if(directMode && state.step<=2){showDirectRequirements();return;}
    state.step=state.step>2?2:1;message();render();
  }
  function enterStock() {
    rememberAction();
    const keys=expectedKeys(), key=keys.includes(state.resumeKey)?state.resumeKey:(keys.find(value=>!state.prepared.get(value)?.locked)||keys[0]);
    state.index=state.planning==='group'?0:Math.max(0,keys.indexOf(key));
    state.step=3;loadComposer(key);message();render();
    if(state.method && state.method!=='unable' && !state.methodChooser && !state.summaryMode)fetchStock(state.page);
  }
  function planProblems(plan) {
    const errors=[];
    const required=directMode?String(cfg.preparation_groups?.find(group=>group.key===plan.key)?.method||cfg.delivery_method||'').toLowerCase():'';
    if(required&&plan.method!==required)errors.push('The delivery method changed. Review and prepare stock using the selected delivery method.');
    for(const original of plan.originals){
      const line=cfg.lines.find(row=>row.key===original.key);if(!line)continue;
      if(String(original.qty_to_cover)!==String(target(line)))errors.push(`${line.item_name}: Qty to Cover changed from ${fmt(original.qty_to_cover)} to ${fmt(target(line))}. Edit this prepared selection and confirm its coverage again.`);
      else if(num(original.covered_qty)>stockTarget(line))errors.push(`${line.item_name}: prepared coverage exceeds its permitted quantity. Edit this selection.`);
    }
    const editor=state.composers.get(plan.key);
    if(editor){
      const quantities=new Map([...editor.added].map(([key,stock])=>[key,num(stock.quantity)]));
      for(const [key,stock] of editor.picks)quantities.set(key,(quantities.get(key)||0n)+num(stock.quantity));
      const originalIds=new Set(plan.originals.map(original=>cfg.lines.find(line=>line.key===original.key)?.item_id));
      const hasAlternative=[...editor.added.values(),...editor.picks.values()].some(stock=>!originalIds.has(stock.item_id));
      const targetChanged=!!plan.replacement_item_targets&&(editor.replacementTargets.size!==plan.replacement_item_targets.length||plan.replacement_item_targets.some(row=>String(editor.replacementTargets.get(row.item_id))!==String(row.required_qty)));
      const changed=targetChanged||editor.method!==plan.method || editor.picks.size>0 || ((plan.method==='unable'||(directMode&&plan.method==='replacement'&&!cfg.additional_shipment)) && editor.reason.trim()!==plan.reason)
        || quantities.size!==plan.stocks.length || plan.stocks.some(stock=>quantities.get(currentSourceKey(stock))!==num(stock.quantity))
;
      if(changed)errors.push(`${plan.originals.map(original=>cfg.lines.find(line=>line.key===original.key)?.item_name).filter(Boolean).join(', ')}: item changes are still being prepared. Open Edit and save them, or use Cancel Edit to keep the previous prepared selection.`);
    }
    return errors;
  }
  function preparationProblems() {
    const errors=[], plans=orderedPlans();
    if(!selectedLines().length)errors.push('Select at least one requested item.');
    if(planningProblem())errors.push(planningProblem());
    if(dateProblem())errors.push(dateProblem());
    for(const line of selectedLines()){
      const quantity=integer(cfg.allowed?state.covers.get(line.key):String(stockTarget(line)));
      if(quantity===null||quantity<(directMode&&(cfg.additional_shipment||cfg.preparation_groups?.some(plan=>plan.arrangement_id&&plan.originals.some(original=>original.key===line.key&&num(original.qty_to_cover)===0n)))?0n:1n)||quantity>preparationLimit(line))errors.push(`${line.item_name}: correct the selected quantity within its eligible limit.`);
      if(!plans.some(plan=>plan.originals.some(original=>original.key===line.key)))errors.push(`${line.item_name}: complete and confirm its stock preparation.`);
    }
    for(const plan of plans)errors.push(...planProblems(plan));
    if(directMode && (!plans.length || !plans.some(plan=>plan.stocks.some(stock=>num(stock.quantity)>0n))))errors.push('Select positive physical stock before confirming Transfer Out.');
    return [...new Set(errors)];
  }
  function changedSelectionsMarkup(includeActive = true) {
    const keys=new Set(expectedKeys()), inactive=new Set([...state.prepared.keys()].filter(key=>!keys.has(key)));
    const errors=includeActive?orderedPlans().flatMap(planProblems):[];
    for(const [key,editor] of state.composers)if(!keys.has(key) && (editor.added.size || editor.picks.size || editor.reason.trim()))inactive.add(key);
    if(inactive.size){
      const originalKeys=new Set([...inactive].flatMap(key=>key.startsWith('group:')?key.slice(6).split('|'):[key]));
      const names=cfg.lines.filter(line=>originalKeys.has(line.key)).map(line=>line.item_name);
      errors.push(`Earlier selections for ${names.join(', ')} are kept in this open page, but excluded from this response because the requested items or replacement planning changed. Restore those choices to use them, or prepare the newly selected items.`);
    }
    return errors.length?`<div class="sr-info" role="status"><strong>Review changed selections</strong>${errors.map(error=>`<p>${esc(error)}</p>`).join('')}</div>`:'';
  }
  function originalIds() { return new Set(targetLines().map(line => line.item_id)); }
  function isOriginal(source) { return originalIds().has(String(source.item_id)); }
  function currentSourceKey(source) { return String(source.allocation_id); }
  function normalizeSource(source) {
    return {...source,
      allocation_id:String(source.allocation_id), inventory_id:String(source.inventory_id), item_id:String(source.item_id),
      location_id:String(source.location_id ?? ''), warehouse_id:String(source.warehouse_id ?? ''), available_qty:String(source.available_qty ?? '0'),
      warehouse:source.warehouse || source.warehouse_name || '', location:source.location || source.location_name || '',
      batch:source.batch || source.batch_no || source.batch_number || '', mfg_date:source.mfg_date || '', exp_date:source.exp_date || source.expiry || ''};
  }
  function steps() {
    document.getElementById('srSteps').innerHTML = (asnMode()?['Select Items','ASN details']:directMode?['Source & Items','Transfer Out Date','Select Stock','Review & Confirm']:['Select Items','Confirm Delivery Date','Select Stock','Review & Send']).map((label, i) => `<div class="sr-step ${state.step === i + 1 ? 'is-active' : state.step > i + 1 ? 'is-complete' : ''}"${state.step === i + 1 ? ' aria-current="step"' : ''}><span class="sr-step-circle" aria-hidden="true">${state.step > i + 1 ? '✓' : i + 1}</span><span>${label}</span></div>`).join('');
  }
  function scheduledTimingText() {
    const timing = cfg.scheduled_delivery || {};
    if(timing.mode === 'RANGE')return dateLabel(timing.from,timing.to);
    return (timing.dates || cfg.scheduled_delivery_dates || []).map(dateText).join(', ') || 'Not recorded';
  }
  function scheduledTimingMarkup() {
    return bookedDelivery()?`<div class="sr-date-requested" id="srScheduledDeliveryDate"><span class="sr-date-icon" aria-hidden="true">▦</span><div><small>Scheduled Delivery Date</small><strong>${esc(scheduledTimingText())}</strong><small>The existing delivery schedule is unchanged.</small></div></div>`:'';
  }
  function reviewTimingMarkup() {
    if(directMode)return `<div class="sr-info sr-info-green" id="srReviewDeliveryDates"><strong>Transfer Out Date:</strong> <span id="srReviewTransferDate">${esc(dateText(state.from))}</span>${button('edit-delivery-date','Change Transfer Out Date','quiet','class="sr-button-small"')}${bookedDelivery()?`<br><strong>Scheduled Delivery Date:</strong> <span id="srReviewScheduledDate">${esc(scheduledTimingText())}</span>`:''}${cfg.asn_number?`<br><strong>ASN Number:</strong> <span id="srReviewAsnNumber">${esc(cfg.asn_number)}</span>`:''}</div>`;
    return `<div class="sr-info sr-info-green"><strong>Confirmed Delivery:</strong> ${esc(timingText())}${state.dateChoice === 'CHANGE' ? `<br><span>Change reason: ${esc(state.dateReason)}</span>` : ''}</div>`;
  }
  function summary() {
    const r = cfg.request, t = cfg.requested_timing;
    const po = cfg.selected_po?.po_number || cfg.selected_po?.label || r.po_number || (cfg.requires_po ? 'Select applicable Celiac Tender PO' : '—');
    const facts = [[privateRequest() ? 'Request Type' : 'PO Number', privateRequest() ? (r.type_label || 'Private / Cash') : po],['Area', r.area || r.area_name || '—'],...(!directMode && r.facility_name ? [['Facility Name', r.facility_name], ...(r.delivery_location ? [['Delivery Location', r.delivery_location]] : [])] : [['Hospital / Destination',r.hospital || r.destination || r.hospital_name || '—']]),directMode?['Delivery Method',cfg.delivery_method?deliveryMethodLabel(String(cfg.delivery_method).toLowerCase()):[...new Set((cfg.preparation_groups||[]).map(plan=>deliveryMethodLabel(plan.method)))].join(' · ')]:['Replacement Allowed',cfg.allowed ? 'Yes' : 'No · Original Only'],[directMode?'Source Document':'Requested Delivery',directMode?(cfg.sources||[]).map(source=>source.number||source.reference||source.id).join(', '):(t.from ? dateLabel(t.from,t.to) : t.label || 'Not recorded')]];
    if (directMode && r.celiac_note_reference) {
      facts.push(['Internal PO Number', r.internal_po], ['Delivery Note Number', r.celiac_note_reference]);
    }
    if(bookedDelivery()) {
      facts.push(['Scheduled Delivery Date',scheduledTimingText()],['Transfer Out Date',dateText(state.from)]);
      if(cfg.asn_number)facts.push(['ASN Number',cfg.asn_number]);
      const invoices=(cfg.sources||[]).filter(source=>source.kind==='INVOICE').map(source=>source.number||source.reference).filter(Boolean);
      if(invoices.length)facts.push(['Invoice Number',invoices.join(', ')]);
    }
    document.getElementById('srSummary').innerHTML = `<div class="sr-summary-head"><div class="sr-summary-ref"><strong>${esc(r.reference || r.request_number || '')}</strong><span>${esc(r.type_label || r.type || '')}</span></div><span class="sr-badge">${esc(r.status_label || r.status || 'Warehouse Review')}</span></div><dl class="sr-facts">${facts.map(([label,value],i) => `<div><dt>${label}</dt><dd${i === 3 ? ' class="sr-positive"' : ''}>${esc(value)}</dd></div>`).join('')}</dl>${celiacRequest() ? `<div class="sr-extra-facts"><span>Number of Breads<strong>${fmt(r.number_of_breads)}</strong></span><span>Number of Meals<strong>${fmt(r.number_of_meals)}</strong></span><span>Box Size<strong>${esc(r.box_size_label || r.box_size || '—')}</strong></span></div>` : ''}`;
  }
  function render() {
    if (!cfg || disposed) return;
    summary(); steps();
    if (state.step === 1) renderSelect();
    if (state.step === 2) asnMode() ? renderAsn() : renderDate();
    if (state.step === 3) renderStock();
    if (state.step === 4) renderReview();
    window.apexDateRanges?.mount();window.ApexBusinessDates?.mount(root);
  }
  function poPicker() {
    if (!celiacRequest() || cfg.po_locked) return '';
    if (cfg.selected_po && !cfg.requires_po && !state.poPickerOpen) return `<div class="sr-po-selector"><div class="sr-po-current"><span>Applicable Celiac Tender PO: <strong>${esc(cfg.selected_po.po_number || cfg.selected_po.label)}</strong></span>${button('change-po','Change PO','secondary','class="sr-button-small"')}</div></div>`;
    return `<div class="sr-po-selector"><h3>Select the applicable Celiac Tender PO</h3><p class="sr-help">Choose an eligible Sales PO to calculate its requested item quantities from the saved denomination requirements.</p><div class="sr-po-search"><input id="srPoQuery" class="sr-text-input" type="search" placeholder="Search PO number" aria-label="Search eligible Celiac Tender POs" value="${esc(state.poQuery)}" autocomplete="off">${button('search-po','Search','secondary',state.poLoading ? 'disabled' : '')}</div><div id="srPoResults">${poResults()}</div></div>`;
  }
  function poResults() {
    if (state.poLoading) return window.ApexModuleLoading?.localCard().outerHTML || '<p class="sr-help" role="status">Loading eligible POs…</p>';
    if (state.poError) return `<p class="sr-coverage-error" role="alert">${esc(state.poError)}</p>`;
    if (!state.poSearched) return '<p class="sr-inline-note">Search to view the POs available for this request.</p>';
    if (!state.poRows.length) return '<p class="sr-help">No eligible Celiac Tender POs match this search.</p>';
    return `<div class="sr-po-results">${state.poRows.map(po => `<button type="button" class="sr-po-result" data-action="select-po" data-po-id="${esc(po.id)}"><span><strong>${esc(po.po_number || po.label || po.text)}</strong>${po.area_name || po.status ? `<small>${esc([po.area_name,po.status].filter(Boolean).join(' · '))}</small>` : ''}</span><span>Select →</span></button>`).join('')}</div>${state.poPages > 1 ? `<div class="sr-pagination sr-po-pagination"><span>Page ${state.poPage} of ${state.poPages}</span><div class="sr-pagination-controls">${button('po-prev','Previous','secondary',state.poPage <= 1 ? 'disabled' : '')}${button('po-next','Next','secondary',state.poPage >= state.poPages ? 'disabled' : '')}</div></div>` : ''}`;
  }
  async function fetchPos(page = 1, submit = false) {
    const token = ++poSequence; poAbort?.abort(); poAbort = new AbortController();
    if (submit) state.poQuery = document.getElementById('srPoQuery')?.value.trim() ?? state.poQuery;
    state.poPage = page; state.poLoading = true; state.poSearched = true; state.poError = '';
    const host = document.getElementById('srPoResults'); if (host) host.innerHTML = poResults();
    try {
      const data = await jsonRequest(getUrl('po_search', {q:state.poQuery,page}), {signal:poAbort.signal});
      if (token !== poSequence || disposed) return;
      state.poRows = data.results || data.items || []; state.poPages = Math.max(1,Number(data.pages) || 1);
    } catch (error) { if (error.name !== 'AbortError' && token === poSequence) state.poError = error.message; }
    finally { if (token === poSequence && !disposed) { state.poLoading = false; const next = document.getElementById('srPoResults'); if (next) next.innerHTML = poResults(); } }
  }
  async function choosePo(id) {
    if(String(id)===state.selectedPo){state.poPickerOpen=false;renderSelect();return;}
    if(state.selectedPo && (state.selected.size || state.prepared.size || state.composers.size) && !(await window.erpConfirm({title:"Change PO",message:'Changing the Celiac PO clears its selected items and stock because they belong to the previous PO. Delivery timing and Warehouse remarks will be kept. Change PO?',confirmText:"Change PO"})))return;
    const current = generation; dataAbort?.abort(); dataAbort = new AbortController();
    message();state.busy=true; root.setAttribute('aria-busy','true'); stage.querySelectorAll('[data-action="select-po"]').forEach(el => el.disabled = true);
    try {
      const data = await jsonRequest(getUrl('data',{po_id:id}), {signal:dataAbort.signal});
      if (current !== generation || disposed) return;
      const timing={dateChoice:state.dateChoice,from:state.from,to:state.to,dateReason:state.dateReason,warehouseRemarks:state.warehouseRemarks};
      cfg = normalize(data); state = {...freshState(),...timing}; state.selectedPo = String(cfg.selected_po?.id || id); render();
    } catch (error) { if (error.name !== 'AbortError') {message(error.message,true); renderSelect();} }
    finally { if (!disposed && current===generation) {state.busy=false;root.setAttribute('aria-busy','false');} }
  }
  // This step exists only on an authorized PO request. Keep everything local
  // until final submission. Switching to Direct cannot include ASN inputs.
  const asnMode = () => standardPoRequest() && state.responseMethod === 'ASN';
  function responseMethods() {
    if (!standardPoRequest() || !cfg.asn_options) return '';
    const denied = !cfg.asn_options.create && !cfg.asn_options.existing;
    return `<div class="sr-planning" role="radiogroup" aria-label="Response method">
      <strong>Response method</strong>
      <label class="sr-radio-choice"><input id="srDirectReply" name="srResponseMethod" type="radio" value="DIRECT" ${asnMode() ? '' : 'checked'}>Direct</label>
      <label class="sr-radio-choice"><input id="srAsnReply" name="srResponseMethod" type="radio" value="ASN" ${asnMode() ? 'checked' : ''} ${denied ? 'disabled' : ''}>ASN</label>
      ${denied ? '<small>ASN Booking access is required.</small>' : ''}</div>`;
  }
  function renderAsn(mode = '', prefill = '') {
    const options=cfg.asn_options;
    const radios=`<div role="radiogroup" aria-label="Booking choice" class="sr-planning" id="srBookingChoice">
      <label class="sr-radio-choice"><input type="radio" name="srBookingMode" id="srNewBooking" value="new" required ${mode==='new'?'checked':''} ${options.create?'':'disabled'}>New Booking</label>
      <label class="sr-radio-choice"><input type="radio" name="srBookingMode" id="srExistingBooking" value="existing" required ${mode==='existing'?'checked':''} ${options.existing?'':'disabled'}>Existing Booking</label>
      </div>`;
    const shell=(body,hint)=>`<div class="sr-panel-body">${header('ASN details',hint)}
      <fieldset id="srAsnFields" data-mode="${mode}">${radios}${body}</fieldset></div>
      ${foot(button('send-asn','Send ASN Response','primary','id="srSendAsn"'+(mode==='new'?'':' disabled')))}`;
    if(mode!=='new'){
      stage.innerHTML=shell(`<div class="wf-fields" id="asnCreateReferences">
        <label for="asnNumber">ASN Number *<input id="asnNumber" required type="text" autocomplete="off" maxlength="120" data-enter-managed="true" ${mode?'':'disabled'}></label>
        ${mode?button('lookup-asn','Lookup','secondary','id="srLookupAsn" data-enter-managed="true"'):''}</div>
        <div id="srAsnMatch" aria-live="polite"></div>`,
        mode?'Look up an existing ASN to share its details. Stock and bookings will stay unchanged.':'Select New Booking or Existing Booking to continue.');
      const input=document.getElementById('asnNumber');
      input.value=prefill;
      input.addEventListener('input',()=>{
        input.lookupVersion=(input.lookupVersion||0)+1;
        input.match=null;
        document.getElementById('srAsnMatch').replaceChildren();
        document.getElementById('srSendAsn').disabled=true;
        message();
      });
      if(mode)input.focus();
      return;
    }
    const rows = selectedLines().map(line => {
      const id = idFor(line.key), limit = preparationLimit(line);
      return `<section class="sr-asn-line" data-asn-line="${keyAttr(line.key)}" id="srAsnLine-${id}">
        <div>${itemName(line)}<p class="sr-help">PO ${esc(line.po_number)} · Line ${esc(line.line_number)} · Requested ${fmt(line.requested_qty)} · Available to book ${fmt(line.remaining_eligible_qty)}</p></div>
        <label for="srAsnQty-${id}">Booked Quantity
          <input id="srAsnQty-${id}" type="text" class="sr-text-input" inputmode="numeric" value="${limit}" data-booking-qty required>
        </label>
        <div data-asn-optional hidden><label class="sr-radio-choice"><input type="checkbox" id="srAsnPick-${id}" data-asn-pick>Allocate stock now</label></div>
        <div class="sr-asn-picker" data-asn-picker hidden></div>
      </section>`;
    }).join('');
    stage.innerHTML=shell(document.getElementById('srAsnReferences').innerHTML+
      '<p id="srAsnHint" class="sr-help"></p>'+rows,'Confirm the selected PO lines and quantities. You can allocate stock later in ASN Booking.');
    const status = document.getElementById('asnStatus');
    for (const option of status.options) if (option.value === 'Approved' && !cfg.asn_options.approve) option.disabled = true;
    const fields = document.getElementById('srAsnFields');
    fields.querySelectorAll('[data-asn-line]').forEach(section => {
      const line = cfg.lines.find(item => item.key === section.dataset.asnLine);
      const picker = section.querySelector('[data-asn-picker]');
      const pick = section.querySelector('[data-asn-pick]');
      const chosen = new Map();
      section.asnChoice = {chosen, line, warehouse:'', page:1, sequence:0, loading:false};
      pick.onchange = async () => {
        const choice = section.asnChoice;
        choice.sequence++;
        choice.warehouse = '';
        chosen.clear();
        picker.hidden = !pick.checked;
        picker.replaceChildren();
        if (!pick.checked) return;
        const seq = choice.sequence;
        picker.textContent = 'Loading warehouses…';
        try {
          const result = await jsonRequest(getUrl('stock',{method:'asn',line_keys:line.key}));
          if (seq !== choice.sequence || !section.isConnected) return;
          picker.innerHTML = `<label>Warehouse <select id="srAsnWarehouse-${idFor(line.key)}" class="sr-text-input">
            <option value="">Choose Warehouse</option>${result.warehouses.map(w=>`<option value="${keyAttr(w.id)}">${esc(w.code)}</option>`).join('')}</select></label>
            <span data-asn-total aria-live="polite"></span><div data-asn-sources></div>`;
          const warehouse = picker.querySelector('select');
          warehouse.onchange = () => {
            choice.sequence++;
            choice.loading = false;
            choice.warehouse = warehouse.value;
            chosen.clear();
            picker.querySelector('[data-asn-sources]').replaceChildren();
            picker.querySelector('[data-asn-total]').textContent=warehouse.value?'Press Enter to search':'';
          };
          ApexEnter.bind(warehouse, () => {
            if(choice.warehouse!==warehouse.value)warehouse.onchange();
            if(choice.warehouse)loadAsnSources(section,1);
          });
        } catch (e) { if (seq === choice.sequence && picker.isConnected) picker.textContent = e.message; }
      };
    });
    function dateRule() {
      const approved = status.value === 'Approved', date = document.getElementById('asnDate');
      date.required = approved;
      date.dataset.businessDate = approved ? 'future' : 'planned';
      document.getElementById('asnDateTitle').textContent = approved ? 'Delivery Date *' : 'Delivery Date — Optional';
      const enabled = approved && cfg.asn_options.allocate;
      fields.querySelectorAll('[data-asn-optional]').forEach(block => block.hidden = !enabled);
      if (!enabled) fields.querySelectorAll('[data-asn-pick]:checked').forEach(pick=>{pick.checked=false;pick.onchange();});
      document.getElementById('srAsnHint').textContent = !approved ? 'Stock can be allocated once the ASN is Approved.' :
        'Approved requires a future delivery date.' + (enabled ? ' Select batches only if allocating now.' : ' Allocation requires ASN allocation permission.');
      window.ApexBusinessDates?.mount(fields);
    }
    status.onchange = dateRule;
    dateRule();
  }

  async function loadAsnSources(section, page) {
    const choice = section.asnChoice, seq = ++choice.sequence, key = choice.line.key;
    const host = section.querySelector('[data-asn-sources]'), total = section.querySelector('[data-asn-total]');
    const update = () => { total.textContent = 'Selected ' + fmt(sum(Array.from(choice.chosen.values(), stock=>stock.quantity))); };
    update();
    host.replaceChildren();
    choice.loading = false;
    if (!choice.warehouse) return;
    choice.loading = true;
    host.textContent = 'Loading available stock…';
    try {
      const result = await jsonRequest(getUrl('stock',{method:'asn',line_keys:key,warehouse_id:choice.warehouse,page}));
      if (!section.isConnected || choice.sequence !== seq) return;
      host.innerHTML = result.rows.map(s=>`<label class="sr-asn-source">Batch ${esc(s.batch)} · Expiry ${dateText(s.exp_date)} · ${esc(s.location)} · Available ${fmt(s.available_qty)}
        <input class="sr-text-input" type="text" inputmode="numeric" aria-label="Allocate batch ${esc(s.batch)}" data-asn-stock="${keyAttr(s.allocation_id)}" id="srAsnStock-${idFor(key)}-${idFor(s.allocation_id)}" value="${esc(choice.chosen.get(s.allocation_id)?.quantity||'')}" placeholder="0"></label>`).join('') || 'No eligible stock at this warehouse.';
      host.querySelectorAll('[data-asn-stock]').forEach(input => {
        const source = result.rows.find(s => s.allocation_id === input.dataset.asnStock);
        input.oninput = () => {
          const raw = input.value.trim();
          if (raw && integer(raw) !== 0n) choice.chosen.set(source.allocation_id,{...source,quantity:raw});
          else choice.chosen.delete(source.allocation_id);
          update();
        };
      });
      if (result.pages > 1) {
        for (const [title,delta] of [['Previous',-1],['Next',1]]) {
          const control = document.createElement('button');
          control.type='button';control.className='sr-button sr-button-secondary';
          control.id='srAsn'+title+'-'+idFor(key); control.textContent=title;
          control.disabled=page+delta<1 || page+delta>result.pages;
          control.onclick=()=>loadAsnSources(section,page+delta);
          host.appendChild(control);
        }
      }
    } catch (e) { if (section.isConnected && choice.sequence===seq) host.textContent=e.message; }
    finally { if (choice.sequence===seq) choice.loading=false; }
  }

  async function lookupAsn(){
    const fields=document.getElementById('srAsnFields');
    if (!asnMode() || state.busy || fields?.dataset.mode!=='existing')return;
    const input=fields.querySelector('#asnNumber'), lookup=fields.querySelector('#srLookupAsn');
    if(lookup.disabled || !input.reportValidity())return;
    const seq=input.lookupVersion=(input.lookupVersion||0)+1;
    const host=fields.querySelector('#srAsnMatch'), send=document.getElementById('srSendAsn');
    const keys=selectedLines().map(l=>l.key);
    lookup.disabled=true;send.disabled=true;input.match=null;message();
    host.textContent='Checking ASN…';
    try{
      const result=await jsonRequest(getUrl('validate_stock'),{method:'POST',
        headers:{'Content-Type':'application/json','X-CSRFToken':csrf},
        body:JSON.stringify({method:'asn-existing',asn_number:input.value.trim(),keys})});
      if(!fields.isConnected || seq!==input.lookupVersion || disposed)return;
      const a=result.booking;
      input.match={mode:'existing',id:a.id,asn_number:a.asn_number,keys,review:result.review};
      host.innerHTML=`<div class="sr-info"><strong>ASN ${esc(a.asn_number)}</strong> · ${esc(a.status)}
        ${a.proforma_number?' · Proforma '+esc(a.proforma_number):''}</div>
        <div class="sr-table-wrap"><table class="erp-table sr-table" id="srExistingLines" data-no-auto-pagination="true">
        <thead><tr><th>PO Number</th><th>Line</th><th>Item</th><th>Delivery Date</th><th>Booked Qty</th></tr></thead>
        <tbody>${a.lines.map(l=>`<tr><td>${esc(l.po_number)}</td><td>${esc(l.line_number)}</td><td>${esc(l.item)}</td>
          <td>${l.delivery_date?dateText(l.delivery_date):'Not scheduled'}</td><td>${fmt(l.booked_qty)}</td></tr>`).join('')}</tbody></table></div>`;
      send.disabled=false;
    }catch(error){
      if(fields.isConnected && seq===input.lookupVersion){host.replaceChildren();message(error.message,true);}
    }finally{lookup.disabled=false;}
  }


  async function sendAsn() {
    if (!asnMode() || state.busy || state.step!==2) return;
    const fields = document.getElementById('srAsnFields');
    for (const input of fields.querySelectorAll('input,select')) if (!input.reportValidity()) return;
    const choice=fields.querySelector('[name="srBookingMode"]:checked')?.value;
    if(!choice||choice!==fields.dataset.mode)return message('Choose New Booking or Existing Booking.',true);
    let asn;
    if(choice==='existing'){
      asn=fields.querySelector('#asnNumber').match;
      if(!asn)return message('Look up the existing ASN first.',true);
    }else{
    asn = {mode:'new',asn_number:document.getElementById('asnNumber').value.trim(),
      proforma_number:document.getElementById('asnProformaNumber').value.trim(),
      status:document.getElementById('asnStatus').value,delivery_date:document.getElementById('asnDate').value || null,lines:[]};
    for (const section of fields.querySelectorAll('[data-asn-line]')) {
      const {line,chosen,warehouse,loading} = section.asnChoice;
      const quantity=section.querySelector('[data-booking-qty]').value.trim();
      if (!preparationLimit(line)) return message(`Line ${line.line_number} has no quantity left to book. Choose Existing Booking to share a recorded ASN.`,true);
      if (num(quantity)<1n || num(quantity)>preparationLimit(line)) return message(`Line ${line.line_number} requires a booked quantity of 1–${fmt(preparationLimit(line))}.`,true);
      const current = {key:line.key,quantity};
      if (section.querySelector('[data-asn-pick]').checked) {
        const stocks = Array.from(chosen.values());
        if (loading || !warehouse || !stocks.length || stocks.some(s=>!num(s.quantity)||num(s.quantity)>num(s.available_qty)) || sum(stocks.map(s=>s.quantity))>num(quantity))
          return message(`Check the available batches and booked quantity for line ${line.line_number}, or clear Allocate stock now.`,true);
        current.allocation = {warehouse_id:warehouse, lines:stocks.map(({allocation_id,inventory_id,location_id,item_id,quantity})=>({allocation_id,inventory_id,location_id,item_id,quantity}))};
      }
      asn.lines.push(current);
    }
    }
    const content = {workflow:'STOCK_RESPONSE_V3',response_method:'ASN',context_token:cfg.context_token,
      workflow_cycle:cfg.workflow_cycle,version:cfg.version,asn};
    const serialized = JSON.stringify(content);
    if (serialized !== state.lastPayload) { state.submissionKey=uuid(); state.lastPayload=serialized; }
    content.submission_key=state.submissionKey;
    const current = generation, controls = [fields, document.getElementById('srSendAsn'),document.getElementById('srBack')];
    state.busy=true;controls.forEach(c=>c.disabled=true);message();root.setAttribute('aria-busy','true');
    try {
      const acknowledge=window.ApexWorkspaceSwitch?.captureSave?.(root);
      await submitReview(content);
      acknowledge?.();
      if (!disposed && current===generation) window.location.assign(cfg.urls.details);
    } catch (error) {
      if (disposed || current!==generation) return;
      controls.forEach(c=>c.disabled=false);state.busy=false;root.setAttribute('aria-busy','false');message(error.message,true);
    }
  }

  const selectionLimit=line=>asnMode() && cfg.asn_options.existing ? num(line.requested_qty) : preparationLimit(line);
  function renderSelect() {
    const privateMode = privateRequest(), tableName = `requested_${privateMode ? 'private' : 'po'}_${cfg.allowed && !asnMode() ? 'replacement' : 'original'}`;
    const rows = cfg.lines.map(line => {
      const checked = state.selected.has(line.key), value = checked ? state.covers.get(line.key) || '' : '';
      const eligible = selectionLimit(line)>0n;
      return `<tr data-line-key="${keyAttr(line.key)}" class="${checked ? 'is-selected' : ''}${eligible ? '' : ' sr-not-eligible'}" id="sr-line-${idFor(line.key)}">${td('select',`<input id="srSelectLine-${idFor(line.key)}" type="checkbox" data-select-line="${keyAttr(line.key)}" aria-label="Select ${esc(line.item_name)}"${checked ? ' checked' : ''}${eligible ? '' : ' disabled'}>`,'sr-select')}${privateMode ? '' : td('po_line',esc(line.po_line || '—'),'sr-mono')}${td('item',itemName(line),'sr-item')}${td('requested',fmt(line.requested_qty),'sr-number')}${td('remaining',remainingCell(line),'sr-number')}${cfg.allowed && !asnMode() ? td('cover',`<input type="text" inputmode="numeric" pattern="[0-9]*" autocomplete="off" class="sr-qty-input" data-cover-line="${keyAttr(line.key)}" value="${esc(value)}" placeholder="—" aria-label="Qty to Cover for ${esc(line.item_name)}"${checked ? '' : ' disabled'}><small class="sr-cell-error" data-cover-error="${keyAttr(line.key)}" hidden></small>`,'sr-number') : ''}</tr>`;
    }).join('');
    const help = asnMode() ? 'Select requested lines. New bookings require available PO quantity. Existing bookings can also be shared for fully booked lines.' : cfg.allowed ? (celiacRequest() ? 'Select eligible items. Qty to Cover fills up to the requested quantity and eligible PO remaining quantity, and can be reduced.' : privateMode ? 'Select items first. Qty to Cover automatically fills with Requested Qty and can be reduced.' : 'Select items first. Qty to Cover automatically fills with Requested Qty; reduce it where the eligible PO remaining quantity is lower.') : privateMode ? 'Select the requested items to prepare using their original stock.' : 'Select the requested items to prepare using their original stock, within their eligible PO remaining quantities.';
    stage.innerHTML = `<div class="sr-panel-body">${header('Select Requested Items',help, '<span class="sr-count" id="srSelectionCount"></span>')}${responseMethods()}${poPicker()}${state.poPickerOpen && state.selectedPo ? button('cancel-po','Keep Current PO','quiet','id="srKeepCurrentPo"') : ''}<div id="srChangedSelections">${changedSelectionsMarkup()}</div>${cfg.requires_po ? '' : table(tableName,rows,`sr-requested-table ${privateMode ? 'sr-private' : ''}`,'Requested items', {select:'<input type="checkbox" id="srSelectAll" aria-label="Select all eligible requested items">'})}${cfg.allowed && !cfg.requires_po && !asnMode() ? `<div class="sr-planning"><strong>Replacement planning</strong><label class="sr-radio-choice" for="srPlanningGroup"><input type="radio" id="srPlanningGroup" name="srPlanning" value="group"${state.planning === 'group' ? ' checked' : ''}>Group by Group</label><label class="sr-radio-choice" for="srPlanningItem"><input type="radio" id="srPlanningItem" name="srPlanning" value="item"${state.planning === 'item' ? ' checked' : ''}>Item by Item</label></div><p class="sr-planning-message" id="srPlanningMessage" role="status" hidden></p>` : ''}</div>${foot(`<span class="sr-footer-note" id="srSelectedTotal"></span>${button('continue-date',asnMode()?'Next →':'Continue to Delivery Date →','primary','id="srContinueDate" disabled')}`,false)}`;
    updateSelection();
  }
  function updateSelection() {
    const chosen = selectedLines(); let valid = chosen.length > 0 && !cfg.requires_po;
    for (const line of cfg.lines) {
      const selected = state.selected.has(line.key), limit = selectionLimit(line);
      const row = document.getElementById(`sr-line-${idFor(line.key)}`);
      row?.classList.toggle('is-selected',selected);
      const check = row?.querySelector('[data-select-line]'); if (check) {check.checked = selected;check.disabled=limit===0n;}
      if(selected && limit===0n)valid=false;
      const input = row?.querySelector('[data-cover-line]'), error = row?.querySelector('[data-cover-error]');
      if (input) {
        input.disabled = !selected || asnMode();
        if (!selected) input.value = '';
        else if (document.activeElement !== input) input.value = state.covers.get(line.key) || '';
        const n = integer(state.covers.get(line.key));
        const problem = selected && !asnMode() && (n === null || n < 1n || n > limit);
        input.setAttribute('aria-invalid', String(problem));
        if (error) {error.textContent = problem ? (limit ? `Enter 1–${fmt(limit)}, within Requested Qty${hasPoLine(line) ? ' and eligible PO Remaining Qty' : ''}.` : 'No eligible PO remaining quantity for positive preparation.') : ''; error.hidden = !problem;}
        if (problem) valid = false;
      }
    }
    const count = document.getElementById('srSelectionCount'); if (count) count.textContent = `${chosen.length} selected`;
    const total = document.getElementById('srSelectedTotal'); if (total) total.textContent = `${fmt(chosen.reduce((a,l) => a + target(l),0n))} ${cfg.allowed ? 'to cover' : 'requested'}`;
    const selectAll = document.getElementById('srSelectAll'), eligible = cfg.lines.filter(line => selectionLimit(line)>0n);
    if (selectAll) {selectAll.checked = eligible.length > 0 && eligible.every(line => state.selected.has(line.key)); selectAll.indeterminate = chosen.length > 0 && !selectAll.checked; selectAll.disabled = !eligible.length;}
    const group = stage.querySelector('input[name="srPlanning"][value="group"]');
    if (group) {
      group.disabled = !cfg.group_allowed || chosen.length < 2;
      group.title = !cfg.group_allowed ? 'Group replacement is not available for this request.' : chosen.length < 2 ? 'Select at least two eligible requested items.' : '';
      if(group.disabled && state.planning === 'group')state.planning='';
      for(const option of stage.querySelectorAll('input[name="srPlanning"]'))option.checked=state.planning===option.value;
    }
    const planningError=planningProblem(), hint=document.getElementById('srPlanningMessage');
    if(hint){hint.hidden=!planningError||chosen.length===0;hint.textContent=planningError;}
    if(planningError)valid=false;
    const next = document.getElementById('srContinueDate'); if (next) next.disabled = !valid;
    const changes=document.getElementById('srChangedSelections');if(changes)changes.innerHTML=changedSelectionsMarkup();
  }
  function renderDate() {
    if(directMode){
      stage.innerHTML=`<div class="sr-panel-body">${header('Confirm Transfer Out Date','Record the actual date when goods leave the warehouse.')}${changedSelectionsMarkup()}${scheduledTimingMarkup()}<div class="sr-date-requested"><span class="sr-date-icon" aria-hidden="true">▦</span><div><small>Delivery destination</small><strong>${esc(cfg.destination_name||cfg.request.destination||'—')}</strong></div></div><label class="sr-field sr-direct-date"><span>Transfer Out Date</span><input id="srActualDeliveryDate" data-business-date="actual" type="date" value="${esc(state.from)}" required><small class="sr-field-hint">DD-MM-YYYY · Asia/Riyadh</small></label><p id="srTransferDateError" class="sr-coverage-error" role="alert" hidden></p></div>${foot(button('continue-stock',cfg.allocation_complete?'Continue to Review →':'Continue to Select Stock →','primary','id="srContinueStock"'))}`;
      window.ApexBusinessDates?.mount(root);state.from=document.getElementById('srActualDeliveryDate').value;state.to=state.from;updateDate();return;
    }
    const t = cfg.requested_timing, confirmed = state.dateChoice === 'CONFIRM';
    stage.innerHTML = `<div class="sr-panel-body">${header('Confirm Delivery Date','Confirm the requested timing or propose a different date before selecting stock.')}${changedSelectionsMarkup()}<div class="sr-date-requested"><span class="sr-date-icon" aria-hidden="true">▦</span><div><small>Requested Delivery</small><strong>${esc(t.from ? dateLabel(t.from,t.to) : t.label || 'Not recorded')}</strong></div></div><div class="sr-date-options"><label class="sr-date-choice"><input type="radio" name="srDateChoice" value="CONFIRM"${confirmed ? ' checked' : ''}><span><strong>Confirm Requested Date</strong><small>Use the requester’s delivery timing.</small></span></label><label class="sr-date-choice"><input type="radio" name="srDateChoice" value="CHANGE"${confirmed ? '' : ' checked'}><span><strong>Change Date</strong><small>Propose a date or an inclusive date range.</small></span></label></div><div class="sr-date-fields" id="srChangedDate"${confirmed ? ' hidden' : ''}><label class="sr-field"><span>Warehouse Delivery Date</span><div class="apex-date-range" data-date-range="warehouse_response_delivery" data-date-label="Warehouse Delivery Date" data-date-rule="planned"><button type="button" class="apex-range-trigger" aria-haspopup="dialog" aria-expanded="false"><span data-range-display>Select Date</span><span aria-hidden="true">▾</span></button><input type="hidden" data-range-bound="from" value="${esc(state.from)}"><input type="hidden" data-range-bound="to" value="${esc(state.to)}"></div><small class="sr-field-hint">DD-MM-YYYY · Asia/Riyadh</small></label><label class="sr-field"><span>Reason for changing the delivery date</span><textarea id="srDateReason" maxlength="2000" rows="3" placeholder="Explain the proposed change">${esc(state.dateReason)}</textarea></label></div></div>${foot(button('continue-stock','Continue to Select Stock →','primary','id="srContinueStock"'))}`;
    updateDate();
  }
  function dateProblem() {
    if(directMode){
      if(bookedDelivery()) {
        const dates=cfg.scheduled_eligibility_dates||[],limit=cfg.scheduled_date_limit;
        if(cfg.scheduled_delivery_eligible===false || (limit && dates.some(value=>value>limit)))
          return cfg.scheduled_delivery_error||'The scheduled delivery date is more than 10 days in the future. Transfer Out is permitted up to 10 calendar days before the scheduled delivery date.';
      }
      if(!validDate(state.from))return 'Select the actual Transfer Out date.';
      const today=cfg.business_today||window.ApexBusinessDates?.today();
      return today&&state.from>today?'Transfer Out date cannot be in the future.':'';
    }
    if (state.dateChoice === 'CONFIRM') return cfg.requested_timing.from ? '' : 'No requested delivery date was recorded. Choose Change Date and enter the delivery timing.';
    if (!validDate(state.from) || !validDate(state.to) || state.to < state.from) return 'Select a valid delivery date or date range.';
    const today = window.ApexBusinessDates?.today();
    if (today && state.from < today) return 'The delivery date cannot be in the past.';
    if (!state.dateReason.trim()) return 'Enter a reason for changing the delivery date.';
    return '';
  }
  function updateDate() { const problem=dateProblem(),next = document.getElementById('srContinueStock'); if (next) next.disabled = !!problem; const hint=document.getElementById('srTransferDateError');if(hint){hint.textContent=problem;hint.hidden=!problem;} }
  function deliveryTiming() {
    if(directMode)return {choice:'CONFIRM',mode:'SINGLE',from:state.from,to:state.from,reason:''};
    if (state.dateChoice === 'CONFIRM') return {choice:'CONFIRM', mode:cfg.requested_timing.mode,from:cfg.requested_timing.from,to:cfg.requested_timing.to,reason:''};
    return {choice:'CHANGE',mode:state.from === state.to ? 'SINGLE' : 'RANGE',from:state.from,to:state.to,reason:state.dateReason.trim()};
  }
  function timingText() { const t = deliveryTiming(); return t.from ? dateLabel(t.from,t.to) : 'Not recorded'; }

  function sourceOrder(a,b) {
    const exp = String(a.exp_date || '9999-12-31').localeCompare(String(b.exp_date || '9999-12-31'));
    const mfg = String(a.mfg_date || '9999-12-31').localeCompare(String(b.mfg_date || '9999-12-31'));
    if (exp || mfg) return exp || mfg;
    const left = num(a.allocation_id), right = num(b.allocation_id);
    return left < right ? -1 : left > right ? 1 : 0;
  }
  function otherUsage(source) {
    const id = currentSourceKey(source), key = activeKey(); let used = 0n;
    for (const planKey of expectedKeys()) {
      if(planKey===key)continue;
      const editor=state.composers.get(planKey);
      const stocks=editor?[...editor.added.values(),...editor.picks.values()]:state.prepared.get(planKey)?.stocks || [];
      for(const stock of stocks)if(currentSourceKey(stock)===id)used+=num(stock.quantity);
    }
    // An explicit history edit also respects the suspended active item's picks.
    const suspended = state.editReturn;
    if (suspended?.step === 3 && suspended.activeKey !== key && !state.prepared.has(suspended.activeKey) && !state.composers.has(suspended.activeKey)) {
      for (const stock of [...suspended.added.values(),...suspended.picks.values()]) if (currentSourceKey(stock) === id) used += num(stock.quantity);
    }
    return used;
  }
  function available(source) { return max(0n,num(source.available_qty) - otherUsage(source)); }
  function currentStocks() {
    const merged = new Map([...state.added].map(([id,stock])=>[id,{...stock}]));
    for (const [id,stock] of (state.summaryMode ? [] : state.picks)) {
      const prior = merged.get(id), added = integer(prior?.quantity ?? '0'), picked = integer(stock.quantity);
      merged.set(id,{...stock,quantity:added !== null && picked !== null ? String(added+picked) : stock.quantity});
    }
    return [...merged.values()];
  }
  function remaining(source) { return max(0n,available(source)-num(state.added.get(currentSourceKey(source))?.quantity)); }
  function approvedPlan(){return directMode?cfg.preparation_groups?.find(plan=>plan.key===activeKey()):null;}
  function protectedQuantity(source){return sum((approvedPlan()?.stocks||[]).filter(stock=>String(stock.allocation_id)===String(source.allocation_id)).map(stock=>stock.quantity));}
  function maxPick(source) {
    let limit = remaining(source);
    if(itemFirstReplacement()){
      if(!state.replacementTargetConfirmed||source.item_id!==state.replacementItem?.item_id)return 0n;
      const selected=sum([...state.picks.values()].filter(stock=>stock.allocation_id!==source.allocation_id).map(stock=>stock.quantity));
      limit=min(limit,max(0n,num(state.replacementTarget)-selected));
    }
    const approved=approvedPlan();
    if(approved?.physical_required_qty){const current=sum(currentStocks().filter(stock=>stock.allocation_id!==source.allocation_id).map(stock=>stock.quantity))+num(state.added.get(currentSourceKey(source))?.quantity);limit=min(limit,max(0n,num(approved.physical_required_qty)-current));}
    if (state.method === 'original' && isOriginal(source)) {
      const targetTotal = targetLines().filter(line => line.item_id === source.item_id).reduce((a,line) => a + stockTarget(line),0n);
      const added = [...state.added.values()].filter(pick=>pick.item_id===source.item_id).reduce((a,pick)=>a+num(pick.quantity),0n);
      const elsewhere = added + [...state.picks.values()].filter(pick => pick.item_id === source.item_id && pick.allocation_id !== source.allocation_id).reduce((a,pick) => a + num(pick.quantity),0n);
      limit = min(limit,max(0n,targetTotal-elsewhere));
    }
    return limit;
  }
  function maxTotalPick(source) {
    let limit = available(source);
    if(itemFirstReplacement()){
      const selected=sum([...state.added.values()].filter(stock=>stock.item_id===source.item_id&&stock.allocation_id!==source.allocation_id).map(stock=>stock.quantity));
      limit=min(max(0n,limit-num(state.picks.get(currentSourceKey(source))?.quantity)),max(0n,num(state.replacementTargets.get(source.item_id))-selected));
    }
    const approved=approvedPlan();
    if(approved?.physical_required_qty){const others=sum(currentStocks().filter(stock=>stock.allocation_id!==source.allocation_id).map(stock=>stock.quantity));limit=min(limit,max(0n,num(approved.physical_required_qty)-others));}
    if (state.method === 'original' && isOriginal(source)) {
      const targetTotal = targetLines().filter(line=>line.item_id===source.item_id).reduce((a,line)=>a+stockTarget(line),0n);
      const elsewhere = currentStocks().filter(pick=>pick.item_id===source.item_id && pick.allocation_id!==source.allocation_id).reduce((a,pick)=>a+num(pick.quantity),0n);
      limit = min(limit,max(0n,targetTotal-elsewhere));
    }
    return limit;
  }
  function coverage() {
    const lines = targetLines(), stocks = currentStocks();
    const originalBy = new Map(lines.map(line => [line.key,0n])), coveredBy = new Map();
    const exactByItem = new Map();
    for (const stock of stocks) if (isOriginal(stock)) exactByItem.set(stock.item_id,(exactByItem.get(stock.item_id) || 0n) + num(stock.quantity));
    // Replacement covers the specified requirement, independent of whether its
    // physical pool contains original products, alternative products, or both.
    if (state.method === 'replacement') {
      for (const line of lines) coveredBy.set(line.key,approvedPlan()?.allow_partial?num(state.declared.get(line.key)??String(target(line))):target(line));
    } else {
      for (const line of lines) {
        const amount = min(stockTarget(line),exactByItem.get(line.item_id) || 0n);
        originalBy.set(line.key,amount);coveredBy.set(line.key,amount);
        exactByItem.set(line.item_id,(exactByItem.get(line.item_id) || 0n)-amount);
      }
    }
    const alternatives = stocks.filter(stock => !isOriginal(stock) && num(stock.quantity)>0n);
    const partialReplacement=state.method==='replacement'&&approvedPlan()?.allow_partial;
    const declaredValid=!partialReplacement||lines.every(line=>{const n=integer(state.declared.get(line.key)??String(target(line)));return n!==null&&n>=0n&&n<=target(line);});
    return {stocks, originalBy, coveredBy, needsDeclaration:partialReplacement, declaredValid,
      overflow:state.method === 'original' && [...exactByItem.values()].some(value=>value>0n),
      actual:sum(stocks.map(stock=>stock.quantity)), covered:sum([...coveredBy.values()]),
      original:sum(stocks.filter(isOriginal).map(stock=>stock.quantity)), alternative:sum(alternatives.map(stock=>stock.quantity)),
      target:lines.reduce((total,line)=>total+target(line),0n), requested:sum(lines.map(line=>line.requested_qty))};
  }
  function stockProblems(complete = true) {
    if (!state.method) return ['Choose how to supply this item.'];
    const targetProblem=replacementTargetProblem(complete);if(targetProblem)return [targetProblem];
    if (state.method === 'unable') return state.reason.trim() ? [] : ['Enter a reason for being unable to provide the selected item.'];
    const cov = coverage(), errors = [];
    if(complete && state.summaryMode && state.picks.size)errors.push('Additional batch selections are preserved. Choose Add More Stock, then Add to Response or remove those selections before continuing.');
    if (!cov.stocks.length) return ['Select at least one stock batch.'];
    for (const stock of [...state.added.values(),...state.picks.values()]) {
      const q = integer(stock.quantity);
      if (q === null || q < 1n) errors.push(`Enter a positive whole-number Delivery Qty for ${stock.item_name}, batch ${stock.batch || '—'}.`);
    }
    for (const stock of cov.stocks) {
      const total=integer(stock.quantity);
      if(total===null)errors.push(`Accumulated Delivery Qty for ${stock.item_name}, batch ${stock.batch || '—'}, exceeds the supported whole-number quantity.`);
      else if (total > available(stock)) errors.push(`Delivery Qty for ${stock.item_name}, batch ${stock.batch || '—'}, exceeds the ${fmt(available(stock))} units available for this preparation.`);
    }
    const approved=approvedPlan();
    if(approved){
      for(const source of approved.stocks){const actual=cov.stocks.find(stock=>stock.allocation_id===source.allocation_id);if(!approved.allow_partial&&num(actual?.quantity)<num(source.quantity))errors.push('Existing approved batch quantities must be preserved. Add only the missing allocation.');if(approved.allow_partial&&num(actual?.quantity)>num(source.quantity))errors.push('This batch quantity exceeds its remaining booked allocation.');}
      if(approved.physical_required_qty&&cov.actual>num(approved.physical_required_qty))errors.push(`The approved physical quantity is ${fmt(approved.physical_required_qty)}. Add only its missing allocation.`);
      else if(approved.physical_required_qty&&!approved.allow_partial&&complete&&cov.actual!==num(approved.physical_required_qty))errors.push(`Complete the approved physical quantity of ${fmt(approved.physical_required_qty)} before continuing.`);
    }
    if (cov.overflow) errors.push(directMode?'Original stock quantity exceeds the applicable outstanding original quantity.':'Original stock quantity exceeds Requested Qty, Qty to Cover or eligible PO Remaining Qty.');
    if (state.method === 'original' && cov.alternative > 0n) errors.push('Original supply can contain only the selected original item IDs.');
    if (cov.needsDeclaration && !cov.declaredValid) errors.push('Covered Qty must be a positive whole number for each selected item, at least the supplied original quantity and no greater than Qty to Cover.');
    if(directMode&&state.method==='replacement'&&!state.reason.trim()&&!cfg.additional_reason)errors.push('Enter the reason for this authorized Replacement delivery.');
    if (cov.actual === 0n) errors.push('Select a positive Delivery Qty.');
    return [...new Set(errors)];
  }
  function targetHeader() {
    const lines = targetLines();
    if (state.planning === 'group' || lines.length > 1) {
      const rows = lines.map(line => `<tr data-line-key="${keyAttr(line.key)}">${td('po_line',esc(line.po_line || '—'),'sr-mono')}${td('item',itemName(line),'sr-item')}${td('requested',fmt(line.requested_qty),'sr-number')}${td('remaining',remainingCell(line),'sr-number')}${td('cover',fmt(target(line)),'sr-number')}</tr>`).join('');
      return `<div id="srGroup-${idFor(activeKey())}" class="sr-group-card"><div class="sr-section-title"><h3>Selected Group</h3><span class="sr-count">${lines.length} requested items</span></div>${table('group_items',rows,'sr-group-table','Requested items in this group')}</div>`;
    }
    const line = lines[0]; if (!line) return '';
    return `<div id="srTarget-${idFor(line.key)}" class="sr-target"><div class="sr-target-name"><small>Item ${state.index+1} of ${selectedLines().length}${privateRequest() ? '' : ` · PO Line ${esc(line.po_line || '—')}`}</small><strong>${esc(line.item_name)}</strong><div class="sr-target-meta">${meta(line) ? `<span>${esc(meta(line))}</span>` : ''}<span>Requested Qty: ${fmt(line.requested_qty)}</span><span>Remaining Qty: ${remainingLabel(line)}</span>${hasPoLine(line)&&line.remaining_eligible_qty!==null&&num(line.remaining_eligible_qty)!==signedRemaining(line.remaining_qty)?`<span>Eligible to prepare: ${fmt(line.remaining_eligible_qty)}</span>`:''}</div></div><div class="sr-target-total"><small>${directMode&&state.method==='original'?'Outstanding Qty':cfg.allowed ? 'Qty to Cover' : 'Requested Qty'}</small><strong>${fmt(target(line))}</strong></div></div>`;
  }
  function methodButtons() {
    const options = [['original','▣','Original Item','Use the original product and cover its actual delivered quantity.'],['replacement','⇄','Replacement','Choose original or alternative products to cover the specified Qty to Cover.']];
    if (directMode && cfg.additional_shipment) options.splice(0,1);
    if (!directMode) options.push(['unable','⊘','Unable to Deliver','Explain why stock cannot be supplied.']);
    return `<div class="sr-methods">${options.map(([key,icon,title,hint]) => `<button id="srMethod-${idFor(activeKey())}-${key}" type="button" class="sr-method ${key === 'unable' ? 'sr-method-unable' : ''} ${state.method === key ? 'is-selected' : ''}" data-action="method" data-method="${key}" aria-pressed="${state.method === key}"><span class="sr-method-icon" aria-hidden="true">${icon}</span><strong>${title}</strong><small>${hint}</small></button>`).join('')}</div>`;
  }
  function stockToolbar() {
    return `<div class="sr-toolbar"><label class="sr-search-field"><span>Search stock</span><div class="sr-search"><input id="srStockSearch" type="search" class="sr-text-input" placeholder="${itemFirstReplacement()?'Batch number':'Item, code, NUPCO or batch'}" autocomplete="off" value="${esc(state.search)}" aria-label="Search stock by item, code, NUPCO or batch">${button('search-stock','Search','secondary')}</div></label><label><span>Warehouse</span><select id="srWarehouse" class="sr-filter-select" aria-label="Filter stock by warehouse">${warehouseOptions()}</select></label><label class="sr-show-selected"><input type="checkbox" id="srShowSelected"${state.showSelected ? ' checked' : ''}>Show Selected Stock <span id="srSelectedStockCount">(${itemFirstReplacement()?state.picks.size:currentStocks().length})</span></label></div>`;
  }
  function warehouseOptions() {
    return '<option value="">All Warehouses</option>' + state.warehouses.map(warehouse => `<option value="${esc(warehouse.id)}"${String(warehouse.id) === state.warehouse ? ' selected' : ''}>${esc(warehouse.label || warehouse.name)}</option>`).join('');
  }
  function stockRowsView() {
    if (!state.showSelected) return state.stockRows;
    // Selected rows remain inspectable across any server search or page.
    return (itemFirstReplacement()?[...state.picks.values()]:currentStocks()).sort(sourceOrder);
  }
  function stockResults() {
    if (state.stockLoading && !state.showSelected) return window.ApexModuleLoading?.localCard('Eligible Stock').outerHTML || 'Loading eligible stock…';
    if (state.stockError && !state.showSelected) return `<div class="sr-info" role="alert">${esc(state.stockError)} ${button('retry-stock','Retry','secondary','class="sr-button-small"')}</div>`;
    const rows = stockRowsView().map(source => {
      const id = currentSourceKey(source), pick = state.picks.get(id), original = isOriginal(source), limit = maxPick(source), value = pick?.quantity ?? '';
      const q = integer(value), invalid = !!pick && (q === null || q < 1n || q > limit);
      return `<tr id="sr-stock-${idFor(id)}" data-stock-id="${esc(id)}" class="${pick ? 'is-selected' : ''}">${td('select',`<input id="srPickStock-${idFor(id)}" type="checkbox" data-pick-stock="${esc(id)}" aria-label="Select ${esc(source.item_name)}, batch ${esc(source.batch || '—')}, ${esc(source.location || source.warehouse)}"${pick ? ' checked' : ''}${!pick && limit === 0n ? ' disabled' : ''}>`,'sr-select')}${itemFirstReplacement()?'':td('item',`${itemName(source)}${cfg.allowed ? `<span class="sr-stock-type${original ? '' : ' is-alternative'}">${original ? 'Original' : 'Alternative'}</span>` : ''}`,'sr-item')}${td('batch',esc(source.batch || '—'),'sr-mono')}${td('mfg',dateText(source.mfg_date))}${td('exp',dateText(source.exp_date))}${td('location',`${esc(source.warehouse || '—')}<small>${esc(source.location || '—')}</small>`)}${td('available',`${fmt(remaining(source))}${state.added.has(id)?`<small class="sr-availability-note">${fmt(state.added.get(id).quantity)} already added</small>`:''}${otherUsage(source)>0n ? `<small class="sr-availability-note">${fmt(otherUsage(source))} selected elsewhere</small>` : ''}`,'sr-number')}${td('quantity',`<input type="text" inputmode="numeric" pattern="[0-9]*" autocomplete="off" id="srStockQty-${idFor(id)}" class="sr-qty-input" data-stock-qty="${esc(id)}" value="${esc(value)}" placeholder="0" aria-label="Delivery Qty for ${esc(source.item_name)}, batch ${esc(source.batch || '—')}, ${esc(source.location)}" aria-invalid="${invalid}"${pick ? '' : ' disabled'}${itemFirstReplacement()?' readonly':''}><small class="sr-cell-error" data-stock-error="${esc(id)}"${invalid ? '' : ' hidden'}>${invalid ? `Enter 1–${fmt(limit)}.` : ''}</small>`,'sr-number')}</tr>`;
    }).join('');
    const empty = state.showSelected ? 'No stock selected yet.' : 'No eligible stock matches this selection. Try another search or warehouse.';
    return table(itemFirstReplacement()?'replacement_item_stock':'stock',rows || `<tr><td class="sr-empty" colspan="${itemFirstReplacement()?7:8}">${empty}</td></tr>`,itemFirstReplacement()?'sr-stock-table sr-item-first-stock':'sr-stock-table','Eligible stock batches',{select:'<span class="sr-visually-hidden">Select</span>',available:itemFirstReplacement()?'Available Qty':state.added.size?'Remaining Selectable':'Available Qty',quantity:itemFirstReplacement()?'Selected Qty':state.added.size?'Additional Qty':'Delivery Qty'}) + `<div class="sr-pagination"><span>${state.showSelected ? `${itemFirstReplacement()?state.picks.size:currentStocks().length} selected stock positions` : `${state.stockTotal.toLocaleString('en-US')} stock positions · FEFO preferred`}</span>${state.showSelected ? '' : `<div class="sr-pagination-controls">${button('stock-prev','Previous','secondary',`class="sr-button-small"${state.page <= 1 ? ' disabled' : ''}`)}<span>Page ${state.page} of ${state.stockPages}</span>${button('stock-next','Next','secondary',`class="sr-button-small"${state.page >= state.stockPages ? ' disabled' : ''}`)}</div>`}</div>`;
  }
  function groupProducts(stocks) {
    const products = new Map();
    for (const stock of stocks) {
      let product = products.get(stock.item_id);
      if (!product) {product = {...stock, quantity:0n, sources:[]};products.set(stock.item_id,product);}
      product.quantity += num(stock.quantity); product.sources.push(stock);
    }
    for (const product of products.values()) product.sources.sort(sourceOrder);
    return [...products.values()];
  }
  function replacementRequiredText(product){const required=num(state.replacementTargets.get(product.item_id));return `Required: ${fmt(required)}${required>product.quantity?` · Short: ${fmt(required-product.quantity)}`:''}`;}
  function selectedStockSummary() {
    const stocks = itemFirstReplacement()?[...state.added.values()]:currentStocks();
    if (!stocks.length) return itemFirstReplacement()?'<section class="sr-selected-stock" id="srPreparedResponse"><div class="sr-section-title"><h3>Prepared Response</h3></div><p class="sr-inline-note">Items appear here only after Add to Response.</p></section>':'';
    const products = groupProducts(stocks);
    const batches = new Set(stocks.map(stock=>stock.inventory_id)).size;
    const rows = products.map(product=>{
      const expanded = state.expandedProducts.has(product.item_id), batchCount = new Set(product.sources.map(stock=>stock.inventory_id)).size;
      const detailsId = `sr-selected-batches-${idFor(activeKey())}-${idFor(product.item_id)}`;
      const batches = button('toggle-product',`View Batches (${batchCount})`,'quiet',`class="sr-button-small" data-item-id="${esc(product.item_id)}" aria-expanded="${expanded}" aria-controls="${detailsId}"`);
      const actions = `<div class="sr-product-actions">${button('edit-product','Edit','quiet',`class="sr-button-small" data-item-id="${esc(product.item_id)}" aria-label="Edit batches for ${esc(product.item_name)}"`)}${button('remove-product','Remove','quiet',`class="sr-button-small" data-item-id="${esc(product.item_id)}" aria-label="Remove ${esc(product.item_name)} from this selection"`)}</div>`;
      const details = product.sources.map(source=>{
        const limit=maxTotalPick(source), q=integer(source.quantity), invalid=q===null||q<1n||q>limit;
        return `<div class="sr-selected-batch" data-selected-batch="${esc(source.allocation_id)}" id="sr-selected-batch-${idFor(activeKey())}-${idFor(source.allocation_id)}"><div><small>Batch Number</small><strong>${esc(source.batch||'—')}</strong></div><div><small>MFG Date</small><span>${dateText(source.mfg_date)}</span></div><div><small>EXP Date</small><span>${dateText(source.exp_date)}</span></div><div><small>Warehouse / Location</small><span>${esc(source.warehouse||'—')}<br>${esc(source.location||'—')}</span></div><label><small>Selected Batch Qty</small><input type="text" inputmode="numeric" pattern="[0-9]*" autocomplete="off" id="srSelectedQty-${idFor(activeKey())}-${idFor(source.allocation_id)}" class="sr-qty-input" data-total-stock="${esc(source.allocation_id)}" value="${esc(source.quantity)}" aria-label="Selected Batch Qty for ${esc(product.item_name)}, batch ${esc(source.batch||'—')}, ${esc(source.location)}" aria-invalid="${invalid}"><small class="sr-cell-error" data-total-error="${esc(source.allocation_id)}"${invalid?'':' hidden'}>${invalid?`Enter 1–${fmt(limit)}.`:''}</small></label>${button('remove-stock','Remove Batch','quiet',`class="sr-button-small" data-stock-id="${esc(source.allocation_id)}" aria-label="Remove batch ${esc(source.batch||'—')} at ${esc(source.location)} for ${esc(product.item_name)}"`)}</div>`;
      }).join('');
      return `<tr id="srProduct-${idFor(activeKey())}-${idFor(product.item_id)}" data-item-id="${esc(product.item_id)}">${td('item',`<strong>${esc(product.item_name||product.item_code||'Item')}</strong>`,'sr-item')}${td('batches',batches,'sr-number')}${td('quantity',`<span data-product-quantity="${esc(product.item_id)}">${fmt(product.quantity)}</span>${itemFirstReplacement()?`<small data-product-required="${esc(product.item_id)}">${replacementRequiredText(product)}</small>`:''}`,'sr-number')}${td('action',actions)}</tr><tr id="srProductDetails-${idFor(activeKey())}-${idFor(product.item_id)}" data-product-details="${esc(product.item_id)}"${expanded?'':' hidden'}><td colspan="4"><div class="sr-selected-batches" id="${detailsId}" aria-label="Selected batches for ${esc(product.item_name)}">${details}</div></td></tr>`;
    }).join('');
    return `<div class="sr-selected-stock"${itemFirstReplacement()?' id="srPreparedResponse"':''}><div class="sr-section-title"><h3>${itemFirstReplacement()?'Prepared Response':'Selected Stock'}</h3><small>${products.length} ${products.length === 1 ? 'product' : 'products'} · ${batches} ${batches === 1 ? 'batch' : 'batches'}</small></div>${table('selected_stock',rows,'sr-stock-summary-table','Products selected for this response')}</div>`;
  }
  function statsMarkup(cov) {
    return `<div class="sr-stats"><div class="sr-stat"><small>${cfg.allowed ? 'Qty to Cover' : 'Requested Qty'}</small><strong>${fmt(cov.target)}</strong></div><div class="sr-stat"><small>Actual Delivery Qty</small><strong>${fmt(cov.actual)}</strong></div><div class="sr-stat is-covered"><small>Covered Qty</small><strong>${fmt(cov.covered)}</strong></div><div class="sr-stat is-uncovered"><small>Uncovered Requested Qty</small><strong>${fmt(max(0n,cov.requested-cov.covered))}</strong></div></div>`;
  }
  function coverageEditor(cov) {
    if (state.method !== 'replacement') return '';
    if(approvedPlan()?.allow_partial)return `<div class="sr-info" id="srBookedCoverageEditor"><strong>Original coverage for this delivery</strong><p>Enter the original quantities covered now. The physical replacement quantities are independent; the undelivered booking balance stays reserved.</p>${targetLines().map(line=>`<label class="sr-field" data-coverage-line="${keyAttr(line.key)}"><span>${esc(line.item_name)} · up to ${fmt(target(line))}</span><input id="srBookedCoverage-${idFor(line.key)}" type="text" inputmode="numeric" data-covered-line="${keyAttr(line.key)}" value="${esc(state.declared.get(line.key)??String(target(line)))}" aria-label="Original coverage for ${esc(line.item_name)}"><small data-covered-error="${keyAttr(line.key)}" hidden></small></label>`).join('')}</div><label class="sr-field sr-remarks"><span>Replacement Delivery Reason</span><textarea id="srReplacementReason" rows="2" maxlength="2000">${esc(state.reason)}</textarea></label>`;
    return `<div class="sr-info sr-info-green"><strong>Replacement coverage: ${fmt(cov.covered)}</strong><p>Covered Qty follows the Qty to Cover already selected for each requested item. The physical stock pool is recorded separately.</p>${approvedPlan()?'':button('edit-requirements','Edit Qty to Cover','quiet','class="sr-button-small"')}</div>${directMode&&!cfg.additional_shipment?`<label class="sr-field sr-remarks"><span>Replacement Delivery Reason</span><textarea id="srReplacementReason" rows="2" maxlength="2000" placeholder="Explain the authorized replacement arrangement">${esc(state.reason)}</textarea></label>`:''}`;
  }
  function renderStock() {
    const editing = !!state.editReturn;
    const methods = !directMode && cfg.allowed && (!state.method || state.methodChooser) ? methodButtons() : '';
    const selectedMethod = state.method && !state.methodChooser;
    const stockReady = !itemFirstReplacement() || (!!state.replacementItem && state.replacementTargetConfirmed);
    const methodHeading = selectedMethod ? `<div class="sr-method-heading"><span class="sr-method-label">${esc(directMode?deliveryMethodLabel(state.method):methodNames[state.method])}${!directMode&&!cfg.allowed ? ' · Original Only' : ''}</span>${directMode?'':cfg.allowed ? button('change-method','Change Method','quiet','class="sr-button-small"') : (state.method === 'unable' ? button('method','Select Original Stock','secondary','data-method="original" class="sr-button-small"') : button('method','Unable to Deliver','danger','data-method="unable" class="sr-button-small"'))}</div>` : '';
    const current = state.method === 'unable' ? `<div class="sr-unable"><label class="sr-field"><span>Reason for being unable to provide ${state.planning === 'group' ? 'these items' : 'this item'}</span><textarea id="srUnableReason" maxlength="2000" rows="3" placeholder="Explain why the requested stock cannot be supplied">${esc(state.reason)}</textarea></label><p class="sr-inline-note">No stock or covered quantity will be proposed for this selection.</p></div>` : `${selectedMethod?replacementTargetMarkup():''}${selectedMethod && !itemFirstReplacement() && stockReady && !state.summaryMode ? `${state.added.size?'<p class="sr-inline-note">Enter additional quantities. Previously added stock remains in Selected Stock below.</p>':''}${stockToolbar()}<div id="srStockResults"${transferPicker?' data-table-viewport="off"':''}>${stockResults()}</div>`:''}<div id="srSelectedProducts">${selectedStockSummary()}</div>${selectedMethod?`<div id="srCoverageEditor">${coverageEditor(coverage())}</div><div id="srStockStats">${statsMarkup(coverage())}</div>`:''}`;
    const nextLabel = editing ? 'Save Changes' : state.index === expectedKeys().length-1 ? 'Continue to Review →' : 'Next Item →';
    const controls = itemFirstReplacement() && selectedMethod ? `${state.summaryMode?button('add-more','+ Add More Stock','secondary','id="srAddMoreStock"'):''}${button('continue-review',editing?'Save Changes':'Continue to Review','primary','id="srContinueReview"')}` : state.summaryMode ? `${state.method!=='unable'?button('add-more','+ Add More Stock','secondary','id="srAddMoreStock"'):''}${button('finish-item',nextLabel,'primary','id="srFinishItem" disabled')}` : `${state.addedOnce?button('show-stock-summary','View Selected Stock','secondary','id="srViewSelectedStock"'):''}${button('add-response','Add to Response','primary','id="srAddResponse" disabled')}`;
    stage.innerHTML = `<div class="sr-panel-body">${header('Select Stock',state.planning === 'group' ? 'Add stock to the shared group, then continue when the group is ready.' : 'Add stock to this item, then choose when to continue.')}${editing ? `<div class="sr-edit-banner"><span>Editing a prepared selection. Your active item is preserved until you save or cancel this edit.</span>${button('cancel-edit','Cancel Edit','secondary','class="sr-button-small"')}</div>` : ''}${targetHeader()}${methodHeading}${methods}${current}<p class="sr-coverage-error" id="srStockProblem" role="status" hidden></p>${changedSelectionsMarkup()}<div id="srHistory">${historyMarkup()}</div></div>${foot(controls)}`;
    updateStockComputed();
  }
  async function fetchStock(page = 1) {
    if (!cfg || !['original','replacement'].includes(state.method)) return;
    if(itemFirstReplacement()&&(!state.replacementItem||!state.replacementTargetConfirmed||state.methodChooser||state.summaryMode))return;
    const current = generation, token = ++stockSequence; stockAbort?.abort(); stockAbort = new AbortController();
    state.page = page; state.stockLoading = true; state.stockError = '';
    const host = document.getElementById('srStockResults'); if (host) host.innerHTML = stockResults();
    try {
      const data = await jsonRequest(getUrl('stock',{line_keys:targetLines().map(line=>line.key).join(','), po_id:state.selectedPo,method:state.method,q:state.search,warehouse_id:state.warehouse,page,...(itemFirstReplacement()?{item_id:state.replacementItem.item_id}:{}),...(directMode?{sources:JSON.stringify(cfg.sources.map(source=>({kind:source.kind,id:source.id}))),booking_header_id:cfg.booking_header_id||bootstrap.booking_header_id,request_id:cfg.request_id||bootstrap.request_id,holding_id:cfg.holding_id||bootstrap.holding_id,holding_scope:cfg.holding_scope||bootstrap.holding_scope}:{})}), {signal:stockAbort.signal});
      if (current !== generation || token !== stockSequence || disposed) return;
      state.stockRows = (data.rows || data.items || []).map(normalizeSource);
      if(itemFirstReplacement()){state.stockRows=state.stockRows.filter(stock=>stock.item_id===state.replacementItem.item_id);state.replacementStockLoaded=true;if(!state.search&&!state.warehouse&&data.total_qty!=null)state.replacementStockAvailable=String(data.total_qty);}
      state.stockTotal = Math.max(0,Number(data.total)||0); state.stockPages = Math.max(1,Number(data.pages)||1);
      state.page = Math.max(1,Number(data.page)||page); state.perPage = Math.max(1,Number(data.per_page)||10);
      if (data.warehouses) state.warehouses = data.warehouses.map(w=>({id:String(w.id),label:w.label || w.name || w.warehouse_name}));
      for (const source of state.stockRows) {
        const pick = state.picks.get(currentSourceKey(source));
        if (pick) state.picks.set(currentSourceKey(source),{...source,quantity:pick.quantity});
        const added = state.added.get(currentSourceKey(source));
        if (added) state.added.set(currentSourceKey(source),{...source,quantity:added.quantity});
      }
    } catch (error) { if (error.name !== 'AbortError' && token === stockSequence && current === generation) state.stockError = error.message; }
    finally {
      if (token === stockSequence && current === generation && !disposed) {
        state.stockLoading = false;
        if(itemFirstReplacement()&&!state.stockError)reallocateReplacementPicks();
        const next = document.getElementById('srStockResults'); if (next) next.innerHTML = stockResults();
        const warehouses = document.getElementById('srWarehouse'); if (warehouses) warehouses.innerHTML = warehouseOptions();
        updateStockComputed();
      }
    }
  }
  // Customer Transfer Out redraws its table on selection. Anchor the new
  // viewport to the same scroll offset and permanent stock control.
  function refreshStockRows() {
    const host = document.getElementById('srStockResults');
    if (!host) return;
    const wrap = transferPicker && host.querySelector('.sr-table-wrap');
    const top = wrap?.scrollTop || 0;
    const left = wrap?.scrollLeft || 0;
    const focusId = wrap && wrap.contains(document.activeElement) && document.activeElement.id;
    host.innerHTML = stockResults();
    if (!wrap) return;
    const next = host.querySelector('.sr-table-wrap');
    if (!next) return;
    next.scrollTop = top;
    next.scrollLeft = left;
    if (focusId) document.getElementById(focusId)?.focus({preventScroll:true});
  }
  if (transferPicker) root.addEventListener('focusin', ({target}) => {
    const wrap = target.closest('#srStockResults .sr-table-wrap');
    if (!wrap || target === wrap) return;
    const field = target.getBoundingClientRect();
    const panel = wrap.getBoundingClientRect();
    const top = panel.top + (wrap.querySelector('thead')?.offsetHeight || 0) + 10;
    if (field.top < top) wrap.scrollTop -= top - field.top;
    else if (field.bottom > panel.bottom - 8) wrap.scrollTop += field.bottom - panel.bottom + 8;
  });
  function updateStockComputed() {
    if (state.step !== 3) return;
    updateReplacementCounter();
    const cov = coverage();
    const products = document.getElementById('srSelectedProducts');
    if (products) {
      if (!products.contains(document.activeElement)) products.innerHTML = selectedStockSummary();
      else {
        for (const product of groupProducts(itemFirstReplacement()?[...state.added.values()]:cov.stocks)) {
          const total=[...products.querySelectorAll('[data-product-quantity]')].find(el=>el.dataset.productQuantity===product.item_id);
          if(total)total.textContent=fmt(product.quantity);
          if(itemFirstReplacement()){const required=[...products.querySelectorAll('[data-product-required]')].find(el=>el.dataset.productRequired===product.item_id);if(required)required.textContent=replacementRequiredText(product);}
        }
        for (const stock of (itemFirstReplacement()?[...state.added.values()]:cov.stocks)) {
          const input=[...products.querySelectorAll('[data-total-stock]')].find(el=>el.dataset.totalStock===stock.allocation_id);
          const error=[...products.querySelectorAll('[data-total-error]')].find(el=>el.dataset.totalError===stock.allocation_id);
          const q=integer(stock.quantity),limit=maxTotalPick(stock),invalid=q===null||q<1n||q>limit;
          if(input)input.setAttribute('aria-invalid',String(invalid));
          if(error){error.hidden=!invalid;error.textContent=invalid?`Enter 1–${fmt(limit)}.`:'';}
        }
      }
    }
    const editor = document.getElementById('srCoverageEditor');
    if (editor) {
      if (!editor.contains(document.activeElement)) editor.innerHTML = coverageEditor(cov);
      else for (const line of targetLines()) {
        const row = [...editor.querySelectorAll('[data-coverage-line]')].find(el=>el.dataset.coverageLine===line.key);
        const input = row?.querySelector('[data-covered-line]'), error = row?.querySelector('[data-covered-error]');
        const original = max(1n,cov.originalBy.get(line.key) || 0n), n = integer(state.declared.get(line.key));
        const invalid = n === null || n < original || n > target(line);
        if (input) input.setAttribute('aria-invalid',String(invalid));
        if (error) {error.hidden = !invalid; error.textContent = invalid ? `Enter ${fmt(original)}–${fmt(target(line))}.` : '';}
      }
    }
    const stats = document.getElementById('srStockStats'); if (stats) stats.innerHTML = statsMarkup(cov);
    const count = document.getElementById('srSelectedStockCount'); if (count) count.textContent = `(${itemFirstReplacement()?state.picks.size:cov.stocks.length})`;
    for (const row of stage.querySelectorAll('[data-stock-id]')) {
      const source = state.picks.get(row.dataset.stockId) || state.stockRows.find(s=>currentSourceKey(s) === row.dataset.stockId) || state.added.get(row.dataset.stockId);
      if (!source) continue;
      const pick = state.picks.get(row.dataset.stockId), q = integer(pick?.quantity), limit = maxPick(source);
      const input = row.querySelector('[data-stock-qty]'), check = row.querySelector('[data-pick-stock]'), error = row.querySelector('[data-stock-error]');
      const invalid = !!pick && (q === null || q < 1n || q > limit);
      if (check) {check.disabled = itemFirstReplacement()&&!state.replacementTargetConfirmed || !pick && limit === 0n;check.checked = !!pick;}
      if (input) {if(itemFirstReplacement())input.value=pick?.quantity??'';input.disabled = !pick; input.setAttribute('aria-invalid',String(invalid));}
      if (error) {error.hidden = !invalid;error.textContent = invalid ? `Enter 1–${fmt(limit)}.` : '';}
    }
    const errors = stockProblems(state.summaryMode), add = document.getElementById('srAddResponse');
    if (add) add.disabled = state.busy || errors.length > 0 || !!state.methodChooser || (state.method!=='unable' && !state.picks.size);
    const review=document.getElementById('srContinueReview');if(review)review.disabled=state.busy||!!state.methodChooser;
    const next=document.getElementById('srFinishItem');
    if(next)next.disabled=errors.length>0||!!state.methodChooser||!state.addedOnce;
    const view=document.getElementById('srViewSelectedStock');
    if(view)view.disabled=state.picks.size>0||!!state.methodChooser;
    const problem = document.getElementById('srStockProblem');
    const show = cov.stocks.length > 0 && state.method !== 'unable' && errors.length > 0 && (!itemFirstReplacement()||state.summaryMode||state.picks.size>0||state.replacementTargetConfirmed);
    if (problem) {problem.hidden = !show;problem.textContent = show ? errors.join('\n') : '';}
  }
  function batchDetails(product, planKey, context) {
    const batches = new Set(product.sources.map(stock => stock.inventory_id)).size;
    return `<details class="sr-batch-details" id="sr-batches-${context}-${idFor(planKey)}-${idFor(product.item_id)}" data-batches-item="${esc(product.item_id)}"><summary>View Batches (${batches})</summary><div class="sr-batch-list">${product.sources.map(source => `<div class="sr-batch-line" data-allocation-id="${esc(source.allocation_id)}"><strong>${esc(source.batch || '—')} · ${fmt(source.quantity)}</strong><span>${esc(source.warehouse || '—')} / ${esc(source.location || '—')}</span><span>MFG ${dateText(source.mfg_date)} · EXP ${dateText(source.exp_date)}</span></div>`).join('')}</div></details>`;
  }
  function orderedPlans() {
    const keys=new Set(expectedKeys());
    return [...state.prepared.values()].filter(plan=>keys.has(plan.key)).sort((a,b) => cfg.lines.findIndex(line=>line.key===a.originals[0]?.key) - cfg.lines.findIndex(line=>line.key===b.originals[0]?.key));
  }
  function reviewRows(plans, context, includeUnselected = false) {
    let markup = '';
    const planned = new Set();
    for (const plan of plans) {
      const originals = plan.originals.map(original => ({...cfg.lines.find(line=>line.key===original.key), ...original}));
      originals.forEach(line => planned.add(line.key));
      const products = groupProducts(plan.stocks), group = originals.length > 1;
      const count = Math.max(originals.length,products.length,1);
      if (group) markup += `<tr class="sr-group-label" data-plan-key="${keyAttr(plan.key)}"><td colspan="7">Shared Group · Proposed stock covers this group collectively. Requested and proposed items are independent lists.</td></tr>`;
      for (let i=0;i<count;i+=1) {
        const line = group ? originals[i] : originals[0], product = products[i];
        const rowspan = !group && count > 1 ? ` rowspan="${count}"` : '';
        const requested = line ? `${itemName(line)}${!privateRequest() && line.po_line ? `<small>PO Line ${esc(line.po_line)}</small>` : ''}${plan.method === 'unable' ? `<div class="sr-reason">Unable to Deliver · ${esc(plan.reason)}</div>` : ''}` : '';
        const edit = i === 0 ? td('action',plan.locked ? '<span class="sr-inline-note">Booked stock</span>' : button('edit-plan','Edit','quiet',`class="sr-button-small" data-plan-key="${keyAttr(plan.key)}" aria-label="Edit ${group ? 'shared group' : esc(line?.item_name)}"${state.editReturn ? ' disabled' : ''}`),'',count > 1 ? ` rowspan="${count}"` : '') : '';
        markup += `<tr class="${i===0 ? 'sr-plan-start' : ''}" data-plan-key="${keyAttr(plan.key)}"${line ? ` data-review-line="${keyAttr(line.key)}"` : ''}>${group || i===0 ? td('requested_item',requested,'sr-item',rowspan) + td('requested_qty',line ? fmt(line.requested_qty) : '','sr-number',rowspan) : ''}${td('proposed_items',product ? `<strong>${esc(product.item_name || product.item_code || 'Item')}</strong>` : (i===0 ? '—' : ''),'sr-item')}${td('actual_qty',product ? fmt(product.quantity) : (i===0 ? '0' : ''),'sr-number')}${group || i===0 ? td('covered_qty',line ? fmt(line.covered_qty) : '','sr-number',rowspan) : ''}${td('batch_details',product ? batchDetails(product,plan.key,context) : (i===0 ? '—' : ''))}${edit}</tr>`;
      }
    }
    if (includeUnselected) for (const line of cfg.lines) {
      if (planned.has(line.key)) continue;
      markup += `<tr class="sr-zero" data-review-line="${keyAttr(line.key)}">${td('requested_item',`${itemName(line)}<small>Not selected</small>`,'sr-item')}${td('requested_qty',fmt(line.requested_qty),'sr-number')}${td('proposed_items','—')}${td('actual_qty','0','sr-number')}${td('covered_qty','0','sr-number')}${td('batch_details','—')}${td('action','—')}</tr>`;
    }
    return markup;
  }
  function historyMarkup() {
    const plans = orderedPlans(), count = plans.reduce((n,plan)=>n+plan.originals.length,0);
    return `<details class="sr-history" id="srSelectedHistory"${state.historyOpen ? ' open' : ''}><summary>Selected History <span class="sr-history-count">${count}</span></summary><div class="sr-history-body">${plans.length ? table('history',reviewRows(plans,'history'),'sr-review-table','Prepared selections') : '<p class="sr-empty">Prepared selections will appear here.</p>'}</div></details>`;
  }
  function renderReview() {
    const plans = orderedPlans();
    const originalTotal = sum(cfg.lines.map(line=>line.requested_qty)), physical = sum(plans.flatMap(plan=>plan.stocks.map(stock=>stock.quantity))), covered = sum(plans.flatMap(plan=>plan.originals.map(line=>line.covered_qty)));
    const stats = [['Selected Requested Items',String(selectedLines().length),''],['Original Requested Qty',fmt(originalTotal),''],['Actual Delivery Qty',fmt(physical),''],['Covered Qty',fmt(covered),'is-covered'],['Uncovered Qty',fmt(max(0n,originalTotal-covered)),'is-uncovered']];
    const validation=preparationProblems(), allPrepared = validation.length===0;
    stage.innerHTML = `<div class="sr-panel-body">${header(directMode?'Review & Confirm Transfer Out':'Review & Send',directMode?'Review the connected documents, coverage and actual stock before confirming delivery.':'Review each proposed product and its batches before sending the Warehouse response.')}${validation.length?`<div class="sr-info" role="alert"><strong>Review these selections before sending</strong>${validation.map(error=>`<p>${esc(error)}</p>`).join('')}</div>`:''}${changedSelectionsMarkup(false)}<div class="sr-stats sr-review-stats">${stats.map(([label,value,cls])=>`<div class="sr-stat ${cls}"><small>${label}</small><strong>${value}</strong></div>`).join('')}</div>${reviewTimingMarkup()}${table('review',reviewRows(plans,'review',true),'sr-review-table','Final Warehouse response review')}<label class="sr-field sr-remarks"><span>${directMode?'Delivery Remarks':'Warehouse Reply Remarks'}</span><textarea id="srWarehouseRemarks" maxlength="2000" rows="3" placeholder="Add any applicable Warehouse remarks">${esc(state.warehouseRemarks)}</textarea></label></div>${foot(`<span class="sr-footer-note">Review the items, quantities and confirmed delivery timing.</span>${button('summary-pdf',state.pdfBusy?'Generating PDF…':'Summary PDF','secondary',`id="srSummaryPdf"${state.busy||state.pdfBusy||!allPrepared||!plans.length?' disabled':''}`)}${button('send-response',state.busy ? (directMode?'Confirming…':'Sending…') : (directMode?'Confirm Transfer Out':'Send Warehouse Response'),'primary',`id="srSendResponse"${state.busy || state.pdfBusy || !allPrepared || !plans.length ? ' disabled' : ''}`)}`)}`;
    if(directMode && !uncertainDelivery && !state.busy && !state.pdfBusy && allPrepared && plans.length){
      const panel=document.createElement('section');
      panel.id='srTransferVerification';
      panel.setAttribute('aria-live','polite');
      stage.querySelector('.sr-panel-body').append(panel);
      window.ApexTransferVerification?.review(panel,stage.querySelector('#srSendResponse'),directPayload());
    }
    if(uncertainDelivery){
      const check=stage.querySelector('[data-action="send-response"]');
      if(check)check.textContent='Check confirmation status';
    }
    if (state.busy || state.pdfBusy) stage.querySelectorAll('button,textarea').forEach(el=>el.disabled=true);
  }
  function clearComposer() {
    stockAbort?.abort(); stockSequence+=1;
    state.method = fixedDeliveryMethod() || (cfg.allowed ? '' : 'original'); state.methodChooser = false; state.picks = new Map(); state.added = new Map(); state.summaryMode=false; state.addedOnce=false; state.expandedProducts=new Set(); state.declared = new Map(); state.reason = '';
    state.search = ''; state.warehouse = ''; state.showSelected = false; state.page = 1; state.stockRows = []; state.stockTotal = 0; state.stockPages = 1; state.stockError = ''; state.stockLoading = false;
    state.composerKey=activeKey();
    if(standardPoRequest())resetReplacementPicker();else{state.replacementTarget='';state.replacementTargetConfirmed=false;}state.replacementTargets=new Map();
  }
  function chooseMethod(method) {
    if(directMode&&fixedDeliveryMethod()&&method!==fixedDeliveryMethod())return;
    if(directMode&&cfg.additional_shipment&&method!=='replacement')return;
    if(approvedPlan()&&method!==approvedPlan().method){message('The approved booking method is preserved. Complete its missing stock allocation.',true);return;}
    if (!Object.hasOwn(methodNames,method) || (directMode && method==='unable') || (!cfg.allowed && !['original','unable'].includes(method))) return;
    const originals = originalIds();
    const incompatible=currentStocks().some(pick=>method==='unable'||(method==='original'&&!originals.has(pick.item_id)));
    if(incompatible){message('The selected supply method is incompatible with stock already selected. Remove the incompatible stock explicitly, or keep the current method. Your stock selections have been preserved.',true);return;}
    if(method!==state.method&&state.picks.size&&standardPoRequest()&&(method==='replacement'||state.method==='replacement')){message('Add or remove the current batch selection before changing the supply method.',true);return;}
    const oldMethod=state.method;
    rememberAction();
    if(method==='original'&&state.planning==='group'&&!cfg.preparation_groups?.length){state.planning='item';state.index=0;state.composerKey=activeKey();}
    state.method = method; state.methodChooser = false; state.stockRows = []; state.page = 1; state.stockError = '';
    if(oldMethod!==method&&standardPoRequest()){resetReplacementPicker();if(itemFirstReplacement())state.replacementTargets=new Map([...itemTotals(state.added.values())].map(([id,q])=>[id,String(q)]));}
    else if(itemFirstReplacement())state.replacementStockLoaded=false;
    state.summaryMode=false;
    message(); renderStock();
    if (method !== 'unable') fetchStock(1);
  }
  async function addResponse() {
    if(state.summaryMode||state.busy)return;
    const errors = stockProblems(false);
    if(state.method!=='unable'&&!state.picks.size)errors.push('Select additional stock to add to this response.');
    if (errors.length) {message(errors.join('\n'),true);return;}
    if(itemFirstReplacement()){
      const selected=sum([...state.picks.values()].map(stock=>stock.quantity)),required=num(state.replacementTarget);
      if(selected<required&&!(await window.erpConfirm({title:"Add Partial Quantity",message:`Only ${fmt(selected)} of ${fmt(required)} required units are selected. Add this partial quantity? Original coverage must be reviewed separately.`,confirmText:"Add Partial Quantity"})))return;
      const id=state.replacementItem.item_id;
      const targets=new Map(state.replacementTargets);
      targets.set(id,String(max(num(targets.get(id)),(itemTotals(state.added.values()).get(id)||0n)+required)));
      const candidate=currentPlan(targets),content=payload([...orderedPlans().filter(plan=>plan.key!==candidate.key),candidate]);
      content.current_plan_key=candidate.key;
      const current=generation;
      state.busy=true;stage.inert=true;root.setAttribute('aria-busy','true');updateStockComputed();message();
      const add=document.getElementById('srAddResponse');if(add)add.textContent='Checking Stock…';
      try {
        const checked=await jsonRequest(getUrl('validate_stock'),{method:'POST',headers:{'Content-Type':'application/json','X-CSRFToken':csrf},body:JSON.stringify(content)});
        if(disposed||current!==generation)return;
        const balances=new Map((checked.stocks||[]).map(stock=>[String(stock.allocation_id),String(stock.available_qty)]));
        const stocks=[...state.stockRows,...state.added.values(),...state.picks.values(),...[...state.composers.values()].flatMap(editor=>[...editor.added.values(),...editor.picks.values()]),...[...state.prepared.values()].flatMap(plan=>plan.stocks)];
        for(const stock of stocks)if(balances.has(stock.allocation_id))stock.available_qty=balances.get(stock.allocation_id);
        state.replacementTargets=targets;
        state.added=new Map(currentStocks().map(stock=>[currentSourceKey(stock),{...stock,quantity:String(num(stock.quantity))}]));
        state.picks=new Map();state.addedOnce=true;state.summaryMode=false;resetReplacementPicker();message();
      } catch(error) {
        if(!disposed&&current===generation)message(error.message,true);
      } finally {
        stage.inert=false;
        if(!disposed&&current===generation){state.busy=false;root.setAttribute('aria-busy','false');renderStock();if(!state.replacementItem)document.getElementById('srReplacementQuery')?.focus();}
      }
      return;
    }
    rememberAction();
    state.added=new Map(currentStocks().map(stock=>[currentSourceKey(stock),{...stock,quantity:String(num(stock.quantity))}]));
    state.picks=new Map();state.summaryMode=true;state.addedOnce=true;message();renderStock();
    document.getElementById('srSelectedProducts')?.scrollIntoView({behavior:'smooth',block:'nearest'});
  }
  function currentPlan(replacementTargets=state.replacementTargets) {
    const lines = targetLines(), cov = coverage();
    return {
      key:activeKey(), method:state.method,
      ...(itemFirstReplacement()?{replacement_item_targets:[...replacementTargets].filter(([id])=>cov.stocks.some(stock=>stock.item_id===id)).map(([item_id,required_qty])=>({item_id,required_qty}))}:{}),
      originals:lines.map(line=>({key:line.key,qty_to_cover:String(target(line)),covered_qty:state.method === 'unable' ? '0' : String(cov.coveredBy.get(line.key)||0n)})),
      stocks:state.method === 'unable' ? [] : currentStocks().map(stock=>({...stock,quantity:String(num(stock.quantity))})).sort(sourceOrder),
      reason:state.method === 'unable' ? state.reason.trim() : (directMode?cfg.additional_reason||state.reason.trim():''),
      arrangement_id:directMode?approvedPlan()?.arrangement_id||cfg.arrangement_id||null:null,
      allow_partial:!!approvedPlan()?.allow_partial,
      booking_id:directMode?cfg.preparation_groups?.find(group=>group.key===activeKey())?.booking_id||null:null,
      offer_line_id:directMode?cfg.preparation_groups?.find(group=>group.key===activeKey())?.offer_line_id||null:null
    };
  }
  function continueReplacementReview() {
    if(!itemFirstReplacement()||state.busy)return;
    if(state.picks.size||state.replacementItem){message('The current replacement item has not been added. Choose Add to Response, or use Change Item to clear this selection before continuing. Previously added items are preserved.',true);return;}
    const errors=stockProblems(true);
    if(!state.addedOnce||!state.added.size)errors.push('Add at least one replacement item to the prepared response before continuing.');
    if(errors.length){message([...new Set(errors)].join('\n'),true);return;}
    const plan=currentPlan();state.prepared.set(plan.key,plan);keepComposer();message();
    if(state.editReturn){restoreEditor(true);return;}
    const missing=expectedKeys().findIndex(key=>!state.prepared.has(key));
    if(missing>=0){rememberAction();state.index=missing;loadComposer(activeKey());renderStock();message('Complete the remaining requested item before continuing to Review. Your prepared replacement items have been retained.',true);if(state.method&&state.method!=='unable'&&!state.methodChooser&&!state.summaryMode)fetchStock();return;}
    const problems=preparationProblems();
    if(problems.length){message(problems.join('\n'),true);return;}
    rememberAction();state.step=4;render();stage.scrollIntoView({behavior:'smooth',block:'start'});
  }
  function finishItem() {
    if(!state.summaryMode||!state.addedOnce)return;
    const errors=stockProblems();
    if(errors.length){message(errors.join('\n'),true);return;}
    const plan=currentPlan();
    state.prepared.set(plan.key,plan); message();
    keepComposer();
    if (state.editReturn) {restoreEditor(true);return;}
    rememberAction();
    const nextIndex=expectedKeys().findIndex((key,index)=>index>state.index&&!state.prepared.get(key)?.locked);
    if (nextIndex<0) {state.step = 4;render();}
    else {state.index=nextIndex;loadComposer(activeKey());renderStock();if (state.method && state.method!=='unable' && !state.methodChooser && !state.summaryMode) fetchStock();}
    stage.scrollIntoView({behavior:'smooth',block:'start'});
  }
  function editorSnapshot() {
    return {
      step:state.step, index:state.index, activeKey:activeKey(), composerKey:state.composerKey, method:state.method, methodChooser:state.methodChooser,
      ...composerCopy(),
      picks:new Map([...state.picks].map(([id,pick])=>[id,{...pick}])), declared:new Map(state.declared), reason:state.reason,
      added:new Map([...state.added].map(([id,pick])=>[id,{...pick}])),summaryMode:state.summaryMode,addedOnce:state.addedOnce,expandedProducts:new Set(state.expandedProducts),
      search:state.search,warehouse:state.warehouse,showSelected:state.showSelected,page:state.page,
      stockRows:state.stockRows.map(row=>({...row})),stockTotal:state.stockTotal,stockPages:state.stockPages,
      stockError:state.stockError,stockLoading:false,historyOpen:state.historyOpen
    };
  }
  function editPlan(key) {
    if (state.editReturn || state.busy) return;
    const plan = state.prepared.get(key); if (!plan) return;
    keepComposer();state.editReturn = {...editorSnapshot(),navigation:[...state.navigation]}; state.navigation=[];stockAbort?.abort(); stockSequence+=1;
    state.step = 3; state.index = Math.max(0,expectedKeys().indexOf(plan.key));
    state.method = plan.method; state.methodChooser = false;
    if(standardPoRequest())resetReplacementPicker();else{state.replacementTarget=plan.required_stock_qty||'';state.replacementTargetConfirmed=!!plan.required_stock_qty;}state.replacementTargets=new Map((plan.replacement_item_targets||[]).map(row=>[String(row.item_id),String(row.required_qty)]));
    state.composerKey=key;
    state.picks=new Map();state.added=new Map(plan.stocks.map(stock=>[currentSourceKey(stock),{...stock}]));state.summaryMode=true;state.addedOnce=true;state.expandedProducts=new Set();
    state.declared = new Map(plan.originals.map(original=>[original.key,original.covered_qty])); state.reason = plan.reason;
    state.search = ''; state.warehouse = ''; state.showSelected = false; state.page = 1; state.stockRows = []; state.stockError = ''; state.stockLoading = false;
    const saved=state.composers.get(key);
    if(saved)Object.assign(state,composerCopy(saved));
    state.methodChooser=false;state.summaryMode=true;state.stockLoading=false;
    message(); steps(); renderStock();
    if (state.method !== 'unable' && !state.summaryMode) fetchStock();
    stage.scrollIntoView({behavior:'smooth',block:'start'});
  }
  function restoreEditor(saved = false) {
    const snapshot = state.editReturn; if (!snapshot) return;
    const editedKey=state.composerKey;
    if(saved==='suspend')keepComposer();
    if(!saved){
      const plan=state.prepared.get(state.composerKey);
      if(plan)state.composers.delete(state.composerKey);
    }
    stockAbort?.abort(); stockSequence+=1;
    for (const [key,value] of Object.entries(snapshot)) if (key !== 'activeKey') state[key]=value;
    if(saved && snapshot.step===3 && snapshot.activeKey===editedKey){
      const edited=state.composers.get(editedKey);
      if(edited)Object.assign(state,composerCopy(edited));
      state.composerKey=editedKey;
      if(saved===true){state.summaryMode=true;state.methodChooser=false;}
    }
    state.editReturn = null;message();render();
    if (state.step === 3 && state.method && state.method !== 'unable' && !state.summaryMode) fetchStock(state.page);
  }
  function payload(plans=orderedPlans()) {
    if(directMode)return directPayload();
    return {
      workflow:'STOCK_RESPONSE_V3', context_token:cfg.context_token, version:cfg.version, workflow_cycle:cfg.workflow_cycle,
      celiac_po_id:state.selectedPo || null, delivery_timing:deliveryTiming(), warehouse_reply_remarks:state.warehouseRemarks.trim(),
      plans:plans.map(plan=>({
        key:plan.key, method:plan.method, originals:plan.originals.map(original=>({...original})), reason:plan.reason,
        ...(plan.required_stock_qty?{required_stock_qty:plan.required_stock_qty}:{}),
        ...(plan.replacement_item_targets?{replacement_item_targets:plan.replacement_item_targets.map(row=>({...row}))}:{}),
        stocks:plan.stocks.map(stock=>({allocation_id:stock.allocation_id,inventory_id:stock.inventory_id,item_id:stock.item_id,location_id:stock.location_id,quantity:stock.quantity}))
      }))
    };
  }
  function uuid() {
    if (crypto.randomUUID) return crypto.randomUUID();
    const values=crypto.getRandomValues(new Uint8Array(16));values[6]=(values[6]&15)|64;values[8]=(values[8]&63)|128;
    const hex=[...values].map(n=>n.toString(16).padStart(2,'0')).join('');
    return `${hex.slice(0,8)}-${hex.slice(8,12)}-${hex.slice(12,16)}-${hex.slice(16,20)}-${hex.slice(20)}`;
  }
  async function summaryPdf() {
    if(state.busy||state.pdfBusy||state.step!==4||!state.prepared.size)return;
    const errors=preparationProblems();if(errors.length){message(errors.join('\n'),true);return;}
    const current=generation,content=payload();
    state.pdfBusy=true;message();renderReview();
    try {
      const response=await fetch(getUrl('summary_pdf'),{method:'POST',credentials:'same-origin',cache:'no-store',headers:{Accept:'application/pdf, application/json','Content-Type':'application/json','X-CSRFToken':csrf},body:JSON.stringify(content)});
      const type=response.headers.get('Content-Type')||'';
      if(!response.ok||response.redirected||!type.includes('application/pdf')) {
        const data=type.includes('application/json')&&!response.redirected?await response.json():null;
        const details=[data?.errors,data?.line_errors].flatMap(value=>value&&typeof value==='object'?(Array.isArray(value)?value:Object.values(value)).flat():[]).map(value=>typeof value==='string'?value:value?.message||value?.error||'').filter(Boolean);
        throw new Error([data?.message||data?.error||(response.redirected?'Your session is no longer available. Open this request again after signing in.':'The Summary PDF could not be generated. Please retry.'),...details].join('\n'));
      }
      const blob=await response.blob();
      if(disposed||current!==generation)return;
      const href=URL.createObjectURL(blob),link=document.createElement('a');
      const suggested=(response.headers.get('Content-Disposition')||'').match(/filename="([^"]+)"/);
      link.href=href;link.download=(suggested?.[1]||`${cfg.request.reference||'Stock-Response'}-Preparation-Summary.pdf`).replace(/[\\/\r\n]/g,'_');
      document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(href),30000);
    } catch(error) {
      if(!disposed&&current===generation)message(error.message,true);
    } finally {
      if(!disposed&&current===generation){state.pdfBusy=false;renderReview();}
    }
  }
  let uncertainDelivery=null;
  async function checkConfirmation(body) {
    const result=await jsonRequest(getUrl('outcome'),{method:'POST',headers:{'Content-Type':'application/json','X-CSRFToken':csrf},body});
    if(result.status==='confirmed')return result;
    if(result.status==='unconfirmed'){
      uncertainDelivery=null;
      throw Error('No completed transfer was found. Review the quantities before confirming again with the same request key.');
    }
    throw Error('Confirmation is still processing. Check again before changing this delivery.');
  }
  async function submitReview(content){
    const body=JSON.stringify(content);
    if(uncertainDelivery)return checkConfirmation(uncertainDelivery);
    try{
      return await jsonRequest(getUrl('send'),{method:'POST',headers:{'Content-Type':'application/json','X-CSRFToken':csrf},body});
    }catch(error){
      if(!directMode||!(cfg?.urls?.outcome||bootstrap.urls?.outcome)||(!error.indeterminate&&error.status))throw error;
      uncertainDelivery=body;
      return checkConfirmation(body);
    }
  }
  async function sendResponse() {
    if (state.busy || state.pdfBusy || state.step !== 4 || !state.prepared.size) return;
    const errors=preparationProblems();if(errors.length){message(errors.join('\n'),true);return;}
    const content = payload();
    if(directMode && !uncertainDelivery){
      const send=stage.querySelector('#srSendResponse');
      if(!send||send.disabled)return;
      if(send.dataset.verificationKey)content.verification_key=send.dataset.verificationKey;
    }
    const serialized = JSON.stringify(content);
    if (serialized !== state.lastPayload) {state.lastPayload = serialized;state.submissionKey = uuid();}
    content.submission_key = state.submissionKey;
    if(directMode)content.request_key=state.submissionKey;
    state.busy = true;message();renderReview();root.setAttribute('aria-busy','true');
    const current = generation;
    try {
      const acknowledge=window.ApexWorkspaceSwitch?.captureSave?.(root);
      const result = await submitReview(content);
      acknowledge?.();
      if (disposed || current !== generation) return;
      // The canonical successful response owns all persistence and commitments.
      const destination = result.redirect_url || result.url || cfg.urls.details;
      window.location.assign(destination);
    } catch (error) {
      if (disposed || current !== generation) return;
      state.busy = false;root.setAttribute('aria-busy','false');renderReview();message(error.message,true);
    }
  }
  root.addEventListener('click',async event=>{
    const control=event.target.closest('[data-action]');
    if (!control || control.disabled || !root.contains(control)) return;
    event.preventDefault();
    const action=control.dataset.action;
    if (action === 'restart') {restart();return;}
    if (!cfg || state.busy || state.pdfBusy) return;
    if (action === 'back') {backAction();return;}
    if (action === 'edit-requirements') {rememberAction();if(directMode){showDirectRequirements();}else{state.step=1;render();}return;}
    if (action === 'continue-date') {const problem=planningProblem();if(problem){message(problem,true);return;}if (!document.getElementById('srContinueDate').disabled) {rememberAction();state.step=2;message();render();}return;}
    if (action === 'continue-stock') {
      const error=dateProblem();if(error){message(error,true);return;}
      if(directMode&&cfg.allocation_complete){rememberAction();state.step=4;render();return;}
      enterStock();return;
    }
    if (action === 'edit-delivery-date') {rememberAction();state.step=2;render();return;}
    if (action === 'method') {chooseMethod(control.dataset.method);return;}
    if (action === 'apply-replacement-target') {applyReplacementTarget();return;}
    if(action==='replacement-search'){searchReplacementItems(1,true);return;}
    if(action==='replacement-prev'&&state.replacementItemPage>1){searchReplacementItems(state.replacementItemPage-1);return;}
    if(action==='replacement-next'&&state.replacementItemPage<state.replacementItemPages){searchReplacementItems(state.replacementItemPage+1);return;}
    if(action==='replacement-item'){chooseReplacementItem(control.dataset.itemId);return;}
    if(action==='change-replacement-item'&&itemFirstReplacement()){
      if(state.picks.size&&!(await window.erpDiscard('Discard only the current unadded batch selection and choose another item? Previously added items are kept.')))return;
      state.picks.clear();resetReplacementPicker();message();renderStock();return;
    }
    if (action === 'change-method') {if(directMode){showDirectRequirements();return;}stockAbort?.abort();stockSequence+=1;state.stockLoading=false;state.replacementItemLoading=false;rememberAction();state.methodChooser=true;state.summaryMode=false;renderStock();return;}
    if (action === 'search-stock') {state.search=document.getElementById('srStockSearch')?.value.trim()||'';fetchStock(1);return;}
    if (action === 'retry-stock') {fetchStock(state.page);return;}
    if (action === 'stock-prev' && state.page>1) {fetchStock(state.page-1);return;}
    if (action === 'stock-next' && state.page<state.stockPages) {fetchStock(state.page+1);return;}
    if (action === 'remove-product') {
      if(!approvedPlan()?.allow_partial&&(approvedPlan()?.stocks||[]).some(stock=>stock.item_id===control.dataset.itemId)){message('This product includes existing approved allocations. Preserve those quantities and add the missing stock.',true);return;}
      for(const collection of (itemFirstReplacement()?[state.added]:[state.picks,state.added]))for(const [id,stock] of collection)if(stock.item_id===control.dataset.itemId)collection.delete(id);
      if(itemFirstReplacement()){pruneReplacementTargets();reallocateReplacementPicks();}
      document.getElementById('srSelectedProducts').innerHTML=selectedStockSummary();refreshStockRows();updateStockComputed();return;
    }
    if (action === 'remove-stock') {
      if(!approvedPlan()?.allow_partial&&(approvedPlan()?.stocks||[]).some(stock=>stock.allocation_id===control.dataset.stockId)){message('This batch is already allocated to the booking. Its approved quantity must be preserved.',true);return;}
      if(!itemFirstReplacement())state.picks.delete(control.dataset.stockId);state.added.delete(control.dataset.stockId);
      if(itemFirstReplacement()){pruneReplacementTargets();reallocateReplacementPicks();}
      document.getElementById('srSelectedProducts').innerHTML=selectedStockSummary();refreshStockRows();updateStockComputed();return;
    }
    if (action === 'toggle-product' || action === 'edit-product') {
      const id=control.dataset.itemId;
      if(action==='toggle-product'&&state.expandedProducts.has(id))state.expandedProducts.delete(id);else state.expandedProducts.add(id);
      document.getElementById('srSelectedProducts').innerHTML=selectedStockSummary();
      if(action==='edit-product')document.getElementById(`sr-selected-batches-${idFor(activeKey())}-${idFor(id)}`)?.querySelector('input')?.focus();
      return;
    }
    if (action === 'add-response') {addResponse();return;}
    if (action === 'add-more') {rememberAction();state.summaryMode=false;state.showSelected=false;message();renderStock();fetchStock(state.page);return;}
    if (action === 'show-stock-summary' && !state.picks.size) {rememberAction();state.summaryMode=true;message();renderStock();return;}
    if (action === 'finish-item') {finishItem();return;}
    if (action === 'continue-review') {continueReplacementReview();return;}
    if (action === 'edit-plan') {editPlan(control.dataset.planKey);return;}
    if (action === 'cancel-edit') {restoreEditor();return;}
    if (action === 'lookup-asn') {lookupAsn();return;}
    if (action === 'send-asn') {sendAsn();return;}
    if (action === 'send-response') {sendResponse();return;}
    if (action === 'summary-pdf') {summaryPdf();return;}
    if (action === 'search-po') {fetchPos(1,true);return;}
    if (action === 'po-prev' && state.poPage>1) {fetchPos(state.poPage-1);return;}
    if (action === 'po-next' && state.poPage<state.poPages) {fetchPos(state.poPage+1);return;}
    if (action === 'select-po') {choosePo(control.dataset.poId);return;}
    if (action === 'change-po') {state.poPickerOpen=true;renderSelect();return;}
    if (action === 'cancel-po') {state.poPickerOpen=false;renderSelect();}
  });
  root.addEventListener('change',event=>{
    if (!cfg || state.busy || state.pdfBusy) return;
    const el=event.target;
    if (el.name==='srBookingMode' && asnMode() && state.step===2 && !state.busy) {
      message();renderAsn(el.value);window.apexDateRanges?.mount();window.ApexBusinessDates?.mount(root);return;
    }
    if (el.name==='srResponseMethod' && standardPoRequest()) {
      state.responseMethod=el.value==='ASN' && (cfg.asn_options.create||cfg.asn_options.existing) ? 'ASN' : 'DIRECT';
      if(!asnMode())for(const line of cfg.lines)if(!preparationLimit(line))state.selected.delete(line.key);
      message();render();return;
    }
    if (el.matches('[data-select-line]')) {
      const line=cfg.lines.find(row=>row.key===el.dataset.selectLine);if(!line)return;
      if(el.checked&&selectionLimit(line)>0n){state.selected.add(line.key);if(!state.covers.has(line.key))state.covers.set(line.key,initialCover(line));}else{state.selected.delete(line.key);}
      updateSelection();return;
    }
    if (el.id==='srSelectAll') {
      for(const line of cfg.lines)if(num(line.requested_qty)>0n){if(el.checked&&selectionLimit(line)>0n){state.selected.add(line.key);if(!state.covers.has(line.key))state.covers.set(line.key,initialCover(line));}else{state.selected.delete(line.key);}}
      updateSelection();return;
    }
    if (el.name==='srPlanning') {state.planning=el.value==='item'?'item':el.value==='group'&&cfg.group_allowed&&selectedLines().length>=2?'group':'';updateSelection();return;}
    if(el.id==='srActualDeliveryDate'){state.from=el.value;state.to=el.value;updateDate();return;}
    if (el.name==='srDateChoice') {state.dateChoice=el.value;document.getElementById('srChangedDate').hidden=el.value!=='CHANGE';updateDate();return;}
    if (el.id==='srWarehouse') return;
    if (el.id==='srShowSelected') {state.showSelected=el.checked;refreshStockRows();return;}
    if (el.matches('[data-pick-stock]')) {
      if(itemFirstReplacement()&&(!state.replacementItem||!state.replacementTargetConfirmed||state.stockLoading||state.stockError)){refreshStockRows();return;}
      const id=el.dataset.pickStock;
      if(el.checked){const source=state.stockRows.find(row=>currentSourceKey(row)===id)||state.picks.get(id)||state.added.get(id);if(source){const limit=maxPick(source);if(limit>0n)state.picks.set(id,{...source,quantity:String(itemFirstReplacement()||state.method==='original'&&isOriginal(source)?limit:1n)});}}
      else state.picks.delete(id);
      if(itemFirstReplacement())reallocateReplacementPicks();
      if (transferPicker && !state.showSelected) {
        // Keep the focused control in the document while live totals change.
        const row = el.closest('[data-stock-id]');
        row.classList.toggle('is-selected', state.picks.has(id));
        row.querySelector('[data-stock-qty]').value = state.picks.get(id)?.quantity ?? '';
      } else refreshStockRows();
      updateStockComputed();
    }
  });
  root.addEventListener('input',event=>{
    if(!cfg||state.busy||state.pdfBusy)return;
    const el=event.target;
    if(el.id==='srReplacementQuery'&&itemFirstReplacement()){stockAbort?.abort();stockSequence+=1;state.replacementQuery=el.value;state.replacementItems=[];state.replacementItemLoading=false;state.replacementItemSearched=false;state.replacementItemError='';state.replacementItemPage=1;state.replacementItemPages=1;const host=document.getElementById('srReplacementItemResults');if(host)host.innerHTML=replacementItemResults();const search=document.querySelector('[data-action="replacement-search"]');if(search)search.disabled=false;return;}
    if(el.id==='srReplacementTarget'&&itemFirstReplacement()){state.replacementTarget=el.value;state.replacementTargetConfirmed=false;if(state.stockLoading){stockAbort?.abort();stockSequence+=1;state.stockLoading=false;state.replacementStockLoaded=false;}updateStockComputed();return;}
    if(el.matches('[data-cover-line]')){state.covers.set(el.dataset.coverLine,el.value);updateSelection();}
    else if(el.matches('[data-stock-qty]')){if(itemFirstReplacement())return;const pick=state.picks.get(el.dataset.stockQty);if(pick){pick.quantity=el.value;updateStockComputed();}}
    else if(el.matches('[data-total-stock]')){
      const id=el.dataset.totalStock,stock=state.added.get(id)||state.picks.get(id);
      if(stock){stock.quantity=el.value;if(itemFirstReplacement()){reallocateReplacementPicks();}else if(state.added.has(id))state.picks.delete(id);refreshStockRows();updateStockComputed();}
    }
    else if(el.matches('[data-covered-line]')){state.declared.set(el.dataset.coveredLine,el.value);updateStockComputed();}
    else if(el.id==='srActualDeliveryDate'){state.from=el.value;state.to=el.value;updateDate();}
    else if(el.id==='srDateReason'){state.dateReason=el.value;updateDate();}
    else if(el.id==='srUnableReason'||el.id==='srReplacementReason'){state.reason=el.value;updateStockComputed();}
    else if(el.id==='srWarehouseRemarks')state.warehouseRemarks=el.value;
  });
  root.addEventListener('keydown',event=>{
    if(event.key!=='Enter'||!cfg||state.busy)return;
    if(event.target.id==='asnNumber' && asnMode() && event.target.closest('[data-mode="existing"]')){
      event.preventDefault();event.stopPropagation();if(!event.repeat)lookupAsn();return;
    }
    if(event.target.id==='srReplacementTarget'){event.preventDefault();applyReplacementTarget();return;}
    if(event.target.id==='srReplacementQuery'){event.preventDefault();searchReplacementItems(1,true);return;}
    if(event.target.matches('#srStockSearch,#srWarehouse')){
      event.preventDefault();
      state.search=document.getElementById('srStockSearch')?.value.trim()||'';
      state.warehouse=document.getElementById('srWarehouse')?.value||'';
      fetchStock(1);
    }
    if(event.target.id==='srPoQuery'){event.preventDefault();fetchPos(1,true);}
  });
  root.addEventListener('apex:date-selected',event=>{
    if(!cfg||event.target.dataset.dateRange!=='warehouse_response_delivery')return;
    state.from=event.detail.from||'';state.to=event.detail.to||state.from;updateDate();
  });
  root.addEventListener('toggle',event=>{if(state&&event.target.id==='srSelectedHistory')state.historyOpen=event.target.open;},true);
  function showDirectRequirements() {
    keepComposer();closeCalendar();
    root.dispatchEvent(new CustomEvent('apex:delivery-requirements',{detail:{
      selected:[...state.selected],covers:Object.fromEntries(state.covers),planning:state.planning,
      context:cfg}}));
  }
  function directPayload() {
    const sources=(cfg.sources||[]).map(source=>({kind:source.kind,id:String(source.id)}));
    return {sources,source:sources.length===1?sources[0]:undefined,delivery_method:cfg.delivery_method||undefined,
      booking_header_id:cfg.booking_header_id||bootstrap.booking_header_id||null,
      request_id:cfg.request_id||bootstrap.request_id||null,holding_id:cfg.holding_id||bootstrap.holding_id||null,holding_scope:cfg.holding_scope||bootstrap.holding_scope||null,
      transfer_date:state.from,delivery_date:state.from,destination_type:cfg.destination_type||'Customer',
      destination_name:cfg.destination_name||cfg.request.destination||'',remarks:state.warehouseRemarks.trim(),
      groups:orderedPlans().map(plan=>({method:plan.method==='replacement'?'REPLACEMENT':'ORIGINAL',
        arrangement_id:plan.arrangement_id||cfg.arrangement_id||null,
        reason:plan.reason||cfg.additional_reason||'',booking_id:plan.booking_id||null,offer_line_id:plan.offer_line_id||null,booking_line_ids:plan.booking_line_ids||[],
        coverage:plan.originals.map(original=>{const line=cfg.lines.find(row=>row.key===original.key);return {
          kind:line.source_kind||line.kind,document_id:String(line.document_id||line.source_id),
          line_id:String(line.line_id||line.id),qty:String(original.covered_qty)};}),
        stock:plan.stocks.map(stock=>({allocation_id:String(stock.allocation_id),qty:String(stock.quantity)}))}))};
  }
  function beginDirect(data, choices = {}) {
    if(!directMode)return;
    generation+=1;abortReads();closeCalendar();disposed=false;directMethodDrafts.clear();state=freshState();cfg=normalize(data);
    cfg.delivery_method=String(choices.delivery_method||data.delivery_method||'').toUpperCase();
    cfg.sources=data.sources||choices.sources||[];
    state.selected=new Set((choices.selected||cfg.selected_keys||[]).map(String));
    state.covers=new Map(Object.entries(choices.covers||{}).map(([key,value])=>[String(key),String(value)]));
    state.planning=choices.planning||'';
    state.from=isoDate(bookedDelivery()?(cfg.transfer_date||cfg.business_today||''):(cfg.delivery_date||''));state.to=state.from;state.dateChoice='CONFIRM';state.step=2;
    state.warehouseRemarks=cfg.default_remarks||'';
    const supplied=(cfg.plans||[]).map((plan,index)=>({...plan,key:String(plan.key||`booked:${index}`),
      method:String(plan.method).toLowerCase()==='original'?'original':'replacement',
      originals:(plan.originals||[]).map(original=>({...original,key:String(original.key),qty_to_cover:String(original.qty_to_cover??original.covered_qty),covered_qty:String(original.covered_qty??original.qty_to_cover)})),
      stocks:(plan.stocks||[]).map(stock=>({...normalizeSource(stock),quantity:String(stock.quantity??stock.qty),available_qty:String(stock.available_qty??stock.quantity??stock.qty)})),reason:plan.reason||''}));
    if(supplied.length){
      cfg.preparation_groups=supplied;
      for(const plan of supplied){
        for(const original of plan.originals){state.selected.add(original.key);state.covers.set(original.key,original.qty_to_cover);}
        if(cfg.allocation_complete||plan.complete===true){state.prepared.set(plan.key,{...plan,locked:plan.complete!==false&&!plan.allow_partial});}
        else {state.index=supplied.indexOf(plan);clearComposer();state.method=plan.method;state.added=new Map(plan.stocks.map(stock=>[currentSourceKey(stock),stock]));state.addedOnce=plan.stocks.length>0;state.summaryMode=false;state.reason=plan.reason;state.composerKey=plan.key;state.composers.set(plan.key,composerCopy());}
      }
      state.index=0;state.composerKey='';state.planning='item';
      if(cfg.allocation_complete)state.step=4;
    }
    for(const line of selectedLines())if(!state.covers.has(line.key))state.covers.set(line.key,String(line.qty_to_cover??line.outstanding_qty??line.requested_qty));
    document.getElementById('cdSourcePanel')?.setAttribute('hidden','');
    for(const id of ['srSummary','srSteps','srStage'])document.getElementById(id).hidden=false;
    message();root.setAttribute('aria-busy','false');render();
  }
  function resumeDirect(choices) {
    if(!directMode||!cfg)return;
    const nextMethod=String(choices.delivery_method||'').toUpperCase(),previousMethod=String(cfg.delivery_method||'').toUpperCase();
    let methodChanged=false;
    if(!cfg.preparation_groups?.length&&nextMethod!==previousMethod){
      keepComposer();stockAbort?.abort();stockSequence+=1;
      directMethodDrafts.set(previousMethod,state);
      const timing={from:state.from,to:state.to,dateChoice:state.dateChoice,warehouseRemarks:state.warehouseRemarks};
      state=directMethodDrafts.get(nextMethod)||Object.assign(freshState(),timing);methodChanged=true;
    }
    cfg.delivery_method=nextMethod;
    state.selected=new Set(choices.selected.map(String));state.covers=new Map(Object.entries(choices.covers).map(([key,value])=>[String(key),String(value)]));state.planning=choices.planning;
    cfg.additional_shipment=choices.additional_shipment||false;cfg.arrangement_id=choices.arrangement_id||null;cfg.additional_reason=choices.additional_reason||'';
    state.step=2;state.navigation=[];document.getElementById('cdSourcePanel')?.setAttribute('hidden','');
    for(const id of ['srSummary','srSteps','srStage'])document.getElementById(id).hidden=false;
    message(methodChanged?'Review the stock for the selected delivery method. Stock prepared under the other method is preserved only in this open page and will not be submitted.':'');render();
  }
  if(directMode)window.ApexStockPreparation={begin:beginDirect,resume:resumeDirect,restart};
  function discard() {
    disposed=true;generation+=1;stockSequence+=1;poSequence+=1;abortReads();closeCalendar();
    state=freshState();cfg=null;directMethodDrafts.clear();message();
    document.getElementById('srSummary').replaceChildren();document.getElementById('srSteps').replaceChildren();
    stage.innerHTML='<div class="sr-loading" role="status">Open this request to begin a new preparation.</div>';
  }
  // Clearing the DOM as well as memory prevents restored form controls in bfcache.
  window.addEventListener('pagehide',discard);
  window.addEventListener('pageshow',event=>{if(event.persisted)restart();});
  window.addEventListener('popstate',()=>{if(!disposed)restart();});
  restart();
})();

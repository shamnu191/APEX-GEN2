(() => {
  'use strict';
  const cfg = window.APEX_DASHBOARD_CONFIG || {};
  const root = document.getElementById('smartHomeRoot');
  const grid = document.getElementById('smartDashboardGrid');
  if (!root || !grid || root.dataset.dashboardInitialized === '1') return;
  root.dataset.dashboardInitialized = '1';

  const csrf = document.querySelector('meta[name="csrf-token"]')?.content || '';
  const toolbar = document.getElementById('smartEditToolbar');
  const customize = document.getElementById('customizeHomeButton');
  const addButton = document.getElementById('addWidgetButton');
  const addSlot = document.getElementById('smartAddSlot');
  const saveButton = document.getElementById('saveHomeButton');
  const cancelButton = document.getElementById('cancelHomeButton');
  const resetButton = document.getElementById('resetHomeButton');
  const message = document.getElementById('smartHomeMessage');
  const catalogModal = document.getElementById('widgetCatalogModal');
  const catalogGroups = document.getElementById('widgetCatalogGroups');
  const catalogSearch = document.getElementById('widgetCatalogSearch');
  const configModal = document.getElementById('widgetConfigModal');
  const configFields = document.getElementById('widgetConfigFields');
  const configTitle = document.getElementById('widgetConfigTitle');
  const configSubtitle = document.getElementById('widgetConfigSubtitle');
  const configError = document.getElementById('widgetConfigError');
  const applyConfig = document.getElementById('applyWidgetConfig');
  const detailModal = document.getElementById('widgetDetailModal');
  const detailTitle = document.getElementById('widgetDetailTitle');
  const detailSubtitle = document.getElementById('widgetDetailSubtitle');
  const detailError = document.getElementById('widgetDetailError');
  const detailBody = document.getElementById('widgetDetailBody');

  const deepCopy = value => JSON.parse(JSON.stringify(value ?? null));
  const initialSpecs = deepCopy(cfg.specs || []);
  let specs = deepCopy(cfg.specs || []);
  let editMode = false;
  let configuringInstance = null;
  let configuringMetrics = [];
  let draftCounter = 0;
  const catalogByKey = new Map((cfg.catalog || []).map(row => [row.key, row]));
  const options = cfg.options || {};
  const widgetRequests = new Map();
  const optionRequests = new Map();
  let itemRequest = null;
  let detailRequest = null;
  const savedMarkup = new Map([...grid.querySelectorAll('.smart-widget')].map(node => [node.dataset.widgetInstance, node.outerHTML]));
  const deferredQueue = [];
  let visibleCards;
  let pageReads = new AbortController();
  let activeWidgets = 0;
  let leaving = false;
  const cancelWidgetLoad = instance => {
    const active = widgetRequests.get(instance);
    if (!active) return;
    widgetRequests.delete(instance);
    active.controller.abort();
    const node = widgetNode(instance);
    node?.removeAttribute('aria-busy');
    node?.querySelectorAll('[data-widget-refresh]').forEach(button => {
      button.disabled = false;
      if (button.dataset.beforeRead) button.textContent = button.dataset.beforeRead;
    });
  };

  const escapeHtml = value => String(value ?? '').replace(/[&<>'"]/g, ch => ({'&':'&amp;','<':'&lt;','>':'&gt;',"'":'&#39;','"':'&quot;'}[ch]));
  const legacyInvoiceWidgetKeys = new Set(['nav:invoices', ...[
    'bags_tender','direct_purchase','formula_tender','celiac_tender',
    'low_protein_tender','gluten_free_tender','marketplace','hospital_po',
    'add_invoice','bulk_entry'
  ].map(key => 'nav:invoices::invoices.' + key)]);
  const currentWidgetKey = key => legacyInvoiceWidgetKeys.has(key) ? 'nav:invoices::invoices.list_invoices' : key;
  const definitionForSpec = spec => catalogByKey.get(currentWidgetKey(spec?.widget_key || ''));
  const findSpec = instance => specs.find(row => row.instance_key === instance);
  const findInstancesByKey = key => specs.filter(row => currentWidgetKey(row.widget_key) === currentWidgetKey(key));
  const dataWidgetCount = () => specs.filter(row => definitionForSpec(row)?.widget_type !== 'QUICK_LINK').length;
  const canAddAnyWidget = () => {
    if (dataWidgetCount() < Number(cfg.maxWidgets || 12)) return true;
    return catalogByKey.has('quick_links') && findInstancesByKey('quick_links').length === 0;
  };
  const selectorForInstance = instance => `.smart-widget[data-widget-instance="${CSS.escape(instance)}"]`;
  const widgetNode = instance => grid.querySelector(selectorForInstance(instance));
  const nextInstanceKey = key => `draft-${Date.now()}-${++draftCounter}-${String(key).replace(/[^A-Za-z0-9_-]/g, '')}`;
  const clamp = (value, min, max) => Math.max(min, Math.min(max, value));
  const applySpecDimensions = (node, spec) => {
    if (!node || !spec) return;
    const minWidth = Number(spec.min_width_span || node.dataset.widgetMinWidthSpan || 2);
    const minHeight = Number(spec.min_height_span || node.dataset.widgetMinHeightSpan || 2);
    const width = clamp(Number(spec.width_span || 4), minWidth, 12);
    const height = clamp(Number(spec.height_span || 8), minHeight, 24);
    spec.width_span = width; spec.height_span = height;
    node.style.setProperty('--widget-col-span', String(width));
    node.style.setProperty('--widget-row-span', String(height));
    node.dataset.widgetWidthSpan = String(width);
    node.dataset.widgetHeightSpan = String(height);
    node.dataset.widgetMinWidthSpan = String(minWidth);
    node.dataset.widgetMinHeightSpan = String(minHeight);
    const label = node.querySelector('[data-widget-resize-dimensions]');
    if (label) label.textContent = `${width} × ${height}`;
  };

  const showMessage = (text, type = 'info') => {
    if (!message) return;
    message.hidden = !text;
    message.textContent = text || '';
    message.className = `smart-home-message ${type}`;
  };
  const openModal = modal => {
    if (!modal) return;
    modal.classList.add('open');
    modal.setAttribute('aria-hidden', 'false');
    document.body.classList.add('modal-open');
  };
  const closeModal = modal => {
    if (!modal) return;
    if (modal === configModal) {
      for (const controller of optionRequests.values()) controller.abort();
      optionRequests.clear(); itemRequest?.abort(); itemRequest = null;
    }
    if (modal === detailModal) { detailRequest?.abort(); detailRequest = null; }
    modal.classList.remove('open');
    modal.setAttribute('aria-hidden', 'true');
    if (!document.querySelector('.erp-modal.open')) document.body.classList.remove('modal-open');
  };
  const api = async (url, optionsArg = {}) => {
    if (leaving) throw new DOMException('Page closed', 'AbortError');
    const method = String(optionsArg.method || 'GET').toUpperCase();
    const headers = {Accept: 'application/json', ...(optionsArg.headers || {}),
      'X-APEX-Home-Scope': root.dataset.analyticsWorkspace + '/' + document.body.dataset.sidebarUser};
    if (method !== 'GET') {
      headers['Content-Type'] = 'application/json';
      if (csrf) headers['X-CSRFToken'] = csrf;
    }
    const response = await fetch(url, {erpSkipLoading:true, signal:pageReads.signal, credentials: 'same-origin', cache: 'no-store', ...optionsArg, method, headers});
    const data = await response.json().catch(() => null);
    if (!response.ok || !data || data.ok === false) {
      const status = response.redirected && !data ? 401 : response.status;
      const message = status === 401 ? 'Sign in again to continue.' : `Request failed (HTTP ${status}).`;
      throw Object.assign(new Error(data?.error || data?.message || message), {status});
    }
    return data;
  };

  let catalogRequest = null;
  const refreshCatalog = () => {
    if (!cfg.catalogUrl) return Promise.resolve();
    if (catalogRequest) return catalogRequest;
    catalogRequest = api(cfg.catalogUrl).then(data => {
      if (!Array.isArray(data.catalog)) throw new Error('The current widget catalog could not be loaded.');
      cfg.catalog = data.catalog;
      cfg.catalogVersion = data.catalog_version;
      catalogByKey.clear();
      data.catalog.forEach(def => catalogByKey.set(def.key, def));
      // Only navigation presentation changes here: retain widget IDs, order,
      // geometry and filters, and do not re-query any metric or reload Analytics.
      specs.forEach(spec => {
        const node = widgetNode(spec.instance_key);
        const link = node?.querySelector('[data-module-widget-link]');
        if (!link) return;
        const def = definitionForSpec(spec);
        if (!def?.target_url) {
          link.removeAttribute('href');
          link.setAttribute('aria-disabled', 'true');
          const description = link.querySelector('[data-module-widget-description]');
          if (description) description.textContent = 'This module is no longer available in your workspace.';
          return;
        }
        link.href = def.target_url;
        link.removeAttribute('aria-disabled');
        const title = link.querySelector('[data-module-widget-title]');
        const description = link.querySelector('[data-module-widget-description]');
        const parent = link.querySelector('[data-module-widget-parent]');
        const icon = link.querySelector('[data-module-widget-icon]');
        if (title) title.textContent = def.title;
        if (description) description.textContent = def.description || '';
        if (parent) parent.textContent = String(def.category || '').replace(/ · Modules$/, '');
        if (icon && typeof def.icon_html === 'string') icon.innerHTML = def.icon_html;
      });
    }).finally(() => { catalogRequest = null; });
    return catalogRequest;
  };

  const normalizePositions = () => specs.forEach((row, index) => { row.position = index + 1; });
  const syncGridOrder = () => {
    normalizePositions();
    let cursor = grid.firstElementChild;
    for (const spec of specs) {
      const node = widgetNode(spec.instance_key);
      if (!node) continue;
      applySpecDimensions(node, spec);
      if (node !== cursor) grid.insertBefore(node, cursor);
      cursor = node.nextElementSibling;
    }
    if (addSlot) addSlot.hidden = !editMode || !canAddAnyWidget();
  };
  const setEditMode = enabled => {
    editMode = !!enabled;
    root.classList.toggle('is-editing', editMode);
    if (toolbar) toolbar.hidden = !editMode;
    if (customize) customize.hidden = editMode;
    if (addSlot) addSlot.hidden = !editMode || !canAddAnyWidget();
    grid.querySelectorAll('.smart-widget').forEach(node => { node.draggable = false; });
    if (editMode) showMessage('Edit mode is active. Drag a card to move it, or drag its right/bottom/corner edge to resize. Save Layout to persist changes.', 'info');
    else showMessage('', 'info');
  };
  const replaceWidgetHtml = (instance, html, preserveLegend = true) => {
    const old = widgetNode(instance);
    if (!old) return false;
    const wrapper = document.createElement('div');
    wrapper.innerHTML = String(html || '').trim();
    const next = wrapper.firstElementChild;
    const spec = next && findSpec(next.dataset.widgetInstance);
    if (!spec || spec.widget_key !== next.dataset.widgetKey ||
        (preserveLegend && next.dataset.widgetInstance !== instance)) return false;
    // A deferred result changes only the contents of its own card. Never
    // detach siblings, restart their charts or move a focused control on them.
    const selection = window.APEX_ANALYTICS?.unmount(old);
    for (const attr of next.attributes) old.setAttribute(attr.name, attr.value);
    old.replaceChildren(...next.childNodes);
    applySpecDimensions(old, spec);
    old.removeAttribute('aria-busy');
    if (initialSpecs.some(row => row.instance_key === spec.instance_key)) {
      savedMarkup.set(spec.instance_key, old.outerHTML);
    }
    window.APEX_ANALYTICS?.mount(old, preserveLegend ? selection : undefined);
    return true;
  };
  const previewSpec = async spec => {
    const payload = {...deepCopy(spec), position: 1};
    return api(cfg.previewUrl, {method: 'POST', body: JSON.stringify(payload)});
  };


  const readWidget = async (instance, signal) => {
    const url = `${cfg.widgetDataUrl}?instance_key=${encodeURIComponent(instance)}`;
    // The shared fetch layer owns one transient retry for widget GETs.
    // Never multiply attempts here or retry a failed preview POST.
    return api(url, {signal});
  };
  const widgetFailure = (instance, error) => {
    const node = widgetNode(instance);
    if (!node) return;
    const messageText = error.message || 'Please retry this widget.';
    const expired = [401, 403, 404, 409].includes(error.status);
    if (expired) {
      window.APEX_ANALYTICS?.unmount(node);
      node.replaceChildren();
    }
    let state = node.querySelector('.smart-widget-load-state');
    if (!state) { state = document.createElement('div'); state.className = 'smart-empty-state compact smart-widget-load-state'; node.append(state); }
    state.setAttribute('role', 'alert');
    state.innerHTML = `<strong>Unable to load widget</strong><small>${escapeHtml(messageText)}</small><button id="home_widget_retry_${escapeHtml(instance)}" type="button" class="btn btn-secondary btn-small" data-widget-refresh>Retry</button>`;
    node.dataset.widgetDemand = '1';
    if (expired) savedMarkup.set(instance, node.outerHTML);
  };
  const loadWidget = (instance, deferred = false) => {
    const pending = widgetRequests.get(instance);
    if (pending) return pending.promise;
    const spec = findSpec(instance), node = widgetNode(instance);
    if (!spec || !node || leaving) return Promise.resolve();
    const controller = new AbortController();
    const requestState = {controller, promise: null};
    node.setAttribute('aria-busy', 'true');
    const demand = node.querySelector('[data-widget-refresh]');
    if (demand && node.dataset.widgetDemand === '1') {
      demand.dataset.beforeRead = demand.textContent;
      demand.textContent = 'Loading…';
    }
    node.querySelectorAll('[data-widget-refresh]').forEach(button => { button.disabled = true; });
    requestState.promise = (async () => {
      try {
        const data = deferred && cfg.widgetDataUrl
          ? await readWidget(instance, controller.signal)
          : await api(cfg.previewUrl, {method: 'POST', signal: controller.signal, body: JSON.stringify({...deepCopy(spec), position: 1})});
        if (widgetRequests.get(instance) !== requestState || !findSpec(instance) || leaving) return;
        if (!replaceWidgetHtml(instance, data.html)) throw new Error('This widget could not be displayed.');
      } catch (error) {
        if (error.name !== 'AbortError' && widgetRequests.get(instance) === requestState && !leaving) widgetFailure(instance, error);
      } finally {
        if (widgetRequests.get(instance) === requestState) {
          widgetRequests.delete(instance);
          const current = widgetNode(instance);
          current?.removeAttribute('aria-busy');
          current?.querySelectorAll('[data-widget-refresh]').forEach(button => { button.disabled = false; });
        }
      }
    })();
    widgetRequests.set(instance, requestState);
    return requestState.promise;
  };
  let observingCount = false;
  const drainWidgets = () => {
    if (leaving || document.hidden || !deferredQueue.length) return;
    // The existing server grants two optional reads per four-thread worker.
    // Start rendering immediately. If the notification badge is already
    // using one slot, release the second widget as soon as that read ends.
    const activity = window.ApexActivityCenter;
    const sharing = activity?.counting && typeof activity.whenCountSettles === 'function';
    if (sharing && !observingCount) {
      observingCount = true;
      activity.whenCountSettles(() => {
        observingCount = false;
        drainWidgets();
      });
    }
    while (activeWidgets < (sharing ? 1 : 2) && deferredQueue.length) {
      const {instance, manual} = deferredQueue.shift();
      const node = widgetNode(instance);
      if (!node || widgetRequests.has(instance)) continue;
      const deferred = node.dataset.widgetDeferred === '1';
      if (!manual) {
        if (!deferred || node.dataset.widgetDemand === '1') continue;
        const rect = node.getBoundingClientRect();
        if (rect.bottom <= 0 || rect.top >= window.innerHeight || !rect.width) continue;
      }
      visibleCards?.unobserve(node);
      activeWidgets += 1;
      loadWidget(instance, deferred).finally(() => { activeWidgets -= 1; drainWidgets(); });
    }
  };
  const enqueue = (node, manual = false) => {
    const instance = node?.dataset.widgetInstance;
    if (leaving || !instance || widgetRequests.has(instance)) return;
    const pending = deferredQueue.find(row => row.instance === instance);
    if (pending) { pending.manual ||= manual; return; }
    if (manual || node.dataset.widgetKey === 'attention_required') deferredQueue.unshift({instance, manual});
    else deferredQueue.push({instance, manual});
  };
  if ('IntersectionObserver' in window) visibleCards = new IntersectionObserver(entries => {
    for (const entry of entries) if (entry.isIntersecting) enqueue(entry.target);
    drainWidgets();
  });
  const queueDeferredWidgets = () => {
    if (leaving || document.hidden) return;
    visibleCards?.disconnect();
    grid.querySelectorAll('[data-widget-deferred="1"]:not([data-widget-demand="1"])').forEach(node => {
      if (visibleCards) visibleCards.observe(node);
      else enqueue(node);
    });
    drainWidgets();
  };
  if (!visibleCards) window.addEventListener('scroll', queueDeferredWidgets, {passive:true});
  const stopReads = () => {
    leaving = true;
    visibleCards?.disconnect();
    deferredQueue.length = 0;
    pageReads.abort();
    for (const instance of widgetRequests.keys()) cancelWidgetLoad(instance);
    for (const controller of optionRequests.values()) controller.abort();
    detailRequest?.abort(); itemRequest?.abort();
  };
  const resumeReads = () => {
    if (!leaving) return;
    pageReads = new AbortController();
    leaving = false;
    queueDeferredWidgets();
  };
  const restoreLayout = () => {
    for (const instance of widgetRequests.keys()) cancelWidgetLoad(instance);
    grid.querySelectorAll('.smart-widget').forEach(node => { window.APEX_ANALYTICS?.unmount(node); node.remove(); });
    specs = deepCopy(initialSpecs);
    for (const spec of specs) {
      const wrapper = document.createElement('div');
      wrapper.innerHTML = savedMarkup.get(spec.instance_key) || '';
      const node = wrapper.firstElementChild;
      if (node) { grid.insertBefore(node, addSlot || null); window.APEX_ANALYTICS?.mount(node); }
    }
    syncGridOrder(); setEditMode(false); queueDeferredWidgets();
  };

  const addWidget = async key => {
    const def = catalogByKey.get(key);
    if (!def) return showMessage('That widget is no longer available for your account.', 'error');
    if (def.widget_type !== 'QUICK_LINK' && dataWidgetCount() >= Number(cfg.maxWidgets || 12)) return showMessage(`Analytics supports a maximum of ${cfg.maxWidgets || 12} active widgets. Quick Links does not count toward this limit.`, 'error');
    if (!def.allow_multiple && findInstancesByKey(key).length) return showMessage('That widget is already on your Analytics dashboard.', 'error');
    const spec = {
      id: null,
      instance_key: nextInstanceKey(key),
      widget_key: key,
      position: specs.length + 1,
      size_key: def.default_size,
      width_span: Number(def.layout?.default_width_span || 4),
      height_span: Number(def.layout?.default_height_span || 8),
      min_width_span: Number(def.layout?.min_width_span || 2),
      min_height_span: Number(def.layout?.min_height_span || 2),
      chart_type: def.default_chart || null,
      date_range_key: def.default_date_range || null,
      top_n: def.default_top_n || null,
      warehouse_id: null,
      supplier_id: null,
      item_type_id: null,
      item_id: null,
      sales_rep_user_id: null,
      status_key: null,
      config: {}
    };
    if (Array.isArray(def.default_selected_metrics)) spec.config.selected_metrics = [...def.default_selected_metrics];
    if ((def.filters || []).includes('movement_basis')) spec.config.movement_basis = 'QTY_OUT';
    if ((def.filters || []).includes('demand_basis')) spec.config.demand_basis = def.demand_bases?.[0]?.key || '';
    if ((def.filters || []).includes('grouping')) spec.config.grouping = 'AUTO';
    if ((def.filters || []).includes('expiry_range')) spec.config.expiry_range_key = 'NEXT_3_MONTHS';
    if ((def.filters || []).includes('schedule_range')) spec.config.schedule_range_key = 'ALL';
    if ((def.filters || []).includes('stock_basis')) spec.config.stock_basis = 'AVAILABLE';
    showMessage(`Adding ${def.title}…`, 'info');
    try {
      const data = await previewSpec(spec);
      specs.push(spec);
      const wrapper = document.createElement('div');
      wrapper.innerHTML = String(data.html || '').trim();
      if (wrapper.firstElementChild) {
        const added = wrapper.firstElementChild;
        grid.insertBefore(added, addSlot || null);
        window.APEX_ANALYTICS?.mount(added);
      }
      closeModal(catalogModal);
      renderCatalog(catalogSearch?.value || '');
      syncGridOrder();
      showMessage(`${def.title} added. Save Layout to keep it.`, 'success');
    } catch (error) {
      showMessage(error.message || 'Unable to add widget.', 'error');
    }
  };

  const removeWidget = instance => {
    if (specs.length <= 1) return showMessage('Keep at least one Analytics widget.', 'error');
    const spec = findSpec(instance), def = definitionForSpec(spec);
    specs = specs.filter(row => row.instance_key !== instance);
    cancelWidgetLoad(instance);
    const removed = widgetNode(instance);
    if (removed) { window.APEX_ANALYTICS?.unmount(removed); removed.remove(); }
    normalizePositions();
    renderCatalog(catalogSearch?.value || '');
    syncGridOrder();
    showMessage(`${def?.title || 'Widget'} removed from the draft layout.`, 'info');
  };
  const moveWidget = (instance, delta) => {
    const index = specs.findIndex(row => row.instance_key === instance);
    const target = index + delta;
    if (index < 0 || target < 0 || target >= specs.length) return;
    [specs[index], specs[target]] = [specs[target], specs[index]];
    syncGridOrder();
  };
  const gridMetrics = () => {
    const styles = getComputedStyle(grid);
    const columns = styles.gridTemplateColumns.split(' ').filter(Boolean).length || 12;
    const gapX = parseFloat(styles.columnGap || styles.gap || '0') || 0;
    const gapY = parseFloat(styles.rowGap || styles.gap || '0') || 0;
    const colWidth = (grid.clientWidth - Math.max(0, columns - 1) * gapX) / columns;
    const rowHeight = parseFloat(styles.gridAutoRows || '32') || 32;
    return {columns, colUnit: Math.max(1, colWidth + gapX), rowUnit: Math.max(1, rowHeight + gapY)};
  };

  const beginResize = (event, handle) => {
    if (!editMode || event.button !== 0) return;
    const node = handle.closest('.smart-widget');
    const instance = node?.dataset.widgetInstance;
    const spec = findSpec(instance);
    if (!node || !spec) return;
    event.preventDefault(); event.stopPropagation();
    const edge = String(handle.dataset.widgetResizeEdge || 'corner');
    const metrics = gridMetrics();
    const startX = event.clientX, startY = event.clientY;
    const startWidth = Number(spec.width_span || 4), startHeight = Number(spec.height_span || 8);
    const minWidth = Number(spec.min_width_span || node.dataset.widgetMinWidthSpan || 2);
    const minHeight = Number(spec.min_height_span || node.dataset.widgetMinHeightSpan || 2);
    const pointerId = event.pointerId;
    handle.setPointerCapture?.(pointerId);
    root.classList.add('is-resizing-widget'); node.classList.add('is-resizing');

    const move = moveEvent => {
      let width = startWidth, height = startHeight;
      if (edge === 'right' || edge === 'corner') width = clamp(startWidth + Math.round((moveEvent.clientX - startX) / metrics.colUnit), minWidth, 12);
      if (edge === 'bottom' || edge === 'corner') height = clamp(startHeight + Math.round((moveEvent.clientY - startY) / metrics.rowUnit), minHeight, 24);
      spec.width_span = width; spec.height_span = height;
      applySpecDimensions(node, spec);
    };
    const finish = () => {
      handle.removeEventListener('pointermove', move);
      handle.removeEventListener('pointerup', finish);
      handle.removeEventListener('pointercancel', finish);
      root.classList.remove('is-resizing-widget'); node.classList.remove('is-resizing');
      try { handle.releasePointerCapture?.(pointerId); } catch (_) {}
      showMessage(`Card resized to ${spec.width_span} columns × ${spec.height_span} rows. Save Layout to keep it.`, 'info');
    };
    handle.addEventListener('pointermove', move);
    handle.addEventListener('pointerup', finish);
    handle.addEventListener('pointercancel', finish);
  };

  let draggingInstance = null;
  grid.addEventListener('pointerdown', event => {
    const handle = event.target.closest('[data-widget-drag]');
    if (!handle || !editMode) return;
    const node = handle.closest('.smart-widget');
    if (node) node.draggable = true;
  });
  grid.addEventListener('dragstart', event => {
    const node = event.target.closest('.smart-widget');
    if (!editMode || !node?.draggable) { event.preventDefault(); return; }
    draggingInstance = node.dataset.widgetInstance || null;
    node.classList.add('is-dragging');
    event.dataTransfer.effectAllowed = 'move';
    event.dataTransfer.setData('text/plain', draggingInstance || '');
  });
  grid.addEventListener('dragover', event => {
    if (!editMode || !draggingInstance) return;
    const targetNode = event.target.closest('.smart-widget');
    if (!targetNode || targetNode.dataset.widgetInstance === draggingInstance) return;
    event.preventDefault();
    const from = specs.findIndex(row => row.instance_key === draggingInstance);
    const to = specs.findIndex(row => row.instance_key === targetNode.dataset.widgetInstance);
    if (from < 0 || to < 0 || from === to) return;
    const [moved] = specs.splice(from, 1); specs.splice(to, 0, moved); syncGridOrder();
  });
  grid.addEventListener('drop', event => { if (draggingInstance) event.preventDefault(); });
  grid.addEventListener('dragend', () => {
    grid.querySelectorAll('.smart-widget').forEach(node => { node.classList.remove('is-dragging'); node.draggable = false; });
    if (draggingInstance) showMessage('Card moved. Save Layout to keep the new order.', 'info');
    draggingInstance = null; normalizePositions();
  });
  grid.addEventListener('pointerdown', event => {
    const handle = event.target.closest('[data-widget-resize-edge]');
    if (handle) beginResize(event, handle);
  });

  const optionKinds = {warehouse_id: 'warehouses', supplier_id: 'suppliers', item_type_id: 'item_types', sales_rep_user_id: 'sales_reps'};
  const optionSelect = (name, label, rows, value, allLabel = 'All') => {
    const values = [...(rows || [])];
    if (value && !values.some(row => String(row.id) === String(value))) values.unshift({id: value, label: `Selected ${label} #${value}`});
    const opts = [`<option value="">${escapeHtml(allLabel)}</option>`].concat(values.map(row => `<option value="${escapeHtml(row.id)}" ${String(value || '') === String(row.id) ? 'selected' : ''}>${escapeHtml(row.label)}</option>`));
    return `<div class="detail-field"><label for="home_filter_${name}">${escapeHtml(label)}</label><div class="smart-commit-search"><input id="home_filter_search_${name}" type="search" data-option-search="${name}" placeholder="Search ${escapeHtml(label)}" aria-label="Search ${escapeHtml(label)}" autocomplete="off"><button id="home_filter_search_button_${name}" type="button" class="btn btn-secondary btn-small" data-option-search-button="${name}">Search</button></div><select id="home_filter_${name}" data-config-field="${name}" data-option-kind="${optionKinds[name]}" data-option-all="${escapeHtml(allLabel)}">${opts.join('')}</select><small data-option-status="${name}" role="status"></small></div>`;
  };
  const loadFilterOptions = async name => {
    const instance = configuringInstance, spec = findSpec(instance);
    const select = configFields.querySelector(`[data-config-field="${name}"]`);
    const input = configFields.querySelector(`[data-option-search="${name}"]`);
    const button = configFields.querySelector(`[data-option-search-button="${name}"]`);
    const status = configFields.querySelector(`[data-option-status="${name}"]`);
    if (!spec || !select || !cfg.optionsUrl) return;
    optionRequests.get(name)?.abort();
    const controller = new AbortController(); optionRequests.set(name, controller);
    const selected = select.value;
    const query = new URLSearchParams({widget_key: spec.widget_key, kind: select.dataset.optionKind, q: input?.value || '', selected_id: selected});
    if (button) button.disabled = true;
    if (status) status.textContent = 'Loading options…';
    try {
      const data = await api(`${cfg.optionsUrl}?${query}`, {signal: controller.signal});
      if (optionRequests.get(name) !== controller || configuringInstance !== instance || !select.isConnected) return;
      const current = select.value, rows = [...(data.results || [])];
      if (current && !rows.some(row => String(row.id) === current)) rows.unshift({id: current, label: select.selectedOptions[0]?.textContent || `Selected #${current}`});
      select.innerHTML = `<option value="">${escapeHtml(select.dataset.optionAll)}</option>` + rows.map(row => `<option value="${escapeHtml(row.id)}" ${String(row.id) === current ? 'selected' : ''}>${escapeHtml(row.label)}</option>`).join('');
      if (status) status.textContent = data.more ? 'More options are available. Search to find any matching record.' : '';
    } catch (error) {
      if (error.name !== 'AbortError' && optionRequests.get(name) === controller && status) status.textContent = error.message || 'Unable to load options. Search again to retry.';
    } finally {
      if (optionRequests.get(name) === controller) { optionRequests.delete(name); if (button) button.disabled = false; }
    }
  };
  const metricMetadata = (spec, def) => {
    let payload = {};
    try { payload = JSON.parse(widgetNode(spec.instance_key)?.querySelector('[data-widget-metric-options]')?.textContent || '{}'); } catch (_) {}
    const rows = payload.options?.length ? payload.options : (def.metric_options || []);
    const selected = Array.isArray(spec.config?.selected_metrics) ? spec.config.selected_metrics
      : Array.isArray(payload.selected) ? payload.selected
      : Array.isArray(def.default_selected_metrics) ? def.default_selected_metrics : rows.map(row => row.key);
    return {rows, selected};
  };
  const parameterFields = (spec, def) => {
    const {rows, selected} = metricMetadata(spec, def);
    configuringMetrics = rows;
    if (!rows.length) return '';
    return `<section class="smart-parameter-section" aria-labelledby="smartParameterHeading">
      <header><strong id="smartParameterHeading">ANALYTICS PARAMETERS</strong><span data-parameter-count role="status" aria-live="polite"></span></header>
      <div class="smart-parameter-actions"><button type="button" data-parameter-all>Select All Compatible</button><button type="button" data-parameter-clear>Clear</button></div>
      <div class="smart-parameter-list" role="group" aria-label="Analytics parameters">${rows.map(row => `<label class="smart-parameter-row"><input type="checkbox" data-parameter-key="${escapeHtml(row.key)}" ${selected.includes(row.key) ? 'checked' : ''}><span>${escapeHtml(row.label)}</span><small>${escapeHtml(row.unit || '')}</small></label>`).join('')}</div>
      <div class="smart-parameter-guidance" data-parameter-guidance hidden><span data-parameter-explanation></span><button type="button" data-parameter-use-bar>Use Bar</button></div>
      <small class="smart-parameter-note">Apply saves these parameters for your account. Chart legend selections remain temporary.</small>
    </section>`;
  };
  const selectedMetricOptions = () => {
    const selected = new Set([...configFields.querySelectorAll('[data-parameter-key]:checked')].map(input => input.dataset.parameterKey));
    return configuringMetrics.filter(row => selected.has(row.key));
  };
  const metricCompatibility = (rows, chartType) => {
    if (new Set(rows.map(row => row.unit || '')).size > 1) return 'Counts, quantities and monetary values need separate charts. Select parameters with the same unit.';
    const spec = findSpec(configuringInstance);
    if (spec?.widget_key === 'warehouse_analytics' && new Set(rows.map(row => row.family)).size > 1) return 'Current physical balances and historical movements need separate charts. Select one group.';
    if (['LINE', 'MULTI_LINE'].includes(chartType) && rows.some(row => row.time_series === false)) return 'These are current balances or states. Historical snapshots are unavailable. Use Bar to compare them.';
    if (['DONUT', 'PIE', 'STACKED_BAR', 'PERCENT_STACKED_BAR'].includes(chartType) && rows.length > 1) {
      const groups = rows[0].composition_groups || [];
      if (!groups.some(group => rows.every(row => (row.composition_groups || []).includes(group)))) return 'These parameters are not a verified part-to-whole total. Use Bar for comparisons, or choose compatible components.';
    }
    return '';
  };
  const syncParameterSelection = () => {
    const section = configFields.querySelector('.smart-parameter-section');
    if (!section) return;
    const selected = selectedMetricOptions();
    section.querySelector('[data-parameter-count]').textContent = `${selected.length} of ${configuringMetrics.length} selected`;
    const chartType = configFields.querySelector('[data-config-field="chart_type"]')?.value || '';
    const explanation = metricCompatibility(selected, chartType);
    const guidance = section.querySelector('[data-parameter-guidance]');
    guidance.hidden = !explanation;
    section.querySelector('[data-parameter-explanation]').textContent = explanation;
    const bar = section.querySelector('[data-parameter-use-bar]');
    bar.hidden = chartType === 'BAR' || !definitionForSpec(findSpec(configuringInstance))?.chart_types?.includes('BAR');
  };
  const selectAllCompatible = () => {
    const chartType = configFields.querySelector('[data-config-field="chart_type"]')?.value || '';
    const current = selectedMetricOptions();
    const seed = current[0];
    // Pick the largest compatible set, preferring the user's current unit/group.
    const candidates = configuringMetrics.map(first => {
      const picked = [first];
      if (metricCompatibility(picked, chartType)) return [];
      for (const row of configuringMetrics) {
        if (row.key !== first.key && !metricCompatibility([...picked, row], chartType)) picked.push(row);
      }
      return picked;
    }).filter(rows => rows.length && (!seed || rows.some(row => row.key === seed.key)));
    const chosen = candidates.sort((a, b) => b.length - a.length)[0] || [];
    const keys = new Set(chosen.map(row => row.key));
    configFields.querySelectorAll('[data-parameter-key]').forEach(input => { input.checked = keys.has(input.dataset.parameterKey); });
    syncParameterSelection();
  };
  const buildConfigFields = (spec, def) => {
    const fields = [];
    if ((def.chart_types || []).length) fields.push(`<label class="detail-field"><span>Graph Type</span><select data-config-field="chart_type">${def.chart_types.map(v => `<option value="${v}" ${v === spec.chart_type ? 'selected' : ''}>${v.replaceAll('_',' ')}</option>`).join('')}</select></label>`);
    if ((def.date_ranges || []).length) fields.push(`<label class="detail-field"><span>Period</span><select data-config-field="date_range_key">${def.date_ranges.map(v => `<option value="${v}" ${v === spec.date_range_key ? 'selected' : ''}>${v.replaceAll('_',' ')}</option>`).join('')}</select></label>`);
    if (def.default_top_n) fields.push(`<label class="detail-field"><span>Top N</span><select data-config-field="top_n">${[5,10,15,20].map(v => `<option value="${v}" ${Number(spec.top_n || def.default_top_n) === v ? 'selected' : ''}>Top ${v}</option>`).join('')}</select></label>`);
    const filters = def.filters || [];
    if (filters.includes('grouping')) fields.push(`<label class="detail-field"><span>Group By</span><select data-config-field="grouping"><option value="AUTO">Auto</option><option value="DAY">Day</option><option value="WEEK">Week</option><option value="MONTH">Month</option></select></label>`);
    if (filters.includes('warehouse')) fields.push(optionSelect('warehouse_id','Warehouse',options.warehouses,spec.warehouse_id,'All Warehouses'));
    if (filters.includes('supplier')) fields.push(optionSelect('supplier_id','Supplier',options.suppliers,spec.supplier_id,'All Suppliers'));
    if (filters.includes('item_type')) fields.push(optionSelect('item_type_id','Item Type',options.item_types,spec.item_type_id,'All Types'));
    if (filters.includes('sales_rep')) fields.push(optionSelect('sales_rep_user_id','Sales Rep',options.sales_reps,spec.sales_rep_user_id,'All Authorized Sales Reps'));
    if (filters.includes('movement_basis')) fields.push(`<label class="detail-field"><span>Movement Basis</span><select data-config-field="movement_basis"><option value="QTY_OUT">Quantity Out</option><option value="QTY_IN">Quantity In</option><option value="TOTAL_MOVEMENT">Total Movement</option></select></label>`);
    if (filters.includes('demand_basis')) fields.push(`<label class="detail-field"><span>Demand Basis</span><select data-config-field="demand_basis">${(def.demand_bases || []).map(row => `<option value="${escapeHtml(row.key)}">${escapeHtml(row.label)}</option>`).join('')}</select></label>`);
    if (filters.includes('schedule_range')) fields.push(`<label class="detail-field"><span>Requirement Schedule Date</span><select data-config-field="schedule_range_key"><option value="ALL">All Schedule Dates</option><option value="NEXT_30_DAYS">Next 30 Days</option><option value="NEXT_3_MONTHS">Next 3 Months</option><option value="NEXT_6_MONTHS">Next 6 Months</option><option value="NEXT_1_YEAR">Next 1 Year</option><option value="NEXT_2_YEARS">Next 2 Years</option><option value="CUSTOM">Custom Date Range</option></select></label><div class="smart-custom-dates" data-schedule-dates><label class="detail-field"><span>From Date</span><input type="date" data-config-field="schedule_from" value="${escapeHtml(spec.config?.schedule_from||'')}"></label><label class="detail-field"><span>To Date</span><input type="date" data-config-field="schedule_to" value="${escapeHtml(spec.config?.schedule_to||'')}"></label></div><small>Schedule Date applies to Sales Order requirement only. Available stock and minimum levels remain current.</small>`);
    if (filters.includes('expiry_range')) fields.push(`<label class="detail-field"><span>Expiry Window</span><select data-config-field="expiry_range_key"><option value="NEXT_30_DAYS">Next 30 Days</option><option value="NEXT_60_DAYS">Next 60 Days</option><option value="NEXT_90_DAYS">Next 90 Days</option><option value="NEXT_3_MONTHS">Next 3 Months</option><option value="NEXT_6_MONTHS">Next 6 Months</option><option value="NEXT_12_MONTHS">Next 12 Months</option><option value="EXPIRED">Expired</option><option value="CUSTOM">Custom Expiry Range</option></select></label>`);
    if (filters.includes('stock_basis')) fields.push(`<label class="detail-field"><span>Stock Basis</span><select data-config-field="stock_basis"><option value="AVAILABLE">Available Quantity</option><option value="ON_HAND">On Hand Quantity</option></select></label>`);
    if (filters.includes('sfda_status')) fields.push(`<label class="detail-field"><span>SFDA Status</span><select data-config-field="sfda_status"><option value="">All SFDA Statuses</option><option value="CLEARED">Cleared</option><option value="PENDING">Pending</option></select></label>`);
    if (filters.includes('flag_status')) fields.push(`<label class="detail-field"><span>Stock Flag</span><select data-config-field="flag_status"><option value="">All Flag Statuses</option><option value="CLEAR">Clear</option><option value="ACTIVE">Flagged / Active</option><option value="RESOLVED">Resolved</option></select></label>`);
    if (filters.includes('item')) fields.push(`<div class="detail-field smart-item-config"><span>Item</span><div class="smart-commit-search"><input type="search" data-item-search placeholder="Item code / name / NUPCO" autocomplete="off"><button class="btn btn-secondary btn-small" type="button" data-item-search-button>Search</button><button class="btn btn-ghost btn-small" type="button" data-item-clear>Clear</button></div><select data-config-field="item_id"><option value="${spec.item_id || ''}">${spec.item_id ? `Selected Item #${spec.item_id}` : 'All Items'}</option></select><small>Search runs only on Enter/Search; no database call while typing.</small></div>`);
    if ((def.date_ranges || []).length) fields.push(`<div class="smart-custom-dates" data-custom-dates><label class="detail-field"><span>From Date</span><input type="date" data-config-field="from_date" value="${escapeHtml(spec.config?.from_date || '')}"></label><label class="detail-field"><span>To Date</span><input type="date" data-config-field="to_date" value="${escapeHtml(spec.config?.to_date || '')}"></label></div>`);
    if (filters.includes('expiry_range')) fields.push(`<div class="smart-custom-dates" data-custom-expiry-dates><label class="detail-field"><span>Expiry From</span><input type="date" data-config-field="expiry_from" value="${escapeHtml(spec.config?.expiry_from || '')}"></label><label class="detail-field"><span>Expiry To</span><input type="date" data-config-field="expiry_to" value="${escapeHtml(spec.config?.expiry_to || '')}"></label></div>`);
    fields.push(parameterFields(spec, def));
    return fields.join('');
  };
  const syncCustomDateVisibility = () => {
    const period = configFields?.querySelector('[data-config-field="date_range_key"]')?.value;
    const block = configFields?.querySelector('[data-custom-dates]');
    if (block) block.hidden = period !== 'CUSTOM';
  };
  const syncExpiryDateVisibility = () => {
    const period = configFields?.querySelector('[data-config-field="expiry_range_key"]')?.value;
    const block = configFields?.querySelector('[data-custom-expiry-dates]');
    if (block) block.hidden = period !== 'CUSTOM';
  };
  const syncScheduleDateVisibility = () => {
    const block = configFields?.querySelector('[data-schedule-dates]');
    if (block) block.hidden = configFields.querySelector('[data-config-field="schedule_range_key"]').value !== 'CUSTOM';
  };
  const syncDemandScopeVisibility = () => {
    const basis = configFields?.querySelector('[data-config-field="demand_basis"]')?.value || '';
    const salesSelect = configFields?.querySelector('[data-config-field="sales_rep_user_id"]');
    const salesField = salesSelect?.closest('.detail-field');
    const transferBasis = basis === 'TRANSFER_OUT_QTY';
    if (salesField) salesField.hidden = transferBasis;
    if (transferBasis && salesSelect) salesSelect.value = '';
  };
  const openConfig = instance => {
    const spec = findSpec(instance), def = definitionForSpec(spec);
    if (!spec || !def) return;
    for (const controller of optionRequests.values()) controller.abort();
    optionRequests.clear(); itemRequest?.abort(); itemRequest = null;
    configuringInstance = instance;
    configTitle.textContent = def.title;
    configSubtitle.textContent = 'Choose parameters and filters. Apply saves this widget immediately for your account.';
    configError.hidden = true;
    configError.textContent = '';
    configFields.innerHTML = buildConfigFields(spec, def);
    if ((def.filters || []).includes('movement_basis')) configFields.querySelector('[data-config-field="movement_basis"]').value = spec.config?.movement_basis || 'QTY_OUT';
    if ((def.filters || []).includes('demand_basis')) configFields.querySelector('[data-config-field="demand_basis"]').value = spec.config?.demand_basis || def.demand_bases?.[0]?.key || '';
    if ((def.filters || []).includes('grouping')) configFields.querySelector('[data-config-field="grouping"]').value = spec.config?.grouping || 'AUTO';
    if ((def.filters || []).includes('expiry_range')) configFields.querySelector('[data-config-field="expiry_range_key"]').value = spec.config?.expiry_range_key || 'NEXT_3_MONTHS';
    if ((def.filters || []).includes('stock_basis')) configFields.querySelector('[data-config-field="stock_basis"]').value = spec.config?.stock_basis || 'AVAILABLE';
    if ((def.filters || []).includes('sfda_status')) configFields.querySelector('[data-config-field="sfda_status"]').value = spec.config?.sfda_status || '';
    if ((def.filters || []).includes('flag_status')) configFields.querySelector('[data-config-field="flag_status"]').value = spec.config?.flag_status || '';
    if ((def.filters || []).includes('schedule_range')) {
      configFields.querySelector('[data-config-field="schedule_range_key"]').value = spec.config?.schedule_range_key || 'ALL';
      const items = configFields.querySelector('[data-config-field="item_id"]');
      items.multiple = true; items.size = 5;
      const ids = spec.config?.item_ids?.length ? spec.config.item_ids : (spec.item_id ? [String(spec.item_id)] : []);
      items.innerHTML = ids.map(id => `<option selected value="${escapeHtml(id)}">Selected Item #${escapeHtml(id)}</option>`).join('');
      const hint = items.parentElement.querySelector('small');
      hint.textContent = 'Select multiple items with Ctrl / Cmd. Search keeps selected items. Clear includes all items.';
    }
    syncScheduleDateVisibility();
    syncCustomDateVisibility();
    syncExpiryDateVisibility();
    syncDemandScopeVisibility();
    syncParameterSelection();
    openModal(configModal);
    configFields.querySelectorAll('[data-option-kind]').forEach(select => loadFilterOptions(select.dataset.configField));
  };
  const readConfig = () => {
    const spec = deepCopy(findSpec(configuringInstance)), def = definitionForSpec(spec);
    if (!spec || !def) throw new Error('Widget is no longer available.');
    const get = name => configFields.querySelector(`[data-config-field="${name}"]`)?.value ?? '';
    if ((def.chart_types || []).length) spec.chart_type = get('chart_type') || null;
    if ((def.date_ranges || []).length) spec.date_range_key = get('date_range_key') || null;
    if (def.default_top_n) spec.top_n = Number(get('top_n') || def.default_top_n);
    for (const field of ['warehouse_id','supplier_id','item_type_id','item_id','sales_rep_user_id']) {
      const filterKey = field === 'sales_rep_user_id' ? 'sales_rep' : field.replace('_id','');
      if ((def.filters || []).includes(filterKey)) {
        const value = get(field); spec[field] = value ? String(value) : null;
      }
    }
    spec.config = {...(spec.config || {})};
    if (configFields.querySelector('.smart-parameter-section')) spec.config.selected_metrics = selectedMetricOptions().map(row => row.key);
    if ((def.filters || []).includes('movement_basis')) spec.config.movement_basis = get('movement_basis') || 'QTY_OUT';
    if ((def.filters || []).includes('demand_basis')) {
      spec.config.demand_basis = get('demand_basis') || def.demand_bases?.[0]?.key || '';
      if (spec.config.demand_basis === 'TRANSFER_OUT_QTY') spec.sales_rep_user_id = null;
    }
    if ((def.filters || []).includes('grouping')) spec.config.grouping = get('grouping') || 'AUTO';
    if ((def.filters || []).includes('expiry_range')) {
      spec.config.expiry_range_key = get('expiry_range_key') || 'NEXT_3_MONTHS';
      if (spec.config.expiry_range_key === 'CUSTOM') { spec.config.expiry_from = get('expiry_from'); spec.config.expiry_to = get('expiry_to'); }
      else { delete spec.config.expiry_from; delete spec.config.expiry_to; }
    }
    if ((def.filters || []).includes('schedule_range')) {
      spec.config.schedule_range_key = get('schedule_range_key') || 'ALL';
      spec.config.item_ids = [...configFields.querySelector('[data-config-field="item_id"]').selectedOptions].map(o=>o.value).filter(Boolean);
      spec.item_id = null;
      if (spec.config.schedule_range_key === 'CUSTOM') {
        spec.config.schedule_from = get('schedule_from'); spec.config.schedule_to = get('schedule_to');
      } else { delete spec.config.schedule_from; delete spec.config.schedule_to; }
    }
    if ((def.filters || []).includes('stock_basis')) spec.config.stock_basis = get('stock_basis') || 'AVAILABLE';
    if ((def.filters || []).includes('sfda_status')) spec.config.sfda_status = get('sfda_status') || '';
    if ((def.filters || []).includes('flag_status')) spec.config.flag_status = get('flag_status') || '';
    if (spec.date_range_key === 'CUSTOM') {
      spec.config.from_date = get('from_date'); spec.config.to_date = get('to_date');
    } else {
      delete spec.config.from_date; delete spec.config.to_date;
    }
    const original = findSpec(configuringInstance);
    if (['movement_basis', 'demand_basis'].some(key => spec.config[key] !== original?.config?.[key] && (def.filters || []).includes(key))) {
      // The basis changes the canonical legacy series; derive fresh keys on Apply.
      delete spec.config.selected_metrics;
    }
    if (Array.isArray(spec.config.selected_metrics)) {
      const incompatibility = metricCompatibility(selectedMetricOptions(), spec.chart_type);
      if (incompatibility) throw new Error(incompatibility);
    }
    return spec;
  };
  const applyWidgetConfiguration = async () => {
    if (!configuringInstance) return;
    let draft;
    try { draft = readConfig(); } catch (error) { configError.hidden = false; configError.textContent = error.message; return; }
    applyConfig.disabled = true; applyConfig.textContent = 'Saving…';
    configError.hidden = true;
    const oldInstance = configuringInstance;
    cancelWidgetLoad(oldInstance);
    try {
      const data = await api(cfg.configureUrl, {method: 'POST', body: JSON.stringify(draft)});
      const index = specs.findIndex(row => row.instance_key === oldInstance);
      const saved = deepCopy(data.widget?.spec || draft);
      if (editMode) {
        for (const key of ['position', 'width_span', 'height_span', 'size_key']) saved[key] = draft[key];
      }
      // Defaults gain database IDs on their first Apply. Only identities change on other cards.
      for (const [oldKey, newKey] of Object.entries(data.identity_map || {})) {
        if (oldKey === oldInstance) continue;
        const node = widgetNode(oldKey);
        const spec = findSpec(oldKey);
        cancelWidgetLoad(oldKey);
        if (node) rekeyWidget(node, oldKey, newKey);
        const original = initialSpecs.find(row => row.instance_key === oldKey);
        if (original) { original.instance_key = newKey; original.id = /^db-\d+$/.test(newKey) ? newKey.slice(3) : original.id; }
        if (savedMarkup.has(oldKey)) {
          const copy = document.createElement('div'); copy.innerHTML = savedMarkup.get(oldKey);
          if (copy.firstElementChild) { rekeyWidget(copy.firstElementChild, oldKey, newKey); savedMarkup.set(newKey, copy.firstElementChild.outerHTML); }
          savedMarkup.delete(oldKey);
        }
        if (spec) { spec.instance_key = newKey; spec.id = /^db-\d+$/.test(newKey) ? newKey.slice(3) : spec.id; }
      }
      if (index >= 0) specs[index] = saved;
      if (!replaceWidgetHtml(oldInstance, data.html, false)) throw new Error('The widget has changed. Check the saved configuration.');
      const originalIndex = initialSpecs.findIndex(row => row.instance_key === oldInstance);
      if (originalIndex >= 0) initialSpecs[originalIndex] = deepCopy(data.widget?.spec || saved);
      if (widgetNode(saved.instance_key)) savedMarkup.set(saved.instance_key, widgetNode(saved.instance_key).outerHTML);
      if (oldInstance !== saved.instance_key) savedMarkup.delete(oldInstance);
      queueDeferredWidgets();
      configuringInstance = saved.instance_key;
      closeModal(configModal);
      showMessage(`${definitionForSpec(saved)?.title || 'Analytics'} configuration saved.`, 'success');
    } catch (error) {
      configError.hidden = false; configError.textContent = error.message || 'Unable to save widget configuration.';
      syncParameterSelection();
      // Some canonical query restrictions can only be evaluated by the server.
      const bar = configFields.querySelector('[data-parameter-use-bar]');
      if (bar && /bar/i.test(configError.textContent)) {
        bar.hidden = false;
        bar.closest('[data-parameter-guidance]').hidden = false;
      }
    } finally {
      applyConfig.disabled = false; applyConfig.textContent = 'Apply';
    }
  };
  function rekeyWidget(node, oldKey, newKey) {
    node.dataset.widgetInstance = newKey;
    node.id = 'home_widget_' + newKey;
    const prefix = 'home_widget_' + oldKey + '_';
    node.querySelectorAll('[id]').forEach(control => {
      if (control.id.startsWith(prefix)) control.id = node.id + '_' + control.id.slice(prefix.length);
    });
  }

  const searchItems = async () => {
    const input = configFields.querySelector('[data-item-search]');
    const select = configFields.querySelector('[data-config-field="item_id"]');
    const spec = findSpec(configuringInstance);
    if (!input || !select || !spec) return;
    itemRequest?.abort();
    const controller = new AbortController(); itemRequest = controller;
    const instance = configuringInstance;
    const q = input.value.trim();
    const button = configFields.querySelector('[data-item-search-button]');
    if (button) { button.disabled = true; button.textContent = 'Searching…'; }
    try {
      const data = await api(`${cfg.itemLookupUrl}?q=${encodeURIComponent(q)}&page=1&widget_key=${encodeURIComponent(spec.widget_key)}`, {signal: controller.signal});
      if (itemRequest !== controller || configuringInstance !== instance || !select.isConnected) return;
      if (select.multiple) {
        const kept = [...select.selectedOptions].map(o=>({id:o.value,label:o.textContent})).filter(o=>o.id);
        const keys = new Set(kept.map(o=>String(o.id)));
        const rows = [...kept, ...(data.results||[]).filter(o=>!keys.has(String(o.id)))];
        select.innerHTML = rows.map(row=>`<option value="${escapeHtml(String(row.id))}" ${keys.has(String(row.id))?'selected':''}>${escapeHtml(row.label)}</option>`).join('');
      } else {
        const current = spec.item_id;
        select.innerHTML = `<option value="">All Items</option>` + (data.results || []).map(row => `<option value="${row.id}" ${String(current || '') === String(row.id) ? 'selected' : ''}>${escapeHtml(row.label)}</option>`).join('');
      }
    } catch (error) {
      if (error.name !== 'AbortError' && itemRequest === controller) { configError.hidden = false; configError.textContent = error.message; }
    } finally {
      if (itemRequest === controller) { itemRequest = null; if (button) { button.disabled = false; button.textContent = 'Search'; } }
    }
  };

  const renderCatalog = (query = '') => {
    const q = String(query || '').trim().toLowerCase();
    const groups = new Map();
    for (const row of cfg.catalog || []) {
      if (!row.allow_multiple && findInstancesByKey(row.key).length) continue;
      if (q && !`${row.title} ${row.category} ${row.widget_type}`.toLowerCase().includes(q)) continue;
      if (!groups.has(row.category)) groups.set(row.category, []);
      groups.get(row.category).push(row);
    }
    catalogGroups.innerHTML = [...groups.entries()].map(([category, rows]) => `<section class="smart-catalog-group"><header><strong>${escapeHtml(category)}</strong><span>${rows.length}</span></header><div class="smart-catalog-list">${rows.map(row => `<button type="button" class="smart-catalog-item" data-add-widget="${escapeHtml(row.key)}"><span class="smart-catalog-item-icon">+</span><span><strong>${escapeHtml(row.title)}</strong><small>${escapeHtml(row.widget_type.replaceAll('_',' '))}${row.default_date_range ? ` · ${escapeHtml(row.default_date_range.replaceAll('_',' '))}` : ''}${row.allow_multiple ? ' · multiple allowed' : ''}</small></span></button>`).join('')}</div></section>`).join('') || '<div class="smart-empty-state compact"><strong>No widgets found</strong><small>No additional authorized widgets match this search.</small></div>';
  };

  const saveLayout = async () => {
    normalizePositions();
    saveButton.disabled = true; saveButton.textContent = 'Saving…';
    try {
      const data = await api(cfg.saveUrl, {method: 'POST', body: JSON.stringify({widgets: specs})});
      if (Array.isArray(data.widgets)) {
        data.widgets.forEach((saved, index) => {
          const previous = specs[index];
          const node = previous && widgetNode(previous.instance_key);
          if (previous) cancelWidgetLoad(previous.instance_key);
          if (node) { rekeyWidget(node, previous.instance_key, saved.instance_key); savedMarkup.set(saved.instance_key, node.outerHTML); }
        });
        specs = deepCopy(data.widgets);
        initialSpecs.splice(0, initialSpecs.length, ...deepCopy(specs));
        syncGridOrder(); queueDeferredWidgets();
      }
      setEditMode(false);
      showMessage(data.message || 'Analytics saved.', 'success');
    } catch (error) {
      showMessage(error.message || 'Unable to save Analytics.', 'error');
    } finally {
      saveButton.disabled = false; saveButton.textContent = 'Save Layout';
    }
  };
  const resetLayout = async () => {
    if (!window.erpConfirm) return showMessage('Custom confirmation service is unavailable; Analytics was not reset.', 'error');
    const approved = await window.erpConfirm({title:'Reset Analytics to Default?', message:'Your personal widget layout and saved analytics filters will be cleared. ERP business data is not affected.', detail:'Your account will use the default layout for your permissions.', confirmText:'Reset Analytics', cancelText:'Keep Current Layout'});
    if (!approved) return;
    resetButton.disabled = true;
    try {
      const data = await api(cfg.resetUrl, {method:'POST', body:'{}'});
      showMessage(data.message || 'Analytics reset.', 'success');
      if (!Array.isArray(data.widgets) || typeof data.html !== 'string') throw Error('The default Analytics layout could not be displayed.');
      const fragment = document.createElement('div'); fragment.innerHTML = data.html;
      const markup = new Map([...fragment.querySelectorAll('.smart-widget')].map(node => [node.dataset.widgetInstance, node.outerHTML]));
      if (data.widgets.some(spec => !markup.has(spec.instance_key))) throw Error('The default Analytics layout is incomplete.');
      for (const instance of widgetRequests.keys()) cancelWidgetLoad(instance);
      deferredQueue.splice(0);
      initialSpecs.splice(0, initialSpecs.length, ...deepCopy(data.widgets));
      savedMarkup.clear();
      for (const spec of data.widgets) savedMarkup.set(spec.instance_key, markup.get(spec.instance_key));
      restoreLayout();
      const clean = new URL(location.href); clean.searchParams.delete('reset'); clean.searchParams.delete('edit');
      history.replaceState(history.state, '', clean.pathname + clean.search + clean.hash);
    } catch (error) {
      showMessage(error.message || 'Unable to reset Analytics.', 'error');
    } finally { resetButton.disabled = false; }
  };

  const downloadWidgetExcel = async (instance, button) => {
    const spec = findSpec(instance); if (!spec) return;
    const original = button.textContent; button.disabled = true; button.textContent = 'Preparing…';
    try {
      const headers = {'Content-Type':'application/json',
        'X-APEX-Home-Scope':root.dataset.analyticsWorkspace + '/' + document.body.dataset.sidebarUser};
      if (csrf) headers['X-CSRFToken'] = csrf;
      const response = await fetch(cfg.excelUrl, {method:'POST', signal:pageReads.signal, credentials:'same-origin', cache:'no-store', headers, body:JSON.stringify({...deepCopy(spec), position:1})});
      if (response.redirected || response.headers.get('Content-Type')?.includes('text/html')) {
        throw new Error('Sign in again before downloading this report.');
      }
      if (!response.ok) { const err = await response.json().catch(() => ({})); throw new Error(err.error || `Excel export failed (HTTP ${response.status}).`); }
      const blob = await response.blob(); const disposition = response.headers.get('Content-Disposition') || '';
      const match = disposition.match(/filename\*?=(?:UTF-8''|\")?([^\";]+)/i); const filename = match ? decodeURIComponent(match[1].replace(/\"/g,'')) : 'APEX_Analytics.xlsx';
      const url = URL.createObjectURL(blob); const a = document.createElement('a'); a.href=url; a.download=filename; document.body.appendChild(a); a.click(); a.remove(); URL.revokeObjectURL(url);
    } catch (error) { if (error.name !== 'AbortError') showMessage(error.message || 'Unable to generate Excel.', 'error'); }
    finally { button.disabled = false; button.textContent = original; }
  };
  const renderDetail = detail => {
    if (!detailBody) return;
    const sections = Array.isArray(detail?.columns) && Array.isArray(detail?.rows)
      ? [[detail.title || 'Selected Analytics', detail.rows, detail.columns]]
      : Object.entries(detail?.sheets || {}).map(([name, rows]) => [name, rows, null]);
    detailBody.innerHTML = sections.map(([name, rows, columns]) => {
      const data = Array.isArray(rows) ? rows : [];
      if (!data.length) return `<section><h3>${escapeHtml(name)}</h3><p class="smart-empty-copy">No authorized records.</p></section>`;
      const headers = columns || Object.keys(data[0]);
      const cells = row => columns ? headers.map((_, index) => row[index]) : headers.map(key => row[key]);
      return `<section class="smart-detail-section"><h3>${escapeHtml(name)}</h3><div class="smart-detail-table-wrap"><table class="smart-detail-table"><thead><tr>${headers.map(h=>`<th>${escapeHtml(String(h).replaceAll('_',' '))}</th>`).join('')}</tr></thead><tbody>${data.map(row=>`<tr>${cells(row).map(value=>`<td>${escapeHtml(value ?? '')}</td>`).join('')}</tr>`).join('')}</tbody></table></div></section>`;
    }).join('');
  };
  const openWidgetDetails = async (instance, button) => {
    const spec = findSpec(instance); if (!spec) return;
    detailRequest?.abort(); const controller = new AbortController(); detailRequest = controller;
    detailTitle.textContent = definitionForSpec(spec)?.title || 'Analytics Details'; detailSubtitle.textContent = 'Authorized contributing records only.'; detailError.hidden=true; detailBody.innerHTML=window.ApexModuleLoading?.localCard('Analytics',true).outerHTML || '<div class="smart-empty-state compact"><strong>Loading details…</strong></div>'; openModal(detailModal);
    button.disabled=true;
    try { const data=await api(cfg.detailUrl,{method:'POST',signal:controller.signal,body:JSON.stringify({...deepCopy(spec),position:1})}); if (detailRequest !== controller || !detailModal.classList.contains('open')) return; renderDetail(data.detail); if (data.detail?.subtitle) detailSubtitle.textContent=data.detail.subtitle; if (data.detail?.truncated) detailSubtitle.textContent='Browser drill-down is capped for readability. Excel uses the reporting service.'; }
    catch(error){ if (error.name !== 'AbortError' && detailRequest === controller) { detailError.hidden=false; detailError.textContent=error.message || 'Unable to load analytics detail.'; detailBody.innerHTML=''; } }
    finally { button.disabled=false; }
  };

  grid.addEventListener('click', async event => {
    const button = event.target.closest('button');
    if (!button) return;
    const node = button.closest('.smart-widget');
    const instance = node?.dataset.widgetInstance;
    if (button.matches('[data-widget-move-left]')) moveWidget(instance, -1);
    else if (button.matches('[data-widget-move-right]')) moveWidget(instance, 1);
    else if (button.matches('[data-widget-configure]')) openConfig(instance);
    else if (button.matches('[data-widget-remove]')) removeWidget(instance);
    else if (button.matches('[data-widget-excel]')) downloadWidgetExcel(instance, button);
    else if (button.matches('[data-widget-details]')) openWidgetDetails(instance, button);
    else if (button.matches('[data-widget-refresh]')) {
      enqueue(node, true); drainWidgets();
    }
  });

  customize?.addEventListener('click', () => setEditMode(true));
  cancelButton?.addEventListener('click', restoreLayout);
  saveButton?.addEventListener('click', saveLayout);
  resetButton?.addEventListener('click', resetLayout);
  addButton?.addEventListener('click', async () => {
    openModal(catalogModal);
    catalogGroups.innerHTML = window.ApexModuleLoading?.localCard('Widgets',true).outerHTML || '<div class="smart-empty-state compact" role="status"><strong>Loading available widgets…</strong></div>';
    try {
      await refreshCatalog();
      renderCatalog(catalogSearch?.value || '');
      catalogSearch?.focus();
    } catch (error) {
      catalogGroups.innerHTML = `<div class="smart-empty-state compact" role="alert"><strong>Unable to load available widgets</strong><small>${escapeHtml(error.message)}</small></div>`;
    }
  });
  addSlot?.addEventListener('click', () => addButton?.click());
  catalogSearch?.addEventListener('input', () => renderCatalog(catalogSearch.value));
  catalogGroups?.addEventListener('click', event => { const button = event.target.closest('[data-add-widget]'); if (button) addWidget(button.dataset.addWidget); });
  catalogModal?.querySelectorAll('[data-widget-catalog-close]').forEach(el => el.addEventListener('click', () => closeModal(catalogModal)));
  configModal?.querySelectorAll('[data-widget-config-close]').forEach(el => el.addEventListener('click', () => closeModal(configModal)));
  detailModal?.querySelectorAll('[data-widget-detail-close]').forEach(el => el.addEventListener('click', () => closeModal(detailModal)));
  applyConfig?.addEventListener('click', applyWidgetConfiguration);
  configFields?.addEventListener('change', event => {
    if (event.target.matches('[data-config-field="date_range_key"]')) syncCustomDateVisibility();
    if (event.target.matches('[data-config-field="schedule_range_key"]')) syncScheduleDateVisibility();
    if (event.target.matches('[data-config-field="expiry_range_key"]')) syncExpiryDateVisibility();
    if (event.target.matches('[data-config-field="demand_basis"]')) syncDemandScopeVisibility();
    if (event.target.matches('[data-parameter-key], [data-config-field="chart_type"]')) syncParameterSelection();
  });
  configFields?.addEventListener('click', event => {
    if (event.target.closest('[data-parameter-all]')) selectAllCompatible();
    if (event.target.closest('[data-parameter-clear]')) {
      configFields.querySelectorAll('[data-parameter-key]').forEach(input => { input.checked = false; });
      syncParameterSelection();
    }
    if (event.target.closest('[data-parameter-use-bar]')) {
      const chart = configFields.querySelector('[data-config-field="chart_type"]');
      if (chart && [...chart.options].some(option => option.value === 'BAR')) chart.value = 'BAR';
      configError.hidden = true;
      syncParameterSelection();
    }
    const optionButton = event.target.closest('[data-option-search-button]');
    if (optionButton) loadFilterOptions(optionButton.dataset.optionSearchButton);
    if (event.target.closest('[data-item-search-button]')) searchItems();
    if (event.target.closest('[data-item-clear]')) {
      const select = configFields.querySelector('[data-config-field="item_id"]');
      const input = configFields.querySelector('[data-item-search]');
      if (select) select.innerHTML = select.multiple ? '' : '<option value="">All Items</option>';
      if (input) input.value = '';
    }
  });
  configFields?.addEventListener('keydown', event => { if (event.key !== 'Enter') return; if (event.target.matches('[data-item-search]')) { event.preventDefault(); searchItems(); } else if (event.target.matches('[data-option-search]')) { event.preventDefault(); loadFilterOptions(event.target.dataset.optionSearch); } });
  document.addEventListener('keydown', event => { if (event.key === 'Escape') { if (detailModal?.classList.contains('open')) closeModal(detailModal); else if (configModal?.classList.contains('open')) closeModal(configModal); else if (catalogModal?.classList.contains('open')) closeModal(catalogModal); } });

  document.addEventListener('apex:home-widget-refresh', event => {
    const key = event.detail?.key;
    if (typeof key !== 'string') return;
    for (const spec of specs) if (spec.widget_key === key) enqueue(widgetNode(spec.instance_key), true);
    drainWidgets();
  });
  document.addEventListener('visibilitychange', () => { if (!document.hidden) queueDeferredWidgets(); });
  window.addEventListener('pageshow', event => { if (event.persisted) resumeReads(); });
  window.addEventListener('apex:workspace-transition-start', stopReads);
  window.addEventListener('apex:workspace-transition-return', resumeReads);
  window.addEventListener('pagehide', stopReads);
  renderCatalog('');
  syncGridOrder();
  // Download independently of navigation. The edit/reset controls use
  // the shared dialog service registered by the deferred shell scripts.
  const startDashboard = () => {
    requestAnimationFrame(() => requestAnimationFrame(queueDeferredWidgets));
    if (root.dataset.startEdit === '1') setEditMode(true);
    if (root.dataset.startReset === '1') {
      root.dataset.startReset = '0';
      const clean = new URL(location.href); clean.searchParams.delete('reset');
      history.replaceState(history.state, '', clean.pathname + clean.search + clean.hash);
      setEditMode(true); window.setTimeout(resetLayout, 50);
    }
  };
  if (document.readyState === 'loading' || (root.dataset.startReset === '1' && !window.erpConfirm && document.readyState !== 'complete')) {
    document.addEventListener('DOMContentLoaded', startDashboard, {once: true});
  } else startDashboard();
})();

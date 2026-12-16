/* Personal, database-backed submodule shortcuts. The main ERP frame owns geometry. */
(() => {
  'use strict';
  const byId = id => document.getElementById(id);
  const dock = byId('apexQuickModulesDock');
  if (!dock || dock.dataset.initialized === 'true') return;
  const toggle = byId('apexQuickModulesToggle');
  const panel = byId('apexQuickModulesPanel');
  const list = byId('apexQuickModulesList');
  const gear = byId('apexQuickModulesSettings');
  const search = byId('apexQuickModulesSearch');
  const save = byId('apexQuickModulesSave');
  const cancel = byId('apexQuickModulesCancel');
  const status = byId('apexQuickModulesStatus');
  const notice = byId('apexQuickModulesNotice');
  const retry = byId('apexQuickModulesRetry');
  const workspace = dock.dataset.workspace;
  const localUserId = dock.dataset.userId || '';
  const cache = window.ApexQuickModulesCache;
  const geometry = window.ApexQuickModulesGeometry?.attach(dock);
  const positionOutboxKey = localUserId ? `apex.quick-modules.position-pending.v2.${encodeURIComponent(window.ApexQuickModulesCache?.metadata?.cache_scope||'')}.${encodeURIComponent(workspace)}.${encodeURIComponent(localUserId)}` : '';
  const clamp = (value, min, max) => Math.max(min, Math.min(max, value));
  const keyId = (kind, key) => `apexQuickModules${kind}-${encodeURIComponent(String(key))}`;
  const fallbackIcon = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round"><path d="M5 3h10l4 4v14H5zM14 3v5h5M8 12h8M8 16h8"/></svg>';
  const svgTags = new Set(['svg', 'g', 'path', 'rect', 'circle', 'line', 'polyline', 'polygon', 'ellipse']);
  const svgAttributes = new Set(['viewBox', 'd', 'x', 'y', 'x1', 'x2', 'y1', 'y2', 'width', 'height', 'rx', 'ry', 'cx', 'cy', 'r', 'points', 'transform', 'fill', 'stroke', 'stroke-width', 'stroke-linecap', 'stroke-linejoin', 'fill-rule', 'clip-rule']);
  let catalog = [], groups = [], destinations = new Map(), keys = [], urls = {};
  let position = {side: 'right', vertical_position: .5}, savedPosition = {...position};
  let shortcutsVersion = 0, positionVersion = 0, draftVersion = 0;
  let opened = false, editing = false, saving = false, draft = [], query = '';
  let renderedOpened = false;
  let drag = null, ignoreClick = false, pendingPosition = null, positionSaving = false;
  let activePositionSubmission = null;
  let retryAction = null, noticeKind = '', layoutQueued = false, loading = false;
  let catalogFresh = true, refreshAfterSave = false, loadError = '';
  let ownerBlocked = false;
  let lifecycle = 0, positionReviewId = '';
  let hasSavedState = false, preferenceId = null, checkFlight = null, checkedAt = 0, checkedCatalogRevision = '';
  let shortcutRenderSignature = '';
  let collapsedGroups = new Set();

  function sameOriginUrl(raw) {
    try {
      const target = new URL(String(raw || ''), window.location.href);
      if (!raw || target.origin !== window.location.origin || !/^https?:$/.test(target.protocol)) return '';
      return String(raw);
    } catch (_) { return ''; }
  }

  function hasCurrentOwner(state) {
    return state?.workspace === workspace && state.user_id === localUserId && Boolean(localUserId);
  }

  function blockChangedOwner() {
    ownerBlocked = true;
    catalogFresh = false;
    pendingPosition = null;
    editing = false;
    draft = [];
    try { localStorage.removeItem(cache?.key); } catch (_) {}
    clearPositionOutbox();
    loadError = 'Your signed-in account changed. Reload this page before using Quick Modules.';
    showNotice(loadError, () => window.location.reload(), 'owner');
    draw();
    const error = new Error(loadError);
    error.ownerChanged = true;
    return error;
  }

  function validPosition(raw) {
    return {side: raw?.side === 'left' ? 'left' : 'right', vertical_position: clamp(Number.isFinite(Number(raw?.vertical_position)) ? Number(raw.vertical_position) : .5, 0, 1)};
  }

  function samePosition(a, b) {
    return a.side === b.side && Math.abs(a.vertical_position - b.vertical_position) < .000001;
  }

  function isPosition(value) {
    return value && ['left', 'right'].includes(value.side) && typeof value.vertical_position === 'number' && Number.isFinite(value.vertical_position) && value.vertical_position >= 0 && value.vertical_position <= 1;
  }

  function clearPositionOutbox(expectedId) {
    try {
      if (!positionOutboxKey) return;
      if (expectedId && JSON.parse(sessionStorage.getItem(positionOutboxKey) || 'null')?.intent_id !== expectedId) return;
      sessionStorage.removeItem(positionOutboxKey);
    } catch (_) { /* Database persistence remains available. */ }
  }

  function readPositionOutbox() {
    try {
      if (!positionOutboxKey) return null;
      const entry = JSON.parse(sessionStorage.getItem(positionOutboxKey) || 'null');
      if (!entry) return null;
      if (entry.schema !== 1 || entry.workspace !== workspace || entry.user_id !== localUserId || typeof entry.intent_id !== 'string' || !entry.intent_id || entry.intent_id.length > 128 || !isPosition(entry.target) || !isPosition(entry.base_position) || !Number.isSafeInteger(entry.base_version) || entry.base_version < 0 || !Number.isFinite(entry.requested_at) || (entry.predecessor && (entry.predecessor.version !== entry.base_version || !isPosition(entry.predecessor.position)))) {
        clearPositionOutbox();
        return null;
      }
      return entry;
    } catch (_) { return null; }
  }

  function writePositionOutbox(entry) {
    try {
      if (positionOutboxKey) sessionStorage.setItem(positionOutboxKey, JSON.stringify({...entry, schema: 1, workspace, user_id: localUserId}));
    } catch (_) { /* Submitted requests still use keepalive when storage is blocked. */ }
  }

  function rememberPosition(target) {
    const active = activePositionSubmission;
    writePositionOutbox({
      intent_id: window.crypto?.randomUUID?.() || `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`,
      target: {...target}, requested_at: Date.now(), requires_review: false,
      base_version: active ? active.version : positionVersion,
      base_position: {...(active ? active.base_position : savedPosition)},
      predecessor: active ? {version: active.version, position: {...active.position}} : null
    });
  }

  function matchesPredecessor(entry, version, currentPosition) {
    return Boolean(entry?.predecessor) && version === entry.predecessor.version + 1 && samePosition(currentPosition, entry.predecessor.position);
  }

  function reviewPendingPosition(entry) {
    if (!entry) return;
    writePositionOutbox({...entry, requires_review: true});
    positionReviewId = entry.intent_id || '';
    const target = {...entry.target};
    const location = `${target.side} edge, ${Math.round(target.vertical_position * 100)}% down`;
    showNotice(`Your pending move (${location}) needs review because a newer tab position was saved or the move was interrupted. Choose Try again to save that move.`, () => {
      position = {...target};
      place();
      queuePositionSave();
    }, 'position-review');
  }

  function resumePendingPosition() {
    if (ownerBlocked) return;
    const entry = readPositionOutbox();
    if (!entry) return;
    if (samePosition(savedPosition, entry.target)) { clearPositionOutbox(entry.intent_id); clearNotice('position'); return; }
    const fresh = Date.now() - entry.requested_at < 10 * 60 * 1000 && entry.requested_at <= Date.now() + 60000;
    const unchangedBase = positionVersion === entry.base_version && samePosition(savedPosition, entry.base_position);
    if (entry.requires_review || !fresh || (!unchangedBase && !matchesPredecessor(entry, positionVersion, savedPosition))) {
      reviewPendingPosition(entry);
      return;
    }
    // Only unchanged server state or our exact, single predecessor commit can
    // authorize replay. A newer arbitrary server version is never substituted.
    position = {...entry.target};
    pendingPosition = {...entry.target};
    place();
    void savePosition();
  }

  async function restorePendingPosition() {
    if (ownerBlocked || !readPositionOutbox()) return;
    const epoch = lifecycle;
    await refresh(true);
    if (epoch === lifecycle && !ownerBlocked && catalogFresh) resumePendingPosition();
  }

  function uniqueKeys(values) {
    return [...new Set(Array.isArray(values) ? values : [])].filter(key => destinations.has(key));
  }

  function applyCatalog(state) {
    if (!hasCurrentOwner(state) || !Array.isArray(state.catalog)) return false;
    const seen = new Set();
    catalog = state.catalog.filter(row => {
      if (!row || typeof row.key !== 'string' || seen.has(row.key) || !sameOriginUrl(row.url)) return false;
      seen.add(row.key);
      return true;
    }).map(row => ({...row, name: String(row.name || row.key), parent_name: String(row.parent_name || ''), parent_key: String(row.parent_key || ''), active: row.active === true}));
    destinations = new Map(catalog.map(row => [row.key, row]));
    const groupMap = new Map();
    // The registry supplies the group order; it never supplies selected defaults.
    for (const group of Array.isArray(state.groups) ? state.groups : []) {
      groupMap.set(String(group.key), {key: String(group.key), name: String(group.name || group.key), destinations: []});
    }
    for (const row of catalog) {
      if (!groupMap.has(row.parent_key)) groupMap.set(row.parent_key, {key: row.parent_key, name: row.parent_name, destinations: []});
      if (!row.alias_for) groupMap.get(row.parent_key).destinations.push(row);
    }
    groups = [...groupMap.values()].filter(group => group.destinations.length);
    for (const name of ['state', 'shortcuts', 'position']) {
      const url = sameOriginUrl(state.urls?.[name]);
      if (url) urls[name] = url;
    }
    keys = uniqueKeys(keys);
    draft = uniqueKeys(draft);
    return true;
  }

  function applyShortcuts(state) {
    if (!applyCatalog(state)) return false;
    cache?.adopt(state);
    preferenceId = state.preference_id || preferenceId;
    const version = Number(state.shortcuts_version) || 0;
    if (version >= shortcutsVersion) {
      shortcutsVersion = version;
      keys = uniqueKeys(state.keys);
    }
    hasSavedState = true;
    return true;
  }

  function cacheSavedState(checked = true) {
    if (!hasSavedState || ownerBlocked) return;
    cache?.write({...cache.metadata, preference_id: preferenceId, keys,
      position: savedPosition, shortcuts_version: shortcutsVersion,
      position_version: positionVersion}, checked);
    if (checked) { checkedAt = Date.now(); checkedCatalogRevision = cache?.metadata?.catalog_revision || ''; }
  }

  function adoptPosition(state, restorePosition = false) {
    const remoteVersion = Number(state.position_version) || 0;
    if (!positionSaving && !pendingPosition && !drag && remoteVersion >= positionVersion) {
      positionVersion = remoteVersion;
      savedPosition = validPosition(state.position);
      if (restorePosition) position = {...savedPosition};
    }
  }

  function announce(message) { status.textContent = message; }

  function showNotice(message, action, kind = '') {
    noticeKind = kind;
    byId('apexQuickModulesNoticeText').textContent = message;
    retryAction = action || null;
    retry.textContent = kind === 'owner' ? 'Reload' : 'Try again';
    retry.hidden = !retryAction;
    retry.disabled = false;
    notice.hidden = false;
    scheduleLayout();
  }

  function clearNotice(kind) {
    if (kind && noticeKind !== kind) return;
    notice.hidden = true;
    retryAction = null;
    noticeKind = '';
    positionReviewId = '';
  }

  function create(tag, className, text) {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (text !== undefined) element.textContent = text;
    return element;
  }

  function icon(markup) {
    // Icon markup originates in the first-party icon registry. Copy only SVG
    // geometry so response data can never introduce links or event handlers.
    const source = new DOMParser().parseFromString(markup || fallbackIcon, 'image/svg+xml').documentElement;
    function copy(node) {
      if (!svgTags.has(node.localName)) return null;
      const result = document.createElementNS('http://www.w3.org/2000/svg', node.localName);
      for (const attr of node.attributes) {
        if (!svgAttributes.has(attr.name) || /url\s*\(/i.test(attr.value)) continue;
        if (['fill', 'stroke'].includes(attr.name) && !/^(?:none|currentColor|#[0-9a-f]{3,8})$/i.test(attr.value)) continue;
        result.setAttribute(attr.name, attr.value);
      }
      for (const child of node.children) { const next = copy(child); if (next) result.append(next); }
      return result;
    }
    const svg = source.localName === 'svg' ? copy(source) : icon(fallbackIcon);
    svg.setAttribute('aria-hidden', 'true');
    svg.setAttribute('focusable', 'false');
    return svg;
  }

  function rowLabel(row) {
    const label = create('span', 'aqm-labels');
    label.append(create('strong', '', row.name));
    if (!row.single) label.append(create('small', '', row.parent_name));
    return label;
  }

  function renderShortcuts() {
    const signature = JSON.stringify([catalogFresh, loading, loadError, ownerBlocked,
      keys, cache?.metadata?.catalog_revision || '', catalog.filter(row => row.active).map(row => row.key)]);
    if (signature === shortcutRenderSignature && byId('apexQuickModulesLinks')) return;
    shortcutRenderSignature = signature;
    const nav = create('nav', 'aqm-links');
    nav.id = 'apexQuickModulesLinks';
    nav.setAttribute('aria-label', 'My Shortcuts');
    if (!catalogFresh) {
      nav.append(create('p', 'aqm-empty', loading ? 'Loading your shortcuts…' : (loadError || 'Your shortcuts could not be refreshed. Please try again.')));
      if (!loading) {
        const reload = create('button', 'aqm-reload', ownerBlocked ? 'Reload' : 'Try again');
        reload.id = 'apexQuickModulesReload';
        reload.type = 'button';
        reload.addEventListener('click', () => { if (ownerBlocked) window.location.reload(); else void refresh(); });
        nav.append(reload);
      }
      list.replaceChildren(nav);
      return;
    }
    for (const key of keys) {
      const row = destinations.get(key);
      const link = create('a', `aqm-shortcut${row.active ? ' current' : ''}`);
      link.id = keyId('Link', key);
      link.href = row.url;
      link.dataset.quickModuleKey = key;
      if (row.active) link.setAttribute('aria-current', 'page');
      const symbol = create('span', 'aqm-symbol');
      symbol.append(icon(row.icon_svg));
      const end = create('span', 'aqm-end-icon');
      end.append(icon(`<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round"><path d="${row.active ? 'm5 12 4 4L19 6' : 'm9 6 6 6-6 6'}"/></svg>`));
      link.append(symbol, rowLabel(row), end);
      nav.append(link);
    }
    if (!keys.length) nav.append(create('p', 'aqm-empty', loading ? 'Loading your shortcuts…' : 'No shortcuts added. Use Settings to add your frequently used submodules.'));
    list.replaceChildren(nav);
  }

  function orderButton(action, row, label, text, disabled) {
    const button = create('button', 'aqm-small-button', text);
    button.id = keyId(action, row.key);
    button.type = 'button';
    button.dataset.orderAction = action;
    button.dataset.key = row.key;
    button.setAttribute('aria-label', `${label} ${row.name}`);
    button.title = `${label} ${row.name}`;
    button.disabled = saving || disabled;
    return button;
  }

  function renderSettings() {
    const focusedId = document.activeElement?.id;
    const scrollTop = list.scrollTop;
    const fragment = document.createDocumentFragment();
    const orderHeading = create('h3', 'aqm-section-heading', 'Shortcut order');
    orderHeading.id = 'apexQuickModulesOrderHeading';
    const order = create('ol', 'aqm-order-list');
    order.id = 'apexQuickModulesOrder';
    order.setAttribute('aria-labelledby', orderHeading.id);
    draft.forEach((key, index) => {
      const row = destinations.get(key);
      const item = create('li', 'aqm-edit-row');
      item.id = keyId('OrderRow', key);
      item.dataset.key = key;
      item.append(rowLabel(row), orderButton('Up', row, 'Move up:', '↑', index === 0), orderButton('Down', row, 'Move down:', '↓', index === draft.length - 1), orderButton('Remove', row, 'Remove', '×', false));
      order.append(item);
    });
    fragment.append(orderHeading, order);
    if (!draft.length) fragment.append(create('p', 'aqm-empty', 'Select submodules below to add shortcuts.'));
    const catalogHeading = create('h3', 'aqm-section-heading', 'Available submodules');
    catalogHeading.id = 'apexQuickModulesCatalogHeading';
    const catalogList = create('div', 'aqm-catalog');
    catalogList.id = 'apexQuickModulesCatalog';
    catalogList.setAttribute('aria-labelledby', catalogHeading.id);
    const term = query.trim().toLocaleLowerCase();
    for (const group of groups) {
      const members = group.destinations.filter(row => `${group.name} ${row.name} ${row.page_name || ''}`.toLocaleLowerCase().includes(term));
      if (!members.length) continue;
      const direct = group.destinations[0]?.single;
      const details = create(direct ? 'div' : 'details', 'aqm-group');
      details.id = keyId('Group', group.key);
      details.open = Boolean(term) || !collapsedGroups.has(group.key);
      const summary = create('summary', '', group.name);
      summary.id = keyId('GroupToggle', group.key);
      if (!direct) details.append(summary);
      details.addEventListener('toggle', () => {
        if (!editing || query.trim()) return;
        if (details.open) collapsedGroups.delete(group.key); else collapsedGroups.add(group.key);
        scheduleLayout();
      });
      for (const row of members) {
        const label = create('label', 'aqm-edit-row');
        const checkbox = create('input', 'aqm-choice');
        checkbox.id = keyId('Choice', row.key);
        checkbox.type = 'checkbox';
        checkbox.checked = draft.includes(row.key);
        checkbox.disabled = saving;
        checkbox.dataset.choice = row.key;
        label.htmlFor = checkbox.id;
        label.append(checkbox, rowLabel(row));
        details.append(label);
      }
      catalogList.append(details);
    }
    if (!catalogList.children.length) catalogList.append(create('p', 'aqm-empty', term ? 'No matching submodules.' : 'No submodules are available for your current access.'));
    fragment.append(catalogHeading, catalogList);
    list.replaceChildren(fragment);
    list.scrollTop = scrollTop;
    if (focusedId && focusedId !== search.id) {
      const replacement = byId(focusedId);
      if (replacement && !replacement.disabled) replacement.focus({preventScroll: true});
    }
  }

  function draw() {
    if (opened !== renderedOpened) toggle.classList.add('aqm-sliding');
    renderedOpened = opened;
    toggle.setAttribute('aria-expanded', String(opened));
    toggle.setAttribute('aria-label', `${opened ? 'Collapse' : 'Expand'} Quick Modules`);
    panel.hidden = !opened;
    panel.setAttribute('aria-busy', String(saving || loading));
    byId('apexQuickModulesHeading').textContent = editing ? 'Customize Shortcuts' : 'Quick Modules';
    byId('apexQuickModulesSubtitle').textContent = editing ? 'Select and arrange submodules' : 'My Shortcuts';
    gear.hidden = editing;
    gear.disabled = loading || saving || !catalogFresh;
    byId('apexQuickModulesSettingsSearch').hidden = !editing;
    byId('apexQuickModulesSettingsActions').hidden = !editing;
    search.disabled = saving;
    save.disabled = saving || loading;
    cancel.disabled = saving;
    save.textContent = saving ? 'Saving…' : 'Save My Shortcuts';
    list.classList.toggle('editing', editing);
    if (editing) renderSettings(); else renderShortcuts();
    place();
    scheduleLayout();
    if (hasSavedState || loadError) dock.dataset.ready = 'true';
  }

  function dimensions() {
    geometry?.update();
    const style = getComputedStyle(dock), rect = dock.getBoundingClientRect();
    const width = Number.parseFloat(style.width) || dock.clientWidth;
    const height = Number.parseFloat(style.height) || dock.clientHeight;
    const tabWidth = toggle.offsetWidth || 32, tabHeight = toggle.offsetHeight || 56;
    const pad = Math.min(14, Math.max(0, (height - tabHeight) / 2));
    return {width, height, tabWidth, tabHeight, pad, travel: Math.max(0, height - tabHeight - pad * 2),
      scaleY: rect.height / height || 1};
  }

  function place() {
    const {width, height, tabWidth, tabHeight, pad, travel} = dimensions();
    if (!width || !height) return;
    const side = position.side, y = pad + position.vertical_position * travel;
    toggle.classList.toggle('side-left', side === 'left');
    toggle.classList.toggle('side-right', side === 'right');
    toggle.classList.toggle('opened', opened);
    // Mirror the whole mark so the arrow remains on its leading corner.
    const pointsLeft = (side === 'right') !== opened;
    byId('apexQuickModulesDirection').setAttribute('transform', pointsLeft ? 'translate(24 0) scale(-1 1)' : 'translate(0 0)');
    const panelWidth = Math.min(272, Math.max(0, width - tabWidth));
    panel.style.width = `${panelWidth}px`;
    panel.style.maxHeight = `${height}px`;
    panel.style.minHeight = `${Math.min(height, tabHeight + 28)}px`;
    // Only x changes when expanding. This y is independent of panel height,
    // settings, content scrolling, and shortcut count.
    toggle.style.top = `${y}px`;
    toggle.style.right = 'auto';
    if (!opened) {
      toggle.style.left = `${side === 'left' ? 0 : width - tabWidth}px`;
      return;
    }
    const panelHeight = panel.offsetHeight;
    const left = side === 'right' ? width - panelWidth : 0;
    panel.style.top = `${clamp(y + tabHeight / 2 - panelHeight / 2, 0, Math.max(0, height - panelHeight))}px`;
    panel.style.left = `${left}px`;
    toggle.style.left = `${side === 'right' ? left - tabWidth + 1 : left + panelWidth - 1}px`;
  }

  function scheduleLayout() {
    if (layoutQueued) return;
    layoutQueued = true;
    requestAnimationFrame(() => { layoutQueued = false; place(); });
  }

  function close(restoreFocus = false) {
    opened = false;
    editing = false;
    draft = [];
    query = '';
    search.value = '';
    draw();
    if (restoreFocus) toggle.focus({preventScroll: true});
  }

  async function request(url, payload) {
    if (ownerBlocked) throw blockChangedOwner();
    if (!url) throw new Error('Quick Modules is unavailable. Reload the page and try again.');
    const controller = new AbortController();
    const epoch = lifecycle;
    const timeout = setTimeout(() => controller.abort(), 15000);
    try {
      const response = await fetch(url, {
        method: payload ? 'POST' : 'GET', credentials: 'same-origin', cache: 'no-store', erpSkipLoading: true,
        headers: payload ? {'Accept': 'application/json', 'Content-Type': 'application/json', 'X-CSRFToken': document.querySelector('meta[name="csrf-token"]')?.content || '', 'X-APEX-Quick-Modules-User': localUserId} : {'Accept': 'application/json', 'X-APEX-Quick-Modules-User': localUserId},
        ...(payload ? {body: JSON.stringify(payload), keepalive: true} : {}), signal: controller.signal
      });
      let body;
      try { body = await response.json(); } catch (_) {
        if (response.redirected || [401, 403].includes(response.status)) throw blockChangedOwner();
        throw new Error('Your session may have expired. Reload the page and try again.');
      }
      if (epoch !== lifecycle) { const error = new Error('Inactive page request'); error.staleContext = true; throw error; }
      if (ownerBlocked || body.code === 'owner_changed' || (body.state && !hasCurrentOwner(body.state))) throw blockChangedOwner();
      if ([401, 403].includes(response.status) && !body.state) throw blockChangedOwner();
      if (!response.ok || body.ok === false) {
        const error = new Error(body.message || 'Your changes could not be saved. Please try again.');
        error.status = response.status;
        error.state = body.state;
        throw error;
      }
      const state = body.state || body;
      if (!hasCurrentOwner(state)) throw blockChangedOwner();
      if (!Array.isArray(state.catalog) && state.unchanged !== true) throw new Error('Quick Modules returned an unexpected response. Reload the page and try again.');
      return state;
    } finally { clearTimeout(timeout); }
  }

  async function refresh(restorePosition = false) {
    if (ownerBlocked) return;
    if (loading || editing) return;
    if (saving) { refreshAfterSave = true; return; }
    catalogFresh = false;
    loadError = '';
    loading = true;
    const epoch = lifecycle;
    draw();
    try {
      const state = await request(urls.state);
      if (epoch !== lifecycle) return;
      applyShortcuts(state);
      adoptPosition(state, restorePosition);
      cacheSavedState();
      catalogFresh = true;
      clearNotice('load');
    } catch (error) {
      if (epoch !== lifecycle) return;
      if (!error.ownerChanged) {
        loadError = error.message;
        if (!opened) showNotice(error.message, refresh, 'load');
      }
    }
    finally { if (epoch === lifecycle) { loading = false; draw(); } }
  }

  function checkCurrent(force = false, restorePosition = false) {
    if (ownerBlocked) return Promise.resolve();
    if (!hasSavedState) return refresh(restorePosition);
    if (checkFlight) return checkFlight;
    if (!force && catalogFresh && !cache?.read()?.needs_check) return Promise.resolve();
    const epoch = lifecycle;
    const url = new URL(urls.state, location.href);
    url.searchParams.set('check', '1');
    url.searchParams.set('shortcuts_version', String(shortcutsVersion));
    url.searchParams.set('position_version', String(positionVersion));
    url.searchParams.set('catalog_revision', checkedCatalogRevision);
    url.searchParams.set('cache_scope', cache?.metadata?.cache_scope || '');
    // Cached choices stay visible. This user-triggered check reads only scalar
    // versions unless configuration or authorized module metadata changed.
    checkFlight = (async () => {
      try {
        const state = await request(url.href);
        if (epoch !== lifecycle) return;
        if (state.unchanged) cache?.markChecked(state);
        else {
          applyShortcuts(state);
          adoptPosition(state, restorePosition && !opened);
          cacheSavedState();
        }
        checkedAt = Date.now();
        checkedCatalogRevision = state.catalog_revision || checkedCatalogRevision;
        catalogFresh = true;
        loadError = '';
        clearNotice('load');
        draw();
      } catch (error) {
        if (epoch !== lifecycle) return;
        if (!error.ownerChanged) {
          showNotice('Saved shortcuts could not be checked. Your last confirmed settings remain available.', () => { void checkCurrent(true, true); }, 'load');
        }
      } finally { if (epoch === lifecycle) checkFlight = null; }
    })();
    return checkFlight;
  }

  async function saveShortcuts() {
    if (ownerBlocked || !editing || saving || loading) return;
    const submitted = [...draft];
    const epoch = lifecycle;
    saving = true;
    draw();
    try {
      const state = await request(urls.shortcuts, {keys: submitted, version: draftVersion});
      if (epoch !== lifecycle) return;
      applyShortcuts(state);
      adoptPosition(state);
      cacheSavedState();
      editing = false;
      draft = [];
      clearNotice('shortcuts');
      announce('Your shortcuts have been saved.');
    } catch (error) {
      if (epoch !== lifecycle) return;
      if (!error.ownerChanged) {
        if (error.state && applyShortcuts(error.state)) {
          adoptPosition(error.state);
          cacheSavedState();
          if (error.status === 409) draftVersion = shortcutsVersion;
        }
        showNotice(error.status === 409 ? 'Your shortcuts changed in another session. Review your selection and choose Save My Shortcuts again.' : error.message, null, 'shortcuts');
      }
    } finally {
      if (epoch !== lifecycle) return;
      saving = false;
      draw();
      if (opened && !editing) gear.focus({preventScroll: true});
      if (refreshAfterSave) { refreshAfterSave = false; void refresh(); }
    }
  }

  async function savePosition() {
    if (ownerBlocked || positionSaving || !pendingPosition) return;
    positionSaving = true;
    const epoch = lifecycle;
    try {
      while (pendingPosition) {
        const submitted = pendingPosition;
        pendingPosition = null;
        const evidence = readPositionOutbox();
        activePositionSubmission = {version: positionVersion, position: {...submitted}, base_position: {...savedPosition}, intent_id: evidence?.intent_id || ''};
        // Retain predecessor evidence until this request resolves. It covers a
        // previous page's keepalive request that may still be committing.
        if (!evidence || !samePosition(evidence.target, submitted)) rememberPosition(submitted);
        try {
          const state = await request(urls.position, {...submitted, version: positionVersion});
          if (epoch !== lifecycle) return;
          // Position replies own only the position channel. Their catalog and
          // shortcuts may predate an overlapping permission or shortcut save.
          positionVersion = Number(state.position_version) || 0;
          savedPosition = validPosition(state.position);
          cacheSavedState(false);
          if (!pendingPosition && !drag) position = {...savedPosition};
          const queued = readPositionOutbox();
          if (queued && queued.intent_id === activePositionSubmission.intent_id && samePosition(queued.target, savedPosition)) clearPositionOutbox(queued.intent_id);
          clearNotice('position');
          clearNotice('position-review');
          announce('Quick Modules position saved.');
        } catch (error) {
          if (epoch !== lifecycle) return;
          if (error.ownerChanged) { pendingPosition = null; break; }
          if (hasCurrentOwner(error.state)) {
            positionVersion = Number(error.state.position_version) || 0;
            savedPosition = validPosition(error.state.position);
            cacheSavedState(false);
          }
          const queued = readPositionOutbox() || evidence || {target: pendingPosition || submitted, base_version: activePositionSubmission.version, base_position: activePositionSubmission.base_position, predecessor: null, requested_at: Date.now()};
          if (error.status === 409) {
            if (samePosition(queued.target, savedPosition)) {
              pendingPosition = null;
              if (!drag) position = {...savedPosition};
              if (queued.intent_id === activePositionSubmission.intent_id) clearPositionOutbox(queued.intent_id);
              clearNotice('position');
            } else if (!queued.requires_review && matchesPredecessor(queued, positionVersion, savedPosition)) {
              pendingPosition = {...queued.target};
              writePositionOutbox({...queued, base_version: positionVersion, base_position: {...savedPosition}, predecessor: null});
              activePositionSubmission = null;
              continue;
            } else {
              pendingPosition = null;
              if (!drag) position = {...savedPosition};
              reviewPendingPosition(queued);
            }
          } else {
            pendingPosition = null;
            showNotice('The tab position could not be saved. Please try again.', () => { if (readPositionOutbox()) void restorePendingPosition(); else queuePositionSave(); }, 'position');
          }
          break;
        }
        activePositionSubmission = null;
      }
    } finally {
      if (epoch !== lifecycle) return;
      activePositionSubmission = null;
      positionSaving = false;
      place();
      scheduleLayout();
    }
  }

  function queuePositionSave() {
    if (ownerBlocked) return;
    clearNotice('position-review');
    rememberPosition(position);
    pendingPosition = {...position};
    void savePosition();
  }

  toggle.addEventListener('pointerdown', event => {
    if (ownerBlocked || !hasSavedState || loading || event.button !== 0 || event.isPrimary === false) return;
    const rect = toggle.getBoundingClientRect();
    toggle.classList.remove('aqm-sliding');
    ignoreClick = false;
    drag = {id: event.pointerId, startX: event.clientX, startY: event.clientY, startSide: position.side,
      startPosition: {...position}, offsetY: event.clientY - rect.top, moved: false};
    toggle.setPointerCapture?.(event.pointerId);
  });
  toggle.addEventListener('pointermove', event => {
    if (ownerBlocked || !drag || event.pointerId !== drag.id) return;
    if (!drag.moved && Math.hypot(event.clientX - drag.startX, event.clientY - drag.startY) < 4) return;
    drag.moved = true;
    toggle.classList.add('dragging');
    const rect = dock.getBoundingClientRect();
    const {pad, travel, scaleY} = dimensions();
    position.vertical_position = travel ? clamp(((event.clientY - rect.top - drag.offsetY) / scaleY - pad) / travel, 0, 1) : drag.startPosition.vertical_position;
    // A wide open panel can put its tab across the midpoint on a small screen.
    // Pure vertical movement must retain its original docking side.
    position.side = Math.abs(event.clientX - drag.startX) < 12 ? drag.startSide : (event.clientX < rect.left + rect.width / 2 ? 'left' : 'right');
    place();
  });
  function endDrag(event) {
    if (!drag || event.pointerId !== drag.id) return;
    const moved = drag.moved;
    const startPosition = drag.startPosition;
    const changed = position.side !== startPosition.side ||
      Math.abs(position.vertical_position - startPosition.vertical_position) * dimensions().travel > .5;
    const completed = event.type === 'pointerup';
    ignoreClick = moved;
    drag = null;
    toggle.classList.remove('dragging');
    if (toggle.hasPointerCapture?.(event.pointerId)) toggle.releasePointerCapture(event.pointerId);
    if (completed && moved && changed) queuePositionSave();
    else { position = {...startPosition}; place(); }
  }
  toggle.addEventListener('pointerup', endDrag);
  toggle.addEventListener('pointercancel', endDrag);
  toggle.addEventListener('lostpointercapture', endDrag);
  toggle.addEventListener('transitionend', event => {
    if (event.propertyName === 'left') toggle.classList.remove('aqm-sliding');
  });
  toggle.addEventListener('click', event => {
    if (ignoreClick && event.detail !== 0) { ignoreClick = false; return; }
    ignoreClick = false;
    if (opened) close();
    else { opened = true; draw(); if (!catalogFresh || cache?.read()?.needs_check) void checkCurrent(); }
  });
  toggle.addEventListener('keydown', event => {
    if (ownerBlocked || !hasSavedState || loading || !['ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight'].includes(event.key)) return;
    event.preventDefault();
    const previous = {...position};
    const {travel} = dimensions(), step = event.shiftKey ? 40 : 10;
    if (event.key === 'ArrowLeft') position.side = 'left';
    if (event.key === 'ArrowRight') position.side = 'right';
    position.vertical_position = clamp(position.vertical_position + (event.key === 'ArrowDown' ? step : event.key === 'ArrowUp' ? -step : 0) / Math.max(1, travel), 0, 1);
    place();
    if (!samePosition(previous, position)) queuePositionSave();
  });
  gear.addEventListener('click', async () => {
    if (ownerBlocked || saving || loading || !catalogFresh) return;
    if (cache?.read()?.needs_check) await checkCurrent();
    if (ownerBlocked || !opened || saving || loading || !catalogFresh) return;
    editing = true;
    draft = [...keys];
    draftVersion = shortcutsVersion;
    query = '';
    search.value = '';
    collapsedGroups = new Set();
    list.scrollTop = 0;
    draw();
    search.focus({preventScroll: true});
  });
  cancel.addEventListener('click', () => {
    if (saving) return;
    editing = false;
    draft = [];
    clearNotice('shortcuts');
    draw();
    gear.focus({preventScroll: true});
  });
  save.addEventListener('click', () => { void saveShortcuts(); });
  search.addEventListener('input', () => { query = search.value; renderSettings(); scheduleLayout(); });
  list.addEventListener('change', event => {
    const key = event.target.dataset.choice;
    if (!editing || saving || !destinations.has(key)) return;
    if (event.target.checked) { if (!draft.includes(key)) draft.push(key); }
    else draft = draft.filter(value => value !== key);
    renderSettings();
    scheduleLayout();
  });
  list.addEventListener('click', event => {
    const link = event.target.closest('a[data-quick-module-key]');
    if (link && list.contains(link)) { close(); return; } // Native anchor navigation remains untouched.
    const button = event.target.closest('button[data-order-action]');
    if (!button || !editing || saving || button.disabled) return;
    const {key, orderAction} = button.dataset;
    const index = draft.indexOf(key);
    if (index < 0) return;
    if (orderAction === 'Remove') draft.splice(index, 1);
    else {
      const next = index + (orderAction === 'Up' ? -1 : 1);
      if (next < 0 || next >= draft.length) return;
      [draft[index], draft[next]] = [draft[next], draft[index]];
    }
    renderSettings();
    const focusTarget = byId(keyId('Choice', key));
    if (!byId(button.id) || byId(button.id).disabled) focusTarget?.focus({preventScroll: true});
    announce(orderAction === 'Remove' ? 'Shortcut removed from your selection.' : 'Shortcut order updated.');
    scheduleLayout();
  });
  document.addEventListener('pointerdown', event => {
    if (opened && !panel.contains(event.target) && !toggle.contains(event.target) && !notice.contains(event.target)) close();
  });
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && opened && !event.defaultPrevented && !document.querySelector('dialog[open], .erp-modal.open')) {
      event.preventDefault();
      close(true);
    }
  });
  retry.addEventListener('click', () => { if (retryAction) { retry.disabled = true; retryAction(); } });
  byId('apexQuickModulesDismissNotice').addEventListener('click', () => {
    if (noticeKind === 'position-review') clearPositionOutbox(positionReviewId);
    clearNotice();
    toggle.focus({preventScroll: true});
  });
  window.addEventListener('resize', scheduleLayout);
  dock.addEventListener('apex:quick-modules-geometry', () => {
    // Scrollbar/viewport changes must take effect immediately, without sliding
    // across a live scrollbar. Horizontal easing belongs only to open/close.
    toggle.classList.remove('aqm-sliding');
    scheduleLayout();
  });
  window.visualViewport?.addEventListener('resize', scheduleLayout);
  document.addEventListener('fullscreenchange', scheduleLayout);
  window.addEventListener('pageshow', event => {
    if (event.persisted) {
      lifecycle += 1;
      const epoch = lifecycle;
      pendingPosition = null;
      activePositionSubmission = null;
      positionSaving = false;
      checkFlight = null;
      loading = false;
      saving = false;
      refreshAfterSave = false;
      drag = null;
      toggle.classList.remove('dragging');
      catalogFresh = false;
      close();
      void checkCurrent(true, true).then(() => { if (epoch === lifecycle && catalogFresh && !ownerBlocked) resumePendingPosition(); });
    }
  });
  if (typeof ResizeObserver !== 'undefined') {
    const observer = new ResizeObserver(scheduleLayout);
    observer.observe(dock);
    observer.observe(panel);
  }
  let restored = null;
  try {
    const metadata = cache?.metadata || JSON.parse(byId('apexQuickModulesState').textContent);
    if (!applyCatalog(metadata)) return;
    restored = cache?.read();
    if (restored) {
      if (!applyShortcuts(restored)) return;
      positionVersion = Number(restored.position_version) || 0;
      savedPosition = validPosition(restored.position);
      position = {...savedPosition};
      checkedAt = restored.checked_at || 0;
      checkedCatalogRevision = restored.validated_catalog_revision || '';
      catalogFresh = true;
    } else catalogFresh = false;
  } catch (_) { return; }
  dock.dataset.initialized = 'true';
  draw();
  window.addEventListener('apex:quick-modules-cache-ended', () => { if (!ownerBlocked) blockChangedOwner(); });
  window.addEventListener('storage', event => {
    if (ownerBlocked || !cache) return;
    if (event.key === cache.ownerKey && event.newValue !== cache.owner) { blockChangedOwner(); return; }
    if (event.key !== cache.key || !event.newValue) return;
    const latest = cache.read();
    if (!latest) return;
    if (latest.validated_catalog_revision !== cache.metadata.catalog_revision) { void checkCurrent(true, !opened); return; }
    applyShortcuts({...latest, needs_check:false});
    adoptPosition(latest, !opened);
    draw();
  });
  if (restored) {
    if (readPositionOutbox()) void restorePendingPosition();
    else if (restored.needs_check) void checkCurrent(true, true);
  } else {
    void refresh(true).then(() => { if (catalogFresh && !ownerBlocked) resumePendingPosition(); });
  }
})();

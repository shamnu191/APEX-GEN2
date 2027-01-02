/* Only saved interface choices are cached; current server metadata owns routes,
 * labels and permissions. Runs before paint without an extra network request. */
(() => {
  'use strict';
  const prefix = 'apex-qm:v2:';
  let metadata = null;
  try { metadata = JSON.parse(document.getElementById('apexQuickModulesState').textContent); } catch (_) {}
  const validOwner = value => value && value.cache_schema === 2 &&
    ['healthcare', 'life'].includes(value.workspace) && /^\d+$/.test(value.user_id || '') &&
    typeof value.cache_scope === 'string' && Array.isArray(value.catalog);
  function purge() {
    for (const kind of ['localStorage', 'sessionStorage']) {
      try {
        const storage = window[kind];
        for (const key of Object.keys(storage)) {
          if (key.startsWith(prefix) || key.startsWith('apex.quick-modules.position-pending.')) storage.removeItem(key);
        }
      } catch (_) { /* Database preferences remain authoritative. */ }
    }
    window.dispatchEvent(new Event('apex:quick-modules-cache-ended'));
  }
  if (!validOwner(metadata)) { purge(); return; }
  // Only the document shell elides the repeated rows. Rebuild in canonical
  // order before any consumer runs, without another request or permission cache.
  if (metadata.groups?.some(group=>!Array.isArray(group.destinations))) {
    const parents = new Map(metadata.groups.map(group=>[group.key,group.destinations=[]]));
    for (const item of metadata.catalog)
      if (!item.alias_for) parents.get(item.parent_key)?.push(item);
  }
  const key = `${prefix}${metadata.workspace}:${metadata.user_id}`;
  const ownerKey = `${prefix}owner:${metadata.workspace}`;
  const owner = `${metadata.user_id}:${metadata.cache_scope}`;
  try {
    if (localStorage.getItem(ownerKey) !== owner) {
      for (const name of Object.keys(localStorage)) {
        if (name.startsWith(`${prefix}${metadata.workspace}:`)) localStorage.removeItem(name);
      }
      localStorage.setItem(ownerKey, owner);
    }
  } catch (_) {}
  const validPosition = value => value && ['left', 'right'].includes(value.side) &&
    typeof value.vertical_position === 'number' && Number.isFinite(value.vertical_position) &&
    value.vertical_position >= 0 && value.vertical_position <= 1;
  const version = value => Number.isSafeInteger(value) && value >= 0;
  const allowedKeys = () => new Set(metadata.catalog.map(row => row.key));
  function raw() {
    try {
      const text = localStorage.getItem(key);
      if (!text || text.length > 120000) return null;
      const value = JSON.parse(text);
      if (!value || value.schema !== 2 || value.workspace !== metadata.workspace || value.user_id !== metadata.user_id ||
          value.cache_scope !== metadata.cache_scope || !validPosition(value.position) ||
          !version(value.shortcuts_version) || !version(value.position_version) ||
          !Array.isArray(value.keys) || value.keys.length > 500 ||
          value.keys.some(entry => typeof entry !== 'string' || !entry || entry.length > 180) ||
          !Number.isFinite(value.checked_at) || value.checked_at > Date.now() + 60000 ||
          (!Array.isArray(metadata.saved_versions) && Date.now() - value.checked_at > 7 * 24 * 60 * 60 * 1000)) return null;
      return value;
    } catch (_) { return null; }
  }
  function read() {
    const value = raw();
    if (!value) return null;
    const allowed = allowedKeys();
    return {...metadata, preference_id: value.preference_id || null,
      keys: [...new Set(value.keys)].filter(entry => allowed.has(entry)),
      position: {...value.position}, shortcuts_version: value.shortcuts_version,
      position_version: value.position_version, checked_at: value.checked_at,
      validated_catalog_revision: value.catalog_revision,
      needs_check: value.catalog_revision !== metadata.catalog_revision ||
        (Array.isArray(metadata.saved_versions)
          ? value.shortcuts_version !== metadata.saved_versions[0] || value.position_version !== metadata.saved_versions[1]
          : Date.now() - value.checked_at > 60000)};
  }
  function adopt(value) {
    if (!validOwner(value) || value.workspace !== metadata.workspace || value.user_id !== metadata.user_id) return false;
    metadata = {...metadata, ...value};
    if (version(value.shortcuts_version) && version(value.position_version) && !value.needs_check)
      metadata.saved_versions = [value.shortcuts_version, value.position_version];
    return true;
  }
  function write(value, checked = true) {
    if (!value || value.workspace !== metadata.workspace || value.user_id !== metadata.user_id ||
        !validPosition(value.position) || !version(value.shortcuts_version) || !version(value.position_version)) return false;
    const previous = raw();
    const allowed = allowedKeys();
    const selected = previous && previous.shortcuts_version > value.shortcuts_version ? previous.keys : value.keys;
    const latestPosition = previous && previous.position_version > value.position_version ? previous.position : value.position;
    const result = {schema: 2, workspace: metadata.workspace, user_id: metadata.user_id,
      cache_scope: metadata.cache_scope,
      catalog_revision: checked ? metadata.catalog_revision : (previous?.catalog_revision || metadata.catalog_revision),
      preference_id: value.preference_id || previous?.preference_id || null,
      keys: [...new Set(Array.isArray(selected) ? selected : [])].filter(entry => allowed.has(entry)),
      position: {...latestPosition},
      shortcuts_version: Math.max(value.shortcuts_version, previous?.shortcuts_version || 0),
      position_version: Math.max(value.position_version, previous?.position_version || 0),
      checked_at: checked ? Date.now() : (previous?.checked_at || 0)};
    if (checked) metadata.saved_versions = [result.shortcuts_version, result.position_version];
    try { localStorage.setItem(key, JSON.stringify(result)); return true; } catch (_) { return false; }
  }
  function markChecked(value) {
    const previous = raw();
    if (!previous || value.workspace !== metadata.workspace || value.user_id !== metadata.user_id ||
        value.cache_scope !== metadata.cache_scope || value.catalog_revision !== metadata.catalog_revision ||
        value.shortcuts_version !== previous.shortcuts_version || value.position_version !== previous.position_version) return;
    metadata.saved_versions = [value.shortcuts_version, value.position_version];
    write(previous);
  }
  function prepare(dock) {
    window.ApexQuickModulesGeometry?.attach(dock);
    const value = read();
    if (!dock || !value) return;
    const button = document.getElementById('apexQuickModulesToggle');
    if (!button) return;
    const side = value.position.side;
    button.classList.toggle('side-left', side === 'left');
    button.classList.toggle('side-right', side === 'right');
    // This is the same relative travel calculation used by the drag controller.
    // CSS resolves it against the ERP frame before the first visible paint.
    button.style.setProperty('--aqm-relative-position', String(value.position.vertical_position));
    button.style.top = 'calc(var(--aqm-edge-pad) + var(--aqm-relative-position) * max(0px, 100% - 56px - 2 * var(--aqm-edge-pad)))';
    button.style.left = side === 'left' ? '0px' : 'auto';
    button.style.right = side === 'right' ? '0px' : 'auto';
    document.getElementById('apexQuickModulesDirection')?.setAttribute('transform', side === 'right' ? 'translate(24 0) scale(-1 1)' : 'translate(0 0)');
    dock.dataset.ready = 'true';
    dock.dataset.cacheRestored = 'true';
  }
  document.addEventListener('submit', event => {
    const form = event.target;
    if (!(form instanceof HTMLFormElement)) return;
    try {
      const destination = new URL(form.action, location.href);
      const logout = new URL(metadata.urls.logout, location.href);
      if (destination.origin === location.origin && destination.pathname === logout.pathname) purge();
    } catch (_) {}
  }, true);
  window.ApexQuickModulesCache = Object.freeze({get metadata() { return metadata; }, key, ownerKey, owner,
    read, adopt, write, markChecked, prepare, purge});
})();

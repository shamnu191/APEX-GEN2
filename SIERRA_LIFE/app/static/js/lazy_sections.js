/* On-demand read-only sections. A failed summary never replaces its business list. */
(() => {
  'use strict';
  if (window.ApexLazySections) return;
  const states = new Map();
  const pageKeys = new Set(['page','per_page','page_size','po_page','item_page','invoice_page','invoice_item_page',
    'queue_selected','selected','selected_invoice','open','open_inventory','open_shipment','open_activity',
    'open_asn','open_booking','schedule_selected','queue_order','sort','dir','direction','_facets','_card_refresh']);
  const actor = () => `${document.body.dataset.workspace || ''}:${document.body.dataset.workspaceUserId || ''}`;
  const identity = actor();
  const ownURL = value => {
    const url = new URL(value, location.href);
    if (url.origin !== location.origin) throw Error('This section must remain in your workspace.');
    return url;
  };
  function urlFor(state) {
    const value = typeof state.options.url === 'function' ? state.options.url() : state.options.url;
    const url = ownURL(value);
    if (state.options.context !== false) {
      const applied = new URL(location.href);
      for (const key of [...url.searchParams.keys()]) {
        if (!['section','kind','widget_key','instance_key','_summary','_schedule_register'].includes(key)) url.searchParams.delete(key);
      }
      for (const [key, value] of applied.searchParams) {
        if (!pageKeys.has(key) && !key.endsWith('_page') && !(key === 'po_id' && /\/operations\/?$/.test(applied.pathname))) {
          url.searchParams.append(key, value);
        }
      }
    }
    url.searchParams.sort();
    return url;
  }
  function expanded(state) {
    if (!state.target.isConnected || state.target.closest('[hidden]')) return false;
    const disclosure = state.target.closest('details');
    return disclosure ? disclosure.open : state.options.immediate === true;
  }
  function clearStatus(state) { state.status?.remove(); state.status = null; }
  function status(state, message, retry = false) {
    clearStatus(state);
    const node = document.createElement('div');
    node.id = `${state.target.id}-load-status`;
    node.className = retry ? 'ar-error apex-secondary-status' : 'ar-note apex-secondary-status';
    node.setAttribute('role', retry ? 'alert' : 'status');
    const copy = document.createElement('span');copy.textContent = message;node.append(!retry && message==='Loading…' && window.ApexModuleLoading ? window.ApexModuleLoading.localCard() : copy);
    if (retry) {
      const button = document.createElement('button');button.id = `${state.target.id}-retry`;
      button.type = 'button';button.className = 'btn btn-secondary btn-small';button.textContent = 'Retry';
      button.onclick = event => { event.preventDefault();event.stopPropagation();void load(state, true); };
      node.append(' ', button);
    }
    state.target.after(node);state.status = node;
  }
  function stop(state) {
    state.revision++;state.controller?.abort();state.controller = null;
    clearStatus(state);
    state.pending = false;state.target.setAttribute('aria-busy', 'false');
  }
  function deliver(state, data) {
    if (state.options.onData) state.options.onData(data);
    else if (typeof data === 'string') {
      const template = document.createElement('template');template.innerHTML = data;
      template.content.querySelectorAll('script').forEach(node => node.remove());
      state.target.replaceChildren(template.content);
    }
    document.dispatchEvent(new CustomEvent('apex:section-loaded', {detail:{target:state.target, data}}));
  }
  async function load(state, force = false) {
    if (!expanded(state) || actor() !== identity) return;
    let url;
    try { url = urlFor(state); } catch (error) { status(state, error.message, true);return; }
    if (!force && state.key === url.href && state.loaded) { if(state.needsRender){state.needsRender=false;deliver(state,state.data);}return; }
    if (!force && state.key === url.href && state.pending) return;
    stop(state);state.key = url.href;state.loaded = false;state.pending = true;
    const revision = state.revision;const controller = new AbortController();state.controller = controller;
    state.target.setAttribute('aria-busy', 'true');status(state, 'Loading…');
    let timedOut = false;
    const timeout = setTimeout(() => { timedOut = true;controller.abort(); }, 45000);
    try {
      const json = state.options.format === 'json';
      const response = await fetch(url, {credentials:'same-origin', cache:'no-store', redirect:'error',
        signal:controller.signal, erpSkipLoading:true,
        headers:{Accept:json ? 'application/json' : 'text/html','X-Requested-With':'XMLHttpRequest','X-APEX-Section':'secondary'}});
      if (!response.ok) throw Error(`This section could not load (HTTP ${response.status}).`);
      if (!(response.headers.get('Content-Type') || '').includes(json ? 'application/json' : 'text/html')) {
        throw Error('The section response was invalid. Please retry.');
      }
      const data = json ? await response.json() : await response.text();
      if (json && data.ok === false) throw Error(data.error || data.message || 'This section could not load.');
      if (revision !== state.revision || actor() !== identity || !expanded(state) || urlFor(state).href !== url.href) return;
      clearStatus(state);state.loaded = true;state.data = data;state.needsRender=false;deliver(state, data);
    } catch (error) {
      if (revision === state.revision && expanded(state) && (error.name !== 'AbortError' || timedOut)) {
        status(state, timedOut ? 'This section took too long. Retry when ready.' : error.message, true);
      }
    } finally {
      clearTimeout(timeout);
      if (revision === state.revision) { state.pending = false;state.controller = null;state.target.setAttribute('aria-busy','false'); }
    }
  }
  function register(target, options) {
    if (!target) return null;
    if (!target.id) {
      const raw = String(typeof options.url === 'function' ? options.url() : options.url);
      let hash = 2166136261;for (const char of raw) { hash ^= char.charCodeAt(0);hash = Math.imul(hash,16777619); }
      target.id = 'apex-secondary-' + (hash >>> 0).toString(16);
    }
    let state = states.get(target);
    if (state) {state.options = options;state.needsRender=Boolean(options.onData);}
    else { state = {target, options, key:'', revision:0, loaded:false, pending:false};states.set(target,state); }
    return {refresh:() => load(state), invalidate:() => { stop(state);state.loaded = false;state.data = null;clearStatus(state);if(expanded(state))void load(state); }};
  }
  function scan() {
    document.querySelectorAll('[data-apex-lazy-url]').forEach(owner => {
      let target = owner;
      if (owner.dataset.apexLazyTarget) target = document.querySelector(owner.dataset.apexLazyTarget);
      else if (owner.tagName === 'DETAILS') {
        target = owner.querySelector('[data-apex-lazy-body]');
        if (!target) { target = document.createElement('div');target.dataset.apexLazyBody = '';owner.append(target); }
      }
      if (target && !states.has(target)) register(target, {url:() => owner.dataset.apexLazyUrl,
        context:owner.dataset.apexLazyContext !== 'none',format:owner.dataset.apexLazyFormat || 'html'});
    });
    for (const [target, state] of states) {
      if (!target.isConnected) { stop(state);clearStatus(state);states.delete(target);continue; }
      if (expanded(state)) void load(state);
      else if (state.pending) { stop(state);clearStatus(state); }
    }
  }
  function changed() {
    for (const state of states.values()) {
      if (!state.target.isConnected) continue;
      let key;try { key = urlFor(state).href; } catch { continue; }
      if (key !== state.key) { stop(state);state.loaded = false;state.data = null;clearStatus(state); }
      else if(state.target.matches('.aw-stats,.ar-kpis'))state.needsRender=true;
    }
    scan();
  }
  function invalidate() { for (const state of states.values()) { stop(state);state.loaded = false;state.data = null;clearStatus(state); }scan(); }
  document.addEventListener('toggle', event => { if (event.target.matches('details')) scan(); }, true);
  for (const name of ['DOMContentLoaded','apex:queue-ready','apex:layout-sections-changed','apex:preview-updated']) document.addEventListener(name,scan);
  document.addEventListener('apex:results-updated',changed);
  for (const name of ['apex:shipment-saved','apex:procurement-confirmation-saved','apex:procurement-etd-saved',
    'apex:procurement-lifecycle-updated','apex:warehouse-request-rejected','apex:delivery-action-updated',
    'apex:inventory-updated','apex:operations-line-saved','apex:business-record-saved']) document.addEventListener(name,invalidate);
  for (const name of ['pagehide','apex:workspace-transition-start','apex:workspace-access-revoked']) {
    window.addEventListener(name, () => { for (const state of states.values()) stop(state); });
  }
  window.ApexLazySections = Object.freeze({register,scan,invalidate});
  scan();
})();

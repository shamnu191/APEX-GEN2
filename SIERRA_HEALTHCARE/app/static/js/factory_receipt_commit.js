/* Only the operation identity is retained. Quantities and history always come from PostgreSQL. */
(() => {
  'use strict';
  const store = window.ApexWorkspaceStorage.session;
  const pointer = 'warehouse.localReceipt.pending';
  const fetchJson = window.erpPhase4.fetchJson;
  const uncertain = 'The receipt may already be saved. Check Receiving History or refresh this page to check its status.';
  const unresolved = new Map();
  let inFlight = false, navigating = false;
  try {
    for (const op of JSON.parse(store.getItem(pointer) || '[]')) {
      if (op && /^[1-9]\d*$/.test(op.po) && /^[\w-]{16,80}$/.test(op.key)) unresolved.set(op.po, op);
    }
  } catch (_) { /* Storage may be disabled. Keep the same key in memory. */ }

  function remember(identity, done=false) {
    unresolved.delete(identity.po);
    if (!done) unresolved.set(identity.po, identity);
    try {
      if (unresolved.size) store.setItem(pointer,JSON.stringify([...unresolved.values()]));
      else store.removeItem(pointer);
    } catch (_) { /* In-memory fallback. */ }
  }
  function display(saved,identity) {
    if (!saved?.committed || !saved.next_url) return false;
    if (!navigating) {
      navigating = true;
      remember(identity,true);
      window.ApexWarehouseSave.saved(saved, saved.next_url);
    }
    return true;
  }
  async function check(identity) {
    const path = '/warehouse-receipts/local-factory/' + identity.po + '/submission/' + identity.key;
    const response = await fetchJson(path,{erpSkipLoading:true});
    if (response?.ok !== true || typeof response.committed !== 'boolean') throw new Error(uncertain);
    return display(response,identity);
  }
  // Refresh during a POST, including a refresh on a now-exhausted queue row.
  const last = [...unresolved.values()].pop();
  const initial = last ? check(last).catch(()=>false) : Promise.resolve(false);

  async function save(po, url, values) {
    if (inFlight || navigating) return;
    inFlight = true;
    try {
      if (await initial || navigating) return;
      const pending = unresolved.get(po);
      if (pending && await check(pending)) return;
      const identity = pending || {po, key:values.request_key};
      remember(identity);
      const body = JSON.stringify({...values,request_key:identity.key});
      for (let attempt=0; attempt<2; attempt++) {
        try {
          const saved = await fetchJson(url,{method:'POST',headers:{'Content-Type':'application/json'},body});
          if (display(saved,identity)) return;
        } catch (error) {
          if (error.status >= 400 && error.status < 500) {
            // The server rejected this write. A second unauthorized GET
            // must not hide the original validation/permission error.
            remember(identity,true);
            throw error;
          }
        }
        // Lost response. Check first, then replay at most once using the identical key and payload.
        try { if (await check(identity)) return; } catch (_) { /* Preserve identity. */ }
      }
      throw new Error(uncertain);
    } finally {
      inFlight = false;
    }
  }
  window.ApexFactoryReceipt = Object.freeze({save, busy:()=>inFlight || navigating});
})();

/* APEX approved lookup cache. PostgreSQL and existing transaction services remain
 * authoritative. This module never intercepts fetch, stores credentials, caches
 * authenticated pages, queues writes, or enables offline business operations. */
(() => {
  'use strict';
  const config = window.APEX_BROWSER_CACHE_CONFIG || {};
  const workspace = config.workspace || document.documentElement.dataset.workspace || 'healthcare';
  const sessionUrl = config.sessionUrl || '/ui/browser-cache/session';
  const lookupBase = config.lookupBase || '/ui/browser-cache/lookup/';
  const logoutPath = config.logoutPath || '/auth/logout';
  const DB_NAME = 'apex-gen2-approved-lookups', DB_VERSION = 1;
  const MAX_QUERIES = 60, MAX_BYTES = 1024 * 1024, MAX_AGE = 24 * 60 * 60 * 1000;
  const FIELDS = Object.freeze({
    sales_items: ['id', 'item_code', 'item_name', 'nupco_code', 'item_type', 'is_active', 'selectable'],
    inventory_items: ['id', 'item_code', 'item_name', 'is_active', 'selectable'],
    receipt_warehouses: ['id', 'label'],
    receipt_locations: ['id', 'warehouse_id', 'warehouse_code', 'location_ref', 'main_location',
      'rack', 'level', 'location_kind', 'aisle_name', 'label', 'storage_eligible', 'position_code', 'eligibility_note'],
  });
  const META_FIELDS = ['warehouse_id', 'page', 'pages', 'per_page', 'limit', 'total',
    'has_prev', 'has_next', 'page_numbers', 'message'];
  const PARAMS = Object.freeze({sales_items:['q','mode'], inventory_items:['q'],
    receipt_warehouses:['q','page'], receipt_locations:['q','page','warehouse_id']});
  const pending = new Map();
  const datasetEpochs = new Map();
  let context = null, contextFlight = null, databaseFlight = null, storageFailed = false;
  let storageMessage = '', epoch = 0, endingSession = false, enabled = false, lastRefresh = 0;
  let channel = null;
  const stats = {lookups:0, cacheReuses:0, snapshots:0, deltas:0, notModified:0, shared:0,
    liveRequests:0, onlineFallbacks:0, storageFailures:0, responseBytes:0};
  try { channel = new BroadcastChannel('apex-gen2-lookup-cache'); } catch (_) {}
  const event = (name, detail = {}) => window.dispatchEvent(new CustomEvent(name, {detail}));
  const announce = (detail) => { try { channel?.postMessage(detail); } catch (_) {} };
  const copy = value => JSON.parse(JSON.stringify(value));
  const partition = ctx => JSON.stringify([String(ctx.deployment),String(ctx.user_id),String(ctx.workspace),String(ctx.schema),
    String(ctx.dataset_version),String(ctx.scope)]);
  const preferenceKey = ctx => `apex.lookup-cache.trusted.${encodeURIComponent(ctx.deployment)}.${ctx.user_id}`;
  const trusted = ctx => {
    if (!ctx || ctx.enabled === false || ctx.available === false) return false;
    try { return window.ApexWorkspaceStorage.local.getItem(preferenceKey(ctx)) === '1'; } catch (_) { return false; }
  };
  function failure(message) {
    storageFailed = true; storageMessage = message || 'Browser storage is unavailable. Online lookups remain available.';
    stats.storageFailures += 1; updateControls();
  }
  function dbOpen() {
    if (storageFailed) return Promise.resolve(null);
    if (databaseFlight) return databaseFlight;
    databaseFlight = new Promise(resolve => {
      let request, settled = false;
      const finish = value => { if (settled) { value?.close?.(); return; } settled = true; clearTimeout(timer); resolve(value); };
      const timer = setTimeout(() => { failure('Browser storage did not respond. Online lookups remain available.'); finish(null); }, 1200);
      try {
        request = indexedDB.open(DB_NAME, DB_VERSION);
        request.onupgradeneeded = () => {
          const db = request.result;
          if (!db.objectStoreNames.contains('windows')) {
            const store = db.createObjectStore('windows', {keyPath:'key'});
            store.createIndex('partition', 'partition');
          }
        };
        request.onsuccess = () => {
          const db = request.result;
          if (!db.objectStoreNames.contains('windows')) {
            db.close(); failure('Saved lookup storage is incompatible. Clear saved lookup data to repair it.'); finish(null); return;
          }
          db.onversionchange = () => { db.close(); databaseFlight = null; };
          finish(db);
        };
        request.onerror = request.onblocked = () => { failure(); finish(null); };
      } catch (_) { failure(); finish(null); }
    });
    return databaseFlight;
  }
  async function storage(action, write = false) {
    const db = await dbOpen();
    if (!db) return null;
    return new Promise(resolve => {
      let tx, value = null, settled = false;
      const finish = result => { if (settled) return; settled = true; clearTimeout(timer); resolve(result); };
      const timer = setTimeout(() => { try { tx?.abort(); } catch (_) {} failure(); finish(null); }, 1200);
      try {
        tx = db.transaction('windows', write ? 'readwrite' : 'readonly');
        tx.oncomplete = () => finish(value);
        tx.onabort = tx.onerror = () => { failure(); finish(null); };
        action(tx.objectStore('windows'), result => { value = result; });
      } catch (_) { failure(); finish(null); }
    });
  }
  const readWindow = key => storage((store, done) => { const req = store.get(key); req.onsuccess = () => done(req.result || null); });
  async function sweep(predicate) {
    return storage((store, done) => {
      let count = 0; const req = store.openCursor();
      req.onsuccess = () => { const cursor = req.result;
        if (!cursor) { done(count); return; }
        if (predicate(cursor.value)) { cursor.delete(); count += 1; } cursor.continue();
      };
    }, true);
  }
  async function retainOnly(ctx) {
    const active = partition(ctx);
    await sweep(row => row.partition !== active || Date.now() - Number(row.validatedAt || 0) > MAX_AGE);
  }
  async function windowChecksum(row) {
    // A signed server cursor describes the server's former window, not whatever
    // IndexedDB currently holds. Verify the complete local snapshot before using
    // that cursor; otherwise a missing/edited row could wrongly survive a 304.
    try {
      if(!window.crypto?.subtle)throw Error('WebCrypto unavailable');
      const value=JSON.stringify([row.key,row.partition,row.dataset,row.records,row.meta,row.cursor,row.etag,row.validatedAt]);
      const digest=await window.crypto.subtle.digest('SHA-256',new TextEncoder().encode(value));
      return Array.from(new Uint8Array(digest),byte=>byte.toString(16).padStart(2,'0')).join('');
    }catch(_){failure('Private lookup integrity checks are unavailable in this browser. Current online lookups remain available.');return null;}
  }
  async function writeWindow(row, ctx, expectedEpoch, expectedDatasetEpoch) {
    if (!enabled || storageFailed || expectedEpoch !== epoch || expectedDatasetEpoch!==(datasetEpochs.get(row.dataset)||0) || endingSession || partition(ctx) !== partition(context || {})) return;
    row.checksum=await windowChecksum(row);
    if(!row.checksum || expectedEpoch!==epoch || expectedDatasetEpoch!==(datasetEpochs.get(row.dataset)||0) || endingSession)return;
    row.bytes = new TextEncoder().encode(JSON.stringify(row)).length;
    if (row.bytes > MAX_BYTES / 4) return;
    await storage((store, done) => {
      if(expectedEpoch!==epoch || expectedDatasetEpoch!==(datasetEpochs.get(row.dataset)||0) || endingSession || !enabled){done(false);return;}
      store.put(row); const req = store.getAll(null, MAX_QUERIES + 20);
      req.onsuccess = () => {
        const rows = req.result || [];
        // A corrupt/foreign oversized store is disposable; never load an unbounded dataset.
        if (rows.length >= MAX_QUERIES + 20) { store.clear(); done(false); return; }
        rows.sort((a,b) => Number(b.accessed || 0) - Number(a.accessed || 0));
        let bytes = 0;
        rows.forEach((entry, index) => {
          bytes += Number(entry.bytes || 0);
          if (entry.partition !== row.partition || index >= Math.min(MAX_QUERIES, Number(ctx.max_queries || MAX_QUERIES)) || bytes > MAX_BYTES) store.delete(entry.key);
        }); done(true);
      };
    }, true);
    updateControls();
  }
  function normalizeContext(data) {
    if (!data || data.ok === false || !/^\d+$/.test(String(data.user_id || '')) ||
        !data.deployment || !data.scope || !['healthcare','life'].includes(data.workspace) || data.workspace!==workspace || data.schema == null || data.dataset_version == null ||
        !Array.isArray(data.allowed_datasets)) throw Error('Lookup authorization could not be verified.');
    return {...data, user_id:String(data.user_id), allowed_datasets:data.allowed_datasets.filter(name => Object.hasOwn(FIELDS,name))};
  }
  function requestError(message, status) { const error = Error(message); error.status = status; return error; }
  async function fetchBounded(url, headers = {}) {
    const controller = new AbortController(), timer = setTimeout(() => controller.abort(), 7000);
    try {
      const response = await fetch(url, {credentials:'same-origin',cache:'no-store',erpSkipLoading:true,
        headers:{Accept:'application/json',...headers,'X-APEX-Workspace':workspace}, signal:controller.signal});
      if (response.status === 304) return {response,data:null};
      const type = response.headers.get('content-type') || '';
      if (!type.includes('application/json')) throw requestError('Sign in again to use current lookup data.', response.redirected ? 401 : response.status);
      const text = await response.text();
      if (text.length > 300000) throw Error('The lookup response exceeded its safe limit.');
      stats.responseBytes += new TextEncoder().encode(text).length;
      let data; try { data = JSON.parse(text); } catch (_) { throw Error('The lookup response was invalid.'); }
      if (!response.ok || data?.ok === false) throw requestError(data?.message || data?.error || 'The lookup request failed.', response.status);
      return {response,data};
    } finally { clearTimeout(timer); }
  }
  async function getContext() {
    if (endingSession) throw requestError('The session has ended. Sign in again.', 401);
    if (contextFlight) return contextFlight;
    const startEpoch = epoch;
    contextFlight = (async () => {
      try {
        const {data} = await fetchBounded(sessionUrl), next = normalizeContext(data);
        if (endingSession || startEpoch !== epoch) throw requestError('Lookup authorization changed. Search again.',409);
        const changed = context && partition(context) !== partition(next);
        if (changed) { epoch += 1; event('apex:lookup-cache-invalidated', {reason:'authorization'}); }
        context = next; enabled = trusted(next);
        // Remove every other user/scope/schema partition before reading any private window.
        await retainOnly(next);
        if (!enabled) await sweep(() => true);
        updateControls(); return next;
      } catch (error) {
        if ([401,403].includes(error.status)) {
          enabled = false; context = null; epoch += 1;
          event('apex:lookup-cache-invalidated', {reason:'authorization'});
          await clearData(false);
          event('apex:workspace-access-revoked', {workspace, status:error.status});
        }
        throw error;
      }
    })();
    try { return await contextFlight; } finally { contextFlight = null; }
  }
  function safeParams(dataset, supplied) {
    if (!Object.hasOwn(PARAMS,dataset)) throw Error('This dataset is not approved for browser caching.');
    const input = supplied instanceof URLSearchParams ? Object.fromEntries(supplied) : (supplied || {});
    if (Object.keys(input).some(key => !PARAMS[dataset].includes(key))) throw Error('This lookup contains unsupported filters; use its live endpoint.');
    return Object.fromEntries(PARAMS[dataset].filter(key => input[key] != null).sort().map(key => {
      const value=String(input[key]),limit=key==='q'?(dataset==='receipt_locations'?512:160):100;
      if(value.length>limit)throw Error('This search exceeds the cache limit; use its live endpoint.');
      return [key,value];
    }));
  }
  function safeRecord(dataset, raw) {
    if (!raw || !/^\d+$/.test(String(raw.id ?? ''))) throw Error('An invalid lookup identity was received.');
    if(typeof raw.id==='number' && !Number.isSafeInteger(raw.id))throw Error('The lookup identity must retain exact precision.');
    const record = {};
    for (const key of FIELDS[dataset]) {
      if (raw[key] == null) continue;
      const value = raw[key];
      if (!['string','number','boolean'].includes(typeof value) || String(value).length > 4096) throw Error('The lookup data is invalid.');
      record[key] = key === 'id' || key === 'warehouse_id' ? String(value) : value;
    }
    return record;
  }
  function safeMeta(raw = {}) {
    const meta = {};
    for (const key of META_FIELDS) if (raw[key] != null) {
      if (key === 'page_numbers') { if (Array.isArray(raw[key])) meta[key] = raw[key].slice(0,10).map(Number); }
      else if (['string','number','boolean'].includes(typeof raw[key]) && String(raw[key]).length < 4096) meta[key] = raw[key];
    }
    return meta;
  }
  async function validWindow(row, key, ctx, dataset) {
    if (!row || row.key !== key || row.partition !== partition(ctx) || row.dataset !== dataset ||
        !Array.isArray(row.records) || row.records.length > (dataset.endsWith('items') ? 20 : 10) ||
        !Number.isFinite(Number(row.validatedAt)) || Date.now() - Number(row.validatedAt || 0) > MAX_AGE ||
        Number(row.validatedAt)>Date.now()+60000 || typeof row.cursor !== 'string' || row.cursor.length > 8192) return null;
    if(typeof row.checksum!=='string' || row.checksum.length!==64 || await windowChecksum(row)!==row.checksum)return null;
    try { return {...row,records:row.records.map(value => safeRecord(dataset,value)),meta:safeMeta(row.meta)}; }
    catch (_) { return null; }
  }
  const result = (row,state = 'current') => ({ok:true,...copy(row.meta),results:copy(row.records),
    cache:{state,refreshed_at:new Date(row.validatedAt).toISOString()}});
  function verifyEnvelope(data,ctx) {
    for (const field of ['user_id','deployment','workspace','schema','scope','dataset_version']) {
      if (data[field] == null || String(data[field]) !== String(ctx[field])) throw requestError('Lookup authorization changed. Search again.',409);
    }
  }
  async function query(dataset,params,ctx,row,key,startEpoch,startDatasetEpoch) {
    const url = new URL(`${lookupBase}${encodeURIComponent(dataset)}`,location.href);
    Object.entries(params).forEach(([name,value]) => url.searchParams.set(name,value));
    if (row?.cursor) url.searchParams.set('cursor',row.cursor);
    const headers = row?.etag ? {'If-None-Match':row.etag} : {};
    const {response,data} = await fetchBounded(url,headers);
    if (endingSession || startEpoch !== epoch || startDatasetEpoch!==(datasetEpochs.get(dataset)||0) || partition(ctx) !== partition(context || {})) throw requestError('Lookup authorization or data changed. Search again.',409);
    let records,meta,cursor,etag;
    if (response.status === 304) {
      if (!row) throw Error('An incomplete lookup must be refreshed.');
      if (response.headers.get('X-APEX-Lookup-Scope') !== String(ctx.scope)) throw requestError('Lookup authorization changed. Search again.',409);
      if (response.headers.get('X-APEX-Cache-Schema') !== String(ctx.schema)) throw requestError('The lookup cache version changed. Search again.',409);
      if (response.headers.get('X-APEX-Workspace') !== String(ctx.workspace)) throw requestError('The lookup workspace changed. Search again.',409);
      ({records,meta,cursor,etag} = row); stats.notModified += 1; stats.cacheReuses += 1;
    } else {
      verifyEnvelope(data,ctx);
      if (!['snapshot','delta'].includes(data.mode) || !Array.isArray(data.records) || !Array.isArray(data.order)) throw Error('The lookup synchronization response was invalid.');
      const limit = dataset.endsWith('items') ? 20 : 10;
      if (data.records.length > limit || data.order.length > limit) throw Error('The lookup result exceeded its approved size.');
      const map = new Map(data.mode === 'delta' && row ? row.records.map(value => [String(value.id),value]) : []);
      if (data.mode === 'delta' && !row) throw Error('An incomplete lookup must be refreshed.');
      for (const id of data.removed || []) map.delete(String(id));
      for (const raw of data.records) { const value = safeRecord(dataset,raw); map.set(value.id,value); }
      const ids = data.order.map(String);
      if (new Set(ids).size !== ids.length || ids.some(id => !map.has(id))) throw Error('The lookup synchronization was incomplete.');
      records = ids.map(id => map.get(id)); meta = safeMeta(data.meta);
      cursor = data.cursor; etag = response.headers.get('ETag') || data.etag;
      if (typeof cursor !== 'string' || cursor.length > 8192) throw Error('The lookup cursor was invalid.');
      stats[data.mode === 'delta' ? 'deltas' : 'snapshots'] += 1;
    }
    const next = {key,partition:partition(ctx),dataset,records,meta,cursor,etag:etag || '',validatedAt:Date.now(),accessed:Date.now()};
    await writeWindow(next,ctx,startEpoch,startDatasetEpoch); return result(next);
  }
  const hashKey = key => { let hash = 2166136261; for (let i=0;i<key.length;i++) hash = Math.imul(hash ^ key.charCodeAt(i),16777619); return (hash >>> 0).toString(16); };
  async function lookup(dataset,supplied = {},options = {}) {
    stats.lookups += 1;
    const started = Date.now();
    const checkAbort = () => { if (options.signal?.aborted) throw new DOMException('Lookup cancelled.','AbortError'); };
    try {
      checkAbort(); const params = safeParams(dataset,supplied);
      // The boot/focus context only locates a private partition. It never grants
      // permission to display it. EVERY result below must first pass the current
      // server authorization on /lookup (or its existing live workflow endpoint).
      const ctx = contextFlight ? await contextFlight : context || await getContext(); checkAbort();
      if(endingSession)throw requestError('The session has ended. Sign in again.',401);
      if((!enabled || storageFailed || ctx.enabled===false) && typeof options.fallback==='function'){
        stats.liveRequests+=1;
        const liveEpoch=epoch,liveDatasetEpoch=datasetEpochs.get(dataset)||0,livePartition=partition(ctx);
        try{
          const data=await options.fallback();checkAbort();
          if(endingSession)throw requestError('The session has ended. Sign in again.',401);
          if(liveEpoch!==epoch || liveDatasetEpoch!==(datasetEpochs.get(dataset)||0) || livePartition!==partition(context||{}))
            throw requestError('Lookup authorization or data changed. Search again.',409);
          return data;
        }catch(error){error.liveLookupAttempted=true;throw error;}
      }
      const startEpoch = epoch,startDatasetEpoch=datasetEpochs.get(dataset)||0,key = `${partition(ctx)}\n${dataset}\n${JSON.stringify(params)}`;
      let row = enabled && !storageFailed ? await validWindow(await readWindow(key),key,ctx,dataset) : null;
      checkAbort();
      if (startEpoch!==epoch || startDatasetEpoch!==(datasetEpochs.get(dataset)||0) || endingSession || partition(ctx)!==partition(context||{})) throw requestError('Lookup authorization or data changed. Search again.',409);
      // Do not expose row/onCached to the UI here. A fresh 200/304 response must
      // authorize the exact window before any saved business label is displayed.
      const execute = async () => {
        // A concurrent tab may have supplied a newer window while we waited.
        // Reuse its cursor to avoid another full download, but still issue our
        // own live authorized conditional request before displaying its rows.
        if (enabled && !storageFailed) {
          const latest = await validWindow(await readWindow(key),key,ctx,dataset);
          if (latest && latest.validatedAt >= started && latest.validatedAt > Number(row?.validatedAt || 0)) {
            stats.shared += 1;
          }
          if (latest) row = latest;
        }
        return query(dataset,params,ctx,row,key,startEpoch,startDatasetEpoch);
      };
      if (!pending.has(key)) {
        const work = navigator.locks && enabled && !storageFailed
          ? navigator.locks.request(`apex.lookup.${hashKey(key)}`,execute) : execute();
        pending.set(key,work); work.finally(() => {if(pending.get(key)===work)pending.delete(key);}).catch(() => {});
      } else stats.shared += 1;
      const data = await pending.get(key); checkAbort();
      if(startEpoch!==epoch || startDatasetEpoch!==(datasetEpochs.get(dataset)||0) || endingSession || partition(ctx)!==partition(context||{})) throw requestError('Lookup authorization or data changed. Search again.',409);
      return copy(data);
    } catch (error) {
      if (error.name === 'AbortError' && options.signal?.aborted) throw error;
      if ([401,403].includes(error.status)) { enabled=false; context=null; epoch+=1; await clearData(false); event('apex:lookup-cache-invalidated',{reason:'authorization'}); throw error; }
      if(endingSession)throw error;
      if(error.liveLookupAttempted)throw error;
      if(error.status===409){
        if(options._authorizationRetry)throw error;
        await clearData(false);await getContext();
        return lookup(dataset,supplied,{...options,_authorizationRetry:true});
      }
      // No private stale result is returned on failure. The existing server-only
      // endpoint is the online fallback and still enforces its normal permission.
      if (typeof options.fallback === 'function') {
        stats.onlineFallbacks += 1;checkAbort();
        const liveEpoch=epoch,liveDatasetEpoch=datasetEpochs.get(dataset)||0,livePartition=context?partition(context):null;
        const data=await options.fallback();checkAbort();
        if(endingSession)throw requestError('The session has ended. Sign in again.',401);
        if(liveEpoch!==epoch || liveDatasetEpoch!==(datasetEpochs.get(dataset)||0) || livePartition!==(context?partition(context):null))
          throw requestError('Lookup authorization or data changed. Search again.',409);
        return data;
      }
      throw error;
    }
  }
  async function clearData(broadcast = true) {
    epoch += 1;
    event('apex:lookup-cache-invalidated',{reason:'cleared'});
    if (broadcast) announce({type:'clear'});
    if(storageFailed){
      const db=await databaseFlight;try{db?.close();}catch(_){}databaseFlight=null;
      await new Promise(resolve=>{let done=false;const finish=()=>{if(done)return;done=true;clearTimeout(timer);resolve();};const timer=setTimeout(finish,1000);
        try{const req=indexedDB.deleteDatabase(DB_NAME);req.onsuccess=()=>{storageFailed=false;storageMessage='';finish();};req.onerror=req.onblocked=finish;}catch(_){finish();}});
    }else await sweep(() => true);
    updateControls();
  }
  async function invalidate(datasets = Object.keys(FIELDS),broadcast = true) {
    const names = datasets.filter(name => Object.hasOwn(FIELDS,name));
    for(const name of names) datasetEpochs.set(name,(datasetEpochs.get(name)||0)+1);
    for(const key of pending.keys())if(names.some(name=>key.includes(`\n${name}\n`)))pending.delete(key);
    await sweep(row => names.includes(row.dataset));
    event('apex:lookup-cache-invalidated',{reason:'changed',datasets:names});
    if (broadcast) announce({type:'invalidate',datasets:names});
  }
  async function setEnabled(value) {
    const ctx = await getContext();
    if(value && (ctx.enabled===false || ctx.available===false)){enabled=false;await clearData();updateControls();return false;}
    try { window.ApexWorkspaceStorage.local.setItem(preferenceKey(ctx),value ? '1' : '0'); }
    catch (_) { failure('This browser cannot save a trusted-device preference. Online lookups remain available.'); enabled=false; updateControls(); return false; }
    enabled = Boolean(value); storageFailed=false; storageMessage='';
    if (!enabled) await clearData();
    else { databaseFlight=null; await retainOnly(ctx); }
    updateControls(); return enabled && !storageFailed;
  }
  async function usage() {
    if (!context || !enabled || storageFailed) return {queries:0,bytes:0};
    return await storage((store,done) => { const req=store.getAll(null,MAX_QUERIES+1);
      req.onsuccess=()=>{const rows=(req.result||[]).filter(row=>row.partition===partition(context));done({queries:rows.length,bytes:rows.reduce((n,row)=>n+Number(row.bytes||0),0)});}; }) || {queries:0,bytes:0};
  }
  function updateControls() {
    const checkbox=document.getElementById('browserCacheTrusted'),status=document.getElementById('browserCacheStatus');
    if (checkbox) {checkbox.checked=enabled;checkbox.disabled=!context || context.enabled===false || context.available===false;}
    if (!status) return;
    if (!context) status.textContent='Checking the current session and permissions…';
    else if (storageFailed) status.textContent=storageMessage;
    else if (!enabled) status.textContent='Private lookup storage is off on this browser. The ERP uses current online lookups.';
    else status.textContent='Enabled for this account on this browser. Saved lookups are checked online before use.';
  }
  async function refreshVisible() {
    if (endingSession || document.visibilityState==='hidden' || Date.now()-lastRefresh<1000) return;
    lastRefresh=Date.now();
    // Clear open cached options first. They must not remain selectable during a
    // new permission check after an account/role change in another browser tab.
    event('apex:lookup-cache-revalidating');
    try {await getContext();event('apex:lookup-cache-refresh');}
    catch (_) {event('apex:lookup-cache-invalidated',{reason:'connection'});}
  }
  channel?.addEventListener('message',message=>{
    if (message.data?.type==='clear') {enabled=false;void clearData(false);}
    if (message.data?.type==='logout') {endingSession=true;enabled=false;void clearData(false);}
    if (message.data?.type==='invalidate') void invalidate(message.data.datasets||[],false);
  });
  window.addEventListener('focus',refreshVisible);
  document.addEventListener('visibilitychange',()=>{
    if(document.visibilityState==='visible') void refreshVisible();
    else event('apex:lookup-cache-revalidating');
  });
  window.addEventListener('online',refreshVisible);
  window.addEventListener('offline',()=>event('apex:lookup-cache-invalidated',{reason:'connection'}));
  window.addEventListener('apex:business-saved',ev=>{if(Array.isArray(ev.detail?.lookupDatasets)) void invalidate(ev.detail.lookupDatasets);});
  window.addEventListener('apex:workspace-access-revoked',ev=>{
    if (ev.detail?.workspace && ev.detail.workspace !== workspace) return;
    // Notification polling may discover revocation before another lookup.
    // Invalidate outstanding reads and purge immediately without waiting for
    // this cache's next context request. Do not emit the same event again.
    context=null;enabled=false;epoch+=1;
    event('apex:lookup-cache-invalidated',{reason:'authorization'});
    void clearData(false);
  });
  window.addEventListener('apex:workspace-transition-start',()=>{
    // Clear currently displayed private options before the destination shell
    // starts. A cancelled confirmation never emits this event.
    context=null;enabled=false;epoch+=1;
    event('apex:lookup-cache-invalidated',{reason:'workspace'});
    void clearData(false);
  });
  window.addEventListener('apex:workspace-transition-return',()=>{
    context=null;contextFlight=null;lastRefresh=0;
    void refreshVisible();
  });
  document.addEventListener('submit',ev=>{
    const form=ev.target;
    if(!(form instanceof HTMLFormElement) || new URL(form.action,location.href).pathname!==logoutPath || form.dataset.cacheLogoutReady==='1') return;
    ev.preventDefault();endingSession=true;enabled=false;epoch+=1;
    event('apex:lookup-cache-invalidated',{reason:'logout'});announce({type:'logout'});
    // Logout continues even when browser storage is blocked. The server also
    // supplies Clear-Site-Data, and a later login cannot read the old partition.
    Promise.race([clearData(false),new Promise(resolve=>setTimeout(resolve,1400))]).finally(()=>{
      form.dataset.cacheLogoutReady='1';HTMLFormElement.prototype.submit.call(form);
    });
  },true);
  async function boot() {
    document.getElementById('browserCacheTrusted')?.addEventListener('change',async ev=>{
      const input=ev.target;input.disabled=true;
      try{await setEnabled(input.checked);}catch(error){const status=document.getElementById('browserCacheStatus');if(status)status.textContent=error.message;}
      finally{updateControls();}
    });
    document.getElementById('browserCacheClear')?.addEventListener('click',async()=>{
      await clearData();const status=document.getElementById('browserCacheStatus');if(status)status.textContent='Saved lookup data cleared. Your server-stored table layouts are unchanged.';
    });
    try{await getContext();}catch(error){const status=document.getElementById('browserCacheStatus');if(status)status.textContent='Lookup caching is unavailable. Normal online ERP access remains available.';}
  }
  window.ApexBrowserCache=Object.freeze({lookup,getContext,setEnabled,clear:clearData,invalidate,usage,
    diagnostics:()=>({...stats,enabled,storageFailed,schema:context?.schema,partition:context?partition(context):null,
      bounds:{max_queries:MAX_QUERIES,max_bytes:MAX_BYTES,max_age_hours:24}})});
  if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',boot,{once:true});else void boot();
})();

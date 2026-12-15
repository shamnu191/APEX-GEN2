/* APEX centralized trusted-device business cache, build 0311.
 * IndexedDB contains authorized read-only query windows. Every reuse first checks
 * the live authorization context. PostgreSQL transactions remain authoritative.
 * Only explicitly registered read policies can be persisted; writes are never
 * queued or replayed. No credentials, tokens or unknown responses are stored. */
(() => {
  'use strict';
  if (window.ApexBrowserCache) return;
  const config = window.APEX_BROWSER_CACHE_CONFIG || {};
  const workspace = config.workspace || document.documentElement.dataset.workspace || 'healthcare';
  const sessionUrl = config.sessionUrl || '/ui/browser-cache/session';
  const lookupBase = config.lookupBase || '/ui/browser-cache/lookup/';
  const logoutPath = config.logoutPath || '/auth/logout';
  const DB_NAME = 'apex-gen2-approved-lookups', DB_VERSION = 2;
  const CAPACITIES_MB = Object.freeze([10,25,50,100,250,500,1024,2048,5120,10240]);
  const DEFAULT_MB = 10240, MAX_AGE = 24 * 60 * 60 * 1000;
  const nativeFetch = window.fetch.bind(window);
  const lifecycle = new AbortController();
  const listen=(target,name,fn,options={})=>target.addEventListener(name,fn,{...(typeof options==='boolean'?{capture:options}:options),signal:lifecycle.signal});
  let contextETag='',contextTokenUpdatedAt=0;
  let capacityMB = DEFAULT_MB, effectiveBytes = DEFAULT_MB * 1024 * 1024, capacityOwner=null, deviceBytes=DEFAULT_MB*1048576;
  const DEVICE_CAPACITY_KEY = 'apex.business-cache.device-capacity.v1';
  const EVICTION_BATCH = 128;
  let quotaCheckedAt=0, browserQuota=null, browserUsage=null, pressureBytes=null, pressureUntil=0, quotaFlight=null;
  let controlFlight = null, retainedPartition = null;
  const businessPending = new Map();
  const sensitiveFields = new Set(['password','password_hash','temporary_password','temp_password','secret','secret_key',
    'client_secret','private_key','access_token','refresh_token','id_token','csrf_token','session_token','api_key',
    'authorization','cookie','credentials','smtp_password','encrypted_password','password_salt','reset_token']);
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
  const stats = {transientRetries:0,businessReads:0,businessHits:0,businessMisses:0,businessDeltas:0,businessNotModified:0,evictions:0,lookups:0, cacheReuses:0, snapshots:0, deltas:0, notModified:0, shared:0,
    liveRequests:0, onlineFallbacks:0, storageFailures:0, responseBytes:0};
  try { channel = new BroadcastChannel('apex-gen2-lookup-cache'); } catch (_) {}
  const event = (name, detail = {}) => window.dispatchEvent(new CustomEvent(name, {detail}));
  const announce = (detail) => { try { channel?.postMessage(detail); } catch (_) {} };
  const copy = value => JSON.parse(JSON.stringify(value));
  const partition = ctx => JSON.stringify([String(ctx.deployment),String(ctx.user_id),String(ctx.workspace),String(ctx.schema),
    String(ctx.dataset_version),String(ctx.scope)]);
  // Only allowlisted, scoped reads can share the underlying transfer. Each
  // subscriber can leave independently. No completed response is cached here.
  const directReads=new Map();
  const abortError=()=>new DOMException('Read cancelled.','AbortError');
  function shareRead(map,key,signal,start) {
    if(signal?.aborted)return Promise.reject(abortError());
    let slot=map.get(key);
    if(!slot){
      const controller=new AbortController();
      slot={controller,users:0};
      map.set(key,slot);
      slot.task=Promise.resolve().then(()=>start(controller.signal)).finally(()=>{
        if(map.get(key)===slot)map.delete(key);
      });
    }else stats.shared++;
    slot.users++;
    return new Promise((resolve,reject)=>{
      let done=false;
      const finish=(fn,value)=>{
        if(done)return;
        done=true;signal?.removeEventListener('abort',leave);
        if(--slot.users===0&&map.get(key)===slot){
          map.delete(key);slot.controller.abort();
        }
        fn(value);
      };
      const leave=()=>finish(reject,abortError());
      signal?.addEventListener('abort',leave,{once:true});
      slot.task.then(value=>finish(resolve,value),error=>finish(reject,error));
    });
  }
  function stopReads(){
    for(const map of [directReads,businessPending]){
      for(const slot of map.values())slot.controller.abort();
      map.clear();
    }
  }
  for(const name of ['pagehide','apex:workspace-transition-start','apex:workspace-access-revoked'])
    listen(window,name,stopReads);
  lifecycle.signal.addEventListener('abort',stopReads,{once:true});
  async function networkFetch(input,options={}){
    const url=new URL(input instanceof Request?input.url:input,location.href);
    const headers=new Headers(options.headers);
    const method=String(options.method||'GET').toUpperCase();
    const registered=headers.has('X-APEX-Business-Read');
    const safe=registered||headers.get('X-APEX-Preview')==='record'||url.searchParams.get('_facets')==='1'||
      /\/(?:notifications\/api\/count|my-profile\/quick-modules-(?:state|revision)|ui\/browser-cache\/(?:session|revisions|lookup\/[\w-]+)|home\/(?:display-preferences|widget\/data)|(?:table-layouts|table-customization)\/(?:config|state))\/?$/.test(url.pathname);
    if(input instanceof Request||!safe||method!=='GET'||url.origin!==location.origin||
       options.body!=null||headers.has('Authorization')||options.keepalive)return nativeFetch(input,options);
    const start=epoch;
    const attempt=async signal=>{
      for(let i=0;i<2;i++){
        if(signal?.aborted||endingSession||start!==epoch)throw abortError();
        try{
          const response=await nativeFetch(input,{...options,signal});
          if(![502,503,504].includes(response.status)||i||response.headers.has('Retry-After')||
             response.redirected||document.hidden||response.headers.get('X-APEX-Retry')==='never')return response;
          await response.body?.cancel().catch(()=>{});
        }catch(error){
          if(i||!(error instanceof TypeError)||options.redirect==='error'||signal?.aborted||
             navigator.onLine===false||document.hidden)throw error;
        }
        stats.transientRetries++;
        await new Promise(resolve=>setTimeout(resolve,140+Math.floor(Math.random()*100)));
      }
    };
    if(registered)return attempt(options.signal);
    const key=JSON.stringify([workspace,start,context?partition(context):'',url.href,
      [...headers],options.credentials,options.redirect,options.cache,options.mode]);
    const response=await shareRead(directReads,key,options.signal,attempt);
    if(start!==epoch||endingSession||options.signal?.aborted)throw abortError();
    return response.clone();
  }
  const ownerKey = ctx => JSON.stringify([String(ctx.deployment_family||ctx.deployment),String(ctx.shared_user_id||ctx.user_id)]);
  const preferenceKey = ctx => `apex.lookup-cache.trusted.${encodeURIComponent(ctx.deployment)}.${ctx.user_id}`;
  const trusted = ctx => {
    if (!ctx || ctx.enabled === false || ctx.available === false) return false;
    try { return window.ApexWorkspaceStorage.local.getItem(preferenceKey(ctx)) === '1'; } catch (_) { return false; }
  };
  function failure(message) {
    storageFailed = true; navigationHint(false);storageMessage = message || 'Browser storage is unavailable. Current online ERP records remain available.';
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
          // Cache schema upgrades discard only replaceable local snapshots.
          if (db.objectStoreNames.contains('windows')) db.deleteObjectStore('windows');
          if (db.objectStoreNames.contains('metadata')) db.deleteObjectStore('metadata');
          if (db.objectStoreNames.contains('accounting')) db.deleteObjectStore('accounting');
          db.createObjectStore('accounting', {keyPath:'key'});
          const windows = db.createObjectStore('windows', {keyPath:'key'});
          windows.createIndex('partition', 'partition');
          const metadata = db.createObjectStore('metadata', {keyPath:'key'});
          metadata.createIndex('partition','partition');
          metadata.createIndex('dataset','dataset');
          metadata.createIndex('accessed','accessed');
        };
        request.onsuccess = () => {
          const db = request.result;
          if (!db.objectStoreNames.contains('windows') || !db.objectStoreNames.contains('metadata') || !db.objectStoreNames.contains('accounting')) {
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
  async function storage(action, write = false, allowQuota = false) {
    const db = await dbOpen();
    if (!db) return null;
    return new Promise(resolve => {
      let tx, value = null, settled = false;
      const finish = result => { if (settled) return; settled = true; clearTimeout(timer); resolve(result); };
      const timer = setTimeout(() => { try { tx?.abort(); } catch (_) {} failure(); finish(null); }, 1200);
      try {
        tx = db.transaction(['windows','metadata','accounting'], write ? 'readwrite' : 'readonly');
        tx.oncomplete = () => finish(value);
        tx.onabort = () => {
          if(allowQuota && tx.error?.name==='QuotaExceededError'){finish({quotaExceeded:true});return;}
          failure();finish(null);
        };
        tx.onerror = () => {}; // The abort event reports the transaction outcome once.
        action(tx.objectStore('windows'), result => { value = result; }, tx.objectStore('metadata'),tx.objectStore('accounting')); 
      } catch (_) { failure(); finish(null); }
    });
  }
  const readWindow = key => storage((store, done) => { const req = store.get(key); req.onsuccess = () => done(req.result || null); });
  async function sweep(predicate) {
    let after=null, removed=0, more=true;
    while(more && !storageFailed){
      const batch=await storage((store,done,metadata,accounting)=>{
        const totals=accounting.get('total');
        totals.onsuccess=()=>{
          const total=totals.result||{key:'total',bytes:0,queries:0};
          let count=0, scanned=0, last=after;
          const req=metadata.openCursor(after===null?null:IDBKeyRange.lowerBound(after,true));
          req.onsuccess=()=>{const cursor=req.result;
            if(!cursor || scanned===EVICTION_BATCH){accounting.put(total);done({more:!!cursor,after:last,count});return;}
            last=cursor.key;scanned++;
            if(predicate(cursor.value)){
              total.bytes=Math.max(0,total.bytes-(Number(cursor.value.bytes)||0));total.queries=Math.max(0,total.queries-1);
              store.delete(cursor.key);cursor.delete();count++;
            }
            cursor.continue();
          };
        };
      },true);
      if(!batch)return removed;
      removed+=batch.count;after=batch.after;more=batch.more;
      if(more)await new Promise(resolve=>setTimeout(resolve,0));
    }
    return removed;
  }
  async function retainOnly(ctx) {
    const active = partition(ctx);
    if (retainedPartition === active) return;
    await sweep(row => row.owner!==ownerKey(ctx) || (row.workspace===ctx.workspace && row.partition!==active) || Date.now()-Number(row.validatedAt||0)>MAX_AGE);
    retainedPartition = active;
  }
  async function metadataUsage() {
    return await storage((_store,done,_metadata,accounting) => {
      const req=accounting.get('total');req.onsuccess=()=>done({bytes:req.result?.bytes||0,queries:req.result?.queries||0});
    }) || {queries:0,bytes:0};
  }
  async function trimToLimit(limit=effectiveBytes) {
    limit=Math.max(0,limit);
    let more=true, bytes=0;
    while(more && !storageFailed){
      const batch=await storage((store,done,metadata,accounting)=>{
        const req=accounting.get('total');
        req.onsuccess=()=>{
          const total=req.result||{key:'total',bytes:0,queries:0};
          if(total.bytes<=limit){done({bytes:total.bytes,more:false});return;}
          let count=0;
          const oldest=metadata.index('accessed').openCursor();
          oldest.onsuccess=()=>{const item=oldest.result;
            if(!item || total.bytes<=limit || count===EVICTION_BATCH){
              accounting.put(total);done({bytes:total.bytes,more:!!item&&total.bytes>limit});return;
            }
            total.bytes=Math.max(0,total.bytes-(Number(item.value.bytes)||0));total.queries=Math.max(0,total.queries-1);
            store.delete(item.primaryKey);item.delete();stats.evictions++;count++;item.continue();
          };
        };
      },true);
      if(!batch)return null;
      bytes=batch.bytes;more=batch.more;
      if(more)await new Promise(resolve=>setTimeout(resolve,0));
    }
    return bytes;
  }
  async function touchWindow(row) {
    await storage((_store,done,metadata)=>{
      const req=metadata.get(row.key);req.onsuccess=()=>{
        if(req.result){metadata.put({...req.result,accessed:Date.now(),validatedAt:row.validatedAt});}done(true);
      };
    },true);
  }
  const sizePreferenceKey=ctx=>`apex.business-cache.capacity.${encodeURIComponent(ownerKey(ctx))}`;
  function loadCapacity(ctx) {
    const previous=capacityMB,owner=ownerKey(ctx);
    try {
      // The old owner preference is shared by both workspace identities. Keep
      // a deliberate smaller choice on upgrade. Defaults were never persisted.
      const saved=window.localStorage.getItem(DEVICE_CAPACITY_KEY);
      const legacy=Number(window.localStorage.getItem(sizePreferenceKey(ctx)));
      const choice=Number(saved);
      capacityMB=CAPACITIES_MB.includes(legacy)?legacy:CAPACITIES_MB.includes(choice)?choice:DEFAULT_MB;
      deviceBytes=(CAPACITIES_MB.includes(choice)?choice:capacityMB)*1048576;
      if(saved===null && CAPACITIES_MB.includes(legacy))window.localStorage.setItem(DEVICE_CAPACITY_KEY,String(legacy));
    } catch (_) {capacityMB=DEFAULT_MB;deviceBytes=DEFAULT_MB*1048576;}
    if(owner!==capacityOwner || previous!==capacityMB){effectiveBytes=Math.min(deviceBytes,capacityMB*1024*1024);quotaCheckedAt=0;pressureBytes=null;}
    capacityOwner=owner;
  }
  async function respectQuota(force=false) {
    if(quotaFlight)return quotaFlight;
    if(!force && Date.now()-quotaCheckedAt<30000)return effectiveBytes;
    quotaFlight=(async()=>{
      let budget=Math.min(deviceBytes,capacityMB*1024*1024);
      if(Date.now()>=pressureUntil)pressureBytes=null;
      try {
        if(navigator.storage?.estimate){
          const estimate=await navigator.storage.estimate(),current=await metadataUsage();
          if(Number.isFinite(estimate.quota) && Number.isFinite(estimate.usage)){
            browserQuota=estimate.quota;browserUsage=estimate.usage;
            budget=Math.min(budget,Math.max(0,Math.floor((estimate.quota-estimate.usage+current.bytes)*0.9)));
          }
        }
      }catch(_){/* Quota exceptions still preserve the live-data response. */}
      effectiveBytes=Math.min(budget,pressureBytes??budget);quotaCheckedAt=Date.now();return effectiveBytes;
    })().finally(()=>{quotaFlight=null;});
    return quotaFlight;
  }
  async function windowChecksum(row) {
    // A signed server cursor describes the server's former window, not whatever
    // IndexedDB currently holds. Verify the complete local snapshot before using
    // that cursor; otherwise a missing/edited row could wrongly survive a 304.
    try {
      if(!window.crypto?.subtle)throw Error('WebCrypto unavailable');
      const value=JSON.stringify([row.key,row.partition,row.dataset,row.records,row.meta,row.payload,row.headers,row.cursor,row.etag,row.validatedAt,row.policySchema]);
      const digest=await window.crypto.subtle.digest('SHA-256',new TextEncoder().encode(value));
      return Array.from(new Uint8Array(digest),byte=>byte.toString(16).padStart(2,'0')).join('');
    }catch(_){failure('Private lookup integrity checks are unavailable in this browser. Current online lookups remain available.');return null;}
  }
  async function writeWindow(row, ctx, expectedEpoch, expectedDatasetEpoch) {
    if (!enabled || storageFailed || expectedEpoch !== epoch || expectedDatasetEpoch!==(datasetEpochs.get(row.dataset)||0) || endingSession || partition(ctx) !== partition(context || {})) return;
    row.checksum=await windowChecksum(row);
    if(!row.checksum || expectedEpoch!==epoch || expectedDatasetEpoch!==(datasetEpochs.get(row.dataset)||0) || endingSession)return;
    row.bytes = new TextEncoder().encode(JSON.stringify(row)).length;
    await respectQuota();
    if (row.bytes > Math.min(effectiveBytes,8*1024*1024)) return;
    const save=async()=>{
      // Evict before writing. The final transaction independently checks the
      // single origin accounting row, so concurrent tabs cannot overspend it.
      await trimToLimit(Math.max(0,effectiveBytes-row.bytes));
      return storage((store, done, metadata, accounting) => {
        if(expectedEpoch!==epoch || expectedDatasetEpoch!==(datasetEpochs.get(row.dataset)||0) || endingSession || !enabled){done(false);return;}
        const prior=metadata.get(row.key);
        prior.onsuccess=()=>{
          const amount=accounting.get('total');
          amount.onsuccess=()=>{
            const total=amount.result||{key:'total',bytes:0,queries:0};
            const bytes=Math.max(0,total.bytes-(Number(prior.result?.bytes)||0))+row.bytes;
            let currentBudget=effectiveBytes;
            try{const size=Number(localStorage.getItem(DEVICE_CAPACITY_KEY));if(CAPACITIES_MB.includes(size))currentBudget=Math.min(currentBudget,size*1048576);}catch(_){}
            if(bytes>currentBudget){done(false);return;}
            total.bytes=bytes;if(!prior.result)total.queries++;
            store.put(row);metadata.put({key:row.key,partition:row.partition,owner:ownerKey(ctx),workspace:ctx.workspace,deployment:String(ctx.deployment),dataset:row.dataset,bytes:row.bytes,
              accessed:row.accessed,validatedAt:row.validatedAt});accounting.put(total);done(true);
          };
        };
      },true,true);
    };
    let result=await save();
    if(result?.quotaExceeded){
      // A stale browser estimate can overstate free storage. Free a bounded
      // share, retry once, and continue with the already received live result.
      const current=await metadataUsage();
      pressureBytes=Math.max(0,Math.min(effectiveBytes,Math.floor(current.bytes*0.75)));pressureUntil=Date.now()+60000;
      await respectQuota(true);await trimToLimit();stats.onlineFallbacks++;
      if(row.bytes<=effectiveBytes)result=await save();
      if(result?.quotaExceeded)storageMessage='Browser storage is full. New data is read online until space is available.';
    }
    updateControls();
  }
  function normalizeContext(data) {
    if (!data || data.ok === false || !/^\d+$/.test(String(data.user_id || '')) ||
        !data.deployment || !data.scope || !['healthcare','life'].includes(data.workspace) || data.workspace!==workspace || data.schema == null || data.dataset_version == null ||
        !Array.isArray(data.allowed_datasets)) throw Error('Lookup authorization could not be verified.');
    if(Object.hasOwn(data,'allowed_business_datasets') && (!Array.isArray(data.allowed_business_datasets) || data.allowed_business_datasets.some(name=>typeof name!=='string')))
      throw Error('The business-cache authorization catalog was invalid.');
    return {...data, user_id:String(data.user_id), allowed_datasets:data.allowed_datasets.filter(name => typeof name==='string')};
  }
  function requestError(message, status) { const error = Error(message); error.status = status; return error; }
  async function fetchBounded(url, headers = {}) {
    const controller = new AbortController(), timer = setTimeout(() => controller.abort(), 7000);
    try {
      const response = await networkFetch(url, {credentials:'same-origin',cache:'no-store',erpSkipLoading:true,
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
        const {data,response} = await fetchBounded(sessionUrl,context&&contextETag?{'If-None-Match':contextETag}:{});
        if(response.status===304 && !context)throw requestError('The cache authorization context must be refreshed.',409);
        const next=response.status===304?context:normalizeContext(data);
        contextETag=response.headers.get('ETag')||'';
        if(response.status!==304)contextTokenUpdatedAt=Date.now();
        if (endingSession || startEpoch !== epoch) throw requestError('Lookup authorization changed. Search again.',409);
        const changed = context && partition(context) !== partition(next);
        if (changed) { epoch += 1; event('apex:lookup-cache-invalidated', {reason:'authorization'}); }
        context = next; enabled = trusted(next); loadCapacity(next);navigationHint(enabled&&!storageFailed);
        // Purge foreign shared identities and obsolete current-workspace grants.
        // Other authorized workspace snapshots remain dormant until reverified.
        await retainOnly(next);
        if(enabled)await respectQuota();
        if (!enabled) await sweep(row=>next.enabled===false || row.workspace===next.workspace);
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
      // The lazy context only locates a private partition. It never grants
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
  function policyList(raw) {
    if(Array.isArray(raw))return raw;
    if(raw && typeof raw==='object')return Object.entries(raw).map(([key,value])=>({...value,dataset:value?.dataset||key}));
    return [];
  }
  function businessPolicies(authorized=false) {
    const current=context?.business_policies||context?.business_datasets;
    const declared=config.businessPolicies||config.business_policies||[];
    let raw;
    if(context && Object.hasOwn(context,'allowed_business_datasets')){
      // Routing/shape metadata is already embedded by the verified application
      // page. Only this live in-memory allowlist authorizes its use. An empty
      // list denies every business cache policy; never fall back to public data.
      const allowed=new Set(Array.isArray(context.allowed_business_datasets)?context.allowed_business_datasets:[]);
      raw=policyList(declared).filter(policy=>allowed.has(policy?.dataset||policy?.key));
    }else raw=authorized?current:(current||declared);
    return policyList(raw).filter(value=>value && typeof(value.dataset||value.key)==='string').map(value=>({
      ...value,dataset:value.dataset||value.key,schema:String(value.schema||'0304.1'),
      methods:(value.methods||['GET']).map(method=>String(method).toUpperCase()),
      max_bytes:Math.min(8*1024*1024,Math.max(1024,Number(value.max_bytes)||2*1024*1024))
    }));
  }
  function findPolicy(url,method='GET',authorized=false) {
    if(url.origin!==location.origin || url.username || url.password)return null;
    if(url.pathname===new URL(sessionUrl,location.href).pathname || url.pathname.startsWith(new URL(lookupBase,location.href).pathname))return null;
    for(const policy of businessPolicies(authorized)){
      if(!policy.methods.includes(method))continue;
      let patterns=policy.patterns||policy.endpoints||[policy.pattern||policy.path_regex||policy.path];
      if(!Array.isArray(patterns))patterns=[patterns];
      for(const entry of patterns){
        const source=typeof entry==='string'?entry:(entry?.pattern||entry?.path_regex||entry?.path);
        if(!source || (entry?.methods && !entry.methods.includes(method)))continue;
        try {if(new RegExp(source).test(url.pathname))return policy;}catch(_){/* Invalid policy cannot approve a response. */}
      }
    }
    return null;
  }
  const utf8Size=value=>new TextEncoder().encode(typeof value==='string'?value:JSON.stringify(value)).length;
  function plainObject(value){return value!==null && typeof value==='object' && !Array.isArray(value);}
  function safeBusinessPayload(value,depth=0,budget={count:0}) {
    if(depth>32 || ++budget.count>100000)throw Error('This response is too complex for local persistence.');
    if(value===null || ['string','boolean'].includes(typeof value))return;
    if(typeof value==='number'){if(!Number.isFinite(value))throw Error('A non-finite value cannot be cached.');return;}
    if(Array.isArray(value)){for(const item of value)safeBusinessPayload(item,depth+1,budget);return;}
    if(!plainObject(value))throw Error('Unsupported business response value.');
    for(const [key,entry] of Object.entries(value)){
      if(['__proto__','constructor','prototype'].includes(key) || sensitiveFields.has(key.toLowerCase()))throw Error('Sensitive or unsupported fields are excluded from local persistence.');
      if((key==='id' || key.endsWith('_id')) && typeof entry==='number' && !Number.isSafeInteger(entry))throw Error('Business identities must preserve BIGINT precision.');
      safeBusinessPayload(entry,depth+1,budget);
    }
  }
  function stableId(row) {
    const id=row?.id;
    if(typeof id==='number' && !Number.isSafeInteger(id))throw Error('A business identity lost precision.');
    if(!/^[1-9]\d{0,18}$/.test(String(id||'')))throw Error('A synchronized record needs its permanent identity.');
    return String(id);
  }
  function pointer(root,path) {
    if(path==='')return root;
    if(typeof path!=='string' || !path.startsWith('/'))throw Error('Invalid synchronized record path.');
    return path.slice(1).split('/').reduce((node,key)=>{
      key=key.replace(/~1/g,'/').replace(/~0/g,'~');
      if(['__proto__','constructor','prototype'].includes(key))throw Error('Invalid synchronized record path.');
      return node?.[key];
    },root);
  }
  function applyBusinessDelta(delta,row) {
    if(!row || delta.base!==row.etag || !plainObject(delta.windows))throw Error('The synchronized base must be refreshed.');
    let count=0;const windows=new Map();
    for(const [path,change] of Object.entries(delta.windows)){
      const old=pointer(row.payload,path);
      if(!Array.isArray(change.records)||!Array.isArray(change.order)||!Array.isArray(change.removed))throw Error('The synchronized record window is incomplete.');
      const rows=new Map((Array.isArray(old)?old:[]).map(value=>[stableId(value),value]));
      for(const id of change.removed)rows.delete(String(id));
      for(const value of change.records)rows.set(stableId(value),value);
      const order=change.order.map(String);count+=order.length;
      if(count>500 || new Set(order).size!==order.length || order.some(id=>!rows.has(id)))throw Error('The synchronized record order is incomplete.');
      windows.set(path,order.map(id=>rows.get(id)));
    }
    const hydrate=value=>{
      if(Array.isArray(value))return value.map(hydrate);
      if(plainObject(value)){
        if(Object.keys(value).length===1 && typeof value.__apex_window__==='string'){
          if(!windows.has(value.__apex_window__))throw Error('A synchronized window is missing.');
          return windows.get(value.__apex_window__);
        }
        const result={};for(const [key,child] of Object.entries(value)){
          if(['__proto__','constructor','prototype'].includes(key))throw Error('Invalid synchronized metadata.');result[key]=hydrate(child);
        }return result;
      }return value;
    };
    const payload=hydrate(delta.skeleton);safeBusinessPayload(payload);return payload;
  }
  function approvedHeaders(response,ctx,policy) {
    const h=response.headers;
    const allowed=['safe','1','approved'].includes(h.get('X-APEX-Business-Cache'));
    const ds=h.get('X-APEX-Business-Dataset');
    const scope=h.get('X-APEX-Business-Scope')||h.get('X-APEX-Lookup-Scope');
    const schema=h.get('X-APEX-Cache-Schema');
    return allowed && ds===policy.dataset && scope===String(ctx.scope) && schema===String(ctx.schema) && h.get('X-APEX-Workspace')===String(ctx.workspace);
  }
  function responseHeaders(response) {
    const saved={};
    for(const key of ['Content-Type','ETag','X-APEX-Business-Cache','X-APEX-Business-Dataset','X-APEX-Business-Scope',
      'X-APEX-Lookup-Scope','X-APEX-Cache-Schema','X-APEX-Workspace','X-APEX-Business-Cursor','X-APEX-Business-Revision']){
      const value=response.headers.get(key);if(value!==null)saved[key]=value;
    }
    return saved;
  }
  function hydratedHTML(text,ctx) {
    if(!text.includes('__APEX_CURRENT_CSRF_TOKEN__'))return text;
    if(typeof ctx.csrf_token!=='string')throw Error('The current page authorization token must be refreshed.');
    const token=ctx.csrf_token.replace(/[&<>"']/g,character=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[character]));
    return text.split('__APEX_CURRENT_CSRF_TOKEN__').join(token);
  }
  function hydratedJSONText(text,ctx) {
    if(!text.includes('__APEX_CURRENT_CSRF_TOKEN__'))return text;
    if(typeof ctx.csrf_token!=='string')throw Error('The current page authorization token must be refreshed.');
    return text.split('__APEX_CURRENT_CSRF_TOKEN__').join(JSON.stringify(ctx.csrf_token).slice(1,-1));
  }
  async function hydrationContext(ctx,payload) {
    if(JSON.stringify(payload).includes('__APEX_CURRENT_CSRF_TOKEN__') && Date.now()-contextTokenUpdatedAt>300000){
      const next=await getContext();
      if(endingSession || partition(next)!==partition(ctx))throw requestError('Permissions changed during this request. Search again.',409);
      return next;
    }
    return ctx;
  }
  async function displayPayload(payload,ctx){
    const current=await hydrationContext(ctx,payload);
    return JSON.parse(hydratedJSONText(JSON.stringify(payload),current));
  }
  async function cachedResponse(row,ctx,state='current') {
    const headers=new Headers(row.headers||{});headers.set('X-APEX-Business-Local',state);
    headers.delete('Content-Length');headers.delete('Content-Encoding');
    const current=await hydrationContext(ctx,row.payload);
    const body=row.format==='html'?hydratedHTML(row.payload,current):hydratedJSONText(JSON.stringify(row.payload),current);
    const response=new Response(body,{status:200,headers});
    try{Object.defineProperty(response,'url',{value:row.url});}catch(_){}
    return response;
  }
  async function validBusinessWindow(row,key,ctx,policy) {
    if(!row || row.key!==key || row.partition!==partition(ctx) || row.dataset!==policy.dataset || row.policySchema!==policy.schema ||
      (policy.format!=='mixed' && row.format!==(policy.format==='html'?'html':'json')) || !row.etag || typeof row.etag!=='string' || row.etag.length>300 ||
      typeof row.cursor!=='string' || row.cursor.length>24000 || Date.now()-Number(row.validatedAt)>MAX_AGE ||
      Number(row.validatedAt)>Date.now()+60000 || !Number.isFinite(Number(row.validatedAt)))return null;
    if(typeof row.checksum!=='string' || await windowChecksum(row)!==row.checksum)return null;
    try{
      if(row.format==='html'){if(typeof row.payload!=='string')return null;}
      else safeBusinessPayload(row.payload);
      if(utf8Size(row.payload)>policy.max_bytes)return null;
    }catch(_){return null;}
    return row;
  }
  function cacheIndicator(state,updatedAt=Date.now()) {
    let node=document.getElementById('apexBusinessCacheSync');
    if(!node){
      const host=document.querySelector('[data-business-cache-status-host], .page-header, main .panel-header, main');
      if(!host)return;
      node=document.createElement('small');node.id='apexBusinessCacheSync';node.className='cell-secondary business-cache-sync';
      node.setAttribute('role','status');node.setAttribute('aria-live','polite');host.appendChild(node);
    }
    node.dataset.state=state;node.textContent=state==='cached'?'Saved records · Checking for changes…':
      state==='syncing'?'Synchronizing records…':state==='error'?'Synchronization unavailable · Reconnect to refresh':
      `Synchronized ${new Date(updatedAt).toLocaleTimeString([], {hour:'2-digit',minute:'2-digit',second:'2-digit'})}`;
    node.title=`Last updated: ${new Date(updatedAt).toLocaleString()}`;
  }
  function authenticationRedirect(response) {
    if(!response.redirected)return false;
    try {const url=new URL(response.url,location.href);
      return url.origin===location.origin && /(?:^|\/)(?:login|logout|sign-in|sign-out)(?:\/|$)/i.test(url.pathname);
    }catch(_){return false;}
  }
  function headerNames(value) {
    if(!value)return [];
    let names;try{names=JSON.parse(value);}catch(_){names=value.split(',').map(name=>name.trim());}
    return Array.isArray(names)?names.filter(name=>typeof name==='string' && name.length<=200).slice(0,200):[];
  }
  async function observeResponse(response,requestMethod='GET') {
    if(authenticationRedirect(response)){
      enabled=false;context=null;await clearData(false);event('apex:workspace-access-revoked',{workspace,status:401});
    }
    if(!['GET','HEAD','OPTIONS'].includes(requestMethod) && new URL(response.url||location.href,location.href).origin===location.origin){
      const names=new Set(response.ok?headerNames(response.headers.get('X-APEX-Business-Invalidated')):[]);
      // This header is emitted only after a database commit. A later-stage
      // error does not undo that commit, so its dependent windows still expire.
      const groups=new Set(headerNames(response.headers.get('X-APEX-Business-Invalidated-Groups')));
      if(groups.size){
        for(const policy of businessPolicies())if(groups.has(policy.dependency_group))names.add(policy.dataset);
      }
      if(names.size){
        await invalidate([...names]);
        if(groups.size)setTimeout(()=>void checkWatchedRevisions(),0);
      }
    }
    return response;
  }
  function throwIfAborted(signal){if(signal?.aborted)throw new DOMException('Request cancelled.','AbortError');}
  async function readBusiness(url,options={}) {
    const response=await fetchBusiness(url,options,true);
    if(!response.ok){let data;try{data=await response.json();}catch(_){}
      throw requestError(data?.error||data?.message||`The request failed (HTTP ${response.status}).`,response.status);}
    if(options.watch)registerWatch(url,options,response);
    return response.json();
  }
  async function fetchBusiness(input,options={},explicit=false) {
    const source=input instanceof Request?input:null;
    const url=new URL(source?source.url:String(input),location.href);
    const method=String(options.method||source?.method||'GET').toUpperCase();
    const publicPolicy=findPolicy(url,method);
    const signal=options.signal||source?.signal;
    const requestHeaders=new Headers(options.headers||source?.headers||{});
    const nativeOptions={...options};
    for(const key of ['onCached','onUpdated','cacheMode','watch'])delete nativeOptions[key];
    const live=()=>networkFetch(input,nativeOptions).then(response=>observeResponse(response,method));
    if(!publicPolicy || (method!=='GET' && !explicit) || requestHeaders.has('Authorization') || options.apexSkipBusinessCache)return live();
    throwIfAborted(signal);stats.businessReads+=1;
    let ctx;
    try{
      // A default read keeps its local body private until the original route
      // performs fresh authorization and validates the exact query receipt.
      // Early preview callbacks additionally require a fresh session context.
      ctx=typeof options.onCached==='function'?await getContext():(contextFlight?await contextFlight:context||await getContext());
    }catch(error){
      if([401,403].includes(error.status))throw error;
      // A failed context never exposes a stored record. The normal route can
      // still return an authorized online result.
      stats.onlineFallbacks+=1;return live();
    }
    const policy=findPolicy(url,method,true);
    if(!policy || !enabled || storageFailed || ctx.enabled===false){stats.onlineFallbacks+=1;return live();}
    throwIfAborted(signal);
    const startEpoch=epoch,startDatasetEpoch=datasetEpochs.get(policy.dataset)||0;
    const checkData=()=>{
      if(endingSession || epoch!==startEpoch || startDatasetEpoch!==(datasetEpochs.get(policy.dataset)||0) || partition(ctx)!==partition(context||{}))
        throw requestError('Authorization or business data changed. Repeat the current search.',409);
    };
    const check=()=>{throwIfAborted(signal);checkData();};
    let body=options.body;
    if(body==null && source && !['GET','HEAD'].includes(method))body=await source.clone().text();
    if(body!=null && typeof body!=='string')return live();
    const normalized=new URL(url);normalized.hash='';normalized.searchParams.sort();
    // Hash the committed scope. Request bodies and CSRF headers are never persisted.
    let scope;
    try{
      const bytes=await crypto.subtle.digest('SHA-256',new TextEncoder().encode(JSON.stringify([method,normalized.href,body||'',policy.schema,['Accept','X-APEX-Preview','X-APEX-Cards-Only','X-APEX-Results','X-Requested-With','X-Invoice-Fragment'].map(key=>requestHeaders.get(key)||'')])));
      scope=Array.from(new Uint8Array(bytes),byte=>byte.toString(16).padStart(2,'0')).join('');
    }catch(_){stats.onlineFallbacks+=1;return live();}
    const key=`${partition(ctx)}\n${policy.dataset}\n${scope}`;
    let row=await validBusinessWindow(await readWindow(key),key,ctx,policy);check();
    if(row){
      stats.businessHits+=1;cacheIndicator('cached',row.validatedAt);
      if(!ctx.requires_window_authorization && !policy.requires_window_authorization && typeof options.onCached==='function'){
        const preview=await displayPayload(row.payload,ctx);check();
        options.onCached(preview,{state:'cached',dataset:policy.dataset,refreshed_at:new Date(row.validatedAt).toISOString()});
      }
    }else stats.businessMisses+=1;
    const execute=async(sharedSignal)=>{
      throwIfAborted(sharedSignal);
      const headers=new Headers(requestHeaders);
      headers.set('X-APEX-Business-Read','1');headers.set('X-APEX-Workspace',workspace);
      headers.set('X-APEX-Business-Scope',String(ctx.scope));
      if(!headers.has('Accept'))headers.set('Accept',policy.format==='html'?'text/html':'application/json');
      if(row?.etag)headers.set('If-None-Match',row.etag);
      if(row?.cursor)headers.set('X-APEX-Business-Cursor',row.cursor);
      const controller=new AbortController();
      const cancel=()=>controller.abort();
      sharedSignal.addEventListener("abort",cancel,{once:true});
      const timer=setTimeout(()=>controller.abort(),Math.min(30000,Math.max(5000,Number(policy.timeout_ms)||15000)));
      const send=()=>networkFetch(url.href,{...nativeOptions,method,body:body||undefined,headers,credentials:'same-origin',cache:'no-store',signal:controller.signal});
      try{
        let response=await send();
        if([401,403].includes(response.status)||authenticationRedirect(response)){
          const status=authenticationRedirect(response)?401:response.status;
          enabled=false;context=null;await clearData(false);
          event('apex:workspace-access-revoked',{workspace,status});throw requestError('Your current session or permissions no longer allow these records.',status);
        }
        if(!approvedHeaders(response,ctx,policy)){
          const scope=response.headers.get('X-APEX-Business-Scope')||response.headers.get('X-APEX-Lookup-Scope');
          if(response.headers.get('X-APEX-Business-Cache')==='safe' && scope && scope!==String(ctx.scope)){
            // The route has authorized a different current context. Purge the
            // prior private partition and verify the new identity before any
            // current response is delivered; never certify it under old grants.
            await clearData(false);context=null;contextETag='';
            const current=await getContext(),currentPolicy=findPolicy(url,method,true);
            if(!currentPolicy || !approvedHeaders(response,current,currentPolicy))throw requestError('Permissions changed during this request. Search again.',409);
            let fresh=response;
            const type=response.headers.get('Content-Type')||'';
            if(type.includes('text/html') || type.includes('application/json')){
              const h=new Headers(response.headers);h.delete('Content-Length');h.delete('Content-Encoding');
              const text=await response.text();
              fresh=new Response(type.includes('text/html')?hydratedHTML(text,current):hydratedJSONText(text,current),{status:response.status,headers:h});
            }
            return {response:fresh,contextChanged:true,contextPartition:partition(current)};
          }
          if(response.status===304){
            headers.delete('If-None-Match');headers.delete('X-APEX-Business-Cursor');
            return {response:await send()};
          }
          return {response};
        }
        checkData();
        if(response.status===304){
          if(!row){headers.delete('If-None-Match');headers.delete('X-APEX-Business-Cursor');response=await send();}
          else{
            stats.businessNotModified+=1;stats.notModified+=1;
            const incoming=responseHeaders(response);
            const next={...row,headers:{...row.headers,...incoming},
              etag:response.headers.get('ETag')||row.etag,
              cursor:response.headers.get('X-APEX-Business-Cursor')||row.cursor,
              validatedAt:Date.now(),accessed:Date.now()};
            // Unrelated source changes can advance a detail receipt without
            // changing this record. Persist its new revision/cursor once so
            // later watches don't repeatedly recheck the same source change.
            const advanced=next.etag!==row.etag || next.cursor!==row.cursor ||
              next.headers['X-APEX-Business-Revision']!==row.headers?.['X-APEX-Business-Revision'];
            if(advanced)await writeWindow(next,ctx,startEpoch,startDatasetEpoch);
            else await touchWindow(next);
            return {row:next};
          }
        }
        if(!response.ok || response.status!==200 || !approvedHeaders(response,ctx,policy))return {response};
        const type=response.headers.get('Content-Type')||'';
        const format=type.includes('text/html')?'html':'json';
        if(policy.format==='html'?!type.includes('text/html'):policy.format==='mixed'?!type.includes('text/html')&&!type.includes('application/json'):!type.includes('application/json'))return {response};
        let text=await response.clone().text();stats.responseBytes+=utf8Size(text);
        if(utf8Size(text)>policy.max_bytes)return {response};
        let payload;
        try{
          payload=format==='html'?text:JSON.parse(text);
          if(payload?.apex_business_delta===1){
            try{payload=applyBusinessDelta(payload,row);stats.businessDeltas+=1;}
            catch(_){
              headers.delete('If-None-Match');headers.delete('X-APEX-Business-Cursor');response=await send();
              if(!response.ok || !approvedHeaders(response,ctx,policy))return {response};
              text=await response.clone().text();stats.responseBytes+=utf8Size(text);
              if(utf8Size(text)>policy.max_bytes)return {response};payload=JSON.parse(text);
              if(payload?.apex_business_delta===1)throw Error('A complete synchronized snapshot is required.');
            }
          }
          if(format!=='html')safeBusinessPayload(payload);
        }catch(error){
          // A policy mismatch does not break the original online read. A delta
          // cannot be handed to an unaware legacy consumer, so fail explicitly.
          if(text.includes('"apex_business_delta"'))throw error;
          return {response};
        }
        const cursor=response.headers.get('X-APEX-Business-Cursor')||'';
        const etag=response.headers.get('ETag')||'';
        if(!etag || cursor.length>24000)return {response};
        const next={key,partition:partition(ctx),dataset:policy.dataset,policySchema:policy.schema,
          payload,format,headers:responseHeaders(response),cursor,etag,
          url:url.href,validatedAt:Date.now(),accessed:Date.now()};
        checkData();await writeWindow(next,ctx,startEpoch,startDatasetEpoch);return {row:next};
      }finally{clearTimeout(timer);sharedSignal.removeEventListener("abort",cancel);}
    };
    try{
      const outcome=await shareRead(businessPending,key+'\n'+startEpoch+'\n'+startDatasetEpoch,signal,execute);
      if(outcome.contextChanged){
        throwIfAborted(signal);
        if(endingSession || partition(context||{})!==outcome.contextPartition)throw requestError('Permissions changed during this request. Search again.',409);
        return outcome.response.clone();
      }
      check();
      if(outcome.row){
        cacheIndicator('current',outcome.row.validatedAt);
        const info={state:'current',dataset:policy.dataset,refreshed_at:new Date(outcome.row.validatedAt).toISOString()};
        if(typeof options.onUpdated==='function'){const fresh=await displayPayload(outcome.row.payload,ctx);check();options.onUpdated(fresh,info);}
        event('apex:business-cache-updated',{url:url.href,dataset:policy.dataset,...info});
        const response=await cachedResponse(outcome.row,ctx);check();return response;
      }
      return outcome.response.clone();
    }catch(error){cacheIndicator('error',row?.validatedAt||Date.now());throw error;}
  }
  // Only server-registered read routes enter the cache. Every mutation travels
  // directly to its existing authoritative transaction service.
  window.fetch=function(input,init){return fetchBusiness(input,init||{},false);};

  const watchedReads=new Map();
  let watchFlight=null;
  function watchKey(url,options){return JSON.stringify([new URL(url,location.href).href,options.method||'GET',options.body||'']);}
  function registerWatch(url,options,response){
    const dataset=response.headers.get('X-APEX-Business-Dataset'),revision=response.headers.get('X-APEX-Business-Revision');
    if(!dataset || !revision || options.signal?.aborted || typeof options.onUpdated!=='function')return;
    const key=watchKey(url,options);
    watchedReads.set(key,{url,options:{...options,onCached:undefined,watch:false},dataset,revision});
    options.signal?.addEventListener('abort',()=>watchedReads.delete(key),{once:true});
  }
  function unwatch(url){
    const resolved=new URL(url,location.href).href;
    for(const [key,entry] of watchedReads)if(new URL(entry.url,location.href).href===resolved)watchedReads.delete(key);
  }
  async function checkWatchedRevisions(){
    if(watchFlight || !watchedReads.size || !enabled || storageFailed || endingSession || document.visibilityState==='hidden' || navigator.onLine===false)return;
    watchFlight=(async()=>{
      const groups=[...new Set([...watchedReads.values()].map(entry=>entry.dataset))];
      for(let offset=0;offset<groups.length;offset+=32){
        const url=new URL(config.revisionsUrl||sessionUrl.replace(/\/session\/?$/,'/revisions'),location.href);
        for(const dataset of groups.slice(offset,offset+32))url.searchParams.append('dataset',dataset);
        const {data}=await fetchBounded(url);
        if(!context || data.scope!==context.scope || data.workspace!==context.workspace || String(data.schema)!==String(context.schema)){
          context=null;enabled=false;await clearData(false);event('apex:business-cache-invalidated',{reason:'authorization'});return;
        }
        const changed=[];
        for(const [key,entry] of watchedReads){
          const revision=data.revisions?.[entry.dataset];
          if(revision==null || String(revision)===entry.revision)continue;
          changed.push(entry.dataset);
          try{
            const response=await fetchBusiness(entry.url,entry.options,true);
            if(response.ok && watchedReads.get(key)===entry){
              const next=response.headers.get('X-APEX-Business-Revision');if(next)entry.revision=next;
            }
          }catch(error){if(error.name!=='AbortError')event('apex:business-cache-sync-error',{dataset:entry.dataset,message:error.message});}
        }
        if(changed.length)event('apex:business-cache-invalidated',{reason:'remote-change',datasets:[...new Set(changed)]});
      }
    })().catch(async error=>{
      if([401,403].includes(error.status)){context=null;enabled=false;await clearData(false);event('apex:workspace-access-revoked',{workspace,status:error.status});}
    }).finally(()=>{watchFlight=null;});
    await watchFlight;
  }
  const watchTimer=window.setInterval(()=>void checkWatchedRevisions(),30000);
  listen(window,'focus',()=>void checkWatchedRevisions());
  listen(document,'visibilitychange',()=>{if(document.visibilityState==='visible')void checkWatchedRevisions();});

  function navigationHint(value) {
    try {
      const path=workspace==='life'?'/life':'/';
      document.cookie=`apex_business_cache_${workspace}=${value?'1':'0'}; Path=${path}; Max-Age=${value?31536000:0}; SameSite=Lax${location.protocol==='https:'?'; Secure':''}`;
    }catch(_){/* A cookie is only a performance hint; it never authorizes data. */}
  }
  async function releaseForNavigation() {
    // Used only by the empty, server-authorized navigation loader. It has no
    // business module globals. The replacement document starts normal scripts
    // once, while the validated IndexedDB windows remain on this trusted device.
    endingSession=true;epoch+=1;enabled=false;lifecycle.abort();
    clearInterval(watchTimer);watchedReads.clear();businessPending.clear();pending.clear();
    try{channel?.close();}catch(_){}
    try{const db=await databaseFlight;db?.close();}catch(_){}
    databaseFlight=null;contextFlight=null;context=null;contextETag='';
    window.fetch=nativeFetch;
    delete window.ApexBrowserCache;
  }
  async function clearData(broadcast = true) {
    epoch += 1;retainedPartition=null;watchedReads.clear();pressureBytes=null;quotaCheckedAt=0;
    event('apex:lookup-cache-invalidated',{reason:'cleared'});
    event('apex:business-cache-invalidated',{reason:'cleared'});
    if (broadcast) announce({type:'clear'});
    if(storageFailed){
      const db=await databaseFlight;try{db?.close();}catch(_){}databaseFlight=null;
      await new Promise(resolve=>{let done=false;const finish=()=>{if(done)return;done=true;clearTimeout(timer);resolve();};const timer=setTimeout(finish,1000);
        try{const req=indexedDB.deleteDatabase(DB_NAME);req.onsuccess=()=>{storageFailed=false;storageMessage='';finish();};req.onerror=req.onblocked=finish;}catch(_){finish();}});
    }else await sweep(() => true);
    updateControls();
  }
  async function invalidate(datasets = [...Object.keys(FIELDS),...businessPolicies().map(policy=>policy.dataset)],broadcast = true,identity = null) {
    const requested=typeof datasets==='string'?[datasets]:Array.isArray(datasets)?datasets:[];
    if(!requested.length)return;
    if(!context){try{await getContext();}catch(_){return;}}
    const active={workspace,owner:ownerKey(context),deployment:String(context.deployment)};
    if(identity && (identity.workspace!==active.workspace || identity.owner!==active.owner || identity.deployment!==active.deployment))return;
    const names = [...new Set(requested.filter(name => typeof name==='string' && (Object.hasOwn(FIELDS,name) || businessPolicies().some(policy=>policy.dataset===name))))];
    if(!names.length)return;
    for(const name of names)datasetEpochs.set(name,(datasetEpochs.get(name)||0)+1);
    for(const queue of [pending,businessPending])for(const key of queue.keys())if(names.some(name=>key.includes(`\n${name}\n`))){queue.get(key)?.controller?.abort();queue.delete(key);}
    await sweep(row=>{
      let deployment=row.deployment;
      if(!deployment){try{deployment=JSON.parse(row.partition)[0];}catch(_){return false;}}
      return row.workspace===active.workspace && row.owner===active.owner && String(deployment)===active.deployment && names.includes(row.dataset);
    });
    event('apex:lookup-cache-invalidated',{reason:'changed',datasets:names});
    event('apex:business-cache-invalidated',{reason:'changed',datasets:names});
    if (broadcast) announce({type:'invalidate',datasets:names,...active});
  }
  async function setEnabled(value) {
    const ctx = await getContext();
    if(value && (ctx.enabled===false || ctx.available===false)){enabled=false;await clearData();updateControls();return false;}
    try { window.ApexWorkspaceStorage.local.setItem(preferenceKey(ctx),value ? '1' : '0'); }
    catch (_) { failure('This browser cannot save a trusted-device preference. Online lookups remain available.'); enabled=false; updateControls(); return false; }
    const hadStorageFailure=storageFailed;
    enabled = Boolean(value);navigationHint(enabled);storageFailed=false; storageMessage='';
    if (!enabled) await clearData();
    else {
      if(hadStorageFailure){databaseFlight=null;retainedPartition=null;}
      if(!await dbOpen()){enabled=false;navigationHint(false);updateControls();return false;}
      await respectQuota(); await retainOnly(ctx);
    }
    updateControls(); return enabled && !storageFailed;
  }
  async function usage() {
    const amounts=(!context || !enabled || storageFailed)?{queries:0,bytes:0}:await metadataUsage();
    if(enabled && !storageFailed)await respectQuota();
    return {...amounts,device_limit_bytes:deviceBytes,browser_quota_bytes:browserQuota,browser_usage_bytes:browserUsage,max_bytes:capacityMB*1024*1024,effective_max_bytes:effectiveBytes,capacity_mb:capacityMB};
  }
  async function setCapacity(value) {
    const choice=Number(value);if(!CAPACITIES_MB.includes(choice))throw Error('Choose an available local cache capacity.');
    const ctx=await getContext();
    try {window.localStorage.setItem(DEVICE_CAPACITY_KEY,String(choice));window.localStorage.setItem(sizePreferenceKey(ctx),String(choice));}
    catch(_){throw Error('This browser cannot save the device cache capacity.');}
    capacityMB=choice;deviceBytes=choice*1048576;pressureBytes=null;await respectQuota(true);announce({type:'capacity',value:choice});await trimToLimit();updateControls();return usage();
  }
  function formatStorage(bytes){return bytes>=1073741824?`${(bytes/1073741824).toFixed(2)} GB`:`${(bytes/1048576).toFixed(2)} MB`;}
  function updateControls() {
    const checkbox=document.getElementById('browserCacheTrusted'),status=document.getElementById('browserCacheStatus');
    const size=document.getElementById('browserCacheCapacity');
    if (checkbox) {checkbox.checked=enabled;checkbox.disabled=!context || context.enabled===false || context.available===false;}
    if(size){size.value=String(capacityMB);size.disabled=!context;}
    if(status){
      if (!context) status.textContent='Checking the current session and permissions…';
      else if (storageFailed) status.textContent=storageMessage;
      else if (!enabled) status.textContent='Local business-data storage is off. APEX uses current online records.';
      else if(storageMessage)status.textContent=storageMessage;
      else status.textContent='Enabled on this trusted device. Cached records are read-only and verified against current authorization.';
    }
    const usageLabel=document.getElementById('browserCacheUsage');
    if(usageLabel && !controlFlight){
      controlFlight=usage().then(data=>{
        usageLabel.textContent=`${formatStorage(data.bytes)} saved · ${formatStorage(data.max_bytes)} configured · ${formatStorage(data.effective_max_bytes)} effective · ${data.queries} saved windows`+
          (data.browser_quota_bytes!==null?` · Browser storage ${formatStorage(data.browser_usage_bytes)} used / ${formatStorage(data.browser_quota_bytes)} quota`:'');
      }).finally(()=>{controlFlight=null;});
    }
  }
  async function capacityChanged(){if(!context)return;loadCapacity(context);pressureBytes=null;await respectQuota(true);await trimToLimit();updateControls();}
  listen(window,'storage',ev=>{if(ev.key===DEVICE_CAPACITY_KEY)void capacityChanged();});
  channel?.addEventListener('message',message=>{
    if(message.data?.type==='capacity')void capacityChanged();
    if (message.data?.type==='clear') {enabled=false;void clearData(false);}
    if (message.data?.type==='logout') {endingSession=true;enabled=false;void clearData(false);}
    if (message.data?.type==='invalidate' && message.data.workspace===workspace) void invalidate(message.data.datasets||[],false,message.data);
  });
  // Every explicit lookup remains server-authorized; focus does not download or repaint results.
  listen(document,'visibilitychange',()=>{
    if(document.visibilityState==='hidden')event('apex:lookup-cache-revalidating');
  });
  listen(window,'offline',()=>event('apex:lookup-cache-invalidated',{reason:'connection'}));
  listen(window,'apex:business-saved',ev=>{const names=[ev.detail?.lookupDatasets,ev.detail?.datasets].flatMap(value=>typeof value==='string'?[value]:Array.isArray(value)?value:[]);if(names.length)void invalidate(names);});
  listen(window,'apex:workspace-access-revoked',ev=>{
    if (ev.detail?.workspace && ev.detail.workspace !== workspace) return;
    // Notification polling may discover revocation before another lookup.
    // Invalidate outstanding reads and purge immediately without waiting for
    // this cache's next context request. Do not emit the same event again.
    context=null;enabled=false;epoch+=1;
    event('apex:lookup-cache-invalidated',{reason:'authorization'});
    void clearData(false);
  });
  listen(window,'apex:workspace-transition-start',()=>{
    // Invalidate the visible source immediately. Dormant windows owned by the
    // same shared login remain isolated and need destination authorization
    // before they can be used. No other workspace data is exposed here.
    context=null;contextETag='';enabled=false;epoch+=1;retainedPartition=null;watchedReads.clear();
    event('apex:lookup-cache-invalidated',{reason:'workspace'});
    event('apex:business-cache-invalidated',{reason:'workspace'});
  });
  listen(window,'apex:workspace-transition-return',()=>{
    context=null;contextFlight=null;lastRefresh=0;
    // The next explicit lookup obtains the destination context.
  });
  listen(document,'submit',ev=>{
    const form=ev.target;
    if(!(form instanceof HTMLFormElement) || new URL(form.getAttribute('action')||location.href,location.href).pathname!==logoutPath || form.dataset.cacheLogoutReady==='1') return;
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
    document.getElementById('browserCacheCapacity')?.addEventListener('change',async ev=>{
      try{await setCapacity(ev.target.value);}catch(error){const status=document.getElementById('browserCacheStatus');if(status)status.textContent=error.message;}
    });
    document.getElementById('browserCacheClear')?.addEventListener('click',async()=>{
      await clearData();const status=document.getElementById('browserCacheStatus');if(status)status.textContent='Saved business data cleared. Your table layouts remain saved in APEX.';
    });
    if(document.getElementById('browserCacheTrusted')){
      try{await getContext();}catch(error){const status=document.getElementById('browserCacheStatus');if(status)status.textContent='Local caching is unavailable. Normal online ERP access remains available.';}
    }
  }
  window.ApexBrowserCache=Object.freeze({lookup,read:readBusiness,fetch:fetchBusiness,unwatch,releaseForNavigation,getContext,setEnabled,setCapacity,clear:clearData,invalidate,usage,
    diagnostics:()=>({...stats,enabled,storageFailed,schema:context?.schema,partition:context?partition(context):null,
      bounds:{max_bytes:capacityMB*1024*1024,effective_max_bytes:effectiveBytes,capacities_mb:CAPACITIES_MB,max_age_hours:24}})});
  if(document.readyState==='loading')listen(document,'DOMContentLoaded',boot,{once:true});else void boot();
})();

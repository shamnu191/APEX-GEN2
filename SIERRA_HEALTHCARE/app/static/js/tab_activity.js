/* One workspace broker per top-level document, one activity gate per live tab.
 * The host stays alive as the selected tab changes or navigates in-place.
 * In a standalone document the broker is local. Never persist feed data. */
(() => {
  'use strict';
  let host = null;
  try { if (parent !== window && parent.ApexTabHost && parent.ApexActionHub) host = parent; } catch (_) {}

  function createBroker({namespace, endpoint, user, workspace}) {
    const subscribers = new Set();
    const hints = new Set();
    let running = true, summary, source, channel, lock, release, retry;
    let queued = false, reading = false;
    const valid = data => data?.ok && String(data.user_id) === user && data.workspace === workspace;
    function notify(fn) {
      for (const receiver of [...subscribers]) {
        try { fn(receiver); }
        catch (error) { console.warn('APEX notification listener unavailable', error.name); }
      }
    }
    function stop() {
      running = false;
      channel?.close();
      source?.close();
      release?.();
      lock?.abort();
      clearTimeout(retry);
      subscribers.clear();
      hints.clear();
      summary = null;
    }
    function revoke(status=403, broadcast=true) {
      if (!running) return;
      if (broadcast) channel?.postMessage({reset:true, status});
      const views = [...subscribers];
      stop();
      for (const view of views) view.revoked(status);
      // Even a route between documents must not keep a revoked workspace visible.
      if (!views.length) location.replace(document.getElementById('apexHostLoading')?.dataset.home || '/');
    }
    function publish(data, force=false, broadcast=true) {
      if (!running) return;
      if (!valid(data)) return revoke();
      const {alerts, adjustments, changed_tasks, cancelled_requests, ...minimal} = data;
      if (!summary || (data.as_of || 0) >= summary.as_of) summary = minimal;
      if (broadcast) channel?.postMessage({data, force});
      notify(view => {
        if(view.active())view.paint(data,force);
        else for(const id of cancelled_requests||[])view.pendingCancellations.add(id);
      });
    }
    function wake(tokens=[]) {
      if (!running) return;
      for (const token of tokens) hints.add(token);
      queued = true;
      if (reading) return;
      clearTimeout(retry);
      retry = setTimeout(refresh,45);
    }
    async function refresh() {
      if (!running || reading || !queued) return;
      reading = true;
      queued = false;
      const batch = Array.from(hints).slice(0,28);
      const headers = {Accept:'application/json','X-APEX-Action-Version':'0337'};
      if (batch.length) headers['X-APEX-Delivery-Events'] = batch.join(',');
      try {
        const response = await fetch(endpoint,{cache:'no-store',headers,erpSkipLoading:true});
        if (!running) return;
        if (response.redirected || [401,403].includes(response.status))
          return revoke(response.redirected ? 401 : response.status);
        if (!response.ok) throw new Error();
        const data = await response.json();
        if (!running) return;
        for (const token of batch) hints.delete(token);
        queued ||= !!hints.size;
        publish(data);
        if (source && source.readyState === EventSource.CLOSED) connect();
      } catch (_) {
        if (running) {
          source?.close();
          retry = setTimeout(connect,3000);
        }
      } finally {
        reading = false;
        if (queued) wake();
      }
    }
    function connect() {
      if (!running) return;
      source?.close();
      const target = new URL(endpoint);
      target.searchParams.set('events','1');
      if (!window.EventSource) { if (!summary) wake(); return; }
      const stream = source = new EventSource(target.href);
      stream.addEventListener('count', event => {
        if (!running || stream !== source) return;
        try {
          publish(JSON.parse(event.data),Boolean(summary));
          if (hints.size) wake();
        } catch (_) { revoke(); }
      });
      stream.addEventListener('wake', event => {
        if (!running || stream !== source) return;
        try { wake(JSON.parse(event.data)); } catch (_) { wake(); }
      });
      stream.onerror = () => {
        if (!running || stream !== source) return;
        notify(view => { if (view.active()) view.settle(); });
        // CONNECTING means the browser is already reconnecting with Last-Event-ID.
        if (stream.readyState === EventSource.CLOSED) wake();
      };
    }
    function start() {
      if (!window.BroadcastChannel || !navigator.locks) { connect(); return; }
      channel = new BroadcastChannel(namespace);
      channel.onmessage = ({data:m}) => {
        if (!running) return;
        if (m?.hello && source && summary) { channel.postMessage({data:summary}); return; }
        if (m?.reset) { revoke(m.status, false); return; }
        if (m?.data) publish(m.data,m.force,false);
      };
      channel.postMessage({hello:true});
      lock = new AbortController();
      navigator.locks.request(namespace,{signal:lock.signal},() => {
        if (!running) return;
        return new Promise(resolve => { release=resolve; connect(); });
      }).catch(() => { if (running) connect(); });
    }
    start();
    return {
      namespace, stop, get running(){return running;},
      join(view) {
        view.pendingCancellations=new Set();
        subscribers.add(view);
        function resume() {
          if (running && summary && view.active()){
            view.paint({...summary,cancelled_requests:[...view.pendingCancellations]},false,true);
            view.pendingCancellations.clear();
          }
        }
        resume();
        return Object.freeze({
          resume, publish, wake, revoke,
          leave() { subscribers.delete(view); }
        });
      }
    };
  }

  if (!host) {
    let broker;
    window.ApexActionHub = Object.freeze({
      join(config,view) {
        if (broker && broker.namespace !== config.namespace) broker.stop();
        if (!broker?.running) broker = createBroker(config);
        return broker.join(view);
      }
    });
    window.addEventListener('pagehide', () => { broker?.stop(); broker = null; });
    return;
  }
  window.ApexActionHub = host.ApexActionHub;
  let active = host.ApexTabHost.isActive?.(window) ?? true;
  const clock = performance.now.bind(performance);
  // Capture native primitives before any module captures them. A logical handle
  // keeps its identity when a native frame/timer is cancelled and re-armed.
  const native = {
    timeout: setTimeout.bind(window), cancel: clearTimeout.bind(window),
    frame: requestAnimationFrame.bind(window), cancelFrame: cancelAnimationFrame.bind(window),
    idle: window.requestIdleCallback?.bind(window), cancelIdle: window.cancelIdleCallback?.bind(window)
  };
  const tasks = new Map();
  let next = 0;
  function stopTask(task) {
    if (task.handle == null) return;
    if (task.kind === 'frame') native.cancelFrame(task.handle);
    else if (task.kind === 'idle') native.cancelIdle(task.handle);
    else {
      native.cancel(task.handle);
      // Do not accumulate missed interval ticks or drain overdue work on activation.
      task.remaining = task.kind === 'interval' ? task.delay : Math.max(0, task.due-clock());
    }
    task.handle = null;
  }
  function arm(task) {
    if (!active || task.handle != null) return;
    function fire(...args) {
      task.handle = null;
      if (!active || !tasks.has(task.id)) return;
      if (task.kind === 'interval') { task.remaining = task.delay; arm(task); }
      else tasks.delete(task.id);
      task.callback.apply(window,task.args || args);
    }
    if (task.kind === 'frame') task.handle = native.frame(fire);
    else if (task.kind === 'idle') task.handle = native.idle(fire,task.options);
    else {
      task.due = clock()+task.remaining;
      task.handle = native.timeout(fire,task.remaining);
    }
  }
  function schedule(kind, callback, delay, args, options) {
    if (typeof callback !== 'function') throw new TypeError('APEX callbacks must be functions.');
    delay = Math.max(0, Number(delay)||0);
    const task = {id: --next, kind, callback, delay, args, remaining:delay, options};
    tasks.set(task.id, task);
    arm(task);
    return task.id;
  }
  function cancel(id, fallback) {
    const task = tasks.get(Number(id));
    if (!task) return fallback(id);
    stopTask(task);
    tasks.delete(task.id);
  }
  window.setTimeout = (fn,ms,...args) => schedule('timeout',fn,ms,args);
  window.setInterval = (fn,ms,...args) => schedule('interval',fn,ms,args);
  window.clearTimeout = window.clearInterval = id => cancel(id,native.cancel);
  window.requestAnimationFrame = fn => schedule('frame',fn);
  window.cancelAnimationFrame = id => cancel(id,native.cancelFrame);
  if (native.idle) {
    window.requestIdleCallback = (fn,options) => schedule('idle',fn,0,null,options);
    window.cancelIdleCallback = id => cancel(id,native.cancelIdle);
  }

  const waiting = new Set();
  const reads = new Set();
  const cancelled = () => new DOMException('Request cancelled','AbortError');
  function waitForSelection(signal) {
    return new Promise((resolve,reject) => {
      function resume() {
        waiting.delete(resume);
        signal?.removeEventListener('abort',resume);
        if (signal?.aborted) reject(signal.reason || cancelled());
        else resolve();
      }
      waiting.add(resume);
      if (active || signal?.aborted) resume();
      else signal?.addEventListener('abort',resume,{once:true});
    });
  }
  let writes = 0;
  const send = window.fetch.bind(window);
  window.fetch = async function(input,options = {}) {
    const method = String(options?.method || input?.method || 'GET').toUpperCase();
    const signal = options?.signal || input?.signal;
    if (method !== 'GET' && method !== 'HEAD') {
      // Never add a cancellation signal to a write and never replay it. Let
      // the original request reach a definite outcome, including conflicts.
      if (!active && !options?.keepalive) await waitForSelection(signal);
      writes++;
      try {
        const response = await send(input,options);
        if (!active && !options?.keepalive) await waitForSelection();
        return response;
      } finally { writes--; }
    }
    // A native GET can already be a one-use download or acknowledgement.
    // Such requests must finish once, like writes. A completed read retains
    // its response and is never retried because a tab was hidden.
    const address = new URL(input?.url || input,location.href);
    const once = options?.keepalive || address.origin !== location.origin ||
      /\/(?:open|download|export|logout|switch|handoff)(?:\/|$|\.)/i.test(address.pathname);
    for (;;) {
      while (!active) await waitForSelection(signal);
      if (signal?.aborted) throw signal.reason || cancelled();
      const gate = new AbortController();
      const interrupt = () => gate.abort();
      if (!once) reads.add(gate);
      const linked = signal && AbortSignal.any ? AbortSignal.any([signal,gate.signal]) : gate.signal;
      if (signal && !AbortSignal.any) signal.addEventListener('abort', interrupt, {once:true});
      let result;
      try {
        result = await send(input,{...options,signal:linked});
      } catch (error) {
        if (!once && !signal?.aborted && gate.signal.aborted && error.name === 'AbortError') continue;
        throw error;
      } finally {
        reads.delete(gate);
        signal?.removeEventListener('abort', interrupt);
      }
      while (!active) await waitForSelection(signal);
      return result;
    }
  };
  // Legacy upload controls use XHR to report progress.
  const open = XMLHttpRequest.prototype.open;
  const upload = XMLHttpRequest.prototype.send;
  const mutations = new WeakSet();
  XMLHttpRequest.prototype.open = function(method,...args) {
    if (/^(get|head)$/i.test(method)) mutations.delete(this);
    else mutations.add(this);
    return open.call(this,method,...args);
  };
  XMLHttpRequest.prototype.send = function(...args) {
    if (!mutations.has(this)) return upload.apply(this,args);
    writes++;
    const done = () => {
      this.removeEventListener('loadend',done);
      writes--;
    };
    this.addEventListener('loadend',done);
    try { return upload.apply(this,args); }
    catch (err) { done(); throw err; }
  };

  const paused = new Set();
  const rule = document.createElement('style');
  rule.textContent = 'html[data-apex-suspended],html[data-apex-suspended] *,html[data-apex-suspended] *::before,html[data-apex-suspended] *::after{animation-play-state:paused!important}';
  document.head.append(rule);
  function freeze() {
    for (const task of tasks.values()) stopTask(task);
    for (const gate of reads) gate.abort();
    document.documentElement.dataset.apexSuspended = 'true';
    for (const animation of document.getAnimations?.() || []) {
      if (animation.playState === 'running') {
        try { animation.pause(); paused.add(animation); } catch (_) {}
      }
    }
  }
  function setActive(value) {
    value = Boolean(value);
    if (active === value) return;
    active = value;
    if (!active) freeze();
    else {
      delete document.documentElement.dataset.apexSuspended;
      for (const animation of paused) {
        try { if (animation.playState === 'paused') animation.play(); } catch (_) { /* Detached effect. */ }
      }
      paused.clear();
      for (const task of tasks.values()) arm(task);
      for (const resume of [...waiting]) resume();
    }
    window.dispatchEvent(new CustomEvent('apex:tab-activity',{detail:{active}}));
  }
  if (!active) freeze();
  window.ApexTabActivity = Object.freeze({
    setActive, get active() { return active; }, writing: () => writes > 0
  });
})();

/* 0379. Reuse the existing versioned tab bootstrap on host and inner views. */

/* Browser install permission belongs to the top-level origin, never the tab's iframe. */
if (self===top && !window.ApexWeb) {
  const pwa=window.ApexWeb={
    running:()=>matchMedia('(display-mode: standalone)').matches||navigator.standalone===true,
    paint(){document.querySelectorAll('iframe[id^=apexView-]:not([inert])').forEach(f=>f.contentWindow?.ApexDisplay?.paint());window.ApexDisplay?.paint()}
  };
  addEventListener('beforeinstallprompt',event=>{event.preventDefault();pwa.prompt=event;pwa.paint()});
  addEventListener('appinstalled',()=>{pwa.installed=true;pwa.prompt=null;pwa.paint()});
}


/* A successful login/signout clears origin storage, including harmless device
   settings. Bridge just opaque presentation keys through that same-tab
   navigation. Do not change Clear-Site-Data or retain identity/session data. */
if(self===top){
  const prefix='APXdisplay.',ok=([k,v])=>/^apex153:(healthcare|life):[a-f0-9]{32}:display-mode$/.test(k)&&['mobile','desktop'].includes(v);
  if(window.name.startsWith(prefix)){
    const data=window.name.slice(prefix.length);window.name='';
    try{
      const pairs=JSON.parse(data);
      if(Array.isArray(pairs))for(const pair of pairs)if(Array.isArray(pair)&&ok(pair))localStorage.setItem(pair[0],pair[1]);
    }catch{}
  }
  window.ApexWeb.preserve=()=>{
    try{
      if(window.name&&!window.name.startsWith(prefix))return;
      const pairs=Object.keys(localStorage).filter(k=>k.endsWith(':display-mode')).map(k=>[k,localStorage.getItem(k)]).filter(ok);
      window.name=pairs.length?prefix+JSON.stringify(pairs):'';
    }catch{}
  };
  document.addEventListener('submit',e=>{if(e.target.id==='apexLoginForm')ApexWeb.preserve()},true);
}

window.ApexInitDisplay=config=>{

(()=>{
 'use strict';
 const root=document.documentElement;
 const key='apex153:'+config.ws+':'+config.user+':display-mode';
 const valid=x=>['mobile','desktop','automatic'].includes(x);
 const prefix=config.base.slice(0,config.base.lastIndexOf('/')+1);
 const host=window.parent===self?null:(()=>{try{return parent.ApexSizing}catch{return null}})();
 let chosen='automatic',using,failed=false;
 try{const saved=localStorage.getItem(key);if(config.user&&valid(saved))chosen=saved}catch{failed=true}
 const installed=new Set();
 function asset(name,js=false){
   if(installed.has(name))return;
   installed.add(name);
   const el=document.createElement(js?'script':'link');
   if(js){el.async=false;el.src=prefix+name}
   else {el.rel='stylesheet';el.href=prefix+name;el.setAttribute('blocking','render')}
   el.onerror=()=>{installed.delete(name);root.classList.remove('apex-handset-loading')};
   document.head.append(el);
 }
 function sync(explicit=false) {
   if(root.hasAttribute('data-apex-suspended') && !explicit)return;
   if(host)chosen=host.apply(key,chosen,explicit===true);
   const w=host?parent.document.documentElement.clientWidth:document.documentElement.clientWidth;
   const next=chosen==='desktop'?'desktop':chosen==='mobile'||w<768?'phone':w<1024?'tablet':'desktop';
   if(using===next && root.dataset.displayMode===chosen)return;
   const area=document.getElementById('apexMainContent');
   const anchor=area&&document.elementFromPoint(Math.min(innerWidth/2,area.clientWidth/2),area.getBoundingClientRect().top+12);
   const pos=anchor&&area.contains(anchor)?anchor.getBoundingClientRect().top-area.getBoundingClientRect().top:null;
   const before=using;
   using=next;
   root.dataset.displayMode=chosen;
   root.dataset.apexLayout=next;
   if(next!=='desktop'){
      const modules=['pocket','shell'];
      if(['operations','invoices','inventory','delivery_requests'].includes(config.area))modules.push('workflows');
      modules.forEach(n=>asset(n+'.css'));
      modules.forEach(n=>asset(n+'.js',true));
   }
   window.ApexDisplay?.paint();
   window.dispatchEvent(new CustomEvent('apex:layout',{detail:{layout:next,mode:chosen,previous:before}}));
   if(pos!=null && before)requestAnimationFrame(()=>{
     if(anchor.isConnected && anchor.getClientRects().length && anchor!==area)
       area.scrollTop+=anchor.getBoundingClientRect().top-area.getBoundingClientRect().top-pos;
   });
 }
 const api=window.ApexDisplay={
    sync,get mode(){return chosen},get layout(){return using},get limited(){return failed},
    set(value,save=true){
      if(!valid(value))return;
      chosen=value;
      if(config.user&&save)try{localStorage.setItem(key,chosen);failed=false}catch{failed=true}
      sync(true);
    },
    paint(){document.querySelectorAll('[data-appearance-device]').forEach(el=>el.apexPaint?.())},
    mount(el){
      if(!el)return;
      el.dataset.appearanceDevice='';
      if(api.bind)api.bind(el);else asset('preferences.js',true);
    }
 };
 sync();
 if(!host)window.addEventListener('resize',()=>sync(),{passive:true});
 window.addEventListener('apex:tab-activity',e=>{if(e.detail.active){sync();api.paint()}});
 addEventListener('pageshow',e=>{if(e.persisted)sync()});
})();


/* The existing profile link keeps its URL and ordinary modified clicks.
   Selecting a presentation mode from the menu never navigates away. */
document.addEventListener('DOMContentLoaded',()=>{
  const chip=document.querySelector('.profile-chip-link');
  if(!chip||typeof HTMLDialogElement==='undefined')return;
  chip.addEventListener('click',e=>{
    if(e.button||e.ctrlKey||e.metaKey||e.altKey||e.shiftKey||ApexDisplay.layout!=='desktop')return;
    e.preventDefault();e.stopPropagation();
    const d=document.createElement('dialog'),settings=document.createElement('div'),link=document.createElement('a'),close=document.createElement('button');
    d.id='apexDesktopProfile';d.setAttribute('aria-label','Profile');
    d.style.cssText='background:var(--apex-surface,#fff);color:var(--apex-text,#183149);width:min(330px,90vw);max-height:80dvh;overflow:auto;border:1px solid #859bb64a;border-radius:18px;margin:0;position:fixed;inset:68px 16px auto auto;padding:18px;box-shadow:0 14px 50px #182e4a30';
    link.href=chip.href;link.textContent='My Profile  ↗';link.style.cssText='display:inline-block;min-height:44px;color:inherit;font-weight:700;font-size:15px';
    close.type='button';close.textContent='×';close.setAttribute('aria-label','Close');close.style.cssText='background:none;border:0;color:inherit;float:right;padding:0 6px;cursor:pointer;font-size:22px';
    close.onclick=()=>d.close();
    const exit=()=>d.close();
    d.onclose=()=>{removeEventListener('apex:layout',exit);d.remove()};
    d.onclick=event=>{if(event.target===d){const r=d.getBoundingClientRect();if(event.clientX<r.left||event.clientX>r.right||event.clientY<r.top||event.clientY>r.bottom)d.close()}};
    d.append(close,link,settings);
    document.body.append(d);ApexDisplay.mount(settings);
    addEventListener('apex:layout',exit);
    d.showModal();
    if(document.documentElement.dataset.theme==='dark'){d.style.background='#1c3047';d.style.color='#e4f3ff'}
  },true);
},{once:true});

};

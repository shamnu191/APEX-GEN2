
/* Change the actual frame viewport. The original media queries and overlays
   then see the same width as the user, without losing live file inputs. */
(()=>{
  const reset=document.getElementById('apexRestore'), root=document.documentElement;
  const visible=()=>document.querySelector('body>iframe[id^=apexView-]:not([inert])');
  const update=()=>{
    const api=visible()?.contentWindow?.ApexDisplay;
    if(api)api.sync();
    reset.hidden=root.dataset.sized!=='desktop'||matchMedia('(min-width:1024px)').matches;
  };
  let lastKey, choice;
  window.ApexSizing={
    automatic:window.ApexAutomaticLayout,
    apply(key,preferred,explicit){
      if(key!==lastKey||explicit) {lastKey=key;choice=preferred}
      if(root.dataset.sized!==choice){
        root.dataset.sized=choice;
        window.scrollTo(0,0);
      }
      reset.hidden=choice!=='desktop'||matchMedia('(min-width:1024px)').matches;
      return choice;
    }
  };
  reset.onclick=()=>visible()?.contentWindow?.ApexDisplay?.set('automatic');
  addEventListener('resize',update,{passive:true});
  matchMedia('(pointer:coarse)').addEventListener?.('change',update);
  addEventListener('storage',e=>{if(e.key===lastKey && e.newValue)visible()?.contentWindow?.ApexDisplay?.set(e.newValue,false)});
})();

/* A tab owns one browsing context independent of the current catalog destination.
 * Only allowlisted registry keys, random IDs and display choices are persisted. */
(() => {
  'use strict';
  const cover = window.ApexDocumentCover;
  const payload = document.getElementById('apexFirstPage');
  let initial = JSON.parse(payload.textContent);
  payload.remove();
  const address = (url, base=location.href) => new URL(url, base);
  const path = u => u.pathname.replace(/\/+$/, '') || '/';
  const uid = () => crypto.randomUUID?.() || Math.random().toString(36).slice(2) + Date.now().toString(36);
  const home = address(document.getElementById('apexHostLoading').dataset.home);
  const catalog = new Map(), paths = new Map(), records = new Map();
  function* documents(){
    for(const r of records.values()){
      yield r;
      if(r.source)yield r.source;
    }
  }
  const record = win => {
    for(const r of documents()) if(r.frame?.contentWindow===win)return r;
  };
  let workspace, owner, storageKey, active, order = [], generation = 0;
  let collapsed = true, ending = false, documentExit, accountChannel;
  const local = u => u.origin === location.origin && (workspace === 'life') === u.pathname.startsWith('/life/');
  const get = key => {try {return JSON.parse(localStorage.getItem(key));} catch {return null;}};
  const make = (key='@home', id=uid()) => {
    const r = {id, key, visit:new Map(), loaded:false, method:'GET'};
    records.set(id,r);
    order.push(id);
    generation++;
    return r;
  };
  function save() {
    if (ending || !storageKey || !active) return;
    const tabs = order.map(id => ({id, key:records.get(id).key}));
    try {localStorage.setItem(storageKey, JSON.stringify({tabs,active:active.id,collapsed}));} catch {}
  }
  function watchAccount(actor) {
    try {
      if (!actor || !window.BroadcastChannel) return;
      accountChannel = new BroadcastChannel('apex-shared-login-v1');
      accountChannel.onmessage = ({data}) => {
        if (!ending && data && (data.actor !== actor || data.logout)) end('/');
      };
      accountChannel.postMessage({actor});
    } catch {}
  }
  function end(url) {
    if (ending) return;
    ending = true;
    cover?.show('Preparing APEX Data…','GET');
    for (const r of records.values()) if (r.frame) r.frame.inert = true;
    location.replace(url);
  }
  let catalogRevision, hubRevision;
  function configure(cfg) {
    if (owner && (owner !== cfg.cache_scope || workspace !== cfg.workspace)) {
      end(home.href);
      return;
    }
    const first = !owner;
    // The authenticated server supplies the revision on every document.
    // Active-page flags are document-local and excluded from that revision.
    const hubs=JSON.stringify(cfg.tab_hubs||[]);
    if(!first && cfg.catalog_revision && cfg.catalog_revision===catalogRevision && hubs===hubRevision)return;
    catalogRevision=cfg.catalog_revision;
    hubRevision=hubs;
    owner = cfg.cache_scope;
    workspace = cfg.workspace;
    const suffix = workspace + ':' + cfg.user_id + ':' + owner;
    storageKey = 'apex-tabs-v2:' + suffix;
    catalog.clear();
    paths.clear();
    function add(key, label, url, icon) {
      if (!url || !key || catalog.has(key)) return;
      const target = address(url);
      if (!local(target)) return;
      const options = paths.get(path(target)) || [];
      if (options.some(k=>catalog.get(k).url===target.href)) return;
      catalog.set(key,{key,label,url:target.href,icon,hash:target.hash,params:[...target.searchParams]});
      options.push(key);
      paths.set(path(target),options);
    }
    add('@home','Home',home.href);
    add('@profile','My Profile',(workspace==='life'?'/life':'')+'/my-profile');
    add('@modules','Modules',(workspace==='life'?'/life':'')+'/modules');
    for (const hub of cfg.tab_hubs || []) add('@hub:'+hub.key,hub.name,hub.url);
    for (const m of cfg.catalog) {
      if (m.alias_for) continue;
      const label=m.endpoint==='operations.order_tracking' && m.name==='Sales Orders'?'Sales PO':
        m.endpoint==='invoices.list_invoices' && m.name==='Invoices'?'Invoicing':m.name;
      add(m.key,label,m.url,m.icon_svg);
    }
    if (first) {
      const layout = get(storageKey);
      collapsed = (layout || get('apex-tabs-v1:'+suffix))?.collapsed !== false;
      if (Array.isArray(layout?.tabs)) for (const row of layout.tabs) {
        if (typeof row?.id === 'string' && /^[a-zA-Z0-9-]{12,64}$/.test(row.id) &&
           !records.has(row.id) && catalog.has(row.key)) make(row.key,row.id);
      }
      active = records.get(layout?.active) || records.get(order[0]) || make();
    } else {
      for (const r of records.values()) if (r !== active && !catalog.has(r.key)) discard(r);
    }
    generation++;
  }
  function destination(u) {
    if (!local(u)) return;
    const choices = paths.get(path(u)) || [];
    if(choices.length<=1)return choices[0];
    return choices.find(key => {
      const v=catalog.get(key);
      return v.hash===u.hash && v.params.every(([k,x])=>u.searchParams.get(k)===x);
    }) || choices.find(k=>!catalog.get(k).hash);
  }
  function actualPage(cfg,u,r) {
    const direct = destination(u);
    if (direct) return direct;
    const matches=cfg.catalog.filter(m => m.active && catalog.has(m.key));
    const requested=matches.find(m=>m.key===r.pending?.key);
    if(requested)return requested.key;
    const same=matches.find(m=>m.key===r.key);
    if (same) return same.key;
    // Use the most specific owning registry path for details when several
    // submodules share a broad endpoint prefix.
    const candidates=matches.filter(m=>path(u).startsWith(path(address(m.url))+'/'));
    return candidates.sort((a,b)=>b.url.length-a.url.length)[0]?.key || matches[0]?.key;
  }
  // The outer URL is a safe refresh target. The live frame alone owns filters,
  // detail identifiers, the back stack and parameters on business operations.
  function clean(r) {
    const safe = address((catalog.get(r.key) || catalog.get('@home')).url);
    if (r.scope) for (const [name, value] of r.scope) safe.searchParams.set(name,value);
    return safe.href;
  }
  function rememberScope(r,url) {
    r.scope = [];
    if (destination(url)!==r.key) return;
    for (const key of ['scope','scope_id','per_page','page_size']) {
      const value=url.searchParams.get(key);
      if (value && (key.startsWith('scope') ? /^[\w.-]{1,64}$/ : /^[1-9]\d{0,2}$/).test(value))
        r.scope.push([key,value]);
    }
  }
  function sync(r,push=false) {
    if (r!==active || ending || !records.has(r.id)) return;
    const label = catalog.get(r.key)?.label || 'Home';
    document.title = label + ' · ' + (workspace==='life'?'Sierra Life':'Sierra Healthcare');
    const href=clean(r);
    if (history.state?.apexTab !== r.id || history.state?.apexProfile !== r.accountVisit || location.href!==href) {
      history[push ? 'pushState':'replaceState']({apexTab:r.id,apexProfile:r.accountVisit},'',href);
    }
    save();
  }
  // Keep the underlying draft during a failed Profile GET as well. A
  // recovery must never retry a form or navigate the entire workspace.
  const accountBack=document.getElementById('apexModuleLoadingReturn');
  const accountRetry=document.getElementById('apexModuleLoadingRetry');
  const recovering=()=>active?.source && !active.shell && !active.loaded && active.method==='GET';
  for(const control of [accountBack,accountRetry]){
    control?.addEventListener('click',e=>{
      if(!recovering()||ending)return;
      e.preventDefault();
      e.stopImmediatePropagation();
      if(control===accountBack)return void backFromProfile(active);
      const old=active.frame;
      active.error=null;
      active.view=null;
      mount(active);
      old.remove();
      paintCover();
    },true);
  }
  // Only an authorized destination may name a transition. An unresolved
  // detail is neutral until its own authorized catalog identifies the owner.
  const titleFor=(key,name=catalog.get(key)?.label || 'APEX')=>
    'Preparing '+name+(/\bdata$/i.test(name)?'':' Data')+'…';
  let ticket=0;
  // Snapshot the first authorized name. The arriving document determines
  // what we commit, never the text of an already named transition.
  function identify(visit,key){
    const item=catalog.get(key);
    if(!visit.label && item){
      visit.key=key;
      visit.label=item.label;
      visit.awaiting=false;
    }
  }
  function transition(key,method='GET',target=null){
    const visit={id:++ticket,method,target};
    identify(visit,key);
    return visit;
  }
  function depart(win,doc,url,method='GET',localRead=false){
    const r=record(win);
    if(!r || ending || r.frame.contentDocument!==doc || !r.view)return;
    const u=address(url,win.location.href);
    const key=destination(u);
    const visit=transition(key,method,method==='GET' && local(u)?u.href:null);
    visit.source=doc;
    visit.localRead=localRead;
    // A second selection can arrive while the source itself is preparing.
    // Only that document, never a superseded selection, can resume on Stay.
    visit.previous=r.pending?.source===doc ? r.pending.previous : r.pending;
    r.pending=visit;
    r.preview=key;
    r.error=null;
    if(active===r){
      // Keep the tab key, scope, visit and outer URL committed to the
      // current document until its successor finishes successfully.
      generation++;
      paintCover();
      draw();
    }
    return {id:visit.id,label:visit.label||'APEX'};
  }
  function cancel(win,doc,id){
    const r=record(win);
    if(!r || r.pending?.id!==id || r.pending?.source!==doc || r.frame.contentDocument!==doc)return false;
    r.pending=r.pending.previous || null;
    r.preview=r.pending?.key;
    generation++;
    if(r===active){paintCover();draw();}
    return !r.pending;
  }
  function paintCover() {
    if (ending || documentExit || !active) return;
    const v=active.pending;
    const canStop=v?.source && v.method==='GET' && !v.localRead;
    if(accountBack)accountBack.textContent=canStop?'Stay Here':recovering()?'Back to workspace':'Return to Home';
    if(active.error)cover?.fail(active.error,active.method);
    else if(v && !v.localRead)cover?.show(v.awaiting?null:titleFor(v.key,v.label),v.method,canStop);
    else if(active.loaded || v?.localRead)cover?.hide();
    else cover?.show(titleFor(active.preview || active.key),active.method);
  }
  function arriving(win,doc,config){
    const r=record(win);
    if(!r || ending || r.frame.contentDocument!==doc || r.pending?.source===doc)return;
    const v=r.pending ||= transition();
    identify(v,destination(address(win.location.href)) || r.preview);
    v.source=v.previous=null;
    v.localRead=false;
    v.awaiting=false;
    if(config)config.navigationId=v.id;
    r.loaded=r.shell=false;
    r.preview=v.key;
    if(r===active)paintCover();
    return v.label || 'APEX';
  }
  function presenting(win,doc,phase,id) {
    const r=record(win);
    if (!r || ending || r.frame.contentDocument!==doc || r.pending?.source===doc ||
        (id!=null && r.pending && r.pending.id!==id))return false;
    // The parent owns the entire document animation, including intermediate
    // shell paints. A child only exposes its content or its own failure UI.
    if(phase!=='ready' && phase!=='failed')return;
    // A canonical URL may settle between shell attachment and readiness.
    const requested=r.pending?.key;
    if(phase==='ready' && requested && r.resolved!==requested &&
        destination(address(win.location.href))===requested)r.resolved=requested;
    if(phase==='ready' && r.resolved && catalog.has(r.resolved)){
      if(r.source && r.resolved!=='@profile')leaveAccount(r);
      if(r.key!==r.resolved)r.key=r.resolved;
      r.resolved=null;
      rememberScope(r,address(win.location.href));
      sync(r);
    }
    r.preview=r.pending=null;
    r.loaded=r.shell=true;
    r.error=null;
    generation++;
    if (active===r){paintCover();draw();}
  }
  // A safe retry stays inside this frame and targets the failed GET.
  // No submitted form body is retained or replayed.
  accountBack?.addEventListener('click',event=>{
    const visit=active?.pending;
    if(!visit?.source || visit.method!=='GET' || active.error)return;
    event.preventDefault();event.stopImmediatePropagation();
    active.frame?.contentWindow?.ApexModuleLoading?.stayHere?.();
  },true);
  accountRetry?.addEventListener('click',event=>{
    const r=active, v=r?.pending;
    if(!v)return;
    event.preventDefault();event.stopImmediatePropagation();
    if(v.method!=='GET' || !v.target || ending || !r.frame)return;
    if(v.source){
      r.frame.contentWindow?.ApexModuleLoading?.stayHere?.();
      r.frame.contentWindow?.location.assign(v.target);
      return;
    }
    r.error=null;
    r.pending={...v,id:++ticket};
    paintCover();
    r.frame.src=v.target;
  },true);
  function draw() {
    if (!active?.view || ending) return;
    const rows = order.map(id=>{
      const r=records.get(id);
      const item=catalog.get(r.pending ? r.pending.key : r.preview || r.key) || {label:'APEX'};
      return {id,label:item.label,icon:item.icon};
    });
    active.view.paint({active:active.id,collapsed,open:order.slice()},rows,generation);
  }
  function setActivity(r,on) {
    if (!r?.frame) return;
    r.frame.dataset.apexActive=on?'1':'0';
    r.frame.inert=!on;
    try {r.frame.contentWindow?.ApexTabActivity?.setActive(on);} catch {}
  }
  function discard(r) {
    records.delete(r.id);
    order = order.filter(id=>id!==r.id);
    r.source?.frame?.remove();
    r.frame?.remove();
    r.visit.clear();
    generation++;
  }
  // Keep one suspended, in-memory return document in this logical tab.
  // No business data is serialized. Reuse the original frame on Back, so
  // files, selections, nested scroll positions and pending edits survive.
  function profile(r,url){
    if(!r.frame || r!==active || ending || destination(address(url))!=='@profile')return false;
    if(r.key==='@profile'||r.source)return false;
    if(r.frame.contentWindow.ApexTabActivity?.writing()||r.frame.contentWindow.APEX_PENDING_METHOD==='POST'){
      window.erpAlert('Wait for your save to finish before opening My Profile.', 'Saving changes');
      return true;
    }
    const child={id:r.id,key:'@profile',accountVisit:uid(),source:r,visit:new Map(),method:'GET'};
    const main=r.frame.contentDocument.getElementById('apexMainContent');
    if(main)child.savedScroll=[main,...main.querySelectorAll('.aw-card-list,.ar-list,.iv-records,.wf-queue,.table-wrap,.aw-detail,.ar-detail,.iv-detail')]
      .filter(el=>el.scrollTop||el.scrollLeft).map(el=>[el,el.scrollTop,el.scrollLeft]);
    r.frame.id='apexView-return-'+r.id;
    setActivity(r,false);
    records.set(r.id,child);
    active=child;
    generation++;
    sync(child,true);
    mount(child);
    paintCover();
    return true;
  }
  async function backFromProfile(r,traversed=false){
    if(r!==active || !r.source || ending || r.reviewing)return;
    r.reviewing=true;
    const page=r.frame.contentDocument;
    try{
      if(!await canDiscard(r) || ending || r!==active || page!==r.frame.contentDocument){
        if(traversed)sync(r,true);
        return;
      }
    }finally{r.reviewing=false;}
    const source=r.source;
    if(!catalog.has(source.key))return end(home.href);
    setActivity(r,false);
    records.set(r.id,source);
    active=source;
    r.frame.remove();
    source.frame.id='apexView-'+source.id;
    generation++;
    setActivity(source,true);
    draw();
    sync(source);
    paintCover();
    source.frame.contentWindow?.focus();
    if(r.savedScroll?.length){
      // A device-mode change can reflow even inert panes. Restore again
      // after the original frame's own first layout pass, without timers.
      const restore=()=>{
        if(active===source)for(const [el,y,x] of r.savedScroll)if(el.isConnected){
          el.scrollTop=y;el.scrollLeft=x;
        }
      };
      restore();
      source.frame.contentWindow.requestAnimationFrame(restore);
    }
  }
  function leaveAccount(r){
    // Opening another module explicitly from Profile ends its return visit.
    // A modified source remains available as a normal inactive tab.
    const source=r.source;
    delete r.source;
    delete r.accountVisit;
    delete r.savedScroll;
    if(!source)return;
    if(catalog.has(source.key) && source.view?.dirty()){
      source.id=uid();
      source.frame.id='apexView-'+source.id;
      records.set(source.id,source);
      order.splice(order.indexOf(r.id),0,source.id);
    }else source.frame.remove();
    generation++;
  }
  function mount(r,html) {
    const el=r.frame=document.createElement('iframe');
    el.title=catalog.get(r.key)?.label || 'APEX GEN2';
    el.id='apexView-'+r.id;
    el.dataset.apexActive='1';
    r.loaded=r.shell=false;
    function unavailable() {
      if (r.frame!==el || !records.has(r.id) || ending) return;
      r.error='The destination could not be reached. Check your connection and retry.';
      if(r.pending){r.pending.source=null;r.method=r.pending.method;}
      r.shell=r.loaded=false;
      if (r===active) paintCover();
    }
    el.addEventListener('error',unavailable);
    el.addEventListener('load',()=>{
      if (r.frame!==el || !records.has(r.id) || ending) return;
      try {
        const win=el.contentWindow,doc=el.contentDocument;
        if (win.location.href==='about:blank') return;
        if (/^\/(?:life\/)?(?:login|logout|choose-workspace|auth\/|reset-password)/.test(win.location.pathname))
          return end(win.location.href);
        if (!doc.getElementById('apexWorkspaceTabs')) {
          if (doc.querySelector('form [name="password"]'))
            return end(home.href);
          if (!doc.body?.textContent.trim()) return unavailable();
          const back=doc.createElement('button');
          back.textContent='← Back to workspace';
          back.type='button';
          back.onclick=()=>{ if(active===r){if(r.source)backFromProfile(r);else win.location.replace(clean(r));} };
          doc.body.prepend(back);
          r.preview=r.resolved=null;
          win.addEventListener('keydown',cycle,true);
          presenting(win,doc,'failed');
        }
      } catch {unavailable();}
    });
    if (!html) {
      el.src=r.inboxDestination || clean(r);
      delete r.inboxDestination;
    }
    document.body.append(el);
    if (html) {
      const doc=el.contentDocument;
      doc.open();
      doc.write(html);
      doc.close();
    }
  }
  function activate(r,push=true) {
    if (!r || ending || !records.has(r.id) || (active===r && r.frame)) return;
    const old=active;
    active=r;
    if (old!==r) setActivity(old,false);
    if (!r.frame) mount(r);
    else setActivity(r,true);
    draw();
    paintCover();
    sync(r,push);
  }
  async function canDiscard(r) {
    if (!r.frame || (r.error && !r.view && r.method==='GET')) return true;
    if (r.frame.contentWindow?.ApexTabActivity?.writing() ||
        r.frame.contentWindow?.APEX_PENDING_METHOD==='POST' || (!r.loaded && r.method==='POST')) {
      await window.erpAlert('Wait for the save to finish before closing or refreshing this tab.', 'Saving changes');
      return false;
    }
    return !r.view?.dirty() || window.erpDiscard('This action will discard the unsaved changes in '+(catalog.get(r.key)?.label || 'this tab')+'.');
  }
  async function close(id) {
    const r=records.get(id);
    if (!r || r.reviewing) return;
    r.reviewing=true;
    const page=r.frame?.contentDocument;
    try {
      if (!await canDiscard(r) || (r.source && !await canDiscard(r.source)) || ending || records.get(id)!==r || page!==r.frame?.contentDocument) return;
    } finally {r.reviewing=false;}
    const i=order.indexOf(id);
    discard(r);
    if (r===active) {
      active=null;
      activate(records.get(order[i] || order[i-1]) || make(),false);
    } else {save();draw();}
  }
  async function reload(id) {
    const r=records.get(id);
    if (!r || r.reviewing) return;
    r.reviewing=true;
    const page=r.frame?.contentDocument;
    try {
      if (!await canDiscard(r) || ending || records.get(id)!==r || page!==r.frame?.contentDocument) return;
    } finally {r.reviewing=false;}
    if (r!==active) {
      if (!r.frame) return activate(r);
      activate(r);
    }
    const target=clean(r);
    r.visit.clear();
    const win=r.frame.contentWindow;
    r.view?.permit();
    win.ApexModuleLoading?.tabTransition?.(target,catalog.get(r.key)?.label);
    win.location.replace(target);
  }
  function cycle(e) {
    if (ending || e.defaultPrevented || !e.altKey || e.ctrlKey || e.metaKey || e.shiftKey ||
        e.isComposing || !(e.code==='KeyQ' || e.key?.toLowerCase()==='q' || e.key==='Tab') || order.length<2)
      return;
    e.preventDefault();
    e.stopImmediatePropagation();
    activate(records.get(order[(order.indexOf(active.id)+1)%order.length]));
  }
  window.addEventListener('keydown',cycle,true);
  window.addEventListener('popstate',e=>{
    if (ending || !active) return;
    const next=records.get(e.state?.apexTab);
    if (next===active && active.source && !e.state?.apexProfile)void backFromProfile(active,true);
    else if (next && next!==active) activate(next,false);
    else sync(active);
  });

  window.navigation?.addEventListener('navigate',event=>{
    if (ending || event.destination.sameDocument || !['reload','traverse'].includes(event.navigationType)) return;
    documentExit=event.signal;
    cover?.show(titleFor(destination(address(event.destination.url))),'GET');
    event.signal.addEventListener('abort',()=>{
      if (documentExit!==event.signal) return;
      documentExit=null;
      paintCover();
    },{once:true});
  });
  window.addEventListener('pagehide',event=>{
    if (!event.persisted) return;
    for (const r of records.values()) setActivity(r,false);
    const v=active?.pending;
    if(!documentExit)cover?.show(v ? titleFor(v.key,v.label) : titleFor(active?.key),'GET');
  });
  window.addEventListener('pageshow',event=>{
    if (event.persisted) location.replace(clean(active));
  });
  window.ApexTabHost=Object.freeze({
    depart, cancel, arriving, presenting,
    get leaving() { return ending; },
    isActive: win => !!active && record(win)===active && !ending,
    scope: win => record(win)?.id || '',
    visit: win => record(win)?.visit,
    attach(win,cfg,node,view) {
      const r=record(win);
      const id=win.APEX_MODULE_LOADING_CONFIG?.navigationId;
      if (!r || !cfg?.cache_scope || !cfg.catalog || ending || win.document!==node.ownerDocument ||
          r.pending?.source===node.ownerDocument || (id!=null && r.pending?.id!==id))return;
      if (!accountChannel) watchAccount(node.ownerDocument.body.dataset.workspaceUserId);
      configure(cfg);
      if (ending || !records.has(r.id)) return;
      const actual=actualPage(cfg,address(win.location.href),r);
      if (!actual && !catalog.has(r.key)) return end(home.href);
      // Only the new frame gets a fresh local visit. The key is committed
      // in presenting(ready), after the required data actually renders.
      if (actual && actual!==r.key) r.visit.clear();
      r.resolved=actual;
      if(r.pending){
        identify(r.pending,actual);
        r.pending.awaiting=false;
        r.pending.source=null;
        r.pending.localRead=false;
      }
      r.preview=r.pending?.key || actual;
      r.view=view;
      r.error=null;
      r.method=win.APEX_MODULE_LOADING_CONFIG?.method || 'GET';
      r.frame.title=catalog.get(actual)?.label || 'APEX';
      if(r===active)paintCover();
      const valid=()=>records.has(r.id) && r.view===view && !ending && win.document===node.ownerDocument;
      const update=()=>{
        if (!valid() || r.pending || r.resolved) return;
        const u=address(win.location.href);
        rememberScope(r,u);
        sync(r);
      };
      win.addEventListener('keydown',cycle,true);
      win.addEventListener('pagehide',()=>{
        if (r.view!==view) return;
        r.loaded=r.shell=false;
        r.method=win.APEX_PENDING_METHOD || r.pending?.method || 'GET';
        if(r.pending){r.pending.source=r.pending.previous=null;r.pending.localRead=false;}
        else r.pending={...transition(undefined,r.method),awaiting:true};
        r.view=null;
        r.resolved=null;
        if (r===active && records.has(r.id)) paintCover();
      },{once:true});
      win.navigation?.addEventListener('currententrychange',update);
      win.addEventListener('popstate',update);
      // module_loading.js is the single native-navigation observer. It
      // runs after this frame's unsaved-change guard has had its decision.
      update();
      draw();
      setActivity(r,r===active);
      function go(url,chrome=false) {
        if (!valid() || active!==r) return true;
        const target=address(url,win.location.href);
        if (!local(target)) return false;
        const key=destination(target);
        const href=chrome && key ? catalog.get(key).url : target.href;
        // Explicit programmatic launches may bypass native click bubbling
        // and the first about:blank visit has no reliable navigate event.
        if(r.pending?.source===node.ownerDocument && r.pending.target===href)return true;
        if(win.ApexModuleLoading)win.ApexModuleLoading.tabTransition(href,catalog.get(key)?.label);
        else depart(win,node.ownerDocument,href);
        if(!win.navigator.onLine && win.ApexModuleLoading)return true;
        win.location.assign(href);
        return true;
      }
      return Object.freeze({
        get active(){return valid() && active===r;},
        open:go, drill:go,
        profile:url=>valid() && profile(r,url),
        get hasProfileSource(){return valid() && !!r.source;},
        backFromProfile:()=>{if(valid())void backFromProfile(r);},
        preserveDraftForInbox(url) {
          if (!valid() || active!==r || !r.view?.dirty()) return false;
          const target=address(url,win.location.href);
          if(!local(target)||!/^\/(?:life\/)?tasks(?:\/|$)/.test(target.pathname))return false;
          const next=make(destination(target)||[...catalog.keys()].find(k=>path(address(catalog.get(k).url)).endsWith('/tasks'))||'@home');
          next.pending=transition(destination(target),'GET',target.href);
          next.inboxDestination=target.href;
          activate(next);
          return true;
        },
        add:()=>{if(valid() && active===r) activate(make());},
        choose:id=>{if(valid())activate(records.get(id));},
        reload:(id=r.id)=>{if(valid())reload(id);},
        close:id=>{if(valid())close(id);},
        toggle:()=>{if(valid()){collapsed=!collapsed;save();draw();}},
        arrange:ids=>{
          if (!valid() || ids.length!==order.length || new Set(ids).size!==order.length || !ids.every(id=>records.has(id))) return;
          order=[...ids];generation++;save();draw();
        },
        otherDrafts:()=>[...documents()].some(peer=>peer!==r && peer.view?.dirty()),
        revoke:()=>{if(valid())end(home.href);},
        logout:()=>{if(valid())accountChannel?.postMessage({logout:true});},
        leave:url=>{if(valid())end(url);},
        notify:data=>{if(valid())for(const peer of documents())if(peer!==r)peer.view?.notify(data);}
      });
    }
  });
  // Inspect only the inert, server-generated registry. Do not initialize Home,
  // load assets from stale views or instantiate any unselected saved tab.
  const match=initial.match(/<script id="apexQuickModulesState" type="application\/json">([\s\S]*?)<\/script>/);
  const cfg=match && JSON.parse(match[1]);
  if (!cfg?.catalog || !cfg.cache_scope) return cover?.fail('The workspace catalog is unavailable.');
  configure(cfg);
  const here=address(location.href);
  const requested=actualPage(cfg,here,active);
  const method=document.getElementById('apexHostLoading')?.dataset.method || 'GET';
  const restore=method==='GET' && requested==='@home' && active.key!=='@home' &&
    ![...here.searchParams.keys()].some(k=>!['workspace','entry_user','origin_workspace'].includes(k));
  if (restore) {
    // The outer Home request has already checked identity and workspace grants.
    try {sessionStorage.removeItem('apex-workspace-transition-v1');} catch {}
    sync(active);
    paintCover();
    mount(active);
  } else {
    active.key=requested || active.key;
    active.pending=transition(requested,method,method==='GET'&&local(here)?here.href:null);
    paintCover();
    active.method=method;
    mount(active,initial);
  }
  initial=null;
})();

/* One list visit per authenticated tab. The list and its detail routes share
 * an identity, independent of which module currently owns the page. */
(() => {
  'use strict';
  const body=document.body, user=body?.dataset.workspaceUserId, workspace=body?.dataset.workspace;
  if(!user || !workspace || window.ApexListVisit) return;
  const storage=window.ApexWorkspaceStorage?.session;
  const activeKey='apex-list-workspace:'+user, key='list-visit-0342';
  const nav=document.querySelector('[data-page-navigation]')?.dataset;
  const local=value=>new URL(value,location.href);
  const searchForms=()=>Array.from(document.querySelectorAll('#apexMainContent form'))
    .filter(form=>form.method==='get' && !form.closest('dialog,.erp-modal,[data-workspace-draft],.factory-response-form')
      && local(form.action).pathname===location.pathname
      && form.querySelector('input[type=search],input[name=q],select[name],input[name=search]'));
  // Some nested registers (for example Saved Allocations) have their own
  // search even though the containing module owns their compact Back link.
  const forms=searchForms();
  const nested=nav?.kind!=='main' && forms.length>0;
  const base=local(nested?location.pathname:(nav?.listUrl||location.pathname));
  const path=base.pathname;
  const main=nav?.kind==='main'||nested, detail=!nested && nav?.kind==='detail';
  const chooser=!!document.querySelector('#moduleGrid,#auroraHubSearch,#modulesGrid');
  const recordKey='apex139RecordNavigation';
  const relative=u=>u.pathname+u.search+u.hash;
  const same=u=>u.origin===location.origin && u.pathname===path;
  const read=()=>{
    try{
      if(storage.getItem(activeKey)!==workspace)return null;
      return JSON.parse(storage.getItem(key)||'null');
    }catch{return null;}
  };
  const write=value=>{
    try{
      storage.setItem(activeKey,workspace);
      storage.setItem(key,JSON.stringify(value));
    }catch{} // Storage is optional. The authorized server URL still works.
  };
  function forget(){
    try{
      storage.removeItem(key);
      storage.removeItem(recordKey);
    }catch{}
  }
  try{storage.removeItem('apex141ListState:'+body.dataset.sidebarUser+':'+workspace);}catch{}
  const prior=read();
  const traversal=performance.getEntriesByType('navigation')[0]?.type==='back_forward';
  const entry=history.state?.apexListVisit;
  const continuing=prior?.path===path && !(traversal && entry && prior.id!==entry);
  const id=continuing?prior.id:(crypto.randomUUID?.()||Date.now().toString(36)+Math.random().toString(36).slice(2));
  const visit=continuing?prior:{id,path};
  let destination=null, switching=false, retired=false, replacing=false, freshTraversal=false;
  const list=!!forms.length || !!document.querySelector('[data-ar-config],[data-record-preview],#invoiceWorkspace,.pagination-row,[data-list-size]');
  // Only list criteria are disposable. Keep the server's canonical scope,
  // page size and draft links, and never turn a detail route into a list.
  const keep=new Set(['workspace','origin_workspace','scope','scope_id','per_page','page_size','size','limit',
    'draft','draft_id','draft_token','preview_token','return_to','next']);
  function defaults(value){
    const u=local(value);
    if(!main || !same(u))return u;
    for(const name of new Set(u.searchParams.keys())){
      if(keep.has(name)||base.searchParams.has(name))continue;
      if(list || /^(?:q|query|search|filter|filters|selected|page|offset|sort|dir|direction|queue_order|open|po_id|request_id|action_required|status|from|to|item_id|batch|warehouse_id|location_id|area_id|facility_id|tender_type_id|item_type_id|.*_page|.*_selected|open_.*|selected_.*|cf_.*|filter_.*)$/.test(name))u.searchParams.delete(name);
    }
    return u;
  }
  function mark(url=location.href){
    try{ history.replaceState({...history.state,apexListVisit:id},'',url); }catch{}
  }
  function replaceOnce(url){
    if(replacing)return;
    replacing=true;
    // Stop deferred results and previews while replacing a retired history entry.
    if(!window.ApexListVisit)window.ApexListVisit=Object.freeze({current:false,replacing:true});
    // Keep the branded presentation visible while replacing a retired visit.
    document.documentElement.dataset.moduleLoading='loading';
    window.APEX_VISIT_REPLACEMENT = true;
    window.ApexModuleLoading?.replacing?.(url);
    location.replace(url);
  }
  // A traversal can jump over several documents, including an old entry
  // created by a same-page search. Incoming bookmarks are never traversals.
  if(!continuing)forget();
  if(main && traversal && !continuing){
    const clean=defaults(location.href);
    if(clean.href!==location.href){replaceOnce(clean.href);return;}
    freshTraversal=true;
  }
  if(main || detail)mark();
  function rememberList(){
    const u=local(location.href);
    if(main && same(u) && ![...u.searchParams.keys()].some(name=>/token|draft/i.test(name)))visit.url=relative(u);
  }
  rememberList();
  write(visit);
  const controls='#refModuleSearchInput,#auroraLauncherSearch,#auroraHubSearch,#moduleSearchInput,#quickModuleSearch,#apexQuickModulesSearch,#subSearch,#moduleSearch';
  function resetChoosers(){
    for(const input of document.querySelectorAll(controls)){
      if(!input.value)continue;
      input.value='';input.dispatchEvent(new Event('input',{bubbles:true}));
    }
    document.dispatchEvent(new Event('apex:chooser-reset'));
  }
  for(const form of forms){
    form.autocomplete='off';
    for(const field of form.querySelectorAll('input:not([type=hidden]),select,textarea'))
      field.autocomplete='off';
  }
  const destinations=new Set(Array.from(document.querySelectorAll(
    '.ref-search-option[href],.aurora-launcher-item[href],.aurora-brand[href],.nav-main[href],.apex-sidebar-child[href],#apexPageBack[href]'
  ),a=>a.pathname));
  const crosses=u=>switching || !!(u && u.origin===location.origin && !same(u) &&
    (destinations.has(u.pathname)||/^\/(?:life\/)?(?:modules(?:\/|$)|home\/|choose-workspace|logout|auth\/start)/.test(u.pathname)
      || (workspace==='life')!==u.pathname.startsWith('/life/')));
  // Observe intent only. Committing on pagehide leaves cancelled navigations,
  // validation failures, exports and links to a new tab completely alone.
  window.navigation?.addEventListener('navigate',e=>{
    if(!e.destination.sameDocument)destination=local(e.destination.url);
  });
  document.addEventListener('click',event=>{
    const a=event.target.closest?.('a[href]');
    if(a && !a.hasAttribute('download') && !event.ctrlKey && !event.metaKey && !event.shiftKey &&
       !event.altKey && (!a.target||a.target==='_self'))destination=local(a.href);
  },true);
  document.addEventListener('submit',e=>{if(e.target.action)destination=local(e.target.action);},true);
  window.addEventListener('apex:workspace-transition-start',()=>{switching=true;});
  for(const event of ['apex:workspace-transition-return','apex:workspace-transition-failed'])window.addEventListener(event,()=>{switching=false;destination=null;});
  window.addEventListener('pagehide',()=>{
    if(replacing)return;
    retired=chooser || crosses(destination);
    if(retired){
      if(main)mark(defaults(location.href));
      forget();
    }else if(main && same(local(location.href))){
      rememberList();
      const surface=document.getElementById('apexMainContent');
      visit.viewport={top:surface?.scrollTop||0,window:window.scrollY,at:Date.now()};
      write(visit);mark();
    }
  });
  // BFCache restores the old DOM. For a retired list get one authorized
  // default document, without replaying a saved filter or submitting a form.
  window.addEventListener('pageshow',event=>{
    if(event.persisted){
      destination=null;switching=false;
      const draft=window.ApexWorkspaceSwitch?.hasUnsavedChanges() || document.querySelector('[data-workspace-dirty="true"]');
      if(!draft && (retired || read()?.id!==id) && (main || chooser || detail)){
        replaceOnce(defaults(location.href).href);return;
      }
      retired=false;
      if(!main && !chooser && !detail)write(visit);
    }
    if(traversal || event.persisted)resetChoosers();
  },true);
  window.addEventListener('popstate',event=>{
    if(replacing){event.stopImmediatePropagation();return;}
    if(!main || !same(local(location.href)))return;
    if(event.state?.apexListVisit && event.state.apexListVisit!==id){
      event.stopImmediatePropagation();
      const clean=defaults(location.href);
      if(freshTraversal){mark(clean);return;}
      replaceOnce(clean.href);
    }
  },true);
  document.addEventListener('apex:results-updated',()=>{freshTraversal=false;});
  // Never derive a fresh return from a different visit. Keep explicit record
  // and action destinations, and the authorized scope supplied by the server.
  function restoreDetailBack(){
    if(!detail || !continuing || !visit.url)return;
    const target=local(visit.url);
    if(!same(target))return;
    for(const a of document.querySelectorAll('#apexMainContent a[href],.aurora-breadcrumb a[href]')){
      if(!same(local(a.href)) || a.closest('[data-ar-return-explicit="true"]'))continue;
      if(a.search && a.search!==base.search)continue;
      if(a.matches('#apexPageBack,.aurora-breadcrumb a,[data-ar-detail-back] a:first-child') || /\bback\b|^cancel$/i.test(a.textContent))a.href=target.href;
    }
  }
  restoreDetailBack();
  function restoreReturn(link){
    if(!detail||!continuing||!visit.url||!link.href||link.closest('[data-ar-return-explicit=true]'))return;
    const target=local(visit.url), original=local(link.href);
    if(!same(target)||!same(original)||target.username||target.password)return;
    // Explicit module scope and return anchors override remembered list state.
    for(const name of new Set(original.searchParams.keys())){
      target.searchParams.delete(name);
      original.searchParams.getAll(name).forEach(v=>target.searchParams.append(name,v));
    }
    if(original.hash)target.hash=original.hash;
    link.href=target.href;
  }
  if(main && continuing && visit.viewport && Date.now()-visit.viewport.at<1800000 &&
     visit.url===relative(local(location.href)) && !document.querySelector('#inventory-stock-adjustment')){
    const snapshot=visit.viewport;
    delete visit.viewport;write(visit);
    addEventListener('load',()=>requestAnimationFrame(()=>{
      if(retired||replacing||window.ApexTabActivity?.active===false)return;
      const area=document.getElementById('apexMainContent');
      if(area&&!area.scrollTop&&snapshot.top)area.scrollTop=snapshot.top;
      if(!window.scrollY&&snapshot.window)window.scrollTo(0,snapshot.window);
    }),{once:true});
  }
  window.ApexListVisit=Object.freeze({id,path,restoreReturn,get replacing(){return replacing;},
    get current(){return !retired && !replacing;},get continuing(){return continuing;}});
})();

/* Shared presentation only. Existing handlers continue to own every action. */
(() => {
  'use strict';
  const modalRoot='.erp-modal,.internal-detail-page,.ar-detail-page';
  const prepareTable=table=>{
    if(table.dataset.layoutKey||table.classList.contains('apex-shared-layout'))return;
    const head=[...(table.tHead?.rows?.[0]?.cells||[])];
    head.forEach((h,i)=>{
      if(!/\b(qty|quantity|ordered|dispatched|remaining|confirmed|available|value|price|amount)\b/i.test(h.textContent))return;
      h.classList.add('internal-number');
      for(const body of table.tBodies)for(const row of body.rows){if(row.cells.length===head.length&&[...row.cells].every(c=>c.colSpan===1))row.cells[i].classList.add('internal-number');}
    });
    if(!table.closest('.table-wrap,.ar-table-wrap,.internal-table-scroll,.invoice-table-scroll')){const wrap=document.createElement('div');wrap.className='internal-table-scroll';table.before(wrap);wrap.append(table);}
  };
  function scan(root=document){
    root.querySelectorAll?.('table').forEach(t=>{if(t.closest(modalRoot))prepareTable(t);});
  }
  function init(){
    scan();
    const recordDialogs={opsDetailModal:'Sales Orders',opsBookingDetailModal:'Delivery Schedule',invoiceQuickDrawer:'Invoice List',transferOutViewModal:'Transfer Out',inventoryDetailsModal:'Active Inventory'};
    for(const [id,label] of Object.entries(recordDialogs)){
      const modal=document.getElementById(id),header=modal?.querySelector('.erp-modal-header,.apex-drawer-head'),close=header?.querySelector('.modal-close-button');
      if(!close||header.querySelector('.ar-modal-back'))continue;
      const back=document.createElement('button');back.type='button';back.className='btn btn-secondary ar-modal-back';back.textContent='← Back to '+label;back.onclick=()=>close.click();header.prepend(back);window.ApexListReturn?.decorate(back,'dialog',id+'BackToList');
    }
    document.addEventListener('click',event=>{const link=event.target.closest('a[href^="#"]');if(!link)return;const id=link.getAttribute('href').slice(1);if(!id)return;const target=document.getElementById(id);if(target?.matches('details'))target.open=true;});
    const observer=new MutationObserver(records=>{for(const record of records)for(const node of record.addedNodes){if(node.nodeType!==1)continue;if(node.matches('table')&&node.closest(modalRoot))prepareTable(node);scan(node);}});
    observer.observe(document.body,{subtree:true,childList:true});
  }
  if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',init);else init();
})();

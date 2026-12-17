(() => {
  'use strict';
  const root=document.getElementById('ff');
  if (!root || root.dataset.ffReady) return;
  root.dataset.ffReady='1';
  const rtl=root.dir==='rtl', text=(en,ar)=>rtl?ar:en, byId=id=>document.getElementById(id);
  const controls='form,table,button,a,input,select,textarea,output,dialog,details,summary,.ff-card,.ff-stat,.ff-toolbar,.ff-scroll,tr,th';
  // Stable local identities, including newly added rows. Never parse a database ID as Number.
  function identify(el) {
    if (el.id || !el.matches(controls)) return;
    const owner=el.parentElement?.closest('[id]') || root;
    const intent=el.name || el.dataset.action || (el.localName==='form' ? el.getAttribute('action') : el.dataset.layoutColumn) || el.getAttribute('href')?.split('?')[0] || '';
    const feature=el.matches('button[value],input[type=checkbox],input[type=radio]') ? el.value : '';
    const key=[owner===root?root.dataset.screen:owner.id,el.localName,intent,feature].filter(Boolean).join('-').replace(/[^\w-]+/g,'-');
    let id=key,counter=1;
    while (byId(id)) id=key+'-'+(++counter);
    el.id=id;
  }
  function stamp(area) {
    if (area.nodeType!==1 || !area.isConnected) return;
    identify(area);
    area.querySelectorAll(controls).forEach(identify);
  }
  // Use the shared section strip. Original forms and their submit handlers remain intact.
  function section(node,buttonId,expanded) {
    if(!node) return;
    const toggle=byId(buttonId);
    identify(node);
    byId('ff-control-panels').append(node);
    node.classList.add('ff-expandable');
    toggle.hidden=false;
    toggle.setAttribute('aria-controls',node.id);
    const setOpen=show=>{
      toggle.setAttribute('aria-expanded',String(show));
      node.hidden=!show;
      if(node.matches('details'))node.open=show;
    };
    setOpen(expanded);
    toggle.addEventListener('click',()=>setOpen(node.hidden));
  }
  const filter=root.querySelector('form:is(#ff-search,#cal-search,#ff-report,#ff-master-filters,#ff-mat-filter,#ship-filter,#ff-floor-filter,#ff-lines-search,#ff-teams-search,[data-ff-filters])');
  if(filter){
    const active=[...filter.elements].filter(el=>el.name&&el.value&&!el.disabled&&!el.matches('[type=hidden],[type=submit],button,[type=checkbox]:not(:checked)')&&
      !el.matches('[name=kind],[name=sort],[name=day]')&&(!el.matches('select')||el.selectedIndex>0)).length;
    byId('ff-filters-count').textContent=active?'('+active+')':'';
    section(filter,'ff-filters-toggle',active>0);
  }
  section(byId('ff-card-config'),'ff-cards-toggle',false);
  root.querySelectorAll('#ff-order-tools,#ff-floor-tools').forEach(el=>{if(!el.children.length)el.remove()});
  if(rtl){
    const label=root.querySelector('#apexPageBack span:last-child');
    if(label)label.textContent='العودة للوحدات';
  }
  stamp(root);
  // Avoid rescanning whole grids when a single result, option or notice changes.
  new MutationObserver(changes=>{
    for(const change of changes)for(const node of change.addedNodes)stamp(node);
  }).observe(root,{subtree:true,childList:true});
  root.addEventListener('wheel',e=>{if(e.target.matches('input[type=number]')&&e.target===document.activeElement)e.target.blur()},{passive:true});
  root.addEventListener('submit', e=>{
    const message=e.submitter?.dataset.ffConfirm || e.target.dataset.ffConfirm;
    if(!e.defaultPrevented && message && !window.confirm(message))e.preventDefault();
  });
  const region=byId('ff-watch');
  if (!region) return;
  const notice=byId('ff-live-notice'), message=byId('ff-live-message');
  let dirty=false,stopped=false,timer,flight=null,interval=5000;
  const markDirty=e=>{if(!e.target.closest('[data-ff-size],#ff-po-sort'))dirty=true};
  region.addEventListener('input',markDirty);
  region.addEventListener('change',markDirty);
  region.addEventListener('click',e=>{if(e.target.closest('[data-remove],#ff-new-date'))markDirty(e)});
  function warn(reason,hide=false) {
    stopped=true;clearTimeout(timer);
    message.textContent=reason;notice.hidden=false;
    if(hide){region.replaceChildren();region.hidden=true}
  }
  const denied=()=>warn(text('Access changed. Check your permissions before continuing.','تغيرت الصلاحيات. تحقق من صلاحياتك قبل المتابعة.'),true);
  function schedule(wait=interval){
    clearTimeout(timer);
    if(window.ApexTabActivity||stopped||!region.isConnected||document.hidden||navigator.onLine===false)return;
    timer=setTimeout(sync,wait);
  }
  function ready(response) {
    if(stopped || document.hidden)return false;
    if(response.redirected || [401,403,404].includes(response.status)){denied();return false}
    if(!response.ok)throw Error('unavailable');
    return true;
  }
  async function sync(saved=false, targetUrl=null){
    if(stopped || !region.isConnected || flight || document.hidden || navigator.onLine===false)return;
    const request=flight=new AbortController();
    const timeout=setTimeout(()=>request.abort(),15000);
    try{
      const get=(url,accept)=>fetch(url,{credentials:'same-origin',cache:'no-store',signal:request.signal,erpSkipLoading:true,
        headers:{'Accept':accept,'X-Requested-With':'XMLHttpRequest'}});
      if(!saved){
        const probe=await get(region.dataset.liveUrl,'application/json');
        if(request.signal.aborted||!ready(probe))return;
        const data=await probe.json();
        if(data.actor!==root.dataset.owner){denied();return}
        interval=5000;
        if(!data.version||data.version===region.dataset.revision)return;
      }
      // The existing GET repeats current roles, customer and production-line predicates.
      // Only its visible window can be installed, never a shared or offline payload.
      const url=new URL(targetUrl||location.href,location.href);
      const po=region.hasAttribute('data-po-window');
      const browserURL=url.href;
      if(po){
        if(!targetUrl&&region.dataset.selected)url.searchParams.set('selected',region.dataset.selected);
        url.searchParams.set('_ff_window','orders');
      }
      const response=await get(url.href,'text/html');
      if(request.signal.aborted || !ready(response))return;
      const page=new DOMParser().parseFromString(await response.text(),'text/html');
      const target=page.getElementById('ff-watch');
      if(!target || target.dataset.liveUrl!==region.dataset.liveUrl || (target.dataset.owner||page.getElementById('ff')?.dataset.owner)!==root.dataset.owner){denied();return}
      if(request.signal.aborted || stopped || document.hidden)return;
      if(!saved && (dirty || region.contains(document.activeElement) && document.activeElement.matches('input,textarea,select') || region.querySelector('[data-saving="1"]'))){
        if(region.dataset.record && region.dataset.record===target.dataset.record){
          region.dataset.revision=target.dataset.revision;
          return;
        }
        // Preserve the user’s draft. Server-side revision checks still protect every write.
        warn(text('Updates available. Review before saving your changes.','توجد تحديثات. راجع أحدث البيانات قبل الحفظ.'));
        return;
      }
      const same=!po || target.dataset.selected===region.dataset.selected;
      const scrolls=[...region.querySelectorAll('[data-ff-scroll][id]')].filter(node=>same||node.id==='ff-po-list').map(node=>[node.id,node.scrollTop,node.scrollLeft]);
      const expanded=[...region.querySelectorAll('[data-ff-expanded]:not([hidden])')].map(el=>el.id);
      const open=[...region.querySelectorAll('details[open][id]')].map(el=>el.id);
      const focused=region.contains(document.activeElement)?document.activeElement.id:'';
      target.querySelectorAll('script').forEach(el=>el.remove());
      if(targetUrl)history.replaceState(history.state,'',browserURL);
      if(po){
        const currentList=byId('ff-po-list');
        const nextList=target.querySelector('#ff-po-list');
        const nextPreview=target.querySelector('#ff-po-preview');
        if(!currentList||!nextList||!nextPreview){denied();return}
        // Keep unchanged cards and the scroll container, including keyboard focus.
        const cards=[...nextList.children].map(child=>{
          const old=child.id&&byId(child.id);
          if(old && currentList.contains(old) && old.textContent===child.textContent){
            old.className=child.className;old.href=child.href;
            if(child.hasAttribute('aria-current'))old.setAttribute('aria-current','true');
            else old.removeAttribute('aria-current');
            return old;
          }
          return child;
        });
        if(cards.length!==currentList.children.length || cards.some((el,i)=>el!==currentList.children[i]))currentList.replaceChildren(...cards);
        byId('ff-po-index').querySelector('header').replaceWith(target.querySelector('header'));
        byId('ff-headers-pager').replaceWith(target.querySelector('#ff-headers-pager'));
        byId('ff-po-preview').replaceChildren(...nextPreview.childNodes);
        const opts=target.querySelector('#ff-line-options');
        region.dataset.selected=target.dataset.selected;
        const state=new URL(browserURL).searchParams;
        const filterForm=byId('ff-search');
        const applied=['q','status','line_id'];
        // A passive redraw must not discard text or an unsubmitted filter.
        if(targetUrl&&filterForm.dataset.committing==='1'){
          if(opts&&byId('ff-filter-line'))byId('ff-filter-line').replaceChildren(...opts.content.childNodes);
          for(const el of filterForm.elements){
            if(el.name && el.type!=='hidden')el.value=state.get(el.name)||'';
          }
        }
        const count=applied.filter(key=>state.get(key)).length;
        byId('ff-filters-count').textContent=count?'('+count+')':'';
      }else region.replaceChildren(...target.childNodes);
      region.dataset.revision=target.dataset.revision;
      if(target.dataset.record)region.dataset.record=target.dataset.record;
      dirty=false;
      stamp(region);
      open.forEach(id=>{if(byId(id)?.matches('details'))byId(id).open=true});
      for(const id of expanded){
        const row=byId(id);if(!row)continue;
        row.hidden=false;
        region.querySelectorAll('[data-ff-expand="'+CSS.escape(id)+'"]').forEach(b=>b.setAttribute('aria-expanded','true'));
      }
      for(const [id,y,x] of scrolls)byId(id)?.scrollTo(x,y);
      if(po&&!same)byId('ff-po-preview')?.scrollTo(0,0);
      if(focused)byId(focused)?.focus({preventScroll:true});
      document.dispatchEvent(new CustomEvent('ff:updated'));
      return true;
    }catch(e){if(e.name!=='AbortError')interval=Math.min(60000,interval*2)}
    finally{clearTimeout(timeout);if(flight===request){flight=null;schedule()}}
  }
  const pause=()=>{clearTimeout(timer);flight?.abort()};
  window.ApexLifeFlow=Object.freeze({
    async navigate(url){
      const dest=new URL(url,location.href);
      if(dest.origin!==location.origin||dest.pathname!==location.pathname)return false;
      pause();flight=null;stopped=false;notice.hidden=true;
      const indicator=window.ApexModuleLoading?.begin({
        key:'life-register-navigation',host:byId('ff-po-preview') || region,
      });
      try { return await sync(true,dest.href); }
      finally { indicator?.done(); }
    },
    refreshSaved(){
      pause();flight=null;stopped=false;notice.hidden=true;
      return sync(true);
    }
  });
  document.addEventListener('visibilitychange',()=>document.hidden?pause():schedule(200));
  window.addEventListener('offline',pause);
  window.addEventListener('online',()=>schedule(200));
  window.addEventListener('pagehide',pause);
  window.addEventListener('pageshow',e=>{if(e.persisted)schedule(200)});
  window.addEventListener('apex:workspace-transition-start',pause);
  window.addEventListener('apex:workspace-transition-return',()=>schedule(250));
  window.addEventListener('apex:workspace-access-revoked',denied);
  schedule();
})();

/* Restore presentation only; the returned page always loads fresh server data. */
(() => {
  'use strict';
  const store=window.ApexWorkspaceStorage?.session;if(!store)return;
  const key='sales-request-return:'+document.body.dataset.workspaceUserId;
  const areas=['#apexMainContent','.aw-card-list','.aw-detail'];
  document.addEventListener('click',event=>{
    const link=event.target.closest('a[data-sales-request-origin]');if(!link)return;
    const target=new URL(link.href).searchParams.get('return_to');if(!target)return;
    const state={url:target,at:Date.now(),scroll:areas.map(selector=>({selector,top:document.querySelector(selector)?.scrollTop||0,left:document.querySelector(selector)?.scrollLeft||0}))};
    try{store.setItem(key,JSON.stringify(state));}catch(_){}
  },true);
  function restore(){
    let state;try{state=JSON.parse(store.getItem(key)||'null');}catch(_){return;}
    if(!state||Date.now()-state.at>86400000)return;
    const target=new URL(state.url,location.origin);
    if(target.pathname!==location.pathname||target.search!==location.search)return;
    requestAnimationFrame(()=>requestAnimationFrame(()=>{
      for(const entry of state.scroll||[]){const box=document.querySelector(entry.selector);if(box)box.scrollTo({top:entry.top,left:entry.left,behavior:'instant'});}
      store.removeItem(key);
    }));
  }
  restore();
})();

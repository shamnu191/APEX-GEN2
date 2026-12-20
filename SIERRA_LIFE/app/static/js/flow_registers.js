/* Use existing authenticated routes. A successful edit replaces the visible register,
   never a cached transaction result. Record IDs stay strings throughout. */
(() => {
  'use strict';
  const byId=id=>document.getElementById(id), root=byId('ff');
  if(!root) return;
  const tr=(en,ar)=>root.dir==='rtl'?ar:en;
  const failure=tr('Check your access and try again.','تحقق من الصلاحيات وحاول مجدداً.');
  const saved=tr('Saved. Refresh to view the latest records.','تم الحفظ. حدّث لعرض أحدث السجلات.');
  const master=byId('ff-master-dialog'), review=byId('shortages-dialog');
  let busy=false, editorUrl='', registerDirty=false, editorDirty=false;
  const chosen=new Set();
  function notify(message,error=false,target) {
    byId('ff-register-message')?.remove();
    if(!message)return;
    const note=document.createElement('p');
    note.id='ff-register-message';
    note.className='ff-feedback '+(error?'ff-error':'ff-ok');
    note.setAttribute('role',error?'alert':'status');
    note.textContent=message;
    (target||root.querySelector('dialog[open] .ff-register,.ff-register [data-master-editor]')||byId('ff-content')).prepend(note);
    if(error)note.scrollIntoView({block:'nearest'});
  }
  async function request(url,operation,form,signal) {
    const options={cache:'no-store',credentials:'same-origin',erpSkipLoading:true,headers:{'X-Requested-With':'XMLHttpRequest','X-Apex-Material':'window'}};
    if(signal)options.signal=signal;
    else if(!form && typeof AbortSignal.timeout==='function')options.signal=AbortSignal.timeout(45000);
    if(form){
      options.method='POST';
      options.body=new FormData(form);
      options.headers['X-Apex-Material']=operation;
      options.headers.Accept='application/json';
    }
    const res=await fetch(url,options);
    if(signal&&(res.redirected||[401,403,404].includes(res.status))){denyLive();throw new Error(failure);}
    if(res.redirected) throw new Error(failure);
    if((res.headers.get('content-type')||'').includes('application/json')){
      const body=await res.json();
      if(!res.ok||!body.ok) throw new Error(body.error||body.message||failure);
      return body;
    }
    if(!res.ok||(form&&operation!=='review'))throw new Error(failure);
    const doc=new DOMParser().parseFromString(await res.text(),'text/html');
    const view=doc.getElementById(form?'procurement-review':'ff-register-window');
    if(!view||view.dataset.workspace!=='life'||view.dataset.owner!==root.dataset.owner){
      if(signal)denyLive();
      throw new Error(failure);
    }
    return doc;
  }
  function toggle(button,open){
    const row=byId(button.getAttribute('aria-controls'));
    if(!row)return;
    button.setAttribute('aria-expanded',String(open));
    row.hidden=!open;
  }
  function selection(change){
    const form=byId('shortages-selection'), scope=byId('shortages-select-scope');
    if(!form||!scope)return;
    const page=byId('shortages-select-page');
    const boxes=Array.from(form.querySelectorAll('input[type=checkbox][name=material]:not(:disabled)'));
    if(change===scope||change===page){
      if(change===page) scope.checked=false;
      else chosen.clear();
      boxes.forEach(el=>el.checked=change.checked);
    }else if(change) scope.checked=false;
    if(change) boxes.forEach(el=>el.checked?chosen.add(el.value):chosen.delete(el.value));
    else boxes.forEach(el=>el.checked=scope.checked||chosen.has(el.value));
    const selected=boxes.filter(b=>b.checked).length;
    page.checked=selected>0&&selected===boxes.length;
    page.disabled=!boxes.length;
    page.indeterminate=selected>0&&selected<boxes.length;
    const total=scope.checked?Number(scope.dataset.total):chosen.size;
    byId('shortages-selected-count').textContent=total+tr(' selected',' محدد');
    byId('shortages-request').disabled=!total||total>500;
    form.querySelectorAll('[data-other-page]').forEach(el=>el.remove());
    if(!scope.checked){
      for(const value of chosen)if(!byId('shortages-check-'+value)){
        const input=document.createElement('input');
        input.type='hidden';input.name='material';input.id='shortages-chosen-'+value;
        input.value=value;input.dataset.otherPage='1';form.append(input);
      }
    }
  }
  root.addEventListener('apex:filters-cleared',e=>{
    if(e.target.matches(filters)){
      const size=e.target.querySelector('[name=size]');
      if(size)size.value=grid()?.querySelector('.ff-pager input[name=size]')?.value||'10';
    }
  });
  root.addEventListener('change',e=>{
    if(e.target.matches('#shortages-select-page,#shortages-select-scope,#shortages-selection [name=material]'))selection(e.target);
  });
  selection();
  const grid=()=>root.querySelector('#shortages-grid,#ff-master-grid,#ff-material-grid,#ff-line-register');
  const filters='#shortages-search,#ff-master-filters,#ff-mat-filter,#ff-lines-search';
  function updateFilters(doc){
    const active=root.querySelector(filters);
    const updated=active&&doc.getElementById(active.id);
    if(!updated)return;
    active.replaceChildren(...updated.childNodes);
    const count=Array.from(active.elements).filter(el=>el.name&&el.name!=='sort'&&el.value&&
      !el.matches('[type=hidden],button')&&(!el.matches('select')||el.selectedIndex>0)).length;
    byId('ff-filters-count').textContent=count?'('+count+')':'';
    const next=doc.querySelector('#ff-export-finished,#ff-export-raw');
    const existing=document.querySelector('#ff-export-finished,#ff-export-raw');
    if(existing&&next){existing.replaceWith(next);return;}
    if(existing)existing.remove();
    if(next)root.querySelector('#ff-master-grid').closest('.ff-register').querySelector('.ff-register-head').append(next);
  }
  function preserveScroll(old){
    const scroll=[byId('apexMainContent'),document.scrollingElement,...old.querySelectorAll('.ff-scroll')]
      .filter(Boolean).map(el=>[el,el.scrollTop,el.scrollLeft]);
    return ()=>scroll.forEach(([el,top,left])=>{
      const current=el.isConnected?el:byId(el.id);
      if(current){current.scrollTop=top;current.scrollLeft=left;}
    });
  }
  async function refresh(url=location.href,paging=false,filtering=false,signal){
    const doc=await request(url,null,null,signal);
    if(signal?.aborted)return;
    // A user may begin editing while the authorized fragment is in flight.
    // Recheck immediately before replacing nodes, not only before the fetch.
    if(signal&&backgroundBlocked()){showLiveChanges();return false;}
    const old=grid();
    const current=old&&doc.getElementById(old.id);
    if(!current)throw new Error(failure);
    const expanded=Array.from(old.querySelectorAll('.ff-open-row[aria-expanded=true]'),el=>el.id);
    const details=Array.from(old.querySelectorAll('details[open]:not(.ff-related)'),el=>el.id);
    const all=byId('shortages-select-scope')?.checked;
    const restore=preserveScroll(old);
    // The shared filter rail owns the original form and the user's pending edits.
    if(filtering){
      updateFilters(doc);
      chosen.clear();
    }
    current.querySelector('#ff-mat-filter')?.remove();
    const issues=doc.getElementById('ff-master-issues');
    if(issues)byId('ff-master-issues').replaceWith(issues);
    old.replaceWith(current);
    expanded.forEach(id=>{if(byId(id))toggle(byId(id),true)});
    details.forEach(id=>{if(byId(id))byId(id).open=true});
    if(paging&&!filtering&&all&&byId('shortages-select-scope'))byId('shortages-select-scope').checked=true;
    selection();
    if(paging){
      history.replaceState(history.state,'',url);
      window.ApexAppliedReports?.commit(url);
      const size=current.querySelector('.ff-pager [name=size]')?.value;
      if(size)root.querySelectorAll('#ff-control-panels input[name=size]').forEach(el=>el.value=size);
    }
    queueMicrotask(restore);
    return true;
  }
  async function loadEditor(url,signal){
    const current=master?.querySelector('[data-master-editor]');
    const doc=await request(url,null,null,signal);
    if(signal&&(signal.aborted||!master?.open||!current?.isConnected||editorDirty||
                editorUrl!==url||backgroundBlocked()))return;
    const area=doc.querySelector('[data-master-editor]');
    if(!area)throw new Error(failure);
    if(signal&&area.id!==current.id)throw new Error(failure);
    editorDirty=false;
    editorUrl=url;
    if(master){
      area.querySelector('#ff-back-to-master').textContent=tr('Close','إغلاق');
      master.replaceChildren(area);
      if(!master.open)master.showModal();
    }else{
      root.querySelector('[data-master-editor]').replaceWith(area);
      history.replaceState(history.state,'',url);
    }
    document.dispatchEvent(new CustomEvent('ff:master-loaded',{detail:area}));
  }
  async function run(task,element){
    if(busy)return;
    busy=true;
    const editor=element.closest('[data-master-editor]');
    if(editor)editor.inert=true;
    if(element.matches(filters))element.inert=true;
    element.setAttribute('aria-busy','true');
    notify('');
    // run() is the interactive path. Passive revision checks use request()
    // directly and never mount an indicator or extend a foreground request.
    const read=element.matches('a,form[method="get"],form:not([method])');
    const indicator=read ? window.ApexModuleLoading?.begin({
      key:'life-register',host:editor || byId('ff-content') || grid(),
    }) : null;
    try{await task();}
    catch(error){notify(error.message||failure,true,element.closest('.ff-sources>td'));}
    finally{
      indicator?.done();
      if(editor)editor.inert=false;
      if(element.matches(filters))element.inert=false;
      element.removeAttribute('aria-busy');
      busy=false;
    }
  }
  [master,review].filter(Boolean).forEach(dialog=>{
    dialog.addEventListener('cancel',event=>{if(busy)event.preventDefault()});
    dialog.addEventListener('close',()=>dialog.replaceChildren());
  });
  document.addEventListener('click',event=>{
    const related=byId('ff-material-views');
    if(related&&!related.contains(event.target))related.open=false;
  });
  document.addEventListener('keydown',event=>{
    if(event.key==='Escape'&&byId('ff-material-views'))byId('ff-material-views').open=false;
  });
  root.addEventListener('click',event=>{
    const button=event.target.closest('.ff-open-row');
    if(button)return toggle(button,button.getAttribute('aria-expanded')!=='true');
    const link=event.target.closest('a');
    if(!link||event.defaultPrevented||event.ctrlKey||event.metaKey||event.shiftKey||event.altKey)return;
    if(link.matches('#shortages-clear,#ff-mat-clear,#ff-master-reset,#ff-line-clear')){
      event.preventDefault();
      // Clearing only resets pending criteria. Enter or Search applies them in either language.
      const form=link.closest('form');
      if(window.ApexResults)window.ApexResults.clear(form);
      else form.reset();
    }else if((master?.open&&link.id==='ff-back-to-master')||(review?.open&&link.id==='procurement-back')){
      event.preventDefault();
      if(!busy)link.closest('dialog').close();
    }else if(link.matches('[data-master-open],#ff-bom-history a')){
      event.preventDefault();
      if(!link.matches('#ff-versions .ff-btn'))run(()=>loadEditor(link.href),link);
    }else if(grid()?.contains(link)&&link.closest('.ff-pager')){
      event.preventDefault();
      run(()=>refresh(link.href,true),link);
    }
  });
  root.addEventListener('submit',event=>{
    if(event.defaultPrevented)return;
    const form=event.target;
    if(form.matches(filters)){
      event.preventDefault();
      const url=new URL(location.href);
      url.search=new URLSearchParams(new FormData(form)).toString();
      run(()=>refresh(url.href,true,true),form);
      return;
    }
    if(form.closest('.ff-pager')&&(grid()?.contains(form)||form.closest('#ff-bom-history'))){
      event.preventDefault();
      const editor=!!form.closest('#ff-bom-history');
      const url=new URL(editor&&editorUrl?editorUrl:location.href,location.origin);
      url.search=new URLSearchParams(new FormData(form)).toString();
      run(()=>editor?loadEditor(url.href):refresh(url.href,true),form);
      return;
    }
    const operation=form.getAttribute('id')==='shortages-selection'?'review':
        form.getAttribute('id')==='procurement-confirm'&&review?'submit':
        form.getAttribute('id')==='ff-item-save'?'save':
        form.matches('#ff-conversion-panel form')?'rate':
        form.matches('[data-material-plan]')?'plan':
        form.matches('[data-material-supply]')?'supply':null;
    if(!operation)return;
    event.preventDefault();
    run(async()=>{
      const data=await request(form.getAttribute('action'),operation,form);
      if(operation==='review'){
        const section=data.getElementById('procurement-review');
        if(!section)throw new Error(failure);
        review.replaceChildren(section);
        review.showModal();
        return;
      }
      if(operation==='submit'){
        review.close();
        chosen.clear();
      }
      if(operation==='save'&&master)master.close();
      registerDirty=false;
      try{
        if(operation==='rate'||(operation==='save'&&!master)){
          await loadEditor(data.url);
          if(operation==='rate'&&byId('ff-conversion-panel'))byId('ff-conversion-panel').open=true;
        }else await refresh();
      }catch{
        if(form.isConnected)form.querySelectorAll('button[type=submit],button:not([type])').forEach(el=>el.disabled=true);
        notify(saved,true);
        return;
      }
      notify(data.message);
    },form);
  });
  document.addEventListener('ff:master-imported',()=>run(refresh,byId('ff-master-grid')));

  // Reuse the existing signed-in revision service and visible-window renderer.
  // An unchanged clock downloads no register. A changed register never replaces
  // a user's supply-plan draft or committed search filters.
  if(!grid()?.dataset.materialLive)return;
  let timer, liveFlight=null, stopped=false, paused=false, interval=5000;
  const protectDraft=event=>{
    if(event.target.closest('[data-master-editor]'))editorDirty=true;
    if(event.target.closest('[data-material-plan],[data-material-supply]'))registerDirty=true;
  };
  // Adding/removing a recipe row can be a button-only edit.
  master?.addEventListener('click',event=>{
    if(event.target.closest('button')&&event.target.closest('[data-master-editor]'))editorDirty=true;
  });
  root.addEventListener('input',protectDraft);
  root.addEventListener('change',protectDraft);
  function backgroundBlocked(){
    const dialog=root.querySelector('dialog[open]');
    return registerDirty||(dialog&&(dialog!==master||!editorUrl||editorDirty||
      !byId('ff-master-finished')||dialog.querySelector('input:focus,textarea:focus,select:focus'))) ||
      (grid()?.contains(document.activeElement)&&document.activeElement.matches('input,textarea,select'));
  }
  function showLiveChanges(){
    const notice=byId('ff-live-notice');
    if(notice){
      byId('ff-live-message').textContent=tr('Stock or demand changed. Your edits are retained; saving checks the latest balances.','تغير المخزون أو الطلب. تم الاحتفاظ بتعديلاتك؛ يتحقق الحفظ من أحدث الأرصدة.');
      notice.hidden=false;
    }
  }
  function pauseLive(){clearTimeout(timer);liveFlight?.abort();}
  function denyLive(){
    stopped=true;pauseLive();
    chosen.clear();
    for(const dialog of [master,review].filter(Boolean)){
      if(dialog.open&&typeof dialog.close==='function')dialog.close();
      dialog.removeAttribute('open');
      dialog.replaceChildren();
    }
    root.querySelector(filters)?.replaceChildren();
    byId('ff-master-issues')?.replaceChildren();
    byId('ff-export-finished')?.remove();
    grid()?.replaceChildren();
    notify(tr('Access changed. Check your permissions before continuing.','تغيرت الصلاحيات. تحقق من صلاحياتك قبل المتابعة.'),true);
  }
  function scheduleLive(wait=interval){
    clearTimeout(timer);
    if(window.ApexTabActivity||stopped||paused||!root.isConnected||document.hidden||navigator.onLine===false)return;
    timer=setTimeout(pollLive,wait);
  }
  async function pollLive(){
    if(stopped||paused||liveFlight||document.hidden||navigator.onLine===false)return;
    if(busy){scheduleLive();return;}
    const controller=liveFlight=new AbortController();
    const timeout=setTimeout(()=>controller.abort(),15000);
    let ownsBusy=false;
    try{
      const current=grid();
      if(!current?.dataset.materialLive)return;
      const response=await fetch(current.dataset.materialLive,{credentials:'same-origin',cache:'no-store',
        signal:controller.signal,erpSkipLoading:true,headers:{Accept:'application/json','X-Requested-With':'XMLHttpRequest'}});
      if(controller.signal.aborted)return;
      if(response.redirected||[401,403,404].includes(response.status)){denyLive();return;}
      if(!response.ok)throw Error('unavailable');
      const data=await response.json();
      if(data.actor!==root.dataset.owner){denyLive();return;}
      interval=5000;
      if(busy||!data.version||data.version===grid()?.dataset.materialRevision)return;
      if(backgroundBlocked()){
        showLiveChanges();
        return;
      }
      busy=true;ownsBusy=true;
      // Reload only the same pristine item. A failed fetch leaves the previous
      // revision intact so a later tick can recover without a manual reload.
      if(master?.open&&editorUrl)await loadEditor(editorUrl,controller.signal);
      if(controller.signal.aborted||backgroundBlocked())return;
      const applied=await refresh(location.href,false,false,controller.signal);
      if(applied){
        if(byId('ff-live-notice'))byId('ff-live-notice').hidden=true;
        document.dispatchEvent(new CustomEvent('ff:updated'));
      }
    }catch(error){if(error.name!=='AbortError')interval=Math.min(60000,interval*2);}
    finally{
      clearTimeout(timeout);
      if(ownsBusy)busy=false;
      if(liveFlight===controller)liveFlight=null;
      scheduleLive();
    }
  }
  document.addEventListener('visibilitychange',()=>document.hidden?pauseLive():scheduleLive(200));
  window.addEventListener('offline',pauseLive);
  window.addEventListener('online',()=>scheduleLive(200));
  window.addEventListener('pagehide',()=>{paused=true;pauseLive();});
  window.addEventListener('pageshow',event=>{if(event.persisted){paused=false;scheduleLive(200);}});
  window.addEventListener('apex:workspace-transition-start',()=>{paused=true;pauseLive();});
  window.addEventListener('apex:workspace-transition-return',()=>{paused=false;scheduleLive(250);});
  window.addEventListener('apex:workspace-access-revoked',denyLive);
  scheduleLive();
})();

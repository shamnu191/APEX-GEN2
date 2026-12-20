/* 0164: explicit, read-only GET result updates. No event suppression on business
 * forms; no fetch monkeypatch, private payload cache, scripts or router takeover.
 * The applied URL is authoritative for pagination/export. Pending controls stay
 * untouched until their own Search/Apply action. */
(() => {
  'use strict';
  if(window.ApexResults)return;
  const adapters=[];let controller=null,ticket=0,busyURL='',lastError=null;
  const selectedKeys=['po_id','item_page','selected_invoice','invoice_item_page','queue_selected','open','open_inventory','open_shipment','selected_request','request_id','schedule_selected','open_booking'];
  const main=()=>document.getElementById('apexMainContent');
  const visible=node=>node&&node.isConnected&&!node.closest('[hidden]')&&node.getClientRects().length;
  const ownURL=value=>{const url=new URL(value,location.href);if(url.origin!==location.origin||url.pathname!==location.pathname)throw Error('Results must remain in this module and workspace.');return url;};
  const clean=node=>{node.querySelectorAll('script').forEach(script=>script.remove());return node;};
  function replaceChildren(current,next){if(current&&next)current.replaceChildren(...Array.from(clean(next).childNodes));}
  function clear(form){
    if(!form)return;
    for(const field of form.elements){if(!field.name||field.disabled||!field.matches('input,select,textarea'))continue;
      if(['workspace','csrf_token','sort','dir','direction','queue_order','per_page','tab'].includes(field.name))continue;
      if(field.type==='hidden'){field.value='';continue;}
      if(['checkbox','radio'].includes(field.type)){field.checked=false;continue;}
      field.value=field.tagName==='SELECT'?(field.options[0]?.value||''):(field.dataset.clearDefault||'');field.setCustomValidity('');field.removeAttribute('aria-invalid');
    }
    document.querySelectorAll('[data-aw-invoice-filter]').forEach(proxy=>{const source=[...form.elements].find(field=>field.name===proxy.dataset.awInvoiceFilter);if(source)proxy.value=source.value;});
    form.dispatchEvent(new CustomEvent('apex:filters-cleared',{bubbles:true}));
  }
  function error(host,message,retry){
    lastError?.remove();const box=document.createElement('div');box.id='apex-results-error';box.className='apex-results-error';box.setAttribute('role','alert');
    const copy=document.createElement('span');copy.textContent=message;const button=document.createElement('button');button.type='button';button.id='apex-results-retry';button.className='btn btn-secondary';button.textContent='Retry';button.onclick=retry;box.append(copy,button);host.classList.add('apex-data-local-host');host.append(box);lastError=box;
  }
  function swapPager(currentRoot,nextRoot){
    const current=[...currentRoot.querySelectorAll('.pagination-row')],next=[...nextRoot.querySelectorAll('.pagination-row')];
    current.forEach((pager,index)=>{if(next[index])pager.replaceWith(clean(next[index]));});
  }
  function adapter(){
    for(const item of adapters)if(item.active())return item;
    const split=main()?.querySelector('[data-record-preview]');
    if(split&&!document.getElementById('invoiceWorkspace'))return {
      host:split.querySelector('.aw-index')||split,
      prepare(doc,options={}){const next=doc.querySelector('[data-record-preview]');if(!next||next.dataset.recordPreview!==split.dataset.recordPreview)throw Error('Result layout did not match this module.');
        return ()=>{
          if(options.cardsOnly){
            const list=split.querySelector('.aw-card-list'),top=list?.scrollTop||0,left=list?.scrollLeft||0;
            replaceChildren(split.querySelector('.aw-index'),next.querySelector('.aw-index'));
            const replacement=split.querySelector('.aw-card-list');if(replacement){replacement.scrollTop=top;replacement.scrollLeft=left;}
            return;
          }
          window.ApexPreview?.cancel();replaceChildren(split,next);
          const currentStats=main().querySelector('.aw-stats'),nextStats=doc.querySelector('#apexMainContent .aw-stats');replaceChildren(currentStats,nextStats);
          const currentTable=document.querySelector('#opsTable'),nextTable=doc.querySelector('#opsTable');if(currentTable&&nextTable){replaceChildren(currentTable.tBodies[0],nextTable.tBodies[0]);swapPager(currentTable.closest('.panel'),nextTable.closest('.panel'));}
        };
      }
    };
    const schedule=document.getElementById('deliverySchedule');
    if(schedule)return {host:document.getElementById('scheduleRecords').parentElement,
      prepare(doc,options={}){const next=doc.getElementById('deliverySchedule');if(!next||!next.querySelector('#scheduleRecords'))throw Error('Delivery Schedule results were missing.');return()=>{
        const list=document.getElementById('scheduleRecords'),top=list.scrollTop,left=list.scrollLeft;
        replaceChildren(document.getElementById('scheduleRecords'),next.querySelector('#scheduleRecords'));swapPager(schedule,next);
        const count=schedule.querySelector('.schedule-queue-head .aw-badge'),nextCount=next.querySelector('.schedule-queue-head .aw-badge');if(count&&nextCount)count.textContent=nextCount.textContent;
        if(options.cardsOnly){list.scrollTop=top;list.scrollLeft=left;return;}
        const a=document.querySelector('#opsBookingTable tbody'),b=doc.querySelector('#opsBookingTable tbody');replaceChildren(a,b);
        const changedTab=schedule.dataset.tab!==next.dataset.tab;
        schedule.dataset.tab=next.dataset.tab||'pending';schedule.dataset.page=next.dataset.page||'1';schedule.dataset.selected=next.dataset.selected||'';
        replaceChildren(document.getElementById('scheduleStatusViews'),doc.getElementById('scheduleStatusViews'));
        const views=document.getElementById('scheduleStatusViews');if(views)views.dataset.currentTab=schedule.dataset.tab;
        const filterTab=document.getElementById('scheduleFilterTab');if(filterTab)filterTab.value=schedule.dataset.tab;
        if(changedTab){for(const field of document.querySelectorAll('[name="cf_status"],[data-booking-column-filter="status"]'))field.value='';}
        document.dispatchEvent(new CustomEvent('apex:schedule-results-updated',{detail:{selected:next.dataset.selected||''}}));
      };}};
    const table=main()?.querySelector('#opsTable,table[data-layout-key="tasks.list"]');
    if(table)return {host:table.closest('.table-wrap'),prepare(doc){const selector=table.id?'#'+CSS.escape(table.id):'table[data-layout-key="tasks.list"]',next=doc.querySelector(selector);if(!next?.tBodies[0])throw Error('The result table was not returned.');return()=>{replaceChildren(table.tBodies[0],next.tBodies[0]);swapPager(table.closest('.panel')||main(),next.closest('.panel')||doc.getElementById('apexMainContent'));};}};
    return null;
  }
  // Capture the new links before an adapter moves nodes out of the response.
  // Only publish them once the matching grid has successfully been committed.
  // A server-generated href carries route-specific scope, aliases and defaults.
  function prepareReports(doc,url){
    const reports=new Map();
    for(const link of doc.querySelectorAll('a[data-apex-list-report][href]')){
      const target=new URL(link.getAttribute('href'),url);
      if(target.origin!==location.origin)continue;
      for(const key of ['page','po_page','invoice_page','item_page','per_page'])target.searchParams.delete(key);
      for(const key of ['queue_order','action_required'])if(url.searchParams.has(key))target.searchParams.set(key,url.searchParams.get(key));
      reports.set(link.dataset.apexListReport,{target,full:link.getAttribute('data-full-export-url')});
    }
    return ()=>{
      for(const link of document.querySelectorAll('a[data-apex-list-report]')){
        const report=reports.get(link.dataset.apexListReport);
        if(!report){
          link.removeAttribute('href');link.setAttribute('aria-disabled','true');
          link.dataset.reportUnavailable='true';
          continue;
        }
        link.href=report.target.href;
        if(report.full)link.setAttribute('data-full-export-url',report.full);else link.removeAttribute('data-full-export-url');
        delete link.dataset.reportUnavailable;link.removeAttribute('aria-disabled');
      }
    };
  }
  // Retire outstanding result tickets with the document. Switching a live
  // workspace tab leaves this document and its last committed result intact.
  window.addEventListener('pagehide',()=>{
    ++ticket;
    controller?.abort();
    busyURL=null;
  });
  async function refresh(value,{historyMode='push',cardsOnly=false}={}){
    if(window.ApexListVisit?.current===false)return false;
    const active=adapter();if(!active)return false;
    let url;try{url=ownURL(value);}catch(e){error(active.host,e.message,()=>{});return false;}
    if(busyURL===url.href)return false;
    controller?.abort();controller=new AbortController();const ownController=controller,request=++ticket;busyURL=url.href;
    const actor=document.body.dataset.workspaceUserId||'',workspace=document.body.dataset.workspace||'healthcare';
    const y=scrollY,x=scrollX,host=active.host;
    lastError?.remove();lastError=null;host.setAttribute('aria-busy','true');
    const task=window.ApexModuleLoading?.begin({host,key:'explicit-results',updating:true,immediate:true});
    let timedOut=false;const timeout=setTimeout(()=>{timedOut=true;ownController.abort();},45000);
    try{
      const response=await fetch(url.href,{credentials:'same-origin',cache:'no-store',redirect:'error',signal:ownController.signal,erpSkipLoading:true,headers:{Accept:'text/html','X-Requested-With':'XMLHttpRequest','X-APEX-Results':'explicit','X-APEX-Cards-Only':cardsOnly?'1':'0'}});
      if(!response.ok)throw Error(response.status===401||response.status===403?'Your session or permissions changed. Sign in or contact Healthcare Admin.':`Results could not load (HTTP ${response.status}).`);
      if(!(response.headers.get('Content-Type')||'').includes('text/html'))throw Error('Unexpected results response. Your applied filters were not changed.');
      const doc=new DOMParser().parseFromString(await response.text(),'text/html');
      if(request!==ticket||window.ApexListVisit?.current===false)return false;
      if(ownController.signal.aborted)throw new DOMException('Request cancelled','AbortError');
      if(!doc.getElementById('apexMainContent')||doc.body.dataset.workspace!==workspace||(doc.body.dataset.workspaceUserId||'')!==actor||document.body.dataset.workspace!==workspace||(document.body.dataset.workspaceUserId||'')!==actor)throw Error('The response did not match your authenticated workspace. No content was replaced.');
      const commitReports=prepareReports(doc,url);
      const apply=active.prepare(doc,{cardsOnly}); // Validate required regions before changing history/content.
      apply();
      const scheduleResult=document.getElementById('deliverySchedule');
      if(scheduleResult){url.searchParams.set('tab',scheduleResult.dataset.tab||'pending');if(url.searchParams.has('page'))url.searchParams.set('page',scheduleResult.dataset.page||'1');}
      for(const field of main().querySelectorAll('form[method=get] select[name]')){
        if(['sort','dir','direction','queue_order','page','per_page'].includes(field.name))continue;
        const form=field.form,other=form?.id?doc.getElementById(form.id):doc.querySelector('form[method=get]');
        const fresh=other&&[...other.elements].find(control=>control.tagName==='SELECT'&&control.name===field.name);
        if(!fresh)continue;const pending=field.value,oldLabel=field.selectedOptions[0]?.textContent||pending;
        field.replaceChildren(...Array.from(fresh.options).map(option=>option.cloneNode(true)));
        if(pending&&![...field.options].some(option=>option.value===pending))field.append(new Option(oldLabel,pending));
        field.value=pending;
      }
      // A same-list history traversal restores applied controls as well as rows.
      if(historyMode==='none')for(const form of main().querySelectorAll('form[method=get]')){
        if(form.closest('dialog,.erp-modal')||new URL(form.action).pathname!==url.pathname)continue;
        const fresh=form.id?doc.getElementById(form.id):doc.querySelector('#apexMainContent form[method=get]');
        if(!fresh)continue;
        for(const field of form.elements){
          if(!field.name||field.type==='hidden'||!field.matches('input,select,textarea'))continue;
          const value=fresh.elements.namedItem(field.name);
          if(!value)continue;
          if(['checkbox','radio'].includes(field.type))field.checked=[...fresh.elements].some(el=>el.name===field.name&&el.value===field.value&&el.checked);
          else if(field.multiple)for(const opt of field.options)opt.selected=[...value.selectedOptions].some(o=>o.value===opt.value);
          else {
            if(field.tagName==='SELECT'&&value.value&&![...field.options].some(o=>o.value===value.value))
              field.add(new Option(value.selectedOptions[0]?.text||value.value,value.value));
            field.value=value.value;
          }
        }
      }
      if(historyMode==='push')history.pushState(history.state,'',url);else if(historyMode==='replace')history.replaceState(history.state,'',url);
      commitReports();
      window.ApexAppliedReports?.commit(url);
      document.dispatchEvent(new CustomEvent('apex:results-updated',{detail:{url:url.href,cardsOnly}}));
      document.dispatchEvent(new Event('apex:queue-ready'));window.ApexEmptyPreviews?.scan();window.ApexTableViewport?.refresh();
      requestAnimationFrame(()=>{if(request===ticket)window.scrollTo(x,y);});return true;
    }catch(e){if(request===ticket&&(e.name!=='AbortError'||timedOut))error(host,timedOut?'Results took too long. Your applied filters are unchanged.':e.message,()=>refresh(url,{historyMode,cardsOnly}));return false;}
    finally{clearTimeout(timeout);task?.done();if(request===ticket){busyURL='';host.setAttribute('aria-busy','false');}}
  }
  function formURL(form){
    const url=ownURL(form.action||location.href);url.search='';
    for(const [key,value] of new FormData(form)){const text=String(value).trim();if(text)url.searchParams.append(key,text);}
    selectedKeys.forEach(key=>url.searchParams.delete(key));['page','po_page','item_page','invoice_page'].forEach(key=>url.searchParams.delete(key));return url;
  }
  function handleSubmit(event){
    const form=event.target;if(!(form instanceof HTMLFormElement)||form.method.toLowerCase()!=='get'||form.target&&form.target!=='_self'||form.id==='invoiceFiltersForm'||form.closest('.erp-modal,dialog')||!main()?.contains(form)||!adapter())return;
    if(!form.reportValidity()||window.apexDateRanges?.validate(form)===false){event.preventDefault();return;}
    event.preventDefault();event.stopImmediatePropagation();refresh(formURL(form));
  }
  document.addEventListener('submit',handleSubmit,true);
  document.addEventListener('apex:list-size',event=>{
    if(event.defaultPrevented||!adapter()||document.getElementById('invoiceWorkspace')||!main()?.contains(event.target))return;
    const control=event.target.closest('[data-list-size]');if(!control)return;
    event.preventDefault();const url=ownURL(location.href);
    url.searchParams.set('per_page',String(event.detail.per_page));url.searchParams.set(control.dataset.pageParam||'page','1');
    selectedKeys.forEach(key=>url.searchParams.delete(key));
    void refresh(url);
  });
  document.addEventListener('click',event=>{
    if(event.defaultPrevented||event.button!==0||event.ctrlKey||event.metaKey||event.shiftKey||event.altKey)return;
    const link=event.target.closest('a[href]');if(!link||!main()?.contains(link)||link.hasAttribute('download')||link.closest('.erp-modal,dialog'))return;
    const form=link.closest('form[method=get]');
    if(form&&/^clear(?: filters)?$/i.test(link.textContent.trim())){event.preventDefault();event.stopImmediatePropagation();clear(form);return;}
    if(!adapter()||document.getElementById('invoiceWorkspace'))return;
    if(link.closest('.pagination-row,.aw-index .aw-pager')){
      event.preventDefault();event.stopImmediatePropagation();const target=ownURL(link.href);
      const actionRequired=new URL(location.href).searchParams.get('action_required');
      if(actionRequired&&!target.searchParams.has('action_required'))target.searchParams.set('action_required',actionRequired);
      refresh(target);
    }
  },true);
  // Back/Forward uses the applied URL; unsent edits never become request criteria.
  window.addEventListener('popstate',()=>{if(adapter())refresh(location.href,{historyMode:'none'});});
  for(const name of ['pagehide','apex:workspace-transition-start','apex:workspace-access-revoked'])window.addEventListener(name,()=>{ticket++;controller?.abort();busyURL='';lastError?.remove();});
  function lookupButton(input,run){
    if(!input||input.dataset.explicitSearchButton)return;
    input.dataset.explicitSearchButton='true';const controls=document.createElement('div');controls.className='apex-lookup-controls';
    const button=document.createElement('button');button.type='button';button.className='btn btn-secondary btn-small';button.textContent='Search';
    button.setAttribute('aria-label','Search '+(input.getAttribute('aria-label')||input.placeholder||'matches'));
    input.before(controls);controls.append(input,button);
    button.addEventListener('mousedown',event=>event.preventDefault());
    button.addEventListener('click',async event=>{event.preventDefault();event.stopPropagation();if(button.disabled||input.disabled||input.readOnly)return;button.disabled=true;input.focus();try{await run();}finally{button.disabled=false;}});
    return button;
  }
  window.ApexResults=Object.freeze({register:item=>adapters.push(item),supports:()=>Boolean(adapter()),refresh,clear,formURL,lookupButton});
})();

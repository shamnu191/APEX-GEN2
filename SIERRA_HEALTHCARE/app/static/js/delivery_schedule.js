/* 0162: read-only Healthcare selection; no queue/KPI refresh or navigation fallback. */
(() => {
  'use strict';
  const root=document.getElementById('deliverySchedule');
  if(!root || root.dataset.ready)return;
  root.dataset.ready='true';
  const panel=document.getElementById('schedulePreview'),queue=document.getElementById('scheduleRecords');
  const empty=panel.innerHTML;let ticket=0,controller=null,selected='',savedScroll=null;
  const valid=id=>/^(?:(?:drq|asn):)?[1-9][0-9]{0,18}$/.test(String(id))&&BigInt(String(id).replace(/^(?:drq|asn):/,''))<=9223372036854775807n;
  const pause=()=>{root.dataset.paused=String(document.hidden||Boolean(selected)||!root.getClientRects().length);};
  document.addEventListener('visibilitychange',pause);pause();
  if(window.IntersectionObserver){new IntersectionObserver(entries=>{root.dataset.paused=String(document.hidden||Boolean(selected)||!entries[0].isIntersecting);}).observe(root);}
  function clear(){++ticket;controller?.abort();selected='';panel.innerHTML=empty;panel.setAttribute('aria-busy','false');highlight();pause();}
  function highlight(){for(const row of queue.querySelectorAll('[data-schedule-id]')){const active=row.dataset.scheduleId===selected;row.classList.toggle('is-selected',active);row.setAttribute('aria-pressed',String(active));}}
  function updateSelectedStatus(article){
    const row=[...queue.querySelectorAll('[data-schedule-id]')].find(node=>node.dataset.scheduleId===selected);
    const old=row?.querySelector('.schedule-status');
    const current=article.querySelector('.schedule-preview-status,.drq-preview-header-0202 [data-delivery-status-code],.asn-header-actions [data-status]');
    if(!old||!current)return;
    const badge=current.cloneNode(true);badge.classList.add('schedule-status');
    if(old.classList.contains('aw-badge'))badge.classList.add('aw-badge');
    if(old.classList.contains('sc-status'))badge.classList.add('sc-status');
    if(old.id)badge.id=old.id;else badge.removeAttribute('id');
    old.replaceWith(badge);
  }
  async function load(id,{history=false}={}){
    if(!valid(id))return;
    if(String(id)===selected&&panel.getAttribute('aria-busy')==='true'&&controller&&!controller.signal.aborted)return;
    controller?.abort();controller=new AbortController();const now=++ticket;selected=String(id);highlight();pause();
    if(history){const url=new URL(location.href);url.searchParams.delete('open_booking');url.searchParams.set('schedule_selected',selected);window.history.pushState(null,'',url);}
    panel.setAttribute('aria-busy','true');panel.scrollTop=0;
    panel.replaceChildren(window.ApexModuleLoading?.localCard('Delivery Schedule') || 'Loading delivery schedule…');
    try{
      const isRequest=selected.startsWith('drq:'),isASN=selected.startsWith('asn:');
      const template=isASN?root.dataset.asnPreviewTemplate:(isRequest?root.dataset.requestPreviewTemplate:root.dataset.previewTemplate);
      const identity=(isRequest||isASN)?selected.slice(4):selected;
      const url=new URL(template.replace(/\/0(?=\/|$)/,'/'+identity),location.href);
      if(url.origin!==location.origin)throw Error('Invalid preview address.');
      const response=await fetch(url,{signal:controller.signal,credentials:'same-origin',cache:'no-store',redirect:'error',erpSkipLoading:true,headers:{Accept:'text/html','X-APEX-Preview':'record'}});
      if(now!==ticket)return;
      if(!response.ok)throw Error(response.status===401||response.status===403?'Session expired or access denied. Sign in again or contact Healthcare Admin.':'The delivery schedule could not be loaded ('+response.status+').');
      if(!(response.headers.get('Content-Type')||'').includes('text/html') || response.headers.get('X-APEX-Preview-Record')!==selected || response.headers.get('X-APEX-Workspace')!=='healthcare')throw Error('Unexpected preview response. No navigation was performed.');
      const html=await response.text();if(now!==ticket)return;
      const fragment=document.createElement('template');fragment.innerHTML=html;
      const article=fragment.content.querySelector('[data-schedule-record]');
      if(!article||article.dataset.scheduleRecord!==selected||article.dataset.workspace!=='healthcare'||fragment.content.querySelector('script'))throw Error('The preview did not match the selected booking.');
      updateSelectedStatus(article);panel.replaceChildren(fragment.content);panel.scrollTop=0;document.dispatchEvent(new Event('apex:asn-preview-ready'));
      if(savedScroll?.key===selected){panel.scrollTop=savedScroll.panel;queue.scrollTop=savedScroll.queue;savedScroll=null;}
      if(article.dataset.scheduleTab&&article.dataset.scheduleTab!==root.dataset.tab)void refreshRecord(selected);
    }catch(error){
      if(now!==ticket||error.name==='AbortError')return;
      const box=document.createElement('div');box.className='schedule-error';box.setAttribute('role','alert');
      const text=document.createElement('p');text.textContent=error.message||'Preview unavailable.';
      const retry=document.createElement('button');retry.type='button';retry.className='btn btn-secondary';retry.textContent='Retry';retry.addEventListener('click',()=>load(selected));
      box.append(text,retry);panel.replaceChildren(box);
    }finally{if(now===ticket)panel.setAttribute('aria-busy','false');}
  }
  async function refreshRecord(id){
    if(!valid(id)||!window.ApexResults?.supports())return false;
    savedScroll={key:String(id),panel:panel.scrollTop,queue:queue.scrollTop};
    const url=new URL(location.href);url.searchParams.delete('open_booking');
    url.searchParams.delete('status');url.searchParams.delete('cf_status');
    url.searchParams.set('schedule_selected',String(id));
    return window.ApexResults.refresh(url,{historyMode:'replace'});
  }
  window.ApexSchedule0271=Object.freeze({refreshRecord});
  document.addEventListener('click',event=>{
    if(event.defaultPrevented||event.button!==0||event.ctrlKey||event.metaKey||event.shiftKey||event.altKey)return;
    const link=event.target.closest('a[data-schedule-tab]');if(!link)return;
    event.preventDefault();savedScroll=null;
    if(window.ApexResults?.supports())void window.ApexResults.refresh(link.href);
  });
  document.addEventListener('change',event=>{
    if(event.target.id!=='scheduleOutcomeStatus')return;
    const url=new URL(location.href);url.searchParams.set('tab','closed');
    for(const key of ['page','schedule_selected','open_booking','cf_status'])url.searchParams.delete(key);
    if(event.target.value)url.searchParams.set('status',event.target.value);else url.searchParams.delete('status');
    if(window.ApexResults?.supports())void window.ApexResults.refresh(url);
  });
  queue.addEventListener('click',event=>{const row=event.target.closest('[data-schedule-id]');if(row){event.preventDefault();load(row.dataset.scheduleId,{history:true});}});
  document.getElementById('scheduleOrder').addEventListener('change',event=>{const url=new URL(location.href);url.searchParams.set('queue_order',event.target.value==='oldest'?'oldest':'newest');url.searchParams.set('page','1');url.searchParams.delete('open_booking');if(selected)url.searchParams.set('schedule_selected',selected);window.ApexResults?.supports()?window.ApexResults.refresh(url):location.assign(url);});
  document.addEventListener('apex:schedule-results-updated',event=>{clear();const id=event.detail?.selected;if(valid(id))load(id);});
  document.addEventListener('apex:booking-updated',event=>{
    const id=String(event.detail?.id||'');
    let children=[];try{children=JSON.parse(panel.querySelector('[data-schedule-booking-ids]')?.dataset.scheduleBookingIds||'[]').map(String);}catch{}
    if(id===selected||children.includes(id))void refreshRecord(selected);
  });
  document.addEventListener('apex:delivery-action-updated',event=>{
    const data=event.detail||{},id=data.request_id?'drq:'+String(data.request_id):String(data.booking_id||data.id||'');
    const row=[...queue.querySelectorAll('[data-schedule-id]')].find(node=>node.dataset.scheduleId===id);
    if(row||id===selected)void refreshRecord(id);
  });
  // Applied list navigation, including Back/Forward, is handled once by the
  // existing explicit-results adapter, which then selects the exact preview.
  if(valid(root.dataset.selected))load(root.dataset.selected);
})();

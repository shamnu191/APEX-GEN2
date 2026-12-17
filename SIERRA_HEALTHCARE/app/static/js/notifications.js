/* One lightweight coordinator. Operational pages are never refreshed here. */
(() => {
  'use strict';

  const $ = id => document.getElementById(id);
  const mount = $('apexActivityConfig');
  if (!mount || window.ApexActivityCenter) return;
  let cfg;
  try { cfg = JSON.parse(mount.textContent); } catch (_) { return; }

  const workspace = String(cfg.workspace);
  const user = String(cfg.user_id || '');
  const bell = $('notificationBell');
  const badge = $('notificationBellCount');
  const panel = $('notificationPanel');
  const list = $('notificationPanelList');
  const toast = $('apexCompactReminder');
  const title = $('apexCompactReminderTitle');

  if (!user || !bell || !badge || !panel || !toast) return;
  const valid = () => running &&
    document.documentElement.dataset.workspace === workspace &&
    String(document.body.dataset.workspaceUserId || '') === user;
  const count = value => Number.isSafeInteger(value) && value >= 0;
  const url = value => {
    if (!(value instanceof URL) && (typeof value !== 'string' || !value.trim())) return null;
    try {
      const result = new URL(value instanceof URL ? value.href : value, location.href);
      return result.origin === location.origin && /^https?:$/.test(result.protocol) &&
        (!result.searchParams.has('workspace') || result.searchParams.get('workspace') === workspace) &&
        (workspace === 'life' ? /^\/life(?:\/|$)/.test(result.pathname) : !/^\/life(?:\/|$)/.test(result.pathname))
        ? result : null;
    } catch (_) { return null; }
  };
  const context = data => {
    if (String(data?.user_id || '') !== user || data.workspace !== workspace){
      if(data?.user_id && data?.workspace)window.ApexTabs?.revoke();
      throw new Error('Workspace context changed.');
    }
    return data;
  };
  const icon = kind => {
    const element = n('span', 'apex-activity-icon');
    element.setAttribute('aria-hidden', 'true');
    element.innerHTML = '<svg viewBox="0 0 24 24">' + (kind === 'check'
      ? '<path d="m5 12 4 4L19 6"/>'
      : '<rect x="4" y="3" width="16" height="18" rx="3"/><path d="m7 8 1 1 2-2M12 8h5m-10 6 1 1 2-2M12 14h5"/>') + '</svg>';
    return element;
  };
  const date = value => {
    if (!value) return null;
    const text = String(value);
    const result = new Date(/[zZ]$|[+-]\d\d:?\d\d$/.test(text) ? text : text + 'Z');
    return isNaN(result.getTime()) ? null : result;
  };
  const age = value => {
    const parsed = date(value);
    if (!parsed) return '';
    const seconds = Math.max(0, (Date.now() - parsed.getTime()) / 1000);
    return seconds < 60 ? 'Just now' : seconds < 3600 ? Math.floor(seconds / 60) + ' min ago' :
      seconds < 86400 ? Math.floor(seconds / 3600) + ' hr ago' : Math.floor(seconds / 86400) + ' days ago';
  };
  const fullDate = value => date(value) ? new Intl.DateTimeFormat('en-GB', {
    timeZone: 'Asia/Riyadh', day: '2-digit', month: '2-digit', year: 'numeric',
    hour: '2-digit', minute: '2-digit'
  }).format(date(value)).replaceAll('/', '-') : '';

  const n = (tag, cls, value) => {
    const element = document.createElement(tag);
    if (cls) element.className = cls;
    if (value !== undefined) element.textContent = String(value);
    return element;
  };
  function position() {
    const top = Math.max(8, (document.querySelector('.topbar')?.getBoundingClientRect().bottom || 56) + 8);
    document.documentElement.style.setProperty('--apex-activity-top', top + 'px');
    if (!panel.hidden) {
      const bound = bell.getBoundingClientRect();
      const width = panel.getBoundingClientRect().width;
      panel.style.left = Math.max(10, Math.min(bound.right - width, innerWidth - width - 10)) + 'px';
      panel.style.right = 'auto';
    }
  }
  function pagination(host, page, pages, total, prefix, navigate) {
    host.replaceChildren();
    host.hidden = pages <= 1;
    if (pages <= 1) return;
    const previous = n('button', '', '‹ Previous');
    const next = n('button', '', 'Next ›');
    previous.type = next.type = 'button';
    previous.id = prefix + 'Previous';
    next.id = prefix + 'Next';
    previous.disabled = page <= 1;
    next.disabled = page >= pages;
    previous.addEventListener('click', () => navigate(page - 1));
    next.addEventListener('click', () => navigate(page + 1));
    host.append(previous, n('span', '', page + ' / ' + pages + ' · ' + total.toLocaleString()), next);
  }


  let running = false, summary, busy = false, waiters = [], channel, lock, source, release;
  let sequence = 0, panelPage = 1, pageRevision = 0, generation = 0, retry, alarm;
  const access=(()=>{try{return JSON.parse($('apexQuickModulesState')?.textContent||'null');}catch(_){return null;}})();
  const namespace=['apex','actions','0337',workspace,user,
    access?.cache_scope || 'session',access?.catalog_revision || ''].join(':');
  const endpoint = url(cfg.count_url);
  if (!endpoint) return;
  const register = document.querySelector('.notification-page-panel');
  const promiseDone = () => {
    busy=false;
    for (const cb of waiters.splice(0)) cb();
  };
  function closePanel(focus=false) {
    if (panel.hidden) return;
    panel.hidden = true;
    sequence++;
    bell.setAttribute('aria-expanded','false');
    if (focus) bell.focus();
  }
  async function loadPanel(page=1, requested=false) {
    if (!valid() || panel.hidden) return;
    const seq=++sequence;
    const target=url(cfg.feed_url);
    target.searchParams.set('view','actions');
    target.searchParams.set('page',String(page));
    target.searchParams.set('per_page','10');
    if(requested && window.ApexModuleLoading)list.replaceChildren(window.ApexModuleLoading.localCard('Action Required'));
    list.setAttribute('aria-busy','true');
    try {
      const response=await fetch(target,{erpSkipLoading:true,cache:'no-store',headers:{Accept:'application/json'}});
      if (!response.ok || response.redirected) throw new Error();
      const data=context(await response.json());
      if (seq!==sequence || !valid() || !Array.isArray(data.records)) return;
      panelPage = data.page;
      const scroll=list.scrollTop;
      list.replaceChildren();
      if (!data.records.length) {
        list.append(n('p','apex-activity-empty',data.ready?'No pending actions.':'Preparing pending actions…'));
      }
      for (const row of data.records) {
        const href=url(row.url);
        if (!href || !row.pending) continue;
        const link=n('a','apex-information-row');
        link.id='apex-notification-'+row.id;
        link.href=href.href;
        link.dataset.notificationId=row.id;
        const copy=n('span'), side=n('span','apex-notification-row-meta');
        copy.append(n('strong','',row.title || 'Action required'));
        copy.append(n('p','',row.reference || row.message || ''));
        if(row.category) copy.append(n('small','apex-notification-category',row.category));
        side.append(n('span','apex-notification-pending','Pending'));
        const time=n('time','',age(row.created_at));
        time.title=fullDate(row.created_at);
        side.append(time);
        link.append(icon('action'),copy,side);
        list.append(link);
      }
      list.scrollTop=scroll;
      pagination($('notificationPanelPagination'),data.page,data.pages,data.total,'apexNotification',loadPanel);
      $('notificationPanelStatus').textContent=data.total.toLocaleString()+' pending';
    } catch (_) {
      if (seq!==sequence) return;
      list.replaceChildren(n('p','apex-activity-empty','Pending actions unavailable.'));
      const retry=n('button','btn btn-secondary','Retry');
      retry.onclick=()=>loadPanel(page,true);
      list.append(retry);
      $('notificationPanelPagination').hidden=true;
    } finally {
      if(seq===sequence) list.setAttribute('aria-busy','false');
    }
  }
  // Refresh just the current filtered page when its pending projection changed.
  async function refreshRegister() {
    if (!register || !valid()) return;
    const rev=++pageRevision;
    try {
      const response=await fetch(location.href,{erpSkipLoading:true,cache:'no-store',headers:{'X-Requested-With':'XMLHttpRequest'}});
      if(!response.ok || response.redirected) throw new Error();
      const doc=new DOMParser().parseFromString(await response.text(),'text/html');
      if(rev!==pageRevision || !valid()) return;
      if(!doc.querySelector('.notification-page-panel') ||
         String(doc.body.dataset.workspaceUserId)!==user || doc.documentElement.dataset.workspace!==workspace) throw new Error();
      const dest=register.querySelector('tbody');
      dest.replaceChildren(...doc.querySelector('.notification-page-panel tbody').childNodes);
      register.querySelector('.table-wrap').nextElementSibling?.remove();
      const pager=doc.querySelector('.notification-page-panel .table-wrap').nextElementSibling;
      if(pager)register.append(pager);
      document.dispatchEvent(new CustomEvent('apex:results-updated'));
    } catch(_) {
      if(rev!==pageRevision) return;
      const row=n('tr'),td=n('td','', 'Actions changed. ');
      const reload=n('a','','Reload this page');
      reload.href=location.href;
      td.colSpan=6; td.append(reload); row.append(td);
      register.querySelector('tbody').replaceChildren(row);
    }
  }
  const alerts=[], seen=new Set();
  function showNext() {
    if(!valid() || !alerts.length || !toast.hidden || document.hidden || window.ApexTabs?.active===false) return;
    const item=alerts.shift();
    title.textContent='Delivery Request '+item.reference+' · '+item.status;
    position();
    toast.hidden=false;
    alarm=setTimeout(hideAlert,4600);
  }
  function hideAlert(){
    clearTimeout(alarm); toast.hidden=true; title.textContent='';
    showNext();
  }
  function present(item){
    if(!item?.id || seen.has(item.id) || !valid() || document.hidden || window.ApexTabs?.active===false) return;
    seen.add(item.id);
    if(seen.size>128)seen.delete(seen.values().next().value);
    const key=namespace+':delivery';
    const claim=()=>{
      if(!valid() || document.hidden || window.ApexTabs?.active===false)return;
      try{
        const recent=JSON.parse(localStorage.getItem(key)||'[]');
        if(recent.includes(item.id))return;
        localStorage.setItem(key,JSON.stringify(recent.slice(-63).concat(item.id)));
      }catch(_){}
      alerts.push(item);showNext();
    };
    if(navigator.locks) navigator.locks.request(key+':'+item.id,{ifAvailable:true},grant=>{ if(grant)claim(); }).catch(claim);
    else claim();
  }
  function paint(data,force=false){
    if(!valid() || !data?.ok || !count(data.pending_count))return;
    context(data);
    const changed=summary && summary.revision!==data.revision;
    const {alerts:items,adjustments,...minimal}=data;
    summary=minimal;
    badge.textContent=data.pending_count.toLocaleString();
    badge.hidden=data.pending_count===0;
    bell.setAttribute('aria-label','Action Required, '+data.pending_count+' pending');
    $('notificationActionTabCount').textContent=badge.textContent;
    if(changed || force){
      if(!panel.hidden)void loadPanel(panelPage);
      if(register)void refreshRegister();
    }
    for(const item of items||[])present(item);
    for(const id of adjustments||[])window.dispatchEvent(new CustomEvent('apex:stock-adjustment',{detail:{id}}));
    promiseDone();
  }
  function publish(data,force=false){
    paint(data,force);
    channel?.postMessage({data,force});
  }
  const hints=new Set();
  let queued=false,reading=false;
  function wake(tokens=[]){
    if(!valid())return;
    for(const token of tokens)hints.add(token);
    queued=true;
    if(reading)return;
    clearTimeout(retry);
    retry=setTimeout(refresh,45);
  }
  async function refresh(){
    if(!valid() || reading || !queued)return;
    const epoch=generation;
    reading=busy=true;
    queued=false;
    const batch=Array.from(hints).slice(0,28);
    const headers={Accept:'application/json','X-APEX-Action-Version':'0337'};
    if(batch.length)headers['X-APEX-Delivery-Events']=batch.join(',');
    try{
      const response=await fetch(endpoint,{cache:'no-store',headers,erpSkipLoading:true});
      if(!valid() || epoch!==generation)return;
      if(response.redirected || [401,403].includes(response.status)){
        stop(true);
        dispatchEvent(new CustomEvent('apex:workspace-access-revoked',{detail:{workspace,status:response.status}}));
        return;
      }
      if(!response.ok)throw new Error();
      const data=await response.json();
      if(!valid() || epoch!==generation)return;
      context(data);
      batch.forEach(token=>hints.delete(token));
      queued ||= !!hints.size;
      publish(data);
      if(source?.readyState===EventSource.CLOSED)connect();
    }catch(_){
      // Recovery retries only an interrupted, signalled read, never timed polling.
      if(epoch===generation && valid()) {
        source?.close();
        retry=setTimeout(()=>{if(epoch===generation)connect();},3000);
      }
    }finally{
      if(epoch===generation){reading=false;promiseDone();if(queued)wake();}
    }
  }
  function connect(){
    if(!valid())return;
    source?.close();
    const target=new URL(endpoint.href);
    target.searchParams.set('events','1');
    if(!window.EventSource){if(!summary)wake();return;}
    busy=true;
    const stream=source=new EventSource(target.href);
    stream.addEventListener('count',event=>{
      if(!valid() || stream!==source)return;
      try{
        const data=context(JSON.parse(event.data));
        publish(data,Boolean(summary));
        if(hints.size)wake();
      }catch(_){stop(true);}
    });
    stream.addEventListener('wake',event=>{
      if(!valid() || stream!==source)return;
      try{wake(JSON.parse(event.data));}catch(_){wake();}
    });
    stream.onerror=()=>{
      promiseDone();
      // CONNECTING is the browser's built-in Last-Event reconnect. Do not
      // start a second listener. CLOSED can be an authentication redirect.
      if(stream===source && stream.readyState===EventSource.CLOSED && valid()){
        wake();
      }
    };
  }
  function start(){
    if(running)return;
    running=busy=true;
    if(!valid()){stop();return;}
    if(!window.BroadcastChannel || !navigator.locks){connect();return;}
    channel=new BroadcastChannel(namespace);
    channel.onmessage=({data:m})=>{
      if(!valid())return;
      if(m?.hello && source && summary){channel.postMessage({data:summary});return;}
      if(m?.reset){stop(false);return;}
      if(m?.data){try{paint(m.data,m.force);}catch(_){stop(true);}}
    };
    // One stream for every open workspace frame and browser tab. A new
    // follower gets the latest in-memory count, never old floating alerts.
    channel.postMessage({hello:true});
    lock=new AbortController();
    const epoch=generation;
    navigator.locks.request(namespace,{signal:lock.signal},()=>{
      if(epoch!==generation || !valid())return;
      return new Promise(resolve=>{release=resolve;connect();});
    }).catch(()=>{if(epoch===generation && valid())connect();});
  }
  function stop(reset=false){
    running=false;
    generation++;
    if(reset)channel?.postMessage({reset:true});
    channel?.close();channel=null;
    source?.close();source=null;
    release?.();release=null;
    lock?.abort();lock=null;
    clearTimeout(retry);
    reading=queued=false;
    hints.clear();
    summary=null;
    closePanel();
    list.replaceChildren();
    badge.hidden=true;
    alerts.length=0;
    hideAlert();
    promiseDone();
  }
  // Preserve an explicit module filter through ordinary links/forms only.
  // Module fetch helpers preserve their own filters; no fetch/XHR interception.
  let activeAction = new URL(location.href).searchParams.get('action_required');
  const localPath = path => path.replace(/^\/life(?=\/|$)/, '').replace(/\/+$/, '') || '/';
  const pagePath = localPath(location.pathname);
  const parts = pagePath.split('/').filter(Boolean);
  const modulePrefix = '/' + parts.slice(0, parts[0] === 'operations' && parts[1] === 'invoicing' ? 2 : 1).join('/');
  function filterTarget(target) {
    return activeAction && target && !target.searchParams.has('action_required') &&
      localPath(target.pathname) !== '/' &&
      (localPath(target.pathname) === modulePrefix || localPath(target.pathname).startsWith(modulePrefix + '/')) &&
      !/\/(?:static|notifications|login|logout|workspaces)(?:\/|$)/.test(localPath(target.pathname));
  }
  function scoped(target) {
    if (filterTarget(target)) target.searchParams.set('action_required', activeAction);
    return target;
  }
  function updateFilter(data) {
    activeAction = new URL(location.href).searchParams.get('action_required');
    let banner = $('apexActiveActionFilter');
    if (!activeAction) {
      banner?.remove();
      document.querySelectorAll('[data-apex-action-filter-field]').forEach(field => field.remove());
      return;
    }
    if (!banner) {
      const content = $('apexMainContent');
      if (!content) return;
      banner = n('div', 'apex-activity-filter');
      banner.id = 'apexActiveActionFilter';
      const copy = n('span');
      const clear = n('a', '', 'Clear filter');
      const target = new URL(location.href);
      copy.id = 'apexActiveActionFilterLabel';
      clear.id = 'apexActiveActionFilterClear';
      clear.dataset.actionFilterClear = 'true';
      target.searchParams.delete('action_required');
      target.searchParams.delete('page');
      clear.href = target.href;
      banner.append(copy, clear);
      content.prepend(banner);
    }
    const group = data?.groups?.find(item => item.id === activeAction);
    $('apexActiveActionFilterLabel').textContent = group
      ? 'Action Required: ' + group.label : 'Showing the requested pending-action filter';
  }
  function formFilter(form) {
    if (!(form instanceof HTMLFormElement) || String(form.method).toLowerCase() !== 'get' ||
        form.hasAttribute('data-action-filter-clear')) return;
    const target = url(form.action || location.href);
    if (!filterTarget(target) || form.querySelector('[name="action_required"]')) return;
    const field = n('input');
    field.type = 'hidden';
    field.name = 'action_required';
    field.dataset.apexActionFilterField = 'true';
    field.value = activeAction;
    form.append(field);
  }
  if (activeAction) {
    document.querySelectorAll('form').forEach(formFilter);
    updateFilter(null);
  }
  document.addEventListener('submit', event => formFilter(event.target), true);
  for (const eventName of ['apex:results-updated', 'apex:action-filter-changed']) {
    document.addEventListener(eventName, () => updateFilter(summary));
  }

  bell.addEventListener('click',()=>{
    if(!panel.hidden){closePanel();return;}
    panel.hidden=false;
    bell.setAttribute('aria-expanded','true');
    position();
    loadPanel(panelPage,true);
  });
  $('apexCompactReminderClose').addEventListener('click',hideAlert);
  document.addEventListener('click',event=>{
    const link=event.target.closest('a[href]');
    if(link && activeAction && !link.hasAttribute('data-action-filter-clear')){
      const target=url(link.href);
      if(target && localPath(target.pathname)===pagePath)link.href=scoped(target).href;
    }
    if(!panel.contains(event.target) && !bell.contains(event.target))closePanel();
  });
  document.addEventListener('keydown',e=>{if(e.key==='Escape')closePanel(true);});
  document.addEventListener('visibilitychange',()=>{
    if(document.hidden){alerts.length=0;hideAlert();closePanel();}
  });
  addEventListener('resize',position);
  addEventListener('apex:workspace-access-revoked',()=>stop(true));
  addEventListener('apex:workspace-transition-start',()=>stop());
  addEventListener('apex:workspace-transition-return',start);
  addEventListener('pagehide',()=>stop());
  addEventListener('pageshow',event=>{if(event.persisted)start();});
  window.ApexActivityCenter=Object.freeze({
    workspace,userId:user,refresh:()=>wake(),get counting(){return busy;},
    whenCountSettles(fn){if(busy)waiters.push(fn);else fn();}
  });
  start();
})();

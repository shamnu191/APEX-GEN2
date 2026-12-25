(() => {
  'use strict';
  const config = document.getElementById('warehouseReadState')?.dataset;
  if (!config || window.ApexWarehouseReads) return;
  const pending = new Set(), read = new Set(), prefix = 'apex:healthcare:warehouse:' + config.actor + ':';
  const csrf = document.querySelector('meta[name="csrf-token"]')?.content;
  function highlight(el, value) {
    if (value) el.dataset.warehouseUnread = '1';
    else delete el.dataset.warehouseUnread;
    if (el.matches('button')) {
      if (value) el.setAttribute('aria-description','Unread request');
      else el.removeAttribute('aria-description');
    }
  }
  function show(id, value) {
    for (const el of document.querySelectorAll('[data-drq-request-id="'+id+'"],[data-warehouse-card="'+id+'"]')) {
      highlight(el,value);
    }
  }
  function decorate(row, button) {
    const id = row.dataset.drqRequestId;
    if (!id) return;
    button.dataset.warehouseCard = id;
    if (read.has(id) || pending.has(id)) highlight(row,false);
    highlight(button,Boolean(row.dataset.warehouseUnread));
  }
  async function save(id,url) {
    if (!csrf || !/^[1-9]\d{0,18}$/.test(id) || !url || read.has(id) || pending.has(id)) return;
    if (new URL(url,location.href).origin !== location.origin) return;
    pending.add(id);
    show(id,false);
    try {
      const response = await fetch(url,{method:'POST',credentials:'same-origin',cache:'no-store',
        redirect:'error',keepalive:true,erpSkipLoading:true,
        headers:{'X-CSRFToken':csrf,'X-Requested-With':'XMLHttpRequest','Content-Type':'application/json',Accept:'application/json'},
        body:JSON.stringify({opened:id})});
      const result = await response.json();
      if (!response.ok || !result.ok || result.id !== id) throw Error();
      read.add(id);
      show(id,false);
      // Back/forward cache may restore the previous DOM without requesting a list.
      if (config.id) try {sessionStorage.setItem(prefix+'return',id);} catch (_) {}
    } catch (_) {
      show(id,true);
    } finally {
      pending.delete(id);
    }
  }
  function opened(row, article) {
    const id = row.dataset.drqRequestId;
    if (!row.dataset.warehouseUnread || !article?.isConnected || article.dataset.requestId !== id ||
        document.hidden || window.ApexListVisit?.current === false || !article.getClientRects().length) return;
    void save(id,row.dataset.readUrl);
  }
  window.ApexWarehouseReads = {decorate,opened};

  // Table View navigates to a separate document. Carry only a one-shot user
  // gesture. Neither a GET, a reload nor a restored tab can acknowledge a row.
  const key = prefix+'open';
  if (config.id) {
    let intent;
    try {
      intent = JSON.parse(sessionStorage.getItem(key));
      sessionStorage.removeItem(key);
    } catch (_) { return; }
    if (intent?.id !== config.id || intent.path !== location.pathname || Date.now()-intent.at>90000 ||
        performance.getEntriesByType('navigation')[0]?.type !== 'navigate') return;
    requestAnimationFrame(() => {
      const page = document.querySelector('.ar-detail-page[data-request-id="'+config.id+'"]');
      if (!document.hidden && page?.getClientRects().length && page.querySelector('.drq-record-header'))
        void save(config.id,config.post);
    });
    return;
  }
  document.addEventListener('click',event => {
    if (!event.isTrusted || event.button !== 0 || event.altKey || event.metaKey || event.ctrlKey || event.shiftKey) return;
    const link = event.target.closest('a[data-warehouse-view]');
    if (!link) return;
    const requestId = link.closest('[data-drq-compact-preview]')?.dataset.requestId;
    const row = link.closest('tr[data-warehouse-unread][data-drq-request-id]') ||
      (requestId && document.querySelector('tr[data-warehouse-unread][data-drq-request-id="'+CSS.escape(requestId)+'"]'));
    if (!row) return;
    try {
      sessionStorage.setItem(key,JSON.stringify({id:row.dataset.drqRequestId,path:link.pathname,at:Date.now()}));
    } catch (_) {}
  },true);
  window.addEventListener('pageshow',event => {
    try {
      sessionStorage.removeItem(key);
      const id = sessionStorage.getItem(prefix+'return');
      sessionStorage.removeItem(prefix+'return');
      if (event.persisted && /^[1-9]\d{0,18}$/.test(id)) {read.add(id); show(id,false);}
    } catch (_) {}
  });
})();

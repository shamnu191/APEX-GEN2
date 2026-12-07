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
    const nav=document.querySelector('[data-page-navigation]');
    if(nav){
      if(nav.dataset.kind==='main'){
        const mainHeading=document.querySelector('.ar-heading');
        const hero=document.querySelector('#apexMainContent>.hero-strip');
        if(mainHeading)mainHeading.prepend(nav);
        else if(hero&&!window.APEX_PAGE_INFO_CONFIG){const title=hero.firstElementChild;if(title){const start=document.createElement('div');start.className='page-heading-start';title.before(start);start.append(nav,title);hero.classList.add('page-heading-with-back');}}
        // Remove duplicated parent links from action groups, keeping actions on the right.
        const target=new URL(nav.querySelector('a').href,location.href);
        document.querySelectorAll('#apexMainContent .hero-actions a,#apexMainContent .ar-heading-actions a').forEach(a=>{const u=new URL(a.href,location.href);if(u.pathname===target.pathname&&u.search===target.search&&/Back|Modules/i.test(a.textContent))a.hidden=true;});
      }
      // Navigation state contains only local URLs, scoped to the same actor and
      // workspace. It never stores permissions, record payloads or live stock.
      const key='apex141ListState:'+nav.dataset.actor+':'+nav.dataset.workspace;
      const canonical=new URL(nav.dataset.listUrl,location.href);
      const state=()=>{try{return JSON.parse(window.ApexWorkspaceStorage.session.getItem(key)||'{}');}catch{return {};}};
      if(nav.dataset.kind==='main'){
        const saved=state();saved[location.pathname]={url:location.pathname+location.search,time:Date.now()};
        try{window.ApexWorkspaceStorage.session.setItem(key,JSON.stringify(saved));}catch{}
      }else{
        const saved=state()[canonical.pathname];
        if(saved&&Date.now()-saved.time<1800000){try{const url=new URL(saved.url,location.origin);if(url.origin===location.origin&&url.pathname===canonical.pathname&&url.pathname!==location.pathname)nav.querySelector('a').href=url.pathname+url.search;}catch{}}
      }
    }

    if(nav){
      // Consolidate existing Previous/Next controls next to the content Back link.
      document.querySelectorAll('.ar-detail-nav>a:not(:first-child)').forEach(a=>nav.append(a));
      if(nav.dataset.kind==='detail'&&nav.children.length===1){
        try{const saved=JSON.parse(window.ApexWorkspaceStorage.session.getItem('apex139RecordNavigation')||'null');
          if(saved&&saved.actor===nav.dataset.actor&&saved.workspace===nav.dataset.workspace&&Date.now()-saved.time<1800000&&new URL(saved.list,location.origin).pathname===new URL(nav.dataset.listUrl,location.origin).pathname){
            const here=new URL(location.href);
            const i=saved.urls.findIndex(r=>{const candidate=new URL(r.url,location.origin);return candidate.pathname===here.pathname&&candidate.searchParams.get('dispatch_line_id')===here.searchParams.get('dispatch_line_id');});
            if(i>=0)for(const [n,label] of [[i-1,'← Previous'],[i+1,'Next →']]){const row=saved.urls[n];if(!row)continue;const url=new URL(row.url,location.origin);if(url.origin!==location.origin)continue;const a=document.createElement('a');a.className='btn btn-secondary';a.href=url.href;a.textContent=label;nav.append(a);}
          }
        }catch{}
      }
    }
    const recordDialogs={opsDetailModal:'Sales Orders',opsBookingDetailModal:'Delivery Schedule',invoiceQuickDrawer:'Invoice List',transferOutViewModal:'Transfer Out',inventoryDetailsModal:'Active Inventory'};
    for(const [id,label] of Object.entries(recordDialogs)){
      const modal=document.getElementById(id),header=modal?.querySelector('.erp-modal-header,.apex-drawer-head'),close=header?.querySelector('.modal-close-button');
      if(!close||header.querySelector('.ar-modal-back'))continue;
      const back=document.createElement('button');back.type='button';back.className='btn btn-secondary ar-modal-back';back.textContent='← Back to '+label;back.onclick=()=>close.click();header.prepend(back);
    }
    document.addEventListener('click',event=>{const link=event.target.closest('a[href^="#"]');if(!link)return;const id=link.getAttribute('href').slice(1);if(!id)return;const target=document.getElementById(id);if(target?.matches('details'))target.open=true;});
    const observer=new MutationObserver(records=>{for(const record of records)for(const node of record.addedNodes){if(node.nodeType!==1)continue;if(node.matches('table')&&node.closest(modalRoot))prepareTable(node);scan(node);}});
    observer.observe(document.body,{subtree:true,childList:true});
  }
  if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',init);else init();
})();

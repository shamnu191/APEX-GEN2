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
      // Navigation state contains only local URLs, scoped to the same actor and
      // workspace. It never stores permissions, record payloads or live stock.
      const key='apex141ListState:'+nav.dataset.actor+':'+nav.dataset.workspace;
      const state=()=>{try{return JSON.parse(window.ApexWorkspaceStorage.session.getItem(key)||'{}');}catch{return {};}};
      if(nav.dataset.kind==='main'){
        const saved=state();saved[location.pathname]={url:location.pathname+location.search,time:Date.now()};
        try{window.ApexWorkspaceStorage.session.setItem(key,JSON.stringify(saved));}catch{}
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

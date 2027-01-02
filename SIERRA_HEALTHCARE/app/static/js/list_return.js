/* The original route, tab, history and dirty-state handlers retain ownership.
 * Only explicitly marked actions and registered list/detail pairs participate. */
(() => {
  'use strict';
  const main=document.getElementById('apexMainContent');
  if(!main||window.ApexListReturn)return;
  const ar=node=>node.closest('[lang]')?.lang==='ar'||node.closest('[dir]')?.dir==='rtl'||
    document.documentElement.lang==='ar'||document.documentElement.dir==='rtl';
  function decorate(node,kind='page',identity='apexBackToList'){
    const arabic=ar(node);
    node.id ||= identity;
    node.dataset.listReturn=kind;
    node.dataset.pageInfoKeep='';
    node.dataset.enterManaged='true';
    const label=arabic?'العودة إلى القائمة':'Back to List';
    node.setAttribute('aria-label',label);
    const text=(arabic?'→ ':'← ')+label;
    if(node.textContent!==text)node.textContent=text;
    return node;
  }
  const splitSel='.aw-split,.ar-split,.iv-split,.wf-grid,.osh-list-layout';
  const masters='.aw-index,.ar-queue,.iv-index,.wf-queue-frame,.osh-queue,#dispatched-index,#ship-po-index';
  const detailSel='.aw-detail,.ar-detail,.iv-detail,.osh-preview,#icPreview,#asnPreview,#glPreview,#commitmentPreview,#dispatched-preview,#ship-po-preview,#entryListPreview,.entry-list-preview';
  const parts=(parent,match)=>Array.from(parent.children).find(el=>el.matches(match));
  const keyOf=(split,detail)=>split.id||split.dataset.recordPreview||detail.id||
    split.closest('[data-layout-key],[id]')?.id||'record';
  function registered(split){
    const detail=parts(split,detailSel), master=parts(split,masters);
    if(!detail||!master||split.closest('dialog,.erp-modal,[data-am-exempt]'))return;
    watchPane(split);watchPane(detail);
    const key=keyOf(split,detail);
    let back=parts(detail,'[data-list-return="pane"]');
    const full=detail.querySelector('#invoiceReturnToRegister');
    if(full){
      if(full.parentNode!==detail||(!full.hidden&&detail.firstElementChild!==full))
        detail.prepend(full);
      watchPane(full);
      if(!full.hasAttribute('data-page-info-keep'))decorate(full,'full');
    }
    const loaded=detail.dataset.previewRecord||detail.querySelector('[data-workflow-record],.dn-detail-head,.iv-detail-title,.ar-detail-head,.aw-detail-head,[data-record-header],.wf-detail-head');
    const card=!loaded && master.querySelector('[aria-selected="true"],[aria-pressed="true"],.is-selected,.iv-record.active,.aw-record.active,.ar-record.active,.wf-card.active,[aria-current="true"]');
    const selected=loaded||(card&&!detail.querySelector('.ar-empty,.aw-empty,.iv-empty'));
    if(!selected||full&&!full.hidden||detail.hidden||detail.getAttribute('aria-busy')==='true'){
      if(back)back.remove();
      return;
    }
    if(!back){
      back=document.createElement('button');back.type='button';
      back.className='btn btn-secondary';
      back.onclick=()=>{
        // This is a focus change. Keep the record, draft, tab and both pane scroll offsets.
        const current=master.querySelector('[aria-selected="true"],[aria-pressed="true"],.is-selected,.iv-record.active,.aw-record.active,.ar-record.active,.wf-card.active,[aria-current="true"]')||master;
        if(!current.hasAttribute('tabindex')&&!current.matches('button,a,input'))current.tabIndex=-1;
        current.focus({preventScroll:true});
        const box=master.getBoundingClientRect(), frame=main.getBoundingClientRect();
        if(box.bottom<=frame.top||box.top>=frame.bottom||box.right<=detail.getBoundingClientRect().left&&box.top<frame.top-40)
          master.scrollIntoView({block:'nearest',inline:'nearest'});
        else if(box.bottom<=detail.getBoundingClientRect().top+2)master.scrollIntoView({block:'start'});
      };
      detail.prepend(back);decorate(back,'pane','apexListReturn-'+key);
    }else if(detail.firstElementChild!==back)detail.prepend(back);
  }
  function header(){
    const info=main.querySelector('[data-page-navigation]')?.dataset;
    const flagged=Array.from(main.querySelectorAll('[data-list-exit]')).filter(n=>!n.closest('dialog,.erp-modal,[hidden]'));
    const nav=main.querySelector('.internal-detail-nav,.ar-detail-nav,.page-return-nav');
    const local=nav?.querySelector(':scope > a[href]');
    const destination=info?.kind==='detail'&&info.listUrl?new URL(info.listUrl,location.href):null;
    const samePath=a=>destination&&a?.origin===location.origin && a.pathname===destination.pathname;
    let control=flagged[0]||(samePath(local)?local:null);
    if(!control&&destination&&destination.origin===location.origin&&destination.pathname!==location.pathname&&
       !main.querySelector('#ff,#apexTaskDesk,[data-list-return],.internal-detail-nav,.ar-detail-nav,[data-list-skip]')&&
       !/^\/(life\/)?(?:modules|admin|home|profile|settings)(?:\/|$)/.test(destination.pathname)){
      control=document.createElement('a');control.href=destination.href;
      control.className='btn btn-secondary';
    }
    if(!control)return;
    // Drop only alternate exits belonging to the same view. Cancel and wizard controls stay.
    for(const alt of flagged.slice(1))if(alt.href===control.href)alt.remove();
    if(local&&local!==control&&local.href===control.href)local.remove();
    const keep=control.closest('[data-ar-detail-back],.internal-detail-nav,.ar-detail-nav');
    const host=keep||document.createElement('nav');
    host.classList.add('apex-list-heading');
    host.dataset.pageInfoKeep='';
    if(!keep){
      const screen=control.closest('[data-list-header]')||main;
      screen.prepend(host);
    }
    if(host.firstElementChild!==control)host.prepend(control);
    decorate(control);
    window.ApexListVisit?.restoreReturn?.(control);
  }
  window.ApexListReturn=Object.freeze({decorate,registered});
  header();
  for(const node of main.querySelectorAll('[data-list-return]'))decorate(node,node.dataset.listReturn);
  // Observe changed panes only. Coalesce fragments, never refetch list data.
  const pending=new Set();
  let queued=false;
  function schedule(split){
    if(!split)return;
    pending.add(split);
    if(queued)return;
    queued=true;queueMicrotask(()=>{
      queued=false;
      for(const n of pending)if(n.isConnected)registered(n);
      pending.clear();
    });
  }
  // Only subscribed split panes can change selection through attributes.
  // Per-cell visibility, table interactions and upload progress elsewhere
  // should never enqueue a return-navigation scan.
  const observed=new WeakSet();
  const attrs=new MutationObserver(changes=>{
    for(const {target} of changes)if(target.isConnected)schedule(target.closest(splitSel));
  });
  function watchPane(node){
    if(observed.has(node))return;
    observed.add(node);
    attrs.observe(node,{attributes:true,attributeFilter:['data-preview-record','aria-busy','data-invoice-detail-page','hidden']});
  }
  const watch=new MutationObserver(changes=>{
    for(const change of changes){
      const el=change.target;
      if(!el.isConnected || el.nodeType!==1)continue;
      if(el.matches(splitSel)){schedule(el);continue;}
      if(el.matches(detailSel)){
        if(change.addedNodes.length!==1 || !change.addedNodes[0].dataset?.listReturn)schedule(el.closest(splitSel));
        continue;
      }
      // Table cell text and other leaf updates cannot add a split pane.
      if(!change.addedNodes.length || !el.childElementCount)continue;
      let skip;
      for(const n of change.addedNodes){
        if(n.nodeType!==1 || !n.isConnected || n.matches('tr,td,option,span,button,svg,li'))continue;
        if(n.matches(splitSel)){schedule(n);continue;}
        if(!n.childElementCount)continue;
        skip??=!!el.closest(splitSel+',table,dialog,.erp-modal');
        if(skip)break;
        n.querySelectorAll(splitSel).forEach(schedule);
      }
    }
  });
  watch.observe(main,{subtree:true,childList:true});
  main.querySelectorAll(splitSel).forEach(schedule);
})();

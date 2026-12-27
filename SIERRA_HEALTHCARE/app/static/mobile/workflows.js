/* Presentation adapters. All stored values, mutations and permission checks
   belong to the original ERP views. This script never fetches on layout change. */
(() => {
  'use strict';
  const $=id=>document.getElementById(id);
  const mobile=()=>['phone','tablet'].includes(document.documentElement.dataset.apexLayout);
  const element=(tag,cls,text)=>{
    const n=document.createElement(tag);
    n.className=cls;
    if(text!=null)n.textContent=String(text);
    return n;
  };
  function button(label,action) {
    const b=element('button','mwf-btn',label);
    b.type='button';
    b.dataset.enterManaged='true';
    b.addEventListener('click',action);
    return b;
  }
  function stat(name,value) {
    const box=element('div','mwf-stat');
    box.append(element('small','',name),element('strong','',value));
    return box;
  }
  function group(value) {
    return String(value||'—').replace(/\B(?=(\d{3})+(?!\d))/g,',');
  }
  function sale() {
    const panel=document.querySelector('[data-record-preview="po_id"] > .aw-detail');
    const header=panel?.querySelector('[data-po-ordered]');
    if(!header || header.querySelector('.mwf-totals'))return;
    const info=header.dataset, totals=element('div','mwf-controls mwf-totals');
    if(info.poDate)header.querySelector('h2')?.after(element('small','mwf-controls mwf-date',info.poDate));
    totals.append(stat('Ordered',group(info.poOrdered)),stat('Invoiced',group(info.poInvoiced)),stat('Remaining',group(info.poRemaining)));
    header.querySelector('.aw-actions')?.before(totals);
    const facts=panel.querySelector(':scope > .aw-facts');
    if(facts) {
      const toggle=button('Customer & order details',()=>{
        const open=toggle.getAttribute('aria-expanded')!=='true';
        toggle.setAttribute('aria-expanded',String(open));
      });
      toggle.classList.add('mwf-controls','mwf-disclose');
      toggle.setAttribute('aria-expanded','false');
      const summary=[...facts.querySelectorAll('.aw-fact strong')];
      const peek=element('div','mwf-controls mwf-classification');
      for(const index of [0,4])if(summary[index]?.textContent)peek.append(element('span','',summary[index].textContent));
      header.prepend(peek);
      facts.before(toggle);
    }
    const items=$('awSalesItems');
    if(!items)return;
    const bar=element('div','mwf-controls mwf-find');
    const input=element('input','mwf-query');
    input.type='search';
    input.maxLength=120;
    input.placeholder='PO line, item or code';
    input.setAttribute('aria-label','Find lines in this order');
    input.enterKeyHint='search';
    input.dataset.enterManaged='true';
    const params=new URL(location.href).searchParams;
    // Keep an explicit return route where the host only remembers the module.
    // Construct against the local authorized invoice register, never a supplied URL.
    const invoiceLink=$('awSalesInvoices')?.querySelector('a[href]');
    const via=params.get('via_invoice');
    if(invoiceLink&&params.get('via_po')===panel.dataset.previewRecord&&/^[1-9]\d{0,18}$/.test(via)){
      const back=element('a','mwf-btn mwf-controls','‹ Back to invoice');
      const url=new URL(invoiceLink.href);
      url.search='';
      url.searchParams.set('selected',via);
      back.href=url.href;
      header.querySelector('.aw-actions')?.append(back);
    }
    if(params.get('line_for')===panel.dataset.previewRecord)input.value=params.get('line_find')||'';
    function apply() {
      const url=new URL(location.href),value=input.value.trim();
      const id=panel.dataset.previewRecord;
      if(!id||panel.getAttribute('aria-busy')==='true')return;
      url.searchParams.set('po_id',id);
      url.searchParams.set('item_page','1');
      if(value){
        url.searchParams.set('line_find',value);
        url.searchParams.set('line_for',id);
      }else{
        url.searchParams.delete('line_find');
        url.searchParams.delete('line_for');
      }
      input.blur();
      if(window.ApexPreview?.load)window.ApexPreview.load(panel.closest('[data-record-preview]'),url.href);
      else location.assign(url.href);
    }
    input.addEventListener('keydown',e=>{
      if(e.key==='Enter'&&!e.isComposing){e.preventDefault();e.stopPropagation();apply();}
    });
    bar.append(input,button('Find',apply));
    items.querySelector('.aw-section-title')?.after(bar);
  }
  let pager;
  const rows=()=>[...document.querySelectorAll('#salesPoItems [data-ops-row][data-line-id]')];
  function lineControls() {
    const modal=$('opsDetailModal'),id=$('opd-id');
    if(!modal||!id||!mobile())return;
    const all=rows();
    const index=all.findIndex(row=>row.dataset.lineId===id.textContent.match(/\d+/)?.[0]);
    const nav=$('awSalesItems')?.querySelector('.aw-pager[data-page]');
    const page=step=>nav?.querySelector('a[aria-label="'+(step<0?'Previous':'Next')+' page"]');
    const controls=element('nav','mwf-controls mwf-lines');
    controls.setAttribute('aria-label','Move between purchase order lines');
    if(pager)pager.remove();
    if(index<0)return;
    pager=controls;
    for(const step of [-1,1]){
      const neighbor=all[index+step], link=page(step);
      const b=button(step<0?'‹ Previous':'Next ›',async()=>{
        if(modal.classList.contains('opd-editing')||$('opsDetailForm')?.hidden||!mobile())return;
        if(neighbor?.isConnected){neighbor.click();return;}
        if(!link||!window.ApexPreview?.load)return;
        // Use exactly the same authorized preview and line selection as a pager
        // tap. Never auto-open a reply that lost the race to another selection.
        const split=link.closest('[data-record-preview]'),href=link.href;
        if(!split)return;
        for(const node of controls.querySelectorAll('button'))node.disabled=true;
        controls.setAttribute('aria-busy','true');
        const target=new URL(href);
        await window.ApexPreview.load(split,href);
        if(!controls.isConnected||!modal.classList.contains('open')||!mobile()||$('opsDetailForm')?.hidden||modal.classList.contains('opd-editing'))return;
        const latest=new URL(location.href);
        if(!['po_id','item_page','line_find'].every(k=>latest.searchParams.get(k)===target.searchParams.get(k))||!rows().length){
          controls.textContent='Return to the order to retry loading lines.';
          controls.setAttribute('role','alert');
          controls.removeAttribute('aria-busy');
          return;
        }
        const next=rows();
        next[step<0?next.length-1:0]?.click();
      });
      b.disabled=!neighbor&&!link;
      controls.append(b);
      if(step<0)controls.append(element('span','',($('opd-line')?.textContent||'')));
    }
    modal.querySelector('.opd-details-head')?.before(controls);
  }
  function invoice(refresh=false) {
    const host=$('invoiceDetail'),facts=host?.querySelector('.iv-invoice-facts');
    if(!facts||!mobile()||(!refresh&&host.querySelector('.mwf-invoice')))return;
    const data=host.apexInvoiceSummary?.();
    if(!data)return;
    host.querySelector('.mwf-invoice')?.remove();
    const summary=element('div','mwf-controls mwf-invoice');
    const strip=element('div','mwf-metrics');
    if(data.net!=null&&data.vat!=null)strip.append(stat('Subtotal',data.net),stat('VAT',data.vat));
    strip.append(stat('Payment',data.payment));
    summary.append(strip);
    if(data.orders.length){
      const refs=element('div','mwf-refs');
      for(const po of data.orders){
        const link=element('a','mwf-btn','PO '+po.number+' ↗');
        link.href=po.href;
        refs.append(link);
      }
      summary.append(refs);
    }
    const jump=element('nav','mwf-jump');
    jump.setAttribute('aria-label','Invoice sections');
    for(const [label,selector] of [['Summary','.iv-detail-title'],['Items','#invoiceItems'],['Status','#invoiceStatusSection'],['Remarks','#invoiceRemarks']]){
      if(!host.querySelector(selector))continue;
      jump.append(button(label,()=>{
        const target=host.querySelector(selector);
        if(!target)return;
        if(!target.hasAttribute('tabindex'))target.tabIndex=-1;
        target.focus({preventScroll:true});
        target.scrollIntoView({block:'start',behavior:'instant'});
      }));
    }
    summary.append(jump);
    facts.after(summary);
  }
  function enhance(){
    if(!mobile())return;
    sale();
    invoice();
  }
  function start(){
    const invoiceHost=$('invoiceDetail'),opid=$('opd-id');
    if(opid){
      const observer=new MutationObserver(lineControls);
      observer.observe(opid,{childList:true});
    }
    if(invoiceHost)invoiceHost.addEventListener('apex:invoice-summary',()=>invoice(true));
    if(invoiceHost||opid||$('awSalesItems')||document.querySelector('[data-record-preview="po_id"]')){
      document.addEventListener('apex:results-updated',enhance);
      document.addEventListener('apex:preview-updated',event=>{
        const panel=event.detail?.root;
        if(panel?.closest('[data-record-preview="po_id"]:not(.am-record)')&&mobile()){
          const selected=panel.parentElement.querySelector('.aw-index .aw-record[aria-current=true]');
          if(selected)window.ApexPocket?.open(selected);
        }
        enhance();
      });
      window.addEventListener('apex:layout',()=>{enhance();lineControls();if(mobile())invoice(true);});
      enhance();
      lineControls();
    }
  }
  if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',start,{once:true});else start();
})();

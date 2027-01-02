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
  // This projection only uses the selected invoice's authorized rows. It never
  // copies prices from other cards or derives money from a physical quantity.
  let sheet;
  function openLine(row, host) {
    const data=host.apexInvoiceSummary?.(),body=row.parentElement;
    if(!mobile()||!data||!row.isConnected||sheet?.open)return;
    const records=[...body.rows].filter(r=>!r.hidden&&r.dataset.recordId);
    let position=records.indexOf(row);
    if(position<0)return;
    const modal=element('dialog','mwf-line');
    sheet=modal;
    modal.id='apexInvoiceLine';
    modal.setAttribute('aria-labelledby','apexInvoiceLineTitle');
    const header=element('header',''), title=element('h2',''), dismiss=button('×',()=>modal.close());
    title.id='apexInvoiceLineTitle';
    dismiss.setAttribute('aria-label','Close invoice line');
    header.append(title,dismiss);
    const tools=element('nav',''), count=element('strong',''),
          prior=button('‹',()=>paint(position-1)),next=button('›',()=>paint(position+1));
    prior.setAttribute('aria-label','Previous invoice line');
    next.setAttribute('aria-label','Next invoice line');
    next.dataset.mwfNext='';
    count.setAttribute('aria-live','polite');
    tools.append(prior,count,next);
    const content=element('section',''),foot=element('footer','');
    modal.append(header,tools,content,foot);
    function paint(i) {
      const record=records[i],info=record&&data.line(record.dataset.recordId);
      if(!info||!record.isConnected)return modal.close();
      position=i;
      const cell=key=>{
        const td=record.querySelector('[data-layout-column="'+key+'"]');
        return td&&!td.hidden&&getComputedStyle(td).display!=='none'?td.textContent.trim():'';
      };
      prior.disabled=i===0;next.disabled=i===records.length-1;
      count.textContent=(i+1)+' of '+records.length;
      title.textContent=cell('line_number')&&cell('line_number')!=='—'?'Invoice line '+cell('line_number'):'Invoice item';
      content.replaceChildren();foot.replaceChildren();
      const identity=element('div','mwf-goods');
      identity.append(element('strong','',cell('item_name')||info.ref),
        element('span','',[cell('item_code'),info.ref].filter(Boolean).join(' · ')));
      content.append(identity);
      function facts(list){
        const group=element('dl','');
        for(const [key,value] of list)if(value){
          const v=element('div','');v.append(element('dt','',key),element('dd','',value));group.append(v);
        }
        if(group.childNodes.length)content.append(group);
      }
      facts([['Quantity',cell('effective_qty')],['Original quantity',cell('original_qty')],['Cancelled quantity',cell('cancelled_qty')],
             ...data.financial?[['Unit price',cell('unit_price')],['VAT rate',cell('vat_rate')],['Issued value',cell('issued_value')],
             ['Value incl. VAT',cell('effective_value')&&[data.currency,cell('effective_value')].filter(Boolean).join(' ')]]:[]]);
      facts([['Sales PO',info.po],['PO line',info.number],['PO type',info.poType],['NUPCO Trade Code',info.trade],
             ['Delivery',info.delivery?.replaceAll('_',' ')],['Covered quantity',info.covered]]);
      if(info.href){
        const a=element('a','mwf-btn',info.number?'Open PO line '+info.number+' ↗':'Open Sales PO ↗');
        a.href=info.href;
        a.addEventListener('click',()=>modal.close());
        foot.append(a);
      }
      foot.hidden=!foot.childNodes.length;
      content.scrollTop=0;
    }
    modal.addEventListener('close',()=>{
      modal.remove();if(sheet===modal)sheet=null;
      if(row.isConnected&&mobile())row.focus({preventScroll:true});
    },{once:true});
    host.append(modal);paint(position);modal.showModal();
  }
  function items(host) {
    const table=$('invoiceItems')?.querySelector('table');
    if(!table)return;
    if(!table.dataset.mwfBound){
      table.dataset.mwfBound='1';
      function onSelect(e) {
        if(!mobile()||e.defaultPrevented||e.target.closest('a,input,button,select,textarea,[contenteditable]'))return;
        const row=e.target.closest('tbody tr[data-mwf-open]');
        if(!row||e.type==='keydown'&&!['Enter',' '].includes(e.key))return;
        e.preventDefault();
        openLine(row,host);
      }
      table.addEventListener('click',onSelect);
      table.addEventListener('keydown',onSelect);
    }
    for(const row of table.tBodies[0]?.rows||[]){
      if(!row.dataset.recordId)continue;
      row.tabIndex=0;
      row.dataset.mwfOpen='';
      row.setAttribute('aria-haspopup','dialog');
      if([...row.querySelectorAll('.quantity-cell')].some(c=>c.textContent.length>9))row.dataset.mwfWide='1';
    }
  }
  function invoice(refresh=false) {
    const host=$('invoiceDetail'),facts=host?.querySelector('.iv-invoice-facts');
    if(!facts||!mobile()||(!refresh&&host.querySelector('.mwf-invoice')))return;
    const data=host.apexInvoiceSummary?.();
    if(!data)return;
    if(sheet&&!sheet.isConnected)sheet=null;
    host.querySelector('.mwf-invoice')?.remove();
    const summary=element('div','mwf-controls mwf-invoice');
    const mast=element('section','mwf-mast'),top=element('div','mwf-meta');
    top.append(element('span','',data.date),element('span','mwf-receipt',data.status));
    mast.append(top,element('strong','mwf-customer',facts.querySelector('strong')?.textContent||'—'));
    const desc=host.querySelector('.iv-detail-title .iv-sub')?.textContent;
    if(desc)mast.append(element('div','mwf-reference',desc));
    const strip=element('div','mwf-sum'),total=host.querySelector('.iv-detail-title .iv-total');
    if(data.financial&&total){
      const value=element('div','');
      value.append(element('span','',total.querySelector('small')?.textContent),
                   element('strong','',total.querySelector('strong')?.textContent));
      strip.append(value);
      if(data.net!=null&&data.vat!=null){
        const tax=element('div','mwf-tax');
        tax.append(stat('Subtotal',data.net),stat('VAT',data.vat));strip.append(tax);
      }
    }
    if(strip.childElementCount)mast.append(strip);
    const jump=element('nav','mwf-jump');
    jump.setAttribute('aria-label','Invoice sections');
    const n=$('invoiceItems')?.querySelector('tbody')?.rows.length;
    for(const [label,selector] of [['Summary','.iv-invoice-facts'],['Items'+(n?' ('+n+')':''),'#invoiceItems'],['Status','#invoiceReceipt'],['Remarks','#invoiceRemarks']]){
      if(!host.querySelector(selector))continue;
      const b=button(label,()=>{
        const target=host.querySelector(selector);
        if(!target)return;
        if(!target.hasAttribute('tabindex'))target.tabIndex=-1;
        target.focus({preventScroll:true});
        target.scrollIntoView({block:'start',behavior:'instant'});
      });
      jump.append(b);
    }
    summary.append(mast,jump);
    const refs=element('div','mwf-refs');
    refs.append(stat('Payment',data.payment));
    for(const po of data.orders){
      const link=element('a','mwf-btn','PO '+po.number+' ↗');
      link.href=po.href;
      refs.append(link);
    }
    summary.append(refs);
    facts.after(summary);
    items(host);
  }
  function enhance(){
    if(!mobile())return;
    sale();
    invoice();
  }
  const assetBase=new URL('.',document.currentScript.src);
  function start(){
    // These registers now have a dedicated mobile view. Keep the original
    // workspace available for its forms and as a no-network fallback.
    const kind=document.querySelector('[data-record-preview="po_id"]')?'order':
      document.querySelector('[data-record-preview="selected_invoice"],#invoiceWorkspace #invoiceDetail,#invoiceDetailPage[data-folio-invoice]')?'invoice':
      document.querySelector('[data-kind="summary"][data-module="Inventory"]')?'summary':
      document.querySelector('[data-kind="inventory"][data-module="Inventory"]')?'stock':null;
    let target=kind;
    if(!target)for(const node of document.querySelectorAll('script[data-ar-config]')){
      try{
        const c=JSON.parse(node.textContent);
        if(c.kind==='inventory')target='stock';
        if(c.kind==='summary'&&c.title==='Inventory Summary')target='summary';
      }catch{}
    }
    if(target){
      const css=document.createElement('link');
      css.rel='stylesheet';css.href=new URL('folio.css',assetBase);
      const js=document.createElement('script');js.src=new URL('folio.js?v=0400',assetBase);
      js.dataset.register=target;
      let pending;
      const deferSelection=e=>{
        if(!mobile()||window.ApexFolio||e.defaultPrevented||e.button||e.metaKey||e.altKey||e.ctrlKey||e.shiftKey)return;
        const node=e.target.closest?.('.iv-record[data-invoice-id],button[data-invoice-full-id],.aw-index a.aw-record,.ar-queue .ar-record');
        if(!node||!node.closest('#apexMainContent')||e.target.closest('[data-quick-action],.sc-actions,.sc-quick-actions'))return;
        e.preventDefault();e.stopImmediatePropagation();pending=node;
      };
      const finish=()=>{
        window.removeEventListener('click',deferSelection,true);
        if(pending?.isConnected&&mobile()&&window.ApexTabActivity?.active!==false)pending.click();
        pending=null;
      };
      window.addEventListener('click',deferSelection,true);
      js.onload=finish;
      js.onerror=()=>{document.dispatchEvent(new Event('apex:invoice-standard'));enhance();lineControls();finish()};
      document.head.append(css,js);
      return;
    }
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
      window.addEventListener('apex:layout',()=>{
        if(!mobile()){
          sheet?.close();
          for(const row of document.querySelectorAll('[data-mwf-open]')){
            row.removeAttribute('tabindex');row.removeAttribute('aria-haspopup');delete row.dataset.mwfOpen;
          }
          return;
        }
        sale();lineControls();invoice(true);
      });
      enhance();
      lineControls();
    }
  }
  if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',start,{once:true});else start();
})();

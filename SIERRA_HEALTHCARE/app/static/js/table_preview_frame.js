/* One inert operational surface for Live Preview and Screen Preview. */
(() => {
  'use strict';
  const payload=JSON.parse(document.getElementById('tablePreviewDocument').textContent),def=payload.definition,context=payload.context;
  const main=document.getElementById('apexMainContent');let table,wrapper,latest=null,queued=false;
  function node(spec){
    const element=document.createElement(spec.tag||'div');
    for(const [name,value] of Object.entries(spec.attrs||{}))element.setAttribute(name,value);
    if(element.matches('.erp-modal,.apex-drawer')){element.classList.add('open','is-open');element.setAttribute('aria-hidden','false');}
    if(element.hasAttribute('hidden'))element.removeAttribute('hidden');
    if(element.tagName==='DETAILS')element.open=true;
    for(const child of spec.children||[])element.append(node(child));
    return element;
  }
  let host=main;
  if(context.host==='aurora'){
    const workspace=document.createElement('div');workspace.className='ar-workspace';workspace.dataset.kind=context.record_kind||'';workspace.dataset.module=def.module;
    const split=window.ApexRecordTables.createSplit({title:def.module,queueTitle:def.module+' records',total:'Sample'});
    workspace.append(split);main.append(workspace);
    host=split.querySelector('.ar-detail');host.replaceChildren();
    if(context.record_kind==='requests')host.classList.add('drq-compact-host-0202');
    else{const body=document.createElement('div');body.className='ar-detail-body';const overview=document.createElement('div');overview.id='arOverview';body.append(overview);host.append(body);host=overview;}
    const list=split.querySelector('.ar-list');list.dataset.previewEmptyQueue='';list.textContent='Representative record selected';
  }
  for(const spec of context.ancestry||[]){
    const element=node({...spec,children:[]});
    host.append(element);
    for(const sibling of spec.before||[])element.append(node(sibling));
    host=element;
  }
  if(context.renderer==='open-orders')host.innerHTML=window.ApexOpenOrderView.items(payload.open_order);
  else if(context.renderer==='record-table')host.innerHTML=window.ApexRecordTables.render(def.key,payload.rows);
  else if(context.renderer==='record-page')host.innerHTML=window.ApexRecordTables.page(payload.html,context.record_kind).detail;
  else if(context.renderer==='supplier-review'||context.renderer==='supplier-response'){
    const component=document.createElement('div');
    if(context.renderer==='supplier-review')window.ApexSupplierConfirmation.lineTable(component,payload.supplier_review,payload.supplier_operational);
    else window.ApexSupplierConfirmation.entry(component,payload.supplier_review);
    if(context.enhancer==='supplier-order-modal')window.ApexSupplierConfirmation.decorateReview(component,payload.supplier_operational,{pageMode:context.values?.page_mode,canQtyAdjust:payload.supplier_can_qty_adjust===true});
    const rendered=component.querySelector('table[data-layout-key]');
    // The compiled source ancestry already supplies this component's table-wrap.
    // Keep the entry summary beside that wrapper, as on the operational dialog.
    const summary=component.querySelector('.supplier-selection-summary');if(summary)host.before(summary);
    host.replaceChildren(rendered);
  }
  else host.innerHTML=payload.html;
  for(const dialog of main.querySelectorAll('dialog')){dialog.addEventListener('cancel',event=>event.preventDefault());if(!dialog.open)dialog.showModal();}
  table=[...main.querySelectorAll('table[data-layout-key]')].find(n=>n.dataset.layoutKey===def.key);
  if(!table)throw new Error('The current source component did not render its registered table.');
  table.dataset.personalPreview='1';table.dataset.tablePreviewTarget='';
  if(payload.invoice_view)table.dataset.invoiceView=payload.invoice_view;
  // Missing/denied columns never become preview controls. Values are synthetic;
  // column filtering still uses the user's current canonical authorization.
  const allowed=new Set(def.columns.map(c=>c.key));
  const headings=window.ApexTableLayouts.headers(table);
  const original=headings.map(n=>n.dataset.layoutColumn||'');
  for(const row of [...table.rows].filter(row=>row.closest('table')===table)){
    const cells=[...row.cells];let offset=0;
    for(const cell of cells){if(cell.colSpan===1&&!cell.dataset.layoutColumn&&cells.length===original.length)cell.dataset.layoutColumn=original[offset];offset+=cell.colSpan;
      if(cell.dataset.layoutColumn&&!allowed.has(cell.dataset.layoutColumn))cell.remove();}
  }
  for(const control of main.querySelectorAll('input,select,textarea,button')){if(!control.disabled)control.dataset.previewActiveControl='true';control.disabled=true;}
  main.addEventListener('submit',event=>event.preventDefault(),true);
  main.addEventListener('click',event=>{if(event.target.closest('a,button:not(.designer-resize-handle),input,select,textarea'))event.preventDefault();},true);
  for(const split of main.querySelectorAll('.aw-split,.ar-split,.wf-grid,.osh-list-layout')){
    let list=split.querySelector(context.queue_selector||'.aw-card-list,.ar-list,.wf-queue,.sc-native-list');
    if(!list){const queue=document.createElement('aside');queue.className=split.matches('.aw-split')?'aw-panel aw-index':split.matches('.wf-grid')?'wf-queue-frame':'osh-queue';list=document.createElement('div');list.className=split.matches('.aw-split')?'aw-card-list':split.matches('.wf-grid')?'wf-queue':'sc-native-list';queue.append(list);split.prepend(queue);}
    list.dataset.previewEmptyQueue='';list.textContent='Representative record selected';
    if(context.source_queue_layout!==true)window.ApexSideCards?.apply(split,list,{fields:[],column_widths:[],left_percent:payload.left_percent},false);
  }
  wrapper=table.parentElement;
  let scroll=wrapper;
  while(scroll&&scroll!==main){const css=getComputedStyle(scroll);if(/auto|scroll/.test(css.overflowX)){wrapper=scroll;break;}scroll=scroll.parentElement;}
  function measure(){
    queued=false;const rect=wrapper.getBoundingClientRect(),css=getComputedStyle(wrapper);
    const value={left:rect.left,top:rect.top,width:rect.width,height:rect.height,available:wrapper.clientWidth-(parseFloat(css.paddingLeft)||0)-(parseFloat(css.paddingRight)||0),tableWidth:table.getBoundingClientRect().width,scrollWidth:wrapper.scrollWidth,kind:context.kind};
    if(parent!==window)parent.ApexTableDesignerBridge?.measure(window,def.key,value);
  }
  function schedule(){if(!queued){queued=true;requestAnimationFrame(measure);}}
  function apply(layout){
    latest=layout;let rendered=layout;
    if(context.columns_from_headings===true&&!layout.has_personal){
      // Uncustomized operational tabs retain their own source order. These
      // transient positions never replace the shared catalog or saved design.
      const columns={...(layout.columns||{})};
      original.filter(key=>allowed.has(key)).forEach((key,position)=>{columns[key]={...(columns[key]||{}),position};});
      rendered={...layout,columns};
    }
    window.ApexTableLayouts.apply(table,rendered,def);window.ApexTableBorders?.scan(table);schedule();
  }
  window.ApexTablePreview={table,wrapper,definition:def,context,apply,measure:()=>{measure();},setMode(mode){document.body.dataset.previewMode=mode;},refresh(){if(latest)apply(latest);else schedule();}};
  new ResizeObserver(schedule).observe(wrapper);new ResizeObserver(schedule).observe(table);
  window.addEventListener('resize',schedule);
  document.fonts?.ready.then(schedule);
  document.dispatchEvent(new Event('apex:layout-sections-changed'));
  document.addEventListener('keydown',event=>{if(event.key==='Escape'&&document.body.dataset.previewMode==='screen'&&parent!==window){event.preventDefault();parent.ApexTableDesignerBridge?.close(window,def.key);}});
  if(parent!==window)parent.ApexTableDesignerBridge?.ready(window,def.key);
  schedule();
})();

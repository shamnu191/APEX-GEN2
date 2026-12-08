/* Collapse presentation only; retain the original controls and their handlers. */
(() => {'use strict';
 const raw=document.getElementById('moduleSectionConfiguration');if(!raw)return;
 const config=JSON.parse(raw.textContent),main=document.getElementById('apexMainContent');
 const sections=new Map(),controls=new Map();let pending={},saving=false,queued=false,strip=main.querySelector('[data-compact-section-rail]');
 const ignored=new Set(['page','per_page','sort','dir','direction','queue_order','view','tab','workspace','queue_selected','selected','open','open_booking','schedule_selected','po_page','po_id','item_page','selected_invoice','invoice_item_page','open_asn','order','_facets']);
 const active=()=>[...new URL(location.href).searchParams].filter(([k,v])=>v&&!ignored.has(k)&&!k.startsWith('_'));
 function label(){const count=active().length;const section=sections.get('filters');if(section){(controls.get(section)||section).querySelector('[data-active-filter-count]').textContent=count?` — ${count} active filter${count===1?'':'s'}`:'';(controls.get(section)||section).querySelector('[data-clear-filters]').hidden=!count;}}
 async function persist(){if(saving)return;saving=true;
  while(Object.keys(pending).length){const changes=pending;pending={};
   try{const response=await fetch(config.save_url,{method:'POST',credentials:'same-origin',erpSkipLoading:true,headers:{'Content-Type':'application/json','X-CSRFToken':document.querySelector('meta[name="csrf-token"]')?.content},body:JSON.stringify({...changes,version:config.version})});const result=await response.json();
    if(response.status===409&&result.configuration){config.version=result.configuration.version;pending={...changes,...pending};continue;}
    if(!response.ok)throw Error(result.message||'Layout preference could not be saved.');Object.assign(config,result.configuration);
   }catch(error){const section=sections.values().next().value;if(section){(controls.get(section)?.querySelector('button')||section.querySelector('summary')).title=error.message;}break;}
  }saving=false;
 }
 function wrap(kind,elements){if(sections.has(kind)&&!sections.get(kind).isConnected)sections.delete(kind);if(!elements.length||sections.has(kind))return;
  const box=document.createElement('details');box.className='apex-collapsible';box.id='apex-section-'+kind;box.dataset.moduleSection=kind;box.open=config[kind];
  const heading=document.createElement('summary'),caption=document.createElement('span');heading.id=box.id+'-heading';
  const moduleName=config.key.split('.')[0];caption.textContent=kind==='filters'?'Search & Filters':/asn/.test(moduleName)?'ASN Summary':/inventory|commitment|expired/.test(moduleName)?'Inventory Summary':/invoice/.test(moduleName)?'Invoice Summary':/delivery|transfer|shipment|receipt/.test(moduleName)?'Delivery Summary':'Order Summary';heading.append(caption);
  const body=document.createElement('div');body.className='apex-collapsible-body';box.append(heading,body);
  elements[0].before(box);elements.forEach(el=>body.append(el));sections.set(kind,box);
  if(kind==='filters'){
   const indicator=document.createElement('span');indicator.dataset.activeFilterCount='';heading.append(indicator);
   const clear=document.createElement('button');clear.type='button';clear.id=box.id+'-clear';clear.className='apex-section-clear';clear.textContent='Clear Filters';clear.dataset.clearFilters='';heading.append(clear);
   clear.onclick=event=>{event.preventDefault();event.stopPropagation();const form=body.querySelector('form')||box.closest('form');if(!form)return;const special=form.querySelector('#aaDraftClear');if(special){special.click();return;}if(window.ApexResults?.clear)window.ApexResults.clear(form);else{for(const input of form.elements){if(input.name&&!ignored.has(input.name)){if(input.type==='checkbox'||input.type==='radio')input.checked=false;else input.value='';}}}form.requestSubmit();};
  }
  box.addEventListener('toggle',()=>{if(config[kind]===box.open)return;config[kind]=box.open;pending[kind]=box.open;void persist();document.dispatchEvent(new Event('apex:layout-sections-changed'));});
 }
 function compact(){
  const cards=main.querySelector('[data-card-customization]');
  const items=[sections.get('summary'),sections.get('filters'),cards].filter(el=>el?.isConnected);
  if(!items.length)return;
  if(!strip?.isConnected){
   strip=document.createElement('section');strip.className='apex-section-strip';strip.setAttribute('aria-label','Module controls');
   const rail=document.createElement('div');rail.className='apex-section-controls';
   const panels=document.createElement('div');panels.className='apex-section-panels';strip.append(rail,panels);
   const split=window.ApexSideCards?.targets().split;
   if(split&&!items.some(box=>box.contains(split)))split.before(strip);else items[0].before(strip);
  }
  for(const [index,box] of items.entries()){
   if(!controls.has(box)){
    const summary=box.querySelector(':scope>summary'),control=document.createElement('div'),button=document.createElement('button');
    control.className='apex-section-control';button.type='button';button.className='apex-section-toggle';
    box.id=box.id||'apex-section-'+(box.dataset.moduleSection||'cards');
    button.id=box.id+'-toggle';control.id=box.id+'-control';button.setAttribute('aria-controls',box.id);button.setAttribute('aria-expanded',String(box.open));
    const marker=document.createElement('span');marker.className='apex-section-chevron';marker.setAttribute('aria-hidden','true');marker.textContent='▸';button.append(marker);
    // Move the original caption/indicator, keeping the Clear action outside the
    // toggle button. Forms, values, listeners and details state remain intact.
    [...summary.childNodes].forEach(node=>{if(node.nodeType===1&&node.matches('[data-clear-filters]'))return;button.append(node);});
    control.append(button);const clear=summary.querySelector('[data-clear-filters]');if(clear)control.append(clear);
    button.addEventListener('click',()=>{box.open=!box.open;});
    box.addEventListener('toggle',()=>{button.setAttribute('aria-expanded',String(box.open));document.dispatchEvent(new Event('apex:layout-sections-changed'));});
    box.classList.add('apex-section-panel');controls.set(box,control);
   }
   const control=controls.get(box);control.style.order=String(index);box.style.order=String(index);
   if(control.parentElement!==strip.firstElementChild)strip.firstElementChild.append(control);
   if(box.parentElement!==strip.lastElementChild)strip.lastElementChild.append(box);
  }
  for(const [box,control] of controls)if(!box.isConnected){control.remove();controls.delete(box);}
 }
 const excluded=el=>el.closest('.apex-collapsible,.ar-detail,.aw-detail,#asnPreview,#commitmentPreview,#icPreview,.erp-modal,dialog,[hidden]');
 function scan(){queued=false;
  // This legacy schedule form used a separate hidden toolbar. Reuse the form
  // and its submit/column-filter listeners inside the common control row.
  const bookingFilters=main.querySelector('#opsBookingFilterPanel');
  if(bookingFilters&&!bookingFilters.closest('.apex-collapsible')){bookingFilters.hidden=false;main.querySelector('.ops-booking-filter-toolbar')?.remove();}
  const summaries=[...main.querySelectorAll('.ar-kpis,.aw-stats,.wf-stats,.osh-summary,.osh-metrics,.summary-strip,[data-asn-status-counts],.wf-counters,.asn-summary,.wf-status-summary,.wf-summary,.stats-grid,.aa-metrics,.inventory-summary-grid,.status-summary')].filter(el=>!excluded(el)&&(!el.closest('form')||el.closest('#invoiceFiltersForm')));
  wrap('summary',summaries);
  const filters=[...main.querySelectorAll('.ar-filter,form[method="get"],#aaDraftSearch,[data-invoice-compact-filters],form.wf-fields,form.osh-filters')].filter(el=>!excluded(el)&&!el.closest('[data-card-customization]')&&!el.matches('#invoiceFiltersForm')&&!el.querySelector('.aw-split,.ar-split,.wf-grid,.osh-list-layout')&&(!el.matches('form')||!el.closest('.ar-filter')));
  const advancedInvoice=main.querySelector('#invoiceCompactFilters');
  if(advancedInvoice&&filters.some(el=>el.matches('[data-invoice-compact-filters]')))filters.push(advancedInvoice);
  // Export and Create controls retain their visible toolbar outside the section.
  filters.forEach(el=>el.querySelectorAll('a[data-excel-export-choice],a[data-excel-download],a[href*="export"],a[href$=".xlsx"]').forEach(link=>{const toolbar=document.createElement('div');toolbar.className='apex-visible-actions';el.before(toolbar);toolbar.append(link);}));
  wrap('filters',filters);const sum=sections.get('summary'),filter=sections.get('filters');compact();label();
 }
 function schedule(){if(!queued){queued=true;queueMicrotask(scan);}}
 document.addEventListener('apex:side-cards-ready',schedule);document.addEventListener('apex:card-customization-ready',schedule);document.addEventListener('apex:queue-ready',schedule);document.addEventListener('apex:results-updated',schedule);document.addEventListener('apex:invoice-results-updated',schedule);
 new MutationObserver(changes=>{if(changes.some(m=>[...m.addedNodes].some(n=>n.nodeType===1&&(n.matches('form,.ar-kpis,.wf-stats,.aw-stats,[data-card-customization]')||n.querySelector('form,.ar-kpis,.wf-stats,.aw-stats,[data-card-customization]')))))schedule();}).observe(main,{childList:true,subtree:true});
 window.ApexModuleSections={scan};
 if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',schedule);else schedule();
})();

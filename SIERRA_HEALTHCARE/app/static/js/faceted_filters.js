/* 0304 shared cascading metadata filters. Search alone loads business results. */
(()=>{
  'use strict';
  if(window.ApexSmartFilters)return;
  const read=async(url,options={})=>{
    if(window.ApexBrowserCache?.read)return window.ApexBrowserCache.read(url,options);
    const response=await fetch(url,{credentials:'same-origin',headers:{Accept:'application/json',...(options.headers||{})},cache:'no-store',redirect:'error',erpSkipLoading:true,...options});
    const data=await response.json();if(!response.ok||data.ok===false)throw new Error(data.message||data.error||'Filter options could not be refreshed.');return data;
  };
  // Reusable for new modules: explicit metadata endpoint and policy remain required.
  const compatible=(selected,rows,complete=true)=>{const valid=new Set(rows.map(row=>String(row.id??row.value)));return complete?selected.map(String).filter(value=>valid.has(value)):selected.map(String);};
  window.ApexSmartFilters={read,compatible};
  const endpoint=document.getElementById('displayPreferences')?.dataset.endpoint||'';
  const pages=new Set(['operations.order_tracking','operations.full_view','operations.booked_qty',
    'invoices.list_invoices','invoices.full_view','inventory.list_inventory','inventory.item_analysis',
    'inventory.inventory_summary','warehouse_receipts.list_receipts','procurement.purchase_orders',
    'procurement.open_orders','procurement.pending_orders','ready_to_ship.list_ready',
    'factory.order_requests','factory.confirmed_orders','shipments.list_shipments','shipments.upcoming_shipments',
    'delivery_requests.operations_requests','delivery_requests.list_requests','delivery_requests.approval_list',
    'items.list_items','locations.list_locations','warehouses.list_warehouses','suppliers.list_suppliers',
    'item_types.list_item_types','po_types.list_types','hospitals.list_hospitals','hospital_codes.list_codes',
    'minimum_stock.list_levels','tasks.list_tasks','notifications.list_notifications','notifications.email_delivery_admin',
    'inventory_entry_list.index','expired_stock.index','item_commitments.index',
    'asn_booking.index','operations_stock_holdings.list_holdings','inventory.movement_history','inventory.pending_allocation','shortage_reports.list_reports',
    'warehouse_stock_holdings.list_holdings','procurement.my_orders','local_factory_receiving.local_orders','operations.sales_approvals','admin.dashboard','admin.stock_activity','admin_reversals.history','minimum_stock.preview']);

  const configured=document.querySelector('[data-smart-filter-url]');
  if((!pages.has(endpoint)&&!configured)||document.getElementById('invoiceWorkspace'))return;
  const filterSelector='form[method="get"] select[name],form[method="get"] input[list],[data-ops-column-filter-choice],select[data-ops-column-filter],select[data-booking-column-filter],select[data-aw-invoice-filter]';
  const excluded=new Set(['sort','dir','direction','per_page','page','order','queue_order','qty_op','expiry_operator','schedule_range','delivery_range','date_range']);
  const keyFor=el=>el.dataset.queryParam||(el.dataset.opsColumnFilter?'cf_'+el.dataset.opsColumnFilter:'')||(el.dataset.bookingColumnFilter?'cf_'+el.dataset.bookingColumnFilter:'')||el.dataset.awInvoiceFilter||el.name;
  const controls=()=>[...document.querySelectorAll(filterSelector)].filter(el=>keyFor(el)&&!excluded.has(keyFor(el))&&!el.closest('.modal,dialog'));
  const isVisible=control=>{const disclosure=control.closest('details');return !control.closest('[hidden]')&&(!disclosure||disclosure.open)&&control.getClientRects().length>0;};
  const selected=control=>control.multiple?[...control.selectedOptions].map(o=>o.value):[control.value];
  let controller,timer,serial=0,last='',pending='',lastControls=new Set(),applying=false;
  const labels=new WeakMap();
  const status=document.createElement('p');status.id='apexFacetStatus';status.className='facet-status';status.setAttribute('role','status');status.setAttribute('aria-live','polite');status.hidden=true;
  const showStatus=(message,retry=false)=>{
    if(!status.isConnected){const control=controls().find(isVisible);const anchor=control?.closest('.apex-collapsible-body,form,.ar-filter');if(anchor)anchor.append(status);}
    status.textContent=message;status.hidden=!message;
    if (message === 'Loading…' && window.ApexModuleLoading) status.replaceChildren(window.ApexModuleLoading.localCard());
    if(retry){const button=document.createElement('button');button.id='apexFacetRetry';button.type='button';button.className='btn btn-secondary btn-small';button.textContent='Retry';button.onclick=()=>refresh(true);status.append(' ',button);}
  };
  const parameters=current=>{
    const params=new URLSearchParams(location.search);
    // Free text belongs to the committed URL until Enter or Search.
    const keys=new Set();
    for(const control of document.querySelectorAll('form[method="get"] input:is([type=date],[type=checkbox],[type=radio]),'+filterSelector)){
      const key=keyFor(control);
      if(!key||control.disabled||excluded.has(key)||/csrf|password|token|secret/i.test(key)||control.closest('.modal,dialog'))continue;
      if(!control.matches('select,input:is([type=date],[type=checkbox],[type=radio])'))continue;
      if(!keys.has(key)){params.delete(key);keys.add(key);}
      if(['checkbox','radio'].includes(control.type)&&!control.checked)continue;
      for(const value of selected(control))params.append(key,value);
    }
    params.set('_facets','1');params.set('_smart','1');params.set('_facet_fields',[...new Set(current.map(keyFor))].sort().join(','));
    ['page','per_page','po_page','item_page','invoice_page','invoice_item_page','po_id','selected_invoice','queue_selected','open_inventory','open_activity','open_shipment','open_transfer','open_incoming','format','queue_order','sort','dir','direction'].forEach(key=>params.delete(key));
    params.sort();return params;
  };
  const ranks=[['area_id','area','cf_area'],['facility_id','facility_name','hospital','cf_hospital'],['po_type_id','tender_type_id','type','cf_type','cf_po_type'],['item_type_id','item_type','cf_item_type'],['item_id','product_id']];
  const rank=el=>{if(endpoint==='asn_booking.index')return 99;const index=ranks.findIndex(group=>group.includes(keyFor(el)));return index<0?99:index;};
  let ancestor=-1;
  const visibleScope=(level)=>controls().filter(el=>isVisible(el)&&rank(el)>level);
  const refresh=async(force=false,level=-1)=>{
    clearTimeout(timer);timer=null;const current=visibleScope(level);if(!current.length)return;
    const replaced=current.length!==lastControls.size||current.some(el=>!lastControls.has(el));lastControls=new Set(current);
    const params=parameters(current),signature=params.toString();if(!force&&signature===last&&(!replaced||signature===pending))return;
    last=signature;controller?.abort();controller=new AbortController();const turn=++serial;pending=signature;
    if (level >= 0) showStatus('Loading…');
    try{
      const data=await read((configured?.dataset.smartFilterUrl||location.pathname)+'?'+signature,{signal:controller.signal});
      if(!data?.ok||!data.options)throw new Error(data?.message||'Filter choices could not be refreshed.');
      if(turn!==serial||signature!==parameters(visibleScope(level)).toString())return;
      let removed=0,pruned=false;applying=true;
      for(const el of current.sort((a,b)=>rank(a)-rank(b))){
        const key=keyFor(el),values=data.options[key];if(!Array.isArray(values))continue;
        const before=selected(el),complete=typeof data.complete?.[key]==='boolean'?data.complete[key]:!data.truncated;
        if(el.tagName==='SELECT'){
          let original=labels.get(el);if(!original){original=new Map([...el.options].map(o=>[o.value,o.textContent]));labels.set(el,original);}
          const fixed=el.hasAttribute('data-facet-fixed-options')||(data.fixed_fields||[]).includes(key);
          const choices=new Map(fixed?original:[...original].filter(([value])=>value===''||value==='ALL'||value==='all'));
          for(const row of values){const value=String(row.value??row.id);choices.set(value,String(row.label??original.get(value)??value));}
          let kept=before.filter(value=>choices.has(value));
          // First incompatible ancestor is cleared; descendants are rechecked
          // against that new scope before they can lose compatible selections.
          if(!complete||pruned){for(const value of before){if(!choices.has(value))choices.set(value,original.get(value)||value);}kept=before;}
          else if(before.some(value=>value&&!kept.includes(value))){removed+=before.filter(value=>value&&!kept.includes(value)).length;pruned=true;}
          const frag=document.createDocumentFragment();for(const [value,label] of choices){const option=new Option(label,value,false,kept.includes(value));option.id='apexFacet_'+key.replace(/[^A-Za-z0-9_-]/g,'_')+'_'+encodeURIComponent(value);frag.append(option);}
          el.replaceChildren(frag);if(!el.multiple&&!kept.length)el.value=choices.has('')?'':choices.has('ALL')?'ALL':choices.has('all')?'all':el.options[0]?.value||'';
          el.dataset.facetInvalid='false';el.setAttribute('aria-invalid','false');
          if(before.join('\u0000')!==selected(el).join('\u0000'))el.dispatchEvent(new CustomEvent('apex:filter-reconciled',{bubbles:true,detail:{key,values:selected(el)}}));
        }else{
          const list=document.getElementById(el.getAttribute('list'));if(!list)continue;
          const frag=document.createDocumentFragment();for(const row of values)frag.append(new Option(String(row.label??row.value),String(row.value??row.id)));list.replaceChildren(frag);
          // Free-text searches may intentionally be partial; only committed
          // categorical selections (SELECT) can be removed automatically.
        }
      }
      showStatus(removed?'Incompatible selections were cleared. Press Search to apply your filters.':data.truncated?'Refine the filters to see additional options.':'');
      document.dispatchEvent(new CustomEvent('apex:facets-updated',{detail:{metadataOnly:true,hasMatches:data.has_matches,endpoint}}));
      if(pruned){last='';timer=setTimeout(()=>refresh(),0);}
    }catch(error){if(turn===serial&&error.name!=='AbortError'){last='';showStatus('Filter choices could not be refreshed. Your selections are retained.',true);}}
    finally{applying=false;if(turn===serial){pending='';if(status.querySelector('.apex-data-panel'))showStatus('');}}
  };
  const check=()=>{if(document.hidden)return;if(controls().some(isVisible))void refresh();else if(pending){serial++;controller?.abort();pending='';last='';showStatus('');}};
  const changed=event=>{
    if(applying)return;const control=event.target;
    if(!control.matches(filterSelector)&&!control.closest('form[method="get"]'))return;
    if(control.closest('.modal,dialog')||!control.matches('select,input:is([type=date],[type=checkbox],[type=radio])')||excluded.has(keyFor(control)))return;
    const level=rank(control)===99?-1:rank(control);
    ancestor=timer?Math.min(ancestor,level):level;
    // Cancel immediately, before debouncing, so an old response cannot put back an invalid value.
    serial++;controller?.abort();pending='';last='';clearTimeout(timer);timer=setTimeout(()=>{timer=null;void refresh(false,ancestor);},70);
  };
  window.ApexFacets={refresh:()=>{last='';check();}};
  document.addEventListener('change',changed);
  if(endpoint==='asn_booking.index')document.addEventListener('apex:filters-cleared',()=>{last='';check();});

  document.addEventListener('toggle',event=>{if(event.target.matches('details'))check();},true);
  document.addEventListener('apex:layout-sections-changed',check);document.addEventListener('apex:results-updated',check);
  for(const name of ['pagehide','apex:workspace-transition-start','apex:workspace-access-revoked'])window.addEventListener(name,()=>{serial++;controller?.abort();clearTimeout(timer);pending='';});
  requestAnimationFrame(()=>requestAnimationFrame(check));
})();

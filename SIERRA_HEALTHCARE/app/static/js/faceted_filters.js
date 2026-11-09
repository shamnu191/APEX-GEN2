/* Categorical filter choices only; results, dates and pagination retain page owners. */
(()=>{
  'use strict';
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
    'inventory.movement_history','inventory.pending_allocation','shortage_reports.list_reports',
    'warehouse_stock_holdings.list_holdings','procurement.my_orders','local_factory_receiving.local_orders','operations.sales_approvals','admin.dashboard','admin.stock_activity','admin_reversals.history','minimum_stock.preview']);
  if(!pages.has(endpoint))return;
  const filterSelector='form[method="get"] select[name],form[method="get"] input[list], [data-ops-column-filter-choice],select[data-ops-column-filter],select[data-booking-column-filter],select[data-aw-invoice-filter]';
  const excluded=new Set(['sort','dir','direction','per_page','page','qty_op','expiry_operator','schedule_range','delivery_range','date_range']);
  const keyFor=el=>el.dataset.queryParam || (el.dataset.opsColumnFilter?'cf_'+el.dataset.opsColumnFilter:'') || (el.dataset.bookingColumnFilter?'cf_'+el.dataset.bookingColumnFilter:'') || el.dataset.awInvoiceFilter || el.name;
  const controls=()=>[...document.querySelectorAll(filterSelector)].filter(el=>keyFor(el)&&!excluded.has(keyFor(el))&&!el.closest('.modal'));
  let controller,timer,serial=0,last='',lastFields='',pendingSignature='',lastControls=new Set();
  const overrides=new Map(),labels=new WeakMap();
  const status=document.createElement('p');status.className='facet-status';status.setAttribute('role','status');status.setAttribute('aria-live','polite');status.hidden=true;
  const showStatus=message=>{if(!status.isConnected){const anchor=document.querySelector('#salesFilterToolbar,.aw-filterbar,form[method="get"]');anchor?.after(status);}status.textContent=message;status.hidden=!message;};
  const parameters=()=>{
    const params=new URLSearchParams(location.search);
    // Preserve unapplied toolbar edits while existing form/column handlers own submission.
    for(const [key,value] of overrides){if(value)params.set(key,value);else params.delete(key);}
    params.set('_facets','1');params.set('_facet_fields',[...new Set(controls().map(keyFor))].sort().join(','));
    ['page','po_page','item_page','invoice_page','invoice_item_page','po_id','selected_invoice','format'].forEach(k=>params.delete(k));
    return params;
  };
  const refresh=async(force=false)=>{
    clearTimeout(timer); const current=controls();if(!current.length)return;
    // Page layouts can move the same controls. Their DOM order is not a filter
    // change, and an in-flight response already updates the current controls.
    const replaced=current.length!==lastControls.size||current.some(el=>!lastControls.has(el));lastControls=new Set(current);
    const params=parameters(),signature=params.toString();
    if(!force&&signature===last&&(!replaced||signature===pendingSignature))return;
    last=signature;lastFields=params.get('_facet_fields');controller?.abort();controller=new AbortController();const turn=++serial;
    pendingSignature=signature;
    try{
      const response=await fetch(location.pathname+'?'+signature,{credentials:'same-origin',headers:{Accept:'application/json'},signal:controller.signal});
      const data=await response.json();if(!response.ok||!data.ok||!data.options)throw new Error(data.error||data.message||'Filter choices could not be refreshed.');
      if(turn!==serial)return;
      let conflicts=0;
      for(const el of controls()){
        const values=data.options[keyFor(el)];if(!values)continue;
        const selected=el.value;
        if(el.tagName==='SELECT'){
          let original=labels.get(el);if(!original){original=new Map([...el.options].map(o=>[o.value,o.textContent]));labels.set(el,original);}
          const all=[...original].filter(([v])=>v===''||v==='ALL'||v==='all');
          const choices=new Map(all);for(const row of values)choices.set(row.value,original.get(row.value)||row.label);
          const invalid=selected&&!choices.has(selected);
          if(invalid){conflicts++;choices.set(selected,(original.get(selected)||selected)+' — no matches');}
          const frag=document.createDocumentFragment();
          for(const [value,label] of choices){const opt=new Option(label,value,false,value===selected);frag.append(opt);}
          el.replaceChildren(frag);el.value=selected;el.dataset.facetInvalid=invalid?'true':'false';
          el.setAttribute('aria-invalid',invalid?'true':'false');
        }else{
          const list=document.getElementById(el.getAttribute('list'));if(!list)continue;
          const frag=document.createDocumentFragment();values.forEach(row=>frag.append(new Option(row.label,row.value)));list.replaceChildren(frag);
        }
      }
      showStatus(!data.has_matches||conflicts?'No results match this combination. Clear or change a filter; your selections have been kept.':data.truncated?'Refine Search to see more filter values.':'');
      document.dispatchEvent(new CustomEvent('apex:facets-updated',{detail:{hasMatches:data.has_matches,endpoint}}));
    }catch(error){if(error.name!=='AbortError'){last='';showStatus('Filter choices could not be refreshed. Your selections are unchanged; try again.');}}
    finally{if(turn===serial)pendingSignature='';}
  };
  const schedule=()=>{clearTimeout(timer);timer=setTimeout(()=>refresh(),220);};
  document.addEventListener('change',event=>{
    const el=event.target;if(!el.matches('input,select,textarea'))return;
    if(el.closest('form[method="get"]')||el.matches('[data-ops-column-filter],[data-booking-column-filter],[data-aw-invoice-filter]')){
      const key=keyFor(el);if(key){overrides.set(key,el.value);schedule();}
    }
  });
  document.addEventListener('input',event=>{
    const el=event.target;if(el.matches('input[type=search],input[type=text]')&&(el.closest('form[method="get"]')||el.dataset.awInvoiceFilter)){
      const key=keyFor(el);if(key){overrides.set(key,el.value);schedule();}
    }
  });
  new MutationObserver(()=>{const current=controls(),signature=[...new Set(current.map(keyFor))].sort().join(',');if(signature!==lastFields||current.length!==lastControls.size||current.some(el=>!lastControls.has(el)))schedule();})
    .observe(document.querySelector('main')||document.body,{childList:true,subtree:true});
  window.ApexFacets={refresh:()=>refresh(true)};
  refresh();
})();

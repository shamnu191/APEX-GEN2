/* Read-only management and aisle stock inspector using canonical Inventory balances. */
(() => {
  'use strict';
  const root=document.getElementById('warehouseMapApp');if(!root)return;
  const byId=id=>document.getElementById(id), dialog=byId('warehouseAreaDialog');if(!dialog)return;
  const handheld=()=>['tablet','phone'].includes(document.documentElement.dataset.apexLayout);
  const areaToggle=byId('warehouseAreaToggle');
  areaToggle?.addEventListener('click',()=>{
    areaToggle.setAttribute('aria-expanded',String(areaToggle.parentElement.toggleAttribute('data-expanded')));
  });
  const schemas=new Map([...root.querySelectorAll('template[data-management-area-schema]')].map(template=>[template.dataset.managementAreaSchema,template]));
  const permissionState=new Map([...root.querySelectorAll('[data-management-area]')].map(button=>[button,button.disabled]));
  const number=v=>{try{return BigInt(String(v||0)).toLocaleString('en-US');}catch(_){return String(v??'—');}};
  let areaController=new AbortController(),visualObjects=[];
  let kind='',page=1,pages=1,query='',aisleLocationId=null,aisleLabel='',epoch=0,summaryEpoch=0,aisles=[],returnFocus=null,disposed=false,busy=false;
  const state=text=>byId('warehouseAreaState').textContent=text||'';
  const allowed=k=>root.querySelector(`[data-management-area="${k}"]`)?.disabled===false;
  function url(base,args){const u=new URL(base,window.location.href);Object.entries(args).forEach(([k,v])=>u.searchParams.set(k,String(v)));return u.href;}
  async function get(endpoint){const response=await fetch(endpoint,{credentials:'same-origin',cache:'no-store',headers:{'Accept':'application/json'},signal:areaController.signal});let data;try{data=await response.json();}catch(_){throw Error('Area details could not be read. Sign in again if your session expired.');}if(!response.ok||data.ok===false)throw Error(data.message||`Area request failed (${response.status}).`);return data;}
  function open(){returnFocus=document.activeElement;if(!dialog.open)dialog.showModal();}
  function selectVisual(key){root.dispatchEvent(new CustomEvent('apex:warehouse-area-selected',{detail:{key}}));}
  function close(){epoch++;kind='';dialog.close();returnFocus?.focus?.();selectVisual(null);}
  byId('warehouseAreaClose').addEventListener('click',close);
  dialog.addEventListener('cancel',()=>{epoch++;kind='';selectVisual(null);});
  dialog.addEventListener('click',event=>{if(event.target===dialog){const r=dialog.getBoundingClientRect();if(event.clientX<r.left||event.clientX>r.right||event.clientY<r.top||event.clientY>r.bottom)close();}});
  function renderRows(data){
    // Clone the actual source schema for every render. A table layout remembers
    // its original columns by element, so one element must never change schemas.
    const table=schemas.get(kind).content.querySelector('table').cloneNode(true);
    const body=table.tBodies[0],rowTemplate=body.rows[0];
    for(const cell of rowTemplate.cells)cell.dataset.areaLabel=table.tHead.rows[0].cells[cell.cellIndex].textContent;
    body.replaceChildren();
    data.rows.forEach(row=>{const tr=rowTemplate.cloneNode(true);tr.id=`warehouse-area-${kind}-${row.id||row.allocation_id||body.rows.length}`;for(const td of tr.cells){const key=td.dataset.field;const value=td.hasAttribute('data-numeric')?number(row[key]):key==='status'?String(row[key]||'').replace(/_/g,' '):row[key];td.textContent=value==null||value===''?'—':String(value);
      if(kind==='aisle'&&key==='quantity'&&row.stock_uom&&handheld())td.append(' '+row.stock_uom);
    }body.append(tr);});
    byId('warehouseAreaTable').replaceWith(table);
    page=data.page;pages=data.pages;byId('warehouseAreaPage').textContent=`${page} / ${pages}`;byId('warehouseAreaPrev').disabled=page<=1;byId('warehouseAreaNext').disabled=page>=pages;
    window.ApexPagination.enhance(byId('warehouseAreaPrev').parentElement,{page,pages,label:false,legacy:[byId('warehouseAreaPrev'),byId('warehouseAreaNext'),byId('warehouseAreaPage')],onPageChange:target=>{page=target;load();}});
    const physical=kind!=='aisle' ? '' : handheld() ? (data.mixed_units?'Mixed stock units':number(data.quantity)+' '+(data.stock_uom||'')+' on hand') : number(data.quantity)+' physical pcs';
    byId('warehouseAreaTotals').textContent=kind==='aisle'
      ? `${physical} · ${number(data.total)} stock positions`
      : `${number(data.quantity)} ${kind==='holding'?'current restricted physical pcs':'recorded historical damage'} · ${number(data.items)} items · ${number(data.total)} records`;
    updateAreaControls();byId('warehouseAreaScope').textContent=data.scope;state(data.rows.length?'':'No matching records within this warehouse scope.');
  }
  async function load(){const token=++epoch;byId('warehouseAreaState').replaceChildren(window.ApexModuleLoading?.localCard() || 'Loading records…');byId('warehouseAreaBody').replaceChildren();try{
    let data;
    if(kind==='aisle'){
      if(!aisleLocationId)throw Error('Aisle has no linked Location. Save the Layout again before allocating stock.');
      const base=root.dataset.stockUrlTemplate.replace('__LOCATION_ID__',encodeURIComponent(aisleLocationId));
      const stock=await get(url(base,{page,preview_q:query}));
      data={rows:(stock.rows||[]).map(row=>({item_code:row.item_code,nupco:row.nupco_code,
        item_name:row.item_name,batch:row.batch,mfg:row.mfg_date,exp:row.exp_date,
        quantity:row.remaining_qty,stock_uom:row.stock_uom,booked:row.booking_allocated_qty,on_hold:row.on_hold_qty,
        warehouse_held:row.warehouse_held_qty,available:row.available_qty})),
        page:stock.page,pages:stock.pages,total:stock.total_rows,quantity:stock.total_qty,stock_uom:stock.stock_uom,mixed_units:stock.mixed_units,
        scope:`${aisleLabel} · ${root.dataset.mapScope} · Canonical Location ID ${aisleLocationId}. Quantities are actual physical stock and current reservations.`};
    }else data=await get(url(root.dataset.areasUrl,{kind,page,q:query}));
    if(token!==epoch||!dialog.open)return;renderRows(data);
  }catch(error){if(token===epoch)state(error.message);}}
  const aisleStockButton=byId('warehouseAisleOpenStock');
  const aisleStockParent=aisleStockButton.parentElement;
  function showArea(next){aisleStockButton.remove();if(!allowed(next)){byId('warehouseAreasNotice').textContent='You need permission for this area’s underlying module.';return;}kind=next;dialog.dataset.view=next;page=1;query='';byId('warehouseAreaSearch').value='';byId('warehouseAreaTitle').textContent=next==='holding'?'Holding Area — Current Physical Stock':'Damage Area — Recorded History';byId('warehouseAreaSearchForm').hidden=false;byId('warehouseAreaFooter').hidden=false;byId('warehouseAreaHead').replaceChildren();byId('warehouseAreaScope').textContent='';open();selectVisual(next);updateAreaControls();load();}
  root.querySelectorAll('[data-management-area]').forEach(button=>button.addEventListener('click',()=>showArea(button.dataset.managementArea)));
  byId('warehouseAreaSearchForm').addEventListener('submit',e=>{e.preventDefault();query=byId('warehouseAreaSearch').value.trim();page=1;load();});
  byId('warehouseAreaClear').addEventListener('click',()=>{byId('warehouseAreaSearch').value='';query='';page=1;load();});
  byId('warehouseAreaPrev').addEventListener('click',()=>{if(page>1){page--;load();}});byId('warehouseAreaNext').addEventListener('click',()=>{if(page<pages){page++;load();}});
  function showAisle(row){
    epoch++;kind='aisle';aisleLocationId=row.location_id?String(row.location_id):null;
    aisleLabel=row.label||'Named Aisle';dialog.dataset.view='aisle';page=1;query='';
    byId('warehouseAreaSearch').value='';byId('warehouseAreaTitle').textContent=aisleLabel;
    if(aisleLocationId&&row.location_active===true&&root.dataset.canRelocate==='1'){aisleStockParent.prepend(aisleStockButton);aisleStockButton.hidden=false;}else aisleStockButton.remove();
    byId('warehouseAreaSearchForm').hidden=false;byId('warehouseAreaFooter').hidden=false;
    byId('warehouseAreaHead').replaceChildren();byId('warehouseAreaBody').replaceChildren();
    const approved=row.storage_eligible===true;
    byId('warehouseAreaScope').textContent=`${root.dataset.mapScope} · ${row.settings?.category||'NORMAL'} · ${approved?'Approved storage aisle':'Access only; stock allocation disabled'} · ${row.width} × ${row.depth} m`;
    open();selectVisual(row.key);updateAreaControls();load();
  }
  aisleStockButton.addEventListener('click',()=>{
    if(kind!=='aisle'||!aisleLocationId)return;
    const id=aisleLocationId;close();
    root.dispatchEvent(new CustomEvent('apex:warehouse-aisle-focus-stock',{detail:{location_id:id}}));
  });
  byId('warehouseAisleView').addEventListener('click',()=>{const row=aisles.find(r=>r.key===byId('warehouseAisleSelect').value);if(row)root.dispatchEvent(new CustomEvent('apex:warehouse-navigate-area',{detail:row}));else byId('warehouseAreasNotice').textContent='Select a named aisle first. Add aisles through Layout Designer.';});
  root.addEventListener('apex:warehouse-visual-layout',event=>{const layout=event.detail||{};visualObjects=layout.objects||[];aisles=(layout.objects||[]).filter(r=>r.active!==false&&r.settings?.zone_kind==='AISLE');const select=byId('warehouseAisleSelect');select.replaceChildren();let option=document.createElement('option');option.value='';option.textContent=aisles.length?'Select an aisle…':'No named aisles configured';select.append(option);aisles.forEach(row=>{option=document.createElement('option');option.value=row.key;option.textContent=row.label||row.key;select.append(option);});byId('warehouseAreasNotice').textContent=layout.management_area_note||'Holding Area shows current restricted physical stock; damage quantities are historical records.';});
  root.addEventListener('apex:warehouse-area-select',event=>{const row=event.detail||{};if(row.settings?.zone_kind==='AISLE')showAisle(row);else{const role=row.settings?.structural_role;if(role==='holding_area')showArea('holding');if(role==='damage_area')showArea('damage');}});
  async function refresh(refreshDialog=false){if(disposed||document.hidden||busy||root.dataset.viewerEnabled==='false')return;busy=true;const token=++summaryEpoch;try{const data=await get(root.dataset.areasSummaryUrl);if(token!==summaryEpoch)return;for(const [key,value]of Object.entries(data.areas||{})){const el=root.querySelector(`[data-area-summary="${key}"]`);if(el)el.textContent=`${number(value.quantity)} · ${number(value.items)} items${key==='damage'?' (history)':''}`;}if(refreshDialog===true&&dialog.open&&schemas.has(kind))load();}catch(_){root.querySelectorAll('[data-area-summary]').forEach(el=>{el.textContent='Refresh unavailable';});}finally{busy=false;}}

  function currentAreaObject(){return kind==='aisle'?aisles.find(row=>String(row.location_id||'')===String(aisleLocationId||'')):visualObjects.find(row=>row.active!==false&&row.settings?.structural_role===`${kind}_area`);}
  function updateAreaControls(){
    const mapped=currentAreaObject(),view=byId('warehouseAreaViewOnMap'),report=byId('warehouseAreaReport');
    view.disabled=!mapped;view.title=mapped?'View the configured area':'This area has no saved map geometry.';
    report.hidden=kind==='aisle'||!root.dataset.areasReportUrl;
    if(!report.hidden)report.href=url(root.dataset.areasReportUrl,{kind,q:query});
  }
  byId('warehouseAreaViewOnMap').addEventListener('click',()=>{const row=currentAreaObject();if(row){close();root.dispatchEvent(new CustomEvent('apex:warehouse-navigate-area',{detail:row}));}});
  root.addEventListener('apex:warehouse-changing',()=>{
    epoch++;summaryEpoch++;areaController.abort();areaController=new AbortController();busy=false;visualObjects=[];aisles=[];
    if(dialog.open)close();root.querySelectorAll('[data-area-summary]').forEach(el=>{el.textContent='Loading…';});
    byId('warehouseAisleSelect').replaceChildren();
  });
  root.addEventListener('apex:warehouse-changed',()=>{
    const enabled=root.dataset.viewerEnabled!=='false';
    permissionState.forEach((denied,button)=>{button.disabled=denied||!enabled;});byId('warehouseAreasRefresh').disabled=!enabled;
    if(enabled)refresh();else root.querySelectorAll('[data-area-summary]').forEach(el=>{el.textContent='Map unavailable';});
  });
  byId('warehouseAreasRefresh').addEventListener('click',()=>refresh(true));
  window.addEventListener('pagehide',()=>{disposed=true;epoch++;summaryEpoch++;areaController.abort();});
  window.addEventListener('pageshow',event=>{if(event.persisted){disposed=false;areaController=new AbortController();}});
})();

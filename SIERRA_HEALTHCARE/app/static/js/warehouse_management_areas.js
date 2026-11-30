/* Read-only management and aisle stock inspector using canonical Inventory balances. */
(() => {
  'use strict';
  const root=document.getElementById('warehouseMapApp');if(!root)return;
  const byId=id=>document.getElementById(id), dialog=byId('warehouseAreaDialog');if(!dialog)return;
  const fields={holding:[['reference','Holding'],['held_for','Held For'],['item_code','Item Code'],['nupco','NUPCO'],['item_name','Item'],['batch','Batch'],['location','Current Location'],['original','Original'],['released','Released'],['transferred','Transferred'],['cancelled','Cancelled'],['remaining','Remaining Held'],['status','Status'],['date','Created'],['remarks','Remarks']],
    damage:[['reference','Damage Ref'],['item_code','Item Code'],['nupco','NUPCO'],['item_name','Item'],['batch','Receipt Batch(es)'],['quantity','Recorded Damage Quantity'],['reason','Reason'],['receipt','Receipt'],['date','Date'],['recorded_by','Recorded By'],['location','Damage Location']]};
  fields.aisle=[['item_code','Item Code'],['nupco','NUPCO'],['item_name','Item'],['batch','Batch'],['mfg','MFG'],['exp','EXP'],['quantity','Physical On Hand'],['booked','Booked'],['on_hold','Operations On Hold'],['warehouse_held','Warehouse Held'],['available','Available']];
  const numeric=new Set(['original','released','transferred','cancelled','remaining','quantity','booked','on_hold','warehouse_held','available']);
  const number=v=>{try{return BigInt(String(v||0)).toLocaleString('en-US');}catch(_){return String(v??'—');}};
  let kind='',page=1,pages=1,query='',aisleLocationId=null,aisleLabel='',epoch=0,summaryEpoch=0,aisles=[],returnFocus=null,disposed=false,busy=false;
  const state=text=>byId('warehouseAreaState').textContent=text||'';
  const allowed=k=>root.querySelector(`[data-management-area="${k}"]`)?.disabled===false;
  function url(base,args){const u=new URL(base,window.location.href);Object.entries(args).forEach(([k,v])=>u.searchParams.set(k,String(v)));return u.href;}
  async function get(endpoint){const response=await fetch(endpoint,{credentials:'same-origin',cache:'no-store',headers:{'Accept':'application/json'}});let data;try{data=await response.json();}catch(_){throw Error('Area details could not be read. Sign in again if your session expired.');}if(!response.ok||data.ok===false)throw Error(data.message||`Area request failed (${response.status}).`);return data;}
  function open(){returnFocus=document.activeElement;if(!dialog.open)dialog.showModal();}
  function selectVisual(key){root.dispatchEvent(new CustomEvent('apex:warehouse-area-selected',{detail:{key}}));}
  function close(){epoch++;kind='';dialog.close();returnFocus?.focus?.();selectVisual(null);}
  byId('warehouseAreaClose').addEventListener('click',close);
  dialog.addEventListener('cancel',()=>{epoch++;kind='';selectVisual(null);});
  dialog.addEventListener('click',event=>{if(event.target===dialog){const r=dialog.getBoundingClientRect();if(event.clientX<r.left||event.clientX>r.right||event.clientY<r.top||event.clientY>r.bottom)close();}});
  function cell(value,tag='td'){const node=document.createElement(tag);node.textContent=value==null||value===''?'—':String(value);return node;}
  function renderRows(data){const head=byId('warehouseAreaHead'),body=byId('warehouseAreaBody');head.replaceChildren();body.replaceChildren();const tr=document.createElement('tr');fields[kind].forEach(([key,label])=>{const th=cell(label,'th');th.dataset.field=key;tr.append(th);});head.append(tr);
    data.rows.forEach(row=>{const tr=document.createElement('tr');fields[kind].forEach(([key])=>{const td=cell(numeric.has(key)?number(row[key]):key==='status'?String(row[key]||'').replace(/_/g,' '):row[key]);td.dataset.field=key;if(numeric.has(key))td.dataset.numeric='1';tr.append(td);});body.append(tr);});
    page=data.page;pages=data.pages;byId('warehouseAreaPage').textContent=`${page} / ${pages}`;byId('warehouseAreaPrev').disabled=page<=1;byId('warehouseAreaNext').disabled=page>=pages;
    window.ApexPagination.enhance(byId('warehouseAreaPrev').parentElement,{page,pages,label:false,legacy:[byId('warehouseAreaPrev'),byId('warehouseAreaNext'),byId('warehouseAreaPage')],onPageChange:target=>{page=target;load();}});
    byId('warehouseAreaTotals').textContent=kind==='aisle'
      ? `${number(data.quantity)} physical pcs · ${number(data.total)} stock positions`
      : `${number(data.quantity)} ${kind==='holding'?'held (already in On Hand)':'recorded damage'} · ${number(data.items)} items · ${number(data.total)} records`;
    byId('warehouseAreaScope').textContent=data.scope;state(data.rows.length?'':'No matching records within this warehouse scope.');
  }
  async function load(){const token=++epoch;state('Loading records…');byId('warehouseAreaBody').replaceChildren();try{
    let data;
    if(kind==='aisle'){
      if(!aisleLocationId)throw Error('Aisle has no linked Location. Save the Layout again before allocating stock.');
      const base=root.dataset.stockUrlTemplate.replace('__LOCATION_ID__',encodeURIComponent(aisleLocationId));
      const stock=await get(url(base,{page,preview_q:query}));
      data={rows:(stock.rows||[]).map(row=>({item_code:row.item_code,nupco:row.nupco_code,
        item_name:row.item_name,batch:row.batch,mfg:row.mfg_date,exp:row.exp_date,
        quantity:row.remaining_qty,booked:row.booking_allocated_qty,on_hold:row.on_hold_qty,
        warehouse_held:row.warehouse_held_qty,available:row.available_qty})),
        page:stock.page,pages:stock.pages,total:stock.total_rows,quantity:stock.total_qty,
        scope:`${aisleLabel} · ${root.dataset.mapScope} · Canonical Location ID ${aisleLocationId}. Quantities are actual physical stock and current reservations.`};
    }else data=await get(url(root.dataset.areasUrl,{kind,page,q:query}));
    if(token!==epoch||!dialog.open)return;renderRows(data);
  }catch(error){if(token===epoch)state(error.message);}}
  const aisleStockButton=byId('warehouseAisleOpenStock');
  const aisleStockParent=aisleStockButton.parentElement;
  function showArea(next){aisleStockButton.remove();if(!allowed(next)){byId('warehouseAreasNotice').textContent='You need permission for this area’s underlying module.';return;}kind=next;dialog.dataset.view=next;page=1;query='';byId('warehouseAreaSearch').value='';byId('warehouseAreaTitle').textContent=next==='holding'?'Holding Area — Held Stock':'Damage Area — Recorded History';byId('warehouseAreaSearchForm').hidden=false;byId('warehouseAreaFooter').hidden=false;byId('warehouseAreaHead').replaceChildren();byId('warehouseAreaScope').textContent='';open();selectVisual(next);load();}
  root.querySelectorAll('[data-management-area]').forEach(button=>button.addEventListener('click',()=>showArea(button.dataset.managementArea)));
  byId('warehouseAreaSearchForm').addEventListener('submit',e=>{e.preventDefault();query=byId('warehouseAreaSearch').value.trim();page=1;load();});
  byId('warehouseAreaClear').addEventListener('click',()=>{byId('warehouseAreaSearch').value='';query='';page=1;load();});
  byId('warehouseAreaPrev').addEventListener('click',()=>{if(page>1){page--;load();}});byId('warehouseAreaNext').addEventListener('click',()=>{if(page<pages){page++;load();}});
  function showAisle(row){
    epoch++;kind='aisle';aisleLocationId=Number(row.location_id)||null;
    aisleLabel=row.label||'Named Aisle';dialog.dataset.view='aisle';page=1;query='';
    byId('warehouseAreaSearch').value='';byId('warehouseAreaTitle').textContent=aisleLabel;
    if(aisleLocationId&&row.location_active===true&&root.dataset.canRelocate==='1'){aisleStockParent.prepend(aisleStockButton);aisleStockButton.hidden=false;}else aisleStockButton.remove();
    byId('warehouseAreaSearchForm').hidden=false;byId('warehouseAreaFooter').hidden=false;
    byId('warehouseAreaHead').replaceChildren();byId('warehouseAreaBody').replaceChildren();
    const approved=row.storage_eligible===true;
    byId('warehouseAreaScope').textContent=`${root.dataset.mapScope} · ${row.settings?.category||'NORMAL'} · ${approved?'Approved storage aisle':'Access only; stock allocation disabled'} · ${row.width} × ${row.depth} m`;
    open();selectVisual(row.key);load();
  }
  aisleStockButton.addEventListener('click',()=>{
    if(kind!=='aisle'||!aisleLocationId)return;
    const id=aisleLocationId;close();
    root.dispatchEvent(new CustomEvent('apex:warehouse-aisle-focus-stock',{detail:{location_id:id}}));
  });
  byId('warehouseAisleView').addEventListener('click',()=>{const row=aisles.find(r=>r.key===byId('warehouseAisleSelect').value);if(row)showAisle(row);else byId('warehouseAreasNotice').textContent='Select a named aisle first. Add aisles through Layout Designer.';});
  root.addEventListener('apex:warehouse-visual-layout',event=>{const layout=event.detail||{};aisles=(layout.objects||[]).filter(r=>r.active!==false&&r.settings?.zone_kind==='AISLE');const select=byId('warehouseAisleSelect');select.replaceChildren();let option=document.createElement('option');option.value='';option.textContent=aisles.length?'Select an aisle…':'No named aisles configured';select.append(option);aisles.forEach(row=>{option=document.createElement('option');option.value=row.key;option.textContent=row.label||row.key;select.append(option);});if(layout.management_area_note)byId('warehouseAreasNotice').textContent=layout.management_area_note;});
  root.addEventListener('apex:warehouse-area-select',event=>{const row=event.detail||{};if(row.settings?.zone_kind==='AISLE')showAisle(row);else{const role=row.settings?.structural_role;if(role==='holding_area')showArea('holding');if(role==='damage_area')showArea('damage');}});
  async function refresh(refreshDialog=false){if(disposed||document.hidden||busy)return;busy=true;const token=++summaryEpoch;try{const data=await get(root.dataset.areasSummaryUrl);if(token!==summaryEpoch)return;for(const [key,value]of Object.entries(data.areas||{})){const el=root.querySelector(`[data-area-summary="${key}"]`);if(el)el.textContent=`${number(value.quantity)} · ${number(value.items)} items${key==='damage'?' (history)':''}`;}if(refreshDialog===true&&dialog.open&&fields[kind])load();}catch(_){root.querySelectorAll('[data-area-summary]').forEach(el=>{el.textContent='Refresh unavailable';});}finally{busy=false;}}
  byId('warehouseAreasRefresh').addEventListener('click',()=>refresh(true));window.addEventListener('focus',refresh);document.addEventListener('visibilitychange',()=>{if(!document.hidden)refresh();});
  let timer=setInterval(refresh,30000);window.addEventListener('pagehide',()=>{disposed=true;epoch++;summaryEpoch++;clearInterval(timer);});window.addEventListener('pageshow',event=>{if(event.persisted){disposed=false;clearInterval(timer);timer=setInterval(refresh,30000);}});refresh();
})();

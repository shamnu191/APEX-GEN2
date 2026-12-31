window.ApexASNLinePagesMount=function(root){
  if(!root||root.dataset.asnLinePagesReady)return;root.dataset.asnLinePagesReady='1';
  const data=JSON.parse(root.dataset.asnData),known=new Set(data.lines.map(line=>String(line.id)));
  root.addEventListener('apex:asn-number',({detail})=>{data.asn_number=detail.number;data.snapshot=detail.snapshot});
  let loading=false;root._asnLineAbort=new AbortController();
  async function loadPage(button){
    const url=new URL(root.dataset.base+'/lines',location.href);url.searchParams.set('line_page',button.dataset.asnNextLines);url.searchParams.set('snapshot',data.snapshot);
    if(root.classList.contains('asn-compact'))url.searchParams.set('compact','1');
    if(!root.querySelector('table[data-asn-remarks]'))url.searchParams.set('schedule','1');
    const response=await fetch(url,{credentials:'same-origin',cache:'no-store',erpSkipLoading:true,
      signal:root._asnLineAbort?.signal,headers:{Accept:'application/json','X-Requested-With':'XMLHttpRequest'}});
    const value=await response.json();if(!response.ok||value.ok===false)throw Error(value.message||'These ASN lines could not load. Retry when ready.');
    if(root._asnLineAbort?.signal.aborted)return;
    const rows=document.createElement('template'),history=document.createElement('template');rows.innerHTML=value.rows_html;history.innerHTML=value.history_html;
    if(rows.content.querySelector('script')||history.content.querySelector('script'))throw Error('The ASN line response was invalid.');
    const added=(value.lines||[]).filter(line=>!known.has(String(line.id)));
    if(added.length!==(value.lines||[]).length)throw Error('This ASN line page was already loaded.');
    root.querySelector('#asnLineRows').append(rows.content);root.querySelector('#asnReleasedRows').append(history.content);
    added.forEach(line=>{known.add(String(line.id));data.lines.push(line);});
    data.line_page=value.line_page;data.line_next_page=value.line_next_page;root.dataset.asnData=JSON.stringify(data);
    root._asnAppendLines?.(added);root.querySelector('#asnLinesLoaded').textContent=`${known.size} of ${data.line_count} authorized lines loaded`;
    if(value.line_next_page)button.dataset.asnNextLines=value.line_next_page;else button.remove();
  }
  // A saved amendment still needs the pages already visible to the user.
  // Each page is limited to 100 rows and must match the fresh parent snapshot.
  root._asnRestorePages=async count=>{
    while(data.line_page<count&&data.line_next_page)await loadPage(root.querySelector('[data-asn-next-lines]'));
  };
  root.addEventListener('click',async event=>{
    const button=event.target.closest('[data-asn-next-lines]');
    if(!button||loading||button.disabled)return;event.preventDefault();loading=true;button.disabled=true;
    const error=root.querySelector('#asnLinePageError');error.hidden=true;
    try{
      await loadPage(button);
      window.ApexTableViewport?.refresh();document.dispatchEvent(new CustomEvent('apex:section-loaded',{detail:{target:root.querySelector('#asnLineRows')}}));
    }catch(e){if(e.name!=='AbortError'&&root.isConnected){error.textContent=e.message;error.hidden=false;}}
    finally{loading=false;button.disabled=false;}
  });
};
window.ApexASNEditorMount=function(root){
  'use strict';
  if(!root||root.dataset.ApexASNEditorMount)return;root.dataset.ApexASNEditorMount='1';if(!root.querySelector('#asnUpdate'))return;
  const $=id=>root.querySelector('#'+id),data=JSON.parse(root.dataset.asnData),base=root.dataset.base;
  root.addEventListener('apex:asn-number',({detail})=>{data.asn_number=detail.number;data.snapshot=detail.snapshot});
  const csrf=document.querySelector('meta[name="csrf-token"]')?.content;
  const capacities=new Map(),states=new Map(),byId=new Map(data.lines.map(l=>[String(l.id),l]));
  const storage=`apex:asn-update:${root.dataset.actor}:${data.id}`;
  let current=null,busy=false,pending=null,proposal=[],page=1,leaving=false;
  const el=(tag,text,cls)=>{const n=document.createElement(tag);if(text!=null)n.textContent=String(text);if(cls)n.className=cls;return n;};
  const cell=(row,value,cls)=>{const n=el('td',null,cls);if(value instanceof Node)n.append(value);else n.textContent=value??'—';row.append(n);return n;};
  const number=(value,zero=false)=>{const raw=String(value??'').trim();if(!/^\d+$/.test(raw)||(!zero&&BigInt(raw)===0n)||BigInt(raw)>9223372036854775807n)throw Error('Enter a valid '+(zero?'non-negative':'positive')+' whole quantity.');return BigInt(raw);};
  const fmt=value=>number(value,true).toLocaleString();
  const error=value=>{$('asnError').textContent=value.message||String(value);$('asnError').hidden=false;};
  const total=state=>[...state.selected.values()].reduce((n,s)=>n+number(s.quantity),0n);
  const changedState=state=>state.release||state.selected.size>0;
  const proformaValue=()=>$('asnEditProforma').value.trim();
  const proformaChanged=()=>!!proformaValue()&&proformaValue()!==(data.proforma_number||'');
  const changed=()=>proformaChanged()||($('asnEditDate').value!==(data.delivery_date||''))||$('asnEditStatus').value!==data.status||[...states.values()].some(changedState);
  const remaining=state=>number(byId.get(state.id).physical_pending_qty??byId.get(state.id).physical_required_qty,true)-(state.release?0n:number(byId.get(state.id).allocated,true));
  const getState=id=>{if(!states.has(id))states.set(id,{id,release:false,selected:new Map()});return states.get(id);};
  const openLines=data.lines.filter(l=>l.status==='AWAITING_DELIVERY');
  for(const line of openLines){const option=el('option',`${line.po_number} / ${line.line_number} · ${line.item}`);option.value=line.id;$('asnDeliveryChoice').append(option);}
  $('asnDeliveryChoice').value=(openLines.find(l=>l.delivery_url)||openLines[0])?.id||'';
  $('asnDeliveryChoiceLabel').hidden=openLines.length<2;
  function delivery(){
    const line=byId.get($('asnDeliveryChoice').value);
    let message=changed()||pending?'Update pending changes before completing delivery.':line?.delivery_error||'';
    if(!line)message=data.status==='Delivered'?'All ASN lines have been delivered.':'No open Booking line is available for delivery.';
    $('asnCompleteDelivery').disabled=busy||!!pending||changed()||!line?.delivery_url;
    $('asnDeliveryChoice').disabled=busy||!!pending;
    $('asnDeliveryHelp').textContent=message||'Continue to Transfer Out. Inventory changes only after final confirmation.';
  }
  function refresh(){
    const dirty=changed();if(dirty||pending)$('asnNotice').hidden=true;$('asnUnsaved').hidden=!dirty&&!pending;
    $('asnUnsaved').textContent=pending?'Update awaiting confirmation':'Unsaved Changes';
    $('asnUpdate').textContent=busy?(pending?'Updating…':'Update'):pending?'Retry Update':'Update';
    const dateInput=$('asnEditDate'),approving=$('asnEditStatus').value==='Approved',dateChanged=dateInput.value!==(data.delivery_date||''),needsFuture=approving&&(dateChanged||data.status!=='Approved');
    dateInput.required=approving;dateInput.dataset.businessDate=approving?'future':'planned';
    if(needsFuture||dateChanged)window.ApexBusinessDates?.mount(root);else dateInput.removeAttribute('min');
    dateInput.setCustomValidity(needsFuture&&(!dateInput.value||dateInput.value<=window.ApexBusinessDates.today())?'Approved requires a Delivery Date after today (Saudi time).':'');
    const proformaInput=$('asnEditProforma');
    proformaInput.setCustomValidity(proformaValue().length>200?'Proforma Number must be at most 200 characters.':'');
    $('asnUpdate').disabled=busy||(!pending&&(!dirty||!!root.querySelector('#asnSelected input:invalid')||!dateInput.checkValidity()||!proformaInput.checkValidity()));
    $('asnFields').disabled=busy||!!pending;
    $('asnDateLabel').textContent=approving?(needsFuture?'Required · After today (Saudi time)':'Scheduled · Rescheduling requires a future date'):'Optional · Today or later';
    for(const line of data.lines){
      const state=states.get(line.id),button=root.querySelector(`[data-allocation-action="${line.id}"]`);
      if(button)button.textContent=number(line.allocated,true)>0n&&!state?.release?'Remove Allocation':'Allocate';
      const undo=root.querySelector(`[data-undo-allocation="${line.id}"]`);if(undo){
        undo.hidden=!state||!changedState(state);
        undo.closest('tr').hidden=undo.hidden;
      }
      const release=root.querySelector(`[data-release-note="${line.id}"]`);if(release)release.hidden=!state?.release;
      const hint=root.querySelector(`[data-planned-allocation="${line.id}"]`);
      if(hint)hint.textContent=state&&changedState(state)?'After Update: '+fmt((state.release?0n:number(line.allocated,true))+total(state)):'';
    }
    if(current){const state=getState(current),line=byId.get(current);$('asnBooked').textContent=fmt(line.asn_qty);$('asnAllocated').textContent=fmt(line.allocated);$('asnDraft').textContent=fmt(total(state));$('asnRemaining').textContent=fmt(remaining(state)-total(state));}
    delivery();
  }
  async function api(url,body){
    const response=await fetch(url,{method:'POST',credentials:'same-origin',headers:{Accept:'application/json','Content-Type':'application/json','X-CSRFToken':csrf},body:JSON.stringify(body)});
    let value;try{value=await response.json();}catch(_){throw Error('The server response could not be confirmed. Retry Update to check the same transaction.');}
    if(!response.ok||value.ok===false){const e=Error(value.message||'The action could not be completed.');e.notApplied=value.not_applied===true;throw e;}return value;
  }
  async function run(fn){if(busy||pending)return;busy=true;refresh();$('asnError').hidden=true;try{await fn();}catch(e){error(e);}finally{busy=false;refresh();}}
  const button=(label,fn)=>{const b=el('button',label,'btn btn-ghost btn-small');b.type='button';b.onclick=()=>run(fn);return b;};
  const sourceOwners=new Map();
  for(const line of data.lines)for(const source of line.sources)if(source.status==='ACTIVE'){
    const id=String(source.allocation_id);if(!sourceOwners.has(id))sourceOwners.set(id,new Map());
    const owners=sourceOwners.get(id);owners.set(line.id,(owners.get(line.id)||0n)+number(source.quantity,true));
  }
  function committed(id,reservedOnly=false){
    let quantity=0n;
    for(const [owner,amount] of sourceOwners.get(id)||[])if(!reservedOnly||!states.get(owner)?.release)quantity+=amount;
    return quantity;
  }
  function available(row,owner){
    const id=String(row.allocation_id),saved=committed(id);
    // Cache capacity independent of staged releases. Undo immediately restores
    // the still-committed owners to this same source's physical budget.
    let free=(capacities.get(id)??(saved||number(row.available_qty??row.quantity,true)))-committed(id,true);
    for(const state of states.values())if(state.id!==owner){const selected=state.selected.get(id);if(selected)free-=number(selected.quantity,true);}
    return free>0n?free:0n;
  }
  function sourceStates(){
    if(!current)return;const state=getState(current);
    for(const tr of $('asnSources').children){
      const id=tr.dataset.sourceId,selected=state.selected.has(id),row=tr._source;
      tr.classList.toggle('asn-source-selected',selected);tr.setAttribute('aria-selected',String(selected));
      tr.querySelector('input').disabled=selected;const button=tr.querySelector('button');button.disabled=selected;button.textContent=selected?'Added':'Add';
      if(row)tr.querySelector('[data-source-available]').textContent=fmt(available(row,current));
    }
  }
  function selection(){
    $('asnSelected').replaceChildren();if(!current)return;
    const state=getState(current);
    for(const [id,row] of state.selected){
      const tr=el('tr');cell(tr,row.warehouse_code+' · '+row.location);cell(tr,(row.flavour ? [row.batch, row.flavour, row.item_code].join(" · ") : row.batch));cell(tr,(row.mfg_date||'—')+' / '+(row.exp_date||'—'));
      const input=el('input');input.type='number';input.min='1';input.step='1';input.value=row.quantity;input.setAttribute('aria-label','Selected Quantity '+row.batch);
      input.oninput=()=>{try{const qty=number(input.value);if(qty>available(row,state.id)||total(state)-number(row.quantity)+qty>remaining(state))throw Error('Selected quantity exceeds eligible stock or Remaining to Allocate.');row.quantity=String(qty);input.setCustomValidity('');$('asnError').hidden=true;}catch(e){input.setCustomValidity(e.message);error(e);}sourceStates();refresh();};
      cell(tr,input,'num');cell(tr,button('Remove',()=>{state.selected.delete(id);selection();refresh();}));$('asnSelected').append(tr);
    }
    sourceStates();refresh();
  }
  function draftRows(state){return [...state.selected.values()].map(r=>({warehouse_id:r.warehouse_id,allocation_id:r.allocation_id,inventory_id:r.inventory_id,location_id:r.location_id,item_id:r.item_id,quantity:r.quantity}));}
  let sourceFilter=null;
  function resetSources(){
    sourceFilter=null;page=1;proposal=[];
    $('asnSources').replaceChildren();$('asnSourcePages').replaceChildren();
    $('asnRefresh').disabled=true;
    $('asnStockMessage').textContent=$('asnWarehouse').value?'Search for stock in this warehouse.':'';
  }
  async function loadSources(next=1,criteria=sourceFilter){
    if(!current||!criteria?.warehouse)throw Error('Choose a warehouse, then use Search.');
    const {warehouse,q}=criteria;
    const value=await api(base+'/edit-sources',{snapshot:data.snapshot,booking_id:current,warehouse_id:warehouse,page:next,q,
      release_booking_ids:[...states.values()].filter(s=>s.release).map(s=>s.id),
      drafts:[...states.values()].map(s=>({booking_id:s.id,lines:draftRows(s)}))});
    if(!root.isConnected)return;
    sourceFilter=criteria;$('asnRefresh').disabled=false;
    page=value.page;proposal=value.proposal;for(const row of [...value.rows,...proposal])capacities.set(String(row.allocation_id),number(row.capacity_qty??row.available_qty,true)+committed(String(row.allocation_id),true));
    $('asnStockMessage').textContent=`Eligible Available: ${fmt(value.available)} · ${number(value.shortfall,true)>0n?'Shortfall: '+fmt(value.shortfall):'FEFO sources ready'}`;
    $('asnSources').replaceChildren();const state=getState(current);
    for(const row of value.rows){
      const tr=el('tr');tr.dataset.sourceId=row.allocation_id;tr._source=row;
      [row.location,(row.flavour ? [row.batch, row.flavour, row.item_code].join(" · ") : row.batch),row.mfg_date||'—',row.exp_date||'—'].forEach(x=>cell(tr,x));cell(tr,fmt(available(row,current)),'num').dataset.sourceAvailable='';
      const input=el('input');input.type='number';input.min='1';input.step='1';input.setAttribute('aria-label','Quantity to Allocate '+row.batch);cell(tr,input,'num');
      cell(tr,button('Add',()=>{const qty=number(input.value);if(state.selected.has(row.allocation_id))throw Error('This source is already selected. Edit its pending quantity below.');if(qty>available(row,state.id)||total(state)+qty>remaining(state))throw Error('Quantity exceeds eligible stock or Remaining to Allocate.');state.selected.set(row.allocation_id,{...row,quantity:String(qty)});selection();}));$('asnSources').append(tr);
    }
    sourceStates();$('asnSourcePages').replaceChildren();if(page>1)$('asnSourcePages').append(button('Previous',()=>loadSources(page-1)));$('asnSourcePages').append(el('span',`Page ${page} / ${value.pages}`));if(page<value.pages)$('asnSourcePages').append(button('Next',()=>loadSources(page+1)));
  }
  function showSelector(id){current=id;getState(id);$('asnWarehouse').value='';$('asnSourceSearch').value='';resetSources();$('asnAllocation').hidden=false;const line=byId.get(id);$('asnAllocationTitle').textContent=`${line.item} · ${line.po_number} / ${line.line_number}`;selection();$('asnAllocation').scrollIntoView({behavior:'smooth',block:'nearest'});}
  root.addEventListener('click',event=>{const b=event.target.closest('[data-allocation-action]');if(!b)return;run(()=>{const id=b.dataset.allocationAction,line=byId.get(id),state=getState(id);if(number(line.allocated,true)>0n&&!state.release){state.release=true;state.selected.clear();if(current===id){current=null;$('asnAllocation').hidden=true;}}else showSelector(id);refresh();});});
  root.addEventListener('click',event=>{const button=event.target.closest('[data-edit-allocation]');if(!button)return;run(()=>{
    const id=button.dataset.editAllocation,line=byId.get(id),state=getState(id);
    if(!changedState(state)){
      state.release=true;
      for(const source of line.sources.filter(s=>s.status==='ACTIVE')){
        const id=String(source.allocation_id),previous=state.selected.get(id);
        if(previous)previous.quantity=String(number(previous.quantity)+number(source.quantity));
        else state.selected.set(id,{...source,mfg_date:source.mfg,exp_date:source.exp,available_qty:source.quantity});
      }
    }
    showSelector(id);
  });});
  root.addEventListener('click',event=>{const b=event.target.closest('[data-undo-allocation]');if(!b)return;run(()=>{states.delete(b.dataset.undoAllocation);if(current===b.dataset.undoAllocation){current=null;$('asnAllocation').hidden=true;}sourceStates();refresh();});});
  root._asnAppendLines=lines=>{
    for(const line of lines){
      const identity=String(line.id);if(byId.has(identity))continue;byId.set(identity,line);data.lines.push(line);
      if(line.status==='AWAITING_DELIVERY'){const option=el('option',`${line.po_number} / ${line.line_number} · ${line.item}`);option.value=line.id;$('asnDeliveryChoice').append(option);}
      for(const source of line.sources)if(source.status==='ACTIVE'){
        const id=String(source.allocation_id),amount=number(source.quantity,true);
        if(!sourceOwners.has(id))sourceOwners.set(id,new Map());const owners=sourceOwners.get(id);
        owners.set(identity,(owners.get(identity)||0n)+amount);
        if(capacities.has(id))capacities.set(id,capacities.get(id)+amount);
      }
    }
    $('asnDeliveryChoiceLabel').hidden=$('asnDeliveryChoice').options.length<2;refresh();
  };
  $('asnCloseSelector').onclick=()=>{current=null;$('asnAllocation').hidden=true;refresh();};
  $('asnWarehouse').onchange=resetSources;$('asnRefresh').onclick=()=>run(()=>loadSources(page));
  $('asnAuto').onclick=()=>run(async()=>{await loadSources(1,sourceFilter||{warehouse:$('asnWarehouse').value,q:''});const state=getState(current),wid=$('asnWarehouse').value;for(const [id,row] of state.selected)if(row.warehouse_id===wid)state.selected.delete(id);for(const row of proposal)state.selected.set(row.allocation_id,{...row,quantity:String(row.quantity)});selection();});
  function submitSourceSearch(e){
    if(e.isComposing||e.keyCode===229)return;
    e.preventDefault();e.stopPropagation();if(e.repeat)return;
    run(()=>loadSources(1,{warehouse:$('asnWarehouse').value,q:$('asnSourceSearch').value.trim()}));
  }
  $('asnSourceSearch').onkeydown=e=>{if(['Enter','Search','Go'].includes(e.key))submitSourceSearch(e);};
  $('asnSourceSearch').onbeforeinput=e=>{if(['insertParagraph','insertLineBreak'].includes(e.inputType))submitSourceSearch(e);};
  $('asnEditProforma').oninput=refresh;$('asnEditDate').oninput=refresh;$('asnEditStatus').onchange=()=>{const status=$('asnEditStatus').value;if(['Cancelled','Not Delivered','Rejected'].includes(status)){$('asnEditStatus').value=data.status;refresh();window.apexASNClosure.open(status);}else refresh();};$('asnDeliveryChoice').onchange=delivery;
  $('asnCompleteDelivery').onclick=()=>{if($('asnCompleteDelivery').disabled)return;const line=byId.get($('asnDeliveryChoice').value);if(line?.delivery_url){leaving=true;location.assign(line.delivery_url);}};
  function newKey(){const bytes=crypto.getRandomValues(new Uint8Array(16));bytes[6]=(bytes[6]&15)|64;bytes[8]=(bytes[8]&63)|128;const text=[...bytes].map(b=>b.toString(16).padStart(2,'0')).join('');return `${text.slice(0,8)}-${text.slice(8,12)}-${text.slice(12,16)}-${text.slice(16,20)}-${text.slice(20)}`;}
  function requestBody(){
    const result={request_key:newKey(),snapshot:data.snapshot,allocations:[]};
    if(proformaChanged())result.proforma_number=proformaValue();
    if($('asnEditDate').value!==(data.delivery_date||''))result.delivery_date=$('asnEditDate').value;
    if($('asnEditStatus').value!==data.status){result.status=$('asnEditStatus').value;if(result.status==='Approved')result.delivery_date=$('asnEditDate').value;}
    for(const state of states.values())if(changedState(state))result.allocations.push({booking_id:state.id,mode:state.release?(state.selected.size?'replace':'remove'):'add',lines:draftRows(state)});
    return result;
  }
  $('asnUpdate').onclick=async()=>{
    if(busy||$('asnUpdate').disabled)return;
    if(!pending){pending=requestBody();sessionStorage.setItem(storage,JSON.stringify(pending));}
    busy=true;refresh();$('asnError').hidden=true;
    try{const result=await api(base+'/update',pending);sessionStorage.removeItem(storage);sessionStorage.setItem(storage+':notice',result.result.message);pending=null;leaving=true;window.ApexWorkspaceSwitch?.markClean(root);await window.ApexASNRefresh(root);}
    catch(e){if(e.notApplied){pending=null;sessionStorage.removeItem(storage);}error(e);}
    finally{busy=false;refresh();}
  };
  try{pending=JSON.parse(sessionStorage.getItem(storage)||'null');const notice=sessionStorage.getItem(storage+':notice');if(notice){$('asnNotice').textContent=notice;$('asnNotice').hidden=false;sessionStorage.removeItem(storage+':notice');}}catch(_){}
  root._asnAbort=new AbortController();
  window.addEventListener('apex:asn-closed',()=>{leaving=true;},{signal:root._asnAbort.signal});
  document.addEventListener('apex:workspace-before-leave',e=>{
    if(root.isConnected&&!leaving&&(changed()||pending))e.preventDefault();
  },{signal:root._asnAbort.signal});
  window.addEventListener('beforeunload',e=>{if(!window.ApexTabs&&root.isConnected&&!leaving&&(changed()||pending)){e.preventDefault();e.returnValue='';}},{signal:root._asnAbort.signal});
  refresh();
};

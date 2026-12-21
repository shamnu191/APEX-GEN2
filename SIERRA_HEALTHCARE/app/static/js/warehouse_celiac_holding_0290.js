/* Item-first Celiac Holding preparation. Only final Save reserves inventory. */
(() => {
  'use strict';
  const $=id=>document.getElementById(id), root=$('whhPanel'), modal=$('whhCeliacCreate');
  if(!root||!modal||modal.dataset.ch290Mounted==='1')return;
  modal.dataset.ch290Mounted='1';
  const base=root.dataset.baseUrl, csrf=document.querySelector('meta[name="csrf-token"]')?.content||'';
  const MAX=9223372036854775807n, storageKey='apex-celiac-holding-pending:'+root.dataset.userId;
  const state={groups:new Map(),item:null,selected:new Map(),rows:[],warehouse:'',editing:null,
    available:null,stockLoaded:false,stockLoading:false,stockPage:1,itemRows:[],itemQuery:'',
    itemSearched:false,itemLoading:false,itemPage:1,busy:false,pending:null,step:'select',
    stockSequence:0,itemSequence:0,stockController:null,itemController:null};
  const node=(tag,text,cls='')=>{const n=document.createElement(tag);if(text!==undefined)n.textContent=text;if(cls)n.className=cls;return n;};
  const positive=value=>{const s=String(value??'').trim();if(!/^\d{1,19}$/.test(s))return null;const n=BigInt(s);return n>0n&&n<=MAX?n:null;};
  const number=value=>{const s=String(value??'0');return /^\d{1,19}$/.test(s)?BigInt(s):0n;};
  const fmt=value=>(typeof value==='bigint'?value:number(value)).toLocaleString('en-US');
  const min=(a,b)=>a<b?a:b, max=(a,b)=>a>b?a:b;
  const date=value=>/^\d{4}-\d{2}-\d{2}$/.test(String(value||''))?String(value).split('-').reverse().join('-'):value||'—';
  const total=rows=>[...rows.values()].reduce((sum,row)=>sum+number(row.quantity),0n);
  const frozen=()=>state.busy||!!state.pending;
  const target=()=>positive($('whhCeliacRequired').value);
  const error=text=>{$('whhCeliacError').textContent=text||'';$('whhCeliacError').hidden=!text;};
  const cell=(key,text,cls='')=>{const td=node('td',text,cls);td.dataset.layoutColumn=key;return td;};
  const identity=value=>{const id=String(value??'');if(!positive(id))throw Error('The selected stock is missing its permanent identity. Reload its stock.');return id;};
  function token(){if(crypto.randomUUID)return crypto.randomUUID();const b=crypto.getRandomValues(new Uint8Array(16));b[6]=(b[6]&15)|64;b[8]=(b[8]&63)|128;const h=Array.from(b,x=>x.toString(16).padStart(2,'0')).join('');return h.slice(0,8)+'-'+h.slice(8,12)+'-'+h.slice(12,16)+'-'+h.slice(16,20)+'-'+h.slice(20);}
  function setRule(el,disabled){el.dataset.ch290RuleDisabled=disabled?'1':'0';el.disabled=frozen()||disabled;}
  function controls(){
    modal.querySelectorAll('input,select,textarea,button').forEach(el=>{
      el.disabled=frozen()||el.dataset.ch290RuleDisabled==='1';
    });
    setRule($('whhCeliacItemSearchButton'),state.itemLoading);
    setRule($('whhCeliacShowStock'),state.stockLoading||!state.item);
    setRule($('whhCeliacClearSelected'),!state.selected.size||state.stockLoading);
    setRule($('whhCeliacAddItem'),!state.stockLoaded||state.stockLoading||!target()||total(state.selected)!==target()||!state.selected.size);
    setRule($('whhCeliacReview'),!state.groups.size||state.stockLoading);
    $('whhCeliacConfirm').disabled=state.busy;
    $('whhCeliacConfirm').textContent=state.pending?'Retry Saved Request':'Save Celiac Holding';
    modal.querySelectorAll('[data-celiac-holding-close]').forEach(el=>el.disabled=state.busy);
    $('whhCeliacProgress').textContent=state.busy?'Saving Celiac Holding…':state.stockLoading?'Loading selected item stock…':state.itemLoading?'Searching items…':'';
    modal.setAttribute('aria-busy',String(state.busy||state.stockLoading||state.itemLoading));
  }
  function stopRead(which){
    state[which+'Sequence']++;
    state[which+'Controller']?.abort();
    state[which+'Controller']=null;state[which+'Loading']=false;
  }
  async function api(path,body,controller){
    const own=controller||new AbortController();let timedOut=false;
    const timer=setTimeout(()=>{timedOut=true;own.abort();},25000);
    try{
      const response=await fetch(base+path,{method:body?'POST':'GET',credentials:'same-origin',signal:own.signal,
        headers:{Accept:'application/json',...(body?{'Content-Type':'application/json','X-CSRFToken':csrf}:{})},
        ...(body?{body:JSON.stringify(body)}:{})});
      let data;try{data=await response.json();}catch(_){throw Error('The response could not be verified. Please retry.');}
      if(!response.ok||data.ok!==true){const e=Error(data.message||'The Celiac Holding request could not be completed.');e.notApplied=data.not_applied===true;throw e;}
      return data;
    }catch(e){if(timedOut)throw Error('The request took too long. Please retry.');throw e;}
    finally{clearTimeout(timer);}
  }
  function pager(id,data,callback,prefix){
    const el=$(id);el.replaceChildren();
    window.ApexPagination.mount(el,{page:data.page,pages:data.pages,total:data.total,onPageChange:callback});
    el.querySelectorAll('button').forEach((button,index)=>{
      button.id=prefix+'_'+(button.dataset.pageNumber||button.dataset.pageBoundary||index);
      button.dataset.ch290RuleDisabled=button.disabled?'1':'0';
    });
  }
  function preparedFor(allocationId){
    let used=0n;state.groups.forEach((group,id)=>{if(id!==state.editing)used+=number(group.rows.get(String(allocationId))?.quantity);});
    return used;
  }
  function preparedItem(){
    if(!state.item||state.item.item_id===state.editing)return 0n;
    return total(state.groups.get(state.item.item_id)?.rows||new Map());
  }
  const free=row=>max(0n,number(row.available_qty)-preparedFor(row.allocation_id));
  function batchDetail(row,prefix){
    const div=node('div',undefined,'ch290-batch-detail');div.id=prefix+'_'+row.allocation_id;
    div.append(node('strong','Batch '+(row.batch||'—')),node('br'),
      node('span','MFG: '+date(row.mfg_date)),node('span','EXP: '+date(row.exp_date)),
      node('span','Location: '+row.location),node('span','Hold Qty: '+fmt(row.quantity)));
    return div;
  }
  function renderSelected(){
    const rows=$('whhCeliacSelectedRows');rows.replaceChildren();
    $('whhCeliacSelected').hidden=!state.selected.size;
    $('whhCeliacSelectedTotal').textContent='Selected Stock Details · '+state.selected.size+' positions';
    state.selected.forEach((row,id)=>{
      const div=node('div',undefined,'whh-selected-row'),detail=batchDetail(row,'whhCeliacCurrentDetail'),remove=node('button','Remove','btn btn-ghost');
      remove.id='whhCeliacUnselect_'+id;remove.type='button';
      remove.onclick=()=>{if(frozen()||state.stockLoading)return;state.selected.delete(id);renderStock();renderCounter();};
      div.append(detail,remove);rows.append(div);
    });
  }
  function renderCounter(){
    const required=target(),selected=total(state.selected),remaining=max(0n,(required||0n)-selected);
    $('whhCeliacCounterRequired').textContent=required?fmt(required):'0';
    $('whhCeliacCounterSelected').textContent=fmt(selected);
    $('whhCeliacCounterRemaining').textContent=fmt(remaining);
    $('whhCeliacCounter').dataset.complete=String(!!required&&remaining===0n&&selected===required);
    $('whhCeliacRequired').setAttribute('aria-invalid',String(!!$('whhCeliacRequired').value&&!required));
    const availability=$('whhCeliacAvailability');
    const output=$('whhCeliacAvailableQty');
    output.title=state.warehouse?'In the selected warehouse after draft selections':'Across eligible warehouses';
    output.textContent=state.available==null?(state.stockLoading?'Loading…':'—'):
      fmt(max(0n,state.available-preparedItem()-selected))+' '+(state.item?.uom||'units');
    if(state.available!=null){
      const available=max(0n,state.available-preparedItem()),shortage=required?max(0n,required-available):0n;
      availability.textContent=shortage?'Shortage of '+fmt(shortage)+' '+state.item.uom+'. Revise Qty to Hold.':
        !state.warehouse?'Across eligible warehouses. Choose a warehouse to narrow availability.':
        selected?'Available Qty excludes draft selections.':'';
      availability.dataset.shortage=String(shortage>0n);
    }else{availability.textContent='';availability.dataset.shortage='false';}
    renderSelected();controls();
  }
  function renderStock(){
    const body=$('whhCeliacStockRows');body.replaceChildren();
    if(!state.rows.length){
      const tr=node('tr'),td=node('td',state.stockLoading?'Loading selected item stock…':state.stockLoaded?'No eligible available stock remains for this item in the selected Warehouse.':'Click Show Stock to load this item’s eligible stock.');
      td.colSpan=7;tr.append(td);body.append(tr);return;
    }
    const required=target(),remaining=max(0n,(required||0n)-total(state.selected));
    state.rows.forEach(row=>{
      const id=String(row.allocation_id),selected=state.selected.get(id),available=free(row),tr=node('tr'),first=cell('select'),check=node('input');
      tr.id='whhCeliacStock_'+id;check.type='checkbox';check.id='whhCeliacSelect_'+id;check.checked=!!selected;
      check.setAttribute('aria-label','Select batch '+row.batch+' at '+row.location);
      setRule(check,state.stockLoading||!state.stockLoaded||!required||(!selected&&(remaining===0n||available===0n)));
      check.onchange=()=>{
        if(frozen()||state.stockLoading||!state.stockLoaded)return;
        error();
        if(!check.checked)state.selected.delete(id);
        else{
          const needed=max(0n,(target()||0n)-total(state.selected)),amount=min(free(row),needed);
          if(amount<=0n){check.checked=false;return;}
          if(state.selected.size>=500){check.checked=false;error('Select at most 500 stock positions in one Holding.');return;}
          state.selected.set(id,{...row,quantity:String(amount)});
        }
        renderStock();renderCounter();
      };
      first.append(check);
      const quantity=cell('hold',undefined,'numeric'),output=node('output',selected?fmt(selected.quantity):'—');
      output.id='whhCeliacQty_'+id;output.setAttribute('for',check.id);quantity.append(output);
      tr.append(first,cell('batch',row.batch||'—'),cell('mfg',date(row.mfg_date)),cell('exp',date(row.exp_date)),
        cell('location',row.location),cell('available',fmt(available),'numeric'),quantity);body.append(tr);
    });
  }
  function recalculate(){
    const required=target();
    if(!required){renderStock();renderCounter();return;}
    let remaining=required;
    state.selected.forEach((row,id)=>{
      const amount=min(min(number(row.quantity),free(row)),remaining);
      if(amount>0n){row.quantity=String(amount);remaining-=amount;}else state.selected.delete(id);
    });
    // An increased target can extend only explicitly selected positions,
    // starting with the last chosen row. No unselected batch is added.
    [...state.selected.values()].reverse().forEach(row=>{
      const extra=min(max(0n,free(row)-number(row.quantity)),remaining);
      row.quantity=String(number(row.quantity)+extra);remaining-=extra;
    });
    renderStock();renderCounter();
  }
  function renderItems(message){
    const container=$('whhCeliacItemResults');container.replaceChildren();
    if(!state.itemRows.length){container.append(node('p',message||(state.itemSearched?'No matching active items.':'Search for an item to begin.'),'whh-help'));return;}
    state.itemRows.forEach(row=>{
      const button=node('button',undefined,'ch290-item'),label=node('span');button.type='button';button.id='whhCeliacItem_'+row.item_id;
      label.append(node('strong',row.item_name),node('small',[row.item_code,row.nupco_code?'NUPCO '+row.nupco_code:''].filter(Boolean).join(' · ')));
      button.append(label,node('span','Select'));button.onclick=()=>{if(!frozen()&&!state.itemLoading)choose(row);};
      setRule(button,state.itemLoading);container.append(button);
    });
  }
  async function searchItems(page=1,query=state.itemQuery){
    if(frozen())return;
    if(!query){stopRead('item');state.itemQuery='';state.itemRows=[];state.itemSearched=false;$('whhCeliacItemPager').replaceChildren();renderItems();controls();return;}
    error();stopRead('item');const sequence=state.itemSequence,controller=new AbortController();
    state.itemController=controller;state.itemLoading=true;renderItems();controls();
    try{
      const data=await api('celiac/items?'+new URLSearchParams({q:query,page:String(page)}),null,controller);
      if(sequence!==state.itemSequence)return;
      state.itemQuery=query;state.itemPage=page;
      state.itemRows=(data.rows||[]).map(row=>({...row,item_id:identity(row.item_id??row.id)}));state.itemSearched=true;
      renderItems();pager('whhCeliacItemPager',data,p=>searchItems(p),'whhCeliacItemPage');
    }catch(e){if(sequence===state.itemSequence&&e.name!=='AbortError'){error(e.message);renderItems('Item search failed. Press Enter to retry.');}}
    finally{if(sequence===state.itemSequence){state.itemLoading=false;state.itemController=null;renderItems();controls();}}
  }
  function showCurrent(){
    const has=!!state.item;
    modal.classList.toggle('ch290-has-item',has);
    $('whhCeliacItemPicker').hidden=has;$('whhCeliacCurrentItem').hidden=!has;$('whhCeliacQuantityStep').hidden=!has;
    $('whhCeliacCancelEdit').hidden=!state.editing;
    $('whhCeliacChangeItem').hidden=!!state.editing;
    $('whhCeliacAddItem').textContent=state.editing?'Update Item & Select Next Item':'Add Item & Select Next Item';
    $('whhCeliacCurrentItemName').textContent=state.item?.item_name||'';
    $('whhCeliacCurrentItemCode').textContent=state.item?[state.item.item_code,state.item.nupco_code?'NUPCO '+state.item.nupco_code:''].filter(Boolean).join(' · '):'';
  }
  function clearCurrent(){
    stopRead('stock');stopRead('item');
    state.item=null;state.editing=null;state.selected.clear();state.rows=[];state.available=null;state.stockLoaded=false;
    state.itemRows=[];state.itemSearched=false;state.itemQuery='';
    $('whhCeliacRequired').value='';$('whhCeliacItemSearch').value='';
    $('whhCeliacStockStep').hidden=true;$('whhCeliacStockRetry').hidden=true;
    $('whhCeliacItemPager').replaceChildren();$('whhCeliacPager').replaceChildren();
    showCurrent();renderItems();renderStock();renderCounter();
  }
  function choose(row){
    clearCurrent();state.item={...row,item_id:identity(row.item_id)};showCurrent();renderCounter();controls();error();$('whhCeliacRequired').focus();
  }
  async function loadStock(page=1,preview=false){
    if(frozen()||state.stockLoading)return;
    try{
      if(!state.item)throw Error('Select an item first.');
      if(!preview&&!target())throw Error('Enter a positive whole Quantity to Hold.');
      if(!preview&&!positive(state.warehouse))throw Error('Select the Warehouse for this Holding.');
    }catch(e){error(e.message);return;}
    // A warehouse preview already contains the first FEFO page. Reveal it
    // on the first Show Stock without sending the same request a second time.
    if(!preview&&page===1&&state.stockLoaded&&state.stockPage===1&&$('whhCeliacStockStep').hidden){
      $('whhCeliacStockStep').hidden=false;error();renderStock();renderCounter();return;
    }
    error();stopRead('stock');const sequence=state.stockSequence,controller=new AbortController();
    const itemId=state.item.item_id,warehouse=state.warehouse;
    state.stockController=controller;state.stockLoading=true;state.stockPage=page;
    $('whhCeliacStockStep').hidden=preview;$('whhCeliacStockRetry').hidden=true;renderStock();renderCounter();
    try{
      const data=await api('celiac/stock?'+new URLSearchParams({warehouse_id:warehouse,item_id:itemId,...(preview?{preview:'1'}:{required_qty:String(target())}),page:String(page)}),null,controller);
      if(sequence!==state.stockSequence||state.item?.item_id!==itemId||state.warehouse!==warehouse)return;
      if(String(data.item_id)!==itemId)throw Error('The selected Item changed. Please retry.');
      state.available=number(data.total_available_qty);
      if(!warehouse)return;
      state.rows=(data.rows||[]).map(row=>({...row,allocation_id:identity(row.allocation_id),item_id:identity(row.item_id),
        inventory_id:identity(row.inventory_id),location_id:identity(row.location_id)}));
      if(state.rows.some(row=>row.item_id!==itemId))throw Error('Stock data did not match the selected Item. Please retry.');
      state.stockLoaded=true;
      let corrected=false;
      state.rows.forEach(row=>{const selected=state.selected.get(row.allocation_id);if(!selected)return;
        const amount=min(number(selected.quantity),free(row));
        if(amount!==number(selected.quantity))corrected=true;
        if(amount>0n)state.selected.set(row.allocation_id,{...row,quantity:String(amount)});else state.selected.delete(row.allocation_id);
      });
      if(corrected)error('Stock availability changed. The affected selections were reduced to their eligible quantities; review the remaining requirement.');
      pager('whhCeliacPager',data,page=>loadStock(page),'whhCeliacStockPage');
    }catch(e){if(sequence===state.stockSequence&&e.name!=='AbortError'){error(e.message);$('whhCeliacStockRetry').hidden=false;}}
    finally{if(sequence===state.stockSequence){state.stockLoading=false;state.stockController=null;renderStock();renderCounter();}}
  }
  function renderPrepared(){
    const body=$('whhCeliacPreparedRows'),open=new Set([...body.querySelectorAll('details[open]')].map(el=>el.id));body.replaceChildren();
    if(!state.groups.size){const tr=node('tr'),td=node('td','Add an item after selecting its required stock.');td.colSpan=4;tr.append(td);body.append(tr);}
    let quantity=0n,positions=0;
    state.groups.forEach((group,id)=>{
      quantity+=total(group.rows);positions+=group.rows.size;
      const tr=node('tr'),item=cell('item'),actions=cell('action'),buttons=node('div',undefined,'ch290-row-actions');
      tr.id='whhCeliacPreparedItem_'+id;item.append(node('strong',group.item.item_name),node('small',group.item.item_code||''));
      const details=node('details',undefined,'ch290-details'),summary=node('summary','Batch Details · '+group.rows.size+' positions');
      details.id='whhCeliacPreparedDetails_'+id;summary.id='whhCeliacPreparedDetailsLabel_'+id;details.open=open.has(details.id);details.append(summary);
      group.rows.forEach(row=>details.append(batchDetail(row,'whhCeliacPreparedBatch_'+id)));item.append(details);
      const edit=node('button','Edit','btn btn-secondary'),remove=node('button','Remove','btn btn-ghost');
      edit.type=remove.type='button';edit.id='whhCeliacEditItem_'+id;remove.id='whhCeliacRemoveItem_'+id;
      edit.onclick=()=>editItem(id);remove.onclick=()=>{if(frozen())return;error();state.groups.delete(id);if(state.editing===id)clearCurrent();renderPrepared();renderStock();renderCounter();};
      buttons.append(edit,remove);actions.append(buttons);
      tr.append(item,cell('required',fmt(group.required),'numeric'),cell('selected',fmt(total(group.rows)),'numeric'),actions);body.append(tr);
    });
    $('whhCeliacPreparedTotal').textContent=state.groups.size?state.groups.size+' items · '+positions+' positions · '+fmt(quantity)+' units':'No items prepared';
    controls();
  }
  function addItem(){
    if(frozen())return;
    try{
      error();const required=target();
      if(!state.item||!state.stockLoaded||state.stockLoading||!required)throw Error('Select an item, enter its quantity and load eligible stock.');
      if(total(state.selected)!==required)throw Error('Select exactly '+fmt(required)+' units before adding this item.');
      state.selected.forEach(row=>{if(!positive(row.quantity)||number(row.quantity)>free(row))throw Error('Check selected quantity for batch '+row.batch+' at '+row.location+'.');});
      const id=state.item.item_id,previous=state.editing?null:state.groups.get(id);
      const rows=new Map(previous?[...previous.rows].map(([key,row])=>[key,{...row}]):[]);
      state.selected.forEach((row,key)=>rows.set(key,{...row,quantity:String(number(rows.get(key)?.quantity)+number(row.quantity))}));
      const requiredTotal=required+(previous?number(previous.required):0n);
      if(requiredTotal>MAX)throw Error('The total item quantity is too large.');
      let positions=rows.size;state.groups.forEach((group,key)=>{if(key!==id)positions+=group.rows.size;});
      if(positions>500)throw Error('A single Holding can contain up to 500 stock positions.');
      state.groups.set(id,{item:{...state.item},required:String(requiredTotal),rows});
      clearCurrent();renderPrepared();$('whhCeliacItemSearch').focus();
    }catch(e){error(e.message);}
  }
  function editItem(id){
    if(frozen())return;
    if(state.selected.size&&state.editing!==id){error('Add or clear the current item before editing another prepared item.');return;}
    const group=state.groups.get(id);if(!group)return;
    clearCurrent();state.editing=id;state.item={...group.item};
    state.selected=new Map([...group.rows].map(([key,row])=>[key,{...row}]));
    $('whhCeliacRequired').value=group.required;showCurrent();renderCounter();loadStock(1);
  }
  function payload(){
    if(state.editing||state.selected.size)throw Error('Add the current item or cancel its selection before final review.');
    if(!$('whhCeliacForm').reportValidity())return null;
    if(!state.groups.size)throw Error('Prepare at least one item.');
    const requiredItems=[],lines=[],identities=new Set();
    state.groups.forEach(group=>{
      if(!positive(group.required)||total(group.rows)!==number(group.required))throw Error('Review the required and selected quantities for '+group.item.item_name+'.');
      requiredItems.push({item_id:identity(group.item.item_id),quantity:group.required});
      group.rows.forEach(row=>{
        const id=identity(row.allocation_id);
        if(identities.has(id))throw Error('The same stock position is included more than once. Edit the prepared item.');
        if(!positive(row.quantity))throw Error('Every selected stock position must have a positive quantity.');
        identities.add(id);lines.push({allocation_id:id,item_id:identity(row.item_id),inventory_id:identity(row.inventory_id),location_id:identity(row.location_id),quantity:String(row.quantity)});
      });
    });
    if(lines.length>500)throw Error('A single Holding can contain up to 500 stock positions.');
    return {warehouse_id:identity(state.warehouse),held_for:$('whhCeliacHeldFor').value.trim(),remarks:$('whhCeliacRemarks').value.trim(),required_items:requiredItems,lines};
  }
  function snapshot(){
    return {warehouse:$('whhCeliacWarehouse').selectedOptions[0]?.textContent||'',held_for:$('whhCeliacHeldFor').value.trim(),
      remarks:$('whhCeliacRemarks').value.trim(),rows:[...state.groups.values()].flatMap(group=>[...group.rows.values()].map(row=>({...row})))};
  }
  function renderReview(review){
    const meta=$('whhCeliacReviewMeta');meta.replaceChildren();
    [['Warehouse',review.warehouse],['Held For',review.held_for],['Remarks',review.remarks]].forEach(([label,value])=>{const div=node('div');div.append(node('dt',label),node('dd',value));meta.append(div);});
    const rows=$('whhCeliacReviewRows');rows.replaceChildren();let quantity=0n;const items=new Set();
    review.rows.forEach(row=>{
      const tr=node('tr');tr.id='whhCeliacReviewStock_'+row.allocation_id;quantity+=number(row.quantity);items.add(String(row.item_id));
      tr.append(cell('item',row.item_name),cell('batch',row.batch),cell('mfg',date(row.mfg_date)),cell('exp',date(row.exp_date)),
        cell('location',row.location),cell('quantity',fmt(row.quantity),'numeric'));rows.append(tr);
    });
    $('whhCeliacReviewTotal').textContent=items.size+' distinct items · '+review.rows.length+' stock positions · Total Qty to Hold: '+fmt(quantity);
  }
  function showStep(value){
    state.step=value;$('whhCeliacSelectStep').hidden=value!=='select';$('whhCeliacReviewStep').hidden=value!=='review';
    $('whhCeliacReview').hidden=value!=='select';$('whhCeliacConfirm').hidden=value!=='review';$('whhCeliacBack').hidden=value!=='review';controls();
  }
  function savePending(value){
    if(value)window.ApexWorkspaceStorage.session.setItem(storageKey,JSON.stringify(value));
    else window.ApexWorkspaceStorage.session.removeItem(storageKey);
  }
  function close(){
    if(state.busy)return;
    stopRead('item');stopRead('stock');renderItems();renderStock();controls();
    modal.classList.remove('open');modal.setAttribute('aria-hidden','true');modal._focusReturn?.focus?.();
  }
  $('whhNew')?.addEventListener('click',()=>{
    try{
      error();const raw=window.ApexWorkspaceStorage.session.getItem(storageKey);state.pending=raw?JSON.parse(raw):null;
      if(state.pending){
        if(!state.pending.body?.idempotency_key||!Array.isArray(state.pending.body.lines)||!Array.isArray(state.pending.review?.rows))throw Error('The saved Holding request requires administrator review before retry.');
        renderReview(state.pending.review);showStep('review');error('An earlier save has no verified response. Retry uses the same quantities and request identity.');
      }else{showStep('select');showCurrent();renderPrepared();renderStock();renderCounter();}
      modal._focusReturn=document.activeElement;modal.classList.add('open');modal.setAttribute('aria-hidden','false');
      (state.pending?$('whhCeliacConfirm'):state.item?$('whhCeliacRequired'):$('whhCeliacItemSearch')).focus();
    }catch(e){$('whhNotice').textContent=e.message;$('whhNotice').hidden=false;}
  });
  modal.querySelectorAll('[data-celiac-holding-close]').forEach(el=>el.addEventListener('click',close));
  modal.addEventListener('keydown',event=>{
    if(event.key==='Escape'){event.stopPropagation();close();}
    if(event.key==='Tab'){
      const list=[...modal.querySelectorAll('button:not([disabled]),input:not([disabled]),select:not([disabled]),textarea:not([disabled]),summary')].filter(el=>el.getClientRects().length&&!el.closest('[hidden]'));
      const first=list[0],last=list.at(-1);
      if(event.shiftKey&&document.activeElement===first){event.preventDefault();last?.focus();}
      else if(!event.shiftKey&&document.activeElement===last){event.preventDefault();first?.focus();}
    }
  });
  $('whhCeliacForm').onsubmit=event=>event.preventDefault();
  $('whhCeliacItemSearchButton').hidden=true;
  $('whhCeliacItemSearch').placeholder='Item name or code · Press Enter';
  window.ApexEnter.bind($('whhCeliacItemSearch'),()=>searchItems(1,$('whhCeliacItemSearch').value.trim()));
  $('whhCeliacItemClearSearch').onclick=()=>{if(frozen())return;stopRead('item');state.itemQuery='';state.itemRows=[];state.itemSearched=false;$('whhCeliacItemSearch').value='';$('whhCeliacItemPager').replaceChildren();renderItems();controls();};
  $('whhCeliacChangeItem').onclick=$('whhCeliacCancelEdit').onclick=()=>{if(frozen())return;clearCurrent();error();$('whhCeliacItemSearch').focus();};
  $('whhCeliacRequired').oninput=()=>{if(!frozen())recalculate();};
  window.ApexEnter.bind($('whhCeliacRequired'),()=>loadStock(1));
  window.ApexEnter.bind($('whhCeliacWarehouse'),()=>loadStock(1,!target()));
  $('whhCeliacWarehouse').onchange=()=>{
    if(state.groups.size||state.selected.size){$('whhCeliacWarehouse').value=state.warehouse;error('Keep one Warehouse per Holding. Remove prepared items and current selections before changing it.');return;}
    stopRead('stock');state.warehouse=$('whhCeliacWarehouse').value;state.rows=[];state.stockLoaded=false;state.available=null;
    $('whhCeliacStockStep').hidden=true;$('whhCeliacPager').replaceChildren();renderStock();renderCounter();error();
  };
  $('whhCeliacShowStock').onclick=()=>loadStock(1);
  $('whhCeliacStockRetry').onclick=()=>loadStock(state.stockPage);
  $('whhCeliacClearSelected').onclick=()=>{if(frozen()||state.stockLoading)return;state.selected.clear();renderStock();renderCounter();error();};
  $('whhCeliacAddItem').onclick=addItem;
  $('whhCeliacReview').onclick=()=>{if(frozen())return;try{error();if(!payload())return;renderReview(snapshot());showStep('review');}catch(e){error(e.message);}};
  $('whhCeliacBack').onclick=()=>{if(!frozen())showStep('select');};
  $('whhCeliacConfirm').onclick=async()=>{
    if(state.busy||state.step!=='review')return;
    try{
      error();
      if(!state.pending){
        const body=payload();if(!body)return;
        state.pending={body:{...body,idempotency_key:token()},review:snapshot()};
        try{savePending(state.pending);}catch(e){state.pending=null;throw e;}
      }
      state.busy=true;controls();
      const data=await api('celiac/create',state.pending.body);
      savePending(null);state.pending=null;state.busy=false;state.groups.clear();state.warehouse='';
      $('whhCeliacWarehouse').value='';$('whhCeliacForm').reset();clearCurrent();renderPrepared();showStep('select');close();
      window.ApexWorkspaceSwitch?.markClean?.(modal);
      window.dispatchEvent(new CustomEvent('apex:celiac-holding-created',{detail:data}));
    }catch(e){
      if(e.notApplied){savePending(null);state.pending=null;}
      error(e.message+(state.pending?' Retry preserves the same save request.':''));
    }finally{state.busy=false;controls();}
  };
  showCurrent();renderCounter();renderPrepared();
  // Preparing an item clears its entry controls. Keep its stock split protected
  // until the in-memory draft is removed or confirmed by the server.
  const trackPrepared=()=>window.ApexWorkspaceSwitch?.trackDraft?.(modal,()=>{
    const amounts=rows=>Array.from(rows,([id,row])=>[id,row.quantity]).sort();
    return [Array.from(state.groups,([id,group])=>[id,amounts(group.rows)]).sort(),amounts(state.selected)];
  });
  if(document.readyState==='complete')trackPrepared();
  else window.addEventListener('DOMContentLoaded',trackPrepared,{once:true});
})();

/* User-initiated availability proposals. This page never reserves stock. */
(() => {
  'use strict';
  const root=document.getElementById('directAvailability');if(!root||!document.getElementById('directRefresh'))return;
  const $=id=>document.getElementById(id),message=$('directAvailabilityMessage');
  let applied={},initialized=false;
  let busy=false,current=null,page=1,pages=1,required=0n,selected=new Map(),snapshot=root.dataset.snapshot;
  const element=(tag,text)=>{const n=document.createElement(tag);if(text!==undefined)n.textContent=String(text);return n;};
  const units=value=>{const s=String(value??'').trim();if(!/^[0-9]+$/.test(s))throw Error('Enter a whole proposed quantity.');return BigInt(s);};
  const date=value=>/^\d{4}-\d{2}-\d{2}$/.test(value||'')?value.split('-').reverse().join('-'):value||'—';
  function notice(text,error=false){message.textContent=text;message.dataset.error=String(error);message.hidden=false;}
  function total(){let count=0n;for(const row of selected.values())count+=units(row.qty);return count;}
  function updateTotal(){$('directSelectedTotal').textContent=`Proposed ${total().toLocaleString()} of ${required.toLocaleString()} units · ${selected.size} source locations. Stock remains available to other transactions.`;}
  function state(){root.querySelectorAll('button').forEach(b=>b.disabled=busy);$('directSourcesPrevious').disabled=busy||page<=1;$('directSourcesNext').disabled=busy||page>=pages;for(const id of ['directSaveBatches','directClearBatches'])$(id).disabled=busy||!initialized;root.setAttribute('aria-busy',String(busy));}
  async function run(fn){if(busy)return;busy=true;state();try{await fn();}catch(e){notice(e.message,true);}finally{busy=false;state();}}
  async function api(url,payload){const options={credentials:'same-origin',cache:'no-store',headers:{Accept:'application/json'}};
    if(payload!==undefined){options.method='POST';options.headers['Content-Type']='application/json';options.headers['X-CSRFToken']=document.querySelector('meta[name=csrf-token]')?.content||'';options.body=JSON.stringify(payload);}
    const response=await fetch(url,options);if(!response.headers.get('Content-Type')?.includes('application/json'))throw Error('Availability could not be loaded. Check your session and access.');
    const result=await response.json();if(!response.ok||!result.ok)throw Error(result.message||'Availability could not be updated.');return result;}
  async function load(next=1,criteria=applied){
    const params=new URLSearchParams({page:String(next),...criteria});
    const url=root.dataset.sourcesUrl.replace('/lines/0/','/lines/'+current+'/')+'?'+params;
    const result=await api(url);
    if(!initialized){snapshot=result.snapshot;root.dataset.snapshot=snapshot;selected=new Map(result.selected.map(s=>[String(s.allocation_id),{...s}]));required=units(result.requested_qty);}
    else if(result.snapshot!==snapshot)throw Error('This proposal changed in another session. Close the batch chooser and open it again before saving.');
    applied=criteria;initialized=true;page=result.page;pages=result.pages;
    const warehouse=$('directWarehouse'),value=warehouse.value;warehouse.replaceChildren(new Option('All Warehouses',''));
    result.warehouses.forEach(w=>warehouse.append(new Option(w.label,w.id)));warehouse.value=value;
    const body=$('directSourceRows');body.replaceChildren();
    for(const source of result.rows){
      const tr=element('tr');tr.id='directSource-'+current+'-'+source.allocation_id;tr.dataset.sourceId=source.allocation_id;
      for(const text of [source.batch,date(source.mfg_date),date(source.exp_date),source.warehouse,source.location,source.available_qty,source.proposable_qty])tr.append(element('td',text));
      const cell=element('td'),input=element('input');input.id='directSourceQty-'+current+'-'+source.allocation_id;input.type='text';input.inputMode='numeric';input.className='aa-auto-qty';input.value=selected.get(source.allocation_id)?.qty||'';
      input.setAttribute('aria-label','Proposed quantity for '+source.batch+' at '+source.location);
      input.oninput=()=>{try{const quantity=input.value.trim()?units(input.value):0n;if(quantity>units(source.proposable_qty))throw Error('Proposed quantity exceeds current availability for this source.');
        if(quantity)selected.set(source.allocation_id,{...source,qty:String(quantity)});else selected.delete(source.allocation_id);input.setCustomValidity('');updateTotal();}
        catch(error){input.setCustomValidity(error.message);notice(error.message,true);}};
      cell.append(input);tr.append(cell);body.append(tr);
    }
    if(!result.rows.length){const tr=element('tr'),td=element('td','No eligible stock matches these filters.');td.colSpan=8;tr.append(td);body.append(tr);}
    $('directSourcePage').textContent=`Page ${page} of ${pages} · ${result.total} eligible sources`;
    updateTotal();state();
  }
  function render(result){
    const template=element('template');template.innerHTML=result.html;
    if(template.content.querySelector('script'))throw Error('Unexpected availability response. Reload the proposal.');
    $('directPlanRows').replaceChildren(template.content);snapshot=result.snapshot;root.dataset.snapshot=snapshot;
    if(result.workflow&&window.ApexWorkflow){
      const identity=String(result.workflow.kind)+':'+String(result.workflow.id);
      const tracker=document.querySelector('.apex-workflow[data-workflow-record="'+CSS.escape(identity)+'"]');
      window.ApexWorkflow.mount(tracker?.parentElement||root,result.workflow);
    }
    $('directBatchChooser').hidden=true;current=null;notice(result.message);
    document.dispatchEvent(new CustomEvent('apex:content-updated',{detail:{root:$('directRequirements')}}));
  }
  root.addEventListener('click',event=>{const button=event.target.closest('[data-direct-choose]');if(!button)return;run(async()=>{
    current=button.dataset.directChoose;initialized=false;applied={};selected.clear();page=pages=1;$('directSourceQuery').value='';$('directWarehouse').value='';
    const row=$('directRequirement-'+current);$('directBatchContext').textContent=row?.querySelector('strong')?.textContent||'Selected requirement';
    $('directSourceRows').replaceChildren();
    $('directSelectedTotal').textContent='';
    $('directSourcePage').textContent='Press Enter to load eligible sources and existing proposals.';
    $('directBatchChooser').hidden=false;$('directSourceQuery').focus();$('directBatchChooser').scrollIntoView({behavior:'smooth',block:'nearest'});
  });});
  const findSources=()=>run(()=>load(1,{q:$('directSourceQuery').value.trim(),warehouse_id:$('directWarehouse').value}));
  $('directSourceSearch').onsubmit=event=>{event.preventDefault();findSources();};
  for(const id of ['directSourceQuery','directWarehouse'])window.ApexEnter.bind($(id),findSources);
  $('directSourcesPrevious').onclick=()=>run(()=>load(page-1));$('directSourcesNext').onclick=()=>run(()=>load(page+1));
  $('directBatchClose').onclick=()=>{$('directBatchChooser').hidden=true;current=null;};
  $('directClearBatches').onclick=()=>run(async()=>{selected.clear();await load(page);});
  $('directSaveBatches').onclick=()=>run(async()=>{
    if(!initialized)throw Error('Press Enter to review existing sources first.');
    for(const input of $('directSourceRows').querySelectorAll('input'))if(!input.checkValidity()){input.reportValidity();throw Error(input.validationMessage);}
    if(total()>required)throw Error('The proposed total cannot exceed the requested quantity.');
    const sources=[...selected.values()].map(source=>({allocation_id:source.allocation_id,quantity:source.qty}));
    render(await api(root.dataset.updateUrl,{snapshot,line_id:current,sources}));
  });
  $('directRefresh').onclick=()=>run(async()=>render(await api(root.dataset.updateUrl,{snapshot:root.dataset.snapshot,mode:'FEFO'})));
  state();
})();

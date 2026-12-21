(() => {
  'use strict';
  const el=id=>document.getElementById(id), app=el('celiacNotes');
  if(!app) return;
  el('cnAdd')?.addEventListener('click',()=>{
    el('cnDelivery').hidden=false;
    el('cnDelivery').scrollIntoView({block:'nearest'});
    el('cnDate').focus();
  });
  for(const form of app.querySelectorAll('[data-cn-submit]')){
    form.addEventListener('submit',async e=>{
      e.preventDefault();
      if(form.dataset.busy) return;
      const error=form.querySelector('[data-cn-error]'), save=window.ApexWorkspaceSwitch?.captureSave?.(form);
      const data=new FormData(form);
      form.dataset.busy='1';
      error.textContent='Saving…';
      form.inert=true;
      try{
        const r=await fetch(form.action,{method:'POST',body:data,headers:{'X-CSRFToken':data.get('csrf_token'),'Accept':'application/json'}});
        const result=await r.json();
        if(!r.ok||!result.ok) throw new Error(result.error||'Check the document and retry.');
        form.inert=false;
        save?.();
        error.textContent=result.reference+' saved.';
        if(!window.ApexWorkspaceSwitch?.hasUnsavedChanges()) location.assign(result.redirect);
        else{
          const link=document.createElement('a');link.href=result.redirect;link.textContent=' Open saved document';
          error.append(link);
        }
      }catch(ex){
        error.textContent=ex instanceof SyntaxError?'The save could not be confirmed. Check your session and retry.':ex.message;
        delete form.dataset.busy;
      }finally{form.inert=false;}
    });
  }
  const form=el('cnEditor');
  if(!form)return;
  const selected=new Map(JSON.parse(el('cnInitial').textContent).map(d=>[d.id,d]));
  const fixed=form.dataset.order, error=form.querySelector('[data-cn-error]');
  const button=(parent,text,id,action)=>{
    const b=document.createElement('button');b.type='button';b.className='btn btn-secondary btn-small';
    b.id=id;b.textContent=text;b.onclick=action;parent.append(b);return b;
  };
  function draw(){
    const list=el('cnSelected'), body=el('cnTotals').tBodies[0], totals=new Map();
    list.replaceChildren();body.replaceChildren();
    for(const d of selected.values()){
      const input=document.createElement('input');
      input.type='hidden';input.name='invoice_id';input.value=d.id;list.append(input);
      button(list,d.number+' ×','cnRemove-'+d.id,()=>{selected.delete(d.id);draw();resetInvoices();});
      for(const line of d.lines){
        if(!totals.has(line.id))totals.set(line.id,{...line,total:0n});
        totals.get(line.id).total+=BigInt(line.qty);
      }
    }
    if(!fixed){
      const first=selected.values().next().value;
      el('cnPO').value=first?.po||'';el('cnInternal').value=first?.internal||'';
    }
    el('cnSave').disabled=!selected.size;
    for(const row of totals.values()){
      const tr=body.insertRow();tr.id='cnTotal-'+row.id;
      for(const text of [row.code+' · '+row.name,row.unit,row.total.toLocaleString('en-US')])tr.insertCell().textContent=text;
    }
  }
  let generation=0, controller;
  const applied=new Map();
  function resetInvoices(){
    generation++;controller?.abort();applied.delete(false);
    el('cnResults').textContent='Press Enter to search';
  }
  async function lookup(hosp,page=1,submit=true){
    const seq=++generation;
    controller?.abort(); controller=new AbortController();
    const results=el(hosp?'cnHospitals':'cnResults'), input=el(hosp?'cnFindHospital':'cnInvoiceSearch');
    const url=new URL(form.dataset.source,location.href);
    if(submit)applied.set(hosp,{q:input.value.trim(),...(hosp?{}:{
      hospital:el('cnHospitalId').value,order:fixed||selected.values().next().value?.order||'',internal:el('cnInternal').value
    })});
    if(!applied.has(hosp))return;
    url.searchParams.set('page',page);
    for(const [key,value] of Object.entries(applied.get(hosp)))url.searchParams.set(key,value);
    results.textContent='Loading…';error.textContent='';
    try{
      const res=await fetch(url,{signal:controller.signal,cache:'no-store',headers:{Accept:'application/json'}});
      const data=await res.json();
      if(seq!==generation)return;
      if(!res.ok)throw new Error(data.error||'Unable to load choices.');
      results.replaceChildren();
      for(const d of data.items){
        if(hosp)button(results,d.name+' – '+d.area,'cnHospital-'+d.id,()=>{
          if(d.id!==el('cnHospitalId').value)selected.clear();
          el('cnHospitalId').value=d.id;el('cnHospital').value=d.name;el('cnArea').value=d.area;
          el('cnInvoices').hidden=false;results.replaceChildren();el('cnInvoiceSearch').value='';draw();resetInvoices();
        });
        else if(!selected.has(d.id))button(results,'+ '+d.number+' · '+d.po+' - '+d.internal,'cnPick-'+d.id,()=>{
          selected.set(d.id,d);el('cnInvoiceSearch').value='';draw();resetInvoices();
        });
      }
      if(!results.childElementCount)results.textContent=hosp?'No matching hospital.':'No additional eligible invoices on this page.';
      if(page>1)button(results,'Previous','cnPrev-'+hosp,()=>lookup(hosp,page-1,false));
      if(page<data.pages)button(results,'Next','cnNext-'+hosp,()=>lookup(hosp,page+1,false));
    }catch(ex){if(seq===generation){results.textContent='';error.textContent=ex.message;}}
  }
  for(const [id,btn,hosp] of [['cnFindHospital','cnHospitalFind',true],['cnInvoiceSearch','cnFind',false]]){
    if(!el(id))continue;
    el(id).onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();lookup(hosp);}};
    el(btn).onclick=()=>lookup(hosp);
  }
  draw();
  window.ApexWorkspaceSwitch?.trackDraft(form,()=>[el('cnHospitalId').value,...selected.keys()]);
  if(fixed)resetInvoices();
})();

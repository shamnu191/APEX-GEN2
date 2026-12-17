(() => {
  'use strict';
  const host=document.getElementById('factoryOrder');if(!host)return;
  const output=document.getElementById('factoryMessage');let busy=false;
  const show=(message,error=false)=>{output.hidden=false;output.textContent=message;output.className=`inline-message ${error?'is-error':'is-success'}`;};
  const quantity=value=>{const v=String(value??'').trim();if(!/^\d+$/.test(v)||BigInt(v)>9223372036854775807n)throw Error('Confirmed Quantity must be a nonnegative whole number.');return v;};
  const setBusy=value=>{busy=value;host.querySelectorAll('[data-factory-action],[data-factory-decision]').forEach(b=>b.disabled=value);const b=document.getElementById('factoryDecisionConfirm');if(b)b.disabled=value;};
  async function post(url,payload){
    const response=await fetch(url,{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json','X-CSRFToken':document.querySelector('meta[name="csrf-token"]')?.content??''},body:JSON.stringify(payload)});
    let data;try{data=await response.json();}catch(_){throw Error(`The request could not be completed (HTTP ${response.status}). Reopen the order and try again.`);}
    if(!response.ok||!data.ok)throw Error(data.message||'The action could not be saved.');return data;
  }
  function destination(data){const target=new URL(data.redirect_url||window.location.href,window.location.origin);if(target.origin!==window.location.origin)throw Error('The response returned an invalid navigation target.');window.location.assign(target.href);}
  function collect(draft){
    const lines=[];
    for(const row of host.querySelectorAll('[data-factory-line]')){
      if(!row.querySelector('[data-factory-select]:checked'))continue;
      const raw=row.querySelector('[data-factory-qty]')?.value.trim()??'';
      const eta=row.querySelector('[data-factory-eta]')?.value??'';
      const note=row.querySelector('[data-factory-remarks]')?.value??'';
      if(!draft&&!raw)continue;
      if(raw)quantity(raw);
      if(!draft&&raw&&BigInt(raw)>0n&&!eta)throw Error('Enter an ETA for every positive confirmation.');
      lines.push({purchase_order_line_id:row.dataset.factoryLine,responded_qty:raw,eta,remarks:note,
        expected_ordered_qty:row.dataset.expectedOrdered,expected_confirmed_qty:row.dataset.expectedConfirmed,
        expected_response_recorded:row.dataset.expectedResponded==='true',expected_response_updated_at:row.dataset.expectedStamp||null});
    }
    if(!lines.length)throw Error('Select at least one line and enter a quantity. Blank leaves a line unanswered.');
    return lines;
  }
  function showAdditional(row){
    const note=row.querySelector('[data-factory-overage]');if(!note)return;
    try{
      const raw=row.querySelector('[data-factory-qty]')?.value.trim()??'';
      const extra=raw?BigInt(quantity(raw))-BigInt(row.dataset.expectedOrdered):0n;
      note.hidden=!raw||extra===0n;note.textContent=raw&&extra!==0n?`${extra>0n?'Above':'Below'} Ordered Quantity by ${(extra<0n?-extra:extra).toLocaleString()}. Requester approval is required; Ordered Quantity stays unchanged.`:'';
    }catch(_){note.hidden=true;}
  }
  for(const row of host.querySelectorAll('[data-factory-line]')){
    showAdditional(row);
    for(const input of row.querySelectorAll('[data-factory-qty],[data-factory-eta],[data-factory-remarks]'))input.addEventListener('input',()=>{const checkbox=row.querySelector('[data-factory-select]');if(checkbox&&!checkbox.disabled)checkbox.checked=true;showAdditional(row);});
  }
  for(const button of host.querySelectorAll('[data-factory-action]'))button.addEventListener('click',async()=>{
    if(busy)return;
    const draft=button.dataset.factoryAction==='draft';
    try{
      const lines=collect(draft),remarks=document.getElementById('factoryReason')?.value??'';
      if(!draft&&host.dataset.responseMode==='revision'&&!remarks.trim())throw Error('Enter a reason for revising the existing response or ETA.');
      setBusy(true);
      const data=await post(draft?host.dataset.draftUrl:host.dataset.responseUrl,{lines,remarks,request_key:host.dataset.requestKey,
        workflow_token:host.dataset.workflowToken,response_mode:host.dataset.responseMode});
      show(data.message+(data.warnings?.length?' '+data.warnings.join(' '):''));
      if(!draft){destination(data);return;}
    }catch(error){show(error.message,true);}finally{setBusy(false);}
  });
  const dialog=document.getElementById('factoryDecisionDialog'),form=document.getElementById('factoryDecisionForm'),reason=document.getElementById('factoryDecisionReason'),dialogError=document.getElementById('factoryDecisionError');let decision=null;
  async function decide(action,remarks=''){
    if(busy)return;
    try{setBusy(true);const data=await post(host.dataset.decisionUrl,{action,remarks,request_key:host.dataset.requestKey,
      workflow_token:host.dataset.workflowToken});show(data.message);dialog?.close();destination(data);}
    catch(error){if(dialog?.open){dialogError.textContent=error.message;dialogError.hidden=false;}else show(error.message,true);}
    finally{setBusy(false);}
  }
  for(const button of host.querySelectorAll('[data-factory-decision]'))button.addEventListener('click',()=>{
    if(busy)return;decision=button.dataset.factoryDecision;
    if(decision==='ACCEPT'){decide(decision);return;}
    const reject=decision==='REJECT';document.getElementById('factoryDecisionTitle').textContent=reject?'Reject Purchase Order':'Send Purchase Order for Edit';
    document.getElementById('factoryDecisionLabel').textContent=reject?'Rejection Reason (required)':'Explain Required Changes (required)';
    document.getElementById('factoryDecisionConfirm').textContent=reject?'Confirm Rejection':'Send for Edit';reason.value='';dialogError.hidden=true;dialog.showModal();reason.focus();
  });
  document.getElementById('factoryDecisionConfirm')?.addEventListener('click',()=>{if(!reason.value.trim()){reason.setCustomValidity('Please enter the required remarks.');reason.reportValidity();return;}reason.setCustomValidity('');if(form.reportValidity())decide(decision,reason.value);});
  reason?.addEventListener('input',()=>reason.setCustomValidity(''));
  for(const section of host.querySelectorAll('[data-factory-history]')){
    const content=section.querySelector('[data-history-content]'),prev=section.querySelector('[data-history-previous]'),next=section.querySelector('[data-history-next]');let page=1,loaded=false,loading=false;
    const paragraph=(text,kind='p')=>{const p=document.createElement(kind);p.textContent=text;return p;};
    async function load(target){
      if(loading)return;loading=true;prev.disabled=true;next.disabled=true;content.replaceChildren(window.ApexModuleLoading?.localCard('History') || paragraph('Loading history…'));
      try{
        const url=new URL(section.dataset.url,window.location.origin);url.searchParams.set('page',String(target));
        const response=await fetch(url,{credentials:'same-origin'});const data=await response.json();if(!response.ok||!data.ok)throw Error(data.message||'History could not be loaded.');
        content.replaceChildren();const rows=data.events||data.actions||data.documents||[];
        if(!rows.length)content.append(paragraph('No records yet.'));
        for(const row of rows){
          const entry=document.createElement('article');entry.className='factory-history-entry';
          const time=row.timestamp||row.generated_at||'';const formatted=time?new Intl.DateTimeFormat('en-GB',{dateStyle:'medium',timeStyle:'short',timeZone:'Asia/Riyadh'}).format(new Date(time)):'';
          if(section.dataset.factoryHistory==='responses'){
            entry.append(paragraph(`${row.response_mode==='FACTORY_REVISION'?'Confirmation revised':'Response submitted'} · ${formatted}`,'strong'));
            for(const line of row.lines||[])entry.append(paragraph(`PO Line ${line.line_number||line.purchase_order_line_id}: Confirmed ${line.old_confirmed_qty} → ${line.new_confirmed_qty}; ETA ${line.old_eta||'—'} → ${line.new_eta||'—'}`));
          }else if(section.dataset.factoryHistory==='decisions'){
            const labels={ACCEPT:'Accepted',REJECT:'Rejected',SEND_FOR_EDIT:'Sent for Edit',INTERNAL_ISSUE:'Issued internally'};
            entry.append(paragraph(`${labels[row.action]||row.action} · Version ${row.document_version} · ${formatted}`,'strong'));
          }else{
            entry.append(paragraph(`PO Version ${row.document_version} · ${formatted}`,'strong'));
            if(row.download_url){const url=new URL(row.download_url,window.location.origin);if(url.origin===window.location.origin){const link=document.createElement('a');link.href=url.href;link.className='btn btn-secondary';link.textContent='Download PDF';entry.append(link);}}
          }
          if(row.remarks)entry.append(paragraph(row.remarks));content.append(entry);
        }
        page=data.page||target;loaded=true;section.querySelector('[data-history-page]').textContent=`Page ${page}`;prev.disabled=!data.has_prev;next.disabled=!data.has_next;
        window.ApexPagination.enhance(section.querySelector('.factory-history-pagination'),{page,pages:data.pages,total:data.total,recordLabel:'history entries',onPageChange:load});
      }catch(error){content.replaceChildren(paragraph(error.message));}finally{loading=false;}
    }
    section.addEventListener('toggle',()=>{if(section.open&&!loaded)load(page);});prev.addEventListener('click',()=>load(page-1));next.addEventListener('click',()=>load(page+1));
  }
})();

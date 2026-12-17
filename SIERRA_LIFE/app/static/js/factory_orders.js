/* Factory decisions keep canonical IDs, stable retry keys and the open record. */
(() => {
  'use strict';
  const safeURL=value=>{const url=new URL(value,window.location.href);if(url.origin!==window.location.origin||!/^https?:$/.test(url.protocol))throw Error('The response returned an invalid navigation target.');return url;};
  async function readJSON(response){
    const type=(response.headers.get('Content-Type')||'').toLowerCase();
    if(response.redirected)throw Error('Your session changed. Sign in again and refresh this order before continuing.');
    if(!type.includes('application/json')&&!type.includes('+json')){
      const advice=response.status===401||response.status===403?'Sign in again or ask an administrator to check your access.':response.status===400?'Refresh the order to renew its security token.':'Keep this order open and retry, or refresh to check its saved status.';
      throw Error(`The server returned an unexpected response (HTTP ${response.status}). ${advice}`);
    }
    let data;
    try{data=await response.json();}catch(_){throw Error(`The server returned an unreadable response (HTTP ${response.status}). Refresh to check the saved status before retrying.`);}
    if(!data||typeof data!=='object'||Array.isArray(data))throw Error('The server returned an invalid Factory response. Refresh to check the saved status.');
    if(!response.ok||data.ok!==true)throw Error(data.message||data.error||`The action could not be saved (HTTP ${response.status}).`);
    return data;
  }
  async function post(url,payload){
    let response;
    try{response=await fetch(safeURL(url),{method:'POST',credentials:'same-origin',headers:{'Accept':'application/json','Content-Type':'application/json','X-Requested-With':'XMLHttpRequest','X-CSRFToken':document.querySelector('meta[name="csrf-token"]')?.content??''},body:JSON.stringify(payload)});}
    catch(_){throw Error('The connection was interrupted. Retry this same action to obtain its saved status; the retry will not create a duplicate decision.');}
    return readJSON(response);
  }
  function initialize(){
    const host=document.getElementById('factoryOrder');if(!host||host.dataset.factoryBound==='true')return;
    host.dataset.factoryBound='true';
    const output=document.getElementById('factoryMessage');let busy=false;
    const show=(message,error=false)=>{if(!output)return;output.hidden=false;output.textContent=message;output.className=`inline-message ${error?'is-error':'is-success'}`;};
    const quantity=value=>{const v=String(value??'').trim();if(!/^\d+$/.test(v)||BigInt(v)>9223372036854775807n)throw Error('Confirmed Quantity must be a nonnegative whole number.');return v;};
    const setBusy=value=>{busy=value;host.setAttribute('aria-busy',String(value));host.querySelectorAll('[data-factory-action],[data-factory-decision]').forEach(b=>b.disabled=value);const b=document.getElementById('factoryDecisionConfirm');if(b)b.disabled=value;};
    const draftRows=excluded=>[...host.querySelectorAll('[data-factory-line]')].filter(row=>!excluded.has(row.dataset.factoryLine)).map(row=>({id:row.dataset.factoryLine,selected:!!row.querySelector('[data-factory-select]:checked'),quantity:row.querySelector('[data-factory-qty]')?.value,eta:row.querySelector('[data-factory-eta]')?.value,remarks:row.querySelector('[data-factory-remarks]')?.value}));
    async function refreshSaved(data,submitted=[]){
      const root=host.closest('.internal-detail-page'),oldURL=new URL(window.location.href),target=safeURL(data.redirect_url||oldURL.href);
      const remaining=draftRows(new Set(submitted.map(String))),openHistory=[...host.querySelectorAll('[data-factory-history][open]')].map(n=>n.dataset.factoryHistory);
      const scroll={x:window.scrollX,y:window.scrollY},tableScroll=host.querySelector('.table-wrap')?.scrollLeft||0;
      for(const key of ['q','page','waiting']){if(oldURL.searchParams.has(key))target.searchParams.set(key,oldURL.searchParams.get(key));else target.searchParams.delete(key);}
      try{
        const response=await fetch(target,{credentials:'same-origin',cache:'no-store',redirect:'error',headers:{'Accept':'text/html','X-APEX-Preview':'record'}});
        if(!response.ok)throw Error(`HTTP ${response.status}`);
        const doc=new DOMParser().parseFromString(await response.text(),'text/html'),replacement=doc.querySelector('.internal-detail-page');
        if(!root||!replacement?.querySelector('#factoryOrder'))throw Error('The refreshed order was not returned.');
        const oldBack=root.querySelector('.internal-detail-nav a'),newBack=replacement.querySelector('.internal-detail-nav a');
        if(oldBack&&newBack){newBack.href=oldBack.href;newBack.textContent=oldBack.textContent;}
        root.replaceWith(replacement);
        if(/\/factory\/(order-requests|confirmed-orders)\/\d+/.test(oldURL.pathname))history.replaceState(history.state,'',target.pathname+target.search);
        initialize();
        const nextHost=document.getElementById('factoryOrder');
        for(const saved of remaining){
          const row=[...nextHost.querySelectorAll('[data-factory-line]')].find(n=>n.dataset.factoryLine===saved.id);if(!row)continue;
          for(const [selector,value] of [['[data-factory-qty]',saved.quantity],['[data-factory-eta]',saved.eta],['[data-factory-remarks]',saved.remarks]]){const input=row.querySelector(selector);if(input&&value!==undefined){input.value=value;input.dispatchEvent(new Event('input'));}}
          const check=row.querySelector('[data-factory-select]');if(check)check.checked=saved.selected;
        }
        const notice=document.getElementById('factoryMessage');if(notice){notice.hidden=false;notice.className='inline-message is-success';notice.textContent=data.message+(data.warnings?.length?' '+data.warnings.join(' '):'');}
        for(const section of nextHost.querySelectorAll('[data-factory-history]'))if(openHistory.includes(section.dataset.factoryHistory))section.open=true;
        window.ApexPagination?.refresh(nextHost);window.ApexTableLayouts?.refresh();
        requestAnimationFrame(()=>{const table=nextHost.querySelector('.table-wrap');if(table)table.scrollLeft=tableScroll;window.scrollTo(scroll.x,scroll.y);});
        document.dispatchEvent(new CustomEvent('apex:factory-order-updated',{detail:data}));
      }catch(_){
        // The mutation already succeeded. Keep its truthful success and disable
        // stale controls until the user refreshes; never imply it rolled back.
        show(`${data.message} The saved status could not be refreshed. Refresh this order to continue.`);
        host.querySelectorAll('[data-factory-action],[data-factory-decision]').forEach(button=>{button.disabled=true;button.dataset.factoryStale='true';});
      }
    }
    function collect(draft){
      const lines=[];
      for(const row of host.querySelectorAll('[data-factory-line]')){
        if(!row.querySelector('[data-factory-select]:checked'))continue;
        const raw=row.querySelector('[data-factory-qty]')?.value.trim()??'',eta=row.querySelector('[data-factory-eta]')?.value??'',note=row.querySelector('[data-factory-remarks]')?.value??'';
        if(!draft&&!raw)continue;
        if(raw)quantity(raw);
        if(!draft&&raw&&BigInt(raw)>0n&&!eta)throw Error('Enter an ETA for every positive confirmation.');
        if(!draft&&raw&&BigInt(raw)===0n&&!note.trim()&&!document.getElementById('factoryReason')?.value.trim())throw Error('Enter a rejection reason for each line marked unable to supply.');
        lines.push({purchase_order_line_id:row.dataset.factoryLine,responded_qty:raw,eta,remarks:note,expected_ordered_qty:row.dataset.expectedOrdered,expected_confirmed_qty:row.dataset.expectedConfirmed,expected_response_recorded:row.dataset.expectedResponded==='true',expected_response_updated_at:row.dataset.expectedStamp||null});
      }
      if(!lines.length)throw Error('Select at least one line and enter a quantity. Blank leaves a line unanswered.');
      return lines;
    }
    function showAdditional(row){
      const note=row.querySelector('[data-factory-overage]');if(!note)return;
      try{const raw=row.querySelector('[data-factory-qty]')?.value.trim()??'',extra=raw?BigInt(quantity(raw))-BigInt(row.dataset.expectedOrdered):0n;note.hidden=!raw||extra===0n;note.textContent=raw&&extra!==0n?`${extra>0n?'Above':'Below'} Ordered Quantity by ${(extra<0n?-extra:extra).toLocaleString()}. Customer approval is required; Ordered Quantity stays unchanged.`:'';}catch(_){note.hidden=true;}
    }
    for(const row of host.querySelectorAll('[data-factory-line]')){showAdditional(row);for(const input of row.querySelectorAll('[data-factory-qty],[data-factory-eta],[data-factory-remarks]'))input.addEventListener('input',()=>{const checkbox=row.querySelector('[data-factory-select]');if(checkbox&&!checkbox.disabled)checkbox.checked=true;showAdditional(row);});}
    for(const button of host.querySelectorAll('[data-factory-action]'))button.addEventListener('click',async()=>{
      if(busy||button.dataset.factoryStale)return;
      const draft=button.dataset.factoryAction==='draft';
      try{const lines=collect(draft),remarks=document.getElementById('factoryReason')?.value??'';
        if(!draft&&host.dataset.responseMode==='revision'&&!remarks.trim())throw Error('Enter a reason for revising the existing response or ETA.');
        setBusy(true);const data=await post(draft?host.dataset.draftUrl:host.dataset.responseUrl,{lines,remarks,request_key:host.dataset.requestKey,workflow_token:host.dataset.workflowToken,response_mode:host.dataset.responseMode});
        show(data.message+(data.warnings?.length?' '+data.warnings.join(' '):''));if(!draft)await refreshSaved(data,lines.map(line=>line.purchase_order_line_id));
      }catch(error){show(error.message,true);}finally{setBusy(false);host.querySelectorAll('[data-factory-stale]').forEach(b=>b.disabled=true);}
    });
    const dialog=document.getElementById('factoryDecisionDialog'),form=document.getElementById('factoryDecisionForm'),reason=document.getElementById('factoryDecisionReason'),dialogError=document.getElementById('factoryDecisionError'),savedReasons={};let decision=null;
    async function decide(action,remarks=''){
      if(busy)return;
      try{setBusy(true);const data=await post(host.dataset.decisionUrl,{action,remarks,request_key:host.dataset.requestKey,workflow_token:host.dataset.workflowToken});show(data.message);delete savedReasons[action];dialog?.close();await refreshSaved(data);}
      catch(error){if(dialog?.open){dialogError.textContent=error.message;dialogError.hidden=false;}else show(error.message,true);}
      finally{setBusy(false);host.querySelectorAll('[data-factory-stale]').forEach(b=>b.disabled=true);}
    }
    for(const button of host.querySelectorAll('[data-factory-decision]'))button.addEventListener('click',()=>{
      if(busy||button.dataset.factoryStale)return;decision=button.dataset.factoryDecision;
      if(decision==='ACCEPT'){decide(decision);return;}
      const reject=decision==='REJECT';document.getElementById('factoryDecisionTitle').textContent=reject?'Reject Purchase Order':'Send Purchase Order for Edit';document.getElementById('factoryDecisionLabel').textContent=reject?'Rejection Reason (required)':'Explain Required Changes (required)';document.getElementById('factoryDecisionConfirm').textContent=reject?'Confirm Rejection':'Send for Edit';reason.value=savedReasons[decision]||'';dialogError.hidden=true;dialog.showModal();reason.focus();
    });
    document.getElementById('factoryDecisionConfirm')?.addEventListener('click',()=>{if(!reason.value.trim()){reason.setCustomValidity('Please enter the required remarks.');reason.reportValidity();return;}reason.setCustomValidity('');if(form.reportValidity())decide(decision,reason.value);});
    reason?.addEventListener('input',()=>{reason.setCustomValidity('');savedReasons[decision]=reason.value;});
    for(const section of host.querySelectorAll('[data-factory-history]')){
      const content=section.querySelector('[data-history-content]'),prev=section.querySelector('[data-history-previous]'),next=section.querySelector('[data-history-next]');let page=1,loaded=false,loading=false;
      const paragraph=(text,kind='p')=>{const p=document.createElement(kind);p.textContent=text;return p;};
      async function load(target){
        if(loading)return;loading=true;prev.disabled=true;next.disabled=true;content.replaceChildren(window.ApexModuleLoading?.localCard('History') || paragraph('Loading history…'));
        try{const url=safeURL(section.dataset.url);url.searchParams.set('page',String(target));const data=await readJSON(await fetch(url,{credentials:'same-origin',headers:{'Accept':'application/json'}}));content.replaceChildren();const rows=data.events||data.actions||data.documents||[];if(!rows.length)content.append(paragraph('No records yet.'));
          for(const row of rows){const entry=document.createElement('article');entry.className='factory-history-entry';const time=row.timestamp||row.generated_at||'',formatted=time?new Intl.DateTimeFormat('en-GB',{dateStyle:'medium',timeStyle:'short',timeZone:'Asia/Riyadh'}).format(new Date(time)):'';
            if(section.dataset.factoryHistory==='responses'){entry.append(paragraph(`${row.response_mode==='FACTORY_REVISION'?'Confirmation revised':'Response submitted'} · ${formatted}`,'strong'));for(const line of row.lines||[])entry.append(paragraph(`PO Line ${line.line_number||line.purchase_order_line_id}: Confirmed ${line.old_confirmed_qty} → ${line.new_confirmed_qty}; ETA ${line.old_eta||'—'} → ${line.new_eta||'—'}`));}
            else if(section.dataset.factoryHistory==='decisions'){const labels={ACCEPT:'Accepted for departmental review',REJECT:'Rejected',SEND_FOR_EDIT:'Sent for Edit',INTERNAL_ISSUE:'Issued internally'};entry.append(paragraph(`${labels[row.action]||row.action} · Version ${row.document_version} · ${formatted}`,'strong'));}
            else{entry.append(paragraph(`PO Version ${row.document_version} · ${formatted}`,'strong'));if(row.download_url){const link=document.createElement('a');link.href=safeURL(row.download_url).href;link.className='btn btn-secondary';link.textContent='Download PDF';entry.append(link);}}
            if(row.remarks)entry.append(paragraph(row.remarks));content.append(entry);
          }
          page=data.page||target;loaded=true;section.querySelector('[data-history-page]').textContent=`Page ${page}`;prev.disabled=!data.has_prev;next.disabled=!data.has_next;window.ApexPagination?.enhance(section.querySelector('.factory-history-pagination'),{page,pages:data.pages,total:data.total,recordLabel:'history entries',onPageChange:load});
        }catch(error){content.replaceChildren(paragraph(error.message));}finally{loading=false;}
      }
      section.addEventListener('toggle',()=>{if(section.open&&!loaded)load(page);});prev.addEventListener('click',()=>load(page-1));next.addEventListener('click',()=>load(page+1));
    }
  }
  window.ApexFactoryOrders=Object.freeze({initialize});initialize();
})();

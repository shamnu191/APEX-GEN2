(() => {
  'use strict';
  const $=id=>document.getElementById(id);
  let root=document.querySelector('[data-asn-editor]');
  const dialog=$('asnCorrection');
  if(!root||!dialog)return;
  const field=$('asnNewNumber'), submit=$('asnConfirm'), error=$('asnProblem');
  const normalize=v=>v.trim().replace(/\s+/g,' ').toUpperCase();
  let deleting=false, current, busy=false, generation=0;
  function problem(s){error.textContent=s;error.hidden=!s}
  async function call(endpoint,payload){
    const options={cache:'no-store',headers:{Accept:'application/json'}};
    if(payload){
      options.method='POST';
      options.headers['X-CSRFToken']=document.querySelector('meta[name=csrf-token]').content;
      options.headers['Content-Type']='application/json';
      options.body=JSON.stringify(payload)
    }
    const r=await fetch(root.dataset.base+endpoint,options);
    const answer=await r.json().catch(()=>null);
    if(!answer||!r.ok||answer.ok===false)throw Error(answer?.message||'Review your access and the current ASN before trying again.');
    return answer.result||answer
  }
  function publish(updated){
    const number=updated.number;
    const doc=window.top.document;
    const selector='[data-asn-id="'+current.id+'"],[data-linked-asn="'+current.id+'"],[data-schedule-id="asn:'+current.id+'"]';
    for(const frame of [window.top,...Array.from(doc.querySelectorAll('iframe[id^=apexView-]'),e=>e.contentWindow)]){
      try{
        const scope=frame.document;
        if(updated.invoice_ids?.length){
          const ids=new Set(updated.invoice_ids);
          const changed=old=>{
            if(!old||old==='—'||old.trim().toUpperCase()===current.asn_number.toUpperCase())return number;
            const parts=old.split(/(\s+-\s+|\s*[,;|\n]\s*)/);
            if(!parts.some(v=>v.trim().toUpperCase()===current.asn_number.toUpperCase()))return parts.includes(number)?old:old+' - '+number;
            return parts.map(v=>v.trim().toUpperCase()===current.asn_number.toUpperCase()?number:v).join('');
          };
          for(const node of scope.querySelectorAll('[data-current-invoice-asn],[data-invoice-asn-card]')){
            if(ids.has(node.dataset.invoiceAsnCard)){
              const v=JSON.parse(node.dataset.cardValues);v.asn_number=changed(v.asn_number);node.dataset.cardValues=JSON.stringify(v);
            }else if(ids.has(node.dataset.currentInvoiceAsn)){
              if(node.matches('input')){if(node.value===node.defaultValue)node.value=node.defaultValue=changed(node.value);}
              else node.textContent=changed(node.textContent);
            }
          }
        }
        for(const node of [...scope.querySelectorAll(selector),...(scope.getElementById('glTableTemplate')?.content.querySelectorAll(selector)||[])]){
          if(!number){
            if(node.matches('[data-linked-asn]'))node.textContent='—';else node.remove();
            continue
          }
          const walker=scope.createTreeWalker(node,NodeFilter.SHOW_TEXT);
          while(walker.nextNode())if(walker.currentNode.nodeValue.trim()===current.asn_number)walker.currentNode.nodeValue=number;
          if(node.dataset.cardValues){
            const values=JSON.parse(node.dataset.cardValues);
            for(const k of ['reference','asn_number'])if(values[k]===current.asn_number)values[k]=number;
            node.dataset.cardValues=JSON.stringify(values)
          }
          for(const k of ['title','aria-label'])if(node.hasAttribute(k))node.setAttribute(k,node.getAttribute(k).replace(current.asn_number,number))
        }
        for(const editor of scope.querySelectorAll('[data-asn-editor]')){
          const data=JSON.parse(editor.dataset.asnData);
          if(String(data.id)!==String(current.id))continue;
          if(!number){if(editor!==root)editor.remove();continue}
          const heading=editor.querySelector('[data-current-number]');
          if(heading)heading.textContent=number;
          // Never replace a peer's version if its loaded lines were already stale.
          if(editor!==root&&data.snapshot===current.snapshot&&data.asn_number===current.asn_number){
            editor.dataset.asnData=JSON.stringify({...data,asn_number:number,snapshot:updated.snapshot});
            editor.dispatchEvent(new CustomEvent('apex:asn-number',{detail:updated}))
          }
        }
      }catch(_){/* A closing tab may already be detached. */}
    }
  }
  async function open(remove){
    if(busy)return;
    if($('asnUnsaved')&&!$('asnUnsaved').hidden){
      $('asnError').hidden=false;$('asnError').textContent='Save or discard line changes before correcting this booking.';return
    }
    const token=++generation;
    deleting=remove;current=JSON.parse(root.dataset.asnData);
    problem('');$('asnExisting').textContent=field.value=current.asn_number;
    $('asnNewLabel').hidden=field.disabled=remove;field.required=!remove;
    $('asnCorrectionTitle').textContent=remove?'Delete entire ASN?':'Edit ASN number';
    $('asnBack').textContent=remove?'Go Back':'Cancel';
    submit.textContent=remove?'Delete ASN':'Save';submit.disabled=remove;
    submit.classList.toggle('asn-danger',remove);
    const area=$('asnImpact');area.replaceChildren();dialog.showModal();
    if(!remove){field.select();return}
    area.textContent='Reviewing the saved lines…';
    try{
      const impact=await call('/removal-review');
      if(token!==generation||!dialog.open)return;
      if(impact.snapshot!==current.snapshot||impact.number!==current.asn_number)throw Error('The ASN changed. Refresh Full Details.');
      area.textContent='The entire booking will be deleted and its number made available again. Outstanding reservations and PO commitments will be released.';
      const list=document.createElement('ul');
      for(const line of impact.lines){
        const item=document.createElement('li');
        item.textContent=line.po+' · Line '+line.line+' · Booked '+line.qty+' · Reserved '+line.reserved;
        list.append(item)
      }
      area.append(list);
      if(impact.links.length)area.append('Linked records · '+impact.links.join(', '));
      submit.disabled=false
    }catch(e){area.replaceChildren();problem(e.message)}
  }
  document.addEventListener('apex:asn-preview-ready',()=>{
    const refreshed=document.querySelector('[data-asn-editor]');
    if(refreshed)root=refreshed;
  });
  document.addEventListener('click',event=>{if(event.target.closest('#asnRename'))open(false);});
  $('asnRemove')?.addEventListener('click',()=>open(true));
  $('asnBack').onclick=()=>{if(!busy)dialog.close()};
  dialog.oncancel=e=>{if(busy)e.preventDefault()};
  $('asnCorrectionForm').onsubmit=async e=>{
    e.preventDefault();if(busy||submit.disabled)return;
    const number=normalize(field.value);
    if(!deleting&&number===normalize(current.asn_number)){dialog.close();return}
    busy=submit.disabled=true;problem('');
    try{
      const result=await call(deleting?'/delete':'/correct-number',{snapshot:current.snapshot,current:current.asn_number,number});
      dialog.close();publish(result);
      if(result.deleted){location.replace(root.dataset.base.replace(/\/[0-9]+$/,'/'));return}
      document.title=result.number+' · ASN Booking';
      root.dataset.asnData=JSON.stringify({...current,asn_number:result.number,snapshot:result.snapshot});
      root.dispatchEvent(new CustomEvent('apex:asn-number',{detail:result}));
      $('asnNotice').textContent='ASN number saved.';$('asnNotice').hidden=false
    }catch(e){problem(e.message)}
    finally{busy=submit.disabled=false}
  }
})();

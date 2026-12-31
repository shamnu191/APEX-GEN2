/* A receipt belongs to one permanent invoice. Display only local document metadata. */
(() => {
  'use strict';
  const $=id=>document.getElementById(id);
  let current;
  const removing=new Set();
  const icons={
    Preview:'M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12Z M15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0',
    Download:'M12 3v12m-5-5 5 5 5-5M4 15v4a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-4',
    Delete:'M3 6h18M9 6V3h6v3M5 6l1 14a1 1 0 0 0 1 1h10a1 1 0 0 0 1-1l1-14M10 10v7m4-7v7'
  };
  function el(tag,cls,text){
    const n=document.createElement(tag);
    if(cls)n.className=cls;
    if(text)n.textContent=text;
    return n;
  }
  const live=p=>p===current && p.node.isConnected && !p.life.signal.aborted;
  function button(p,key,text,fn,cls='btn btn-secondary btn-small'){
    const b=el('button',cls,text);
    b.type='button';b.id='invoiceDoc'+key;b.dataset.enterManaged='true';
    b.addEventListener('click',async e=>{
      e.preventDefault();e.stopPropagation();
      if(!live(p)||b.disabled)return;
      b.disabled=true;
      try{await fn();}
      catch(err){if(live(p)&&!p.life.signal.aborted)notice(p,err.message,true);}
      finally{if(b.isConnected)b.disabled=false;}
    });
    return b;
  }
  function notice(p,text,error=false){
    p.note.replaceChildren();
    p.note.className=error?'iv-doc-error':'iv-sub';
    if(text)p.note.append(document.createTextNode(text));
    p.note.hidden=!text;
  }
  function clear(){
    current?.read?.abort();
    current?.life.abort();
    current=null;
  }
  function mount(node,invoice){
    clear();
    const id=String(invoice.id);
    if(!node||node.dataset.invoice!==id)return;
    const note=$('invoiceDocumentMessage');
    if(!window.ApexRecordDocuments){
      note.hidden=false;note.textContent='Reopen Invoicing to load document controls.';return;
    }
    const p={node,note,id,invoice,life:new AbortController(),api:window.ApexRecordDocuments.forRecord('invoices',id)};
    current=p;
    void refresh(p);
  }
  function offer(p){
    const host=$('invoiceReceiptUpload');
    if(!live(p)||!host)return;
    host.replaceChildren();
    const choice=p.invoice.gr_status?.toLowerCase();
    const slot=p.slots?.find(s=>s.choice===choice);
    if(slot?.required&&!slot.file)host.append(el('span','iv-doc-pending',choice.toUpperCase()+' required for Confirm documents'));
    if(!slot?.upload||slot.file||p.invoice.fully_cancelled||p.read){
      if(p.node.closest('.folioInvoice')&&slot?.enabled&&!slot.file&&!slot.configured&&!p.read)
        host.append(el('span','iv-doc-pending',choice.toUpperCase()+' · Storage destination not configured'));
      return;
    }
    const b=button(p,'Add','Add Attachment',()=>{
      if(!p.saving && p.slots.includes(slot))return p.api.manage(choice,p.life.signal);
    },'btn btn-secondary btn-small iv-attach');
    if(p.node.closest('.folioInvoice'))b.textContent='Upload '+choice.toUpperCase();
    b.id='invoiceAddAttachment';b.disabled=Boolean(p.saving);
    b.title='Attach '+choice.toUpperCase()+' to '+p.invoice.invoice_number;
    host.append(b);
    window.ApexFileDrop?.(b,null,file=>{
      if(live(p)&&!p.saving&&p.slots.includes(slot)&&!p.life.signal.aborted)
        return p.api.manage(choice,p.life.signal,{slot:String(slot.id),file});
    });
  }
  function icon(p,action,label,fn){
    const text=action+' '+label,b=button(p,action+label,'',fn,'iv-file-icon iv-file-'+action.toLowerCase());
    b.title=text;b.setAttribute('aria-label',text);
    b.innerHTML='<svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"><path d="'+icons[action]+'"/></svg>';
    return b;
  }
  async function remove(p,file,label){
    if(removing.has(file.id)||!file.remove||!file.removal_token||file.busy)return;
    if(!await p.api.confirmRemoval(file,p.invoice.invoice_number,label,p.life.signal)||!live(p))return;
    removing.add(file.id);
    notice(p,'Checking '+label+' in the original OneDrive folder…');
    const column=$('invoiceDocument'+label);
    if(column)column.inert=true;
    let failure;
    try{await p.api.remove(file);}
    catch(err){failure=err;}
    finally{
      removing.delete(file.id);
      if(column)column.inert=false;
      // A lost HTTP response must only trigger a read. Never replay the POST.
      if(current?.id===p.id && live(current))await refresh(current,{label,failure});
    }
  }
  function saved(p,slot){
    const file=slot.file,label=slot.choice.toUpperCase(),col=el('div','iv-doc-cell');
    col.id='invoiceDocument'+label;
    const preview=()=>p.api.open(file,p.life.signal),download=()=>p.api.download(file,p.life.signal);
    const name=file.preview||file.download?
      button(p,'Open'+label,file.name,file.preview?preview:download,'iv-doc-link'):el('span','',file.name);
    name.title=file.name;
    col.append(el('strong','',label),name);
    const actions=el('div','iv-file-actions');
    if(file.preview)actions.append(icon(p,'Preview',label,preview));
    if(file.download)actions.append(icon(p,'Download',label,download));
    if(file.remove&&file.removal_token&&!file.busy)actions.append(icon(p,'Delete',label,()=>remove(p,file,label)));
    if(actions.childElementCount)col.append(actions);
    col.inert=removing.has(file.id);
    return col;
  }
  function draw(p,info,operation){
    p.node.removeAttribute('aria-busy');
    const kinds=p.invoice.operation_type==='direct_customers'?['pod']:['pod','gr'];
    p.slots=kinds.map(k=>info.slots.find(s=>s.field==='documents' && s.choice===k)).filter(Boolean);
    const other=$('doc-invoices-'+p.id);
    if(other)other.hidden=!info.slots.some(s=>s.field!=='documents'||!['pod','gr'].includes(s.choice));
    offer(p);
    p.node.querySelectorAll('.iv-doc-cell').forEach(n=>n.remove());
    const pending=$('invoiceDocumentPending');
    pending.replaceChildren();
    for(const slot of p.slots){
      const file=slot.file;
      if(!file){
        if(slot.required&&slot.removed)pending.append(el('div','iv-doc-pending',slot.choice.toUpperCase()+' · Replacement required'));
        continue;
      }
      if(file.status==='active'){p.node.append(saved(p,slot));continue;}
      const label=slot.choice.toUpperCase(),row=el('div','iv-doc-pending');
      const what=file.status.startsWith('delet')?'removal':'upload';
      row.append(el('span','',label+' '+what+' awaiting confirmation · '+file.name));
      if(file.message)row.append(el('small','',file.message));
      if(file.admin&&!file.busy&&what==='removal')row.append(button(p,'Restore'+label,'Verify & Restore',async()=>{
        try{await p.api.recovery(file,p.invoice.invoice_number,'restore',p.life.signal);}
        finally{if(live(p))await refresh(p);}
      }));
      if(file.remove&&file.removal_token&&!file.busy)row.append(button(p,'Retry'+label,'Retry removal',()=>remove(p,file,label)));
      if(file.admin&&!file.busy)row.append(button(p,'Review'+label,'Review '+label,()=>p.api.manage(slot.choice,p.life.signal)));
      pending.append(row);
    }
    if(pending.childElementCount)pending.append(button(p,'Refresh','Refresh documents',()=>refresh(p)));
    notice(p,'');
    if(operation){
      const {label,failure}=operation;
      const slot=p.slots.find(s=>s.choice===label.toLowerCase());
      if(failure)notice(p,slot&&!slot.file?label+' is no longer attached. The document list has been refreshed.':failure.message,true);
      else notice(p,label+' removed from OneDrive.');
    }
  }
  async function refresh(p,operation){
    if(!live(p))return;
    p.read?.abort();
    const read=new AbortController();p.read=read;
    p.node.setAttribute('aria-busy','true');offer(p);
    try{
      const info=await p.api.list(read.signal);
      if(!live(p)||p.read!==read)return;
      p.read=null;
      draw(p,info,operation);
    }catch(err){
      if(!live(p)||read.signal.aborted)return;
      p.read=null;p.node.removeAttribute('aria-busy');
      p.slots=[];offer(p);
      p.node.querySelectorAll('.iv-doc-cell').forEach(n=>n.remove());
      $('invoiceDocumentPending').replaceChildren();
      notice(p,(operation?.failure?.message||'')+' Could not refresh saved files. Check their status before retrying.',true);
      p.note.append(button(p,'Retry','Refresh documents',()=>refresh(p)));
    }
  }
  function saving(id,flag){
    if(current?.id!==String(id))return;
    current.saving=flag;offer(current);
  }
  function confirmed(invoice){
    if(!current||current.id!==String(invoice.id))return;
    const changed=current.invoice.gr_status!==invoice.gr_status;
    current.invoice=invoice;
    if(changed||current.node.closest('.folioInvoice'))void refresh(current);
    else offer(current);
  }
  document.addEventListener('apex:document-change',event=>{
    const {code,id,info}=event.detail;
    if(code!=='invoices'||!current||!live(current)||current.id!==id)return;
    current.read?.abort();current.read=null;
    if(info)draw(current,info);
    else void refresh(current);
  });
  document.addEventListener('apex:authorization-changed',()=>{
    if(current&&live(current))void refresh(current);
  });
  window.ApexInvoiceDocuments=Object.freeze({mount,clear,confirmed,saving});
})();

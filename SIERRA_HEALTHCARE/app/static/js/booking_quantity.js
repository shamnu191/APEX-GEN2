/* Healthcare only. One delegated handler covers late previews and appended lines. */
(() => {
  'use strict';
  if (document.documentElement.dataset.bookingQuantityMounted) return;
  document.documentElement.dataset.bookingQuantityMounted='1';
  const make=(tag,text,cls,id)=>{
    const node=document.createElement(tag);
    if(text!=null) node.textContent=text;
    if(cls) node.className=cls;
    if(id) node.id=id;
    return node;
  };
  const whole=v=>/^[0-9]{1,19}$/.test(v)?BigInt(v):null;
  const number=v=>BigInt(v).toLocaleString('en');
  const signed=v=>(v>0n?'+':'')+number(v);
  const requestKey=()=>[...crypto.getRandomValues(new Uint8Array(16))].map(n=>n.toString(16).padStart(2,'0')).join('');
  async function api(url,payload){
    const headers={'Accept':'application/json','X-Requested-With':'XMLHttpRequest'};
    if(payload){
      headers['X-CSRFToken']=document.querySelector('meta[name="csrf-token"]')?.content||'';
      headers['Content-Type']='application/json';
    }
    const response=await fetch(url,{method:payload?'POST':'GET',headers,body:payload?JSON.stringify(payload):undefined,
      credentials:'same-origin',cache:'no-store',erpSkipLoading:true});
    const data=await response.json().catch(()=>null);
    if(!response.ok||!data?.ok)throw Error(data?.error||data?.message||'Unable to confirm the booking. Reload and review the current values.');
    return data.result;
  }
  const label=(name,id,input)=>{
    const element=make('label',name); element.htmlFor=id; input.id=id;
    element.append(input);return element;
  };
  function field(id){
    const el=make('input',null,'',id);
    el.type='text';el.inputMode='numeric';el.autocomplete='off';el.maxLength=19;
    return el;
  }
  function button(text,style,id){
    const b=make('button',text,'btn btn-small btn-'+style,id);b.type='button';return b;
  }
  async function open(trigger){
    if(document.getElementById('bookingQuantityDialog'))return;
    const asn=trigger.closest('[data-asn-editor]');
    const schedule=trigger.closest('[data-schedule-record]')?.dataset.scheduleRecord;
    const modal=make('dialog',null,'bq-dialog','bookingQuantityDialog');
    modal.setAttribute('aria-labelledby','bqTitle');
    const title=make('h2','Edit Booked Qty','','bqTitle');
    const body=make('div',null,'bq-body');
    const alert=make('p','Loading current quantities…','bq-msg','bqMessage');
    alert.setAttribute('role','status');
    const footer=make('footer');
    const cancel=button('Cancel','ghost','bqCancel');
    const confirm=button('Confirm change','primary','bqConfirm');
    confirm.disabled=true;
    cancel.onclick=()=>modal.close();
    footer.append(cancel,confirm);
    modal.append(title,body,alert,footer);
    document.body.append(modal);
    modal.onclose=()=>{modal.remove();if(trigger.isConnected)trigger.focus({preventScroll:true});};
    modal.showModal();
    if(asn?.querySelector('#asnUnsaved:not([hidden])')){
      alert.textContent='Save or discard any pending ASN edits before changing Booked Qty.';return;
    }
    const url=trigger.dataset.bookingQuantity;
    let data;
    try{data=await api(url);}catch(e){alert.textContent=e.message;return;}
    if(!modal.open||!trigger.isConnected){modal.close();return;}
    const old=BigInt(data.qty),issued=BigInt(data.issued),base=BigInt(data.allocated);
    const isASN=Boolean(data.asn);
    modal.classList.toggle('bq-asn',isASN);
    const identity=[data.asn,data.booking_ref,data.request_ref,'PO '+data.po+' / '+data.line].filter(Boolean).join('  ·  ');
    body.append(make('p',identity,'bq-meta'),make('strong',data.item+' · '+data.code+' · '+data.unit));
    const fields=make('div',null,'bq-fields');
    const current=make('output',number(old)), qty=field('bqQuantity'),diff=make('output','0'),allocated=make('output',number(base));
    qty.value=data.qty;
    if(isASN){
      fields.append(label('PO Remaining Qty','bqPORemaining',make('output',number(data.po_remaining))),
        label('Current Booked Qty','bqCurrent',current),label('New Booked Qty','bqQuantity',qty));
      qty.setAttribute('aria-describedby','bqLimits bqBalance');
    }else{
      fields.append(label('Booked Qty','bqCurrent',current),label('New Booked Qty','bqQuantity',qty),
        label('Difference','bqDifference',diff),label('Allocated','bqCurrentAllocated',allocated));
    }
    const limits=[isASN?'Maximum revised qty '+number(data.maximum):'Allowed '+number(data.minimum)+' – '+number(data.maximum),'Issued '+number(issued),
      'Invoiced '+number(data.invoiced),data.request_limit?'Request limit '+number(data.request_limit):''];
    if(isASN&&BigInt(data.minimum)>1n)limits.push('Minimum '+number(data.minimum));
    body.append(fields,make('p',limits.filter(Boolean).join('  ·  '),'bq-meta','bqLimits'));
    const inputs=[];
    let changeLabel;
    if(!isASN&&data.stock.length){
      const scroller=make('div',null,'bq-scroll','bqPositions');
      const grid=make('table',null,'','bqPositionTable');
      const head=grid.createTHead().insertRow();
      for(const caption of ['Batch','MFG','EXP','Warehouse / Location','Available','Reserved','Change','Result']){
        const cell=make('th',caption);cell.scope='col';head.append(cell);
        if(caption==='Change')changeLabel=cell;
      }
      const tbody=grid.createTBody();
      for(const row of data.stock){
        const tr=tbody.insertRow();
        tr.id='bqPosition-'+row.allocation_id;
        const input=field('bqChange-'+row.allocation_id);input.placeholder='0';
        input.setAttribute('aria-label','Change '+row.batch+' · '+row.location+' · '+row.inventory_id);
        for(const v of [[row.batch,row.item_code,row.uom].filter(Boolean).join(' · '),row.mfg,row.exp,row.location,number(row.available),number(row.reserved)])
          tr.append(make('td',v||'—'));
        tr.insertCell().append(input);
        const after=tr.insertCell();
        inputs.push({tr,input,row,after});
      }
      scroller.append(grid);body.append(scroller);
    }
    const balance=make(isASN?'p':'output',null,'bq-balance','bqBalance');
    const reason=make('input');reason.maxLength=2000;reason.placeholder='Required';reason.autocomplete='off';
    body.append(balance,label('Edit reason','bqReason',reason));
    let saving=false;
    function update(){
      if(saving)return;
      const value=whole(qty.value), delta=(value??old)-old;
      diff.textContent=signed(delta);
      let total=isASN?0n:base,invalid=false;
      const rows=[];
      if(changeLabel)changeLabel.textContent=delta<0n?'Release':delta>0n?'Add':'Change';
      for(const {tr,input,row,after} of inputs){
        const previous=BigInt(row.reserved);
        tr.hidden=delta<=0n&&previous===0n&&!input.value;
        const change=whole(input.value||'0');
        const result=previous+(delta<0n?-1n:1n)*(change??0n);
        const bad=change===null||result<0n||result>BigInt(row.capacity);
        input.setAttribute('aria-invalid',String(bad));
        tr.classList.toggle('bq-edited',change>0n);
        tr.classList.toggle('bq-invalid',bad);
        after.textContent=number(result);
        invalid=invalid||bad;
        total+=result-previous;
        if(change>0n)rows.push({...row,quantity:String(change)});
      }
      const remaining=(value??old)-issued-total;
      if(isASN){
        const projected=value!==null&&value>=BigInt(data.minimum)&&value<=BigInt(data.maximum)&&delta!==0n;
        balance.textContent=base>0n?'Changing the quantity releases the entire reservation of '+number(base)+' '+data.unit+'. Allocate again after the change.':'';
        if(projected)balance.textContent+=(base>0n?' ':'')+'Remaining to allocate after change · '+number(remaining);
        balance.hidden=!balance.textContent;
      }else balance.textContent='After change · Allocated '+number(total)+'  ·  Unallocated '+number(remaining);
      const warn=value===null||value<BigInt(data.minimum)||value>BigInt(data.maximum)?'Enter a whole quantity within the allowed limits.':
        !delta?'Enter a different Booked Qty.':invalid?'Review the highlighted stock changes.':
        remaining<0n?'Release the excess units from the reserved locations.':
        !isASN&&data.full&&remaining>0n?'Select the additional stock to keep full coverage.':
        !reason.value.trim()?'Enter an edit reason.':'';
      const review=data.direct&&String(value)!==data.request_limit;
      confirm.textContent=review?(data.requester?'Approve and save':'Send for approval'):isASN?'Confirm':'Confirm change';
      alert.textContent=warn||(review?(data.requester?'Confirm this revised supply as the requester.':'Booking and stock will stay unchanged until the original requester approves.'):'The on-hand quantity will stay unchanged.');
      confirm.disabled=!!warn;
      return {snapshot:data.snapshot,quantity:String(value),changes:rows,reason:reason.value.trim(),confirm_revision:review&&data.requester};
    }
    body.oninput=update;
    update();qty.focus();qty.select();
    modal.oncancel=e=>{if(saving)e.preventDefault();};
    let last,key;
    confirm.onclick=async()=>{
      if(saving||confirm.disabled)return;
      const payload=update();
      if(confirm.disabled)return;
      const code=JSON.stringify(payload);
      if(code!==last){last=code;key=requestKey();}
      saving=true;cancel.disabled=confirm.disabled=true;
      body.inert=true;alert.textContent='Saving…';
      let saved;
      try{
        saved=await api(url,{...payload,request_key:key});
        alert.textContent=saved.message;
        if(!saved.pending&&trigger.isConnected){
          if(asn)await window.ApexASNRefresh(asn,{quantityEdit:true});
          else if(schedule&&!(await window.ApexSchedule0271?.refreshRecord(schedule)))location.reload();
        }
        if(!saved.pending)modal.close();
      }catch(e){
        alert.textContent=saved?'Saved. Reload this record to see the new values.':e.message;
        if(!saved){body.inert=false;confirm.disabled=false;}
      }finally{
        saving=false;cancel.disabled=false;
        if(saved){cancel.textContent='Close';confirm.hidden=true;cancel.focus();}
      }
    };
  }
  document.addEventListener('click',async event=>{
    const edit=event.target.closest('[data-booking-quantity]');
    if(edit){event.preventDefault();return open(edit);}
    const decision=event.target.closest('[data-booking-decision]');
    if(!decision)return;
    const review=decision.closest('[data-booking-review]');
    if(!review||review.ariaBusy==='true')return;
    const msg=review.querySelector('[role="alert"]');
    review.ariaBusy='true';
    try{
      await api(review.dataset.bookingReview,{decision:decision.dataset.bookingDecision});
      location.reload();
    }catch(e){
      msg.textContent=e.message;msg.hidden=false;review.ariaBusy='false';
    }
  });
})();

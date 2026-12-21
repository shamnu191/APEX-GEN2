(() => {
  'use strict';
  if (window.ApexProductionForms) return;
  const byId=id=>document.getElementById(id);
  byId('direct-line')?.addEventListener('change',event=>{
    const review=byId('direct-review');
    if(review)review.disabled=event.target.value !== event.target.querySelector('option[selected]')?.value;
    byId('direct-search')?.focus();
  });
  const tr=(en,ar)=>byId('ff')?.dir==='rtl'?ar:en;
  let serial=0;
  async function fragment(url) {
    const res=await fetch(url,{headers:{Accept:'application/json,text/html;q=0.9'},cache:'no-store',erpSkipLoading:true});
    if(!res.ok||res.redirected){
      const error=await res.json().catch(()=>null);
      throw Error(error?.message||tr('Review access or current material availability.','تحقق من الصلاحيات وتوافر المواد.'));
    }
    const page=new DOMParser().parseFromString(await res.text(),'text/html');
    const node=page.getElementById('production-booking');
    if(!node||page.getElementById('ff')?.dataset.owner!==byId('ff').dataset.owner)throw Error(tr('Review your session before booking.','تحقق من جلستك قبل الحجز.'));
    return node;
  }
  function pin(url){
    const target=new URL(url,location.href),current=new URL(location.href);
    target.search=current.search;
    history.replaceState(history.state,'',target);
  }
  async function saved(form,data){
    const modal=form.closest('#production-booking-dialog');
    if(form.id==='booking-confirm'){
      if(!modal){location.assign(data.url);return}
      modal.close();
      modal.remove();
      await window.ApexLifeFlow?.refreshSaved();
      byId('production-booked-message')?.remove();
      const message=document.createElement('div'),link=document.createElement('a');
      message.id='production-booked-message';message.setAttribute('role','status');message.className='ff-toolbar ff-card';
      message.textContent=tr('Materials booked','تم حجز المواد')+' · PRD-'+data.id;
      link.id='production-booked-open';link.className='ff-secondary';link.href=data.url;
      link.textContent=data.production_access?tr('Open Production','فتح الإنتاج'):tr('Sales Orders','أوامر البيع');
      message.append(link);byId('ff-content').prepend(message);
      return;
    }
    if(form.closest('#production-order-queue')){
      pin(data.url);
      if(await window.ApexLifeFlow?.refreshSaved())return;
      throw Error(tr('Saved. Refresh to see the latest status.','تم الحفظ. حدِّث الصفحة لعرض الحالة.'));
    }
  }
  async function submit(form,body,json=false){
    if(form.dataset.saving)return;
    const buttons=[...form.querySelectorAll('button:not(:disabled)')],msg=form.querySelector('[role=status]');
    form.dataset.saving='1';buttons.forEach(b=>b.disabled=true);msg.textContent='';
    const modal=form.closest('dialog');
    if(modal)modal.oncancel=event=>event.preventDefault();
    const close=modal?.querySelector('#production-booking-close');
    if(close)close.disabled=true;
    try {
      const res=await fetch(form.getAttribute('action')||location.href,{method:'POST',
        headers:{Accept:'application/json','X-CSRFToken':form.querySelector('[name=csrf_token]').value,...(json?{'Content-Type':'application/json'}:{})},
        body:json?JSON.stringify(body):body,erpSkipLoading:true});
      const data=await res.json();
      if(!res.ok||!data.ok)throw Error(data.message||data.error||tr('Unable to save.','تعذر الحفظ.'));
      await saved(form,data);
    }catch(e){
      msg.textContent=e.message;
    }finally{
      if(modal)modal.oncancel=null;
      if(close)close.disabled=false;
      delete form.dataset.saving;buttons.forEach(b=>b.disabled=false);
    }
  }
  // Nine-place stock precision matches the authoritative SQL NUMERIC scale.
  function units(value) {
    if(value==='')return 0n;
    if(!/^(?:\d{1,20}(?:\.\d{0,9})?|\.\d{1,9})$/.test(value))return null;
    const [whole,fraction='']=value.split('.');
    return BigInt((whole||'0')+fraction.padEnd(9,'0'));
  }
  const display=n=>String(n/1000000000n)+('.'+String(n%1000000000n).padStart(9,'0')).replace(/0+$/,'').replace(/\.$/,'');
  function booking(container) {
    if(!container||container.dataset.bound)return;
    container.dataset.bound='1';
    const quantity=container.querySelector('#booking-quantity'),qty=container.querySelector('#booking-qty');
    const method=container.querySelector('#booking-method'),confirm=container.querySelector('#booking-confirm');
    const go=container.querySelector('#booking-submit'),msg=container.querySelector('#booking-result');
    const allowed=!go.disabled,materials=[...container.querySelectorAll('tr[data-material-id]')];
    function expand(button,show){
      button.setAttribute('aria-expanded',String(show));
      button.querySelector('span').textContent=show?'▾':'▸';
      byId(button.getAttribute('aria-controls')).hidden=!show;
    }
    for(const button of container.querySelectorAll('[data-lots-toggle]')){
      button.onclick=()=>expand(button,button.getAttribute('aria-expanded')!=='true');
    }
    function update(reset=false){
      const auto=method.value==='FEFO';
      let complete=true;
      for(const row of materials){
        const sub=row.nextElementSibling;
        const total=row.querySelector('[data-booked]');
        let booked=0n;
        for(const input of sub.querySelectorAll('input[data-automatic]')){
          if(reset&&auto)input.value=input.dataset.automatic;
          input.readOnly=auto;
          input.closest('tr').hidden=auto&&input.dataset.automatic==='0';
          const n=units(input.value);
          const valid=n!==null&&n<=units(input.dataset.free);
          input.setCustomValidity(valid?'':tr('Enter an available lot quantity.','أدخل كمية متاحة من الدفعة.'));
          if(!valid)complete=false;
          else booked+=n;
        }
        total.textContent=auto?total.dataset.autoTotal:display(booked);
        if(!auto&&booked!==units(row.dataset.required))complete=false;
        if(reset&&!auto)expand(row.querySelector('[data-lots-toggle]'),true);
      }
      const changed=qty.value!==container.querySelector('#booking-confirm-qty').value;
      msg.textContent=changed?tr('Recalculate the new quantity.','أعد حساب الكمية الجديدة.'):
        !complete?tr('Match the required quantity for each material.','طابق الكمية المطلوبة لكل مادة.'):'';
      go.disabled=changed||!allowed||!complete||!!confirm.dataset.saving;
    }
    method.onchange=()=>update(true);
    qty.oninput=()=>update();
    confirm.oninput=()=>update();
    quantity.onsubmit=async event=>{
      event.preventDefault();event.stopImmediatePropagation();
      const recalc=quantity.querySelector('button');
      if(recalc.disabled||confirm.dataset.saving)return;
      recalc.disabled=true;go.disabled=true;
      try{
        const url=new URL(confirm.action,location.href);
        const amount=qty.value;
        url.searchParams.set('qty',amount);
        const next=await fragment(url);
        if(!container.isConnected||amount!==qty.value)return;
        next.querySelector('#booking-method').value=method.value;
        const parent=container.parentElement;
        const close=container.querySelector('#production-booking-close');
        if(close){next.querySelector('#booking-back').replaceWith(close);next.style.marginBottom='0'}
        container.replaceWith(next);
        boot(parent);
      }catch(error){msg.textContent=error.message}
      finally{recalc.disabled=false}
    };
    update(true);
  }
  function boot(area){
    area.querySelectorAll('[data-production-form]').forEach(form=>{
      if(form.dataset.bound)return;
      form.dataset.bound='1';
      form.addEventListener('submit',event=>{
        event.preventDefault();event.stopImmediatePropagation();
        const data=new FormData(form);
        if(form.id==='booking-confirm'){
          for(const [key,value] of [...data.entries()]){
            if(key.startsWith('lot_')&&(data.get('booking_method')==='FEFO'||units(value)===0n))data.delete(key);
          }
        }
        submit(form,data);
      });
    });
    booking(area.querySelector('#production-booking'));
    const rows=area.querySelector('#production-output-rows'),template=area.querySelector('#production-output-template');
    const finish=area.querySelector('[data-production-complete]');
    if(!finish||finish.dataset.bound)return;
    finish.dataset.bound='1';
    function addBatch(){
      const row=template.content.firstElementChild.cloneNode(true);
      const id=++serial;
      row.id='production-output-input-'+id;
      row.querySelectorAll('input').forEach(el=>{
        el.id='production-output-'+id+'-'+el.dataset.field;
        el.setAttribute('aria-label',area.querySelectorAll('#production-output-table th')[el.closest('td').cellIndex]?.textContent||el.dataset.field);
      });
      const rm=row.querySelector('button');
      rm.id='production-output-remove-'+id;
      rm.addEventListener('click',()=>{if(rows.children.length>1)row.remove()});
      rows.append(row);
    }
    addBatch();
    area.querySelector('#production-output-add').onclick=addBatch;
    const dialog=area.querySelector('#production-complete-dialog');
    area.querySelector('#production-complete-open').onclick=()=>dialog.showModal();
    area.querySelector('#production-complete-close').onclick=()=>dialog.close();
    finish.addEventListener('submit',event=>{
      event.preventDefault();event.stopImmediatePropagation();
      const values=row=>Object.fromEntries([...row.querySelectorAll('[data-field]')].map(el=>[el.dataset.field,el.value]));
      submit(finish,{action:'complete',revision:finish.dataset.revision,request_key:finish.dataset.key,remarks:finish.querySelector('[name=remarks]').value,
        batches:[...rows.children].map(values),consumption:[...finish.querySelectorAll('[data-usage-id]')].map(row=>({id:row.dataset.usageId,...values(row)}))},true);
    });
  }
  window.ApexProductionForms=boot;
  boot(document);document.addEventListener('ff:updated',()=>boot(document));
  document.addEventListener('click',async event=>{
    if(event.ctrlKey||event.metaKey||event.shiftKey||event.defaultPrevented)return;
    const card=event.target.closest('[data-production-card]');
    if(card&&window.ApexLifeFlow){
      event.preventDefault();
      if(byId('production-preview')?.querySelector('[data-saving]'))return;
      const prior=location.href;
      history.replaceState(history.state,'',card.href);
      if(!await window.ApexLifeFlow.refreshSaved()&&location.href===card.href){
        history.replaceState(history.state,'',prior);
        const note=byId('production-load-error')||document.createElement('p');
        note.id='production-load-error';note.className='ff-error';note.setAttribute('role','alert');
        note.textContent=tr('Unable to open this order. Review access and try again.','تعذر فتح الأمر. تحقق من صلاحياتك وأعد المحاولة.');
        byId('production-preview')?.prepend(note);
      }
      return;
    }
    const link=event.target.closest('[data-production-booking]');
    if(!link)return;
    event.preventDefault();
    if(link.dataset.loading||byId('production-booking-dialog')?.open)return;
    link.dataset.loading='1';
    const indicator=window.ApexModuleLoading?.begin({host:byId('ff-content'),key:'production-booking'});
    try{
      byId('booking-error-'+link.id)?.remove();
      const content=await fragment(link.href);
      if(!link.isConnected||byId('production-booking-dialog')?.open)return;
      let dialog=byId('production-booking-dialog');
      if(!dialog){
        dialog=document.createElement('dialog');dialog.id='production-booking-dialog';
        dialog.className='ff-production-dialog';
        dialog.style.cssText='width:min(940px,96vw);max-height:90vh;overflow:auto;border:1px solid var(--apex-border);border-radius:12px;background:var(--apex-surface);color:var(--apex-text);padding:0';
        byId('ff').append(dialog);
      }
      const close=document.createElement('button');
      close.type='button';close.id='production-booking-close';close.className='ff-secondary';
      close.textContent=tr('Close','إغلاق');
      close.onclick=()=>dialog.close();
      content.style.marginBottom='0';
      content.querySelector('#booking-back').replaceWith(close);
      dialog.replaceChildren(content);
      boot(dialog);
      dialog.showModal();
    }catch(error){
      const note=byId('booking-error-'+link.id)||document.createElement('div');
      note.id='booking-error-'+link.id;note.className='ff-error';note.setAttribute('role','alert');
      note.textContent=error.message;link.after(note);
    }
    finally{indicator?.done();delete link.dataset.loading}
  });
})();

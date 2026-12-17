(() => {
  'use strict';
  const id=k=>document.getElementById(k), root=id('ff');
  if(!root||root.dataset.ordersReady)return;
  root.dataset.ordersReady='1';
  const tr=(en,ar)=>root.dir==='rtl'?ar:en;
  const popup=id('ff-review-popup'), list=id('ff-po-list');
  const loadError=tr('Refresh to review the latest order.','حدّث الصفحة لمراجعة أحدث بيانات الطلب.');
  function warn(value){
    id('ff-live-message').textContent=value;
    id('ff-live-reload').href=location.href;
    id('ff-live-notice').hidden=false;
  }
  function state(){return new URL(location.href)}
  let ticket=0;
  async function navigate(url,commit=false){
    const n=++ticket;
    if(commit)search.dataset.committing='1';
    else delete search.dataset.committing;
    try{
      const done=await window.ApexLifeFlow.navigate(url);
      if(n!==ticket)return;
      if(!done)warn(loadError);
    }catch{if(n===ticket)warn(loadError)}
    finally{if(n===ticket)delete search.dataset.committing}
  }
  function offer(form){
    if(!form||form.dataset.ordersBound)return;
    form.dataset.ordersBound='1';
    const rows=form.querySelector('#ff-schedules'),orig=BigInt(form.dataset.ordered);
    const msg=form.querySelector('#ff-response-message');
    let seq=0;
    const total=()=>[...rows.querySelectorAll('[name=qty]')].reduce((n,i)=>n+(/^\d+$/.test(i.value)?BigInt(i.value):0n),0n);
    function update(){form.querySelector('#ff-total').textContent=tr('Offered','العرض')+' '+total()+' · '+tr('Difference','الفرق')+' '+(total()-orig)}
    form.querySelector('#ff-new-date').onclick=()=>{
      const row=rows.firstElementChild.cloneNode(true);
      row.id='ff-new-schedule-'+(++seq);
      row.querySelectorAll('[id]').forEach(el=>el.id=row.id+'-'+(el.name||el.tagName));
      row.querySelectorAll('input').forEach(i=>i.value='');
      rows.append(row);update();row.querySelector('input')?.focus();
    };
    rows.addEventListener('click',e=>{
      if(e.target.closest('[data-remove]')&&rows.children.length>1){e.target.closest('.ff-field-row').remove();update()}
    });
    rows.oninput=update;update();
    form.addEventListener('submit',async e=>{
      e.preventDefault();
      if(form.dataset.saving)return;
      const action=e.submitter?.value||'CONFIRM',reason=form.elements.reason.value.trim();
      const schedules=action!=='CONFIRM'?[]:[...rows.children].map(r=>({qty:r.querySelector('[name=qty]').value,date:r.querySelector('[name=date]').value}));
      msg.hidden=false;
      if((action!=='CONFIRM'||form.dataset.revision==='1')&&!reason){
        msg.textContent=tr('Enter a reason for this rejection, cancellation or revision.','أدخل سبب الرفض أو الإلغاء أو التعديل.');form.elements.reason.focus();return;
      }
      if(action==='CONFIRM'&&schedules.some(s=>s.qty!==''&&BigInt(s.qty)>0n&&!s.date)){
        msg.textContent=tr('Choose a delivery date for each positive quantity.','اختر تاريخ تسليم لكل كمية موجبة.');return;
      }
      form.dataset.saving='1';
      const buttons=[...form.querySelectorAll('button:not(:disabled)')];
      buttons.forEach(b=>b.disabled=true);
      msg.textContent=tr('Saving…','جارٍ الحفظ…');
      try{
        const response=await fetch(form.dataset.target||location.pathname,{method:'POST',credentials:'same-origin',cache:'no-store',erpSkipLoading:true,
          headers:{'Content-Type':'application/json','Accept':'application/json','X-CSRFToken':form.elements.csrf_token.value},
          body:JSON.stringify({action,reason,schedules,version:form.elements.version.value})});
        const data=await response.json();
        if(!response.ok||!data.ok)throw Error(data.error||data.message||loadError);
        if(popup?.open)popup.close();
        if(!await window.ApexLifeFlow.refreshSaved())warn(loadError);
        else if(list){
          const note=document.createElement('div');note.id='ff-response-result';note.className='ff-inline';note.setAttribute('role','status');
          note.textContent=data.status==='CONFIRMED'?tr('Approved and linked to Sales Orders','اعتمد الطلب وربط بأوامر البيع'):tr('Sent for Healthcare review','أرسل لمراجعة الرعاية الصحية');
          if(data.status==='CONFIRMED'){
            const a=document.createElement('a');const url=new URL(root.querySelector('[data-sales-url]').dataset.salesUrl,location.origin);
            url.searchParams.set('work_id',data.work_id);a.href=url;a.textContent=tr('Open order','فتح الطلب');note.append(a);
          }
          id(note.id)?.remove();id('ff-po-tools').after(note);
        }
      }catch(err){msg.textContent=err.message||loadError}
      finally{delete form.dataset.saving;buttons.forEach(b=>b.disabled=false)}
    });
  }
  offer(id('ff-respond'));
  document.addEventListener('ff:updated',()=>offer(id('ff-respond')));
  if(!list)return;
  function fit(){
    const h=window.innerHeight-id('ff-po-split').getBoundingClientRect().top-28;
    root.style.setProperty('--ff-po-height',Math.max(390,h)+'px');
  }
  fit();window.addEventListener('resize',fit);
  new ResizeObserver(fit).observe(id('ff-controls'));
  const search=id('ff-search');
  search.addEventListener('input',()=>{delete search.dataset.committing});
  search.addEventListener('submit',event=>{
    event.preventDefault();const url=state();
    for(const key of ['selected','work_id','po_id','page','item_page','item_id','child_id','risk'])url.searchParams.delete(key);
    for(const [key,value] of new FormData(search))value?url.searchParams.set(key,value):url.searchParams.delete(key);
    navigate(url,true);
  });
  root.addEventListener('submit',async event=>{
    const form=event.target;
    if(form.dataset.ffSize){
      event.preventDefault();const url=state();
      const key=form.dataset.ffSize;
      url.searchParams.set(key,form.querySelector('input').value);
      url.searchParams.delete(key==='size'?'page':'item_page');
      if(key==='item_size')url.searchParams.set('selected',id('ff-watch').dataset.selected);
      await navigate(url);
    }else if(form.id==='ff-save-cards'){
      event.preventDefault();
      const res=await fetch(form.action,{method:'POST',body:new FormData(form),erpSkipLoading:true,headers:{'X-Flow-Preferences':'1',Accept:'application/json'}});
      if(!res.ok||res.redirected)return warn(loadError);
      id('ff-cards-toggle').click();await window.ApexLifeFlow.refreshSaved();
    }
  });
  root.addEventListener('change',event=>{
    if(event.target.id!=='ff-po-sort')return;
    const url=state();url.searchParams.set('sort',event.target.value);
    for(const key of ['selected','item_page','page'])url.searchParams.delete(key);
    navigate(url);
  });
  popup.addEventListener('close',()=>{id('ff-popup-body').replaceChildren()});
  popup.addEventListener('cancel',e=>{if(popup.querySelector('[data-saving]'))e.preventDefault()});
  const actions=id('ff-sales-actions');
  if(actions){
    document.addEventListener('click',e=>{if(!actions.contains(e.target))actions.open=false});
    actions.addEventListener('keydown',e=>{if(e.key==='Escape')actions.open=false});
  }
  let pending;
  root.addEventListener('click',async event=>{
    const el=event.target.closest('[data-ff-window],[data-ff-expand],[data-ff-review],[data-ff-dialog],[data-ff-close]');
    if(!el||event.ctrlKey||event.metaKey||event.shiftKey||event.altKey)return;
    event.preventDefault();
    if(el.hasAttribute('data-ff-window')){await navigate(el.href,el.id==='ff-filter-clear');return}
    if(el.dataset.ffDialog){if(el.closest('details'))el.closest('details').open=false;id(el.dataset.ffDialog).showModal();return}
    if(el.hasAttribute('data-ff-close')){
      const dialog=el.closest('dialog');if(!dialog.querySelector('[data-saving]'))dialog.close();return;
    }
    if(el.dataset.ffExpand){
      const row=id(el.dataset.ffExpand);
      row.hidden=!row.hidden;
      root.querySelectorAll('[data-ff-expand="'+CSS.escape(row.id)+'"]').forEach(b=>b.setAttribute('aria-expanded',String(!row.hidden)));
      return;
    }
    if(el.hasAttribute('data-ff-review')){
      pending?.abort();const req=pending=new AbortController();
      const indicator=window.ApexModuleLoading?.begin({key:'life-review',host:id('ff-po-preview')||root});
      const timeout=setTimeout(()=>req.abort(),45000);
      try{
        const response=await fetch(el.href,{signal:req.signal,credentials:'same-origin',cache:'no-store',erpSkipLoading:true,
          headers:{'X-Requested-With':'XMLHttpRequest','X-Flow-Review':'1',Accept:'text/html'}});
        if(response.redirected||!response.ok)throw Error(loadError);
        const doc=new DOMParser().parseFromString(await response.text(),'text/html');
        if(req.signal.aborted||!el.isConnected)return;
        const content=doc.getElementById('ff-watch');
        if(!content||doc.getElementById('ff')?.dataset.owner!==root.dataset.owner)throw Error(loadError);
        content.querySelectorAll('script,#ff-back-request,#ff-view-sales-'+el.id.split('-').pop()).forEach(n=>n.remove());
        const h=content.querySelector('h1');id('ff-popup-item').textContent=h.textContent;h.remove();
        content.querySelectorAll('form').forEach(f=>{if(!f.hasAttribute('action'))f.action=el.href});
        const form=content.querySelector('#ff-respond');if(form)form.dataset.target=el.href;
        if(el.id.startsWith('ff-sales-review'))content.querySelector('#ff-response-history').open=true;
        content.querySelectorAll('[id]').forEach(node=>{if(id(node.id))node.id='ff-modal-'+node.id});
        id('ff-popup-body').replaceChildren(...content.childNodes);
        offer(id('ff-respond'));popup.showModal();
      }catch(err){if(err.name!=='AbortError'||pending===req)warn(loadError)}
      finally{clearTimeout(timeout);indicator?.done();}
    }
  });
})();

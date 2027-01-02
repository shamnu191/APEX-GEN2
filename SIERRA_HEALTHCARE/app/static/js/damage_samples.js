(() => {
  'use strict';
  const panel = document.getElementById('inventory-damage-samples');
  if (!panel || panel.dataset.bound) return;
  panel.dataset.bound = 'true';

  if (['detail', 'register'].includes(panel.dataset.view)) {
    let pending;
    window.addEventListener('apex:tab-activity', e => {
      if (!e.detail.active) pending?.abort();
    });
    window.addEventListener('apex:damage-samples', async event => {
      const id = String(event.detail?.id || '');
      if (!/^[1-9][0-9]*$/.test(id) || (panel.dataset.request && panel.dataset.request !== id)
          || window.ApexTabActivity?.active === false) return;
      pending?.abort();
      const controller = pending = new AbortController();
      try {
        const response = await fetch(location.href, {
          cache: 'no-store', credentials: 'same-origin', signal: controller.signal, erpSkipLoading: true
        });
        if (!response.ok || response.redirected) return;
        const next = new DOMParser().parseFromString(await response.text(), 'text/html').getElementById(panel.id);
        if (!next || next.dataset.view !== panel.dataset.view || pending !== controller) return;
        if (panel.dataset.request) {
          if (next.dataset.request === panel.dataset.request) panel.replaceChildren(...next.childNodes);
        } else {
          for (const selector of ['#ds-register', 'nav[aria-label="Results"]']) {
            const old = panel.querySelector(selector);
            const fresh = next.querySelector(selector);
            if (old && fresh) old.replaceWith(fresh);
          }
        }
      } catch (_) { /* Navigation and every posting always recheck the live record. */ }
    });
  }
})();

(() => {
  'use strict';
  const root=document.getElementById('inventory-damage-samples');
  if(!root || root.dataset.view!=='shelf'||root.dataset.shelfBound)return;
  root.dataset.shelfBound='1';
  const by=id=>document.getElementById('ds-'+id), csrf=document.querySelector('meta[name="csrf-token"]').content;
  const pending=root.dataset.pending==='1', editable=root.dataset.edit==='1';
  const list=by('list'),entry=by('entry'),opened=by('open'),dialog=by('popup'),body=by('dialog-body'),confirm=by('confirm');
  const active=new Map();
  let filters,page=1,sequence=0,writing=false,refresh=false,holdScroll=0,review,openedId='';
  function operation(){
    if(crypto.randomUUID)return crypto.randomUUID();
    const bytes=crypto.getRandomValues(new Uint8Array(16));
    bytes[6]=(bytes[6]&15)|64;bytes[8]=(bytes[8]&63)|128;
    return Array.from(bytes,(n,i)=>([4,6,8,10].includes(i)?'-':'')+n.toString(16).padStart(2,'0')).join('');
  }
  function el(tag,cls,...kids){
    const node=document.createElement(tag);if(cls)node.className=cls;
    for(const child of kids)if(child!=null)node.append(child);
    return node;
  }
  function button(key,title,action,cls='btn-secondary'){
    const b=el('button','btn '+cls,title);
    b.id='ds-'+key;b.type='button';b.onclick=action;return b;
  }
  function input(id,placeholder='',max=150){
    const field=el('input');field.id='ds-'+id;field.type='text';field.maxLength=max;
    field.autocomplete='off';field.placeholder=placeholder;return field;
  }
  function amount(id,label){
    const field=input(id,'0',19);field.inputMode='numeric';field.className='sh-count';
    field.setAttribute('aria-label',label);return field;
  }
  const qty=v=>/^[0-9]{1,19}$/.test(v)?BigInt(v):0n;
  const format=n=>BigInt(n).toLocaleString('en');
  const units=(n,u)=>el('span','sh-number',format(n)+' '+u);
  const note=(...kids)=>el('div','sh-note',...kids);
  const desc=(name,sub)=>el('div','',el('strong','',name),el('small','',sub));
  const prop=(title,field,wide=false)=>el('label',wide?'sh-wide':'',title,field);
  function flag(r){
    const tag=el('span','sh-pill',r.status_label);tag.dataset.pending=r.status==='PENDING_CLEARANCE'||r.status==='PENDING'?'yes':'no';return tag;
  }
  function table(key,cols,rows,full=[]){
    const t=el('table','sh-table'),tb=el('tbody');
    t.id='ds-'+key;
    const head=el('tr');
    cols.forEach((c,i)=>{const h=el('th','',c);h.id=t.id+'-col-'+i;h.scope='col';head.append(h)});
    t.append(el('thead','',head),tb);
    for(const [id,...cells] of rows){
      const row=el('tr');row.id=t.id+'-'+id;
      cells.forEach((v,i)=>{
        const td=el('td',full.includes(i)?'sh-full':'',v);td.dataset.field=cols[i];row.append(td);
      });
      tb.append(row);
    }
    return el('div','sh-wrap',t);
  }
  function tell(text='',error=false,host=dialog.open?by('error'):by('message')){
    host.textContent=text;host.hidden=!text;host.classList.toggle('sh-error',error);
  }
  function failure(error){
    if(error.name==='AbortError')return;
    tell(error.message,true);
    const box=by('issue-'+error.position);
    if(box){box.textContent=error.message;box.scrollIntoView({block:'nearest'})}
  }
  async function api(key,data={},post=false,channel=key){
    const url=new URL(root.dataset.base+key,location.origin);
    const opts={cache:'no-store',credentials:'same-origin',erpSkipLoading:true,
      headers:{Accept:'application/json','X-Requested-With':'XMLHttpRequest'}};
    if(post){
      opts.method='POST';opts.headers['Content-Type']='application/json';opts.headers['X-CSRFToken']=csrf;
      opts.body=JSON.stringify(data);
    }else{
      active.get(channel)?.abort();
      const controller=new AbortController();active.set(channel,controller);opts.signal=controller.signal;
      url.search=new URLSearchParams(data);
    }
    try {
      const res=await fetch(url,opts);
      const info=await res.json().catch(()=>null);
      if(opts.signal?.aborted)throw new DOMException('Changed','AbortError');
      if(!res.ok||!info?.ok){
        const e=new Error(info?.message||info?.error||(res.status===403?'You do not have permission for this action.':'Could not complete this request. Please try again.'));
        e.position=info?.position;throw e;
      }
      return info;
    } finally {
      if(opts.signal && opts.signal===active.get(channel)?.signal)active.delete(channel);
    }
  }
  const main=document.getElementById('apexMainContent')||document.documentElement;
  const origin=new URLSearchParams(location.search);
  let mainScroll=Number(origin.get('dsTop'))||0,tableY=Number(origin.get('dsY'))||0,tableX=Number(origin.get('dsX'))||0;
  holdScroll=Number(origin.get('dsScroll'))||0;
  const tableBox=()=>by('register')?.parentElement;
  function remember(){
    holdScroll=root.scrollTop;mainScroll=main.scrollTop;
    tableY=tableBox()?.scrollTop||0;tableX=tableBox()?.scrollLeft||0;
  }
  function restoreScroll(){
    if(list.hidden)return;
    root.scrollTop=holdScroll;main.scrollTop=mainScroll;
    const t=tableBox();if(t){t.scrollTop=tableY;t.scrollLeft=tableX}
  }
  function switchPage(view){
    for(const c of active.values())c.abort();
    openedId='';sequence++;
    for(const part of [list,opened,entry]){
      if(part!==list)part.replaceChildren();
      part.hidden=part!==view;
    }
    root.querySelector(':scope > header.sh-bar').hidden=view!==list;
    if(by('new'))by('new').hidden=view!==list;
    if(by('back'))by('back').hidden=view!==list;
    if(view===list)requestAnimationFrame(restoreScroll);
    root.scrollTop=view===list?holdScroll:0;
    if(view!==list)main.scrollTop=0;
    tell();
  }
  function pages(info,key,go){
    const prev=button(key+'-previous','Previous',()=>go(info.page-1));prev.disabled=info.page<=1;
    const next=button(key+'-next','Next',()=>go(info.page+1));next.disabled=info.page>=info.pages;
    const nav=el('nav','sh-bar',el('span','sh-muted',format(info.total)+' results  ·  Page '+info.page+' of '+Math.max(1,info.pages)),el('div','sh-row',prev,next));
    nav.id='ds-'+key+'-pages';nav.setAttribute('aria-label','Results');
    return nav;
  }
  async function load(n=1){
    const returning=refresh||!by('results').childElementCount;refresh=false;
    const host=by('results');host.setAttribute('aria-busy','true');
    try{
      const info=await api('list',{...filters,page:n});
      if(!info.rows.length&&n>1)return load(Math.max(1,info.pages));
      page=n;
      const rows=info.rows.map(r=>{
        const id=(r.legacy?'earlier-':'record-')+r.id;
        const action=r.legacy?el('a','btn btn-secondary','Open'):button('view-'+id,'Open',()=>openRecord(r.id));
        if(r.legacy){
          action.href=r.url;action.id='ds-view-'+id;
          const prepare=()=>{
            remember();const url=new URL(r.url,location.href);
            for(const [k,v] of Object.entries({...filters,page,dsTop:mainScroll,dsScroll:holdScroll,dsX:tableX,dsY:tableY}))url.searchParams.set(k,v);
            action.href=url.href;
          };
          action.addEventListener('click',prepare,true);
        }
        return [id,desc(r.reference,r.legacy?'Earlier record':r.requested_by),r.kind==='DAMAGE'?'Damage':'Samples',r.date,
          desc(r.item_name,r.item_code),r.batch,units(r.qty,r.uom),r.legacy?'—':units(r.remaining,r.uom),flag(r),action];
      });
      host.replaceChildren(rows.length?table('register',['Reference','Type','Date','Item','Batch','Original','Remaining','Status',''],rows,[3]):note('No records match these filters.'),pages(info,'list',n=>{tell();load(n)}));
      if(returning)requestAnimationFrame(restoreScroll);
    }catch(e){
      if(e.name==='AbortError')return;
      host.replaceChildren(note(e.message,button('retry-list','Retry',()=>load(n))));
    }finally{if(!active.has('list'))host.removeAttribute('aria-busy')}
  }
  function apply(n){
    filters={q:by('query').value.trim(),kind:by('kind')?.value||'',status:by('status')?.value||'PENDING'};
    if(pending)filters.action_required='damage_samples.approval';
    tell();load(Number.isInteger(n)?n:1);
  }
  by('query').onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();apply()}};
  by('search-go').onclick=apply;
  if(!pending)by('status').onchange=by('kind').onchange=apply;
  by('reset').onclick=()=>{
    by('query').value='';
    if(!pending){by('kind').value='';by('status').value='ACTIVE'}
    apply();
  };
  function back(){
    if(writing)return;
    if(!entry.hidden&&by('type')?.value){
      if(!pop('Leave New Record?', 'Discard changes'))return;
      body.append(note('Unsaved entries will be lost. Cancel to keep editing.'));
      confirm.onclick=()=>{dismiss();returnToList()};
      return;
    }
    returnToList();
  }
  function returnToList(){
    switchPage(list);
    if(refresh||!by('results').childElementCount){if(filters)load(page);else apply()}
  }
  function title(label){
    const exit=button('all','← Back to List',back,'btn-secondary');
    window.ApexListReturn.decorate(exit,'damage');
    return el('div','sh-heading',exit,el('h2','',label));
  }
  function lot(item){
    return note(desc(item.item_name,item.item_code+'  ·  '+item.receipt_ref),
      el('span','sh-lot',el('span','','Batch '+item.batch),el('span','sh-number','MFG '+(item.mfg||'—')),
        el('span','sh-number','EXP '+(item.exp||'—')),el('span','',item.uom)));
  }
  function pop(title,action){
    if(dialog.open)return;
    review={};by('title').textContent=title;
    body.replaceChildren();confirm.textContent=action;confirm.disabled=false;confirm.hidden=!action;confirm.onclick=null;
    by('cancel').disabled=by('close').disabled=false;
    dialog.showModal();body.scrollTop=0;tell();
    return review;
  }
  function dismiss(){if(!writing && !review?.busy)dialog.close()}
  by('close').onclick=by('cancel').onclick=dismiss;
  dialog.oncancel=e=>{if(writing||review?.busy)e.preventDefault()};
  dialog.onclose=()=>{
    if(dialog.open)return;
    active.get('lookup')?.abort();review=null;body.replaceChildren();
  };
  function busy(on){
    writing=on;
    by('close').disabled=by('cancel').disabled=confirm.disabled=on;
    body.inert=on;
  }
  async function post(data){
    if(writing||!dialog.open||confirm.disabled)return;
    busy(true);tell();
    try{
      const result=await api('submit',data,true);
      dialog.close();refresh=true;
      await openRecord(result.id,'Saved · '+result.reference);
    }catch(e){failure(e)}
    finally{busy(false);review?.gate?.()}
  }
  function picker(key,placeholder,extra,pick,inside=false,term=''){
    const q=input('lookup-'+key,placeholder);q.value=term;
    const search=button(key+'-search','Search',()=>find(q.value.trim()),'btn-primary');
    const box=el('div','sh-stack');
    const host=el('section','sh-stack',el('div','sh-row',prop('Search',q,true),search),box);
    host.id='ds-choose-'+key;
    q.onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();find(q.value.trim())}};
    async function find(text,n=1){
      if(!host.isConnected)return;
      box.replaceChildren(note('Loading…'));
      try{
        const info=await api(key,{...extra,q:text,page:n},false,'lookup');
        if(!host.isConnected)return;
        const batch=key==='batches',items=key==='items';
        const cols=batch?['Item','Batch · Receipt','MFG','EXP','Available','']:[items?'Item':'Name',''];
        const rows=info.rows.map((r,i)=>{
          const id=r.id||('direct-'+info.page+'-'+i);
          const action=button('pick-'+key+'-'+id,'Select',()=>pick(r));
          return batch?[id,desc(r.item_name,r.item_code),desc(r.batch,r.receipt_ref),r.mfg||'—',r.exp||'—',units(r.available,r.uom),action]:
            [id,items?desc(r.name,r.code):r.name,action];
        });
        box.replaceChildren(rows.length?table(key,cols,rows,[0]):note('No matching records.'),pages(info,key,p=>find(text,p)));
      }catch(e){if(e.name!=='AbortError')box.replaceChildren(note(e.message,button('lookup-retry','Retry',()=>find(text,n))))}
    }
    if(inside)host.classList.add('sh-scroll');
    queueMicrotask(()=>find(term));return host;
  }
  function create(){
    if(!editable)return;
    remember();switchPage(entry);
    const type=el('select');type.id='ds-type';
    for(const [k,title] of [['','Choose a type'],['DAMAGE','Damage'],['SAMPLES','Samples']]){
      const option=el('option','',title);option.value=k;type.append(option);
    }
    const content=el('section','sh-stack');
    entry.append(title('New Record'),prop('Type',type),content);
    let item,batch;
    function choose(){
      sequence++;active.get('positions')?.abort();active.get('lookup')?.abort();
      tell();item=batch=null;content.replaceChildren();
      if(type.value)content.append(picker('items','Item name or code',{},r=>{item=r;lots()}));
    }
    function context(){
      return el('div','sh-bar',desc(item.name,item.code),button('change-item','Change item',choose));
    }
    function lots(){
      sequence++;active.get('positions')?.abort();tell();batch=null;
      content.replaceChildren(context(),picker('batches','Batch, flavour or receipt',{item:item.id},r=>{batch=r;positions()}));
    }
    async function positions(){
      const fresh=++sequence;
      content.replaceChildren(context(),el('div','sh-bar',lot(batch),button('change-batch','Change batch',lots)),note('Checking stock…'));
      try{
        const {rows}=await api('positions',{item:item.id,receipt:batch.id});
        if(fresh!==sequence)return;
        content.lastChild.remove();
        if(!rows.some(r=>qty(r.available)>0n)){content.append(note('There is no available stock for this receipt.'));return}
        capture(content,type.value,item,batch,rows);
      }catch(e){
        if(fresh===sequence)content.lastChild.replaceWith(note(e.message,button('retry-positions','Retry',positions)));
      }
    }
    type.onchange=choose;type.focus();
  }
  if(by('new'))by('new').onclick=create;
  function displaySplit(rows,uom){
    return table('review-split',['Warehouse','Location','Quantity'],rows.map(r=>[r.position,r.warehouse,r.location,units(r.qty,uom)]));
  }
  function feedback(row){
    const p=el('small','sh-error');p.id='ds-issue-'+row.position;p.setAttribute('aria-live','polite');return p;
  }
  function capture(host,kind,item,batch,rows){
    const damage=kind==='DAMAGE';
    const submit=button('review',damage?'Mark as Damaged':'Add to Samples',reviewNew,'btn-primary');
    const total=el('output','sh-total');total.id='ds-total';
    const remarks=el('textarea');remarks.id='ds-remarks';remarks.maxLength=2000;remarks.rows=2;
    let changes=[],selected=[];
    const positions=rows.map(r=>{
      const select=el('input');select.id='ds-select-'+r.position;select.type='checkbox';
      select.setAttribute('aria-label','Select '+r.location);select.disabled=!qty(r.available);
      const n=amount('change-'+r.position,'Set aside at '+r.location),after=el('output','sh-number'),error=feedback(r);
      n.disabled=true;after.id='ds-after-'+r.position;
      select.onchange=()=>{n.disabled=!select.checked;n.value=select.checked?r.available:'';calculate()};
      n.oninput=calculate;
      return {r,select,n,after,error};
    });
    function calculate(){
      let sum=0n,ok=true;
      changes=[];selected=[];
      for(const {r,select,n,after,error} of positions){
        const free=qty(r.available),value=qty(n.value),valid=!select.checked||(value>0n&&value<=free);
        n.setAttribute('aria-invalid',String(!valid));error.textContent=valid?'':'Enter 1 to '+format(free)+' '+batch.uom;
        after.textContent=!valid?'—':format(free-(select.checked?value:0n));
        ok=ok&&valid;
        if(valid&&select.checked){sum+=value;changes.push({position:r.position,quantity:String(value)});selected.push({...r,qty:String(value)})}
      }
      total.textContent='Selected · '+format(sum)+' '+batch.uom;
      submit.disabled=!ok||!sum;
    }
    host.append(table('positions',['Select','Warehouse','Location','On hand','Available','Set aside','Available after'],
      positions.map(({r,select,n,after,error})=>[r.position,select,r.warehouse,r.location,format(r.before),format(r.available),el('div','',n,error),after])),
      prop('Remarks (optional)',remarks),el('div','sh-bar',total,submit));
    calculate();
    async function reviewNew(){
      const data={action:'MARK',token:operation(),item:item.id,receipt:batch.id,kind,changes,remarks:remarks.value};
      const summary=displaySplit(selected,batch.uom), session=pop(damage?'Damage Proof':'Add to Samples',damage?'Confirm Damage':'Confirm');
      if(!session)return;
      confirm.disabled=true;
      body.append(lot(batch),summary,el('strong','sh-total',total.textContent),note('The selected quantity stays on its shelves and becomes unavailable for ordinary use.'));
      try{
        const p=await api('preview',data,true);
        if(review!==session||!dialog.open)return;
        data.review=p.review;
        if(damage)proofs(data,session);
        else{confirm.onclick=()=>post(data);confirm.disabled=false}
      }catch(e){if(review===session&&dialog.open)failure(e)}
    }
  }

  async function openRecord(id,message=''){
    const saved=list.hidden&&openedId===id?root.scrollTop:0;
    if(!list.hidden)remember();
    switchPage(opened);openedId=id;
    const rev=sequence;
    opened.append(title('Record details'),note('Loading record…'));
    if(message)tell(message);
    try{
      const {record:r}=await api('record',{id});
      if(rev!==sequence)return;
      opened.replaceChildren(title(r.reference+' · '+(r.kind==='DAMAGE'?'Damage':'Samples')));
      const samples=r.kind==='SAMPLES',edit=editable&&r.can_edit;
      const info=el('div','sh-bar',desc(r.date+' · '+r.requested_by,r.remarks||''),flag(r));
      const rows=r.positions.map(p=>[p.position,p.warehouse,p.location,format(p.qty),
        format(samples?p.delivered:p.cleared),format(p.released),units(p.remaining,r.uom)]);
      opened.append(info,lot(r),table('lines',['Warehouse','Location','Original',samples?'Delivered':'Cleared','Released','Remaining'],rows),
        el('div','sh-bar',el('span','sh-muted','Original · '+format(r.qty)+' '+r.uom),el('strong','sh-total','Remaining · '+format(r.remaining)+' '+r.uom)));
      if(r.serial_number)opened.append(note('Destruction Form Serial Number · '+r.serial_number));
      if(!samples&&r.evidence.length){
        const panel=el('section','sh-stack');panel.id='ds-evidence';
        for(const [field,caption] of [['proof','Damage Proof'],['destruction','Destruction Form']]){
          const group=r.evidence.filter(p=>p.field===field&&p.info.slots.length);
          if(!group.length)continue;
          panel.append(el('h3','',caption));
          for(const p of group)historyFile(panel,p,r);
        }
        if(panel.childNodes.length)opened.append(panel);
      }
      if(samples){
        opened.append(el('h3','','Delivery history'));
        const items=r.deliveries.map(d=>[d.id,desc(d.reference,d.date),units(d.qty,r.uom),d.customer,d.requested_by,d.confirmed_by,
          ...(edit?[button('undo-'+d.id,'Delete',()=>act(r,'UNDO',d),'btn-secondary sh-negative')]:[])]);
        opened.append(items.length?table('deliveries',['Reference · Date','Quantity','Customer','Requested by','Confirmed by',...(edit?['']:[])],items,[0]):
          note('No active deliveries.'));
      }
      const events=el('details','',el('summary','','Activity · '+r.activity.length));
      const actions={MARK:'Set aside',RELEASE:'Released',UNDO:'Reversed',CLEAR:'Cleared',DELIVER:'Delivered'};
      events.append(table('activity',['Action','Date','Quantity','Locations','Confirmed by'],r.activity.map(a=>[
        a.id,desc(actions[a.action]+(a.reversed?' · Reversed':''),[a.reference,a.reverses,a.customer,a.requested_by].filter(Boolean).join(' · ')),
        a.date,units(a.qty,r.uom),el('div','',...a.positions.map(p=>el('small','',p.warehouse+' / '+p.location+' · '+format(p.qty)))),a.confirmed_by]),[0,3]));
      opened.append(events);
      if(edit && qty(r.remaining)){
        const footer=el('footer','sh-bar',button('release','Remove',()=>act(r,'RELEASE'),'btn-secondary sh-negative'));
        if(!samples)footer.append(button('clear','Clear from Warehouse',()=>act(r,'CLEAR'),'btn-primary'));
        else if(r.can_deliver)footer.append(button('deliver','Deliver Samples',()=>deliver(r),'btn-primary'));
        else footer.append(el('span','sh-muted','Delivery unavailable. Check expiry and stock restrictions.'));
        opened.append(footer);
      }
      root.scrollTop=saved;
    }catch(e){
      if(rev===sequence&&e.name!=='AbortError')opened.replaceChildren(title('Record details'),note(e.message,button('retry-read','Retry',()=>openRecord(id,message))));
    }
  }
  function act(r,action,d){
    const clear=action==='CLEAR',undo=action==='UNDO';
    const session=pop(clear?'Destruction Form':undo?'Delete '+d.reference+'?':'Remove remaining quantity?',clear?'Confirm Clearance':undo?'Delete Delivery':'Remove');
    if(!session)return;
    const data={action,token:operation(),record:r.id,version:r.version};
    const rows=undo?d.positions:r.positions.filter(p=>qty(p.remaining)).map(p=>({...p,qty:p.remaining}));
    body.append(lot(r),displaySplit(rows,r.uom));
    if(clear){
      const serial=input('serial','Enter the form reference',120);
      const removed=el('input');removed.type='checkbox';removed.id='ds-removed';serial.required=removed.required=true;
      body.append(prop('Destruction Form Serial Number *',serial));
      proofs(data,session,serial,removed);
      body.append(el('label','sh-check',removed,'I confirm the listed goods were physically removed from these locations.'));
    }else{
      if(undo)data.delivery=d.id;
      body.append(note(undo?'Restore '+format(d.qty)+' '+r.uom+' to these exact shelves and reserve them for samples again. Other deliveries stay unchanged.':
        'Release '+format(r.remaining)+' '+r.uom+' at these positions. Physical stock stays unchanged. Only eligible stock becomes available again.'));
      confirm.onclick=()=>post(data);
    }
  }
  function deliver(r){
    if(!pop('Deliver Samples','Confirm'))return;
    const data={action:'DELIVER',token:operation(),record:r.id,version:r.version};
    const total=amount('deliver-qty','Quantity to Deliver'),customer=input('customer','Select or enter a direct customer',300);
    const requester=button('requester','Choose staff',()=>lookup('staff'));
    const search=button('customer-search','Find customer',()=>lookup('customers'));
    const hint=el('p','sh-muted'),host=el('div');
    host.hidden=true;
    customer.oninput=()=>{delete data.customer_id;gate()};
    customer.onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();lookup('customers')}};
    function lookup(key){
      const staff=key==='staff';
      host.hidden=false;
      const box=picker(key,staff?'Username':'Customer name',{},choice=>{
        if(staff){
          data.requester=choice.id;
          requester.textContent=choice.name;
        }else{
          customer.value=choice.name;
          if(choice.id)data.customer_id=choice.id;else delete data.customer_id;
        }
        hide();gate();
      },true,staff?'':customer.value.trim());
      function hide(){active.get('lookup')?.abort();host.replaceChildren();host.hidden=true}
      host.replaceChildren(box,button('lookup-close','Close lookup',hide,'btn-ghost'));
      box.querySelector('input').focus();
    }
    const split=r.positions.filter(p=>qty(p.remaining)).map(p=>{
      const value=amount('deliver-'+p.position,'Deliver from '+p.location),error=feedback(p);
      value.oninput=gate;return {p,value,error};
    });
    function gate(){
      let assigned=0n,valid=true;
      const wanted=qty(total.value);
      data.changes=[];
      for(const {p,value,error} of split){
        const n=qty(value.value);
        const ok=!value.value||(/^\d+$/.test(value.value)&&n<=qty(p.remaining));
        value.setAttribute('aria-invalid',String(!ok));error.textContent=ok?'':'Maximum '+format(p.remaining)+' '+r.uom;
        if(n>0n)data.changes.push({position:p.position,quantity:String(n)});
        assigned+=n;valid=valid&&ok;
      }
      total.setAttribute('aria-invalid',String(!!total.value&&(!wanted||wanted>qty(r.remaining))));
      hint.textContent=wanted>qty(r.remaining)?'Quantity exceeds the remaining sample balance.':
        'Assigned · '+format(assigned)+' of '+format(wanted)+' '+r.uom+(assigned!==wanted?' · Match the delivery quantity.':'');
      confirm.disabled=writing||!valid||!wanted||wanted>qty(r.remaining)||assigned!==wanted||!data.requester||!customer.value.trim();
    }
    total.oninput=()=>{
      let left=qty(total.value);
      for(const {p,value} of split){
        const avail=qty(p.remaining),n=left<avail?left:avail;
        value.value=n?String(n):'';left-=n;
      }
      gate();
    };
    body.append(lot(r),el('div','sh-bar',el('strong','sh-total','Remaining · '+format(r.remaining)+' '+r.uom),prop('Quantity to Deliver *',total)),
      el('div','sh-row',prop('Customer *',customer,true),search,prop('Requested By *',requester)),host,
      table('delivery-split',['Warehouse','Location','Remaining','Deliver'],split.map(({p,value,error})=>[
        p.position,p.warehouse,p.location,format(p.remaining),el('div','',value,error)])),
      hint,note('Confirm posts this delivery immediately and reduces physical stock at the listed positions.'));
    gate();total.focus();
    confirm.onclick=()=>{
      gate();if(!confirm.disabled)post({...data,qty:String(qty(total.value)),customer:customer.value.trim()});
    };
  }
  function historyFile(panel,p,r,previous){
    const api=window.ApexRecordDocuments.forRecord('shelf',p.id);
    const box=el('div','sh-attachment'),slot=p.info.slots[0];
    box.id='ds-proof-'+p.id;
    let generation=0;
    const refresh=async info=>{
      const n=++generation;
      try{
        const latest=info||await api.list();
        if(n!==generation||!box.isConnected)return;
        if(!latest.slots.length){box.replaceChildren(note('This attachment is no longer accessible.'));return}
        historyFile(panel,{...p,info:latest},r,box);
      }catch(e){
        if(n===generation&&box.isConnected)box.replaceChildren(note(e.message,button('refresh-'+p.id,'Refresh',()=>refresh())));
      }
    };
    if(previous)previous.replaceWith(box);else panel.append(box);
    if(slot.file){
      if(slot.file.status==='active')box.append(el('span','sh-pill','Verified'));
      window.ApexEvidence.actions(box,api,slot.file,slot.label,p.info.reference,refresh);
    }else{
      if(slot.required&&slot.removed)box.append(el('strong','sh-error','Replacement required'));
      if(slot.upload)window.ApexEvidence.uploadControl(box,slot,p.field,async file=>{
        box.replaceChildren();
        try{await window.ApexEvidence.upload(box,api,slot,file,operation());await refresh()}
        catch(e){box.replaceChildren(note(e.message,button('refresh-'+p.id,'Refresh',()=>refresh())))}
      });
      else box.append(el('small','','No saved file.'));
    }
  }

  function proofs(data,session,serial,removed){
    const multiple=data.action==='MARK';
    let options=el('div','sh-drop');
    const host=el('section','sh-stack'),files=el('div'),noteBox=el('div');
    const items=new Map();
    host.id='ds-evidence-stage';host.append(options,files,noteBox);
    body.append(host);
    let config=null;
    const live=()=>session===review&&host.isConnected&&dialog.open;
    const refresh=button('policy','Refresh attachment settings',()=>upload([]),'btn-ghost');
    function gate(){
      if(!live())return;
      const list=[...items.values()];
      const checked=list.every(i=>i.ok);
      const valid=config && (!config.required||list.length>0) && checked && (!list.length||config.enabled);
      confirm.disabled=writing||session.busy||!valid||(!multiple&&(!serial.value.trim()||!removed.checked));
      refresh.disabled=writing||session.busy;
      by('cancel').disabled=by('close').disabled=writing||session.busy;
      options.inert=writing||session.busy;
      for(const i of list)i.box.inert=writing||!!session.busy&&i!==session.sending;
    }
    session.gate=gate;
    if(!multiple){serial.oninput=gate;removed.onchange=gate}
    confirm.onclick=()=>{
      gate();
      if(confirm.disabled)return;
      const payload={...data,proofs:[...items.values()].map(i=>i.id)};
      if(!multiple){payload.removed=removed.checked;payload.serial_number=serial.value.trim()}
      post(payload);
    };
    function display(){
      if(!live())return;
      const fresh=el('div','sh-drop');options.replaceWith(fresh);options=fresh;
      options.hidden=!config||!config.enabled;
      noteBox.replaceChildren(refresh);
      if(!config){gate();return}
      const label=config.label+(config.required?' *':' · Optional');
      if(!config.enabled){
        if(config.required)noteBox.prepend(note('Upload access is required. Check Document Storage Settings.'));
      }else{
        options.append(el('strong','',label));
        if(!config.ready){
          options.append(el('span','sh-muted',config.required?'Upload unavailable. Check access and the OneDrive destination in Document Storage Settings.':'Upload unavailable. You can continue without a file.'));
        }else if(multiple||!items.size){
          const choose=el('input');choose.type='file';choose.hidden=true;choose.multiple=multiple;choose.id='ds-files';
          choose.accept=config.formats.map(v=>'.'+v).join(',');
          const add=button('browse',multiple?'Choose Files':'Choose File',()=>choose.click());
          options.append(choose,add);
          choose.onchange=()=>{const picked=[...choose.files];choose.value='';select(picked)};
          window.ApexFileDrop?.(options,choose);
          if((navigator.maxTouchPoints>0||matchMedia('(pointer:coarse)').matches)&&config.formats.some(f=>f!=='pdf')){
            const camera=el('input');camera.type='file';camera.id='ds-camera';camera.hidden=true;
            camera.accept='image/*';camera.setAttribute('capture','environment');
            camera.onchange=()=>{const picked=[...camera.files];camera.value='';select(picked)};
            options.append(camera,button('take','Take Photo',()=>camera.click()));
          }
          options.append(el('small','',config.formats.map(v=>v.toUpperCase()).join(', ')+' · '+config.limit+' MB per file'));
        }
      }
      gate();
    }
    function drop(i){
      i.box.remove();items.delete(i.ticket);display();
    }
    function failed(i,error){
      if(!live())return;
      i.ok=false;
      const discard=async()=>{
        if(!i.sent){drop(i);return}
        // A lost response can leave a real file in the verified store.
        // Resolve that exact slot before offering its ordinary removal action.
        session.busy=true;gate();
        try{
          const latest=await window.ApexRecordDocuments.forRecord('shelf',i.id).list();
          if(!live())return;
          if(latest.slots[0]?.file)await showFile(i,latest);
          else if(latest.slots.length)drop(i);
          else tell('Check file access and retry.',true);
        }catch(e){if(live())tell(e.message,true)}
        finally{session.busy=false;gate()}
      };
      i.box.replaceChildren(el('span','ev-name',i.file.name),el('small','sh-error',error),
        button('retry-'+i.ticket,'Retry',()=>upload([i])),
        button('remove-'+i.ticket,'Remove',discard,'btn-ghost'));
    }
    async function showFile(i,info){
      if(!live())return;
      const slot=info.slots[0],saved=slot?.file;
      const access=window.ApexRecordDocuments.forRecord('shelf',i.id);
      if(!saved){failed(i,'File not verified. Retry the upload.');return}
      i.ok=saved.status==='active'&&info.complete;
      i.box.replaceChildren();
      if(i.ok)i.box.append(el('span','sh-pill','Verified'));
      const reload=async info=>{
        session.busy=true;gate();
        try{
          const now=info||await access.list();
          if(!live())return;
          if(now.slots.length&&!now.slots[0].file)drop(i);
          else await showFile(i,now);
        }catch(e){if(live())failed(i,e.message)}
        finally{session.busy=false;gate()}
      };
      window.ApexEvidence.actions(i.box,access,saved,slot.label,info.reference,reload,()=>{i.ok=false;session.busy=true;gate()});
      gate();
    }
    function select(selected){
      if(!live()||session.busy||writing||!selected.length)return;
      if(!multiple&&(selected.length>1||items.size)){tell('Choose one destruction form.',true);return}
      const batch=[];
      tell();
      for(const file of selected){
        const ticket=operation(),box=el('div','sh-attachment');
        box.id='ds-upload-'+ticket;
        const i={ticket,box,file,ok:false};
        items.set(ticket,i);files.append(box);
        const ext=file.name.split('.').pop().toLowerCase();
        if(!config.formats.includes(ext)||file.size<1||file.size>config.limit*1048576){
          box.append(el('span','ev-name',file.name),el('small','sh-error','Check the permitted formats and file size.'),
            button('remove-'+ticket,'Remove',()=>drop(i),'btn-ghost'));
          continue;
        }
        batch.push(i);
      }
      if(batch.length)upload(batch);
      else display();
    }
    async function upload(batch){
      if(!live()||session.busy||writing)return;
      session.busy=true;gate();tell();
      for(const i of batch)i.box.replaceChildren(el('span','ev-name',i.file.name),el('small','','Preparing…'));
      try{
        const result=await api('proofs',{data,tickets:batch.map(i=>i.ticket)},true);
        if(!live())return;
        config=result.config;
        const owners=new Map(result.entries.map(o=>[o.ticket,o]));
        for(const i of batch){
          if(!live())return;
          const owner=owners.get(i.ticket);
          if(!owner){failed(i,'Cannot prepare this file. Review document settings.');continue}
          i.id=owner.id;
          const slot=owner.info.slots[0];
          if(slot?.file){await showFile(i,owner.info);continue}
          if(!slot?.upload){failed(i,'Upload is unavailable. Check permissions and the configured destination.');continue}
          try{
            session.sending=i;i.sent=true;gate();
            i.box.replaceChildren();
            const access=window.ApexRecordDocuments.forRecord('shelf',i.id);
            await window.ApexEvidence.upload(i.box,access,slot,i.file,operation());
            await showFile(i,await access.list());
          }catch(e){failed(i,e.message)}
          finally{session.sending=null;gate()}
        }
      }catch(e){
        if(!live())return;
        if(!batch.length)config=null;
        for(const i of batch)if(!i.ok)failed(i,e.message);
        failure(e);
      }finally{session.busy=false;display()}
    }
    upload([]);
  }
  window.addEventListener('apex:damage-samples',()=>{
    if(!list.hidden && window.ApexTabActivity?.active!==false)load(page);
    else refresh=true;
  });
  if(root.dataset.new==='1'&&editable)create();else apply(Math.max(1,parseInt(origin.get('page'),10)||1));
})();

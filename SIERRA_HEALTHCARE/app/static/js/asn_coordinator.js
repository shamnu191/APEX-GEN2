/* Sierra Healthcare ASN coordinator. The response stays in this tab until one explicit confirmation. */
(() => {
  'use strict';
  const by = key => document.getElementById('abr' + key);
  const root = by('Workspace');
  if (!root || root.dataset.ready) return;
  root.dataset.ready = 'true';
  const urls = JSON.parse(by('Endpoints').textContent);
  const queue = by('Cards'), action = by('Action'), batch = by('Batch'), review = by('Review');
  const actions = {NEW:'New ASN', EXISTING:'ASN Already Taken', DIRECT:'Direct Delivery', REJECT:'Reject'};
  const drafts = new Map(), pending = new Map();
  let selected = null, line = null, match = null, splits = new Map(), stock = null;
  let currentPage = 1, query = '', submitting = false, downloading = false;
  let queueRun=0, detailRun=0, allocationRevision=0, exporting=false;
  by('Filter').value='all';
  const isPositive = n => /^\d{1,19}$/.test(String(n)) && BigInt(n)>0n && BigInt(n)<=9223372036854775807n;
  const amount = value => isPositive(value) ? BigInt(value) : 0n;
  const fmt = n => BigInt(n).toLocaleString('en-US');
  const units = (n,l) => (fmt(n)+' '+(l.uom||'')).trim();
  const total = values => values.reduce((sum,v) => sum + amount(v.quantity), 0n);
  const date = iso => window.ApexDates?.format(iso) || iso || '—';
  const identifier = value => String(value??'');
  const requestKey = () => ({request_id:selected.id, version:selected.version});
  const node = (tag,text,style) => {
    const n = document.createElement(tag);
    if (text!=null) n.textContent = text;
    if (style) n.className = style;
    return n;
  };
  function raw(tag,text,style) {
    const n=node(tag,text,style);
    n.dataset.dateRaw='';
    return n;
  }
  function btn(id,text,style,callback) {
    const b=node('button',text,style);
    b.id='abr'+id;
    b.type='button';
    b.onclick=callback;
    return b;
  }
  function cell(tr, value, field, style) {
    const td = raw('td',null,style);
    td.dataset.field=field;
    td.append(value ?? '—');
    tr.append(td);
    return td;
  }
  function report(id, text='', success=false) {
    const el=by(id);
    el.hidden=!text;
    el.textContent=text;
    el.classList.toggle('abr-ok',success);
  }
  function enter(id, button) {
    by(id).onkeydown=e=>{
      if(e.key==='Enter' && !e.isComposing){
        e.preventDefault();
        by(button).click();
      }
    };
  }
  async function api(key, data, post=false) {
    const url=new URL(urls[key],location.href);
    const headers={Accept:key==='excel'?'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet, application/json':key==='gl'?'application/pdf, application/json':'application/json','X-Requested-With':'XMLHttpRequest'};
    const options={headers,credentials:'same-origin',cache:'no-store',erpSkipLoading:true};
    if(post) {
      headers['X-CSRFToken']=document.querySelector('meta[name="csrf-token"]').content;
      headers['Content-Type']='application/json';
      options.method='POST';
      options.body=JSON.stringify(data);
    } else Object.entries(data).forEach(([k,v])=>url.searchParams.set(k,v));
    if(key!=='submit') {
      pending.get(key)?.abort();
      const ctl=new AbortController();
      pending.set(key,ctl);
      options.signal=ctl.signal;
    }
    const res=await fetch(url,options);
    const format=key==='gl'?'application/pdf':key==='excel'?'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet':null;
    if(format && res.ok && res.headers.get('Content-Type')?.includes(format)) {
      const file=await res.blob();
      if(!file.size)throw new Error('The download is empty. Check the selection and retry.');
      return {file,gl:res.headers.get('X-APEX-GL-Reference'),token:res.headers.get('X-APEX-GL-Token'),filename:res.headers.get('Content-Disposition')?.match(/filename="?([^";]+)/i)?.[1]};
    }
    let result;
    try { result=await res.json(); }
    catch(e) {
      if(e.name==='AbortError') throw e;
      throw new Error(res.redirected ? 'Sign in again to continue.' :
        key==='submit' ? 'No confirmation received. Refresh the pending list before retrying.' : 'Unable to load the response. Please retry.');
    }
    if(!res.ok || result.ok!==true || format) {
      const err=new Error(result.error || result.message || 'This action could not be completed.');
      err.line=identifier(result.line_id);
      throw err;
    }
    return result;
  }
  function stop(key) {
    pending.get(key)?.abort();
    pending.delete(key);
  }
  function setPage(prefix, data) {
    by(prefix+'Page').textContent=data?'Page '+data.page+' of '+Math.max(1,data.pages):'';
    by(prefix+'Prev').disabled=!data||data.page<=1;
    by(prefix+'Next').disabled=!data||data.page>=data.pages;
  }

  // Only explicit searches, paging, a completed response or a cancellation refresh the queue.
  function highlight() {
    queue.querySelectorAll('[data-drq-request-id]').forEach(card=>
      card.setAttribute('aria-pressed',String(card.dataset.drqRequestId===identifier(selected?.id) && card.dataset.taskId===selected?.task_id)));
  }
  async function load(page=1) {
    const run=++queueRun,status=by('Filter').value;
    queue.setAttribute('aria-busy','true');
    queue.replaceChildren(node('p','Loading requests…','abr-placeholder'));
    setPage('',null);
    try {
      const watching=selected?.status==='Pending'?selected:null;
      const watch=watching?.id;
      const data=await api('queue',{q:query,page,status,...(watch?{watch,watch_task:watching.task_id}:{})});
      if(run!==queueRun)return;
      if(watching && selected===watching && !submitting && data.active===false && !selected.stale){
        if(drafts.size || action.open || batch.open){
          selected.stale=true; updateExcel();
          by('Submit').disabled=true;
          if(review.open)review.close();
          report('Notice',selected.ref+' is no longer pending. No draft changes will be submitted.');
        }else clear();
      }
      currentPage=Number(data.page);
      by('Count').textContent=String(data.total);
      const cards=document.createDocumentFragment();
      for(const row of data.rows) {
        const card=btn('Card'+row.task_id,null,'abr-card',()=>choose(row.id,row.task_id,row.status));
        card.dataset.taskId=row.task_id;
        card.dataset.drqRequestId=row.id;
        const head=node('span',null,'abr-row');
        head.append(raw('strong',row.ref),node('span',row.status,'abr-tag'+(row.status==='Pending'?' abr-direct':'')));
        const origin=row.source+(Number(row.cycle)>1?' · Cycle '+row.cycle:'');
        const pos=Array.isArray(row.pos)?row.pos.join(' · '):row.pos;
        const names=raw('span',pos,'abr-pos');
        names.title=pos;
        card.append(head,node('span',origin+' · '+row.requester),names,node('span',row.window,'abr-sub'));
        cards.append(card);
      }
      if(!data.rows.length)cards.append(node('p',query?'No matching requests.':status==='all'?'No ASN booking requests.':'No '+status+' ASN booking requests.','abr-placeholder'));
      queue.replaceChildren(cards);
      queue.scrollTop=0;
      highlight();
      setPage('',data);
      queue.removeAttribute('aria-busy');
    } catch(e) {
      if(e.name==='AbortError'||run!==queueRun)return;
      by('Count').textContent='';
      queue.removeAttribute('aria-busy');
      queue.replaceChildren(node('p',e.message,'abr-notice'),btn('Retry','Retry','btn btn-secondary',()=>load(page)));
    }
  }
  by('Search').onclick=()=>{query=by('Query').value.trim();load();};
  by('Clear').onclick=()=>{by('Query').value=query='';load();};
  by('Filter').onchange=()=>load(1);
  by('Prev').onclick=()=>load(currentPage-1);
  by('Next').onclick=()=>load(currentPage+1);
  enter('Query','Search');
  function back() {
    ++detailRun; stop('detail');
    root.classList.remove('abr-open');
    if(!selected) by('Prompt').textContent='Select a request';
    by('Card'+selected?.task_id)?.focus({preventScroll:true});
  }
  by('Back').onclick=back;
  function clear() {
    stop('detail');
    ++detailRun; cancelExport(); selected=null;
    drafts.clear();
    root.dataset.workspaceDirty='false';
    by('Selected').hidden=true;
    delete by('Selected').dataset.drqRequestId;
    by('Lines').replaceChildren();
    by('Intro').hidden=false;
    by('Prompt').textContent='Select a request';
    highlight();
    back();
  }
  async function choose(id,task_id,status) {
    if(submitting || downloading) return;
    if(selected && !selected.stale && identifier(id)===identifier(selected.id) && (!task_id || task_id===selected.task_id) && (!status||selected.status===status)) {
      root.classList.add('abr-open');
      by('Ref').focus({preventScroll:true});
      return;
    }
    if(drafts.size && !(await window.erpDiscard('Discard this unsent response and open a different request?')))return;
    clear();
    report('Notice');
    report('DetailError');
    root.classList.add('abr-open');
    by('Prompt').textContent='Loading request…';
    const run=++detailRun;
    try {
      const data=await api('detail',{request_id:id,...(task_id?{task_id,status:status||'Completed'}:{})});
      if(run!==detailRun)return;
      selected=data.request;
      by('Selected').dataset.drqRequestId=selected.id;
      by('Ref').textContent=selected.ref;
      by('Requester').textContent=selected.requester;
      const history=selected.status==='Completed';
      by('Source').textContent=selected.source+' · '+selected.status+' · Cycle '+selected.cycle;
      by('TimeLabel').textContent=history?'Responded by':'Requested delivery';
      by('Window').textContent=history?selected.responder+' · '+selected.answered:selected.window;
      by('AllocationTitle').textContent=history?'Booked Qty':'Allocate Batch';
      by('OutcomeTitle').textContent=history?'Outcome':'Action';
      by('LineTable').classList.toggle('abr-history',history);
      by('Remarks').textContent=selected.remarks||'';
      by('Remarks').hidden=!selected.remarks;
      by('Intro').hidden=true;
      by('Selected').hidden=false;
      by('Submit').hidden=!selected.can_respond;
      by('Hint').textContent=selected.can_respond?'Nothing is booked until you confirm.':'';
      if(history)drawHistory();else drawLines();
      highlight();
      by('Ref').focus({preventScroll:true});
    } catch(e) {
      if(e.name==='AbortError'||run!==detailRun)return;
      clear();
      report('Notice',e.message);
    }
  }
  function drawHistory() {
    const lines=document.createDocumentFragment();
    for(const l of groups()){
      const tr=node('tr');
      tr.id='abrResult'+selected.task_id+'-'+l.id;
      basicRow(l,tr);
      cell(tr,l.booked==null?'—':units(l.booked,l),'Booked Qty');
      const td=cell(tr,node('span',actions[l.action]||l.action,'abr-tag abr-'+l.action.toLowerCase()),'Outcome');
      if(l.asn_number){
        const ref=raw(l.link?'a':'span',l.asn_number);
        if(l.link)ref.href=l.link;
        const wrap=node('div',null,'abr-answer');
        wrap.append(ref);td.append(wrap);
      }
      if(l.reason)td.append(node('div',l.reason,'abr-answer'));
      lines.append(tr);
    }
    by('Lines').replaceChildren(lines);
    by('Progress').textContent='Completed · Read only';
    by('Submit').disabled=true;
    updateExcel();
  }
  function groups() {
    const groups=new Map();
    for(const l of selected.lines) {
      const key=l.po_id||l.id;
      if(!groups.has(key))groups.set(key,[]);
      groups.get(key).push(l);
    }
    return Array.from(groups.values()).flat();
  }
  function basicRow(l,tr) {
    cell(tr,l.po,'PO Number');
    cell(tr,l.line,'Line');
    const item=cell(tr,node('strong',l.item),'Item Name');
    if(l.code)item.append(raw('span',l.code,'abr-sub'));
    cell(tr,units(l.requested,l)+(l.outstanding && l.outstanding!==l.requested?' · '+units(l.outstanding,l)+' outstanding':''),'Requested Qty');
  }
  function booking(d,l) {
    if(!d || !['NEW','EXISTING'].includes(d.action))return actions[d?.action]||'';
    return [d.asn_number||'ASN number pending',units(d.quantity,l),d.status,d.delivery_date?date(d.delivery_date):''].filter(Boolean).join(' · ');
  }
  function drawLines(focusId) {
    const list=document.createDocumentFragment();
    let group;
    for (const l of groups()) {
      const d=drafts.get(l.id),tr=node('tr');
      tr.id='abrLine'+l.id;
      if(group!==undefined && (l.po_id||l.id)!==group)tr.className='abr-break';
      group=l.po_id||l.id;
      basicRow(l,tr);
      const lot=cell(tr,'','Allocate Batch');
      if(selected.can_respond && selected.can_new && (!d || d.action==='NEW')) {
        const pick=btn('Allocate'+l.id,'Allocate Batch','btn btn-secondary',()=>openBatch(l));
        pick.setAttribute('aria-haspopup','dialog');
        lot.append(pick);
        for(const a of d?.allocations||[])lot.append(raw('span',splitLabel(a),'abr-sub'));
        if(d?.allocations?.length && total(d.allocations)!==amount(d.quantity))lot.append(node('span','Update split','abr-tag abr-direct'));
      } else lot.textContent='—';
      const decision=cell(tr,'','Action');
      if(selected.can_respond) {
        const edit=btn('Edit'+l.id,'Action','btn btn-secondary',()=>openAction(l));
        edit.setAttribute('aria-haspopup','dialog');
        decision.append(edit);
      } else decision.textContent='View only';
      if(d) {
        decision.append(node('span',actions[d.action],'abr-tag abr-'+d.action.toLowerCase()));
        if(d.glToken)lot.append(raw('span',d.glReference,'abr-tag'));
        if(d.action!=='DIRECT')decision.append(raw('span',d.reason||booking(d,l),'abr-sub'));
      }
      list.append(tr);
    }
    const scroll=by('Items'),top=scroll.scrollTop,left=scroll.scrollLeft;
    by('Lines').replaceChildren(list);
    scroll.scrollTop=top;
    scroll.scrollLeft=left;
    if(focusId) by('Edit'+focusId)?.focus({preventScroll:true});
    root.dataset.workspaceDirty=String(drafts.size>0);
    by('Progress').textContent=selected.can_respond?drafts.size+' of '+selected.lines.length+' lines prepared':'View only';
    by('Submit').disabled=!selected.lines.length || selected.stale || submitting;
    updateExcel();
  }
  function stage(d) {
    const previous=drafts.get(line.id);
    if(previous?.glToken && selectionKey(previous)===selectionKey(d)) {
      d.glToken=previous.glToken; d.glReference=previous.glReference;
    } else {delete d.glToken;delete d.glReference;}
    cancelExport();
    drafts.set(line.id,d);
    report('DetailError');
    drawLines(line.id);
  }
  function context(tag) {
    const el=by(tag);
    el.replaceChildren(raw('strong','PO '+line.po+' · Line '+line.line+' · '+line.item),
      node('span','Requested '+units(line.requested,line)+' · '+selected.window,'abr-sub'));
  }
  for(const dialog of [action,batch,review]) {
    dialog.querySelectorAll('[data-close]').forEach(b=>b.onclick=()=>dialog.close());
    dialog.addEventListener('cancel',e=>{if(submitting || downloading)e.preventDefault();});
  }
  function lock(dialog,on) {
    dialog.querySelectorAll('button,input').forEach(control=>{
      if(on) {
        control.dataset.wasDisabled=String(control.disabled);
        control.disabled=true;
      } else if(control.dataset.wasDisabled) {
        control.disabled=control.dataset.wasDisabled==='true';
        delete control.dataset.wasDisabled;
      }
    });
  }

  // A line's Apply action only stages the decision. Lookups never reserve stock.
  const choice=()=>action.querySelector('input[name=abrOutcome]:checked')?.value;
  function dateRule() {
    const today=window.ApexBusinessDates?.today() || new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Riyadh'}).format(new Date());
    const next=new Date(today+'T12:00:00Z');
    next.setUTCDate(next.getUTCDate()+1);
    const approved=by('Status').value==='Approved';
    by('Date').min=approved?next.toISOString().slice(0,10):today;
    by('Date').required=approved;
    by('DateLabel').textContent='Delivery Date'+(approved?' *':'');
  }
  by('Status').onchange=dateRule;
  function actionFields() {
    for(const [id,code] of Object.entries({NewFields:'NEW',ExistingFields:'EXISTING',Direct:'DIRECT',Reject:'REJECT'}))
      by(id).hidden=choice()!==code;
    by('Apply').disabled=!choice();
    report('ActionError');
  }
  function resetMatch() {
    stop('lookup');
    match=null;
    by('Match').replaceChildren();
    by('Lookup').disabled=!by('ExistingNumber').value.trim();
  }
  function showMatch() {
    by('Match').replaceChildren(raw('strong',match.item),node('span',[
      units(match.booked_qty,line),match.status,date(match.delivery_date)].join(' · '),'abr-sub'));
  }
  function fresh(l) {
    return {action:'NEW',quantity:identifier(l.outstanding ?? l.requested),asn_number:'',status:'New',delivery_date:'',allocations:[]};
  }
  function openAction(l) {
    line=l;
    context('Context');
    const d=drafts.get(l.id),v=d?.action==='NEW'?d:fresh(l);
    by('ChooseNEW').disabled=!selected.can_new;
    by('ChooseEXISTING').disabled=!selected.can_share;
    for(const r of action.querySelectorAll('[name=abrOutcome]')) r.checked=d?.action===r.value;
    by('Number').value=v.asn_number;
    by('Quantity').value=v.quantity;
    by('Status').options[1].disabled=!selected.can_approve;
    by('Status').value=v.status;
    dateRule();
    by('Date').value=v.delivery_date;
    by('Reason').value=d?.reason||'';
    by('ExistingNumber').value=d?.action==='EXISTING'?d.asn_number:'';
    resetMatch();
    if(d?.action==='EXISTING'){match=d.match;showMatch();}
    actionFields();
    action.showModal();
  }
  for(const radio of action.querySelectorAll('input[name=abrOutcome]'))radio.onchange=()=>{
    stop('lookup');
    by('Lookup').disabled=!by('ExistingNumber').value.trim();
    actionFields();
  };
  by('ExistingNumber').oninput=resetMatch;
  action.addEventListener('close',()=>stop('lookup'));
  enter('ExistingNumber','Lookup');
  by('Lookup').onclick=async()=>{
    const asn_number=by('ExistingNumber').value.trim();
    resetMatch();
    report('ActionError');
    if(!asn_number)return;
    by('Lookup').disabled=true;
    by('Match').textContent='Looking up ASN…';
    try {
      match=await api('lookup',{...requestKey(),line_id:line.id,action:'EXISTING',asn_number},true);
      showMatch();
      by('Lookup').disabled=false;
    } catch(e) {
      if(e.name==='AbortError')return;
      resetMatch();
      report('ActionError',e.message);
    }
  };
  by('Apply').onclick=()=>{
    const code=choice();
    const err=msg=>report('ActionError',msg);
    let next;
    if(code==='NEW') {
      dateRule();
      const quantity=by('Quantity').value.trim();
      if(!isPositive(quantity))return err('Enter a positive whole booked quantity.');
      if(amount(quantity)>amount(line.outstanding ?? line.requested))return err('Booked Qty exceeds the outstanding requested quantity.');
      if(!by('Date').checkValidity())return err(by('Status').value==='Approved'?'Approved requires a valid future delivery date.':'Choose today or a future delivery date, or leave it blank.');
      const old=drafts.get(line.id);
      next={action:code,asn_number:by('Number').value.trim(),quantity,status:by('Status').value,
        delivery_date:by('Date').value,allocations:old?.action==='NEW'?old.allocations:[]};
    } else if(code==='EXISTING') {
      if(!match)return err('Look up the ASN number first.');
      next={action:code,match,asn_number:match.asn_number,quantity:match.booked_qty,
        status:match.status,delivery_date:match.delivery_date};
    } else if(code==='DIRECT') next={action:code};
    else if(code==='REJECT') {
      const reason=by('Reason').value.trim();
      if(!reason)return err('Enter a reason for rejecting this line.');
      next={action:code,reason};
    } else return;
    action.close();
    stage(next);
  };

  // Allocation identity is the receipt position. Labels are display data only.
  const labelledBatch=row=>(row.flavour ? [row.batch, row.flavour, row.item_code].join(" · ") : row.batch);
  const splitLabel=a=>[labelledBatch(a),a.location||a.warehouse_code,fmt(amount(a.quantity))].join(' · ');
  function pack(l,d) {
    const item={line_id:l.id,action:d.action};
    if(d.action==='REJECT')item.reason=d.reason;
    if(d.action==='EXISTING')Object.assign(item,{asn_number:d.asn_number,id:d.match.id,review:d.match.review});
    if(d.action==='NEW')Object.assign(item,{quantity:d.quantity,asn_number:d.asn_number,
      status:d.status,delivery_date:d.delivery_date,
      allocations:d.allocations.map(({allocation_id,inventory_id,location_id,quantity})=>
        ({allocation_id,inventory_id,location_id,quantity}))});
    return item;
  }
  function selectionKey(d) {
    if(d?.action!=='NEW')return null;
    return JSON.stringify([String(d.quantity),d.allocations.map(v=>
      [v.allocation_id,v.inventory_id,v.location_id,String(v.quantity)]).sort()]);
  }
  // The request is the export source. Only overlay saved allocations and
  // verified links. Never send unsaved picker inputs or use booking checks here.
  function savedSelections() {
    const overlays=[];
    if(selected.status==='Completed')return overlays;
    for(const [line_id,d] of drafts){
      if(d.action==='NEW' && d.allocations?.length){
        overlays.push({line_id,action:'NEW',quantity:total(d.allocations).toString(),gl_token:d.glToken||null,
          allocations:pack({id:line_id},d).allocations});
      }else if(d.action==='EXISTING' && d.match?.booking_proof){
        overlays.push({line_id,action:'EXISTING',id:d.match.id,booking_proof:d.match.booking_proof});
      }
    }
    return overlays;
  }
  function updateExcel() {
    by('Excel').disabled=!selected||selected.stale||exporting||downloading||submitting;
    by('Excel').textContent=exporting?'Preparing…':'Download Excel';
  }
  function cancelExport() {
    ++allocationRevision;
    stop('excel');exporting=false;
  }
  by('Excel').onclick=async()=>{
    const owner=selected;
    if(!owner||owner.stale||exporting||downloading||submitting)return;
    const rev=++allocationRevision;
    const payload={...requestKey(),task_id:owner.task_id,cycle:owner.cycle,
      status:owner.status,selections:savedSelections()};
    report('DetailError');
    exporting=true;updateExcel();
    const valid=()=>selected===owner&&!owner.stale&&rev===allocationRevision;
    try {
      const data=await api('excel',payload,true);
      if(!valid())return;
      const link=node('a');
      link.href=URL.createObjectURL(data.file);
      link.download=data.filename||'ASN-'+owner.ref+'-Batches.xlsx';
      root.append(link);link.click();link.remove();
      setTimeout(()=>URL.revokeObjectURL(link.href),30000);
    } catch(e) {
      if(valid()&&e.name!=='AbortError')fail(e.message,e.line);
    } finally {
      if(rev===allocationRevision){exporting=false;updateExcel();}
    }
  };
  function checkSplits(d) {
    for(const v of d.allocations) {
      if(!isPositive(v.quantity))return 'Enter a positive whole quantity for '+v.batch+' at '+v.location+'.';
      if(amount(v.quantity)>amount(v.available_qty))return v.batch+' at '+v.location+' has only '+fmt(v.available_qty)+' available.';
      if(d.delivery_date && v.exp_date && d.delivery_date>v.exp_date)return v.batch+' expires before the selected delivery date.';
    }
    if(total(d.allocations)!==amount(d.quantity))return 'Selected quantities must equal Booked Qty ('+fmt(d.quantity)+').';
    return '';
  }
  function openBatch(l) {
    line=l;
    context('StockContext');
    const d=drafts.get(l.id)||fresh(l);
    splits=new Map(d.allocations.map(a=>[a.allocation_id,{...a}]));
    by('GL').hidden=!selected.can_gl;
    batch.showModal();
    loadStock(1);
  }
  function showSplit() {
    const values=[...splits.values()];
    const picked=total(values),target=(drafts.get(line.id)||fresh(line)).quantity;
    by('Totals').textContent='Selected '+fmt(picked)+' / Booked '+units(target,line);
    by('Totals').classList.toggle('abr-warn',picked!==amount(target));
    by('Splits').replaceChildren(...values.map(v=>{
      const remove=btn('Split'+v.allocation_id,splitLabel(v)+' ×','',()=>{
        splits.delete(v.allocation_id);
        report('BatchError');
        displayStock();
      });
      remove.dataset.dateRaw='';
      remove.setAttribute('aria-label','Remove '+splitLabel(v));
      return remove;
    }));
  }
  function displayStock() {
    const body=document.createDocumentFragment();
    for(const v of stock?.rows||[]) {
      const id=v.allocation_id;
      const tr=node('tr');
      const check=node('input');
      check.type='checkbox';
      check.id='abrSelect'+id;
      check.setAttribute('aria-label','Select '+v.batch+' at '+v.location);
      const input=node('input');
      input.type='text';
      input.id='abrQty'+id;
      input.inputMode='numeric';
      input.maxLength=19;
      input.setAttribute('aria-label','Allocate Qty for '+v.batch+' at '+v.location);
      cell(tr,check,'Select');
      const label=raw('label',labelledBatch(v));
      label.htmlFor=check.id;
      cell(tr,label,'Batch');
      cell(tr,date(v.mfg_date),'MFG');
      cell(tr,date(v.exp_date),'EXP');
      cell(tr,v.warehouse_code,'Warehouse');
      cell(tr,v.location,'Location');
      cell(tr,fmt(v.available_qty),'Available Qty');
      cell(tr,input,'Allocate Qty');
      cell(tr,v.shelf_life,'Shelf Life %');
      function syncRow() {
        const saved=splits.get(id);
        check.checked=!!saved;
        tr.classList.toggle('abr-checked',!!saved);
        input.disabled=!saved;
        input.value=saved?.quantity||'';
      }
      check.onchange=()=>{
        report('BatchError');
        if(check.checked) {
          const remainder=amount((drafts.get(line.id)||fresh(line)).quantity)-total([...splits.values()]);
          const available=amount(v.available_qty);
          const quantity=remainder>0n?String(available<remainder?available:remainder):'';
          splits.set(id,{...v,quantity});
        } else splits.delete(id);
        syncRow();
        showSplit();
      };
      input.oninput=()=>{
        report('BatchError');
        splits.set(id,{...v,quantity:input.value.trim()});
        showSplit();
      };
      const previous=splits.get(id);
      if(previous) {
        if(previous.location_id===v.location_id && previous.inventory_id===v.inventory_id)
          splits.set(id,{...v,quantity:previous.quantity});
        else {
          splits.delete(id);
          report('BatchError','This stock position changed. Check the selection again.');
        }
      }
      syncRow();
      body.append(tr);
    }
    by('Stock').replaceChildren(body);
    by('StockEmpty').hidden=!!stock?.rows.length;
    by('StockEmpty').textContent=stock?'No eligible batches available for this line.':'Loading batches…';
    by('GL').disabled=by('Save').disabled=!stock?.rows.length;
    showSplit();
    setPage('Stock',stock);
  }
  async function loadStock(page) {
    report('BatchError');
    stock=null;
    displayStock();
    by('StockScroll').scrollTop=0;
    try {
      stock=await api('stock',{request_id:selected.id,line_id:line.id,page});
      displayStock();
    } catch(e) {
      if(e.name==='AbortError')return;
      report('BatchError',e.message);
      by('StockEmpty').replaceChildren(btn('RetryStock','Retry','btn btn-secondary',()=>loadStock(1)));
    }
  }
  by('StockNext').onclick=()=>loadStock(Number(stock.page)+1);
  by('StockPrev').onclick=()=>loadStock(Number(stock.page)-1);
  batch.addEventListener('close',()=>stop('stock'));
  async function saveBatch(download) {
    if(downloading || !stock)return;
    const d={...(drafts.get(line.id)||fresh(line)),allocations:[...splits.values()]};
    const problem=checkSplits(d);
    if(problem)return report('BatchError',problem);
    // Save first so a failed print can be retried, even after closing the picker.
    stage(d);
    if(!download) {
      batch.close();
      by('Allocate'+line.id)?.focus({preventScroll:true});
      return;
    }
    report('BatchError','Preparing GL…',true);
    downloading=true; updateExcel();
    const owner=selected, target=line;
    lock(batch,true);
    try {
      const data=await api('gl',{...requestKey(),...pack(line,d)},true);
      if(owner!==selected || owner.stale || drafts.get(target.id)!==d)return;
      if(!data.gl||!data.token)throw new Error('Missing GL verification. Retry Download GL.');
      const link=node('a');
      link.href=URL.createObjectURL(data.file);
      link.download=data.filename||'GL-'+selected.ref+'-'+line.line+'.pdf';
      batch.append(link);
      link.click();
      link.remove();
      setTimeout(()=>URL.revokeObjectURL(link.href),30000);
      d.glToken=data.token;d.glReference=data.gl;
      drawLines();
      report('BatchError','Batch selection saved. '+data.gl+' download started.',true);
    } catch(e) {
      report('BatchError',e.message+' Your batch selection is saved in this response. Retry Download GL.');
    } finally {
      downloading=false; updateExcel();
      lock(batch,false);
    }
  }
  by('GL').onclick=()=>saveBatch(true);
  by('Save').onclick=()=>saveBatch(false);

  function fail(message,id) {
    const tr=id&&by('Line'+id);
    if(tr) {
      const l=selected.lines.find(item=>identifier(item.id)===identifier(id));
      tr.classList.add('abr-invalid');
      if(l)message='PO '+l.po+' · Line '+l.line+' — '+message;
      tr.scrollIntoView({block:'nearest'});
    }
    report('DetailError',message);
  }
  function openReview() {
    if(submitting || !selected?.can_respond || selected.stale || review.open)return;
    report('DetailError');
    by('Lines').querySelectorAll('.abr-invalid').forEach(r=>r.classList.remove('abr-invalid'));
    const demand=new Map(),newAsns=new Set(),rows=document.createDocumentFragment();
    for(const l of groups()) {
      const d=drafts.get(l.id);
      if(!d)return fail('Choose an action.',l.id);
      if(d.action==='NEW') {
        if(!d.asn_number)return fail('Enter the new ASN number.',l.id);
        const number=d.asn_number.toUpperCase();
        if(newAsns.has(number))return fail('Each new ASN must have a unique number.',l.id);
        newAsns.add(number);
        const problem=checkSplits(d);
        if(problem)return fail(problem,l.id);
        for(const v of d.allocations) {
          const all=(demand.get(v.allocation_id)||0n)+amount(v.quantity);
          demand.set(v.allocation_id,all);
          if(all>amount(v.available_qty))
            return fail('Combined quantity '+fmt(all)+' exceeds availability for '+v.batch+' at '+v.location+'. Review the batch selection.',l.id);
        }
      }
      const tr=node('tr');
      basicRow(l,tr);
      const diff=d.quantity!=null?amount(d.quantity)-amount(l.requested):null;
      cell(tr,d.quantity!=null?units(d.quantity,l):'—','Booked Qty');
      cell(tr,diff===null?'—':(diff>0n?'+':'')+units(diff,l),'Difference',diff?'abr-warn':'');
      const outcome=cell(tr,node('strong',actions[d.action]),'Outcome');
      if(d.action!=='DIRECT') outcome.append(raw('span',d.reason||booking(d,l),'abr-sub'));
      for(const v of d.allocations||[]) outcome.append(raw('span',splitLabel(v),'abr-sub'));
      rows.append(tr);
    }
    by('ReviewRows').replaceChildren(rows);
    by('ReviewTitle').textContent='Review response · '+selected.ref;
    review.showModal();
  }
  const refreshed=new Set();
  by('Submit').onclick=openReview;
  by('Confirm').onclick=async()=>{
    if(submitting || !review.open || !selected?.can_respond || selected.stale)return;
    const ref=selected.ref;
    cancelExport(); submitting=true;updateExcel();
    lock(review,true);
    by('Confirm').textContent='Submitting…';
    try {
      const actions=selected.lines.map(l=>{
        const d=drafts.get(l.id), data=pack(l,d);
        if(d.action==='NEW' && d.glToken)data.gl_token=d.glToken;
        return data;
      });
      const result=await api('submit',{...requestKey(),actions},true);
      if(result.response_hint) {
        refreshed.add(result.response_hint);
        if(refreshed.size>32)refreshed.delete(refreshed.values().next().value);
      }
      review.close();
      clear();
      report('Notice',ref+' · Response submitted.',true);
      load(currentPage);
    } catch(e) {
      review.close();
      fail(e.message,e.line);
    } finally {
      submitting=false;updateExcel();
      lock(review,false);
      by('Confirm').textContent='Confirm Response';
    }
  };

  document.addEventListener('apex:asn-queue-changed',event=>{
    // The POST already refreshed this exact resolution. Mixed and legacy
    // events must still refetch, even if another tab just submitted a draft.
    const hints=event.detail;
    if(Array.isArray(hints)&&hints.length&&hints.every(k=>refreshed.has(k)))return;
    if(window.ApexTabActivity?.active!==false && !submitting)load(currentPage);
  });
  document.addEventListener('apex:delivery-action-updated',e=>{
    const data=e.detail||{};
    if(data.status!=='CANCELLED'||!data.request_id||submitting)return;
    const affected=selected?.status==='Pending' && identifier(selected?.id)===identifier(data.request_id);
    if(!affected && ![...queue.children].some(c=>c.dataset.drqRequestId===identifier(data.request_id)))return;
    if(affected) {
      if(drafts.size || action.open || batch.open) {
        selected.stale=true; updateExcel();
        by('Submit').disabled=true;
        if(review.open)review.close();
        report('Notice',selected.ref+' was cancelled. This draft cannot be submitted.');
      } else clear();
    }
    load(currentPage);
  });
  function fit() {
    if(window.ApexTabActivity?.active===false)return;
    const area=root.querySelector('.abr-columns');
    const top=Math.max(0,area.getBoundingClientRect().top);
    const viewport=document.getElementById('apexMainContent');
    const bottom=viewport?.getBoundingClientRect().bottom;
    const space=Math.min(innerHeight,bottom>top+300?bottom:innerHeight)-top-18;
    area.style.setProperty('--abr-height',Math.max(440,Math.min(Math.round(innerHeight*.95),Math.floor(space)))+'px');
  }
  window.addEventListener('resize',fit,{passive:true});
  window.addEventListener('apex:layout',fit);
  window.addEventListener('apex:tab-activity',e=>{if(e.detail.active)fit();});
  const nav=document.getElementById('apexPageInfoControl');
  nav?.addEventListener('click',()=>requestAnimationFrame(fit));
  requestAnimationFrame(fit);
  const initial=new URL(location.href).searchParams.get('request_id');
  load();
  const cycleTask=new URL(location.href).searchParams.get('task_id');
  if(isPositive(initial))choose(initial,isPositive(cycleTask)?cycleTask:null);
})();

/* One unsaved multi-PO selection per active Request for Delivery tab. */
(() => {
  'use strict';
  const $=id=>document.getElementById('ai'+id), root=document.getElementById('asnRequestEditor');
  if(!root||root.dataset.ready)return;
  root.dataset.ready='1';
  const cfg=JSON.parse($('Config').textContent), csrf=document.querySelector('meta[name="csrf-token"]').content;
  const lines=new Map(), pending=new Map(), edit=!!cfg.initial;
  let busy=false, page=1, term='', orders=[], sequence=0, controller, saving=false;
  const make=(tag,value,cls)=>{
    const elem=document.createElement(tag);
    if(value!=null)elem.textContent=String(value);
    if(cls)elem.className=cls;
    return elem;
  };
  function cell(row,label,value) {
    const td=make('td');
    if(label)td.dataset.label=label;
    if(value instanceof Node)td.append(value);
    else td.textContent=String(value??'—');
    row.append(td);
    return td;
  }
  function action(id,text,fn,kind='secondary') {
    const b=make('button',text,'btn btn-small btn-'+kind);
    b.type='button'; b.id='ai'+id; b.addEventListener('click',fn);
    return b;
  }
  function error(message='') {
    const box=$('Error');
    box.textContent=message; box.hidden=!message;
    if(message)box.focus();
  }
  function dirty(){
    root.dataset.workspaceDirty=String(lines.size>0||pending.size>0||edit);
  }
  function show(index) {
    error();
    ['Select','Dates','Final'].forEach((id,i)=>{
      $(id).hidden=i!==index;
      const tab=$('Steps').children[i];
      if(i===index)tab.setAttribute('aria-current','step');
      else tab.removeAttribute('aria-current');
    });
    $('Steps').scrollIntoView({block:'nearest'});
  }
  async function api(target,body,signal){
    const options={credentials:'same-origin',cache:'no-store',headers:{'Accept':'application/json'},signal};
    if(body){
      options.method='POST';
      Object.assign(options.headers,{'Content-Type':'application/json','X-CSRFToken':csrf});
      options.body=JSON.stringify(body);
    }
    const res=await fetch(target,options);
    const data=!res.redirected&&res.headers.get('Content-Type')?.includes('application/json') ? await res.json() : null;
    if(!res.ok||!data?.ok)throw new Error(data?.error||'The request could not be completed. Please review the current data and retry.');
    return data;
  }
  function qty(row,id,update) {
    const input=make('input',null,'ai-qty');
    input.type='text'; input.inputMode='numeric'; input.autocomplete='off'; input.maxLength=19;
    input.id='aiQty'+id; input.value=row.requested_qty||'';
    input.setAttribute('aria-label','Requested Qty for PO '+row.po_number+' line '+row.line_number);
    input.addEventListener('input',()=>{
      input.setCustomValidity('');
      row.requested_qty=input.value.trim();
      update(); dirty();
    });
    return input;
  }
  function valid(source,prefix){
    for(const [key,row] of source){
      const q=row.requested_qty, max=row.requestable_qty;
      if(!/^[0-9]{1,19}$/.test(q)||BigInt(q)<=0n||BigInt(q)>BigInt(max)){
        const input=$('Qty'+prefix+key), problem=BigInt(max)===0n?
          'This line has no requestable quantity. Remove it to continue.':'Enter a whole quantity from 1 to '+max+'.';
        input?.setCustomValidity(problem); input?.reportValidity();
        error('PO '+row.po_number+' · Line '+row.line_number+' — '+problem);
        return false;
      }
    }
    return source.size>0;
  }
  function basket(review=false){
    const groups=new Map(), node=$(review?'Summary':'Basket');
    for(const row of lines.values()){
      if(!groups.has(row.po_number))groups.set(row.po_number,[]);
      groups.get(row.po_number).push(row);
    }
    node.replaceChildren();
    for(const [po,rows] of groups){
      const group=make('section',null,'ai-group'), wrap=make('div',null,'table-wrap');
      const table=make('table',null,'erp-table compact-table');
      table.dataset.noAutoPagination='true';
      const head=table.createTHead().insertRow();
      for(const label of ['Line','Item',...(review?[]:['Requestable Qty']),'Requested Qty',...(review?[]:[''])])head.append(make('th',label));
      const body=table.createTBody();
      for(const line of rows){
        const key=line.operations_entry_id, tr=body.insertRow();
        tr.id=(review?'aiReviewLine':'aiSelectedLine')+key;
        cell(tr,'Line',line.line_number);
        cell(tr,'Item',line.item_name).append(make('small',line.item_code));
        if(!review)cell(tr,'Requestable Qty',line.requestable_qty);
        cell(tr,'Requested Qty',review?line.requested_qty:qty(line,'Saved'+key,()=>error()));
        if(!review)cell(tr,'',action('Remove'+key,'Remove',()=>{
          lines.delete(key); basket(); dirty(); error();
          const check=$('Check'+key);
          if(check){
            check.disabled=false; check.checked=false;
            $('QtyPick'+key).value='';
            $('Added'+key).hidden=true;
          }
        },'ghost'));
      }
      group.append(make('h4','PO '+po)); wrap.append(table);group.append(wrap);node.append(group);
    }
    if(!lines.size)node.append(make('div','No lines selected.','ai-empty muted-text'));
    $('Count').textContent=groups.size+' PO'+(groups.size===1?'':'s')+' · '+lines.size+' line'+(lines.size===1?'':'s');
    $('Continue').disabled=!lines.size;
  }
  function summary(){
    if(edit)return;
    $('Checked').textContent=pending.size+' selected';
    $('Add').disabled=!pending.size||busy;
    $('Continue').disabled=!lines.size||busy;
  }
  function lineTable(po,results){
    $('Orders').hidden=true; $('Lines').hidden=false;
    $('Po').textContent='PO '+po;
    $('Status').textContent='Select lines and adjust the requested quantities.';
    $('LineRows').replaceChildren(); pending.clear();
    for(const line of results){
      const id=String(line.operations_entry_id), tr=make('tr'), check=make('input');
      tr.id='aiLine'+id; check.id='aiCheck'+id; check.type='checkbox';
      check.disabled=!line.selectable||lines.has(id);
      check.setAttribute('aria-label','Select line '+line.line_number);
      const input=qty(line,'Pick'+id,()=>error()); input.disabled=true;
      check.addEventListener('change',()=>{
        input.setCustomValidity('');
        input.disabled=!check.checked;
        input.value=line.requested_qty=check.checked?line.requestable_qty:'';
        if(check.checked)pending.set(id,line);else pending.delete(id);
        summary(); dirty(); error();
      });
      cell(tr,'Select',check);cell(tr,'Line',line.line_number);
      const item=cell(tr,'Item',line.item_name);
      item.append(make('small',line.item_code));
      if(!line.selectable)item.append(make('small',line.request_state));
      const added=make('small','Added');added.id='aiAdded'+id;added.hidden=!lines.has(id);item.append(added);
      cell(tr,'Requestable Qty',line.requestable_qty);
      cell(tr,'Requested Qty',input); $('LineRows').append(tr);
    }
    summary();
  }
  function cancelRead() {
    controller?.abort(); sequence++; busy=false;
    pending.clear();summary();
  }
  function orderTable(){
    cancelRead(); error();
    $('Lines').hidden=true; $('Orders').hidden=!orders.length;
    $('Status').textContent=orders.length?'Select a PO to view its lines.':'No eligible purchase orders found.';
    $('OrderRows').replaceChildren();
    orders.forEach((po,i)=>{
      const row=make('tr');
      cell(row,'PO Number',po.po_number);
      cell(row,'Area',po.area); cell(row,'Hospital',po.hospital);
      cell(row,'Type',po.type); cell(row,'Requestable Qty',po.requestable_qty);
      cell(row,'',action('Choose'+page+'-'+i,'Select',()=>load(page,po.po_number)));
      $('OrderRows').append(row);
    });
  }
  async function load(wanted,po){
    if(pending.size)return error('Use Add to Response or deselect these lines before searching again.');
    error();cancelRead();busy=true;summary();
    const seq=sequence;
    controller=new AbortController();
    const url=new URL(po?cfg.lineUrl:cfg.poUrl,location.href);
    if(po)url.searchParams.set('po_number',po);
    else{url.searchParams.set('q',term);url.searchParams.set('page',wanted);}
    $('Orders').hidden=true; $('Lines').hidden=true;
    $('Status').textContent=po?'Loading PO lines…':'Finding purchase orders…';
    try{
      const data=await api(url,null,controller.signal);
      if(seq!==sequence)return;
      if(po)lineTable(po,data.results);
      else{
        orders=data.results; page=data.pagination.page;
        $('Prev').disabled=!data.pagination.has_prev; $('Next').disabled=!data.pagination.has_next;
        $('Page').textContent='Page '+page+' of '+data.pagination.pages+' · '+data.pagination.total+' results';
        orderTable();
      }
    }catch(exc){
      if(seq!==sequence)return;
      if(po)orderTable();else $('Status').textContent='Search again to retry.';
      error(exc.message);
    }finally{if(seq===sequence){busy=false;summary();}}
  }
  if(!edit){
    $('Search').onclick=()=>{term=$('Term').value.trim();load(1);};
    $('Term').onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();if(!e.repeat)$('Search').click();}};
    $('Clear').onclick=()=>{
      if(pending.size)return error('Add or deselect the checked lines first.');
      orders=[];term=$('Term').value='';orderTable();$('Status').textContent='Press Enter or Search to find a PO.';
    };
    $('Other').onclick=()=>pending.size?error('Add or deselect the checked lines first.'):orderTable();
    $('Next').onclick=()=>load(page+1);
    $('Prev').onclick=()=>load(page-1);
    $('Add').onclick=()=>{
      if(!valid(pending,'Pick'))return;
      if(lines.size+pending.size>300)return error('One request can contain up to 300 lines.');
      for(const [key,row] of pending)lines.set(key,{...row});
      basket();dirty();orderTable();
      $('Status').textContent='Lines added. Select another PO or continue to delivery date.';
    };
  }else{
    for(const row of cfg.initial.lines)lines.set(row.operations_entry_id,row);
    $('Remarks').value=cfg.initial.remarks;
  }
  $('Continue').onclick=()=>{
    if(pending.size)return error('Select Add to Response before continuing.');
    if(valid(lines,'Saved'))show(1);
  };
  $('EditLines').onclick=()=>show(0);
  $('Edit').onclick=()=>show(1);
  function windowValue(){
    const requested=window.ApexDeliveryTiming.collect($('Dates'),{report:false,focus:false});
    if($('Reason')&&!$('Reason').value.trim())throw new Error('Enter a reason for editing this request.');
    return requested;
  }
  $('Dates').addEventListener('apex:date-selected',event=>{
    if(event.detail.from && !$('Error').hidden)error();
  });
  $('Review').onclick=()=>{
    try{
      const dates=windowValue();
      $('When').textContent=window.ApexDates.format(dates.from)+(dates.mode==='RANGE'?' – '+window.ApexDates.format(dates.to):'');
      $('Instructions').textContent=[$('Remarks').value,$('Reason')?.value].filter(Boolean).join(' · ');
      basket(true);show(2);
    }catch(exc){error(exc.message);}
  };
  $('Confirm').onclick=async()=>{
    if(saving)return;
    error();
    const payload={remarks:$('Remarks').value};
    try{payload.requested_delivery=windowValue();}catch(exc){show(1);error(exc.message);return;}
    const capture=window.ApexWorkspaceSwitch?.captureSave?.(root);
    saving=true;$('Confirm').disabled=$('Edit').disabled=true;
    try{
      if(edit){
        payload.version=cfg.version;
        payload.lines=Object.fromEntries([...lines].map(([id,line])=>[id,line.requested_qty]));
        payload.edit_reason=$('Reason')?.value||'';
      }else{
        if(cfg.submissionKey)payload.request_key=cfg.submissionKey;
        payload.lines=[...lines].map(([entry_id,line])=>({entry_id,quantity:line.requested_qty,po_number:line.po_number}));
      }
      let result;
      if(edit && cfg.atomicResubmission && cfg.resubmitUrl){
        result=await api(cfg.resubmitUrl,{version:cfg.version,corrections:payload});
      }else{
        result=await api(cfg.saveUrl,payload);
        // Support a page rendered by the previous release during a rolling deployment.
        if(edit && cfg.resubmitUrl){
          cfg.version=result.version;
          result=await api(cfg.resubmitUrl,{version:cfg.version});
        }
      }
      root.dataset.workspaceDirty='false'; capture?.();
      const text=cfg.mode==='approver'?'Changes saved.':
        'ASN request'+(result.reference?' '+result.reference:'')+' sent to ASN Booking Request.';
      window.erpPhase4?.toast?.(result.message||text);
      location.assign(result.redirect_url||cfg.backUrl);
    }catch(exc){
      saving=false;$('Confirm').disabled=$('Edit').disabled=false;
      error(exc.message);
    }
  };
  root.addEventListener('input',dirty);
  basket();
})();

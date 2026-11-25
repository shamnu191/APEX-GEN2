/* Explicit mode boundary; Direct Entry never enters the PO review session. */
(() => {
  'use strict';
  const node=document.getElementById('aaUploadConfig');if(!node)return;
  const config=JSON.parse(node.textContent);if(config.workspace!=='healthcare'||document.body.dataset.workspace==='life')return;
  const $=id=>document.getElementById(id),form=$('aaUploadForm'),submit=$('aaUploadSubmit'),file=$('aaUploadFile');
  const minimum=$('aaUploadMinimum'),distribution=$('aaUploadDistribution'),radios=[...form.querySelectorAll('[name="allocation_mode"]')];
  const storage=window.ApexWorkspaceStorage?.session,modeKey=`auto-allocation:mode:${config.actor}`,tokenKey=`auto-allocation:direct-token:${config.actor}`;
  let mode='',busy=false;
  const direct=()=>mode==='DIRECT_ENTRY';
  function percent(input){const v=input.value.trim();if(!v)return null;if(!/^[0-9]{1,3}(?:\.[0-9]{1,2})?$/.test(v))return NaN;const n=Number(v);return n>0&&n<=100?n:NaN;}
  function validate(){
    let message='';
    if(!mode)message='Choose an allocation type.';
    if(!direct()&&mode){const min=percent(minimum),dist=percent(distribution);
      minimum.setAttribute('aria-invalid',String(Number.isNaN(min)));distribution.setAttribute('aria-invalid',String(Number.isNaN(dist)));
      message=min===null&&dist===null?'Enter Minimum PO Coverage (%) or Distribution (%), or both, before uploading.':Number.isNaN(min)||Number.isNaN(dist)?'Enter a percentage greater than 0 and up to 100, with at most two decimal places.':min!==null&&dist!==null&&dist<min?config.percentage_order_warning:'';}
    if(file.files.length&&!file.files[0].name.toLowerCase().endsWith('.xlsx'))message='Choose the matching XLSX template.';
    const unresolved=[...$('aaItemChoices').querySelectorAll('select')].some(s=>!s.value);
    $('aaUploadValidation').textContent=message;
    submit.disabled=busy||!mode||!!message||unresolved||(!file.files.length&&(direct()||!config.draft_id));
    return !submit.disabled;
  }
  function selectMode(next,changed=false){
    if(busy)return;
    mode=next;const d=direct();
    radios.forEach(r=>r.checked=r.value===mode);
    if(changed){file.value='';$('aaItemChoices').replaceChildren();$('aaItemChoices').hidden=true;$('aaUploadMessage').hidden=true;
      storage?.removeItem(`auto-allocation:0159:${config.actor}`);
      $('aaModeWarning').textContent='Allocation type changed. Choose the matching workbook again; the previous file and provisional selection were cleared.';$('aaModeWarning').hidden=false;}
    storage?.setItem(modeKey,mode);$('aaModeFields').hidden=!mode;$('aaSalesStrategy').hidden=d;
    minimum.disabled=d;distribution.disabled=d;
    $('aaTemplateTitle').textContent=d?'Direct Entry Template':'Sales PO Booking Template';
    $('aaTemplateLink').href=d?config.direct_template_url:config.template_url;
    $('aaTemplateLink').textContent=d?'Download Direct Allocation Template':'Download Sales PO Booking Template';
    $('aaTemplateColumns').textContent=d?'PO Number · Line Number · Product Name · Qty to Allocate':'PO Number · Line Number · Item · Open Qty · Qty to Book';
    $('aaTemplateHelp').textContent=d?'Enter Product Name, or both PO Number and Line Number. Product Name takes precedence when supplied. Qty to Allocate is required. Inventory selects eligible batches by FEFO in Excel row order.':'Item may be blank. Open Qty is a reference snapshot; current system Remaining Qty controls booking. Qty to Book is your maximum target. Eligible partial quantities can be booked after review.';
    $('aaActionHelp').textContent=d?'This action immediately reserves eligible Inventory stock. It creates a Direct Allocation — Pending PO Link.':'Review the proposed allocation, then Save Draft or Confirm & Book.';
    submit.textContent=d?'Upload & Allocate Now':'Upload & Auto Allocate';validate();
  }
  radios.forEach(r=>r.addEventListener('change',()=>selectMode(r.value,true)));
  [minimum,distribution].forEach(e=>e.addEventListener('input',validate));
  file.addEventListener('change',()=>{$('aaItemChoices').replaceChildren();$('aaItemChoices').hidden=true;validate();});
  function showErrors(result){
    const box=$('aaItemChoices');box.replaceChildren();
    for(const error of result.errors||[]){if(!error.choices?.length)continue;
      const label=document.createElement('label');label.className='aa-item-resolution';label.textContent=`Row ${error.row}: choose the correct Item`;
      const select=document.createElement('select');select.dataset.row=error.row;select.append(new Option('Select Item…',''));
      error.choices.forEach(c=>select.append(new Option(c.label,c.id)));select.addEventListener('change',validate);label.append(select);box.append(label);}
    box.hidden=!box.children.length;
  }
  form.addEventListener('submit',async event=>{
    event.preventDefault();if(!validate())return;
    const message=$('aaUploadMessage');message.hidden=true;busy=true;submit.disabled=true;radios.forEach(r=>r.disabled=true);
    submit.textContent=direct()?'Reserving Inventory…':'Preparing Allocation…';
    try{
      if(!storage)throw new Error('Session storage is unavailable. Enable browser storage and try again.');
      const payload=new FormData(form);payload.set('allocation_mode',mode);
      if(direct()){
        payload.delete('minimum_coverage');payload.delete('distribution_percent');
        const token=storage.getItem(tokenKey)||config.direct_token;storage.setItem(tokenKey,token);payload.set('submission_token',token);
        const choices={};$('aaItemChoices').querySelectorAll('select').forEach(s=>{if(s.value)choices[s.dataset.row]=s.value;});payload.set('item_choices',JSON.stringify(choices));
      }else if(config.draft_id){payload.set('draft_id',config.draft_id);payload.set('version',String(config.version));}
      const response=await fetch(direct()?config.direct_url:config.upload_url,{method:'POST',body:payload,credentials:'same-origin',cache:'no-store',redirect:'error',headers:{Accept:'application/json','X-Requested-With':'XMLHttpRequest','X-CSRFToken':document.querySelector('meta[name="csrf-token"]')?.content||''}});
      if(!response.headers.get('Content-Type')?.includes('application/json'))throw new Error(`Upload could not be completed (${response.status}). Check your access and session.`);
      const result=await response.json();
      if(!response.ok||!result.ok){showErrors(result);throw new Error([result.message,...(result.errors||[]).map(r=>`Row ${r.row}: ${r.message}`)].filter(Boolean).join('\n'));}
      if(direct()){storage.removeItem(tokenKey);location.assign(result.view_url);return;}
      const key=`auto-allocation:0159:${config.actor}`;
      const state={ids:result.ids.map(String),entries:result.entries||{},manual_quantities:result.context.manual_quantities,filters:result.context,pendingFilters:null,session_token:result.session_token,version:result.version??null,draft_id:result.draft_id??null,page:1,initialHandled:true};
      storage.setItem(key,JSON.stringify(state));
      if(storage.getItem(key)!==JSON.stringify(state))throw new Error('The allocation could not be retained in this browser. Enable session storage and try again.');
      location.assign(result.proposal?.summary?.invalid?config.create_url:config.review_url);
    }catch(error){message.textContent=error.message;message.dataset.error='true';message.hidden=false;}
    finally{busy=false;radios.forEach(r=>r.disabled=false);submit.textContent=direct()?'Upload & Allocate Now':'Upload & Auto Allocate';validate();}
  });
  const saved=config.draft_id?'SALES_PO_REFERENCE':storage?.getItem(modeKey);
  selectMode(['SALES_PO_REFERENCE','DIRECT_ENTRY'].includes(saved)?saved:'');
})();

/* Healthcare: nested Excel entry into the shared Auto Allocation workspace. */
(() => {
  'use strict';
  const configNode=document.getElementById('aaUploadConfig');
  if(!configNode)return;
  const config=JSON.parse(configNode.textContent);
  if(config.workspace!=='healthcare'||document.body.dataset.workspace==='life')return;
  const $=id=>document.getElementById(id), form=$('aaUploadForm'), submit=$('aaUploadSubmit');
  const minimum=$('aaUploadMinimum'), distribution=$('aaUploadDistribution'), file=$('aaUploadFile');
  let busy=false;
  function percent(input){const value=input.value.trim();if(!value)return null;if(!/^[0-9]{1,3}(?:\.[0-9]{1,2})?$/.test(value))return NaN;const n=Number(value);return n>0&&n<=100?n:NaN;}
  function validate(){
    const min=percent(minimum),dist=percent(distribution);
    const invalidMin=Number.isNaN(min), invalidDist=Number.isNaN(dist);
    minimum.setAttribute('aria-invalid',String(invalidMin));distribution.setAttribute('aria-invalid',String(invalidDist));
    let message=min===null&&dist===null?'Enter Minimum PO Coverage (%) or Distribution (%), or both, before uploading.':invalidMin||invalidDist?'Enter a percentage greater than 0 and up to 100, with at most two decimal places.':min!==null&&dist!==null&&dist<min?config.percentage_order_warning:'';
    if(!message&&file.files.length&&!file.files[0].name.toLowerCase().endsWith('.xlsx'))message='Choose an XLSX file made with the five-column Auto Allocation Booking template.';
    $('aaUploadValidation').textContent=message;
    submit.disabled=busy||Boolean(message)||(!file.files.length&&!config.draft_id);
    return !submit.disabled;
  }
  [minimum,distribution,file].forEach(input=>input.addEventListener('input',validate));file.addEventListener('change',validate);
  form.addEventListener('submit',async event=>{
    event.preventDefault();if(!validate())return;
    const message=$('aaUploadMessage');message.hidden=true;busy=true;submit.disabled=true;submit.textContent='Preparing Allocation…';
    try{
      const storage=window.ApexWorkspaceStorage?.session;
      if(!storage)throw new Error('Session storage is unavailable. Enable browser storage and try again.');
      const payload=new FormData(form);
      if(config.draft_id){payload.set('draft_id',config.draft_id);payload.set('version',String(config.version));}
      const response=await fetch(config.upload_url,{method:'POST',body:payload,credentials:'same-origin',cache:'no-store',redirect:'error',headers:{'Accept':'application/json','X-Requested-With':'XMLHttpRequest','X-CSRFToken':document.querySelector('meta[name="csrf-token"]')?.content||''}});
      if(!response.headers.get('Content-Type')?.includes('application/json'))throw new Error(`Upload could not be completed (${response.status}). Check your session and try again.`);
      const result=await response.json();
      if(!response.ok||!result.ok)throw new Error([result.message,...(result.errors||[]).map(row=>`Row ${row.row}: ${row.message}`)].filter(Boolean).join('\n'));
      const key=`auto-allocation:0159:${config.actor}`;
      const state={ids:result.ids.map(String),entries:result.entries||{},manual_quantities:result.context.manual_quantities,filters:result.context,pendingFilters:null,session_token:result.session_token,version:result.version??null,draft_id:result.draft_id??null,page:1,initialHandled:true};
      storage.setItem(key,JSON.stringify(state));
      if(storage.getItem(key)!==JSON.stringify(state))throw new Error('The allocation could not be retained in this browser. Enable session storage and try again.');
      location.assign(result.proposal?.summary?.invalid?config.create_url:config.review_url);
    }catch(error){message.textContent=error.message;message.dataset.error='true';message.hidden=false;}
    finally{busy=false;submit.textContent='Upload & Auto Allocate';validate();}
  });
  validate();
})();

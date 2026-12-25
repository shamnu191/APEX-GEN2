(() => {
 'use strict';
 const form=document.getElementById('newProductForm'),box=document.getElementById('newProductDocuments');
 if(!form||!box)return;
 let busy=false;
 const status=document.createElement('div');status.setAttribute('role','status');box.append(status);
 form.addEventListener('submit',async e=>{
   const files=Array.from(form.querySelectorAll('[data-product-file]')).filter(x=>x.files?.length).map(x=>[x.dataset.productFile,x.files[0]]);
   if(!files.length&&!busy)return;
   e.preventDefault();if(busy)return;
   const body=new FormData(form);
   busy=true;status.textContent='Saving item…';
   try{
     const response=await fetch(form.action||location.href,{method:'POST',body,credentials:'same-origin',
         headers:{'X-Item-Attachments':'save','X-Requested-With':'XMLHttpRequest'}});
     const result=await response.json();
     if(!result.ok||!result.id)throw Error(result.message||'Check whether the item was saved before retrying.');
     const notice=document.createElement('strong'),go=document.createElement('a');
     notice.textContent=result.reference+' saved';go.className='btn btn-secondary';go.textContent='Open item';go.href=result.url;
     const area=document.createElement('section');area.className='ev-panel';
     form.replaceChildren(notice,status,area,go);
     const api=window.ApexRecordDocuments.forRecord('products',result.id);
     const messages=[];
     for(const [field,file] of files){
       try{
         const info=await api.list(),slot=info.slots.find(x=>x.field===field);
         if(!slot?.upload)throw Error('Check upload access and Document Storage Settings.');
         status.replaceChildren();
         await window.ApexEvidence.upload(status,api,slot,file,crypto.randomUUID());
       }catch(err){messages.push(file.name+' · '+err.message)}
     }
     status.textContent=messages.length?messages.join(' · ')+' Review the saved files below.':'Attachments verified.';
     window.ApexEvidence.saved(area,'products',result.id);
   }catch(err){
     status.textContent=err instanceof SyntaxError?'Check Item Master before retrying. The save outcome is unknown.':err.message;
     busy=false;
   }
 },true);
})();

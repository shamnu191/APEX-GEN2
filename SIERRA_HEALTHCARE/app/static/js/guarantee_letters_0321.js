/* Healthcare GL: IDs stay strings; issue evidence never reserves browser stock. */
(()=>{'use strict';
const root=document.getElementById('glWorkspace');if(!root)return;
const $=id=>document.getElementById(id),base=root.dataset.glBase,mode=root.dataset.glMode;
const csrf=document.querySelector('meta[name="csrf-token"]')?.content||'';
const MAX=9223372036854775807n;
let step=1,po=null,lines=new Map(),review=null,busy=false,pending=null,linkId=null,parentReview=null;
let poQuery='',lineQuery='',batchQuery='',batchPage=1,batchSize=10,previewSequence=0;
const err=(error,popup=false)=>{const box=$(popup?'glPopupError':'glError');box.textContent=error.message||String(error);box.hidden=false;};
const clearError=()=>{for(const id of ['glError','glPopupError']){const e=$(id);if(e){e.hidden=true;e.textContent='';}}};
const node=(tag,text,cls)=>{const n=document.createElement(tag);if(text!==undefined&&text!==null)n.textContent=String(text);if(cls)n.className=cls;return n;};
const qty=(raw,zero=false)=>{const value=String(raw??'').trim();if(!/^[0-9]+$/.test(value))throw Error('Enter positive whole-unit quantities.');const n=BigInt(value);if(n>MAX||n<(zero?0n:1n))throw Error('Enter a positive whole-unit quantity within the supported range.');return n;};
const sumBatches=line=>[...line.batches.values()].reduce((total,b)=>total+BigInt(b.quantity||0),0n);
const format=value=>{try{return BigInt(value??0).toLocaleString();}catch(_){return String(value??'');}};
const guard=fn=>(...args)=>Promise.resolve().then(()=>fn(...args)).catch(error=>err(error));
const key=()=>crypto.randomUUID();
async function api(path,data){
 const response=await fetch(path.startsWith('/')?path:base+path,{method:data?'POST':'GET',credentials:'same-origin',headers:{Accept:'application/json',...(data?{'Content-Type':'application/json','X-CSRFToken':csrf}:{})},body:data?JSON.stringify(data):undefined});
 let value;try{value=await response.json();}catch(_){throw Error('The server response was not confirmed. Retry Confirm to recover the same request.');}
 if(!response.ok||value.ok===false){const error=Error(value.message||'The action could not be completed.');error.notApplied=value.not_applied===true;error.status=response.status;throw error;}
 return value;
}
function pager(id,data,load){
 const parent=$(id);parent.replaceChildren();
 for(const [text,page,disabled] of [['Prev',data.page-1,data.page<=1],['Next',data.page+1,data.page>=data.pages]]){
  const b=node('button',text,'btn btn-ghost');b.type='button';b.id=id+'-'+text.toLowerCase();b.disabled=disabled;b.onclick=guard(()=>load(page,data.per_page));parent.append(b);
  if(text==='Prev')parent.append(node('span',`${data.page} / ${data.pages} · ${data.total} records`));
 }
 const label=node('label','Rows','gl-page-size'),input=node('input');input.id=id+'-size';input.type='number';input.min='1';input.max='100';input.value=String(data.per_page);input.setAttribute('aria-label','Records per page');
 input.onkeydown=event=>{if(event.key==='Enter'){event.preventDefault();const size=Number(input.value);if(!Number.isInteger(size)||size<1||size>100){err(Error('Enter 1–100 records per page.'));return;}guard(()=>load(1,size))();}};label.append(input);parent.append(label);
}
function selection(){
 if(!po)throw Error('Select a Sales PO.');
 if(!lines.size)throw Error('Select at least one PO line.');
 return {po_id:po.id,lines:[...lines.values()].map(line=>({po_line_id:line.id,quantity:qty(line.quantity).toString(),batches:[...line.batches.values()].map(batch=>({inventory_id:batch.id,quantity:qty(batch.quantity).toString()}))}))};
}
function showStep(value){
 step=value;clearError();
 for(let n=1;n<=4;n++){$('glStep'+n).hidden=n!==step;const label=$('glStepLabel'+n);if(n===step)label.setAttribute('aria-current','step');else label.removeAttribute('aria-current');}
 $('glPrevious').hidden=step===1;$('glNext').hidden=step===4;$('glCompleted').hidden=step!==4;
 $('glSelectionSummary').textContent=po?`PO ${po.po_number} · ${lines.size} selected lines`:'';
}
async function loadPOs(page=1,size=10){
 const data=await api('orders?'+new URLSearchParams({q:poQuery,page:String(page),per_page:String(size)}));$('glPOChoices').replaceChildren();
 for(const row of data.rows){const button=node('button','PO '+row.po_number,'gl-po-choice');button.id='glPO-'+row.id;button.type='button';button.setAttribute('aria-pressed',String(po?.id===row.id));
  button.onclick=()=>{if(po?.id!==row.id){po=row;lines.clear();review=null;}for(const b of $('glPOChoices').children)b.setAttribute('aria-pressed',String(b===button));$('glSelectionSummary').textContent='PO '+row.po_number;};$('glPOChoices').append(button);}
 if(!data.rows.length)$('glPOChoices').append(node('p','No eligible Sales POs match your search.','wf-note'));
 pager('glPOPager',data,loadPOs);
}
async function loadLines(page=1,size=10){
 const data=await api('orders/'+encodeURIComponent(po.id)+'/lines?'+new URLSearchParams({q:lineQuery,page:String(page),per_page:String(size)}));const body=$('glLineRows');body.replaceChildren();
 for(const row of data.rows){const tr=node('tr');tr.id='glLine-'+row.id;const check=node('input');check.type='checkbox';check.id='glLineSelect-'+row.id;check.checked=lines.has(row.id);check.setAttribute('aria-label','Select PO line '+row.line_number);check.disabled=BigInt(row.available_to_book)<=0n;
  const input=node('input');input.id='glLineQuantity-'+row.id;input.type='text';input.inputMode='numeric';input.pattern='[0-9]+';input.className='gl-quantity';input.value=lines.get(row.id)?.quantity||'';input.disabled=!check.checked;input.setAttribute('aria-label','GL Quantity for PO line '+row.line_number);
  check.onchange=()=>{review=null;input.disabled=!check.checked;if(check.checked){input.value=input.value||row.available_to_book;lines.set(row.id,{...row,quantity:input.value,batches:new Map()});}else lines.delete(row.id);$('glSelectionSummary').textContent=`PO ${po.po_number} · ${lines.size} selected lines`;};
  input.oninput=()=>{const saved=lines.get(row.id);if(saved){saved.quantity=input.value;review=null;}};
  const cell=node('td');cell.append(check);tr.append(cell,node('td',row.line_number));const item=node('td');item.append(node('strong',row.item_name),node('small',row.item_code));tr.append(item,node('td',format(row.available_to_book),'num'));const q=node('td',null,'num');q.append(input);tr.append(q);body.append(tr);
 }
 pager('glLinePager',data,loadLines);
}
function batchLineOptions(){const select=$('glBatchLine'),old=select.value;select.replaceChildren();for(const line of lines.values()){const option=node('option',`${line.line_number} · ${line.item_name}`);option.value=line.id;select.append(option);}if(lines.has(old))select.value=old;}
function selectedBatches(){
 const target=$('glSelectedBatches');target.replaceChildren();
 for(const line of lines.values())for(const batch of line.batches.values()){
  const row=node('div',`${line.line_number} · ${batch.batch} · ${batch.mfg_date} / ${batch.exp_date} · ${format(batch.quantity)}`,'gl-toolbar');row.id='glChosen-'+line.id+'-'+batch.id;
  const remove=node('button','Remove','btn btn-ghost');remove.type='button';remove.id='glRemoveBatch-'+line.id+'-'+batch.id;remove.onclick=guard(async()=>{line.batches.delete(batch.id);review=null;await loadBatches(batchPage,batchSize);});row.append(remove);target.append(row);
 }
 const line=lines.get($('glBatchLine').value);if(line)$('glBatchBalance').textContent=`Selected ${format(sumBatches(line))} / ${format(line.quantity)}`;
}
async function loadBatches(page=1,size=10){
 const line=lines.get($('glBatchLine').value);if(!line)return;
 const requested=line.id;const data=await api('lines/'+encodeURIComponent(line.id)+'/batches?'+new URLSearchParams({q:batchQuery,page:String(page),per_page:String(size)}));
 if($('glBatchLine').value!==requested)return;
 batchPage=data.page;batchSize=data.per_page;const body=$('glBatchRows');body.replaceChildren();
 for(const batch of data.rows){
  const other=[...lines.values()].filter(l=>l.id!==line.id&&l.item_id===line.item_id).reduce((total,l)=>total+[...l.batches.values()].filter(b=>b.batch===batch.batch&&b.mfg_date===batch.mfg_date&&b.exp_date===batch.exp_date).reduce((n,b)=>n+BigInt(b.quantity),0n),0n);
  const eligible=BigInt(batch.available_qty)>other?BigInt(batch.available_qty)-other:0n;
  const tr=node('tr');tr.id='glBatch-'+line.id+'-'+batch.id;tr.append(node('td',batch.batch),node('td',batch.mfg_date),node('td',batch.exp_date),node('td',format(eligible),'num'));
  const input=node('input');input.id='glBatchQuantity-'+line.id+'-'+batch.id;input.type='text';input.inputMode='numeric';input.pattern='[0-9]*';input.className='gl-quantity';input.value=line.batches.get(batch.id)?.quantity||'';input.placeholder='0';input.setAttribute('aria-label','Selected quantity for batch '+batch.batch);
  input.oninput=()=>{review=null;input.setCustomValidity('');try{const amount=input.value.trim()?qty(input.value,true):0n;if(amount>eligible)throw Error('Selected quantity exceeds current eligible stock.');if(amount===0n)line.batches.delete(batch.id);else line.batches.set(batch.id,{...batch,quantity:amount.toString()});selectedBatches();}catch(error){input.setCustomValidity(error.message);}};
  const cell=node('td',null,'num');cell.append(input);tr.append(cell,node('td',batch.position_count));body.append(tr);
 }
 pager('glBatchPager',data,loadBatches);selectedBatches();
}
function reviewTable(data){
 const target=$('glReviewContent');target.replaceChildren();target.append(node('h2','PO '+data.po_number,'gl-review-head'),node('p','To: '+data.recipient+' · Attention: '+data.attention,'gl-recipient'));
 const wrap=node('div',null,'wf-scroll'),table=node('table',null,'wf-table gl-lines');table.id='glReviewTable';const head=node('thead'),hr=node('tr');
 for(const title of ['Item description','MFG date','EXP date','Batch no.','Qty','PO line','PO number'])hr.append(node('th',title));head.append(hr);table.append(head);const body=node('tbody');
 for(const row of data.lines){const tr=node('tr');tr.id='glReview-'+row.po_line_id+'-'+row.inventory_id;for(const value of [row.item_name,row.mfg_date,row.exp_date,row.batch,format(row.quantity),row.line_number,data.po_number])tr.append(node('td',value));body.append(tr);}table.append(body);wrap.append(table);target.append(wrap);
}
function popupDateRule(){
 const has=!!$('glASNNumber').value.trim(),enabled=has&&!$('glASNNumber').disabled;
 $('glASNStatus').disabled=!enabled;$('glDeliveryDate').disabled=!enabled;
 const approved=enabled&&$('glASNStatus').value==='Approved';$('glDeliveryDate').required=approved;
 $('glDateTitle').textContent=approved?'Delivery Date · Required':'Delivery Date · Optional';
 if(!has)$('glDeliveryDate').setCustomValidity('');
}
function resetParentReview(){parentReview=null;$('glExistingReview').hidden=true;$('glExistingConfirm').checked=false;}
function openPopup(id=null,proforma=''){
 linkId=id;clearError();resetParentReview();$('glCompletionTitle').textContent=id?'Add ASN':'Complete GL';$('glASNNumber').required=!!id;$('glASNOptional').textContent=id?'Required':'Optional';
 if(!pending){$('glASNNumber').value='';$('glProforma').value=proforma;$('glASNStatus').value='New';$('glDeliveryDate').value='';}
 popupDateRule();const popup=$('glCompletion');if(typeof popup.showModal==='function')popup.showModal();else popup.setAttribute('open','');
 $('glProforma').focus();
}
function closePopup(){if(busy)return;const popup=$('glCompletion');if(typeof popup.close==='function')popup.close();else popup.removeAttribute('open');}
function completionValues(){
 return {asn_number:$('glASNNumber').value.trim(),proforma_number:$('glProforma').value.trim(),status:$('glASNStatus').value,delivery_date:$('glDeliveryDate').value};
}
function parentReviewView(data){
 parentReview=data;$('glExistingReview').hidden=false;$('glExistingConfirm').checked=false;const target=$('glExistingDetails');target.replaceChildren();target.append(node('p',`ASN ${data.asn_number} · ${data.status} · ${data.delivery_date||'Not scheduled'} · ${data.proforma_number||'No proforma'}`));
 const prior=node('ul');prior.id='glExistingLines';for(const line of data.existing_lines)prior.append(node('li',`Saved PO ${line.po_number} / ${line.line_number} · ${format(line.quantity)}`));
 const added=node('ul');added.id='glAdditionalLines';for(const line of data.new_lines)added.append(node('li',`Add line ${line.line_number} · ${line.batch} · ${format(line.quantity)}`));target.append(prior,added);
}
function setBusy(value){busy=value;$('glConfirm').disabled=value;$('glPopupCancel').disabled=value;$('glPopupClose').disabled=value;}
async function confirmed(){
 if(busy)return;clearError();
 if(!pending&&!$('glCompletionForm').reportValidity())return;
 setBusy(true);
 try{
  if(!pending){
   const metadata=completionValues();const content=linkId?metadata:{...selection(),...metadata,review_token:review?.review_token};
   if(metadata.asn_number){
    if(parentReview){if(!$('glExistingConfirm').checked)throw Error('Review and confirm the additional lines for this existing ASN.');content.existing_asn_review_token=parentReview.review_token;}
    else{const checked=await api(linkId?linkId+'/asn-review':'asn-review',content);if(checked.existing){parentReviewView(checked);return;}}
   }
   pending={path:linkId?linkId+'/add-asn':'create',body:{...content,request_key:key()}};
  }
  const response=await api(pending.path,pending.body);pending=null;
  const id=response.result.id;window.location.assign(base+encodeURIComponent(id));
 }catch(error){if(error.notApplied){pending=null;resetParentReview();}err(error,true);}
 finally{setBusy(false);}
}
$('glCompletionForm').addEventListener('submit',event=>{event.preventDefault();confirmed();});
$('glPopupCancel').onclick=closePopup;$('glPopupClose').onclick=closePopup;
for(const id of ['glASNNumber','glASNStatus','glDeliveryDate','glProforma'])$(id).addEventListener('input',()=>{if(!pending){resetParentReview();popupDateRule();}else err(Error('The previous save is awaiting confirmation. Retry Confirm using its original values.'),true);});
root.addEventListener('click',guard(async event=>{
 const add=event.target.closest('[data-gl-add]');if(add){openPopup(add.dataset.glAdd,add.dataset.proforma||'');return;}
 const card=event.target.closest('[data-gl-select]');if(card){
  const sequence=++previewSequence;const response=await fetch(base+encodeURIComponent(card.dataset.glSelect)+'/preview',{credentials:'same-origin',headers:{'X-APEX-Preview':'1'}});if(!response.ok)throw Error('This GL is no longer available in your authorized scope.');const html=await response.text();if(sequence!==previewSequence)return;
  $('glPreview').innerHTML=html;for(const c of root.querySelectorAll('[data-gl-select]'))c.setAttribute('aria-pressed',String(c===card));return;
 }
 const cancel=event.target.closest('[data-gl-void]');if(cancel){const reason=window.prompt('Authorized GL void reason. Any linked ASN remains unchanged.');if(reason===null)return;await api(cancel.dataset.glVoid+'/void',{reason,request_key:key()});window.location.reload();}
}));
if(mode==='register'){$('glViewToggle').onclick=()=>{const table=$('glTableView'),show=table.hidden;table.hidden=!show;$('glCardView').hidden=show;$('glViewToggle').textContent=show?'Card view':'Table view';};const selected=new URLSearchParams(window.location.search).get('gl');if(selected)root.querySelector('[data-gl-select="'+CSS.escape(selected)+'"]')?.click();}
if(mode==='create'){
 $('glPOSearchForm').onsubmit=event=>{event.preventDefault();poQuery=$('glPOSearch').value;guard(()=>loadPOs())();};
 $('glLineSearchForm').onsubmit=event=>{event.preventDefault();lineQuery=$('glLineSearch').value;guard(()=>loadLines())();};
 $('glBatchSearchForm').onsubmit=event=>{event.preventDefault();batchQuery=$('glBatchSearch').value;guard(()=>loadBatches())();};
 $('glBatchLine').onchange=guard(async()=>{batchQuery='';$('glBatchSearch').value='';await loadBatches();});
 $('glNext').onclick=guard(async()=>{
  if(step===1){if(!po)throw Error('Select a Sales PO.');showStep(2);await loadLines();}
  else if(step===2){selection();for(const line of lines.values())if(qty(line.quantity)>BigInt(line.available_to_book))throw Error('A GL quantity exceeds its PO line capacity.');batchLineOptions();showStep(3);await loadBatches();}
  else if(step===3){if(root.querySelector('#glBatchRows input:invalid'))throw Error('Correct the selected batch quantities.');const payload=selection();for(const line of lines.values())if(sumBatches(line)!==qty(line.quantity))throw Error('Batch quantities must equal the GL quantity for every selected PO line.');review=await api('review',payload);reviewTable(review);showStep(4);}
 });
 $('glPrevious').onclick=()=>{review=null;showStep(Math.max(1,step-1));};
 $('glCompleted').onclick=()=>{if(!review){err(Error('Review the selected GL before completion.'));return;}openPopup();};
 $('glProposeFEFO').onclick=guard(async()=>{const proposed=await api('propose',selection());for(const row of proposed.lines){const line=lines.get(row.po_line_id);line.batches=new Map(row.batches.map(batch=>[batch.id,batch]));}review=null;await loadBatches();const short=proposed.lines.filter(row=>BigInt(row.shortage)>0n);if(short.length)err(Error(short.map(row=>'PO line '+lines.get(row.po_line_id).line_number+': shortage '+format(row.shortage)).join('\n')));});
 showStep(1);guard(()=>loadPOs())();
}
})();

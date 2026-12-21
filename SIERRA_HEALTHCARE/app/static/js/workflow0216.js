(() => {'use strict';
const root=document.querySelector('[data-workflow]');if(!root)return;
const $=id=>document.getElementById(id),mode=root.dataset.workflow,csrf=document.querySelector('meta[name="csrf-token"]')?.content;
const el=(tag,text,cls)=>{const n=document.createElement(tag);if(text!=null)n.textContent=text;if(cls)n.className=cls;return n;};
const cell=(tr,value,cls)=>{const c=el('td',null,cls);value instanceof Node?c.append(value):c.textContent=value??'—';tr.append(c);return c;};
const button=(label,fn)=>{const b=el('button',label,'btn btn-secondary');b.type='button';b.onclick=()=>run(fn);return b;};
const integer=(value,zero=false)=>{const s=String(value??'').trim();if(!/^\d+$/.test(s)||(!zero&&BigInt(s)===0n)||BigInt(s)>9223372036854775807n)throw Error('Enter a valid '+(zero?'non-negative':'positive')+' whole quantity.');return BigInt(s);};
const error=e=>{if($('wfError')){$('wfError').textContent=e.message||String(e);$('wfError').hidden=false;}};
function requestKey(){const a=crypto.getRandomValues(new Uint8Array(16));a[6]=(a[6]&15)|64;a[8]=(a[8]&63)|128;const h=[...a].map(x=>x.toString(16).padStart(2,'0')).join('');return `${h.slice(0,8)}-${h.slice(8,12)}-${h.slice(12,16)}-${h.slice(16,20)}-${h.slice(20)}`;}
let busy=false,pending=null;const key=`apex0216:${root.dataset.actor}:${mode}:${location.pathname}`;
async function api(url,data,form=false){const r=await fetch(url,{method:data?'POST':'GET',credentials:'same-origin',headers:{'Accept':'application/json',...(data?{'X-CSRFToken':csrf,...(!form?{'Content-Type':'application/json'}:{})}:{})},body:data?(form?data:JSON.stringify(data)):undefined});let v;try{v=await r.json();}catch(_){throw Error('The server response was not confirmed. Your pending request has been retained; retry it.');}if(!r.ok||v.ok===false){const e=Error(v.message||`Request failed (${r.status}).`);e.notApplied=v.not_applied===true;throw e;}return v;}
function state(){if($('wfFields'))$('wfFields').disabled=busy||!!pending;if($('wfRetry'))$('wfRetry').hidden=!pending;}
async function run(fn){if(busy)return;busy=true;state();if($('wfError'))$('wfError').hidden=true;try{await fn();}catch(e){error(e);}finally{busy=false;state();}}
function success(v){sessionStorage.removeItem(key+':draft');sessionStorage.removeItem(key+':pending');pending=null;if(v.result?.ids){location.assign(root.dataset.base+(v.result.ids.length===1?v.result.ids[0]:''));}else location.reload();}
async function sendPending(){if(!pending)return;const url=new URL(pending.url,location.origin);if(url.origin!==location.origin||!/^\/(operations\/asn-booking|inventory\/expired-stock)\//.test(url.pathname))throw Error('Invalid pending action.');try{success(await api(url,pending.data));}catch(e){if(e.notApplied){pending=null;sessionStorage.removeItem(key+':pending');}throw e;}}
async function post(url,data){if(pending)throw Error('Resolve the pending request first.');pending={url,data:{...data,request_key:requestKey()}};sessionStorage.setItem(key+':pending',JSON.stringify(pending));state();await sendPending();}
try{pending=JSON.parse(sessionStorage.getItem(key+':pending')||'null');}catch(_){}if($('wfRetry'))$('wfRetry').onclick=()=>run(sendPending);state();
if(mode==='expired'){$('clearConfirm')?.addEventListener('click',()=>run(async()=>{const lines=[];for(const tr of root.querySelectorAll('[data-clear-source]')){const input=tr.querySelector('input');if(!input.disabled&&integer(input.value,true)>0n)lines.push({allocation_id:tr.dataset.clearSource,quantity:input.value,expected_qty:tr.dataset.physical});}if(!lines.length)throw Error('Enter a quantity at an eligible location.');if(!$('clearRemarks').value.trim())throw Error('Clearance Remarks are required.');if(!$('clearVerified').checked)throw Error('Verify the physical clearance before confirming.');await post(root.dataset.action,{lines,remarks:$('clearRemarks').value,physical_clearance_verified:true});}));}
if(mode==='asn-new'){
 function addRow(saved={}){
  const id=/^[0-9a-f-]{36}$/i.test(String(saved.id||''))?saved.id:requestKey();
  const tr=el('tr'),po=el('input'),line=el('input'),qty=el('input');
  tr.id='asnDraftLine-'+id;tr.dataset.draftLineId=id;
  po.id='asnPO-'+id;line.id='asnPOLine-'+id;qty.id='asnQty-'+id;
  po.type='text';line.type='text';po.value=saved.po||'';line.value=saved.line||'';
  qty.type='number';qty.min='1';qty.step='1';qty.value=saved.qty||'';
  po.required=true;line.required=true;qty.required=true;
  po.setAttribute('aria-label','PO Number');line.setAttribute('aria-label','Line Number');qty.setAttribute('aria-label','Booked Quantity');
  cell(tr,po);cell(tr,line);const item=cell(tr,'Resolve PO / Line'),area=cell(tr,'—'),available=cell(tr,'—','num');cell(tr,qty);const actions=cell(tr,'');
  tr.lookup=async()=>{const v=await api(root.dataset.base+'lookup?'+new URLSearchParams({po_number:po.value,line_number:line.value}));item.textContent=v.line.item;area.textContent=v.line.area;available.textContent=v.line.available;tr.resolved=v.line;return v.line;};
  const lookup=button('Look Up',tr.lookup);lookup.id='asnLookup-'+id;
  const remove=button('Remove',()=>{tr.remove();if(!$('asnLines').children.length)addRow();saveDraft();});remove.id='asnRemove-'+id;
  actions.replaceChildren(lookup,remove);
  tr.read=()=>({id,po:po.value,line:line.value,qty:qty.value});
  tr.oninput=()=>{tr.resolved=null;saveDraft();};$('asnLines').append(tr);
 }
 function saveDraft(){sessionStorage.setItem(key+':draft',JSON.stringify({asn:$('asnNumber').value,proforma:$('asnProformaNumber').value,status:$('asnStatus').value,date:$('asnDate').value,lines:[...$('asnLines').children].map(tr=>tr.read())}));}
 let draft;try{draft=JSON.parse(sessionStorage.getItem(key+':draft')||'null');}catch(_){}
 if(draft){$('asnNumber').value=draft.asn||'';$('asnProformaNumber').value=draft.proforma||'';$('asnStatus').value=draft.status;$('asnDate').value=draft.date;(draft.lines||[]).forEach(addRow);}if(!$('asnLines').children.length)addRow();
 function dateRule(){const approved=$('asnStatus').value==='Approved',input=$('asnDate');input.required=approved;input.dataset.businessDate=approved?'future':'planned';$('asnDateTitle').textContent=approved?'Delivery Date *':'Delivery Date — Optional';window.ApexBusinessDates?.mount(root);input.setCustomValidity('');}
 for(const id of ['asnNumber','asnProformaNumber','asnStatus','asnDate'])$(id).oninput=()=>{$('asnProformaNumber').setCustomValidity('');dateRule();saveDraft();};
 $('asnStatus').onchange=dateRule;dateRule();
 $('asnAddLine').onclick=()=>run(()=>{addRow();saveDraft();});
 $('asnSave').onclick=()=>run(async()=>{
  const rows=[];dateRule();
  if(!$('asnDate').checkValidity()){$('asnDate').reportValidity();throw Error('Approved requires a Delivery Date after today (Saudi time).');}
  if(!$('asnNumber').value.trim())throw Error('ASN Number is required.');
  const proforma=$('asnProformaNumber').value.trim();
  if(proforma.length>200)throw Error('Proforma Number must be at most 200 characters.');
  for(const tr of $('asnLines').children){const r=tr.read();integer(r.qty);await tr.lookup();rows.push({po_number:r.po,line_number:r.line,quantity:r.qty,asn_number:$('asnNumber').value,proforma_number:proforma,status:$('asnStatus').value,delivery_date:$('asnDate').value});}
  if(!rows.length)throw Error('Add at least one PO line to this ASN.');
  await post(root.dataset.action,{rows});
 });
}
if(mode==='asn-list'){
 const queue=root.querySelector('.wf-queue'),preview=$('asnPreview'),empty=preview.innerHTML;
 let ticket=0,previewAbort=null,selected='';
 const highlight=()=>queue.querySelectorAll('[data-asn-id]').forEach(card=>{
  const active=card.dataset.asnId===selected;card.setAttribute('aria-pressed',String(active));card.classList.toggle('is-selected',active);
 });
 async function selectASN(id){
  selected=String(id);highlight();previewAbort?.abort();previewAbort=new AbortController();const epoch=++ticket;
  preview.setAttribute('aria-busy','true');
  if(window.ApexModuleLoading)preview.replaceChildren(window.ApexModuleLoading.localCard());
  try{const response=await fetch(root.dataset.preview.replace('/0/','/'+selected+'/'),{signal:previewAbort.signal,credentials:'same-origin',cache:'no-store',headers:{Accept:'text/html'}});
   if(!response.ok)throw Error('ASN preview could not be loaded.');const text=await response.text();if(epoch!==ticket)return;
   const fragment=el('template');fragment.innerHTML=text;
   if(fragment.content.querySelector('script')||fragment.content.querySelector('article')?.dataset.scheduleRecord!=='asn:'+selected)throw Error('Unexpected preview response.');
   preview.replaceChildren(fragment.content);preview.scrollTop=0;document.dispatchEvent(new Event('apex:asn-preview-ready'));
  }catch(exception){if(epoch!==ticket||exception.name==='AbortError')return;
   const message=el('div',null,'wf-error'),copy=el('p',exception.message),retry=el('button','Retry','btn btn-secondary');
   message.id='asnPreviewError';retry.id='asnPreviewRetry';retry.type='button';retry.onclick=()=>selectASN(selected);message.append(copy,retry);preview.replaceChildren(message);
  }finally{if(epoch===ticket)preview.setAttribute('aria-busy','false');}
 }
 queue.addEventListener('click',event=>{const card=event.target.closest('[data-asn-id]');if(card)void selectASN(card.dataset.asnId);});
 const registerResults=()=>window.ApexResults?.register({active:()=>root.isConnected,host:queue,prepare(doc,options={}){
  const fresh=doc.querySelector('[data-workflow="asn-list"]'),next=fresh?.querySelector('.wf-queue');
  if(!next)throw Error('ASN results were not returned.');
  return()=>{const top=queue.scrollTop,left=queue.scrollLeft;
   queue.replaceChildren(...next.childNodes);
   const filters=doc.getElementById('asnFilters');
   if(filters?.querySelector('[data-asn-selected]'))document.getElementById('asnFilters')?.dispatchEvent(new CustomEvent('apex:asn-filter-labels',{detail:filters}));
   const oldPager=root.querySelector('.pagination-row'),newPager=fresh.querySelector('.pagination-row');if(oldPager&&newPager)oldPager.replaceWith(newPager);
   if(!options.cardsOnly){++ticket;previewAbort?.abort();selected='';preview.innerHTML=empty;preview.setAttribute('aria-busy','false');}
   highlight();queue.scrollTop=top;queue.scrollLeft=left;
  };
 }});
 if(window.ApexResults)registerResults();else document.addEventListener('DOMContentLoaded',registerResults,{once:true});
}
if(mode==='asn-upload'){
 let token=null,previewToken=null;
 function showUpload(data){
  $('asnUploadRows').replaceChildren();
  for(const row of data.rows){const tr=el('tr');tr.id='asnUploadRow-'+row.row;tr.dataset.excelRow=String(row.row);[row.row,row.asn_number,row.proforma_number,[row.po_number,row.line_number].filter(Boolean).join(' / '),row.item,row.area,row.quantity,row.batch,row.mfg,row.exp,row.message].forEach(value=>cell(tr,value));if(!row.ok)tr.className='wf-error';$('asnUploadRows').append(tr);}
  $('asnUploadSummary').textContent=`${data.total} rows · ${data.asn_count} ASNs · ${data.valid?'Ready to Apply':'Correct the reported rows and upload again.'}`;
  const pager=$('asnUploadPager');pager.hidden=data.pages<=1;pager.replaceChildren();
  const navigate=page=>run(async()=>showUpload(await api(root.dataset.previewPage,{preview_token:previewToken,page})));
  function pageButton(label,page,disabled=false){const control=el('button',label,'btn btn-secondary btn-small');control.type='button';control.id='asnUploadPage-'+label.replace(/\W/g,'');control.disabled=disabled;control.onclick=()=>navigate(page);pager.append(control);}
  pageButton('First',1,data.page<=1);pageButton('Previous',data.page-1,data.page<=1);
  for(let page=Math.max(1,data.page-2);page<=Math.min(data.pages,data.page+2);page++)pageButton(String(page),page,page===data.page);
  pageButton('Next',data.page+1,data.page>=data.pages);pageButton('Last',data.pages,data.page>=data.pages);
 }
 $('asnUpload').onsubmit=event=>{event.preventDefault();const upload=new FormData(event.target);run(async()=>{token=null;previewToken=null;$('asnApply').hidden=true;const data=await api(event.target.dataset.url,upload,true);token=data.token;previewToken=data.preview_token;showUpload(data);$('asnApply').hidden=!data.valid;});};
 $('asnApply').onclick=()=>run(async()=>{if(!token)throw Error('Validate the workbook first.');await post(root.dataset.action,{token});});
}

})();


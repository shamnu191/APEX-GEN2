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
  // Mark these controls before insertion. The shared Enter adapter otherwise
  // treats a button named Lookup as an invisible list-search action.
  const lookup=el('button','Lookup','btn btn-secondary');
  lookup.type='button';lookup.id='asnLookup-'+id;lookup.dataset.enterManaged='';
  const group=el('div',null,'asn-line-lookup');
  group.append(line,lookup);cell(tr,po);cell(tr,group);
  const item=cell(tr,'—'),area=cell(tr,'—'),available=cell(tr,'—','num');
  item.id='asnLookupResult-'+id;item.setAttribute('aria-live','polite');
  item.setAttribute('aria-atomic','true');item.dataset.dateRaw='';
  lookup.setAttribute('aria-controls',item.id);
  cell(tr,qty);
  const remove=button('Remove',()=>{tr.remove();if(!$('asnLines').children.length)addRow();saveDraft();});
  remove.id='asnRemove-'+id;cell(tr,remove);
  tr.read=()=>({id,po:po.value,line:line.value,qty:qty.value});

  let revision=0,lastPO=po.value,lastLine=line.value;
  const ready=()=>!!(po.value.trim()&&line.value.trim());
  function clearResult(){
   tr.resolved=null;item.textContent=area.textContent=available.textContent='—';
   item.classList.remove('asn-line-error');
  }
  function invalidate(){
   if(lastPO===po.value&&lastLine===line.value)return;
   lastPO=po.value;lastLine=line.value;revision++;
   clearResult();lookup.disabled=!ready();lookup.removeAttribute('aria-busy');
  }
  function message(text){
   item.textContent=text;item.classList.add('asn-line-error');
  }
  tr.lookup=async()=>{
   invalidate();clearResult();
   if(!ready()){message('Enter both PO Number and Line Number.');return null;}
   const ticket=++revision,number=po.value.trim(),position=line.value.trim();
   const current=()=>ticket===revision&&tr.isConnected&&number===po.value.trim()&&position===line.value.trim();
   lookup.disabled=true;lookup.setAttribute('aria-busy','true');item.textContent='Looking up…';
   try{
    const query=new URLSearchParams({po_number:number,line_number:position});
    const {line:result}=await api(root.dataset.base+'lookup?'+query);
    if(!current())return null;
    if(!result||String(result.po_number).trim()!==number||String(result.line_number).trim()!==position){
     message('This PO line is unavailable. Check the PO and line numbers.');return null;
    }
    if(result.item_name!=null){
     item.replaceChildren(el('span',result.item_name),el('small','Item Code · '+(result.item_code||'—')));
    }else item.textContent=result.item||'—';
    area.textContent=result.area||'—';
    available.textContent=result.remaining_qty??result.available;
    if(String(available.textContent)==='0')item.append(el('small','No remaining quantity available to book.','asn-line-error'));
    tr.resolved=result;
    return result;
   }catch(e){
    if(current())message(e.notApplied?e.message:'Unable to look up this PO line. Check your connection and try again.');
    return null;
   }finally{
    if(ticket===revision){lookup.disabled=!ready();lookup.removeAttribute('aria-busy');}
   }
  };
  function lookupRow(){
   if(busy||pending||lookup.hasAttribute('aria-busy'))return;
   void tr.lookup();
  }
  lookup.disabled=!ready();lookup.onclick=lookupRow;
  for(const input of [po,line]){
   input.dataset.enterManaged='';input.enterKeyHint='search';
   input.addEventListener('input',invalidate);
   input.addEventListener('change',invalidate);
   input.addEventListener('keydown',e=>{
    if(e.key!=='Enter'||e.isComposing||e.keyCode===229)return;
    e.preventDefault();e.stopPropagation();
    if(!e.repeat)lookupRow();
   });
   input.addEventListener('beforeinput',e=>{
    if(e.isComposing||!['insertLineBreak','insertParagraph'].includes(e.inputType))return;
    e.preventDefault();lookupRow();
   });
  }
  tr.oninput=saveDraft;$('asnLines').append(tr);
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
  for(const tr of $('asnLines').children){const r=tr.read();integer(r.qty);if(!await tr.lookup())return;rows.push({po_number:r.po,line_number:r.line,quantity:r.qty,asn_number:$('asnNumber').value,proforma_number:proforma,status:$('asnStatus').value,delivery_date:$('asnDate').value});}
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
 const requestedASN=new URLSearchParams(location.search).get('exact_asn');
 if(requestedASN && [...queue.querySelectorAll('[data-asn-id]')].some(card=>card.dataset.asnId===requestedASN))void selectASN(requestedASN);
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
 const ack=$('asnClosureAck'),apply=$('asnApply'),notice=$('asnClosureReview');
 const labels={create:'Created',update:'Updated',unchanged:'Unchanged',error:'Error'};
 const dateCell=v=>v?String(v).split('-').reverse().join('-'):'—';
 const delta=(from,to)=>from===to?to??'—':(from??'—')+' → '+(to??'—');
 const reset=()=>{
  token=previewToken=null;
  apply.hidden=notice.hidden=$('asnUploadPager').hidden=true;
  ack.checked=false;apply.disabled=false;
  $('asnUploadRows').replaceChildren();$('asnUploadSummary').textContent='';
 };
 $('asnUpload').addEventListener('change',reset);
 ack.onchange=()=>{apply.disabled=!ack.checked;};
 function showUpload(data){
  $('asnUploadRows').replaceChildren();
  for(const row of data.rows){const tr=el('tr');tr.id='asnUploadRow-'+row.row;tr.dataset.excelRow=String(row.row);[row.row,row.asn_number,labels[row.action],delta(row.previous_status,row.status),
    delta(dateCell(row.previous_date),dateCell(row.delivery_date)),delta(row.previous_allocated,row.allocated),
    row.release_stock||row.release_po?'Stock '+row.release_stock+' · PO '+row.release_po:'—',row.reason||'—',
    delta(row.previous_proforma_number,row.proforma_number),[row.po_number,row.line_number].filter(Boolean).join(' / '),row.item,row.area,row.quantity,row.batch,dateCell(row.mfg),dateCell(row.exp),row.message].forEach(value=>cell(tr,value));if(!row.ok)tr.className='wf-error';$('asnUploadRows').append(tr);}
  const counts=Object.keys(labels).map(k=>labels[k]+' '+(data.counts?.[k]??0)).join(' · ');
  $('asnUploadSummary').textContent=data.total+' rows · '+data.asn_count+(data.asn_count===1?' ASN · ':' ASNs · ')+counts+' · '+
    (data.valid?'Before → after. Allocation and release totals are per ASN.':'Correct the reported rows and upload again.');
  const pager=$('asnUploadPager');pager.hidden=data.pages<=1;pager.replaceChildren();
  const navigate=page=>run(async()=>showUpload(await api(root.dataset.previewPage,{preview_token:previewToken,page})));
  function pageButton(label,page,disabled=false){const control=el('button',label,'btn btn-secondary btn-small');control.type='button';control.id='asnUploadPage-'+label.replace(/\W/g,'');control.disabled=disabled;control.onclick=()=>navigate(page);pager.append(control);}
  pageButton('First',1,data.page<=1);pageButton('Previous',data.page-1,data.page<=1);
  for(let page=Math.max(1,data.page-2);page<=Math.min(data.pages,data.page+2);page++)pageButton(String(page),page,page===data.page);
  pageButton('Next',data.page+1,data.page>=data.pages);pageButton('Last',data.pages,data.page>=data.pages);
 }
 $('asnUpload').onsubmit=event=>{event.preventDefault();const upload=new FormData(event.target);run(async()=>{reset();const data=await api(event.target.dataset.url,upload,true);token=data.token;previewToken=data.preview_token;showUpload(data);apply.hidden=!data.valid;
    notice.hidden=!data.valid||!data.closures;apply.disabled=!notice.hidden;
    apply.textContent=data.closures?'Apply Import and Close '+data.closures+' ASN(s)':'Apply Validated Import';});};
 $('asnApply').onclick=()=>run(async()=>{if(!token)throw Error('Validate the workbook first.');if(!notice.hidden&&!ack.checked)return;await post(root.dataset.action,{token,confirm_closures:ack.checked});});
}

})();


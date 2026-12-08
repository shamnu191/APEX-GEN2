(() => {
  'use strict';
  const page=document.getElementById('invoiceBulkPage');if(!page)return;
  const $=id=>document.getElementById(id),tbody=$('invoiceBulkRows'),addRows=$('bulkAddRows'),resolve=$('invoiceBulkResolve'),save=$('invoiceBulkSave'),clear=$('invoiceBulkClear'),state=$('invoiceBulkState'),error=$('invoiceBulkError'),errorsBox=$('invoiceBulkErrors');
  const invoiceCount=$('bulkInvoiceCount'),lineCount=$('bulkLineCount'),totalValue=$('bulkTotalValue'),groupsBox=$('invoiceBulkGroups'),commonDate=$('invoiceBulkCommonDate'),applyDate=$('invoiceBulkApplyDate');
  const csrf=document.querySelector('meta[name="csrf-token"]')?.content||'',moneyHidden=page.dataset.moneyHidden==='1',reconcileAdmin=page.dataset.reconcileAdmin==='1';
  let lastResolvedEntries=[],rowSequence=0,saving=false;
  const rows=()=>[...tbody.querySelectorAll('[data-bulk-row]')],field=(row,key)=>row.querySelector('[data-key="'+key+'"]');
  const esc=value=>String(value??'').replace(/[&<>'"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;',"'":'&#39;','"':'&quot;'}[c]));
  const businessToday=()=>page.dataset.businessDate||window.ApexBusinessDates?.today()||'';
  const canonicalDate=value=>{
    if(!/^\d{4}-\d{2}-\d{2}$/.test(value||''))return '';
    const [year,month,day]=value.split('-').map(Number),actual=new Date(value+'T12:00:00Z');
    return year>0&&actual.getUTCFullYear()===year&&actual.getUTCMonth()+1===month&&actual.getUTCDate()===day?value:'';
  };
  const displayDate=value=>canonicalDate(value)?value.split('-').reverse().join('-'):'Date required';
  const invoiceKey=row=>field(row,'invoice_number').value.trim().toUpperCase();
  const setBulkStep=step=>document.querySelectorAll('[data-bulk-step]').forEach(el=>{const n=Number(el.dataset.bulkStep);el.classList.toggle('is-active',n===step);el.classList.toggle('is-complete',n<step);});
  const moneyToMilli=value=>{const m=String(value??'0').trim().match(/^(\d+)(?:\.(\d{0,3}))?$/);return m?BigInt(m[1])*1000n+BigInt((m[2]||'').padEnd(3,'0')):0n;};
  const invoiceValueMilli=(price,vat,quantity)=>{const net=moneyToMilli(price)*BigInt(quantity),rate=moneyToMilli(vat);return net+(net*rate+50000n)/100000n;};
  const formatMilli=value=>{const milli=typeof value==='bigint'?value:moneyToMilli(value);return `${(milli/1000n).toLocaleString()}.${String(milli%1000n).padStart(3,'0')}`;};
  const positive=value=>/^\d+$/.test(value)&&BigInt(value)>0n;
  const showError=message=>{error.textContent=message||'';error.hidden=!message;};
  const fetchJson=async(url,options={})=>{
    const headers={'Content-Type':'application/json',Accept:'application/json',...(csrf?{'X-CSRFToken':csrf}:{}),...(options.headers||{})};
    const response=await fetch(url,{credentials:'same-origin',cache:'no-store',...options,headers}),data=await response.json().catch(()=>({}));
    if(!response.ok||data.ok===false)throw Object.assign(new Error(data.error||'Validation failed.'),{data,status:response.status});return data;
  };
  const rowHtml=index=>{
    const identity=++rowSequence,id=key=>'invoiceBulk_'+key+'_'+identity;
    return `<tr id="invoiceBulkRow_${identity}" data-bulk-row data-resolved="0" data-date-source=""><td class="bulk-row-no">${index}</td><td><input id="${id('po_number')}" data-key="po_number" type="text" maxlength="120" autocomplete="off" aria-label="PO Number row ${index}"></td><td><input id="${id('line_number')}" data-key="line_number" type="text" maxlength="80" autocomplete="off" aria-label="PO Line row ${index}"></td><td data-item class="bulk-post-resolve"><span class="cell-secondary">Validate PO / Line</span></td><td data-remaining class="quantity-cell bulk-post-resolve">—</td><td class="bulk-post-resolve"><input id="${id('invoice_qty')}" data-key="invoice_qty" type="text" inputmode="numeric" pattern="[0-9]+" disabled placeholder="Quantity" aria-label="Invoice Quantity row ${index}"></td><td class="bulk-post-resolve"><select id="${id('invoice_mode')}" data-key="invoice_mode" disabled aria-label="Invoice classification row ${index}"><option value="NEW">New invoice (additional)</option></select></td><td class="bulk-post-resolve"><input id="${id('reconciliation_reason')}" data-key="reconciliation_reason" type="text" maxlength="2000" disabled placeholder="Required for historical" aria-label="Reconciliation reason row ${index}"></td><td class="bulk-post-resolve"><input id="${id('invoice_number')}" data-key="invoice_number" type="text" maxlength="160" disabled placeholder="Invoice Number" aria-label="Invoice Number row ${index}"></td><td class="bulk-post-resolve bulk-invoice-date"><input id="${id('invoice_date')}" data-key="invoice_date" data-business-date="invoice" type="date" lang="en-GB" max="${esc(businessToday())}" required disabled aria-label="Invoice Date row ${index}" aria-describedby="${id('date_error')}"><small id="${id('date_error')}" data-date-error class="bulk-date-error" hidden></small></td>${moneyHidden?'':'<td data-value class="quantity-cell bulk-post-resolve">—</td>'}<td data-status class="bulk-post-resolve"><span class="status-badge neutral">Draft</span></td><td><button id="${id('remove')}" class="btn btn-row-action" data-remove type="button" aria-label="Remove row ${index}">×</button></td></tr>`;
  };
  const renumber=()=>rows().forEach((row,i)=>row.querySelector('.bulk-row-no').textContent=String(i+1));
  const nonempty=row=>['po_number','line_number','invoice_qty','invoice_number'].some(key=>field(row,key).value.trim());
  function resetResolvedRow(row){
    row.dataset.resolved='0';for(const key of ['unitPrice','netUnitPrice','vatRate','operationsLineId'])row.dataset[key]='';
    row.querySelector('[data-item]').innerHTML='<span class="cell-secondary">Validate PO / Line</span>';row.querySelector('[data-remaining]').textContent='—';
    for(const key of ['invoice_qty','invoice_number','invoice_date','invoice_mode','reconciliation_reason'])field(row,key).disabled=true;
    if(row.querySelector('[data-value]'))row.querySelector('[data-value]').textContent='—';row.querySelector('[data-status]').innerHTML='<span class="status-badge neutral">Draft</span>';
  }
  function markPoDirty(row){resetResolvedRow(row);setBulkStep(1);state.textContent='PO / Line changes need Validate / Resolve';state.className='warning';refresh();}
  function setDate(row,value,source){field(row,'invoice_date').value=value;row.dataset.dateSource=source;}
  function applyModeDate(row){
    const mode=field(row,'invoice_mode').value,input=field(row,'invoice_date');field(row,'reconciliation_reason').disabled=mode!=='HISTORICAL';
    if(mode==='HISTORICAL'&&row.dataset.dateSource==='default')setDate(row,'','');
    else if(mode==='NEW'&&!input.value&&row.dataset.dateSource!=='explicit')setDate(row,businessToday(),'default');
  }
  function synchronizeDates(){
    const grouped=new Map();for(const row of rows().filter(nonempty)){const key=invoiceKey(row);if(!key)continue;if(!grouped.has(key))grouped.set(key,[]);grouped.get(key).push(row);}
    for(const members of grouped.values()){
      const chosen=members.filter(row=>row.dataset.dateSource==='explicit'&&canonicalDate(field(row,'invoice_date').value));
      const explicit=new Set(chosen.map(row=>field(row,'invoice_date').value));
      if(explicit.size===1){const value=[...explicit][0];for(const row of members)if(row.dataset.dateSource!=='explicit')setDate(row,value,'group');}
      else if(!explicit.size){const dates=new Set(members.map(row=>canonicalDate(field(row,'invoice_date').value)).filter(Boolean));if(dates.size===1)for(const row of members)if(!field(row,'invoice_date').value&&row.dataset.dateSource!=='explicit'&&(field(row,'invoice_mode').value!=='HISTORICAL'||members.some(member=>['common','group'].includes(member.dataset.dateSource))))setDate(row,[...dates][0],members.some(member=>['common','group'].includes(member.dataset.dateSource))?'group':'default');}
    }
  }
  function wireRow(row){
    field(row,'invoice_mode').addEventListener('change',()=>{applyModeDate(row);synchronizeDates();refresh();});
    field(row,'reconciliation_reason').addEventListener('input',refresh);
    for(const key of ['po_number','line_number'])field(row,key).addEventListener('input',()=>markPoDirty(row));
    field(row,'invoice_qty').addEventListener('input',()=>{updateLineValue(row);refresh();});
    field(row,'invoice_number').addEventListener('input',()=>{synchronizeDates();refresh();});
    field(row,'invoice_date').addEventListener('input',()=>{row.dataset.dateSource='explicit';synchronizeDates();refresh();});
    row.querySelector('[data-remove]').addEventListener('click',()=>{if(saving)return;row.remove();renumber();synchronizeDates();refresh();});row.addEventListener('paste',handlePaste);
  }
  function appendRows(count){const start=rows().length;for(let i=0;i<count;i++){tbody.insertAdjacentHTML('beforeend',rowHtml(start+i+1));wireRow(tbody.lastElementChild);}window.ApexBusinessDates?.mount(tbody);}
  const ensureRows=count=>{while(rows().length<count)appendRows(Math.min(10,count-rows().length));};
  function handlePaste(event){
    const target=event.target.closest('[data-key="po_number"],[data-key="line_number"]');if(!target||saving)return;
    const text=event.clipboardData?.getData('text/plain')||'';if(!text.includes('\n')&&!text.includes('\t'))return;event.preventDefault();
    const matrix=text.replace(/\r/g,'').split('\n').filter(value=>value.trim()).map(value=>value.split('\t')),startRow=rows().indexOf(target.closest('[data-bulk-row]')),startCol=target.dataset.key==='po_number'?0:1;
    ensureRows(startRow+matrix.length);const all=rows();matrix.forEach((cells,r)=>cells.forEach((value,c)=>{const key=['po_number','line_number'][startCol+c];if(key){const row=all[startRow+r];field(row,key).value=value.trim();resetResolvedRow(row);}}));
    setBulkStep(1);state.textContent='Pasted rows need Validate / Resolve';state.className='warning';refresh();
  }
  const extractResolveEntries=()=>rows().filter(nonempty).map(row=>({tr:row,row:{po_number:field(row,'po_number').value.trim(),line_number:field(row,'line_number').value.trim()}}));
  const extractSaveRows=()=>rows().filter(nonempty).map(row=>Object.fromEntries(['po_number','line_number','invoice_qty','invoice_number','invoice_date','invoice_mode','reconciliation_reason'].map(key=>[key,field(row,key).value.trim()])));
  const renderErrors=data=>{const errors=data?.errors||[];errorsBox.hidden=!errors.length;errorsBox.innerHTML=errors.length?`<strong>Validation errors</strong><ul>${errors.map(value=>`<li>Row ${esc(value.row)} — ${esc(value.message)}</li>`).join('')}</ul>`:'';};
  function updateLineValue(row){const target=row.querySelector('[data-value]');if(!target)return;const value=field(row,'invoice_qty').value.trim();target.textContent=positive(value)&&row.dataset.unitPrice?formatMilli(invoiceValueMilli(row.dataset.netUnitPrice,row.dataset.vatRate,value)):'—';}
  function refresh(){
    const active=rows().filter(nonempty),groups=new Map();let lines=0,total=0n;
    for(const row of active){
      const key=invoiceKey(row);if(!key)continue;const group=groups.get(key)||{name:field(row,'invoice_number').value.trim(),rows:[],dates:new Set(),lines:0,value:0n};group.rows.push(row);
      const value=canonicalDate(field(row,'invoice_date').value);if(value)group.dates.add(value);
      const qty=field(row,'invoice_qty').value.trim();if(row.dataset.resolved==='1'&&positive(qty)){group.lines++;lines++;if(row.dataset.unitPrice)group.value+=invoiceValueMilli(row.dataset.netUnitPrice,row.dataset.vatRate,qty);}groups.set(key,group);
    }
    let datesReady=true;
    for(const row of active){
      const group=groups.get(invoiceKey(row)),input=field(row,'invoice_date'),message=row.dataset.resolved!=='1'?'':group?.dates.size>1?'All lines of this invoice must have the same Invoice Date.':canonicalDate(input.value)&&input.value>businessToday()?'Invoice Date cannot be in the future (Saudi time).':!canonicalDate(input.value)?(field(row,'invoice_mode').value==='HISTORICAL'?'Enter the actual original Invoice Date.':'Choose a valid Invoice Date.'):'';
      input.setCustomValidity(message);input.setAttribute('aria-invalid',String(Boolean(message)));const hint=row.querySelector('[data-date-error]');hint.textContent=message;hint.hidden=!message;datesReady&&=!message;
    }
    invoiceCount.textContent=String(groups.size);lineCount.textContent=String(lines);
    groupsBox.innerHTML=[...groups.values()].map(group=>{const conflict=group.dates.size>1,value=group.dates.size===1?[...group.dates][0]:'';total+=group.value;return `<div id="invoiceBulkSummary_${group.rows[0].id}" class="invoice-bulk-group${conflict?' has-date-error':''}"><strong class="mono">${esc(group.name)}</strong><span class="bulk-summary-date">Invoice Date: ${esc(conflict?'Conflicting dates':displayDate(value))}</span><span>${group.lines} line${group.lines===1?'':'s'}</span>${moneyHidden?'':`<span>${formatMilli(group.value)}</span>`}</div>`;}).join('');if(totalValue)totalValue.textContent=formatMilli(total);
    const ready=active.length>0&&datesReady&&active.every(row=>row.dataset.resolved==='1'&&positive(field(row,'invoice_qty').value.trim())&&invoiceKey(row)&&canonicalDate(field(row,'invoice_date').value)&&field(row,'invoice_mode').value&&(field(row,'invoice_mode').value!=='HISTORICAL'||field(row,'reconciliation_reason').value.trim().length>=5));
    save.disabled=saving||!ready;applyDate.disabled=saving||!active.some(row=>row.dataset.resolved==='1');
  }
  function applyResolve(payload){
    for(const result of payload.rows||[]){
      const entry=lastResolvedEntries[Number(result.row)-1];if(!entry)continue;const row=entry.tr,bad=(result.errors||[]).length>0;
      if(bad){resetResolvedRow(row);row.querySelector('[data-status]').innerHTML='<span class="status-badge warning">Error</span>';continue;}
      row.dataset.resolved='1';row.dataset.operationsLineId=String(result.operations_line_id||'');row.dataset.unitPrice=String(result.unit_price??'');row.dataset.netUnitPrice=String(result.net_unit_price??'');row.dataset.vatRate=String(result.vat_rate??'');row.querySelector('[data-status]').innerHTML='<span class="status-badge active">Resolved</span>';
      row.querySelector('[data-item]').innerHTML=`<strong>${esc(result.item_name||'')}</strong><small class="cell-secondary table-subline mono">${esc(result.item_code||'')}${result.nupco_code?` · NUPCO ${esc(result.nupco_code)}`:''}</small>`;
      row.querySelector('[data-remaining]').textContent=Number(result.remaining_qty||0).toLocaleString()+(result.opening_id?' · Unmatched history '+Number(result.unmatched_historical_qty||0).toLocaleString():'');
      const mode=field(row,'invoice_mode'),oldMode=mode.value;mode.innerHTML=(result.opening_id?'<option value="">Choose classification</option>':'')+'<option value="NEW">New invoice (additional)</option>'+(result.opening_id&&reconcileAdmin?'<option value="HISTORICAL">Historical (already in opening)</option>':'');
      if(row.dataset.modeResolved==='1'&&[...mode.options].some(option=>option.value===oldMode))mode.value=oldMode;row.dataset.modeResolved='1';mode.disabled=false;
      for(const key of ['invoice_qty','invoice_number','invoice_date'])field(row,key).disabled=false;applyModeDate(row);updateLineValue(row);
    }
    window.ApexBusinessDates?.mount(tbody);renderErrors(payload);synchronizeDates();refresh();
  }
  async function doResolve(){
    if(saving)return;const entries=extractResolveEntries();setBulkStep(2);lastResolvedEntries=entries;showError('');if(!entries.length){showError('Enter or paste at least one PO / Line row.');return;}resolve.disabled=true;state.textContent='Resolving…';
    try{const data=await fetchJson(page.dataset.resolveUrl,{method:'POST',body:JSON.stringify({rows:entries.map(entry=>entry.row)})});page.classList.add('is-resolved');applyResolve(data);setBulkStep(3);state.textContent=`Resolved ${data.line_count||entries.length} row(s) · enter quantity, invoice number and invoice date`;state.className='success';}
    catch(problem){page.classList.add('is-resolved');applyResolve(problem.data||{});setBulkStep(2);state.textContent='Resolve found errors';state.className='error';showError(problem.message);}finally{resolve.disabled=false;}
  }
  resolve.addEventListener('click',doResolve);addRows.addEventListener('click',()=>{if(!saving)appendRows(10);});
  applyDate.addEventListener('click',()=>{if(saving)return;const value=canonicalDate(commonDate.value);commonDate.setCustomValidity(value?'':'Choose a valid common Invoice Date.');if(!commonDate.reportValidity())return;for(const row of rows().filter(nonempty))if(row.dataset.resolved==='1')setDate(row,value,'common');refresh();$('invoiceBulkDateMessage').textContent='Invoice Date applied to all resolved rows. You can change individual invoice dates below.';});
  commonDate.addEventListener('input',()=>commonDate.setCustomValidity(''));
  clear.addEventListener('click',()=>{if(saving)return;page.classList.remove('is-resolved');tbody.replaceChildren();appendRows(20);lastResolvedEntries=[];errorsBox.hidden=true;showError('');setBulkStep(1);state.textContent='Not resolved';state.className='';$('invoiceBulkDateMessage').textContent='';refresh();});
  save.addEventListener('click',async()=>{
    refresh();if(saving||save.disabled)return;const submitted=extractSaveRows();setBulkStep(4);saving=true;save.disabled=true;save.textContent='Saving all…';showError('');
    try{const data=await fetchJson(page.dataset.saveUrl,{method:'POST',body:JSON.stringify({rows:submitted})});state.textContent=data.message||'Saved.';state.className='success';location.href=data.redirect||'/invoices';}
    catch(problem){renderErrors(problem.data||{});showError(problem.message);setBulkStep(3);state.textContent='Save rejected · nothing committed';state.className='error';saving=false;save.textContent='Save All Invoices';refresh();}
  });
  commonDate.value=businessToday();window.ApexBusinessDates?.mount(page);setBulkStep(1);appendRows(20);refresh();
})();

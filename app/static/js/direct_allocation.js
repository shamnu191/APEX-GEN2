(() => {
  'use strict';
  const page = document.getElementById('directAllocationPage');
  const form = document.getElementById('directAllocationForm');
  if (!page || !form) return;
  const rowsBox = document.getElementById('directAllocationRows');
  const addButton = document.getElementById('addDirectLocation');
  const submit = document.getElementById('directAllocationSubmit');
  const warehouse = document.getElementById('directWarehouseFilter');
  const required = Number(page.dataset.requiredQty || 0);
  const totalEl = document.getElementById('directAllocTotal');
  const remainingEl = document.getElementById('directAllocRemaining');
  const messageEl = document.getElementById('directAllocMessage');
  const fmt = value => Number(value || 0).toLocaleString('en-US');
  const esc = value => String(value ?? '').replace(/[&<>'"]/g, ch => ({'&':'&amp;','<':'&lt;','>':'&gt;',"'":'&#39;','"':'&quot;'}[ch]));
  const intQty = value => /^\d+$/.test(String(value || '').trim()) ? Number(value) : 0;

  function setMessage(text, valid=false) {
    if (!messageEl) return;
    messageEl.textContent = text || '';
    messageEl.classList.toggle('is-valid', valid);
    messageEl.classList.toggle('is-invalid', Boolean(text) && !valid);
  }
  function refresh() {
    const rows = [...rowsBox.querySelectorAll('.direct-location-row')];
    const total = rows.reduce((sum,row)=>sum+intQty(row.querySelector('.direct-location-qty')?.value),0);
    const remaining = required-total;
    totalEl.textContent=fmt(total); remainingEl.textContent=fmt(remaining);
    if (!warehouse?.value) setMessage('Select a Warehouse before choosing Locations.');
    else if (!rows.length) setMessage('Add at least one Location.');
    else if (rows.some(row=>!row.querySelector('.direct-location-id')?.value)) setMessage('Choose a valid Location for every row.');
    else if (total !== required) setMessage(remaining > 0 ? `${fmt(remaining)} quantity is still unallocated.` : `Allocation exceeds the Batch Qty by ${fmt(-remaining)}.`);
    else setMessage('Allocation complete — quantities match.', true);
    if (submit) submit.disabled = !warehouse?.value || !rows.length || rows.some(row=>!row.querySelector('.direct-location-id')?.value) || total !== required;
  }
  async function lookup(input, hidden, results) {
    hidden.value='';
    const q=input.value.trim();
    if (!warehouse?.value || !q) { results.hidden=true; results.innerHTML=''; refresh(); return; }
    const params=new URLSearchParams({q,warehouse_id:warehouse.value});
    try {
      const response=await fetch(`${page.dataset.locationLookupUrl}?${params.toString()}`,{credentials:'same-origin',cache:'no-store',headers:{Accept:'application/json'}});
      const data=await response.json().catch(()=>({}));
      if(!response.ok||data.ok===false) throw new Error(data.message||'Lookup failed.');
      results.innerHTML='';
      (data.results||[]).forEach(item=>{
        const button=document.createElement('button'); button.type='button'; button.className='lookup-option';
        button.innerHTML=`<strong>${esc(item.label||'')}</strong>`;
        button.addEventListener('mousedown',event=>{event.preventDefault();hidden.value=item.id;input.value=item.label||'';results.hidden=true;refresh();});
        results.appendChild(button);
      });
      results.hidden=!results.children.length;
    } catch { results.hidden=true; }
  }
  function wireRow(row) {
    const input=row.querySelector('.direct-location-search');
    const hidden=row.querySelector('.direct-location-id');
    const results=row.querySelector('.direct-location-results');
    const qty=row.querySelector('.direct-location-qty');
    let timer;
    input?.addEventListener('input',()=>{hidden.value='';clearTimeout(timer);timer=setTimeout(()=>lookup(input,hidden,results),220);refresh();});
    input?.addEventListener('focus',()=>{if(input.value.trim()&&!hidden.value)lookup(input,hidden,results);});
    input?.addEventListener('blur',()=>setTimeout(()=>{results.hidden=true;},140));
    qty?.addEventListener('input',refresh);
    qty?.addEventListener('wheel',()=>qty.blur(),{passive:true});
    row.querySelector('.direct-location-remove')?.addEventListener('click',()=>{row.remove();refresh();});
  }
  function addRow() {
    if (!warehouse?.value) { setMessage('Select a Warehouse before adding a Location.'); warehouse?.focus(); return; }
    const row=document.createElement('div'); row.className='allocation-grid direct-location-row';
    row.innerHTML='<div class="remote-field"><input type="hidden" name="allocation_location_id" class="direct-location-id"><input type="search" class="direct-location-search" autocomplete="off" placeholder="Search Location"><div class="lookup-results direct-location-results" hidden></div></div><input type="text" name="allocation_quantity" class="direct-location-qty" inputmode="numeric" pattern="[0-9]+" maxlength="19" required><button class="btn btn-danger-soft direct-location-remove" type="button">Remove</button>';
    rowsBox.appendChild(row); wireRow(row); row.querySelector('.direct-location-search')?.focus(); refresh();
  }
  warehouse?.addEventListener('change',()=>{
    rowsBox.querySelectorAll('.direct-location-id').forEach(el=>{el.value='';});
    rowsBox.querySelectorAll('.direct-location-search').forEach(el=>{el.value='';});
    rowsBox.querySelectorAll('.direct-location-results').forEach(el=>{el.innerHTML='';el.hidden=true;});
    refresh();
  });
  rowsBox.querySelectorAll('.direct-location-row').forEach(wireRow);
  addButton?.addEventListener('click',addRow);
  form.addEventListener('submit',event=>{refresh(); if(submit?.disabled) event.preventDefault();});
  refresh();
})();

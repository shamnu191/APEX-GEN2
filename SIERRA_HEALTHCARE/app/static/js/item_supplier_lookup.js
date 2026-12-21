(() => {
  const form = document.querySelector('form[data-supplier-lookup-url]');
  if (!form) return;
  const endpoint = form.dataset.supplierLookupUrl;
  const input = document.getElementById('supplierSearchInput');
  const hidden = document.getElementById('supplierId');
  const button = document.getElementById('supplierSearchButton');
  const results = document.getElementById('supplierSearchResults');
  const contact = document.getElementById('supplierSelectedContact');
  if (!endpoint || !input || !hidden || !button || !results) return;
  let selectedName = input.value || '';
  const escapeHtml = (v) => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const clearResult = () => { results.hidden = true; results.innerHTML = ''; };
  const orderUnit = document.getElementById('factoryOrderUom');
  function showUnit(visible) {
    if (!orderUnit) return;
    orderUnit.disabled = !visible;
    const field = orderUnit.closest('label');
    field.hidden = !visible;
    field.style.display = visible ? '' : 'none';
  }
  const choose = (row) => {
    showUnit(row.catalog_product);
    hidden.value = String(row.supplier_id);
    input.value = row.supplier_name || '';
    selectedName = input.value;
    if (contact) contact.textContent = [row.supplier_email, row.rep_name, row.contact_number].filter(Boolean).join(' · ') || 'Supplier selected.';
    clearResult();
  };
  let seq=0;const search = async () => {const ticket=++seq;
    const q = input.value.trim();
    if (!q) { hidden.value = ''; clearResult(); return; }
    button.disabled = true; button.textContent = 'Searching…';
    try {
      const r = await fetch(`${endpoint}?q=${encodeURIComponent(q)}`, {credentials:'same-origin',cache:'no-store',headers:{Accept:'application/json'}});
      const data = await r.json().catch(()=>({}));if(ticket!==seq)return;
      if (!r.ok) throw new Error(data.message || 'Unable to search Suppliers.');
      results.innerHTML = '';
      const rows = data.results || [];
      if (!rows.length) results.innerHTML = '<div class="lookup-empty">No matching active Suppliers</div>';
      else rows.forEach(row => {
        const b = document.createElement('button'); b.type='button'; b.className='lookup-option supplier-option-card';
        b.innerHTML = `<span><strong>${escapeHtml(row.supplier_name)}</strong><small>${escapeHtml(row.supplier_email || '')}${row.rep_name ? ' · '+escapeHtml(row.rep_name) : ''}</small></span><span>Select</span>`;
        b.addEventListener('click',()=>choose(row)); results.append(b);
      });
      results.hidden = false;
    } catch (e) {if(ticket!==seq)return;
      results.innerHTML = `<div class="lookup-empty">${escapeHtml(e.message || 'Unable to search Suppliers.')}</div>`; results.hidden = false;
    } finally { button.disabled=false; button.textContent='Search'; }
  };
  input.addEventListener('input',()=>{seq++; if (input.value !== selectedName) { hidden.value='';showUnit(false); if(contact)contact.textContent='Select an active Supplier from Supplier Master.'; } clearResult(); });
  input.addEventListener('keydown',(e)=>{ if(e.key==='Enter'){ e.preventDefault(); search(); }});
  button.addEventListener('click',search);
  form.addEventListener('submit',(e)=>{ if(!hidden.value){ e.preventDefault(); input.focus(); if(contact)contact.textContent='Select a Supplier from the search results before saving.'; }});
})();

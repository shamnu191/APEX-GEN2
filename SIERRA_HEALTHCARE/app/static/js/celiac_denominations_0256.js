(() => {
  'use strict';
  const form = document.getElementById('celiacDenominationForm');
  const save = document.getElementById('celiacDenominationSave');
  if (!form || !save) return;
  const status = document.getElementById('celiacDenominationStatus');
  const maximum = 9223372036854775807n;
  const quantityInputs = [...form.querySelectorAll('[data-whole-quantity]')];
  let saving = false;
  const field = (prefix, id) => document.getElementById(`${prefix}-${id}`);
  const validateQuantity = input => {
    const raw = input.value.trim();
    const valid = raw === '' || (/^[0-9]+$/.test(raw) && BigInt(raw) <= maximum);
    input.setCustomValidity(valid ? '' : 'Enter a whole PCS quantity from 0 to 9223372036854775807, or leave it blank.');
    return valid;
  };
  quantityInputs.forEach(input => input.addEventListener('input', () => validateQuantity(input)));
  const show = (message, state) => {
    status.textContent = message;
    status.dataset.state = state;
    status.hidden = false;
  };
  form.addEventListener('submit', async event => {
    event.preventDefault();
    if (saving) return;
    quantityInputs.forEach(validateQuantity);
    if (!form.reportValidity()) return;
    const rows = [...form.querySelectorAll('[data-denomination-item]')].map(row => {
      const id = row.dataset.denominationItem;
      return {item_id:id, category:field('celiacCategory',id).value,
        small_box:field('celiacSmallBox',id).value.trim(), big_box:field('celiacBigBox',id).value.trim(),
        expected_version:field('celiacConfigurationVersion',id).value,
        expected_small_version:field('celiacSmallVersion',id).value,
        expected_big_version:field('celiacBigVersion',id).value};
    });
    const controls = [...form.querySelectorAll('input,select,button')].map(control => [control,control.disabled]);
    saving = true;
    controls.forEach(([control]) => {control.disabled = true;});
    form.setAttribute('aria-busy','true');
    show('Saving denomination…','saving');
    try {
      const response = await fetch(form.action, {method:'POST', credentials:'same-origin',
        headers:{'Content-Type':'application/json','Accept':'application/json',
          'X-CSRFToken':document.getElementById('celiacDenominationCsrf').value},
        body:JSON.stringify({rows})});
      const result = await response.json().catch(() => null);
      if (!response.ok || !result?.ok) throw new Error(result?.error || 'The denomination could not be saved. Your entered values are still shown.');
      for (const row of result.rows || []) {
        const id = String(row.item_id);
        field('celiacConfigurationVersion',id).value = String(row.expected_version);
        field('celiacSmallVersion',id).value = String(row.expected_small_version);
        field('celiacBigVersion',id).value = String(row.expected_big_version);
        field('celiacConfigurationReference',id).textContent = row.configuration_ref || '';
        field('celiacDenominationRow',id).dataset.configurationId = row.configuration_id || '';
        if (row.updated_at) {
          const date = new Date(row.updated_at);
          field('celiacConfigurationUpdated',id).textContent = 'Updated ' + new Intl.DateTimeFormat('en-GB',{
            timeZone:'Asia/Riyadh',day:'2-digit',month:'short',year:'numeric',hour:'2-digit',minute:'2-digit'}).format(date);
        }
      }
      show(result.message,'success');
    } catch (error) {
      show(error.message || 'Unable to save. Your entered values are still shown.','error');
    } finally {
      saving = false;
      controls.forEach(([control,disabled]) => {control.disabled = disabled;});
      form.removeAttribute('aria-busy');
    }
  });
})();

(() => {
  'use strict';
  const panel = document.getElementById('requesterCancellationPanel');
  if (!panel || !window.erpPhase4) return;
  const {fetchJson} = window.erpPhase4;
  const error = document.getElementById('requestCancelPageError');
  const submit = document.getElementById('submitRequesterCancellation');
  const rows = [...panel.querySelectorAll('.cancel-product-row')];
  const quantity = value => /^[0-9]+$/.test(String(value || '')) ? BigInt(value) : 0n;
  const reasonFor = row => panel.querySelector(`[data-cancel-reason-row="${row.dataset.cancelLine}"] .cancel-product-reason`);
  let busy = false;
  const sync = () => {
    let selected = 0;
    let valid = true;
    rows.forEach(row => {
      const check = row.querySelector('.cancel-product-check');
      const qty = row.querySelector('.cancel-product-qty');
      const reason = reasonFor(row);
      const remainingEl = row.querySelector('.cancel-remaining');
      const available = quantity(row.dataset.available);
      qty.disabled = reason.disabled = busy || !check.checked;
      check.disabled = busy;
      if (!check.checked) {
        qty.value = reason.value = '';
        remainingEl.textContent = available.toLocaleString();
        remainingEl.classList.remove('negative-quantity');
        return;
      }
      selected += 1;
      const entered = quantity(qty.value);
      const remaining = available - entered;
      remainingEl.textContent = remaining.toLocaleString();
      remainingEl.classList.toggle('negative-quantity', remaining < 0n);
      if (!/^[0-9]+$/.test(qty.value) || entered <= 0n || entered > available || !reason.value.trim()) valid = false;
    });
    submit.disabled = busy || selected === 0 || !valid;
  };
  rows.forEach(row => {
    row.querySelector('.cancel-product-check').addEventListener('change', sync);
    row.querySelector('.cancel-product-qty').addEventListener('input', sync);
    reasonFor(row).addEventListener('input', sync);
  });
  submit.addEventListener('click', async () => {
    if (busy || submit.disabled) return;
    error.hidden = true;
    const lines = rows.filter(row => row.querySelector('.cancel-product-check').checked).map(row => ({
      purchase_order_line_id: row.dataset.cancelLine,
      requested_qty: row.querySelector('.cancel-product-qty').value,
      remarks: reasonFor(row).value.trim(),
    }));
    busy = true;
    sync();
    try {
      const data = await fetchJson(panel.dataset.submitUrl, {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({lines, request_key: panel.dataset.requestKey, cancellation_token: panel.dataset.cancellationToken}),
      });
      window.ApexWorkspaceStorage.session.setItem('myOrdersToast', data.message || 'Cancellation request submitted.');
      location.assign(data.redirect_url || panel.dataset.returnUrl);
    } catch (exception) {
      error.textContent = exception.message;
      error.hidden = false;
      busy = false;
      sync();
    }
  });
  sync();
})();

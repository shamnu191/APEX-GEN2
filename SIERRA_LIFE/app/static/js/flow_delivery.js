(() => {
  'use strict';
  const root = document.getElementById('ff');
  if (!root) return;
  root.addEventListener('change', event => {
    if (event.target.id !== 'ship-delivery-request') return;
    const option = event.target.selectedOptions[0];
    const eta = document.getElementById('ship-eta');
    if (option?.value && option.dataset.date && eta && option.dataset.date >= eta.min) eta.value = option.dataset.date;
  });
})();

/* Read-only disclosure of the batches already scoped and rendered by Flask. */
(() => {
  'use strict';
  document.querySelectorAll('[data-proposal-batches]').forEach(wrap => {
    if (wrap.dataset.batchEvents) return;
    wrap.dataset.batchEvents = 'ready';
    wrap.addEventListener('click', event => {
      const button = event.target.closest('[data-batch-toggle]');
      if (!button || !wrap.contains(button)) return;
      const row = document.getElementById(button.getAttribute('aria-controls'));
      if (!row || !wrap.contains(row)) return;
      row.hidden = !row.hidden;
      button.setAttribute('aria-expanded', String(!row.hidden));
      button.querySelector('[data-expand-indicator]').textContent = row.hidden ? '▸' : '▾';
    });
  });
})();
